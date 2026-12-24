# InvoiceFlow architecture

This is the design as built in v1.0.0. Each component below says which milestone built it.
Scope: US–Mexico cross-border invoices: Mexican CFDIs (XML + PDF) and US invoices (PDF only). See ADR-0007.

![InvoiceFlow architecture: an uploaded invoice is extracted, an agent proposes a bill, code checks it, a person approves or rejects it by email, and an approved bill is re-checked and written once to QuickBooks. Failed checks go to review.](images/architecture.svg)

| Step in the diagram | What runs it |
|---|---|
| Invoice uploaded | S3 inbox; an EventBridge rule starts one Step Functions run per upload |
| Extract | Lambda. CFDI XML: exact parse, no model. PDF: Claude Haiku, then Sonnet if the checks fail or the reply can't be read. A PDF the Claude API refuses (for example a password-protected one) ends the run in `ExtractFailed` |
| Agent proposes bill, Code checks bill | One Lambda. The agent has read-only QuickBooks tools; code checks every proposal |
| Approval email | Lambda and SES, with HMAC-signed links; the Step Functions run waits up to 7 days |
| Person decides | Approval page (a Lambda function URL); opening a link changes nothing, and the button decides once |
| Write once | Lambda. Re-checks the live books, then writes with `requestid` = invoice ID |
| Needs review | SNS alert email with IDs only |

Where a run can stop:

| Stops at | When |
|---|---|
| Done, skipped | Duplicate upload or nothing to do |
| Needs review (a person) | Failed checks or a reply that can't be read, flagged for injected instructions, unknown vendor, duplicate bill or agent unsure, books changed or QuickBooks rejected |
| Rejected | The approver clicks Reject; nothing is written |
| Failed at Extract (`ExtractFailed`) | An error in the Extract step after its retries, including a PDF the Claude API refuses (for example a password-protected one); an alert is sent |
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
  because they save the rotated QuickBooks refresh token
  ([`approval.tf`](../infra/envs/dev/approval.tf)).
- **Data:** invoice contents never appear in errors or the workflow history
  ([ADR-0011](adr/0011-guardrails-injection-and-pii.md)); the audit log stores event names, IDs,
  issue codes and the model and prompt version, not invoice text.
- **Prompt injection:** the document is data. For PDFs, a tripwire flags text addressed to an AI
  and the invoice goes to a person. CFDI XML is parsed without a model and is not checked for such
  text, so its line descriptions reach the agent; the agent's tools can only read, code checks its
  proposal, and a person approves.

## Known limitations
- **Not proven on real invoices.** All eval invoices are synthetic, and their layouts are cleaner
  than real ones.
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
- **One tax ID per vendor:** a vendor holds one usable tax ID, so an invoice with a second one goes
  to review. A wrong vendor confirmation must be corrected in the vendor-map table.
- **Re-upload after a failed approval:** an invoice whose approval email failed, or whose approval
  expired or went unanswered, is skipped if the same file is uploaded again under the same name.
  Upload it under a new name.
- **Re-upload right after a killed Extract:** if Extract was killed at its 120-second limit, the
  same file uploaded again within 15 minutes ends in Done and does nothing. The first failure does
  send an alert.
- **Same file name:** a PDF is skipped when an XML with the same file name is in the inbox.
- **Two copies at once:** two copies of one invoice under different names, approved within seconds
  of each other, could both be written.
- **Duplicates across vendor records:** the duplicate check covers only the chosen vendor record.
- **SES sandbox:** approval email goes only to verified addresses, so a real deployment needs SES
  production access.
- **Re-upload after a stopped run:** re-uploading an invoice whose earlier run stopped before
  Propose finished runs Propose again (about 3 more model calls, about $0.0009), once that run's
  claim is 15 minutes old; an earlier re-upload ends without doing anything.
- **No invoice number:** the schema has no invoice number, and the bill is written without one. US
  invoices have no UUID, so their duplicate check is "same vendor, same date, same total". The
  same-UUID check reads the vendor's last 50 bills and the bills on the invoice's date.
- **CFDI coverage:** only stamped income CFDIs (type I, with a UUID) are processed; credit notes,
  payment and other types go to review. The parser reads subtotal, total and transferred taxes. A
  CFDI with a discount or withheld taxes fails the totals rule and goes to review. `TipoCambio` is
  ignored and does not fail that rule: the bill uses QuickBooks' exchange rate. A credit memo sent
  as a PDF is not detected.
- **Excise tax (IEPS):** IEPS in a CFDI is added to the IVA line.
- **No line items:** an invoice extracted without line items is checked only by its sum, and its
  bill lines carry the agent's descriptions.
- **Text aimed at an AI inside CFDI XML** is not flagged (see Security).
- **Approval page:** a public function URL with no rate limit. Every request is signature-checked
  before any data is read.
- Scope is US and Mexico, one approver, and a single AWS account (dev).
