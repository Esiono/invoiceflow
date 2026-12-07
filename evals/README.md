# Evals

Compare extraction approaches on the same documents, with exact ground truth.

```bash
uv run python evals/run_eval.py --generate 120          # build synthetic sets, run all approaches
uv run python evals/run_eval.py --dataset data/private  # your real CFDIs: printed, never saved
```

- **Ground truth:** each `<id>.xml` (CFDI) is the answer key for `<id>.pdf`.
- **Datasets:** `synthetic` (text PDFs, 3 layouts), `synthetic_scanned` (image-only),
  `data/private` (real CFDIs, git-ignored).
- **Approaches:** `xml_oracle` (must be 100%), `baseline_regex`; Claude tiers are added in M2.
- **Metrics:** per-field accuracy, share of documents with every header field correct,
  line-item score, cost per document, latency p50.
- Results are saved in `results/`. Design: [ADR-0004](../docs/adr/0004-eval-design.md).

## Latest results (2026-12-06, 120 docs per set)
| | Text PDFs | Scanned PDFs |
|---|---|---|
| xml_oracle: all header fields correct | 100% | 100% |
| baseline_regex: all header fields correct | 99.2% | 0.0% |
| baseline_regex: line items | 0% | 0% |
