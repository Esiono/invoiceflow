# dev environment (M3 + M6)

The deployed v1.0.0 stack. An upload to the S3 inbox starts a Step Functions run that extracts the
invoice, has the posting agent propose a bill, emails an approver, and, after one click, writes the
bill to the QuickBooks sandbox once. See the diagram in the [README](../../../README.md#architecture).

| File | What it creates |
|---|---|
| `versions.tf` | Terraform `>= 1.11, < 2.0`, AWS provider `~> 6.0`, and the S3 backend (bucket from `infra/bootstrap`, native lockfile, encrypted) |
| `main.tf` | The AWS provider (region, default tags) and shared locals: the `invoiceflow-dev` name, the account ID, and the extract-function and state-machine ARNs built from their names, so policies don't show fake changes |
| `variables.tf` | 11 inputs: region, owner, Lambda zip path, Bedrock models, retention days (inbox 30, logs 14), `llm_provider` (default `anthropic`, ADR-0010), SSM parameter names for the Claude API key and approval key, approver email, QuickBooks realm ID |
| `storage.tf` | S3 inbox (private, encrypted, TLS-only, 30-day expiry, events to EventBridge); DynamoDB `invoices` table (point-in-time recovery) |
| `lambda.tf` | Extract Lambda (Python 3.12, arm64, 512 MB, 120 s) and its log group |
| `approval.tf` | SES email identity for the approver; DynamoDB tables `approvals` (TTL on `expires_at`), `audit` (hash chain, point-in-time recovery) and `vendor_map` (point-in-time recovery); the Propose, Request approval and Execute Lambdas; the Approval page Lambda with its public function URL (every request carries an HMAC signature); a log group and a least-privilege role and policy for each of the four |
| `iam.tf` | Extract role and policy (S3 inbox read, `invoices` table, the Claude API key parameter, Bedrock global profiles), Step Functions role (invoke the four Lambdas the workflow calls; the approval page is reached by its URL), EventBridge role (start the state machine) |
| `workflow.tf` | The Standard state machine (extract, route, propose, wait for approval up to 7 days, execute) and the EventBridge rule and target that start a run for each new object under `inbox/` |
| `outputs.tf` | Inbox bucket, `invoices` table, state machine ARN, extract function name, approval page URL |

Totals: 5 Lambdas (extract, propose, request-approval, approval-web, execute), 4 DynamoDB tables
(invoices, approvals, audit, vendor-map), 7 IAM roles (the 5 Lambdas, Step Functions, EventBridge).
Secrets are never created here: the Claude API key, the approval HMAC key and the QuickBooks
credentials are SSM SecureStrings made by `scripts/store_*.sh`.

Deploy: `bash scripts/deploy_dev.sh`. Try the extract step: `uv run python scripts/try_pipeline.py`;
the approval flow: `uv run python scripts/try_approval.py`.
Remove everything: `bash scripts/deploy_dev.sh destroy`.
