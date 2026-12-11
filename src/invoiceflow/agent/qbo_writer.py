"""The only code that writes to QuickBooks: create one bill from an approved proposal.

Safety (ADR-0013 §4):
- `requestid` = the invoice ID. QuickBooks replays the first result for a repeated request ID
  instead of creating a second bill, so a retried Lambda or a double click is harmless.
- The CFDI UUID goes into PrivateNote ("CFDI <uuid>"): DocNumber holds 21 characters at most.
- Called only by the executor, after a person approved. The agent's interface has no write path.
"""

from __future__ import annotations

import json
import re
from typing import Any

from invoiceflow.agent.proposal import Proposal
from invoiceflow.agent.qbo import MINOR_VERSION, SANDBOX_API, Http, QboAuth, urllib_http

_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{1,50}$")  # Intuit: unique per company, 50 chars max


def bill_payload(p: Proposal) -> dict[str, Any]:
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
    url = f"{api}/{realm_id}/bill?minorversion={MINOR_VERSION}&requestid={request_id}"
    headers = {
        "Authorization": f"Bearer {auth.access_token()}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    return http("POST", url, headers, json.dumps(bill_payload(p)).encode())["Bill"]["Id"]
