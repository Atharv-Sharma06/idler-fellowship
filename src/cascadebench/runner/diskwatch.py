"""Free disk space: a check before every batch and a watch while trials run (docs/RUNNER.md 5.6).

The isolation overlay bounds processes, open files, file size and swap, but not disk: many files
of up to 256 MiB can fill the disk until the agent timeout (docs/ISOLATION.md, docs/DECISIONS.md
R-1).  On this workstation two file systems matter:

* the one that holds the run directory (Harbor's job directories, trial logs, artifacts), and
* the Windows drive mounted at ``/mnt/c`` when it exists: the WSL virtual disks (this
  distribution's and Docker Desktop's, which holds the containers' writable layers) grow on it,
  so a container that writes without end fills the Windows disk while the virtual disk inside
  WSL still reports hundreds of free gigabytes.

:class:`DiskSpace` is the outside world (how free space is read, where the Windows drive is, how
often the watch looks); tests pass a fake reader and never fill a real disk.  A reading that
fails counts as a shortage (fail closed): a run that cannot see its free space does not start.
"""

from __future__ import annotations

import contextlib
import errno
import shutil
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = [
    "DEFAULT_POLL_S",
    "DISK_STOP_PREFIX",
    "GIB",
    "WINDOWS_MOUNT",
    "DiskShortage",
    "DiskSpace",
    "DiskWatch",
    "disk_stop_message",
    "find_shortages",
    "watch_disk",
]

GIB: Final = 1024**3
#: The Windows system drive as WSL mounts it.
WINDOWS_MOUNT: Final = Path("/mnt/c")
#: How often the watch reads free space while a batch runs, in seconds.  ``statvfs`` costs
#: microseconds; the interval bounds how much a runaway trial can write between two looks.
DEFAULT_POLL_S: Final = 5.0
#: Every disk stop reason starts with this text (``cb run`` maps it to its own exit code).
DISK_STOP_PREFIX: Final = "disk space low:"

FreeBytes = Callable[[Path], int]


def real_free_bytes(path: Path) -> int:
    """Free bytes of the file system holding ``path`` (:func:`shutil.disk_usage`).

    :class:`DiskSpace` looks this name up at every reading, so a test suite can replace it for
    every run that does not pass its own reader.
    """
    return shutil.disk_usage(path).free


@dataclass(frozen=True)
class DiskSpace:
    """How free space is read.

    Attributes:
        free_bytes: Free bytes of the file system that holds a path; it may raise
            :class:`OSError`.  ``None``: :func:`real_free_bytes`.
        windows_mount: The Windows drive to watch as well, when it is a directory (``None``: none).
        poll_s: Seconds between two looks of the watch while a batch runs.
    """

    free_bytes: FreeBytes | None = None
    windows_mount: Path | None = WINDOWS_MOUNT
    poll_s: float = DEFAULT_POLL_S

    def read(self, path: Path) -> int:
        """Free bytes of the file system that holds ``path``."""
        reader = self.free_bytes if self.free_bytes is not None else real_free_bytes
        return int(reader(path))

    def targets(self, run_dir: Path) -> list[Path]:
        """The paths whose file systems are checked: the run directory and the Windows drive.

        Never raises.  The Windows drive is left out only when it is *absent* (not WSL, or not
        mounted); a drive that is there but cannot be inspected is kept, so that
        :func:`find_shortages` reports it as unreadable (fail closed, M4-09).
        """
        out = [_existing(run_dir)]
        if self.windows_mount is not None and _probe(self.windows_mount) is not _ABSENT:
            out.append(self.windows_mount)
        return out


#: :func:`_probe` of a path that does not exist (or whose parent is not a directory).
_ABSENT: Final = "absent"
_ABSENT_ERRNOS: Final = frozenset({errno.ENOENT, errno.ENOTDIR})


def _probe(path: Path) -> str | OSError | None:
    """``None`` when ``path`` can be inspected, :data:`_ABSENT` when it does not exist, else the error.

    One ``stat`` call (``Path.stat``, which is ``os.stat``), read the same way on every Python the
    project supports: ``Path.is_dir`` and ``Path.exists`` differ between versions on a denied
    ``stat`` (3.13 raises ``PermissionError``, 3.14 answers ``False``), so neither is used.
    """
    try:
        path.stat()
    except OSError as exc:
        return _ABSENT if exc.errno in _ABSENT_ERRNOS else exc
    return None


def _existing(path: Path) -> Path:
    """``path`` or its nearest parent that is not absent (the run directory may not exist yet).

    A path that exists but cannot be inspected is returned as it is, for :func:`find_shortages`
    to report.
    """
    for candidate in (path, *path.parents):
        if _probe(candidate) is not _ABSENT:
            return candidate
    return path


@dataclass(frozen=True)
class DiskShortage:
    """A file system below the floor, or one whose free space could not be read."""

    path: str
    free_bytes: int | None
    floor_bytes: int
    error: str | None = None

    def describe(self) -> str:
        if self.free_bytes is None:
            return f"{self.path}: free space unreadable ({self.error})"
        return (
            f"{self.path}: {self.free_bytes / GIB:.1f} GiB free, below the floor of"
            f" {self.floor_bytes / GIB:g} GiB"
        )

    def as_event(self) -> dict[str, object]:
        return {
            "path": self.path,
            "free_bytes": self.free_bytes,
            "floor_bytes": self.floor_bytes,
            "error": self.error,
        }


def find_shortages(
    targets: Sequence[Path], floor_gib: float, space: DiskSpace
) -> list[DiskShortage]:
    """Every target whose file system has less than ``floor_gib`` free, or cannot be read."""
    floor = int(floor_gib * GIB)
    out = []
    for target in targets:
        problem = _probe(target)
        if problem is not None:
            # Present but uninspectable, or gone since the targets were chosen: fail closed.
            error = "the path is gone" if problem is _ABSENT else problem
            text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
            out.append(DiskShortage(str(target), None, floor, text))
            continue
        try:
            free = space.read(target)
        except OSError as exc:
            out.append(DiskShortage(str(target), None, floor, f"{type(exc).__name__}: {exc}"))
            continue
        if free < floor:
            out.append(DiskShortage(str(target), free, floor))
    return out


def disk_stop_message(shortages: Sequence[DiskShortage], *, during_batch: bool) -> str:
    """The stop reason of a disk stop; it always starts with ``disk space low:``."""
    where = "while a batch ran" if during_batch else "before the next batch"
    action = (
        "the running trials were cancelled (one SIGINT to Harbor, as on any stop), the batch was"
        " reconciled and no result was lost"
        if during_batch
        else "nothing was reserved, claimed or launched"
    )
    return (
        f"{DISK_STOP_PREFIX} {'; '.join(s.describe() for s in shortages)} ({where}). The run stopped"
        f" and {action}. Free space (Docker images and build cache, old job directories: `cb"
        " cleanup`, `docker system df`), then continue with `cb resume`. limits.min_free_disk_gib"
        " sets the floor."
    )


class DiskWatch:
    """Reads free space every ``space.poll_s`` seconds in a daemon thread while a run is going.

    Below the floor (or unreadable) it records the shortages and sets the run's stop event, which
    stops a running batch exactly as a stop request does.  The thread only reads.
    """

    def __init__(
        self, targets: Sequence[Path], floor_gib: float, space: DiskSpace, stop: threading.Event
    ) -> None:
        self.targets = list(targets)
        self.floor_gib = floor_gib
        self.space = space
        self.stop = stop
        self.shortages: list[DiskShortage] = []
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._poll, name="runner-disk-watch", daemon=True)

    @property
    def tripped(self) -> bool:
        """Whether the watch has stopped the run."""
        with self._lock:
            return bool(self.shortages)

    def check(self) -> list[DiskShortage]:
        """Look once; on a shortage record it and set the stop event.  Returns the shortages."""
        found = find_shortages(self.targets, self.floor_gib, self.space)
        if found:
            self.record(found)
        return found

    def record(self, found: Sequence[DiskShortage]) -> None:
        """Keep the first shortages seen and set the stop event."""
        with self._lock:
            if not self.shortages:
                self.shortages = list(found)
        self.stop.set()

    def _poll(self) -> None:
        while not self._done.wait(self.space.poll_s):
            if self.check():
                return


@contextlib.contextmanager
def watch_disk(
    targets: Sequence[Path], floor_gib: float, space: DiskSpace, stop: threading.Event
) -> Iterator[DiskWatch]:
    """Run a :class:`DiskWatch` for the body's duration."""
    watch = DiskWatch(targets, floor_gib, space, stop)
    watch._thread.start()
    try:
        yield watch
    finally:
        watch._done.set()
        watch._thread.join(5)
