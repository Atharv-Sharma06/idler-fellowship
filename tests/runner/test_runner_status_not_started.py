"""``cb status`` and the end-of-run report count the units a run never started as *not started*.

A run stopped right after the launch leaves the units of its first batch without any trial.  The
journal records them as ``failed`` (retryable, error ``NOT_STARTED:``) so that ``resume`` runs them
again without counting anything against them; a status report that called them ``failed`` made a
clean stop look like six failures ("failed 6, pending 6").  They are now counted apart, and
``failed`` holds only units that really failed.  Launchers are fakes; nothing is paid, no Docker.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from runner_fakes import FakeHarbor, free_spec, no_sweep

from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.cli.runs import RunnerProcess, format_status
from cascadebench.config import Settings
from cascadebench.runner import resume, run, status


def _stopped_run(
    tmp_path: Path, tasks: list[Path], settings: Settings, decide: Any
) -> tuple[Path, Any]:
    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(decide, stop_after=1),
        sweeper=no_sweep,
        stop_event=threading.Event(),
    )
    assert report.stopped and not report.complete
    return run_dir, report


def test_units_a_stopped_run_never_started_are_not_counted_as_failed(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir, report = _stopped_run(tmp_path, tasks, settings, lambda *a: "SKIP")
    state = replay_journal(run_dir / "journal.jsonl")
    # what the journal holds: four units "failed" (retryable, NOT_STARTED), four pending
    assert Counter(r.state for r in state.units.values()) == {
        UnitState.FAILED: 4,
        UnitState.PENDING: 4,
    }
    assert {r.error.split(":")[0] for r in state.units.values() if r.error} == {"NOT_STARTED"}
    current = status(run_dir)
    assert current.states == {"pending": 4, "running": 0, "done": 0, "failed": 0, "not_started": 4}
    assert sum(current.states.values()) == current.n_units == 8
    assert report.states == current.states  # the report of the run itself says the same
    text = format_status(current, RunnerProcess(False, None, "test"))
    assert "journal states: done 0, failed 0, not_started 4, pending 4, running 0" in text
    # the JSON that `cb status --json` prints
    assert json.loads(json.dumps(dict(current.states)))["failed"] == 0


def test_a_unit_that_really_failed_is_still_counted_as_failed(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir, _ = _stopped_run(tmp_path, tasks, settings, lambda *a: "INFRA_ERROR")
    current = status(run_dir)
    assert current.states == {"pending": 4, "running": 0, "done": 0, "failed": 4, "not_started": 0}


def test_both_kinds_in_one_run_are_told_apart(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: Any, task: Path, agent: Any) -> str:
        return "SKIP" if task.name == "alpha" else "INFRA_ERROR"

    run_dir, _ = _stopped_run(tmp_path, tasks, settings, decide)
    current = status(run_dir)
    assert current.states == {"pending": 4, "running": 0, "done": 0, "failed": 2, "not_started": 2}


def test_the_unbalanced_block_note_does_not_call_a_never_started_unit_failed(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: Any, task: Path, agent: Any) -> str:
        return "SKIP" if agent.name == "nop" else "VALID"

    run_dir, _ = _stopped_run(tmp_path, tasks, settings, decide)
    current = status(run_dir)
    assert current.states["not_started"] == 2 and current.states["failed"] == 0
    assert current.unbalanced_blocks, "oracle has results, nop none: the blocks are unbalanced"
    assert {b["missing"]["nop"] for b in current.unbalanced_blocks} == {"not_started"}
    assert any("nop (not_started)" in note for note in current.notes)
    assert not any("(failed)" in note for note in current.notes)


def test_resume_runs_the_never_started_units_and_nothing_is_left_over(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir, _ = _stopped_run(tmp_path, tasks, settings, lambda *a: "SKIP")
    finished = resume(run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert finished.complete
    assert finished.states == {"pending": 0, "running": 0, "done": 8, "failed": 0, "not_started": 0}
    assert status(run_dir).states == finished.states
