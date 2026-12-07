from datetime import date
from decimal import Decimal

from invoiceflow.evaluation.metrics import (
    aggregate,
    field_matches,
    line_item_score,
    norm_text,
    score_document,
)
from invoiceflow.extraction.schema import Invoice, LineItem


def make(**overrides) -> Invoice:
    base = dict(
        country="MX",
        uuid="AAAA0000-0000-4000-8000-000000000000",
        issuer_tax_id="ABC010101AB1",
        issuer_name="Papelería del Norte, S.A. de C.V.",
        receiver_tax_id="XAXX010101000",
        receiver_name="Público en general",
        issue_date=date(2026, 11, 3),
        currency="MXN",
        subtotal=Decimal("1000.00"),
        tax_total=Decimal("80.00"),
        total=Decimal("1080.00"),
        line_items=[LineItem(description="Papel", quantity=1, unit_price=1000, amount=1000)],
    )
    base.update(overrides)
    return Invoice(**base)


def test_names_ignore_accents_case_and_punctuation():
    assert norm_text("Papelería del Norte, S.A. de C.V.") == "papeleria del norte s a de c v"
    assert field_matches(
        "issuer_name", "PAPELERIA DEL NORTE S.A. DE C.V.", "Papelería del Norte, S.A. de C.V."
    )


def test_money_compared_to_the_cent():
    assert field_matches("total", Decimal("1080"), Decimal("1080.00"))
    assert field_matches("total", Decimal("1080.004"), Decimal("1080.00"))
    assert not field_matches("total", Decimal("1080.00"), Decimal("1080.01"))


def test_tax_ids_case_insensitive():
    assert field_matches("issuer_tax_id", "abc010101ab1", "ABC010101AB1")


def test_line_items_punish_extra_predictions():
    exp = make().line_items
    extra = exp + [LineItem(description="Extra", quantity=1, unit_price=1, amount=1)]
    assert line_item_score(exp, exp) == 1.0
    assert line_item_score(exp, extra) == 0.5
    assert line_item_score(exp, []) == 0.0
    assert line_item_score([], []) == 1.0


def test_document_and_aggregate_scores():
    good = score_document("a", make(), make())
    bad = score_document("b", make(), make(total=Decimal("1.00")))
    missing = score_document("c", make(), None, "boom")
    assert good.header_exact and not bad.header_exact and missing.error == "boom"
    report = aggregate("test", "unit", [good, bad, missing])
    assert report.field_accuracy["total"] == 1 / 3
    assert report.field_accuracy["uuid"] == 2 / 3
    assert report.header_exact_rate == 1 / 3
    assert report.errors == 1
    assert report.failures == ["b", "c"]
