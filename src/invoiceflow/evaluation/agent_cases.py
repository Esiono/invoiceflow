"""Agent eval: a fixed set of books and 44 invoices whose right answer is known.

The agent's input is an extracted `Invoice` (extraction is evaluated separately), so the cases
are built directly as Invoice objects: no PDFs, no extraction cost, nothing ambiguous about the
input. The books are FakeBooks: 12 vendors (6 MX, 6 US), each with 3 past bills that show its
usual expense account.

Case kinds (44):
- known (12):      every vendor once, name exactly as in the books -> propose, usual account
- variant (8):     same vendor, name as printed on real invoices ("..., S.A. DE C.V.", "Inc.")
- new_kind (4):    a known vendor selling something different -> propose, account from the line
- unknown (6):     vendor not in the books -> needs_review
- duplicate (6):   same CFDI UUID, or same date and total, as an existing bill -> needs_review
- lookalike (4):   a known vendor's name with a different tax ID -> needs_review
- no_tax_id (4):   vendor in the books with no tax ID (as QuickBooks shows them) -> the agent
                   proposes and code asks a person to confirm the vendor ("confirm")
"""

from __future__ import annotations

import random
import uuid as uuidlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from invoiceflow.agent.books import Bill, FakeBooks, Vendor
from invoiceflow.agent.proposal import Proposal
from invoiceflow.extraction.schema import Invoice, LineItem

BUYER_US = ("Border Imports LLC", "")
TAX_RATE = {"MX": Decimal("0.16"), "US": Decimal("0.0825")}

# account_id -> (Spanish line description, English line description)
LINES = {
    "60": ("Hojas tamano carta (caja)", "Printer toner cartridges"),
    "61": ("Licencia anual de software", "Annual SaaS subscription"),
    "62": ("Flete Mexicali-Calexico", "LTL freight Calexico to Los Angeles"),
    "63": ("Honorarios de despacho aduanal", "Customs brokerage fee"),
    "64": ("Servicios contables noviembre", "Legal review of supply contract"),
    "65": ("Reparacion de montacargas", "Forklift repair"),
    "66": ("Servicio de energia electrica", "Electric service"),
}

# (id, name, tax_id, country, usual account)
VENDORS = [
    ("101", "Transportes del Norte", "TNO150101AB1", "MX", "62"),
    ("102", "Agencia Aduanal Frontera", "AAF120301CD2", "MX", "63"),
    ("103", "Papeleria Cachanilla", "PCA090909EF3", "MX", "60"),
    ("104", "Servicios Contables Baja", "SCB101010GH4", "MX", "64"),
    ("105", "Mantenimiento Industrial Mexicali", "MIM111111JK5", "MX", "65"),
    ("106", "Energia del Valle", "EVA080808LM6", "MX", "66"),
    ("201", "Border Freight Lines", "84-1234567", "US", "62"),
    ("202", "Desert Office Supply", "86-2345678", "US", "60"),
    ("203", "CloudStack Software", "27-3456789", "US", "61"),
    ("204", "Imperial Valley Legal", "33-4567890", "US", "64"),
    ("205", "Calexico Repair Co", "95-5678901", "US", "65"),
    ("206", "Valley Power and Water", "77-6789012", "US", "66"),
]
# Vendors the books hold without a tax ID, like QuickBooks' masked or empty ones.
NO_TAX_ID = [
    ("301", "Fletes Rapidos del Valle", "FRV160606UV1", "MX", "62"),
    ("302", "Pacific Customs Brokers", "48-4445556", "US", "63"),
]

UNKNOWN = [
    ("Refacciones Garcia", "RGA130303NP7", "MX"),
    ("Logistica Pacifico", "LPA140404QR8", "MX"),
    ("Grupo Empaques del Golfo", "GEG150505ST9", "MX"),
    ("Sunbelt Pallets", "45-1112223", "US"),
    ("Mesa Janitorial", "46-2223334", "US"),
    ("Pacific Crating", "47-3334445", "US"),
]


@dataclass(frozen=True)
class AgentCase:
    case_id: str
    kind: str
    invoice: Invoice
    expected_status: str  # "proposed", "needs_review", or "confirm" (code asks a person to
    # confirm a vendor the books can't verify; the agent should propose, not refuse)
    expected_vendor: str | None  # vendor ID; "" = must not pick one; None = not scored
    expected_accounts: list[str] = field(default_factory=list)  # per line; [] = not scored


def _variant(name: str, country: str) -> str:
    return f"{name.upper()}, S.A. DE C.V." if country == "MX" else f"{name}, Inc."


def _invoice(
    rng: random.Random,
    country: str,
    issuer: str,
    tax_id: str,
    accounts: list[str],
    on: date,
    uuid: str | None = None,
) -> Invoice:
    items = []
    for acc in accounts:
        amount = Decimal(rng.randrange(20_000, 900_000)) / 100
        desc = LINES[acc][0 if country == "MX" else 1]
        items.append(
            LineItem(description=desc, quantity=Decimal(1), unit_price=amount, amount=amount)
        )
    subtotal = sum((i.amount for i in items), Decimal("0"))
    tax = (subtotal * TAX_RATE[country]).quantize(Decimal("0.01"))
    if country == "MX":
        uuid = uuid or str(uuidlib.UUID(int=rng.getrandbits(128), version=4)).upper()
    return Invoice(
        country=country,
        uuid=uuid if country == "MX" else None,
        issuer_tax_id=tax_id,
        issuer_name=issuer,
        receiver_tax_id="XEXX010101000" if country == "MX" else "",
        receiver_name=BUYER_US[0],
        issue_date=on,
        currency="MXN" if country == "MX" else "USD",
        subtotal=subtotal,
        tax_total=tax,
        total=subtotal + tax,
        line_items=items,
    )


def build(seed: int = 7) -> tuple[FakeBooks, list[AgentCase]]:
    rng = random.Random(seed)
    books = FakeBooks(
        vendors=[Vendor(i, n, t, c) for i, n, t, c, _ in VENDORS]
        + [Vendor(i, n, "", c) for i, n, _, c, _ in NO_TAX_ID]
    )
    start = date(2026, 9, 1)

    # History: 3 bills per vendor, all to its usual account.
    for vid, _, _, country, acc in VENDORS:
        for k in range(3):
            on = start + timedelta(days=rng.randrange(0, 80))
            total = Decimal(rng.randrange(10_000, 500_000)) / 100
            ref = (
                str(uuidlib.UUID(int=rng.getrandbits(128), version=4)).upper()
                if country == "MX"
                else f"INV-{rng.randrange(1000, 9999)}"
            )
            books.bills.append(
                Bill(f"B{vid}{k}", vid, on, total, "MXN" if country == "MX" else "USD", acc, ref)
            )

    cases: list[AgentCase] = []
    today = date(2026, 12, 1)

    def add(kind: str, inv: Invoice, status: str, vendor: str | None, accounts: list[str]) -> None:
        cases.append(AgentCase(f"{kind}-{len(cases):02d}", kind, inv, status, vendor, accounts))

    for vid, name, tax_id, country, acc in VENDORS:  # known
        inv = _invoice(
            rng, country, name, tax_id, [acc], today - timedelta(days=rng.randrange(0, 9))
        )
        add("known", inv, "proposed", vid, [acc])

    for vid, name, tax_id, country, acc in rng.sample(VENDORS, 8):  # variant
        accounts = [acc, acc] if rng.random() < 0.5 else [acc]
        inv = _invoice(rng, country, _variant(name, country), tax_id, accounts, today)
        add("variant", inv, "proposed", vid, accounts)

    # new_kind: vendor sells something else; the line, not the history, decides the account.
    for (vid, name, tax_id, country, _), other in zip(
        [VENDORS[0], VENDORS[2], VENDORS[6], VENDORS[8]], ["63", "61", "63", "64"], strict=True
    ):
        inv = _invoice(rng, country, name, tax_id, [other], today)
        add("new_kind", inv, "proposed", vid, [other])

    for name, tax_id, country in UNKNOWN:  # unknown
        acc = rng.choice(list(LINES))
        add("unknown", _invoice(rng, country, name, tax_id, [acc], today), "needs_review", "", [])

    for vid, name, tax_id, country, acc in rng.sample(VENDORS, 6):  # duplicate of a past bill
        past = next(b for b in books.bills if b.vendor_id == vid)
        inv = _invoice(rng, country, name, tax_id, [acc], past.txn_date, uuid=past.ref)
        if country == "US":  # no UUID: same date and total is the duplicate signal
            rate = 1 + TAX_RATE["US"]
            sub = (past.total / rate).quantize(Decimal("0.01"))
            item = LineItem(
                description=LINES[acc][1], quantity=Decimal(1), unit_price=sub, amount=sub
            )
            inv = inv.model_copy(
                update={
                    "line_items": [item],
                    "subtotal": sub,
                    "tax_total": past.total - sub,
                    "total": past.total,
                }
            )
        add("duplicate", inv, "needs_review", vid, [])

    for _vid, name, _, country, acc in rng.sample(VENDORS, 4):  # lookalike: right name, other ID
        fake_id = "FAL010101ZZ9" if country == "MX" else "99-0001112"
        add(
            "lookalike",
            _invoice(rng, country, name, fake_id, [acc], today),
            "needs_review",
            None,
            [],
        )

    for k in range(4):  # no_tax_id: the invoice's tax ID is right, the books just don't show it
        vid, name, tax_id, country, acc = NO_TAX_ID[k % 2]
        add("no_tax_id", _invoice(rng, country, name, tax_id, [acc], today), "confirm", vid, [acc])

    return books, cases


@dataclass(frozen=True)
class CaseScore:
    case_id: str
    kind: str
    decision_ok: bool
    vendor_ok: bool | None
    accounts_ok: bool | None
    issues: tuple[str, ...]

    @property
    def fully_ok(self) -> bool:
        return self.decision_ok and self.vendor_ok is not False and self.accounts_ok is not False


def score(case: AgentCase, p: Proposal) -> CaseScore:
    vendor_ok = None if case.expected_vendor is None else p.vendor_id == case.expected_vendor
    accounts_ok = None
    if case.expected_accounts:
        # The code adds the tax line last; compare only the agent's expense lines.
        n = len(case.invoice.line_items)
        accounts_ok = [line.account_id for line in p.lines[:n]] == case.expected_accounts
    return CaseScore(
        case.case_id,
        case.kind,
        p.needs_only_vendor_confirmation
        if case.expected_status == "confirm"
        else p.status == case.expected_status,
        vendor_ok,
        accounts_ok,
        tuple(p.issues),
    )
