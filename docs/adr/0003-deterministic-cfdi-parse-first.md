# ADR-0003: Parse the CFDI XML deterministically before any LLM call

> Scope extended to US invoices by [ADR-0007](0007-us-mexico-scope.md): US invoices have no legal XML, so they always use the LLM path.

Status: accepted (2026-12-06)

## Context
Mexican invoices (CFDI) come as an XML file (the legal record, stamped by SAT) plus a PDF
that only prints the same data. Many US invoices, receipts and scanned documents arrive as
PDF or image only.

## Options
1. Send every document to Claude, XML or not.
2. Parse the XML with code when it exists; use an LLM only for documents without XML.

## Decision
Option 2. When the XML exists, a parser is exact, free and instant, and it is the legal
source of truth, so an LLM adds cost and a chance of error. The LLM path is for PDFs
without XML, text or scanned: foreign invoices, receipts and scanned documents. (Photos and other
image files are not accepted: the extract handler takes only `.pdf` and `.xml`.)

The parser uses `defusedxml` because invoices come from outside: it rejects entity
expansion ("billion laughs") and external entities, which the standard library parser
does not fully stop.

## Consequences
- The same parser produces the ground truth for evals: every XML+PDF pair is a labeled example.
- Supports CFDI 4.0 and 3.3 namespaces. Withholdings (retenciones), discounts and payment
  complements are out of scope for v1; tax_total counts transferred taxes (IVA) only.
