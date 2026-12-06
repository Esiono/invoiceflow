"""Baseline: pdfplumber text + regular expressions. No LLM, no cost.

Every LLM approach must beat this on accuracy to justify its cost. It reads only the
text layer, so scanned images and photos are out of reach (they score zero here).
Line items are not attempted: table layouts vary too much for fixed patterns.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pdfplumber

from invoiceflow.extraction.schema import Invoice

RFC_RE = re.compile(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b")
UUID_RE = re.compile(
    r"\b([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})\b"
)
DATE_RES = (
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d"),
    (re.compile(r"\b(\d{2}/\d{2}/\d{4})\b"), "%d/%m/%Y"),
)
MONEY = r"\$?\s*([\d,]+\.\d{2})"
SUBTOTAL_RE = re.compile(rf"Sub\s*total\s*:?\s*{MONEY}", re.IGNORECASE)
TAX_RE = re.compile(rf"(?:IVA[^:\n]*|Tax[^:\n]*|Impuestos[^:\n]*):\s*{MONEY}", re.IGNORECASE)
TOTAL_RE = re.compile(rf"(?<!Sub)(?<!Sub )\bTotal\s*:?\s*{MONEY}", re.IGNORECASE)
CURRENCY_RE = re.compile(r"\b(MXN|USD|EUR)\b")


def _money(m: re.Match[str] | None) -> Decimal:
    if m is None:
        return Decimal(0)
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return Decimal(0)


def _date(text: str) -> date:
    for pattern, fmt in DATE_RES:
        m = pattern.search(text)
        if m:
            return datetime.strptime(m.group(1), fmt).date()
    return date(1970, 1, 1)


def _name_after(lines: list[str], labels: tuple[str, ...]) -> str:
    """The line right after a party heading ("Emisor", "Seller", ...) is the name."""
    for i, line in enumerate(lines):
        if line.strip().lower() in labels and i + 1 < len(lines):
            return lines[i + 1].strip()
    return ""


def extract_from_text(text: str) -> Invoice:
    lines = text.splitlines()
    rfcs = RFC_RE.findall(text)
    uuid = UUID_RE.search(text)
    currency = CURRENCY_RE.search(text)
    return Invoice(
        uuid=uuid.group(1).upper() if uuid else None,
        issuer_tax_id=rfcs[0] if rfcs else "",
        issuer_name=_name_after(lines, ("emisor", "seller", "vendedor")),
        receiver_tax_id=rfcs[1] if len(rfcs) > 1 else "",
        receiver_name=_name_after(lines, ("receptor", "bill to", "cliente")),
        issue_date=_date(text),
        currency=currency.group(1) if currency else "MXN",
        subtotal=_money(SUBTOTAL_RE.search(text)),
        tax_total=_money(TAX_RE.search(text)),
        total=_money(TOTAL_RE.search(text)),
        line_items=[],
    )


def pdf_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def extract_from_pdf(path: Path) -> Invoice:
    return extract_from_text(pdf_text(path))
