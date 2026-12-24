# Changelog

All notable changes, by milestone. Format follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [Semantic Versioning](https://semver.org/). Why each change was made is in the
[decision records](docs/adr/) and [walkthroughs](docs/walkthrough/).

## [Unreleased]

### Changed
- README rewritten as a short front page. The step and stop tables, security notes and the full
  list of known limitations now live in `docs/architecture.md`; the cost table and paid eval
  commands in `evals/README.md`.

### Tests
- Cover the workflow routes, the money tolerances, stale extraction claims and the vendor-map
  permissions.

### Fixed
- Proposed bills: each line now carries the invoice's own description and its amount rounded to
  cents, not the model's wording. A CFDI with more than two decimals is no longer held for the
  decimals, the tax line is in cents, and the duplicate check allows one cent.
- Extraction: a reply that flags instructions in the document but fails validation keeps the
  flag, so the invoice still goes to a person when the fallback model does not flag it.
- Proposal checks: each line must carry the invoice line's amount, in the same order
  (`LINES_DONT_MATCH_INVOICE`), not only add up to the subtotal. An issuer outside MX and US or an
  unknown currency goes to review (`UNSUPPORTED_COUNTRY`, `UNSUPPORTED_CURRENCY`). The duplicate
  check also reads the vendor's bills on the invoice date, so an older one is found.
- Approval page: a written bill is no longer reported as expired or rejected. When Step Functions
  says the task is gone, or on a reject, the invoice changes only if it still waits for that
  approval; expiry also needs an approval at least 7 days old. A non-ASCII signature gets 403, not
  a server error.
- Propose: two runs of the same upload no longer send two emails. The first claims the invoice;
  another run may take over a claim older than 15 minutes.
- CFDI: only a stamped income CFDI (type I with a UUID) is extracted. Other or missing types go to
  `needs_review` with `unsupported_cfdi_type`, an unstamped one with `cfdi_not_stamped`, and XML
  with a DTD or entities with `invalid_xml`. A credit note used to become a bill to pay.
- Execute: a retry after QuickBooks created the bill but before the result was saved now ends
  `written` with the same bill ID, not `needs_review` with `recheck_failed`. The invoice is set to
  `writing` before the write, with the checked proposal saved; a retry in that state skips the
  re-check and repeats the write with that proposal and the same `requestid` (ADR-0013, M6 walkthrough). Test: `test_execute_retry_after_write_before_status_saved`.
- Approval page (#13): the workflow waits 7 days but the approval record lives 8, so a click in that
  gap, or any Step Functions error, used to leave the approval "approved" with nothing resumed.
  Now, when the run is gone, the approval is `expired`, the invoice `approval_expired`, the page
  says 410 and an `approval_expired` event is logged; on any other error the approval goes back to
  `pending` (`resume_failed` event, 503 page) and the same link works again. A reject marks the
  invoice `rejected` only after Step Functions accepts it. The decision is appended to the audit
  log before the run resumes, so it cannot race Execute's append. Execute's retry records
  `written` if the first append failed. Audit-log reads are consistent and follow every page. The
  approval email and page show the issuer tax ID and the reference (UUID).
- Extraction and books (#14): a CFDI with a non-numeric amount or a bad date now goes to review
  (`CfdiParseError`, with no value in the message) instead of being marked `failed`. Propose and
  Execute reload vendors and accounts on each invocation, so a warm Lambda cannot re-check against a
  stale list. A vendor whose name is only legal suffixes ("S.A. de C.V.") no longer matches every
  search. The vendor map reads every scan page and returns tax IDs in a stable order.

### Added
- Alerts (`infra/envs/dev/alerts.tf`): an SNS topic with an email subscription to the approver
  address; the `NeedsReview` state publishes the invoice ID, state name and execution ID to it;
  CloudWatch alarms on `ExecutionsFailed` and `ExecutionsTimedOut` publish to it. After the next
  apply, AWS emails a confirmation link once. The Step Functions role may publish to that topic only.
- Demo scripts: `scripts/demo_preflight.sh` checks the repo, tests, AWS, alerts and the QuickBooks
  sandbox (read-only, PASS/FAIL); `scripts/demo_prep.sh` logs in, runs it, and opens the README,
  Gmail, Step Functions and QuickBooks tabs; `scripts/demo_run.py` runs the demo with captions, opening
  each page at its step and waiting while a person presses Approve.
  The demo stops with the invoice status if there is nothing to approve, and the preflight also
  fails when the branch is behind origin or a tax account is missing.
- `scripts/try_approval.py` prints only the S3 key, not the bucket name (it contains the AWS
  account ID); the demo scripts open the Step Functions list, not a URL with the state machine ARN.

### Changed
- Validation (#16): a malformed issuer tax ID (RFC for Mexico, EIN for the US) is now a critical
  issue: the invoice goes to review instead of on to the agent, and the critical result triggers
  the one Sonnet retry, so it costs one Sonnet call (ADR-0005). The receiver tax ID stays
  non-critical. Default-model eval after the change, saved in `evals/results/2026-12-21-*`: 0
  fallbacks on 160 documents, so the new rule added no calls on those sets.
- QuickBooks company ID (#18): `qbo_realm_id` has no default in `infra/envs/dev/variables.tf`, and the
  four QuickBooks scripts exit with "Set QBO_REALM_ID to your sandbox company ID" when it is unset.
  Set `qbo_realm_id` in your `terraform.tfvars` before the next deploy and export `QBO_REALM_ID`
  before running the scripts.
- Least privilege (#19): the shared `DecryptViaSsm` statement in `infra/envs/dev/approval.tf` grants
  only `kms:Decrypt`. A new `EncryptViaSsm` statement grants `kms:Encrypt` only to the Propose and
  Execute roles, the only ones that write a SecureString. Not applied by that PR: it shows as a
  policy update on the next `terraform apply`.

### Docs accuracy
- Setup guide: 7 bootstrap resources, multicurrency before the QuickBooks scripts, and the two
  confirmation emails after the first apply.
- The Bedrock switch is documented as covering extraction only.
- The logged audit events are named, three known limitations are added, and the 2026-12-21 eval run
  is recorded as the latest.
- README badges: the real CI badge and the latest release replace the hand-written release and
  test-count badges; "Run it" states no test count.
- README AWS cost row is labelled an estimate from list prices (not measured); ADR-0009 notes the
  M6 workflow costs more than the M3 estimate. The cost heading keeps $0.0016 and now says the AWS
  part is estimated.
- Sonnet 5.5 cost per invoice is $0.00984 (1.575054 / 160 in the 2026-12-07 saved results); the earlier figure was rounded up.
- M6 walkthrough: audit events hold status, issue codes, model, prompt version, IDs and fault
  codes (not amounts); `recheck_failed` is in the event list. README Known limitations says what
  the audit chain cannot detect. `docs/architecture.md` milestones table has no target dates.
  `extract.py` docstring says the handler sets `failed`. `deploy_dev.sh` no longer quotes a resource count.
- M6 walkthrough: the live-run invoice is labelled synthetic (generated by `try_approval.py`).
- `docs/setup.md` (#17): the setup steps in dependency order (install, AWS login, bootstrap, secrets, QuickBooks sandbox, deploy, try it), taken from the script headers; the README's "Run it" links to it.
- README: Security says which roles can `kms:Encrypt` (Propose and Execute only; the other M6 roles only decrypt).
- Quoted text in the README, M2, M4, ADR-0011 and ADR-0013 now matches the code (approval email, attack texts, prompt rule, already-decided page).
- README: "Why it exists" is now "The problem" (who has it, an example, how it works); Known
  limitations lists re-upload after a stopped run.
- Architecture diagram redrawn as an image (`docs/images/architecture.svg`), used by the README and
  `docs/architecture.md`: it shows the code check, the rejection and the review path, not only the
  path where everything passes. A table below it names the AWS service behind each step, a second
  one lists where a run can stop, and the audit log is one sentence.
- `docs/architecture.md`: describes the design as built in v1.0.0, uses the README's diagram, lists
  the real components and paths, and states the real secrets rule (SSM, per-Lambda read access) and
  the write boundary (the agent's tools only read; only the executor writes).
- `infra/envs/dev/README.md`, `evals/README.md`, `docs/adr/README.md`, `data/README.md` and the M0
  walkthrough now match the code and the saved results; the agent eval is documented.
- CI actions moved to versions that run on Node.js 24.
- Accepted inputs: docs say PDF (text or scanned) and CFDI XML only, as the extract handler does
  (`.pdf` and `.xml`); photos and other image files are not accepted. Fixed in the README (pitch,
  diagram, How, table), `docs/architecture.md`, ADR-0003 and `CLAUDE.md`.
- README "Run it": the paid `run_eval.py` command has `--limit 40`, matching the saved
  40-invoice results and the ~$0.05 cost (2 approaches x 40 invoices x about $0.00056).
- ADR-0002 notes that the QuickBooks credentials are also SSM SecureStrings and that the
  rotated refresh token is rewritten in SSM by the code.
- Package version is 1.0.0 (`pyproject.toml`, `uv.lock`, `__version__`) and the description
  mentions US–Mexico invoices.
- `evals/README.md` lists the other saved runs (the 40-case agent run and the 10-case Sonnet check).
- `scripts/bootstrap_infra.sh` no longer commits or pushes the provider lock file (main is protected); it prints a note to commit it in a pull request, like `deploy_dev.sh`. `store_qbo_token.sh` header says the code saves the rotated refresh token back to SSM.
- Comments and docs no longer describe finished or dropped work as future: prompt caching was not added in M5 (M2 walkthrough), ADR-0012 has the measured call count, Bedrock prices are unverified because Bedrock is not the default, and several module docstrings and comments are in the present tense. No behavior change.

## [1.0.0] - 2026-12-15

First complete release: an invoice goes in, an agent proposes a bill, a person approves it by
email, and it is written once to QuickBooks with a hash-chained audit log.

### M7: release
- README rewritten for v1.0: architecture diagram, what code enforces vs what the model decides,
  eval results, cost per invoice (about $0.0016), security, known limitations.
- Added the M5 walkthrough, the M7 walkthrough and this changelog; eval results the docs cite are
  now committed.
- Fixed: the five IAM policies for the events and m6 roles showed as changed whenever the state
  machine changed. The state machine ARN is now built from its name, so an unrelated workflow
  change plans as 1 change instead of 6. No permission changed.

### M6: human approval and safe writes ([ADR-0013](docs/adr/0013-approval-by-email-and-safe-writes.md), [walkthrough](docs/walkthrough/M6.md))
- Added approval by email: a Step Functions callback step, HMAC-signed single-use links, and an
  approval page. The task token stays in DynamoDB.
- Added the executor: re-checks the books right before writing, then writes one bill with
  `requestid` = invoice ID, so a retry can't create a second bill.
- Added the vendor map: a verified tax ID to vendor link, learned when a person confirms a vendor.
- Added the hash-chained audit log and its verifier.
- Fixed, from the first live run (bill 145, 5,407.43 MXN): agent prompt v2 (name-only vendor match
  is proposed, never a catch-all account); the writer sends QuickBooks' own exchange rate
  (Intuit fault 2410); only Intuit-side errors (5xx, 429) are retried; a failed Propose or
  Execute stops at the step so a redrive reruns it.
- Added the agent prompt v2, chosen by the 44-case agent eval (adds `no_tax_id` cases): 44/44 vs
  41/44 for v1, 0 unsafe proposals, +$0.00009 per invoice. It became the default.
- Added `scripts/run.sh` and `scripts/try_approval.py`.

### Repo hygiene (after M5)
- Added secret controls: gitleaks in pre-commit and CI, GitHub push protection, and Claude Code
  deny rules for `.env*`, Terraform state and private data.

### M5: posting agent ([ADR-0012](docs/adr/0012-posting-agent-read-only-tools.md), [walkthrough](docs/walkthrough/M5.md))
- Added the posting agent: a forced tool loop with a 6-turn limit and three read-only tools plus
  `propose_bill`. Code checks every proposal (vendor, tax ID, expense accounts, totals,
  duplicates) and adds the tax line.
- Added the QuickBooks sandbox reader (masked tax IDs, rotating refresh token) and fake books for
  tests and evals.
- Added the agent eval on fake books. The M5 prompt (v1) scored 41/44 with 0 unsafe proposals on
  the saved 2026-12-15 run; Sonnet 5.5 scored 9/10 on a 10-case check and rejects a forced
  `tool_choice`. Haiku stays the default.

### M4: guardrails ([ADR-0011](docs/adr/0011-guardrails-injection-and-pii.md), [walkthrough](docs/walkthrough/M4.md))
- Added a 40-invoice prompt-injection eval set and a tripwire: flagged invoices go to a person and
  never skip to the agent. Haiku, Sonnet and the default (Haiku → Sonnet) all scored 100% with
  40/40 flagged; the default raised 0 false flags on 160 clean invoices.
- Changed: errors leave the Lambda as a type only; details are logged redacted, so personal data
  stays out of the workflow history.

## [0.1.0] - 2026-12-08

Minimum shippable version: upload an invoice, get validated data in DynamoDB.

### M3: AWS pipeline ([ADR-0009](docs/adr/0009-m3-pipeline-design.md), [ADR-0010](docs/adr/0010-claude-api-while-bedrock-blocks-claude-5.md), [walkthrough](docs/walkthrough/M3.md))
- Added the event-driven pipeline in Terraform: S3 inbox, EventBridge, Step Functions, an extract
  Lambda, DynamoDB, and one least-privilege role per component.
- Added a claim-before-work conditional write, so duplicate events never pay for Claude twice.
- Changed: the Claude API is used while Bedrock doesn't offer Claude 5 models; switching is one
  setting.

### M2: Claude extraction ([ADR-0005](docs/adr/0005-structured-outputs-and-fallback.md), [ADR-0007](docs/adr/0007-us-mexico-scope.md), [ADR-0008](docs/adr/0008-default-model-haiku-with-sonnet-fallback.md), [walkthrough](docs/walkthrough/M2.md))
- Added structured-output extraction for US and Mexican PDFs and scans, business-rule validation,
  and a Sonnet fallback when Haiku's answer fails the checks or can't be read.
- Changed: validation rules follow the seller's country, not the currency.
- Chose the default model from the eval: Haiku → Sonnet fallback, 100% on four sets at about
  $0.00055 per invoice, 1/18 of Sonnet alone. Fixed a date bug the first eval run found.

### M1: eval set and baseline ([ADR-0003](docs/adr/0003-deterministic-cfdi-parse-first.md), [ADR-0004](docs/adr/0004-eval-design.md), [walkthrough](docs/walkthrough/M1.md))
- Added the deterministic CFDI XML parser, a synthetic invoice generator with exact answer keys,
  scanned variants, a regex baseline and the eval runner.

### M0: foundations ([ADR-0001](docs/adr/0001-region-and-claude-endpoint.md), [ADR-0002](docs/adr/0002-api-key-storage.md), [ADR-0006](docs/adr/0006-bedrock-runtime-instead-of-mantle.md), [walkthrough](docs/walkthrough/M0.md))
- Added the repository, CI, Terraform bootstrap (state bucket, budget alarms) and one wrapper for
  every model call with cost computed from usage.

[Unreleased]: https://github.com/Esiono/invoiceflow/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Esiono/invoiceflow/releases/tag/v1.0.0
[0.1.0]: https://github.com/Esiono/invoiceflow/releases/tag/v0.1.0
