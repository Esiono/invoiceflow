"""Deterministic CFDI parser: when the XML exists, no LLM is needed (ADR-0003).

The CFDI XML is the legal record of a Mexican invoice. Its PDF is only a printed copy,
so the XML is also the exact ground truth for evaluating PDF extraction.

Uses defusedxml because invoices come from outside: it blocks entity-expansion and
external-entity attacks that the standard library parser does not fully stop.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree.ElementTree import Element

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from invoiceflow.extraction.schema import Invoice, LineItem

CFDI_NAMESPACES = {
    "4.0": "http://www.sat.gob.mx/cfd/4",
    "3.3": "http://www.sat.gob.mx/cfd/3",
}
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"


class CfdiParseError(ValueError):
    """The file is not a CFDI we can post. `code` is the reason shown to the reviewer."""

    def __init__(self, message: str, code: str = "invalid_xml") -> None:
        super().__init__(message)
        self.code = code


def _ns_of(root: Element) -> str:
    if not root.tag.startswith("{"):
        raise CfdiParseError("Root element has no namespace; not a CFDI")
    ns = root.tag[1:].split("}", 1)[0]
    if ns not in CFDI_NAMESPACES.values() or not root.tag.endswith("}Comprobante"):
        raise CfdiParseError(f"Unsupported root {root.tag!r}")
    return ns


def _required(el: Element | None, attr: str, where: str) -> str:
    if el is None:
        raise CfdiParseError(f"Missing element {where}")
    value = el.get(attr)
    if value is None:
        raise CfdiParseError(f"Missing attribute {where}@{attr}")
    return value


def parse_cfdi_root(root: Element) -> Invoice:
    ns = _ns_of(root)
    q = f"{{{ns}}}"

    # Only an income CFDI ("I") is a bill to pay. A credit note ("E") has the same totals.
    if root.get("TipoDeComprobante") != "I":
        raise CfdiParseError("CFDI type is not income (I)", "unsupported_cfdi_type")

    emisor = root.find(f"{q}Emisor")
    receptor = root.find(f"{q}Receptor")
    impuestos = root.find(f"{q}Impuestos")  # top-level summary only, not per-concept
    timbre = root.find(f"{q}Complemento/{{{TFD_NS}}}TimbreFiscalDigital")

    if timbre is None or not timbre.get("UUID"):
        raise CfdiParseError("CFDI has no stamped UUID", "cfdi_not_stamped")

    items = [
        LineItem(
            description=_required(c, "Descripcion", "Concepto"),
            quantity=Decimal(_required(c, "Cantidad", "Concepto")),
            unit_price=Decimal(_required(c, "ValorUnitario", "Concepto")),
            amount=Decimal(_required(c, "Importe", "Concepto")),
        )
        for c in root.findall(f"{q}Conceptos/{q}Concepto")
    ]

    # Element truthiness means "has children", so compare with None explicitly.
    tax_total = (
        Decimal(impuestos.get("TotalImpuestosTrasladados", "0"))
        if impuestos is not None
        else Decimal(0)
    )

    return Invoice(
        country="MX",  # a CFDI is always issued by a Mexican taxpayer
        uuid=timbre.get("UUID").upper(),
        issuer_tax_id=_required(emisor, "Rfc", "Emisor"),
        issuer_name=emisor.get("Nombre", "") if emisor is not None else "",
        receiver_tax_id=_required(receptor, "Rfc", "Receptor"),
        receiver_name=receptor.get("Nombre", "") if receptor is not None else "",
        issue_date=datetime.fromisoformat(_required(root, "Fecha", "Comprobante")).date(),
        currency=root.get("Moneda", "MXN"),
        subtotal=Decimal(_required(root, "SubTotal", "Comprobante")),
        tax_total=tax_total,
        total=Decimal(_required(root, "Total", "Comprobante")),
        line_items=items,
    )


def parse_cfdi_bytes(data: bytes) -> Invoice:
    try:
        root = SafeET.fromstring(data, forbid_dtd=True)  # a CFDI never has a DTD
    except DefusedXmlException:
        raise CfdiParseError("XML with a DTD or entities") from None
    except SafeET.ParseError as exc:
        raise CfdiParseError(f"Invalid XML: {exc}") from exc
    try:
        return parse_cfdi_root(root)
    except CfdiParseError:
        raise
    except (InvalidOperation, ValueError):  # pydantic's ValidationError is a ValueError
        # A value that isn't a number or a date: the document goes to a person. The message
        # leaves the value out, so no invoice data reaches logs or the workflow.
        raise CfdiParseError("Invalid value in CFDI") from None


def parse_cfdi_file(path: Path) -> Invoice:
    return parse_cfdi_bytes(path.read_bytes())
