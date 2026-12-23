from datetime import date
from decimal import Decimal

from invoiceflow.extraction.schema import Invoice, LineItem
from invoiceflow.validation.rules import has_critical, validate


def make(**overrides) -> Invoice:
    base = dict(
        country="MX",
        uuid="6F1C2A7E-1B2C-4D3E-8F90-0A1B2C3D4E5F",
        issuer_tax_id="ABC010101AB1",
        issuer_name="Papeleria del Norte",
        receiver_tax_id="XAXX010101000",
        receiver_name="Publico en general",
        issue_date=date(2026, 11, 3),
        currency="MXN",
        subtotal=Decimal("1000.00"),
        tax_total=Decimal("80.00"),
        total=Decimal("1080.00"),
        line_items=[
            LineItem(
                description="Papel",
                quantity=Decimal(2),
                unit_price=Decimal("500.00"),
                amount=Decimal("1000.00"),
            )
        ],
    )
    base.update(overrides)
    return Invoice(**base)


def codes(inv: Invoice) -> set[str]:
    return {i.code for i in validate(inv)}


def test_consistent_invoice_has_no_issues():
    assert validate(make()) == []


def test_total_mismatch_is_critical():
    issues = validate(make(total=Decimal("1100.00")))
    assert "TOTAL_MISMATCH" in {i.code for i in issues}
    assert has_critical(issues)


def test_one_cent_rounding_is_tolerated():
    assert "TOTAL_MISMATCH" not in codes(make(total=Decimal("1080.01")))


def test_items_not_adding_to_subtotal_is_critical():
    assert "ITEMS_SUM_MISMATCH" in codes(make(subtotal=Decimal("900.00"), total=Decimal("980.00")))


def test_item_math_is_flagged_but_not_critical():
    item = LineItem(
        description="Papel",
        quantity=Decimal(3),
        unit_price=Decimal("500.00"),
        amount=Decimal("1000.00"),
    )
    issues = validate(make(line_items=[item]))
    assert {i.code for i in issues} == {"ITEM_MATH"}
    assert not has_critical(issues)


def test_bad_uuid_format_is_non_critical():
    issues = validate(make(uuid="1234"))
    assert {i.code for i in issues} == {"UUID_FORMAT"}
    assert not has_critical(issues)


def test_malformed_issuer_tax_id_is_critical():
    assert has_critical(validate(make(issuer_tax_id="NOT-AN-RFC")))
    assert has_critical(validate(us(issuer_tax_id="ABC010101AB1")))


def test_malformed_receiver_tax_id_stays_non_critical():
    issues = validate(make(receiver_tax_id="NOT-AN-RFC"))
    assert {i.code for i in issues} == {"TAX_ID_FORMAT"}
    assert not has_critical(issues)


def test_non_positive_total_is_critical():
    inv = make(subtotal=Decimal(0), tax_total=Decimal(0), total=Decimal(0), line_items=[])
    assert "NON_POSITIVE_TOTAL" in codes(inv)


def test_mexican_issuer_billing_in_usd_still_gets_the_rfc_check():
    """Regression: the check used to depend on currency == MXN, so USD CFDIs skipped it."""
    assert "TAX_ID_FORMAT" in codes(make(currency="USD", issuer_tax_id="NOT-AN-RFC"))


def test_foreign_buyer_generic_rfc_is_valid():
    assert validate(make(receiver_tax_id="XEXX010101000", receiver_name="ACME INC")) == []


def test_cfdi_without_receiver_rfc_is_flagged():
    assert "TAX_ID_MISSING" in codes(make(receiver_tax_id=""))


def us(**overrides) -> Invoice:
    fields = dict(
        country="US", uuid=None, issuer_tax_id="12-3456789", receiver_tax_id="", currency="USD"
    )
    fields.update(overrides)
    return make(**fields)


def test_us_invoice_without_buyer_tax_id_has_no_issues():
    assert validate(us()) == []


def test_us_invoice_sold_to_a_mexican_buyer_accepts_the_rfc():
    assert validate(us(receiver_tax_id="ABC010101AB1")) == []


def test_us_issuer_needs_an_ein_not_an_rfc():
    assert "TAX_ID_FORMAT" in codes(us(issuer_tax_id="ABC010101AB1"))


def test_unsupported_country_is_flagged_but_not_critical():
    issues = validate(make(country="CA"))
    assert "COUNTRY_UNSUPPORTED" in {i.code for i in issues}
    assert not has_critical(issues)


def test_line_items_that_do_not_add_up_are_critical():
    issues = validate(make(subtotal=Decimal("900.00"), total=Decimal("980.00")))
    assert [(i.code, i.critical) for i in issues] == [("ITEMS_SUM_MISMATCH", True)]
