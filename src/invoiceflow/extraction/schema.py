"""The one data model every extraction approach must produce.

Covers Mexican CFDIs and US invoices. `country` (the issuer's country) decides which
tax-ID format applies and how a numeric date like 05/03/2026 is read.

Every approach (XML parser, regex baseline, Claude) returns an `Invoice`, so the eval
compares them field by field on equal terms.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


class Invoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: str = Field(description="Issuer's country, ISO 3166-1 alpha-2: MX or US.")
    uuid: str | None = Field(
        default=None, description="CFDI folio fiscal (UUID). None for non-CFDI invoices."
    )
    issuer_tax_id: str = Field(description="RFC in Mexico, EIN in the US.")
    issuer_name: str
    receiver_tax_id: str = Field(
        description="Buyer's RFC or EIN as printed. US invoices often omit it: then empty."
    )
    receiver_name: str
    issue_date: date
    currency: str = Field(description="ISO 4217 code, e.g. MXN, USD.")
    subtotal: Decimal
    tax_total: Decimal = Field(
        description="Taxes charged: IVA (MX) or sales tax (US). Withholdings not included."
    )
    total: Decimal
    line_items: list[LineItem] = Field(default_factory=list)


# Header fields scored one by one in the eval (line items are scored separately).
HEADER_FIELDS: tuple[str, ...] = (
    "country",
    "uuid",
    "issuer_tax_id",
    "issuer_name",
    "receiver_tax_id",
    "receiver_name",
    "issue_date",
    "currency",
    "subtotal",
    "tax_total",
    "total",
)
