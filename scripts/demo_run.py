"""Run the recorded demo by itself, paced, with on-screen captions. Start your recorder first.

  uv run python scripts/demo_run.py              about 3-4 minutes
  uv run python scripts/demo_run.py --pause 4    seconds per caption (default 6)

It opens each page in Chrome at the right moment and runs try_approval.py. The one step it
leaves to you is the point of the design: a person presses Approve on the email's page.
Run scripts/demo_prep.sh first (AWS login).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import boto3

REPO = Path(__file__).resolve().parents[1]
REGION = "us-east-2"
CHROME = "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"
README = "https://github.com/Esiono/invoiceflow"
GMAIL = "https://mail.google.com/mail/u/0/#search/%22Approve+bill%22"
QBO_BILL = "https://sandbox.qbo.intuit.com/app/bill?txnId={}"
WAIT_APPROVAL_S = 600


def tf_output(name: str) -> str:
    return subprocess.run(
        ["terraform", f"-chdir={REPO / 'infra/envs/dev'}", "output", "-raw", name],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def open_tab(url: str) -> None:
    if Path(CHROME).exists():
        subprocess.Popen([CHROME, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        print(f"  open: {url}")


def caption(title: str, *lines: str, pause: float) -> None:
    print(f"\n\033[1;36m== {title} ==\033[0m")
    for line in lines:
        print(f"   {line}")
    time.sleep(pause)


def run(args: list[str]) -> None:
    print(f"\n\033[1m$ uv run python {' '.join(args)}\033[0m")
    subprocess.run(["uv", "run", "python", *args], cwd=REPO, check=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pause", type=float, default=6.0)
    pause = parser.parse_args().pause
    subprocess.run(["clear"])
    table = boto3.resource("dynamodb", region_name=REGION).Table(tf_output("invoices_table"))

    open_tab(README)
    caption(
        "InvoiceFlow",
        "US-Mexico supplier invoices -> QuickBooks bills.",
        "Claude extracts and proposes, code checks, a person approves, the bill is written once.",
        pause=pause,
    )
    caption(
        "1. Upload a Mexican CFDI to the S3 inbox",
        "EventBridge starts one Step Functions run: Extract -> Propose -> Request approval.",
        "CFDI XML is parsed exactly (no model). The agent has read-only QuickBooks tools.",
        pause=pause / 2,
    )
    run(["scripts/try_approval.py"])
    iid = (REPO / ".last_try_approval").read_text().strip()
    item = table.get_item(Key={"invoice_id": iid}, ConsistentRead=True).get("Item") or {}
    if item.get("status") != "awaiting_approval":
        print(f"\nStopped: status is {item.get('status', '?')!r}, so there is nothing to approve.")
        return 1
    caption(
        "2. The proposal",
        "Vendor and accounts chosen by the agent; the IVA line is added by code.",
        "Every proposal is checked in code before anyone is asked.",
        pause=pause,
    )

    open_tab(GMAIL)
    caption(
        "3. YOUR TURN: approve",
        "Open the email 'Approve bill: ...', click 'Review and approve', press the button.",
        "Links are HMAC-signed; opening one changes nothing; a decision is made once.",
        pause=0,
    )
    deadline = time.time() + WAIT_APPROVAL_S
    item = {}
    while time.time() < deadline:
        item = table.get_item(Key={"invoice_id": iid}).get("Item") or {}
        if item.get("status") not in ("awaiting_approval", "writing", None):
            break
        time.sleep(3)
    status = item.get("status", "?")
    if status != "written":
        print(f"\nStopped: status is {status!r}, not 'written'. Check the run in Step Functions.")
        return 1

    console = f"https://{REGION}.console.aws.amazon.com/states/home?region={REGION}"
    open_tab(f"{console}#/statemachines")  # the list: no ARN (account ID) in the address bar
    caption(
        "4. Approved: the run resumed and Execute wrote the bill",
        "It re-checked the live books and sent requestid = invoice ID, so a retry can't double it.",
        pause=pause,
    )
    open_tab(QBO_BILL.format(item["bill_id"]))
    caption(
        f"5. Bill {item['bill_id']} in QuickBooks",
        "In pesos, with QuickBooks' own exchange rate.",
        pause=pause * 1.5,
    )
    run(["scripts/try_approval.py", "--status"])
    caption(
        "6. Audit trail",
        "The proposal, the request, the decision and the write each added one event,",
        "hash-chained to the one before; the chain verifies.",
        pause=pause,
    )
    open_tab(f"{README}#eval-results")
    caption(
        "7. Evidence",
        "Every model choice came from an eval (README tables, saved results in evals/results).",
        "Next: real invoices, harder evals, and the known limitations in the README.",
        pause=pause,
    )
    print("\nDone. Stop the recording.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
