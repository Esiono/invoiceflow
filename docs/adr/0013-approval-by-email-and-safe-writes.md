# ADR-0013: Approval by email, then one safe write to QuickBooks

Status: Accepted (2026-12-10). Being built in M6.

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
  invoice goes to `needs_review`.

### 2. The email links carry an ID and a signature, never the task token
- Link: `.../approval?id=<approval id>&action=approve&sig=<HMAC>`. The HMAC key lives in SSM.
- The task token can resume the run; it shouldn't sit in an inbox, mail logs or browser history.

### 3. Clicking a link shows a page; only its button acts
- Email security scanners and link previews open (GET) links automatically. If a GET approved,
  a scanner could approve a bill nobody read.
- So GET shows the bill and an Approve / Reject button; the button sends a POST, which acts.
- The approval ID is used once: a second click shows "already approved".

### 4. One writer, and it can't write twice
- Only the executor Lambda has the QuickBooks write path; the agent's interface still can't write.
- Every create carries `requestid` = the invoice ID (32 hex characters, unique per invoice).
  Intuit replays the first result for a repeated request ID instead of creating a second bill.
- Before writing, the executor re-checks the proposal (vendor, accounts, totals, duplicates)
  against live QuickBooks data: the books may have changed during the wait.

### 5. Approval teaches the vendor map
- On approval, the executor records `tax ID -> vendor ID` in our own table. The next invoice
  from that vendor is verified even though QuickBooks masks tax IDs (ADR-0012 §6).

### 6. Hash-chained audit log
- Each event (extracted, proposed, emailed, approved/rejected, written) is a DynamoDB item that
  stores the hash of the previous event for that invoice. Changing or deleting an old event
  breaks the chain, and `verify-audit` reports where.

### 7. Email through SES, to a verified address
- SES starts in sandbox mode: it sends only to verified addresses, which is all a demo needs.
- The approver's address is a Terraform variable from a git-ignored `terraform.tfvars`, so no
  personal email is committed to the public repo.

## Options rejected
- **GET links that act directly:** scanners would approve bills.
- **Task token in the link:** a credential sitting in mailboxes.
- **SNS email instead of SES:** plain text only, with an unsubscribe footer; no buttons.
- **A web review app:** about two more days; email is enough to show the pattern.
