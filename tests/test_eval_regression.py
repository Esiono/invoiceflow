"""End-to-end eval on small synthetic sets (Mexico + US): guards the harness and the baseline."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from invoiceflow.evaluation.runner import dataset_pairs, load_truth, run
from invoiceflow.evaluation.synthetic import generate, generate_us
from invoiceflow.extraction.cfdi_xml import parse_cfdi_file
from invoiceflow.extraction.result import Extraction
from invoiceflow.validation.rules import validate


@pytest.fixture(scope="module")
def mx(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("evals") / "synthetic"
    generate(out, n=12, seed=7)
    return out


@pytest.fixture(scope="module")
def us(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("evals") / "synthetic_us"
    generate_us(out, n=12, seed=7)
    return out


def test_generated_xml_round_trips_through_the_parser(mx: Path):
    docs = sorted(mx.glob("*.xml"))
    assert len(docs) == 12
    inv = parse_cfdi_file(docs[0])
    assert inv.country == "MX"
    assert inv.total == inv.subtotal + inv.tax_total


def test_us_ground_truth_is_json_and_consistent(us: Path):
    pairs = dataset_pairs(us)
    assert len(pairs) == 12 and all(truth.suffix == ".json" for _, truth, _ in pairs)
    for _, truth, _ in pairs:
        inv = load_truth(truth)
        assert inv.country == "US" and inv.uuid is None and inv.currency == "USD"
        assert validate(inv) == []  # generated data must pass our own rules


def test_generated_mexican_invoices_pass_the_rules(mx: Path):
    for _, truth, _ in dataset_pairs(mx):
        assert validate(load_truth(truth)) == []


@pytest.mark.parametrize("name", ["synthetic", "synthetic_us"])
def test_oracle_scores_100_percent(name: str, mx: Path, us: Path):
    report = run("oracle", {"synthetic": mx, "synthetic_us": us}[name])
    assert report.header_exact_rate == 1.0
    assert report.line_item_score == 1.0


@pytest.mark.parametrize("name", ["synthetic", "synthetic_us"])
def test_baseline_reads_text_pdfs(name: str, mx: Path, us: Path):
    assert (
        run("baseline_regex", {"synthetic": mx, "synthetic_us": us}[name]).header_exact_rate >= 0.9
    )


@pytest.mark.parametrize("name", ["synthetic_scanned", "synthetic_us_scanned"])
def test_baseline_cannot_read_scanned_pdfs(name: str, mx: Path, us: Path):
    scanned = {"synthetic_scanned": mx, "synthetic_us_scanned": us}[name].parent / name
    report = run("baseline_regex", scanned)
    assert report.n_docs == 12
    assert report.header_exact_rate == 0.0


def test_runner_counts_cost_and_fallbacks_for_paid_approaches(mx: Path):
    def fake_claude(pdf: Path) -> Extraction:
        inv = parse_cfdi_file(pdf.with_suffix(".xml"))
        return Extraction(inv, cost_usd=Decimal("0.001"), model="fake", attempts=2)

    report = run("fake", mx, approach=fake_claude, workers=4, limit=5)
    assert report.n_docs == 5
    assert report.header_exact_rate == 1.0
    assert report.cost_usd_total == Decimal("0.005")
    assert report.fallbacks == 5


def test_us_json_truth_is_a_plain_invoice(us: Path):
    data = json.loads(next(us.glob("*.json")).read_text())
    assert set(data) >= {"country", "issuer_tax_id", "issue_date", "total", "line_items"}


def test_repeated_identical_error_stops_the_approach_and_shows_the_message(mx: Path):
    """No credit / bad key fails every call the same way: stop, and say why."""

    def broken(pdf: Path) -> Extraction:
        raise RuntimeError("credit balance is too low")

    report = run("broken", mx, approach=broken, workers=1)
    assert report.stopped_early
    # Stops after 5 identical errors; a document already running may still finish.
    assert 5 <= report.n_docs < 12
    assert list(report.error_messages) == ["RuntimeError: credit balance is too low"]


def test_occasional_errors_do_not_stop_the_run(mx: Path):
    def flaky(pdf: Path) -> Extraction:
        if pdf.stem in ("syn-0001", "syn-0005"):
            raise RuntimeError("timeout")
        return Extraction(parse_cfdi_file(pdf.with_suffix(".xml")))

    report = run("flaky", mx, approach=flaky, workers=1)
    assert not report.stopped_early
    assert report.n_docs == 12 and report.errors == 2
    assert report.error_messages == {"RuntimeError: timeout": 2}
