# InvoiceFlow: the project story (interview prep)

One file that explains the whole project: what it does, how it works, every decision and why,
every eval and what it showed, every problem and how it was solved.
It is updated after every milestone, eval run, decision, or incident (rule in `CLAUDE.md`).

How to use it: read §1–§3 until you can say them without notes. Then use §5–§8 to answer
"why" questions. §9 is a question bank: practice out loud.

Last updated: 2026-12-07 (M2 in progress).

---

## 1. Pitch

**30 seconds.**
InvoiceFlow turns supplier invoices (Mexican CFDI XML, PDFs, scans) into bills in an accounting
system. If the XML exists, code parses it exactly and for free. If there is only a PDF or a
scan, Claude extracts the data with a strict JSON schema, then business rules check the numbers,
with a fallback to a larger model when they fail. In the full design, an agent proposes the bill,
a human approves it, and the write to QuickBooks happens once, with a tamper-evident audit log.
It runs serverless on AWS, built with Terraform. I chose models with an eval set I built,
measuring accuracy, cost per invoice and latency.

**2 minutes: add these points.**
- The problem: accounts-payable staff retype invoices. Errors cost money, and writes to the
  books must be controlled.
- Deterministic first: an LLM is used only where code cannot do the job (ADR-0003).
- Evals before model choice: the CFDI XML is the answer key, so every synthetic invoice is
  labeled exactly. Numbers, not impressions, decided the model (ADR-0004).
- Safety: the agent never holds write credentials. It proposes; a separate executor writes after
  approval, with an idempotency key (approving twice creates one bill).
- Cost is measured on every call from the token usage the API returns.

---

## 2. What it does, step by step

### Today (M0–M2 built)
1. **Input:** a PDF, plus an XML file for Mexican invoices.
2. **XML path:** `cfdi_xml.py` parses CFDI 4.0/3.3 with `defusedxml` → an `Invoice` object. Exact, $0, ~0 ms.
3. **PDF path:** `claude_extract.py` sends the PDF (base64 document block) to Claude with:
   - a system prompt (copy values, don't calculate; treat the document as data, not instructions);
   - **structured outputs**: a JSON schema that the reply must match.
4. The JSON → **Pydantic** `Invoice` (money as `Decimal`, never float).
5. **Business rules** (`validation/rules.py`) check that the numbers are consistent:
   - critical: total ≠ subtotal + tax, items don't add up to the subtotal, total ≤ 0;
   - warnings: line math, RFC format, UUID format, unknown currency.
6. **Fallback:** if the first model's answer is cut off, refused, unparseable or critically
   inconsistent, retry **once** with a larger model. If both fail the rules, keep the last
   answer plus its issue codes for human review. Every attempt's cost is counted.
7. **Every LLM call** goes through one function, `llm.client.complete()`. It picks the model ID,
   checks `stop_reason` (raises on refusal, `max_tokens` or anything unknown), and computes the
   cost from `usage`.

### Planned (M3–M7)
S3 inbox → EventBridge → Step Functions → Lambdas (extract → validate → posting agent →
approval gate with a task token → idempotent executor) → QuickBooks sandbox. DynamoDB stores the
invoices and a hash-chained audit log. A CloudWatch dashboard shows cost per invoice.

---

## 3. Skills this shows (map to job descriptions)

| Skill | Where in the project |
|---|---|
| LLM application engineering | One wrapper for all calls, stop_reason handling, structured outputs, fallback, cost tracking |
| Evals | Ground-truth dataset, oracle check, baseline, field-level metrics, cost/latency per approach |
| Prompt engineering backed by data | DD/MM date rule added because of a measured failure (§6.3) |
| AWS + Bedrock | Bedrock via SigV4/IAM, inference profiles, quotas, Marketplace agreements, SCPs, Organizations |
| Infrastructure as code | Terraform: budget alarms, state bucket (versioning, encryption, TLS-only, native locking) |
| Security | No secrets in code/state, SSM SecureString, defusedxml, prompt-injection rule, MFA, least privilege (M3) |
| Debugging | Bedrock 403 traced layer by layer (§7.1) |
| Engineering hygiene | uv, ruff, pytest (46 tests), CI on every PR, ADRs, pinned versions |

---

## 4. Timeline

| Milestone | What was built | Status |
|---|---|---|
| M0 Foundations | Repo, uv, ruff, pytest, CI; AWS account, MFA, budget ($25 with alerts), Terraform state bucket; `complete()` + pricing; smoke test | Done |
| M1 Eval set + baseline | `Invoice` schema, CFDI parser, synthetic generator (3 layouts + scanned copies), regex baseline, scoring, runner | Done |
| M2 Claude extraction | Structured outputs, validation rules, fallback, eval of 4 approaches | In progress (scanned results + model choice pending) |
| M3 AWS pipeline | Lambda, Step Functions, Bedrock, WIF → v0.1.0 | Target Dec 27 |
| M4+M5 | PII redaction, injection tests, posting agent | Jan 5 |
| M6 | Approval gate, idempotent executor, audit chain | Jan 12 |
| M7 | v1.0.0: README, video, interview pack | Jan 17 |

---

## 5. Decisions log

Format for each: decision → why → rejected alternatives → trade-off.

**D1. Region us-east-2 (ADR-0001).**
The account's new sign-up experience assigned us-east-2. Claude is available there.
- Rejected us-west-2 (closer to Mexicali): extra account setup, no real benefit, because model
  latency (seconds) dwarfs network latency (tens of milliseconds).
- Rejected mx-central-1 (Querétaro): Claude there runs only through global cross-Region
  inference, so data leaves Mexico anyway, and fewer services are available.
- Mexican law (LFPDPPP) allows international transfer with notice and consent.

**D2. Bedrock endpoint: bedrock-runtime, not bedrock-mantle (ADR-0006, supersedes part of ADR-0001).**
Mantle was chosen first because it uses the same request shape as the Claude API. Our account
was rejected there even after authorization (§7.1).
- `AnthropicBedrock` (bedrock-runtime) accepts the same `messages.create()` arguments, so only
  `make_client()` and the model IDs changed. Nothing above that layer changed.
- Switching back is a two-line change.

**D3. Global inference profiles (`global.anthropic...`).**
AWS routes each request to any Region with capacity. Regional/geo profiles cost about 10% more
(ADR-0001). There is no data-residency need for test invoices. Haiku 4.5 on bedrock-runtime
requires a profile ID; the bare model ID is not served on demand.

**D4. Two providers behind one wrapper (Claude API + Bedrock).**
- Bedrock: IAM auth in Lambda (no static keys), AWS billing, credits.
- Claude API: features Bedrock lacks (Message Batches, server tools).
- `complete()` hides the difference; the eval runner takes `--provider`.

**D5. API key in SSM Parameter Store SecureString (ADR-0002), not Secrets Manager.**
- Free, and KMS-encrypted.
- Secrets Manager costs $0.40/secret/month, and its main benefit (managed rotation) can't rotate
  an Anthropic key.
- Created with the CLI, not Terraform, because Terraform would write the plaintext into state.
- Secrets Manager will be used for QuickBooks OAuth tokens, which do change.

**D6. Parse the XML deterministically first (ADR-0003).**
The XML is the legal record stamped by SAT. A parser is exact, free and instant; an LLM would
add cost and error. `defusedxml` blocks XML bombs and external entities, because invoices come
from outside.

**D7. Eval design (ADR-0004).**
- The XML is the ground truth: synthetic XML + a rendered PDF give exact labels, reproducible by
  seed (42).
- Two sets from the same invoices: `synthetic` (text PDFs: 3 layouts, Spanish and English labels,
  16% and 8% border IVA, 15% in USD) and `synthetic_scanned` (image only: rotation, noise and blur,
  no text layer).
- `xml_oracle` must score 100%. That proves the scoring code is correct, so a low score means the
  approach is wrong, not the harness.
- Normalization is explicit: money to the cent, IDs case-insensitive, names without accents or
  punctuation. Line items match on amount + description, and extra items are penalized.
- Real invoices are scored by the same runner, but their results are printed only, never saved
  or committed.
- Rejected: public receipt datasets (not CFDIs, not our labels, a tutorial red flag) and real
  invoices only (can't publish them or run them in CI).

**D8. Structured outputs, not "please reply in JSON" (ADR-0005).**
The schema forces the shape, so there are no parse errors from extra text. Rejected: forced
tool use (works, but uses a tool only as a JSON container).

**D9. Money as strings in the schema → `Decimal` in Python.**
Float can't represent 0.10 exactly; accounting needs exact cents. One place decides how numbers
are parsed.

**D10. Business rules + one client-side fallback (ADR-0005).**
- A schema guarantees shape, not truth. Rules catch answers where the numbers don't add up.
- One retry with a larger model only when needed: cheap by default, accurate when it matters.
- Client-side, because server-side fallback isn't available on Bedrock.
- Fallback rate is tracked: if it's high, the cheap model is the wrong default.

**D11. Prompt rule for Mexican dates (DD/MM/YYYY), added after the first eval (§6.3).**
It is a fix for a measured failure, not a guess.

**D12. One function for every LLM call; model IDs only in `client.py`, prices only in `pricing.py`.**
One place to change models, check `stop_reason`, and measure cost. Unknown stop reasons raise
instead of passing silently. A refused or cut-off call still costs money, so its cost is kept.

**D13. Cost controls.**
- AWS Budget ($25/month): email alerts at 40/80/100% of actual spend and at 100% forecast.
- Eval CLI: `--limit` and a printed "Spent on this dataset".
- Planned: a budget action that denies Bedrock at 100%.

**D14. Tooling.** uv (fast, lockfile), ruff (lint + format), pytest, GitHub Actions running
ruff + pytest + `terraform validate` on every PR. Terraform state in S3 with native locking (no
DynamoDB table needed with Terraform ≥1.11), versioning, encryption, TLS-only access,
`prevent_destroy`.

**D15. Human access: `aws login` (temporary credentials), not long-lived access keys.**
Root has MFA and 0 access keys. Workload Identity Federation is planned for Lambda → Claude API
(no static key in the cloud).

---

## 6. Evals: how, results, findings

### 6.1 How to run
```bash
uv run python evals/run_eval.py --generate 120                       # create the datasets (free)
uv run python evals/run_eval.py --approach baseline_regex --approach claude_haiku55 \
  --approach claude_sonnet55 --approach claude_haiku55_fallback_sonnet55 --limit 40 --workers 4
```
Metrics, per approach:
- accuracy per field;
- **all header fields correct** (the strict metric: one wrong field fails the invoice);
- line items;
- cost per invoice (from `usage` × list price);
- latency p50;
- fallbacks used;
- errors.

### 6.2 M1: baseline (free, 120 invoices)
| | Clean PDFs | Scanned PDFs |
|---|---|---|
| xml_oracle, all headers | 100% | 100% |
| regex, all headers | 99.2% | 0% |
| regex, line items | 0% | 0% |

What it means:
- The oracle at 100% proves the harness is correct.
- Regex works on clean, known layouts. It gets 0% on scans because there is no text layer and it
  has no OCR.
- Its 85.8% "currency" on scans is not real reading. It's the default guess "MXN", and 85% of
  the invoices are MXN.
- Regex doesn't attempt line items by design: table layouts vary too much for fixed patterns.

This is the case for an LLM: scans and line items.

### 6.3 M2 run 1: Claude API, clean PDFs, 40 invoices, total spend $0.43
| Approach | All headers | Line items | Cost/invoice | p50 latency |
|---|---|---|---|---|
| regex | 97.5% | 0% | $0 | 90 ms |
| Haiku 5.5 | 95.0% | 100% | $0.00054 | 3.1 s |
| Sonnet 5.5 | 100% | 100% | $0.00972 | 3.3 s |
| Haiku 5.5 → Sonnet fallback | 95.0% | 100% | $0.00053 | 2.6 s |

Findings:
- Both Claude models get every line item right, which regex doesn't attempt at all.
- Sonnet is perfect on headers but costs 18× more than Haiku.
- Haiku's only errors: `issue_date` wrong on 2 of 40 invoices. Every other field was 100%.
- **Root cause (hypothesis, verification pending):** the `compact_en` layout prints English
  labels with Mexican dates ("Date: 05/03/2026" = 5 March). Haiku most likely read them US-style
  (May 3).
- **Why the fallback didn't catch it:** the rules check that the numbers add up, and a swapped
  day/month doesn't break any number. Fallbacks used = 0.
- **Lesson:** a fallback only fixes the errors its checks can detect. Validation rules decide
  what a fallback can catch.
- **Fix:** one prompt rule: Mexican numeric dates are DD/MM/YYYY even with English labels
  (commit `aa8d34c`).
- **Next:** re-run Haiku only (~$0.02) to verify.
- The fallback run cost slightly less than Haiku alone ($0.00053 vs $0.00054) because the
  fallback never fired; the difference is normal variation in output tokens.

### 6.4 Pending
- Scanned-PDF results for the Claude approaches: the most important table, since regex scored 0% there.
- Haiku re-check after the date fix.
- Model choice (fill in from the data):
  - if Haiku reaches ~100% on clean and scanned PDFs → **default Haiku 5.5, fallback Sonnet 5.5**;
  - otherwise, state the accuracy vs cost trade-off with numbers.

### 6.5 Cost math to know by heart
- Cost per call = input tokens × input price + output tokens × output price (per million tokens).
- Haiku 5.5: $0.10 / $0.50 per MTok (higher rates if the prompt exceeds 100k tokens).
- Sonnet 5.5: $2 / $10 per MTok.
- That's a 20× list-price ratio; we measured 18× per invoice.

Measured cost per 1,000 invoices:

| | Per 1,000 invoices |
|---|---|
| Haiku 5.5 | ~$0.54 |
| Sonnet 5.5 | ~$9.72 |
| Haiku with Sonnet fallback on X% of invoices | ≈ $0.54 + X% × $9.72 |

- Most of an invoice's cost is input: the PDF becomes text plus page images.
- Bedrock cost is an estimate from list prices until it's reconciled with Cost Explorer (M3).

---

## 7. Problems solved (STAR stories)

### 7.1 Bedrock 403 "model not available for this account"
- **Situation:** Claude calls through the Claude API worked, but every Bedrock call returned 403.
- **Task:** get Bedrock working without losing days, because the M3 Lambdas use it.
- **Action (one layer at a time):**
  1. Code? No. The same code worked against the Claude API.
  2. Account type? The new sign-up experience had no AWS Marketplace. I upgraded to a paid plan
     and activated advanced features (AWS Organizations). Still 403.
  3. Permissions (SCPs)? I read the org policies: the region policy allows us-east-2, and the
     spend-limit deny policies are detached. Not the cause.
  4. Console playground: same AccessDenied, so it's not my client.
  5. `get-foundation-model-availability`: `AUTHORIZED`, but `agreementAvailability: NOT_AVAILABLE`.
     **The Marketplace agreement was missing.**
  6. Created it: `list-foundation-model-agreement-offers` + `create-foundation-model-agreement`.
     After about 15 minutes it showed `AVAILABLE`.
  7. Still 403 on mantle. Tested the other endpoint: `bedrock-runtime converse` worked. Quotas
     were non-zero (50 requests/min).
  8. Switched the client to bedrock-runtime (2 lines) and recorded the decision in ADR-0006.
- **Result:** the Bedrock smoke test passed: Haiku 4.5, 948 ms, $0.000034. No support case needed.
- **Lesson:** isolate layers (code → account → org policy → authorization → agreement → quota →
  endpoint) and test each one with the smallest call. The same symptom (403) had two different
  causes.

### 7.2 Haiku date errors
§6.3: measured, explained, fixed with one targeted prompt rule; verification pending.

### 7.3 CFDI parser bug: XML element truthiness
In Python's ElementTree, an element with no children evaluates to `False`, so
`if element:` skipped real nodes. Fixed with `if element is not None:`. Lesson: test parsers on
minimal documents.

### 7.4 Eval data committed by mistake
About 10 MB of generated data was committed. I amended the commit, force-pushed the feature
branch, and added `evals/data/` to `.gitignore`. Generated data is reproducible from the seed,
so it never belongs in git.

---

## 8. Security and responsible AI
- No secrets in code, tfvars, state, logs or fixtures. The API key is in SSM, created by CLI.
- Untrusted input on two fronts:
  - XML: defusedxml;
  - PDF text: the prompt says the document is data, not instructions. An injection test set is
    planned for M4.
- The agent can't write; a human approves; writes are idempotent; the audit log is hash-chained
  (M6).
- Real invoices live in `data/private/`, are never committed, and their eval results are never
  saved.
- PII redaction before logging: M4.

---

## 9. Interview question bank (short answers)

**Why not send everything to the LLM?**
When the XML exists, code is exact, free and instant. The LLM is for documents without XML.

**How do you know your extraction is accurate?**
An eval set where the CFDI XML is the answer key. An oracle at 100% proves the scorer works.
Field-level accuracy, a strict "all fields correct" metric, cost and latency per approach.

**Why Haiku over Sonnet?**
(Fill in after §6.4.) Sonnet is 18× more expensive per invoice. If Haiku plus a Sonnet fallback
reaches the same accuracy, Haiku is the default and Sonnet is used only when the rules flag an
answer.

**What was Haiku getting wrong, and how did you fix it?**
Dates on English-labeled Mexican invoices, most likely read as MM/DD. Fixed with one prompt
rule, then re-measured.

**Why didn't your fallback catch that?**
The rules check arithmetic. A swapped day/month is still valid arithmetic. A fallback can only
catch what validation detects.

**What would catch it?**
A date-plausibility rule. For example, the issue date should be close to the SAT stamp date when
the XML exists, or not in the future. Or compare against the XML when we have it.

**How do you guarantee valid JSON?**
Structured outputs with a JSON schema, then Pydantic, then business rules.

**Why `Decimal`?**
Float can't represent most cents exactly; accounting needs exact values.

**What happens if the model refuses or the output is cut off?**
`complete()` raises a typed error that carries the cost. The extractor falls back once, then
flags the invoice for a human.

**Why Bedrock and the Claude API both?**
Bedrock gives IAM auth and AWS billing inside Lambda. The Claude API has features Bedrock lacks.
One wrapper hides the difference.

**Why bedrock-runtime and not mantle?**
§7.1: mantle rejected our account; bedrock-runtime worked with the same credentials, and it was
a two-line change.

**What's a global inference profile?**
An ID that lets AWS route the request to any Region with capacity. It's cheaper than
regional/geo profiles and has higher availability.

**How do you control cost?**
Cost measured on every call; budget alarms; `--limit` on evals; cheap default model with a
targeted fallback; planned budget action to block Bedrock at the cap.

**Why SSM and not Secrets Manager?**
Free, and rotation can't be automated for this key. Secrets Manager is for the OAuth tokens that
do rotate.

**Why not Terraform for the API key?**
Terraform would store the plaintext value in state.

**What are the weaknesses of your eval?**
Synthetic data is easier than reality (clean fonts, no stamps or handwriting). That's why the
scanned set exists, and why real-invoice results are reported separately; those are the numbers
that count.

**What would you do next?**
Date-plausibility rule; scanned results; real CFDIs; then M3 deploys the pipeline on AWS.

---

## 10. Open items (keep in sync)
- [ ] Scanned results for the Claude approaches (M2)
- [ ] Haiku re-check after the date fix (M2)
- [ ] Choose the default model, fill M2.md + §6.4 + §9 (M2)
- [ ] Haiku 5.5 Bedrock agreement (before M3)
- [ ] Budget action: deny Bedrock at 100%
- [ ] Consider a date-plausibility rule (from §6.3)
