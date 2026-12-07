# InvoiceFlow

Accounts-payable automation: evaluated invoice extraction, approval-gated agent writes,
tamper-evident audit log and cost per invoice. Built on AWS with Claude on Amazon Bedrock.

**Status:** M1 done (eval set + baseline), M2 (Claude extraction) next. The full README (demo, architecture, eval results,
cost per run, 5-minute setup) ships with v1.0.

- Planned architecture and milestones: [docs/architecture.md](docs/architecture.md)
- Decisions: [docs/adr/](docs/adr/)
- How each milestone works: [docs/walkthrough/](docs/walkthrough/)
- Eval results: [evals/](evals/) (regex baseline: 99.2% of text PDFs fully correct on header fields, 0% on scans)

## Quick start (Milestone 0)

```bash
uv sync
uv run pytest -q
uv run python evals/run_eval.py --generate 120   # eval: XML oracle vs regex baseline
aws login --profile invoiceflow && export AWS_PROFILE=invoiceflow AWS_REGION=us-east-2
uv run python scripts/smoke_llm.py --provider both --tier haiku
```
