"""Try M6 end to end: one Mexican invoice from a sandbox vendor -> approval email -> bill.

  uv run python scripts/try_approval.py            upload a new invoice, wait for the email
  uv run python scripts/try_approval.py --status   after you click: show the result and audit

The invoice is a CFDI XML (parsed for $0); only the agent calls Claude (about $0.001).
The vendor "Transportes del Norte" must exist (scripts/qbo_setup_mxn.py).
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import time
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import boto3

from invoiceflow.audit.chain import AuditLog
from invoiceflow.evaluation.synthetic import to_cfdi_xml
from invoiceflow.extraction.schema import Invoice, LineItem
from invoiceflow.handlers.extract import invoice_id

REPO = Path(__file__).resolve().parents[1]
REGION = "us-east-2"
LAST = REPO / ".last_try_approval"  # git-ignored: remembers the invoice ID between the two runs


def tf_output(name: str) -> str:
    return subprocess.run(
        ["terraform", f"-chdir={REPO / 'infra/envs/dev'}", "output", "-raw", name],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def demo_invoice() -> Invoice:
    amount = Decimal(random.randrange(150_000, 900_000)) / 100
    tax = (amount * Decimal("0.16")).quantize(Decimal("0.01"))
    item = LineItem(
        description="Flete Mexicali-Calexico, caja seca 53 pies",
        quantity=Decimal(1),
        unit_price=amount,
        amount=amount,
    )
    return Invoice(
        country="MX",
        uuid=str(uuid.uuid4()).upper(),
        issuer_tax_id="TNO150101AB1",
        issuer_name="Transportes del Norte",
        receiver_tax_id="XEXX010101000",
        receiver_name="Border Imports LLC",
        issue_date=date.today(),
        currency="MXN",
        subtotal=amount,
        tax_total=tax,
        total=amount + tax,
        line_items=[item],
    )


def show(table, iid: str) -> None:
    item = table.get_item(Key={"invoice_id": iid}).get("Item") or {}
    proposal = json.loads(item.get("proposal", "{}"))
    print(f"Invoice {iid}: status={item.get('status', '?')} bill_id={item.get('bill_id', '-')}")
    if proposal:
        lines = ", ".join(f"{x['account_name']} {x['amount']}" for x in proposal["lines"])
        print(
            f"  vendor={proposal['vendor_name']} total={proposal['total']} "
            f"{proposal['currency']} lines=[{lines}]"
        )
        print(
            f"  issues={proposal['issues'] or '-'} agent cost=${proposal['cost_usd']} "
            f"prompt={proposal.get('prompt') or 'v1 (before versions were recorded)'}"
        )
        print(f"  agent's reason: {proposal.get('reason') or '-'}")
        print(f"  tools used: {' -> '.join(proposal.get('tool_calls', [])) or '-'}")


def main() -> int:
    ddb = boto3.resource("dynamodb", region_name=REGION)
    table = ddb.Table(tf_output("invoices_table"))
    if "--status" in sys.argv:
        iid = LAST.read_text().strip()
        show(table, iid)
        audit = AuditLog(ddb.Table(table.name.replace("-invoices", "-audit")))
        events = [e["event"] for e in audit._events(iid)]
        result = audit.verify(iid)
        print(f"  audit: {' -> '.join(events)}  (chain {'OK' if result.ok else 'BROKEN'})")
        return 0

    s3 = boto3.client("s3", region_name=REGION)
    bucket = tf_output("inbox_bucket")
    key = f"inbox/try-approval-{time.strftime('%Y%m%d-%H%M%S')}.xml"
    etag = s3.put_object(Bucket=bucket, Key=key, Body=to_cfdi_xml(demo_invoice()))["ETag"]
    iid = invoice_id(key, etag.strip('"'))
    LAST.write_text(iid)
    print(f"Uploaded to the S3 inbox: {key}\nWaiting for extract and propose (under a minute)...")
    deadline = time.time() + 120
    while time.time() < deadline:
        item = table.get_item(Key={"invoice_id": iid}).get("Item") or {}
        if item.get("status") not in (None, "processing", "extracted"):
            break
        time.sleep(3)
    show(table, iid)
    if item.get("status") == "awaiting_approval":
        print("\nCheck your email: open the link, then press the button on the page.")
        print("Then run: uv run python scripts/try_approval.py --status")
    return 0


if __name__ == "__main__":
    sys.exit(main())
