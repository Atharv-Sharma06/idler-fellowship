"""Benchmark gates on task sets, result gates on trial records, and trial loading."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cascadebench.hashing import hash_tree
from cascadebench.validation import Status, TrialRecord, _harbor, load_trials


def _rename(task: Path, name: str) -> None:
    text = (task / "task.toml").read_text()
    (task / "task.toml").write_text(text.replace('name = "cascadebench-fixtures/baseline"',
                                                 f'name = "cascadebench-fixtures/{name}"'))  # fmt: skip


def test_unique_names_and_digests(make_task, make_validator) -> None:
    first = make_task(None)
    second = first.parent / "second"
    shutil.copytree(first, second)
    validator = make_validator(first)
    report = validator.validate_benchmark([first, second], ["B02a"])
    assert report.status_of("B02a") is Status.FAIL  # same name and same digests
    _rename(second, "second")
    assert validator.validate_benchmark([first, second], ["B02a"]).status_of("B02a") is Status.PASS


def test_set_report_says_whether_docker_gates_were_requested(make_task, make_validator) -> None:
    """The set gates read task reports that hold Docker results; the header must not deny them."""
    task = make_task(None)
    with_docker = make_validator(task, docker=True).validate_benchmark([task], ["B02a"])
    without = make_validator(task, docker=False).validate_benchmark([task], ["B02a"])
    assert with_docker.meta["docker_gates"] == "requested"
    assert without.meta["docker_gates"] == "not requested"


@pytest.mark.slow
def test_dry_run_count_detects_a_silently_skipped_task(make_task, make_validator) -> None:
    good = make_task(None)
    broken = good.parent / "broken"
    shutil.copytree(good, broken)
    _rename(broken, "broken")
    validator = make_validator(good)
    assert validator.validate_benchmark([good, broken], ["B02b"]).status_of("B02b") is Status.PASS
    (broken / "tests/test.sh").unlink()
    report = validator.validate_benchmark([good, broken], ["B02b"])
    assert report.status_of("B02b") is Status.FAIL
    row = report.outcome("B02b").result.evidence["parents"][0]
    assert (
        row["subdirectories"] == 2 and row["planned_trials"] == 1 and row["invalid"] == ["broken"]
    )


def test_evidence_paths_are_relative_to_the_repository_when_they_lie_below_it(tmp_path) -> None:
    """A published report must not carry the path of the checkout it was made in."""
    from cascadebench.validation import ValidationSettings
    from cascadebench.validation.contexts import BenchmarkContext

    def context(root):
        return BenchmarkContext(
            tasks=[], settings=ValidationSettings(), work_dir=tmp_path, root=root
        )

    inside = tmp_path / "tasks" / "family"
    assert context(tmp_path).shown(inside) == "tasks/family"
    assert context(tmp_path).shown(tmp_path) == "."
    assert context(tmp_path / "elsewhere").shown(inside) == str(inside)  # not below the root
    assert context(None).shown(inside) == str(inside)  # no root known


@pytest.mark.slow
def test_dry_run_evidence_does_not_carry_the_checkout_path(
    make_task, workspace, operational
) -> None:
    from cascadebench.validation import ValidationSettings, Validator

    task = make_task(None)
    validator = Validator(
        ValidationSettings(**operational),
        root=task.parent.parent,
        work_dir=workspace / "work",
    )
    outcome = validator.validate_benchmark([task], ["B02b"]).outcome("B02b")
    assert outcome.result.status is Status.PASS, outcome.result
    assert [row["dir"] for row in outcome.result.evidence["parents"]] == ["tasks"]
    assert str(task.parent.parent) not in json.dumps(outcome.result.to_dict())


def _task_report(task: Path, statuses: dict[str, str], oracle=(1.0,), nop=(0.0,),
                 selection: str = "all") -> dict:  # fmt: skip
    """A report of every task gate of ``task`` as it is now (V9 matches reports by digest)."""
    gates = [{"id": k, "status": v, "deferred": False, "evidence": {}} for k, v in statuses.items()]
    for gate in gates:
        if gate["id"] == "T02a":
            gate["evidence"] = {"rewards": list(oracle)}
        if gate["id"] == "T03a":
            gate["evidence"] = {"rewards": list(nop)}
    subject = {"dir_name": task.name, "tree_digest": hash_tree(task).digest,
               "harbor_digest": _harbor.harbor_digest(task), "gate_selection": selection}  # fmt: skip
    return {"subject": subject, "gates": gates}


GOOD = {"T01a": "pass", "T02a": "pass", "T03a": "pass", "T06a": "pass", "T06b": "pass"}
BAD = {"T01a": "fail", "T02a": "pass", "T03a": "pass", "T06a": "fail", "T06b": "pass"}


def test_aggregating_benchmark_gates(make_task, make_validator) -> None:
    task = make_task(None)
    other = task.parent / "other"
    shutil.copytree(task, other)
    _rename(other, "other")
    validator = make_validator(task)
    good = _task_report(task, GOOD)
    ids = ["B02c", "B04", "B05a", "B10"]
    report = validator.validate_benchmark([task], ids, task_reports=[good])
    assert [report.status_of(i) for i in ids] == [
        Status.PASS,
        Status.PASS,
        Status.PASS,
        Status.NOT_RUN,
    ]
    assert report.outcome("B10").result.deferred
    # Before V9 this used one task and a report of another directory ("b"), which was aggregated
    # anyway; reports are now matched to the tasks of the set, so the failing report is
    # the second task's own.
    bad = _task_report(other, BAD, nop=(1.0,))
    report = validator.validate_benchmark([task, other], ids, task_reports=[good, bad])
    assert [report.status_of(i) for i in ids[:3]] == [Status.FAIL, Status.FAIL, Status.FAIL]
    report = validator.validate_benchmark([task], ids)
    assert all(report.status_of(i) is Status.NOT_RUN for i in ids)


@pytest.mark.parametrize("case", ["missing", "stale", "selection", "ambiguous", "foreign-only"])
def test_aggregating_gates_fail_without_a_current_complete_report(
    make_task, make_validator, case: str
) -> None:
    """V9: every task needs exactly one report that matches its current digest and covers
    every gate; otherwise B02c, B04 and B05a fail with a message naming the task."""
    task = make_task(None)
    other = task.parent / "other"
    shutil.copytree(task, other)
    _rename(other, "other")
    reports = [_task_report(task, GOOD)]
    if case == "missing":
        pass  # no report for "other"
    elif case == "stale":
        reports.append(_task_report(other, GOOD))
        (other / "README.md").write_text("changed after its report\n")
    elif case == "selection":
        reports.append(_task_report(other, GOOD, selection="T01a"))
    elif case == "ambiguous":
        reports += [_task_report(other, GOOD), _task_report(other, BAD)]
    else:
        reports = [_task_report(other, GOOD)]  # only the other task's report, for the first
        other = task
    tasks = [task] if case == "foreign-only" else [task, other]
    report = make_validator(task).validate_benchmark(tasks, ["B02c", "B04", "B05a"], reports)
    for gate_id in ("B02c", "B04", "B05a"):
        outcome = report.outcome(gate_id)
        assert outcome.result.status is Status.FAIL, (gate_id, outcome.result.message)
    message = report.outcome("B02c").result.message
    expected = {"missing": "no task report", "stale": "stale", "selection": "gate selection",
                "ambiguous": "different outcomes", "foreign-only": "no task report"}  # fmt: skip
    assert expected[case] in message, message


def _record(name: str, status: str, reward: float | None, *, task="t/a", agent="oracle",
            exception: str | None = None) -> TrialRecord:  # fmt: skip
    return TrialRecord(
        trial_name=name, trial_dir="", status=status, task_name=task, agent=agent,
        rewards=None if reward is None else {"reward": reward},
        reward_valid=reward is not None, exception_type=exception,
    )  # fmt: skip


def test_trial_accounting_reports_both_denominators(make_task, make_validator) -> None:
    validator = make_validator(make_task(None))
    trials = [
        _record("a", "ok", 1.0),
        _record("b", "ok", 0.0),
        _record("c", "invalid", None, exception="RewardFileNotFoundError"),
        _record("d", "graded_with_exception", 1.0, exception="AgentTimeoutError"),
    ]
    report = validator.validate_results(trials=trials, planned=4, gate_ids=["R04a", "R04b"])
    evidence = report.outcome("R04a").result.evidence
    assert report.status_of("R04a") is Status.PASS
    assert evidence["mean_invalid_excluded"] == pytest.approx(2 / 3)
    assert evidence["mean_invalid_as_zero"] == pytest.approx(2 / 4)
    assert evidence["invalid_by_type"] == {"RewardFileNotFoundError": 1}
    assert report.status_of("R04b") is Status.FAIL  # 25% invalid > 10% cap
    assert (
        validator.validate_results(trials=trials, planned=5, gate_ids=["R04a"]).status_of("R04a")
        is Status.FAIL
    )  # a planned trial is missing
    assert (
        validator.validate_results(trials=trials, gate_ids=["R04a"]).status_of("R04a")
        is Status.WARN
    )  # planned count unknown


def test_repeats_and_oracle_health(make_task, make_validator) -> None:
    validator = make_validator(make_task(None), min_repeats_per_task=2)
    trials = [
        _record("a", "ok", 1.0),
        _record("b", "ok", 1.0),
        _record("c", "ok", 0.0, agent="nop"),
    ]
    report = validator.validate_results(trials=trials, gate_ids=["R02a", "R06a"])
    assert report.status_of("R02a") is Status.FAIL  # nop has one trial
    assert report.status_of("R06a") is Status.PASS
    trials.append(_record("d", "ok", 0.0))
    assert (
        validator.validate_results(trials=trials, gate_ids=["R06a"]).status_of("R06a")
        is Status.FAIL
    )


def _write_trial(job: Path, name: str, result: dict | str | None) -> None:
    trial = job / name
    trial.mkdir(parents=True)
    (trial / "lock.json").write_text(json.dumps({"task": {"digest": "sha256:abc"}}))
    if isinstance(result, dict):
        # Real result.json files always carry the trial name; the launcher's loader requires it.
        (trial / "result.json").write_text(json.dumps({"trial_name": name, **result}))
    elif isinstance(result, str):
        (trial / "result.json").write_text(result)


@pytest.mark.parametrize("backend", ["cli", "module"])
def test_load_trials_classifies_every_case(workspace: Path, backend: str) -> None:
    job = workspace / "job"
    base = {"task_name": "t/a", "agent_info": {"name": "oracle"}, "task_id": {"path": "/x/a"},
            "agent_execution": {"started_at": "2026-12-05T10:00:00Z", "finished_at": "2026-12-05T10:00:02.5Z"}}  # fmt: skip
    _write_trial(
        job, "a__1", {**base, "verifier_result": {"rewards": {"reward": 1}}, "reward_valid": True}
    )
    _write_trial(job, "a__2", {**base, "verifier_result": None, "reward_valid": False,
                               "exception_info": {"exception_type": "RewardFileNotFoundError"}})  # fmt: skip
    _write_trial(job, "a__3", {**base, "verifier_result": {"rewards": {"reward": 0.0}}, "reward_valid": True,
                               "exception_info": {"exception_type": "AgentTimeoutError"}})  # fmt: skip
    _write_trial(job, "a__4", None)
    _write_trial(job, "a__5", "{truncated")
    (job / "not-a-trial").mkdir()
    records = {r.trial_name: r for r in load_trials(job, backend=backend)}
    assert {k: r.status for k, r in records.items()} == {
        "a__1": "ok",
        "a__2": "invalid",
        "a__3": "graded_with_exception",
        "a__4": "incomplete",
        "a__5": "unreadable",
    }
    assert records["a__1"].reward() == 1.0 and records["a__2"].reward() is None
    assert records["a__1"].durations["agent_execution"] == pytest.approx(2.5)
    assert records["a__1"].task_digest == "sha256:abc"
    assert TrialRecord.from_dict(records["a__3"].to_dict()) == records["a__3"]
