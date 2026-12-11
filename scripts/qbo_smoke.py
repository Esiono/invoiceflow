"""Check that we can read the QuickBooks sandbox: refresh token -> access token -> two queries.

Prints the company name and how many vendors and expense accounts it has. Reads only.
If Intuit returns a new refresh token, it is saved back to SSM, so the next run still works.
Usage: uv run python scripts/qbo_smoke.py
"""

from __future__ import annotations

import base64
import json
import os
import urllib.parse
import urllib.request

import boto3

REGION = os.environ.get("AWS_REGION", "us-east-2")
PREFIX = "/invoiceflow/dev/qbo"
REALM_ID = os.environ.get("QBO_REALM_ID", "9341458877179775")  # sandbox Company ID, not secret
TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
API = "https://sandbox-quickbooks.api.intuit.com/v3/company"
MINOR_VERSION = "75"


def get(ssm, name: str) -> str:
    return ssm.get_parameter(Name=f"{PREFIX}/{name}", WithDecryption=True)["Parameter"]["Value"]


def refresh(ssm) -> str:
    client_id, secret = get(ssm, "client-id"), get(ssm, "client-secret")
    old = get(ssm, "refresh-token")
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": old}).encode()
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        headers={
            "Authorization": f"Basic {basic}",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        tokens = json.load(resp)
    if tokens.get("refresh_token") and tokens["refresh_token"] != old:
        ssm.put_parameter(
            Name=f"{PREFIX}/refresh-token",
            Value=tokens["refresh_token"],
            Type="SecureString",
            Overwrite=True,
        )
        print("Intuit issued a new refresh token; saved to SSM.")
    return tokens["access_token"]


def query(access_token: str, sql: str) -> dict:
    params = urllib.parse.urlencode({"query": sql, "minorversion": MINOR_VERSION})
    req = urllib.request.Request(
        f"{API}/{REALM_ID}/query?{params}",
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["QueryResponse"]


def main() -> None:
    ssm = boto3.client("ssm", region_name=REGION)
    token = refresh(ssm)
    company = query(token, "select CompanyName from CompanyInfo")["CompanyInfo"][0]["CompanyName"]
    vendors = query(token, "select count(*) from Vendor")["totalCount"]
    accounts = query(token, "select count(*) from Account where AccountType = 'Expense'")
    print(f"Company: {company} (sandbox {REALM_ID})")
    print(f"Vendors: {vendors}")
    print(f"Expense accounts: {accounts['totalCount']}")


if __name__ == "__main__":
    main()
