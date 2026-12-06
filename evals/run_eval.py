"""Compare extraction approaches on a dataset and save the results.

Examples:
  uv run python evals/run_eval.py --generate 120                 # synthetic set + all approaches
  uv run python evals/run_eval.py --dataset data/private         # your real CFDIs (never committed)
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from invoiceflow.evaluation.runner import APPROACHES, report_to_json, report_to_markdown, run

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_DIR = ROOT / "evals" / "data" / "synthetic"
RESULTS_DIR = ROOT / "evals" / "results"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        action="append",
        help="Folder of <id>.xml + <id>.pdf pairs. Default: synthetic and synthetic_scanned.",
    )
    parser.add_argument("--generate", type=int, default=0, help="Create N synthetic docs first")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--approach", action="append", choices=sorted(APPROACHES))
    parser.add_argument("--no-save", action="store_true", help="Print only (use for private data)")
    args = parser.parse_args()

    if args.generate:
        from invoiceflow.evaluation.synthetic import generate  # dev-only dependencies

        generate(SYNTHETIC_DIR, args.generate, args.seed)

    datasets = args.dataset or [SYNTHETIC_DIR, SYNTHETIC_DIR.with_name("synthetic_scanned")]
    approaches = args.approach or ["xml_oracle", "baseline_regex"]
    stamp = date.today().isoformat()
    for dataset in datasets:
        reports = [run(name, dataset) for name in approaches]
        table = report_to_markdown(reports)
        print(f"\nDataset: {dataset.name} ({reports[0].n_docs} docs)\n")
        print(table)

        is_private = "private" in dataset.parts
        if not args.no_save and not is_private:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            for r in reports:
                out = RESULTS_DIR / f"{stamp}-{r.dataset}-{r.approach}.json"
                out.write_text(report_to_json(r))
            (RESULTS_DIR / f"{stamp}-{dataset.name}.md").write_text(table + "\n")
    if not args.no_save:
        print(f"\nResults saved to {RESULTS_DIR} (private datasets are never saved)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
