"""The spend gate: the default answer is no."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.budget import (
    Authorization,
    BudgetError,
    CostSource,
    EntryKind,
    Ledger,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerInvariantError,
    Reservation,
    SpendNotAuthorized,
    SpendPermit,
    check_spend,
    record_authorization,
    require_authorization,
    require_reservation,
    revoke_authorization,
)

D = Decimal


def approve(ledger: Ledger, experiment: str, limit: str) -> None:
    """Record an authorization on a temporary test ledger."""
    record_authorization(
        ledger,
        experiment=experiment,
        limit=D(limit),
        approved_by="tester",
        instruction="unit test on a ledger in a temporary directory",
    )


def gate(ledger: Ledger, experiment: str = "pilot-1", **estimates: str) -> SpendPermit:
    return require_authorization(
        ledger,
        experiment=experiment,
        estimates={unit: D(amount) for unit, amount in estimates.items()},
        basis="unit test",
    )


# ------------------------------------------------------------------ refusing by default


def test_an_empty_ledger_authorizes_nothing(ledger: Ledger) -> None:
    with pytest.raises(SpendNotAuthorized) as caught:
        gate(ledger, u1="0.01")
    error = caught.value
    assert isinstance(error, BudgetError)
    assert error.experiment == "pilot-1"
    assert error.requested == D("0.01")
    assert len(error.reasons) == 2
    assert "no authorization is on record" in error.reasons[0]
    assert "explicit instruction" in error.reasons[0]
    assert "available balance is 0 USD" in error.reasons[1]
    assert "pilot-1" in str(error)
    # The refusal recorded nothing: there is still no ledger file.
    assert not ledger.path.exists()
    assert ledger.entries() == ()


def test_credit_alone_authorizes_nothing(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    with pytest.raises(SpendNotAuthorized) as caught:
        gate(ledger, u1="0.01")
    assert len(caught.value.reasons) == 1
    assert "no authorization is on record" in caught.value.reasons[0]
    assert len(ledger.entries()) == 1


def test_an_authorization_without_credit_authorizes_nothing(ledger: Ledger) -> None:
    approve(ledger, "pilot-1", "50")
    with pytest.raises(SpendNotAuthorized) as caught:
        gate(ledger, u1="0.01")
    assert len(caught.value.reasons) == 1
    assert "available balance is 0 USD" in caught.value.reasons[0]


def test_an_authorization_for_another_experiment_does_not_count(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    for other in ("pilot-2", "Pilot-1", "pilot-1 ", "pilot"):
        with pytest.raises((SpendNotAuthorized, LedgerEntryError)):
            gate(ledger, other, u1="1")
    assert len(ledger.entries()) == 2


def test_the_estimate_must_fit_under_the_authorized_limit(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "10")
    with pytest.raises(SpendNotAuthorized) as caught:
        gate(ledger, u1="6", u2="4.01")  # 10.01 in total
    assert "authorization headroom is 10 USD" in caught.value.reasons[0]
    assert caught.value.requested == D("10.01")
    assert len(ledger.entries()) == 2
    permit = gate(ledger, u1="6", u2="4")  # exactly the limit is allowed
    assert permit.total == D("10")
    with pytest.raises(SpendNotAuthorized):
        gate(ledger, u3="0.01")  # and now nothing is left


def test_the_estimate_must_fit_in_the_available_balance(ledger: Ledger) -> None:
    ledger.grant(amount=D("5"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "100")
    with pytest.raises(SpendNotAuthorized) as caught:
        gate(ledger, u1="5.01")
    assert len(caught.value.reasons) == 1
    assert "available balance is 5 USD" in caught.value.reasons[0]
    assert gate(ledger, u1="5").total == D("5")


def test_money_reserved_by_one_experiment_is_not_available_to_another(ledger: Ledger) -> None:
    ledger.grant(amount=D("10"), source="test credit", ref="grant-1")
    approve(ledger, "a", "10")
    approve(ledger, "b", "10")
    gate(ledger, "a", u1="7")
    with pytest.raises(SpendNotAuthorized, match="available balance is 3 USD"):
        gate(ledger, "b", u1="3.5")
    gate(ledger, "b", u1="3")
    assert ledger.balance().available == 0


# ------------------------------------------------------------------------ passing the gate


def test_passing_the_gate_reserves_the_estimates(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    permit = require_authorization(
        ledger,
        experiment="pilot-1",
        estimates={"task-3/a0/opus": D("4.20"), "task-3/a0/haiku": D("0.30")},
        basis="pilot p90, 12 trials",
        note="first batch",
    )
    assert permit.dry_run is False
    assert permit.experiment == "pilot-1"
    assert dict(permit.estimates) == {"task-3/a0/haiku": D("0.3"), "task-3/a0/opus": D("4.2")}
    assert permit.total == D("4.5")
    assert permit.covers("task-3/a0/opus")
    assert not permit.covers("task-9/a0/opus")
    assert permit.cap_for("task-3/a0/opus") == D("4.2")
    with pytest.raises(SpendNotAuthorized, match="not covered"):
        permit.cap_for("task-9/a0/opus")

    entry = ledger.entries()[-1]
    assert entry.kind is EntryKind.RESERVATION
    assert (permit.reservation_seq, permit.reservation_hash) == (entry.seq, entry.hash)
    body = entry.body
    assert isinstance(body, Reservation)
    assert body.basis == "pilot p90, 12 trials"
    assert body.note == "first batch"
    assert dict(body.units) == dict(permit.estimates)

    balance = ledger.experiment_balance("pilot-1")
    assert (balance.reserved, balance.headroom, balance.available) == (
        D("4.5"),
        D("45.5"),
        D("45.5"),
    )
    assert ledger.balance().available == D("195.5")
    assert require_reservation(ledger, permit, "task-3/a0/opus") == D("4.2")


def test_headroom_shrinks_with_every_reservation_and_spend(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "10")
    gate(ledger, u1="4")
    gate(ledger, u2="4")
    with pytest.raises(SpendNotAuthorized, match="authorization headroom is 2 USD"):
        gate(ledger, u3="2.01")
    # u1 costs less than reserved: settling it frees the difference.
    ledger.settle(
        experiment="pilot-1",
        unit="u1",
        amount=D("1.5"),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref="jobs/t/u1",
    )
    assert ledger.experiment_balance("pilot-1").headroom == D("4.5")
    gate(ledger, u3="4.5")
    # Raising the limit is a new, explicit authorization for the new total.
    approve(ledger, "pilot-1", "12")
    assert ledger.experiment_balance("pilot-1").headroom == D("2")
    gate(ledger, u4="2")
    with pytest.raises(SpendNotAuthorized):
        gate(ledger, u5="0.01")


def test_a_unit_cannot_be_reserved_twice(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    gate(ledger, u1="4")
    with pytest.raises(LedgerInvariantError, match="already hold an open reservation"):
        gate(ledger, u1="4")
    ledger.release(experiment="pilot-1", units=["u1"], reason="runner restarted")
    gate(ledger, u1="4")  # after an explicit release the unit can be gated again


@pytest.mark.parametrize(
    "estimates",
    [
        {},
        {"u1": D("0")},
        {"u1": D("-1")},
        {"u1": 1.5},
        {"u1": "abc"},
        {"u1": D("NaN")},
        {"": D("1")},
        {"u1": None},
    ],
)
def test_estimates_must_be_positive_decimals_for_named_units(
    ledger: Ledger, estimates: dict[str, object]
) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    for dry_run in (False, True):
        with pytest.raises(LedgerEntryError):
            require_authorization(
                ledger,
                experiment="pilot-1",
                estimates=estimates,
                basis="t",
                dry_run=dry_run,  # type: ignore[arg-type]
            )
    assert len(ledger.entries()) == 2


def test_the_basis_of_the_estimate_is_required(ledger: Ledger) -> None:
    with pytest.raises(LedgerEntryError, match="basis"):
        require_authorization(ledger, experiment="pilot-1", estimates={"u1": D("1")}, basis=" ")
    with pytest.raises(TypeError, match="dry_run"):
        require_authorization(
            ledger,
            experiment="pilot-1",
            estimates={"u1": D("1")},
            basis="t",
            dry_run="no",  # type: ignore[arg-type]
        )


# --------------------------------------------------------------------------------- dry runs


def test_a_dry_run_needs_no_authorization_and_touches_nothing(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "nowhere" / "ledger.jsonl")
    permit = require_authorization(
        ledger,
        experiment="never-approved",
        estimates={"u1": D("1000000")},
        basis="dry run",
        dry_run=True,
    )
    assert permit.dry_run is True
    assert permit.reservation_seq is None
    assert permit.reservation_hash is None
    assert permit.total == D("1000000")
    # Nothing was read, written, locked or created.
    assert not (tmp_path / "nowhere").exists()
    assert list(tmp_path.iterdir()) == []


def test_a_dry_run_permit_cannot_be_used_to_spend(ledger: Ledger) -> None:
    permit = require_authorization(
        ledger, experiment="pilot-1", estimates={"u1": D("1")}, basis="dry run", dry_run=True
    )
    assert not permit.covers("u1")
    with pytest.raises(SpendNotAuthorized, match="dry-run permit"):
        permit.cap_for("u1")
    with pytest.raises(SpendNotAuthorized, match="dry-run permit"):
        require_reservation(ledger, permit, "u1")


def test_a_dry_run_works_even_on_a_ledger_that_is_corrupt(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    ledger.path.write_bytes(b"garbage\n")
    permit = require_authorization(
        ledger, experiment="pilot-1", estimates={"u1": D("1")}, basis="dry run", dry_run=True
    )
    assert permit.dry_run
    with pytest.raises(LedgerCorruptError):  # the real gate refuses on the same ledger
        require_authorization(ledger, experiment="pilot-1", estimates={"u1": D("1")}, basis="t")


def test_check_spend_reports_without_raising_or_writing(ledger: Ledger) -> None:
    decision = check_spend(ledger, experiment="pilot-1", amount=D("5"))
    assert not decision.allowed
    assert len(decision.reasons) == 2
    assert not ledger.path.exists()

    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    before = ledger.path.read_bytes()
    allowed = check_spend(ledger, experiment="pilot-1", amount=D("50"))
    assert allowed.allowed
    assert (allowed.authorized_limit, allowed.headroom, allowed.available) == (
        D("50"),
        D("50"),
        D("200"),
    )
    assert allowed.reasons == ()
    refused = check_spend(ledger, experiment="pilot-1", amount=D("50.01"))
    assert not refused.allowed
    assert ledger.path.read_bytes() == before
    with pytest.raises(LedgerEntryError, match="positive"):
        check_spend(ledger, experiment="pilot-1", amount=D("0"))
    with pytest.raises(LedgerEntryError, match="float"):
        check_spend(ledger, experiment="pilot-1", amount=5.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------- recording authorizations


def test_record_authorization_says_it_needs_the_users_explicit_instruction() -> None:
    doc = record_authorization.__doc__
    assert doc is not None
    assert "MAY ONLY BE CALLED ON THE USER'S EXPLICIT INSTRUCTION" in doc
    flat = " ".join(doc.split())
    assert "only way an authorization enters the ledger" in flat
    assert "replaces any earlier limit" in flat


def test_record_authorization_stores_who_approved_and_what_they_said(ledger: Ledger) -> None:
    entry = record_authorization(
        ledger,
        experiment="pilot-1",
        limit=D("20.00"),
        approved_by="the account owner",
        instruction="chat message, 2026-12-06 09:14: 'go ahead with the pilot, 20 dollars max'",
        note="first pilot",
    )
    body = entry.body
    assert isinstance(body, Authorization)
    assert entry.kind is EntryKind.AUTHORIZATION
    assert body.experiment == "pilot-1"
    assert body.limit == D("20")
    assert body.approved_by == "the account owner"
    assert "20 dollars max" in body.instruction
    assert body.note == "first pilot"
    assert ledger.experiment_balance("pilot-1").authorized_limit == D("20")
    # An authorization alone moves no money and grants no credit.
    assert ledger.balance().granted == 0
    assert ledger.balance().available == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"approved_by": ""},
        {"approved_by": "   "},
        {"instruction": ""},
        {"instruction": "\n"},
        {"experiment": ""},
        {"limit": D("-1")},
        {"limit": 20.0},
        {"limit": "twenty"},
        {"limit": None},
    ],
)
def test_record_authorization_requires_every_field(
    ledger: Ledger, kwargs: dict[str, object]
) -> None:
    arguments: dict[str, object] = {
        "experiment": "pilot-1",
        "limit": D("20"),
        "approved_by": "tester",
        "instruction": "unit test",
    }
    arguments.update(kwargs)
    with pytest.raises(LedgerEntryError):
        record_authorization(ledger, **arguments)  # type: ignore[arg-type]
    assert not ledger.path.exists()


def test_recording_the_same_approval_twice_does_not_double_it(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "20")
    approve(ledger, "pilot-1", "20")
    assert ledger.experiment_balance("pilot-1").authorized_limit == D("20")
    with pytest.raises(SpendNotAuthorized):
        gate(ledger, u1="20.01")
    assert gate(ledger, u1="20").total == D("20")


# ------------------------------------------------------------------------------ revocation


def test_revoking_stops_new_reservations_and_new_unit_launches(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    permit = gate(ledger, u1="5", u2="5")
    assert require_reservation(ledger, permit, "u1") == D("5")

    entry = revoke_authorization(
        ledger, experiment="pilot-1", revoked_by="the account owner", reason="stop everything"
    )
    assert isinstance(entry.body, Authorization)
    assert entry.body.limit == 0
    assert entry.body.instruction == "REVOKED: stop everything"

    with pytest.raises(SpendNotAuthorized, match="revoked"):
        gate(ledger, u3="0.01")
    # The permit obtained earlier no longer lets a unit start.
    with pytest.raises(SpendNotAuthorized, match="lowered or revoked"):
        require_reservation(ledger, permit, "u2")
    # What was already reserved stays on the books until settled or released.
    assert ledger.experiment_balance("pilot-1").reserved == D("10")
    with pytest.raises(LedgerEntryError, match="reason"):
        revoke_authorization(ledger, experiment="pilot-1", revoked_by="x", reason=" ")


def test_a_permit_is_rechecked_against_the_ledger(ledger: Ledger, make_ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    permit = gate(ledger, u1="5", u2="5")

    ledger.settle(
        experiment="pilot-1",
        unit="u1",
        amount=D("3"),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref="jobs/t/u1",
    )
    with pytest.raises(SpendNotAuthorized, match="no longer holds an open reservation"):
        require_reservation(ledger, permit, "u1")  # already settled: do not run it again
    assert require_reservation(ledger, permit, "u2") == D("5")
    with pytest.raises(SpendNotAuthorized, match="not covered"):
        require_reservation(ledger, permit, "u9")

    # A permit from one ledger is worthless against another.
    other = make_ledger("other")
    other.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(other, "pilot-1", "50")
    gate(other, u7="5")
    gate(other, u2="5")
    with pytest.raises(SpendNotAuthorized, match="not in this ledger"):
        require_reservation(other, permit, "u2")
    empty = make_ledger("empty")
    with pytest.raises(SpendNotAuthorized, match="not in this ledger"):
        require_reservation(empty, permit, "u2")


def test_a_corrupt_ledger_never_passes_the_gate(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    approve(ledger, "pilot-1", "50")
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data.replace(b'"limit":"50"', b'"limit":"5000"'))
    with pytest.raises(LedgerCorruptError):
        gate(ledger, u1="100")
    with pytest.raises(LedgerCorruptError):
        check_spend(ledger, experiment="pilot-1", amount=D("1"))
