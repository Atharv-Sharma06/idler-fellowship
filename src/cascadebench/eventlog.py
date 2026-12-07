"""Structured logging as append-only JSON lines, safe for concurrent processes.

An :class:`EventLog` appends one JSON object per line::

    {"ts":"2026-12-05T10:11:12.123456Z","event":"trial.finished","run_id":"r1",
     "pid":4242,"seq":17,"fields":{"reward":1.0,"task":"smoke"}}

``ts`` is the UTC wall-clock time with microseconds, ``pid`` the writing
process, ``seq`` a per-process sequence number and ``fields`` the caller's
keyword arguments.  The caller's fields are nested under ``fields`` so they can
never collide with the envelope.

Guarantees
----------
* **One event, one line, one write.**  Each record is written with a single
  ``write`` on a descriptor opened with ``O_APPEND``, while holding an
  exclusive inter-process lock, so lines written by concurrent processes or
  threads never interleave.
* **A line is committed when its newline is on disk.**  A process killed in the
  middle of a write can leave an unterminated fragment at the end of the file.
  Readers ignore such a fragment (:func:`read_events`), and the next writer
  removes it under the lock and records that it did so with an
  ``eventlog.torn_tail_dropped`` event; fragments are never glued to a later
  record.  Nothing else in the file is ever modified.
* **Lines are pure ASCII JSON** (non-ASCII characters are ``\\uXXXX`` escaped),
  so they survive any tool that splits on line boundaries, and a log call never
  fails because of an odd character.
* **No silent stringification.**  Values are converted by :func:`to_jsonable`,
  which supports a fixed list of types and raises ``TypeError`` for anything
  else.  A failed conversion writes nothing.
* **Timestamps are non-decreasing in file order** as long as the system clock
  does not step backwards: the clock is read while the lock is held.
* **Readers do not block writers, and do not raise false alarms.**  Reading
  takes no lock.  Only when a reader meets something it would have to report
  (a damaged line, or in strict mode an unterminated one) does it look again
  while holding the writers' lock, so that a write or a repair in progress is
  never mistaken for corruption.

The lock is a ``flock``-style lock on ``<log>.lock`` (taken through
``filelock``).  The kernel releases it when its holder dies, so a crashed
writer cannot block the others.  Use a local file system; network file systems
may not implement these locks faithfully.

The file-level helpers at the top of this module (:func:`file_lock`,
:func:`write_all`, :func:`fsync_directory`, :func:`read_tail_locked`) are
shared with :mod:`cascadebench.checkpoint`.
"""

from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path, PurePath
from typing import Any, Final

try:
    from filelock import lock_descriptor, unlock_descriptor
except ImportError as exc:  # pragma: no cover - depends on the installed filelock
    raise ImportError(
        "cascadebench.eventlog needs filelock >= 3.30 (lock_descriptor / unlock_descriptor)"
    ) from exc

__all__ = [
    "TORN_TAIL_EVENT",
    "EventLog",
    "EventLogCorruptError",
    "LockTimeoutError",
    "file_lock",
    "fsync_directory",
    "read_events",
    "read_tail_locked",
    "to_jsonable",
    "utc_timestamp",
    "write_all",
]

#: Name of the event a writer records after removing a torn final line.
TORN_TAIL_EVENT: Final = "eventlog.torn_tail_dropped"

_O_BINARY: Final = getattr(os, "O_BINARY", 0)
_PREVIEW_BYTES: Final = 256
_SCAN_BYTES: Final = 1 << 16
# A waiter polls the lock, backing off from 0.1 ms to 1 ms.  Measured with other processes
# emitting in a tight loop, a 1 ms ceiling keeps the worst wait below 10 ms (a 20 ms ceiling
# let it reach 100 ms) for about a thousand cheap system calls per waiting second.
_FIRST_LOCK_DELAY: Final = 0.0001
_MAX_LOCK_DELAY: Final = 0.001


# --------------------------------------------------------------------------- time and JSON


def utc_timestamp(moment: datetime | None = None) -> str:
    """Return ``moment`` (default: now) as ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` in UTC.

    The format has a fixed width, so the strings sort chronologically, and
    ``datetime.fromisoformat`` reads it back.

    Raises:
        ValueError: If ``moment`` is naive.  A datetime without a time zone is
            ambiguous and is never guessed to be UTC or local time.
    """
    if moment is None:
        moment = datetime.now(UTC)
    elif moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError(
            f"naive datetime {moment!r} is ambiguous; attach a time zone, e.g. datetime.now(UTC)"
        )
    else:
        try:
            moment = moment.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError(f"datetime {moment!r} cannot be expressed in UTC") from exc
    return moment.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _order_key(value: Any) -> tuple[Any, ...]:
    """Total order over converted JSON values, used to sort the elements of a set."""
    if value is None:
        return (0,)
    if isinstance(value, bool):
        return (1, value)
    if isinstance(value, (int, float)):
        return (2, value)
    if isinstance(value, str):
        return (3, value)
    if isinstance(value, list):
        return (4, tuple(_order_key(item) for item in value))
    return (5, tuple((key, _order_key(item)) for key, item in value.items()))


def _convert(value: Any, where: str, active: set[int]) -> Any:
    if isinstance(value, str) or value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        if math.isnan(value):
            return {"__float__": "nan"}
        return {"__float__": "inf" if value > 0 else "-inf"}
    if isinstance(value, datetime):
        try:
            return utc_timestamp(value)
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from None
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": bytes(value).hex()}

    dump = None if isinstance(value, type) else getattr(value, "model_dump", None)
    is_container = isinstance(value, (Mapping, list, tuple, set, frozenset))
    if not is_container and not callable(dump):
        raise TypeError(
            f"{where}: cannot serialise {type(value).__name__}; supported types are None, bool,"
            " int, float, str, list, tuple, dict, set, frozenset, Path, datetime, Decimal, bytes"
            " and objects with model_dump()"
        )

    identity = id(value)
    if identity in active:
        raise ValueError(f"{where}: circular reference")
    active.add(identity)
    try:
        if isinstance(value, Mapping):
            for key in value:
                if not isinstance(key, str):
                    raise TypeError(
                        f"{where}: mapping key {key!r} is a {type(key).__name__}; keys must be str"
                    )
            return {key: _convert(value[key], f"{where}.{key}", active) for key in sorted(value)}
        if isinstance(value, (list, tuple)):
            return [_convert(item, f"{where}[{index}]", active) for index, item in enumerate(value)]
        if isinstance(value, (set, frozenset)):
            items = [_convert(item, f"{where}{{}}", active) for item in value]
            return sorted(items, key=_order_key)
        return _convert(dump(), where, active)
    finally:
        active.discard(identity)


def to_jsonable(value: Any) -> Any:
    """Convert ``value`` to plain JSON types, or raise instead of guessing.

    Conversions:

    * ``None``, ``bool``, ``int``, ``str`` and finite ``float``: unchanged;
    * non-finite ``float``: ``{"__float__": "nan" | "inf" | "-inf"}`` (bare
      ``NaN`` is not valid JSON);
    * ``dict`` / mapping: keys must be ``str``; the result has sorted keys;
    * ``list``, ``tuple``: a list;
    * ``set``, ``frozenset``: a list of the converted elements, sorted
      (numbers before strings before lists before objects), so the output does
      not depend on hash order;
    * ``pathlib`` paths: ``str(path)``;
    * ``datetime``: :func:`utc_timestamp` (a naive datetime raises
      ``ValueError``);
    * ``decimal.Decimal``: ``str(value)``;
    * ``bytes``, ``bytearray``: ``{"__bytes__": "<hex>"}``;
    * any object with a ``model_dump()`` method (for example a pydantic model):
      the conversion of ``value.model_dump()``.

    Raises:
        TypeError: For any other type, or a non-string mapping key.  The
            message names the offending location.
        ValueError: For a naive datetime or a circular reference.
    """
    return _convert(value, "value", set())


# --------------------------------------------------------------------------- file primitives


class LockTimeoutError(TimeoutError):
    """An inter-process file lock could not be acquired within the timeout."""


def _acquire(fd: int, timeout: float, lock_path: str | os.PathLike[str]) -> None:
    if lock_descriptor(fd, blocking=False):
        return
    deadline = None if timeout < 0 else time.monotonic() + timeout
    delay = _FIRST_LOCK_DELAY
    while True:
        if deadline is None:
            time.sleep(delay)
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LockTimeoutError(
                    f"could not lock {os.fspath(lock_path)!r} within {timeout} s"
                    " (another process is holding it)"
                )
            time.sleep(min(delay, remaining))
        if lock_descriptor(fd, blocking=False):
            return
        delay = min(delay * 2, _MAX_LOCK_DELAY)


@contextlib.contextmanager
def file_lock(lock_path: str | os.PathLike[str], timeout: float = -1.0) -> Iterator[None]:
    """Hold an exclusive inter-process lock on ``lock_path`` for the ``with`` body.

    The lock file is created if missing and is never deleted.  The lock
    excludes other processes and other threads of this process.  It is released
    on exit from the block and, by the kernel, if the process dies.  It is not
    re-entrant: taking it twice in one thread waits for the timeout.  Waiters
    poll (about once a millisecond) rather than queue, so the lock is not
    strictly fair; keep the time it is held short.

    Args:
        lock_path: The lock file (conventionally ``<data file>.lock``).
        timeout: Seconds to wait; a negative value waits for ever.

    Raises:
        LockTimeoutError: If the lock is still held elsewhere after ``timeout``.
    """
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o666)
    try:
        _acquire(fd, timeout, lock_path)
        try:
            yield
        finally:
            unlock_descriptor(fd)
    finally:
        os.close(fd)


def write_all(fd: int, data: bytes) -> None:
    """Write all of ``data`` to ``fd``; normally this is exactly one ``write`` call.

    The loop only runs again if the operating system accepted part of the data.
    """
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def fsync_directory(directory: str | os.PathLike[str]) -> None:
    """Flush a directory entry to disk so that a newly created file survives a crash.

    Does nothing on platforms or file systems that cannot sync a directory.
    """
    if os.name != "posix":  # pragma: no cover - Windows has no directory fsync
        return
    fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    except OSError as exc:  # pragma: no cover - depends on the file system
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EROFS):
            raise
    finally:
        os.close(fd)


def read_tail_locked(
    path: str | os.PathLike[str], offset: int, lock_timeout: float = 60.0
) -> bytes | None:
    """Return the bytes of ``path`` from ``offset`` on, read while holding its writers' lock.

    A reader that takes no lock can catch an append-only file in the middle of
    a write, or of the removal of a torn line.  The bytes returned here cannot
    be such an intermediate state, because every writer holds the same lock
    (``<path>.lock``).  The lock is released before returning.

    Returns ``None`` if the lock file cannot be opened (for example on a
    read-only file system) or the file cannot be read; the caller then has to
    make do with what it saw without the lock.

    Raises:
        LockTimeoutError: If the lock stays busy for ``lock_timeout`` seconds.
    """
    target = Path(path)
    try:
        with (
            file_lock(target.with_name(target.name + ".lock"), lock_timeout),
            target.open("rb") as handle,
        ):
            handle.seek(offset)
            return handle.read()
    except LockTimeoutError:
        raise
    except OSError:
        return None


def _read_exactly(fd: int, count: int) -> bytes:
    chunks: list[bytes] = []
    while count > 0:
        chunk = os.read(fd, count)
        if not chunk:
            break
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


def _drop_torn_tail(fd: int) -> tuple[int, str]:
    """Remove an unterminated final line from the file open on ``fd``.

    Returns the number of bytes removed (0 if the file ends with a newline or
    is empty) and a printable preview of them.  The caller must hold the
    writers' lock, which proves no write is in progress: an unterminated tail
    can then only be the remains of a writer that died.
    """
    size = os.fstat(fd).st_size
    if size == 0:
        return 0, ""
    os.lseek(fd, size - 1, os.SEEK_SET)
    if os.read(fd, 1) == b"\n":
        return 0, ""
    # Find the end of the last committed line by scanning backwards.
    position = size
    keep = 0
    while position > 0:
        start = max(0, position - _SCAN_BYTES)
        os.lseek(fd, start, os.SEEK_SET)
        newline = _read_exactly(fd, position - start).rfind(b"\n")
        if newline >= 0:
            keep = start + newline + 1
            break
        position = start
    os.lseek(fd, keep, os.SEEK_SET)
    preview = _read_exactly(fd, min(size - keep, _PREVIEW_BYTES))
    os.ftruncate(fd, keep)
    return size - keep, preview.decode("ascii", "backslashreplace")


# --------------------------------------------------------------------------- the event log


class EventLogCorruptError(ValueError):
    """A committed line of an event log is not a JSON object.

    Attributes:
        path: The log file.
        line: 1-based number of the offending line.
    """

    def __init__(self, path: str | os.PathLike[str], line: int, reason: str) -> None:
        super().__init__(f"{os.fspath(path)}: line {line}: {reason}")
        self.path = Path(path)
        self.line = line
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.path, self.line, self.reason))


class EventLog:
    """Append structured events to a JSON-lines file.

    Args:
        path: The log file.  Its parent directory is created if needed; the
            lock file ``<path>.lock`` is created next to it.
        run_id: Recorded verbatim in every event (``None`` becomes ``null``).
            Give every process of one run the same value.
        fsync: If true, each event is flushed to stable storage before
            :meth:`emit` returns.  If false, an event survives the death of the
            process but can be lost if the machine loses power.
        lock_timeout: Seconds to wait for the inter-process lock (negative:
            for ever).
        clock: Source of the current time, for tests; must return an aware
            ``datetime``.

    See the module docstring for the guarantees.  Instances are thread-safe.
    ``seq`` counts the events emitted by one instance in one process, starting
    at 0; after a ``fork`` the child's copy starts again at 0 under its own
    ``pid``.  Use one instance per file per process so that ``(pid, seq)``
    identifies an event.  Do not call :meth:`emit` from a signal handler.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        run_id: str | None = None,
        fsync: bool = False,
        *,
        lock_timeout: float = 60.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if run_id is not None and not isinstance(run_id, str):
            raise TypeError(f"run_id must be a str or None, not {type(run_id).__name__}")
        self._configure(Path(path), run_id, bool(fsync), float(lock_timeout), clock)

    def _configure(
        self,
        path: Path,
        run_id: str | None,
        fsync: bool,
        lock_timeout: float,
        clock: Callable[[], datetime] | None,
    ) -> None:
        self._path = path
        self._lock_path = path.with_name(path.name + ".lock")
        self._run_id = run_id
        self._fsync = fsync
        self._lock_timeout = lock_timeout
        self._clock = clock
        self._mutex = threading.Lock()
        self._pid = os.getpid()
        self._seq = 0
        path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        """The log file."""
        return self._path

    @property
    def run_id(self) -> str | None:
        """The run id recorded in every event."""
        return self._run_id

    def __repr__(self) -> str:
        return f"EventLog({str(self._path)!r}, run_id={self._run_id!r}, fsync={self._fsync})"

    def __getstate__(self) -> dict[str, Any]:
        # Only the configuration travels; a copy or an unpickled instance counts from seq 0.
        return {
            "path": self._path,
            "run_id": self._run_id,
            "fsync": self._fsync,
            "lock_timeout": self._lock_timeout,
            "clock": self._clock,
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._configure(
            state["path"],
            state["run_id"],
            state["fsync"],
            state["lock_timeout"],
            state["clock"],
        )

    def _line(self, event: str, seq: int, fields: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
        record = {
            "ts": utc_timestamp(self._clock() if self._clock is not None else None),
            "event": event,
            "run_id": self._run_id,
            "pid": self._pid,
            "seq": seq,
            "fields": fields,
        }
        text = json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        return record, text.encode("ascii") + b"\n"

    def emit(self, event: str, /, **fields: Any) -> dict[str, Any]:
        """Append one event and return the record that was written.

        ``fields`` are converted with :func:`to_jsonable` before anything is
        written, so a ``TypeError`` leaves the log untouched.  Any field name is
        allowed, including ``event`` and ``ts``.

        Raises:
            TypeError: If ``event`` is not a string or a field has an
                unsupported type.
            ValueError: If ``event`` is empty or a field holds a naive datetime.
            LockTimeoutError: If the inter-process lock stays busy.
            OSError: If the file cannot be written.
        """
        if not isinstance(event, str):
            raise TypeError(f"event name must be a str, not {type(event).__name__}")
        if not event:
            raise ValueError("event name must not be empty")
        converted = _convert(fields, "fields", set())

        pid = os.getpid()
        if pid != self._pid:
            # This object was copied into a child process by fork(): start a fresh sequence.
            self._mutex = threading.Lock()
            self._pid = pid
            self._seq = 0

        with self._mutex, file_lock(self._lock_path, self._lock_timeout):
            flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | _O_BINARY
            fd = os.open(self._path, flags, 0o666)
            try:
                dropped, preview = _drop_torn_tail(fd)
                created = self._fsync and os.fstat(fd).st_size == 0
                seq = self._seq
                payload = b""
                if dropped:
                    _, marker = self._line(
                        TORN_TAIL_EVENT,
                        seq,
                        {"dropped_bytes": dropped, "dropped_preview": preview},
                    )
                    payload += marker
                    seq += 1
                record, line = self._line(event, seq, converted)
                write_all(fd, payload + line)
                self._seq = seq + 1
                if self._fsync:
                    os.fsync(fd)
                    if created:
                        fsync_directory(self._path.parent)
            finally:
                os.close(fd)
        return record


_TORN_LINE: Final = "final line is not newline-terminated (torn write)"


def _split_lines(data: bytes) -> list[bytes]:
    """Split after every ``\\n`` and nowhere else (``bytes.splitlines`` also splits at ``\\r``)."""
    pieces = data.split(b"\n")
    last = pieces.pop()
    lines = [piece + b"\n" for piece in pieces]
    if last:
        lines.append(last)
    return lines


def _parse_event_line(raw: bytes, strict: bool) -> tuple[dict[str, Any] | None, str | None]:
    """Return ``(record, None)``, ``(None, problem)``, or ``(None, None)`` to stop quietly."""
    if not raw.endswith(b"\n"):
        return None, (_TORN_LINE if strict else None)
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        return None, f"not valid JSON ({exc})"
    if not isinstance(record, dict):
        return None, f"expected a JSON object, found {type(record).__name__}"
    return record, None


def read_events(
    path: str | os.PathLike[str], strict: bool = False, *, lock_timeout: float = 60.0
) -> Iterator[dict[str, Any]]:
    """Yield the records of an event log in file order.

    A final line without a terminating newline is a torn write (or a write in
    progress) and is skipped, unless ``strict`` is true, in which case it
    raises.  Every newline-terminated line must be a JSON object; anything else
    is corruption and raises in both modes, wherever it is in the file.

    Reading takes no lock, so it never delays writers.  Before an error is
    raised, the rest of the file is read once more while holding the writers'
    lock (waiting up to ``lock_timeout`` seconds), so a line that another
    process is in the middle of writing is not reported: once it is complete it
    is simply yielded.

    This is a generator: the file is opened, and errors are raised, when it is
    iterated.

    Raises:
        FileNotFoundError: If the log does not exist.
        EventLogCorruptError: For a committed line that is not a JSON object,
            or (``strict`` only) a torn final line.
        LockTimeoutError: If an error could not be confirmed because the
            writers' lock stayed busy.
    """
    offset = 0
    number = 0
    problem: str | None = None
    with Path(path).open("rb") as handle:
        for raw in handle:
            record, problem = _parse_event_line(raw, strict)
            if record is None:
                break
            offset += len(raw)
            number += 1
            yield record
    if problem is None:
        return
    # Something looks wrong at ``offset``.  Decide with a view no writer can be changing.
    stable = read_tail_locked(path, offset, lock_timeout)
    if stable is None:
        raise EventLogCorruptError(path, number + 1, problem)
    for raw in _split_lines(stable):
        record, problem = _parse_event_line(raw, strict)
        if record is None:
            if problem is not None:
                raise EventLogCorruptError(path, number + 1, problem)
            return
        number += 1
        yield record
