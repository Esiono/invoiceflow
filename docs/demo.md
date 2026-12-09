# 2-minute demo script

For a screen share in an interview, or a recorded video. Say the words in quotes; do the steps
in brackets.

## Before the call (5 minutes)
- [ ] `cd ~/code/invoiceflow && bash scripts/aws_login.sh` (the login expires after some hours)
- [ ] Run `uv run python scripts/try_pipeline.py` once, so you know it works today.
- [ ] Open 4 browser tabs:
  1. The GitHub repo (README visible).
  2. AWS console → Step Functions → `invoiceflow-dev-pipeline` → Executions.
  3. AWS console → DynamoDB → Tables → `invoiceflow-dev-invoices` → Explore items.
  4. `docs/adr/` on GitHub.
- [ ] Terminal: in `~/code/invoiceflow`, font size large, `clear`.
- [ ] Backup if AWS or the network fails: screenshots of a finished run and of the table.

Cost of one live demo: about $0.0005.

## The script

**0:00–0:20 · The problem** [README, top]
> "Companies that trade across the US–Mexico border get invoices from both countries: Mexican
> CFDIs, which come with a legal XML file, and US invoices that are just PDFs. Even dates
> differ: 05/03 is March 5th in Mexico and May 3rd in the US. People retype these, and
> mistakes reach the books. InvoiceFlow extracts them automatically, and it's built so a wrong
> answer gets caught instead of written."

**0:20–0:50 · How I chose the model** [README, Results table]
> "Before choosing a model, I built an eval. For Mexican invoices, the XML is the answer key, so
> my labels are exact. I compared a regex baseline, Claude Haiku, Claude Sonnet, and Haiku with
> a Sonnet fallback, on clean PDFs and scans from both countries. Regex scores zero on scans.
> Haiku with the fallback got 160 out of 160 right, the same as Sonnet, at one eighteenth of the
> cost: about five hundredths of a cent per invoice."

**0:50–1:30 · It runs** [terminal, then the two AWS tabs]
[Run `uv run python scripts/try_pipeline.py`. While it waits:]
> "This uploads three files to the S3 inbox: a Mexican XML, a US PDF, and the same PDF again.
> Each upload triggers EventBridge, which starts a Step Functions workflow running one Lambda."

[When the table prints:]
> "The XML was parsed with no model call: zero cost. The PDF went to Claude Haiku for about
> five hundredths of a cent. And the duplicate was recognized: the Lambda claims each file in
> DynamoDB before doing any work, so a repeated upload never pays for the model twice."

[Step Functions tab: open the newest execution, show the graph and the output.]
[DynamoDB tab: open the item, point at `status`, `model`, `cost_usd`, `issues`.]

**1:30–2:00 · Decisions and what's next** [ADR folder]
> "Every decision is written down here, with the options I rejected. One example: I built for
> Bedrock, but AWS set my account's quota for the newest Claude models to zero and declined the
> increase. Because every model call goes through one wrapper, I switched to the Claude API in
> one function, and Bedrock is still one setting away. Next is a posting agent, a human approval
> step, and an idempotent write to QuickBooks."

## Likely follow-ups (answers in docs/interview/3_INTERVIEW_QA.md)
- "Why not just use Sonnet?" → section K.
- "How do you know it's not paying twice?" → section G2.
- "Did you write this yourself?" → section A.
- "What breaks with real invoices?" → section 0.1.
