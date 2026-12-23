"""Vendor map: tax ID -> vendor ID, learned from human approvals (ADR-0013 §5).

QuickBooks masks vendor tax IDs, so on real books the agent's tax-ID check usually can't run
(ADR-0012 §6). When a person approves a bill, the executor records the invoice's tax ID against
the chosen vendor. `MappedBooks` then shows that tax ID for the vendor, so the next invoice from
it is verified by code instead of going to review.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from invoiceflow.agent.books import Account, Bill, Books, Vendor, normalize_tax_id


class VendorMap:
    """DynamoDB table with `tax_id` as the key (normalized: no spaces or hyphens, upper case)."""

    def __init__(self, table: Any) -> None:
        self.table = table

    def record(self, tax_id: str, vendor_id: str, approved_by: str) -> None:
        key = normalize_tax_id(tax_id)
        if key:
            self.table.put_item(
                Item={"tax_id": key, "vendor_id": vendor_id, "approved_by": approved_by}
            )

    def vendor_for(self, tax_id: str) -> str | None:
        key = normalize_tax_id(tax_id)
        if not key:
            return None
        item = self.table.get_item(Key={"tax_id": key}).get("Item")
        return item["vendor_id"] if item else None

    def tax_ids_for(self, vendor_id: str) -> list[str]:
        from boto3.dynamodb.conditions import Attr

        # A scan returns at most 1 MB per page, so read every page. Sorted, so the choice in
        # MappedBooks is the same on every call.
        kwargs: dict[str, Any] = {"FilterExpression": Attr("vendor_id").eq(vendor_id)}
        tax_ids: list[str] = []
        while True:
            resp = self.table.scan(**kwargs)
            tax_ids.extend(i["tax_id"] for i in resp["Items"])
            if "LastEvaluatedKey" not in resp:
                return sorted(tax_ids)
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


@dataclass
class MappedBooks:
    """Books, plus approved tax IDs for vendors whose stored tax ID can't be compared."""

    books: Books
    vendor_map: VendorMap

    def _with_mapped_tax_id(self, vendor: Vendor, hint: str = "") -> Vendor:
        """A tax ID a person approved beats the books' masked or empty one."""
        mapped = self.vendor_map.tax_ids_for(vendor.id)
        if not mapped:
            return vendor
        chosen = normalize_tax_id(hint) if normalize_tax_id(hint) in mapped else mapped[0]
        return replace(vendor, tax_id=chosen)

    def refresh(self) -> None:
        refresh = getattr(self.books, "refresh", None)
        if refresh is not None:
            refresh()

    def search_vendors(self, query: str) -> list[Vendor]:
        hits = self.books.search_vendors(query)
        mapped_id = self.vendor_map.vendor_for(query)
        if mapped_id and all(v.id != mapped_id for v in hits):
            vendor = self.books.get_vendor(mapped_id)
            hits = ([vendor] if vendor else []) + hits
        return [self._with_mapped_tax_id(v, query) for v in hits]

    def get_vendor(self, vendor_id: str) -> Vendor | None:
        vendor = self.books.get_vendor(vendor_id)
        return self._with_mapped_tax_id(vendor) if vendor else None

    def expense_accounts(self) -> list[Account]:
        return self.books.expense_accounts()

    def get_account(self, account_id: str) -> Account | None:
        return self.books.get_account(account_id)

    def recent_bills(self, vendor_id: str, limit: int = 5) -> list[Bill]:
        return self.books.recent_bills(vendor_id, limit)

    def bills_on(self, vendor_id: str, txn_date: date) -> list[Bill]:
        return self.books.bills_on(vendor_id, txn_date)

    def tax_account(self, country: str) -> Account:
        return self.books.tax_account(country)
