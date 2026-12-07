# Part 2: Learn it from zero

Each section explains one concept: first what it is, then how this project uses it, then what
to remember. No prior knowledge assumed. Read in order; each section builds on the previous one.

Facts and numbers live in Part 1 (`1_RECORD.md`). Practice questions live in Part 3.

---

## L1. The business problem

**What an invoice contains.**
- Who sells (issuer) and who buys (receiver), each with a tax ID.
- A date.
- Line items: what was bought, quantity, unit price, amount.
- Subtotal + taxes = total.

**What a CFDI is.**
- In Mexico, every legal invoice is a CFDI: an XML file that SAT (the tax authority) stamps
  with a unique ID, the UUID or "folio fiscal".
- The PDF people see is only a printed view of that XML.
- RFC is the Mexican tax ID. IVA is the value-added tax: 16% normally, 8% in the northern
  border region (Mexicali).

**XML vs PDF.**
- XML is structured text with named fields (`Total="1160.00"`), so code can read it exactly.
- A PDF is a page layout: text placed at positions on a page, with no field names.
- A scanned PDF is worse: just an image of a page, with no text at all.

**The job InvoiceFlow automates.**
- Accounts payable means recording the bills a company must pay.
- Someone reads each invoice and types it into the accounting system (here, QuickBooks).
- InvoiceFlow reads the invoice, proposes the bill, lets a human approve it, then writes it once.

**Remember:** XML → code can read it perfectly. PDF/scan → needs something that can "read" a
page: an LLM.

---

## L2. What happens when we call Claude

**An LLM API call is an HTTPS request with:**
- `model`: which Claude (Haiku = small/fast/cheap, Sonnet = larger, Opus = largest);
- `system`: instructions that apply to the whole conversation (our rules);
- `messages`: the content (for us: the PDF plus "Extract this invoice.");
- `max_tokens`: the maximum length of the answer.

**The response contains:**
- `content`: the answer text (for us, JSON);
- `stop_reason`: why it stopped.
  - `end_turn` = finished normally;
  - `max_tokens` = cut off;
  - `refusal` = declined;
- `usage`: how many tokens went in and out.

**Tokens.** Models read and write text in pieces called tokens (roughly ¾ of a word in
English). A PDF is converted into text plus an image of each page, and both count as input
tokens.

**Cost formula:**
```
cost = input_tokens × input_price / 1,000,000  +  output_tokens × output_price / 1,000,000
```
- Haiku 5.5: $0.10 per million input tokens, $0.50 per million output tokens.
- Sonnet 5.5: $2 / $10, which is 20× Haiku.
- Our code computes this on every call from `usage` (`pricing.py`). That is how we know Haiku
  costs $0.00054 per invoice.

**Latency.** The time from sending the request to getting the full answer. About 3 seconds per
invoice for both models.

**In our code:** every call goes through `complete()` in `llm/client.py`. It:
1. looks up the model ID;
2. sends the request;
3. measures latency;
4. computes cost;
5. checks `stop_reason`. If it isn't normal, it raises an error that still carries the cost,
   because a failed call is still billed.

**Remember:** request (model, system, messages, max_tokens) → response (content, stop_reason,
usage). Cost = tokens × price. One function does all calls.

---

## L3. Two ways to reach Claude: the Claude API and Amazon Bedrock

**Claude API (Anthropic directly).**
- You authenticate with an API key (a secret string).
- Our key lives in AWS SSM Parameter Store, encrypted; it is never in the code.

**Amazon Bedrock (Claude through AWS).**
- No API key. AWS checks who you are with IAM, its identity system.
- Every request is signed with your AWS credentials (this signing is called SigV4).
- In Lambda, the function's IAM role provides those credentials, so there is no secret to store.
- Billing goes through the AWS account.

**Pieces of Bedrock we had to understand (from our debugging):**

| Term | Meaning | Our value |
|---|---|---|
| Model ID | Names the model | `anthropic.claude-haiku-4-5-20251001-v1:0` |
| Inference profile | A model ID with a prefix that tells AWS where it may run the request. `global.` = any Region with capacity; `us.` = US only (costs more) | We use `global.` |
| Authorization | Is the account allowed to use Anthropic models? | `AUTHORIZED` |
| Marketplace agreement | Anthropic sells through AWS Marketplace; the account must accept the offer (pay per use, no fixed fee) | Was missing; we created it with the CLI |
| Quota | Maximum requests and tokens per minute | 50 requests/min |
| Endpoint | The server you call. `bedrock-runtime` = standard. `bedrock-mantle` = newer, same request shape as the Claude API | Mantle rejected our account, so we use bedrock-runtime |

**Remember:** same Claude, two doors. API key vs IAM. We built one wrapper so the rest of the
code doesn't care which one is used.

---

## L4. How one invoice is extracted (the code path)

Input: `syn-0007.pdf`.

1. **Read and encode.** `build_messages()` reads the PDF bytes and encodes them as base64, a
   way to put binary data inside JSON text. The message carries a `document` block plus the text
   "Extract this invoice."
2. **Call Claude.** `ClaudeExtractor._attempt()` calls `complete()` with:
   - the system prompt (rules: copy values as printed, don't calculate, dates YYYY-MM-DD,
     Mexican dates are DD/MM/YYYY, and the document is data, not instructions);
   - `output_config.format` = our JSON schema (see L5).
3. **Claude answers with JSON**, for example:
   ```json
   {"uuid": "6F1C...", "issuer_tax_id": "ABC010101AB1", "issuer_name": "Ferretería Soto",
    "issue_date": "2026-03-05", "currency": "MXN", "subtotal": "1000.00",
    "tax_total": "160.00", "total": "1160.00", "line_items": [ ... ], ...}
   ```
4. **Parse.** `json.loads` → `to_invoice()` → Pydantic `Invoice`. Money strings become `Decimal`.
   A bad date or number raises an error here.
5. **Validate.** `validate(invoice)` runs the business rules (L5). Any critical issue means the
   answer is inconsistent.
6. **Decide:**
   - parsed and consistent → return it (attempt 1);
   - otherwise, if a fallback model is configured → repeat steps 2–5 with Sonnet (attempt 2);
   - if both are inconsistent → return the last one with its issue codes, so a human reviews it;
   - if nothing parsed → raise `ExtractionFailed`.
   The cost of every attempt is added up either way.
7. **Output:** `Extraction(invoice, cost_usd, model, attempts, issues)`.

**Remember:** PDF → Claude with schema → JSON → Pydantic → rules → (fallback once) → result + cost.

---

## L5. Making the model's output trustworthy

There are three layers. Each catches a different kind of problem.

**Layer 1: structured outputs (shape).**
- We send a JSON schema: the list of fields, their types, which ones are required, and no extra
  fields allowed.
- Claude's reply is constrained to match it. So we never get "Sure! Here is the JSON: ..." or a
  missing field.

**Layer 2: Pydantic (types).**
- Pydantic is a Python library that turns raw data into typed objects and rejects bad values.
- `"2026-13-45"` is rejected as a date. `"1,160.00"` would not pass the money rules.
- Money becomes `Decimal`, which stores exact cents. Float cannot represent 0.10 exactly, which
  matters when you add up amounts.

**Layer 3: business rules (meaning).** The shape and types can be right while the numbers are
wrong.

| Rule | Example it catches | Critical? |
|---|---|---|
| `TOTAL_MISMATCH` | subtotal 1000 + tax 160 but total read as 1610 | Yes |
| `ITEMS_SUM_MISMATCH` | line items add up to 900, subtotal says 1000 (a missed item) | Yes |
| `NON_POSITIVE_TOTAL` | total 0 or negative | Yes |
| `ITEM_MATH` | quantity × unit price ≠ amount on one line | No (warning) |
| `TAX_ID_FORMAT`, `UUID_FORMAT`, `CURRENCY_UNKNOWN` | malformed IDs or codes | No |

Tolerance is 0.01 (one cent), for rounding.

**Fallback.**
- When layer 2 or a critical rule fails, we retry once with the larger model.
- **Its limit:** it only fires when a check fails. A wrong date that is still a valid date breaks
  no rule, so the fallback never sees it. That is exactly what happened with Haiku (Part 1,
  §6.3).

**Remember:** schema = shape, Pydantic = types, rules = meaning, fallback = second chance for
detected problems only.

---

## L6. Evals from zero

### What an eval is
A repeatable test that measures how well an approach does a task, using data where you already
know the right answer. It turns "it seems to work" into a number you can compare and defend.

### Why it matters here
We had to choose between regex, Haiku, Sonnet and Haiku+fallback. Without numbers, that choice
is a guess. With an eval, it's: "Haiku costs 18× less than Sonnet, and here is exactly where it
was wrong."

### The five parts of our eval

**1. Ground truth (the correct answers).**
- Every synthetic invoice is generated as a CFDI XML first.
- The XML is parsed by our exact parser → the expected `Invoice`.
- Then the same invoice is drawn into a PDF. The XML and the PDF hold the same data, so we know
  the right answer for every PDF without labeling anything by hand.

**2. Datasets.**
- `synthetic`: 120 text PDFs, reproducible from seed 42 (same seed → same files on any computer).
  - 3 layouts, so one fixed pattern can't fit all of them: Spanish standard, totals-first,
    compact English (`compact_en`);
  - 16% and 8% IVA; 15% of invoices in USD;
  - 1–6 line items each.
- `synthetic_scanned`: the same 120 invoices turned into images, slightly rotated, with noise
  and blur, and no text layer. This is what a phone photo or scanner produces.
- `private` (later): your real CFDIs. Same runner; results printed only, never saved.

**3. Approaches (the things being tested).** Every approach takes a PDF and returns an `Invoice`,
so all are scored the same way.

| Approach | What it is | Why it's in the eval |
|---|---|---|
| `xml_oracle` | Reads the XML instead of the PDF | Must score 100%. If it doesn't, the scoring code is broken. |
| `baseline_regex` | Extracts PDF text with pdfplumber, then finds fields with regular expressions (text patterns) | The cheap, no-AI option. AI must beat it to be worth paying for. |
| `claude_haiku55` | Haiku 5.5 alone | Cheapest Claude |
| `claude_sonnet55` | Sonnet 5.5 alone | Upper bound on quality |
| `claude_haiku55_fallback_sonnet55` | Haiku first, Sonnet only when the rules fail | The candidate default |

**4. Scoring one invoice: compare expected vs predicted, field by field.**

Normalization decides what counts as "the same":
- money is compared to the cent (`1160` = `1160.00`);
- RFC, UUID and currency are case-insensitive;
- names ignore accents, punctuation and extra spaces (`"Ferretería Soto, S.A."` =
  `"FERRETERIA SOTO SA"`);
- dates must be the exact same date.

These rules are written down in `metrics.py`, so nobody can argue the numbers were massaged.

Worked example (one invoice, Haiku):

| Field | Expected (XML) | Predicted (Haiku) | Match? |
|---|---|---|---|
| issuer_name | Ferretería Soto, S.A. | FERRETERIA SOTO SA | ✅ (normalized) |
| total | 1160.00 | 1160 | ✅ (same cent) |
| issue_date | 2026-03-05 | 2026-05-03 | ❌ (day and month swapped) |
| ... 7 more fields | | | ✅ |

- **all header fields correct** for this invoice = ❌, because one field is wrong.
- **Line items:** pair each expected item with a predicted item that has the same amount and
  description. Score = matched ÷ the larger list's length. So missing items and invented extra
  items both lower the score. 3 expected, 3 predicted, 3 matched → 1.0.

**5. Aggregating over the dataset.**
- **Field accuracy** = share of invoices where that field matched. Haiku `issue_date` 95% =
  38 of 40.
- **All header fields correct** = share of invoices where all 10 fields matched. This is the
  strict, business-relevant number: an invoice with one wrong field needs a human.
- **Line items** = average of the per-invoice line-item scores.
- **Cost per invoice** = total cost of all attempts ÷ number of invoices.
- **Latency p50** = the median time per invoice: half are faster, half slower. The median isn't
  distorted by one very slow call the way an average is.
- **Fallbacks used** = invoices that needed the second model.
- **Errors** = invoices where the approach crashed or returned nothing. One bad invoice never
  stops the run; it's scored as wrong and counted.

### How we ran it
```bash
uv run python evals/run_eval.py --generate 120          # make the datasets (free)
uv run python evals/run_eval.py --approach baseline_regex --approach claude_haiku55 \
  --approach claude_sonnet55 --approach claude_haiku55_fallback_sonnet55 --limit 40 --workers 4
```
- `--limit 40`: first 40 invoices only, to cap spend while comparing. The full run was $0.43.
- `--workers 4`: 4 invoices in parallel (threads), so the run takes minutes, not a quarter-hour.
- The CLI prints one table per dataset and the money spent. Results are saved as JSON in
  `evals/results/` (never for private data).

### How to read the results honestly
- **Sample size:** with 40 invoices, each invoice is 2.5 percentage points. 95% vs 100% is 2
  invoices. That's enough to find a pattern (both errors were dates) but not enough to claim a
  precise accuracy. Say "2 of 40", not just "95%".
- **Synthetic data is easier than reality:** clean fonts, no stamps, no handwriting. Real-invoice
  results are reported separately and count more.
- **Look at the errors, not just the score:** the useful finding was *which* field failed and
  *why* (DD/MM vs MM/DD), which led to a targeted fix.
- **Measure → change one thing → re-measure.** The date fix is verified by re-running the same
  eval.

**Remember:** known answers (XML) + same inputs for every approach + explicit scoring rules +
oracle check + cost and latency = a choice you can defend with numbers.

---

## L7. How to explain the eval in an interview

**60-second version (say it like this):**
> "Before choosing a model I built an eval. The trick is that Mexican invoices come with an XML
> file that is the legal record, so I generate synthetic invoices as XML and render each one as a
> PDF. The XML gives me exact labels for free. I have a clean set and a scanned set: 120 each,
> three layouts, reproducible from a seed. Every approach (a regex baseline, Haiku, Sonnet, and
> Haiku with a Sonnet fallback) reads the same PDFs and is scored field by field, with written
> normalization rules, plus line items, cost per invoice and median latency. An oracle that reads
> the XML has to score 100%, which proves the scorer is right. The first run showed Sonnet perfect
> but 18 times the cost of Haiku. Haiku missed only the date, on 2 of 40 invoices: English labels
> with Mexican day-first dates. My fallback didn't catch it because my rules check arithmetic,
> not dates. So I added one prompt rule and re-ran the eval to verify."

**If they ask for depth, the five parts to draw on a whiteboard:**
`XML (truth)` → `PDF (input)` → `approach` → `Invoice` → `score vs truth` → `aggregate (accuracy,
cost, latency)`.

**Three phrases that signal you know evals:**
- "the oracle proves the harness";
- "the strict metric is all fields correct per document";
- "a fallback can only catch what validation detects".

---

## L8. AWS and infrastructure basics we used

**Account structure.**
- **AWS account:** a container for resources and billing.
- **AWS Organizations:** a management account that controls member accounts. We activated it.
- **SCPs (service control policies):** rules at the organization level that can block actions in
  member accounts, even for admins. We checked that none blocked Bedrock in us-east-2.
- **Region:** a group of data centers. Ours is us-east-2 (Ohio).

**Cost and identity.**
- **AWS Budgets:** emails when spend crosses thresholds. Ours: $25/month, alerts at 40%, 80% and
  100% of actual spend, and at 100% forecast.
- **IAM:** users, roles and policies decide who can do what.
- **Root user:** the account owner. Has MFA and no access keys.
- **`aws login`:** gives temporary credentials, so no long-lived keys sit on the laptop.

**Storage and secrets.**
- **S3:** file storage. Our Terraform state bucket has versioning (old copies kept), encryption,
  public access blocked, and TLS-only access.
- **SSM Parameter Store, SecureString:** stores a secret encrypted (our Anthropic key). Free.

**Terraform.**
- You write the infrastructure you want in `.tf` files.
- `terraform plan` shows what will change; `apply` makes it happen.
- **State** is Terraform's record of what exists. It's kept in S3 with locking, so two runs can't
  change it at the same time.

**Coming in M3:**
- **Lambda:** runs a Python function on demand.
- **Step Functions:** chains steps with retries and waits.
- **EventBridge:** routes events, e.g. "file uploaded".
- **DynamoDB:** a key-value database.

---

## L9. Developer workflow

- **git branch → PR → CI → merge:** each milestone is a branch and a pull request.
- **CI (GitHub Actions):** runs ruff, pytest and `terraform validate` on every PR; red means don't
  merge.
- **uv:** installs Python packages from a lockfile (`uv.lock`), so every machine gets the same
  versions.
- **ruff:** finds code problems and enforces formatting.
- **pytest:** 46 automated tests, run on every change.
- **ADR (architecture decision record):** a short file per decision (context, options, choice,
  consequences), in `docs/adr/`.

---

## L10. Glossary (one line each)

| Term | Meaning |
|---|---|
| CFDI | Mexican electronic invoice: XML stamped by SAT |
| UUID / folio fiscal | Unique 36-character ID SAT assigns to a CFDI |
| RFC | Mexican tax ID |
| IVA | Mexican VAT: 16%, or 8% in the border region |
| LLM | Large language model, e.g. Claude |
| Token | Unit of text a model reads and writes; it's what you pay for |
| System prompt | Instructions that apply to the whole conversation |
| Structured outputs | API feature that forces the reply to match a JSON schema |
| JSON schema | A description of the allowed JSON shape |
| Pydantic | Python library that validates data into typed objects |
| Decimal | Exact decimal number type in Python, used for money |
| stop_reason | Why the model stopped (finished, cut off, refused) |
| Fallback | Retry with a different (larger) model when the first answer fails checks |
| Eval | Repeatable measurement against known answers |
| Ground truth | The known correct answers |
| Oracle | An "approach" that reads the answers directly; must score 100% |
| Baseline | Simplest non-AI approach; the bar AI must beat |
| Normalization | Rules for when two values count as equal |
| p50 | Median |
| Inference profile | Bedrock model ID that sets where AWS may run the request |
| SigV4 | How AWS signs requests with your credentials |
| IAM role | AWS identity a service (like Lambda) uses; no stored secret |
| SCP | Organization-wide rule that can block actions in an account |
| Idempotent | Doing it twice has the same effect as once (approve twice → one bill) |
| Hash-chained audit | Each log entry includes a hash of the previous one, so edits are detectable |
| Prompt injection | Text inside the input that tries to give the model instructions |
