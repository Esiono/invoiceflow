# InvoiceFlow architecture

This is the design as built in v1.0.0. Each component below says which milestone built it.
Scope: US–Mexico cross-border invoices: Mexican CFDIs (XML + PDF) and US invoices (PDF only). See ADR-0007.

The diagram and tables are the same as the ones in the [README](../README.md#architecture); keep the two in sync.

![InvoiceFlow architecture: an uploaded invoice is extracted, an agent proposes a bill, code checks it, a person approves or rejects it by email, and an approved bill is re-checked and written once to QuickBooks. Failed checks go to review.](images/architecture.svg)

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

## Components

| Path | Component | Milestone |
|---|---|---|
| `src/invoiceflow/llm/` | `client.py`: model IDs and `complete()` (stop_reason handling, cost from usage); `pricing.py`: prices | M0 |
| `evals/`, `src/invoiceflow/evaluation/`, `data/` | Eval runners, synthetic set generators with CFDI XML or JSON ground truth, metrics, the regex baseline's scoring, agent eval cases | M1 |
| `src/invoiceflow/extraction/` | `cfdi_xml.py`: deterministic CFDI XML parser (MX); `claude_extract.py`: Claude structured extraction for MX and US PDFs, with Sonnet fallback; `baseline.py`: regex baseline | M1-M2 |
| `src/invoiceflow/validation/` | `rules.py`: business rules (totals, RFC/EIN) on the Pydantic schema | M2 |
| `infra/envs/dev/` | S3, EventBridge, Step Functions, five Lambdas, four DynamoDB tables, SES identity, IAM (one stack, ADR-0009) | M3, M6 |
| `src/invoiceflow/handlers/` | `extract.py`: claim, extract, validate, store. `approval_flow.py`: propose, request approval, approval page, execute | M3, M6 |
| `src/invoiceflow/guardrails/` + extraction | `redact.py` (data-free errors) and the `contains_instructions` tripwire; injection eval set (ADR-0011) | M4 |
| `src/invoiceflow/agent/` | Posting agent (`posting.py`: tool loop, read-only tools, propose_bill), `proposal.py` (code checks), `books.py`/`qbo.py` (read-only QuickBooks), `vendor_map.py` | M5, M6 |
| `src/invoiceflow/approvals/` | `links.py`: HMAC-signed approve/reject links | M6 |
| `src/invoiceflow/agent/qbo_writer.py` + `handlers/approval_flow.py` | The executor: `execute` re-checks the books and `create_bill` writes once | M6 |
| `src/invoiceflow/audit/` | `chain.py`: hash-chained audit log and `AuditLog.verify` (no command of its own; `scripts/try_approval.py --status` calls it) | M6 |
| `docs/`, `README.md`, `CHANGELOG.md` | README, ADRs, walkthroughs, changelog | M7 |

## Milestones

| Milestone | Output | Status |
|---|---|---|
| M0 Foundations | Accounts, budget alarms, CI, metered smoke call | Done (Bedrock working via bedrock-runtime, ADR-0006) |
| M1 Eval set + baseline | XML ground truth, synthetic + scanned sets, regex baseline | Done |
| M2 Claude extraction | Structured outputs, validation, fallback, US + Mexico invoices; model comparison on quality and cost | Done 2026-12-07: Haiku 5.5 + Sonnet fallback (ADR-0008) |
| M3 AWS pipeline | Deployed event-driven pipeline -> **v0.1.0 minimum shippable version** | Done 2026-12-08: deployed, end-to-end run passed |
| M4+M5 Guardrails + posting agent | PII redaction, injection defenses; agent proposes bills with read-only tools | Done 2026-12-10: M4 deployed; M5 agent, 44-case eval on 2026-12-15: prompt v2 44/44, v1 41/44, 0 unsafe (ADR-0011, ADR-0012, evals/results/2026-12-15-agent.md) |
| M6 Safe writes | Approval by email, idempotent executor, vendor map, audit chain (ADR-0013) | Done 2026-12-15: first live bill written (QuickBooks bill 145, 5,407.43 MXN); five live-run fixes in the walkthrough |
| M7 Ship pack | **v1.0.0**: README, CHANGELOG, walkthroughs, Terraform plan-noise fix | Done: v1.0.0 released; demo video not made |

Walkthroughs (how each milestone works and why): [docs/walkthrough/](walkthrough/)

## Key design rules
- Deterministic first: parse CFDI XML without an LLM when it exists (Mexico). US invoices have no XML, so they always use the LLM path.
- Country decides the rules: RFC vs EIN, DD/MM vs MM/DD, what "$" means.
- The agent's tools can only read; the only code that writes to QuickBooks is the executor, which
  runs after a person approves. This is a code boundary, not an IAM one: the Propose Lambda's role
  can read the same QuickBooks credentials as Execute's.
- Every write carries an idempotency key; approving twice creates one bill.
- Every LLM call reports cost from `usage`.
- Secrets only in SSM Parameter Store (SecureString), read at runtime; each Lambda's role can read
  only the parameters it needs. Bedrock (IAM role, no key) remains a switch for extraction only; the
  posting agent always calls the Claude API (ADR-0010).
- Claim before work: a duplicate upload never pays for extraction twice.
