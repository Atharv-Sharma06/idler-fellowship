"""Every way a request can be refused, and the proof that a refusal forwards nothing.

For each refusal the tests assert the same four things: the client got an error with the stable
refusal code, the fake provider saw no billable request, the ledger shows no spend and no open
reservation, and the request log has one line with the refusal.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from gwsupport import EXPERIMENT, PRICES_AS_OF, Harness, make_ledger
from mock_upstream import Reply, usage

from cascadebench.budget import Ledger, record_authorization, revoke_authorization
from cascadebench.gateway import GatewayServer, StartupError

D = Decimal
Factory = Callable[..., Harness]


def assert_refused(
    h: Harness,
    response: Any,
    code: str,
    *,
    status: int = 401,
    counts_allowed: bool = True,
    check_ledger: bool = True,
    spent_before: Decimal = Decimal(0),
) -> None:
    assert response.status_code == status, response.text
    assert response.headers["x-cascadebench-refusal"] == code
    body = response.json()
    assert body["type"] == "error" and code in body["error"]["message"]
    assert h.mock.total_requests == 0, "a refused request must forward nothing"
    if not counts_allowed:
        assert h.mock.counts == []
    if check_ledger:
        assert h.spent() == spent_before and h.reserved() == 0
    assert h.log()[-1]["refusal"] == code and h.log()[-1]["outcome"] == "refused"


# ----------------------------------------------------------------------------- the ledger


def test_a_ledger_that_vanished_with_its_anchor_has_no_authorization(gateway: Harness) -> None:
    for suffix in ("", ".head", ".lock"):
        Path(str(gateway.config.ledger) + suffix).unlink(missing_ok=True)
    assert_refused(gateway, gateway.post(), "no_authorization")


def test_a_deleted_ledger_file_is_detected_by_its_anchor_and_halts(gateway: Harness) -> None:
    gateway.config.ledger.unlink()
    response = gateway.post()
    assert_refused(gateway, response, "ledger_unverifiable", check_ledger=False)
    assert gateway.status()["halted"] is not None
    # Even when the ledger is put back, the gateway stays stopped until a person restarts it.
    other = gateway.post()
    assert other.headers["x-cascadebench-refusal"] == "halted"
    assert gateway.mock.total_requests == 0


@pytest.mark.parametrize(
    "damage",
    ["garbage_line", "edited_amount", "truncated", "missing_anchor", "reordered", "binary"],
)
def test_a_corrupt_or_tampered_ledger_refuses_and_halts(gateway: Harness, damage: str) -> None:
    path: Path = gateway.config.ledger
    raw = path.read_bytes()
    if damage == "garbage_line":
        path.write_bytes(raw + b"this is not a ledger entry\n")
    elif damage == "edited_amount":
        path.write_bytes(raw.replace(b'"amount":"200"', b'"amount":"900"', 1))
    elif damage == "truncated":
        lines = raw.splitlines(keepends=True)
        path.write_bytes(b"".join(lines[:-1]))
    elif damage == "missing_anchor":
        Path(str(path) + ".head").unlink()
    elif damage == "reordered":
        lines = raw.splitlines(keepends=True)
        path.write_bytes(b"".join([lines[1], lines[0], *lines[2:]]))
    else:
        path.write_bytes(b"\x00\xff\xfe" * 40)
    assert_refused(gateway, gateway.post(), "ledger_unverifiable", check_ledger=False)
    assert gateway.status()["halted"] is not None


def test_an_unwritable_ledger_refuses_and_halts(gateway: Harness) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write read-only files")
    gateway.config.ledger.chmod(0o444)
    try:
        assert_refused(gateway, gateway.post(), "ledger_unavailable")
    finally:
        gateway.config.ledger.chmod(0o644)


# ----------------------------------------------------------------------- the authorization


def test_a_revoked_authorization_stops_the_next_request(gateway: Harness) -> None:
    assert gateway.post().status_code == 200
    spent = gateway.spent()
    revoke_authorization(gateway.ledger, experiment=EXPERIMENT, revoked_by="t", reason="test")
    response = gateway.post()
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "authorization_revoked"
    assert gateway.mock.total_requests == 1 and gateway.spent() == spent


def test_a_request_beyond_the_remaining_authorization_is_refused(start_gateway: Factory) -> None:
    h = start_gateway(limit="0.02")  # a worst case is about 0.03 USD
    assert_refused(h, h.post(), "authorization_exhausted")


def test_no_authorization_for_this_experiment(start_gateway: Factory, tmp_path: Path) -> None:
    ledger = make_ledger(tmp_path / "other" / "ledger.jsonl", limit=None)
    record_authorization(
        ledger, experiment="some-other-experiment", limit=D("17"), approved_by="t", instruction="t"
    )
    with pytest.raises(StartupError, match="no authorization"):
        start_gateway(ledger=ledger, ledger_path=ledger.path)


# --------------------------------------------------------------------- the ceiling, exactly


def worst_case_of_the_standard_request() -> Decimal:
    """Worst case of ``Harness.body()`` with the mock's count of 321 tokens, by hand.

    bound = ceil(321 x 1.10) + 512 = 866 input tokens at the dearest Opus 5.5 input rate
    (1-hour cache write, 8 USD/MTok), plus 1,000 output tokens at 20 USD/MTok, all x 1.10.
    """
    return (D(866) * 8 + D(1000) * 20) / 1_000_000 * D("1.10")


def spend_before(amount: Decimal) -> Callable[[Ledger], None]:
    """Record spend made before the gateway started (for example by an earlier run)."""

    def prepare(ledger: Ledger) -> None:
        ledger.record_spend(
            experiment=EXPERIMENT,
            unit="earlier-run",
            amount=amount,
            model="claude-opus-5-5",
            source="price_table",
            source_ref="earlier",
        )

    return prepare


def test_the_ceiling_admits_a_request_that_fits_exactly(start_gateway: Factory) -> None:
    worst = worst_case_of_the_standard_request()
    assert worst == D("0.0296208")
    earlier = D("1") - worst  # leaves exactly `worst` under a ceiling of 1 USD
    h = start_gateway(
        ceiling_usd=D("1"), per_request_cap_usd=worst, prepare_ledger=spend_before(earlier)
    )
    response = h.post()
    assert response.status_code == 200
    assert D(h.log()[0]["reserved_usd"]) == worst
    # Booked at the actual cost; the rest of the reservation was released.
    assert h.spent() == earlier + D("0.0014")


def test_the_ceiling_refuses_one_ten_millionth_of_a_dollar_short(start_gateway: Factory) -> None:
    worst = worst_case_of_the_standard_request()
    earlier = D("1") - worst + D("0.0000001")
    h = start_gateway(
        ceiling_usd=D("1"), per_request_cap_usd=worst, prepare_ledger=spend_before(earlier)
    )
    assert_refused(h, h.post(), "ceiling_exhausted", spent_before=earlier)


def test_once_the_ceiling_is_spent_every_request_is_refused(start_gateway: Factory) -> None:
    worst = worst_case_of_the_standard_request()
    h = start_gateway(ceiling_usd=worst * 2 + D("0.001"), per_request_cap_usd=worst)
    # Each answer is booked at its actual cost, so spending ends only when the ceiling is
    # reached.  Make each answer expensive: 1,000 output tokens = 0.02 USD.
    h.mock.default_reply = Reply(usage=usage(866, 1000))
    results = [h.post().status_code for _ in range(6)]
    spent = h.spent()
    assert results[0] == 200
    assert 401 in results, "the gateway must run out of ceiling"
    assert spent <= h.config.ceiling_usd
    first_refusal = results.index(401)
    assert results[first_refusal:] == [401] * (len(results) - first_refusal)
    assert h.mock.total_requests == first_refusal  # nothing was forwarded after the refusal
    assert h.reserved() == 0


def test_the_per_request_cap_refuses_an_expensive_request(start_gateway: Factory) -> None:
    h = start_gateway(per_request_cap_usd=D("0.02"))  # the standard request's worst case is 0.0296
    response = h.post()
    assert_refused(h, response, "request_too_costly")
    assert "per-request cap" in response.json()["error"]["message"]


def test_a_huge_request_is_refused_by_the_byte_bound_when_counting_is_off(
    start_gateway: Factory,
) -> None:
    h = start_gateway(count_tokens="off", per_request_cap_usd=D("3"))
    big = "x" * 900_000  # about 0.9 MB: bound 908k tokens at 8 USD/MTok is above the 3 USD cap
    response = h.post(h.body(messages=[{"role": "user", "content": big}]))
    assert_refused(h, response, "request_too_costly", counts_allowed=False)
    assert h.mock.counts == []  # counting was switched off


# ----------------------------------------------------------------------------- bad requests


def bad(**fields: Any) -> Callable[[Harness], dict[str, Any]]:
    return lambda h: h.body(**fields)


@pytest.mark.parametrize(
    ("make", "code"),
    [
        (bad(model="gpt-4o"), "unknown_model"),
        (bad(model="claude-opus-4-8"), "model_not_allowed"),  # priced, but not allow-listed
        (bad(model=None), "bad_request"),
        (bad(max_tokens=None), "missing_max_tokens"),
        (bad(max_tokens=0), "bad_request"),
        (bad(max_tokens=True), "bad_request"),
        (bad(max_tokens=1000.5), "bad_request"),
        (bad(max_tokens=10**9), "max_tokens_over_limit"),
        (bad(messages=[]), "bad_request"),
        (bad(messages="hello"), "bad_request"),
        (bad(speed="fast"), "unsupported_option"),
        (bad(service_tier="auto"), "unsupported_option"),
        (bad(inference_geo="us"), "unsupported_option"),
        (
            bad(mcp_servers=[{"type": "url", "url": "https://example.invalid"}]),
            "unsupported_option",
        ),
        (bad(container={"id": "x"}), "unsupported_option"),
        (bad(context_management={"edits": []}), "unsupported_option"),
        (bad(betas=["fast-mode"]), "unsupported_option"),
        (bad(surprise=1), "unsupported_option"),
        (
            bad(tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]),
            "unsupported_option",
        ),
        (
            bad(thinking={"type": "enabled", "budget_tokens": 1024, "block_binding": True}),
            "unsupported_option",
        ),
        (bad(thinking={"type": "bogus"}), "bad_request"),
        (bad(output_config={"effort": "high", "extra": 1}), "unsupported_option"),
        (bad(metadata={"user_id": "u", "other": 1}), "unsupported_option"),
        (bad(stream="yes"), "bad_request"),
        (bad(temperature="hot"), "bad_request"),
    ],
)
def test_requests_the_gateway_cannot_price_are_refused(
    gateway: Harness, make: Callable[[Harness], dict[str, Any]], code: str
) -> None:
    assert_refused(gateway, gateway.post(make(gateway)), code, counts_allowed=False)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"not json", "bad_request"),
        (b"[1, 2, 3]", "bad_request"),
        (
            b'{"model":"claude-opus-5-5","model":"claude-opus-5-5","max_tokens":5,"messages":[{"role":"user","content":"x"}]}',
            "bad_request",
        ),
        (b'{"max_tokens": NaN}', "bad_request"),
        (b"\xff\xfe", "bad_request"),
        (b"", "bad_request"),
    ],
)
def test_malformed_bodies_are_refused(gateway: Harness, raw: bytes, code: str) -> None:
    assert_refused(gateway, gateway.post(raw), code, counts_allowed=False)


def test_an_unlisted_beta_feature_is_refused_and_a_listed_one_passes(gateway: Harness) -> None:
    refused = gateway.post(headers={"anthropic-beta": "context-1m-2025-08-07"})
    assert_refused(gateway, refused, "unsupported_beta", counts_allowed=False)
    accepted = gateway.post(headers={"anthropic-beta": "effort-2025-11-24"})
    assert accepted.status_code == 200
    assert gateway.mock.messages[0].headers["anthropic-beta"] == "effort-2025-11-24"


def test_the_body_size_limit(start_gateway: Factory) -> None:
    h = start_gateway(max_request_bytes=2048)
    response = h.post(h.body(messages=[{"role": "user", "content": "y" * 5000}]))
    assert_refused(h, response, "body_too_large", counts_allowed=False)


def test_endpoints_the_gateway_does_not_serve_are_refused_explicitly(gateway: Harness) -> None:
    for method, path in (
        ("POST", "/v1/messages/count_tokens"),
        ("GET", "/v1/models"),
        ("POST", "/v1/complete"),
        ("DELETE", "/"),
    ):
        response = gateway.client.request(
            method, path, headers={"x-api-key": gateway.token}, content=b"{}"
        )
        assert response.status_code == 404, (method, path)
        assert response.headers["x-cascadebench-refusal"] == "not_served"
    response = gateway.client.get("/v1/messages", headers={"x-api-key": gateway.token})
    assert response.status_code == 405
    assert gateway.mock.total_requests == 0 and gateway.mock.counts == []


# -------------------------------------------------------------------------- the bearer token


@pytest.mark.parametrize("token", [None, "", "wrong-token", "cbgw-" + "A" * 43])
def test_a_wrong_or_missing_token_is_refused_before_anything_is_read(
    gateway: Harness, token: str | None
) -> None:
    response = gateway.post(token=token)
    assert_refused(gateway, response, "bad_token", counts_allowed=False)


def test_a_prefix_of_the_token_is_not_enough(gateway: Harness) -> None:
    assert_refused(gateway, gateway.post(token=gateway.token[:-1]), "bad_token")
    assert_refused(gateway, gateway.post(token=gateway.token + "x"), "bad_token")


# ------------------------------------------------------------------ caps and the price table


def test_the_request_rate_cap_pauses_with_retry_after(start_gateway: Factory) -> None:
    h = start_gateway(max_requests_per_minute=3)
    assert [h.post().status_code for _ in range(3)] == [200, 200, 200]
    response = h.post()
    assert response.status_code == 429
    assert response.headers["x-cascadebench-refusal"] == "rate_cap"
    assert int(response.headers["retry-after"]) >= 1
    assert h.mock.total_requests == 3


def test_the_total_request_limit_is_final(start_gateway: Factory) -> None:
    h = start_gateway(max_requests_total=2)
    assert [h.post().status_code for _ in range(2)] == [200, 200]
    response = h.post()
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "request_limit"
    assert h.mock.total_requests == 2


def test_a_stale_price_table_refuses_unless_configured_otherwise(
    start_gateway: Factory, tmp_path: Path
) -> None:
    clock = {"today": PRICES_AS_OF + timedelta(days=2)}
    h = start_gateway(today=lambda: clock["today"], max_price_age_days=30)
    assert h.post().status_code == 200
    clock["today"] = PRICES_AS_OF + timedelta(days=58)  # past the 30 days
    stale = h.post()
    assert stale.status_code == 401
    assert stale.headers["x-cascadebench-refusal"] == "stale_prices"
    assert h.mock.total_requests == 1

    relaxed_ledger = make_ledger(tmp_path / "relaxed" / "ledger.jsonl")
    relaxed = start_gateway(
        ledger=relaxed_ledger,
        ledger_path=relaxed_ledger.path,
        today=lambda: PRICES_AS_OF + timedelta(days=58),
        allow_stale_prices=True,
        state_dir=tmp_path / "relaxed-run",
    )
    assert relaxed.post().status_code == 200


def test_a_stale_price_table_prevents_starting(start_gateway: Factory) -> None:
    with pytest.raises(StartupError, match="price table"):
        start_gateway(today=lambda: PRICES_AS_OF + timedelta(days=178), max_price_age_days=30)


# ----------------------------------------------------------------------------- startup


def test_startup_refuses_a_missing_ledger(make_config: Callable[..., Any], tmp_path: Path) -> None:
    config = make_config(ledger=tmp_path / "nowhere" / "ledger.jsonl")
    with pytest.raises(StartupError, match="empty or missing"):
        GatewayServer(config).prepare()


def test_startup_refuses_a_corrupt_ledger(make_config: Callable[..., Any], tmp_path: Path) -> None:
    config = make_config()
    ledger = make_ledger(config.ledger)
    config.ledger.write_bytes(config.ledger.read_bytes() + b"junk\n")
    with pytest.raises(StartupError, match="failed verification"):
        GatewayServer(config, ledger=ledger).prepare()


def test_startup_refuses_when_the_ceiling_is_already_reached(
    make_config: Callable[..., Any],
) -> None:
    config = make_config(ceiling_usd=D("5"), per_request_cap_usd=D("1"))
    ledger = make_ledger(config.ledger)
    ledger.record_spend(
        experiment=EXPERIMENT,
        unit="u",
        amount=D("5"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="r",
    )
    with pytest.raises(StartupError, match="already reached"):
        GatewayServer(config, ledger=Ledger(config.ledger)).prepare()


def test_startup_refuses_a_model_without_a_price(make_config: Callable[..., Any]) -> None:
    config = make_config(models=("claude-opus-5-5", "claude-imaginary-9"))
    make_ledger(config.ledger)
    with pytest.raises(StartupError, match="no price"):
        GatewayServer(config).prepare()


def test_the_refusal_text_cannot_be_mistaken_for_a_context_length_error(
    gateway: Harness,
) -> None:
    """LiteLLM maps some phrases to other exceptions; refusals must avoid all of them."""
    from litellm.litellm_core_utils.exception_mapping_utils import ExceptionCheckers

    messages = [
        gateway.post(token="bad").text,
        gateway.post(gateway.body(max_tokens=None)).text,
        gateway.post(gateway.body(speed="fast")).text,
    ]
    gateway.config.ledger.write_bytes(b"x\n")
    messages.append(gateway.post().text)
    for text in messages:
        assert not ExceptionCheckers.is_error_str_context_window_exceeded(text)
        for phrase in ("overloaded", "prompt is too long", "content filtering policy"):
            assert phrase not in text.lower()
    assert json.loads(messages[0])["error"]["type"] == "authentication_error"
