from invoiceflow.guardrails.redact import redact


def test_identifiers_are_replaced():
    text = (
        "issuer ABC010101AB1 (EIN 12-3456789) uuid 6F1C2E3A-1B2C-4D5E-8F90-1A2B3C4D5E6F "
        "mail ana.lopez@proveedor.mx tel +52 686 248 2616 account 012345678901"
    )
    out = redact(text)
    for value in (
        "ABC010101AB1",
        "12-3456789",
        "6F1C2E3A",
        "ana.lopez",
        "248 2616",
        "012345678901",
    ):
        assert value not in out
    for placeholder in ("[RFC]", "[EIN]", "[UUID]", "[EMAIL]", "[PHONE]", "[NUMBER]"):
        assert placeholder in out


def test_ordinary_error_text_and_amounts_stay_readable():
    text = "ValidationError: 1 validation error for Invoice total 1160.00 on 2026-03-05"
    assert redact(text) == text


def test_output_is_capped():
    assert len(redact("x" * 1000)) == 300
