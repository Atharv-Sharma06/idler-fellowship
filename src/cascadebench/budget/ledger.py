"""The ledger file: append-only JSON lines, locked, flushed and fsynced.

All ledger I/O lives in this module.  What a line means, how the chain is
checked and how balances are computed is pure code in
:mod:`~cascadebench.budget.entries`, :mod:`~cascadebench.budget.chain` and
:mod:`~cascadebench.budget.accounting`.

Files
-----
For a ledger at ``<path>``:

``<path>``
    The entries, one JSON line each.  Only ever appended to, with one
    exception described under *Crashes*.
``<path>.lock``
    Lock file.  Every read and every append holds an exclusive lock on it, so
    concurrent processes and threads take turns.
``<path>.head``
    The head anchor: ``seq`` and ``hash`` of the last entry, rewritten
    atomically after each append.  A ledger that is shorter than its anchor, or
    that no longer contains the anchored entry, was truncated or rewritten and
    is refused.  A ledger that has entries but no anchor can still be read
    (its report says ``anchored=False``), but nothing can be appended to it,
    and therefore nothing can be reserved, until :meth:`Ledger.reanchor`
    accepts its current state: without the anchor an older copy of the file
    would pass for the real thing and hide spends made since.
``<path>.torn``
    Quarantine for the bytes of unfinished final lines (see below).

Appending
---------
One append is one critical section: take the lock, read and verify the whole
file, check the new entries against the accounting rules (for a reservation
this *is* the spend gate, so check and reservation cannot be separated by
another process), write the lines, ``fsync``, update the anchor, release the
lock.  An entry is committed when its line, newline included, has reached the
disk.

Crashes
-------
A process that dies in the middle of an append can leave an unfinished final
line: bytes after the last newline.  That is not an entry.  Readers ignore it.
The next writer copies those bytes to ``<path>.torn`` and cuts them off the
ledger before appending.  This removal of a never-committed fragment is the
only time the ledger file is shortened.  Nothing else is tolerated: a damaged
line that *is* newline-terminated makes the ledger fail verification.

The anchor is written last.  If that step fails (a full disk, a read-only file
system) the entries are committed all the same and the append succeeds: refusing
to report entries that are on disk would hide money that was booked.  The
anchor then lags behind the ledger.  That costs nothing as long as nobody cuts
the ledger back, but it is exactly the situation the anchor exists to reveal:
the entries after the anchored one are not protected against being removed
unnoticed.  The ledger therefore *remembers* the failure
(:attr:`Ledger.anchor_fault`) until an anchor write succeeds, and
:meth:`Ledger.sync_anchor` writes the anchor again and says whether it could.
A writer that takes on new spending (the gateway) must not go on while the
anchor cannot be written: it is the caller's decision, because only the caller
knows what it risks.  (If the anchor is lost on the very first append there is
no anchor at all, and the ledger asks for :meth:`Ledger.reanchor`.)
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final

from filelock import FileLock, Timeout

from cascadebench.budget.accounting import (
    Balance,
    Book,
    ExperimentBalance,
    LedgerState,
    VerificationReport,
    replay,
    verify_ledger,
)
from cascadebench.budget.ceiling import GroupLimit, check_reservation, validate_ceiling
from cascadebench.budget.chain import Head, parse_ledger
from cascadebench.budget.entries import (
    Adjustment,
    CostSource,
    Entry,
    EntryBody,
    Grant,
    Release,
    Reservation,
    Spend,
    canonical_json,
    format_ts,
    parse_cost_source,
    seal,
)
from cascadebench.budget.errors import (
    LedgerAnchorError,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerInvariantError,
    LedgerLockTimeout,
    MoneyError,
)
from cascadebench.budget.money import exact_sub, to_money
from cascadebench.budget.pricing import Usage

__all__ = ["AnchorFault", "Ledger", "LedgerView"]

_LOG: Final = logging.getLogger(__name__)
_O_BINARY: Final = getattr(os, "O_BINARY", 0)
_O_CLOEXEC: Final = getattr(os, "O_CLOEXEC", 0)
_FILE_MODE: Final = 0o644


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _fsync_directory(directory: Path) -> None:
    """Make a new directory entry durable.  Best effort: not every platform allows it."""
    try:
        fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        with suppress(OSError):
            os.fsync(fd)
    finally:
        os.close(fd)


def _append_durably(path: Path, payload: bytes, *, keep: int, truncate: bool) -> None:
    """Append ``payload`` to ``path`` and fsync.

    ``keep`` is the length of the committed part of the file.  With
    ``truncate`` the file is first cut back to ``keep`` bytes (removing an
    unfinished final line).  If the write or the fsync fails, the file is cut
    back to ``keep`` bytes again so that no half-written entry stays behind.
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | _O_BINARY | _O_CLOEXEC, _FILE_MODE)
    try:
        if truncate:
            os.ftruncate(fd, keep)
            os.fsync(fd)
        try:
            _write_all(fd, payload)
            os.fsync(fd)
        except BaseException:
            with suppress(OSError):
                os.ftruncate(fd, keep)
                os.fsync(fd)
            raise
    finally:
        os.close(fd)


@dataclass(frozen=True, slots=True)
class LedgerView:
    """A verified read of the ledger: its entries and the balances they imply.

    ``anchor_seq`` is the ``seq`` the head anchor records (``None``: there is no anchor file).  It
    equals ``state.head.seq`` when the anchor is current and is smaller while it lags.
    """

    entries: tuple[Entry, ...]
    state: LedgerState
    torn_tail_bytes: int
    anchored: bool
    anchor_seq: int | None = None

    @property
    def anchor_lag(self) -> int | None:
        """Entries the anchor does not cover yet (0: current); ``None`` without an anchor file."""
        return None if self.anchor_seq is None else self.state.head.seq - self.anchor_seq


@dataclass(frozen=True, slots=True)
class AnchorFault:
    """The head anchor could not be written after an append (see :attr:`Ledger.anchor_fault`).

    ``error`` names what failed (the error class and the system's words, never a path), ``since`` is
    when this stretch of failures began (UTC, ISO 8601) and ``head`` the newest entry that the
    anchor does not cover.
    """

    error: str
    since: str
    head: Head


def _describe(exc: BaseException) -> str:
    """The class and the system's words for ``exc``, without the file names that it may carry."""
    code = getattr(exc, "errno", None)
    words = os.strerror(code) if isinstance(code, int) and code > 0 else ""
    return f"{type(exc).__name__}: {words}" if words else type(exc).__name__


class Ledger:
    """An append-only spend ledger stored in one file.

    ``lock_timeout_s`` is how long to wait for the lock, in whole seconds.
    ``clock`` supplies entry timestamps and must return timezone-aware
    datetimes; it exists so tests can be deterministic.

    Creating a ``Ledger`` touches nothing on disk.  Reading a ledger that does
    not exist yet gives an empty one and creates no files.

    ``path`` is made absolute and symbolic links in it are resolved when the
    object is created.  The lock and anchor files therefore always sit next to
    the real ledger file, so that every process locks the same file whichever
    name it used to reach the ledger, and a later change of working directory
    cannot redirect writes.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        lock_timeout_s: int = 30,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if type(lock_timeout_s) is not int or lock_timeout_s < 0:
            raise ValueError("lock_timeout_s must be a non-negative int")
        self._path = Path(path).resolve()
        self._lock_timeout_s = lock_timeout_s
        self._clock = clock if clock is not None else _utc_now
        self._anchor_fault: AnchorFault | None = None

    # -------------------------------------------------------------------- paths

    @property
    def path(self) -> Path:
        """The ledger file."""
        return self._path

    @property
    def lock_path(self) -> Path:
        """The lock file."""
        return self._path.with_name(self._path.name + ".lock")

    @property
    def head_path(self) -> Path:
        """The head anchor file."""
        return self._path.with_name(self._path.name + ".head")

    @property
    def torn_path(self) -> Path:
        """The quarantine file for unfinished final lines."""
        return self._path.with_name(self._path.name + ".torn")

    # ------------------------------------------------------------------ locking

    @contextmanager
    def _locked(self) -> Iterator[None]:
        lock = FileLock(self.lock_path, timeout=self._lock_timeout_s)
        try:
            lock.acquire()
        except Timeout as exc:
            raise LedgerLockTimeout(
                f"could not lock {self.lock_path} within {self._lock_timeout_s} s; "
                "another process is holding the ledger"
            ) from exc
        try:
            yield
        finally:
            lock.release()

    # ------------------------------------------------------------------ reading

    def _read_file(self) -> bytes:
        try:
            return self._path.read_bytes()
        except FileNotFoundError:
            return b""

    def _read_anchor(self) -> tuple[Head | None, str | None]:
        """Return ``(anchor, problem)``; a missing anchor is ``(None, None)``."""
        try:
            raw = self.head_path.read_bytes()
        except FileNotFoundError:
            return None, None
        try:
            record = json.loads(raw.decode("ascii"))
            if type(record) is not dict or set(record) != {"seq", "hash"}:
                raise ValueError("unexpected content")
            return Head(record["seq"], record["hash"]), None
        except (ValueError, TypeError) as exc:
            return None, f"head anchor {self.head_path} is unreadable: {exc}"

    def _write_anchor(self, head: Head) -> None:
        payload = canonical_json({"seq": head.seq, "hash": head.hash}) + b"\n"
        temporary = self.head_path.with_name(f"{self.head_path.name}.{os.getpid()}.tmp")
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY | _O_CLOEXEC,
            _FILE_MODE,
        )
        try:
            _write_all(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        temporary.replace(self.head_path)
        _fsync_directory(self.head_path.parent)

    def _raw(self) -> tuple[bytes, Head | None, str | None]:
        """Return the ledger bytes, the anchor, and any problem reading the anchor."""
        if not self._path.exists():
            # Nothing to lock and nothing to create: a read leaves no trace.
            anchor, problem = self._read_anchor()
            return b"", anchor, problem
        with self._locked():
            data = self._read_file()
            anchor, problem = self._read_anchor()
        return data, anchor, problem

    def read(self) -> LedgerView:
        """Read and verify the ledger.

        Raises :class:`~cascadebench.budget.errors.LedgerCorruptError` if the
        chain is broken, the ledger is shorter than its anchor, or the recorded
        history breaks an accounting rule.
        """
        data, anchor, problem = self._raw()
        if problem is not None:
            raise LedgerCorruptError(problem)
        result = parse_ledger(data, anchor=anchor)
        book = _replay_history(result.entries)
        return LedgerView(
            entries=result.entries,
            state=book.snapshot(result.head),
            torn_tail_bytes=len(result.torn_tail),
            anchored=result.anchored,
            anchor_seq=None if anchor is None else anchor.seq,
        )

    def entries(self) -> tuple[Entry, ...]:
        """Return every entry, verified, in order."""
        return self.read().entries

    def state(self) -> LedgerState:
        """Return the balances implied by the verified ledger."""
        return self.read().state

    def head(self) -> Head:
        """Return the ``seq`` and ``hash`` of the last entry.

        Store this somewhere outside the ledger's directory (a report, a commit
        message) and pass it to :meth:`verify` later to prove that nothing was
        removed from the end.
        """
        return self.read().state.head

    def balance(self) -> Balance:
        """Return granted, spent, reserved and available for the whole ledger."""
        return self.read().state.total

    def experiment_balance(self, experiment: str) -> ExperimentBalance:
        """Return authorized limit, spent, reserved, headroom and available for one experiment."""
        return self.read().state.experiment(experiment)

    def verify(self, *, expected_head: Head | None = None) -> VerificationReport:
        """Check the hash chain, the anchors and the accounting rules.

        Returns a report instead of raising when the content is bad.
        ``expected_head`` is a head obtained earlier from :meth:`head`; the
        ledger must still contain that entry.  ``ok`` means the ledger is fit
        to be appended to: a ledger that has entries but has lost its head
        anchor is reported as a problem here (see :meth:`reanchor`), although
        it can still be read.
        """
        data, anchor, problem = self._raw()
        report = verify_ledger(data, anchor=anchor, expected_head=expected_head)
        problems = list(report.problems)
        if problem is not None:
            problems.insert(0, problem)
        elif anchor is None and report.entries:
            problems.append(self._missing_anchor(report.entries))
        if not problems:
            return report
        return VerificationReport(
            ok=False,
            entries=report.entries,
            head=report.head,
            anchored=False,
            torn_tail_bytes=report.torn_tail_bytes,
            problems=tuple(problems),
        )

    def _missing_anchor(self, entries: int) -> str:
        return (
            f"the ledger holds {entries} entries but its head anchor {self.head_path} is "
            "missing, so entries removed from its end would go unnoticed; check the ledger "
            "against a head recorded elsewhere, then call Ledger.reanchor() to accept its "
            "current state"
        )

    def reanchor(self, head: Head) -> None:
        """Write the head anchor anew, accepting the ledger as it stands.

        For use after the anchor file was lost, or after a deliberate restore
        of the ledger from a backup.  ``head`` must be the current end of the
        chain, exactly as :meth:`verify` reports it: stating it makes the
        acceptance deliberate.  The chain and the accounting rules must hold.

        This overwrites whatever the old anchor said.  If entries really were
        lost, the spends they recorded are gone from the ledger: reconcile
        against the provider's figures (:meth:`reconcile_total`) before
        spending anything further.
        """
        if not isinstance(head, Head):
            raise TypeError("head must be a Head, as returned by verify().head")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            result = parse_ledger(self._read_file())
            _replay_history(result.entries)
            if result.head != head:
                raise LedgerCorruptError(
                    f"the ledger ends at entry {result.head.seq} with hash {result.head.hash}, "
                    f"not at the stated head (entry {head.seq}, hash {head.hash})"
                )
            self._write_anchor(head)
            self._anchor_fault = None

    @property
    def anchor_fault(self) -> AnchorFault | None:
        """Why the head anchor lags behind this object's last append, or ``None``.

        Set when an append committed its entries but could not write the anchor; cleared by the
        next successful anchor write (an append or :meth:`sync_anchor`).  It describes what *this*
        object saw: another process whose anchor write failed is not known to it, but that
        process's lag is repaired by this object's next append, which writes the anchor to the
        head it sees.
        """
        return self._anchor_fault

    def sync_anchor(self) -> Head:
        """Make the head anchor current, if it lags, and return the head it now records.

        Appends nothing.  The ledger must verify (chain, anchor and accounting rules, as for
        :meth:`reanchor`) or :class:`~cascadebench.budget.errors.LedgerCorruptError` is raised: a
        lagging anchor is repaired, a rewritten or cut-back ledger never is.  A ledger that has
        entries but *no* anchor file is not anchored here either: that takes the deliberate
        statement of :meth:`reanchor`, since without an anchor an older copy of the file would
        pass for the real thing.

        Raises:
            LedgerAnchorError: The anchor needs writing and cannot be written.  The ledger is
                unchanged and :attr:`anchor_fault` says what failed.
            LedgerCorruptError: The ledger or the anchor fails verification, or there is no anchor.
            LedgerLockTimeout: Another process holds the ledger.
        """
        with self._locked():
            anchor, problem = self._read_anchor()
            if problem is not None:
                raise LedgerCorruptError(problem)
            result = parse_ledger(self._read_file(), anchor=anchor)
            _replay_history(result.entries)
            if not result.entries:
                return result.head  # nothing to anchor: an empty or missing ledger
            if anchor is None:
                raise LedgerCorruptError(self._missing_anchor(len(result.entries)))
            if anchor != result.head:
                try:
                    self._write_anchor(result.head)
                except OSError as exc:
                    fault = self._note_anchor_failure(exc, result.head)
                    raise LedgerAnchorError(
                        f"the head anchor {self.head_path} cannot be written ({fault.error}); it "
                        f"records entry {anchor.seq} and the ledger ends at entry "
                        f"{result.head.seq}",
                        fault.error,
                    ) from exc
            self._anchor_fault = None
            return result.head

    def _note_anchor_failure(self, exc: OSError, head: Head) -> AnchorFault:
        """Remember that the anchor could not be written (the stretch keeps its first ``since``)."""
        since = (
            self._anchor_fault.since
            if self._anchor_fault is not None
            else _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        fault = AnchorFault(error=_describe(exc), since=since, head=head)
        self._anchor_fault = fault
        _LOG.warning("ledger %s: could not update the head anchor: %s", self._path, exc)
        return fault

    # ------------------------------------------------------------------ writing

    def _quarantine(self, fragment: bytes, offset: int) -> None:
        record = {
            "ts": format_ts(self._clock()),
            "offset": offset,
            "length": len(fragment),
            "hex": fragment.hex(),
        }
        fd = os.open(
            self.torn_path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | _O_BINARY | _O_CLOEXEC,
            _FILE_MODE,
        )
        try:
            _write_all(fd, canonical_json(record) + b"\n")
            os.fsync(fd)
        finally:
            os.close(fd)

    def _transact(self, build: Callable[[Book], Sequence[EntryBody]]) -> tuple[Entry, ...]:
        """Append the bodies ``build`` returns, as one critical section.

        ``build`` receives the book of the verified ledger and must not touch
        the ledger itself.  Nothing is written unless the existing ledger
        verifies and every new body obeys the accounting rules.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            data = self._read_file()
            anchor, problem = self._read_anchor()
            if problem is not None:
                raise LedgerCorruptError(problem)
            result = parse_ledger(data, anchor=anchor)
            if result.entries and anchor is None:
                raise LedgerCorruptError(self._missing_anchor(len(result.entries)))
            book = _replay_history(result.entries)

            bodies = tuple(build(book))
            for body in bodies:
                book.apply(body)
            if not bodies:
                return ()

            sealed: list[Entry] = []
            seq, prev = result.head.seq, result.head.hash
            for body in bodies:
                entry = seal(seq=seq + 1, ts=self._clock(), prev=prev, body=body)
                sealed.append(entry)
                seq, prev = entry.seq, entry.hash
            payload = b"".join(entry.to_line() + b"\n" for entry in sealed)

            torn = bool(result.torn_tail)
            if torn:
                self._quarantine(result.torn_tail, result.valid_length)
            created = not self._path.exists()
            _append_durably(self._path, payload, keep=result.valid_length, truncate=torn)
            if torn:
                _LOG.warning(
                    "ledger %s: removed %d bytes of an unfinished final line (saved in %s)",
                    self._path,
                    len(result.torn_tail),
                    self.torn_path,
                )
            if created:
                _fsync_directory(self._path.parent)
            head = Head(sealed[-1].seq, sealed[-1].hash)
            try:
                self._write_anchor(head)
            except OSError as exc:
                # The entries are committed, so the append succeeds: a caller told otherwise would
                # believe that money it booked is not on the ledger.  The anchor lags behind, and
                # the ledger remembers it (anchor_fault) for the caller that must not go on.
                self._note_anchor_failure(exc, head)
            else:
                self._anchor_fault = None
        return tuple(sealed)

    def append(self, body: EntryBody) -> Entry:
        """Append one entry.

        Raises :class:`~cascadebench.budget.errors.SpendNotAuthorized` if
        ``body`` is a reservation that fails the spend gate,
        :class:`~cascadebench.budget.errors.LedgerInvariantError` if it breaks
        another accounting rule, and
        :class:`~cascadebench.budget.errors.LedgerCorruptError` if the existing
        ledger fails verification.  In each case nothing is written.
        """
        return self.append_many((body,))[0]

    def append_many(self, bodies: Iterable[EntryBody]) -> tuple[Entry, ...]:
        """Append several entries in one critical section.

        All of them are checked before any is written.
        """
        fixed = tuple(bodies)
        return self._transact(lambda _book: fixed)

    def grant(self, *, amount: Decimal, source: str, ref: str, note: str = "") -> Entry:
        """Record credit made available.

        A grant states a fact about the real account, so record only an amount
        the account owner confirmed.  ``ref`` names this particular credit (for
        example ``"console-credit-2026-12"``); a second grant with the same
        ``ref`` is refused, which keeps a repeated setup step from doubling the
        balance.
        """
        return self.append(Grant(amount=amount, source=source, ref=ref, note=note))

    def reserve(
        self, *, experiment: str, units: Mapping[str, Decimal], basis: str, note: str = ""
    ) -> Entry:
        """Set aside worst-case estimates for ``units`` of ``experiment``.

        This is the atomic step of the spend gate: it succeeds only if the
        ledger holds an authorization for the experiment with enough headroom
        and the available balance covers the total.  Otherwise it raises
        :class:`~cascadebench.budget.errors.SpendNotAuthorized` and writes
        nothing.  Paid code should call
        :func:`cascadebench.budget.gate.require_authorization`, which wraps this.
        """
        return self.append(Reservation(experiment=experiment, units=units, basis=basis, note=note))

    def reserve_under_ceiling(
        self,
        *,
        experiment: str,
        units: Mapping[str, Decimal],
        basis: str,
        ceiling: Decimal,
        note: str = "",
        group_limits: Sequence[GroupLimit] = (),
    ) -> Entry:
        """Reserve ``units`` for ``experiment`` if and only if every rule holds, atomically.

        Everything :meth:`reserve` checks (an authorization with enough headroom, enough
        available balance) plus, in the same locked step: recorded spend plus open
        reservations plus this reservation must not exceed ``ceiling`` for the whole ledger,
        and, for every :class:`~cascadebench.budget.ceiling.GroupLimit` in ``group_limits``
        that this reservation touches, the group's spent plus reserved plus its share of this
        reservation must not exceed the group's limit.  See :mod:`cascadebench.budget.ceiling`
        for the rules and the argument that they cannot be raced.

        Raises :class:`~cascadebench.budget.ceiling.ReservationDenied` (a
        :class:`~cascadebench.budget.errors.SpendNotAuthorized`) when a rule fails, saying
        which rules failed and whether the refusal is transient; nothing is written.  A ledger
        that fails verification raises
        :class:`~cascadebench.budget.errors.LedgerCorruptError`, a lock timeout
        :class:`~cascadebench.budget.errors.LedgerLockTimeout`; a caller that gets any
        exception has reserved nothing and must not spend.  ``ceiling`` must be a positive
        ``Decimal``, ``int`` or decimal string (a float raises :class:`ValueError`).
        """
        limit = validate_ceiling(ceiling)
        reservation = Reservation(experiment=experiment, units=units, basis=basis, note=note)
        groups = tuple(group_limits)

        def build(book: Book) -> Sequence[EntryBody]:
            check_reservation(book, reservation, ceiling=limit, group_limits=groups)
            return (reservation,)

        return self._transact(build)[0]

    def record_spend(
        self,
        *,
        experiment: str,
        unit: str,
        amount: Decimal,
        model: str,
        source: CostSource | str,
        source_ref: str,
        usage: Usage | None = None,
        note: str = "",
    ) -> Entry:
        """Record what a unit actually cost on one model.

        Never refused for lack of balance or authorization: the money is spent
        and the ledger must show it.  The spend consumes the unit's open
        reservation; call :meth:`release` (or use :meth:`settle`) to hand back
        what is left.  Recording the same ``(experiment, unit, model,
        source_ref)`` twice raises
        :class:`~cascadebench.budget.errors.LedgerInvariantError`.

        The one case in which a spend cannot be recorded is a ledger that fails
        verification (:class:`~cascadebench.budget.errors.LedgerCorruptError`).
        Keep the evidence that ``source_ref`` names and record the spend once
        the ledger is repaired; because of the rule above, recording it again
        later can never count it twice.
        """
        return self.append(_spend(experiment, unit, amount, model, source, source_ref, usage, note))

    def settle(
        self,
        *,
        experiment: str,
        unit: str,
        amount: Decimal,
        model: str,
        source: CostSource | str,
        source_ref: str,
        usage: Usage | None = None,
        note: str = "",
    ) -> tuple[Entry, Entry | None]:
        """Record a unit's spend and release the rest of its reservation, in one step.

        Returns the spend entry and the release entry (``None`` when nothing was
        left to release).  For a unit that used several models, call
        :meth:`record_spend` once per model and then :meth:`release`.
        """
        spend = _spend(experiment, unit, amount, model, source, source_ref, usage, note)

        def build(book: Book) -> Sequence[EntryBody]:
            reserved = book.outstanding(experiment, unit)
            left = exact_sub(reserved, min(reserved, spend.amount))
            if left <= 0:
                return (spend,)
            release = Release(
                experiment=experiment,
                units={unit: left},
                reason="unused reservation returned at settlement",
            )
            return (spend, release)

        written = self._transact(build)
        return written[0], (written[1] if len(written) > 1 else None)

    def release(
        self,
        *,
        experiment: str,
        units: Mapping[str, Decimal] | Iterable[str],
        reason: str,
        note: str = "",
    ) -> Entry | None:
        """Hand back reservation.

        ``units`` is either a mapping of unit id to the amount to release, or
        just unit ids, in which case each unit's whole open reservation is
        released.  With unit ids, units that hold nothing are skipped and
        ``None`` is returned if nothing was released.  Releasing more than a
        unit holds raises :class:`~cascadebench.budget.errors.LedgerInvariantError`.
        """
        if isinstance(units, str):
            raise LedgerEntryError(
                "units must be a mapping or an iterable of unit ids, not a string"
            )
        explicit: dict[str, Decimal] | None = dict(units) if isinstance(units, Mapping) else None
        names: tuple[str, ...] = () if explicit is not None else tuple(units)

        def build(book: Book) -> Sequence[EntryBody]:
            if explicit is not None:
                amounts = explicit
            else:
                amounts = {}
                for name in names:
                    held = book.outstanding(experiment, name)
                    if held > 0:
                        amounts[name] = held
                if not amounts:
                    return ()
            return (Release(experiment=experiment, units=amounts, reason=reason, note=note),)

        written = self._transact(build)
        return written[0] if written else None

    def adjust(
        self,
        *,
        amount: Decimal,
        reason: str,
        evidence: str,
        experiment: str | None = None,
        provider_figure: Decimal | None = None,
        ledger_figure: Decimal | None = None,
        note: str = "",
    ) -> Entry:
        """Record a manual reconciliation delta.

        See :class:`~cascadebench.budget.entries.Adjustment` for the meaning of
        the fields.  ``evidence`` says where the provider's figure was read,
        for example "Console cost page, workspace X, 2026-12-06, CSV export".
        """
        return self.append(
            Adjustment(
                amount=amount,
                reason=reason,
                evidence=evidence,
                experiment=experiment,
                provider_figure=provider_figure,
                ledger_figure=ledger_figure,
                note=note,
            )
        )

    def reconcile_total(
        self,
        *,
        provider_total: Decimal,
        reason: str,
        evidence: str,
        experiment: str | None = None,
        note: str = "",
    ) -> Entry:
        """Bring recorded spend in line with the provider's own total.

        ``provider_total`` is what the provider reports as spent, for the whole
        ledger or (with ``experiment``) for that experiment alone.  The
        difference to the ledger's recorded spend at this moment is appended as
        an adjustment, with both figures stored.  Reconciling twice against the
        same figure adds a zero adjustment the second time.
        """
        try:
            provider = to_money(provider_total, what="provider_total")
        except MoneyError as exc:
            raise LedgerEntryError(str(exc)) from exc

        def build(book: Book) -> Sequence[EntryBody]:
            recorded = book.spent_total() if experiment is None else book.spent_for(experiment)
            return (
                Adjustment(
                    amount=exact_sub(provider, recorded),
                    reason=reason,
                    evidence=evidence,
                    experiment=experiment,
                    provider_figure=provider,
                    ledger_figure=recorded,
                    note=note,
                ),
            )

        return self._transact(build)[0]


def _spend(
    experiment: str,
    unit: str,
    amount: Decimal,
    model: str,
    source: CostSource | str,
    source_ref: str,
    usage: Usage | None,
    note: str,
) -> Spend:
    return Spend(
        experiment=experiment,
        unit=unit,
        amount=amount,
        model=model,
        source=parse_cost_source(source),
        source_ref=source_ref,
        usage=usage,
        note=note,
    )


def _replay_history(entries: Sequence[Entry]) -> Book:
    try:
        return replay(entries)
    except LedgerInvariantError as exc:
        raise LedgerCorruptError(f"ledger history breaks an accounting rule: {exc}") from exc
