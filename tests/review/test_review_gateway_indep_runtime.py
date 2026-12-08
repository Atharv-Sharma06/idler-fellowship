"""Deterministic ASGI checks with the gateway suite's fake provider transport."""

# ruff: noqa: F405

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import PriceTable, StalePriceTableError
from cascadebench.gateway.app import _StreamTracker


def test_halt_reaches_a_request_waiting_for_its_free_count(make_config) -> None:
    from test_cancellation import running

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.count_gate = asyncio.Event()
            async with httpx.AsyncClient(
                base_url="http://127.0.0.1",
                transport=httpx.ASGITransport(app=rig.app.asgi()),
                trust_env=False,
            ) as client:
                request = asyncio.create_task(
                    client.post(
                        "/v1/messages",
                        headers={"x-api-key": rig.token},
                        json={
                            "model": "claude-opus-5-5",
                            "max_tokens": 1000,
                            "messages": [{"role": "user", "content": "fixture"}],
                        },
                    )
                )
                await asyncio.wait_for(rig.provider.count_arrived.wait(), timeout=3)
                head = rig.ledger.head()
                rig.app.halt("fixture halt during counting")
                rig.provider.count_gate.set()
                response = await asyncio.wait_for(request, timeout=3)
            assert rig.provider.messages == 0, (
                rig.provider.counts,
                rig.provider.messages,
                response.status_code,
                rig.ledger.balance().spent,
            )
            assert rig.ledger.head() == head
            assert response.headers["x-cascadebench-refusal"] == "halted"

    asyncio.run(scenario())


def test_incomplete_final_delta_does_not_make_billing_exact() -> None:
    stream = _StreamTracker()
    for event in (
        {"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": usage(100, 1)}},
        {"type": "message_delta", "usage": {"output_tokens": 10}},
        {"type": "message_delta", "usage": {}},
        {"type": "message_stop"},
    ):
        stream.feed(f"data: {json.dumps(event)}\n\n".encode())
    assert stream.merged_usage() is None


def test_freshness_includes_the_last_day(price_table: PriceTable) -> None:
    price_table.ensure_fresh(today=price_table.as_of + timedelta(days=30), max_age_days=30)
    with pytest.raises(StalePriceTableError):
        price_table.ensure_fresh(today=price_table.as_of + timedelta(days=31), max_age_days=30)


def test_count_failures_are_consecutive(start_gateway: Factory) -> None:
    h = start_gateway()
    for status in (500, 500, 200, 500, 500, 200):
        h.mock.count_status = status
        assert h.post().status_code == 200
    assert len(h.mock.counts) == 6
    assert [row["input_bound_source"] for row in h.log()] == [
        "bytes",
        "bytes",
        "count_tokens",
        "bytes",
        "bytes",
        "count_tokens",
    ]


def test_runtime_intervals_use_monotonic_clock(make_config) -> None:
    import time

    from test_cancellation import running

    async def scenario() -> None:
        async with running(make_config) as rig:
            assert rig.app._monotonic is time.monotonic

    asyncio.run(scenario())


def test_request_log_retains_subsecond_resolution(start_gateway: Factory) -> None:
    h = start_gateway(count_tokens="off")
    ticks = iter((50.0, 50.1, 50.125))
    h.server.app._monotonic = lambda: next(ticks)
    assert h.post().status_code == 200
    assert h.log()[-1]["latency_ms"] == 125


def test_status_headroom_is_the_ceiling_and_not_the_grant(start_gateway: Factory) -> None:
    from cascadebench.gateway.status import collect_status

    h = start_gateway(grant="20", ceiling_usd=D("17"))
    assert h.ledger.balance().available == D(20)
    assert D(collect_status(h.config)["available_under_ceiling_usd"]) == D(17)


def test_count_fallback_uses_utf8_bytes(start_gateway: Factory) -> None:
    h = start_gateway()
    h.mock.count_status = 503
    body = json.dumps(
        h.body(messages=[{"role": "user", "content": "\u2603" * 40}]), ensure_ascii=False
    ).encode()
    assert h.post(body).status_code == 200
    record = h.log()[-1]
    assert record["input_bound_source"] == "bytes"
    assert record["input_bound_tokens"] == len(body) + h.config.fallback_overhead_tokens
    assert h.spent() == D("0.0014")


@pytest.mark.parametrize("amount", ["0.3", "0.300001"])
def test_authorization_contention_includes_booked_spend(tmp_path, amount: str) -> None:
    from cascadebench.budget.ceiling import ReservationDenied

    ledger = make_ledger(tmp_path / "book.jsonl", grant="17", limit="1")
    ledger.record_spend(
        experiment=EXPERIMENT,
        unit="booked",
        amount=D("0.7"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="fixture",
    )
    ledger.reserve_under_ceiling(
        experiment=EXPERIMENT, units={"open": D("0.2")}, basis="fixture", ceiling=D(17)
    )
    with pytest.raises(ReservationDenied) as refused:
        ledger.reserve_under_ceiling(
            experiment=EXPERIMENT, units={"new": Decimal(amount)}, basis="fixture", ceiling=D(17)
        )
    assert refused.value.transient is (amount == "0.3")
