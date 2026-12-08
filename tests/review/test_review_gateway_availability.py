"""Review of the gateway, area 5: false halts, missed halts, and what the client's stack does.

The gateway must stop when continuing is pointless or unsafe, and must not stop for a reason a
person would call noise.  Also exercised with the real LiteLLM client and Harbor's own wrapper,
which classify HTTP statuses their own way.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import asyncio
import json
import threading
import time

import httpx
import pytest
from test_review_gateway_support import *


def reject(status: int, kind: str) -> Reply:
    return Reply(status=status, body=provider_error(kind, "the provider says no"))


# ------------------------------------------------------ G5: the provider rejects the gateway


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "authentication_error"), (403, "permission_error")],
)
def test_g5_a_provider_that_rejects_the_gateways_credentials_stops_the_gateway(
    gateway: Harness, status: int, kind: str
) -> None:
    """A revoked key, an exhausted spend limit or a missing model permission fails every request.

    Passing the provider's 401 on, request after request, ends every trial at once as an
    ``AuthenticationError`` that looks like the agent's failure, with no halt and no signal that
    the run is dead.  The gateway must stop, and say why.
    """
    gateway.mock.script(reject(status, kind))
    first = gateway.post()
    assert first.status_code == status  # the provider's own answer is passed on once
    assert gateway.spent() == 0 and gateway.reserved() == 0
    halted = gateway.status()["halted"]
    assert halted, f"a provider {status} did not halt the gateway"
    assert "credential" in halted or "key" in halted or "permission" in halted
    second = gateway.post()
    assert second.status_code == 401
    assert second.headers["x-cascadebench-refusal"] == "halted"
    assert gateway.mock.total_requests == 1
    # the log says what the client cannot tell: this answer was about the account
    assert gateway.log()[0]["refusal"] == "provider_account_error"
    assert gateway.log()[0]["outcome"] == "unbilled_error"


def test_g5_other_provider_rejections_do_not_stop_the_gateway(gateway: Harness) -> None:
    """A 400, 404, 422 or 429 concerns one request: no halt (a person would call it noise)."""
    for status, kind in (
        (400, "invalid_request_error"),
        (404, "not_found_error"),
        (413, "request_too_large"),
        (422, "invalid_request_error"),
        (429, "rate_limit_error"),
    ):
        gateway.mock.script(reject(status, kind))
        assert gateway.post().status_code == status
    assert gateway.status()["halted"] is None
    assert gateway.post().status_code == 200


# ------------------------------------------------------- false halts on well-formed answers


@pytest.mark.parametrize(
    "answer_model",
    ["claude-opus-5-5", "anthropic/claude-opus-5-5", "claude-opus-5-5-20261101"],
)
def test_the_provider_naming_the_model_in_a_known_way_does_not_halt(
    gateway: Harness, answer_model: str
) -> None:
    from mock_upstream import message

    gateway.mock.script(Reply(body=message(answer_model, "ok", usage(100, 50))))
    assert gateway.post().status_code == 200
    assert gateway.status()["halted"] is None


def test_a_prompt_slightly_above_the_count_but_inside_the_margin_does_not_halt(
    gateway: Harness,
) -> None:
    gateway.mock.count_value = lambda body: 1000
    gateway.mock.script(Reply(usage=usage(1090, 50)))  # 9 percent more than counted
    assert gateway.post().status_code == 200
    assert gateway.status()["halted"] is None


def test_the_cache_split_fields_of_a_normal_answer_do_not_halt(gateway: Harness) -> None:
    gateway.mock.count_value = lambda body: 5510  # what the provider counts for this prompt
    gateway.mock.script(
        Reply(usage=usage(10, 20, cache_read=5000, cache_write_5m=300, cache_write_1h=200))
    )
    assert gateway.post().status_code == 200
    assert gateway.status()["halted"] is None


# -------------------------------------------------------------- the real client's reactions


def test_a_halted_gateway_is_one_request_per_litellm_call_and_never_forwards(
    start_gateway: Factory,
) -> None:
    """With the real LiteLLM client: halted -> AuthenticationError, no retry, nothing forwarded."""
    import litellm

    h = start_gateway(max_consecutive_upstream_failures=1)
    h.mock.script(Reset())
    assert h.post().status_code == 502  # trips the breaker
    assert h.status()["halted"]

    async def call() -> BaseException | None:
        try:
            await litellm.acompletion(
                model="anthropic/claude-opus-5-5",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=100,
                api_base=h.base_url,
                api_key=h.token,
                num_retries=0,
            )
        except BaseException as exc:
            return exc
        return None

    before = h.mock.total_requests
    error = asyncio.run(call())
    assert isinstance(error, litellm.AuthenticationError), repr(error)
    assert "cascadebench-gateway refused" in str(error) and "[halted]" in str(error)
    assert h.mock.total_requests == before


# ------------------------------------------------------------------ load and slow paths


def test_many_clients_at_once_against_a_slow_provider_are_all_answered(
    start_gateway: Factory,
) -> None:
    h = start_gateway(max_concurrent=8)
    h.mock.default_reply = Reply(delay=0.3, usage=usage(100, 50))
    results: list[int] = []
    lock = threading.Lock()

    def one() -> None:
        with httpx.Client(base_url=h.base_url, timeout=120, trust_env=False) as client:
            r = client.post(
                "/v1/messages",
                content=json.dumps(h.body()),
                headers={"x-api-key": h.token, "content-type": "application/json"},
            )
        with lock:
            results.append(r.status_code)

    started = time.monotonic()
    threads = [threading.Thread(target=one) for _ in range(60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert sorted(results) == [200] * 60
    assert h.mock.max_in_flight <= 8  # the concurrency limit holds
    assert time.monotonic() - started < 60
    assert h.reserved() == 0


def test_a_slow_count_endpoint_does_not_block_other_requests_beyond_its_slot(
    start_gateway: Factory,
) -> None:
    h = start_gateway(max_concurrent=4, count_timeout_s=0.5)
    h.mock.count_delay = 2.0  # slower than the count timeout: every count falls back to bytes
    started = time.monotonic()
    codes = [h.post().status_code for _ in range(3)]
    assert codes == [200, 200, 200]
    assert time.monotonic() - started < 6
    assert all(line["input_bound_source"] == "bytes" for line in h.log())


# -------------------------------------------------------------- G8: a stranger and the log


def test_g8_a_stranger_cannot_grow_the_request_log(gateway: Harness) -> None:
    """Any process that reaches the loopback port may ask for any path; only the token logs."""
    before = len(gateway.log())
    for path in ("/", "/v1/other", "/_cb/x", "/v1/messages/count_tokens", "/" + "a" * 500):
        assert gateway.client.get(path).status_code == 404
        assert gateway.client.post(path, content=b"{}").status_code in (404, 401)
    assert len(gateway.log()) == before, "unauthenticated requests were written to the log"
    assert gateway.status()["counters"]["unauthenticated"] >= 5
    assert gateway.client.get("/nope", headers={"x-api-key": gateway.token}).status_code == 404
    assert len(gateway.log()) == before + 1


# ---------------------------------------------- G9: the owner-set spend limit is reached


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
def test_g9_the_providers_spend_limit_message_stops_the_gateway(
    gateway: Harness, status: int, message: str
) -> None:
    """Section 12 of docs/GATEWAY.md makes the Console spend limit the backstop; when it fires,
    the provider answers HTTP 400.  Every later request fails the same way, so stop and say so."""
    gateway.mock.script(Reply(status=status, body=provider_error("invalid_request_error", message)))
    first = gateway.post()
    assert first.status_code == status  # passed on once
    assert gateway.spent() == 0 and gateway.reserved() == 0
    halted = gateway.status()["halted"]
    assert halted and "spend limit" in halted and "credit" in halted
    second = gateway.post()
    assert second.headers["x-cascadebench-refusal"] == "halted"
    assert gateway.mock.total_requests == 1
    assert gateway.log()[0]["refusal"] == "provider_account_error"


def test_g9_an_ordinary_bad_request_does_not_stop_the_gateway(gateway: Harness) -> None:
    gateway.mock.script(
        Reply(
            status=400, body=provider_error("invalid_request_error", "prompt is too long: 250000")
        )
    )
    assert gateway.post().status_code == 400
    assert gateway.status()["halted"] is None
    assert gateway.post().status_code == 200


def test_the_account_error_halt_can_be_switched_off_by_the_owner(start_gateway: Factory) -> None:
    """halt_on_account_error = false is the documented alternative: such answers are passed on."""
    h = start_gateway(halt_on_account_error=False)
    h.mock.script(
        reject(401, "authentication_error"),
        Reply(
            status=400,
            body=provider_error(
                "invalid_request_error", "You have reached your specified API usage limits."
            ),
        ),
    )
    assert [h.post().status_code, h.post().status_code] == [401, 400]
    assert h.status()["halted"] is None
    assert h.post().status_code == 200
