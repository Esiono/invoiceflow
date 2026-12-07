from datetime import date
from decimal import Decimal

from invoiceflow.extraction.baseline import extract_from_text

TEXT = """FACTURA (CFDI 4.0)
Folio fiscal: 8DA0365B-F898-47B9-805C-ACEC877409A9
Fecha de emisión: 28/08/2026
Emisor
GRUPO RÍOS Y OJEDA
RFC: WAS18030511M
Receptor
TIMOTEO GAONA MELÉNDEZ
RFC: EAS93081881S
Cant.   Descripción   Valor unitario   Importe
10   Servicio de consultoría   16,021.27   160,212.70
Subtotal: $160,212.70 MXN
IVA trasladado: $25,634.03 MXN
Total: $185,846.73 MXN
"""


def test_reads_all_header_fields_from_a_clean_text_layer():
    inv = extract_from_text(TEXT)
    assert inv.uuid == "8DA0365B-F898-47B9-805C-ACEC877409A9"
    assert (inv.issuer_tax_id, inv.receiver_tax_id) == ("WAS18030511M", "EAS93081881S")
    assert inv.issuer_name == "GRUPO RÍOS Y OJEDA"
    assert inv.receiver_name == "TIMOTEO GAONA MELÉNDEZ"
    assert inv.issue_date == date(2026, 8, 28)
    assert (inv.subtotal, inv.tax_total, inv.total) == (
        Decimal("160212.70"),
        Decimal("25634.03"),
        Decimal("185846.73"),
    )
    assert inv.line_items == []  # baseline does not attempt tables


def test_known_weakness_word_total_inside_a_description():
    """Documented failure: an item named '... total ...' is matched before the real Total."""
    text = TEXT.replace("Servicio de consultoría", "Servicio total")
    assert extract_from_text(text).total == Decimal("16021.27")


def test_empty_text_returns_empty_fields_not_an_exception():
    inv = extract_from_text("")
    assert inv.issuer_tax_id == "" and inv.total == Decimal(0)


US_TEXT = """INVOICE
Invoice #: INV-0001
Invoice Date: 05/03/2026
From
Acme Supply LLC
EIN: 12-3456789
Bill To
DISTRIBUIDORA DEL NORTE
RFC: DNO010101AB1
Qty   Description   Rate   Amount
2   Steel brackets   $50.00   $100.00
Subtotal: $100.00
Sales Tax (8.25%): $8.25
Total Due: $108.25 USD
"""


def test_us_invoice_reads_ein_us_date_order_and_mexican_buyer():
    inv = extract_from_text(US_TEXT)
    assert inv.country == "US"
    assert (inv.issuer_tax_id, inv.receiver_tax_id) == ("12-3456789", "DNO010101AB1")
    assert inv.issue_date == date(2026, 5, 3)  # MM/DD on a US invoice
    assert (inv.issuer_name, inv.receiver_name) == ("Acme Supply LLC", "DISTRIBUIDORA DEL NORTE")
    assert (inv.subtotal, inv.tax_total, inv.total) == (
        Decimal("100.00"),
        Decimal("8.25"),
        Decimal("108.25"),
    )


def test_same_numeric_date_reads_day_first_on_a_mexican_invoice():
    assert extract_from_text(TEXT.replace("28/08/2026", "05/03/2026")).issue_date == date(
        2026, 3, 5
    )


def test_dollar_sign_without_code_is_usd_on_a_us_invoice_and_written_month_parses():
    text = US_TEXT.replace(" USD", "").replace("Invoice Date: 05/03/2026", "Date: May 3, 2026")
    inv = extract_from_text(text)
    assert inv.currency == "USD" and inv.issue_date == date(2026, 5, 3)
