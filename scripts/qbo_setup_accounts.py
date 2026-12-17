"""One-time sandbox setup: create the two accounts tax lines post to, if they're missing.

- "IVA Acreditable" (Other Current Asset): IVA paid to Mexican vendors, credited against IVA owed.
- "Sales Tax Paid" (Expense): sales tax paid to US vendors.

Besides `qbo_setup_mxn.py`, this is the only script that writes to QuickBooks, and it only
creates accounts.
Run by a person, against the sandbox. Safe to run twice: existing accounts are left alone.
Usage: uv run python scripts/qbo_setup_accounts.py
"""

from __future__ import annotations

import json
import os

import boto3

from invoiceflow.agent.qbo import (
    MINOR_VERSION,
    SANDBOX_API,
    TAX_ACCOUNT_NAMES,
    QboAuth,
    QuickBooksBooks,
    urllib_http,
)

REALM_ID = os.environ.get("QBO_REALM_ID", "9341458877179775")  # sandbox Company ID, not secret
NEW_ACCOUNTS = {
    TAX_ACCOUNT_NAMES["MX"]: ("Other Current Asset", "OtherCurrentAssets"),
    TAX_ACCOUNT_NAMES["US"]: ("Expense", "TaxesPaid"),
}


def main() -> None:
    auth = QboAuth(ssm=boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-2")))
    books = QuickBooksBooks(auth=auth, realm_id=REALM_ID)
    books._load_accounts()
    existing = {a.name for a in books._all_accounts.values()}
    for name, (acc_type, sub_type) in NEW_ACCOUNTS.items():
        if name in existing:
            print(f"Exists: {name}")
            continue
        body = json.dumps({"Name": name, "AccountType": acc_type, "AccountSubType": sub_type})
        created = urllib_http(
            "POST",
            f"{SANDBOX_API}/{REALM_ID}/account?minorversion={MINOR_VERSION}",
            {
                "Authorization": f"Bearer {auth.access_token()}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            body.encode(),
        )["Account"]
        print(f"Created: {name} ({acc_type}), Id {created['Id']}")


if __name__ == "__main__":
    main()
