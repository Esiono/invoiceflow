# ADR-0005: Structured outputs + business-rule validation + one fallback model

Status: accepted (2026-12-06)

## Context
Claude must turn a PDF (text or scanned) into an `Invoice` that downstream code can trust.
Model replies can be malformed, cut off, or well-formed but wrong (numbers that don't add up).

## Options for getting JSON
1. Ask for JSON in the prompt and parse it. Rejected: nothing forces the shape; parse errors.
2. Forced tool use (`tool_choice` + strict input schema). Works, but uses a tool only as a
   JSON container and adds tool-handling code.
3. Structured outputs: `output_config.format = {"type": "json_schema", "schema": ...}`.
   The reply must match the schema.

## Decision
Option 3, then Pydantic, then business rules (`validation/rules.py`):
- Money and quantities are strings in the schema and become `Decimal` in Pydantic: no float
  rounding, and one place decides how numbers are parsed.
- Critical rules (total != subtotal + tax, items don't add to subtotal, total <= 0, a malformed
  issuer tax ID) mean the answer is internally inconsistent or cannot be trusted. A critical
  result also triggers the fallback below, so a bad issuer tax ID costs one Sonnet call.
- One fallback: if the first model's reply is cut off, refused, unparseable or critically
  inconsistent, retry once with a larger model. If both are inconsistent, return the last
  parsed answer with its issue codes so a human reviews it (M6), instead of dropping it.
- Every attempt's cost is counted, including failed ones.

## Consequences
- The schema lives in one place (`INVOICE_JSON_SCHEMA`) and must stay in sync with `Invoice`.
- Fallback rate is a tracked metric: if it is high, the cheap model is the wrong default.
- Server-side fallback (`fallbacks` parameter) is not used: it is unavailable on Bedrock,
  so the client-side pattern works on both providers.
- To verify on first live run: structured outputs support for each model on each provider.
