"""Deterministic runner probes for the M4 review. All launchers and disk readings are local fakes."""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from runner_fakes import FakeHarbor, free_spec, no_sweep
from test_review_engine_contract import InMemoryFixtureStore

import cascadebench.generate as gen
from cascadebench.cli import commands
from cascadebench.cli.failures import classify_failure
from cascadebench.eventlog import read_events
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.manifest import public_manifest
from cascadebench.runner import DiskSpace, InstanceMarkError, engine, resume, run
from cascadebench.runner.diskwatch import GIB
from cascadebench.runner.science import task_role
from cascadebench.runner.snapshot import snapshot_task

SEED = gen.MasterSeed("review-m4-runner", 129895, public=True)


@pytest.fixture
def generated_task(tmp_path):
    root = tmp_path / "pool"
    made = gen.generate(CascadeC1D1Family(), SEED, [0], root)
    return root, made.outcomes[0].task_dir


def events(directory, name):
    return [item for item in read_events(directory / "events.jsonl") if item["event"] == name]


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-06 original generated task is treated as handwritten if source metadata is removed after snapshot",
)
def test_preregistered_run_refuses_generated_source_with_removed_metadata(
    tmp_path,
    generated_task,
    monkeypatch,
    settings,
):
    root, task = generated_task
    launcher = FakeHarbor()
    original = engine._check_routes

    path = task / "task.toml"
    text = path.read_text()
    edited = re.sub(r"(?ms)^\[metadata\.generator\]\n.*?(?=^\[|\Z)", "", text)
    assert edited != text

    def swap_source(*args, **kwargs):
        path.write_text(edited)
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, "_check_routes", swap_source)
    stopped = False
    try:
        run(
            free_spec([task], preregistered=True),
            run_dir=tmp_path / "run",
            settings=settings,
            launcher=launcher,
            sweeper=no_sweep,
        )
    except InstanceMarkError:
        stopped = True
    assert stopped and not launcher.calls and not gen.is_used(root, task.name)


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-06 used-marker digest must be checked atomically against the snapshot digest",
)
def test_marking_and_snapshot_comparison_have_one_locked_digest(
    tmp_path,
    generated_task,
    monkeypatch,
):
    root, task = generated_task
    snap = snapshot_task(task, tmp_path / "snapshots")
    # An output root created by write_instance can lack a manifest; the writer accepts it.
    (root / "manifest.json").unlink()
    signer = gen.mark_used
    instruction = task / "instruction.md"

    def after_unlocked_comparison(*args, **kwargs):
        instruction.write_text(instruction.read_text() + "\nNew source bytes after snapshot.\n")
        return signer(*args, **kwargs)

    monkeypatch.setattr(gen, "mark_used", after_unlocked_comparison)
    refused = False
    try:
        engine.mark_run_instances(free_spec([task], preregistered=True), [snap])
    except InstanceMarkError:
        refused = True
    marker = root / "used" / f"{task.name}.json"
    recorded = json.loads(marker.read_text())["tree_digest"] if marker.is_file() else None
    assert (refused and recorded is None) or recorded == snap.digest


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-07 writer publishes a marker before rejecting a manifest mismatch",
)
def test_rejected_mark_does_not_pin_wrong_source_bytes(tmp_path, generated_task):
    root, task = generated_task
    instruction = task / "instruction.md"
    original = instruction.read_bytes()
    instruction.write_bytes(original + b"\nUnexpected source revision.\n")
    snap = snapshot_task(task, tmp_path / "snapshots")
    with pytest.raises(InstanceMarkError, match="differs from the manifest"):
        engine.mark_run_instances(free_spec([task], preregistered=True), [snap])
    instruction.write_bytes(original)
    assert not gen.is_used(root, task.name)
    assert gen.mark_used(root, task.name).is_file()


def disk_condition():
    shortage = threading.Event()

    def reader(_):
        return 19 * GIB if shortage.is_set() else 30 * GIB

    return shortage, DiskSpace(free_bytes=reader, windows_mount=None, poll_s=0.01)


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-08 watchdog can trip after the disk preflight but a new batch is still claimed and launched",
)
def test_disk_trip_during_prelaunch_checks_prevents_claim_and_launch(
    tmp_path,
    tasks,
    settings,
    monkeypatch,
):
    falling, space = disk_condition()
    stop = threading.Event()
    launcher = FakeHarbor()
    root = tmp_path / "run"

    def checks(*args, **kwargs):
        falling.set()
        if not stop.wait(5):
            raise RuntimeError("disk watch did not observe the shortage")
        return None, None

    monkeypatch.setattr(engine, "_check_routes", checks)
    report = run(
        free_spec(tasks),
        run_dir=root,
        settings=settings,
        launcher=launcher,
        sweeper=no_sweep,
        stop_event=stop,
        disk_space=space,
    )
    assert report.disk_stop
    assert not launcher.calls and not events(root, "batch.launch")
    assert commands._report_run(report) == 5


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-08 a watchdog stop during retry backoff loses its disk classification and exit code",
)
def test_disk_trip_during_backoff_keeps_exit_code_five(tmp_path, tasks, settings, monkeypatch):
    falling, space = disk_condition()
    root = tmp_path / "run"
    launcher = FakeHarbor()
    later = datetime.now(UTC) + timedelta(minutes=1)
    monkeypatch.setattr(engine, "retry_not_before", lambda _record: later)

    def on_backoff(message):
        if "before their retry (backoff)" in message:
            falling.set()

    report = run(
        free_spec(tasks),
        run_dir=root,
        settings=settings,
        launcher=launcher,
        sweeper=no_sweep,
        disk_space=space,
        echo=on_backoff,
    )
    assert not launcher.calls and events(root, "run.backoff")
    assert report.disk_stop and events(root, "run.disk_stop")
    assert commands._report_run(report) == 5


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-09 failure to stat the Windows mount is not reported as a disk shortage",
)
def test_unreadable_windows_mount_is_a_classified_disk_stop(tmp_path, tasks, settings, monkeypatch):
    windows = tmp_path / "windows"
    windows.mkdir()
    real_stat = Path.stat

    def stat(path, *args, **kwargs):
        if path == windows:
            raise PermissionError("mount is present but cannot be inspected")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    launch = FakeHarbor()
    try:
        report = run(
            free_spec(tasks),
            run_dir=tmp_path / "run",
            settings=settings,
            launcher=launch,
            sweeper=no_sweep,
            disk_space=DiskSpace(free_bytes=lambda _p: 30 * GIB, windows_mount=windows),
        )
    except PermissionError as exc:
        pytest.fail(f"unclassified filesystem failure: {exc}")
    assert report.disk_stop and commands._report_run(report) == 5
    assert not launch.calls


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4-10 the runner exports clean trials with role control"
)
def test_runner_result_role_preserves_clean_identity():
    assert task_role({"arm": "clean", "correction_required": False}) == "clean"


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-10 standalone failure classification folds a clean trial into controls",
)
def test_standalone_failure_classifier_preserves_clean_identity():
    row = {
        "task_metadata": {"arm": "clean", "correction_required": False},
        "role": "control",
        "science_file": "ok",
        "science_components": {
            "README.md": {"affected": False, "correct": False, "unnecessary": True},
        },
    }
    assert classify_failure(row).arm == "clean"


def test_held_out_marking_keeps_provenance_and_public_manifest_redaction(tmp_path, settings):
    root = tmp_path / "pool"
    seed = gen.MasterSeed("review-m4-private-fixture", 4182632, public=False)
    built = gen.generate(
        CascadeC1D1Family(),
        seed,
        [0, 1, 2, 3, 4, 5, 9, 10, 11, 12, 13, 14],
        root,
        gen.GenerationConfig(held_out_fraction=0.8),
        secrets=InMemoryFixtureStore(),
    )
    run_path = tmp_path / "run"
    spec = free_spec([r.task_dir for r in built.outcomes], preregistered=True, batch_size=1)
    report = run(
        spec,
        run_dir=run_path,
        settings=settings,
        max_batches=1,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
    )
    assert len(report.batches) == 1 and report.stopped
    before = {p.name: p.read_bytes() for p in (root / "used").glob("*.json")}
    assert {f"{o.task_dir.name}.json" for o in built.outcomes} == before.keys()
    completed = resume(run_path, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert completed.complete
    assert {p.name: p.read_bytes() for p in (root / "used").glob("*.json")} == before
    manifest = gen.load_manifest(root / "manifest.json")
    assert all(record.used for record in manifest.instances)
    held = {record.name for record in manifest.instances if record.split == "held-out"}
    assert held
    redacted = public_manifest(manifest)
    assert held.isdisjoint(record.name for record in redacted.instances)
    assert redacted.held_out.count == len(held)
    assert redacted.master_seeds[seed.name].value is None
