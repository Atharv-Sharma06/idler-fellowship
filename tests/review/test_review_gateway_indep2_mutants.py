"""Killers of the mutants of the second independent review that the existing suites let survive.

The 22 mutants are in ``.scratch/indep2/mutants.py`` (applied to a copy of the source, never in
place); docs/reviews/gateway_independent_review.md has the table.  Each test names its mutant.
"""

# ruff: noqa: F405

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pytest
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import Ledger, LedgerLockTimeout, Usage
from cascadebench.budget.ceiling import ReservationDenied
from cascadebench.gateway.admission import BudgetController
from cascadebench.gateway.status import collect_status


def test_m10_a_settlement_survives_one_busy_ledger(make_config, price_table) -> None:
    """m10 (settlement never retried): one lock timeout must not leave the reservation open."""
    config = make_config()
    ledger = make_ledger(config.ledger, grant="17")
    controller = BudgetController(
        config=config, ledger=ledger, prices=price_table, sleep=lambda _s: None
    )
    ticket = controller.reserve(
        request_id=controller.new_request_id(),
        model="claude-sonnet-5-5",
        amount=D("0.5"),
        input_bound=100,
        max_tokens=100,
        basis="review",
    )
    real_settle = ledger.settle
    calls = {"n": 0}

    def busy_once(**kwargs: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise LedgerLockTimeout("synthetic: another process holds the ledger")
        return real_settle(**kwargs)

    ledger.settle = busy_once  # type: ignore[method-assign]
    settlement = controller.settle_exact(ticket, amount=D("0.1"), usage=Usage(output_tokens=1))
    assert calls["n"] == 2
    assert settlement.booked == D("0.1")
    state = Ledger(config.ledger).state()
    assert state.total.spent == D("0.1") and state.total.reserved == 0


def test_m12_contention_at_exactly_the_ceiling_is_transient(tmp_path: Path) -> None:
    """m12: spent + this request == ceiling, another reservation open: wait, do not stop."""
    ledger = make_ledger(tmp_path / "l.jsonl", grant="200", limit="17")
    ledger.record_spend(
        experiment=EXPERIMENT,
        unit="old",
        amount=D("16"),
        model="claude-sonnet-5-5",
        source="price_table",
        source_ref="review",
    )
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT, units={"open": D("0.5")}, basis="review", ceiling=D(17)
    )
    with pytest.raises(ReservationDenied) as denied:
        ledger.reserve_under_ceiling(
            experiment=EXPERIMENT, units={"next": D("1")}, basis="review", ceiling=D(17)
        )
    assert "ceiling_exhausted" in denied.value.kinds
    assert denied.value.transient is True


def test_m17_the_new_anchor_is_fsynced_before_it_replaces_the_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """m17: an anchor renamed into place before its bytes are durable can be empty after a crash."""
    import cascadebench.budget.ledger as ledger_module

    ledger = make_ledger(tmp_path / "l.jsonl", grant="17")
    synced: list[str] = []
    real_fsync = os.fsync

    def recording(fd: int) -> None:
        synced.append(str(Path(f"/proc/self/fd/{fd}").readlink()))
        real_fsync(fd)

    monkeypatch.setattr(ledger_module.os, "fsync", recording)
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT, units={"u": D("1")}, basis="review", ceiling=D(17)
    )
    temporary = f"{ledger.head_path.name}.{os.getpid()}.tmp"
    assert any(Path(path).name == temporary for path in synced), synced


def test_m18_status_available_counts_open_reservations(make_config) -> None:
    """m18: the runner starts a batch on ``available_under_ceiling_usd``; it must net reservations."""
    config = make_config()
    ledger = make_ledger(config.ledger, grant="17")
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT,
        units={"gw/deadbeef/1/claude-sonnet-5-5/t": D("3")},
        basis="review",
        ceiling=D(17),
    )
    status = collect_status(config)
    assert Decimal(status["available_under_ceiling_usd"]) == D("14")
    assert Decimal(status["available_usd"]) == D("14")


def test_m21_well_formed_provider_5xx_feed_the_breaker(start_gateway: Factory) -> None:
    """m21: a run of 529/500 answers (released as unbilled) must still trip the breaker."""
    h = start_gateway(grant="17", max_consecutive_upstream_failures=2)
    overloaded = provider_error("overloaded_error", "busy")
    h.mock.script(Reply(status=529, body=overloaded), Reply(status=500, body=overloaded))
    assert h.post().status_code == 529
    assert h.post().status_code == 500
    assert h.spent() == 0 and h.reserved() == 0
    assert h.status()["halted"]
    third = h.post()
    assert third.headers["x-cascadebench-refusal"] == "halted"
    assert len(h.mock.messages) == 2
