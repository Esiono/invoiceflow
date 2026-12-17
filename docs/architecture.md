# InvoiceFlow architecture (planned)

This is the target design for v1.0. Each section says which milestone builds it.
Scope: US–Mexico cross-border invoices: Mexican CFDIs (XML + PDF) and US invoices (PDF only). See ADR-0007.

```mermaid
flowchart LR
  U[Invoice PDF / photo / CFDI XML<br/>Mexico and US] --> S3[(S3 inbox)]
  S3 -->|ObjectCreated| EB[EventBridge]
  EB --> SF[Step Functions Standard]
  SF --> X[Extract Lambda<br/>XML parse or Claude]
  X -->|v0.1: same Lambda validates| A[Posting agent Lambda<br/>read-only tools + propose_bill]
  A --> G{Approval gate<br/>waitForTaskToken}
  G -->|approved| E[Executor Lambda<br/>idempotent write]
  E --> QBO[QuickBooks Online sandbox]
  X & A & G & E --> AUD[(DynamoDB<br/>hash-chained audit)]
  X --> DB[(DynamoDB invoices)]
  SF --> CW[CloudWatch dashboard<br/>cost per invoice, cache hits]
```

## Components

| Path | Component | Milestone |
|---|---|---|
| `src/invoiceflow/llm/` | Model IDs, `complete()`, stop_reason handling, cost from usage | M0 |
| `evals/`, `data/` | Eval set with CFDI XML ground truth, baseline, metrics | M1 |
| `src/invoiceflow/extraction/` | Deterministic CFDI XML parser (MX), Claude structured extraction for MX and US PDFs, fallback | M1-M2 |
| `src/invoiceflow/validation/` | Pydantic schema + business rules (totals, RFC/EIN, dates) | M2 |
| `infra/envs/dev/` | S3, EventBridge, Step Functions, Lambda, DynamoDB, IAM (one stack, ADR-0009) | M3 |
| `src/invoiceflow/handlers/` | Lambda entry points (`extract`: claim, extract, validate, store) | M3 |
| `src/invoiceflow/guardrails/` + extraction | Redaction, data-free errors, `contains_instructions` tripwire, injection eval set (ADR-0011) | M4 |
| `src/invoiceflow/agent/` | Posting agent: tool loop, read-only QuickBooks tools, propose_bill | M5 |
| `src/invoiceflow/approvals/` | Approval gate (task tokens, signed links) and executor | M6 |
| `src/invoiceflow/audit/` | Hash-chained audit log + `verify-audit` | M6 |
| `docs/`, `README.md`, `CHANGELOG.md` | README, ADRs, walkthroughs, changelog | M7 |

## Milestones

| Milestone | Target date | Output | Status |
|---|---|---|---|
| M0 Foundations | 2026-12-07 | Accounts, budget alarms, CI, metered smoke call | Done (Bedrock working via bedrock-runtime, ADR-0006) |
| M1 Eval set + baseline | 2026-12-13 | XML ground truth, synthetic + scanned sets, regex baseline | Done |
| M2 Claude extraction | 2026-12-20 | Structured outputs, validation, fallback, US + Mexico invoices; model comparison on quality and cost | Done 2026-12-07: Haiku 5.5 + Sonnet fallback (ADR-0008) |
| M3 AWS pipeline | 2026-12-27 | Deployed event-driven pipeline -> **v0.1.0 minimum shippable version** | Done 2026-12-08: deployed, end-to-end run passed |
| M4+M5 Guardrails + posting agent | 2027-01-05 | PII redaction, injection defenses; agent proposes bills with read-only tools | Done 2026-12-10: M4 deployed; M5 agent, 44-case eval on 2026-12-15: prompt v2 44/44, v1 41/44, 0 unsafe (ADR-0011, ADR-0012, evals/results/2026-12-15-agent.md) |
| M6 Safe writes | 2026-12-14 (moved up from 2027-01-12) | Approval by email, idempotent executor, vendor map, audit chain (ADR-0013) | Done 2026-12-15: first live bill written (QuickBooks bill 145, 5,407.43 MXN); five live-run fixes in the walkthrough |
| M7 Ship pack | 2026-12-19 (moved up from 2027-01-17) | **v1.0.0**: README, CHANGELOG, walkthroughs, Terraform plan-noise fix | Release pack merged; tag v1.0.0 after the pre-release cleanup; demo video not made |

Walkthroughs (how each milestone works and why): [docs/walkthrough/](walkthrough/)

## Key design rules
- Deterministic first: parse CFDI XML without an LLM when it exists (Mexico). US invoices have no XML, so they always use the LLM path.
- Country decides the rules: RFC vs EIN, DD/MM vs MM/DD, what "$" means.
- The agent never holds write credentials. It proposes; the executor writes after approval.
- Every write carries an idempotency key; approving twice creates one bill.
- Every LLM call reports cost from `usage`.
- Secrets only in SSM Parameter Store (SecureString), read at runtime; each Lambda's role can read
  only the parameters it needs. Bedrock (IAM role, no key) remains a switch (ADR-0010).
- Claim before work: a duplicate upload never pays for extraction twice.
