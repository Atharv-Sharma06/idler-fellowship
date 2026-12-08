"""The provider says the account itself can spend no more: the gateway halts, and books nothing.

Three answers mean it (docs/research/api_costs.md section 2.3, docs/GATEWAY.md 5.4):

* the owner-set spend limit of an organization or workspace (HTTP 400, "You have reached your
  specified ... usage limits");
* an empty credit balance ("Your credit balance is too low ...");
* the usage tier's monthly spend cap: HTTP **429** ``rate_limit_error`` with
  ``error.details.error_code: "enforced_spend_limit_reached"`` and no ``retry-after`` until the first
  day of the next month ("Retries cannot succeed").  It is a 429, so it used to be taken for a rate
  limit that passes: released as an unbilled error, never counted as a failure, and the run went
  on asking.

The documentation gives the status, the error type and the code of the tier cap, **not** its
message, so the message in the bodies below is a stand-in and the recognition must not depend on
it.  Everything here talks to the suite's fake provider; nothing contacts a real one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from gwsupport import Harness
from mock_upstream import Reply

from cascadebench.gateway.app import ACCOUNT_ERROR_CODE, _account_limit_reason
from cascadebench.gateway.status import collect_status

Factory = Callable[..., Harness]
CODE = "enforced_spend_limit_reached"


def envelope(kind: str, message: str, **error: Any) -> dict[str, Any]:
    """An Anthropic error envelope, with extra fields inside ``error``."""
    return {
        "type": "error",
        "error": {"type": kind, "message": message, **error},
        "request_id": "req_011CTESTONLY",
    }


def cap_body(message: str = "stand-in: the documentation does not give this sentence") -> dict:
    """The documented shape of the tier spend cap's answer."""
    return envelope("rate_limit_error", message, details={"error_code": CODE})


# --------------------------------------------------------------------------------- the matcher


@pytest.mark.parametrize("status", [429, 400, 403, 500])
@pytest.mark.parametrize(
    "message", ["", "stand-in", "Rate limited.", "You have exceeded the limit of your tier."]
)
def test_the_tier_cap_is_recognised_by_its_code_whatever_the_message_says(
    status: int, message: str
) -> None:
    reason = _account_limit_reason(json.dumps(cap_body(message)).encode(), status)
    assert reason is not None
    assert f"HTTP {status}" in reason and CODE in reason and "monthly spend cap" in reason
    assert "00:00 UTC" in reason and "restart the gateway" in reason


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (
            400,
            "You have reached your specified API usage limits. You will regain access on 2027-01-01.",
        ),
        (400, "You have reached your specified workspace API usage limits."),
        (
            400,
            "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing.",
        ),
        (429, "You have reached your specified API usage limits."),
    ],
)
def test_the_two_documented_sentences_are_still_recognised(status: int, message: str) -> None:
    body = json.dumps(envelope("invalid_request_error", message)).encode()
    reason = _account_limit_reason(body, status)
    assert reason is not None and "spend limit" in reason and "credit" in reason


NEAR_MISSES: list[tuple[str, bytes]] = [
    # a ramp limit is a rate that passes: retrying is right
    (
        "the ramp limit (documented as a 429 that passes)",
        json.dumps(
            envelope(
                "rate_limit_error",
                "Request rate rose too fast.",
                details={"error_code": "ramp_limit_exceeded"},
            )
        ).encode(),
    ),
    ("an ordinary rate limit", json.dumps(envelope("rate_limit_error", "Rate limited.")).encode()),
    (
        "the code in the message only",
        json.dumps(envelope("rate_limit_error", f"error_code: {CODE}")).encode(),
    ),
    (
        "the code beside details, not in it",
        json.dumps(envelope("rate_limit_error", "x", error_code=CODE)).encode(),
    ),
    (
        "the code at the top level",
        json.dumps({**envelope("rate_limit_error", "x"), "error_code": CODE}).encode(),
    ),
    (
        "details at the top level",
        json.dumps({**envelope("rate_limit_error", "x"), "details": {"error_code": CODE}}).encode(),
    ),
    *[
        (
            f"a code that is not the documented one: {code!r}",
            json.dumps(envelope("rate_limit_error", "x", details={"error_code": code})).encode(),
        )
        for code in (
            "enforced_spend_limit",
            "enforced_spend_limit_reached_soon",
            "ENFORCED_SPEND_LIMIT_REACHED",
            "Enforced_Spend_Limit_Reached",
            f" {CODE}",
            f"{CODE} ",
            f"{CODE}\n",
            "",
            "spend_limit_reached",
        )
    ],
    *[
        (
            f"error_code that is not a string: {value!r}",
            json.dumps(envelope("rate_limit_error", "x", details={"error_code": value})).encode(),
        )
        for value in (None, 429, True, [CODE], {"code": CODE})
    ],
    *[
        (
            f"details that is not an object: {value!r}",
            json.dumps(envelope("rate_limit_error", "x", details=value)).encode(),
        )
        for value in (CODE, [CODE], [{"error_code": CODE}], None, 7)
    ],
    (
        "not an error envelope: no type",
        json.dumps(
            {"error": {"type": "rate_limit_error", "message": "x", "details": {"error_code": CODE}}}
        ).encode(),
    ),
    (
        "not an error envelope: another type",
        json.dumps(
            {
                "type": "message",
                "error": {"type": "rate_limit_error", "details": {"error_code": CODE}},
            }
        ).encode(),
    ),
    (
        "not an error envelope: error is a string",
        json.dumps({"type": "error", "error": CODE}).encode(),
    ),
    (
        "not an error envelope: no error type",
        json.dumps({"type": "error", "error": {"details": {"error_code": CODE}}}).encode(),
    ),
    ("not JSON", f"rate limited: {CODE}".encode()),
    ("an empty body", b""),
    ("a JSON list", json.dumps([cap_body()]).encode()),
    ("a JSON string", json.dumps(CODE).encode()),
    # the existing sentences stay as narrow as they were
    (
        "a message that starts like the sentence but is another",
        json.dumps(envelope("invalid_request_error", "You have reached your destination")).encode(),
    ),
    (
        "an unrelated credit message",
        json.dumps(envelope("invalid_request_error", "credit card declined")).encode(),
    ),
]


@pytest.mark.parametrize(("name", "body"), NEAR_MISSES, ids=[name for name, _ in NEAR_MISSES])
def test_near_misses_are_not_account_errors(name: str, body: bytes) -> None:
    assert _account_limit_reason(body, 429) is None, name
    assert _account_limit_reason(body, 400) is None, name


# ----------------------------------------------------------------------------- the real gateway


@pytest.mark.parametrize("status", [429, 400])
def test_the_tier_spend_cap_halts_the_gateway_and_books_nothing(
    gateway: Harness, status: int
) -> None:
    body = cap_body()
    gateway.mock.script(Reply(status=status, body=body))
    first = gateway.post()
    assert first.status_code == status and first.json() == body  # passed on once, as sent
    assert gateway.spent() == 0 and gateway.reserved() == 0  # nothing booked, nothing held
    halted = gateway.status()["halted"]
    assert (
        halted and "monthly spend cap" in halted and CODE in halted and f"HTTP {status}" in halted
    )
    # every later request is refused by the gateway itself: the provider is asked no more
    second = gateway.post()
    assert second.headers["x-cascadebench-refusal"] == "halted"
    assert gateway.mock.total_requests == 1
    line = gateway.log()[0]
    assert line["refusal"] == ACCOUNT_ERROR_CODE == "provider_account_error"
    assert line["outcome"] == "unbilled_error" and line["booked_usd"] == "0"
    assert gateway.state().total.spent == 0 and gateway.state().total.reserved == 0


def test_the_halt_of_the_tier_cap_survives_the_process_like_the_others(gateway: Harness) -> None:
    gateway.mock.script(Reply(status=429, body=cap_body()))
    gateway.post()
    gateway.server.stop()  # the gateway is gone; its status document still says why
    status = collect_status(gateway.config)
    assert status["running"] is False and status["halted"] is True
    assert "monthly spend cap" in status["halt_reason"]
    assert status["ready"] is False


def test_the_tier_cap_halts_a_streamed_request_too(gateway: Harness) -> None:
    gateway.mock.script(Reply(status=429, body=cap_body()))
    answer = gateway.post(stream=True)
    assert answer.status_code == 429
    assert gateway.status()["halted"] and gateway.spent() == 0 and gateway.reserved() == 0
    assert gateway.log()[0]["refusal"] == "provider_account_error"


def test_the_owner_can_switch_the_halt_off_for_the_tier_cap_as_for_the_others(
    start_gateway: Factory,
) -> None:
    h = start_gateway(halt_on_account_error=False)
    h.mock.script(Reply(status=429, body=cap_body()))
    assert h.post().status_code == 429
    assert h.status()["halted"] is None
    assert h.log()[0]["refusal"] is None
    assert h.post().status_code == 200


@pytest.mark.parametrize(("name", "body"), NEAR_MISSES[:12], ids=[n for n, _ in NEAR_MISSES[:12]])
def test_a_near_miss_answer_does_not_stop_the_gateway(
    gateway: Harness, name: str, body: bytes
) -> None:
    gateway.mock.script(Reply(status=429, body=body))
    assert gateway.post().status_code == 429
    assert gateway.status()["halted"] is None, name
    assert gateway.log()[0]["refusal"] is None
    assert gateway.post().status_code == 200  # the gateway went on
    assert gateway.mock.total_requests == 2


def test_the_ramp_limit_is_released_like_any_rate_limit_and_the_gateway_goes_on(
    gateway: Harness,
) -> None:
    ramp = envelope("rate_limit_error", "ramp", details={"error_code": "ramp_limit_exceeded"})
    gateway.mock.script(Reply(status=429, body=ramp), Reply(status=429, body=ramp))
    assert [gateway.post().status_code, gateway.post().status_code] == [429, 429]
    assert gateway.status()["halted"] is None
    assert gateway.spent() == 0 and gateway.reserved() == 0
    assert gateway.post().status_code == 200
