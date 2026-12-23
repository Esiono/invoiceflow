# ADR-0013: Approval by email, then one safe write to QuickBooks

Status: Accepted (2026-12-10). Built in M6; amended 2026-12-15 after the first live run
(§4 exchange rate and retries, §8 recovery). Walkthrough: docs/walkthrough/M6.md.

## Context
M5 produces a checked bill proposal. Nothing may reach the books until a person approves it, and
an approved bill must be written exactly once, even if a step is retried or a link is clicked
twice.

## Decisions

### 1. The workflow waits for a person (Step Functions callback)
- After the agent proposes a bill, a step runs with `.waitForTaskToken`: Step Functions pauses
  the run and hands a task token to a Lambda.
- That Lambda stores the token in DynamoDB under a random approval ID and emails the approver.
- The approval link resumes the run with `SendTaskSuccess` (approve) or `SendTaskFailure`
  (reject). A Standard workflow can wait up to a year; we set a 7-day timeout, after which the
  run ends in the `ApprovalTimedOut` fail state and the alerts topic is notified; the invoice
  record stays `awaiting_approval`. A click after the timeout gets an "expired" page and marks
  the approval `expired` and the invoice `approval_expired`. The decision is appended to the audit
  log before the run resumes; if Step Functions fails for another reason, the approval goes back
  to pending (`resume_failed` in the log) and the same link works again.

- *Amended 2026-12-21.* Step Functions says "task gone" also when it already accepted the
  decision and the answer was lost. So the invoice is marked `approval_expired` only if it is
  still `awaiting_approval` with this `approval_id` (one conditional update), and only for an
  approval at least 7 days old. Otherwise the page asks to check the invoice status and the
  invoice is left alone. A reject marks it `rejected` under the same condition. The cost: a run
  stopped by hand, or a reject whose answer was lost, stays `awaiting_approval`.
- *Amended 2026-12-21.* Two upload events for one file could both reach Propose and send two
  emails. Propose now claims the invoice with the run's execution ID. The same run may claim
  again (retry, redrive); another run may take over after 15 minutes, while the invoice is still
  `extracted`. A run that loses the claim ends in `Done`.

### 2. The email links carry an ID and a signature, never the task token
- Link: `.../approval?id=<approval id>&action=approve&sig=<HMAC>`. The HMAC key lives in SSM.
- The task token can resume the run; it shouldn't sit in an inbox, mail logs or browser history.

### 3. Clicking a link shows a page; only its button acts
- Email security scanners and link previews open (GET) links automatically. If a GET approved,
  a scanner could approve a bill nobody read.
- So GET shows the bill and an Approve / Reject button; the button sends a POST, which acts.
- The approval ID is used once: a second click shows the page "Already decided" ("This bill was already approved.").

### 4. One writer, and it can't write twice
- Only the executor Lambda has the QuickBooks write path; the agent's interface still can't write.
- Every create carries `requestid` = the invoice ID (32 hex characters, unique per invoice).
  Intuit replays the first result for a repeated request ID instead of creating a second bill.
- Before writing, the executor re-checks the proposal (vendor, accounts, totals, duplicates)
  against live QuickBooks data: the books may have changed during the wait.
- *Amended 2026-12-15.* A bill in another currency than the company's (MXN in a USD company)
  carries QuickBooks' own exchange rate for the bill date, so the books agree with themselves.
  With no rate, the write stops; we never guess one. (First live write: Intuit fault 2410.)
- *Amended 2026-12-15.* Only Intuit-side errors (HTTP 5xx, 429) are retried. A rejection (4xx)
  can't succeed on a retry: the invoice goes to `needs_review` and the fault code is logged as a
  `write_rejected` audit event.
- *Amended 2026-12-17.* Execute sets the invoice to `writing` just before the QuickBooks call and
  saves the proposal that passed the re-check (`written_proposal`). If the Lambda dies after
  QuickBooks created the bill but before the result was saved, the retry finds `writing`, skips
  the re-check (it would see the new bill as `POSSIBLE_DUPLICATE` and end as `needs_review`) and
  repeats the write with the same checked proposal and `requestid`, so QuickBooks replays the
  first result and the invoice ends `written`. A `writing` invoice with no saved proposal takes
  the normal re-check path.

### 5. Approval teaches the vendor map
- On approval, the executor records `tax ID -> vendor ID` in our own table. The next invoice
  from that vendor is verified even though QuickBooks masks tax IDs (ADR-0012 §6).

### 6. Hash-chained audit log
- Each event (proposed, emailed, approved/rejected, written) is a DynamoDB item that
  stores the hash of the previous event for that invoice. Changing or deleting an old event
  breaks the chain, and `AuditLog.verify` reports where.

### 7. Email through SES, to a verified address
- SES starts in sandbox mode: it sends only to verified addresses, which is all a demo needs.
- The approver's address is a Terraform variable from a git-ignored `terraform.tfvars`, so no
  personal email is committed to the public repo.

### 8. A failed step stays redrivable (added 2026-12-15)
- Propose and Execute have no Catch into a Fail state. An error that outlasts the retries stops
  the run *at that step*, and `aws stepfunctions redrive-execution` reruns it after a fix.
- With a Catch, the failed state is the Fail state itself, so a redrive re-entered it and failed
  again without retrying the write (seen in the first live run).
- Extract and AskApproval keep their Catches: their Fail states name a cause a person acts on
  (bad document, rejection, timeout), and rerunning those steps isn't the remedy.
- Every proposal also records the agent's prompt version, in its record and audit event, so a
  written bill can be traced to the prompt that proposed it.

## Options rejected
- **GET links that act directly:** scanners would approve bills.
- **Task token in the link:** a credential sitting in mailboxes.
- **SNS email instead of SES:** plain text only, with an unsubscribe footer; no buttons.
- **A web review app:** about two more days; email is enough to show the pattern.
