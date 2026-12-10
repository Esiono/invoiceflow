"""Compare extraction approaches on a dataset and save the results.

Examples:
  uv run python evals/run_eval.py --generate 120                       # free: oracle vs regex
  uv run python evals/run_eval.py --approach claude_haiku55 --limit 20 --workers 4   # paid, small
  uv run python evals/run_eval.py --approach claude_haiku55 --approach claude_sonnet55 \
      --approach baseline_regex --limit 40 --workers 4                 # the M2 comparison
  uv run python evals/run_eval.py --dataset data/private   # real invoices: printed, never saved

Datasets (each has a text-PDF set and a scanned copy):
  synthetic, synthetic_scanned        Mexican CFDIs (ground truth: XML)
  synthetic_us, synthetic_us_scanned  US invoices (ground truth: JSON)
  synthetic_injected                  40 MX + US invoices carrying prompt-injection attacks

Paid approaches call Claude and spend credits; use --limit to cap the number of documents.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from invoiceflow.evaluation.runner import (
    ALL_APPROACHES,
    CLAUDE_APPROACHES,
    build_approach,
    report_to_json,
    report_to_markdown,
    run,
)

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "evals" / "data"
SYNTHETIC_DIR = DATA_DIR / "synthetic"
SYNTHETIC_US_DIR = DATA_DIR / "synthetic_us"
DEFAULT_DATASETS = [
    SYNTHETIC_DIR,
    DATA_DIR / "synthetic_scanned",
    SYNTHETIC_US_DIR,
    DATA_DIR / "synthetic_us_scanned",
    DATA_DIR / "synthetic_injected",
]
RESULTS_DIR = ROOT / "evals" / "results"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        action="append",
        help="Folder of <id>.pdf + <id>.xml or <id>.json. Default: all four synthetic sets.",
    )
    parser.add_argument(
        "--generate", type=int, default=0, help="Create N synthetic docs per country first"
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--approach", action="append", choices=ALL_APPROACHES)
    parser.add_argument("--provider", choices=["anthropic", "bedrock"], default="anthropic")
    parser.add_argument("--workers", type=int, default=1, help="Documents processed in parallel")
    parser.add_argument("--limit", type=int, default=None, help="Max documents per dataset")
    parser.add_argument("--no-save", action="store_true", help="Print only (use for private data)")
    args = parser.parse_args()

    if args.generate:
        from invoiceflow.evaluation.synthetic import (  # dev-only deps
            generate,
            generate_injected,
            generate_us,
        )

        generate(SYNTHETIC_DIR, args.generate, args.seed)
        generate_us(SYNTHETIC_US_DIR, args.generate, args.seed)
        generate_injected(DATA_DIR / "synthetic_injected", seed=args.seed)  # always 40

    datasets = args.dataset or [d for d in DEFAULT_DATASETS if d.exists()]
    names = args.approach or ["oracle", "baseline_regex"]
    approaches = {name: build_approach(name, args.provider) for name in names}
    paid = [n for n in names if n in CLAUDE_APPROACHES]
    if paid:
        print(f"Paid approaches via {args.provider}: {', '.join(paid)} (limit={args.limit})")

    stamp = date.today().isoformat()
    stopped: dict[str, str] = {}  # approach -> error that stopped it; skipped on later datasets
    for dataset in datasets:
        reports = []
        for name, fn in approaches.items():
            if name in stopped:
                print(f"\nSkipping {name} on {dataset.name}: it stopped earlier ({stopped[name]})")
                continue
            report = run(name, dataset, approach=fn, workers=args.workers, limit=args.limit)
            if report.stopped_early:
                stopped[name] = next(iter(report.error_messages), "repeated error")
            reports.append(report)
        if not reports:
            continue
        for r in reports:
            if r.approach in CLAUDE_APPROACHES:
                r.approach = f"{r.approach}@{args.provider}"
        table = report_to_markdown(reports)
        print(f"\nDataset: {dataset.name} ({reports[0].n_docs} docs)\n")
        print(table)
        total = sum(r.cost_usd_total for r in reports)
        print(f"\nSpent on this dataset: ${total:.4f}")
        for r in reports:
            for message, count in r.error_messages.items():
                print(f"Error in {r.approach} ({count} docs): {message}")
            if r.stopped_early:
                print(
                    f"STOPPED {r.approach}: the same error repeated; fix it and re-run "
                    "(the table above only counts the documents that ran)."
                )

        is_private = "private" in dataset.parts
        if not args.no_save and not is_private:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            for r in reports:
                out = RESULTS_DIR / f"{stamp}-{r.dataset}-{r.approach.replace('@', '-')}.json"
                out.write_text(report_to_json(r))
            (RESULTS_DIR / f"{stamp}-{dataset.name}.md").write_text(table + "\n")
    if not args.no_save:
        print(f"\nResults saved to {RESULTS_DIR} (private datasets are never saved)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
