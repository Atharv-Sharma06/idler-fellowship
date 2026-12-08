"""Free disk space: the check before every batch and the watch during one (docs/DECISIONS.md R-1).

Every reading here is a fake (:class:`cascadebench.runner.DiskSpace` with a reader that returns
what the test says); no test writes more than a few kilobytes.  The Windows drive is a directory
under ``tmp_path`` standing in for ``/mnt/c``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, free_spec, no_sweep, outcome_for, write_trial

from cascadebench.checkpoint import replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.harbor import JobSpec
from cascadebench.runner import (
    DISK_STOP_PREFIX,
    DiskSpace,
    RunLimits,
    load_spec,
    resume,
    run,
    spec_hash,
)
from cascadebench.runner.diskwatch import GIB, find_shortages
from cascadebench.runner.spec import DEFAULT_MIN_FREE_DISK_GIB


class FreeSpace:
    """A fake reader: ``free[path]`` GiB for a path below a key, ``default`` GiB otherwise."""

    def __init__(self, default: float = 500.0) -> None:
        self.default = default
        self.free: dict[Path, float] = {}
        self.fail: set[Path] = set()
        self.reads: list[Path] = []
        self.lock = threading.Lock()

    def __call__(self, path: Path) -> int:
        with self.lock:
            self.reads.append(path)
            for root in self.fail:
                if path == root or root in path.parents:
                    raise PermissionError(f"cannot stat {path}")
            for root, gib in self.free.items():
                if path == root or root in path.parents:
                    return int(gib * GIB)
            return int(self.default * GIB)


@pytest.fixture
def cli_runner() -> Callable[..., Any]:
    """Invoke ``cb`` in-process (as the CLI tests do)."""
    from typer.testing import CliRunner

    from cascadebench.cli import app

    runner = CliRunner()

    def invoke(*args: str) -> Any:
        return runner.invoke(app, list(args), catch_exceptions=False)

    return invoke


@pytest.fixture
def windows(tmp_path: Path) -> Path:
    drive = tmp_path / "mnt-c"
    drive.mkdir()
    return drive


def space(reader: FreeSpace, windows: Path | None, poll_s: float = 0.02) -> DiskSpace:
    return DiskSpace(free_bytes=reader, windows_mount=windows, poll_s=poll_s)


def _events(run_dir: Path, kind: str) -> list[dict[str, Any]]:
    return [e["fields"] for e in read_events(run_dir / "events.jsonl") if e["event"] == kind]


def _results(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "results.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _refused_launch(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("nothing may be launched below the free-space floor")


# --------------------------------------------------------------------------- the spec field


def test_the_floor_is_a_limit_with_a_conservative_default(tmp_path: Path, tasks) -> None:
    spec = free_spec(tasks)
    assert spec.limits.min_free_disk_gib == DEFAULT_MIN_FREE_DISK_GIB == 20.0
    raised = free_spec(tasks, limits=RunLimits(min_free_disk_gib=80))
    assert spec_hash(raised) == spec_hash(spec)  # operational, not the experiment's identity
    for bad in (0, 0.5, -3, float("inf")):
        with pytest.raises(ValueError):
            RunLimits(min_free_disk_gib=bad)
    toml = tmp_path / "exp.toml"
    toml.write_text(
        'name = "disk"\ntasks = ["src-tasks/alpha"]\n[limits]\nmin_free_disk_gib = 35.5\n'
        '[[conditions]]\nid = "oracle"\nagent = "oracle"\n'
    )
    assert load_spec(toml).limits.min_free_disk_gib == 35.5


def test_both_file_systems_are_read_and_an_unreadable_one_is_a_shortage(
    tmp_path: Path, windows: Path
) -> None:
    reader = FreeSpace()
    disk = space(reader, windows)
    run_dir = tmp_path / "not-yet" / "run"
    targets = disk.targets(run_dir)
    assert targets == [tmp_path, windows]  # the nearest existing parent, and the Windows drive
    assert find_shortages(targets, 20, disk) == []
    reader.free[windows] = 19.9
    (short,) = find_shortages(targets, 20, disk)
    assert short.path == str(windows) and "19.9 GiB free" in short.describe()
    reader.fail.add(windows)
    (short,) = find_shortages(targets, 20, disk)
    assert short.free_bytes is None and "unreadable" in short.describe()
    assert DiskSpace(windows_mount=tmp_path / "no-such-drive").targets(tmp_path) == [tmp_path]


# --------------------------------------------------------------------------- before a batch


@pytest.mark.parametrize("where", ["run-dir", "windows"])
def test_no_batch_starts_below_the_floor(
    tmp_path: Path, tasks, settings: Settings, windows: Path, where: str
) -> None:
    reader = FreeSpace()
    reader.free[windows if where == "windows" else tmp_path] = 12.0
    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks),
        run_dir=run_dir,
        settings=settings,
        launcher=_refused_launch,
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert report.stopped and not report.complete
    assert report.stop_reason is not None and report.stop_reason.startswith(DISK_STOP_PREFIX)
    assert "before the next batch" in report.stop_reason and "cb resume" in report.stop_reason
    assert report.disk_stop and report.disk_stop[0]["free_bytes"] == 12 * GIB
    assert not (run_dir / "batches").exists() or not list((run_dir / "batches").iterdir())
    (event,) = _events(run_dir, "run.disk_stop")
    assert event["during_batch"] is False and event["floor_gib"] == 20.0
    # once there is room again, resume runs everything
    reader.free.clear()
    again = resume(
        run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert again.complete and not again.disk_stop
    assert len(_results(run_dir)) == 8


def test_the_floor_comes_from_the_spec(
    tmp_path: Path, tasks, settings: Settings, windows: Path
) -> None:
    reader = FreeSpace(default=25.0)
    ok = run(
        free_spec(tasks),
        run_dir=tmp_path / "a",
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert ok.complete
    strict = run(
        free_spec(tasks, limits=RunLimits(min_free_disk_gib=30)),
        run_dir=tmp_path / "b",
        settings=settings,
        launcher=_refused_launch,
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert strict.disk_stop and "floor of 30 GiB" in str(strict.stop_reason)


def test_a_dry_run_reads_no_free_space(tmp_path: Path, tasks, settings: Settings) -> None:
    reader = FreeSpace(default=0.0)
    run(
        free_spec(tasks),
        run_dir=tmp_path / "run",
        settings=settings,
        dry_run=True,
        echo=lambda _line: None,
        disk_space=space(reader, None),
    )
    assert reader.reads == []


# --------------------------------------------------------------------------- during a batch


class FillingHarbor(FakeHarbor):
    """A batch during which the disk fills: the first task's trials finish, then free space falls
    and the launcher waits for the runner's stop (as Harbor would), then records the second
    task's trials as cancelled (what Harbor writes after one SIGINT)."""

    def __init__(self, fill: Callable[[], None]) -> None:
        super().__init__()
        self.fill = fill
        self.saw_stop = False

    def __call__(self, spec: JobSpec, **kwargs: Any) -> Any:
        self.calls.append(spec)
        self.kwargs.append(kwargs)
        spec.job_dir.mkdir(parents=True)
        (spec.job_dir / "config.json").write_text("{}")
        first, *rest = spec.task_paths
        for agent in spec.agents:
            write_trial(
                spec.job_dir,
                task_path=first,
                agent=agent.name,
                model=agent.model,
                kwargs=dict(agent.kwargs),
                status="VALID",
                reward=1.0 if agent.name == "oracle" else 0.0,
            )
        self.fill()
        self.saw_stop = kwargs["stop_event"].wait(10)
        for task_path in rest:
            for agent in spec.agents:
                write_trial(
                    spec.job_dir,
                    task_path=task_path,
                    agent=agent.name,
                    model=agent.model,
                    kwargs=dict(agent.kwargs),
                    status="CANCELLED",
                )
        return outcome_for(spec, exit_code=130, stopped=True)


def test_the_watch_stops_a_running_batch_and_nothing_is_lost(
    tmp_path: Path, tasks, settings: Settings, windows: Path
) -> None:
    reader = FreeSpace()

    def fill() -> None:
        with reader.lock:
            reader.free[windows] = 3.0  # Docker's virtual disk grew on the Windows drive

    harbor = FillingHarbor(fill)
    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks, attempts=1),
        run_dir=run_dir,
        settings=settings,
        launcher=harbor,
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert harbor.saw_stop  # the watch set the stop event while the batch was running
    assert report.stopped and str(report.stop_reason).startswith(DISK_STOP_PREFIX)
    assert "while a batch ran" in str(report.stop_reason)
    assert report.disk_stop[0]["path"] == str(windows)
    (event,) = _events(run_dir, "run.disk_stop")
    assert event["during_batch"] is True
    (manifest,) = [json.loads(p.read_text()) for p in (run_dir / "batches").iterdir()]
    assert manifest["state"] == "closed"  # reconciled, not left open
    done = {(r["task_id"], r["condition"]) for r in _results(run_dir)}
    assert done == {("alpha", "oracle"), ("alpha", "nop")}  # the finished trials were kept
    journal = replay_journal(run_dir / "journal.jsonl")
    assert sum(r.state.value == "done" for r in journal.units.values()) == 2
    # resumable: with room again the cancelled units run, every unit has one result
    reader.free.clear()
    again = resume(
        run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        disk_space=space(reader, windows),
    )
    assert again.complete
    rows = _results(run_dir)
    assert len(rows) == 4 and len({r["unit_id"] for r in rows}) == 4


def test_the_cli_has_its_own_exit_code_for_a_disk_stop(
    cli_runner, tmp_path: Path, tasks, monkeypatch: pytest.MonkeyPatch, windows: Path
) -> None:
    import cascadebench.cli.commands as commands
    import cascadebench.runner as runner_pkg

    reader = FreeSpace(default=2.0)
    real_run = runner_pkg.run

    def fake_run(spec: Any, **kwargs: Any) -> Any:
        kwargs.update(launcher=_refused_launch, sweeper=no_sweep, disk_space=space(reader, windows))
        return real_run(spec, **kwargs)

    monkeypatch.setattr(commands, "_docker_reachable", lambda: None)
    monkeypatch.setattr(runner_pkg, "run", fake_run)
    toml = tmp_path / "exp.toml"
    toml.write_text(
        f'name = "disk-cli"\ntasks = ["{tasks[0]}"]\n'
        '[[conditions]]\nid = "oracle"\nagent = "oracle"\n'
    )
    result = cli_runner("run", str(toml), "--run-dir", str(tmp_path / "run"))
    assert result.exit_code == 5, result.output
    assert "STOPPED, DISK SPACE LOW (disk space low:" in result.output
    assert "cb resume" in result.output


# --------------------------------------------------------------------------- review M4-08, M4-09


def test_a_trip_while_the_instances_are_marked_claims_and_launches_nothing(
    tmp_path: Path, tasks, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The watch trips after the gates, while the run marks its instances: no unit is claimed."""
    from cascadebench.runner import engine

    reader = FreeSpace()
    stop = threading.Event()
    real_mark = engine.mark_run_instances

    def mark_while_the_disk_fills(*args: Any, **kwargs: Any) -> Any:
        with reader.lock:
            reader.default = 1.0
        assert stop.wait(5), "the watch did not trip"
        return real_mark(*args, **kwargs)

    monkeypatch.setattr(engine, "mark_run_instances", mark_while_the_disk_fills)
    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks, preregistered=True),
        run_dir=run_dir,
        settings=settings,
        launcher=_refused_launch,
        sweeper=no_sweep,
        stop_event=stop,
        disk_space=space(reader, None, poll_s=0.01),
    )
    assert report.disk_stop and str(report.stop_reason).startswith(DISK_STOP_PREFIX)
    (manifest,) = [json.loads(p.read_text()) for p in (run_dir / "batches").iterdir()]
    assert manifest["state"] == "refused"
    journal = replay_journal(run_dir / "journal.jsonl")
    assert all(r.state.value == "pending" for r in journal.units.values())
    assert len(_events(run_dir, "run.disk_stop")) == 1


def test_an_absent_mount_is_left_out_and_a_denied_one_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    reader = FreeSpace()
    missing = tmp_path / "no-drive"
    assert space(reader, missing).targets(tmp_path) == [tmp_path]
    denied = tmp_path / "mnt-c"
    denied.mkdir()
    real_stat = Path.stat

    def stat(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == denied:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    disk = space(reader, denied)
    targets = disk.targets(tmp_path)
    assert targets == [tmp_path, denied]
    (short,) = find_shortages(targets, 20, disk)
    assert short.path == str(denied) and short.free_bytes is None
    assert "PermissionError" in short.describe()
