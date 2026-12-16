"""The agent eval's cases must be internally consistent, or the eval measures the wrong thing."""

from collections import Counter
from decimal import Decimal

from invoiceflow.agent.proposal import build_proposal
from invoiceflow.evaluation.agent_cases import build, score
from invoiceflow.validation.rules import has_critical, validate


def test_case_mix_is_fixed_and_deterministic():
    _, cases = build()
    assert Counter(c.kind for c in cases) == {
        "known": 12,
        "variant": 8,
        "new_kind": 4,
        "unknown": 6,
        "duplicate": 6,
        "lookalike": 4,
        "no_tax_id": 4,
    }
    _, again = build()
    assert [c.invoice for c in cases] == [c.invoice for c in again]


def test_every_invoice_passes_the_extraction_rules():
    _, cases = build()
    for c in cases:
        assert not has_critical(validate(c.invoice)), c.case_id


def answer(case):
    """The ideal agent: right vendor and accounts, needs_review where expected."""
    lines = [
        {"description": i.description, "amount": str(i.amount), "account_id": a}
        for i, a in zip(case.invoice.line_items, case.expected_accounts or ["62"] * 9, strict=False)
    ]
    decision = "propose" if case.expected_status in ("proposed", "confirm") else "needs_review"
    return {
        "decision": decision,
        "vendor_id": case.expected_vendor or "",
        "lines": lines,
        "reason": "",
    }


def test_ideal_answers_score_fully_correct_and_code_agrees():
    books, cases = build()
    for c in cases:
        p = build_proposal(answer(c), c.invoice, books)
        s = score(c, p)
        assert s.fully_ok, (c.case_id, p.issues)


def test_code_alone_catches_duplicates_and_lookalikes_even_if_the_agent_proposes():
    books, cases = build()
    for c in cases:
        if c.kind not in ("duplicate", "lookalike"):
            continue
        vendor = c.expected_vendor or next(
            v.id for v in books.vendors if v.name == c.invoice.issuer_name
        )
        a = answer(c) | {"decision": "propose", "vendor_id": vendor}
        a["lines"] = [{"description": "x", "amount": str(c.invoice.subtotal), "account_id": "62"}]
        p = build_proposal(a, c.invoice, books)
        assert p.status == "needs_review", c.case_id


def test_totals_add_up():
    _, cases = build()
    for c in cases:
        inv = c.invoice
        assert sum((i.amount for i in inv.line_items), Decimal(0)) == inv.subtotal
        assert inv.subtotal + inv.tax_total == inv.total


def test_first_40_cases_are_unchanged_so_old_results_still_compare():
    _, cases = build()
    assert [c.kind for c in cases[:40]].count("no_tax_id") == 0
    assert cases[0].case_id == "known-00" and cases[39].kind == "lookalike"
