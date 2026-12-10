"""What an extraction approach returns: the invoice plus what it cost to get it."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from invoiceflow.extraction.schema import Invoice


@dataclass(frozen=True)
class Extraction:
    invoice: Invoice
    cost_usd: Decimal = Decimal(0)
    model: str = ""
    attempts: int = 1  # 2 means the fallback model was used
    issues: list[str] = field(default_factory=list)  # validation issues left after the last attempt
    # The model reported text addressed to an AI inside the document (possible prompt injection).
    # Never a reason to retry: it sends the invoice to a human.
    instructions_detected: bool = False


class ExtractionFailed(Exception):
    """Every attempt failed. Carries the money already spent."""

    def __init__(self, message: str, cost_usd: Decimal, attempts: int = 1) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd
        self.attempts = attempts  # 2 means the fallback model was also tried
