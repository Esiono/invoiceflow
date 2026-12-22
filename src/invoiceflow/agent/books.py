"""What the agent may read from the accounting system, and a fake one for tests and evals.

`Books` is the interface. `FakeBooks` (in memory, $0, deterministic) serves tests and evals;
`QuickBooksBooks` in `qbo.py` implements the same methods against the QuickBooks sandbox. Every
method only reads: there is no way to create or change anything through this interface. Writes
happen only in `qbo_writer.py`, called by the executor after a person approves.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Vendor:
    id: str
    name: str
    tax_id: str  # RFC or EIN, as stored in the books
    country: str  # MX or US


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    type: str  # QuickBooks account type, e.g. "Expense", "Other Current Asset"


@dataclass(frozen=True)
class Bill:
    """A bill already in the books."""

    id: str
    vendor_id: str
    txn_date: date
    total: Decimal
    currency: str
    account_id: str  # expense account its lines were posted to
    ref: str = ""  # CFDI UUID or the vendor's invoice number, if recorded


class Books(Protocol):
    def search_vendors(self, query: str) -> list[Vendor]: ...
    def get_vendor(self, vendor_id: str) -> Vendor | None: ...
    def expense_accounts(self) -> list[Account]: ...
    def get_account(self, account_id: str) -> Account | None: ...
    def recent_bills(self, vendor_id: str, limit: int = 5) -> list[Bill]: ...
    def bills_on(self, vendor_id: str, txn_date: date) -> list[Bill]: ...
    def tax_account(self, country: str) -> Account: ...


def normalize_tax_id(tax_id: str) -> str:
    return tax_id.replace(" ", "").replace("-", "").upper()


# QuickBooks returns vendor tax IDs masked (e.g. "XXXXX6789") and can't be queried by them.
_MASK = re.compile(r"^[X*•]{3,}")
MIN_VISIBLE = 4  # a masked ID is compared on its visible tail, and only if it shows this many


def tax_id_match(stored: str, given: str) -> bool | None:
    """True/False if the stored tax ID can be compared with the given one; None if it can't
    (nothing stored, or too little visible)."""
    stored_n, given_n = normalize_tax_id(stored), normalize_tax_id(given)
    if not stored_n or not given_n:
        return None
    mask = _MASK.match(stored_n)
    if mask is None:
        return stored_n == given_n
    visible = stored_n[mask.end() :]
    if len(visible) < MIN_VISIBLE:
        return None
    return given_n.endswith(visible)


def match_vendors(vendors: list[Vendor], query: str, limit: int = 10) -> list[Vendor]:
    """Vendors whose tax ID matches the query, or whose normalized name contains it."""
    q_name = normalize_name(query)
    hits = []
    for v in vendors:
        name = normalize_name(v.name)
        # An empty name (a vendor called only "S.A. de C.V.") would be "in" every query.
        if tax_id_match(v.tax_id, query) or (
            q_name and name and (q_name in name or name in q_name)
        ):
            hits.append(v)
    return hits[:limit]


def normalize_name(name: str) -> str:
    """Lowercase, no punctuation, no legal suffixes: 'ACME, S.A. de C.V.' -> 'acme'."""
    text = "".join(c if c.isalnum() else " " for c in name.lower())
    stop = {"s", "a", "de", "c", "v", "sa", "cv", "rl", "srl", "inc", "llc", "corp", "co", "ltd"}
    return " ".join(w for w in text.split() if w not in stop)


# Chart of accounts for the fake books: names follow QuickBooks' default US chart.
ACCOUNTS: tuple[Account, ...] = (
    Account("60", "Office Supplies", "Expense"),
    Account("61", "Software & Subscriptions", "Expense"),
    Account("62", "Freight & Shipping", "Expense"),
    Account("63", "Customs & Brokerage Fees", "Expense"),
    Account("64", "Legal & Professional Services", "Expense"),
    Account("65", "Repairs & Maintenance", "Expense"),
    Account("66", "Utilities", "Expense"),
    # Not expenses: where tax lines go (chosen by code, not by the agent).
    Account("20", "IVA Acreditable", "Other Current Asset"),
    Account("67", "Sales Tax Paid", "Expense"),
)
TAX_ACCOUNT_IDS = {"MX": "20", "US": "67"}


@dataclass
class FakeBooks:
    vendors: list[Vendor] = field(default_factory=list)
    bills: list[Bill] = field(default_factory=list)
    accounts: tuple[Account, ...] = ACCOUNTS

    def search_vendors(self, query: str) -> list[Vendor]:
        """Match by tax ID (exact) or by name (normalized substring)."""
        q_id = normalize_tax_id(query)
        q_name = normalize_name(query)
        hits = []
        for v in self.vendors:
            name = normalize_name(v.name)
            if normalize_tax_id(v.tax_id) == q_id or (
                q_name and name and (q_name in name or name in q_name)
            ):
                hits.append(v)
        return hits[:10]

    def get_vendor(self, vendor_id: str) -> Vendor | None:
        return next((v for v in self.vendors if v.id == vendor_id), None)

    def expense_accounts(self) -> list[Account]:
        tax_ids = set(TAX_ACCOUNT_IDS.values())
        return [a for a in self.accounts if a.type == "Expense" and a.id not in tax_ids]

    def get_account(self, account_id: str) -> Account | None:
        return next((a for a in self.accounts if a.id == account_id), None)

    def recent_bills(self, vendor_id: str, limit: int = 5) -> list[Bill]:
        mine = [b for b in self.bills if b.vendor_id == vendor_id]
        return sorted(mine, key=lambda b: b.txn_date, reverse=True)[:limit]

    def bills_on(self, vendor_id: str, txn_date: date) -> list[Bill]:
        return [b for b in self.bills if b.vendor_id == vendor_id and b.txn_date == txn_date]

    def tax_account(self, country: str) -> Account:
        account = self.get_account(TAX_ACCOUNT_IDS[country])
        assert account is not None
        return account
