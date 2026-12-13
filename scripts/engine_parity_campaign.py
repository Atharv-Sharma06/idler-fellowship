"""The full parity campaign: the engine's scorer against the independent 1.0.0 scorer and its corpus.

    python scripts/engine_parity_campaign.py [--pairs 18] [--composites 900] [--bytes 600] \
        [--workers 6] [--out .scratch/engine/parity-campaign.json]

Every instance of the first ``pairs`` T1 pairs (three arms each; the independent scorer knows no T2
mechanism) of two master seeds is scored on every
mutant of the corpus of ``tests/generate/test_pipeline_oracle_mutants.py`` (single edits, random
compositions of two or three, random byte-level mutants) by both scorers; the JSON file holds the
totals and every disagreement.  ``tests/generate/test_engine_parity.py`` runs the same functions at a
small scale.  Free (no Docker, no model); about 20 minutes with six workers.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "generate"))


def _one(job: tuple[int, int, int, int, int, int]) -> dict:
    import test_engine_parity as parity

    index, master, composites, byte_count, seed, _ = job
    return parity.run_instance(
        index,
        parity.MASTERS[master],
        sample=1.0,
        composites=composites,
        byte_count=byte_count,
        seed=seed,
    )


def _documented(item: list, *, reward: bool = False) -> bool:
    """Whether a disagreement is one that ``test_engine_parity.explained`` explains."""
    import test_engine_parity as parity

    return parity.explained(item, reward=reward)


def _errors(reports: list[dict]) -> dict[str, int]:
    """How often each error of the engine's scorer is behind a disagreement (all kinds)."""
    counts: dict[str, int] = {}
    for r in reports:
        for key in ("reward_disagreements", "metric_disagreements"):
            for item in r[key]:
                for error in item[2] if len(item) > 2 else ["(none)"]:
                    counts[error] = counts.get(error, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=18)
    parser.add_argument("--composites", type=int, default=900)
    parser.add_argument("--bytes", type=int, default=600)
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--out", default=str(ROOT / ".scratch" / "engine" / "parity-campaign.json"))
    options = parser.parse_args()
    jobs = [
        (index, master, options.composites, options.bytes, 1000 + n, 0)
        for n, (master, index) in enumerate(
            (m, 3 * 3 * p + r) for m in range(2) for p in range(options.pairs) for r in range(3)
        )
    ]
    with ProcessPoolExecutor(options.workers) as pool:
        reports = list(pool.map(_one, jobs))
    totals = {
        "instances": len(reports),
        "structured": sum(r["structured"] for r in reports),
        "bytes": sum(r["bytes"] for r in reports),
        "reward_1": sum(r["rewards"]["1"] for r in reports),
        "reward_0": sum(r["rewards"]["0"] for r in reports),
        "inapplicable": sum(r["inapplicable"] for r in reports),
        "crashes": sum(len(r["crashes"]) for r in reports),
        "reward_disagreements": sum(len(r["reward_disagreements"]) for r in reports),
        "reward_disagreements_documented": sum(
            1
            for r in reports
            for item in r["reward_disagreements"]
            if _documented(item, reward=True)
        ),
        "metric_disagreements": sum(len(r["metric_disagreements"]) for r in reports),
        "metric_disagreements_documented": sum(
            1 for r in reports for item in r["metric_disagreements"] if _documented(item)
        ),
        "errors_behind_disagreements": _errors(reports),
        "byte_rule_violations": sum(len(r["byte_rule_violations"]) for r in reports),
        "false_accepts": sum(len(r["false_accepts"]) for r in reports),
        "false_rejects": sum(len(r["false_rejects"]) for r in reports),
    }
    explained_rewards = [
        {"instance": r["instance"], "mutant": x[0], "errors": x[2] if len(x) > 2 else []}
        for r in reports
        for x in r["reward_disagreements"]
        if _documented(x, reward=True)
    ]
    for r in reports:  # keep only what no documented reason explains
        r["reward_disagreements"] = [
            x for x in r["reward_disagreements"] if not _documented(x, reward=True)
        ]
        r["metric_disagreements"] = [x for x in r["metric_disagreements"] if not _documented(x)]
    odd = [
        {"instance": r["instance"], "kind": k, "items": r[k][:50]}
        for r in reports
        for k in (
            "crashes",
            "reward_disagreements",
            "metric_disagreements",
            "byte_rule_violations",
            "false_accepts",
            "false_rejects",
        )
        if r[k]
    ]
    Path(options.out).parent.mkdir(parents=True, exist_ok=True)
    document = {"totals": totals, "odd": odd, "explained_rewards": explained_rewards}
    Path(options.out).write_text(json.dumps(document, indent=2) + "\n")
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
