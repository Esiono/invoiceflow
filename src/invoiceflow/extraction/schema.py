"""The one data model every extraction approach must produce.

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

    uuid: str | None = Field(
        default=None, description="CFDI folio fiscal (UUID). None for non-CFDI invoices."
    )
    issuer_tax_id: str = Field(description="RFC in Mexico, EIN/tax ID elsewhere.")
    issuer_name: str
    receiver_tax_id: str
    receiver_name: str
    issue_date: date
    currency: str = Field(description="ISO 4217 code, e.g. MXN, USD.")
    subtotal: Decimal
    tax_total: Decimal = Field(description="Transferred taxes (IVA). Withholdings not included.")
    total: Decimal
    line_items: list[LineItem] = Field(default_factory=list)


# Header fields scored one by one in the eval (line items are scored separately).
HEADER_FIELDS: tuple[str, ...] = (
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
