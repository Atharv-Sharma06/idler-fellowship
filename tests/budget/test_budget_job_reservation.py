"""require_job_reservation: a whole job may start only on an open reservation of exactly its units.

Temporary ledgers only (pytest's tmp_path); the authorizations are test fixtures.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from decimal import Decimal

import pytest

from cascadebench.budget import (
    Ledger,
    SpendNotAuthorized,
    SpendPermit,
    record_authorization,
    require_authorization,
    require_job_reservation,
    revoke_authorization,
)

D = Decimal


def _funded(ledger: Ledger, limit: str = "10") -> None:
    ledger.grant(amount=D("50"), source="test credit", ref="grant-1")
    record_authorization(
        ledger,
        experiment="exp",
        limit=D(limit),
        approved_by="tester",
        instruction="unit test on a ledger in a temporary directory",
    )


def _permit(ledger: Ledger, note: str = "batch exp-b0001", **units: str) -> SpendPermit:
    return require_authorization(
        ledger,
        experiment="exp",
        estimates={unit: D(amount) for unit, amount in units.items()},
        basis="unit test",
        note=note,
    )


def test_exact_open_reservation_passes(ledger: Ledger) -> None:
    _funded(ledger)
    permit = _permit(ledger, a="1.25", b="0.75")
    assert require_job_reservation(ledger, permit, ["a", "b"], job="exp-b0001") == D("2.00")


@pytest.mark.parametrize(
    ("units", "match"),
    [
        (["a"], "also covers"),
        (["a", "b", "c"], "not covered"),
        (["a", "a", "b"], "twice"),
        ([], "names no unit"),
    ],
)
def test_units_must_be_exactly_the_permits(ledger: Ledger, units: list[str], match: str) -> None:
    _funded(ledger)
    permit = _permit(ledger, a="1", b="1")
    with pytest.raises(SpendNotAuthorized, match=match):
        require_job_reservation(ledger, permit, units)


def test_reservation_must_still_be_open(ledger: Ledger) -> None:
    _funded(ledger)
    permit = _permit(ledger, a="1", b="1")
    ledger.release(experiment="exp", units=["b"], reason="test")
    with pytest.raises(SpendNotAuthorized, match="no longer hold"):
        require_job_reservation(ledger, permit, ["a", "b"])


def test_revocation_stops_the_job(ledger: Ledger) -> None:
    _funded(ledger)
    permit = _permit(ledger, a="1")
    revoke_authorization(ledger, experiment="exp", revoked_by="tester", reason="test")
    with pytest.raises(SpendNotAuthorized, match="revoked"):
        require_job_reservation(ledger, permit, ["a"])


def test_permit_of_another_ledger_or_forged_amounts_is_refused(
    ledger: Ledger, make_ledger: Callable[[str], Ledger]
) -> None:
    _funded(ledger)
    other = make_ledger("other")
    _funded(other)
    permit = _permit(other, a="1")
    with pytest.raises(SpendNotAuthorized, match=r"not in this ledger|not a reservation"):
        require_job_reservation(ledger, permit, ["a"])
    real = _permit(ledger, a="1")
    forged = dataclasses.replace(real, estimates={"a": D("5")})
    with pytest.raises(SpendNotAuthorized, match="differ"):
        require_job_reservation(ledger, forged, ["a"])


def test_note_must_name_the_job_and_dry_runs_never_pass(ledger: Ledger) -> None:
    _funded(ledger)
    permit = _permit(ledger, note="cascadebench runner: run /x batch exp-b0001", a="1")
    require_job_reservation(ledger, permit, ["a"], job="exp-b0001")
    with pytest.raises(SpendNotAuthorized, match="does not name the job"):
        require_job_reservation(ledger, permit, ["a"], job="exp-b0002")
    dry = require_authorization(
        ledger, experiment="exp", estimates={"z": D("1")}, basis="t", dry_run=True
    )
    with pytest.raises(SpendNotAuthorized, match="dry-run"):
        require_job_reservation(ledger, dry, ["z"])
    with pytest.raises(SpendNotAuthorized, match="not a SpendPermit"):
        require_job_reservation(ledger, object(), ["a"])  # type: ignore[arg-type]
