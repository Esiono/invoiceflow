"""Run one extraction approach over a dataset of XML+PDF pairs and score it.

A dataset is any folder of `<id>.xml` + `<id>.pdf` pairs: the XML is the ground truth,
the PDF is the input. Synthetic data and your private CFDIs use the same runner.
Every approach returns an `Extraction` (invoice + cost), so all are compared on the same numbers.
"""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from invoiceflow.evaluation.metrics import DocScore, Report, aggregate, score_document
from invoiceflow.extraction.baseline import extract_from_pdf
from invoiceflow.extraction.cfdi_xml import parse_cfdi_file
from invoiceflow.extraction.result import Extraction, ExtractionFailed

# An approach reads the PDF and returns an Extraction.
Approach = Callable[[Path], Extraction]


def _baseline(pdf: Path) -> Extraction:
    return Extraction(extract_from_pdf(pdf), model="regex")


def _xml_oracle(pdf: Path) -> Extraction:
    """Reads the XML instead of the PDF. Must score 100%; proves the harness is correct."""
    return Extraction(parse_cfdi_file(pdf.with_suffix(".xml")), model="xml")


@dataclass(frozen=True)
class ClaudeSpec:
    tier: str
    fallback_tier: str | None = None
    effort: str | None = None


# Claude approaches: name -> which model(s). Built lazily so offline runs need no credentials.
CLAUDE_APPROACHES: dict[str, ClaudeSpec] = {
    "claude_haiku45": ClaudeSpec("haiku-4-5"),
    "claude_haiku55": ClaudeSpec("haiku"),
    "claude_sonnet55": ClaudeSpec("sonnet"),
    "claude_haiku55_fallback_sonnet55": ClaudeSpec("haiku", fallback_tier="sonnet"),
}
OFFLINE_APPROACHES: dict[str, Approach] = {
    "baseline_regex": _baseline,
    "xml_oracle": _xml_oracle,
}
ALL_APPROACHES = sorted([*OFFLINE_APPROACHES, *CLAUDE_APPROACHES])


def build_approach(name: str, provider: str = "anthropic") -> Approach:
    if name in OFFLINE_APPROACHES:
        return OFFLINE_APPROACHES[name]
    spec = CLAUDE_APPROACHES[name]
    from invoiceflow import config  # imported here: needs AWS/SSM only for Claude runs
    from invoiceflow.extraction.claude_extract import ClaudeExtractor
    from invoiceflow.llm.client import make_client

    if provider == "bedrock":
        client = make_client("bedrock", aws_region=config.aws_region())
    else:
        client = make_client("anthropic", api_key=config.anthropic_api_key())
    return ClaudeExtractor(client, provider, spec.tier, spec.fallback_tier, spec.effort)  # type: ignore[arg-type]


def dataset_pairs(dataset: Path, limit: int | None = None) -> list[tuple[str, Path, Path]]:
    pairs = []
    for xml in sorted(dataset.glob("*.xml")):
        pdf = xml.with_suffix(".pdf")
        if pdf.exists():
            pairs.append((xml.stem, xml, pdf))
    return pairs[:limit] if limit else pairs


@dataclass
class _DocResult:
    score: DocScore
    cost: Decimal
    latency_ms: int | None
    fallback: bool


def _run_one(approach: Approach, doc_id: str, xml: Path, pdf: Path) -> _DocResult:
    expected = parse_cfdi_file(xml)
    started = time.perf_counter()
    try:
        result = approach(pdf)
    except ExtractionFailed as exc:
        return _DocResult(
            score_document(doc_id, expected, None, str(exc)), exc.cost_usd, None, True
        )
    except Exception as exc:  # one bad document must not stop the whole eval
        msg = f"{type(exc).__name__}: {exc}"
        return _DocResult(score_document(doc_id, expected, None, msg), Decimal(0), None, False)
    latency = int((time.perf_counter() - started) * 1000)
    score = score_document(doc_id, expected, result.invoice)
    return _DocResult(score, result.cost_usd, latency, result.attempts > 1)


def run(
    approach_name: str,
    dataset: Path,
    *,
    approach: Approach | None = None,
    workers: int = 1,
    limit: int | None = None,
) -> Report:
    approach = approach or build_approach(approach_name)
    pairs = dataset_pairs(dataset, limit)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(lambda p: _run_one(approach, *p), pairs))

    report = aggregate(approach_name, dataset.name, [r.score for r in results])
    report.cost_usd_total = sum((r.cost for r in results), Decimal(0))
    latencies = [r.latency_ms for r in results if r.latency_ms is not None]
    report.latency_ms_p50 = int(statistics.median(latencies)) if latencies else 0
    report.fallbacks = sum(r.fallback for r in results)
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
        "| fallbacks used | " + " | ".join(str(r.fallbacks) for r in reports) + " |",
        "| errors | " + " | ".join(str(r.errors) for r in reports) + " |",
    ]
    return "\n".join([head, sep, *rows])
