"""Field-level scoring with explicit normalization rules.

Normalization decides what counts as "the same value". Being explicit here is what
makes the accuracy numbers defensible: money compared to the cent, tax IDs and UUIDs
case-insensitive, names compared without accents, punctuation or extra spaces.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from invoiceflow.extraction.schema import HEADER_FIELDS, Invoice, LineItem

CENT = Decimal("0.01")


def norm_text(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    alnum = re.sub(r"[^0-9a-z]+", " ", no_accents.casefold())
    return " ".join(alnum.split())


def norm_value(field_name: str, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    if field_name in {"uuid", "issuer_tax_id", "receiver_tax_id", "currency"}:
        return str(value).strip().upper()
    if field_name.endswith("_name"):
        return norm_text(value)
    return value


def field_matches(field_name: str, expected: Any, predicted: Any) -> bool:
    return norm_value(field_name, expected) == norm_value(field_name, predicted)


def line_item_score(expected: list[LineItem], predicted: list[LineItem]) -> float:
    """Share of items matched on amount + description, over the larger list (punishes extras).

    Returns 1.0 when both lists are empty.
    """
    if not expected and not predicted:
        return 1.0
    remaining = list(predicted)
    matched = 0
    for exp in expected:
        for i, pred in enumerate(remaining):
            if norm_value("amount", exp.amount) == norm_value("amount", pred.amount) and norm_text(
                exp.description
            ) == norm_text(pred.description):
                matched += 1
                del remaining[i]
                break
    return matched / max(len(expected), len(predicted))


@dataclass
class DocScore:
    doc_id: str
    fields: dict[str, bool]
    line_items: float
    error: str | None = None

    @property
    def header_exact(self) -> bool:
        return all(self.fields.values())


def score_document(
    doc_id: str, expected: Invoice, predicted: Invoice | None, error: str | None = None
) -> DocScore:
    if predicted is None:
        return DocScore(doc_id, {f: False for f in HEADER_FIELDS}, 0.0, error or "no prediction")
    fields = {
        f: field_matches(f, getattr(expected, f), getattr(predicted, f)) for f in HEADER_FIELDS
    }
    return DocScore(doc_id, fields, line_item_score(expected.line_items, predicted.line_items))


@dataclass
class Report:
    approach: str
    dataset: str
    n_docs: int
    field_accuracy: dict[str, float]
    header_exact_rate: float
    line_item_score: float
    errors: int
    cost_usd_total: Decimal = Decimal(0)
    latency_ms_p50: int = 0
    fallbacks: int = 0
    # Documents where the model reported text addressed to an AI (prompt-injection tripwire).
    # On the injection set this should be every document; on clean sets, zero.
    flagged: int = 0
    failures: list[str] = field(default_factory=list)
    # Distinct error messages and how many documents hit each one, so a failed run explains itself.
    error_messages: dict[str, int] = field(default_factory=dict)
    # True when the runner stopped because the same error kept repeating (e.g. no API credit).
    stopped_early: bool = False

    @property
    def cost_usd_per_doc(self) -> Decimal:
        return self.cost_usd_total / self.n_docs if self.n_docs else Decimal(0)


def aggregate(approach: str, dataset: str, scores: list[DocScore]) -> Report:
    n = len(scores)
    field_accuracy = {
        f: (sum(s.fields[f] for s in scores) / n if n else 0.0) for f in HEADER_FIELDS
    }
    return Report(
        approach=approach,
        dataset=dataset,
        n_docs=n,
        field_accuracy=field_accuracy,
        header_exact_rate=sum(s.header_exact for s in scores) / n if n else 0.0,
        line_item_score=sum(s.line_items for s in scores) / n if n else 0.0,
        errors=sum(1 for s in scores if s.error),
        failures=[s.doc_id for s in scores if not s.header_exact][:20],
        error_messages=dict(Counter(s.error[:300] for s in scores if s.error).most_common(5)),
    )
