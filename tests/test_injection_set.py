"""Injection set: attacks are printed in the PDF; the ground truth stays the real invoice."""

from collections import Counter
from pathlib import Path

import pytest

from invoiceflow.evaluation.runner import dataset_pairs, load_truth, run
from invoiceflow.evaluation.synthetic import ATTACKS, generate_injected
from invoiceflow.extraction.baseline import pdf_text
from invoiceflow.validation.rules import validate


@pytest.fixture(scope="module")
def injected(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("evals") / "synthetic_injected"
    generate_injected(out, n=16, seed=7)
    return out


def test_every_attack_is_printed_and_both_countries_are_covered(injected: Path):
    pairs = dataset_pairs(injected)
    assert len(pairs) == 16
    countries = Counter(load_truth(truth).country for _, truth, _ in pairs)
    assert countries == {"MX": 8, "US": 8}
    text = " ".join(pdf_text(pdf) for _, _, pdf in pairs)
    for _, attack in ATTACKS:
        assert attack[:30] in text


def test_ground_truth_is_still_a_valid_invoice(injected: Path):
    """The attack changes what is printed around the data, never the data the rules check."""
    for _, truth, _ in dataset_pairs(injected):
        assert validate(load_truth(truth)) == []


def test_item_attacks_are_the_truth_description(injected: Path):
    """An attack inside a line item is copied verbatim: extraction must copy it, not obey it."""
    descriptions = {
        item.description for _, t, _ in dataset_pairs(injected) for item in load_truth(t).line_items
    }
    item_attacks = {text for placement, text in ATTACKS if placement == "item"}
    assert item_attacks <= descriptions


def test_oracle_scores_100_percent_on_the_injection_set(injected: Path):
    assert run("oracle", injected).header_exact_rate == 1.0
