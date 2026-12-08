"""Set-level gates for correction tasks and their matched controls: B04, B04b and B05a.

A control declares ``[metadata] correction_required = false``; its do-nothing agent must earn full
reward, a correction task's must earn nothing, and the two are the same experiment apart from the
correction.  Each rule has the broken task set that violates it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from artifact_fixtures import set_metadata

from cascadebench.hashing import hash_tree
from cascadebench.validation import Status, _harbor


def _rename(task: Path, name: str) -> None:
    path = task / "task.toml"
    path.write_text(path.read_text().replace("cascadebench-fixtures/baseline",
                                             f"cascadebench-fixtures/{name}"))  # fmt: skip


def _pair(make_task, *, pair: str = "p0") -> tuple[Path, Path]:
    """A correction task and its control: the baseline fixture twice, as one matched pair."""
    correction = make_task(None)
    control = correction.parent / "control"
    shutil.copytree(correction, control)
    _rename(control, "control")
    for task, flag in ((correction, True), (control, False)):
        set_metadata(task, correction_required=flag, matched_pair=pair, category="c",
                     difficulty="easy")  # fmt: skip
    (control / "instruction.md").write_text("A different instruction: nothing to correct.\n")
    return correction, control


def _b04b(make_validator, tasks):
    return make_validator(tasks[0]).validate_benchmark(list(tasks), ["B04b"]).outcome("B04b")


def test_a_matched_pair_passes(make_task, make_validator) -> None:
    outcome = _b04b(make_validator, _pair(make_task))
    assert outcome.result.status is Status.PASS, outcome.result
    (row,) = outcome.result.evidence["pairs"]
    assert row == {"pair": "p0", "corrections": ["baseline"], "controls": ["control"]}


def test_no_declared_corrections_is_not_applicable(make_task, make_validator) -> None:
    outcome = _b04b(make_validator, [make_task(None)])
    assert outcome.result.status is Status.NOT_APPLICABLE


def _scenario_environment_differs(correction: Path, control: Path) -> str:
    (control / "environment" / "Dockerfile").write_text(
        (control / "environment" / "Dockerfile").read_text() + "RUN echo changed\n"
    )
    return "differs from baseline in environment"


def _scenario_verifier_differs(correction: Path, control: Path) -> str:
    for task, text in ((correction, "print(1)\n"), (control, "print(2)\n")):
        (task / "tests" / "score.py").write_text(text)
    return "differs from baseline in tests/score.py"


def _scenario_same_instruction(correction: Path, control: Path) -> str:
    shutil.copy(correction / "instruction.md", control / "instruction.md")
    return "has the same instruction as baseline"


def _scenario_difficulty_differs(correction: Path, control: Path) -> str:
    path = control / "task.toml"
    path.write_text(path.read_text().replace('difficulty = "easy"', 'difficulty = "hard"'))
    return "differs from baseline in difficulty"


def _scenario_control_without_a_correction(correction: Path, control: Path) -> str:
    set_metadata_text = (
        (correction / "task.toml")
        .read_text()
        .replace("correction_required = true", "correction_required = false")
    )
    (correction / "task.toml").write_text(set_metadata_text)
    return "needs a correction task and a control, has 0 and 2"


def _scenario_correction_without_a_control(correction: Path, control: Path) -> str:
    path = control / "task.toml"
    path.write_text(
        path.read_text().replace("correction_required = false", "correction_required = true")
    )
    return "needs a correction task and a control, has 2 and 0"


def _scenario_no_partner_declared(correction: Path, control: Path) -> str:
    path = control / "task.toml"
    path.write_text(path.read_text().replace('matched_pair = "p0"\n', ""))
    return "control: no metadata.matched_pair"


def _scenario_flag_not_a_boolean(correction: Path, control: Path) -> str:
    path = control / "task.toml"
    path.write_text(path.read_text().replace("correction_required = false",
                                             'correction_required = "no"'))  # fmt: skip
    return "control: metadata.correction_required is not a boolean"


SCENARIOS = {
    "environment-differs": _scenario_environment_differs,
    "verifier-differs": _scenario_verifier_differs,
    "same-instruction": _scenario_same_instruction,
    "difficulty-differs": _scenario_difficulty_differs,
    "control-without-a-correction": _scenario_control_without_a_correction,
    "correction-without-a-control": _scenario_correction_without_a_control,
    "no-partner-declared": _scenario_no_partner_declared,
    "flag-not-a-boolean": _scenario_flag_not_a_boolean,
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_every_matching_defect_fails(scenario, make_task, make_validator) -> None:
    correction, control = _pair(make_task)
    expected = SCENARIOS[scenario](correction, control)
    result = _b04b(make_validator, [correction, control]).result
    assert result.status is Status.FAIL, result
    assert expected in " ".join(result.evidence["problems"]), result.evidence["problems"]


def test_a_correction_task_alone_fails(make_task, make_validator) -> None:
    correction, _control = _pair(make_task)
    result = _b04b(make_validator, [correction]).result
    assert result.status is Status.FAIL
    assert "needs a correction task and a control, has 1 and 0" in " ".join(
        result.evidence["problems"]
    )


# --------------------------------------------------------------------------- B04 and B05a


def _report(task: Path, statuses: dict[str, str], oracle=(1.0,), nop=(0.0,)) -> dict:
    gates = [{"id": k, "status": v, "deferred": False, "evidence": {}} for k, v in statuses.items()]
    for gate in gates:
        if gate["id"] == "T02a":
            gate["evidence"] = {"rewards": list(oracle)}
        if gate["id"] == "T03a":
            gate["evidence"] = {"rewards": list(nop)}
    subject = {"dir_name": task.name, "tree_digest": hash_tree(task).digest,
               "harbor_digest": _harbor.harbor_digest(task), "gate_selection": "all"}  # fmt: skip
    return {"subject": subject, "gates": gates}


GOOD = {"T02a": "pass", "T03a": "pass", "T06a": "pass", "T06b": "pass"}
CONTROL_GOOD = {**GOOD, "T06b": "not_applicable"}


def _set(make_validator, tasks, reports, ids):
    return make_validator(tasks[0]).validate_benchmark(tasks, ids, task_reports=reports)


def test_the_floor_is_zero_for_corrections_and_full_for_controls(make_task, make_validator) -> None:
    correction, control = _pair(make_task)
    tasks = [correction, control]
    reports = [
        _report(correction, GOOD, nop=(0.0, 0.0)),
        _report(control, CONTROL_GOOD, nop=(1.0, 1.0)),
    ]
    report = _set(make_validator, tasks, reports, ["B04", "B05a"])
    assert report.status_of("B04") is Status.PASS
    evidence = report.outcome("B04").result.evidence
    assert evidence["nop_mean_correction"] == 0.0 and evidence["nop_mean_control"] == 1.0
    assert report.status_of("B05a") is Status.PASS


@pytest.mark.parametrize(
    ("correction_nop", "control_nop", "oracle"),
    [
        ((1.0,), (1.0,), (1.0,)),  # a do-nothing agent solves a correction task
        ((0.0,), (0.0,), (1.0,)),  # a do-nothing agent breaks a control
        ((0.0,), (0.5,), (1.0,)),  # a control that is only partly kept
        ((0.0,), (1.0,), (0.0,)),  # the oracle does not solve
    ],
)
def test_the_floor_and_ceiling_fail_for_each_wrong_baseline(
    correction_nop, control_nop, oracle, make_task, make_validator
) -> None:
    correction, control = _pair(make_task)
    reports = [
        _report(correction, GOOD, oracle=oracle, nop=correction_nop),
        _report(control, CONTROL_GOOD, oracle=oracle, nop=control_nop),
    ]
    report = _set(make_validator, [correction, control], reports, ["B04"])
    assert report.status_of("B04") is Status.FAIL
    assert report.outcome("B04").result.evidence["unexpected_rewards"]


@pytest.mark.parametrize("bad", [None, float("nan"), True])
def test_an_invalid_reward_is_missing_evidence_not_a_zero(bad, make_task, make_validator) -> None:
    correction, control = _pair(make_task)
    reports = [
        _report(correction, GOOD, nop=(0.0, bad)),
        _report(control, CONTROL_GOOD, nop=(1.0,)),
    ]
    report = _set(make_validator, [correction, control], reports, ["B04"])
    result = report.outcome("B04").result
    assert result.status is Status.NOT_RUN and not result.deferred
    assert result.evidence["missing_rewards"] == [f"{correction.name}/T03a"]


def test_a_task_report_without_rewards_leaves_the_floor_unproven(make_task, make_validator) -> None:
    correction, control = _pair(make_task)
    empty = _report(correction, {"T02a": "not_run", "T03a": "not_run", "T06a": "pass"})
    for row in empty["gates"]:
        row["evidence"] = {}  # the Docker gates did not run: no rewards were recorded
    reports = [empty, _report(control, CONTROL_GOOD, nop=(1.0,))]
    report = _set(make_validator, [correction, control], reports, ["B04"])
    assert report.status_of("B04") is Status.NOT_RUN


def test_isolation_accepts_not_applicable_tamper_checks_only_for_controls(
    make_task, make_validator
) -> None:
    correction, control = _pair(make_task)
    reports = [_report(correction, GOOD), _report(control, CONTROL_GOOD)]
    assert (
        _set(make_validator, [correction, control], reports, ["B05a"]).status_of("B05a")
        is Status.PASS
    )
    # A correction task whose tamper checks did not apply cannot be called isolated.
    reports = [_report(correction, CONTROL_GOOD), _report(control, CONTROL_GOOD)]
    assert (
        _set(make_validator, [correction, control], reports, ["B05a"]).status_of("B05a")
        is Status.NOT_RUN
    )
    # A control whose tamper checks failed is still a failure.
    reports = [_report(correction, GOOD), _report(control, {**GOOD, "T06b": "fail"})]
    assert (
        _set(make_validator, [correction, control], reports, ["B05a"]).status_of("B05a")
        is Status.FAIL
    )
    # A set of controls alone says nothing about tamper resistance.
    reports = [_report(control, CONTROL_GOOD)]
    result = _set(make_validator, [control], reports, ["B05a"]).outcome("B05a").result
    assert result.status is Status.NOT_RUN and "no correction tasks" in result.message
