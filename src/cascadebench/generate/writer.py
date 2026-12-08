"""Write instances atomically and immutably.

Layout of an output root (one manifest per root)::

    <root>/
        manifest.json            full manifest (see cascadebench.generate.manifest)
        tasks/<instance>/        one Harbor task per instance; `harbor run -p <root>/tasks`
        controls/<instance>/     negative controls, <name>.sh, outside every task
        used/<instance>.json     used-markers
        .staging/                temporary directories of writes in progress
        .generate.lock           inter-process lock of the root

Guarantees:

* **Atomic.**  An instance is rendered into a fresh directory under
  ``.staging/`` (same file system), completed (files written and fsynced,
  modes set to 0644/0755 regardless of the umask, mtimes set), checked
  against its expected digest, and only then renamed into ``tasks/``.  A
  crash at any point leaves either no instance or the complete one; the
  leftovers in ``.staging/`` are not tasks (Harbor does not look below the
  root's immediate subdirectories) and are removed by the next writer.
* **Content-derived mtimes.**  Every file's mtime is
  :func:`_pure.content_mtime_ns` of its bytes, and every directory's is
  :data:`_pure.BASE_MTIME_NS`, defending against BuildKit's stale build
  context (docs/harbor/tasks.md 4.3).  :func:`normalise_mtimes` re-applies
  them after a checkout or copy.
* **Immutable.**  An existing instance with the same digest is left alone.
  One with a different digest is an error unless ``regenerate=True``.  An
  instance recorded as used, by a used-marker or by the manifest, is never
  modified, even with ``regenerate=True``; a used instance that has gone
  missing may only be recreated byte-identical to what was recorded.
* **Serialised.**  Every write holds the root's lock.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from cascadebench.eventlog import file_lock, fsync_directory, utc_timestamp, write_all
from cascadebench.generate import _pure
from cascadebench.generate.instance import RenderedInstance
from cascadebench.generate.manifest import load_manifest, save_manifest
from cascadebench.hashing import canonical_json, diff_trees, hash_tree

__all__ = [
    "InstanceConflictError",
    "InstanceUsedError",
    "OutputRoot",
    "WriteOutcome",
    "check_mtimes",
    "is_used",
    "mark_used",
    "materialise",
    "normalise_mtimes",
    "read_task_files",
    "write_instance",
]

FILE_MODE: Final = 0o644
EXEC_MODE: Final = 0o755
DIR_MODE: Final = 0o755
LOCK_TIMEOUT_SEC: Final = 600.0
_USED_FORMAT: Final = "cascadebench.generate.used/1"

Action = Literal["created", "unchanged", "replaced", "restored", "removed", "absent"]


class InstanceConflictError(_pure.GenerationError):
    """An instance exists on disk with different content and regeneration was not requested."""


class InstanceUsedError(_pure.GenerationError):
    """An instance recorded as used would be modified."""


@dataclass(frozen=True)
class OutputRoot:
    """The paths of an output root (see the module docstring)."""

    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root).absolute())

    @property
    def tasks(self) -> Path:
        return self.root / "tasks"

    @property
    def controls(self) -> Path:
        return self.root / "controls"

    @property
    def used(self) -> Path:
        return self.root / "used"

    @property
    def staging(self) -> Path:
        return self.root / ".staging"

    @property
    def lock_path(self) -> Path:
        return self.root / ".generate.lock"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def task_dir(self, name: str) -> Path:
        return self.tasks / _pure.validate_instance_name(name)

    def controls_dir(self, name: str) -> Path:
        return self.controls / _pure.validate_instance_name(name)

    def used_marker(self, name: str) -> Path:
        return self.used / f"{_pure.validate_instance_name(name)}.json"

    @contextlib.contextmanager
    def locked(self, timeout: float = LOCK_TIMEOUT_SEC) -> Iterator[None]:
        """Hold the root's inter-process lock; also clears stale staging leftovers."""
        self.root.mkdir(parents=True, exist_ok=True)
        with file_lock(self.lock_path, timeout):
            self._clean_staging()
            yield

    def _clean_staging(self) -> None:
        if self.staging.is_dir():
            for leftover in self.staging.iterdir():
                if leftover.is_dir() and not leftover.is_symlink():
                    shutil.rmtree(leftover)
                else:
                    leftover.unlink()


@dataclass(frozen=True)
class WriteOutcome:
    """What a write did.

    Attributes:
        name: The instance.
        task: ``created``, ``unchanged``, ``replaced`` or ``restored``.
        controls: The same for the controls directory, or ``absent`` /
            ``removed`` when the instance has no controls.
        task_dir: Where the task is.
        controls_dir: Where the controls are, or None.
    """

    name: str
    task: Action
    controls: Action
    task_dir: Path
    controls_dir: Path | None


def _safe_relative(relative: str) -> str:
    parts = relative.split("/")
    if not relative or relative.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise _pure.GenerationError(f"not a normalised relative path: {relative!r}")
    return relative


def _write_file(path: Path, content: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        write_all(fd, content)
        os.fsync(fd)
    finally:
        os.close(fd)
    path.chmod(mode)


def materialise(directory: str | os.PathLike[str], files: Mapping[str, _pure.FileSpec]) -> None:
    """Create ``directory`` (which must not exist) holding exactly ``files``.

    Files get mode 0755 or 0644 and content-derived mtimes; directories get
    mode 0755 and :data:`_pure.BASE_MTIME_NS`.  Everything is fsynced.
    """
    target = Path(directory)
    target.mkdir(mode=DIR_MODE)
    target.chmod(DIR_MODE)
    directories = {target}
    for relative in sorted(files):
        _safe_relative(relative)
        spec = files[relative]
        path = target / relative
        parent = path.parent
        if parent not in directories:
            parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
            for ancestor in [parent, *parent.parents]:
                if ancestor == target:
                    break
                ancestor.chmod(DIR_MODE)
                directories.add(ancestor)
        _write_file(path, spec.content, EXEC_MODE if spec.executable else FILE_MODE)
    for relative in sorted(files):
        mtime = _pure.content_mtime_ns(files[relative].content)
        os.utime(target / relative, ns=(mtime, mtime))
    # Deepest directories first, so setting a child's time cannot disturb its parent's.
    for directory_path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        fsync_directory(directory_path)
        os.utime(directory_path, ns=(_pure.BASE_MTIME_NS, _pure.BASE_MTIME_NS))


def normalise_mtimes(directory: str | os.PathLike[str]) -> int:
    """Re-apply content-derived mtimes to every file below ``directory``; return the count.

    Git does not store mtimes and copies may not keep them, so run this after
    a checkout, copy or archive extraction of generated tasks, before Harbor
    builds them.  Contents and modes are not touched.
    """
    root = Path(directory)
    count = 0
    for current, dirnames, filenames in os.walk(root, topdown=False):
        for filename in filenames:
            path = Path(current) / filename
            if path.is_symlink():
                continue
            mtime = _pure.content_mtime_ns(path.read_bytes())
            os.utime(path, ns=(mtime, mtime))
            count += 1
        del dirnames
        os.utime(current, ns=(_pure.BASE_MTIME_NS, _pure.BASE_MTIME_NS))
    return count


def check_mtimes(directory: str | os.PathLike[str]) -> list[str]:
    """Relative paths of files whose mtime is not the content-derived one."""
    root = Path(directory)
    wrong = []
    for current, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            path = Path(current) / filename
            if path.is_symlink():
                continue
            if path.stat().st_mtime_ns != _pure.content_mtime_ns(path.read_bytes()):
                wrong.append(path.relative_to(root).as_posix())
    return sorted(wrong)


def read_task_files(directory: str | os.PathLike[str]) -> dict[str, _pure.FileSpec]:
    """Read a generated task directory back into memory (for digests of on-disk tasks)."""
    root = Path(directory)
    files: dict[str, _pure.FileSpec] = {}
    for current, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            path = Path(current) / filename
            if path.is_symlink():
                raise _pure.GenerationError(f"{path} is a symbolic link; generated tasks have none")
            files[path.relative_to(root).as_posix()] = _pure.FileSpec(
                path.read_bytes(), executable=bool(path.stat().st_mode & 0o100)
            )
    return {path: files[path] for path in sorted(files)}


def _used_marker_digest(root: OutputRoot, name: str) -> str | None:
    marker = root.used_marker(name)
    if not marker.exists():
        return None
    data = json.loads(marker.read_text(encoding="utf-8"))
    digest = data.get("tree_digest") if isinstance(data, dict) else None
    if not isinstance(digest, str):
        raise _pure.GenerationError(f"used-marker {marker} is malformed")
    return digest


def _manifest_used(root: OutputRoot) -> dict[str, str]:
    """Names recorded as used in the root's manifest, with their recorded tree digests."""
    if not root.manifest_path.exists():
        return {}
    manifest = load_manifest(root.manifest_path)
    return {r.name: r.tree_digest for r in manifest.instances if r.used}


def is_used(out_root: str | os.PathLike[str], name: str) -> bool:
    """Whether instance ``name`` is recorded as used (marker or manifest)."""
    root = OutputRoot(Path(out_root))
    return root.used_marker(name).exists() or name in _manifest_used(root)


def _place(
    root: OutputRoot,
    final: Path,
    files: Mapping[str, _pure.FileSpec],
    digest: str | None,
    *,
    used_digest: str | None,
    regenerate: bool,
    label: str,
) -> Action:
    """Make ``final`` hold exactly ``files`` (or not exist, when ``digest`` is None)."""
    exists = final.exists() or final.is_symlink()
    if exists and (final.is_symlink() or not final.is_dir()):
        raise InstanceConflictError(f"{final} exists and is not a directory")
    if digest is None:
        if not exists:
            return "absent"
        if used_digest is not None:
            raise InstanceUsedError(f"{label} of a used instance would be removed: {final}")
        if not regenerate:
            raise InstanceConflictError(f"{final} exists but the instance has no {label}")
        shutil.rmtree(final)
        fsync_directory(final.parent)
        return "removed"
    action: Action
    if exists:
        current = hash_tree(final)
        if current.digest == digest:
            return "unchanged"
        if used_digest is not None:
            raise InstanceUsedError(
                f"{label} {final} is recorded as used and differs from what would be generated;"
                " used instances are never modified (bump the family version instead)"
            )
        if not regenerate:
            expected = _pure.tree_hash(files)
            raise InstanceConflictError(
                f"{label} {final} exists with different content (digest {current.digest[:12]},"
                f" expected {digest[:12]}); pass regenerate=True to replace it.\n"
                + str(diff_trees(current, expected))
            )
        action = "replaced"
    else:
        if used_digest is not None and label == "task" and used_digest != digest:
            raise InstanceUsedError(
                f"used instance {final.name} is missing and would be recreated with different"
                " content; refusing"
            )
        action = "restored" if used_digest is not None else "created"
    root.staging.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f"{final.name}-", dir=root.staging))
    try:
        staged = stage / final.name
        materialise(staged, files)
        written = hash_tree(staged).digest
        if written != digest:
            raise _pure.GenerationError(
                f"internal error: staged {label} hashes to {written}, expected {digest}"
            )
        final.parent.mkdir(parents=True, exist_ok=True)
        if action == "replaced":
            retired = stage / f"{final.name}.retired"
            final.rename(retired)
            try:
                staged.rename(final)
            except BaseException:
                retired.rename(final)
                raise
        else:
            staged.rename(final)
        fsync_directory(final.parent)
    finally:
        shutil.rmtree(stage)
    return action


def _write_locked(
    root: OutputRoot,
    rendered: RenderedInstance,
    *,
    regenerate: bool,
    manifest_used: Mapping[str, str],
) -> WriteOutcome:
    name = rendered.name
    used_digest = _used_marker_digest(root, name) or manifest_used.get(name)
    controls_dir = root.controls_dir(name)
    controls_action = _place(
        root,
        controls_dir,
        rendered.controls,
        rendered.controls_digest,
        used_digest=used_digest,
        regenerate=regenerate,
        label="controls",
    )
    task_action = _place(
        root,
        root.task_dir(name),
        rendered.files,
        rendered.tree_digest,
        used_digest=used_digest,
        regenerate=regenerate,
        label="task",
    )
    return WriteOutcome(
        name=name,
        task=task_action,
        controls=controls_action,
        task_dir=root.task_dir(name),
        controls_dir=controls_dir if rendered.controls else None,
    )


def write_instance(
    out_root: str | os.PathLike[str], rendered: RenderedInstance, *, regenerate: bool = False
) -> WriteOutcome:
    """Write one rendered instance (task and controls) into ``out_root``.

    This does not touch the manifest; :func:`cascadebench.generate.generate`
    writes instances and the manifest together.

    Raises:
        InstanceConflictError: the instance exists with different content and
            ``regenerate`` is False.
        InstanceUsedError: the instance is recorded as used and would change.
    """
    root = OutputRoot(Path(out_root))
    with root.locked():
        return _write_locked(
            root, rendered, regenerate=regenerate, manifest_used=_manifest_used(root)
        )


def mark_used(
    out_root: str | os.PathLike[str],
    name: str,
    *,
    note: str = "",
    expected_digest: str | None = None,
) -> Path:
    """Record instance ``name`` as used; from now on it is never modified.

    Writes ``used/<name>.json`` (with the instance's current digests) and sets
    ``used`` in the manifest when the root has one.  The on-disk instance must
    match the manifest's record and, when ``expected_digest`` is given (the
    runner passes the digest of the snapshot a run executes), that digest.
    Marking twice is harmless.

    Every check comes first and nothing is written unless all pass; the one
    tree digest they use is computed under the root's lock, the lock every
    writer holds, so the marker always records the bytes that were checked.
    A refused mark leaves no marker and no manifest change behind.

    Returns:
        The path of the used-marker.
    """
    root = OutputRoot(Path(out_root))
    with root.locked():
        task = root.task_dir(name)
        if not task.is_dir():
            raise _pure.GenerationError(f"no instance {name!r} in {root.tasks}")
        files = read_task_files(task)
        tree = hash_tree(task).digest
        if expected_digest is not None and tree != expected_digest:
            raise InstanceUsedError(
                f"{name} on disk ({tree[:12]}) is not the expected tree"
                f" ({expected_digest[:12]}); not marking other bytes than were run"
            )
        marker = root.used_marker(name)
        if marker.exists() and _used_marker_digest(root, name) != tree:
            raise InstanceUsedError(f"{name} is marked used with a different digest")
        manifest = load_manifest(root.manifest_path) if root.manifest_path.exists() else None
        record = None
        if manifest is not None:
            record = manifest.record(name)
            if record is None:
                raise _pure.GenerationError(f"{name} is not in {root.manifest_path}")
            if record.tree_digest != tree:
                raise _pure.GenerationError(
                    f"{name} on disk ({tree[:12]}) differs from the manifest"
                    f" ({record.tree_digest[:12]}); not marking it used"
                )
        if not marker.exists():
            body = {
                "format": _USED_FORMAT,
                "name": name,
                "tree_digest": tree,
                "harbor_digest": _pure.harbor_digest(files),
                "marked_at": utc_timestamp(),
                "note": note,
            }
            root.used.mkdir(parents=True, exist_ok=True)
            _write_file(marker, canonical_json(body) + b"\n", FILE_MODE)
            fsync_directory(root.used)
        if manifest is not None and record is not None and not record.used:
            updated = manifest.with_changes(
                instances=[
                    r.model_copy(update={"used": True}) if r.name == name else r
                    for r in manifest.instances
                ]
            )
            save_manifest(updated, root.manifest_path)
        return marker
