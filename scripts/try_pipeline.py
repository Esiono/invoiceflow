"""Try the deployed pipeline end to end with three uploads, then show what happened.

1. A Mexican CFDI XML   -> parsed without Claude ($0)
2. A US invoice PDF     -> extracted by Claude (Haiku 5.5, Sonnet 5.5 only if needed)
3. The same PDF again   -> recognized as a duplicate: Claude is not called or paid twice

Usage (after scripts/deploy_dev.sh): uv run python scripts/try_pipeline.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import boto3

from invoiceflow.evaluation.synthetic import generate, generate_us
from invoiceflow.handlers.extract import invoice_id

REPO = Path(__file__).resolve().parents[1]
REGION = "us-east-2"


def tf_output(name: str) -> str:
    return subprocess.run(
        ["terraform", f"-chdir={REPO / 'infra/envs/dev'}", "output", "-raw", name],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def main() -> int:
    bucket, table_name = tf_output("inbox_bucket"), tf_output("invoices_table")
    s3 = boto3.client("s3", region_name=REGION)
    table = boto3.resource("dynamodb", region_name=REGION).Table(table_name)

    started = time.time()
    run = time.strftime("%Y%m%d-%H%M%S")
    tmp = Path(tempfile.mkdtemp())
    generate(tmp / "mx", n=1, seed=11)
    generate_us(tmp / "us", n=1, seed=11)
    uploads = [
        ("Mexican CFDI XML", tmp / "mx" / "syn-0000.xml", f"inbox/try-{run}/mx-0000.xml"),
        ("US invoice PDF", tmp / "us" / "us-0000.pdf", f"inbox/try-{run}/us-0000.pdf"),
        ("Same US PDF again", tmp / "us" / "us-0000.pdf", f"inbox/try-{run}/us-0000.pdf"),
    ]

    ids = []
    for label, path, key in uploads:
        etag = s3.put_object(Bucket=bucket, Key=key, Body=path.read_bytes())["ETag"].strip('"')
        ids.append((label, invoice_id(key, etag)))
        print(f"Uploaded {label}: s3://{bucket}/{key}")
        time.sleep(3)  # let the first PDF upload be claimed before its duplicate arrives

    print("\nWaiting for the pipeline (usually under 20 seconds)...")
    deadline = time.time() + 120
    items: dict[str, dict] = {}
    while time.time() < deadline:
        for _, iid in ids:
            item = table.get_item(Key={"invoice_id": iid}).get("Item")
            if item and item["status"] != "processing":
                items[iid] = item
        if len(items) == len({iid for _, iid in ids}):
            break
        time.sleep(3)

    print(f"\n{'Upload':<20} {'Status':<13} {'Model':<17} {'Cost USD':<10} Issues")
    for label, iid in ids:
        item = items.get(iid)
        if item is None:
            print(f"{label:<20} not finished: check the Step Functions console")
            continue
        print(
            f"{label:<20} {item['status']:<13} {item.get('model', ''):<17} "
            f"{item.get('cost_usd', '0'):<10} {', '.join(item.get('issues', [])) or '-'}"
        )
    # Proof from the workflow itself: each upload started one run; read what each run returned.
    sfn = boto3.client("stepfunctions", region_name=REGION)
    runs = sfn.list_executions(stateMachineArn=tf_output("state_machine_arn"), maxResults=10)
    mine = [r for r in runs["executions"] if r["startDate"].timestamp() >= started - 5]
    print(f"\nWorkflow runs for these uploads: {len(mine)}")
    claude_calls = 0
    for r in sorted(mine, key=lambda r: r["startDate"]):
        detail = sfn.describe_execution(executionArn=r["executionArn"])
        out = json.loads(detail.get("output") or "{}")
        if out.get("model", "").startswith("claude"):
            claude_calls += 1
        print(
            f"  {r['status']:<10} status={out.get('status', '?'):<10} "
            f"model={out.get('model') or '-':<17} duplicate={out.get('duplicate', False)}"
        )
    print(f"Claude calls paid: {claude_calls} (2 PDF uploads, 1 extraction)")
    return 0 if len(items) == len({iid for _, iid in ids}) else 1


if __name__ == "__main__":
    sys.exit(main())
