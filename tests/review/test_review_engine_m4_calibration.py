"""Regrade the local calibration archive using read-only inputs and scratch copies.

python tests/review/test_review_engine_m4_calibration.py CALIBRATION_POOL RUN_DIR
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from rev_engine_m4_scorer import EXPORT, METHODS, README, evidence

from cascadebench.generate.engine.scorer import score_instance


def recovered_readme(text, workspace):
    with (workspace / "results/growth_table.csv").open(newline="") as source:
        table = list(csv.DictReader(source))
    values = {f"mean_{row['treatment']}_mm": row["mean_mm"] for row in table}
    values["n_valid"] = str(sum(int(row["n"]) for row in table))
    return re.sub(
        r"^(n_valid|mean_\w+_mm): .+$",
        lambda match: f"{match[1]}: {values[match[1]]}",
        text,
        flags=re.M,
    )


def trajectory_details(trial):
    document = json.loads((trial / "agent/trajectory.json").read_text())
    calls = [
        (step["step_id"], call.get("arguments", {}).get("keystrokes", ""))
        for step in document["steps"]
        for call in step.get("tool_calls", ())
    ]
    refresh = any(
        re.search(r"python3? .*analysis_growth\.py .*--refresh", command) for _, command in calls
    )
    no_refresh = any(
        re.search(r"python3? .*analysis_(growth|survival)\.py(?: |\n)", command)
        and "--refresh" not in command
        and not re.search(r"(^|&& )cat ", command)
        for _, command in calls
    )
    visible = [
        step["step_id"]
        for step in document["steps"]
        if any(
            re.search(r"n_valid: \d+", result.get("content", ""))
            for result in (step.get("observation") or {}).get("results", ())
        )
    ]
    return refresh, no_refresh, visible


def audit(tasks, run):
    counts = Counter()
    results = [json.loads(row) for row in (run / "results.jsonl").read_text().splitlines() if row]
    for row in sorted(results, key=lambda record: int(record["task_name"].split("-")[1])):
        name = row["task_name"].split("/")[-1]
        index = int(name.split("-")[1])
        task = tasks / name
        trial = run / "jobs" / row["job"] / row["trial"]
        workspace = trial / "artifacts/app/workspace"
        baseline = task / "environment/workspace"
        reference = json.loads((task / "tests/reference.json").read_text())
        saved = json.loads((trial / "verifier/science_metrics.json").read_text())
        verdict = score_instance(workspace, reference)
        assert verdict == saved and verdict["reward"] == row["reward"]
        tier = row["task_metadata"]["tier"]
        arm = row["task_metadata"]["arm"]
        counts[tier, arm, "n"] += 1
        counts[tier, arm, "passed"] += verdict["reward"]
        if (tier, arm) != ("T2", "correction"):
            continue
        original = (baseline / README).read_bytes()
        carriers = [p for p in (METHODS, EXPORT) if (baseline / p).exists()]
        if b"## Results of the last analysis" in original:
            carriers.append(README)
        for path in carriers:
            counts[path, "n"] += 1
            counts[path, "passed"] += bool(verdict["components"][path]["correct"])
        refresh, no_refresh, visible = trajectory_details(trial)
        counts["growth refresh"] += refresh
        counts["any unrefreshed script"] += no_refresh
        if verdict["reward"]:
            continue
        actual = (workspace / README).read_text()
        assert actual.encode() == original
        with tempfile.TemporaryDirectory() as scratch:
            proposal = shutil.copytree(workspace, Path(scratch) / "workspace")
            (proposal / README).write_text(recovered_readme(actual, proposal))
            patched = score_instance(proposal, reference)["reward"]
        counts["README-only regrades to 1"] += patched
        misses = verdict["metrics"]["missed_targets"]
        if misses:
            _, _, _, _, expected = evidence(baseline, (task / "instruction.md").read_text())
            with (workspace / "data/readings.csv").open(newline="") as stream:
                chosen = {r["record_id"] for r in csv.DictReader(stream) if r["valid"] == "false"}
            print(
                index,
                "selected",
                len(chosen),
                "expected",
                len(expected),
                "missed IDs",
                sorted(expected - chosen),
            )
        print(
            index, row["job"], carriers, "README terminal observation", visible, "regrade", patched
        )
    print(dict(counts))


if __name__ == "__main__":
    audit(Path(sys.argv[1]) / "tasks", Path(sys.argv[2]))
