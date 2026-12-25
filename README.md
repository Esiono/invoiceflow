# InvoiceFlow

**Turns supplier invoices from Mexico and the US into QuickBooks bills. AI proposes each bill, code checks it, and a person approves it before anything is written.**

[![ci](https://github.com/Esiono/invoiceflow/actions/workflows/ci.yml/badge.svg)](https://github.com/Esiono/invoiceflow/actions/workflows/ci.yml) ![release](https://img.shields.io/github/v/release/Esiono/invoiceflow) ![python](https://img.shields.io/badge/python-3.12-blue) ![terraform](https://img.shields.io/badge/IaC-Terraform-purple)

<!-- Demo video: replace VIDEO_URL and move this line out of the comment.
**[Watch the demo](VIDEO_URL)**: one invoice, from upload to approved bill.
-->

- **The problem.** US companies that buy from Mexico receive invoices with two tax ID formats (RFC
  and EIN), two date orders (05/03/2026 is 5 March in Mexico and May 3 in the US) and two
  currencies. Without automation, someone reads each one and types it into the accounting system.
- **Built to be safe with money.** Claude reads PDFs and suggests the vendor and expense accounts. Code
  checks the tax ID, amounts, accounts and duplicates. A person approves by email. The bill is then
  written once, even if a step is retried. Anything doubtful goes to a person. Saved evals back the
  model choices.
- **Runs on AWS.** Each upload starts its own Step Functions run. The infrastructure is in Terraform, with
  one narrow IAM role per Lambda function. Lint, tests, Terraform checks and a secret scan run on
  every pull request.

It is a working prototype that writes to a QuickBooks **sandbox**, with one approver and one AWS account.

## Architecture
![InvoiceFlow architecture: an uploaded invoice is extracted, an agent proposes a bill, code checks it, a person approves or rejects it by email, and an approved bill is re-checked and written once to QuickBooks. Failed checks go to review.](docs/images/architecture.svg)

1. **Extract.** A CFDI (Mexico's XML e-invoice) is parsed exactly, with no model. A PDF, text or
   scanned, goes to Claude Haiku with a strict schema. If the answer fails the checks, Sonnet tries once.
2. **Propose.** An agent with read-only QuickBooks tools picks the vendor and an expense account
   for each line. Code checks the result, takes each line's text and amount from the invoice when it
   has line items, and adds the tax line.
3. **Approve.** The approver gets an email listing each line with its account and signed links. The
   run waits up to 7 days. Opening a link changes nothing. The button on the page decides once.
4. **Write.** Code checks the live books again, then creates the bill. The invoice ID is sent as
   QuickBooks' `requestid`, so a repeated request returns the first bill instead of making another.

A failed check at any step stops in **needs review**, and an alert email goes out. The alert
carries IDs only, no invoice data.

Each service, and every place a run can stop: [docs/architecture.md](docs/architecture.md).
Secrets, IAM and signed links: [Security](docs/architecture.md#security).

## What code enforces, and what the model decides
| Enforced in code | Decided by the model, measured by evals |
|---|---|
| Totals and line items add up; seller tax ID format | Reading a PDF into the schema |
| The vendor exists, and its tax ID does not conflict with the invoice's | Which vendor the invoice belongs to |
| Only expense accounts; lines keep the invoice's text and amount, when it has line items | Which expense account fits each line |
| Tax line, and the duplicate check | Flagging PDF text that is addressed to an AI |

If the books show no tax ID for a vendor, the approver is asked to confirm it.
A hash-chained log in DynamoDB records the proposal, the decision and the write.

## Eval results
All invoices here are synthetic, made by this repo's generator. No real-invoice results are
published. "Correct" means all 11 header fields are right.

| Extraction: 40 invoices per set, one run | MX text | MX scanned | US text | US scanned | Cost per invoice |
|---|---|---|---|---|---|
| Regex, no AI | 100% | 0% | 100% | 0% | $0 |
| Claude Haiku 5.5 | 100% | 100% | 100% | 97.5% | $0.00056 |
| Claude Sonnet 5.5 | 100% | 100% | 100% | 100% | $0.00984 |
| **Haiku, then Sonnet if needed (default)** | **100%** | **100%** | **100%** | **100%** | **$0.00055** |

- This comparison is from 2026-12-07. The default was run again on 2026-12-10 (one wrong date in 160)
  and on 2026-12-21 (160 of 160). The Sonnet fallback was never needed in these runs of the default.
- **Prompt injection:** 40 invoices carrying an attack. All 40 were read correctly and flagged, with
  0 false flags on 160 clean ones.
- **Agent plus code checks:** 44 of 44 decisions right on test books with 12 vendors. The earlier
  prompt got 41. Four cases were written together with the new prompt, so they are not an independent test.
- **Cost:** about $0.0014 of model use per PDF invoice, measured in evals. AWS adds a little more:
  $0.00015 was estimated for an earlier, shorter pipeline, and today's has more steps.

Method, dates and saved results: [evals/README.md](evals/README.md).

**Live sandbox run, 2026-12-23 (UTC):** a synthetic CFDI for 4,781.93 MXN went from upload to email
approval to QuickBooks bill 149 in one run, and its audit chain verified. The first live run, on
2026-12-15, hit five problems before its bill was written: [what broke and why](docs/walkthrough/M6.md).

## Known limitations
- **Not proven on real invoices.** The synthetic layouts are cleaner than real ones.
- **CFDI coverage.** Credit notes, discounts and withheld taxes go to a person. A credit note sent as
  a **PDF is not detected**, so the approver must catch it.
- **Duplicates.** No invoice number is stored. For US invoices, a duplicate means same vendor, date
  and total. Two copies approved within seconds of each other could both be written, and a copy
  matched to a different vendor record is not caught.
- **Text aimed at an AI inside CFDI XML is not flagged.** It can reach the agent. Its tools can only
  read, code checks the proposal, and a person approves.
- **QuickBooks login.** Two overlapping token refreshes can leave an old token stored. Calls then fail
  until it is stored again.
- **Audit log.** It shows edited or reordered events. It cannot show a fully rewritten chain or a
  deleted last event.

Full list: [docs/architecture.md](docs/architecture.md#known-limitations).

## Run it
```bash
uv sync && uv run pytest -q                       # no cloud account needed
uv run python evals/run_eval.py --generate 120    # free: builds the test sets, runs regex vs the answer key
```
To deploy your own copy, follow [docs/setup.md](docs/setup.md). It needs AWS, an Anthropic API key and
a QuickBooks sandbox.

## Where to look in the code
| Question | File |
|---|---|
| What checks a proposed bill? | [`agent/proposal.py`](src/invoiceflow/agent/proposal.py) |
| How do approval, retries and the single write work? | [`handlers/approval_flow.py`](src/invoiceflow/handlers/approval_flow.py), [`agent/qbo_writer.py`](src/invoiceflow/agent/qbo_writer.py) |
| How are PDFs and CFDIs read? | [`extraction/`](src/invoiceflow/extraction/) |
| What can each function access? | [`infra/envs/dev/approval.tf`](infra/envs/dev/approval.tf), [`iam.tf`](infra/envs/dev/iam.tf) |
| Why was it built this way? | [Decision records](docs/adr/README.md), [CHANGELOG](CHANGELOG.md) |

## How it was built
Built with Claude Code as a coding agent. Requirements, architecture and model decisions are mine;
nothing merged without lint, tests and CI, and model choices came from eval numbers.

---
Eduardo Ayala Siono · [LinkedIn](https://www.linkedin.com/in/eduardosiono) · Mexicali, Mexico · [MIT license](LICENSE)
