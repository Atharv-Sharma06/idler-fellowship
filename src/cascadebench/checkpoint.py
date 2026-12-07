"""A crash-safe journal of work units, so that an interrupted experiment can resume.

An experiment is a set of :class:`WorkUnit` objects (for example one trial of
one agent on one task).  A :class:`RunJournal` records, in an append-only file,
which units exist and what happened to each.  After a crash, a power cut or a
``kill -9`` the journal is replayed and the run continues: finished units are
not repeated and the unit that was in flight is run again.

States and transitions
----------------------
::

    PENDING --claim--> RUNNING --complete--> DONE
                          |
                          +------fail------> FAILED --claim (if retryable)--> RUNNING

``attempts`` counts the claims of a unit, so it is the 1-based number of the
latest attempt.

Sessions and resuming
---------------------
A *session* is one invocation of the experiment runner.  Every process that
cooperates in the same invocation must use the **same** ``session_id``, and
every new invocation must use a **new** one (:func:`new_session_id`).

* A unit that is ``RUNNING`` under a different session is *interrupted*: the
  session that claimed it is gone.  It is runnable again, and claiming it
  starts the next attempt (``attempts`` goes up by one).
* Sessions take over in the order of their first claim.  Once a newer session
  has claimed anything, an older session is *superseded*: it may still record
  the outcome of units it holds, but it can no longer claim, and it loses any
  unit the newer session has re-claimed (:class:`StaleClaimError`).  A leftover
  worker of a killed run therefore cannot fight the run that replaced it.
* A worker that dies while its session lives on leaves its unit ``RUNNING``.
  The runner should then call ``fail(unit_id, "worker died", retryable=True)``;
  any process of the same session may do so.

File format and guarantees
--------------------------
The journal is JSON lines.  Every record carries a line number ``seq``, a UTC
timestamp and a checksum::

    {"seq":0,"ts":"...","type":"journal","format":1,"sum":"<16 hex>"}
    {"seq":1,"ts":"...","type":"plan","plan_hash":"...","session":"...","sum":"..."}
    {"seq":2,"ts":"...","type":"unit","unit_id":"...","payload":{...},"sum":"..."}
    {"seq":3,"ts":"...","type":"session","session":"...","pid":123,"sum":"..."}
    {"seq":4,"ts":"...","type":"claim","unit_id":"...","session":"...","attempt":1,...}
    {"seq":5,"ts":"...","type":"done","unit_id":"...","session":"...","attempt":1,"result":...}

``sum`` is the first 16 hex digits of the SHA-256 of the line without its
``,"sum":"..."`` member.

* **Atomic, serialised transitions.**  Every transition is validated and
  appended while holding an exclusive inter-process lock (``<journal>.lock``),
  after reading everything other processes have appended.  Two processes can
  never both claim the same unit.
* **Durable.**  Each transition is written with one ``write`` and ``fsync``-ed
  before the call returns (unless ``fsync=False`` was requested).
* **Committed means newline-terminated.**  A line without its newline is a torn
  write: replay ignores it, and the next writer removes it under the lock and
  leaves a ``repair`` record saying how many bytes it dropped.
* **Corruption is never skipped.**  A committed line that fails its checksum,
  is out of sequence, or describes an impossible transition raises
  :class:`JournalCorruptError` naming the line.  This covers edited, deleted,
  duplicated and reordered lines.
* **Reading needs no lock and raises no false alarms.**  Queries and replay
  read without the lock and so never wait for writers.  Before corruption (or,
  in strict mode, a torn line) is reported, the file is examined again with
  the lock held, so a write or a repair that is in progress is never mistaken
  for damage.
* **The state is a function of the file.**  The in-memory state of a
  :class:`RunJournal` is always the result of replaying exactly the committed
  lines, and :func:`replay_journal` computes the same state without a journal
  object.
* **Exactly one completion.**  A unit has at most one ``done`` record.
  Completing a ``DONE`` unit again with an identical result is a no-op; with a
  different result it raises :class:`ResultConflictError`.  (The *work* of an
  interrupted unit may run twice; its completion is recorded once.)

Results are stored inside the journal, so keep them small: a summary and the
paths of any large outputs.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import secrets
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from cascadebench.eventlog import (
    file_lock,
    fsync_directory,
    read_tail_locked,
    to_jsonable,
    utc_timestamp,
    write_all,
)
from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = [
    "FORMAT_VERSION",
    "Claim",
    "InvalidTransitionError",
    "JournalCorruptError",
    "JournalError",
    "JournalState",
    "PlanMismatchError",
    "ResultConflictError",
    "RunJournal",
    "SessionSupersededError",
    "StaleClaimError",
    "UnitRecord",
    "UnitState",
    "UnknownUnitError",
    "WorkUnit",
    "new_session_id",
    "read_journal",
    "replay_journal",
]

#: Version of the journal file format written and understood by this module.
FORMAT_VERSION: Final = 1

_O_BINARY: Final = getattr(os, "O_BINARY", 0)
_SUM_PREFIX: Final = b',"sum":"'
_SUM_SUFFIX: Final = b'"}'
_SUM_HEX: Final = 16
_TRAILER: Final = len(_SUM_PREFIX) + _SUM_HEX + len(_SUM_SUFFIX)
_PREVIEW_BYTES: Final = 256
_MISSING: Final = object()
_TORN_LINE: Final = "final line is not newline-terminated (torn write)"


# --------------------------------------------------------------------------- public data types


class UnitState(StrEnum):
    """Life-cycle state of a work unit."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, eq=False, slots=True)
class WorkUnit:
    """One resumable piece of work, identified by the content of its payload.

    ``unit_id`` is the hex SHA-256 of ``canonical_json(payload)``, so the same
    payload always has the same id, on any machine, and two units are equal
    exactly when their payloads are.  Put everything that distinguishes the
    unit into the payload (task, agent, seed, trial index, ...): two identical
    payloads are one unit.

    The payload must be a canonical-JSON value (see
    :func:`cascadebench.hashing.canonical_json`); the unit keeps its own
    normalised copy, so later changes to the object passed in have no effect.
    Treat ``payload`` as read-only.
    """

    payload: Any
    unit_id: str = field(init=False)

    def __post_init__(self) -> None:
        encoded = canonical_json(self.payload)
        object.__setattr__(self, "payload", json.loads(encoded))
        object.__setattr__(self, "unit_id", sha256_bytes(encoded))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, WorkUnit):
            return NotImplemented
        return self.unit_id == other.unit_id

    def __hash__(self) -> int:
        return hash(self.unit_id)


@dataclass(frozen=True, slots=True)
class Claim:
    """A successful claim: the unit to run and the 1-based number of this attempt."""

    unit: WorkUnit
    attempt: int

    @property
    def unit_id(self) -> str:
        """Id of the claimed unit."""
        return self.unit.unit_id

    @property
    def payload(self) -> Any:
        """Payload of the claimed unit."""
        return self.unit.payload


@dataclass(frozen=True, slots=True)
class UnitRecord:
    """The replayed state of one unit.

    Attributes:
        unit: The work unit.
        state: Its current state.
        attempts: Number of times it has been claimed.
        session: Session of the latest claim (``None`` if never claimed).
        result: The recorded result, in its JSON form (``DONE`` only).
        error: The recorded error message (``FAILED`` only).
        retryable: Whether the failure may be retried (``FAILED`` only).
        pid: Process id recorded with the latest claim (``None`` if never
            claimed).  The journal does not use it; a runner can, to notice
            that the worker holding a ``RUNNING`` unit has died.
    """

    unit: WorkUnit
    state: UnitState
    attempts: int
    session: str | None
    result: Any = None
    error: str | None = None
    retryable: bool | None = None
    pid: int | None = None

    @property
    def unit_id(self) -> str:
        """Id of the unit."""
        return self.unit.unit_id


def _is_runnable(entry: Any, viewer: str | None, max_attempts: int) -> bool:
    if entry.state is UnitState.PENDING:
        return True
    if entry.state is UnitState.FAILED:
        return entry.retryable is True and entry.attempts < max_attempts
    if entry.state is UnitState.RUNNING:
        return entry.session != viewer
    return False


def _check_max_attempts(max_attempts: Any) -> None:
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
        raise TypeError(f"max_attempts must be an int, not {type(max_attempts).__name__}")
    if max_attempts < 1:
        raise ValueError(f"max_attempts must be at least 1, got {max_attempts}")


@dataclass(frozen=True, slots=True)
class JournalState:
    """An immutable snapshot of a journal.

    Attributes:
        plan_hash: The plan hash most recently registered, or ``None``.
        units: Every registered unit, keyed by id, in registration order.
        sessions: Session ids in take-over order; the last one is active.
        records: Number of committed journal lines the snapshot reflects.

    Methods that depend on a point of view take a ``session``: a unit that is
    ``RUNNING`` under any *other* session is interrupted.  ``None`` means the
    active session, which is what an outside observer should use.

    ``units`` is a read-only view of a private copy; snapshots can be compared,
    copied and pickled.
    """

    plan_hash: str | None
    units: Mapping[str, UnitRecord]
    sessions: tuple[str, ...]
    records: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "units", MappingProxyType(dict(self.units)))
        object.__setattr__(self, "sessions", tuple(self.sessions))

    def __reduce__(self) -> tuple[Any, ...]:
        # A mapping proxy cannot be pickled; rebuild from a plain dict instead.
        return (type(self), (self.plan_hash, dict(self.units), self.sessions, self.records))

    @property
    def active_session(self) -> str | None:
        """The session that claimed most recently for the first time, if any."""
        return self.sessions[-1] if self.sessions else None

    @property
    def all_done(self) -> bool:
        """Whether every registered unit is ``DONE`` (true for an empty journal)."""
        return all(record.state is UnitState.DONE for record in self.units.values())

    def counts(self) -> dict[UnitState, int]:
        """Return the number of units in each state (every state is present)."""
        totals = dict.fromkeys(UnitState, 0)
        for record in self.units.values():
            totals[record.state] += 1
        return totals

    def _viewer(self, session: str | None) -> str | None:
        return self.active_session if session is None else session

    def is_interrupted(self, unit_id: str, session: str | None = None) -> bool:
        """Whether the unit is ``RUNNING`` under a session other than ``session``."""
        record = self.units[unit_id]
        return record.state is UnitState.RUNNING and record.session != self._viewer(session)

    def interrupted(self, session: str | None = None) -> list[WorkUnit]:
        """Return the interrupted units, in registration order."""
        viewer = self._viewer(session)
        return [
            record.unit
            for record in self.units.values()
            if record.state is UnitState.RUNNING and record.session != viewer
        ]

    def runnable(self, max_attempts: int, session: str | None = None) -> list[WorkUnit]:
        """Return the units that may be claimed; see :meth:`RunJournal.runnable`."""
        _check_max_attempts(max_attempts)
        viewer = self._viewer(session)
        picked = [
            record for record in self.units.values() if _is_runnable(record, viewer, max_attempts)
        ]
        picked.sort(key=lambda record: record.attempts)
        return [record.unit for record in picked]


# --------------------------------------------------------------------------- exceptions


class JournalError(Exception):
    """Base class of all journal errors."""


class JournalCorruptError(JournalError):
    """A committed journal line is damaged, altered or impossible.

    Attributes:
        path: The journal file.
        line: 1-based number of the offending line (0 if the file as a whole
            is at fault, for example because it shrank).
        reason: What is wrong with it.
    """

    def __init__(self, path: str | os.PathLike[str], line: int, reason: str) -> None:
        where = f"line {line}: " if line else ""
        super().__init__(f"{os.fspath(path)}: {where}{reason}")
        self.path = Path(path)
        self.line = line
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.path, self.line, self.reason))


class PlanMismatchError(JournalError):
    """``register`` was called with a plan hash that differs from the journal's."""

    def __init__(self, existing: str, requested: str) -> None:
        super().__init__(
            f"the journal belongs to plan {existing!r} but plan {requested!r} was registered;"
            " pass extend=True to add units from a changed plan, or start a new journal"
        )
        self.existing = existing
        self.requested = requested

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.existing, self.requested))


class UnknownUnitError(JournalError, LookupError):
    """The unit id is not registered in the journal."""


class InvalidTransitionError(JournalError):
    """The requested transition is not allowed from the unit's current state.

    Attributes:
        unit_id: The unit concerned.
        state: Its state when the transition was refused.
    """

    def __init__(self, unit_id: str, state: UnitState, message: str) -> None:
        super().__init__(f"unit {unit_id[:12]} is {state.value}: {message}")
        self.unit_id = unit_id
        self.state = state
        self.message = message

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.unit_id, self.state, self.message))


class StaleClaimError(InvalidTransitionError):
    """The unit is running, but under a different session than the caller's."""


class ResultConflictError(JournalError):
    """A unit that is already ``DONE`` was completed again with a different result."""


class SessionSupersededError(JournalError):
    """A newer session has taken over the journal; this session must stop claiming."""


class _RejectedLineError(Exception):
    """Internal: why a journal line cannot be accepted."""


# --------------------------------------------------------------------------- line format


def _encode_line(record: Mapping[str, Any]) -> bytes:
    """Serialise one record as a checksummed, newline-terminated ASCII line."""
    body = json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
        "ascii"
    )
    checksum = hashlib.sha256(body).hexdigest()[:_SUM_HEX].encode("ascii")
    return body[:-1] + _SUM_PREFIX + checksum + _SUM_SUFFIX + b"\n"


def _decode_line(raw: bytes) -> dict[str, Any]:
    """Verify the checksum of one line (without its newline) and parse it."""
    start = len(raw) - _TRAILER
    if start < 2 or not raw.endswith(_SUM_SUFFIX) or not raw.startswith(_SUM_PREFIX, start):
        raise _RejectedLineError("the line does not end with a checksum")
    body = raw[:start] + b"}"
    stored = raw[start + len(_SUM_PREFIX) : -len(_SUM_SUFFIX)]
    if stored != hashlib.sha256(body).hexdigest()[:_SUM_HEX].encode("ascii"):
        raise _RejectedLineError("checksum mismatch (the line was altered or damaged)")
    try:
        record = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise _RejectedLineError(f"not valid JSON ({exc})") from exc
    if not isinstance(record, dict):  # pragma: no cover - JSON that ends in "}" is an object
        raise _RejectedLineError("not a JSON object")
    return record


def _field(record: Mapping[str, Any], name: str, kind: type) -> Any:
    value = record.get(name, _MISSING)
    if kind is bool:
        valid = isinstance(value, bool)
    else:
        valid = isinstance(value, kind) and not isinstance(value, bool)
    if not valid:
        raise _RejectedLineError(
            f"{record.get('type')!r} record needs a {kind.__name__} field {name!r}"
        )
    return value


def _same_json(left: Any, right: Any) -> bool:
    """Whether two JSON values are identical, including int/float and bool/int distinctions."""

    def encode(value: Any) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    return encode(left) == encode(right)


# --------------------------------------------------------------------------- replay model


@dataclass(slots=True)
class _Slot:
    unit: WorkUnit
    state: UnitState = UnitState.PENDING
    attempts: int = 0
    session: str | None = None
    result: Any = None
    error: str | None = None
    retryable: bool | None = None
    pid: int | None = None
    index: int = 0  # position in registration order

    def record(self) -> UnitRecord:
        """Return an immutable copy for callers (the result is copied, never shared)."""
        return UnitRecord(
            unit=self.unit,
            state=self.state,
            attempts=self.attempts,
            session=self.session,
            result=copy.deepcopy(self.result),
            error=self.error,
            retryable=self.retryable,
            pid=self.pid,
        )


class _Model:
    """The journal state machine: validates each committed record, then applies it."""

    def __init__(self) -> None:
        self.records = 0
        self.plan_hash: str | None = None
        self.units: dict[str, _Slot] = {}
        self.sessions: list[str] = []
        self.known_sessions: set[str] = set()
        # Two indexes keep choosing the next unit cheap however large the journal is:
        # ``pending`` holds the units never claimed, in registration order (an OrderedDict,
        # because its first entry must stay cheap to find while entries are removed), and
        # ``open`` holds the claimed units that are not finished for good (running, or failed
        # with a retryable error), which is a small set.
        self.pending: OrderedDict[str, _Slot] = OrderedDict()
        self.open: dict[str, _Slot] = {}

    @property
    def active_session(self) -> str | None:
        return self.sessions[-1] if self.sessions else None

    def is_superseded(self, session: str) -> bool:
        return session in self.known_sessions and self.sessions[-1] != session

    def _reclaimable(self, max_attempts: int, viewer: str) -> list[_Slot]:
        """Claimed units that may be claimed again, by attempts and then registration order."""
        picked = [slot for slot in self.open.values() if _is_runnable(slot, viewer, max_attempts)]
        picked.sort(key=lambda slot: (slot.attempts, slot.index))
        return picked

    def runnable(self, max_attempts: int, viewer: str) -> list[_Slot]:
        """Every runnable unit: fewest attempts first, registration order within equal attempts."""
        return [*self.pending.values(), *self._reclaimable(max_attempts, viewer)]

    def next_runnable(self, max_attempts: int, viewer: str) -> _Slot | None:
        """The first element of :meth:`runnable`, without building the whole list."""
        for slot in self.pending.values():
            return slot
        reclaimable = self._reclaimable(max_attempts, viewer)
        return reclaimable[0] if reclaimable else None

    def snapshot(self) -> JournalState:
        return JournalState(
            plan_hash=self.plan_hash,
            units={unit_id: slot.record() for unit_id, slot in self.units.items()},
            sessions=tuple(self.sessions),
            records=self.records,
        )

    def _slot(self, record: Mapping[str, Any]) -> _Slot:
        unit_id = _field(record, "unit_id", str)
        slot = self.units.get(unit_id)
        if slot is None:
            raise _RejectedLineError(f"{record.get('type')!r} record for unknown unit {unit_id}")
        return slot

    def _running_slot(self, record: Mapping[str, Any]) -> _Slot:
        slot = self._slot(record)
        session = _field(record, "session", str)
        attempt = _field(record, "attempt", int)
        if (
            slot.state is not UnitState.RUNNING
            or slot.session != session
            or slot.attempts != attempt
        ):
            raise _RejectedLineError(
                f"{record.get('type')!r} record for attempt {attempt} by session {session!r}, but"
                f" the unit is {slot.state.value} (attempt {slot.attempts}, session"
                f" {slot.session!r})"
            )
        return slot

    def apply(self, record: Mapping[str, Any]) -> None:
        """Validate ``record`` against the current state and apply it.

        Raises ``_RejectedLineError`` and leaves the state unchanged if the record cannot
        legally follow the records applied so far.
        """
        seq = record.get("seq")
        if isinstance(seq, bool) or seq != self.records:
            raise _RejectedLineError(
                f"expected seq {self.records}, found {seq!r} (a line is missing, duplicated or"
                " out of order)"
            )
        kind = record.get("type")
        if self.records == 0:
            if kind != "journal":
                raise _RejectedLineError("the first record is not a journal header")
            if record.get("format") != FORMAT_VERSION:
                raise _RejectedLineError(
                    f"unsupported journal format {record.get('format')!r}"
                    f" (this code reads format {FORMAT_VERSION})"
                )
        elif kind == "plan":
            self.plan_hash = _field(record, "plan_hash", str)
        elif kind == "unit":
            unit_id = _field(record, "unit_id", str)
            if "payload" not in record:
                raise _RejectedLineError("'unit' record has no payload")
            if unit_id in self.units:
                raise _RejectedLineError(f"unit {unit_id} is registered twice")
            try:
                unit = WorkUnit(record["payload"])
            except (TypeError, ValueError) as exc:
                raise _RejectedLineError(f"unit payload is not canonical JSON ({exc})") from exc
            if unit.unit_id != unit_id:
                raise _RejectedLineError(f"unit id {unit_id} does not match its payload")
            slot = _Slot(unit, index=len(self.units))
            self.units[unit_id] = slot
            self.pending[unit_id] = slot
        elif kind == "session":
            session = _field(record, "session", str)
            if session in self.known_sessions:
                raise _RejectedLineError(f"session {session!r} starts twice")
            self.sessions.append(session)
            self.known_sessions.add(session)
        elif kind == "claim":
            slot = self._slot(record)
            session = _field(record, "session", str)
            attempt = _field(record, "attempt", int)
            if session != self.active_session:
                raise _RejectedLineError(
                    f"claim by session {session!r}, which is not the active session"
                )
            if attempt != slot.attempts + 1:
                raise _RejectedLineError(
                    f"claim has attempt {attempt}, expected {slot.attempts + 1}"
                )
            if not _is_claimable(slot, session):
                raise _RejectedLineError(f"claim of a unit that is {slot.state.value}")
            pid = record.get("pid")
            slot.state = UnitState.RUNNING
            slot.session = session
            slot.attempts = attempt
            slot.error = None
            slot.retryable = None
            slot.pid = pid if isinstance(pid, int) and not isinstance(pid, bool) else None
            self.pending.pop(slot.unit.unit_id, None)
            self.open[slot.unit.unit_id] = slot
        elif kind == "done":
            if "result" not in record:
                raise _RejectedLineError("'done' record has no result")
            slot = self._running_slot(record)
            slot.state = UnitState.DONE
            slot.result = record["result"]
            del self.open[slot.unit.unit_id]
        elif kind == "fail":
            error = _field(record, "error", str)
            retryable = _field(record, "retryable", bool)
            slot = self._running_slot(record)
            slot.state = UnitState.FAILED
            slot.error = error
            slot.retryable = retryable
            if not retryable:
                del self.open[slot.unit.unit_id]
        elif kind == "repair":
            pass
        elif kind == "journal":
            raise _RejectedLineError("a second journal header")
        else:
            raise _RejectedLineError(f"unknown record type {kind!r}")
        self.records += 1


def _is_claimable(slot: _Slot, session: str) -> bool:
    """Whether ``session`` may claim the unit: pending, retryable failure, or interrupted."""
    if slot.state is UnitState.PENDING:
        return True
    if slot.state is UnitState.FAILED:
        return slot.retryable is True
    if slot.state is UnitState.RUNNING:
        return slot.session != session
    return False


def _consume(model: _Model, raw: bytes, strict: bool) -> tuple[dict[str, Any] | None, str | None]:
    """Apply one line of the file to ``model``.

    Returns ``(record, None)`` on success, ``(None, problem)`` for a line that has to be
    reported, and ``(None, None)`` for an unterminated final line that is tolerated.  The
    model is unchanged unless the line was applied.
    """
    if not raw.endswith(b"\n"):
        return None, (_TORN_LINE if strict else None)
    try:
        record = _decode_line(raw[:-1])
        model.apply(record)
    except _RejectedLineError as exc:
        return None, str(exc)
    return record, None


def _replay(
    path: Path, model: _Model, *, strict: bool, lock_timeout: float
) -> Iterator[dict[str, Any]]:
    offset = 0
    problem: str | None = None
    with path.open("rb") as handle:
        for raw in handle:
            record, problem = _consume(model, raw, strict)
            if record is None:
                break
            offset += len(raw)
            yield record
    if problem is None:
        return
    # A reader without the lock can catch the file in the middle of a write or of a repair.
    # Only what is seen while holding the writers' lock is a final verdict.
    stable = read_tail_locked(path, offset, lock_timeout)
    if stable is None:
        raise JournalCorruptError(path, model.records + 1, problem)
    head, newline, tail = stable.rpartition(b"\n")
    lines = [piece + b"\n" for piece in head.split(b"\n")] if newline else []
    if tail:
        lines.append(tail)
    for raw in lines:
        record, problem = _consume(model, raw, strict)
        if record is None:
            if problem is not None:
                raise JournalCorruptError(path, model.records + 1, problem)
            return
        yield record


def read_journal(
    path: str | os.PathLike[str], *, strict: bool = False, lock_timeout: float = 60.0
) -> Iterator[dict[str, Any]]:
    """Yield the committed records of a journal, verified, in file order.

    Each record is checked exactly as during replay (checksum, sequence, legal
    transition).  A torn final line is skipped unless ``strict``.  Reading
    takes no lock; see :func:`replay_journal` for how errors are confirmed.
    This is a generator: errors are raised when it is iterated.

    Raises:
        FileNotFoundError: If the journal does not exist.
        JournalCorruptError: For a damaged, altered or impossible line.
        LockTimeoutError: If an error could not be confirmed (see
            :func:`replay_journal`).
    """
    yield from _replay(Path(path), _Model(), strict=strict, lock_timeout=lock_timeout)


def replay_journal(
    path: str | os.PathLike[str], *, strict: bool = False, lock_timeout: float = 60.0
) -> JournalState:
    """Return the state of the journal at ``path`` by replaying it.

    Safe to call while other processes write: the result reflects a prefix of
    the journal.  One torn final line is tolerated unless ``strict`` is true.

    Reading takes no lock.  Only when the file seems to contain something that
    must be reported is its remainder read again while holding the writers'
    lock (waiting up to ``lock_timeout`` seconds), so that a write or a repair
    in progress is never mistaken for corruption.

    Raises:
        FileNotFoundError: If the journal does not exist.
        JournalCorruptError: For a damaged, altered or impossible line, or
            (``strict`` only) a torn final line.
        LockTimeoutError: If an error could not be confirmed because the
            writers' lock stayed busy.
    """
    model = _Model()
    for _ in _replay(Path(path), model, strict=strict, lock_timeout=lock_timeout):
        pass
    return model.snapshot()


def new_session_id() -> str:
    """Return a fresh, unique session id (UTC start time, process id, random suffix)."""
    started = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{started}-{os.getpid()}-{secrets.token_hex(4)}"


# --------------------------------------------------------------------------- the journal


class RunJournal:
    """Record and resume the progress of a set of work units.

    Args:
        path: The journal file.  Its parent directory is created if needed;
            the file itself and the lock file ``<path>.lock`` next to it are
            created by the first write.
        session_id: Identifies this invocation of the runner.  All processes of
            one invocation share it; every new invocation needs a new one
            (:func:`new_session_id`).  Reusing an old id after a crash would
            make interrupted units look as if they were still being worked on.
        fsync: Flush every transition to stable storage before returning
            (default).  ``False`` trades durability across power loss for
            speed; transitions still survive the death of the process.
        lock_timeout: Seconds to wait for the inter-process lock (negative:
            for ever).

    An existing journal is replayed immediately, so a corrupt journal fails
    here.  See the module docstring for the guarantees.  Instances are
    thread-safe and may be used from several processes at once (one instance
    per process).  Methods block on disk I/O; call them through
    ``asyncio.to_thread`` from asynchronous code.

    Besides the errors listed for each method, every method can raise
    :class:`JournalCorruptError` (the file is damaged), and the methods that
    write can raise :class:`cascadebench.eventlog.LockTimeoutError` (another
    process kept the lock) and ``OSError`` (the disk refused the write).  A
    write that fails is not applied: the state changes only after the record
    is in the file.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        session_id: str,
        *,
        fsync: bool = True,
        lock_timeout: float = 120.0,
    ) -> None:
        if not isinstance(session_id, str):
            raise TypeError(f"session_id must be a str, not {type(session_id).__name__}")
        if not session_id:
            raise ValueError("session_id must not be empty")
        self._configure(Path(path), session_id, bool(fsync), float(lock_timeout))

    def _configure(self, path: Path, session_id: str, fsync: bool, lock_timeout: float) -> None:
        self._path = path
        self._lock_path = path.with_name(path.name + ".lock")
        self._session_id = session_id
        self._fsync = fsync
        self._lock_timeout = lock_timeout
        self._mutex = threading.RLock()
        self._pid = os.getpid()
        self._model = _Model()
        # Everything before ``_offset`` has been replayed; ``_anchor`` is the last line of it.
        self._offset = 0
        self._anchor = b""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._refresh()

    def __getstate__(self) -> dict[str, Any]:
        # Only the configuration travels; the state is replayed from the file on arrival.
        return {
            "path": self._path,
            "session_id": self._session_id,
            "fsync": self._fsync,
            "lock_timeout": self._lock_timeout,
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._configure(state["path"], state["session_id"], state["fsync"], state["lock_timeout"])

    def __repr__(self) -> str:
        return f"RunJournal({str(self._path)!r}, session_id={self._session_id!r})"

    @property
    def path(self) -> Path:
        """The journal file."""
        return self._path

    @property
    def session_id(self) -> str:
        """The session this object acts for."""
        return self._session_id

    # ------------------------------------------------------------------ reading the file

    def _ensure_process(self) -> None:
        pid = os.getpid()
        if pid != self._pid:
            # Copied into a child by fork(): the inherited lock may be held by a thread that
            # does not exist here.  The replayed state is still valid and is refreshed as usual.
            self._mutex = threading.RLock()
            self._pid = pid

    def _pull(self, fd: int) -> bytes:
        """Apply every committed line appended since the last call.

        Returns the unterminated bytes after the last newline (empty if none).
        """
        size = os.fstat(fd).st_size
        if size < self._offset:
            raise JournalCorruptError(
                self._path, 0, f"the journal shrank from at least {self._offset} to {size} bytes"
            )
        # Read from the start of the last line that was replayed, to make sure this is still
        # the file that was replayed: inode numbers can be reused, the last record cannot.
        os.lseek(fd, self._offset - len(self._anchor), os.SEEK_SET)
        chunks: list[bytes] = []
        while chunk := os.read(fd, 1 << 20):
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data.startswith(self._anchor):
            raise JournalCorruptError(
                self._path,
                0,
                "the journal was replaced or rewritten while it was in use: the records already"
                " replayed are no longer in the file",
            )
        head, newline, tail = data[len(self._anchor) :].rpartition(b"\n")
        if not newline:
            return tail
        for raw in head.split(b"\n"):
            try:
                self._model.apply(_decode_line(raw))
            except _RejectedLineError as exc:
                raise JournalCorruptError(self._path, self._model.records + 1, str(exc)) from None
            self._offset += len(raw) + 1
            self._anchor = raw + b"\n"
        return tail

    def _refresh(self) -> None:
        """Catch up with the file, normally without taking the inter-process lock."""
        try:
            self._refresh_unlocked()
        except JournalCorruptError:
            # A reader without the lock can catch the file in the middle of a write or of a
            # repair.  Only what is seen while holding the writers' lock is a final verdict.
            with file_lock(self._lock_path, self._lock_timeout):
                self._refresh_unlocked()

    def _refresh_unlocked(self) -> None:
        try:
            fd = os.open(self._path, os.O_RDONLY | _O_BINARY)
        except FileNotFoundError:
            if self._offset:
                raise JournalCorruptError(
                    self._path, 0, "the journal file disappeared while it was in use"
                ) from None
            return
        try:
            self._pull(fd)
        finally:
            os.close(fd)

    # ------------------------------------------------------------------ writing the file

    @contextlib.contextmanager
    def _locked(self) -> Iterator[int]:
        """Hold the inter-process lock with the state caught up; yield a descriptor to append to."""
        self._ensure_process()
        with self._mutex, file_lock(self._lock_path, self._lock_timeout):
            flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | _O_BINARY
            fd = os.open(self._path, flags, 0o666)
            try:
                tail = self._pull(fd)
                if tail:
                    # Every writer holds the lock we hold now, so no write is in progress: the
                    # unterminated tail is what a dead writer left behind.  It was never
                    # committed.  Remove it, and leave a record of having done so.
                    os.ftruncate(fd, self._offset)
                    self._append(
                        fd,
                        [
                            {
                                "type": "repair",
                                "dropped_bytes": len(tail),
                                "dropped_preview": tail[:_PREVIEW_BYTES].decode(
                                    "ascii", "backslashreplace"
                                ),
                            }
                        ],
                    )
                yield fd
            finally:
                os.close(fd)

    def _append(self, fd: int, bodies: list[dict[str, Any]]) -> None:
        """Commit ``bodies`` as consecutive records: one write, one fsync, then apply them."""
        staged = list(bodies)
        new_file = self._model.records == 0
        if new_file:
            staged.insert(0, {"type": "journal", "format": FORMAT_VERSION})
        stamp = utc_timestamp()
        lines = [
            _encode_line({"seq": self._model.records + index, "ts": stamp, **body})
            for index, body in enumerate(staged)
        ]
        write_all(fd, b"".join(lines))
        if self._fsync:
            os.fsync(fd)
            if new_file:
                fsync_directory(self._path.parent)
        # Apply exactly what was written, through the same code path replay uses, so that the
        # in-memory state cannot drift from the file.
        for line in lines:
            try:
                self._model.apply(_decode_line(line[:-1]))
            except _RejectedLineError as exc:  # pragma: no cover - would be a bug in this module
                raise JournalError(f"internal error: wrote an unreplayable record ({exc})") from exc
            self._offset += len(line)
            self._anchor = line

    # ------------------------------------------------------------------ checks

    def _require_unit(self, unit_id: str) -> _Slot:
        if not isinstance(unit_id, str):
            raise TypeError(f"unit_id must be a str, not {type(unit_id).__name__}")
        slot = self._model.units.get(unit_id)
        if slot is None:
            raise UnknownUnitError(f"unit {unit_id!r} is not registered in {self._path}")
        return slot

    def _require_current(self) -> None:
        if self._model.is_superseded(self._session_id):
            raise SessionSupersededError(
                f"session {self._session_id!r} was superseded by session"
                f" {self._model.active_session!r}; this process must stop claiming work"
            )

    def _require_claimable(self, slot: _Slot) -> None:
        unit_id = slot.unit.unit_id
        if slot.state is UnitState.DONE:
            raise InvalidTransitionError(unit_id, slot.state, "it is already complete")
        if slot.state is UnitState.RUNNING and slot.session == self._session_id:
            raise InvalidTransitionError(
                unit_id, slot.state, "it is already claimed by this session"
            )
        if slot.state is UnitState.FAILED and slot.retryable is not True:
            raise InvalidTransitionError(unit_id, slot.state, "its failure is not retryable")

    def _require_held(self, slot: _Slot, action: str) -> None:
        unit_id = slot.unit.unit_id
        if slot.state is not UnitState.RUNNING:
            raise InvalidTransitionError(
                unit_id, slot.state, f"cannot {action} a unit that is not running; claim it first"
            )
        if slot.session != self._session_id:
            raise StaleClaimError(
                unit_id,
                slot.state,
                f"it is claimed by session {slot.session!r} (attempt {slot.attempts}), not by"
                f" {self._session_id!r}; cannot {action} it",
            )

    def _claim(self, fd: int, slot: _Slot) -> Claim:
        bodies: list[dict[str, Any]] = []
        pid = os.getpid()
        if self._session_id not in self._model.known_sessions:
            bodies.append({"type": "session", "session": self._session_id, "pid": pid})
        attempt = slot.attempts + 1
        bodies.append(
            {
                "type": "claim",
                "unit_id": slot.unit.unit_id,
                "session": self._session_id,
                "attempt": attempt,
                "pid": pid,
            }
        )
        self._append(fd, bodies)
        return Claim(unit=slot.unit, attempt=attempt)

    # ------------------------------------------------------------------ public API

    def register(self, units: Iterable[WorkUnit], plan_hash: str, *, extend: bool = False) -> int:
        """Make sure every unit in ``units`` is registered; return how many were added.

        Idempotent: units that are already registered are left exactly as they
        are, so calling this again after a crash (even one in the middle of a
        registration) is safe and completes the registration.  Registration may
        be done in several calls with the same ``plan_hash``.

        Args:
            units: The work units of the plan.
            plan_hash: A digest identifying the experimental plan.  If the
                journal already belongs to a different plan the call is refused
                and nothing is written, unless ``extend`` is true.
            extend: Accept a changed plan: record the new ``plan_hash`` and add
                the units that are new.  Units registered earlier stay in the
                journal with their state.

        Raises:
            PlanMismatchError: Different ``plan_hash`` and ``extend`` is false.
            SessionSupersededError: A newer session has taken over.
            ValueError: ``units`` contains the same unit twice (identical
                payloads; usually a missing trial index or seed).
        """
        if not isinstance(plan_hash, str):
            raise TypeError(f"plan_hash must be a str, not {type(plan_hash).__name__}")
        if not plan_hash:
            raise ValueError("plan_hash must not be empty")
        wanted: dict[str, WorkUnit] = {}
        for unit in units:
            if not isinstance(unit, WorkUnit):
                raise TypeError(f"units must be WorkUnit objects, not {type(unit).__name__}")
            if unit.unit_id in wanted:
                raise ValueError(
                    f"the same unit appears twice in one registration: {unit.payload!r}"
                )
            wanted[unit.unit_id] = unit
        with self._locked() as fd:
            self._require_current()
            current = self._model.plan_hash
            bodies: list[dict[str, Any]] = []
            if current is None or (current != plan_hash and extend):
                bodies.append({"type": "plan", "plan_hash": plan_hash, "session": self._session_id})
            elif current != plan_hash:
                raise PlanMismatchError(current, plan_hash)
            added = [unit for unit in wanted.values() if unit.unit_id not in self._model.units]
            bodies.extend(
                {"type": "unit", "unit_id": unit.unit_id, "payload": unit.payload} for unit in added
            )
            if bodies:
                self._append(fd, bodies)
            return len(added)

    def claim(self, unit_id: str) -> Claim:
        """Move a unit to ``RUNNING`` for this session and return the claim.

        Claimable units are ``PENDING`` units, ``FAILED`` units whose failure
        was retryable, and interrupted units (``RUNNING`` under another
        session).  The decision and the write happen under the inter-process
        lock, so of several concurrent claimers exactly one succeeds.  The
        first claim of a new session makes it the active session.

        Raises:
            UnknownUnitError: The unit is not registered.
            InvalidTransitionError: The unit is ``DONE``, failed permanently,
                or already claimed by this session.
            SessionSupersededError: A newer session has taken over.
        """
        with self._locked() as fd:
            slot = self._require_unit(unit_id)
            self._require_current()
            self._require_claimable(slot)
            return self._claim(fd, slot)

    def claim_next(self, max_attempts: int) -> Claim | None:
        """Atomically claim the first unit of :meth:`runnable`, or return ``None``.

        This is the race-free way for several workers to share a journal: no
        other process can claim between the choice and the claim.  Its cost
        does not grow with the number of registered units.

        Raises:
            SessionSupersededError: A newer session has taken over.
        """
        _check_max_attempts(max_attempts)
        with self._locked() as fd:
            self._require_current()
            slot = self._model.next_runnable(max_attempts, self._session_id)
            return None if slot is None else self._claim(fd, slot)

    def complete(self, unit_id: str, result: Any = None) -> None:
        """Record that a unit this session holds finished successfully.

        ``result`` is stored in its JSON form (converted with
        :func:`cascadebench.eventlog.to_jsonable`), which is what replay
        returns.  Completing a unit that is already ``DONE`` with an identical
        result does nothing.

        Raises:
            ResultConflictError: The unit is ``DONE`` with a different result.
            StaleClaimError: The unit is running under another session.
            InvalidTransitionError: The unit is not running.
            UnknownUnitError: The unit is not registered.
            TypeError: ``result`` contains a value that has no JSON form.
        """
        stored = to_jsonable(result)
        with self._locked() as fd:
            slot = self._require_unit(unit_id)
            if slot.state is UnitState.DONE:
                if _same_json(slot.result, stored):
                    return
                raise ResultConflictError(
                    f"unit {unit_id[:12]} is already done with a different result:"
                    f" recorded {slot.result!r}, now {stored!r}"
                )
            self._require_held(slot, "complete")
            self._append(
                fd,
                [
                    {
                        "type": "done",
                        "unit_id": unit_id,
                        "session": self._session_id,
                        "attempt": slot.attempts,
                        "result": stored,
                    }
                ],
            )

    def fail(self, unit_id: str, error: str, retryable: bool) -> None:
        """Record that a unit this session holds failed.

        Args:
            unit_id: The unit.
            error: A human-readable description of the failure.
            retryable: ``True`` if another attempt could succeed (for example
                an infrastructure fault); ``False`` makes the failure final.

        Raises:
            StaleClaimError: The unit is running under another session.
            InvalidTransitionError: The unit is not running.
            UnknownUnitError: The unit is not registered.
        """
        if not isinstance(error, str):
            raise TypeError(f"error must be a str, not {type(error).__name__}")
        if not isinstance(retryable, bool):
            raise TypeError(f"retryable must be a bool, not {type(retryable).__name__}")
        with self._locked() as fd:
            slot = self._require_unit(unit_id)
            self._require_held(slot, "fail")
            self._append(
                fd,
                [
                    {
                        "type": "fail",
                        "unit_id": unit_id,
                        "session": self._session_id,
                        "attempt": slot.attempts,
                        "error": error,
                        "retryable": retryable,
                    }
                ],
            )

    def runnable(self, max_attempts: int) -> list[WorkUnit]:
        """List the units this session may claim now.

        These are, from this session's point of view:

        * ``PENDING`` units;
        * ``FAILED`` units whose failure was retryable and that have been
          attempted fewer than ``max_attempts`` times;
        * interrupted units (``RUNNING`` under another session), however often
          they have been attempted.  An interruption is not the unit's fault,
          so it is not held against the attempt limit; a runner that wants to
          give up on a unit that is interrupted again and again can read its
          ``attempts`` from :meth:`get`.

        Units with fewer attempts come first, and units with equal attempts
        keep their registration order, so fresh work is preferred over
        retries.  The list is a snapshot: with several workers, another
        process may claim a listed unit first; use :meth:`claim_next` to
        choose and claim in one step.

        Raises:
            SessionSupersededError: A newer session has taken over.
        """
        _check_max_attempts(max_attempts)
        self._ensure_process()
        with self._mutex:
            self._refresh()
            self._require_current()
            return [slot.unit for slot in self._model.runnable(max_attempts, self._session_id)]

    def state(self) -> JournalState:
        """Return a snapshot of the journal as currently committed on disk."""
        self._ensure_process()
        with self._mutex:
            self._refresh()
            return self._model.snapshot()

    def get(self, unit_id: str) -> UnitRecord:
        """Return the current record of one unit.

        Raises:
            UnknownUnitError: The unit is not registered.
        """
        self._ensure_process()
        with self._mutex:
            self._refresh()
            return self._require_unit(unit_id).record()
