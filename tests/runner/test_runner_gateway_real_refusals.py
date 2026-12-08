"""The runner against a real, running gateway and the real LiteLLM client (no provider, no money).

A real ``GatewayServer`` (loopback, ephemeral port, the gateway's own code for admission, refusals,
the request log and the status document) is started in this process.  Its provider is a stub
transport that never leaves the process (``httpx.MockTransport``) and its key is a fake string, so
no request can reach a provider; the ledger is a temporary one.  The real ``litellm`` client calls
it, and what LiteLLM raises is what Harbor records in a trial's ``exception_message``.  The runner's
classification, its attribution by session key and its readiness check are then run on those real
refusals, the real request log and the real status document: the contract between the two packages,
not a copy of it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from route_fakes import gateway_files
from runner_fakes import write_trial

from cascadebench.budget import Ledger, record_authorization
from cascadebench.gateway.config import GatewayConfig, load_config
from cascadebench.gateway.credentials import Secret
from cascadebench.gateway.server import GatewayServer
from cascadebench.gateway.status import collect_status
from cascadebench.harbor import load_trial
from cascadebench.harbor.outcomes import classify_outcome
from cascadebench.runner import GatewayUnavailable, PackageGatewayClient
from cascadebench.runner.gateway_client import summarize_session, trial_session_key
from cascadebench.runner.reconcile import refine_with_gateway

TOKEN = "token-for-the-real-gateway-test-0123456789"
TRIAL = "alpha__AbCdEfG__agent"
EXPERIMENT = "rt-real"
LIMIT_TEXT = "You have reached your specified API usage limits. You will regain access soon."


@pytest.fixture(scope="module", autouse=True)
def _litellm_offline() -> None:
    # What Harbor sets for its own process: LiteLLM must not fetch its cost map from the internet.
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")


def provider_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "msg_stub",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "hi"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 12, "output_tokens": 5},
        },
    )


def provider_limit(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        400,
        json={"type": "error", "error": {"type": "invalid_request_error", "message": LIMIT_TEXT}},
    )


@dataclass
class Real:
    server: GatewayServer
    config: GatewayConfig
    ledger: Ledger
    forwarded: list[str]

    def call(
        self,
        *,
        session: str = TRIAL,
        model: str = "anthropic/claude-opus-5-5",
        api_key: str | None = None,
    ) -> Any:
        """One real LiteLLM call; returns what it raised (or the response)."""
        import litellm

        try:
            return litellm.completion(
                model=model,
                messages=[{"role": "user", "content": "hello"}],
                max_tokens=100,
                api_base=self.server.base_url,
                api_key=self.server.token if api_key is None else api_key,
                num_retries=0,
                timeout=30,
                extra_headers={"X-Session-ID": session},
            )
        except Exception as exc:
            return exc

    def rows(self) -> list[dict[str, Any]]:
        return PackageGatewayClient().request_log(Path(self.config.source))


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., Real]]:
    started: list[GatewayServer] = []

    def factory(
        *,
        upstream: Callable[[httpx.Request], httpx.Response] = provider_ok,
        limit: str = "17",
        **files: Any,
    ) -> Real:
        forwarded: list[str] = []

        def recording(request: httpx.Request) -> httpx.Response:
            forwarded.append(request.url.path)
            return upstream(request)

        made = gateway_files(tmp_path, experiment=EXPERIMENT, **files)
        config = load_config(made.config)
        ledger = Ledger(config.ledger)
        ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
        record_authorization(
            ledger,
            experiment=EXPERIMENT,
            limit=Decimal(limit),
            approved_by="pytest",
            instruction="test fixture on a temporary ledger",
        )
        server = GatewayServer(
            config,
            api_key=Secret("fake-provider-key-for-tests-only"),
            token=TOKEN,
            ledger=Ledger(config.ledger),
            transport=httpx.MockTransport(recording),
        )
        server.start()
        started.append(server)
        return Real(server, config, ledger, forwarded)

    yield factory
    for server in started:
        server.stop()


def classify(error: BaseException) -> Any:
    result = {
        "exception_info": {
            "exception_type": type(error).__name__,
            "exception_message": str(error),
            "occurred_at": "2026-12-07T00:00:00+00:00",
        }
    }
    return classify_outcome(result, has_reward=False, reward_valid=False)


# ------------------------------------------------------------------ real refusals, real exceptions


def test_a_real_session_cap_refusal_is_the_agents_and_is_confirmed_by_the_real_log(
    start: Callable[..., Real],
) -> None:
    real = start(cap="0.001")  # one request's worst case is far above a tenth of a cent
    error = real.call()
    assert type(error).__name__ == "AuthenticationError" and "[session_cap_exceeded]" in str(error)
    assert classify(error).key == "agent.trial_cap"
    assert real.forwarded == []  # nothing reached the provider
    summary = summarize_session(real.rows(), TRIAL)
    assert summary.known and summary.final_refusals == ("session_cap_exceeded",)
    status = PackageGatewayClient().status(Path(real.config.source))
    assert status["sessions"][TRIAL]["refused_for_cap"] is True
    assert status["sessions_refused_for_cap"] == [TRIAL]


@pytest.mark.parametrize(
    ("files", "code"),
    [
        ({"per_request_cap": "0.0001"}, "request_too_costly"),
        ({"limit": "0.001"}, "authorization_exhausted"),
        ({}, "unknown_model"),
        ({}, "bad_token"),
        ({}, "halted"),
    ],
)
def test_every_other_real_refusal_stops_the_run(
    start: Callable[..., Real], files: dict[str, Any], code: str
) -> None:
    real = start(**files)
    if code == "halted":
        real.server.app.halt("a test halted the gateway")
    if code == "unknown_model":
        error = real.call(model="anthropic/claude-made-up-9")
    elif code == "bad_token":
        error = real.call(api_key="not-the-token-at-all")
    else:
        error = real.call()
    assert type(error).__name__ == "AuthenticationError" and f"[{code}]" in str(error), str(error)
    outcome = classify(error)
    assert outcome.key == "budget.gateway_refused" and outcome.gateway_code == code
    assert real.forwarded == []


def test_a_real_pause_is_a_rate_limit_that_waits_not_a_refusal(start: Callable[..., Real]) -> None:
    real = start(extra={"max_requests_per_minute": "1"})
    assert not isinstance(real.call(), BaseException)  # the first request of the minute passes
    error = real.call()  # the second is paused (HTTP 429), not refused
    assert type(error).__name__ == "RateLimitError" and "[rate_cap]" in str(error), str(error)
    assert "paused this request" in str(error) and "refused" not in str(error)
    outcome = classify(error)
    assert outcome.key == "infra.rate_limit" and outcome.rule.wait and outcome.rule.retryable
    assert real.forwarded == ["/v1/messages"]  # only the first request was forwarded


# ----------------------------------------------------------- attribution by the real session key


def test_a_trials_summarisation_and_continuation_calls_are_found_under_its_session_key(
    start: Callable[..., Real],
) -> None:
    real = start()
    ids = [TRIAL, f"{TRIAL}-summarization-1-summary", f"{TRIAL}-cont-1"]
    for session in ids:
        assert not isinstance(real.call(session=session), BaseException)
    real.call(session="beta__ZzZzZzZ__agent")  # another trial
    rows = real.rows()
    assert {r["client_session"] for r in rows} >= set(ids)
    assert {r["session_key"] for r in rows if r["client_session"] in ids} == {TRIAL}
    for recorded in ids:  # whichever of the trial's ids the trajectory recorded
        assert trial_session_key(recorded) == TRIAL
    summary = summarize_session(rows, f"{TRIAL}-cont-1")
    assert summary.n_requests == 3 and summary.key == TRIAL
    # the log's booking of the trial is the ledger's own total for its session
    sessions = PackageGatewayClient().status(Path(real.config.source))["sessions"]
    assert Decimal(sessions[TRIAL]["spent_usd"]) == summary.booked_usd > 0


# ----------------------------------------------- the provider's account error (seen only in the log)


def test_the_providers_spend_limit_is_a_budget_stop_that_only_the_real_log_reveals(
    start: Callable[..., Real], tmp_path: Path
) -> None:
    real = start(upstream=provider_limit)
    error = real.call()
    assert type(error).__name__ == "BadRequestError" and LIMIT_TEXT in str(error)
    assert "cascadebench-gateway" not in str(error)  # the provider's own error, not a refusal text
    assert classify(error).key == "infra.bad_request"  # by itself: a harness fault, not retried
    summary = summarize_session(real.rows(), TRIAL)
    assert summary.final_refusals == ("provider_account_error",)
    # the runner joins the two: the trial is a budget stop, never retried, never the agent's
    jobs, task = tmp_path / "jobs", tmp_path / "alpha"
    jobs.mkdir()
    task.mkdir()
    trial_dir = write_trial(
        jobs,
        task_path=task,
        agent="terminus-2",
        model="anthropic/claude-opus-5-5",
        kwargs={},
        status="EXC:BadRequestError",
        exception_message=str(error),
        session_id=TRIAL,
    )
    refined = refine_with_gateway(load_trial(trial_dir), summary)
    assert refined.outcome_key == "budget.provider_account" and not refined.retryable
    assert (
        refined.status.value == "BUDGET_STOP" and refined.gateway_code == "provider_account_error"
    )
    # and the gateway halted at once: the next batch's readiness check refuses to start
    document = collect_status(real.config)
    assert document["halted"] is True and document["ready"] is False
    with pytest.raises(GatewayUnavailable, match="halted"):
        PackageGatewayClient().attest(
            Path(real.config.source),
            base_url=real.server.base_url,
            experiment=EXPERIMENT,
            ledger=real.config.ledger,
        )


def test_a_running_ready_gateway_is_attested_end_to_end(start: Callable[..., Real]) -> None:
    real = start()
    report = PackageGatewayClient().attest(
        Path(real.config.source),
        base_url=real.server.base_url,
        experiment=EXPERIMENT,
        ledger=real.config.ledger,
    )
    assert report.attestation.session == real.server.app.controller.session
    assert report.attestation.token_file == real.config.token_path
    assert report.per_session_cap_usd == Decimal("4") and report.available_under_ceiling_usd > 0
    assert TOKEN not in repr(report)  # the token's value is never part of what is recorded
