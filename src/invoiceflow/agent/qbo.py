"""QuickBooks Online, read-only, behind the same `Books` interface as FakeBooks.

Auth: the app's Client ID/Secret and a refresh token live in SSM (SecureString). A refresh
gives a 1-hour access token. Intuit may return a new refresh token on a refresh; it is saved
back to SSM at once, or the next run would hold a dead one.

Reads:
- Vendors and expense accounts are loaded once per invocation (`refresh()` clears them; a warm
  Lambda reuses this object) and matched in memory. QuickBooks
  can't be queried by tax ID, and returns tax IDs masked, so matching can't happen server-side.
- A vendor's recent bills are queried when the agent asks for them.

Every value the model sends (a vendor ID) is checked before it goes into a query: QuickBooks
IDs are digits, so anything else returns nothing. That keeps the model from writing query text.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from invoiceflow.agent.books import Account, Bill, Vendor, match_vendors

TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
SANDBOX_API = "https://sandbox-quickbooks.api.intuit.com/v3/company"
MINOR_VERSION = "75"


def require_realm_id(env: Mapping[str, str] | None = None) -> str:
    """The sandbox company ID from QBO_REALM_ID; exit with a clear message when it is unset."""
    value = (os.environ if env is None else env).get("QBO_REALM_ID", "").strip()
    if not value:
        raise SystemExit("Set QBO_REALM_ID to your sandbox company ID")
    return value


SSM_PREFIX = "/invoiceflow/dev/qbo"
PAGE = 1000  # QuickBooks' maximum rows per query
# Where tax lines go, by issuer country; the accounts must exist (scripts/qbo_setup_accounts.py).
TAX_ACCOUNT_NAMES = {"MX": "IVA Acreditable", "US": "Sales Tax Paid"}
_UUID = re.compile(r"[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}")

# (method, url, headers, body) -> parsed JSON. Injected so tests run without a network.
Http = Callable[[str, str, dict[str, str], bytes | None], dict[str, Any]]


class QboError(RuntimeError):
    """QuickBooks rejected a request; the message holds Intuit's fault text (no secrets).

    `status` is the HTTP status (0 when no HTTP call was made). 4xx = the request itself is
    wrong and retrying can't help; 5xx and 429 = Intuit's side, worth a retry.
    """

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status

    @property
    def retryable(self) -> bool:
        return self.status >= 500 or self.status == 429

    @property
    def fault_code(self) -> str:
        """Intuit's error code (e.g. "2410"), if the message has one."""
        found = re.search(r'"code":\s*"(\w+)"', str(self))
        return found.group(1) if found else ""


def urllib_http(method: str, url: str, headers: dict[str, str], body: bytes | None) -> dict:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        raise QboError(f"HTTP {exc.code}: {exc.read().decode()[:500]}", exc.code) from None


@dataclass
class QboAuth:
    ssm: Any
    http: Http = urllib_http
    prefix: str = SSM_PREFIX
    _token: str = ""
    _expires_at: float = 0.0

    def _param(self, name: str) -> str:
        resp = self.ssm.get_parameter(Name=f"{self.prefix}/{name}", WithDecryption=True)
        return resp["Parameter"]["Value"]

    def access_token(self) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        client_id, secret = self._param("client-id"), self._param("client-secret")
        old = self._param("refresh-token")
        basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": old})
        tokens = self.http(
            "POST",
            TOKEN_URL,
            {
                "Authorization": f"Basic {basic}",
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            body.encode(),
        )
        new = tokens.get("refresh_token")
        if new and new != old:
            self.ssm.put_parameter(
                Name=f"{self.prefix}/refresh-token", Value=new, Type="SecureString", Overwrite=True
            )
        self._token = tokens["access_token"]
        self._expires_at = time.time() + int(tokens.get("expires_in", 3600))
        return self._token


@dataclass
class QuickBooksBooks:
    auth: QboAuth
    realm_id: str
    http: Http = urllib_http
    api: str = SANDBOX_API
    _vendors: list[Vendor] | None = None
    _accounts: list[Account] | None = None
    _all_accounts: dict[str, Account] = field(default_factory=dict)

    def _query(self, sql: str) -> dict[str, Any]:
        params = urllib.parse.urlencode({"query": sql, "minorversion": MINOR_VERSION})
        headers = {
            "Authorization": f"Bearer {self.auth.access_token()}",
            "Accept": "application/json",
        }
        return self.http("GET", f"{self.api}/{self.realm_id}/query?{params}", headers, None)[
            "QueryResponse"
        ]

    def _query_all(self, sql: str, entity: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start = 1
        while True:
            page = self._query(f"{sql} startposition {start} maxresults {PAGE}").get(entity, [])
            rows.extend(page)
            if len(page) < PAGE:
                return rows
            start += PAGE

    # ---- Books interface (read-only) ----

    def refresh(self) -> None:
        """Forget loaded vendors and accounts, so the next read sees the books as they are now."""
        self._vendors, self._accounts, self._all_accounts = None, None, {}

    def _load_vendors(self) -> list[Vendor]:
        if self._vendors is None:
            rows = self._query_all("select * from Vendor where Active = true", "Vendor")
            self._vendors = [
                Vendor(
                    id=r["Id"],
                    name=r.get("DisplayName") or r.get("CompanyName") or "",
                    tax_id=r.get("TaxIdentifier", ""),  # masked by QuickBooks, often empty
                    country=(r.get("BillAddr") or {}).get("Country", ""),
                )
                for r in rows
            ]
        return self._vendors

    def search_vendors(self, query: str) -> list[Vendor]:
        return match_vendors(self._load_vendors(), query)

    def get_vendor(self, vendor_id: str) -> Vendor | None:
        return next((v for v in self._load_vendors() if v.id == vendor_id), None)

    def _load_accounts(self) -> None:
        if self._accounts is None:
            rows = self._query_all("select * from Account where Active = true", "Account")
            self._all_accounts = {
                r["Id"]: Account(r["Id"], r["Name"], r.get("AccountType", "")) for r in rows
            }
            tax_names = set(TAX_ACCOUNT_NAMES.values())
            self._accounts = [
                a
                for a in self._all_accounts.values()
                if a.type == "Expense" and a.name not in tax_names
            ]

    def expense_accounts(self) -> list[Account]:
        self._load_accounts()
        return list(self._accounts or [])

    def get_account(self, account_id: str) -> Account | None:
        self._load_accounts()
        return self._all_accounts.get(account_id)

    def recent_bills(self, vendor_id: str, limit: int = 5) -> list[Bill]:
        if not vendor_id.isdigit():  # never put model text into a query
            return []
        limit = max(1, min(int(limit), PAGE))
        rows = self._query(
            f"select * from Bill where VendorRef = '{vendor_id}' "
            f"orderby TxnDate desc maxresults {limit}"
        ).get("Bill", [])
        return [_to_bill(r) for r in rows]

    def bills_on(self, vendor_id: str, txn_date: date) -> list[Bill]:
        if not vendor_id.isdigit():  # never put model text into a query
            return []
        sql = (
            f"select * from Bill where VendorRef = '{vendor_id}' "
            f"and TxnDate = '{txn_date.isoformat()}'"
        )
        return [_to_bill(r) for r in self._query_all(sql, "Bill")]

    def tax_account(self, country: str) -> Account:
        self._load_accounts()
        name = TAX_ACCOUNT_NAMES[country]
        for account in self._all_accounts.values():
            if account.name == name:
                return account
        raise QboError(f"Account {name!r} not found: run scripts/qbo_setup_accounts.py")


def _to_bill(r: dict[str, Any]) -> Bill:
    account_id = ""
    for line in r.get("Line", []):
        detail = line.get("AccountBasedExpenseLineDetail")
        if detail:
            account_id = detail.get("AccountRef", {}).get("value", "")
            break
    # The CFDI UUID doesn't fit DocNumber (21 characters max), so the writer puts it in PrivateNote.
    found = _UUID.search(r.get("PrivateNote", ""))
    ref = found.group(0).upper() if found else r.get("DocNumber", "")
    return Bill(
        id=r["Id"],
        vendor_id=r.get("VendorRef", {}).get("value", ""),
        txn_date=date.fromisoformat(r["TxnDate"]),
        total=Decimal(str(r.get("TotalAmt", "0"))),
        currency=r.get("CurrencyRef", {}).get("value", ""),
        account_id=account_id,
        ref=ref,
    )
