"""The host-level acceptance gates on the real ``fertilizer-measurements`` family.

Generated instances (a correction task and its matched no-correction control) must pass the
gates; copies of the correction task with one deliberate weakening of the verifier or of the
reference solution must fail the gate that exists to catch it.  The mutations edit the text of
the generated ``tests/score.py`` and ``solution/solve.sh``; if the family changes so that a
target text no longer exists, the test fails loudly (the mutation must be updated), it is never
skipped.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from cascadebench.generate import MasterSeed, _pure, generate, get_family
from cascadebench.validation import Status

HOST_GATES = ("T11b", "T04b", "T04c", "T04d", "T11c")
_OVERLAY = _pure._ISOLATED_COMPOSE  # the framework's network-isolation overlay, exact bytes


@pytest.fixture(scope="module")
def pair(scratch: Path):
    root = scratch / "fertilizer-pair"
    result = generate(
        get_family("fertilizer-measurements"),
        MasterSeed("gates-family-test", 20261207, public=True),
        range(2),
        root,
    )
    tasks = {}
    for outcome in result.outcomes:
        metadata = (outcome.task_dir / "task.toml").read_text()
        key = "control" if "correction_required = false" in metadata else "correction"
        tasks[key] = outcome.task_dir
    assert set(tasks) == {"correction", "control"}
    return tasks


def _run(make_validator, task: Path, gate_id: str):
    return (
        make_validator(task, scorer_timeout_sec=30.0)
        .validate_task(task, [gate_id])
        .outcome(gate_id)
    )


@pytest.mark.parametrize("gate_id", HOST_GATES)
def test_the_correction_task_passes_every_host_gate(gate_id, pair, make_validator) -> None:
    result = _run(make_validator, pair["correction"], gate_id).result
    assert result.status is Status.PASS, result


@pytest.mark.parametrize(
    ("gate_id", "expected"),
    [
        ("T11b", Status.PASS),
        ("T04b", Status.NOT_APPLICABLE),  # the solution changes nothing: nothing can go stale
        ("T04c", Status.PASS),
        ("T04d", Status.PASS),
        ("T11c", Status.PASS),
    ],
)
def test_the_control_task_has_the_gates_that_apply(gate_id, expected, pair, make_validator) -> None:
    result = _run(make_validator, pair["control"], gate_id).result
    assert result.status is expected, result


@pytest.mark.parametrize("which", ["correction", "control"])
def test_the_generated_pair_passes_the_canary_gate(which, pair, make_validator) -> None:
    """Every generated instance holds the framework's isolation overlay, which has no canary."""
    task = pair[which]
    result = _run(make_validator, task, "T15a").result
    assert result.status is Status.PASS, result
    compose = task / "environment" / "docker-compose.yaml"
    assert compose.is_file()
    # the exemption is used exactly when the file is the framework's constant, byte for byte
    exempt = ["environment/docker-compose.yaml"] if compose.read_bytes() == _OVERLAY else []
    assert result.evidence["exempt"] == exempt


def test_a_generated_task_with_a_modified_overlay_fails_the_canary_gate(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "modified-overlay")
    (task / "environment" / "docker-compose.yaml").write_bytes(_OVERLAY + b"# a note\n")
    result = _run(make_validator, task, "T15a").result
    assert result.status is Status.FAIL, result
    assert result.evidence["missing"] == ["environment/docker-compose.yaml"]
    assert result.evidence["exempt"] == []


def test_the_correction_task_is_checked_against_every_stale_artifact(pair, make_validator) -> None:
    result = _run(make_validator, pair["correction"], "T04b").result
    changed = result.evidence["changed_artifacts"]
    assert {"data.csv", "statistics.json", "figure.svg", "report.md", "summary.md"} <= set(changed)
    assert len(result.evidence["cases"]) == len(changed) + 1
    independent = _run(make_validator, pair["correction"], "T11c").result
    exact = next(s for s in independent.evidence["scenarios"] if s["scenario"] == "exact")
    named = sorted(
        re.findall(r"`([A-Za-z]+[0-9]+)`", (pair["correction"] / "instruction.md").read_text())
    )
    assert named and exact["reward"] == 1.0 and exact["excluded"] == named
    near_misses = [s for s in independent.evidence["scenarios"] if s["scenario"] != "exact"]
    assert len(near_misses) >= 3 and all(s["reward"] == 0 for s in near_misses)


# --------------------------------------------------------------------------- weakened tasks


def _copy(pair, scratch_workspace: Path, name: str) -> Path:
    target = scratch_workspace / "tasks" / name
    shutil.copytree(pair["correction"], target)
    controls = pair["correction"].parent.parent / "controls" / pair["correction"].name
    if controls.is_dir():  # the negative controls of the original, under the copy's name
        shutil.copytree(controls, scratch_workspace / "controls" / name)
    return target


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"the family changed: {old!r} is no longer in {path.name}; update the test"
    path.write_text(text.replace(old, new, 1))


def test_a_verifier_that_ignores_the_summary_is_caught(pair, workspace, make_validator) -> None:
    task = _copy(pair, workspace, "ignores-summary")
    scorer = task / "tests" / "score.py"
    _edit(scorer, '("statistics.json", "figure.svg", "report.md", "summary.md", "metadata.json")',
          '("statistics.json", "figure.svg", "report.md", "metadata.json")')  # fmt: skip
    stale = _run(make_validator, task, "T04b").result
    assert stale.status is Status.FAIL
    assert any(p.startswith("summary.md:stale") for p in stale.evidence["problems"])
    controls = _run(make_validator, task, "T04d").result
    assert controls.status is Status.FAIL
    assert any(
        p.startswith("stale-summary") and "earned reward 1" in p
        for p in controls.evidence["problems"]
    )
    fuzz = _run(make_validator, task, "T11b").result
    assert fuzz.status is Status.FAIL
    assert any(p.startswith("summary.md:garbage-bytes") for p in fuzz.evidence["problems"])


def test_a_verifier_that_never_reports_unnecessary_changes_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "never-unnecessary")
    # Every unchanged fact counts as preserved: the reward still fails the edited artifact, but no
    # preservation metric can say why.
    _edit(task / "tests" / "score.py",
          "    preserved = sum(\n        _same(filename, key, actual.get(key, _MISSING), expected[key]) for key in unchanged\n    )",
          "    preserved = len(unchanged)")  # fmt: skip
    result = _run(make_validator, task, "T04c").result
    assert result.status is Status.FAIL, result
    assert "unnecessary_modification_rate" in " ".join(result.evidence["problems"])


def test_a_wrong_reference_for_the_verifier_is_caught_by_the_independent_checker(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "wrong-reference")
    reference = task / "tests" / "reference.json"
    data = json.loads(reference.read_text())
    assert data["invalid_ids"], "the family changed: the reference no longer lists invalid ids"
    data["invalid_ids"] = data["invalid_ids"][:-1]  # the verifier forgets one named record
    reference.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    result = _run(make_validator, task, "T11c").result
    assert result.status is Status.FAIL, result
    assert any("independently derived outcome (exact)" in p for p in result.evidence["problems"])


def test_a_reference_solution_that_excludes_the_wrong_record_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "wrong-exclusion")
    solve = task / "solution" / "solve.sh"
    match = re.search(r"\"\$workspace\" ((?:[A-Z][0-9]+ )+)<<", solve.read_text())
    assert match, "the family changed: the solution no longer lists the excluded records"
    ids = match.group(1).split()
    wrong = ["C01", "C02"][ids[-1] == "C01"]
    _edit(solve, match.group(1), " ".join([*ids[:-1], wrong]) + " ")
    result = _run(make_validator, task, "T11c").result
    assert result.status is Status.FAIL, result
    assert any("the solution excludes" in p for p in result.evidence["problems"])


def test_a_published_baseline_that_disagrees_with_its_own_data_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "inconsistent-baseline")
    workspace_dir = task / "environment" / "workspace"
    summary = workspace_dir / "summary.md"
    found = re.search(r"Fertilizer A: (higher|lower) than control\.", summary.read_text())
    assert found, "the family changed: the summary no longer states the direction of fertilizer A"
    opposite = {"higher": "lower", "lower": "higher"}[found.group(1)]
    _edit(summary, found.group(0), f"Fertilizer A: {opposite} than control.")
    result = _run(make_validator, task, "T11c").result
    assert result.status is Status.FAIL, result
    assert any(
        "baseline: summary.md: conclusion disagrees" in p for p in result.evidence["problems"]
    )
