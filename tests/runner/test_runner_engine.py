"""The runner's control loop with a fake Harbor: journal reconciliation, retries, stop, resume."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, free_spec, no_sweep, outcome_for, write_trial

from cascadebench.checkpoint import UnitState, read_journal, replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.harbor import JobSpec
from cascadebench.runner import (
    HarborJobAbortedError,
    RetryPolicy,
    RunLockedError,
    RunnerError,
    SpecMismatchError,
    resume,
    run,
    status,
)
from cascadebench.runner.layout import run_lock

HERE = Path(__file__).resolve().parent


def _run(spec: Any, run_dir: Path, settings: Settings, launcher: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
    return run(
        spec, run_dir=run_dir, settings=settings, launcher=launcher, sweeper=no_sweep, **kwargs
    )


def _results(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]


def _journal_records(run_dir: Path) -> list[dict[str, Any]]:
    return list(read_journal(run_dir / "journal.jsonl"))


def _assert_one_accepted_result_per_unit(run_dir: Path, n_units: int) -> None:
    results = _results(run_dir)
    assert len(results) == n_units
    assert len({r["unit_id"] for r in results}) == n_units
    done = Counter(r["unit_id"] for r in _journal_records(run_dir) if r["type"] == "done")
    assert len(done) == n_units and set(done.values()) == {1}
    state = replay_journal(run_dir / "journal.jsonl")
    assert state.all_done and len(state.units) == n_units


def test_full_run(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    run_dir = tmp_path / "run"
    fake = FakeHarbor()
    report = _run(free_spec(tasks), run_dir, settings, fake)
    assert report.complete and not report.stopped
    # 2 tasks x 2 conditions x 2 attempts; a batch never repeats a task, so 2 batches.
    assert len(fake.calls) == 2
    first = fake.calls[0]
    assert [agent.name for agent in first.agents] == ["oracle", "nop"]
    assert first.n_concurrent == settings.concurrency.trials  # not hardcoded
    assert first.n_samples == 1
    assert first.job_name == "rt-unit-b0001" and fake.calls[1].job_name == "rt-unit-b0002"
    assert all(path.is_relative_to(run_dir / "tasks") for path in first.task_paths)  # snapshots
    assert fake.kwargs[0]["tmp_dir"] == run_dir / "tmp" / "rt-unit-b0001"
    assert fake.kwargs[0]["allow_paid"] is False
    _assert_one_accepted_result_per_unit(run_dir, 8)
    results = _results(run_dir)
    for row in results:
        assert row["status"] == "VALID" and row["valid"] is True
        assert row["reward"] == (1.0 if row["condition"] == "oracle" else 0.0)
        assert row["task_id"] in ("alpha", "beta")
        assert len(row["task_digest"]) == 64
        assert row["cost_usd"] is None and not row["final_failure"]
    assert sorted((r["task_id"], r["condition"], r["attempt"]) for r in results) == sorted(
        (t, c, a) for t in ("alpha", "beta") for c in ("oracle", "nop") for a in (0, 1)
    )
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["harbor_version"] == "0.28.0"
    assert manifest["settings_fingerprint"] and manifest["spec_hash"]
    assert {t["dir_name"] for t in manifest["tasks"]} == {"alpha", "beta"}
    assert "git" in manifest and "hardware" in manifest
    for batch in (run_dir / "batches").glob("*.json"):
        assert json.loads(batch.read_text())["state"] == "closed"
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert events[0] == "run.start" and events[-1] == "run.end"
    assert events.count("batch.launch") == 2 and events.count("unit.done") == 8
    assert not (run_dir / "tmp" / "rt-unit-b0001").exists()


def test_infra_error_is_retried_then_accepted(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> str:
        return (
            "INFRA_ERROR"
            if call == 0 and task.name == "alpha" and agent.name == "oracle"
            else "VALID"
        )

    run_dir = tmp_path / "run"
    report = _run(free_spec(tasks, attempts=1), run_dir, settings, FakeHarbor(decide))
    assert report.complete
    _assert_one_accepted_result_per_unit(run_dir, 4)
    fails = [r for r in _journal_records(run_dir) if r["type"] == "fail"]
    assert len(fails) == 1 and fails[0]["error"].startswith("RETRY: INFRA_ERROR RuntimeError")
    row = next(
        r for r in _results(run_dir) if r["task_id"] == "alpha" and r["condition"] == "oracle"
    )
    assert row["status"] == "VALID" and row["job"] == "rt-unit-b0002"
    # The retry batch holds only the unit that needed it (a partial block is its own rectangle).
    assert json.loads((run_dir / "batches" / "rt-unit-b0002.json").read_text())["conditions"] == [
        "oracle"
    ]


def test_infra_error_becomes_final_after_max_attempts(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> str:
        return "INFRA_ERROR" if task.name == "alpha" and agent.name == "oracle" else "VALID"

    run_dir = tmp_path / "run"
    fake = FakeHarbor(decide)
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=3))
    report = _run(spec, run_dir, settings, fake)
    assert report.complete
    _assert_one_accepted_result_per_unit(run_dir, 4)
    row = next(
        r for r in _results(run_dir) if r["task_id"] == "alpha" and r["condition"] == "oracle"
    )
    assert row["status"] == "unresolved-infra" and row["trial_status"] == "INFRA_ERROR"
    assert row["final_failure"] is True and row["valid"] is False
    assert row["outcome_class"] == "infra" and row["infra_failures"] == 3
    assert len(fake.calls) == 3  # three attempts, no fourth
    assert status(run_dir).by_condition["oracle"]["final_failures"] == 1


def test_exception_type_filter_limits_retries(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> str:
        return "INFRA_ERROR" if task.name == "alpha" and agent.name == "oracle" else "VALID"

    spec = free_spec(
        tasks, attempts=1, retry=RetryPolicy(exception_types=("EnvironmentStartTimeoutError",))
    )
    fake = FakeHarbor(decide)
    _run(spec, tmp_path / "run", settings, fake)
    assert len(fake.calls) == 1  # RuntimeError is not in the list: final at once


def test_graded_errors_are_final(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    fake = FakeHarbor(lambda *_: "GRADED_ERROR")
    run_dir = tmp_path / "run"
    _run(free_spec(tasks, attempts=1), run_dir, settings, fake)
    assert len(fake.calls) == 1
    assert {r["status"] for r in _results(run_dir)} == {"GRADED_ERROR"}
    assert all(r["valid"] and not r["final_failure"] for r in _results(run_dir))


def test_interruptions_are_rerun_and_not_counted(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    sequence = {0: "KILLED", 1: "CANCELLED", 2: "DAMAGED"}

    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> str:
        if task.name == "alpha" and agent.name == "nop":
            return sequence.get(call, "VALID")
        return "VALID"

    run_dir = tmp_path / "run"
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=2))
    report = _run(spec, run_dir, settings, FakeHarbor(decide))
    assert report.complete
    _assert_one_accepted_result_per_unit(run_dir, 4)
    errors = [r["error"].split(":")[0] for r in _journal_records(run_dir) if r["type"] == "fail"]
    assert errors == ["INTERRUPTED", "INTERRUPTED", "RETRY"]
    summary = status(run_dir)
    assert len(summary.damaged_trials) == 1  # reported, not crashed on
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert "reconcile.damaged" in events


def test_stop_event_then_resume(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> str:
        return "CANCELLED" if call == 0 and task.name == "beta" else "VALID"

    run_dir = tmp_path / "run"
    stop = threading.Event()
    first = _run(
        free_spec(tasks), run_dir, settings, FakeHarbor(decide, stop_after=1), stop_event=stop
    )
    assert first.stopped and first.stop_reason == "stop requested" and not first.complete
    state = replay_journal(run_dir / "journal.jsonl")
    assert Counter(r.state for r in state.units.values()) == {
        UnitState.DONE: 2,
        UnitState.FAILED: 2,
        UnitState.PENDING: 4,
    }
    second = resume(run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert second.complete
    _assert_one_accepted_result_per_unit(run_dir, 8)


DRIVER = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    sys.path.insert(0, {here!r})
    from runner_fakes import FakeHarbor, no_sweep
    from cascadebench.runner import DiskSpace, resume

    class CrashingHarbor(FakeHarbor):
        def __call__(self, spec, **kwargs):
            super().__call__(spec, **kwargs)
            os._exit(9)  # the runner dies after Harbor wrote its trials, before reconciling

    def decide(call, spec, task, agent):
        return "KILLED" if agent.name == "nop" else "VALID"

    # a subprocess does not get the suite's fake free space (tests/conftest.py)
    ample = DiskSpace(free_bytes=lambda _path: 1024**5, windows_mount=None)
    resume(
        Path(sys.argv[1]), launcher=CrashingHarbor(decide), sweeper=no_sweep, disk_space=ample
    )
    """
)


def test_crash_recovery_reconciles_the_open_batch(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    _run(
        free_spec(tasks), run_dir, settings, FakeHarbor(), max_batches=0
    )  # creates the run directory
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER.format(here=str(HERE)))
    done = subprocess.run(
        [sys.executable, str(driver), str(run_dir)], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 9, done.stderr
    manifest = json.loads((run_dir / "batches" / "rt-unit-b0001.json").read_text())
    assert manifest["state"] == "launched"  # left open by the crash
    running = replay_journal(run_dir / "journal.jsonl")
    assert sum(r.state is UnitState.RUNNING for r in running.units.values()) == 4

    fake = FakeHarbor()
    report = resume(run_dir, settings=settings, launcher=fake, sweeper=no_sweep)
    assert report.complete
    assert report.batches[0].recovered and report.batches[0].completed == 2
    _assert_one_accepted_result_per_unit(run_dir, 8)
    assert json.loads((run_dir / "batches" / "rt-unit-b0001.json").read_text())["state"] == "closed"
    rows = {(r["task_id"], r["condition"], r["attempt"]): r for r in _results(run_dir)}
    # The oracle results written before the crash were accepted from disk, not re-run.
    assert rows[("alpha", "oracle", 0)]["job"] == "rt-unit-b0001"
    assert rows[("alpha", "nop", 0)]["job"] != "rt-unit-b0001"
    kinds = [r["error"].split(":")[0] for r in _journal_records(run_dir) if r["type"] == "fail"]
    assert kinds == ["INTERRUPTED", "INTERRUPTED"]


def test_spec_mismatch_is_refused(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    run_dir = tmp_path / "run"
    _run(free_spec(tasks), run_dir, settings, FakeHarbor(), max_batches=0)
    with pytest.raises(SpecMismatchError):
        _run(free_spec(tasks, attempts=3), run_dir, settings, FakeHarbor())


def test_one_runner_per_run_directory(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with run_lock(run_dir / "runner.lock"), pytest.raises(RunLockedError):
        _run(free_spec(tasks), run_dir, settings, FakeHarbor())


def test_unattributable_trials_stop_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    class Stranger(FakeHarbor):
        def __call__(self, spec: JobSpec, **kwargs: Any):  # type: ignore[no-untyped-def]
            outcome = super().__call__(spec, **kwargs)
            write_trial(
                spec.job_dir,
                task_path=spec.task_paths[0],
                agent="mystery",
                model=None,
                kwargs={},
                status="VALID",
            )
            return outcome

    with pytest.raises(RunnerError, match="attributed"):
        _run(free_spec(tasks), tmp_path / "run", settings, Stranger())


def test_harbor_that_runs_nothing_does_not_loop(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    fake = FakeHarbor(lambda *_: "SKIP")
    with pytest.raises(HarborJobAbortedError, match="no trial"):
        _run(free_spec(tasks), run_dir, settings, fake)
    assert len(fake.calls) == 1
    state = replay_journal(run_dir / "journal.jsonl")
    assert all(r.state in (UnitState.PENDING, UnitState.FAILED) for r in state.units.values())


def test_harbor_abort_exit_code(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    def aborting(spec: JobSpec, **kwargs: Any):  # type: ignore[no-untyped-def]
        spec.job_dir.mkdir(parents=True)
        return outcome_for(spec, exit_code=1)

    with pytest.raises(HarborJobAbortedError, match="exited with 1"):
        _run(free_spec(tasks), tmp_path / "run", settings, aborting)


def test_launcher_exception_leaves_a_consistent_journal(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def broken(spec: JobSpec, **kwargs: Any):  # type: ignore[no-untyped-def]
        raise FileNotFoundError("no harbor")

    run_dir = tmp_path / "run"
    with pytest.raises(FileNotFoundError):
        _run(free_spec(tasks), run_dir, settings, broken)
    manifest = json.loads((run_dir / "batches" / "rt-unit-b0001.json").read_text())
    assert manifest["state"] == "closed" and "no harbor" in manifest["outcome"]["error"]
    report = resume(run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert report.complete
    _assert_one_accepted_result_per_unit(run_dir, 8)


def test_dry_run_writes_nothing(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    lines: list[str] = []
    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks),
        run_dir=run_dir,
        settings=settings,
        dry_run=True,
        echo=lines.append,
        launcher=FakeHarbor(),
    )
    assert report.dry_run and report.plan is not None
    assert not run_dir.exists()
    text = "\n".join(lines)
    assert "rt-unit-b0001" in text and "rt-unit-b0002" in text
    assert " run -c " in text and "--job-name" in text and "-y --quiet" in text
    assert "units: 8 total, 0 done, 8 runnable" in text


def test_concurrency_changes_between_invocations_only(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    first = FakeHarbor()
    _run(free_spec(tasks), run_dir, settings, first, concurrency=1, max_batches=1)
    second = FakeHarbor()
    resume(run_dir, settings=settings, launcher=second, sweeper=no_sweep, concurrency=3)
    assert [c.n_concurrent for c in first.calls] == [1]
    assert [c.n_concurrent for c in second.calls] == [3]
    _assert_one_accepted_result_per_unit(run_dir, 8)


def test_runs_on_its_snapshots_even_if_sources_change(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    _run(free_spec(tasks), run_dir, settings, FakeHarbor(), max_batches=1)
    (tasks[0] / "instruction.md").write_text("edited after the run started\n")
    fake = FakeHarbor()
    report = resume(run_dir, settings=settings, launcher=fake, sweeper=no_sweep)
    assert report.complete
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert "snapshot.source_changed" in events
    snapshot = fake.calls[0].task_paths[0]
    assert (snapshot / "instruction.md").read_text() == "Do x.\n"


def test_status_is_read_only_and_summarises(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    _run(free_spec(tasks), run_dir, settings, FakeHarbor())
    before = {p: p.stat().st_mtime_ns for p in run_dir.rglob("*") if p.is_file()}
    summary = status(run_dir)
    after = {p: p.stat().st_mtime_ns for p in run_dir.rglob("*") if p.is_file()}
    assert before == after
    assert summary.complete and summary.n_units == 8
    assert summary.statuses == {"VALID": 8}
    assert summary.by_condition["oracle"]["mean_reward_over_valid"] == 1.0
    assert summary.by_condition["nop"]["n_valid_rewards"] == 4
    assert summary.closed_batches == ("rt-unit-b0001", "rt-unit-b0002") and not summary.open_batches
