from datetime import date
from decimal import Decimal

import pytest

from invoiceflow.extraction.cfdi_xml import CfdiParseError, parse_cfdi_bytes

CFDI_40 = b"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
  xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
  Version="4.0" TipoDeComprobante="I" Fecha="2026-11-03T10:15:00"
  SubTotal="1000.00" Moneda="MXN" Total="1080.00">
  <cfdi:Emisor Rfc="ABC010101AB1" Nombre="PAPELERIA DEL NORTE" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="XAXX010101000" Nombre="PUBLICO EN GENERAL" UsoCFDI="S01"/>
  <cfdi:Conceptos>
    <cfdi:Concepto Cantidad="2" Descripcion="Resma papel carta" ValorUnitario="500.00"
      Importe="1000.00">
      <cfdi:Impuestos><cfdi:Traslados>
        <cfdi:Traslado Base="1000.00" Importe="80.00"/>
      </cfdi:Traslados></cfdi:Impuestos>
    </cfdi:Concepto>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="80.00"/>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital UUID="6f1c2a7e-1b2c-4d3e-8f90-0a1b2c3d4e5f"/>
  </cfdi:Complemento>
</cfdi:Comprobante>"""


def test_parses_cfdi_40_header_and_items():
    inv = parse_cfdi_bytes(CFDI_40)
    assert inv.uuid == "6F1C2A7E-1B2C-4D3E-8F90-0A1B2C3D4E5F"
    assert inv.issuer_tax_id == "ABC010101AB1"
    assert inv.receiver_name == "PUBLICO EN GENERAL"
    assert inv.issue_date == date(2026, 11, 3)
    assert (inv.subtotal, inv.tax_total, inv.total) == (
        Decimal("1000.00"),
        Decimal("80.00"),
        Decimal("1080.00"),
    )
    assert len(inv.line_items) == 1
    assert inv.line_items[0].quantity == Decimal("2")


def test_tax_total_uses_top_level_summary_not_item_taxes():
    # The per-concept Traslado (80.00) must not be double counted.
    assert parse_cfdi_bytes(CFDI_40).tax_total == Decimal("80.00")


def test_accepts_cfdi_33_namespace():
    old = CFDI_40.replace(b"http://www.sat.gob.mx/cfd/4", b"http://www.sat.gob.mx/cfd/3")
    assert parse_cfdi_bytes(old).total == Decimal("1080.00")


def test_rejects_non_cfdi_xml():
    with pytest.raises(CfdiParseError):
        parse_cfdi_bytes(b"<invoice><total>1</total></invoice>")


def test_rejects_malformed_xml():
    with pytest.raises(CfdiParseError):
        parse_cfdi_bytes(b"<cfdi:Comprobante")


def test_blocks_entity_expansion_attack():
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>
<x>&b;</x>"""
    with pytest.raises(CfdiParseError) as exc:
        parse_cfdi_bytes(bomb)
    assert exc.value.code == "invalid_xml"


@pytest.mark.parametrize(
    "old,new",
    [
        (b'SubTotal="1000.00"', b'SubTotal="abc"'),
        (b'Fecha="2026-11-03T10:15:00"', b'Fecha="not-a-date"'),
        (b'Cantidad="2"', b'Cantidad="two"'),
    ],
)
def test_unreadable_values_raise_a_parse_error_without_the_value(old, new):
    with pytest.raises(CfdiParseError) as exc:
        parse_cfdi_bytes(CFDI_40.replace(old, new))
    assert new.split(b'"')[1].decode() not in str(exc.value)  # errors carry no invoice data


@pytest.mark.parametrize(
    "old,new,code",
    [
        (b'TipoDeComprobante="I"', b'TipoDeComprobante="E"', "unsupported_cfdi_type"),
        (b'TipoDeComprobante="I"', b"", "unsupported_cfdi_type"),
        (b'UUID="6f1c2a7e-1b2c-4d3e-8f90-0a1b2c3d4e5f"', b"", "cfdi_not_stamped"),
        (b"<cfdi:Comprobante ", b"<!DOCTYPE x><cfdi:Comprobante ", "invalid_xml"),
    ],
    ids=["credit_note", "type_missing", "no_uuid", "dtd"],
)
def test_cfdi_that_is_not_a_stamped_invoice_is_refused(old, new, code):
    assert old in CFDI_40
    with pytest.raises(CfdiParseError) as exc:
        parse_cfdi_bytes(CFDI_40.replace(old, new))
    assert exc.value.code == code
    assert "ABC010101AB1" not in str(exc.value)  # errors carry no invoice data
