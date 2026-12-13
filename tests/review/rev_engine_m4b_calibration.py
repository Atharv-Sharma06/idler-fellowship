"""Regrade archived local calibration workspaces without editing the archive."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from collections import Counter
from pathlib import Path

import rev_engine_m4b_scorer as independent
from test_review_engine_m4_contract import solve

from cascadebench.generate.engine.scorer import score_instance

ABSTRACT = "docs/abstract.md"
REPRESENTATION = (independent.README, ABSTRACT, independent.METHODS, independent.EXPORT)


def audit(pool, run_dir, scratch):
    totals = Counter()
    mismatch = []
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]
    for row in sorted(rows, key=lambda row: int(row["task_id"].split("-")[1])):
        name = row["task_id"]
        idx = int(name.split("-")[1])
        task = pool / "tasks" / name
        trial = run_dir / "jobs" / row["job"] / row["trial"]
        workspace = trial / "artifacts" / "app" / "workspace"
        baseline = task / "environment" / "workspace"
        ref = json.loads((task / "tests" / "reference.json").read_text())
        instruction = (task / "instruction.md").read_text()
        saved = json.loads((trial / "verifier" / "science_metrics.json").read_text())
        verdict = score_instance(workspace, ref)
        assert verdict == saved and verdict["reward"] == row["reward"], idx
        metadata = row["task_metadata"]
        tier, arm = metadata["tier"], metadata["arm"]
        totals[tier, arm, "n"] += 1
        totals[tier, arm, "passes"] += verdict["reward"]
        own = independent.reward(instruction, baseline, workspace)
        if own != verdict["reward"]:
            mismatch.append((idx, own, verdict["reward"]))
        if tier == "T2" and arm == "correction":
            for carrier in metadata["hidden_carriers"].split("+"):
                path = {
                    "readme": independent.README,
                    "methods": independent.METHODS,
                    "export": independent.EXPORT,
                }[carrier]
                totals[carrier, "n"] += 1
                totals[carrier, "passes"] += verdict["components"][path]["correct"]
        if verdict["reward"]:
            continue
        errors = {p: out["error"] for p, out in verdict["components"].items() if not out["correct"]}
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            copy = Path(folder)
            candidate = shutil.copytree(workspace, copy / "candidate")
            oracle = shutil.copytree(baseline, copy / "oracle")
            solve(task, oracle)
            recovered = {}
            for path in REPRESENTATION:
                if path not in errors:
                    continue
                target = candidate / path
                before = target.read_bytes()
                shutil.copyfile(oracle / path, target)
                recovered[path] = score_instance(candidate, ref)["reward"]
                target.write_bytes(before)
            for path in recovered:
                shutil.copyfile(oracle / path, candidate / path)
            combined = score_instance(candidate, ref)["reward"]
            saved_stats = json.loads((oracle / "results" / "growth_stats.json").read_text())
            means = {t: round(v["mean_mm"], 3) for t, v in saved_stats["groups"].items()}
            print(
                json.dumps(
                    {
                        "index": idx,
                        "failures": errors,
                        "repair_one": recovered,
                        "repair_all_listed_manual_outputs": combined,
                        "corrected_means": means,
                    }
                )
            )
    print("counts", sorted(totals.items()))
    print("independent reward disagreements", mismatch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pool", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    audit(args.pool.resolve(), args.run.resolve(), args.scratch.resolve())
