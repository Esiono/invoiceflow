"""The only code that writes to QuickBooks: create one bill from an approved proposal.

Safety (ADR-0013 §4):
- `requestid` = the invoice ID. QuickBooks replays the first result for a repeated request ID
  instead of creating a second bill, so a retried Lambda or a double click is harmless.
- The CFDI UUID goes into PrivateNote ("CFDI <uuid>"): DocNumber holds 21 characters at most.
- Called only by the executor, after a person approved. The agent's interface has no write path.
- A bill in another currency than the company's (MXN in a USD company) needs an exchange rate.
  We use QuickBooks' own rate for the bill date, so the books agree with themselves; with no
  rate, the write stops instead of guessing one. (Found in the first live write, 2026-12-15:
  Intuit fault 2410, "ExchangeRate is missing".)
"""

from __future__ import annotations

import json
import re
import urllib.parse
from decimal import Decimal
from typing import Any

from invoiceflow.agent.proposal import Proposal
from invoiceflow.agent.qbo import MINOR_VERSION, SANDBOX_API, Http, QboAuth, QboError, urllib_http

HOME_CURRENCY = "USD"  # the sandbox company's home currency (fixed once multicurrency is on)

_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{1,50}$")  # Intuit: unique per company, 50 chars max


def exchange_rate(
    currency: str,
    as_of: str,
    auth: QboAuth,
    realm_id: str,
    http: Http = urllib_http,
    api: str = SANDBOX_API,
) -> Decimal:
    """QuickBooks' rate for 1 unit of `currency` in the home currency on `as_of`."""
    query = urllib.parse.urlencode(
        {"sourcecurrencycode": currency, "asofdate": as_of, "minorversion": MINOR_VERSION}
    )
    headers = {"Authorization": f"Bearer {auth.access_token()}", "Accept": "application/json"}
    rate = http("GET", f"{api}/{realm_id}/exchangerate?{query}", headers, None)
    value = Decimal(str(rate.get("ExchangeRate", {}).get("Rate", "0")))
    if value <= 0:
        raise QboError(f"No exchange rate for {currency} on {as_of}", 400)
    return value


def bill_payload(p: Proposal, rate: Decimal | None = None) -> dict[str, Any]:
    lines = [
        {
            "DetailType": "AccountBasedExpenseLineDetail",
            "Amount": float(line.amount),
            "Description": line.description[:4000],
            "AccountBasedExpenseLineDetail": {"AccountRef": {"value": line.account_id}},
        }
        for line in p.lines
    ]
    payload: dict[str, Any] = {
        "VendorRef": {"value": p.vendor_id},
        "TxnDate": p.txn_date,
        "Line": lines,
        "CurrencyRef": {"value": p.currency},
    }
    if rate is not None:
        payload["ExchangeRate"] = float(rate)
    if p.ref:
        payload["PrivateNote"] = f"CFDI {p.ref}"
    return payload


def create_bill(
    p: Proposal,
    request_id: str,
    auth: QboAuth,
    realm_id: str,
    http: Http = urllib_http,
    api: str = SANDBOX_API,
) -> str:
    """Create the bill; returns its QuickBooks Id. Refuses anything not ready to write."""
    if p.status != "proposed" or p.issues:
        raise ValueError("only a clean, approved proposal can be written")
    if not _REQUEST_ID.match(request_id):
        raise ValueError("request_id must be 1-50 letters, digits or hyphens")
    rate = None
    if p.currency != HOME_CURRENCY:
        rate = exchange_rate(p.currency, p.txn_date, auth, realm_id, http, api)
    url = f"{api}/{realm_id}/bill?minorversion={MINOR_VERSION}&requestid={request_id}"
    headers = {
        "Authorization": f"Bearer {auth.access_token()}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    return http("POST", url, headers, json.dumps(bill_payload(p, rate)).encode())["Bill"]["Id"]
