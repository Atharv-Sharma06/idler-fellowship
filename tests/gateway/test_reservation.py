"""The gateway side of the budget primitive: reservations under an absolute ceiling.

The primitive itself (``Ledger.reserve_under_ceiling``) is public and is tested at the budget level
in ``tests/budget/test_budget_ceiling.py``.  These tests keep the gateway-facing scenarios, now
through the public API, and pin that the gateway no longer reaches into the ledger's internals.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import make_ledger

from cascadebench.budget import (
    Ledger,
    LedgerCorruptError,
    ReservationDenied,
    SpendNotAuthorized,
    record_authorization,
    revoke_authorization,
)

D = Decimal
EXP = "pilot"


def reserve_under_ceiling(ledger: Ledger, **kwargs):  # type: ignore[no-untyped-def]
    return ledger.reserve_under_ceiling(**kwargs)


def reserve(ledger: Ledger, unit: str, amount: str, ceiling: str = "17") -> None:
    reserve_under_ceiling(
        ledger, experiment=EXP, units={unit: D(amount)}, basis="test", ceiling=D(ceiling)
    )


def test_a_reservation_that_fits_is_recorded(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    reserve(ledger, "u1", "1.5")
    assert ledger.state().total.reserved == D("1.5")


def test_the_ceiling_is_inclusive_to_the_last_microdollar(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl", limit="1000")
    reserve(ledger, "u1", "16.999999")
    reserve(ledger, "u2", "0.000001")  # exactly 17: allowed
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u3", "0.000001")  # one microdollar over
    assert denied.value.kinds == ("ceiling_exhausted",)
    assert ledger.state().total.reserved == D("17")


def test_the_ceiling_is_independent_of_a_larger_authorization(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl", grant="200", limit="200")
    reserve(ledger, "u1", "10")
    with pytest.raises(ReservationDenied) as denied:
        reserve(ledger, "u2", "7.01")
    assert denied.value.kinds == ("ceiling_exhausted",)
    assert isinstance(denied.value, SpendNotAuthorized)


def test_spend_anywhere_on_the_ledger_counts_towards_the_ceiling(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl", limit="1000")
    record_authorization(
        ledger, experiment="other", limit=D("100"), approved_by="t", instruction="test"
    )
    ledger.record_spend(
        experiment="other",
        unit="x",
        amount=D("16"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="r1",
    )
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u1", "1.01")
    reserve(ledger, "u1", "1")


def test_authorization_rules_still_apply_and_are_classified(tmp_path: Path) -> None:
    no_auth = make_ledger(tmp_path / "a.jsonl", limit=None)
    with pytest.raises(ReservationDenied) as denied:
        reserve(no_auth, "u", "1")
    assert denied.value.kinds == ("no_authorization",) and not denied.value.transient

    revoked = make_ledger(tmp_path / "b.jsonl")
    revoke_authorization(revoked, experiment=EXP, revoked_by="t", reason="test")
    with pytest.raises(ReservationDenied) as denied:
        reserve(revoked, "u", "1")
    assert denied.value.kinds == ("authorization_revoked",) and not denied.value.transient

    small = make_ledger(tmp_path / "c.jsonl", limit="2")
    with pytest.raises(ReservationDenied) as denied:
        reserve(small, "u", "2.5")
    assert denied.value.kinds == ("authorization_exhausted",) and not denied.value.transient


def test_contention_is_transient_but_exhaustion_is_final(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    reserve(ledger, "held", "10")  # another request in flight
    with pytest.raises(ReservationDenied) as busy:
        reserve(ledger, "u", "8")  # would fit if "held" were released
    assert busy.value.transient
    ledger.settle(
        experiment=EXP,
        unit="held",
        amount=D("10"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="r",
    )
    with pytest.raises(ReservationDenied) as final:
        reserve(ledger, "u", "8")  # 10 are spent for good now
    assert not final.value.transient


def test_a_refusal_writes_nothing(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    before = ledger.path.read_bytes()
    with pytest.raises(ReservationDenied):
        reserve(ledger, "u", "18")
    assert ledger.path.read_bytes() == before


def test_a_tampered_ledger_is_refused_not_repaired(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    reserve(ledger, "u1", "1")
    raw = ledger.path.read_bytes().replace(b'"1"', b'"0.001"', 1)
    ledger.path.write_bytes(raw)
    with pytest.raises(LedgerCorruptError):
        reserve(ledger, "u2", "1")


def test_validation_of_the_ceiling_itself(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    for bad in (D("0"), D("-1")):
        with pytest.raises(ValueError):
            reserve_under_ceiling(
                ledger, experiment=EXP, units={"u": D("1")}, basis="t", ceiling=bad
            )
    with pytest.raises(ValueError):
        reserve_under_ceiling(
            ledger,
            experiment=EXP,
            units={"u": D("1")},
            basis="t",
            ceiling=1.5,  # type: ignore[arg-type]
        )


def test_threads_can_never_reserve_more_than_the_ceiling(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl", limit="1000")
    ceiling = D("17")
    won: list[str] = []
    lock = threading.Lock()

    def worker(number: int) -> None:
        mine = Ledger(ledger.path, lock_timeout_s=120)
        for index in range(8):
            unit = f"w{number}-{index}"
            try:
                reserve_under_ceiling(
                    mine, experiment=EXP, units={unit: D("1.3")}, basis="t", ceiling=ceiling
                )
            except ReservationDenied:
                continue
            with lock:
                won.append(unit)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert len(won) == 13  # 13 x 1.3 = 16.9 <= 17 < 18.2
    state = ledger.state()
    assert state.total.reserved == D("1.3") * 13
    assert state.total.reserved + state.total.spent <= ceiling
