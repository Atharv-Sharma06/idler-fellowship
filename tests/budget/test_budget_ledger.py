"""The ledger file: appends, balances, crash tolerance and tamper detection on disk."""

from __future__ import annotations

import errno
import json
import multiprocessing
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from filelock import FileLock

import cascadebench.budget.ledger as ledger_module
from cascadebench.budget import (
    EMPTY_HEAD,
    GENESIS_HASH,
    Adjustment,
    Authorization,
    CostSource,
    EntryKind,
    Grant,
    Head,
    Ledger,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerInvariantError,
    LedgerLockTimeout,
    Release,
    Reservation,
    Spend,
    SpendNotAuthorized,
    Usage,
    record_authorization,
    require_authorization,
    verify_ledger,
)
from cascadebench.budget.entries import seal

D = Decimal


def seed(
    ledger: Ledger, *, grant: str = "200", limit: str = "50", experiment: str = "pilot-1"
) -> None:
    """Give a temporary test ledger some credit and an authorization."""
    ledger.grant(amount=D(grant), source="test credit", ref="grant-1")
    record_authorization(
        ledger,
        experiment=experiment,
        limit=D(limit),
        approved_by="tester",
        instruction="unit test on a ledger in a temporary directory",
    )


def spend(
    ledger: Ledger, unit: str, amount: str, *, ref: str | None = None, experiment: str = "pilot-1"
):
    return ledger.record_spend(
        experiment=experiment,
        unit=unit,
        amount=D(amount),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref=ref if ref is not None else f"jobs/test/{unit}/result.json",
    )


def files_in(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()} if directory.exists() else set()


# ------------------------------------------------------------------------------ basics


def test_reading_a_ledger_that_does_not_exist_gives_an_empty_one_and_creates_nothing(
    tmp_path: Path,
) -> None:
    ledger = Ledger(tmp_path / "not-yet" / "ledger.jsonl")
    state = ledger.state()
    assert (
        state.total.granted,
        state.total.spent,
        state.total.reserved,
        state.total.available,
    ) == (
        0,
        0,
        0,
        0,
    )
    assert ledger.entries() == ()
    assert ledger.head() == EMPTY_HEAD
    assert ledger.balance().available == 0
    assert ledger.experiment_balance("anything").authorized is False
    report = ledger.verify()
    assert report.ok
    assert report.entries == 0
    assert not (tmp_path / "not-yet").exists()


def test_appends_are_numbered_chained_timestamped_and_anchored(ledger: Ledger) -> None:
    first = ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    second = record_authorization(
        ledger, experiment="pilot-1", limit=D("50"), approved_by="tester", instruction="unit test"
    )
    third = ledger.reserve(experiment="pilot-1", units={"u1": D("5")}, basis="test")
    assert [entry.seq for entry in (first, second, third)] == [1, 2, 3]
    assert first.prev == GENESIS_HASH
    assert second.prev == first.hash
    assert third.prev == second.hash
    assert [entry.kind for entry in (first, second, third)] == [
        EntryKind.GRANT,
        EntryKind.AUTHORIZATION,
        EntryKind.RESERVATION,
    ]
    # The injected clock starts at noon and ticks one second per entry.
    assert first.ts == datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
    assert third.ts == datetime(2026, 12, 5, 12, 0, 2, tzinfo=UTC)

    assert ledger.entries() == (first, second, third)
    raw = ledger.path.read_bytes()
    assert raw == b"".join(entry.to_line() + b"\n" for entry in (first, second, third))
    assert raw.isascii()
    assert ledger.head() == Head(3, third.hash)
    assert json.loads(ledger.head_path.read_text()) == {"seq": 3, "hash": third.hash}
    assert files_in(ledger.path.parent) == {
        "ledger.jsonl",
        "ledger.jsonl.head",
        "ledger.jsonl.lock",
    }
    report = ledger.verify()
    assert report.ok
    assert report.anchored
    assert report.entries == 3
    assert report.head == Head(3, third.hash)


def test_a_second_ledger_object_sees_what_the_first_wrote(ledger: Ledger) -> None:
    seed(ledger)
    again = Ledger(str(ledger.path))  # a plain string path works too
    assert again.entries() == ledger.entries()
    assert again.balance() == ledger.balance()
    again.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="test")
    assert len(ledger.entries()) == 3


@pytest.mark.parametrize("timeout", [-1, 1.5, "30", True])
def test_lock_timeout_must_be_a_whole_number_of_seconds(tmp_path: Path, timeout: object) -> None:
    with pytest.raises(ValueError, match="lock_timeout_s"):
        Ledger(tmp_path / "ledger.jsonl", lock_timeout_s=timeout)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------- balances


def test_balances_in_total_and_per_experiment(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    ledger.grant(amount=D("25.50"), source="second top-up", ref="grant-2")
    for name, limit in (("pilot", "30"), ("main", "150")):
        record_authorization(
            ledger, experiment=name, limit=D(limit), approved_by="tester", instruction="unit test"
        )
    ledger.reserve(experiment="pilot", units={"p1": D("4"), "p2": D("4"), "p3": D("4")}, basis="t")
    ledger.reserve(experiment="main", units={"m1": D("20")}, basis="t")
    spend(ledger, "p1", "2.75", experiment="pilot")  # within its reservation of 4
    ledger.release(experiment="pilot", units=["p1"], reason="finished")  # hands back 1.25
    spend(ledger, "p2", "5.10", experiment="pilot")  # 1.10 over its reservation
    ledger.adjust(
        amount=D("0.40"),
        reason="console shows more for the pilot workspace",
        evidence="test fixture",
        experiment="pilot",
        provider_figure=D("8.25"),
        ledger_figure=D("7.85"),
    )
    ledger.adjust(amount=D("-0.15"), reason="credit note", evidence="test fixture")

    total = ledger.balance()
    assert total.granted == D("225.5")
    # spends 2.75 + 5.10, adjustments +0.40 and -0.15
    assert total.spent == D("8.1")
    # p3 still holds 4, m1 holds 20
    assert total.reserved == D("24")
    assert total.available == D("193.4")

    pilot = ledger.experiment_balance("pilot")
    assert pilot.granted == pilot.authorized_limit == D("30")
    assert pilot.spent == D("8.25")
    assert pilot.reserved == D("4")
    assert pilot.headroom == D("17.75")
    assert pilot.available == D("17.75")
    assert pilot.overrun == D("1.1")

    main = ledger.experiment_balance("main")
    assert (main.granted, main.spent, main.reserved, main.headroom) == (
        D("150"),
        0,
        D("20"),
        D("130"),
    )
    assert main.available == D("130")

    state = ledger.state()
    assert state.unattributed_adjustments == D("-0.15")
    assert state.outstanding_units("pilot") == {"p3": D("4")}
    assert state.total.available == state.total.granted - state.total.spent - state.total.reserved


def test_experiment_available_is_capped_by_the_total_balance(ledger: Ledger) -> None:
    seed(ledger, grant="10", limit="500")
    balance = ledger.experiment_balance("pilot-1")
    assert balance.headroom == D("500")
    assert balance.available == D("10")
    assert ledger.experiment_balance("somebody-else").available == 0


def test_settle_records_the_spend_and_returns_the_rest(ledger: Ledger) -> None:
    seed(ledger)
    ledger.reserve(experiment="pilot-1", units={"u1": D("5"), "u2": D("5")}, basis="t")
    spent, released = ledger.settle(
        experiment="pilot-1",
        unit="u1",
        amount=D("3.20"),
        model="claude-opus-5-5",
        source="claude_code_estimate",
        source_ref="jobs/test/u1/result.json",
        usage=Usage(2_500, 25_000, 3_332_000, 118_000),
    )
    assert isinstance(spent.body, Spend)
    assert spent.body.source is CostSource.CLAUDE_CODE_ESTIMATE
    assert spent.body.usage == Usage(2_500, 25_000, 3_332_000, 118_000)
    assert released is not None
    assert isinstance(released.body, Release)
    assert dict(released.body.units) == {"u1": D("1.8")}
    assert released.seq == spent.seq + 1
    state = ledger.state()
    assert state.outstanding("pilot-1", "u1") == 0
    assert state.outstanding("pilot-1", "u2") == D("5")
    assert state.total.available == D("200") - D("3.2") - D("5")

    # Spending the whole reservation, or more, leaves nothing to release.
    exact, nothing = ledger.settle(
        experiment="pilot-1",
        unit="u2",
        amount=D("6"),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref="jobs/test/u2/result.json",
    )
    assert nothing is None
    assert ledger.state().total.reserved == 0
    assert ledger.experiment_balance("pilot-1").overrun == D("1")
    assert exact.seq == released.seq + 1


def test_release_by_unit_id_returns_whatever_is_open(ledger: Ledger) -> None:
    seed(ledger)
    ledger.reserve(
        experiment="pilot-1", units={"u1": D("5"), "u2": D("7"), "u3": D("2")}, basis="t"
    )
    spend(ledger, "u1", "1.5")
    entry = ledger.release(
        experiment="pilot-1", units=["u1", "u2", "never-reserved"], reason="run stopped"
    )
    assert entry is not None
    assert dict(entry.body.units) == {"u1": D("3.5"), "u2": D("7")}  # type: ignore[union-attr]
    assert ledger.state().outstanding_units("pilot-1") == {"u3": D("2")}

    before = ledger.path.read_bytes()
    assert ledger.release(experiment="pilot-1", units=["u1", "u2"], reason="again") is None
    assert ledger.path.read_bytes() == before  # nothing to release, nothing written

    partial = ledger.release(experiment="pilot-1", units={"u3": D("0.5")}, reason="partial")
    assert partial is not None
    assert ledger.state().outstanding("pilot-1", "u3") == D("1.5")
    with pytest.raises(LedgerInvariantError, match=r"only 1\.5 USD is reserved"):
        ledger.release(experiment="pilot-1", units={"u3": D("1.51")}, reason="too much")
    with pytest.raises(LedgerEntryError, match="not a string"):
        ledger.release(experiment="pilot-1", units="u3", reason="typo")


def test_a_spend_is_always_recorded_even_without_credit_or_authorization(ledger: Ledger) -> None:
    entry = spend(ledger, "rogue", "1.25", experiment="nobody-approved-this")
    assert entry.seq == 1
    state = ledger.state()
    assert state.total.spent == D("1.25")
    assert state.total.available == D("-1.25")
    experiment = state.experiment("nobody-approved-this")
    assert experiment.authorized is False
    assert experiment.overrun == D("1.25")
    assert experiment.available == D("-1.25")
    # From here on the gate refuses everything until someone sorts it out.
    with pytest.raises(SpendNotAuthorized):
        ledger.reserve(experiment="nobody-approved-this", units={"u": D("0.01")}, basis="t")


def test_recording_the_same_result_twice_is_refused_not_double_counted(ledger: Ledger) -> None:
    seed(ledger)
    spend(ledger, "u1", "2", ref="jobs/run-7/u1/result.json")
    with pytest.raises(LedgerInvariantError, match="already recorded"):
        spend(ledger, "u1", "2", ref="jobs/run-7/u1/result.json")
    spend(ledger, "u1", "2", ref="jobs/run-8/u1/result.json")  # a re-run of the unit is new spend
    assert ledger.balance().spent == D("4")
    with pytest.raises(LedgerInvariantError, match="cannot be granted twice"):
        ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    assert ledger.balance().granted == D("200")
    with pytest.raises(LedgerEntryError, match="unknown cost source"):
        ledger.record_spend(
            experiment="pilot-1",
            unit="u",
            amount=D("1"),
            model="m",
            source="hearsay",
            source_ref="r",
        )


def test_reconcile_total_appends_the_difference_to_the_provider_figure(ledger: Ledger) -> None:
    seed(ledger)
    spend(ledger, "u1", "3.20")
    spend(ledger, "u2", "1.10")
    entry = ledger.reconcile_total(
        provider_total=D("4.42"),
        reason="monthly reconciliation",
        evidence="Console cost page, read 2026-12-07",
    )
    body = entry.body
    assert isinstance(body, Adjustment)
    assert (body.amount, body.provider_figure, body.ledger_figure) == (
        D("0.12"),
        D("4.42"),
        D("4.3"),
    )
    assert body.experiment is None
    assert ledger.balance().spent == D("4.42")
    # Reconciling again against the same figure documents agreement and changes nothing.
    again = ledger.reconcile_total(
        provider_total=D("4.42"), reason="re-check", evidence="same page"
    )
    assert again.body.amount == 0  # type: ignore[union-attr]
    assert ledger.balance().spent == D("4.42")
    # The provider can also have charged less.
    lower = ledger.reconcile_total(
        provider_total=D("4.00"), reason="credit applied", evidence="invoice", experiment="pilot-1"
    )
    assert lower.body.amount == D("-0.3")  # type: ignore[union-attr]
    assert ledger.experiment_balance("pilot-1").spent == D("4")
    assert ledger.balance().spent == D("4.12")
    with pytest.raises(LedgerEntryError, match="float"):
        ledger.reconcile_total(provider_total=4.0, reason="r", evidence="e")  # type: ignore[arg-type]


# --------------------------------------------------------------- refused appends write nothing


def test_a_refused_append_leaves_every_file_untouched(ledger: Ledger) -> None:
    seed(ledger, grant="10", limit="8")
    ledger.reserve(experiment="pilot-1", units={"u1": D("5")}, basis="t")
    snapshot = {
        name: (ledger.path.parent / name).read_bytes() for name in files_in(ledger.path.parent)
    }

    attempts = [
        (
            lambda: ledger.reserve(experiment="pilot-1", units={"u2": D("3.01")}, basis="t"),
            SpendNotAuthorized,
        ),
        (
            lambda: ledger.reserve(experiment="other", units={"u2": D("1")}, basis="t"),
            SpendNotAuthorized,
        ),
        (
            lambda: ledger.reserve(experiment="pilot-1", units={"u1": D("1")}, basis="t"),
            LedgerInvariantError,
        ),
        (
            lambda: ledger.release(experiment="pilot-1", units={"u1": D("6")}, reason="r"),
            LedgerInvariantError,
        ),
        (lambda: ledger.grant(amount=D("1"), source="s", ref="grant-1"), LedgerInvariantError),
        (lambda: ledger.adjust(amount=D("-1"), reason="r", evidence="e"), LedgerInvariantError),
        (lambda: ledger.grant(amount=D("0"), source="s", ref="g"), LedgerEntryError),
        (lambda: ledger.append("grant"), LedgerInvariantError),  # type: ignore[arg-type]
    ]
    for attempt, error in attempts:
        with pytest.raises(error):
            attempt()
    assert {
        name: (ledger.path.parent / name).read_bytes() for name in files_in(ledger.path.parent)
    } == snapshot
    assert ledger.verify().ok


def test_append_many_checks_everything_before_writing_anything(ledger: Ledger) -> None:
    seed(ledger)
    before = ledger.path.read_bytes()
    good = Reservation(experiment="pilot-1", units={"u1": D("5")}, basis="t")
    bad = Release(experiment="pilot-1", units={"u1": D("9")}, reason="more than was reserved")
    with pytest.raises(LedgerInvariantError):
        ledger.append_many([good, bad])
    assert ledger.path.read_bytes() == before

    written = ledger.append_many(
        [good, Release(experiment="pilot-1", units={"u1": D("5")}, reason="cancelled")]
    )
    assert [entry.seq for entry in written] == [3, 4]
    assert written[1].prev == written[0].hash
    assert ledger.append_many([]) == ()
    assert ledger.verify().ok
    assert ledger.balance().reserved == 0


# ----------------------------------------------------------------------- crash tolerance


def test_an_unfinished_final_line_is_ignored_by_readers(ledger: Ledger) -> None:
    seed(ledger)
    committed = ledger.path.read_bytes()
    entries = ledger.entries()
    # What a third append would have written, had it finished.
    next_line = seal(
        seq=3,
        ts=datetime(2026, 12, 5, 13, 0, 0, tzinfo=UTC),
        prev=entries[-1].hash,
        body=Grant(amount=D("1"), source="never committed", ref="grant-2"),
    ).to_line()
    for cut in range(1, len(next_line) + 1):  # every point at which the write can stop
        ledger.path.write_bytes(committed + next_line[:cut])
        view = ledger.read()
        assert view.entries == entries
        assert view.torn_tail_bytes == cut
        assert view.state.total.granted == D("200")
        report = ledger.verify()
        assert report.ok
        assert report.torn_tail_bytes == cut
        assert report.entries == 2
    # Reading never repairs: the fragment is still there.
    assert ledger.path.read_bytes() == committed + next_line
    assert not ledger.torn_path.exists()


@pytest.mark.parametrize(
    "fragment", [b"{", b'{"body":{"amount":"1"', b"\x00\x00\x00\x00", b"garbage without newline"]
)
def test_the_next_writer_quarantines_the_fragment_and_carries_on(
    ledger: Ledger, fragment: bytes
) -> None:
    seed(ledger)
    committed = ledger.path.read_bytes()
    with ledger.path.open("ab") as handle:
        handle.write(fragment)

    entry = ledger.reserve(experiment="pilot-1", units={"u1": D("5")}, basis="after the crash")

    assert entry.seq == 3
    assert ledger.path.read_bytes() == committed + entry.to_line() + b"\n"
    report = ledger.verify()
    assert report.ok
    assert report.torn_tail_bytes == 0
    assert report.entries == 3
    quarantined = [json.loads(line) for line in ledger.torn_path.read_text().splitlines()]
    assert len(quarantined) == 1
    assert bytes.fromhex(quarantined[0]["hex"]) == fragment
    assert quarantined[0]["offset"] == len(committed)
    assert quarantined[0]["length"] == len(fragment)


def test_a_refused_append_does_not_touch_the_fragment(ledger: Ledger) -> None:
    seed(ledger)
    with ledger.path.open("ab") as handle:
        handle.write(b'{"torn":')
    damaged = ledger.path.read_bytes()
    with pytest.raises(SpendNotAuthorized):
        ledger.reserve(experiment="pilot-1", units={"u1": D("9999")}, basis="too much")
    assert ledger.path.read_bytes() == damaged
    assert not ledger.torn_path.exists()


def _die_in_the_middle_of_an_append(path: str, keep_bytes: int) -> None:
    """Child process: start an append, get ``keep_bytes`` of it onto disk, then die hard."""

    def write_a_part_then_die(fd: int, data: bytes) -> None:
        os.write(fd, bytes(data[:keep_bytes]))
        os._exit(77)  # no cleanup, no flush, no lock release: as close to a kill as it gets

    ledger_module._write_all = write_a_part_then_die
    Ledger(path).record_spend(
        experiment="pilot-1",
        unit="u-crash",
        amount=D("1.23"),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref="jobs/crash/result.json",
    )
    os._exit(0)  # not reached


@pytest.mark.parametrize("keep_bytes", [0, 1, 150, 10_000])
def test_a_writer_that_dies_mid_append_never_corrupts_the_ledger(
    ledger: Ledger, keep_bytes: int
) -> None:
    seed(ledger)
    committed = ledger.path.read_bytes()
    entries = ledger.entries()

    context = multiprocessing.get_context("spawn")
    child = context.Process(
        target=_die_in_the_middle_of_an_append, args=(str(ledger.path), keep_bytes)
    )
    child.start()
    child.join(timeout=60)
    assert child.exitcode == 77

    after_crash = ledger.path.read_bytes()
    assert after_crash.startswith(committed)
    torn = after_crash[len(committed) :]
    # 10,000 exceeds the line: the whole line minus nothing is on disk, but it was never
    # fsynced or anchored. With 0 bytes nothing was written at all.
    assert len(torn) <= keep_bytes

    view = ledger.read()  # the dead process's lock is gone and the ledger still reads
    if torn.endswith(b"\n"):
        # The complete line reached the file before the process died: it counts.
        assert len(view.entries) == 3
        assert view.torn_tail_bytes == 0
    else:
        assert view.entries == entries
        assert view.torn_tail_bytes == len(torn)
    assert ledger.verify().ok

    follow_up = spend(ledger, "u-after", "0.50")
    assert follow_up.seq == len(view.entries) + 1
    final = ledger.verify()
    assert final.ok
    assert final.torn_tail_bytes == 0
    assert ledger.torn_path.exists() == (len(torn) > 0 and not torn.endswith(b"\n"))


def test_a_failed_fsync_rolls_the_append_back(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(ledger)
    before = ledger.path.read_bytes()
    anchor_before = ledger.head_path.read_bytes()
    real_fsync = os.fsync
    calls = {"count": 0}

    def failing_fsync(fd: int) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError(errno.EIO, "simulated I/O error")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", failing_fsync)
    with pytest.raises(OSError, match="simulated I/O error"):
        spend(ledger, "u1", "1")
    monkeypatch.undo()

    assert ledger.path.read_bytes() == before  # the unsynced line was removed again
    assert ledger.head_path.read_bytes() == anchor_before
    assert ledger.verify().ok
    assert spend(ledger, "u1", "1").seq == 3  # and the ledger is still usable


def test_a_short_write_rolls_the_append_back(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(ledger)
    before = ledger.path.read_bytes()

    def disk_full(fd: int, data: bytes) -> None:
        os.write(fd, bytes(data[: len(data) // 2]))
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ledger_module, "_write_all", disk_full)
    with pytest.raises(OSError, match="No space left"):
        spend(ledger, "u1", "1")
    monkeypatch.undo()

    assert ledger.path.read_bytes() == before
    report = ledger.verify()
    assert report.ok
    assert report.torn_tail_bytes == 0


def test_a_lost_anchor_update_only_makes_the_anchor_lag(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    seed(ledger)
    anchor_before = ledger.head_path.read_bytes()

    def no_anchor(self: Ledger, head: Head) -> None:
        raise OSError(errno.EIO, "anchor write failed")

    monkeypatch.setattr(Ledger, "_write_anchor", no_anchor)
    with caplog.at_level("WARNING", logger="cascadebench.budget.ledger"):
        entry = spend(ledger, "u1", "1")  # succeeds: the entry itself is committed
    monkeypatch.undo()
    assert "could not update the head anchor" in caplog.text
    assert entry.seq == 3
    assert ledger.head_path.read_bytes() == anchor_before  # anchor still says 2
    assert ledger.verify().ok
    assert ledger.head() == Head(3, entry.hash)
    spend(ledger, "u2", "1")
    assert json.loads(ledger.head_path.read_text())["seq"] == 4  # the next append catches up


# ---------------------------------------------------------------------- tamper detection


def populated(ledger: Ledger) -> None:
    seed(ledger)
    ledger.reserve(experiment="pilot-1", units={"u1": D("5"), "u2": D("5")}, basis="t")
    spend(ledger, "u1", "3.20")
    ledger.release(experiment="pilot-1", units=["u1"], reason="finished")


def assert_refuses_everything(ledger: Ledger, match: str) -> None:
    damaged = ledger.path.read_bytes() if ledger.path.exists() else None
    for action in (
        ledger.read,
        ledger.state,
        ledger.balance,
        ledger.entries,
        ledger.head,
        lambda: ledger.experiment_balance("pilot-1"),
        lambda: spend(ledger, "u9", "1"),
        lambda: ledger.grant(amount=D("1000"), source="s", ref="grant-9"),
        lambda: require_authorization(
            ledger, experiment="pilot-1", estimates={"u9": D("0.01")}, basis="t"
        ),
    ):
        with pytest.raises(LedgerCorruptError, match=match):
            action()
    report = ledger.verify()
    assert not report.ok
    assert report.problems
    # Nothing was appended to, or repaired in, a ledger that fails verification.
    assert (ledger.path.read_bytes() if ledger.path.exists() else None) == damaged


def test_an_edited_amount_is_detected(ledger: Ledger) -> None:
    populated(ledger)
    data = ledger.path.read_bytes()
    assert data.count(b'"amount":"3.2"') == 1
    ledger.path.write_bytes(data.replace(b'"amount":"3.2"', b'"amount":"0.2"'))
    assert_refuses_everything(ledger, "line 4")
    assert "hash does not match" in ledger.verify().problems[0]


def test_an_edited_authorization_limit_is_detected(ledger: Ledger) -> None:
    populated(ledger)
    data = ledger.path.read_bytes()
    assert data.count(b'"limit":"50"') == 1
    ledger.path.write_bytes(data.replace(b'"limit":"50"', b'"limit":"5000"'))
    assert_refuses_everything(ledger, "line 2")


def test_a_removed_entry_is_detected(ledger: Ledger) -> None:
    populated(ledger)
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    ledger.path.write_bytes(b"".join(lines[:3] + lines[4:]))  # drop the spend
    assert_refuses_everything(ledger, "removed, inserted or reordered")


def test_entries_cut_off_the_end_are_detected_through_the_anchor(ledger: Ledger) -> None:
    populated(ledger)
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    ledger.path.write_bytes(b"".join(lines[:3]))  # the spend and the release are gone
    assert_refuses_everything(ledger, "truncation")


def test_a_ledger_cut_mid_line_is_truncation_not_a_crash(ledger: Ledger) -> None:
    populated(ledger)
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data[:-25])  # the last committed entry loses its tail
    assert_refuses_everything(ledger, "truncation")
    assert not ledger.torn_path.exists()


def test_a_deleted_ledger_file_is_detected_through_the_anchor(ledger: Ledger) -> None:
    populated(ledger)
    ledger.path.unlink()
    assert_refuses_everything(ledger, "truncation")
    assert not ledger.path.exists()


def test_a_ledger_that_lost_its_anchor_can_be_read_but_not_appended_to(ledger: Ledger) -> None:
    populated(ledger)
    saved_head = ledger.head()  # what a report or a commit message would have recorded
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    # An older copy of the ledger is put back, without its anchor file: two entries are gone.
    ledger.path.write_bytes(b"".join(lines[:3]))
    ledger.head_path.unlink()

    # The chain alone cannot tell: a shorter chain is still a chain.
    assert verify_ledger(ledger.path.read_bytes()).ok
    # Reading still works, and says that nothing vouches for the end of the file.
    view = ledger.read()
    assert len(view.entries) == 3
    assert view.anchored is False
    # But the ledger does not call itself healthy, and it accepts no new entries:
    # the spend that the lost entries recorded would otherwise be available again.
    plain = ledger.verify()
    assert not plain.ok
    assert plain.anchored is False
    assert plain.entries == 3
    assert "head anchor" in plain.problems[0]
    assert "is missing" in plain.problems[0]
    before = ledger.path.read_bytes()
    for action in (
        lambda: spend(ledger, "u9", "1"),
        lambda: ledger.grant(amount=D("1000"), source="s", ref="grant-9"),
        lambda: require_authorization(
            ledger, experiment="pilot-1", estimates={"u9": D("0.01")}, basis="t"
        ),
    ):
        with pytest.raises(LedgerCorruptError, match="is missing"):
            action()
    assert ledger.path.read_bytes() == before
    assert not ledger.head_path.exists()

    # A head recorded elsewhere shows what happened.
    checked = ledger.verify(expected_head=saved_head)
    assert any("truncation" in problem for problem in checked.problems)

    # Accepting the present state is a deliberate act that names the head being accepted.
    with pytest.raises(LedgerCorruptError, match="not at the stated head"):
        ledger.reanchor(saved_head)
    with pytest.raises(TypeError):
        ledger.reanchor((3, plain.head.hash))  # type: ignore[arg-type]
    ledger.reanchor(plain.head)
    assert ledger.verify().ok
    assert ledger.verify(expected_head=plain.head).ok
    assert not ledger.verify(expected_head=saved_head).ok  # the outside record still disagrees
    assert spend(ledger, "u9", "1").seq == 4


def test_reanchor_refuses_a_ledger_that_fails_verification(ledger: Ledger) -> None:
    populated(ledger)
    head = ledger.head()
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data.replace(b'"amount":"3.2"', b'"amount":"0.2"'))
    ledger.head_path.unlink()
    with pytest.raises(LedgerCorruptError, match="line 4"):
        ledger.reanchor(head)
    assert not ledger.head_path.exists()


def test_a_first_append_whose_anchor_was_lost_asks_for_reanchoring(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_anchor(self: Ledger, head: Head) -> None:
        raise OSError(errno.EIO, "anchor write failed")

    monkeypatch.setattr(Ledger, "_write_anchor", no_anchor)
    first = ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    monkeypatch.undo()
    assert first.seq == 1
    assert ledger.balance().granted == D("200")  # committed and readable
    with pytest.raises(LedgerCorruptError, match="is missing"):
        ledger.grant(amount=D("1"), source="s", ref="grant-2")
    ledger.reanchor(Head(1, first.hash))
    assert ledger.grant(amount=D("1"), source="s", ref="grant-2").seq == 2
    assert ledger.verify().ok


def test_reanchoring_an_empty_ledger_is_harmless(ledger: Ledger) -> None:
    ledger.reanchor(EMPTY_HEAD)
    assert ledger.verify().ok
    assert ledger.entries() == ()
    assert ledger.grant(amount=D("1"), source="s", ref="g").seq == 1


def test_a_rewritten_ledger_is_detected_through_the_anchor(ledger: Ledger, make_ledger) -> None:
    populated(ledger)
    forged = make_ledger("forged")
    seed(forged, limit="5000")  # same shape, a more generous authorization
    forged.reserve(experiment="pilot-1", units={"u1": D("5"), "u2": D("5")}, basis="t")
    spend(forged, "u1", "3.20")
    forged.release(experiment="pilot-1", units=["u1"], reason="finished")
    assert forged.verify().ok  # internally the forgery is a perfectly good ledger

    ledger.path.write_bytes(forged.path.read_bytes())  # swap it in, keep the real anchor
    assert_refuses_everything(ledger, "rewritten")


def test_an_unreadable_anchor_is_an_error_not_a_missing_anchor(ledger: Ledger) -> None:
    populated(ledger)
    for garbage in (b"", b"not json", b'{"seq": 3}', b'{"seq": "3", "hash": "x"}', b"\xff\xfe"):
        ledger.head_path.write_bytes(garbage)
        assert_refuses_everything(ledger, "head anchor .* is unreadable")
        assert "unreadable" in ledger.verify().problems[0]


def test_an_anchor_that_lags_behind_is_accepted_and_refreshed(ledger: Ledger) -> None:
    seed(ledger)
    old_anchor = ledger.head_path.read_bytes()
    spend(ledger, "u1", "1")
    ledger.head_path.write_bytes(old_anchor)  # as if the last anchor update had been lost
    assert ledger.verify().ok
    assert ledger.state().total.spent == D("1")
    spend(ledger, "u2", "1")
    assert json.loads(ledger.head_path.read_text())["seq"] == 4


def test_history_written_around_the_gate_is_refused(ledger: Ledger) -> None:
    # A reservation appended by other means, with a valid chain but no authorization behind it.
    seed(ledger, limit="1")
    entries = ledger.entries()
    rogue = seal(
        seq=3,
        ts=datetime(2026, 12, 5, 14, 0, 0, tzinfo=UTC),
        prev=entries[-1].hash,
        body=Reservation(experiment="pilot-1", units={"u1": D("150")}, basis="hand-written"),
    )
    with ledger.path.open("ab") as handle:
        handle.write(rogue.to_line() + b"\n")
    ledger.head_path.write_text(json.dumps({"seq": 3, "hash": rogue.hash}))
    assert_refuses_everything(ledger, "breaks an accounting rule")
    assert "was not authorized" in ledger.verify().problems[0]


def test_a_newline_terminated_damaged_line_is_not_tolerated(ledger: Ledger) -> None:
    seed(ledger)
    with ledger.path.open("ab") as handle:
        handle.write(b'{"this is": "not an entry"}\n')
    assert_refuses_everything(ledger, "line 3")


# --------------------------------------------------------------------------------- locking


def test_a_held_lock_makes_readers_and_writers_time_out(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    Ledger(path).grant(amount=D("1"), source="s", ref="g")
    impatient = Ledger(path, lock_timeout_s=0)
    with FileLock(impatient.lock_path):
        with pytest.raises(LedgerLockTimeout, match="could not lock"):
            impatient.state()
        with pytest.raises(LedgerLockTimeout):
            impatient.grant(amount=D("1"), source="s", ref="g2")
    assert impatient.balance().granted == D("1")  # free again once the lock is released
    assert issubclass(LedgerLockTimeout, TimeoutError)


def test_raw_authorization_entries_can_only_be_appended_deliberately(ledger: Ledger) -> None:
    # There is no convenience method on the ledger that records an approval.
    assert not hasattr(ledger, "authorize")
    assert not hasattr(ledger, "record_authorization")
    # The generic append still validates the entry like any other.
    with pytest.raises(LedgerEntryError):
        ledger.append(Authorization(experiment="e", limit=D("5"), approved_by="", instruction=""))


# ----------------------------------------------------------------------------------- paths


def test_the_ledger_path_is_absolute_and_follows_symbolic_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real = Ledger(real_dir / "ledger.jsonl")
    real.grant(amount=D("10"), source="s", ref="g1")

    # Reached through a symbolic link to the file, from another directory...
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "link.jsonl").symlink_to(real.path)
    through_link = Ledger(elsewhere / "link.jsonl")
    # ...it is the same ledger, with the same lock and anchor files.
    assert through_link.path == real.path
    assert through_link.lock_path == real.lock_path
    assert through_link.head_path == real.head_path
    through_link.grant(amount=D("5"), source="s", ref="g2")
    assert real.balance().granted == D("15")
    assert files_in(elsewhere) == {"link.jsonl"}

    # A relative path is pinned when the object is created; a later chdir cannot redirect it.
    monkeypatch.chdir(real_dir)
    relative = Ledger("ledger.jsonl")
    assert relative.path == real.path
    monkeypatch.chdir(elsewhere)
    relative.grant(amount=D("1"), source="s", ref="g3")
    assert real.balance().granted == D("16")
    assert files_in(elsewhere) == {"link.jsonl"}
    assert real.verify().ok
