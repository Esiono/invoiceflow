"""Check that we can read the QuickBooks sandbox through the same reader the agent uses.

Prints the company name, vendor and expense-account counts, how many vendors have a usable tax
ID (QuickBooks masks them), and whether the tax accounts exist. Reads only.
Usage: QBO_REALM_ID=<sandbox company ID> uv run python scripts/qbo_smoke.py
"""

from __future__ import annotations

import os

import boto3

from invoiceflow.agent.books import MIN_VISIBLE, normalize_tax_id
from invoiceflow.agent.qbo import (
    TAX_ACCOUNT_NAMES,
    QboAuth,
    QboError,
    QuickBooksBooks,
    require_realm_id,
)

REALM_ID = require_realm_id()


def main() -> None:
    auth = QboAuth(ssm=boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-2")))
    books = QuickBooksBooks(auth=auth, realm_id=REALM_ID)
    company = books._query("select * from CompanyInfo")["CompanyInfo"][0]["CompanyName"]
    vendors = books._load_vendors()
    with_tax_id = sum(len(normalize_tax_id(v.tax_id).lstrip("X*•")) >= MIN_VISIBLE for v in vendors)
    print(f"Company: {company} (sandbox {REALM_ID})")
    print(f"Vendors: {len(vendors)} ({with_tax_id} with a usable tax ID)")
    print(f"Expense accounts the agent can choose: {len(books.expense_accounts())}")
    for country in TAX_ACCOUNT_NAMES:
        try:
            print(f"Tax account {country}: {books.tax_account(country).name}")
        except QboError as exc:
            print(f"Tax account {country}: missing ({exc})")


if __name__ == "__main__":
    main()
