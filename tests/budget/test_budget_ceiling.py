"""Reservations under an absolute ceiling and group limits (``Ledger.reserve_under_ceiling``).

The primitive was written for the model gateway, which has to bound spending by a number that is
not in the ledger.  These tests are at the budget level: every rule at its boundary, the
classification of refusals, groups of units, many processes at once, and a process killed at each
step of the append.
"""

from __future__ import annotations

import itertools
import multiprocessing
import os
import random
import signal
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from cascadebench.budget import (
    GroupLimit,
    Ledger,
    LedgerCorruptError,
    LedgerInvariantError,
    ReservationDenied,
    SpendNotAuthorized,
    group_totals,
    record_authorization,
    revoke_authorization,
)

D = Decimal
EXP = "pilot"
MODEL = "claude-opus-5-5"
JOIN_TIMEOUT_S = 180


def funded(path: Path, *, grant: str = "200", limit: str | None = "17") -> Ledger:
    ledger = Ledger(path, lock_timeout_s=120)
    if grant:
        ledger.grant(amount=D(grant), source="test credit", ref="g")
    if limit is not None:
        record_authorization(
            ledger, experiment=EXP, limit=D(limit), approved_by="t", instruction="unit test"
        )
    return ledger


def reserve(ledger: Ledger, unit: str, amount: str, ceiling: str = "17", **extra: Any) -> Any:
    return ledger.reserve_under_ceiling(
        experiment=EXP, units={unit: D(amount)}, basis="test", ceiling=D(ceiling), **extra
    )


def spend(ledger: Ledger, unit: str, amount: str, ref: str = "r") -> None:
    ledger.settle(
        experiment=EXP,
        unit=unit,
        amount=D(amount),
        model=MODEL,
        source="price_table",
        source_ref=ref,
    )


# ------------------------------------------------------------------------------ boundaries


def test_a_reservation_that_fits_is_recorded(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    entry = reserve(ledger, "u1", "1.5")
    assert entry.seq == 3
    assert ledger.state().total.reserved == D("1.5")


def test_the_ceiling_is_inclusive_to_the_last_microdollar(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "u1", "16.999999")
    reserve(ledger, "u2", "0.000001")  # exactly 17: allowed
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u3", "0.000001")  # one microdollar over
    assert denied.value.kinds == ("ceiling_exhausted",)
    assert ledger.state().total.reserved == D("17")


def test_the_ceiling_counts_spent_money_and_open_reservations_alike(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "u1", "10")
    spend(ledger, "u1", "10")  # now spent, not reserved
    reserve(ledger, "u2", "7")  # exactly 17 in total
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u3", "0.0000001")


def test_the_authorization_boundary_is_inclusive_and_exact(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="2")
    reserve(ledger, "u1", "1.9999999", ceiling="1000")
    reserve(ledger, "u2", "0.0000001", ceiling="1000")  # exactly the limit
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u3", "0.0000001", ceiling="1000")
    assert denied.value.kinds == ("authorization_exhausted",)


def test_the_available_balance_boundary_is_inclusive_and_exact(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", grant="3", limit="1000")
    reserve(ledger, "u1", "2.9999999", ceiling="1000")
    reserve(ledger, "u2", "0.0000001", ceiling="1000")
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u3", "0.0000001", ceiling="1000")
    assert denied.value.kinds == ("grant_exhausted",)


def test_the_ceiling_is_independent_of_a_larger_authorization(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="200")
    reserve(ledger, "u1", "10")
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u2", "7.01")
    assert denied.value.kinds == ("ceiling_exhausted",)
    assert isinstance(denied.value, SpendNotAuthorized)


def test_spend_of_other_experiments_and_adjustments_count_towards_the_ceiling(
    tmp_path: Path,
) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    record_authorization(
        ledger, experiment="other", limit=D("100"), approved_by="t", instruction="t"
    )
    ledger.record_spend(
        experiment="other",
        unit="x",
        amount=D("15"),
        model=MODEL,
        source="price_table",
        source_ref="r1",
    )
    ledger.adjust(amount=D("1"), reason="provider reports more", evidence="console")
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u1", "1.01")
    reserve(ledger, "u1", "1")


def test_an_overrun_is_spent_money_for_the_ceiling(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "u1", "1")
    spend(ledger, "u1", "3")  # the provider billed more than was reserved
    state = ledger.state()
    assert state.total.spent == D("3") and state.total.reserved == 0
    reserve(ledger, "u2", "14")
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u3", "0.000001")


@pytest.mark.parametrize(
    "bad", [0, -1, D("0"), D("-0.01"), 1.5, True, "abc", "1e1", None, D("NaN")]
)
def test_a_ceiling_that_is_not_a_positive_exact_amount_is_refused(tmp_path: Path, bad: Any) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    with pytest.raises(ValueError):
        ledger.reserve_under_ceiling(experiment=EXP, units={"u": D("1")}, basis="t", ceiling=bad)
    assert ledger.state().total.reserved == 0


def test_a_refusal_writes_nothing(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    before = (ledger.path.read_bytes(), ledger.head_path.read_bytes())
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u", "18")
    assert (ledger.path.read_bytes(), ledger.head_path.read_bytes()) == before


def test_the_rules_of_plain_reserve_still_apply(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    reserve(ledger, "u1", "1")
    with pytest.raises(LedgerInvariantError, match="already hold an open reservation"):
        reserve(ledger, "u1", "1")
    with pytest.raises(Exception, match="must be positive"):
        reserve(ledger, "u2", "0")


def test_a_tampered_ledger_is_refused_not_repaired(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    reserve(ledger, "u1", "1")
    ledger.path.write_bytes(ledger.path.read_bytes().replace(b'"1"', b'"0.001"', 1))
    with pytest.raises(LedgerCorruptError):
        reserve(ledger, "u2", "1")


# ---------------------------------------------------------------------------- classification


def test_authorization_problems_are_final_and_classified(tmp_path: Path) -> None:
    none = funded(tmp_path / "a.jsonl", limit=None)
    with pytest.raises(ReservationDenied) as denied:
        reserve(none, "u", "1")
    assert denied.value.kinds == ("no_authorization",) and not denied.value.transient

    revoked = funded(tmp_path / "b.jsonl")
    revoke_authorization(revoked, experiment=EXP, revoked_by="t", reason="test")
    with pytest.raises(ReservationDenied) as denied:
        reserve(revoked, "u", "1")
    assert denied.value.kinds == ("authorization_revoked",) and not denied.value.transient

    small = funded(tmp_path / "c.jsonl", limit="2")
    with pytest.raises(ReservationDenied) as denied:
        reserve(small, "u", "2.5")
    assert denied.value.kinds == ("authorization_exhausted",) and not denied.value.transient


def test_contention_is_transient_but_exhaustion_is_final(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl")
    reserve(ledger, "held", "10")  # another request in flight
    with pytest.raises(ReservationDenied) as busy:
        reserve(ledger, "u", "8")  # would fit if "held" were released
    assert busy.value.transient
    assert busy.value.ceiling == D("17")
    assert busy.value.reserved == D("10") and busy.value.spent == 0
    spend(ledger, "held", "10")
    with pytest.raises(ReservationDenied) as final:
        reserve(ledger, "u", "8")  # 10 are spent for good now
    assert not final.value.transient
    assert final.value.spent == D("10")


# -------------------------------------------------------------------------- group limits


def session_of(unit: str) -> str:
    return unit.split("/", 1)[0]


def in_session(name: str) -> GroupLimit:
    return GroupLimit(
        name=f"session:{name}", limit=D("2"), includes=lambda u: session_of(u) == name
    )


def test_a_group_limit_counts_spent_plus_reserved_of_its_own_units_only(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    a = [in_session("a")]
    reserve(ledger, "a/1", "1.5", group_limits=a)
    spend(ledger, "a/1", "0.5")  # 0.5 spent, 1.0 released
    reserve(ledger, "a/2", "1.5", group_limits=a)  # 0.5 + 1.5 = 2.0, exactly the limit
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "a/3", "0.000001", group_limits=a)
    assert denied.value.kinds == ("group_exhausted",)
    (group,) = denied.value.groups
    assert (group.name, group.limit, group.spent, group.reserved) == (
        "session:a",
        D("2"),
        D("0.5"),
        D("1.5"),
    )
    assert group.requested == D("0.000001")
    # another group, and ungrouped units, are not affected
    reserve(ledger, "b/1", "2", group_limits=[in_session("b")])
    reserve(ledger, "c/1", "5")


def test_a_unit_outside_the_group_is_never_checked_against_it(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "a/1", "2", group_limits=[in_session("a")])
    entry = reserve(ledger, "z/1", "9", group_limits=[in_session("a")])
    assert entry.body.units == {"z/1": D("9")}


def test_a_reservation_of_several_units_counts_only_the_units_of_the_group(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    group = [in_session("a")]
    ledger.reserve_under_ceiling(
        experiment=EXP,
        units={"a/1": D("1"), "b/1": D("9")},
        basis="t",
        ceiling=D("17"),
        group_limits=group,
    )
    with pytest.raises(ReservationDenied):
        ledger.reserve_under_ceiling(
            experiment=EXP,
            units={"a/2": D("1.5"), "b/2": D("1")},
            basis="t",
            ceiling=D("17"),
            group_limits=group,
        )


def test_the_group_limit_is_inclusive_to_the_last_microdollar(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    group = [in_session("a")]
    reserve(ledger, "a/1", "1.999999", group_limits=group)
    reserve(ledger, "a/2", "0.000001", group_limits=group)
    with pytest.raises(ReservationDenied):
        reserve(ledger, "a/3", "0.000001", group_limits=group)


def test_an_overrun_counts_in_full_against_the_group(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    group = [in_session("a")]
    reserve(ledger, "a/1", "0.5", group_limits=group)
    spend(ledger, "a/1", "1.9")  # billed far above the reservation
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "a/2", "0.2", group_limits=group)
    assert denied.value.groups[0].spent == D("1.9")


def test_group_contention_is_transient_and_group_exhaustion_is_final(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    group = [in_session("a")]
    reserve(ledger, "a/1", "1.5", group_limits=group)  # in flight
    with pytest.raises(ReservationDenied) as busy:
        reserve(ledger, "a/2", "1", group_limits=group)  # fits once a/1 is released
    assert busy.value.transient and busy.value.kinds == ("group_exhausted",)
    spend(ledger, "a/1", "1.5")
    with pytest.raises(ReservationDenied) as final:
        reserve(ledger, "a/2", "1", group_limits=group)
    assert not final.value.transient


def test_a_group_refusal_and_a_ceiling_refusal_can_happen_together(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    group = [in_session("a")]
    reserve(ledger, "x/1", "16")
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "a/1", "2.5", group_limits=group)
    assert set(denied.value.kinds) == {"ceiling_exhausted", "group_exhausted"}
    assert not denied.value.transient


def test_group_totals_agree_with_the_ledger(tmp_path: Path) -> None:
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "a/1", "1")
    spend(ledger, "a/1", "0.4")
    reserve(ledger, "a/2", "0.7")
    reserve(ledger, "b/1", "3")
    totals = group_totals(ledger.state(), EXP, lambda u: session_of(u) == "a")
    assert (totals.spent, totals.reserved, totals.units, totals.committed) == (
        D("0.4"),
        D("0.7"),
        2,
        D("1.1"),
    )
    nothing = group_totals(ledger.state(), EXP, lambda u: False)
    assert (nothing.spent, nothing.reserved, nothing.units) == (0, 0, 0)
    other = group_totals(ledger.state(), "someone-else", lambda u: True)
    assert other.units == 0


@pytest.mark.parametrize("limit", [0, -1, D("0"), 1.5, True, "x", None])
def test_a_group_limit_must_be_a_positive_exact_amount(limit: Any) -> None:
    with pytest.raises(ValueError):
        GroupLimit(name="g", limit=limit, includes=lambda u: True)
    with pytest.raises(ValueError):
        GroupLimit(name=" ", limit=D("1"), includes=lambda u: True)
    with pytest.raises(TypeError):
        GroupLimit(name="g", limit=D("1"), includes="not callable")  # type: ignore[arg-type]


# ------------------------------------------------------------------------------ randomised


def test_random_sequences_never_pass_the_ceiling_or_a_group_limit(tmp_path: Path) -> None:
    rng = random.Random(20261207)
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    ceiling = D("5")
    groups = {name: in_session(name) for name in "abc"}
    live: dict[str, str] = {}
    counter = itertools.count()
    for _ in range(600):
        action = rng.random()
        if action < 0.6 or not live:
            name = rng.choice("abc")
            unit = f"{name}/{next(counter)}"
            amount = D(rng.randint(1, 900)) / D(1000)
            try:
                reserve(
                    ledger, unit, str(amount), ceiling=str(ceiling), group_limits=[groups[name]]
                )
            except ReservationDenied:
                continue
            live[unit] = str(amount)
        else:
            unit = rng.choice(sorted(live))
            held = D(live.pop(unit))
            if rng.random() < 0.5:
                spend(
                    ledger,
                    unit,
                    str(held * D(rng.randint(0, 100)) / 100 or D("0.000001")),
                    ref=unit,
                )
            else:
                ledger.release(experiment=EXP, units=[unit], reason="test")
        state = ledger.state()
        assert state.total.spent + state.total.reserved <= ceiling
        for name in "abc":
            totals = group_totals(state, EXP, groups[name].includes)
            assert totals.committed <= groups[name].limit, name


# ------------------------------------------------------------------- many processes at once


def _race_worker(path: str, worker: int, attempts: int, start: Any, results: Any) -> None:
    ledger = Ledger(path, lock_timeout_s=120)
    group = GroupLimit(name="shared", limit=D("6"), includes=lambda u: u.startswith("g/"))
    start.wait(60)
    won = refused = 0
    problem = ""
    try:
        for index in range(attempts):
            for prefix in ("g/", "free/"):
                try:
                    ledger.reserve_under_ceiling(
                        experiment=EXP,
                        units={f"{prefix}w{worker}-{index}": D("0.7")},
                        basis="race",
                        ceiling=D("17"),
                        group_limits=[group],
                    )
                except ReservationDenied:
                    refused += 1
                else:
                    won += 1
    except Exception as exc:
        problem = f"{type(exc).__name__}: {exc}"
    finally:
        results.put((worker, won, refused, problem))


def test_processes_racing_can_never_pass_the_ceiling_or_the_group_limit(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = funded(path, limit="1000")
    workers, attempts = 8, 10
    context = multiprocessing.get_context("spawn")
    start, results = context.Event(), context.Queue()
    processes = [
        context.Process(target=_race_worker, args=(str(path), w, attempts, start, results))
        for w in range(workers)
    ]
    for process in processes:
        process.start()
    start.set()
    reports = [results.get(timeout=JOIN_TIMEOUT_S) for _ in processes]
    for process in processes:
        process.join(JOIN_TIMEOUT_S)
    assert [process.exitcode for process in processes] == [0] * workers
    assert [r[3] for r in reports] == [""] * workers
    won = sum(r[1] for r in reports)
    state = ledger.state()
    assert ledger.verify().ok
    assert state.total.reserved == D("0.7") * won
    assert state.total.reserved <= D("17")
    # 0.7 x 24 = 16.8 fits under 17; a 25th would not.  The group holds 8 x 0.7 = 5.6 of 6.
    assert won == 24
    shared = group_totals(state, EXP, lambda u: u.startswith("g/"))
    assert shared.committed == D("5.6")
    assert shared.units == 8


# ------------------------------------------------------------------------- crash safety

KILLER = textwrap.dedent(
    """
    import os, signal, sys
    from decimal import Decimal

    step, path = sys.argv[1], sys.argv[2]

    def die(*_a, **_k):
        os.kill(os.getpid(), signal.SIGKILL)

    from cascadebench.budget import ledger as L
    from cascadebench.budget.ledger import Ledger

    if step == "before_append":
        original = L._append_durably
        L._append_durably = lambda *a, **k: die()
    elif step == "torn_write":
        original = L._write_all

        def torn(fd, data):
            original(fd, bytes(data)[:25])
            die()

        L._write_all = torn
    elif step == "before_anchor":
        Ledger._write_anchor = lambda self, head: die()
    elif step == "after_anchor":
        original_fsync_dir = L._fsync_directory

        def fsync_dir(directory):
            original_fsync_dir(directory)  # the anchor is on disk
            die()

        L._fsync_directory = fsync_dir
    ledger = Ledger(path, lock_timeout_s=30)
    ledger.reserve_under_ceiling(
        experiment="pilot", units={"killed/1": Decimal("3")}, basis="t", ceiling=Decimal("17")
    )
    """
)


@pytest.mark.parametrize(
    ("step", "committed"),
    [
        ("before_append", False),
        ("torn_write", False),
        ("before_anchor", True),
        ("after_anchor", True),
    ],
)
def test_a_process_killed_at_any_step_leaves_a_ledger_that_still_enforces_the_ceiling(
    tmp_path: Path, step: str, committed: bool
) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = funded(path)
    script = tmp_path / "killer.py"
    script.write_text(KILLER)
    done = subprocess.run(
        [sys.executable, str(script), step, str(path)],
        capture_output=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        timeout=120,
        check=False,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr.decode()

    # The kernel dropped the lock with the process: the next caller is not blocked.
    reserved = ledger.state().total.reserved
    assert reserved == (D("3") if committed else D("0"))
    # The unit the dead process committed cannot be reserved twice, and the ceiling still sees it.
    if committed:
        with pytest.raises(LedgerInvariantError, match="already hold an open reservation"):
            reserve(ledger, "killed/1", "1")
    reserve(ledger, "later/1", "14")
    if committed:
        with pytest.raises(ReservationDenied):
            reserve(ledger, "later/2", "0.000001")
    else:
        reserve(ledger, "killed/1", "3")
    assert ledger.verify().ok
    state = ledger.state()
    assert state.total.reserved == D("17")
    assert state.total.reserved + state.total.spent <= D("17")
    if step == "torn_write":
        assert ledger.torn_path.exists()  # the fragment was quarantined, not silently dropped


def test_a_plain_reserve_is_counted_by_the_ceiling_but_is_not_stopped_by_it(tmp_path: Path) -> None:
    """The ceiling binds the callers of ``reserve_under_ceiling`` and is a number they bring.

    Another spender on the ledger (the runner's own conditions, which use ``reserve``) can reserve
    past it, as long as its experiment's authorization and the balance allow; what it holds is
    counted from then on.  This is why the experiment's authorization is the second, independent
    bound (docs/reviews/gateway_review.md, D2).
    """
    ledger = funded(tmp_path / "l.jsonl", limit="1000")
    ledger.reserve(experiment=EXP, units={"plain": D("20")}, basis="t")  # beyond 17: allowed
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u", "0.000001")
    # it would fit if the plain reservation were released, so the refusal is contention
    assert denied.value.kinds == ("ceiling_exhausted",) and denied.value.transient
