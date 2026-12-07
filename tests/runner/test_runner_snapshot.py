"""Task snapshots: content addressing, content-derived mtimes, immutability, task-set rules."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from runner_fakes import make_task

from cascadebench.hashing import hash_tree
from cascadebench.runner import (
    BASE_MTIME_NS,
    SNAPSHOT_IGNORE,
    SnapshotError,
    TaskSetError,
    content_mtime_ns,
    normalise_mtimes,
    snapshot_task,
    snapshot_tasks,
    validate_task_set,
    verify_mtimes,
)
from cascadebench.runner.snapshot import harbor_task_digest

SMOKE = Path(__file__).resolve().parents[2] / "tasks" / "smoke" / "hello-smoke"


def test_content_mtime_formula() -> None:
    data = b"expected output\n"
    digest = hashlib.sha256(data).digest()
    assert content_mtime_ns(data) == BASE_MTIME_NS + int.from_bytes(digest[:6], "big")


def test_same_size_different_content_gets_different_mtimes(tmp_path: Path) -> None:
    """The BuildKit precondition (tasks.md 4.3): same name, same size, same tick -> stale file."""
    a, b = tmp_path / "a" / "tests", tmp_path / "b" / "tests"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    (a / "expected.txt").write_text("AAAA")
    (b / "expected.txt").write_text("BBBB")
    stamp = 1_700_000_000_000_000_000
    for path in (a / "expected.txt", b / "expected.txt"):
        os.utime(path, ns=(stamp, stamp))  # identical metadata: the dangerous case
    normalise_mtimes(tmp_path / "a")
    normalise_mtimes(tmp_path / "b")
    ma = (a / "expected.txt").stat().st_mtime_ns
    mb = (b / "expected.txt").stat().st_mtime_ns
    assert ma != mb
    assert ma == content_mtime_ns(b"AAAA") and mb == content_mtime_ns(b"BBBB")
    assert (tmp_path / "a").stat().st_mtime_ns == BASE_MTIME_NS
    assert verify_mtimes(tmp_path / "a") == []


def test_equal_content_gets_equal_mtime(tmp_path: Path) -> None:
    for name in ("x", "y"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "f").write_text("same")
        normalise_mtimes(tmp_path / name)
    assert (tmp_path / "x" / "f").stat().st_mtime_ns == (tmp_path / "y" / "f").stat().st_mtime_ns


def test_snapshot_is_content_addressed_and_normalised(tmp_path: Path) -> None:
    snap = snapshot_task(SMOKE, tmp_path / "store")
    digest = hash_tree(SMOKE, ignore=SNAPSHOT_IGNORE).digest
    assert snap.digest == digest
    assert snap.path == tmp_path / "store" / digest[:20] / "hello-smoke"
    assert hash_tree(snap.path, ignore=SNAPSHOT_IGNORE).digest == digest
    assert snap.task_name == "cascadebench/hello-smoke"
    # Harbor's digest (lock.json task.digest) is content-only, so the copy has the source's.
    assert snap.harbor_digest is not None and snap.harbor_digest.startswith("sha256:")
    assert snap.harbor_digest == harbor_task_digest(SMOKE)
    for path in snap.path.rglob("*"):
        if path.is_file():
            assert path.stat().st_mtime_ns == content_mtime_ns(path.read_bytes())
    # Executable bits are kept (they are part of the digest and of the task's behaviour).
    assert os.access(snap.path / "tests" / "test.sh", os.X_OK) == os.access(
        SMOKE / "tests" / "test.sh", os.X_OK
    )


def test_snapshot_reuse_and_tamper_detection(tmp_path: Path) -> None:
    first = snapshot_task(SMOKE, tmp_path / "store")
    again = snapshot_task(SMOKE, tmp_path / "store")
    assert again.path == first.path
    os.utime(first.path / "instruction.md", ns=(1, 1))
    with pytest.raises(SnapshotError, match="times"):
        snapshot_task(SMOKE, tmp_path / "store")
    normalise_mtimes(first.path)
    (first.path / "instruction.md").write_text("edited")
    with pytest.raises(SnapshotError, match="modified"):
        snapshot_task(SMOKE, tmp_path / "store")


def test_junk_is_left_out(tmp_path: Path) -> None:
    task = make_task(tmp_path / "src", "gamma")
    (task / "__pycache__").mkdir()
    (task / "__pycache__" / "x.pyc").write_bytes(b"\0")
    (task / "notes.txt~").write_text("backup")
    snap = snapshot_task(task, tmp_path / "store")
    assert not (snap.path / "__pycache__").exists()
    assert not (snap.path / "notes.txt~").exists()


def test_source_edits_do_not_touch_the_snapshot(tmp_path: Path) -> None:
    task = make_task(tmp_path / "src", "delta")
    snap = snapshot_task(task, tmp_path / "store")
    (task / "instruction.md").write_text("changed later\n")
    assert (snap.path / "instruction.md").read_text() == "Do x.\n"
    changed = snapshot_task(task, tmp_path / "store")
    assert changed.digest != snap.digest and changed.path != snap.path


def test_double_underscore_in_directory_name_is_refused(tmp_path: Path) -> None:
    task = make_task(tmp_path, "bad__name")
    with pytest.raises(TaskSetError, match="__"):
        validate_task_set([task])


def test_duplicate_task_names_are_refused(tmp_path: Path) -> None:
    a = make_task(tmp_path / "one", "a", task_name="shared/name")
    b = make_task(tmp_path / "two", "b", task_name="shared/name", body="other")
    with pytest.raises(TaskSetError, match=r"\[task\]\.name"):
        validate_task_set([a, b])


def test_duplicate_directory_names_are_refused(tmp_path: Path) -> None:
    a = make_task(tmp_path / "one", "same", task_name="t/a")
    b = make_task(tmp_path / "two", "same", task_name="t/b")
    with pytest.raises(TaskSetError, match="named"):
        validate_task_set([a, b])


def test_identical_contents_are_refused(tmp_path: Path) -> None:
    # Without [task].name the names differ (directory names), so only the digest can tell.
    tasks = []
    for name in ("p", "q"):
        task = tmp_path / name
        task.mkdir()
        (task / "task.toml").write_text('schema_version = "1.4"\n')
        (task / "instruction.md").write_text("same\n")
        tasks.append(task)
    with pytest.raises(TaskSetError, match="identical contents"):
        snapshot_tasks(tasks, tmp_path / "store")


def test_missing_task_toml(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    with pytest.raises(TaskSetError, match=r"task.toml"):
        validate_task_set([tmp_path / "empty"])


def test_task_name_defaults_to_directory(tmp_path: Path) -> None:
    task = tmp_path / "plain"
    task.mkdir()
    (task / "task.toml").write_text('schema_version = "1.4"\n')
    assert validate_task_set([task]) == [(task, "plain", "plain")]
