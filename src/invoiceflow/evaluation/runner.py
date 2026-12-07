"""Run one extraction approach over a dataset of XML+PDF pairs and score it.

A dataset is any folder of `<id>.xml` + `<id>.pdf` pairs: the XML is the ground truth,
the PDF is the input. Synthetic data and your private CFDIs use the same runner.
New approaches (Claude in M2) register here and get compared on the same numbers.
"""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from invoiceflow.evaluation.metrics import DocScore, Report, aggregate, score_document
from invoiceflow.extraction.baseline import extract_from_pdf
from invoiceflow.extraction.cfdi_xml import parse_cfdi_file
from invoiceflow.extraction.schema import Invoice


@dataclass(frozen=True)
class Extraction:
    invoice: Invoice
    cost_usd: Decimal = Decimal(0)


# An approach reads the PDF (and may read nothing else) and returns an Extraction.
Approach = Callable[[Path], Extraction]


def _baseline(pdf: Path) -> Extraction:
    return Extraction(extract_from_pdf(pdf))


def _xml_oracle(pdf: Path) -> Extraction:
    """Reads the XML instead of the PDF. Must score 100%; proves the harness is correct."""
    return Extraction(parse_cfdi_file(pdf.with_suffix(".xml")))


APPROACHES: dict[str, Approach] = {
    "baseline_regex": _baseline,
    "xml_oracle": _xml_oracle,
}


def dataset_pairs(dataset: Path) -> list[tuple[str, Path, Path]]:
    pairs = []
    for xml in sorted(dataset.glob("*.xml")):
        pdf = xml.with_suffix(".pdf")
        if pdf.exists():
            pairs.append((xml.stem, xml, pdf))
    return pairs


def run(approach_name: str, dataset: Path) -> Report:
    approach = APPROACHES[approach_name]
    scores: list[DocScore] = []
    latencies: list[int] = []
    cost = Decimal(0)
    for doc_id, xml, pdf in dataset_pairs(dataset):
        expected = parse_cfdi_file(xml)
        started = time.perf_counter()
        try:
            result = approach(pdf)
        except Exception as exc:  # one bad document must not stop the whole eval
            scores.append(score_document(doc_id, expected, None, f"{type(exc).__name__}: {exc}"))
            continue
        latencies.append(int((time.perf_counter() - started) * 1000))
        cost += result.cost_usd
        scores.append(score_document(doc_id, expected, result.invoice))
    report = aggregate(approach_name, dataset.name, scores)
    report.cost_usd_total = cost
    report.latency_ms_p50 = int(statistics.median(latencies)) if latencies else 0
    return report


def report_to_json(report: Report) -> str:
    data = asdict(report)
    data["cost_usd_total"] = str(report.cost_usd_total)
    data["cost_usd_per_doc"] = str(report.cost_usd_per_doc)
    return json.dumps(data, indent=2)


def report_to_markdown(reports: list[Report]) -> str:
    if not reports:
        return ""
    fields = list(reports[0].field_accuracy)
    head = "| Field | " + " | ".join(r.approach for r in reports) + " |"
    sep = "|---|" + "---|" * len(reports)
    rows = [
        f"| {f} | " + " | ".join(f"{r.field_accuracy[f]:.1%}" for r in reports) + " |"
        for f in fields
    ]
    rows += [
        "| **all header fields correct** | "
        + " | ".join(f"**{r.header_exact_rate:.1%}**" for r in reports)
        + " |",
        "| line items | " + " | ".join(f"{r.line_item_score:.1%}" for r in reports) + " |",
        "| cost per doc (USD) | " + " | ".join(f"{r.cost_usd_per_doc:.5f}" for r in reports) + " |",
        "| latency p50 (ms) | " + " | ".join(str(r.latency_ms_p50) for r in reports) + " |",
        "| errors | " + " | ".join(str(r.errors) for r in reports) + " |",
    ]
    return "\n".join([head, sep, *rows])
