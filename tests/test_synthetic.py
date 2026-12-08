"""The generators must produce the cross-border cases the eval is meant to cover."""

import random
from collections import Counter
from decimal import Decimal

from faker import Faker

from invoiceflow.evaluation.synthetic import (
    FOREIGN_BUYER_RFC,
    make_invoice,
    make_us_invoice,
)
from invoiceflow.validation.rules import EIN_RE, RFC_RE


def _fakers(seed: int = 1) -> tuple[Faker, Faker]:
    mx, us = Faker("es_MX"), Faker("en_US")
    mx.seed_instance(seed)
    us.seed_instance(seed)
    return mx, us


def test_mexican_set_includes_sales_to_us_buyers():
    rng, (fmx, fus) = random.Random(1), _fakers()
    docs = [make_invoice(rng, fmx, fus, f"d{i}") for i in range(300)]
    receivers = Counter(d.invoice.receiver_tax_id == FOREIGN_BUYER_RFC for d in docs)
    assert 30 < receivers[True] < 90  # about 20%
    assert {d.invoice.currency for d in docs} == {"MXN", "USD"}


def test_us_set_covers_exempt_tax_mexican_buyers_and_all_layouts():
    rng, (fmx, fus) = random.Random(1), _fakers()
    docs = [make_us_invoice(rng, fus, fmx, f"d{i}") for i in range(300)]
    invs = [d.invoice for d in docs]
    assert all(EIN_RE.match(i.issuer_tax_id) for i in invs)
    assert any(i.tax_total == Decimal(0) for i in invs)  # tax-exempt invoices
    mx_buyers = [i for i in invs if i.receiver_tax_id]
    assert mx_buyers and all(RFC_RE.match(i.receiver_tax_id) for i in mx_buyers)
    assert any(not i.receiver_tax_id for i in invs)  # US buyers without a printed tax ID
    assert {d.layout for d in docs} == {"us_standard", "us_modern", "us_compact"}
