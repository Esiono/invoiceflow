# ADR-0009: M3 pipeline design: Bedrock via the Lambda role, one extract step, claim-then-process

Status: Accepted (2026-12-07). Decision 1 changed by ADR-0010: AWS blocks Claude 5.x on Bedrock
for this account, so the Lambda uses the Claude API (key from SSM) until it is enabled.

## Context
M3 deploys the extraction from M2 on AWS so that uploading an invoice runs it automatically. The
plan listed Workload Identity Federation (WIF) for calling the Claude API without a static key,
and Terraform modules. With Bedrock working (ADR-0006), some of that is no longer needed.

## Decisions

### 1. Bedrock through the Lambda's IAM role; no WIF in M3
- Inside AWS, the Lambda's role already proves who it is to Bedrock. There is no key to store,
  rotate or leak.
- WIF is for calling the *Claude API* from AWS without a key. It's only needed if we use a Claude
  API feature Bedrock lacks (for example the Batch API). Deferred until then.
- **Rejected:** the API key from SSM inside Lambda. It works, but a long-lived secret is in play,
  and it's the weaker design when IAM is available.

### 2. One Lambda (extract → validate → store) for v0.1
- Extraction and validation run in the same process today, and splitting them would add a state
  transition and a payload hop for no benefit.
- Step Functions still owns the flow, so the agent (M5) and the approval gate (M6) become new
  states after `Extract`.

### 3. Idempotency: claim, then process
- An invoice's ID is `sha256(S3 key + ETag)`: same file at the same key → same ID.
- Before reading the file, the Lambda writes `status=processing` with a DynamoDB conditional put
  (succeeds only if the item doesn't exist, or is `failed`, or is a `processing` claim older than
  15 minutes).
- A duplicate S3 event, a re-upload of the same file, or a retry finds the claim and stops, so
  **Claude is never paid twice for the same file**.
- On an infrastructure error, the Lambda marks the item `failed` before raising, so a retry can
  claim it again.
- **Rejected:** writing the result with a condition at the end. Duplicates would be stored once
  but still paid for twice.

### 4. What Step Functions retries
- **Retried:** only Lambda *service* errors (the function didn't run). Handler errors already went
  through the SDK's retries (up to 4 retries with backoff), and blind re-runs could pay for Claude again.
- **Not retried:** model problems. They aren't errors: they become `needs_review` for a human.

### 5. A PDF whose CFDI XML is also in the inbox is skipped
The XML is the legal record and is parsed exactly for free (ADR-0003). Known limit: if the PDF's
event is processed before the XML is uploaded, the PDF is extracted by Claude (a few cents of
waste, still correct). M5 can merge both records by UUID.

### 6. One Terraform stack for dev, not modules
With one environment, modules add indirection without reuse. The stack is split by file
(`storage.tf`, `lambda.tf`, `iam.tf`, `workflow.tf`). Modules come when a second environment
exists.

### 7. Small and cheap by default
- arm64 Lambda (about 20% cheaper per second);
- DynamoDB on demand;
- 14-day log retention;
- inbox files expire after 30 days in dev;
- pdfplumber removed from the Lambda package: 44 MB → 23 MB, because production sends PDFs to
  Claude and never parses them itself.

### 8. Bedrock permissions: exactly two models, only through their global profiles
Three grants per model, as AWS requires for global cross-Region inference: the profile, the model
in us-east-2 through that profile, and the model with `aws:RequestedRegion = unspecified`
through that profile. A test checks that the Terraform model list equals the code's default and
fallback models.

## Consequences
- Cost per invoice in the cloud ≈ model cost (about $0.00055) plus about $0.00015 of
  infrastructure, mostly Step Functions state transitions (about 5 per run at $0.025 per
  1,000). Lambda (512 MB × ~3 s on arm64) and DynamoDB add about $0.00003. The AWS free tier
  covers the first 4,000 transitions a month.
- *Note 2026-12-17.* This estimate is from list prices for the M3 pipeline, not a measurement. The
  M6 workflow has more states, plus one SES email per approval and one SNS publish per review, so
  the real figure is higher. It has not been re-estimated.
- No CI/CD deploy yet: deploys run from the laptop with `aws login`. GitHub OIDC deploys are a
  later step.
