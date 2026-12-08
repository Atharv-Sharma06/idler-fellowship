"""A head anchor that cannot be written: remembered, repairable, and never a reason to lose an entry.

The anchor records where the chain ends, outside the ledger file, so that a ledger cut back to an
earlier state is noticed.  An append commits its entries and writes the anchor last.  When that
last step fails (a full disk, a read-only file system) the entries are on disk all the same, so the
append must still succeed: a caller told it failed would believe that money it booked is not on
the ledger.  What changes is that the anchor lags, which leaves the newest entries unprotected, so
the ledger remembers the failure (``anchor_fault``) and offers ``sync_anchor`` to repair it, and a
writer that takes on new spending (the gateway) decides not to go on.  Independent review finding
I02: the failure used to be a warning in a log and nothing else.
"""

from __future__ import annotations

import errno
import json
from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.budget import (
    Head,
    Ledger,
    LedgerAnchorError,
    LedgerCorruptError,
    LedgerLockTimeout,
    record_authorization,
)

D = Decimal


def full_disk(self: Ledger, head: Head) -> None:
    raise OSError(errno.ENOSPC, "No space left on device", "/secret/path/ledger.jsonl.head.tmp")


def seeded(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    record_authorization(
        ledger,
        experiment="pilot-1",
        limit=D("50"),
        approved_by="tester",
        instruction="unit test on a ledger in a temporary directory",
    )


def anchored_seq(ledger: Ledger) -> int:
    return int(json.loads(ledger.head_path.read_text())["seq"])


def test_a_healthy_ledger_has_no_fault_and_syncing_it_writes_nothing(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    assert ledger.anchor_fault is None
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)  # must not even be tried
    assert ledger.sync_anchor() == ledger.head()
    assert ledger.anchor_fault is None


def test_an_append_whose_anchor_cannot_be_written_still_succeeds_and_is_remembered(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    entry = ledger.record_spend(
        experiment="pilot-1",
        unit="u1",
        amount=D("1"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="ref",
    )
    # The append semantics are unchanged: the entry is returned, committed and verifiable ...
    assert entry.seq == 3 and ledger.verify().ok and ledger.balance().spent == D("1")
    assert anchored_seq(ledger) == 2  # the anchor still says 2
    # ... and the failure is recorded: what failed, since when, and the entry the anchor misses.
    fault = ledger.anchor_fault
    assert fault is not None and fault.head == Head(3, entry.hash)
    assert fault.error == "OSError: No space left on device"
    assert "secret" not in fault.error and fault.since.endswith("Z")
    view = ledger.read()
    assert view.anchor_seq == 2 and view.anchor_lag == 1


def test_the_fault_keeps_its_first_time_and_follows_the_newest_entry(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    first = ledger.anchor_fault
    ledger.release(experiment="pilot-1", units=["u1"], reason="r")
    second = ledger.anchor_fault
    assert first is not None and second is not None
    assert second.since == first.since and second.head.seq == first.head.seq + 1
    assert ledger.read().anchor_lag == 2


def test_syncing_while_the_disk_still_fails_raises_and_changes_nothing(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    before = ledger.path.read_bytes()
    with pytest.raises(LedgerAnchorError, match="cannot be written") as raised:
        ledger.sync_anchor()
    assert raised.value.why == "OSError: No space left on device"
    assert ledger.path.read_bytes() == before  # appends nothing
    assert ledger.anchor_fault is not None and anchored_seq(ledger) == 2


def test_syncing_when_the_disk_works_again_repairs_the_anchor_and_clears_the_fault(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    entry = ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    monkeypatch.undo()
    assert ledger.anchor_fault is not None
    assert ledger.sync_anchor() == Head(entry.seq, entry.hash)
    assert ledger.anchor_fault is None and anchored_seq(ledger) == entry.seq
    assert ledger.read().anchor_lag == 0 and ledger.verify().anchored


def test_the_next_successful_append_clears_the_fault_by_itself(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    monkeypatch.undo()
    ledger.release(experiment="pilot-1", units=["u1"], reason="r")
    assert ledger.anchor_fault is None and anchored_seq(ledger) == 4


def test_a_deliberate_reanchor_also_clears_the_fault(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded(ledger)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    monkeypatch.undo()
    ledger.reanchor(ledger.head())
    assert ledger.anchor_fault is None and anchored_seq(ledger) == 3


# --------------------------------------------------- what syncing must never do: bless a damaged ledger


def test_syncing_does_not_create_an_anchor_that_is_missing(ledger: Ledger) -> None:
    seeded(ledger)
    ledger.head_path.unlink()
    with pytest.raises(LedgerCorruptError, match="is missing"):
        ledger.sync_anchor()
    assert not ledger.head_path.exists()  # that takes the deliberate act of reanchor()


def test_syncing_refuses_a_ledger_that_was_cut_back_or_rewritten(ledger: Ledger) -> None:
    seeded(ledger)
    ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t")
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    ledger.path.write_bytes(b"".join(lines[:-1]))  # the last entry is removed: the anchor says 3
    with pytest.raises(LedgerCorruptError, match="removed from the end"):
        ledger.sync_anchor()
    assert anchored_seq(ledger) == 3  # the anchor was not "repaired" down to the shorter ledger


def test_syncing_refuses_an_unreadable_anchor(ledger: Ledger) -> None:
    seeded(ledger)
    ledger.head_path.write_bytes(b"not json")
    with pytest.raises(LedgerCorruptError, match="unreadable"):
        ledger.sync_anchor()
    assert ledger.head_path.read_bytes() == b"not json"


def test_syncing_a_ledger_that_does_not_exist_is_harmless(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "nothing" / "ledger.jsonl")
    assert ledger.sync_anchor().seq == 0
    assert not ledger.path.exists() and not ledger.head_path.exists()


def test_syncing_waits_for_the_lock_like_every_other_access(ledger: Ledger, tmp_path: Path) -> None:
    seeded(ledger)
    from filelock import FileLock

    impatient = Ledger(ledger.path, lock_timeout_s=0)
    with FileLock(ledger.lock_path), pytest.raises(LedgerLockTimeout):
        impatient.sync_anchor()
