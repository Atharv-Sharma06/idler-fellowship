"""``cb budget``: read-only commands, and the safety rails of grant / authorize.

Every ledger here lives under ``tmp_path``; no test touches a real ledger.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

import cascadebench.cli._common as common
from cascadebench.budget import Ledger


def _authorize(cli, ledger: Path, *extra: str, input: str | None = None):
    return cli(
        "budget", "authorize", "--ledger", str(ledger), "--experiment", "pilot-test",
        "--limit", "20", "--approved-by", "test owner",
        "--instruction", "test: authorize pilot-test up to 20 USD", *extra, input=input,
    )  # fmt: skip


def _grant(cli, ledger: Path, *extra: str, input: str | None = None):
    return cli(
        "budget", "grant", "--ledger", str(ledger), "--amount", "50", "--source", "test",
        "--ref", "test-credit-1", "--instruction", "test: grant 50 USD", *extra, input=input,
    )  # fmt: skip


def test_writes_are_refused_without_a_terminal(cli, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    for result in (
        _authorize(cli, ledger, input="pilot-test\n"),
        _grant(cli, ledger, input="test-credit-1\n"),
    ):
        assert result.exit_code == 3, result.output
        assert "not a terminal" in result.output
        assert "must never pass it" in result.output
    assert not ledger.exists()


def test_ledger_amount_and_instruction_are_required(cli, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    base = ["budget", "authorize", "--experiment", "e", "--limit", "1", "--approved-by", "me"]
    assert cli(*base, "--instruction", "x").exit_code == 2  # no --ledger
    assert cli(*base, "--ledger", str(ledger)).exit_code == 2  # no --instruction
    no_limit = ["budget", "authorize", "--ledger", str(ledger), "--experiment", "e",
                "--approved-by", "me", "--instruction", "x"]  # fmt: skip
    assert cli(*no_limit).exit_code == 2
    for bad in ("0", "-5", "abc", "1e3"):
        result = cli(*base, "--ledger", str(ledger), "--instruction", "x", "--limit", bad,
                     "--yes-i-am-the-user", input="e\n")  # fmt: skip
        assert result.exit_code == 2, (bad, result.output)
    assert not ledger.exists()


def test_a_wrong_confirmation_writes_nothing(cli, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    result = _authorize(cli, ledger, "--yes-i-am-the-user", input="pilot-tset\n")
    assert result.exit_code == 3
    assert "did not match" in result.output
    result = _authorize(cli, ledger, "--yes-i-am-the-user", input="")
    assert result.exit_code == 3
    assert not ledger.exists()


def test_owner_flag_with_matching_confirmation_records_on_a_temporary_ledger(
    cli, tmp_path: Path
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    assert _grant(cli, ledger, "--yes-i-am-the-user", input="test-credit-1\n").exit_code == 0
    result = _authorize(cli, ledger, "--yes-i-am-the-user", input="pilot-test\n")
    assert result.exit_code == 0, result.output
    book = Ledger(ledger)
    kinds = [type(entry.body).__name__ for entry in book.entries()]
    assert kinds == ["Grant", "Authorization"]
    balance = book.experiment_balance("pilot-test")
    assert balance.authorized_limit == Decimal("20")
    grant_entry = book.entries()[0]
    assert "test: grant 50 USD" in grant_entry.body.note


def test_interactive_terminal_confirmation(
    cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)
    ledger = tmp_path / "ledger.jsonl"
    assert _authorize(cli, ledger, input="wrong\n").exit_code == 3
    assert not ledger.exists()
    result = _authorize(cli, ledger, input="pilot-test\n")
    assert result.exit_code == 0, result.output
    assert Ledger(ledger).experiment_balance("pilot-test").authorized


def test_status_and_verify_are_read_only(cli, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    book = Ledger(ledger)
    book.grant(amount=Decimal("5"), source="test", ref="r1")
    before = ledger.read_bytes()
    head_before = book.head_path.read_bytes()
    status = cli("budget", "status", "--ledger", str(ledger))
    assert status.exit_code == 0, status.output
    assert "granted 5" in status.output
    verify = cli("budget", "verify", "--ledger", str(ledger))
    assert verify.exit_code == 0 and "ok" in verify.output
    assert ledger.read_bytes() == before
    assert book.head_path.read_bytes() == head_before


def test_verify_reports_tampering(cli, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    Ledger(ledger).grant(amount=Decimal("5"), source="test", ref="r1")
    ledger.write_bytes(ledger.read_bytes().replace(b'"5"', b'"500"'))
    result = cli("budget", "verify", "--ledger", str(ledger))
    assert result.exit_code == 1
    assert "PROBLEM" in result.output


def test_missing_ledger_is_an_error_not_an_empty_ledger(cli, tmp_path: Path) -> None:
    for command in ("status", "verify"):
        result = cli("budget", command, "--ledger", str(tmp_path / "typo.jsonl"))
        assert result.exit_code == 1
        assert "no ledger" in result.output
    assert not (tmp_path / "typo.jsonl").exists()


def test_estimate_of_a_paid_spec_is_labelled_as_an_assumption(
    cli, paid_spec: Path, tmp_path: Path
) -> None:
    result = cli("budget", "estimate", str(paid_spec))
    assert result.exit_code == 0, result.output
    assert "ASSUMPTION" in result.output
    assert "2 trial(s)" in result.output
    assert "= 1.6 / 5 USD" in result.output  # 2 x 0.80 expected, 2 x 2.50 upper
    assert "list price 4 / 20" in result.output
    ledger = tmp_path / "ledger.jsonl"
    gated = cli("budget", "estimate", str(paid_spec), "--ledger", str(ledger))
    assert "WOULD REFUSE" in gated.output
    assert not ledger.exists()
