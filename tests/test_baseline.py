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
