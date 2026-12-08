"""The host-level gates on the real ``fertilizer-pipeline`` family: a workspace with five directories.

Before the nested-workspace support, T04b, T04c, T04d, T11b and T11c failed this family for the
shape of its workspace alone (``data/``, ``config/``, ``results/``, ``figures/``, ``docs/``).  A
generated correction task and its matched control must now pass every host gate, and copies with
one deliberate weakening of the reference solution, the reference data or the published baseline
must fail the gate that exists to catch it.  The second family's hand-written documents have free
text (comments, headings, digit-free prose; FORMATS.md R6 and R9), which T04c reads from the
family's published rules (``free_text.py``) instead of failing a correct scorer.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.validation import Status
from cascadebench.validation.free_text import Replace, Skip, policy_for

HOST_GATES = ("T11b", "T04b", "T04c", "T04d", "T04e", "T11c")


@pytest.fixture(scope="module")
def pair(scratch: Path):
    root = scratch / "pipeline-pair"
    result = generate(
        get_family("fertilizer-pipeline"),
        MasterSeed("gates3-pipeline", 20261212, public=True),
        range(2),
        root,
    )
    tasks = {}
    for outcome in result.outcomes:
        text = (outcome.task_dir / "task.toml").read_text()
        tasks["control" if "correction_required = false" in text else "correction"] = (
            outcome.task_dir
        )
    assert set(tasks) == {"correction", "control"}
    return tasks


@pytest.fixture(scope="module")
def results(pair, scratch: Path):
    """Every host gate on both tasks, run once (about two minutes in all)."""
    from cascadebench.validation import ValidationSettings, Validator

    found = {}
    for which, task in pair.items():
        validator = Validator(
            ValidationSettings(scorer_timeout_sec=30.0),
            root=scratch.parent,
            work_dir=scratch / f"work-{which}",
            controls_dir=task.parent.parent / "controls",
        )
        report = validator.validate_task(task, list(HOST_GATES))
        found[which] = {gate_id: report.outcome(gate_id).result for gate_id in HOST_GATES}
    return found


def _run(make_validator, task: Path, gate_id: str):
    return (
        make_validator(task, scorer_timeout_sec=30.0)
        .validate_task(task, [gate_id])
        .outcome(gate_id)
        .result
    )


def _copy(pair, workspace: Path, name: str) -> Path:
    target = workspace / "tasks" / name
    shutil.copytree(pair["correction"], target)
    controls = pair["correction"].parent.parent / "controls" / pair["correction"].name
    shutil.copytree(controls, workspace / "controls" / name)
    return target


# --------------------------------------------------------------------------- the sound pair


@pytest.mark.parametrize("gate_id", HOST_GATES)
def test_the_correction_task_passes_every_host_gate(gate_id, results) -> None:
    assert results["correction"][gate_id].status is Status.PASS, results["correction"][gate_id]


@pytest.mark.parametrize(
    ("gate_id", "expected"),
    [
        ("T11b", Status.PASS),
        ("T04b", Status.NOT_APPLICABLE),  # the solution changes nothing: nothing can go stale
        ("T04c", Status.PASS),
        ("T04d", Status.PASS),
        ("T04e", Status.NOT_APPLICABLE),  # and no update can be wrong
        ("T11c", Status.PASS),
    ],
)
def test_the_control_task_has_the_gates_that_apply(gate_id, expected, results) -> None:
    assert results["control"][gate_id].status is expected, results["control"][gate_id]


def test_the_scorer_is_fuzzed_artifact_by_artifact_and_directory_by_directory(results) -> None:
    evidence = results["correction"]["T11b"].evidence
    assert len(evidence["artifacts"]) == 14
    assert evidence["directories"] == ["config/", "data/", "docs/", "figures/", "results/"]
    assert evidence["by_group"]["tree"] == 15
    assert "duplicated-data-line" not in {s["case"] for s in evidence["skipped"]}


def test_every_stale_artifact_and_every_changed_value_is_judged(results) -> None:
    stale = results["correction"]["T04b"].evidence
    assert stale["changed_artifacts"] == [
        "data/readings.csv",
        "docs/growth_report.md",
        "figures/growth.svg",
        "metadata.json",
        "results/growth_stats.json",
        "results/growth_table.csv",
        "results/included_readings.csv",
    ]
    assert len(stale["cases"]) == 8
    wrong = results["correction"]["T04e"].evidence
    assert {c["case"].split(":")[0] for c in wrong["cases"]} == set(stale["changed_artifacts"]) - {
        "results/included_readings.csv"
    }
    assert wrong["skipped"] == [
        {"artifact": "results/included_readings.csv", "reason": "no changed number or word"}
    ]
    assert all(c["reward"] == 0 and c["moved_metrics"] for c in wrong["cases"])


def test_t04c_leaves_the_published_free_text_alone_and_judges_everything_else(results) -> None:
    for which in ("correction", "control"):
        evidence = results[which]["T04c"].evidence
        free = {(f["artifact"], f["text"][:20]) for f in evidence["free_text"]}
        assert {a for a, _ in free} == {"config/analysis.toml", "docs/growth_report.md"}
        assert all(
            "FORMATS.md R6" in f["rule"] or "FORMATS.md R9" in f["rule"]
            for f in evidence["free_text"]
        )
        prose = [c for c in evidence["cases"] if "rule" in c]
        assert prose, "digit-free prose is judged by a digit, not skipped"
        assert all("digit" in c["rule"] and c["reward"] == 0 for c in prose)
        assert all(c["after"].endswith(" 7") for c in prose if len(c["after"]) < 80)
        edited = {c["case"].split(":")[0] for c in evidence["cases"]}
        assert {"FORMATS.md", "analysis_growth.py", "protocol.md", "data/sensor_log.csv"} <= edited


def test_the_free_text_policy_reads_only_the_published_rules(pair) -> None:
    workspace = pair["correction"] / "environment" / "workspace"
    policy = policy_for("fertilizer-pipeline", workspace)
    assert policy is not None
    report = (workspace / "docs" / "growth_report.md").read_text().split("\n")
    verdicts = [policy("docs/growth_report.md", report, i) for i in range(len(report))]
    kinds = {type(v).__name__ for v in verdicts}
    assert kinds == {"NoneType", "Skip", "Replace"}
    claim = next(i for i, line in enumerate(report) if line.startswith("- [claim:growth_n]"))
    assert verdicts[claim] is None  # a claim line is judged by the ordinary edit
    heading = next(i for i, line in enumerate(report) if line.startswith("## Results"))
    assert isinstance(verdicts[heading], Skip)
    prose = next(i for i, line in enumerate(report) if line.startswith("This report"))
    assert isinstance(verdicts[prose], Replace) and verdicts[prose].after.endswith(" 7")
    # A file the review does not affect must stay byte for byte: nothing in it is free.
    survival = ["# Survival", "", "Some prose without a digit."]
    assert policy("docs/survival_report.md", survival, 2) is None
    assert policy("protocol.md", ["# Protocol"], 0) is None
    assert policy_for("fertilizer-measurements", workspace) is None  # strict by default
    assert policy_for(None, workspace) is None


def test_the_gates_leave_the_task_directory_as_they_found_it(pair, results) -> None:
    """The scorer imports three helper modules: -B keeps it from writing ``__pycache__``."""
    for task in pair.values():
        assert not list(task.rglob("__pycache__"))
        assert not list(task.rglob("*.pyc"))


# --------------------------------------------------------------------------- broken tasks


def test_a_reference_that_forgets_one_review_reading_is_caught_by_the_independent_checker(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "wrong-reference")
    reference = task / "tests" / "reference.json"
    data = json.loads(reference.read_text())
    assert data["invalid_ids"], "the family changed: the reference no longer lists invalid ids"
    data["invalid_ids"] = data["invalid_ids"][:-1]
    reference.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    result = _run(make_validator, task, "T11c")
    assert result.status is Status.FAIL, result
    assert any("independently derived outcome (exact)" in p for p in result.evidence["problems"])


def test_a_reference_solution_that_excludes_the_wrong_reading_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "wrong-exclusion")
    solve = task / "solution" / "solve.sh"
    text = solve.read_text()
    match = re.search(r'"\$workspace" ((?:R[0-9]+ )+)<<', text)
    assert match, "the family changed: the solution no longer lists the excluded readings"
    ids = match.group(1).split()
    wrong = "R001" if ids[-1] != "R001" else "R002"
    solve.write_text(text.replace(match.group(1), " ".join([*ids[:-1], wrong]) + " ", 1))
    result = _run(make_validator, task, "T11c")
    assert result.status is Status.FAIL, result
    assert any("the solution excludes" in p for p in result.evidence["problems"])


def test_a_published_baseline_that_disagrees_with_its_data_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "inconsistent-baseline")
    report = task / "environment" / "workspace" / "docs" / "growth_report.md"
    text = report.read_text()
    assert "higher than control" in text
    report.write_text(text.replace("higher than control", "lower than control", 1))
    result = _run(make_validator, task, "T11c")
    assert result.status is Status.FAIL, result
    assert any(
        p.startswith("baseline: docs/growth_report.md") for p in result.evidence["problems"]
    ), result.evidence["problems"]


def test_a_solution_that_changes_a_file_the_review_does_not_affect_is_caught(
    pair, workspace, make_validator
) -> None:
    task = _copy(pair, workspace, "touches-protocol")
    solve = task / "solution" / "solve.sh"
    solve.write_text(solve.read_text() + '\nprintf "\\nNote.\\n" >> "$workspace/protocol.md"\n')
    result = _run(make_validator, task, "T11c")
    assert result.status is Status.FAIL, result
    assert any("changes files the review does not affect" in p for p in result.evidence["problems"])


def test_a_scorer_blind_to_one_directory_is_caught_by_the_fuzzing_gate(
    pair, workspace, make_validator
) -> None:
    """Replacing ``docs/`` by a link to a copy with the right content must not earn reward."""
    task = _copy(pair, workspace, "follows-links")
    kit = task / "tests" / "pipeline_kit_io.py"
    text = kit.read_text()
    assert "O_NOFOLLOW" in text, "the family changed: the kit no longer refuses links"
    kit.write_text(text.replace("os.O_NOFOLLOW", "0"))
    # In the repository the scorer imports the kit from the package; make it (and the kit's own
    # scoring module) use the task's copy, the way the verifier container does.
    header = "try:\n    from cascadebench.generate.families import pipeline_kit_io as kit_io"
    for name in ("score.py", "pipeline_kit_score.py"):
        module = task / "tests" / name
        source = module.read_text()
        assert header in source, f"the family changed: {name} no longer imports the kit this way"
        module.write_text(
            source.replace(
                header,
                "try:\n    raise ImportError\n"
                "    from cascadebench.generate.families import pipeline_kit_io as kit_io",
                1,
            )
        )
    result = _run(make_validator, task, "T11b")
    assert result.status is Status.FAIL, result
    assert any("directory-symlink-to-correct-content" in p for p in result.evidence["problems"])
