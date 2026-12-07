"""The runner: caching, skipping, blocking, failing closed, and the reports."""

from __future__ import annotations

import json

from cascadebench.validation import Status, _harbor
from cascadebench.validation import runner as runner_module

STATIC = ["T01a", "T01b", "T09a", "T15a"]


def test_cache_serves_unchanged_tasks(make_task, make_validator) -> None:
    task = make_task(None)
    validator = make_validator(task, cache=True)
    first = validator.validate_task(task, STATIC)
    assert not any(o.cached for o in first.outcomes)
    second = validator.validate_task(task, STATIC)
    assert all(o.cached for o in second.outcomes)
    assert [o.result for o in first.outcomes] == [o.result for o in second.outcomes]


def test_cache_misses_when_the_task_changes(make_task, make_validator) -> None:
    task = make_task(None)
    validator = make_validator(task, cache=True)
    validator.validate_task(task, STATIC)
    (task / "README.md").write_text((task / "README.md").read_text() + "\nedited\n")
    again = validator.validate_task(task, STATIC)
    assert not any(o.cached for o in again.outcomes)


def test_cache_misses_only_for_gates_whose_settings_change(
    make_task, make_validator, workspace
) -> None:
    task = make_task(None)
    make_validator(task, cache=True).validate_task(task, STATIC)
    changed = make_validator(task, cache=True, lint_ignore=("root-agent",))
    report = changed.validate_task(task, STATIC)
    cached = {o.gate.id: o.cached for o in report.outcomes}
    assert cached == {"T01a": False, "T01b": True, "T09a": True, "T15a": True}


def test_docker_gates_not_requested_are_skipped_not_outstanding(make_task, make_validator) -> None:
    task = make_task(None)
    report = make_validator(task).validate_task(task, ["T02a", "T04a"])
    for gate_id in ("T02a", "T04a"):
        outcome = report.outcome(gate_id)
        assert outcome.result.status is Status.NOT_RUN and not outcome.result.deferred
    assert report.verdict()["verdict"] == "incomplete"


def test_failed_prerequisite_blocks_docker_gates_without_running_harbor(
    make_task, make_validator, monkeypatch
) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Harbor must not run for a blocked task")

    monkeypatch.setattr(_harbor, "run_job", forbidden)
    task = make_task("no-network-policy")
    report = make_validator(task, docker=True).validate_task(task, ["T02a"])
    assert report.status_of("T08a") is Status.FAIL
    assert report.status_of("T02a") is Status.NOT_RUN
    assert "T08a" in report.outcome("T02a").result.message


def test_task_harbor_would_not_run_is_skipped(make_task, make_validator, monkeypatch) -> None:
    monkeypatch.setattr(_harbor, "run_job", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    task = make_task(None)
    (task / "tests/test.sh").unlink()
    report = make_validator(task, docker=True).validate_task(task, ["T03a"])
    assert report.status_of("T03a") is Status.NOT_RUN
    assert "runnable" in report.outcome("T03a").result.message


def test_a_gate_that_raises_fails_closed_and_is_not_cached(
    make_task, make_validator, monkeypatch
) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("lint exploded")

    monkeypatch.setattr(_harbor, "lint", broken)
    task = make_task(None)
    validator = make_validator(task, cache=True)
    report = validator.validate_task(task, ["T01a"])
    assert report.status_of("T01a") is Status.FAIL
    assert "RuntimeError" in report.outcome("T01a").result.message
    assert not validator.validate_task(task, ["T01a"]).outcome("T01a").cached


def test_reports_are_written_as_json_and_markdown(make_task, make_validator, workspace) -> None:
    task = make_task("root-agent")
    report = make_validator(task).validate_task(task)
    json_path, md_path = report.write(workspace / "reports", "root-agent")
    data = json.loads(json_path.read_text())
    assert data["schema"] == "cascadebench.validation.report/1"
    assert data["subject"]["tree_digest"] and data["subject"]["harbor_digest"].startswith("sha256:")
    assert data["settings"]["validation_fingerprint"]
    assert data["verdict"]["verdict"] == "fail" and data["verdict"]["failed"] == ["T01a"]
    assert {g["id"] for g in data["gates"]} >= {"T01a", "T12", "T14", "T17"}
    markdown = md_path.read_text()
    for gate in data["gates"]:
        assert f"| {gate['id']} |" in markdown
    assert "**fail**" in markdown


def test_project_settings_fingerprint_is_recorded(make_task, make_validator, repo_root) -> None:
    task = make_task(None)
    report = make_validator(task).validate_task(task, ["T01b"])
    recorded = report.meta["project_settings_fingerprint"]
    assert recorded == runner_module.project_fingerprint(repo_root)
    assert recorded is not None and len(recorded) == 64
