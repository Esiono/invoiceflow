# ADR-0012: Posting agent: read-only tools, a forced tool loop, and code that checks every proposal

Status: Accepted (2026-12-10). Built in M5 and M6.

## Context
After extraction we have a correct `Invoice`. To pay it, the accounting system needs a *bill*:
which vendor record it belongs to, which expense account each line goes to, and confirmation that
it isn't already recorded. That needs judgment:
- The vendor's name on the invoice rarely matches the books exactly ("ACME LOGISTICA, S.A. DE
  C.V." vs "Acme Logistica").
- The right expense account depends on what was bought and on how this vendor was booked before.
- New vendors appear.

A fixed lookup table breaks on the first new name. A model that can *look things up* fits. But a
model that can *write* to the books is a risk: a wrong vendor or a planted instruction would become
a real payable.

## Decisions

### 1. An agent with tools that can only read
- Tools: `search_vendors`, `list_expense_accounts`, `recent_bills`. None can create or change
  anything; the `Books` interface has no write method at all.
- A fourth tool, `propose_bill`, is how the agent hands in its answer. It ends the loop.
- Writing the bill is M6: a separate executor, after a human approves.

### 2. Every reply must be a tool call (`tool_choice: any`), with a turn limit
- The loop can end only through `propose_bill` or the limit (6 turns: 4 needed, 2 spare).
- No free-text answer to parse, and no endless loop. Hitting the limit is a result,
  `AGENT_DID_NOT_FINISH`, which goes to review. Every turn's cost is counted.

### 3. Code checks the proposal; the model's answer is a suggestion
`build_proposal` turns the agent's answer into `proposed` only if every check passes:

| Check | Catches |
|---|---|
| Vendor ID exists in the books | An invented ID |
| Vendor's stored tax ID = invoice issuer's tax ID | Right-looking name, wrong company |
| Every line's account is an expense account | Invented accounts; tax or asset accounts |
| Lines add up to the subtotal; lines + tax = total | A wrong subtotal or total |
| Each line has the invoice line's amount, compared in cents, in the same order (when the invoice has lines) | Dropped, moved or offsetting amounts |
| The issuer's country is MX or US, and the currency is a known one | Invoices outside the scope |
| No earlier bill with the same CFDI UUID, or same date and total (within 0.01) | Paying twice |
| The agent's own `needs_review` | The model saying it's unsure |

Anything else is `needs_review` with the issue codes, so a reviewer sees why.

When the lines match, the bill takes the invoice's own description (first 200 characters) and its
amount rounded to cents, not the model's wording, which no check compares. If the lines have more
than two decimals and add up to the subtotal before rounding, the difference that rounding makes
goes to the largest line. An invoice without line items keeps the model's descriptions and is
checked by its sum.

### 4. The tax line is added by code, not chosen by the model
- MX: IVA goes to "IVA Acreditable", an asset: it is credited against IVA owed.
- US: sales tax goes to "Sales Tax Paid", an expense.
- It's a rule, not a judgment, so code does it.

### 5. Build against a fake set of books first
- `FakeBooks` (in memory) implements the same interface the QuickBooks client will.
- Tests script Claude's replies, so they run for $0 with the same result every time.
- The agent eval will use the fake books too, so its answer key is exact.

### 6. QuickBooks reader: match vendors in memory; treat masked tax IDs honestly
Found while connecting the sandbox (2026-12-10): QuickBooks can't be queried by tax ID, and the
API returns vendor tax IDs masked (only the last characters visible); many vendors have none.
- `QuickBooksBooks` loads active vendors and accounts once per run and matches in memory.
- The tax-ID check compares the visible tail (at least 4 characters). If the books hold no
  usable tax ID, the proposal gets `VENDOR_TAX_ID_UNVERIFIED` and goes to a human: the match
  rests on the name alone.
- Built in M6 (ADR-0013 §5): when a human approves a bill, record the verified tax ID → vendor link in our
  own table, so the next invoice from that vendor is verified without QuickBooks' help.
- The model's vendor ID is used in a query only if it's all digits (QuickBooks IDs are), so
  model text never becomes query text.
- The refresh token rotates: a new one is saved to SSM as soon as Intuit returns it.
- The CFDI UUID (36 characters) doesn't fit a bill's DocNumber (21), so it goes in PrivateNote;
  the duplicate check reads it from there.

## Options rejected
- **Let the agent write directly.** A wrong vendor or a planted instruction becomes a real
  payable. Rejected: that is the main risk this design removes.
- **Rules only (no model).** Breaks on name variants and new vendors; can't use past bills.
- **One call with all vendors and accounts pasted into the prompt.** Doesn't scale past a few
  hundred vendors, and pays to send the whole list on every invoice.
- **Trust the agent's duplicate judgment.** It sees only the bills it asks for. Code checks the
  vendor's last 50 bills, and the vendor's bills on the invoice's date, every time.

## Consequences
- One invoice costs about 4 model calls instead of 1; the agent eval will measure the cost.
  *Measured (2026-12-15 eval, Haiku, prompt v2):* about 3 model calls per invoice (mean 3.0 turns),
  $0.00085 per invoice. See [the results](../../evals/results/2026-12-15-agent.md).
- Flagged invoices (`contains_instructions`) never reach the agent; they stop at review.
- `complete()` now returns the reply's content blocks, so the loop can send the tool calls back.
- Only tool *names* are stored with a proposal; tool inputs can contain invoice data.
