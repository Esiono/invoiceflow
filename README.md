# InvoiceFlow

Accounts-payable automation for **US–Mexico cross-border** invoices: evaluated extraction of
Mexican CFDIs and US invoices, approval-gated agent writes, tamper-evident audit log and cost
per invoice. Built on AWS with Claude (Amazon Bedrock and the Claude API).

**Status:** M0–M1 done. M2 (Claude extraction for Mexican and US invoices) in progress. The full
README (demo, architecture, eval results, cost per run, 5-minute setup) ships with v1.0.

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
aws login --profile invoiceflow && export AWS_PROFILE=invoiceflow AWS_REGION=us-east-2
uv run python scripts/smoke_llm.py --provider both --tier haiku-4-5
```
