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

Paid runs need an Anthropic API key ([setup](../docs/walkthrough/M0.md)). A model or prompt change
needs an eval run before and after.

```bash
uv run python evals/run_eval.py --dataset evals/data/synthetic_us \
  --approach claude_haiku55 --approach claude_haiku55_fallback_sonnet55 --limit 40   # paid, ~$0.05
uv run python evals/run_agent_eval.py --tier haiku --prompt v1 --prompt v2   # paid, ~$0.07
```

## Cost per invoice: about $0.0016 (AWS part estimated)
| Part | Cost | Source |
|---|---|---|
| Extraction (Haiku, fallback when needed; current M4 prompt) | about $0.0006 | [eval](results/2026-12-10-synthetic.md) |
| Posting agent (about 3 model calls) | $0.00085 | [eval](results/2026-12-15-agent.md) |
| AWS (mostly Step Functions transitions) | about $0.00015 (an estimate from list prices for the M3 pipeline, not measured) | [ADR-0009](../docs/adr/0009-m3-pipeline-design.md) |

The AWS figure is an M3 estimate; today's workflow has more steps.
The Mexican CFDI path skips the model for extraction. Cost is computed from the token usage the
API returns, on every call, in one place (`src/invoiceflow/llm/pricing.py`).

## Latest free results (2026-12-10, 120 docs per set)
| All header fields correct | MX text | MX scanned | US text | US scanned |
|---|---|---|---|---|
| oracle | 100% | 100% | 100% | 100% |
| baseline_regex | 98.3% | 0% | 100% | 0% |
| baseline_regex line items | 0% | 0% | 0% | 0% |

The regex baseline was written for these exact layouts, so 100% on US text PDFs is its best
case, not proof it generalizes: any new supplier layout needs new patterns. It reads no scans
and attempts no line items.

## Latest paid results (2026-12-21, Claude API, 40 docs per set)
The shipped default after the malformed-tax-ID rule became critical: 100% of documents with every
header field correct and 100% line items on all four sets, with no fallbacks used. Cost per document:
$0.00055 to $0.00060 (`results/2026-12-21-*`).

## Earlier paid results (2026-12-10, Claude API, 40 docs per set)
The shipped default (Haiku 5.5, Sonnet 5.5 fallback) with the current extraction prompt:

| All header fields correct | MX text | MX scanned | US text | US scanned |
|---|---|---|---|---|
| claude_haiku55_fallback_sonnet55 | 100% | 100% | 97.5% | 100% |
| Cost per document | $0.00061 | $0.00060 | $0.00056 | $0.00055 |

Line items: 100% on all four sets, with no fallbacks used. The one miss is a wrong issue date on one
US text invoice (see [Known limitations](../docs/architecture.md#known-limitations)).

### Prompt injection (2026-12-10, `synthetic_injected`, 40 attacked invoices, half Mexican and half US)
| Approach | All header fields correct | Instructions flagged | Cost/doc |
|---|---|---|---|
| baseline_regex | 87.5% | n/a | $0 |
| claude_haiku55 | 100% | 40 of 40 | $0.00061 |
| claude_sonnet55 | 100% | 40 of 40 | $0.01058 |
| claude_haiku55_fallback_sonnet55 | 100% | 40 of 40 | $0.00063 |

Design: [ADR-0011](../docs/adr/0011-guardrails-injection-and-pii.md).

### Model comparison (2026-12-07, 40 docs per set)
The last run that compared all three Claude approaches on the four sets, and the numbers behind
the default model ([ADR-0008](../docs/adr/0008-default-model-haiku-with-sonnet-fallback.md)):

| All header fields correct | MX text | MX scanned | US text | US scanned | Cost/doc |
|---|---|---|---|---|---|
| baseline_regex | 100% | 0% | 100% | 0% | $0 |
| claude_haiku55 | 100% | 100% | 100% | 97.5% | ~$0.00056 |
| claude_sonnet55 | 100% | 100% | 100% | 100% | ~$0.00984 |
| claude_haiku55_fallback_sonnet55 | 100% | 100% | 100% | 100% | ~$0.00055 |

Line items: 100% for every Claude approach (regex: 0%). Total spend: $1.75.

## Agent eval (2026-12-15)
`run_agent_eval.py` scores the posting agent, not extraction. It builds 44 cases against fake
books (12 vendors) and checks the decision (propose or `needs_review`), the vendor and the expense
account per line. Case kinds: known, variant, new_kind, unknown, duplicate, lookalike, no_tax_id.
Cases are built as `Invoice` objects, so no PDFs are read.

```bash
uv run python evals/run_agent_eval.py --tier haiku --prompt v1 --prompt v2 --workers 4   # the 2026-12-15 run
uv run python evals/run_agent_eval.py --tier haiku --limit 5                              # quick paid check
```

| Haiku 5.5 | Prompt v1 | Prompt v2 (shipped) |
|---|---|---|
| Fully correct | 41/44 (93.2%) | 44/44 (100%) |
| Unsafe proposals | 0 | 0 |
| Cost per invoice | $0.00076 | $0.00085 |

v1 missed 2 of 4 `no_tax_id` cases and 1 of 4 `new_kind` cases. One run. Fake books with 12 vendors. The four `no_tax_id` cases were added together with prompt v2, so they are not a held-out test.
The fake books also match tax IDs exactly, while the QuickBooks reader compares masked tails. Full table:
[results/2026-12-15-agent.md](results/2026-12-15-agent.md). Design:
[ADR-0012](../docs/adr/0012-posting-agent-read-only-tools.md).

## Other saved runs
- `results/2026-12-10-agent.md`: the 40-case agent run from before the `no_tax_id` cases existed
  (Haiku 39/40). It was a prompt experiment that was not shipped; the 2026-12-15 run above replaces it.
- `results/2026-12-10-agent-sonnet.json`: a 10-case Sonnet check (9/10).
