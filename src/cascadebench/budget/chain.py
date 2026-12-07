"""Reading and checking the bytes of a ledger file.  Pure; no I/O.

A ledger is a sequence of newline-terminated lines (see
:mod:`cascadebench.budget.entries` for the line format).  :func:`scan` checks
all of it and reports every problem it finds:

* each terminated line must be a canonical, well-formed entry whose ``hash``
  matches its content;
* ``seq`` must count 1, 2, 3, ... and each ``prev`` must equal the ``hash`` of
  the line before, so an edited, removed, inserted or reordered line is found;
* bytes after the last newline are a *torn tail*: the remains of an append that
  was interrupted before it finished.  They are not an entry.  A reader ignores
  them (and reports how many bytes there were); nothing else is tolerated;
* when a head anchor is supplied, the chain must contain the anchored entry.

What a hash chain cannot do on its own
--------------------------------------
Cutting whole entries off the *end* leaves a shorter chain that is still
internally consistent.  Detecting that needs a record of where the chain ended,
kept outside the file: the ``anchor``.  The :class:`~cascadebench.budget.ledger.Ledger`
keeps one next to the ledger file and checks it on every read, and callers can
pass a head they stored elsewhere as ``expected_head``.  Someone able to
rewrite the whole file *and* every stored head can still forge a consistent
ledger; the chain protects against accidents and casual edits, not against
that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from cascadebench.budget.entries import GENESIS_HASH, Entry, decode_line
from cascadebench.budget.errors import LedgerCorruptError

__all__ = ["EMPTY_HEAD", "Head", "ScanResult", "parse_ledger", "scan"]

_HEX64: Final = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class Head:
    """Where a chain ends: the ``seq`` and ``hash`` of its last entry."""

    seq: int
    hash: str

    def __post_init__(self) -> None:
        if type(self.seq) is not int or self.seq < 0:
            raise ValueError(f"head seq must be a non-negative int, got {self.seq!r}")
        if not isinstance(self.hash, str) or _HEX64.fullmatch(self.hash) is None:
            raise ValueError("head hash must be 64 lowercase hex digits")
        if self.seq == 0 and self.hash != GENESIS_HASH:
            raise ValueError("an empty chain has the genesis hash")


#: Head of a ledger without entries.
EMPTY_HEAD: Final = Head(0, GENESIS_HASH)


@dataclass(frozen=True, slots=True)
class ScanResult:
    """Outcome of :func:`scan`.

    ``entries`` holds the lines that decoded correctly, in file order.  They
    form a trustworthy chain only when ``problems`` is empty.
    """

    entries: tuple[Entry, ...]
    problems: tuple[str, ...]
    torn_tail: bytes
    valid_length: int
    head: Head
    anchored: bool

    @property
    def ok(self) -> bool:
        """Whether no problem was found."""
        return not self.problems


def _check_against(entries: tuple[Entry, ...], head: Head, label: str) -> str | None:
    if head.seq > len(entries):
        return (
            f"{label} records {head.seq} entries but the ledger holds {len(entries)}: "
            "entries were removed from the end (truncation)"
        )
    if head.seq >= 1 and entries[head.seq - 1].hash != head.hash:
        return (
            f"entry {head.seq} does not have the hash recorded by {label}: the ledger was rewritten"
        )
    return None


def scan(
    data: bytes, *, anchor: Head | None = None, expected_head: Head | None = None
) -> ScanResult:
    """Check every line of ``data`` and collect the problems found.

    ``anchor`` is the head stored beside the ledger file; ``expected_head`` is a
    head the caller kept somewhere else.  Both are checked the same way: the
    chain must still contain that entry.  Never raises for bad content.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError(f"data must be bytes, not {type(data).__name__}")
    data = bytes(data)
    complete, newline, torn_tail = data.rpartition(b"\n")
    lines = complete.split(b"\n") if newline else []
    valid_length = len(complete) + len(newline)

    entries: list[Entry] = []
    problems: list[str] = []
    expected_seq = 1
    expected_prev: str | None = GENESIS_HASH
    for number, raw in enumerate(lines, start=1):
        try:
            entry = decode_line(raw)
        except LedgerCorruptError as exc:
            problems.append(f"line {number}: {exc}")
            # The next line cannot be linked to an unreadable one; resume after it.
            expected_seq += 1
            expected_prev = None
            continue
        if entry.seq != expected_seq:
            problems.append(
                f"line {number}: seq is {entry.seq}, expected {expected_seq} "
                "(an entry was removed, inserted or reordered)"
            )
        if expected_prev is not None and entry.prev != expected_prev:
            problems.append(
                f"line {number}: prev does not match the hash of the entry before it "
                "(the chain is broken here)"
            )
        entries.append(entry)
        expected_seq = entry.seq + 1
        expected_prev = entry.hash

    chain = tuple(entries)
    anchored = False
    if not problems:
        for head, label in ((anchor, "the head anchor"), (expected_head, "the expected head")):
            if head is None:
                continue
            problem = _check_against(chain, head, label)
            if problem is not None:
                problems.append(problem)
        anchored = anchor is not None and not problems
    # With problems present this only says where the readable part ends; it vouches for nothing.
    head_now = Head(chain[-1].seq, chain[-1].hash) if chain else EMPTY_HEAD
    return ScanResult(
        entries=chain,
        problems=tuple(problems),
        torn_tail=torn_tail,
        valid_length=valid_length,
        head=head_now,
        anchored=anchored,
    )


def parse_ledger(
    data: bytes, *, anchor: Head | None = None, expected_head: Head | None = None
) -> ScanResult:
    """Like :func:`scan`, but raise :class:`LedgerCorruptError` if any problem is found."""
    result = scan(data, anchor=anchor, expected_head=expected_head)
    if result.problems:
        first = result.problems[0]
        more = len(result.problems) - 1
        suffix = f" (and {more} more problem(s))" if more else ""
        raise LedgerCorruptError(f"ledger failed verification: {first}{suffix}", result.problems)
    return result
