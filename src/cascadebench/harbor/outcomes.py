"""The errored-trial policy as a table: every way a trial can end, mapped to one class.

Spec section 7 (docs/RESEARCH_SPECIFICATION.md): separate infrastructure failures from genuine
model failures; retry the former under a predefined, bounded policy and record them
separately; count a genuine agent failure under valid conditions as a failed trial; count
agent-caused timeouts within the predefined budget as failures; report unresolved
infrastructure failures; never silently discard a trial.

:data:`OUTCOME_TABLE` is that policy, row by row.  :func:`classify_outcome` reads one parsed
``result.json`` (or the absence of one) and returns the matching row as an
:class:`Outcome`.  ``docs/ERROR_POLICY.md`` prints the table (a test keeps the two in step) and
``tests/harbor/test_harbor_outcomes.py`` has a test per row.

The classes
-----------

``agent``      a genuine outcome of the agent under valid conditions: the verifier's reward
               stands, a failure counts as a failed trial, nothing is retried
``infra``      the trial says nothing about the agent: retried under the experiment's bounded
               retry policy, recorded separately, reported when it stays unresolved
``budget``     a spending bound stopped the trial (the gateway refused, or the provider has no
               credit): never retried, never an agent failure, the run stops, the unit stays pending
``human``      the outcome cannot be classified safely (an unrecognised error while the agent's
               artifacts were collected): neither excluded nor counted, never retried; the run
               stops and a person decides (fail closed means "stop and ask", never "exclude")
``cancelled``  somebody stopped or killed it: not the unit's fault, re-run (bounded separately)

Harbor's own policy table (``harbor/models/trial/error_policy.py``) is *not* used to decide the
class: it lists a few dozen names and treats every other exception as a valid, graded result.
Here an exception that is not in the table is infrastructure (the safe default: a re-run costs
time, a wrongly accepted crash biases the result), except an exception recorded *after* the
verifier finished with a valid reward (teardown noise), which leaves the reward standing.

Where a row says "wait", a retry waits for the experiment's backoff first (the cause is load
or an outage elsewhere, and a repeat at once would meet the same condition).
"""

from __future__ import annotations

import errno
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

__all__ = [
    "ACCOUNT_ERROR_CODES",
    "AGENT_ARTIFACT_ERRNOS",
    "BUDGET_REFUSAL_CODES",
    "GATEWAY_REFUSAL_PATTERN",
    "HOST_ERRNOS",
    "OUTCOME_TABLE",
    "TRIAL_CAP_CODES",
    "Outcome",
    "OutcomeClass",
    "OutcomeRule",
    "classify_outcome",
    "outcome_table_markdown",
    "rule",
]


class OutcomeClass(StrEnum):
    """The four classes of the errored-trial policy."""

    AGENT = "agent"
    INFRA = "infra"
    BUDGET = "budget"
    HUMAN = "human"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class OutcomeRule:
    """One row of the table.

    Attributes:
        key: Stable identifier (``agent.timeout``); recorded in results and events.
        outcome: The class.
        status: The ``TrialStatus`` value a trial of this row gets.
        detected_by: How the row is recognised (exception names, message, or state).
        retryable: Whether an ``infra`` row is retried at all (``False``: the cause cannot be
            fixed by running the same configuration again, so the unit is reported as
            unresolved at once).
        wait: Whether a retry waits for the backoff first.
        examples: What kind of event lands here (for the documentation).
        reason: Why the row has this class.
    """

    key: str
    outcome: OutcomeClass
    status: str
    detected_by: str
    retryable: bool
    wait: bool
    examples: str
    reason: str
    exceptions: tuple[str, ...] = ()


#: Final refusals of the gateway after which the run must stop (the budget, the ledger or the
#: gateway itself is the reason; docs/GATEWAY.md 5.3, 5.5).  Any other final refusal of the
#: gateway (bad request, model not allowed, bad token, ...), a refusal whose message carries no
#: code and a code this table does not know is a fault of the harness configuration or of a newer
#: gateway; it also stops the run (fail closed: nothing but the per-trial cap is ever scored as
#: the agent's failure), see :func:`classify_outcome`.
BUDGET_REFUSAL_CODES: Final = frozenset(
    {
        "ceiling_exhausted",
        "authorization_exhausted",
        "grant_exhausted",
        "no_authorization",
        "authorization_revoked",
        "request_limit",
        "request_too_costly",
        "halted",
        "shutting_down",
        "ledger_unverifiable",
        "ledger_unavailable",
        "internal_error",
        "stale_prices",
    }
)

#: The code the gateway writes to its request log (and nowhere else) when the *provider* rejected
#: its credentials or said that the account's spend limit is reached or its credit is used up
#: (``cascadebench.gateway.app.ACCOUNT_ERROR_CODE``).  The trial that got that answer sees the
#: provider's own error (an ``AuthenticationError`` or a ``BadRequestError``), not a gateway
#: refusal; only the log says so.  The gateway halts at once, and the run stops.
ACCOUNT_ERROR_CODES: Final = frozenset({"provider_account_error"})

#: The refusal code of the gateway's per-trial (per-session) cost cap (``per_session_cap_usd``;
#: ``cascadebench.gateway.admission``; sent as a final refusal, HTTP 401, and logged with the trial's
#: session): the trial itself used up its allowance.  That is the agent's doing, not a stop of the
#: run.
TRIAL_CAP_CODES: Final = frozenset({"session_cap_exceeded"})

#: What the gateway puts in the message of every final refusal (``cascadebench.gateway.errors``):
#: ``cascadebench-gateway refused this request [code]: ...``.  The code is optional here on
#: purpose: a refusal whose code cannot be read still stops the run.
GATEWAY_REFUSAL_PATTERN: Final = re.compile(
    r"cascadebench-gateway refused this request(?: \[(?P<code>[a-z_0-9]+)\])?"
)

#: Where Harbor 0.28.0 collects the artifacts the agent left (``harbor/trial/artifact_handler.py``)
#: and where it packs its host copy of them for the verifier container (``copy_via_tar``).  A
#: trial's ``exception_traceback`` names them, which is how an error of the *collection* is told
#: from the same exception type raised anywhere else.
ARTIFACT_PHASE_MARKER: Final = "artifact_handler.py"
ARTIFACT_PACKING_MARKER: Final = "copy_via_tar"

#: The ``[Errno N]`` values that the agent's own files cause when the host reads its copy of them:
#: a file or directory it left unreadable (mode 000: ``EACCES``) and a tree whose paths are too
#: long for the host (``ENAMETOOLONG``).  Docker copied them without complaint; the host cannot
#: read them back.  Nothing else is the agent's (docs/ERROR_POLICY.md section 7).
AGENT_ARTIFACT_ERRNOS: Final = frozenset({errno.EACCES, errno.ENAMETOOLONG})

#: The ``[Errno N]`` values that say the host, not the agent's files, failed while reading or
#: writing the copy: no space or quota left, an I/O error, a read-only file system, out of memory
#: or file descriptors, a missing device.  A retry may succeed once the host is fixed.
HOST_ERRNOS: Final = frozenset(
    {
        errno.EIO,
        errno.ENXIO,
        errno.ENOMEM,
        errno.ENODEV,
        errno.ENFILE,
        errno.EMFILE,
        errno.ENOSPC,
        errno.EROFS,
        getattr(errno, "EDQUOT", 122),
    }
)
_ERRNO: Final = re.compile(r"\[Errno (\d+)\]")
_OS_ERRORS: Final = frozenset(
    {
        "OSError",
        "PermissionError",
        "FileNotFoundError",
        "FileExistsError",
        "IsADirectoryError",
        "NotADirectoryError",
        "BlockingIOError",
        "InterruptedError",
    }
)

_RATE_LIMIT: Final = ("RateLimitError", "ApiRateLimitError")
_OUTAGE: Final = (
    "InternalServerError",
    "ServiceUnavailableError",
    "APIConnectionError",
    "ApiConnectionError",
    "ApiConnectionClosedError",
    "ApiResponseStalledError",
    "ApiInternalServerError",
    "ApiOverloadedError",
    "ApiError",
    "APIError",
    "UnknownApiError",
    "NetworkConnectionError",
    "Timeout",
)
_ENVIRONMENT: Final = (
    "EnvironmentStartTimeoutError",
    "SandboxBuildFailedError",
    "AgentSetupTimeoutError",
    "HealthcheckError",
    "SandboxLikelyOutOfMemoryError",
    "MemoryLimitExceededError",
    "SSHAccessError",
    "GKEExecStreamClosedError",
    "GKEPodNotFoundError",
    "RuntimeRequestError",
    "AddTestsDirError",
    "DownloadVerifierDirError",
)
_VERIFIER: Final = (
    "RewardFileNotFoundError",
    "RewardFileEmptyError",
    "VerifierOutputParseError",
    "VerifierTimeoutError",
)

OUTCOME_TABLE: Final[tuple[OutcomeRule, ...]] = (
    # ------------------------------------------------------------------------- agent
    OutcomeRule(
        key="agent.verified",
        outcome=OutcomeClass.AGENT,
        status="VALID",
        detected_by="no exception, and the verifier wrote a valid reward",
        retryable=False,
        wait=False,
        examples=(
            "a correct or wrong answer; malformed JSON from the model (Terminus-2 hands the parse"
            " error back and goes on); a step limit (`max_turns`) reached; the agent broke or"
            " deleted workspace files (the verifier then scores 0)"
        ),
        reason=(
            "The verifier ran on whatever the agent left, so the reward is the genuine result."
            " Everything the agent can do wrong ends here, with a reward of 0 or less than 1."
        ),
    ),
    OutcomeRule(
        key="agent.timeout",
        outcome=OutcomeClass.AGENT,
        status="GRADED_ERROR",
        exceptions=("AgentTimeoutError",),
        detected_by="`AgentTimeoutError` with a valid verifier reward",
        retryable=False,
        wait=False,
        examples="the agent used its whole wall-clock allowance (`[agent] timeout_sec`)",
        reason=(
            "Spec section 7: an agent-caused timeout inside the predefined budget is a failed"
            " trial. Harbor grades the workspace as it was left. A slow model server can cause a"
            " timeout too; `suspect_outage` flags timeouts whose logs show connection trouble."
        ),
    ),
    OutcomeRule(
        key="agent.exit_code",
        outcome=OutcomeClass.AGENT,
        status="GRADED_ERROR",
        exceptions=("NonZeroAgentExitCodeError",),
        detected_by="`NonZeroAgentExitCodeError` with a valid verifier reward",
        retryable=False,
        wait=False,
        examples="an in-container agent process exited non-zero (crash of the agent itself)",
        reason=(
            "The agent ran in the container and ended badly; the verifier graded what it left."
            " (Terminus-2 runs on the host and does not produce this.)"
        ),
    ),
    OutcomeRule(
        key="agent.context_overflow",
        outcome=OutcomeClass.AGENT,
        status="GRADED_ERROR",
        exceptions=(
            "ContextWindowExceededError",
            "ContextLengthExceededError",
            "OutputLengthExceededError",
            "OutputTokenExceededError",
        ),
        detected_by="one of these exceptions, with a valid verifier reward",
        retryable=False,
        wait=False,
        examples=(
            "the conversation outgrew the model's context although summarisation was on, or the"
            " model's reply never ended within `max_tokens`"
        ),
        reason=(
            "A consequence of what the agent did (long histories, endless output). The context"
            " bound of a local model is checked before the run (`max_input_tokens` plus"
            " `max_output_tokens` within the configured context), so an overflow is not a"
            " configuration error."
        ),
    ),
    OutcomeRule(
        key="agent.refusal",
        outcome=OutcomeClass.AGENT,
        status="GRADED_ERROR",
        exceptions=("AgentSafetyRefusalError", "ContentPolicyViolationError"),
        detected_by="one of these exceptions, with a valid verifier reward",
        retryable=False,
        wait=False,
        examples="the model refused to continue",
        reason="The model's own behaviour on the task: a genuine failure to do it.",
    ),
    OutcomeRule(
        key="agent.late_exception",
        outcome=OutcomeClass.AGENT,
        status="GRADED_ERROR",
        detected_by=(
            "any other exception that was recorded after the verifier had finished, with a valid"
            " verifier reward"
        ),
        retryable=False,
        wait=False,
        examples="a failure while copying logs or tearing the container down, after grading",
        reason=(
            "The reward was produced by a verifier that completed; what went wrong afterwards"
            " cannot change it. Re-running would only add a second trial of the same unit."
        ),
    ),
    OutcomeRule(
        key="agent.trial_cap",
        outcome=OutcomeClass.AGENT,
        status="TRIAL_CAP_EXCEEDED",
        detected_by=(
            "the gateway's final refusal for the trial's session key is the per-trial cost cap"
            f" ({', '.join(sorted(TRIAL_CAP_CODES))}): in the exception message, in the gateway's"
            " log, or in its per-session record (`sessions_refused_for_cap`); believed only if the"
            " gateway's own records for that key do not contradict it, and never when any other"
            " final refusal of the same trial is on record"
        ),
        retryable=False,
        wait=False,
        examples="the trial's requests together reached its per-trial cost cap",
        reason=(
            "The trial used its whole allowance: an agent-caused budget overrun, treated like a"
            " timeout. Harbor reports no verifier reward for it (the agent died on a refused"
            " request), so the runner records reward 0 for it, flags it"
            " (`trial_cap_exceeded`) and counts it as a failure in the primary analysis."
        ),
    ),
    OutcomeRule(
        key="agent.artifact_collection",
        outcome=OutcomeClass.AGENT,
        status="ARTIFACT_COLLECTION_FAILED",
        detected_by=(
            "no verifier reward, and an exception raised while the host packed its copy of the"
            " artifacts for the verifier (the traceback has `artifact_handler.py` and"
            " `copy_via_tar`) that is `[Errno 13]` (a file or directory left unreadable) or"
            " `[Errno 36]` (a path too long for the host) **on a path inside this trial's own"
            " `artifacts/` directory**"
        ),
        retryable=False,
        wait=False,
        examples=(
            "`chmod 000` on a file or directory of the declared artifact; a directory chain whose"
            " host path passes PATH_MAX"
        ),
        reason=(
            "The agent left a tree that Docker copied but the host cannot read back, so Harbor"
            " never started the verifier. That is damage done by the agent to its own output, not"
            " a fault of the machine: a re-run would do the same, and excluding the trial would"
            " let the agent's own damage take it out of the denominator. The runner records"
            " **reward 0**, flags it (`artifact_collection_failed`), never retries it and counts"
            " it as a failed trial in the primary analysis."
        ),
    ),
    # ------------------------------------------------------------------------- infra
    OutcomeRule(
        key="infra.environment",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=_ENVIRONMENT,
        detected_by="one of these exceptions",
        retryable=True,
        wait=False,
        examples="environment build or start timeout, failed health check, agent setup timeout",
        reason="The task container never became usable: nothing the agent did.",
    ),
    OutcomeRule(
        key="infra.docker",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=("RuntimeError",),
        detected_by="`RuntimeError` whose message says a Docker (compose) command failed",
        retryable=True,
        wait=False,
        examples="`docker compose build` failed, no space left, a network could not be created",
        reason="The container engine failed; the agent may not even have started.",
    ),
    OutcomeRule(
        key="infra.artifact_host",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        detected_by=(
            "the same place (the host packing its copy of the artifacts) with an `[Errno N]` that"
            " is the host's: no space or quota left (28, 122), an I/O error (5), a read-only file"
            " system (30), out of memory or file descriptors (12, 23, 24), a missing device"
            " (6, 19); a Docker failure while the artifacts are uploaded is `infra.docker`"
        ),
        retryable=True,
        wait=False,
        examples="the host disk is full while the copy of the artifacts is written",
        reason=(
            "The host failed, not the agent's files: nothing the agent left in the artifact"
            " tree explains it (a workspace that is merely large has already been copied by"
            " Docker; this is the host running out of room to hold it). Retried within the"
            " bounded policy; a unit that stays unresolved is reported with its type."
        ),
    ),
    OutcomeRule(
        key="infra.verifier",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=_VERIFIER,
        detected_by=(
            "one of these exceptions, or an exception that Harbor grades but with no valid"
            " reward, or no exception and no valid reward"
        ),
        retryable=True,
        wait=False,
        examples=("the verifier crashed or timed out, wrote no reward file or an unparsable one"),
        reason=(
            "The verifiers are written to always write a reward (a broken workspace scores 0), so"
            " a missing reward means the verifier itself did not complete. A workspace broken so"
            " badly that it crashes the verifier cannot be told apart from that, which is why the"
            " sensitivity analysis counts unresolved infrastructure failures as failures."
        ),
    ),
    OutcomeRule(
        key="infra.rate_limit",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=_RATE_LIMIT,
        detected_by="`RateLimitError` / `ApiRateLimitError` (also the gateway's transient 429)",
        retryable=True,
        wait=True,
        examples="the provider answered 429; the gateway paused a request (rate cap, budget held)",
        reason=(
            "Throttling says nothing about the agent. Terminus-2 gives up after about 24 s of it,"
            " so the unit is retried after a wait."
        ),
    ),
    OutcomeRule(
        key="infra.provider_outage",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=_OUTAGE,
        detected_by="one of these exceptions (host-side route: the model call itself failed)",
        retryable=True,
        wait=True,
        examples=(
            "provider 5xx or overload; connection refused, reset or timed out (a local relay or"
            " model server that died, a provider outage)"
        ),
        reason="The model could not be reached or failed: not a statement about the agent.",
    ),
    OutcomeRule(
        key="infra.bad_request",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=(
            "BadRequestError",
            "UnprocessableEntityError",
            "UnsupportedParamsError",
            "UnsupportedModelParametersError",
            "APIResponseValidationError",
        ),
        detected_by=(
            "one of these exceptions (a context-length complaint is mapped to"
            " `ContextLengthExceededError` by Harbor before it gets here)"
        ),
        retryable=False,
        wait=False,
        examples="the server or provider rejected the request as malformed or unsupported",
        reason=(
            "A harness or configuration fault: the same configuration would be rejected again, so"
            " the unit is reported as unresolved at once instead of being retried."
        ),
    ),
    OutcomeRule(
        key="infra.credentials",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=("AuthenticationError", "PermissionDeniedError", "AgentAuthenticationError"),
        detected_by=(
            "one of these exceptions that is not a recognised gateway refusal (see"
            " `budget.gateway_refused`)"
        ),
        retryable=False,
        wait=False,
        examples="a rejected key or token, a missing permission",
        reason=(
            "A person has to fix the credential; a retry cannot. (On the gateway route the same"
            " exception is a refusal by the gateway and is a budget stop; the gateway log or the"
            " message tells the two apart.)"
        ),
    ),
    OutcomeRule(
        key="infra.model_not_found",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        exceptions=("NotFoundError", "ModelNotFoundError", "ApiProviderResourceNotFoundError"),
        detected_by="one of these exceptions",
        retryable=False,
        wait=False,
        examples="the model alias is not served any more (a local model was removed)",
        reason="The configured model does not exist where the endpoint is: a configuration fault.",
    ),
    OutcomeRule(
        key="infra.damaged_result",
        outcome=OutcomeClass.INFRA,
        status="DAMAGED",
        detected_by="`result.json` exists but cannot be parsed or is not a trial result",
        retryable=True,
        wait=False,
        examples="Harbor was killed while writing the file (its writes are not atomic)",
        reason="The record of the trial is unusable; the trial's outcome is unknown.",
    ),
    OutcomeRule(
        key="infra.unexpected",
        outcome=OutcomeClass.INFRA,
        status="INFRA_ERROR",
        detected_by=(
            "any exception type that is not in this table (and was not recorded after a"
            " completed verifier)"
        ),
        retryable=True,
        wait=False,
        examples="a bug in Harbor or the harness, an unforeseen error of a library",
        reason=(
            "Unknown means not known to be the agent's doing. Treating it as a genuine failure"
            " would bias the result against the agent; treating it as infrastructure costs a"
            " bounded re-run, and the unresolved ones are reported with their type."
        ),
    ),
    # ------------------------------------------------------------------------- budget
    OutcomeRule(
        key="budget.gateway_refused",
        outcome=OutcomeClass.BUDGET,
        status="BUDGET_STOP",
        detected_by=(
            "the exception message carries the gateway's refusal text"
            " (`cascadebench-gateway refused this request [code]`), or the gateway's request log"
            " shows a final refusal for the trial's session key, and the code is not the"
            " per-trial cap; a refusal without a code, or with a code this table does not know,"
            " is read the same way (fail closed)"
        ),
        retryable=False,
        wait=False,
        examples=(
            "ceiling or authorization exhausted, ledger problem, gateway halted, unknown model,"
            " missing `max_tokens`, request too costly"
        ),
        reason=(
            "The gateway said no, and says it to every request: nothing the agent did, nothing a"
            " retry fixes. Never retried and never an agent failure: the run stops with the"
            " refusal code, the unit stays pending for a later, authorized run. (Every final"
            " refusal reaches Harbor as an `AuthenticationError`; the gateway, not the exception"
            " name, is asked.)"
        ),
    ),
    OutcomeRule(
        key="budget.provider_account",
        outcome=OutcomeClass.BUDGET,
        status="BUDGET_STOP",
        detected_by=(
            "the gateway's request log shows `provider_account_error` for the trial's session"
            " key; the trial's own exception is the provider's `AuthenticationError` or"
            " `BadRequestError`, not a gateway refusal text"
        ),
        retryable=False,
        wait=False,
        examples=(
            "the provider rejected the gateway's key (revoked, no permission), the Console spend"
            " limit of the workspace was reached, or the prepaid balance is empty"
        ),
        reason=(
            "The owner's own backstop (or a broken credential) stopped the money: every later"
            " request would fail the same way, the gateway halts, and a person must act. A stop,"
            " not a result and never an agent failure."
        ),
    ),
    OutcomeRule(
        key="budget.provider_credit",
        outcome=OutcomeClass.BUDGET,
        status="BUDGET_STOP",
        exceptions=("ApiUsageLimitError",),
        detected_by="`ApiUsageLimitError` (the provider reports the account's credit is used up)",
        retryable=False,
        wait=False,
        examples='"Your credit balance is too low"',
        reason=(
            "The account cannot pay for more requests: every later paid trial would fail the same"
            " way. A stop, not a result."
        ),
    ),
    OutcomeRule(
        key="human.artifact_unclassified",
        outcome=OutcomeClass.HUMAN,
        status="NEEDS_HUMAN",
        detected_by=(
            "no verifier reward, the traceback shows the collection of the artifacts"
            " (`artifact_handler.py`), and the error is none of the rows above: an OS error with"
            " an `[Errno N]` that is neither the agent's nor the host's, an `[Errno 13]` or"
            " `[Errno 36]` on a path outside this trial's `artifacts/` directory, an OS error"
            " without an errno, or an exception type this table does not know"
        ),
        retryable=False,
        wait=False,
        examples=(
            "`FileNotFoundError` or `IsADirectoryError` while packing, a `tarfile.TarError`, a bug"
            " in the collection code"
        ),
        reason=(
            "It cannot be told whether the agent's files or the machine caused it, and both"
            " wrong answers hurt: excluding it lets damage by the agent leave the denominator,"
            " counting it blames the agent for a machine fault. So nothing is retried, excluded"
            " or counted: the run stops, the unit stays pending, and a person decides (add a row"
            " for this error to the table, or fix the task) before `cb resume`."
        ),
    ),
    # ------------------------------------------------------------------------- cancelled
    OutcomeRule(
        key="cancelled.signal",
        outcome=OutcomeClass.CANCELLED,
        status="CANCELLED",
        exceptions=("CancelledError",),
        detected_by="`CancelledError`",
        retryable=False,
        wait=False,
        examples="`cb stop` or Ctrl-C (one SIGINT), the batch timeout, the runner was killed",
        reason="Somebody stopped the trial; it says nothing about the agent. Re-run, bounded.",
    ),
    OutcomeRule(
        key="cancelled.killed",
        outcome=OutcomeClass.CANCELLED,
        status="KILLED",
        detected_by="a trial directory without `result.json`",
        retryable=False,
        wait=False,
        examples="SIGKILL of Harbor, a power cut, a trial whose construction failed",
        reason="The trial never finished writing anything: an interruption.",
    ),
)

_BY_KEY: Final = {row.key: row for row in OUTCOME_TABLE}
_BY_EXCEPTION: Final = {
    name: row
    for row in OUTCOME_TABLE
    for name in row.exceptions
    if row.key not in ("infra.docker",)
}
_DOCKER_MESSAGE: Final = re.compile(
    r"docker(?:[- ]compose)?\b.*\b(?:fail|error)|docker compose", re.I
)


def rule(key: str) -> OutcomeRule:
    """The row of the table with this key."""
    return _BY_KEY[key]


@dataclass(frozen=True)
class Outcome:
    """The class of one trial, with the row that decided it.

    Attributes:
        rule: The matching row of :data:`OUTCOME_TABLE`.
        valid: Whether the trial has a usable verifier reward (``agent`` rows) .
        exception_type: The recorded exception type (``None`` if none).
        gateway_code: The gateway's refusal code, when the message carries one.
        detail: What decided a collection row (the errno and the host path of the failure).
    """

    rule: OutcomeRule
    valid: bool
    exception_type: str | None
    gateway_code: str | None = None
    detail: str | None = None

    @property
    def outcome(self) -> OutcomeClass:
        return self.rule.outcome

    @property
    def key(self) -> str:
        return self.rule.key

    @property
    def status(self) -> str:
        return self.rule.status


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _finished_verifier_before(result: Mapping[str, Any], info: Mapping[str, Any]) -> bool:
    """Whether the verifier finished before the exception was recorded."""
    verifier = result.get("verifier")
    finished = _parse_time(verifier.get("finished_at")) if isinstance(verifier, Mapping) else None
    occurred = _parse_time(info.get("occurred_at"))
    return finished is not None and occurred is not None and occurred >= finished


def _classify_collection(
    result: Mapping[str, Any], info: Mapping[str, Any], name: str, message: str
) -> Outcome | None:
    """Classify an exception raised while the agent's artifacts were collected (no reward).

    ``None``: this is not the collection, or it is one of the errors the rest of the table
    already has a row for (a Docker command that failed, a named Harbor error).  The collection
    is recognised by the traceback (Harbor 0.28.0 ``artifact_handler.py``); an error that the
    host raised while packing its copy of the agent's tree (``copy_via_tar``) is the agent's when
    its errno is one the agent's own files cause *and* the path is inside this trial's
    ``artifacts/`` directory, the host's when the errno is the host's, and otherwise (including an
    unknown exception type) a case for a person: the policy fails closed by stopping, not by
    excluding.
    """
    trace = info.get("exception_traceback")
    if not isinstance(trace, str) or ARTIFACT_PHASE_MARKER not in trace:
        return None
    match = _ERRNO.search(message)
    if ARTIFACT_PACKING_MARKER in trace and name in _OS_ERRORS and match is not None:
        number = int(match.group(1))
        trial = result.get("trial_name")
        inside = isinstance(trial, str) and f"/{trial}/artifacts/" in message
        detail = f"{name} [Errno {number}]: {message.partition(': ')[2][-300:] or message[-300:]}"
        if number in HOST_ERRNOS:
            return Outcome(rule("infra.artifact_host"), False, name, None, detail)
        if number in AGENT_ARTIFACT_ERRNOS and inside:
            return Outcome(rule("agent.artifact_collection"), False, name, None, detail)
        return Outcome(rule("human.artifact_unclassified"), False, name, None, detail)
    known = name in _BY_EXCEPTION and name not in _OS_ERRORS
    if known or (name == "RuntimeError" and _DOCKER_MESSAGE.search(message)):
        return None
    return Outcome(
        rule("human.artifact_unclassified"), False, name, None, f"{name}: {message[-300:]}"
    )


def classify_outcome(result: Mapping[str, Any], *, has_reward: bool, reward_valid: bool) -> Outcome:
    """Classify one parsed trial ``result.json`` by the table.

    ``has_reward`` and ``reward_valid`` come from the caller's reading of the rewards (finite
    numbers present, and Harbor's own stored validity).  A trial whose ``result.json`` is missing
    or unparsable is classified by the caller (``cancelled.killed``, ``infra.damaged_result``).
    """
    info = result.get("exception_info")
    info = info if isinstance(info, Mapping) else {}
    name = info.get("exception_type") if isinstance(info.get("exception_type"), str) else None
    message = info.get("exception_message")
    message = message if isinstance(message, str) else ""
    verified = has_reward and reward_valid

    if name == "CancelledError":
        return Outcome(rule("cancelled.signal"), False, name)
    if name is None:
        if verified:
            return Outcome(rule("agent.verified"), True, None)
        return Outcome(rule("infra.verifier"), False, None)

    match = GATEWAY_REFUSAL_PATTERN.search(message)
    if match is not None:
        code = match.group("code")  # None: the message carries no readable code
        if code in TRIAL_CAP_CODES:
            return Outcome(rule("agent.trial_cap"), False, name, code)
        return Outcome(rule("budget.gateway_refused"), False, name, code)

    if not verified:
        collected = _classify_collection(result, info, name, message)
        if collected is not None:
            return collected

    row = _BY_EXCEPTION.get(name)
    if row is None and name == "RuntimeError" and _DOCKER_MESSAGE.search(message):
        row = rule("infra.docker")
    if row is None:
        if verified and _finished_verifier_before(result, info):
            return Outcome(rule("agent.late_exception"), True, name)
        return Outcome(rule("infra.unexpected"), False, name)
    if row.outcome is OutcomeClass.AGENT:
        if verified:
            return Outcome(row, True, name)
        # A graded exception without a usable reward: the verifier did not complete.
        return Outcome(rule("infra.verifier"), False, name)
    return Outcome(row, False, name)


def outcome_table_markdown() -> str:
    """The table of ``docs/ERROR_POLICY.md`` as Markdown, generated from :data:`OUTCOME_TABLE`.

    ``tests/harbor/test_harbor_outcomes.py`` checks that the document contains exactly this text, so
    the documentation cannot drift from the code.
    """

    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    lines = [
        "| Row | Class | Trial status | Detected by | Retry | Wait | What lands here | Why this class |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in OUTCOME_TABLE:
        if row.outcome is OutcomeClass.INFRA:
            retry = "bounded" if row.retryable else "no (unresolved at once)"
        elif row.outcome is OutcomeClass.CANCELLED:
            retry = "interruption limit"
        elif row.outcome in (OutcomeClass.BUDGET, OutcomeClass.HUMAN):
            retry = "never; stops the run"
        else:
            retry = "-"
        names = f" ({', '.join(f'`{name}`' for name in row.exceptions)})" if row.exceptions else ""
        lines.append(
            f"| `{row.key}` | {row.outcome.value} | `{row.status}` |"
            f" {cell(row.detected_by)}{cell(names)} | {retry} | {'yes' if row.wait else 'no'} |"
            f" {cell(row.examples)} | {cell(row.reason)} |"
        )
    return "\n".join(lines)
