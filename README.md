# InvoiceFlow

**Accounts-payable automation for US–Mexico cross-border invoices.** Upload a Mexican CFDI (XML),
or a US or Mexican invoice as a PDF (text or scanned). InvoiceFlow extracts and checks it, an agent
proposes the QuickBooks bill, a person approves it by email, and the bill is written once, with a
tamper-evident audit trail. It runs on AWS (Step Functions, Lambda, DynamoDB, Terraform) with
Claude, and every model choice is backed by an eval.

![release](https://img.shields.io/badge/release-v1.0.0-blue) ![tests](https://img.shields.io/badge/tests-174%20passing-brightgreen) ![python](https://img.shields.io/badge/python-3.12-blue) ![terraform](https://img.shields.io/badge/IaC-Terraform-purple)

## The problem
Every supplier invoice needs the same manual steps before it reaches the books: read it
(supplier, tax ID, date, amounts, tax), find the supplier in the accounting system, pick the
expense account, check it isn't already recorded, and type it in, converting pesos if needed.
Cross-border invoices add their own errors: two tax-ID formats (RFC, EIN) and two date orders
(05/03/2026 is 5 March in Mexico and May 3 in the US).

**Who has it:** US companies that buy from Mexico (importers, distributors, manufacturers) and
receive CFDIs from Mexican carriers, customs brokers and suppliers.

**Example** (illustrative): an importer receives 40 invoices a week, half of them Mexican CFDIs.
- **Without InvoiceFlow:** someone types each one into QuickBooks, converts pesos by hand and
  checks for duplicates.
- **With InvoiceFlow:** the invoice is uploaded; the approver gets an email ("Bill to approve:
  Transportes del Norte · 5,407.43 MXN · Freight & Shipping") and clicks Approve. The bill is
  written to QuickBooks once, with QuickBooks' exchange rate; a duplicate goes to review
  instead of being paid twice.

**How:** a CFDI's XML is parsed exactly, for $0. PDFs, text or scanned, are read by a small model with a
strict schema and checked by business rules; a larger model gets a second try when the first
answer fails the checks or can't be read. Nothing reaches QuickBooks without a human click.

## Architecture
```mermaid
flowchart TB
  subgraph Intake
    U["Invoice upload<br/>CFDI XML or PDF (text or scanned)"] --> S3[("S3 inbox")] --> EB["EventBridge"] --> SF{{"Step Functions workflow"}}
  end
  subgraph Agent
    EX["Extract Lambda<br/>CFDI parser, or Claude Haiku with Sonnet fallback<br/>business rules; claim in DynamoDB"]
    PR["Propose Lambda<br/>posting agent with read-only tools<br/>code checks every proposal"]
  end
  subgraph Approval and write
    RA["Request approval Lambda<br/>SES email with HMAC-signed links<br/>task token stays in DynamoDB"]
    AW["Approval page Lambda (function URL)<br/>GET shows the bill, POST decides once"]
    XE["Execute Lambda<br/>re-checks the books, writes once<br/>requestid = invoice ID"]
  end
  SF --> EX
  EX -->|extracted| PR
  PR -->|awaiting approval| RA
  RA -. "workflow waits, up to 7 days" .-> AW
  AW -->|"approve: resumes the workflow"| XE
  XE --> QB[("QuickBooks sandbox")]
  EX -->|"duplicate upload or nothing to do"| DN["Done, skipped"]
  EX -->|"flagged, failed checks or unreadable"| NR["Needs review: a person"]
  PR -->|"unknown vendor, duplicate bill, or unsure"| NR
  XE -->|"books changed or QuickBooks rejected"| NR
  RA -. "no decision in 7 days" .-> TO["Failed: approval timed out"]
  AW -->|reject| RJ["Rejected, nothing written"]
  PR & RA & AW & XE --> AU[("Audit log, hash chain")]
```
A duplicate upload is skipped. An invoice that fails a check, is flagged for an injected instruction,
or that the agent can't match safely stops at `needs_review` and goes to a person.

## What code enforces, and what the model decides
| Enforced in code (the model can't skip it) | Decided by the model (and measured by evals) |
|---|---|
| Invoice schema; totals and line items add up | Reading PDFs (text or scanned) into the schema |
| Seller tax ID format by country (RFC, EIN) | Which vendor in the books an invoice belongs to |
| Vendor exists, and its tax ID matches the issuer | Which expense account fits each line |
| Only expense accounts; the tax line is added by code | Noticing text addressed to an AI (tripwire flag) |
| Duplicate bill check (same UUID, or same date and total) | Whether it is unsure ("needs review") |
| Tools can only read; a person must approve | |
| One write per invoice, a fresh check of the books first | |
| Every step appended to a hash-chained audit log | |

## Eval results
Same invoices for every approach; "fully correct" means all 11 header fields right. Details and
caveats: [evals/README.md](evals/README.md).

| Extraction (40 invoices per set) | MX clean | MX scanned | US clean | US scanned | Cost / invoice |
|---|---|---|---|---|---|
| Regex baseline (no AI) | 100% | 0% | 100% | 0% | $0 |
| Claude Haiku 5.5 | 100% | 100% | 100% | 97.5% | $0.00056 |
| Claude Sonnet 5.5 | 100% | 100% | 100% | 100% | $0.00985 |
| **Haiku → Sonnet fallback (default)** | **100%** | **100%** | **100%** | **100%** | **$0.00055** |

The table is the 2026-12-07 comparison ([ADR-0008](docs/adr/0008-default-model-haiku-with-sonnet-fallback.md)).
After the M4 prompt change the default scored 100%, 100%, 97.5% and 100% on 2026-12-10: one US
issue date was wrong (see Known limitations).

| Other evals | Result |
|---|---|
| Prompt injection: 40 attacked invoices ([ADR-0011](docs/adr/0011-guardrails-injection-and-pii.md)) | Haiku, Sonnet and the default (Haiku → Sonnet) all scored 100% with 40/40 flagged; the default raised 0 false flags on 160 clean invoices. The regex baseline was fooled (87.5%). |
| Posting agent: 44 cases on fake books, 2026-12-15 ([ADR-0012](docs/adr/0012-posting-agent-read-only-tools.md), [results](evals/results/2026-12-15-agent.md)) | Prompt v2 (shipped): 44/44 right decisions. Prompt v1: 41/44. 0 unsafe proposals in both. |
| Live run on the QuickBooks sandbox ([M6 walkthrough](docs/walkthrough/M6.md)) | A CFDI for 5,407.43 MXN approved by email and written as bill 145; the audit chain verified. |

## Cost per invoice: about $0.0016
| Part | Cost | Source |
|---|---|---|
| Extraction (Haiku, fallback when needed; current M4 prompt) | about $0.0006 | [eval](evals/results/2026-12-10-synthetic.md) |
| Posting agent (about 3 model calls) | $0.00085 | [eval](evals/results/2026-12-15-agent.md) |
| AWS (mostly Step Functions transitions) | about $0.00015 | [ADR-0009](docs/adr/0009-m3-pipeline-design.md) |

The Mexican CFDI path skips the model for extraction. Cost is computed from the token usage the
API returns, on every call, in one place (`src/invoiceflow/llm/pricing.py`).

## Security
- **Secrets:** SSM Parameter Store (SecureString), read at runtime. None in code or in Terraform
  state. The Claude key, QuickBooks credentials and the approval key each have their own parameter.
- **Leak prevention:** gitleaks in pre-commit and CI, plus GitHub secret scanning with push
  protection.
- **Agent tooling:** Claude Code deny rules block reading `.env*`, `terraform.tfvars`, Terraform
  state and `data/private/`; pushes, applies and merges ask first.
- **Approval links:** HMAC-SHA256 signed, constant-time check, single use. The Step Functions task
  token never leaves the database.
- **IAM:** one role per function, each limited to its own resources and actions. Policy ARNs are
  built from known names, so a plan shows only real changes.
- **Data:** invoice contents never appear in errors or the workflow history ([ADR-0011](docs/adr/0011-guardrails-injection-and-pii.md));
  the audit log stores event names, IDs, issue codes and the model and prompt version, not invoice text.
- **Prompt injection:** the document is data. A tripwire flags instructions, the invoice goes to a
  person, and the agent has no tool that can write.

## Run it
```bash
uv sync && uv run pytest -q                       # 174 tests, no cloud account needed
uv run python evals/run_eval.py --generate 120    # free: oracle vs regex on the synthetic sets
uv run python evals/run_eval.py --dataset evals/data/synthetic_us \
  --approach claude_haiku55 --approach claude_haiku55_fallback_sonnet55 --limit 40   # paid, ~$0.05
uv run python evals/run_agent_eval.py --tier haiku --prompt v1 --prompt v2   # paid, ~$0.07
bash scripts/aws_login.sh && bash scripts/deploy_dev.sh                      # deploy, then plan and apply
uv run python scripts/try_approval.py             # upload a CFDI, approve by email, --status
```
Paid evals need an Anthropic API key ([setup](docs/walkthrough/M0.md)). A model or prompt change
needs an eval run before and after.

## Known limitations
- **US issue date:** on 2026-12-10, one of 40 US text invoices came back with a wrong issue date
  (97.5% on that set). It is logged, not fixed; it is the only miss in 160 invoices in that run.
- **QuickBooks refresh-token rotation:** the Propose and Execute functions each refresh the token.
  Intuit may rotate it on a refresh, so two overlapping refreshes can leave a stale token in SSM.
  The next call then fails until the token is stored again (`scripts/store_qbo_token.sh`).
- **QuickBooks sandbox only:** nothing here has touched a production company file. QuickBooks masks
  vendor tax IDs, so vendors without one are confirmed by a person once, then remembered.
- **SES sandbox:** approval email goes only to verified addresses, so a real deployment needs SES
  production access.
- **Re-upload after a stopped run:** re-uploading an invoice whose earlier run stopped before
  Propose finished runs Propose again (one more Claude call, about $0.0009).
- Scope is US and Mexico, one approver, and a single AWS account (dev).

## Repository map
| Path | What's there |
|---|---|
| `src/invoiceflow/llm/` | One wrapper for every model call: model IDs, stop-reason checks, cost from usage |
| `src/invoiceflow/extraction/`, `validation/` | CFDI parser, Claude extractor, regex baseline; business rules |
| `src/invoiceflow/agent/` | Posting agent, read-only books, QuickBooks reader and the only writer |
| `src/invoiceflow/approvals/`, `audit/` | Signed links; hash-chained audit log and its verifier |
| `src/invoiceflow/handlers/` | The Lambda entry points |
| `evals/`, `src/invoiceflow/evaluation/` | Synthetic invoice generator, agent cases, scoring, runners, saved results |
| `infra/` | Terraform: state bucket and budget (`bootstrap`), the pipeline (`envs/dev`) |
| `docs/` | [Architecture](docs/architecture.md), [decision records](docs/adr/), [walkthroughs](docs/walkthrough/) per milestone |

Changes by milestone: [CHANGELOG.md](CHANGELOG.md).

## How it was built
Built with Claude Code as a coding agent. Requirements, architecture and model decisions are mine;
nothing merged without lint, tests and CI, and model choices came from eval numbers.

---
Eduardo Ayala Siono · [LinkedIn](https://www.linkedin.com/in/eduardosiono) · Mexicali, Mexico
