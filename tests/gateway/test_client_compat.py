"""The gateway against the client Terminus-2 really uses: Harbor's LiteLLM wrapper and LiteLLM.

These tests are the evidence for the claims in docs/GATEWAY.md section 4: which request shapes
the client sends, that the gateway accepts them, and how each kind of refusal reaches the agent
(final refusals as ``AuthenticationError``, which Harbor's wrapper does not retry; the rate cap
as ``RateLimitError``).  No request leaves the machine: the base URL is the loopback gateway.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import litellm
import pytest
from gwsupport import PRICES_AS_OF, Harness
from harbor.llms.lite_llm import LiteLLM
from mock_upstream import Reply, usage

from cascadebench.gateway.config import DEFAULT_ANTHROPIC_VERSIONS

pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")

D = Decimal
Factory = Callable[..., Harness]
MODEL = "anthropic/claude-opus-5-5"


def llm(h: Harness, **kwargs: Any) -> LiteLLM:
    return LiteLLM(model_name=MODEL, api_base=h.base_url, api_key=h.token, **kwargs)


def call(h: Harness, **kwargs: Any) -> Any:
    options = {"max_tokens": 1000}
    options.update(kwargs.pop("call", {}))
    return asyncio.run(llm(h, **kwargs).call("hello", message_history=[], **options))


def test_terminus_2_style_call_succeeds_and_is_settled(gateway: Harness) -> None:
    gateway.mock.default_reply = Reply(usage=usage(100, 50, cache_read=10), text='{"analysis":"x"}')
    response = call(gateway)
    assert response.content == '{"analysis":"x"}'
    assert response.usage is not None and response.usage.completion_tokens == 50
    assert gateway.spent() == (D(100) * 4 + D(10) * D("0.2") + D(50) * 20) / 1_000_000
    body = gateway.mock.messages[0].json()
    # Exactly what LiteLLM 1.112.2 sends for Terminus-2's default settings, nothing extra.
    assert sorted(body) == ["max_tokens", "messages", "model"]
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 1000
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    # The API version LiteLLM sends is the one the gateway forwards by default (and the only one):
    # a LiteLLM that moved to another would be refused as ``unsupported_version``, which is the point.
    assert gateway.mock.messages[0].headers["anthropic-version"] in DEFAULT_ANTHROPIC_VERSIONS


def test_reasoning_effort_and_thinking_are_accepted_as_they_are_sent(gateway: Harness) -> None:
    call(gateway, reasoning_effort="high")
    sent = gateway.mock.messages[-1].json()
    assert sent["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert sent["output_config"] == {"effort": "high"}
    call(gateway, max_thinking_tokens=2048)
    assert gateway.mock.messages[-1].json()["output_config"] == {"effort": "medium"}
    assert [line["outcome"] for line in gateway.log()] == ["ok", "ok"]


def test_a_session_id_is_stripped_and_attributes_the_log_line(gateway: Harness) -> None:
    call(gateway, session_id="trial-42")
    assert "session_id" not in gateway.mock.messages[0].json()
    assert gateway.log()[0]["client_session"] == "trial-42"


def test_without_an_explicit_max_tokens_litellm_asks_for_128000_and_is_refused(
    gateway: Harness,
) -> None:
    """The finding the pilot configuration must act on: set max_tokens through llm_call_kwargs."""
    with pytest.raises(litellm.AuthenticationError) as raised:
        asyncio.run(llm(gateway).call("hello", message_history=[]))
    assert "max_tokens_over_limit" in str(raised.value)
    assert "llm_call_kwargs" in str(raised.value)
    assert gateway.mock.total_requests == 0


@pytest.mark.parametrize(
    "scenario", ["ceiling", "request-cap", "bad-token", "halted", "ledger", "stale"]
)
def test_a_final_refusal_reaches_the_agent_as_an_authentication_error_and_is_not_retried(
    start_gateway: Factory, scenario: str
) -> None:
    from datetime import timedelta

    clock = {"today": PRICES_AS_OF + timedelta(days=2)}
    overrides: dict[str, Any] = {"today": lambda: clock["today"]}
    if scenario == "ceiling":
        overrides.update(ceiling_usd=D("0.001"), per_request_cap_usd=D("0.001"))
        h = start_gateway(**overrides)
    elif scenario == "request-cap":
        h = start_gateway(per_request_cap_usd=D("0.001"), **overrides)
    else:
        h = start_gateway(**overrides)
    if scenario == "bad-token":
        h.token = "cbgw-wrong"
    elif scenario == "halted":
        h.server.app.halt("test")
    elif scenario == "ledger":
        h.config.ledger.write_bytes(h.config.ledger.read_bytes() + b"junk\n")
    elif scenario == "stale":
        clock["today"] = PRICES_AS_OF + timedelta(days=400)

    started = time.monotonic()
    with pytest.raises(litellm.AuthenticationError):
        call(h)
    # Harbor's wrapper retries any other exception three times with waits of at least 4 seconds.
    assert time.monotonic() - started < 3.0
    assert h.mock.total_requests == 0
    assert len(h.log()) == 1, "exactly one request reached the gateway: no retry"


def test_the_rate_cap_reaches_the_agent_as_a_rate_limit_error(start_gateway: Factory) -> None:
    h = start_gateway(max_requests_per_minute=1)
    assert call(h).content
    with pytest.raises(litellm.RateLimitError):
        asyncio.run(
            litellm.acompletion(
                model=MODEL,
                messages=[{"role": "user", "content": "hello"}],
                api_base=h.base_url,
                api_key=h.token,
                max_tokens=1000,
            )
        )
    assert h.mock.total_requests == 1


def test_provider_errors_reach_the_agent_as_their_usual_exceptions(gateway: Harness) -> None:
    body = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    gateway.mock.script(Reply(status=529, body=body))
    with pytest.raises(litellm.InternalServerError):
        asyncio.run(
            litellm.acompletion(
                model=MODEL,
                messages=[{"role": "user", "content": "hello"}],
                api_base=gateway.base_url,
                api_key=gateway.token,
                max_tokens=1000,
            )
        )
    assert gateway.spent() == 0


def test_litellm_streaming_through_the_gateway_is_settled_exactly(gateway: Harness) -> None:
    from mock_upstream import Stream

    gateway.mock.script(Stream(usage_start=usage(100, 1), output_tokens=40, text="hello there"))

    async def run() -> str:
        stream = await litellm.acompletion(
            model=MODEL,
            messages=[{"role": "user", "content": "hello"}],
            api_base=gateway.base_url,
            api_key=gateway.token,
            max_tokens=1000,
            stream=True,
        )
        text = ""
        async for chunk in stream:
            text += chunk.choices[0].delta.content or ""
        return text

    assert "hello there" in asyncio.run(run())
    assert gateway.spent() == (D(100) * 4 + D(40) * 20) / 1_000_000
    assert gateway.log()[0]["stream"] is True


def test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried(
    start_gateway: Factory,
) -> None:
    """Harbor's wrapper does not retry it, so one gateway request is all a capped trial costs."""
    h = start_gateway(per_session_cap_usd=D("0.0296208"))  # the worst case of the request below
    agent = llm(h, session_id="trial-77")
    assert asyncio.run(agent.call("hello", message_history=[], max_tokens=1000)).content
    started = time.monotonic()
    with pytest.raises(litellm.AuthenticationError) as raised:
        asyncio.run(agent.call("hello again", message_history=[], max_tokens=1000))
    assert time.monotonic() - started < 3.0
    assert "cascadebench-gateway refused this request [session_cap_exceeded]" in str(raised.value)
    assert h.mock.total_requests == 1
    assert [line["refusal"] for line in h.log()] == [None, "session_cap_exceeded"]
    assert {line["session_key"] for line in h.log()} == {"trial-77"}
