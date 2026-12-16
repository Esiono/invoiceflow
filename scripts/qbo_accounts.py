"""List the expense accounts the agent can choose in the QuickBooks sandbox. Reads only.
Usage: uv run python scripts/qbo_accounts.py
"""

import os

import boto3

from invoiceflow.agent.qbo import QboAuth, QuickBooksBooks

auth = QboAuth(ssm=boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "us-east-2")))
books = QuickBooksBooks(auth=auth, realm_id=os.environ.get("QBO_REALM_ID", "9341458877179775"))
for account in sorted(books.expense_accounts(), key=lambda a: a.name):
    print(f"{account.id:>4}  {account.name}")
