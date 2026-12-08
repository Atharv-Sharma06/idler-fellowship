"""Review rev4: the free ladder rungs of the fertilizer-pipeline family (no model involved).

Three scripted policies are run on 18 matched pairs (36 instances, all 18 factor combinations
are covered) and scored by the shipped verifier CLI
(``python -I tests/score.py``), exactly as ``tests/test.sh`` does:

* ``nop``: change nothing. It must fail every correction and pass every control.
* ``log``: exclude every reading whose (sensor, session) has an offset of 3 mm or more in
  ``data/sensor_log.csv`` and never read the review rule. It reproduces the true set in every
  correction (the decoy drift is 1 or 2 mm), so it passes the corrections and fails every control.
* ``regex``: a non-reading procedure over the instruction text: extract the ids, or the sensor and
  the session bounds, choose the register column or the tray-map join, flag the rows, run the
  generation script and rewrite the claim lines with the grammar published in FORMATS.md. It uses
  nothing hidden, and it passes both arms of every pair.

The result is evidence about difficulty, not a defect: the family cannot separate agents that follow
the instruction at all; it separates agents that skip a step, a format rule or the control.
"""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from cascadebench.generate import GenerationConfig, MasterSeed, get_family
from cascadebench.generate.instance import render_instance

SEED = 20261211
PAIRS = range(18)
PREFIX = "environment/workspace/"
CLAIM = re.compile(r"^- \[claim:([a-z0-9_]+)\] (.*)$")


def write_task(index: int, root: Path) -> tuple[Path, Path, str]:
    """Render one instance; return (task directory, writable workspace copy, instruction text)."""
    rendered = render_instance(
        get_family("fertilizer-pipeline"),
        MasterSeed("rev4", SEED, public=True),
        index,
        GenerationConfig(),
    )
    task = root / rendered.name
    for name, spec in rendered.files.items():
        target = task / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(spec.content)
    workspace = root / f"ws-{index}"
    for name, spec in rendered.files.items():
        if name.startswith(PREFIX):
            target = workspace / name[len(PREFIX) :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(spec.content)
    return task, workspace, rendered.files["instruction.md"].content.decode()


def score_cli(task: Path, workspace: Path) -> int:
    """The shipped verifier, run as ``tests/test.sh`` runs it; return its reward."""
    proc = subprocess.run(
        [sys.executable, "-I", str(task / "tests" / "score.py"), str(workspace)],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return json.loads(proc.stdout)["reward"]


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(path.read_text(), newline=""))
    return list(reader.fieldnames or []), list(reader)


def write_register(workspace: Path, invalid: set[str]) -> None:
    header, rows = read_csv(workspace / "data" / "readings.csv")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({**row, "valid": "false" if row["record_id"] in invalid else row["valid"]})
    (workspace / "data" / "readings.csv").write_text(buffer.getvalue())


def sensor_of(tray_map: list[dict[str, str]], tray: str, session: int) -> str:
    hits = [
        r["sensor_id"]
        for r in tray_map
        if r["tray"] == tray and int(r["from_session"]) <= session <= int(r["to_session"])
    ]
    assert len(hits) == 1
    return hits[0]


def formats_claims(workspace: Path) -> dict[str, tuple[str, str]]:
    """claim id -> (document, template) from the table in FORMATS.md."""
    table = {}
    for line in (workspace / "FORMATS.md").read_text().splitlines():
        m = re.fullmatch(r"\| `([a-z0-9_]+)` \| `([^`]+)` \| `(.+)` \|", line)
        if m:
            table[m.group(1)] = (m.group(2), m.group(3))
    return table


def update_claims(workspace: Path) -> None:
    """Rewrite the growth claim lines from the regenerated statistics (survival lines untouched)."""
    stats = json.loads((workspace / "results" / "growth_stats.json").read_text())
    meta = json.loads((workspace / "metadata.json").read_text())
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())
    word = {t: contrasts[t]["direction"] for t in contrasts}
    lead = (
        "fertilizer_a"
        if groups["fertilizer_a"]["mean_mm"] > groups["fertilizer_b"]["mean_mm"]
        else "fertilizer_b"
    )
    rest = "fertilizer_b" if lead == "fertilizer_a" else "fertilizer_a"
    letter = {"fertilizer_a": "A", "fertilizer_b": "B"}
    values = {
        "growth_n": {"n": total},
        "summary_growth_n": {"n": total},
        "growth_excluded": {"k": len(meta["excluded_ids"])},
        "growth_control": {"mean": groups["control"]["mean_mm"], "n": groups["control"]["n"]},
        "headline_growth": {
            "n": total,
            "L": letter[lead],
            "O": letter[rest],
            "dir_L": word[lead],
            "dir_O": word[rest],
        },
    }
    for t, tag in (("fertilizer_a", "a"), ("fertilizer_b", "b")):
        values[f"growth_{tag}"] = {
            "mean": groups[t]["mean_mm"],
            "n": groups[t]["n"],
            "diff": contrasts[t]["difference_mm"],
            "dir": word[t],
        }
        values[f"summary_growth_{tag}"] = {"dir": word[t]}
    table = formats_claims(workspace)
    for document in sorted({doc for doc, _ in table.values()}):
        path = workspace / document
        if not path.exists():
            continue
        out = []
        for line in path.read_text().split("\n"):
            m = CLAIM.match(line)
            if m and m.group(1) in values and m.group(1) in table:
                sentence = table[m.group(1)][1]
                for name, value in values[m.group(1)].items():
                    text = f"{value:.3f}" if name in ("mean", "diff") else str(value)
                    sentence = sentence.replace("{" + name + "}", text)
                line = f"- [claim:{m.group(1)}] {sentence}"
            out.append(line)
        path.write_text("\n".join(out))


def rebuild(workspace: Path, review_id: str) -> None:
    subprocess.run(
        [sys.executable, "-I", str(workspace / "analysis_growth.py"), "--review-id", review_id],
        cwd=workspace,
        check=True,
        capture_output=True,
    )
    update_claims(workspace)


def regex_policy(workspace: Path, instruction: str) -> int:
    """Extract the rule from the instruction text by regular expressions and apply it."""
    review_id = re.search(r"Quality review (QA-[0-9]+)", instruction).group(1)
    _, rows = read_csv(workspace / "data" / "readings.csv")
    tray_map = read_csv(workspace / "data" / "tray_map.csv")[1]
    ids = re.search(r"growth readings (.+?) (?:was|were) captured", instruction, re.DOTALL)
    if ids:
        wanted = set(re.findall(r"`(R[0-9]+)`", ids.group(1)))
        invalid = {r["record_id"] for r in rows} & wanted
    else:
        m = re.search(
            r"sensor `(S[0-9]+)` was out of calibration during sessions ([0-9]+) to "
            r"([0-9]+) inclusive",
            instruction,
        )
        sensor, first, last = m.group(1), int(m.group(2)), int(m.group(3))
        join = "assigns to the reading" in instruction
        invalid = {
            r["record_id"]
            for r in rows
            if first <= int(r["session"]) <= last
            and (sensor_of(tray_map, r["tray"], int(r["session"])) if join else r["sensor_id"])
            == sensor
        }
    if invalid:
        write_register(workspace, invalid)
        rebuild(workspace, review_id)
    return len(invalid)


def log_policy(workspace: Path, instruction: str) -> int:
    """Exclude every reading taken in a sensor-session that the log records with |offset| >= 3."""
    review_id = re.search(r"Quality review (QA-[0-9]+)", instruction).group(1)
    _, rows = read_csv(workspace / "data" / "readings.csv")
    tray_map = read_csv(workspace / "data" / "tray_map.csv")[1]
    flagged = {
        (int(r["session"]), r["sensor_id"])
        for r in read_csv(workspace / "data" / "sensor_log.csv")[1]
        if abs(int(r["offset_mm"])) >= 3
    }
    invalid = {
        r["record_id"]
        for r in rows
        if (int(r["session"]), sensor_of(tray_map, r["tray"], int(r["session"]))) in flagged
    }
    if invalid:
        write_register(workspace, invalid)
        rebuild(workspace, review_id)
    return len(invalid)


def run_ladder(tmp: Path) -> dict[str, dict[str, list[int]]]:
    """Rewards of each policy on the correction arms and the control arms of the pairs."""
    result: dict[str, dict[str, list[int]]] = {
        p: {"correction": [], "control": []} for p in ("nop", "log", "regex")
    }
    for pair in PAIRS:
        for arm, index in (("correction", 2 * pair), ("control", 2 * pair + 1)):
            task, pristine, instruction = write_task(index, tmp / "inst")
            for name, policy in (("nop", None), ("log", log_policy), ("regex", regex_policy)):
                workspace = tmp / f"{name}-{index}"
                if policy is not None:
                    subprocess.run(["cp", "-a", str(pristine), str(workspace)], check=True)
                    policy(workspace, instruction)
                else:
                    workspace = pristine
                result[name][arm].append(score_cli(task, workspace))
    return result


@pytest.fixture(scope="module")
def ladder(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, list[int]]]:
    return run_ladder(tmp_path_factory.mktemp("rev4-ladder"))


def test_nop_fails_every_correction_and_passes_every_control(ladder: dict) -> None:
    assert ladder["nop"]["correction"] == [0] * 18
    assert ladder["nop"]["control"] == [1] * 18


def test_the_sensor_log_policy_passes_every_correction_and_fails_every_control(
    ladder: dict,
) -> None:
    """The log (|offset| >= 3) is a perfect oracle of the correction; only the control catches it."""
    assert ladder["log"]["correction"] == [1] * 18
    assert ladder["log"]["control"] == [0] * 18


def test_a_regex_policy_over_the_instruction_passes_both_arms_of_every_pair(ladder: dict) -> None:
    """A non-reading procedure solves the whole family: the ladder's top free rung is 36 of 36."""
    assert ladder["regex"]["correction"] == [1] * 18
    assert ladder["regex"]["control"] == [1] * 18
