# ADR-0008: Default extraction model is Haiku 5.5, with Sonnet 5.5 as fallback

Status: Accepted (2026-12-07). Based on the M2 eval (run 2).

## Context
Run 2 compared four approaches on 40 invoices from each of the four datasets (160 per approach).
The datasets were Mexican and US invoices, each as clean PDFs and as scans. The run went through
the Claude API, with 11 header fields plus line items.

| All header fields correct | MX clean | MX scanned | US clean | US scanned | Total | Cost per invoice (avg) |
|---|---|---|---|---|---|---|
| Regex baseline | 100% | 0% | 100% | 0% | 80/160 | $0 |
| Haiku 5.5 | 100% | 100% | 100% | 97.5% | 159/160 | ~$0.00056 |
| Sonnet 5.5 | 100% | 100% | 100% | 100% | 160/160 | ~$0.00985 |
| Haiku 5.5 → Sonnet 5.5 fallback | 100% | 100% | 100% | 100% | 160/160 | ~$0.00055 |

- Line items: 100% for every Claude approach, except Haiku alone on its 1 failed invoice. Regex
  doesn't attempt line items.
- Latency p50: about 2.6–3.0 s for Haiku, 2.9–3.3 s for Sonnet.
- Haiku's one failure (US scanned) was a parse error: the reply didn't pass Pydantic validation,
  so it produced no invoice. That's exactly the failure class the fallback catches.
- In the fallback run, Haiku didn't fail on that invoice (model output varies between calls), so
  the fallback fired 0 times in 160.

## Decision
Default tier `haiku` (Haiku 5.5); fallback tier `sonnet` (Sonnet 5.5). Set in
`extraction/claude_extract.py` as `DEFAULT_TIER` and `DEFAULT_FALLBACK_TIER`.

## Why
- Same measured accuracy as Sonnet on this data: 159–160 of 160.
- About 18× cheaper per invoice: about $0.56 per 1,000 invoices vs about $9.85.
- The fallback covers Haiku's failure mode: unparseable, refused, cut-off or arithmetically
  inconsistent answers go to Sonnet once. Expected cost ≈ Haiku + (fallback rate × Sonnet). At
  run 2's Haiku failure rate (1 in 160), that's about $0.62 per 1,000.

## Rejected
- **Sonnet only:** 18× the cost for no measured accuracy gain.
- **Haiku without fallback:** 1 in 160 invoices produced nothing; the fallback recovers those for
  a few cents per thousand.
- **Haiku 4.5:** older, and its list price is higher than Haiku 5.5.

## Limits of this evidence (say these in interviews)
- **The synthetic eval is saturated:** three approaches score ~100%, so it can't rank them
  further. Real invoices (`data/private`) and harder synthetic cases (stamps, multi-page, credit
  notes, withholdings) are needed to separate them.
- **The fallback's benefit is shown by design and by unit tests, not by this run** (0 fallbacks).
  The fallback rate will be tracked in production.
- **40 invoices per set:** "159 of 160" is a count, not a precise error rate.
