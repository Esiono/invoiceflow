"""One-time sandbox setup so it looks like a US importer's books (multicurrency is on).

1. Adds MXN to the company's currencies.
2. Creates two Mexican vendors in MXN. A vendor's currency is fixed when it is created, and
   the sandbox's sample vendors are all USD.
3. Adds the expense accounts an importer uses. The sample company is a landscaping business
   (accounts like "Plants and Soil"), so freight had nowhere to go but "Uncategorized Expense".

Writes only to the sandbox, run by a person. Safe to run twice: existing items are kept.
Usage: QBO_REALM_ID=<sandbox company ID> uv run python scripts/qbo_setup_mxn.py
"""

from __future__ import annotations

import json
import os

import boto3

from invoiceflow.agent.qbo import (
    MINOR_VERSION,
    SANDBOX_API,
    QboAuth,
    QuickBooksBooks,
    require_realm_id,
    urllib_http,
)

REALM_ID = require_realm_id()
VENDORS = [  # fictional; no tax ID stored, so the first bill from each goes to a person
    {"DisplayName": "Transportes del Norte", "BillAddr": {"City": "Mexicali", "Country": "MX"}},
    {"DisplayName": "Agencia Aduanal Frontera", "BillAddr": {"City": "Mexicali", "Country": "MX"}},
]

ACCOUNTS = [  # (name, QuickBooks account type, sub-type)
    ("Freight & Shipping", "Expense", "ShippingFreightDelivery"),
    ("Customs & Brokerage Fees", "Expense", "OtherMiscellaneousServiceCost"),
]


def main() -> None:
    auth = QboAuth(ssm=boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-2")))
    books = QuickBooksBooks(auth=auth, realm_id=REALM_ID)

    def post(entity: str, body: dict) -> dict:
        return urllib_http(
            "POST",
            f"{SANDBOX_API}/{REALM_ID}/{entity}?minorversion={MINOR_VERSION}",
            {
                "Authorization": f"Bearer {auth.access_token()}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json.dumps(body).encode(),
        )

    currencies = books._query("select * from CompanyCurrency").get("CompanyCurrency", [])
    if any(c.get("Code") == "MXN" for c in currencies):
        print("Exists: MXN currency")
    else:
        post("companycurrency", {"Code": "MXN"})
        print("Added: MXN currency")

    existing = {v.name for v in books._load_vendors()}
    for vendor in VENDORS:
        if vendor["DisplayName"] in existing:
            print(f"Exists: {vendor['DisplayName']}")
            continue
        created = post("vendor", {**vendor, "CurrencyRef": {"value": "MXN"}})["Vendor"]
        print(f"Created: {vendor['DisplayName']} (MXN), Id {created['Id']}")

    books._load_accounts()
    names = {a.name for a in books._all_accounts.values()}
    for name, acc_type, sub_type in ACCOUNTS:
        if name in names:
            print(f"Exists: {name}")
            continue
        body = {"Name": name, "AccountType": acc_type, "AccountSubType": sub_type}
        created = post("account", body)["Account"]
        print(f"Created: {name} ({acc_type}), Id {created['Id']}")


if __name__ == "__main__":
    main()
