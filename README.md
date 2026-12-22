# InvoiceFlow

**Accounts-payable automation for US–Mexico cross-border invoices.** Upload a Mexican CFDI (XML),
or a US or Mexican invoice as a PDF (text or scanned). InvoiceFlow extracts and checks it, an agent
proposes the QuickBooks bill, a person approves it by email, and the bill is written once, with a
hash-chained audit log. It runs on AWS (Step Functions, Lambda, DynamoDB, Terraform) with
Claude, and every model choice is backed by an eval.

[![ci](https://github.com/Esiono/invoiceflow/actions/workflows/ci.yml/badge.svg)](https://github.com/Esiono/invoiceflow/actions/workflows/ci.yml) ![release](https://img.shields.io/github/v/release/Esiono/invoiceflow) ![python](https://img.shields.io/badge/python-3.12-blue) ![terraform](https://img.shields.io/badge/IaC-Terraform-purple)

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
- **With InvoiceFlow:** the invoice is uploaded; the approver gets an email (subject: "Approve bill:
  Transportes del Norte 5,407.43 MXN") listing each line with its account, clicks "Review and
  approve" and presses Approve on the page that opens. The bill is
  written to QuickBooks once, with QuickBooks' exchange rate; a duplicate goes to review
  instead of being paid twice.

**How:** a CFDI's XML is parsed exactly, for $0. PDFs, text or scanned, are read by a small model with a
strict schema and checked by business rules; a larger model gets a second try when the first
answer fails the checks or can't be read. Nothing reaches QuickBooks without a human click.

## Architecture
![InvoiceFlow architecture: an uploaded invoice is extracted, an agent proposes a bill, code checks it, a person approves or rejects it by email, and an approved bill is re-checked and written once to QuickBooks. Failed checks go to review.](docs/images/architecture.svg)

| Step in the diagram | What runs it |
|---|---|
| Invoice uploaded | S3 inbox; an EventBridge rule starts one Step Functions run per upload |
| Extract | Lambda. CFDI XML: exact parse, no model. PDF: Claude Haiku, then Sonnet if the checks fail or it can't be read |
| Agent proposes bill, Code checks bill | One Lambda. The agent has read-only QuickBooks tools; code checks every proposal |
| Approval email | Lambda and SES, with HMAC-signed links; the Step Functions run waits up to 7 days |
| Person decides | Approval page (a Lambda function URL); opening a link changes nothing, and the button decides once |
| Write once | Lambda. Re-checks the live books, then writes with `requestid` = invoice ID |
| Needs review | SNS alert email with IDs only |

Where a run can stop:

| Stops at | When |
|---|---|
| Done, skipped | Duplicate upload or nothing to do |
| Needs review (a person) | Failed checks or unreadable, flagged for injected instructions, unknown vendor, duplicate bill or agent unsure, books changed or QuickBooks rejected |
| Rejected | The approver clicks Reject; nothing is written |
| Failed at Extract (`ExtractFailed`) | An error in the Extract step after its retries |
| Failed at Request approval (`ApprovalFailed`) | An error while emailing the approver or waiting |
| Failed: timed out (`ApprovalTimedOut`) | No decision in 7 days |
| Stopped at Propose or Execute | An error after the retries; the run stays at that step so it can be redriven |

Needs review, failures and timeouts email the alerts topic (the approver's address).

The hash-chained audit log in DynamoDB records these events: `proposed`, `approval_requested`,
`approved`, `rejected`, `resume_failed`, `approval_expired`, `recheck_failed`, `written` and
`write_rejected`. A failed step and an approval left unanswered for 7 days are not logged.

## What code enforces, and what the model decides
| Enforced in code (the model can't skip it) | Decided by the model (and measured by evals) |
|---|---|
| Invoice schema; totals and line items add up | Reading PDFs (text or scanned) into the schema |
| Seller tax ID format by country (RFC, EIN) | Which vendor in the books an invoice belongs to |
| Vendor exists, and its tax ID matches the issuer | Which expense account fits each line |
| Only expense accounts; the tax line is added by code | Noticing text addressed to an AI in a PDF (tripwire flag) |
| Line amounts match the invoice line by line; MX or US issuer, known currency | |
| Duplicate bill check (same UUID, or same date and total) | Whether it is unsure (`needs_review`) |
| Tools can only read; a person must approve | |
| One write per invoice, a fresh check of the books first | |
| Proposal, decision and write outcome logged in a hash-chained audit log | |

## Eval results
All results below are on synthetic invoices made by this repo's generator (three layouts per
country; "scanned" means image-only pages with rotation, noise and blur). No real-invoice results
are published. Same invoices for every approach; "fully correct" means all 11 header fields right.
Details and caveats: [evals/README.md](evals/README.md).

| Extraction (synthetic, 40 invoices per set, one run) | MX clean | MX scanned | US clean | US scanned | Cost / invoice |
|---|---|---|---|---|---|
| Regex baseline (no AI) | 100% | 0% | 100% | 0% | $0 |
| Claude Haiku 5.5 | 100% | 100% | 100% | 97.5% | $0.00056 |
| Claude Sonnet 5.5 | 100% | 100% | 100% | 100% | $0.00984 |
| **Haiku → Sonnet fallback (default)** | **100%** | **100%** | **100%** | **100%** | **$0.00055** |

The table is the 2026-12-07 comparison ([ADR-0008](docs/adr/0008-default-model-haiku-with-sonnet-fallback.md)).
After the M4 prompt change the default scored 100%, 100%, 97.5% and 100% on 2026-12-10: one US
issue date was wrong (see Known limitations). In the 2026-12-07 run the fallback fired 0 times in
160 invoices, so the gap between Haiku alone (97.5%) and the default (100%) on US scanned is
run-to-run variation, not the fallback at work (ADR-0008).
The latest run of the default ([2026-12-21](evals/results/2026-12-21-synthetic.md)) scored 100% on
all four sets with 0 fallbacks.

| Other evals | Result |
|---|---|
| Prompt injection: 40 attacked invoices ([ADR-0011](docs/adr/0011-guardrails-injection-and-pii.md)) | Haiku, Sonnet and the default (Haiku → Sonnet) all scored 100% with 40/40 flagged; the default raised 0 false flags on 160 clean invoices. The regex baseline was fooled (87.5%). |
| Posting agent: 44 cases on fake books, 2026-12-15 ([ADR-0012](docs/adr/0012-posting-agent-read-only-tools.md), [results](evals/results/2026-12-15-agent.md)) | Prompt v2 (shipped): 44/44 right decisions. Prompt v1: 41/44. 0 unsafe proposals in both. One run. Fake books with 12 vendors. The four `no_tax_id` cases were added together with prompt v2, so they are not a held-out test. |
| Live run on the QuickBooks sandbox ([M6 walkthrough](docs/walkthrough/M6.md)) | A synthetic CFDI (made by `scripts/try_approval.py`) for 5,407.43 MXN was approved by email and written as bill 145; the audit chain verified. That workflow run had failed at Execute, so after the fixes the write was made by invoking the Execute function directly. No end-to-end run is recorded in this repository yet. |

## Cost per invoice: about $0.0016 (AWS part estimated)
| Part | Cost | Source |
|---|---|---|
| Extraction (Haiku, fallback when needed; current M4 prompt) | about $0.0006 | [eval](evals/results/2026-12-10-synthetic.md) |
| Posting agent (about 3 model calls) | $0.00085 | [eval](evals/results/2026-12-15-agent.md) |
| AWS (mostly Step Functions transitions) | about $0.00015 (an estimate from list prices for the M3 pipeline, not measured) | [ADR-0009](docs/adr/0009-m3-pipeline-design.md) |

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
  built from known names, so a plan shows only real changes. The extract role keeps its Bedrock
  grants while the Claude API is the default (ADR-0010). The four M6 roles can decrypt SecureStrings,
  only through SSM; only Propose and Execute can also use `kms:Encrypt` (again only through SSM),
  because they save the rotated QuickBooks refresh token (`infra/envs/dev/approval.tf`).
- **Data:** invoice contents never appear in errors or the workflow history ([ADR-0011](docs/adr/0011-guardrails-injection-and-pii.md));
  the audit log stores event names, IDs, issue codes and the model and prompt version, not invoice text.
- **Prompt injection:** the document is data. For PDFs, a tripwire flags text addressed to an AI
  and the invoice goes to a person. CFDI XML is parsed without a model and is not checked for such
  text, so its line descriptions reach the agent; the agent's tools can only read, code checks its
  proposal, and a person approves.

## Run it
```bash
uv sync && uv run pytest -q                       # no cloud account needed
uv run python evals/run_eval.py --generate 120    # free: oracle vs regex on the synthetic sets
uv run python evals/run_eval.py --dataset evals/data/synthetic_us \
  --approach claude_haiku55 --approach claude_haiku55_fallback_sonnet55 --limit 40   # paid, ~$0.05
uv run python evals/run_agent_eval.py --tier haiku --prompt v1 --prompt v2   # paid, ~$0.07
bash scripts/aws_login.sh && bash scripts/deploy_dev.sh                      # deploy, then plan and apply
uv run python scripts/try_approval.py             # upload a CFDI, approve by email, --status
```
Step-by-step setup for the cloud pieces: [docs/setup.md](docs/setup.md).
Paid evals need an Anthropic API key ([setup](docs/walkthrough/M0.md)). A model or prompt change
needs an eval run before and after.

## Known limitations
- **US issue date:** on 2026-12-10, one of 40 US text invoices came back with a wrong issue date
  (97.5% on that set). It is logged, not fixed; it is the only miss in 160 invoices in that run.
- **Audit chain:** it detects edited or reordered events, but not a rewritten chain or a deleted last
  event, because the hashes are not keyed or anchored outside DynamoDB, and every M6 function role
  can write to the audit table.
- **QuickBooks refresh-token rotation:** the Propose and Execute functions each refresh the token.
  Intuit may rotate it on a refresh, so two overlapping refreshes can leave a stale token in SSM.
  The next call then fails until the token is stored again (`scripts/store_qbo_token.sh`).
- **QuickBooks sandbox only:** nothing here has touched a production company file. QuickBooks masks
  vendor tax IDs, so vendors without one are confirmed by a person once, then remembered.
- **Re-upload after a failed approval:** an invoice whose approval email failed, or whose approval
  expired or went unanswered, is skipped if the same file is uploaded again under the same name.
  Upload it under a new name.
- **Same file name:** a PDF is skipped when an XML with the same file name is in the inbox.
- **Two copies at once:** two copies of one invoice under different names, approved within seconds
  of each other, could both be written.
- **SES sandbox:** approval email goes only to verified addresses, so a real deployment needs SES
  production access.
- **Re-upload after a stopped run:** re-uploading an invoice whose earlier run stopped before
  Propose finished runs Propose again (one more Claude call, about $0.0009), once that run's claim
  is 15 minutes old; an earlier re-upload ends without doing anything.
- **No invoice number:** the schema has no invoice number, and the bill is written without one. US
  invoices have no UUID, so their duplicate check is "same vendor, same date, same total". The
  same-UUID check reads the vendor's last 50 bills and the bills on the invoice's date.
- **CFDI coverage:** only stamped income CFDIs (type I, with a UUID) are processed; credit notes,
  payment and other types go to review. The parser reads subtotal, total and transferred taxes. A
  CFDI with a discount or withheld taxes fails the totals rule and goes to review. `TipoCambio` is
  ignored and does not fail that rule: the bill uses QuickBooks' exchange rate. A credit memo sent
  as a PDF is not detected.
- **Approval page:** a public function URL with no rate limit. Every request is signature-checked
  before any data is read.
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
