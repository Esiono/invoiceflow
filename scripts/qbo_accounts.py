"""List the expense accounts the agent can choose in the QuickBooks sandbox. Reads only.
Usage: QBO_REALM_ID=<sandbox company ID> uv run python scripts/qbo_accounts.py
"""

import os

import boto3

from invoiceflow.agent.qbo import QboAuth, QuickBooksBooks, require_realm_id

auth = QboAuth(ssm=boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-2")))
books = QuickBooksBooks(auth=auth, realm_id=require_realm_id())
for account in sorted(books.expense_accounts(), key=lambda a: a.name):
    print(f"{account.id:>4}  {account.name}")
