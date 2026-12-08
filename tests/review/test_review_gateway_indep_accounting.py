"""Offline accounting and durability checks using a loopback fake and temporary ledgers."""

# ruff: noqa: F405

from __future__ import annotations

import errno
import os
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import Ledger, PriceTable, Spend, Usage, load_price_table
from cascadebench.budget.ceiling import ReservationDenied
from cascadebench.gateway import ConfigError
from cascadebench.gateway.bounds import input_token_bound, price_usage, worst_case_cost
from cascadebench.gateway.request import analyze_request

D = Decimal
MODEL = "claude-opus-5-5"
TIERED = "claude-haiku-5-5"
ROOT = Path(__file__).resolve().parents[2]
PRICES = load_price_table(ROOT / "configs/pricing.toml")


def test_us_inference_at_the_aggregate_ceiling(
    start_gateway: Factory, price_table: PriceTable
) -> None:
    # The $17 grant and authorization are both real accounting limits in this fake run.
    body = (
        b'{"model":"claude-opus-5-5","max_tokens":1000,"messages":[{"role":"user","content":"x"}]}'
    )
    bound = len(body) + 8192
    base = (D(bound) * 8 + D(1000) * 20) / 1_000_000

    def already_spent(ledger: Ledger) -> None:
        ledger.record_spend(
            experiment=EXPERIMENT,
            unit="prior",
            amount=D(17) - base,
            model=MODEL,
            source="price_table",
            source_ref="test fixture",
        )

    # I01 (fixed): a multiplier of 1 reserved only `base`, which a response billed at the US-only
    # price (1.1 x base) exceeds, so the ledger ended at 17.008624 with the request answered.  The
    # loader now refuses that configuration, and no gateway can be built with it.
    with pytest.raises(ConfigError, match=r"worst_case_multiplier must be at least 1.1"):
        start_gateway(
            grant="17",
            limit="17",
            worst_case_multiplier=D(1),
            count_tokens="off",
            prepare_ledger=already_spent,
        )
    # The smallest accepted multiplier reserves 1.1 x base, which does not fit in what is left
    # under the ceiling (base): the request is refused and the provider is not contacted.
    h = start_gateway(
        grant="17",
        limit="17",
        worst_case_multiplier=D("1.1"),
        count_tokens="off",
        prepare_ledger=already_spent,
    )
    request = analyze_request(body, {}, config=h.config, prices=price_table)
    assert request.byte_bound_tokens == bound
    h.mock.script(Reply(usage=usage(0, 1000, cache_write_1h=bound, inference_geo="us")))
    response = h.post(body)
    if response.status_code == 200:
        assert h.log()[-1]["actual_usd"] == str(base * D("1.1"))
    else:
        assert not h.mock.messages
    assert h.spent() <= D(17), (response.status_code, h.spent(), h.log()[-1]["reserved_usd"])


def test_anchor_write_failure_prevents_forwarding(
    start_gateway: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = start_gateway(grant="17")
    prior = h.ledger.head()

    def full_disk(_ledger: Ledger, _head: object) -> None:
        raise OSError(errno.ENOSPC, "synthetic anchor disk failure")

    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    response = h.post()
    report = h.ledger.verify()
    assert len(h.mock.messages) == 0, (
        response.status_code,
        len(h.mock.messages),
        prior.seq,
        report.head.seq,
        report.ok,
        report.anchored,
    )


@pytest.mark.parametrize("fault", [errno.ENOSPC, errno.EROFS, errno.EACCES])
def test_failed_reservation_write_keeps_fake_provider_idle(
    start_gateway: Factory, monkeypatch: pytest.MonkeyPatch, fault: int
) -> None:
    import cascadebench.budget.ledger as ledger_module

    h = start_gateway(grant="17")
    prior = h.ledger.head()

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError(fault, "synthetic ledger data write failure")

    monkeypatch.setattr(ledger_module, "_append_durably", fail)
    response = h.post()
    assert response.headers["x-cascadebench-refusal"] == "ledger_unavailable"
    assert h.status()["halted"]
    assert not h.mock.messages
    assert h.ledger.head() == prior


@settings(max_examples=35, deadline=None, database=None)
@given(
    st.sampled_from((99999, 100000, 100001, 100503)),
    st.integers(0, 2500),
    st.booleans(),
)
def test_haiku_mixed_cache_tier_and_geo_against_independent_rates(
    prompt: int, output: int, us: bool
) -> None:
    read, write_5m, write_1h = prompt - 1000, 173, 827
    rates = ("0.01", "0.125", "0.20", "0.50")
    if prompt > 100000:
        rates = ("0.05", "0.625", "1", "2.50")
    raw = sum(
        D(rate) * count
        for rate, count in zip(rates, (read, write_5m, write_1h, output), strict=True)
    ) / D(1_000_000)
    expected = raw * (D("1.1") if us else D(1))
    with localcontext(prec=6):
        actual = price_usage(
            PRICES,
            TIERED,
            usage(
                0,
                output,
                cache_read=read,
                cache_write_5m=write_5m,
                cache_write_1h=write_1h,
                inference_geo="us" if us else "global",
            ),
        )
        worst = worst_case_cost(PRICES, TIERED, input_tokens=prompt, max_tokens=max(output, 1))
    assert actual.cost == expected <= worst
    assert not actual.unmodelled


@settings(max_examples=28, deadline=None, database=None)
@given(st.lists(st.tuples(st.integers(1, 19), st.integers(0, 10)), min_size=2, max_size=9))
def test_exact_booking_and_replay_against_integer_microdollars(
    actions: list[tuple[int, int]],
) -> None:
    import tempfile

    # Use the suite's TMPDIR, with a fresh ledger for every Hypothesis example.
    with tempfile.TemporaryDirectory(prefix="indep-replay-") as scratch:
        path = Path(scratch) / "ledger.jsonl"
        ledger = make_ledger(path, grant="17", limit="17")
        micro = D("0.000001")
        ceiling = D(25) * micro
        booked = 0
        for index, (wanted, output_tokens) in enumerate(actions):
            unit = f"unit-{index}"
            hold = wanted * micro
            actual = min(wanted, output_tokens) * micro
            if booked + wanted > 25:
                with pytest.raises(ReservationDenied):
                    ledger.reserve_under_ceiling(
                        experiment=EXPERIMENT,
                        units={unit: hold},
                        basis="test",
                        ceiling=ceiling,
                    )
                continue
            ledger.reserve_under_ceiling(
                experiment=EXPERIMENT,
                units={unit: hold},
                basis="test",
                ceiling=ceiling,
            )
            assert ledger.balance().spent + ledger.balance().reserved <= ceiling
            ledger.settle(
                experiment=EXPERIMENT,
                unit=unit,
                amount=actual,
                model=MODEL,
                source="price_table",
                source_ref=unit,
                usage=Usage(output_tokens=output_tokens),
            )
            booked += min(wanted, output_tokens)
            replayed = Ledger(path).read()
            assert replayed.state.total.spent == booked * micro
            assert replayed.state.total.reserved == 0
            assert (
                sum(
                    entry.body.amount for entry in replayed.entries if isinstance(entry.body, Spend)
                )
                == booked * micro
            )
            assert Ledger(path).verify(expected_head=replayed.state.head).ok


@pytest.mark.parametrize(
    "damage, problem",
    [
        ("torn", "truncation"),
        ("remove", "truncation"),
        ("reorder", "seq"),
        ("duplicate", "seq"),
        ("amount", "hash"),
        ("bad_line", "line"),
    ],
)
def test_verify_reports_ledger_damage(tmp_path: Path, damage: str, problem: str) -> None:
    ledger = make_ledger(tmp_path / "book.jsonl", grant="17")
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    edits = {
        "torn": lines[0] + lines[1][:-12],
        "remove": lines[0],
        "reorder": lines[1] + lines[0],
        "duplicate": b"".join([*lines, lines[0]]),
        "amount": lines[0].replace(b'"17"', b'"18"', 1) + lines[1],
        "bad_line": b"".join(lines) + b"not a ledger line\n",
    }
    ledger.path.write_bytes(edits[damage])
    result = ledger.verify()
    assert not result.ok
    assert any(problem in text for text in result.problems), result.problems


def test_consistent_backup_needs_an_independent_expected_head(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "book.jsonl", grant="17")
    older_head = ledger.head()
    old_data, old_anchor = ledger.path.read_bytes(), ledger.head_path.read_bytes()
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT,
        units={"example": D(1)},
        basis="test",
        ceiling=D(17),
    )
    newer_head = ledger.head()
    assert ledger.verify(expected_head=older_head).ok
    ledger.path.write_bytes(old_data)
    ledger.head_path.write_bytes(old_anchor)
    assert ledger.verify().ok
    report = ledger.verify(expected_head=newer_head)
    assert not report.ok
    assert "truncation" in " ".join(report.problems)


def test_a_torn_uncommitted_append_is_reported_then_quarantined(tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "book.jsonl", grant="17")
    before = ledger.head()
    fragment = b'{"seq":'
    with ledger.path.open("ab") as stream:
        stream.write(fragment)
    report = ledger.verify(expected_head=before)
    assert report.ok and report.torn_tail_bytes == len(fragment) and report.head == before
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT,
        units={"next": D(1)},
        basis="test",
        ceiling=D(17),
    )
    checked = ledger.verify(expected_head=before)
    assert checked.ok and checked.torn_tail_bytes == 0
    assert fragment.hex() in ledger.torn_path.read_text()


def test_reservation_fsyncs_data_and_replacement_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = []
    real_sync = os.fsync

    def observed(fd: int) -> None:
        probe.append(Path(f"/proc/self/fd/{fd}").readlink())
        real_sync(fd)

    monkeypatch.setattr(os, "fsync", observed)
    ledger = make_ledger(tmp_path / "book.jsonl", grant="17")
    # Creation and anchor replacement each sync their parent directory.
    assert probe[:4] == [
        ledger.path,
        tmp_path,
        ledger.head_path.with_name(f"{ledger.head_path.name}.{os.getpid()}.tmp"),
        tmp_path,
    ]
    probe.clear()
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT,
        units={"next": D(1)},
        basis="test",
        ceiling=D(17),
    )
    assert probe == [
        ledger.path,
        ledger.head_path.with_name(f"{ledger.head_path.name}.{os.getpid()}.tmp"),
        tmp_path,
    ]


def test_count_bound_rounds_up_and_labels_byte_ties() -> None:
    args = {"counted": 13, "margin_factor": D("1.1"), "margin_tokens": 7, "extra_tokens": 4}
    assert input_token_bound(byte_bound=27, **args) == (26, "count_tokens")
    assert input_token_bound(byte_bound=26, **args) == (26, "bytes")
    assert input_token_bound(byte_bound=25, **args) == (25, "bytes")
