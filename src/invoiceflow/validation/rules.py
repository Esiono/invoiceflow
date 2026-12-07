"""Business rules applied to every extracted invoice, whatever produced it.

Critical issues mean the numbers are internally inconsistent, so the extraction is
probably wrong: they trigger the fallback model (M2) and, later, human review (M6).
Non-critical issues are recorded but do not block.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from invoiceflow.extraction.schema import Invoice

TOLERANCE = Decimal("0.01")
RFC_RE = re.compile(r"^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$")
UUID_RE = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
KNOWN_CURRENCIES = frozenset({"MXN", "USD", "EUR", "CAD"})


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    critical: bool


def validate(inv: Invoice) -> list[Issue]:
    issues: list[Issue] = []

    if inv.total <= 0:
        issues.append(Issue("NON_POSITIVE_TOTAL", f"total is {inv.total}", critical=True))

    if abs(inv.subtotal + inv.tax_total - inv.total) > TOLERANCE:
        issues.append(
            Issue(
                "TOTAL_MISMATCH",
                f"subtotal {inv.subtotal} + tax {inv.tax_total} != total {inv.total}",
                critical=True,
            )
        )

    if inv.line_items:
        items_sum = sum((i.amount for i in inv.line_items), Decimal(0))
        if abs(items_sum - inv.subtotal) > TOLERANCE:
            issues.append(
                Issue(
                    "ITEMS_SUM_MISMATCH",
                    f"line items add to {items_sum}, subtotal is {inv.subtotal}",
                    critical=True,
                )
            )
        for n, item in enumerate(inv.line_items, start=1):
            if abs(item.quantity * item.unit_price - item.amount) > TOLERANCE:
                issues.append(
                    Issue("ITEM_MATH", f"item {n}: quantity x unit price != amount", critical=False)
                )

    for label, value in (("issuer", inv.issuer_tax_id), ("receiver", inv.receiver_tax_id)):
        if inv.currency == "MXN" and value and not RFC_RE.match(value.upper()):
            issues.append(
                Issue(
                    "TAX_ID_FORMAT", f"{label} RFC {value!r} has an invalid format", critical=False
                )
            )

    if inv.uuid and not UUID_RE.match(inv.uuid.upper()):
        issues.append(
            Issue("UUID_FORMAT", f"UUID {inv.uuid!r} has an invalid format", critical=False)
        )

    if inv.currency not in KNOWN_CURRENCIES:
        issues.append(Issue("CURRENCY_UNKNOWN", f"currency {inv.currency!r}", critical=False))

    return issues


def has_critical(issues: list[Issue]) -> bool:
    return any(i.critical for i in issues)
