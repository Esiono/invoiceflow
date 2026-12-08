# Evals

Compare extraction approaches on the same documents, with exact ground truth, for Mexican
and US invoices.

```bash
uv run python evals/run_eval.py --generate 120          # build the 4 synthetic sets, run oracle + regex (free)
uv run python evals/run_eval.py --dataset data/private  # your real invoices: printed, never saved
```

- **Ground truth:** for each `<id>.pdf`, either `<id>.xml` (Mexican CFDI, parsed by the
  production parser) or `<id>.json` (US invoice: the exact `Invoice` the PDF was drawn from).
- **Datasets** (120 each, seed 42):

| Dataset | What | Truth |
|---|---|---|
| `synthetic` | Mexican CFDIs, text PDFs, 3 layouts (Spanish and English labels), 20% sold to US buyers | XML |
| `synthetic_scanned` | Same, image-only (rotated, noise, blur) | XML |
| `synthetic_us` | US invoices, text PDFs, 3 layouts, EIN, sales tax or exempt, 30% sold to Mexican buyers | JSON |
| `synthetic_us_scanned` | Same, image-only | JSON |
| `data/private` | Real invoices (git-ignored) | XML or JSON |

- **Approaches:** `oracle` (reads the truth file; must be 100%), `baseline_regex`, and the Claude
  tiers (`claude_haiku55`, `claude_sonnet55`, `claude_haiku55_fallback_sonnet55`, `claude_haiku45`).
- **Metrics:** per-field accuracy (11 header fields, including `country`), share of documents
  with every header field correct, line-item score, cost per document, latency p50, fallbacks.
- Results are saved in `results/`. Design: [ADR-0004](../docs/adr/0004-eval-design.md),
  US–Mexico scope: [ADR-0007](../docs/adr/0007-us-mexico-scope.md).

## Latest free results (2026-12-07, 120 docs per set)
| All header fields correct | MX text | MX scanned | US text | US scanned |
|---|---|---|---|---|
| oracle | 100% | 100% | 100% | 100% |
| baseline_regex | 98.3% | 0% | 100% | 0% |
| baseline_regex line items | 0% | 0% | 0% | 0% |

The regex baseline was written for these exact layouts, so 100% on US text PDFs is its best
case, not proof it generalizes: any new supplier layout needs new patterns. It reads no scans
and attempts no line items.

## Latest paid results (2026-12-07, Claude API, 40 docs per set)
| All header fields correct | MX text | MX scanned | US text | US scanned | Cost/doc |
|---|---|---|---|---|---|
| baseline_regex | 100% | 0% | 100% | 0% | $0 |
| claude_haiku55 | 100% | 100% | 100% | 97.5% | ~$0.00056 |
| claude_sonnet55 | 100% | 100% | 100% | 100% | ~$0.00985 |
| claude_haiku55_fallback_sonnet55 | 100% | 100% | 100% | 100% | ~$0.00055 |

Line items: 100% for every Claude approach (regex: 0%). Default model chosen from these numbers:
[ADR-0008](../docs/adr/0008-default-model-haiku-with-sonnet-fallback.md). Total spend: $1.75.
