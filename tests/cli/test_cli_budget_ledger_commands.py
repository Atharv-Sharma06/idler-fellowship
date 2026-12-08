"""``cb budget head | revoke | reconcile`` and the guarded ``--expected-head`` of ``verify``.

Every ledger here is a temporary file; no test touches a real ledger, and ``--yes-i-am-the-user``
is only ever passed against such a ledger (it is the test standing in for the owner's terminal).
Nothing here contacts a provider.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import cascadebench.cli._common as common
from cascadebench.budget import (
    Adjustment,
    Authorization,
    CostSource,
    Ledger,
    Usage,
    check_spend,
    record_authorization,
)

D = Decimal
OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HEAD_LINE = re.compile(r"^[0-9]+:[0-9a-f]{64}$", re.MULTILINE)


def spend(
    book: Ledger,
    experiment: str,
    unit: str,
    amount: str,
    model: str,
    *,
    tokens: tuple[int, int] | None = None,
    phantom: bool = False,
) -> None:
    book.record_spend(
        experiment=experiment,
        unit=unit,
        amount=D(amount),
        model=model,
        source=CostSource.ASSUMED_WORST_CASE if phantom else CostSource.PRICE_TABLE,
        source_ref=f"ref-{unit}",
        usage=None
        if tokens is None
        else Usage(uncached_input_tokens=tokens[0], output_tokens=tokens[1]),
    )


@pytest.fixture
def book(tmp_path: Path) -> Ledger:
    """pilot-a spent 0.40 (0.30 of it booked at a worst case), pilot-b 0.05: 0.45 in all.

    The requests the ledger booked from the provider's own usage: 1,500 input and 300 output
    tokens (opus 1,000 / 200, sonnet 500 / 100); the worst-case booking carries none.
    """
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.grant(amount=D("17"), source="test", ref="t-1")
    for name, limit in (("pilot-a", "10"), ("pilot-b", "5")):
        record_authorization(
            ledger,
            experiment=name,
            limit=D(limit),
            approved_by="pytest",
            instruction="fixture on a temporary ledger",
        )
    spend(ledger, "pilot-a", "u1", "0.10", OPUS, tokens=(1000, 200))
    spend(ledger, "pilot-a", "u2", "0.30", OPUS, phantom=True)
    spend(ledger, "pilot-b", "u3", "0.05", SONNET, tokens=(500, 100))
    return ledger


def files(book: Ledger) -> dict[str, bytes]:
    """Every file next to the ledger: bytes, to prove that a command wrote nothing."""
    return {p.name: p.read_bytes() for p in sorted(book.path.parent.iterdir()) if p.is_file()}


# ------------------------------------------------------------------ verify --expected-head (item 2)

BAD_HEADS = [
    "99999:deadbeef",  # the form of the runbook's rehearsal: a short hash
    "deadbeef",
    "",
    ":",
    "1:",
    ":" + "a" * 64,
    "1:" + "A" * 64,  # upper case
    "1:" + "a" * 63,
    "1:" + "a" * 65,
    "-1:" + "a" * 64,
    "1:" + "g" * 64,
    "²:" + "a" * 64,  # a digit that str.isdigit() accepts and int() does not
    "9" * 5000 + ":" + "a" * 64,  # a number too large to read
    "0:" + "a" * 64,  # an empty chain has the genesis hash only
    "1:" + "a" * 64 + ":2",
    "1\n2:" + "a" * 64,
]


@pytest.mark.parametrize("bad", BAD_HEADS, ids=range(len(BAD_HEADS)))
def test_a_malformed_expected_head_is_a_usage_error_not_a_traceback(
    cli: Any, book: Ledger, bad: str
) -> None:
    before = files(book)
    result = cli("budget", "verify", "--ledger", str(book.path), "--expected-head", bad)
    assert result.exit_code == 2, result.output
    lines = result.output.strip().splitlines()
    assert len(lines) == 1, result.output  # one line, no traceback
    assert "--expected-head must be SEQ:HASH" in lines[0] and "64 lowercase hex" in lines[0]
    assert "Traceback" not in result.output
    assert files(book) == before


def test_a_malformed_head_is_a_usage_error_even_when_the_ledger_is_missing(
    cli: Any, tmp_path: Path
) -> None:
    result = cli(
        "budget", "verify", "--ledger", str(tmp_path / "typo.jsonl"), "--expected-head", "x"
    )
    assert result.exit_code == 2 and "SEQ:HASH" in result.output
    assert not (tmp_path / "typo.jsonl").exists()


def test_wellformed_heads_still_say_ok_or_name_the_problem(cli: Any, book: Ledger) -> None:
    head = book.head()
    ok = cli(
        "budget", "verify", "--ledger", str(book.path), "--expected-head", f"{head.seq}:{head.hash}"
    )
    assert ok.exit_code == 0 and ok.output.strip().endswith("ok")
    wrong = cli("budget", "verify", "--ledger", str(book.path), "--expected-head", f"2:{'0' * 64}")
    assert wrong.exit_code == 1 and "PROBLEM" in wrong.output and "rewritten" in wrong.output
    longer = cli(
        "budget",
        "verify",
        "--ledger",
        str(book.path),
        "--expected-head",
        f"{head.seq + 5}:{'1' * 64}",
    )
    assert longer.exit_code == 1 and "truncation" in longer.output


def test_the_estimate_and_the_writes_report_a_corrupt_ledger_without_a_traceback(
    cli: Any, paid_spec: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every other place in cb budget where a user-supplied ledger reaches the budget package."""
    corrupt = tmp_path / "corrupt.jsonl"
    corrupt.write_text("this is not a ledger\n")
    gate = cli("budget", "estimate", str(paid_spec), "--ledger", str(corrupt))
    assert gate.exit_code == 1 and "Traceback" not in gate.output
    assert "the budget gate cannot read the ledger" in gate.output
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)
    for args, typed in (
        (("grant", "--amount", "5", "--source", "t", "--ref", "r1", "--instruction", "i"), "r1\n"),
        (
            (
                "authorize",
                "--experiment",
                "e",
                "--limit",
                "5",
                "--approved-by",
                "t",
                "--instruction",
                "i",
            ),
            "e\n",
        ),
    ):
        result = cli("budget", *args, "--ledger", str(corrupt), input=typed)
        assert result.exit_code == 1 and "Traceback" not in result.output, result.output
    assert corrupt.read_text() == "this is not a ledger\n"


# ------------------------------------------------------------------------ cb budget head (item 8)


def test_head_prints_the_line_that_verify_takes(cli: Any, book: Ledger) -> None:
    before = files(book)
    result = cli("budget", "head", "--ledger", str(book.path))
    assert result.exit_code == 0, result.output
    head = book.head()
    assert result.output.strip() == f"{head.seq}:{head.hash}"
    assert head.seq == len(book.entries()) == 6
    assert (
        cli(
            "budget", "verify", "--ledger", str(book.path), "--expected-head", result.output.strip()
        ).exit_code
        == 0
    )
    assert files(book) == before  # read-only, no lock file left behind


def test_head_json_is_machine_readable(cli: Any, book: Ledger) -> None:
    result = cli("budget", "head", "--ledger", str(book.path), "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    head = book.head()
    assert data == {
        "seq": head.seq,
        "hash": head.hash,
        "head": f"{head.seq}:{head.hash}",
        "entries": 6,
    }


def test_head_is_taken_from_the_ledger_as_it_is_now(cli: Any, book: Ledger) -> None:
    first = cli("budget", "head", "--ledger", str(book.path)).output.strip()
    spend(book, "pilot-b", "u9", "0.01", SONNET, tokens=(1, 1))
    second = cli("budget", "head", "--ledger", str(book.path)).output.strip()
    assert second != first and second.startswith("7:")


def test_head_of_a_ledger_that_does_not_verify_is_not_printed(cli: Any, book: Ledger) -> None:
    book.path.write_bytes(book.path.read_bytes().replace(b'"17"', b'"170"'))
    result = cli("budget", "head", "--ledger", str(book.path))
    assert result.exit_code == 1 and "PROBLEM" in result.output
    assert HEAD_LINE.search(result.output) is None  # nothing that could be recorded as a head


def test_head_of_a_missing_ledger_is_an_error_and_creates_nothing(cli: Any, tmp_path: Path) -> None:
    result = cli("budget", "head", "--ledger", str(tmp_path / "typo.jsonl"))
    assert result.exit_code == 1 and "no ledger" in result.output
    assert list(tmp_path.iterdir()) == []


# ----------------------------------------------------------------------- cb budget revoke (item 8)


def test_revoke_appends_a_hash_chained_zero_limit_and_needs_no_confirmation(
    cli: Any, book: Ledger
) -> None:
    assert not common.stdin_is_tty()  # no terminal, no --yes-i-am-the-user: still works
    before = len(book.entries())
    result = cli(
        "budget", "revoke", "--ledger", str(book.path), "--experiment", "pilot-a",
        "--reason", "the pilot is over",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    entries = book.entries()
    assert len(entries) == before + 1
    body = entries[-1].body
    assert isinstance(body, Authorization)
    assert (body.experiment, body.limit) == ("pilot-a", D(0))
    assert body.instruction == "REVOKED: the pilot is over"
    assert entries[-1].prev == entries[-2].hash  # appended through the ledger API: chained
    assert book.verify().ok
    balance = book.experiment_balance("pilot-a")
    assert balance.authorized_limit == 0 and balance.spent == D("0.40")  # what was spent stays
    assert book.experiment_balance("pilot-b").authorized_limit == D("5")  # other experiments too
    assert "revoked" in result.output and "was 10 USD, now 0" in result.output


def test_a_revoked_experiment_can_reserve_nothing_more(cli: Any, book: Ledger) -> None:
    assert check_spend(book, experiment="pilot-a", amount=D("1")).allowed
    cli("budget", "revoke", "--ledger", str(book.path), "--experiment", "pilot-a")
    decision = check_spend(book, experiment="pilot-a", amount=D("1"))
    assert not decision.allowed and "revoked" in " ".join(decision.reasons)
    assert check_spend(book, experiment="pilot-b", amount=D("1")).allowed


def test_revoke_of_an_unknown_experiment_writes_nothing_and_says_what_exists(
    cli: Any, book: Ledger
) -> None:
    before = files(book)
    result = cli("budget", "revoke", "--ledger", str(book.path), "--experiment", "pilot-typo")
    assert result.exit_code == 1, result.output
    assert "no authorization is recorded for experiment 'pilot-typo'" in result.output
    assert "pilot-a, pilot-b" in result.output
    assert files(book) == before


def test_revoking_twice_writes_one_entry(cli: Any, book: Ledger) -> None:
    args = ("budget", "revoke", "--ledger", str(book.path), "--experiment", "pilot-a")
    assert cli(*args).exit_code == 0
    after_first = files(book)
    again = cli(*args)
    assert again.exit_code == 0 and "already revoked" in again.output
    assert files(book) == after_first


def test_revoke_of_a_missing_ledger_creates_nothing_and_an_empty_reason_is_a_usage_error(
    cli: Any, book: Ledger, tmp_path: Path
) -> None:
    missing = tmp_path / "elsewhere" / "typo.jsonl"
    result = cli("budget", "revoke", "--ledger", str(missing), "--experiment", "pilot-a")
    assert result.exit_code == 1 and "no ledger" in result.output
    assert not missing.parent.exists()
    before = files(book)
    empty = cli(
        "budget", "revoke", "--ledger", str(book.path), "--experiment", "pilot-a", "--reason", " "
    )
    assert empty.exit_code == 2 and files(book) == before


# --------------------------------------------------------------------- cb budget reconcile (item 8)


def reconcile(
    cli: Any, book: Ledger, cost: str, tokens_in: int, tokens_out: int, *extra: str, **kw: Any
):
    return cli(
        "budget", "reconcile", "--ledger", str(book.path), "--console-cost", cost,
        "--console-input-tokens", str(tokens_in), "--console-output-tokens", str(tokens_out),
        *extra, **kw,
    )  # fmt: skip


BOOKING = (
    "--evidence", "Console cost page, workspace test, CSV sha256 0",
    "--reason", "the Console is final",
    "--instruction", "test: reconcile against the Console",
)  # fmt: skip


@pytest.mark.parametrize(
    ("cost", "verdict", "exit_code"),
    [
        ("0.45", "OK", 0),  # the ledger's own figure
        ("0.15", "OK", 0),  # the phantom 0.30 was never billed: the lower end of the range
        ("0.13", "OK", 0),  # 0.15 - 0.02 tolerance
        ("0.47", "OK", 0),  # 0.45 + 0.02
        ("0.48", "OVER", 1),  # the provider charged more than the ledger records
        ("0.12", "UNDER", 1),  # less than even the exact spends
        ("5", "OVER", 1),
        ("0", "UNDER", 1),
    ],
)
def test_compare_gives_the_verdict_and_writes_nothing(
    cli: Any, book: Ledger, cost: str, verdict: str, exit_code: int
) -> None:
    before = files(book)
    result = reconcile(cli, book, cost, 1500, 300, "--compare")
    assert result.exit_code == exit_code, result.output
    assert f"VERDICT {verdict}" in result.output
    assert "the ledger records 0.45 USD spent" in result.output and "PHANTOM" in result.output
    assert "0.3 USD" in result.output  # the phantom part is named
    assert files(book) == before  # nothing written, no lock file, no prompt


def test_compare_prints_the_difference_to_the_console(cli: Any, book: Ledger) -> None:
    result = reconcile(cli, book, "0.64756", 1500, 300, "--compare")
    assert "difference Console - ledger: +0.19756 USD" in result.output
    below = reconcile(cli, book, "0.15", 1500, 300, "--compare")
    assert "difference Console - ledger: -0.3 USD" in below.output


@pytest.mark.parametrize(
    ("tokens_in", "tokens_out", "ok", "note"),
    [
        (1500, 300, True, "equal"),
        (1700, 350, True, "booked at a worst case"),  # more, up to the one worst-case request
        (1400, 300, False, "fewer tokens than the ledger saw billed"),
        (1500, 250, False, "fewer tokens than the ledger saw billed"),
    ],
)
def test_compare_checks_the_tokens(
    cli: Any, book: Ledger, tokens_in: int, tokens_out: int, ok: bool, note: str
) -> None:
    result = reconcile(cli, book, "0.45", tokens_in, tokens_out, "--compare")
    assert note in result.output
    assert (result.exit_code == 0) is ok, result.output
    assert ("VERDICT OK" in result.output) is ok
    if not ok:
        assert "VERDICT TOKENS_DIFFER" in result.output


def test_compare_flags_tokens_the_ledger_cannot_explain(cli: Any, tmp_path: Path) -> None:
    clean = Ledger(tmp_path / "clean.jsonl")
    clean.grant(amount=D("17"), source="test", ref="t-1")
    record_authorization(clean, experiment="e", limit=D("5"), approved_by="t", instruction="t")
    spend(clean, "e", "u1", "0.10", OPUS, tokens=(1000, 200))
    result = reconcile(cli, clean, "0.10", 1100, 200, "--compare")  # 100 tokens the ledger lacks
    assert result.exit_code == 1 and "VERDICT TOKENS_DIFFER" in result.output
    assert "no request was booked at a worst case" in result.output


def test_compare_narrows_the_tokens_to_a_model_and_the_cost_to_an_experiment(
    cli: Any, book: Ledger
) -> None:
    opus = reconcile(cli, book, "0.45", 1000, 200, "--compare", "--model", OPUS)
    assert opus.exit_code == 0, opus.output
    assert f"({OPUS})" in opus.output
    sonnet = reconcile(cli, book, "0.45", 500, 100, "--compare", "--model", SONNET)
    assert sonnet.exit_code == 0, sonnet.output
    unknown = reconcile(cli, book, "0.45", 10, 10, "--compare", "--model", "claude-nothing")
    assert unknown.exit_code == 1 and "ledger 0, Console 10" in unknown.output
    scoped = reconcile(cli, book, "0.05", 500, 100, "--compare", "--experiment", "pilot-b")
    assert scoped.exit_code == 0 and "experiment pilot-b" in scoped.output
    typo = reconcile(cli, book, "0.05", 500, 100, "--compare", "--experiment", "pilot-typo")
    assert typo.exit_code == 1 and "has no entry" in typo.output


def test_compare_needs_no_terminal_and_no_words_of_the_owner(cli: Any, book: Ledger) -> None:
    assert not common.stdin_is_tty()
    assert reconcile(cli, book, "0.45", 1500, 300, "--compare").exit_code == 0


def test_booking_is_refused_without_a_terminal_and_writes_nothing(cli: Any, book: Ledger) -> None:
    before = files(book)
    result = reconcile(cli, book, "0.64756", 1500, 300, *BOOKING, input="0.64756\n")
    assert result.exit_code == 3, result.output
    assert "not a terminal" in result.output and "must never pass it" in result.output
    assert files(book) == before


def test_a_wrong_confirmation_books_nothing(cli: Any, book: Ledger) -> None:
    before = files(book)
    wrong = reconcile(
        cli, book, "0.64756", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="0.6475\n"
    )
    assert wrong.exit_code == 3 and "did not match" in wrong.output
    none = reconcile(cli, book, "0.64756", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="")
    assert none.exit_code == 3
    assert files(book) == before


@pytest.mark.parametrize("missing", ["--evidence", "--reason", "--instruction"])
def test_booking_needs_the_evidence_the_reason_and_the_owners_words(
    cli: Any, book: Ledger, missing: str
) -> None:
    before = files(book)
    kept = list(BOOKING)
    at = kept.index(missing)
    del kept[at : at + 2]
    result = reconcile(
        cli, book, "0.64756", 1500, 300, *kept, "--yes-i-am-the-user", input="0.64756\n"
    )
    assert result.exit_code == 2 and f"{missing} is required to book" in result.output
    assert files(book) == before


def test_booking_appends_one_adjustment_through_reconcile_total(cli: Any, book: Ledger) -> None:
    before = len(book.entries())
    result = reconcile(
        cli, book, "0.64756", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="0.64756\n"
    )
    assert result.exit_code == 0, result.output
    assert "About to append" in result.output and "adjustment +0.19756 USD" in result.output
    entries = book.entries()
    assert len(entries) == before + 1
    body = entries[-1].body
    assert isinstance(body, Adjustment)
    assert (body.provider_figure, body.ledger_figure, body.amount) == (
        D("0.64756"),
        D("0.45"),
        D("0.19756"),
    )
    assert body.experiment is None  # the whole ledger
    assert body.evidence == "Console cost page, workspace test, CSV sha256 0"
    assert body.reason == "the Console is final"
    # the note keeps the owner's words and the comparison the owner saw (the Console is above the
    # ledger by more than the tolerance here: OVER)
    assert "test: reconcile against the Console" in body.note and "verdict OVER" in body.note
    assert "ledger 1500 / 300" in body.note
    assert entries[-1].prev == entries[-2].hash and book.verify().ok
    assert book.balance().spent == D("0.64756")
    # the same figure again documents the agreement: a zero adjustment
    again = reconcile(
        cli, book, "0.64756", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="0.64756\n"
    )
    assert again.exit_code == 0
    assert book.entries()[-1].body.amount == 0
    assert reconcile(cli, book, "0.64756", 1500, 300, "--compare").exit_code == 0


def test_booking_downward_hands_the_phantom_money_back(cli: Any, book: Ledger) -> None:
    result = reconcile(
        cli, book, "0.15", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="0.15\n"
    )
    assert result.exit_code == 0, result.output
    assert book.balance().spent == D("0.15")
    assert book.entries()[-1].body.amount == D("-0.30")


def test_booking_an_experiment_attributes_the_adjustment_to_it(cli: Any, book: Ledger) -> None:
    result = reconcile(
        cli, book, "0.06", 500, 100, *BOOKING, "--experiment", "pilot-b", "--yes-i-am-the-user",
        input="0.06\n",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    body = book.entries()[-1].body
    assert (body.experiment, body.amount) == ("pilot-b", D("0.01"))
    assert book.experiment_balance("pilot-b").spent == D("0.06")
    assert book.experiment_balance("pilot-a").spent == D("0.40")


def test_booking_on_an_interactive_terminal(
    cli: Any, book: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)
    wrong = reconcile(cli, book, "0.5", 1500, 300, *BOOKING, input="nope\n")
    assert wrong.exit_code == 3 and len(book.entries()) == 6
    right = reconcile(cli, book, "0.5", 1500, 300, *BOOKING, input="0.5\n")
    assert right.exit_code == 0, right.output
    assert book.balance().spent == D("0.5")


def test_booking_tells_the_owner_when_the_verdict_is_not_ok(cli: Any, book: Ledger) -> None:
    result = reconcile(cli, book, "5", 1500, 300, *BOOKING, "--yes-i-am-the-user", input="5\n")
    assert result.exit_code == 0, result.output  # the owner decided; the entry is written
    assert "VERDICT OVER" in result.output and "NOTE: the verdict is OVER" in result.output
    assert book.balance().spent == D("5")


def test_reconcile_refuses_a_ledger_that_is_missing_and_amounts_that_are_not_numbers(
    cli: Any, tmp_path: Path, book: Ledger
) -> None:
    missing = tmp_path / "typo.jsonl"
    result = cli(
        "budget", "reconcile", "--ledger", str(missing), "--console-cost", "1",
        "--console-input-tokens", "1", "--console-output-tokens", "1", "--compare",
    )  # fmt: skip
    assert result.exit_code == 1 and "no ledger" in result.output and not missing.exists()
    for bad in ("abc", "1e3", "-1", ""):
        assert reconcile(cli, book, bad, 1, 1, "--compare").exit_code == 2, bad
    assert reconcile(cli, book, "1", -1, 1, "--compare").exit_code == 2
    assert reconcile(cli, book, "1", 1, 1, "--compare", "--tolerance", "x").exit_code == 2


# ------------------------------------------- the gateway's request log, request by request (item 8)


def gateway_spend(book: Ledger, request_id: str, amount: str, *, tokens=(100, 50)) -> None:
    book.record_spend(
        experiment="pilot-a",
        unit=f"gw/aaaa0001/{request_id}",
        amount=D(amount),
        model=OPUS,
        source=CostSource.PRICE_TABLE,
        source_ref=request_id,
        usage=Usage(uncached_input_tokens=tokens[0], output_tokens=tokens[1]),
    )


def write_request_log(path: Path, rows: list[dict[str, Any]], *, tail: str = "") -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail, encoding="utf-8")
    return path


@pytest.fixture
def gateway_book(tmp_path: Path) -> tuple[Ledger, Path]:
    """Two requests the gateway booked, and a request log that says the same."""
    ledger = Ledger(tmp_path / "gw-ledger.jsonl")
    ledger.grant(amount=D("17"), source="test", ref="t-1")
    record_authorization(
        ledger, experiment="pilot-a", limit=D("10"), approved_by="pytest", instruction="fixture"
    )
    gateway_spend(ledger, "gw-aaaa0001-1", "0.0014")
    gateway_spend(ledger, "gw-aaaa0001-2", "0.0014")
    log = write_request_log(
        tmp_path / "requests.jsonl",
        [
            {"request_id": "gw-aaaa0001-1", "outcome": "ok", "booked_usd": "0.0014"},
            {"request_id": "gw-aaaa0001-2", "outcome": "ok", "booked_usd": "0.0014"},
            {"request_id": "gw-aaaa0001-3", "outcome": "unbilled_error", "booked_usd": "0"},
            {"request_id": "gw-aaaa0001-4", "outcome": "refused", "booked_usd": None},
        ],
        tail='{"torn": ',  # a killed gateway's last line is skipped, never a crash
    )
    return ledger, log


def test_the_request_log_agrees_with_the_ledger(
    cli: Any, gateway_book: tuple[Ledger, Path]
) -> None:
    ledger, log = gateway_book
    result = reconcile(cli, ledger, "0.0028", 200, 100, "--compare", "--request-log", str(log))
    assert result.exit_code == 0, result.output
    assert (
        "gateway: 2 spend(s) in the ledger (0.0028 USD), 2 booked request(s) in the request log"
        in (result.output)
    )
    assert "rejected and booked as zero 1" in result.output and "PROBLEM" not in result.output
    assert "VERDICT OK" in result.output


def test_a_request_only_one_of_them_knows_is_a_problem(
    cli: Any, gateway_book: tuple[Ledger, Path], tmp_path: Path
) -> None:
    ledger, log = gateway_book
    gateway_spend(ledger, "gw-aaaa0001-9", "0.0014")  # in the ledger, not in the log
    one = reconcile(cli, ledger, "0.0042", 300, 150, "--compare", "--request-log", str(log))
    assert one.exit_code == 1 and "VERDICT LOG_DIFFERS" in one.output
    assert "1 request(s) in the ledger but not in the log: gw-aaaa0001-9" in one.output
    other = write_request_log(
        tmp_path / "other.jsonl",
        [
            {"request_id": "gw-aaaa0001-1", "outcome": "ok", "booked_usd": "0.0014"},
            {"request_id": "gw-aaaa0001-2", "outcome": "ok", "booked_usd": "0.002"},  # amount
            {"request_id": "gw-aaaa0001-7", "outcome": "ok", "booked_usd": "0.5"},  # not booked
        ],
    )
    two = reconcile(cli, ledger, "0.0042", 300, 150, "--compare", "--request-log", str(other))
    assert two.exit_code == 1 and "VERDICT LOG_DIFFERS" in two.output
    assert "in the log but not in the ledger: gw-aaaa0001-7" in two.output
    assert "with different amounts: gw-aaaa0001-2" in two.output


def test_a_recovered_spend_has_no_log_line_and_is_not_a_problem(
    cli: Any, gateway_book: tuple[Ledger, Path]
) -> None:
    ledger, log = gateway_book
    ledger.record_spend(
        experiment="pilot-a", unit="gw/dead0000/1", amount=D("0.03"), model=OPUS,
        source=CostSource.ASSUMED_WORST_CASE, source_ref="recovery-bbbb0002",
    )  # fmt: skip
    result = reconcile(cli, ledger, "0.0328", 200, 100, "--compare", "--request-log", str(log))
    assert result.exit_code == 0, result.output
    assert "PROBLEM" not in result.output


def test_the_cost_verdict_comes_before_the_log_verdict(
    cli: Any, gateway_book: tuple[Ledger, Path]
) -> None:
    ledger, log = gateway_book
    gateway_spend(ledger, "gw-aaaa0001-9", "0.0014")
    result = reconcile(cli, ledger, "9", 300, 150, "--compare", "--request-log", str(log))
    assert result.exit_code == 1 and "VERDICT OVER" in result.output
    assert "in the ledger but not in the log" in result.output  # the detail is still printed


def test_an_unreadable_request_log_is_an_error_and_nothing_is_written(
    cli: Any, gateway_book: tuple[Ledger, Path], tmp_path: Path
) -> None:
    ledger, _ = gateway_book
    before = files(ledger)
    missing = reconcile(
        cli, ledger, "0.0028", 200, 100, *BOOKING, "--request-log", str(tmp_path / "nope.jsonl"),
        "--yes-i-am-the-user", input="0.0028\n",
    )  # fmt: skip
    assert missing.exit_code == 1 and "no such file" in missing.output
    assert files(ledger) == before


def test_booking_with_a_request_log_writes_the_same_adjustment(
    cli: Any, gateway_book: tuple[Ledger, Path]
) -> None:
    ledger, log = gateway_book
    result = reconcile(
        cli, ledger, "0.0028", 200, 100, *BOOKING, "--request-log", str(log),
        "--yes-i-am-the-user", input="0.0028\n",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "gateway: 2 spend(s) in the ledger" in result.output
    assert ledger.entries()[-1].body.amount == 0  # the Console agrees: a zero adjustment


# ----------------------------- typed values of the gateway pass-through (item 2: "every other place")


def test_the_gateway_pass_through_reports_typed_values_in_one_line(
    cli: Any, tmp_path: Path
) -> None:
    """A port, an experiment name or a path typed wrongly ends in one line and a status, never a
    traceback (the ``CliRunner`` of the ``cli`` fixture lets an exception escape)."""
    key = tmp_path / "provider.key"
    key.write_text("placeholder\n", encoding="utf-8")
    key.chmod(0o600)
    config = tmp_path / "gateway.toml"
    config.write_text(
        f"""[gateway]
experiment = "e1"
ledger = "{tmp_path / "ledger.jsonl"}"
ceiling_usd = "17"
per_request_cap_usd = "2.00"
models = ["claude-opus-5-5"]
api_key_file = "{key}"
state_dir = "{tmp_path / "state"}"
allow_stale_prices = true
""",
        encoding="utf-8",
    )
    nowhere = str(tmp_path / "nope.toml")
    cases = [
        (
            ["serve", "--config", str(config), "--port", "99999"],
            1,
            "port must be between 0 and 65535",
        ),
        (["serve", "--config", str(config), "--port", "-3"], 1, "port must be between 0 and 65535"),
        (["serve", "--config", str(config), "--port", "abc"], 2, "invalid int value"),
        (["status", "--config", str(config), "--experiment", "../x"], 1, "experiment must be"),
        (["estimate", "--plan", nowhere], 1, "cannot read the plan"),
        (["verify", "--config", nowhere], 1, "cannot read the gateway configuration"),
        (["status", "--config", nowhere], 1, "cannot read the gateway configuration"),
    ]
    for args, code, text in cases:
        result = cli("gateway", *args)
        assert result.exit_code == code, (args, result.output)
        assert text in result.output and "Traceback" not in result.output, (args, result.output)
    assert not (tmp_path / "state").exists()  # none of them started anything
