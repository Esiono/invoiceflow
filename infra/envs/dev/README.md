# dev environment (M3)

The deployed pipeline: S3 inbox → EventBridge → Step Functions → extract Lambda → DynamoDB.

| File | What it creates |
|---|---|
| `storage.tf` | S3 inbox (private, encrypted, TLS-only, 30-day expiry, events to EventBridge); DynamoDB table |
| `lambda.tf` | Extract Lambda (Python 3.12, arm64) and its log group (14 days) |
| `iam.tf` | Three least-privilege roles: Lambda, Step Functions, EventBridge |
| `workflow.tf` | State machine (extract → route by status) and the upload rule |

Deploy: `bash scripts/deploy_dev.sh`. Try it: `uv run python scripts/try_pipeline.py`.
Remove everything: `bash scripts/deploy_dev.sh destroy`.
