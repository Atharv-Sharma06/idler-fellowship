"""Review: the ledger detects tampering, fails closed, and keeps money exact.

Temporary ledgers only; authorizations on them are fixtures, never approvals.
"""

from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.budget import (
    CostSource,
    Ledger,
    LedgerCorruptError,
    LedgerEntryError,
    SpendNotAuthorized,
    record_authorization,
    require_authorization,
)


def _ledger(tmp_path: Path, limit: str = "10") -> Ledger:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.grant(amount=Decimal("20"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger, experiment="r1-l", limit=Decimal(limit), approved_by="pytest", instruction="fixture"
    )
    return ledger


def _reserve_and_spend(ledger: Ledger, unit: str, reserve: str, spend: str) -> None:
    require_authorization(ledger, experiment="r1-l", estimates={unit: Decimal(reserve)}, basis="b")
    ledger.settle(
        experiment="r1-l",
        unit=unit,
        amount=Decimal(spend),
        model="m",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref=f"job/{unit}",
    )


def test_removing_the_last_spend_is_detected(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    _reserve_and_spend(ledger, "u1", "3", "2.5")
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    ledger.path.write_bytes(b"".join(lines[:-2]))  # drop the spend and its release
    with pytest.raises(LedgerCorruptError, match="truncation"):
        ledger.state()
    with pytest.raises(LedgerCorruptError):
        require_authorization(ledger, experiment="r1-l", estimates={"u2": Decimal("1")}, basis="b")


def test_cutting_the_last_line_in_half_is_not_taken_for_a_torn_append(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    _reserve_and_spend(ledger, "u1", "3", "2.5")
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data[: len(data) - 40])
    with pytest.raises(LedgerCorruptError):
        require_authorization(ledger, experiment="r1-l", estimates={"u2": Decimal("1")}, basis="b")
    assert not ledger.torn_path.exists()  # nothing was "repaired" away


def test_editing_an_amount_breaks_the_chain(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    _reserve_and_spend(ledger, "u1", "3", "2.5")
    ledger.path.write_bytes(ledger.path.read_bytes().replace(b'"2.5"', b'"0.5"'))
    report = ledger.verify()
    assert not report.ok
    with pytest.raises(LedgerCorruptError):
        ledger.state()


def test_lost_anchor_blocks_every_reservation(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.head_path.unlink()
    with pytest.raises(LedgerCorruptError, match="anchor"):
        require_authorization(ledger, experiment="r1-l", estimates={"u": Decimal("1")}, basis="b")


def test_restoring_ledger_and_anchor_together_needs_an_external_head(tmp_path: Path) -> None:
    """Known limit (budget/chain.py docstring): rolling back BOTH files is invisible
    to the ledger alone; a head kept elsewhere exposes it."""
    ledger = _ledger(tmp_path)
    backup = tmp_path / "backup"
    backup.mkdir()
    shutil.copy2(ledger.path, backup / "l")
    shutil.copy2(ledger.head_path, backup / "h")
    _reserve_and_spend(ledger, "u1", "3", "2.5")
    head = ledger.head()
    shutil.copy2(backup / "l", ledger.path)
    shutil.copy2(backup / "h", ledger.head_path)
    assert ledger.verify().ok  # undetectable from the two files alone
    assert not ledger.verify(expected_head=head).ok


def test_overrun_is_booked_in_full_and_closes_the_gate(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, limit="4")
    _reserve_and_spend(ledger, "u1", "3", "4.5")  # Claude Code went past its cap
    balance = ledger.experiment_balance("r1-l")
    assert (
        balance.spent == Decimal("4.5")
        and balance.reserved == 0
        and balance.overrun == Decimal("1.5")
    )
    with pytest.raises(SpendNotAuthorized):
        require_authorization(
            ledger, experiment="r1-l", estimates={"u2": Decimal("0.01")}, basis="b"
        )


def test_amounts_stay_exact_decimals(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    for index in range(10):
        _reserve_and_spend(ledger, f"u{index}", "0.2", "0.1")
    assert ledger.experiment_balance("r1-l").spent == Decimal("1.0")
    with pytest.raises(LedgerEntryError, match="float"):
        require_authorization(ledger, experiment="r1-l", estimates={"f": 0.1}, basis="b")  # type: ignore[dict-item]
    for bad in ("0", "-1"):
        with pytest.raises(LedgerEntryError, match="positive"):
            require_authorization(
                ledger, experiment="r1-l", estimates={"z": Decimal(bad)}, basis="b"
            )
