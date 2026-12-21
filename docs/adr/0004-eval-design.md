# ADR-0004: Eval design: XML ground truth, synthetic + scanned + private sets

> Extended by [ADR-0007](0007-us-mexico-scope.md): US sets use JSON ground truth; `xml_oracle` is now `oracle` and reads either truth file.

Status: accepted (2026-12-06)

## Context
We must compare extraction approaches (regex baseline, Claude tiers) on accuracy and cost
with numbers we can defend. Hand-labeling is slow and error-prone; real invoices contain
personal data and cannot be published.

## Options
1. Hand-label a public invoice dataset (e.g. receipt OCR datasets). Rejected: tutorial
   datasets are not CFDIs, their labels are not ours, and they cannot be reproduced.
2. Use only real invoices. Rejected as the only set: cannot be published or run in CI.
3. Synthetic CFDI XML + rendered PDF (exact labels, reproducible by seed), a scanned
   variant of each, and a private set of real CFDIs scored by the same runner.

## Decision
Option 3.
- Ground truth is the XML, parsed by the same code as production (ADR-0003).
- Two synthetic sets from one seed: `synthetic` (text PDFs, 3 layouts, Spanish and English
  labels, 16% and 8% border IVA) and `synthetic_scanned` (image-only, rotated, noisy).
- An `xml_oracle` approach must score 100%: it proves the harness and normalization are right.
- Normalization is explicit: money to the cent, IDs case-insensitive, names without accents
  or punctuation. Line items match on amount + description and penalize extra items.
- Private results print only; the runner never writes files for a `private` dataset.

## Consequences
- Synthetic data is easier than reality (clean fonts, no stamps, no handwriting); no
  real-invoice results are published in this repository, so every published number is from
  synthetic data.
- Cost and latency are recorded per approach, so M2 can choose models on quality per dollar.
