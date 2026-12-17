# InvoiceFlow architecture

This is the design as built in v1.0.0. Each component below says which milestone built it.
Scope: US–Mexico cross-border invoices: Mexican CFDIs (XML + PDF) and US invoices (PDF only). See ADR-0007.

The diagram is the same as the one in the [README](../README.md#architecture); keep the two in sync.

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

## Components

| Path | Component | Milestone |
|---|---|---|
| `src/invoiceflow/llm/` | `client.py`: model IDs and `complete()` (stop_reason handling, cost from usage); `pricing.py`: prices | M0 |
| `evals/`, `src/invoiceflow/evaluation/`, `data/` | Eval runners, synthetic set generators with CFDI XML or JSON ground truth, metrics, the regex baseline's scoring, agent eval cases | M1 |
| `src/invoiceflow/extraction/` | `cfdi_xml.py`: deterministic CFDI XML parser (MX); `claude_extract.py`: Claude structured extraction for MX and US PDFs, with Sonnet fallback; `baseline.py`: regex baseline | M1-M2 |
| `src/invoiceflow/validation/` | `rules.py`: business rules (totals, RFC/EIN, dates) on the Pydantic schema | M2 |
| `infra/envs/dev/` | S3, EventBridge, Step Functions, five Lambdas, four DynamoDB tables, SES identity, IAM (one stack, ADR-0009) | M3, M6 |
| `src/invoiceflow/handlers/` | `extract.py`: claim, extract, validate, store. `approval_flow.py`: propose, request approval, approval page, execute | M3, M6 |
| `src/invoiceflow/guardrails/` + extraction | `redact.py` (data-free errors) and the `contains_instructions` tripwire; injection eval set (ADR-0011) | M4 |
| `src/invoiceflow/agent/` | Posting agent (`posting.py`: tool loop, read-only tools, propose_bill), `proposal.py` (code checks), `books.py`/`qbo.py` (read-only QuickBooks), `vendor_map.py` | M5, M6 |
| `src/invoiceflow/approvals/` | `links.py`: HMAC-signed approve/reject links | M6 |
| `src/invoiceflow/agent/qbo_writer.py` + `handlers/approval_flow.py` | The executor: `execute` re-checks the books and `create_bill` writes once | M6 |
| `src/invoiceflow/audit/` | `chain.py`: hash-chained audit log and `AuditLog.verify` (no command of its own; `scripts/try_approval.py --status` calls it) | M6 |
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
| M7 Ship pack | 2026-12-19 (moved up from 2027-01-17) | **v1.0.0**: README, CHANGELOG, walkthroughs, Terraform plan-noise fix | Done: v1.0.0 released; demo video not made |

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
  only the parameters it needs. Bedrock (IAM role, no key) remains a switch (ADR-0010).
- Claim before work: a duplicate upload never pays for extraction twice.
