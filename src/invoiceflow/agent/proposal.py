"""A proposed bill, and the checks code runs on it before a human ever sees it.

The agent suggests; this module decides whether the suggestion is safe to show as "ready to
approve". Every check is deterministic, so a wrong vendor, an invented account or a duplicate
is caught even if the model is confidently wrong.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from invoiceflow.agent.books import Books, tax_id_match
from invoiceflow.extraction.schema import Invoice, LineItem
from invoiceflow.validation.rules import KNOWN_CURRENCIES, SUPPORTED_COUNTRIES

TOLERANCE = Decimal("0.01")
CENT = Decimal("0.01")  # a bill is written in cents
DUPLICATE_LOOKBACK = 50  # how many of the vendor's latest bills the duplicate check reads

# Issue codes (stored with the proposal; a reviewer sees why it was held).
AGENT_ASKED_REVIEW = "AGENT_ASKED_REVIEW"
AGENT_DID_NOT_FINISH = "AGENT_DID_NOT_FINISH"
BAD_PROPOSAL = "BAD_PROPOSAL"
VENDOR_NOT_FOUND = "VENDOR_NOT_FOUND"
VENDOR_TAX_ID_MISMATCH = "VENDOR_TAX_ID_MISMATCH"
# The books hold no usable tax ID for the vendor (QuickBooks masks them; many are blank), so
# the match rests on the name alone: a human confirms it.
VENDOR_TAX_ID_UNVERIFIED = "VENDOR_TAX_ID_UNVERIFIED"
ACCOUNT_NOT_EXPENSE = "ACCOUNT_NOT_EXPENSE"
LINES_DONT_MATCH_SUBTOTAL = "LINES_DONT_MATCH_SUBTOTAL"
TOTAL_MISMATCH = "TOTAL_MISMATCH"
LINES_DONT_MATCH_INVOICE = "LINES_DONT_MATCH_INVOICE"
# Held here rather than by a critical extraction rule, which would pay for a Sonnet retry.
UNSUPPORTED_COUNTRY = "UNSUPPORTED_COUNTRY"
UNSUPPORTED_CURRENCY = "UNSUPPORTED_CURRENCY"
POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"


@dataclass(frozen=True)
class ProposedLine:
    description: str
    amount: Decimal
    account_id: str
    account_name: str = ""


@dataclass
class Proposal:
    status: str  # "proposed" (ready for a human to approve) or "needs_review"
    vendor_id: str = ""
    vendor_name: str = ""
    txn_date: str = ""
    ref: str = ""  # CFDI UUID when there is one
    currency: str = ""
    lines: list[ProposedLine] = field(default_factory=list)
    total: Decimal = Decimal("0")
    reason: str = ""  # the agent's one-line explanation
    issues: list[str] = field(default_factory=list)
    cost_usd: Decimal = Decimal("0")
    model: str = ""
    prompt: str = ""  # agent prompt version (posting.PROMPTS key), so a result says what ran
    turns: int = 0
    tool_calls: list[str] = field(default_factory=list)  # names only: inputs may hold invoice data
    answer: dict[str, Any] = field(default_factory=dict)  # the agent's propose_bill input, kept
    # so the executor can re-check it against live books after approval

    @property
    def needs_only_vendor_confirmation(self) -> bool:
        """The only problem is that the books can't confirm the vendor's tax ID: a person can."""
        return self.status == "needs_review" and self.issues == [VENDOR_TAX_ID_UNVERIFIED]

    def to_dict(self) -> dict[str, Any]:
        """Plain types for DynamoDB or JSON: Decimals become strings."""
        data = asdict(self)
        data["total"] = str(self.total)
        data["cost_usd"] = str(self.cost_usd)
        data["lines"] = [{**line, "amount": str(line["amount"])} for line in data["lines"]]
        return data


def _money(value: Any) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() else None


def _cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _invoice_amounts(items: list[LineItem], subtotal: Decimal) -> list[Decimal]:
    """The invoice's line amounts as the bill carries them: in cents. A CFDI may use six
    decimals, and rounding line by line can move the sum away from a correct subtotal, so that
    difference goes to the largest line. Lines already in cents are never adjusted."""
    amounts = [_cents(item.amount) for item in items]
    exact = sum((item.amount for item in items), Decimal("0"))
    finer_than_cents = any(item.amount != _cents(item.amount) for item in items)
    if finer_than_cents and abs(exact - subtotal) <= TOLERANCE:
        largest = amounts.index(max(amounts))
        amounts[largest] += _cents(subtotal) - sum(amounts, Decimal("0"))
    return amounts


def build_proposal(answer: dict[str, Any], invoice: Invoice, books: Books) -> Proposal:
    """Turn the agent's propose_bill input into a checked Proposal."""
    issues: list[str] = []
    proposal = Proposal(
        status="needs_review",
        txn_date=invoice.issue_date.isoformat(),
        ref=invoice.uuid or "",
        currency=invoice.currency,
        reason=str(answer.get("reason", ""))[:500],
        answer=answer,
    )
    if answer.get("decision") != "propose":
        issues.append(AGENT_ASKED_REVIEW)
    if invoice.country not in SUPPORTED_COUNTRIES:
        issues.append(UNSUPPORTED_COUNTRY)
    if invoice.currency not in KNOWN_CURRENCIES:
        issues.append(UNSUPPORTED_CURRENCY)

    # Vendor: must exist, and its stored tax ID must be the invoice issuer's (or end the same
    # way, when the books show it masked).
    vendor = books.get_vendor(str(answer.get("vendor_id", "")))
    if vendor is None:
        issues.append(VENDOR_NOT_FOUND)
    else:
        proposal.vendor_id, proposal.vendor_name = vendor.id, vendor.name
        match = tax_id_match(vendor.tax_id, invoice.issuer_tax_id)
        if match is False:
            issues.append(VENDOR_TAX_ID_MISMATCH)
        elif match is None:
            issues.append(VENDOR_TAX_ID_UNVERIFIED)

    # Expense lines: every account must be a real expense account; amounts must parse.
    expense_ids = {a.id for a in books.expense_accounts()}
    raw_lines = answer.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        issues.append(BAD_PROPOSAL)
        raw_lines = []
    for raw in raw_lines:
        amount = _money(raw.get("amount")) if isinstance(raw, dict) else None
        if amount is None:
            issues.append(BAD_PROPOSAL)
            continue
        account_id = str(raw.get("account_id", ""))
        account = books.get_account(account_id)
        if account is None or account_id not in expense_ids:
            issues.append(ACCOUNT_NOT_EXPENSE)
        proposal.lines.append(
            ProposedLine(
                description=str(raw.get("description", ""))[:200],
                amount=amount,
                account_id=account_id,
                account_name=account.name if account else "",
            )
        )
    # A matching sum is not enough: each line must carry the invoice's amount, in its order, or an
    # amount can end up in another line's account. When they match, the bill takes the invoice's
    # own text and amount: the model's wording is checked by nothing.
    if invoice.line_items:
        if [_cents(line.amount) for line in proposal.lines] != [
            _cents(item.amount) for item in invoice.line_items
        ]:
            issues.append(LINES_DONT_MATCH_INVOICE)
        else:
            amounts = _invoice_amounts(invoice.line_items, invoice.subtotal)
            proposal.lines = [
                replace(line, description=item.description[:200], amount=amount)
                for line, item, amount in zip(
                    proposal.lines, invoice.line_items, amounts, strict=True
                )
            ]
    if (
        abs(sum((line.amount for line in proposal.lines), Decimal("0")) - invoice.subtotal)
        > TOLERANCE
    ):
        issues.append(LINES_DONT_MATCH_SUBTOTAL)

    # Tax line: chosen by code from the issuer's country, never by the model.
    # MX: IVA you can credit is an asset; US: sales tax paid is an expense.
    tax_amount = _cents(invoice.tax_total)
    if tax_amount > 0 and invoice.country in SUPPORTED_COUNTRIES:
        tax = books.tax_account(invoice.country)
        label = "IVA" if invoice.country == "MX" else "Sales tax"
        proposal.lines.append(ProposedLine(label, tax_amount, tax.id, tax.name))
    proposal.total = sum((line.amount for line in proposal.lines), Decimal("0"))
    if abs(proposal.total - invoice.total) > TOLERANCE:
        issues.append(TOTAL_MISMATCH)

    # Duplicate: same CFDI UUID, or same date and total, already in the vendor's bills.
    if vendor is not None:
        # The latest bills find a repeated UUID; the date's bills find an older same-total one.
        for bill in [
            *books.recent_bills(vendor.id, limit=DUPLICATE_LOOKBACK),
            *books.bills_on(vendor.id, invoice.issue_date),
        ]:
            same_ref = bool(invoice.uuid) and bill.ref.upper() == invoice.uuid
            # A written bill can be a cent away from the invoice total (rounded lines).
            same_amount = (
                bill.txn_date == invoice.issue_date and abs(bill.total - invoice.total) <= TOLERANCE
            )
            if same_ref or same_amount:
                issues.append(POSSIBLE_DUPLICATE)
                break

    proposal.issues = list(dict.fromkeys(issues))  # keep order, drop repeats
    proposal.status = "proposed" if not proposal.issues else "needs_review"
    return proposal
