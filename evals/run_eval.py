"""Compare extraction approaches on a dataset and save the results.

Examples:
  uv run python evals/run_eval.py --generate 120                       # free: oracle vs regex
  uv run python evals/run_eval.py --approach claude_haiku55 --limit 20 --workers 4   # paid, small
  uv run python evals/run_eval.py --approach claude_haiku55 --approach claude_sonnet55 \
      --approach baseline_regex --limit 40 --workers 4                 # the M2 comparison
  uv run python evals/run_eval.py --dataset data/private   # real CFDIs: printed, never saved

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
    parser.add_argument("--approach", action="append", choices=ALL_APPROACHES)
    parser.add_argument("--provider", choices=["anthropic", "bedrock"], default="anthropic")
    parser.add_argument("--workers", type=int, default=1, help="Documents processed in parallel")
    parser.add_argument("--limit", type=int, default=None, help="Max documents per dataset")
    parser.add_argument("--no-save", action="store_true", help="Print only (use for private data)")
    args = parser.parse_args()

    if args.generate:
        from invoiceflow.evaluation.synthetic import generate  # dev-only dependencies

        generate(SYNTHETIC_DIR, args.generate, args.seed)

    datasets = args.dataset or [SYNTHETIC_DIR, SYNTHETIC_DIR.with_name("synthetic_scanned")]
    names = args.approach or ["xml_oracle", "baseline_regex"]
    approaches = {name: build_approach(name, args.provider) for name in names}
    paid = [n for n in names if n in CLAUDE_APPROACHES]
    if paid:
        print(f"Paid approaches via {args.provider}: {', '.join(paid)} (limit={args.limit})")

    stamp = date.today().isoformat()
    for dataset in datasets:
        reports = [
            run(name, dataset, approach=fn, workers=args.workers, limit=args.limit)
            for name, fn in approaches.items()
        ]
        for r in reports:
            if r.approach in CLAUDE_APPROACHES:
                r.approach = f"{r.approach}@{args.provider}"
        table = report_to_markdown(reports)
        print(f"\nDataset: {dataset.name} ({reports[0].n_docs} docs)\n")
        print(table)
        total = sum(r.cost_usd_total for r in reports)
        print(f"\nSpent on this dataset: ${total:.4f}")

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
