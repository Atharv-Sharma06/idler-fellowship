"""T04b, T04c and T11c on a small workflow whose scorer can be broken in one line.

The "mini" workflow (``artifact_fixtures``) has four artifacts: raw data, statistics, a summary
and an unaffected protocol.  Its reference solution excludes one record and rewrites three of
them.  Each fault is one flag of the scorer; the gate must fail it for the stated reason and
pass the unbroken scorer with positive evidence.
"""

from __future__ import annotations

import pytest
from artifact_fixtures import (
    MINI_BASELINE,
    MINI_SOLVED,
    add_contract,
    mini_scorer,
    mini_solve,
    set_metadata,
)

from cascadebench.validation import Status


def _mini(make_task, *flags, correction: bool | None = True, solved=MINI_SOLVED,
          scorer_solved=None, family: str | None = None):  # fmt: skip
    task = make_task(None)
    add_contract(
        task,
        workspace=MINI_BASELINE,
        solve=mini_solve(solved, MINI_BASELINE),
        scorer=mini_scorer(*flags, solved=scorer_solved or solved),
    )
    if correction is not None:
        set_metadata(task, correction_required=correction)
    if family:
        path = task / "task.toml"
        path.write_text(path.read_text() + f'\n[metadata.generator]\nfamily = "{family}"\n')
    return task


def _gate(make_validator, task, gate_id: str):
    return (
        make_validator(task, scorer_timeout_sec=10.0)
        .validate_task(task, [gate_id])
        .outcome(gate_id)
    )


# --------------------------------------------------------------------------- T04b


def test_t04b_passes_with_one_case_per_changed_artifact(make_task, make_validator) -> None:
    result = _gate(make_validator, _mini(make_task), "T04b").result
    assert result.status is Status.PASS, result
    labels = [row["case"] for row in result.evidence["cases"]]
    assert labels == [
        "all-artifacts-stale",
        "data.csv:stale",
        "stats.json:stale",
        "summary.md:stale",
    ]
    assert result.evidence["changed_artifacts"] == ["data.csv", "stats.json", "summary.md"]
    assert all(row["reward"] == 0 and row["moved_metrics"] for row in result.evidence["cases"])
    assert not result.cacheable


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        ("ignore-summary", "summary.md:stale: earned reward 1"),
        ("frozen-metrics", "no documented stale_artifact_rate"),
        ("no-metrics", "reports no metrics"),
        ("stale-not-flagged", "no documented stale_artifact_rate"),
        ("partial-credit", "earned reward"),
    ],
)
def test_t04b_catches_a_scorer_that_misses_or_cannot_explain_staleness(
    flag, expected, make_task, make_validator
) -> None:
    result = _gate(make_validator, _mini(make_task, flag), "T04b").result
    assert result.status is Status.FAIL, result
    assert expected in " ".join(result.evidence["problems"]), result.evidence["problems"]


def test_t04b_scope(make_task, make_validator) -> None:
    # No correction: the solution changes nothing, so nothing can go stale.
    control = _mini(make_task, correction=False, solved=MINI_BASELINE)
    assert _gate(make_validator, control, "T04b").result.status is Status.NOT_APPLICABLE


def test_t04b_correction_task_whose_solution_changes_nothing_fails(
    make_task, make_validator
) -> None:
    task = _mini(make_task, correction=True, solved=MINI_BASELINE)
    result = _gate(make_validator, task, "T04b").result
    assert result.status is Status.FAIL
    assert "changes no artifact" in result.message


def test_t04b_requires_the_scorer_to_accept_the_solution_first(make_task, make_validator) -> None:
    wrong = dict(MINI_SOLVED, **{"summary.md": "# Summary\nsomething else\n"})
    task = _mini(make_task, scorer_solved=wrong)
    result = _gate(make_validator, task, "T04b").result
    assert result.status is Status.FAIL
    assert "did not award full reward to the trusted solution" in result.message


def test_t04b_without_the_contract_is_not_applicable(make_task, make_validator) -> None:
    assert _gate(make_validator, make_task(None), "T04b").result.status is Status.NOT_APPLICABLE


# --------------------------------------------------------------------------- T04c


def test_t04c_passes_with_edits_of_unaffected_and_affected_artifacts(
    make_task, make_validator
) -> None:
    result = _gate(make_validator, _mini(make_task), "T04c").result
    assert result.status is Status.PASS, result
    kinds = {row["kind"] for row in result.evidence["cases"]}
    assert kinds == {"unaffected-artifact", "unchanged-line-of-affected-artifact"}
    names = {row["case"].split(":")[0] for row in result.evidence["cases"]}
    assert {"protocol.md", "data.csv"} <= names
    assert all(row["reward"] == 0 and row["moved_metrics"] for row in result.evidence["cases"])
    assert not result.cacheable


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        ("ignore-protocol", "protocol.md:line"),
        ("unnecessary-not-flagged", "no documented unnecessary_modification_rate"),
        ("frozen-metrics", "no documented unnecessary_modification_rate"),
        ("no-metrics", "reports no metrics"),
        ("partial-credit", "earned reward"),
    ],
)
def test_t04c_catches_a_scorer_that_misses_or_cannot_explain_modifications(
    flag, expected, make_task, make_validator
) -> None:
    result = _gate(make_validator, _mini(make_task, flag), "T04c").result
    assert result.status is Status.FAIL, result
    assert expected in " ".join(result.evidence["problems"]), result.evidence["problems"]


def test_t04c_on_a_control_edits_every_artifact(make_task, make_validator) -> None:
    task = _mini(make_task, correction=False, solved=MINI_BASELINE)
    result = _gate(make_validator, task, "T04c").result
    assert result.status is Status.PASS, result
    assert {row["kind"] for row in result.evidence["cases"]} == {"unaffected-artifact"}
    assert len({row["case"].split(":")[0] for row in result.evidence["cases"]}) == 4


def test_t04c_with_nothing_editable_has_no_evidence(make_task, make_validator) -> None:
    baseline = {"a.md": "\n\n"}
    task = make_task(None)
    add_contract(task, workspace=baseline, solve='printf "\\n\\n" > "$CASCADEBENCH_WORKSPACE/a.md"\n',
                 scorer="import json\nprint(json.dumps({'reward': 1}))\n")  # fmt: skip
    result = _gate(make_validator, task, "T04c").result
    assert result.status is Status.NOT_RUN
    assert result.message.startswith("no evidence")


# --------------------------------------------------------------------------- T04d


def _write_controls(task, controls: dict[str, str]) -> None:
    import shutil

    directory = task.parent.parent / "controls" / task.name
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    for name, text in controls.items():
        (directory / f"{name}.sh").write_text(text)


def _mini_controls() -> dict[str, str]:
    """Four wrong answers: a stale summary, an edited and a deleted unaffected artifact, and a
    valid record that was changed after the correction."""
    stale = dict(MINI_SOLVED, **{"summary.md": MINI_BASELINE["summary.md"]})
    edited = dict(MINI_SOLVED, **{"protocol.md": "# Protocol\nInclude every row.\n"})
    row = dict(
        MINI_SOLVED, **{"data.csv": MINI_SOLVED["data.csv"].replace("r1,10,true", "r1,99,true")}
    )
    solved = mini_solve(MINI_SOLVED, MINI_BASELINE)
    return {
        "stale-summary": mini_solve(stale, MINI_BASELINE),
        "edited-protocol": mini_solve(edited, MINI_BASELINE),
        "deleted-protocol": solved + 'rm "$CASCADEBENCH_WORKSPACE/protocol.md"\n',
        "changed-valid-row": mini_solve(row, MINI_BASELINE),
    }


def _t04d_on(task, make_validator, controls=None, **settings):
    _write_controls(task, controls if controls is not None else _mini_controls())
    validator = make_validator(task, scorer_timeout_sec=10.0, **settings)
    return validator.validate_task(task, ["T04d"]).outcome("T04d").result


def _t04d(make_task, make_validator, *flags, controls=None, **settings):
    return _t04d_on(_mini(make_task, *flags), make_validator, controls, **settings)


def test_t04d_classifies_every_control_and_requires_the_matching_metric(
    make_task, make_validator
) -> None:
    result = _t04d(make_task, make_validator)
    assert result.status is Status.PASS, result
    rows = {row["control"]: row for row in result.evidence["controls"]}
    assert set(rows) == {
        "stale-summary",
        "edited-protocol",
        "deleted-protocol",
        "changed-valid-row",
    }
    assert rows["stale-summary"]["states"]["stale"] == ["summary.md"]
    assert "stale_artifact_rate" in rows["stale-summary"]["moved_metrics"]
    assert rows["edited-protocol"]["states"]["unnecessary"] == ["protocol.md"]
    assert "unnecessary_modification_rate" in rows["edited-protocol"]["moved_metrics"]
    assert rows["deleted-protocol"]["states"]["unnecessary"] == ["protocol.md"]
    assert rows["changed-valid-row"]["states"]["wrong-update"] == ["data.csv"]
    assert all(row["reward"] == 0 for row in rows.values()) and not result.cacheable


@pytest.mark.parametrize(
    ("flag", "failing", "expected"),
    [
        ("ignore-summary", "stale-summary", "earned reward 1"),
        ("ignore-protocol", "edited-protocol", "earned reward 1"),
        ("stale-not-flagged", "stale-summary", "no documented stale_artifact_rate"),
        (
            "unnecessary-not-flagged",
            "edited-protocol",
            "no documented unnecessary_modification_rate",
        ),
        ("no-metrics", "stale-summary", "reports no metrics"),
        ("partial-credit", "stale-summary", "earned reward"),
    ],
)
def test_t04d_catches_a_control_that_is_accepted_or_unexplained(
    flag, failing, expected, make_task, make_validator
) -> None:
    result = _t04d(make_task, make_validator, flag)
    assert result.status is Status.FAIL, result
    assert any(p.startswith(failing) and expected in p for p in result.evidence["problems"]), (
        result.evidence["problems"]
    )


def test_t04d_catches_a_control_that_is_the_solution_and_a_scorer_that_ignores_added_files(
    make_task, make_validator
) -> None:
    task = _mini(make_task)
    solved = mini_solve(MINI_SOLVED, MINI_BASELINE)
    result = _t04d_on(task, make_validator, {"actually-correct": solved})
    assert result.status is Status.FAIL
    assert "its output equals the reference solution" in result.evidence["problems"][0]
    added = _t04d_on(
        task, make_validator,
        {"adds-a-file": solved + 'echo note > "$CASCADEBENCH_WORKSPACE/notes.txt"\n'},
    )  # fmt: skip
    assert added.status is Status.FAIL
    assert added.evidence["controls"][0]["states"]["added"] == ["notes.txt"]
    assert "earned reward 1" in added.evidence["problems"][0]


def test_t04d_counts_only_controls_that_can_run_on_the_host(make_task, make_validator) -> None:
    good = _mini_controls()
    unredirectable = {"hard-coded": "#!/bin/bash\nprintf x > /app/workspace/summary.md\n"}
    crashing = {"crashes": "#!/bin/bash\n# reads CASCADEBENCH_WORKSPACE\nexit 3\n"}
    task = _mini(make_task)
    result = _t04d_on(task, make_validator, {**good, **unredirectable, **crashing})
    assert result.status is Status.PASS, result
    assert {s["control"]: s["reason"] for s in result.evidence["skipped"]} == {
        "hard-coded": "does not read the variable",
        "crashes": "exited 3 on this host",
    }
    only_bad = _t04d_on(task, make_validator, {**unredirectable, **crashing})
    assert only_bad.status is Status.NOT_RUN and only_bad.message.startswith("no evidence")
    too_few = _t04d_on(task, make_validator, None, min_negative_controls=5)
    assert too_few.status is Status.NOT_RUN and "4 negative control(s)" in too_few.message


def test_t04d_is_not_applicable_without_the_contract(make_task, make_validator) -> None:
    assert _gate(make_validator, make_task(None), "T04d").result.status is Status.NOT_APPLICABLE


# --------------------------------------------------------------------------- T11c


def test_t11c_needs_a_registered_independent_checker(make_task, make_validator) -> None:
    # A task with the contract but a family that has no independent implementation cannot pass.
    task = _mini(make_task, family="some-other-family")
    result = _gate(make_validator, task, "T11c").result
    assert result.status is Status.NOT_RUN
    assert "no independent checker is registered for family 'some-other-family'" in result.message


def test_t11c_without_the_contract_is_not_applicable(make_task, make_validator) -> None:
    assert _gate(make_validator, make_task(None), "T11c").result.status is Status.NOT_APPLICABLE


def test_the_independent_checker_shares_no_code_with_the_family_or_its_verifier() -> None:
    import ast
    from pathlib import Path

    from cascadebench.validation import independent, independent_cell

    allowed = {
        "cascadebench.validation",
        "cascadebench.validation.artifacts",
        "cascadebench.validation.independent_cell",
    }
    for module in (independent, independent_cell):
        tree = ast.parse(Path(module.__file__).read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "cascadebench.validation":
                    assert {alias.name for alias in node.names} <= {"independent"}
                imported.add(node.module)
        assert not {name for name in imported if "generate" in name or "verifier" in name}
        assert {name for name in imported if name.startswith("cascadebench")} <= allowed
