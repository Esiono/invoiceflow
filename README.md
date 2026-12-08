# InvoiceFlow

Accounts-payable automation for **US–Mexico cross-border** invoices: evaluated extraction of
Mexican CFDIs and US invoices, approval-gated agent writes, tamper-evident audit log and cost
per invoice. Built on AWS with Claude (Amazon Bedrock and the Claude API).

**Status:** M0–M3 done (v0.1.0). Claude extraction for Mexican and US invoices, chosen by eval:
Haiku 5.5 with a Sonnet 5.5 fallback got 160 of 160 invoices fully right (clean and scanned, both
countries) at about $0.00055 per invoice, about 1/18 of Sonnet alone
([ADR-0008](docs/adr/0008-default-model-haiku-with-sonnet-fallback.md)).
M3 (v0.1.0): the pipeline runs on AWS. Upload to S3, then EventBridge, Step Functions and a Lambda
(XML parser or Claude: the Claude API for now, Bedrock as a switch; [ADR-0010](docs/adr/0010-claude-api-while-bedrock-blocks-claude-5.md)) write the result to DynamoDB.
Duplicates are never paid twice ([ADR-0009](docs/adr/0009-m3-pipeline-design.md)).
First run: a Mexican CFDI XML extracted for $0, a US invoice PDF for $0.00049.

- Planned architecture and milestones: [docs/architecture.md](docs/architecture.md)
- Decisions: [docs/adr/](docs/adr/)
- How each milestone works: [docs/walkthrough/](docs/walkthrough/)
- Eval results: [evals/](evals/)
- Interview pack (record, learn-from-zero guide, Q&A): [docs/interview/](docs/interview/README.md)

## What it handles
| | Mexico (CFDI) | United States |
|---|---|---|
| Ground truth | CFDI XML (legal record), parsed without an LLM | No legal file: the PDF is read by Claude |
| Seller tax ID | RFC | EIN (12-3456789) |
| Numeric dates | DD/MM/YYYY | MM/DD/YYYY |
| Tax | IVA 16% (8% border region) | State sales tax, or tax-exempt |
| Cross-border buyer | US buyer appears as RFC XEXX010101000 | Mexican buyer printed with its RFC |

## Quick start
```bash
uv sync
uv run pytest -q
uv run python evals/run_eval.py --generate 120   # free eval: oracle vs regex, 4 datasets
bash scripts/aws_login.sh                        # temporary AWS credentials
bash scripts/deploy_dev.sh                       # build the Lambda, terraform apply
uv run python scripts/try_pipeline.py            # upload 3 files, see the results
```
