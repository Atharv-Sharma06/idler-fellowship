"""Immutable, content-addressed copies of the tasks an experiment runs.

Before a task is used it is copied to
``<run_dir>/tasks/<digest[:20]>/<task directory name>``, where ``digest`` is
:func:`cascadebench.hashing.hash_tree` of the task (junk such as
``__pycache__`` and editor backups excluded).  Harbor runs the copy, never the
original, so editing a task in the repository can neither change a running
experiment nor make its batches un-resumable (docs/harbor/jobs.md 5.3).  A
snapshot is never modified after it has been created; reusing one first
checks that its content and file times are still exactly what they were.

**The BuildKit defence** (docs/harbor/tasks.md 4.3): BuildKit decides whether a
build-context file changed by name, size and modification time only, and
Harbor names every context ``environment`` or ``tests``.  Two tasks whose
same-named, same-sized files were written within one 4 ms timestamp tick can
therefore get each other's files baked into their images, silently.  Every
file of a snapshot gets a modification time derived from the SHA-256 of its
content, so different bytes always mean a different time (and equal times
only ever occur with equal bytes, which is harmless).  Directories get one
fixed time.  Symlinks are copied as links and keep their own times.

Task-set rules enforced here: every directory has ``task.toml``; no directory
name contains ``__`` (Harbor splits names on it, jobs.md P24); directory
names, ``[task].name`` values and contents are unique within the set.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import stat
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cascadebench.hashing import hash_tree

__all__ = [
    "BASE_MTIME_NS",
    "SNAPSHOT_IGNORE",
    "SnapshotError",
    "TaskSetError",
    "TaskSnapshot",
    "content_mtime_ns",
    "harbor_task_digest",
    "inspect_task",
    "normalise_mtimes",
    "snapshot_task",
    "snapshot_tasks",
    "validate_task_set",
    "verify_mtimes",
]

#: Base of the content-derived modification times (2026-11-30T..., nanoseconds since the epoch).
BASE_MTIME_NS: Final = 1_796_000_000 * 1_000_000_000
#: Names left out of snapshots and digests at any depth (the same junk Harbor's digest skips).
SNAPSHOT_IGNORE: Final = ("__pycache__", "*.pyc", ".DS_Store", "*.swp", "*.swo", "*~", ".git")
_DIGEST_PREFIX: Final = 20


class TaskSetError(ValueError):
    """The task set breaks a rule (missing task.toml, '__' in a name, duplicates)."""


class SnapshotError(RuntimeError):
    """A snapshot does not match its digest or was modified after creation."""


@dataclass(frozen=True)
class TaskSnapshot:
    """One task of an experiment.

    Attributes:
        source: The task directory named in the spec.
        dir_name: Its directory name (the prefix of Harbor's trial names).
        task_name: ``[task].name`` from ``task.toml`` (else ``dir_name``).
        digest: :func:`~cascadebench.hashing.hash_tree` digest of the task.
        path: The snapshot directory Harbor runs.
        harbor_digest: Harbor's own ``sha256:...`` task digest (as recorded in
            each trial's ``lock.json``), or ``None`` if it could not be computed.
    """

    source: Path
    dir_name: str
    task_name: str
    digest: str
    path: Path
    harbor_digest: str | None = None


def content_mtime_ns(data: bytes) -> int:
    """The modification time (ns) a file with content ``data`` gets: base + first 48 bits of SHA-256."""
    return BASE_MTIME_NS + int.from_bytes(hashlib.sha256(data).digest()[:6], "big")


def _file_mtime(path: Path) -> int:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return BASE_MTIME_NS + int.from_bytes(digest.digest()[:6], "big")


def _walk(root: Path) -> Iterable[tuple[Path, os.stat_result]]:
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(directory)
        for name in [*dirnames, *filenames]:
            path = base / name
            yield path, path.lstat()


def normalise_mtimes(root: str | Path) -> None:
    """Give every regular file under ``root`` its content-derived time and every directory the base time."""
    top = Path(root)
    directories = [top]
    for path, info in _walk(top):
        if stat.S_ISREG(info.st_mode):
            stamp = _file_mtime(path)
            os.utime(path, ns=(stamp, stamp), follow_symlinks=False)
        elif stat.S_ISDIR(info.st_mode):
            directories.append(path)
    # Directories last: setting a file's time does not touch its directory, but be explicit.
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        os.utime(directory, ns=(BASE_MTIME_NS, BASE_MTIME_NS), follow_symlinks=False)


def verify_mtimes(root: str | Path) -> list[str]:
    """Return the files under ``root`` whose time is not their content-derived time."""
    wrong = []
    top = Path(root)
    for path, info in _walk(top):
        if stat.S_ISREG(info.st_mode) and info.st_mtime_ns != _file_mtime(path):
            wrong.append(path.relative_to(top).as_posix())
    return sorted(wrong)


def inspect_task(task_dir: str | Path) -> tuple[str, str]:
    """Return ``(directory name, [task].name or the directory name)`` of a task directory.

    Raises:
        TaskSetError: No ``task.toml``, unparsable TOML, or ``__`` in the directory name.
    """
    directory = Path(task_dir)
    config = directory / "task.toml"
    if not config.is_file():
        raise TaskSetError(f"not a task directory (no task.toml): {directory}")
    if "__" in directory.name:
        raise TaskSetError(
            f"task directory name {directory.name!r} contains '__'; Harbor splits names on it"
            " (docs/harbor/jobs.md P24)"
        )
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise TaskSetError(f"cannot read {config}: {exc}") from exc
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    name = task.get("name") if isinstance(task.get("name"), str) and task.get("name") else None
    return directory.name, name or directory.name


def validate_task_set(task_dirs: Sequence[str | Path]) -> list[tuple[Path, str, str]]:
    """Check a task set; return ``(path, dir name, task name)`` per task in order.

    Raises:
        TaskSetError: See :func:`inspect_task`, plus duplicate directory names or
            duplicate ``[task].name`` values.
    """
    seen_dirs: dict[str, Path] = {}
    seen_names: dict[str, Path] = {}
    result = []
    for raw in task_dirs:
        path = Path(raw).absolute()
        dir_name, task_name = inspect_task(path)
        if dir_name in seen_dirs:
            raise TaskSetError(
                f"two task directories are named {dir_name!r}: {seen_dirs[dir_name]} and {path}"
            )
        if task_name in seen_names:
            raise TaskSetError(
                f"[task].name {task_name!r} appears twice: {seen_names[task_name]} and {path};"
                " Harbor would merge them as attempts of one task"
            )
        seen_dirs[dir_name] = path
        seen_names[task_name] = path
        result.append((path, dir_name, task_name))
    return result


def harbor_task_digest(task_dir: str | Path) -> str | None:
    """Harbor's ``sha256:...`` digest of a task (``publisher/packager.py``), or ``None``."""
    try:
        from harbor.publisher.packager import Packager

        return "sha256:" + Packager.compute_content_hash(Path(task_dir))[0]
    except Exception:
        return None


def _snapshot_path(root: Path, digest: str, dir_name: str) -> Path:
    return root / digest[:_DIGEST_PREFIX] / dir_name


def _verify(path: Path, digest: str) -> None:
    actual = hash_tree(path, ignore=SNAPSHOT_IGNORE).digest
    if actual != digest:
        raise SnapshotError(f"snapshot {path} was modified: digest {actual}, expected {digest}")
    wrong = verify_mtimes(path)
    if wrong:
        raise SnapshotError(
            f"snapshot {path} has files whose times were changed after creation: {wrong[:5]}"
        )


def snapshot_task(
    task_dir: str | Path, snapshots_root: str | Path, *, task_name: str | None = None
) -> TaskSnapshot:
    """Copy one task into the content-addressed store (or verify the existing copy).

    Raises:
        TaskSetError: Not a valid task directory.
        SnapshotError: An existing snapshot no longer matches its digest, or the
            copy differs from the source (the source changed while copying).
    """
    source = Path(task_dir).absolute()
    dir_name, recorded_name = inspect_task(source)
    digest = hash_tree(source, ignore=SNAPSHOT_IGNORE).digest
    root = Path(snapshots_root).absolute()
    target = _snapshot_path(root, digest, dir_name)
    if not target.exists():
        staging = root / f".staging-{secrets.token_hex(6)}" / dir_name
        staging.parent.mkdir(parents=True)
        try:
            shutil.copytree(
                source, staging, symlinks=True, ignore=shutil.ignore_patterns(*SNAPSHOT_IGNORE)
            )
            copied = hash_tree(staging, ignore=SNAPSHOT_IGNORE).digest
            if copied != digest:
                raise SnapshotError(f"task {source} changed while it was being copied")
            normalise_mtimes(staging)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                staging.rename(target)
            except OSError:
                if not target.exists():
                    raise
                # Another process created the same snapshot first; it is verified below.
        finally:
            shutil.rmtree(staging.parent, ignore_errors=True)
    _verify(target, digest)
    return TaskSnapshot(
        source=source,
        dir_name=dir_name,
        task_name=task_name or recorded_name,
        digest=digest,
        path=target,
        harbor_digest=harbor_task_digest(target),
    )


def snapshot_tasks(
    task_dirs: Sequence[str | Path], snapshots_root: str | Path
) -> list[TaskSnapshot]:
    """Validate the task set, then snapshot every task; refuse duplicate contents."""
    checked = validate_task_set(task_dirs)
    snapshots = [snapshot_task(path, snapshots_root, task_name=name) for path, _, name in checked]
    digests: dict[str, Path] = {}
    for snapshot in snapshots:
        if snapshot.digest in digests:
            raise TaskSetError(
                f"{snapshot.source} and {digests[snapshot.digest]} have identical contents"
            )
        digests[snapshot.digest] = snapshot.source
    return snapshots
