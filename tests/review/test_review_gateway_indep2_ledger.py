"""Second independent review of the gateway: what the ledger's chain, anchor and lock detect.

Each test builds a ledger in a temporary directory.  The tests marked "limit" pin something the
ledger cannot detect, so that the owner's documents say only what is true.  See
docs/reviews/gateway_independent_review.md (Q3).
"""

# ruff: noqa: F405

from __future__ import annotations

import os
import threading
from decimal import Decimal
from pathlib import Path

import pytest
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import Ledger
from cascadebench.budget.ceiling import ReservationDenied
from cascadebench.budget.chain import Head, parse_ledger
from cascadebench.budget.entries import Grant, canonical_json, seal
from cascadebench.budget.errors import LedgerCorruptError


def _book(tmp_path: Path) -> Ledger:
    return make_ledger(tmp_path / "book" / "ledger.jsonl", grant="17", limit="17")


def _reserve(ledger: Ledger, unit: str, amount: str = "1") -> None:
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT, units={unit: D(amount)}, basis="review", ceiling=D(17)
    )


def test_a_stale_copy_of_the_ledger_under_the_current_anchor_is_refused(tmp_path: Path) -> None:
    ledger = _book(tmp_path)
    old = ledger.path.read_bytes()
    _reserve(ledger, "a")
    ledger.path.write_bytes(old)  # the anchor still names the newer head
    report = ledger.verify()
    assert not report.ok and "truncation" in " ".join(report.problems)
    with pytest.raises(LedgerCorruptError):
        _reserve(ledger, "b")


def test_limit_a_rewritten_chain_with_a_rewritten_anchor_verifies(tmp_path: Path) -> None:
    """Limit: a process of the same user can change an amount, recompute every hash and the anchor;
    ``verify()`` accepts it.  Only a head kept elsewhere (``--expected-head``) exposes it."""
    ledger = _book(tmp_path)
    _reserve(ledger, "a")
    kept_elsewhere = ledger.head()
    entries = parse_ledger(ledger.path.read_bytes()).entries
    first = entries[0]
    assert isinstance(first.body, Grant)
    forged_grant = Grant(amount=Decimal("170"), source=first.body.source, ref=first.body.ref)
    rewritten = []
    prev = first.prev
    for entry in entries:
        body = forged_grant if entry.seq == 1 else entry.body
        sealed = seal(seq=entry.seq, ts=entry.ts, prev=prev, body=body)
        rewritten.append(sealed)
        prev = sealed.hash
    ledger.path.write_bytes(b"".join(entry.to_line() + b"\n" for entry in rewritten))
    head = Head(rewritten[-1].seq, rewritten[-1].hash)
    ledger.head_path.write_bytes(canonical_json({"seq": head.seq, "hash": head.hash}) + b"\n")
    assert ledger.verify().ok
    assert ledger.state().total.granted == Decimal("170")
    assert not ledger.verify(expected_head=kept_elsewhere).ok


def test_limit_a_lagging_anchor_lets_a_committed_entry_vanish_as_a_torn_tail(
    tmp_path: Path,
) -> None:
    """Limit, and the consequence of candidate I02: if the anchor write failed (it only logs a
    warning) the anchor lags, and losing the final newline of the last committed entry makes that
    entry a "torn tail": readers ignore it and the next append cuts it off, without an error."""
    ledger = _book(tmp_path)
    lagging = ledger.head_path.read_bytes()
    _reserve(ledger, "a", "5")
    ledger.head_path.write_bytes(lagging)  # what a failed anchor write leaves behind
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data[:-1])  # only the newline is lost
    report = ledger.verify()
    assert report.ok and report.torn_tail_bytes > 0
    assert ledger.state().total.reserved == 0  # the 5 USD reservation is gone
    _reserve(ledger, "b", "17")  # and the whole ceiling is available again
    assert ledger.verify().ok and ledger.torn_path.exists()


def test_a_failed_fsync_of_an_append_leaves_the_ledger_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cascadebench.budget.ledger as ledger_module

    ledger = _book(tmp_path)
    before = ledger.path.read_bytes()
    real_fsync = os.fsync
    calls = {"n": 0}

    def failing_fsync(fd: int) -> None:
        if Path(f"/proc/self/fd/{fd}").resolve() == ledger.path and calls["n"] == 0:
            calls["n"] += 1
            raise OSError(5, "synthetic I/O error after the write")
        real_fsync(fd)

    monkeypatch.setattr(ledger_module.os, "fsync", failing_fsync)
    with pytest.raises(OSError):
        _reserve(ledger, "a")
    assert calls["n"] == 1
    assert ledger.path.read_bytes() == before
    assert ledger.verify().ok and ledger.state().total.reserved == 0


def test_concurrent_appenders_through_separate_objects_never_pass_the_ceiling(
    tmp_path: Path,
) -> None:
    path = _book(tmp_path).path
    admitted: list[int] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        mine = Ledger(path, lock_timeout_s=60)
        for step in range(6):
            try:
                mine.reserve_under_ceiling(
                    experiment=EXPERIMENT,
                    units={f"w{index}-{step}": D("0.7")},
                    basis="review",
                    ceiling=D("5"),
                )
            except ReservationDenied:
                continue
            with lock:
                admitted.append(1)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    state = Ledger(path).state()
    assert len(admitted) == 7  # floor(5 / 0.7)
    assert state.total.reserved == D("0.7") * 7 <= D(5)
    assert Ledger(path).verify().ok
