# CLAUDE.md

## Project
InvoiceFlow: invoices in (PDF, CFDI XML) -> evaluated extraction -> agent proposes a bill ->
human approves -> idempotent write to QuickBooks sandbox -> hash-chained audit. AWS serverless, Terraform.
Plan and milestones: docs/architecture.md. Decisions: docs/adr/.

## Conventions
- Python 3.12 with uv. Done means: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q`.
- Terraform: `terraform fmt -recursive` and `terraform validate` in each stack.
- Model IDs only in `src/invoiceflow/llm/client.py`; prices only in `src/invoiceflow/llm/pricing.py`.
- Every LLM call goes through `invoiceflow.llm.client.complete`.
- A model choice or prompt change needs an eval run before and after (`evals/`).
- Each change says why in its PR. New dependencies need a stated reason.
- Each milestone gets a walkthrough in `docs/walkthrough/` and each decision an ADR.

## Secrets and private data (enforced, not just described)
- Secrets live in SSM Parameter Store (SecureString) and are read at runtime; none in code.
- Blocked by tooling: GitHub secret scanning with push protection; gitleaks in pre-commit and CI;
  `.claude/settings.json` denies reading `.env*`, `terraform.tfvars`, Terraform state and `data/private/`.
- `data/private/` (real invoices), `*.tfvars` and state are git-ignored.

## Commits
- Conventional Commits: `type(scope): subject`, scope optional; subject 72 characters or fewer.
- The body says why. One purpose per commit.
- No `Claude-Session` lines and no chat or session links in commits or pull request descriptions.
  `Co-Authored-By` lines stay.
- Never rewrite history, force-push `main` or move a released tag without Eduardo's explicit approval.
