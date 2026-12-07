"""End-to-end eval on a small synthetic set: guards the harness and the baseline numbers."""

from pathlib import Path

import pytest

from invoiceflow.evaluation.runner import run
from invoiceflow.evaluation.synthetic import generate
from invoiceflow.extraction.cfdi_xml import parse_cfdi_file


@pytest.fixture(scope="module")
def dataset(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("evals") / "synthetic"
    generate(out, n=12, seed=7)
    return out


def test_generated_xml_round_trips_through_the_parser(dataset: Path):
    docs = sorted(dataset.glob("*.xml"))
    assert len(docs) == 12
    inv = parse_cfdi_file(docs[0])
    assert inv.total == inv.subtotal + inv.tax_total


def test_xml_oracle_scores_100_percent(dataset: Path):
    report = run("xml_oracle", dataset)
    assert report.header_exact_rate == 1.0
    assert report.line_item_score == 1.0


def test_baseline_reads_text_pdfs(dataset: Path):
    assert run("baseline_regex", dataset).header_exact_rate >= 0.9


def test_baseline_cannot_read_scanned_pdfs(dataset: Path):
    scanned = dataset.with_name("synthetic_scanned")
    report = run("baseline_regex", scanned)
    assert report.n_docs == 12
    assert report.header_exact_rate == 0.0


def test_runner_counts_cost_and_fallbacks_for_paid_approaches(dataset: Path):
    from decimal import Decimal

    from invoiceflow.extraction.result import Extraction

    def fake_claude(pdf: Path) -> Extraction:
        inv = parse_cfdi_file(pdf.with_suffix(".xml"))
        return Extraction(inv, cost_usd=Decimal("0.001"), model="fake", attempts=2)

    report = run("fake", dataset, approach=fake_claude, workers=4, limit=5)
    assert report.n_docs == 5
    assert report.header_exact_rate == 1.0
    assert report.cost_usd_total == Decimal("0.005")
    assert report.fallbacks == 5
