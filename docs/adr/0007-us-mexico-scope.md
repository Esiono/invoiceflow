# ADR-0007: Scope is US–Mexico cross-border invoices, not Mexico only

Status: Accepted (2026-12-07). Extends ADR-0003, ADR-0004 and ADR-0005.

## Context
The first version handled Mexican CFDIs only. The target users (companies buying and selling
across the US–Mexico border) receive invoices from both countries. The two countries differ in ways that break a Mexico-only design:

| | Mexico | US |
|---|---|---|
| Legal invoice file | CFDI XML | None: PDF only |
| Seller tax ID | RFC | EIN |
| Numeric date | DD/MM/YYYY | MM/DD/YYYY |
| "$" alone means | Pesos (MXN) | Dollars (USD) |
| Tax | IVA 16% / 8% border | State sales tax, often exempt |
| Buyer's tax ID | Always on a CFDI (XEXX010101000 for foreign buyers) | Usually not printed |

## Decision
1. **`country` field on `Invoice`** (the issuer's country, MX or US), extracted and scored like
   any other field. The rules and the date reading depend on it.
2. **Rules by country, not by currency.** Mexican issuer → RFC, US issuer → EIN. A buyer's tax ID,
   when present, can be either (cross-border sales). A CFDI without a buyer RFC is flagged.
   This fixed a bug: the RFC check used `currency == "MXN"`, so Mexican invoices billed in USD
   (about 15% of the set) were never checked.
3. **Prompt rules by country:** date order, "$" meaning, tax names, US buyers without a tax ID.
4. **Ground truth for US invoices is JSON:** the generator saves the exact `Invoice` it drew.
   The runner accepts `<id>.xml` or `<id>.json`; `xml_oracle` became `oracle`.
5. **Two new datasets** (`synthetic_us`, `synthetic_us_scanned`) from a separate random stream,
   so adding US documents never changes the Mexican ones. Mexican data now includes sales to
   US buyers (generic foreign RFC, mostly USD).
6. **The regex baseline handles US layouts too** (EIN, US date order, "Total Due", sales tax),
   so the comparison with Claude stays fair.

## Rejected
- **Mexico only:** smaller market, and misses the cross-border problem the project is about.
- **Infer country from currency:** wrong for Mexican exporters billing in USD.
- **Hand-labeling public US invoice datasets:** their labels and fields are not this schema's,
  and the run could not be reproduced by seed (same reason as ADR-0004).

## Consequences
- Header fields go from 10 to 11 (`country`), and the Mexican set changed (US buyers added).
  The first paid run (2026-12-07, 40 Mexican invoices) used the old set; it stays in the record
  as run 1, and new runs are not directly comparable to it.
- US invoices always go through Claude (no XML exists), so US accuracy depends fully on the eval.
- Other countries are flagged `COUNTRY_UNSUPPORTED` (non-critical) rather than rejected.
