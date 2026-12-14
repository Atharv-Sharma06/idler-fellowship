"""Audit saved calibration scores and check the published failure attribution.

Run the archive replay from the repo root:
python tests/review/test_review_engine_m4c_calibration.py --scratch .scratch/r3
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from test_review_engine_m4_contract import solve

from cascadebench.generate.engine.scorer import score_instance

ROOT = Path(__file__).resolve().parents[2]


def bundled_score(task, candidate):
    result = subprocess.run(
        [sys.executable, "-IB", str(task / "tests/score.py"), str(candidate)],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return json.loads(result.stdout)


def audit(version, scratch):
    run = ROOT / "jobs" / f"local-engine-calibration-{version}"
    pool = ROOT / ".scratch" / f"engine-calib-{version}"
    totals = Counter()
    rows = sorted(
        map(json.loads, (run / "results.jsonl").read_text().splitlines()),
        key=lambda row: int(row["task_id"].split("-")[1]),
    )
    for row in rows:
        name = row["task_id"]
        index = int(name.split("-")[1])
        trial = run / "jobs" / row["job"] / row["trial"]
        task = pool / "tasks" / name
        archive = trial / "artifacts/app/workspace"
        expected = json.loads((trial / "verifier/science_metrics.json").read_text())
        with tempfile.TemporaryDirectory(dir=scratch) as directory:
            local = Path(directory)
            candidate = shutil.copytree(archive, local / "candidate")
            result = bundled_score(task, candidate)
            assert result == expected and result["reward"] == row["reward"], (version, index)
            if version == "130":
                ref = json.loads((task / "tests/reference.json").read_text())
                assert result == score_instance(candidate, ref), (version, index)
            meta = row["task_metadata"]
            totals[meta["tier"], meta["arm"], result["reward"]] += 1
            if result["reward"]:
                continue
            bad = {
                path: (checks["error"], checks["stale_facts"])
                for path, checks in result["components"].items()
                if not checks["correct"]
            }
            oracle = shutil.copytree(task / "environment/workspace", local / "oracle")
            solve(task, oracle)
            repair = {}
            for path in bad:
                before = (candidate / path).read_bytes()
                shutil.copyfile(oracle / path, candidate / path)
                repair[path] = bundled_score(task, candidate)["reward"]
                (candidate / path).write_bytes(before)
            for path in bad:
                shutil.copyfile(oracle / path, candidate / path)
            assert bundled_score(task, candidate)["reward"] == 1
            print(version, index, bad, "single-file repair rewards", repair, flush=True)
    print(version, sorted(totals.items()), flush=True)


def test_engine_does_not_attribute_the_depth_change_to_the_headline():
    engine = (ROOT / "docs/ENGINE.md").read_text()
    assert "it came from the headline, whose wording is fixed" not in engine


def test_engine_describes_the_measured_p4_policy():
    engine = (ROOT / "docs/ENGINE.md").read_text().split("### 16.3", 1)[1].split("### 16.4", 1)[0]
    assert "search that tries all three windows" not in engine
    assert "at the price of the controls" not in engine


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    options = parser.parse_args()
    options.scratch.mkdir(parents=True, exist_ok=True)
    for archive_version in ("120", "130"):
        audit(archive_version, options.scratch.resolve())
