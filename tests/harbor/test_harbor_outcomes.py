"""The errored-trial table: one test per row, every named exception, and the table's documentation.

Every row of ``OUTCOME_TABLE`` (``docs/ERROR_POLICY.md``) has a synthetic ``result.json`` here that
must land on that row, and a guard fails when a row is added without a case.  The synthetic results
are modelled on real Harbor 0.28.0 trial results (``tests/harbor/fixtures/sample-job``) and on the
refusals the gateway really produced in its Docker test.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cascadebench.harbor import (
    OUTCOME_TABLE,
    OutcomeClass,
    TrialStatus,
    classify_result,
    load_trial,
)
from cascadebench.harbor.outcomes import (
    ACCOUNT_ERROR_CODES,
    AGENT_ARTIFACT_ERRNOS,
    BUDGET_REFUSAL_CODES,
    GATEWAY_REFUSAL_PATTERN,
    HOST_ERRNOS,
    TRIAL_CAP_CODES,
    classify_outcome,
    outcome_table_markdown,
    rule,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample-job" / "hello-smoke__LL9cjrP"
TEMPLATE = json.loads((FIXTURE / "result.json").read_text())
REPO = Path(__file__).resolve().parents[2]


def refusal(code: str, *, paused: bool = False) -> str:
    """What LiteLLM raises for one of the gateway's own refusals, built by the gateway's code.

    ``cascadebench.gateway.errors`` writes the client text and the Anthropic error envelope; the
    real ``litellm.AuthenticationError`` (``RateLimitError`` for a transient pause) wraps them the
    way Harbor records the exception.  Nothing here is hand-written text.
    """
    import litellm

    from cascadebench.gateway.errors import Refusal, error_envelope

    refusal_ = Refusal(
        code, "the worst-case cost of this request is 0.0882816 USD.", retryable=paused
    )
    body = json.dumps(error_envelope(refusal_.http_status, refusal_.client_text, "gw-6ddaec8e-3"))
    kind = litellm.RateLimitError if paused else litellm.AuthenticationError
    return str(
        kind(
            message=f"AnthropicException - {body}",
            llm_provider="anthropic",
            model="claude-opus-5-5",
        )
    )


def make_result(
    *,
    exception: str | None = None,
    message: str = "",
    graded: bool = False,
    after_verifier: bool = False,
    reward: float = 1.0,
    verified: bool | None = None,
    traceback: str = "",
) -> dict[str, Any]:
    """A trial ``result.json``: ``graded`` = the verifier still wrote a valid reward."""
    result = copy.deepcopy(TEMPLATE)
    ok = (exception is None) if verified is None else verified
    has_reward = ok or graded
    result["verifier_result"] = {"rewards": {"reward": reward}} if has_reward else None
    result["reward_valid"] = has_reward
    if exception is None:
        result["exception_info"] = None
        return result
    finished = datetime.fromisoformat(result["verifier"]["finished_at"])
    occurred = (
        finished + timedelta(seconds=5) if after_verifier else finished - timedelta(seconds=30)
    )
    result["exception_info"] = {
        "exception_type": exception,
        "exception_message": message or f"fake {exception}",
        "exception_traceback": traceback,
        "occurred_at": occurred.astimezone(UTC).isoformat(),
    }
    return result


#: The traceback Harbor 0.28.0 recorded (reproduced here with a scratch task whose oracle solution
#: left `chmod 000 secret.txt` in the declared artifact directory; paths shortened): the failure is in
#: the host's packing of its copy of the agent's tree, in `artifact_handler.upload_artifacts`.
ARTIFACT_TRACE = """Traceback (most recent call last):
  File "/venv/site-packages/harbor/trial/trial.py", line 617, in run
    await self._run()
  File "/venv/site-packages/harbor/trial/single_step.py", line 52, in _run
    await self._run_verifier()
  File "/venv/site-packages/harbor/trial/single_step.py", line 102, in _run_verifier
    self.result.verifier_result = await self._run_separate_verifier(
  File "/venv/site-packages/harbor/trial/trial.py", line 1083, in _run_separate_verifier
    await self._artifact_handler.upload_artifacts(
  File "/venv/site-packages/harbor/trial/artifact_handler.py", line 214, in upload_artifacts
    refused = await asyncio.to_thread(
  File "/python/lib/python3.13/asyncio/threads.py", line 26, in to_thread
    return await loop.run_in_executor(None, func_call)
  File "/venv/site-packages/harbor/environments/tar_transfer.py", line 160, in copy_via_tar
    tar.add(source, arcname="." if is_dir else source.name)
  File "/python/lib/python3.13/tarfile.py", line 2333, in add
    with bltn_open(name, "rb") as f:
PermissionError: [Errno 13] Permission denied
"""
#: The same, from a Docker command that failed while the artifacts were uploaded to the verifier
#: (no host packing frame): Harbor's `upload_dir` raises Docker's own error.
UPLOAD_TRACE = ARTIFACT_TRACE.replace("copy_via_tar", "upload_dir")
TRIAL = TEMPLATE["trial_name"]


def artifact_path(*, inside: bool = True) -> str:
    """The host path in an exception message: the trial's own copy of the artifacts or not."""
    base = f"/work/jobs/run-b0001/{TRIAL}/artifacts" if inside else "/work/elsewhere/artifacts"
    return f"{base}/app/ws/secret.txt"


def collection_result(
    exception: str,
    errno_number: int | None,
    text: str = "strerror",
    *,
    inside: bool = True,
    trace: str = ARTIFACT_TRACE,
) -> dict[str, Any]:
    """A trial that ended with ``exception`` while its artifacts were collected (no reward)."""
    where = f": '{artifact_path(inside=inside)}'"
    message = (
        f"[Errno {errno_number}] {text}{where}" if errno_number is not None else f"{text}{where}"
    )
    return make_result(exception=exception, message=message, traceback=trace)


#: key -> (result.json builder or None for a directory without one, expected status, class)
CASES: dict[str, dict[str, Any]] = {
    "agent.verified": {"result": make_result(), "status": "VALID"},
    "agent.timeout": {
        "result": make_result(exception="AgentTimeoutError", graded=True, reward=0.0),
        "status": "GRADED_ERROR",
    },
    "agent.exit_code": {
        "result": make_result(exception="NonZeroAgentExitCodeError", graded=True, reward=0.0),
        "status": "GRADED_ERROR",
    },
    "agent.context_overflow": {
        "result": make_result(exception="ContextLengthExceededError", graded=True, reward=0.0),
        "status": "GRADED_ERROR",
    },
    "agent.refusal": {
        "result": make_result(exception="AgentSafetyRefusalError", graded=True, reward=0.0),
        "status": "GRADED_ERROR",
    },
    "agent.late_exception": {
        "result": make_result(
            exception="RuntimeError",
            message="log download failed",
            graded=True,
            after_verifier=True,
        ),
        "status": "GRADED_ERROR",
    },
    "agent.trial_cap": {
        "result": make_result(
            exception="AuthenticationError", message=refusal("session_cap_exceeded")
        ),
        "status": "TRIAL_CAP_EXCEEDED",
    },
    "agent.artifact_collection": {
        "result": collection_result("PermissionError", 13, "Permission denied"),
        "status": "ARTIFACT_COLLECTION_FAILED",
    },
    "infra.environment": {
        "result": make_result(exception="EnvironmentStartTimeoutError"),
        "status": "INFRA_ERROR",
    },
    "infra.artifact_host": {
        "result": collection_result("OSError", 28, "No space left on device"),
        "status": "INFRA_ERROR",
    },
    "infra.docker": {
        "result": make_result(
            exception="RuntimeError",
            message="Docker compose command failed for environment x. Command: docker compose ...",
        ),
        "status": "INFRA_ERROR",
    },
    "infra.verifier": {
        "result": make_result(exception="RewardFileNotFoundError"),
        "status": "INFRA_ERROR",
    },
    "infra.rate_limit": {
        "result": make_result(exception="RateLimitError", message="litellm.RateLimitError: 429"),
        "status": "INFRA_ERROR",
    },
    "infra.provider_outage": {
        "result": make_result(
            exception="APIConnectionError", message="litellm.APIConnectionError: Connection refused"
        ),
        "status": "INFRA_ERROR",
    },
    "infra.bad_request": {
        "result": make_result(exception="BadRequestError"),
        "status": "INFRA_ERROR",
    },
    "infra.credentials": {
        "result": make_result(
            exception="AuthenticationError",
            message="litellm.AuthenticationError: invalid x-api-key",
        ),
        "status": "INFRA_ERROR",
    },
    "infra.model_not_found": {
        "result": make_result(exception="NotFoundError", message="model 'x' not found"),
        "status": "INFRA_ERROR",
    },
    "infra.damaged_result": {"result": "damaged", "status": "DAMAGED"},
    "infra.unexpected": {
        "result": make_result(exception="ZeroDivisionError", message="division by zero"),
        "status": "INFRA_ERROR",
    },
    "budget.gateway_refused": {
        "result": make_result(
            exception="AuthenticationError", message=refusal("ceiling_exhausted")
        ),
        "status": "BUDGET_STOP",
    },
    "budget.provider_credit": {
        "result": make_result(
            exception="ApiUsageLimitError", message="Your credit balance is too low"
        ),
        "status": "BUDGET_STOP",
    },
    "human.artifact_unclassified": {
        "result": collection_result("FileNotFoundError", 2, "No such file or directory"),
        "status": "NEEDS_HUMAN",
    },
    "cancelled.signal": {
        "result": make_result(exception="CancelledError", message=""),
        "status": "CANCELLED",
    },
    "cancelled.killed": {"result": None, "status": "KILLED"},
}


def write_trial(root: Path, case: dict[str, Any]) -> Path:
    trial = root / "t__AbCdEf1"
    trial.mkdir()
    (trial / "trial.log").write_text("log")
    if case["result"] == "damaged":
        (trial / "result.json").write_text('{"schema_version": 1, "trial_na')
    elif case["result"] is not None:
        (trial / "result.json").write_text(json.dumps(case["result"]))
    return trial


#: Rows that no ``result.json`` can reach: the gateway's own log decides (``refine_with_gateway``,
#: tests/runner/test_runner_gateway_attribution.py).
LOG_ONLY = {"budget.provider_account"}


def test_every_row_of_the_table_has_a_case_and_the_other_way_round() -> None:
    assert set(CASES) | LOG_ONLY == {row.key for row in OUTCOME_TABLE}
    assert not set(CASES) & LOG_ONLY
    assert len({row.key for row in OUTCOME_TABLE}) == len(OUTCOME_TABLE)


@pytest.mark.parametrize(
    "row", [r for r in OUTCOME_TABLE if r.key not in LOG_ONLY], ids=lambda row: row.key
)
def test_every_row_classifies_its_case(row: Any, tmp_path: Path) -> None:
    case = CASES[row.key]
    record = load_trial(write_trial(tmp_path, case))
    assert record.outcome_key == row.key
    assert record.status is TrialStatus(row.status) is TrialStatus(case["status"])
    assert record.outcome_class == row.outcome.value == record.status.outcome_class.value
    assert record.retryable == row.retryable and record.wait == row.wait
    if isinstance(case["result"], dict):
        status, valid, exception = classify_result(case["result"])
        assert status is record.status and exception == record.exception_type
        # no verifier reward for the two rows the runner scores itself (reward 0, flagged)
        runner_scored = row.key in ("agent.trial_cap", "agent.artifact_collection")
        assert valid == (row.outcome is OutcomeClass.AGENT and not runner_scored)


def test_the_classes_and_what_they_mean_for_a_retry_and_for_the_result() -> None:
    by_class = {c: [r for r in OUTCOME_TABLE if r.outcome is c] for c in OutcomeClass}
    assert all(not r.retryable and not r.wait for r in by_class[OutcomeClass.AGENT])
    assert all(not r.retryable and not r.wait for r in by_class[OutcomeClass.BUDGET])
    accepted = {
        TrialStatus.VALID,
        TrialStatus.GRADED_ERROR,
        TrialStatus.TRIAL_CAP_EXCEEDED,
        TrialStatus.ARTIFACT_COLLECTION_FAILED,
    }
    assert {s for s in TrialStatus if s.accepted} == accepted
    assert all(not r.retryable and not r.wait for r in by_class[OutcomeClass.HUMAN])
    assert TrialStatus.NEEDS_HUMAN.outcome_class is OutcomeClass.HUMAN
    assert not TrialStatus.NEEDS_HUMAN.accepted
    assert {s for s in TrialStatus if s.outcome_class is OutcomeClass.AGENT} == accepted
    assert TrialStatus.BUDGET_STOP.outcome_class is OutcomeClass.BUDGET
    assert not TrialStatus.BUDGET_STOP.accepted
    # outage-class failures wait before a retry; configuration faults are not retried at all
    assert rule("infra.rate_limit").wait and rule("infra.provider_outage").wait
    assert not rule("infra.docker").wait and rule("infra.docker").retryable
    for key in ("infra.bad_request", "infra.credentials", "infra.model_not_found"):
        assert not rule(key).retryable


@pytest.mark.parametrize(
    ("row", "name"),
    [(row, name) for row in OUTCOME_TABLE for name in row.exceptions if row.key != "infra.docker"],
    ids=lambda x: getattr(x, "key", x),
)
def test_every_named_exception_lands_on_its_row(row: Any, name: str) -> None:
    graded = row.outcome is OutcomeClass.AGENT
    result = make_result(exception=name, graded=graded, reward=0.0)
    status, _, exception = classify_result(result)
    assert exception == name
    assert status is TrialStatus(row.status)


# --------------------------------------------------------------------------- the judgement calls


def test_an_agent_exception_without_a_verifier_reward_is_infrastructure() -> None:
    result = make_result(exception="AgentTimeoutError", graded=False)  # the verifier did not finish
    status, valid, _ = classify_result(result)
    assert status is TrialStatus.INFRA_ERROR and not valid
    # ... and an exception recorded before the verifier finished is not "late"
    early = make_result(exception="RuntimeError", graded=True, after_verifier=False)
    assert classify_result(early)[0] is TrialStatus.INFRA_ERROR


def test_no_exception_and_no_reward_is_a_verifier_failure_not_an_agent_failure() -> None:
    result = make_result(verified=False)
    result["verifier_result"] = None
    assert classify_result(result)[0] is TrialStatus.INFRA_ERROR
    assert load_trial_from(result).outcome_key == "infra.verifier"


def load_trial_from(result: dict[str, Any]) -> Any:
    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        return load_trial(write_trial(Path(raw), {"result": result}))


def test_harbors_own_policy_is_not_what_decides() -> None:
    # Harbor treats an unknown exception as a valid graded result; the table does not.
    result = make_result(exception="ZeroDivisionError", graded=True, reward=0.0)
    assert result["reward_valid"] is True
    assert classify_result(result)[0] is TrialStatus.INFRA_ERROR


@pytest.mark.parametrize("code", sorted(BUDGET_REFUSAL_CODES))
def test_every_final_gateway_refusal_is_a_budget_stop(code: str) -> None:
    result = make_result(exception="AuthenticationError", message=refusal(code))
    assert classify_result(result)[0] is TrialStatus.BUDGET_STOP


def test_an_unknown_final_refusal_of_the_gateway_is_also_a_stop() -> None:
    for code in ("request_too_costly", "bad_request", "model_not_allowed", "bad_token"):
        result = make_result(exception="AuthenticationError", message=refusal(code))
        status, _, _ = classify_result(result)
        assert status is TrialStatus.BUDGET_STOP, code


def test_the_per_trial_cap_is_an_agent_failure_not_a_stop() -> None:
    assert {"session_cap_exceeded"} == TRIAL_CAP_CODES
    for code in TRIAL_CAP_CODES:
        status, valid, _ = classify_result(
            make_result(exception="AuthenticationError", message=refusal(code))
        )
        assert status is TrialStatus.TRIAL_CAP_EXCEEDED and not valid  # Harbor has no reward


def test_a_gateway_pause_is_a_rate_limit_not_a_refusal() -> None:
    message = (
        "cascadebench-gateway paused this request [budget_busy]: the budget is momentarily held "
        "by requests in flight. Nothing was sent to the model provider; try again shortly."
    )
    result = make_result(exception="RateLimitError", message=message)
    assert classify_result(result)[0] is TrialStatus.INFRA_ERROR


# ----------------------------------------------------- fail closed: nothing but the cap is the agent's

#: Refusals the gateway sends as HTTP 429 (``retryable=True``): the client waits and tries again.
GATEWAY_PAUSES = {"budget_busy", "ledger_busy", "rate_cap", "ledger_anchor_unwritable"}
#: Refusals of paths that are not inference requests (404, 405): worded differently, never sent
#: by Terminus-2.
GATEWAY_NOT_INFERENCE = {"not_served", "method_not_allowed"}


def gateway_codes() -> set[str]:
    """Every refusal code written in the gateway package's source (read, not imported)."""
    found: set[str] = set()
    for source in sorted((REPO / "src" / "cascadebench" / "gateway").glob("*.py")):
        found |= set(
            re.findall(r'(?:Refusal|_refuse)\(\s*"([a-z][a-z_]+)"', source.read_text("utf-8"))
        )
    return found


def test_the_gateway_package_has_the_refusal_codes_this_test_knows_about() -> None:
    codes = gateway_codes()
    assert {"session_cap_exceeded", "ceiling_exhausted", "halted", "request_too_costly"} <= codes
    assert codes >= GATEWAY_PAUSES | GATEWAY_NOT_INFERENCE  # a renamed code must be looked at


def test_every_final_refusal_the_gateway_can_send_is_a_stop_except_the_trial_cap() -> None:
    """Drift guard: the texts are built by the gateway's own code, for every code it has."""
    final = gateway_codes() - GATEWAY_PAUSES - GATEWAY_NOT_INFERENCE
    assert len(final) > 15
    for code in sorted(final):
        message = refusal(code)
        assert GATEWAY_REFUSAL_PATTERN.search(message), code
        result = make_result(exception="AuthenticationError", message=message)
        outcome = classify_result(result)[0]
        if code in TRIAL_CAP_CODES:
            assert outcome is TrialStatus.TRIAL_CAP_EXCEEDED, code
        else:
            assert outcome is TrialStatus.BUDGET_STOP, code


def test_every_pause_the_gateway_can_send_is_a_rate_limit_that_waits() -> None:
    for code in sorted(GATEWAY_PAUSES):
        message = refusal(code, paused=True)
        assert "paused this request" in message and "refused" not in message.split("[")[0], code
        record = classify_result(make_result(exception="RateLimitError", message=message))
        assert record[0] is TrialStatus.INFRA_ERROR, code


@pytest.mark.parametrize(
    "message",
    [
        # a refusal without a readable code
        "litellm.AuthenticationError: AnthropicException - cascadebench-gateway refused this request",
        "litellm.AuthenticationError: cascadebench-gateway refused this request []: no code",
        "litellm.AuthenticationError: cascadebench-gateway refused this request [CEILING!]: odd",
        # a code that does not exist (a newer gateway)
        "litellm.AuthenticationError: cascadebench-gateway refused this request "
        "[a_code_from_the_future]: final.",
    ],
)
def test_a_refusal_with_no_code_or_an_unknown_code_stops_the_run_and_is_never_the_agents(
    message: str,
) -> None:
    status, valid, exception = classify_result(
        make_result(exception="AuthenticationError", message=message)
    )
    assert status is TrialStatus.BUDGET_STOP and not valid and exception == "AuthenticationError"
    # and not even a trial that was graded (a valid reward) turns a refusal into the agent's result
    graded = make_result(exception="AuthenticationError", message=message, graded=True, reward=0.0)
    assert classify_result(graded)[0] is TrialStatus.BUDGET_STOP


def test_only_the_per_trial_cap_code_is_the_agents() -> None:
    assert {"session_cap_exceeded"} == TRIAL_CAP_CODES
    assert not TRIAL_CAP_CODES & BUDGET_REFUSAL_CODES
    for code in sorted(gateway_codes() - TRIAL_CAP_CODES - GATEWAY_PAUSES - GATEWAY_NOT_INFERENCE):
        result = make_result(exception="AuthenticationError", message=refusal(code))
        assert classify_result(result)[0].outcome_class is OutcomeClass.BUDGET, code


def test_the_provider_account_error_is_the_gateways_code_and_has_no_refusal_text() -> None:
    """The provider's own error reaches the trial; only the gateway's log carries the code."""
    from cascadebench.gateway.app import ACCOUNT_ERROR_CODE

    assert ACCOUNT_ERROR_CODES == {ACCOUNT_ERROR_CODE} == {"provider_account_error"}
    assert not ACCOUNT_ERROR_CODES & (BUDGET_REFUSAL_CODES | TRIAL_CAP_CODES)
    for exception, message in (
        (
            "BadRequestError",
            "litellm.BadRequestError: You have reached your specified API usage limits",
        ),
        ("AuthenticationError", "litellm.AuthenticationError: invalid x-api-key"),
    ):
        outcome = classify_result(make_result(exception=exception, message=message))
        # by itself the exception is a harness/credential fault (not retried): the gateway's log
        # says "provider_account_error" and the runner turns it into a budget stop
        assert outcome[0] is TrialStatus.INFRA_ERROR
    row = rule("budget.provider_account")
    assert row.outcome is OutcomeClass.BUDGET and not row.retryable and not row.wait
    assert row.status == "BUDGET_STOP"


def test_a_graded_timeout_with_connection_trouble_in_its_logs_is_flagged(tmp_path: Path) -> None:
    case = {"result": CASES["agent.timeout"]["result"]}
    trial = write_trial(tmp_path, case)
    (trial / "trial.log").write_text("litellm.APIConnectionError: Connection refused\n" * 3)
    record = load_trial(trial)
    assert record.status is TrialStatus.GRADED_ERROR  # still the agent's: counted as a failure
    assert record.suspect_outage and record.outcome_key == "agent.timeout"
    other = tmp_path / "other"
    other.mkdir()
    assert not load_trial(write_trial(other, case)).suspect_outage


# ---------------------------------------- the artifact collection: the agent's damage, the host, a person


def classify_collection(result: dict[str, Any]) -> Any:
    return classify_outcome(result, has_reward=False, reward_valid=False)


@pytest.mark.parametrize(
    ("exception", "errno_number", "text"),
    [
        ("PermissionError", 13, "Permission denied"),  # chmod 000 on a file or a directory
        ("OSError", 36, "File name too long"),  # a directory chain past PATH_MAX
    ],
)
def test_the_agents_own_damage_to_its_artifacts_is_the_agents(
    exception: str, errno_number: int, text: str
) -> None:
    outcome = classify_collection(collection_result(exception, errno_number, text))
    assert outcome.key == "agent.artifact_collection"
    assert outcome.rule.status == "ARTIFACT_COLLECTION_FAILED"
    assert outcome.rule.outcome is OutcomeClass.AGENT and not outcome.rule.retryable
    assert outcome.detail is not None and f"[Errno {errno_number}]" in outcome.detail
    assert classify_result(collection_result(exception, errno_number, text))[0] is (
        TrialStatus.ARTIFACT_COLLECTION_FAILED
    )


@pytest.mark.parametrize(
    "errno_number", [5, 6, 12, 19, 23, 24, 28, 30, 122], ids=lambda n: f"errno-{n}"
)
def test_a_host_error_while_the_artifacts_are_copied_stays_infrastructure(
    errno_number: int,
) -> None:
    outcome = classify_collection(collection_result("OSError", errno_number, "host trouble"))
    assert outcome.key == "infra.artifact_host" and outcome.rule.retryable
    assert classify_result(collection_result("OSError", errno_number))[0] is TrialStatus.INFRA_ERROR


@pytest.mark.parametrize("errno_number", [1, 2, 17, 20, 21, 40, 95], ids=lambda n: f"errno-{n}")
def test_an_errno_that_is_neither_the_agents_nor_the_hosts_is_for_a_person(
    errno_number: int,
) -> None:
    outcome = classify_collection(collection_result("OSError", errno_number, "who knows"))
    assert outcome.key == "human.artifact_unclassified"
    assert classify_result(collection_result("OSError", errno_number))[0] is TrialStatus.NEEDS_HUMAN


def test_the_agents_errno_on_a_path_outside_the_trials_own_artifacts_is_for_a_person() -> None:
    for errno_number in (13, 36):
        result = collection_result("PermissionError", errno_number, "x", inside=False)
        assert classify_collection(result).key == "human.artifact_unclassified"
    # another trial's artifacts directory is not this trial's either
    other = collection_result("PermissionError", 13, "x")
    other["exception_info"]["exception_message"] = other["exception_info"][
        "exception_message"
    ].replace(TRIAL, "other-task__AbCdEfG")
    assert classify_collection(other).key == "human.artifact_unclassified"


def test_an_os_error_without_an_errno_or_an_unknown_type_in_the_collection_is_for_a_person() -> (
    None
):
    assert (
        classify_collection(collection_result("OSError", None, "no number here")).key
        == "human.artifact_unclassified"
    )
    for exception in ("TarError", "ValueError", "AttributeError", "MemoryError"):
        result = make_result(exception=exception, message="boom", traceback=ARTIFACT_TRACE)
        assert classify_collection(result).key == "human.artifact_unclassified", exception


def test_the_host_packing_frame_is_what_makes_it_the_agents() -> None:
    """The same errno raised by Docker's upload (no `copy_via_tar` frame) is not the agent's."""
    result = collection_result("PermissionError", 13, "Permission denied", trace=UPLOAD_TRACE)
    assert classify_collection(result).key == "human.artifact_unclassified"


def test_docker_and_named_harbor_errors_during_the_collection_keep_their_rows() -> None:
    docker = make_result(
        exception="RuntimeError",
        message="Docker compose command failed for environment x. Command: docker compose cp ...",
        traceback=UPLOAD_TRACE,
    )
    assert classify_collection(docker).key == "infra.docker"
    named = make_result(
        exception="DownloadVerifierDirError", message="could not download", traceback=UPLOAD_TRACE
    )
    assert classify_collection(named).key == "infra.environment"


def test_the_same_exceptions_elsewhere_are_not_the_collection() -> None:
    """Without the collection's frames a PermissionError is as unexpected as it always was."""
    elsewhere = make_result(
        exception="PermissionError", message=f"[Errno 13] Permission denied: '{artifact_path()}'"
    )
    assert classify_collection(elsewhere).key == "infra.unexpected"
    other_trace = make_result(
        exception="OSError",
        message=f"[Errno 36] File name too long: '{artifact_path()}'",
        traceback='Traceback (most recent call last):\n  File "harbor/trial/trial.py", line 1, in run\n',
    )
    assert classify_collection(other_trace).key == "infra.unexpected"


def test_a_trial_that_was_graded_is_never_reclassified_by_a_late_collection_error() -> None:
    """A verifier reward exists, so no collection error can have prevented the grading."""
    late = make_result(
        exception="PermissionError",
        message=f"[Errno 13] Permission denied: '{artifact_path()}'",
        traceback=ARTIFACT_TRACE,
        graded=True,
        after_verifier=True,
    )
    status, valid, _ = classify_result(late)
    assert status is TrialStatus.GRADED_ERROR and valid is True  # agent.late_exception
    assert classify_outcome(late, has_reward=True, reward_valid=True).key == "agent.late_exception"


def test_the_table_says_how_the_three_collection_rows_are_told_apart() -> None:
    text = outcome_table_markdown()
    agent = rule("agent.artifact_collection").detected_by
    assert "[Errno 13]" in agent and "[Errno 36]" in agent and "artifacts/" in agent
    host = rule("infra.artifact_host").detected_by
    assert "28" in host and "122" in host and "infra.docker" in host
    human = rule("human.artifact_unclassified").detected_by
    assert "neither the agent's nor the host's" in human
    assert {13, 36} == AGENT_ARTIFACT_ERRNOS and not AGENT_ARTIFACT_ERRNOS & HOST_ERRNOS
    for key in ("agent.artifact_collection", "infra.artifact_host", "human.artifact_unclassified"):
        assert f"`{key}`" in text


# --------------------------------------------------------------------------- the documentation


def test_the_error_policy_document_lists_every_row() -> None:
    text = (REPO / "docs" / "ERROR_POLICY.md").read_text(encoding="utf-8")
    for row in OUTCOME_TABLE:
        assert f"`{row.key}`" in text, row.key
        for name in row.exceptions:
            assert name in text, (row.key, name)
    for code in sorted(BUDGET_REFUSAL_CODES | TRIAL_CAP_CODES | ACCOUNT_ERROR_CODES):
        assert code in text, code
    assert outcome_table_markdown() in text  # the table in the document is the code's table
