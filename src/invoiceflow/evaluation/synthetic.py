"""Synthetic CFDI 4.0 invoices: XML (ground truth) + a printed PDF (the input to extract).

Why synthetic: real invoices hold personal data and cannot be published. Synthetic ones
make the eval reproducible in CI. Real invoices (data/private/) are evaluated with the
same runner, and both numbers are reported separately.

Realism choices: Spanish labels, three PDF layouts, 16% IVA and the 8% border-region
rate (Mexicali is in the region fronteriza), 1-6 line items, MXN and some USD.
The XML is not signed or stamped by SAT; it only needs the fields we evaluate.
"""

from __future__ import annotations

import random
import string
import uuid as uuidlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring

from faker import Faker
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

from invoiceflow.extraction.schema import Invoice, LineItem

CFDI_NS = "http://www.sat.gob.mx/cfd/4"
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"
CENT = Decimal("0.01")
LAYOUTS = ("classic", "totals_first", "compact_en")


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _rfc(rng: random.Random, moral: bool) -> str:
    """Format-valid RFC: 3 letters (company) or 4 (person) + YYMMDD + 3-char homoclave."""
    letters = "".join(rng.choices(string.ascii_uppercase, k=3 if moral else 4))
    born = date(1970, 1, 1) + timedelta(days=rng.randint(0, 18_000))
    homoclave = "".join(rng.choices(string.ascii_uppercase + string.digits, k=3))
    return f"{letters}{born:%y%m%d}{homoclave}"


@dataclass(frozen=True)
class SyntheticInvoice:
    doc_id: str
    layout: str
    invoice: Invoice


def make_invoice(rng: random.Random, fake: Faker, doc_id: str) -> SyntheticInvoice:
    n_items = rng.randint(1, 6)
    items = []
    for _ in range(n_items):
        qty = Decimal(rng.choice([1, 1, 1, 2, 3, 5, 10, 12]))
        unit = _money(Decimal(rng.randint(1500, 2_500_000)) / 100)
        items.append(
            LineItem(
                description=fake.catch_phrase()[:60],
                quantity=qty,
                unit_price=unit,
                amount=_money(qty * unit),
            )
        )
    subtotal = _money(sum((i.amount for i in items), Decimal(0)))
    rate = Decimal("0.08") if rng.random() < 0.3 else Decimal("0.16")
    tax = _money(subtotal * rate)
    issued = date(2026, 1, 1) + timedelta(days=rng.randint(0, 330))
    inv = Invoice(
        uuid=str(uuidlib.UUID(int=rng.getrandbits(128), version=4)).upper(),
        issuer_tax_id=_rfc(rng, moral=True),
        issuer_name=fake.company().upper(),
        receiver_tax_id=_rfc(rng, moral=rng.random() < 0.5),
        receiver_name=fake.name().upper(),
        issue_date=issued,
        currency="USD" if rng.random() < 0.15 else "MXN",
        subtotal=subtotal,
        tax_total=tax,
        total=subtotal + tax,
        line_items=items,
    )
    return SyntheticInvoice(doc_id=doc_id, layout=rng.choice(LAYOUTS), invoice=inv)


def to_cfdi_xml(inv: Invoice) -> bytes:
    """Minimal CFDI 4.0 with the fields our parser and eval use."""
    ns = {"xmlns:cfdi": CFDI_NS, "xmlns:tfd": TFD_NS}
    root = Element(
        "cfdi:Comprobante",
        {
            **ns,
            "Version": "4.0",
            "Fecha": datetime.combine(inv.issue_date, datetime.min.time())
            .replace(hour=10)
            .isoformat(),
            "SubTotal": f"{inv.subtotal:.2f}",
            "Moneda": inv.currency,
            "Total": f"{inv.total:.2f}",
            "TipoDeComprobante": "I",
            "Exportacion": "01",
            "LugarExpedicion": "21100",
        },
    )
    SubElement(
        root,
        "cfdi:Emisor",
        {"Rfc": inv.issuer_tax_id, "Nombre": inv.issuer_name, "RegimenFiscal": "601"},
    )
    SubElement(
        root,
        "cfdi:Receptor",
        {
            "Rfc": inv.receiver_tax_id,
            "Nombre": inv.receiver_name,
            "DomicilioFiscalReceptor": "21100",
            "RegimenFiscalReceptor": "612",
            "UsoCFDI": "G03",
        },
    )
    conceptos = SubElement(root, "cfdi:Conceptos")
    for item in inv.line_items:
        SubElement(
            conceptos,
            "cfdi:Concepto",
            {
                "ClaveProdServ": "01010101",
                "Cantidad": f"{item.quantity}",
                "ClaveUnidad": "H87",
                "Descripcion": item.description,
                "ValorUnitario": f"{item.unit_price:.2f}",
                "Importe": f"{item.amount:.2f}",
                "ObjetoImp": "02",
            },
        )
    SubElement(root, "cfdi:Impuestos", {"TotalImpuestosTrasladados": f"{inv.tax_total:.2f}"})
    complemento = SubElement(root, "cfdi:Complemento")
    SubElement(
        complemento,
        "tfd:TimbreFiscalDigital",
        {"Version": "1.1", "UUID": inv.uuid or "", "FechaTimbrado": f"{inv.issue_date}T10:05:00"},
    )
    return tostring(root, encoding="utf-8", xml_declaration=True)


def _fmt(amount: Decimal, currency: str) -> str:
    return f"${amount:,.2f} {currency}"


def render_pdf(doc: SyntheticInvoice, path: Path) -> None:
    """Text-based PDF in one of three layouts, so a fixed regex cannot fit all of them."""
    inv = doc.invoice
    c = canvas.Canvas(str(path), pagesize=LETTER)
    c.setTitle(f"Factura {doc.doc_id}")
    english = doc.layout == "compact_en"
    y = 750

    def line(text: str, x: int = 50, size: int = 10, bold: bool = False) -> None:
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, y, text)
        y -= size + 6

    line("INVOICE (CFDI 4.0)" if english else "FACTURA (CFDI 4.0)", size=16, bold=True)
    line(f"{'Tax folio' if english else 'Folio fiscal'}: {inv.uuid}")
    line(f"{'Date' if english else 'Fecha de emisión'}: {inv.issue_date:%d/%m/%Y}")
    y -= 6

    def parties() -> None:
        line("Seller" if english else "Emisor", bold=True)
        line(f"{inv.issuer_name}")
        line(f"RFC: {inv.issuer_tax_id}")
        y_shift = 6
        nonlocal y
        y -= y_shift
        line("Bill to" if english else "Receptor", bold=True)
        line(f"{inv.receiver_name}")
        line(f"RFC: {inv.receiver_tax_id}")
        y -= y_shift

    def totals() -> None:
        tax_label = "Tax (IVA)" if english else "IVA trasladado"
        line(f"Subtotal: {_fmt(inv.subtotal, inv.currency)}")
        line(f"{tax_label}: {_fmt(inv.tax_total, inv.currency)}")
        line(f"Total: {_fmt(inv.total, inv.currency)}", bold=True)

    def items() -> None:
        header = (
            "Qty   Description   Unit price   Amount"
            if english
            else "Cant.   Descripción   Valor unitario   Importe"
        )
        line(header, bold=True)
        for it in inv.line_items:
            line(f"{it.quantity}   {it.description}   {it.unit_price:,.2f}   {it.amount:,.2f}")
        nonlocal y
        y -= 6

    if doc.layout == "totals_first":
        totals()
        parties()
        items()
    else:
        parties()
        items()
        totals()
    line(f"{'Currency' if english else 'Moneda'}: {inv.currency}", size=8)
    c.showPage()
    c.save()


def scan_pdf(src: Path, dst: Path, rng: random.Random) -> None:
    """Turn a text PDF into an image-only PDF that looks scanned: no text layer,
    slight rotation, noise and blur. This is what phone photos and scanners produce."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    pdf = pdfium.PdfDocument(str(src))
    try:
        img = pdf[0].render(scale=150 / 72).to_pil().convert("L")
    finally:
        pdf.close()
    img = img.rotate(rng.uniform(-1.5, 1.5), expand=True, fillcolor=255, resample=Image.BICUBIC)
    img = Image.blend(img, Image.effect_noise(img.size, 18), 0.08)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    img.save(dst, "PDF", resolution=150)


def generate(out_dir: Path, n: int, seed: int = 42) -> list[SyntheticInvoice]:
    """Write n XML+PDF pairs to out_dir, plus scanned copies to <out_dir>_scanned.

    Same seed -> same files, so CI and your PC agree.
    """
    scanned_dir = out_dir.with_name(out_dir.name + "_scanned")
    out_dir.mkdir(parents=True, exist_ok=True)
    scanned_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    fake = Faker("es_MX")
    fake.seed_instance(seed)
    docs = []
    for i in range(n):
        doc = make_invoice(rng, fake, f"syn-{i:04d}")
        xml = to_cfdi_xml(doc.invoice)
        (out_dir / f"{doc.doc_id}.xml").write_bytes(xml)
        (scanned_dir / f"{doc.doc_id}.xml").write_bytes(xml)
        render_pdf(doc, out_dir / f"{doc.doc_id}.pdf")
        scan_pdf(out_dir / f"{doc.doc_id}.pdf", scanned_dir / f"{doc.doc_id}.pdf", rng)
        docs.append(doc)
    return docs
