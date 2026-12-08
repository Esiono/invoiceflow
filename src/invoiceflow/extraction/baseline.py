"""Baseline: pdfplumber text + regular expressions. No LLM, no cost.

Every LLM approach must beat this on accuracy to justify its cost. It reads only the
text layer, so scanned images and photos are out of reach (they score zero here).
Line items are not attempted: table layouts vary too much for fixed patterns.

Country: an EIN on the page means a US issuer, otherwise Mexico. The country decides the
date order (US MM/DD/YYYY, MX DD/MM/YYYY) and the currency when only "$" is printed.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pdfplumber

from invoiceflow.extraction.schema import Invoice

RFC_RE = re.compile(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b")
EIN_RE = re.compile(r"\b(\d{2}-\d{7})\b")
UUID_RE = re.compile(
    r"\b([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})\b"
)
ISO_DATE = (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d")
NUMERIC_DATE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
MONTH_DATE = (re.compile(r"\b([A-Z][a-z]+ \d{1,2}, \d{4})\b"), "%B %d, %Y")
DATE_ORDER = {"MX": "%d/%m/%Y", "US": "%m/%d/%Y"}
MONEY = r"\$?\s*([\d,]+\.\d{2})"
SUBTOTAL_RE = re.compile(rf"Sub\s*total\s*:?\s*{MONEY}", re.IGNORECASE)
TAX_RE = re.compile(
    rf"(?:IVA[^:\n]*|(?:Sales\s*)?Tax[^:\n]*|Impuestos[^:\n]*):\s*{MONEY}", re.IGNORECASE
)
TOTAL_RE = re.compile(rf"(?<!Sub)(?<!Sub )\bTotal(?:\s+Due)?\s*:?\s*{MONEY}", re.IGNORECASE)
CURRENCY_RE = re.compile(r"\b(MXN|USD|EUR)\b")


def _money(m: re.Match[str] | None) -> Decimal:
    if m is None:
        return Decimal(0)
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return Decimal(0)


def _date(text: str, country: str) -> date:
    m = ISO_DATE[0].search(text)
    if m:
        return datetime.strptime(m.group(1), ISO_DATE[1]).date()
    m = NUMERIC_DATE.search(text)
    if m:
        return datetime.strptime(m.group(1), DATE_ORDER[country]).date()
    for m in MONTH_DATE[0].finditer(text):
        try:
            return datetime.strptime(m.group(1), MONTH_DATE[1]).date()
        except ValueError:
            continue  # "Smith 12, 2026" looks like a date but is not one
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
    ein = EIN_RE.search(text)
    country = "US" if ein else "MX"
    if ein:  # US issuer; a Mexican buyer, if any, is the RFC on the page
        issuer_tax_id, receiver_tax_id = ein.group(1), (rfcs[0] if rfcs else "")
    else:
        issuer_tax_id = rfcs[0] if rfcs else ""
        receiver_tax_id = rfcs[1] if len(rfcs) > 1 else ""
    uuid = UUID_RE.search(text)
    currency = CURRENCY_RE.search(text)
    return Invoice(
        country=country,
        uuid=uuid.group(1).upper() if uuid else None,
        issuer_tax_id=issuer_tax_id,
        issuer_name=_name_after(lines, ("emisor", "seller", "vendedor", "from")),
        receiver_tax_id=receiver_tax_id,
        receiver_name=_name_after(lines, ("receptor", "bill to", "billed to", "buyer", "cliente")),
        issue_date=_date(text, country),
        currency=currency.group(1) if currency else ("USD" if country == "US" else "MXN"),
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
