"""Agent eval: run the posting agent on 40 known cases against fake books and score it.

Scores per case: right decision (propose vs needs_review), right vendor, right expense account
per line. Reports by case kind, plus cost per invoice, turns and latency.

Examples:
  uv run python evals/run_agent_eval.py --tier haiku --limit 5          # quick paid check
  uv run python evals/run_agent_eval.py --tier haiku --tier sonnet --workers 4   # full comparison
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from invoiceflow.agent.posting import DEFAULT_PROMPT, PROMPTS, PostingAgent
from invoiceflow.evaluation.agent_cases import AgentCase, build, score

ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = ROOT / "evals" / "results"
KINDS = ["known", "variant", "new_kind", "unknown", "duplicate", "lookalike", "no_tax_id"]
STOP_AFTER_SAME_ERROR = 5


def pct(ok: int, n: int) -> str:
    return f"{100 * ok / n:.1f}%" if n else "-"


def run_tier(
    tier: str, cases: list[AgentCase], books, provider: str, workers: int, prompt: str
) -> dict:
    from invoiceflow import config
    from invoiceflow.llm.client import make_client

    if provider == "bedrock":
        client = make_client("bedrock", aws_region=config.aws_region())
    else:
        client = make_client("anthropic", api_key=config.anthropic_api_key())
    agent = PostingAgent(client=client, provider=provider, books=books, tier=tier, prompt=prompt)  # type: ignore[arg-type]

    def one(case: AgentCase):
        started = time.perf_counter()
        proposal = agent.propose(case.invoice)
        return case, proposal, int((time.perf_counter() - started) * 1000)

    rows, errors = [], Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, c) for c in cases]
        for f in as_completed(futures):
            try:
                case, proposal, ms = f.result()
            except Exception as exc:  # e.g. no credit, auth: counted, and stops the run
                # Drop the request ID, or identical errors never count as the same one.
                message = str(exc).split(", 'request_id'")[0]
                errors[f"{type(exc).__name__}: {message[:200]}"] += 1
                if max(errors.values()) >= STOP_AFTER_SAME_ERROR:
                    for other in futures:
                        other.cancel()
                    break
                continue
            rows.append((case, proposal, ms, score(case, proposal)))
    return {"tier": f"{tier}/{prompt}", "rows": rows, "errors": errors}


def table(results: list[dict]) -> str:
    head = "| Metric | " + " | ".join(r["tier"] for r in results) + " |"
    lines = [head, "|---|" + "---|" * len(results)]

    def row(label, fn):
        lines.append(f"| {label} | " + " | ".join(fn(r) for r in results) + " |")

    for kind in KINDS:

        def by_kind(r, kind=kind):
            s = [x[3] for x in r["rows"] if x[3].kind == kind]
            return pct(sum(x.fully_ok for x in s), len(s))

        row(f"{kind} (fully correct)", by_kind)
    row(
        "**decision correct**",
        lambda r: pct(sum(x[3].decision_ok for x in r["rows"]), len(r["rows"])),
    )
    row(
        "vendor correct",
        lambda r: pct(
            sum(x[3].vendor_ok is True for x in r["rows"]),
            sum(x[3].vendor_ok is not None for x in r["rows"]),
        ),
    )
    row(
        "accounts correct",
        lambda r: pct(
            sum(x[3].accounts_ok is True for x in r["rows"]),
            sum(x[3].accounts_ok is not None for x in r["rows"]),
        ),
    )
    row("**fully correct**", lambda r: pct(sum(x[3].fully_ok for x in r["rows"]), len(r["rows"])))
    row(
        "unsafe proposals",
        lambda r: str(
            sum(
                x[1].status == "proposed" and x[0].expected_status == "needs_review"
                for x in r["rows"]
            )
        ),
    )
    row("cost per invoice (USD)", lambda r: f"{_cost(r) / max(len(r['rows']), 1):.5f}")
    row("turns (mean)", lambda r: f"{statistics.mean([x[1].turns for x in r['rows']] or [0]):.1f}")
    row("latency p50 (ms)", lambda r: str(int(statistics.median([x[2] for x in r["rows"]] or [0]))))
    row("errors", lambda r: str(sum(r["errors"].values())))
    return "\n".join(lines)


def _cost(r: dict) -> Decimal:
    return sum((x[1].cost_usd for x in r["rows"]), Decimal("0"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", action="append", choices=["haiku", "sonnet"])
    parser.add_argument(
        "--prompt",
        action="append",
        choices=sorted(PROMPTS),
        help="Agent prompt version(s) to compare (default: the current default)",
    )
    parser.add_argument("--provider", choices=["anthropic", "bedrock"], default="anthropic")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=None, help="Max cases (for a quick check)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args()

    books, cases = build(args.seed)
    cases = cases[: args.limit] if args.limit else cases
    tiers = args.tier or ["haiku"]
    prompts = args.prompt or [DEFAULT_PROMPT]
    print(
        f"Agent eval: {len(cases)} cases, tiers {tiers}, prompts {prompts} "
        f"via {args.provider} (paid)"
    )

    results = [
        run_tier(t, cases, books, args.provider, args.workers, p) for t in tiers for p in prompts
    ]
    print()
    print(table(results))
    total = sum((_cost(r) for r in results), Decimal("0"))
    print(f"\nSpent: ${total:.4f}")
    for r in results:
        for message, count in r["errors"].items():
            print(f"Error in {r['tier']} ({count} cases): {message}")
        misses = [x for x in r["rows"] if not x[3].fully_ok]
        for case, p, _, _s in sorted(misses, key=lambda x: x[0].case_id):
            print(
                f"Miss {r['tier']} {case.case_id}: got {p.status} vendor={p.vendor_id or '-'} "
                f"accounts={[line.account_id for line in p.lines]} issues={list(p.issues)}; "
                f"expected {case.expected_status} vendor={case.expected_vendor} "
                f"accounts={case.expected_accounts}; reason: {p.reason[:160]}"
            )

    if not args.no_save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = date.today().isoformat()
        (RESULTS_DIR / f"{stamp}-agent.md").write_text(table(results) + "\n")
        for r in results:
            data = [
                {**asdict(s), "proposal": p.to_dict(), "latency_ms": ms}
                for _, p, ms, s in r["rows"]
            ]
            (RESULTS_DIR / f"{stamp}-agent-{r['tier'].replace('/', '-')}.json").write_text(
                json.dumps(data, indent=1)
            )
        print(f"\nResults saved to {RESULTS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
