"""Read trial outcomes from a Harbor 0.28.0 job directory, classifying each one ourselves.

:func:`load_trials` turns every trial directory of a job into a
:class:`TrialRecord`.  It reads the raw JSON files (never Harbor's models,
which recompute ``reward_valid`` from the loading Harbor's policy table,
jobs.md P23) with :func:`cascadebench.budget.loads_exact`, so a dollar amount is
a :class:`~decimal.Decimal` from the start and never passes through a float.

Classification (:class:`TrialStatus`) follows the table of
:mod:`cascadebench.harbor.outcomes` (docs/ERROR_POLICY.md): every outcome has one class,
``agent``, ``infra``, ``budget`` or ``cancelled``.

======================  ===========================================================
``VALID``               ``result.json`` without an exception, with a valid reward
``GRADED_ERROR``        a recognised agent-caused exception (``AgentTimeoutError``,
                        ``ContextLengthExceededError``, ...) with a valid reward, or
                        any exception recorded after the verifier finished
``TRIAL_CAP_EXCEEDED``  the gateway refused a request because this trial reached its
                        per-trial cost cap (agent class; the runner records reward 0)
``INFRA_ERROR``         infrastructure: no valid reward, an infrastructure
                        exception, or an exception type the table does not know
``BUDGET_STOP``         the gateway refused (or the provider has no credit): never
                        retried, never an agent failure, stops the run
``CANCELLED``           ``exception_type == "CancelledError"`` (SIGINT/SIGTERM)
``KILLED``              a trial directory without ``result.json`` (SIGKILL, or a
                        trial whose construction failed)
``DAMAGED``             ``result.json`` that cannot be parsed or is not a trial result
======================  ===========================================================

Only call this on a job whose Harbor process has exited: a running trial also
has no ``result.json`` and would be reported as ``KILLED``.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from cascadebench.budget.money import loads_exact
from cascadebench.harbor.outcomes import (
    OutcomeClass,
    classify_outcome,
)

__all__ = [
    "OUTAGE_PATTERN",
    "RATE_LIMIT_EXCEPTIONS",
    "RATE_LIMIT_PATTERN",
    "TrialRecord",
    "TrialStatus",
    "classify_result",
    "load_trial",
    "load_trials",
    "read_session_id",
]

#: Text in agent logs that makes a graded timeout or non-zero exit suspect of being
#: caused by throttling rather than by the task (agents.md 10.4).
RATE_LIMIT_PATTERN: Final = re.compile(
    r"\b(?:429|529)\b|rate[ _-]?limit|overloaded|too many requests", re.IGNORECASE
)
#: Text in agent and trial logs that shows the model could not be reached (a relay or model
#: server that died, a provider outage); used to flag graded timeouts that may have been caused
#: by it (``suspect_outage``).
OUTAGE_PATTERN: Final = re.compile(
    r"connection (?:refused|reset|error|aborted)|APIConnectionError|ServiceUnavailable|"
    r"InternalServerError|\b(?:502|503|504)\b|Read timed out|Remote end closed",
    re.IGNORECASE,
)
#: Exception types that are themselves throttling signals.
RATE_LIMIT_EXCEPTIONS: Final = frozenset(
    {"ApiRateLimitError", "ApiOverloadedError", "RateLimitError", "ServiceUnavailableError"}
)
#: Graded exceptions whose agent logs are searched for :data:`RATE_LIMIT_PATTERN`.
_RATE_LIMIT_SCAN_EXCEPTIONS: Final = frozenset({"AgentTimeoutError", "NonZeroAgentExitCodeError"})
_SCAN_SUFFIXES: Final = frozenset({".txt", ".log", ".out", ".err"})
_SCAN_LIMIT_BYTES: Final = 32 << 20
_TRIAL_MARKERS: Final = ("result.json", "config.json", "lock.json", "trial.log")
_PHASES: Final = ("environment_setup", "agent_setup", "agent_execution", "verifier")


class TrialStatus(StrEnum):
    """How one trial ended; see the module docstring."""

    VALID = "VALID"
    GRADED_ERROR = "GRADED_ERROR"
    TRIAL_CAP_EXCEEDED = "TRIAL_CAP_EXCEEDED"
    ARTIFACT_COLLECTION_FAILED = "ARTIFACT_COLLECTION_FAILED"
    INFRA_ERROR = "INFRA_ERROR"
    BUDGET_STOP = "BUDGET_STOP"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    CANCELLED = "CANCELLED"
    KILLED = "KILLED"
    DAMAGED = "DAMAGED"

    @property
    def accepted(self) -> bool:
        """Whether a trial with this status is a genuine, final outcome of its unit."""
        return self in (
            TrialStatus.VALID,
            TrialStatus.GRADED_ERROR,
            TrialStatus.TRIAL_CAP_EXCEEDED,
            TrialStatus.ARTIFACT_COLLECTION_FAILED,
        )

    @property
    def outcome_class(self) -> OutcomeClass:
        """The class of the errored-trial policy this status belongs to."""
        if self.accepted:
            return OutcomeClass.AGENT
        if self in (TrialStatus.INFRA_ERROR, TrialStatus.DAMAGED):
            return OutcomeClass.INFRA
        if self is TrialStatus.BUDGET_STOP:
            return OutcomeClass.BUDGET
        if self is TrialStatus.NEEDS_HUMAN:
            return OutcomeClass.HUMAN
        return OutcomeClass.CANCELLED


@dataclass(frozen=True)
class TrialRecord:
    """One trial of a Harbor job, as found on disk.

    Attributes:
        job_name: Name of the job directory.
        trial_name: Name of the trial directory (``<task dir>__<7 chars>``).
        task_dir_name: Directory name of the task (``lock.json`` ``task.name``).
        task_name: ``[task].name`` from ``task.toml`` as recorded in
            ``result.json`` (``None`` when there is no parsable result).
        task_digest: ``lock.json`` ``task.digest`` (``sha256:...``).
        task_path: The task directory the trial ran, as recorded.
        agent: Agent name.
        model: Requested model (``agent.model_name``), else the recorded one.
        agent_kwargs: The agent's kwargs as recorded (used to attribute the
            trial to an agent entry).
        agent_version: ``agent_info.version``.
        reward: ``rewards["reward"]``, else the single value of a one-key
            reward, else ``None``.
        rewards: Every reward key, as floats.
        reward_valid: The stored ``reward_valid`` flag, and only if rewards
            exist and are finite numbers.
        exception_type: First recorded exception (``None`` if none).
        exception_message: Its message, shortened to 2000 characters.
        status: See :class:`TrialStatus`.
        started_at: Trial start (UTC).
        finished_at: Trial end (UTC).
        duration_s: ``finished_at - started_at`` in seconds.
        environment_setup_s, agent_setup_s, agent_execution_s, verifier_s:
            Phase durations in seconds (``None`` if the phase did not run).
        n_input_tokens, n_cache_tokens, n_output_tokens: From
            ``agent_result`` (``n_input_tokens`` includes cache tokens).
        cost_usd: ``agent_result.cost_usd`` as an exact Decimal (``None`` when
            absent, not a number, or negative: a cost that is not known).
        cost_source: ``agent_result.metadata.cost_source``.
        suspect_rate_limit: A throttling exception, or a graded timeout /
            non-zero exit whose agent logs mention 429, 529, rate limits or
            overload.
        trial_dir: The trial directory.
        raw_path: Its ``result.json`` (absent for ``KILLED``).
        problem: Why the record is ``DAMAGED`` (or what else was odd).
        outcome_key: The row of the errored-trial table that classified the trial
            (``agent.timeout``, ``infra.provider_outage``, ...; ``cascadebench.harbor.outcomes``).
        outcome_class: Its class (``agent``, ``infra``, ``budget``, ``cancelled``).
        retryable: For an ``infra`` row: whether a retry can help at all.
        wait: Whether a retry waits for the backoff first.
        gateway_code: The gateway's refusal code, when the exception message carries one.
        suspect_outage: A graded timeout or exit whose logs show that the model could not be
            reached (it may have been caused by the outage, not by the agent).
    """

    job_name: str
    trial_name: str
    task_dir_name: str | None
    task_name: str | None
    task_digest: str | None
    task_path: str | None
    agent: str | None
    model: str | None
    agent_kwargs: Mapping[str, Any]
    agent_version: str | None
    reward: float | None
    rewards: Mapping[str, float]
    reward_valid: bool
    exception_type: str | None
    exception_message: str | None
    status: TrialStatus
    started_at: datetime | None
    finished_at: datetime | None
    duration_s: float | None
    environment_setup_s: float | None
    agent_setup_s: float | None
    agent_execution_s: float | None
    verifier_s: float | None
    n_input_tokens: int | None
    n_cache_tokens: int | None
    n_output_tokens: int | None
    cost_usd: Decimal | None
    cost_source: str | None
    suspect_rate_limit: bool
    trial_dir: Path
    raw_path: Path
    problem: str | None = None
    extra: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    outcome_key: str = ""
    outcome_class: str = ""
    retryable: bool = True
    wait: bool = False
    gateway_code: str | None = None
    suspect_outage: bool = False
    outcome_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dict (Decimal and datetime as strings, paths as text)."""
        return {
            "job_name": self.job_name,
            "trial_name": self.trial_name,
            "task_dir_name": self.task_dir_name,
            "task_name": self.task_name,
            "task_digest": self.task_digest,
            "task_path": self.task_path,
            "agent": self.agent,
            "model": self.model,
            "agent_kwargs": _jsonable(dict(self.agent_kwargs)),
            "agent_version": self.agent_version,
            "reward": self.reward,
            "rewards": dict(self.rewards),
            "reward_valid": self.reward_valid,
            "exception_type": self.exception_type,
            "exception_message": self.exception_message,
            "status": self.status.value,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "duration_s": self.duration_s,
            "environment_setup_s": self.environment_setup_s,
            "agent_setup_s": self.agent_setup_s,
            "agent_execution_s": self.agent_execution_s,
            "verifier_s": self.verifier_s,
            "n_input_tokens": self.n_input_tokens,
            "n_cache_tokens": self.n_cache_tokens,
            "n_output_tokens": self.n_output_tokens,
            "cost_usd": None if self.cost_usd is None else str(self.cost_usd),
            "cost_source": self.cost_source,
            "suspect_rate_limit": self.suspect_rate_limit,
            "trial_dir": str(self.trial_dir),
            "raw_path": str(self.raw_path),
            "problem": self.problem,
            "outcome_key": self.outcome_key,
            "outcome_class": self.outcome_class,
            "retryable": self.retryable,
            "wait": self.wait,
            "gateway_code": self.gateway_code,
            "outcome_detail": self.outcome_detail,
            "suspect_outage": self.suspect_outage,
        }


# --------------------------------------------------------------------------- small readers


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _read_json(path: Path) -> tuple[Any, str | None]:
    """Return ``(document, None)``, or ``(None, problem)`` if absent or unparsable."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None, "missing"
    except OSError as exc:
        return None, f"unreadable: {exc}"
    try:
        return loads_exact(data), None
    except (ValueError, RecursionError) as exc:
        return None, f"not valid JSON: {exc}"


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    return None


def _cost(value: Any) -> Decimal | None:
    """A recorded dollar cost; a negative amount is no cost at all (``None``: unknown)."""
    amount = _decimal(value)
    return None if amount is None or amount < 0 else amount


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        result = float(value)
        return result if math.isfinite(result) else None
    return None


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        # Trial timestamps are written as UTC with a "Z" (jobs.md 4.3); a naive one is read as UTC.
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _span(block: Any) -> float | None:
    data = _dict(block)
    start, end = _time(data.get("started_at")), _time(data.get("finished_at"))
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


def _rewards(value: Any) -> tuple[dict[str, float], bool]:
    """Return the rewards as floats and whether all of them were finite numbers."""
    if not isinstance(value, dict) or not value:
        return {}, False
    rewards: dict[str, float] = {}
    clean = True
    for key, item in value.items():
        number = _number(item)
        if number is None:
            clean = False
            continue
        rewards[str(key)] = number
    return rewards, clean


def _headline(rewards: Mapping[str, float]) -> float | None:
    if "reward" in rewards:
        return rewards["reward"]
    if len(rewards) == 1:
        return next(iter(rewards.values()))
    return None


def _mentions(trial_dir: Path, extra_text: str | None, pattern: re.Pattern[str]) -> bool:
    if extra_text and pattern.search(extra_text):
        return True
    candidates: list[Path] = []
    agent_dir = trial_dir / "agent"
    try:
        if agent_dir.is_dir():
            candidates.extend(
                path
                for path in sorted(agent_dir.iterdir())
                if path.is_file() and path.suffix in _SCAN_SUFFIXES
            )
    except OSError:
        pass
    candidates.append(trial_dir / "exception.txt")
    candidates.append(trial_dir / "trial.log")
    budget = _SCAN_LIMIT_BYTES
    for path in candidates:
        try:
            with path.open("rb") as handle:
                for raw in handle:
                    budget -= len(raw)
                    if pattern.search(raw.decode("utf-8", "replace")):
                        return True
                    if budget <= 0:
                        return False
        except OSError:
            continue
    return False


def classify_result(result: Mapping[str, Any]) -> tuple[TrialStatus, bool, str | None]:
    """Classify a parsed trial ``result.json``.

    Returns ``(status, reward_valid, exception_type)``.  Raises ``ValueError``
    if the document is not a trial result at all.
    """
    if not isinstance(result, Mapping) or not isinstance(result.get("trial_name"), str):
        raise ValueError("not a trial result (no trial_name)")
    info = _dict(result.get("exception_info"))
    exception_type = _str(info.get("exception_type")) if info else None
    rewards, clean = _rewards(_dict(result.get("verifier_result")).get("rewards"))
    stored = result.get("reward_valid")
    if isinstance(stored, bool):
        valid = stored and bool(rewards) and clean
    else:
        policy = _dict(info.get("policy"))
        valid = (
            bool(rewards)
            and clean
            and (exception_type is None or policy.get("has_valid_reward") is True)
        )
    outcome = classify_outcome(result, has_reward=bool(rewards) and clean, reward_valid=valid)
    return TrialStatus(outcome.status), outcome.valid, exception_type


# --------------------------------------------------------------------------- loading


def _agent_block(*documents: Any) -> dict[str, Any]:
    for document in documents:
        agent = _dict(_dict(document).get("agent"))
        if agent:
            return agent
    return {}


def _damaged(
    job_name: str, trial_dir: Path, problem: str, base: Mapping[str, Any] | None = None
) -> TrialRecord:
    fields = dict(base or {})
    return TrialRecord(
        job_name=job_name,
        trial_name=trial_dir.name,
        task_dir_name=fields.get("task_dir_name"),
        task_name=None,
        task_digest=fields.get("task_digest"),
        task_path=fields.get("task_path"),
        agent=fields.get("agent"),
        model=fields.get("model"),
        agent_kwargs=MappingProxyType(dict(fields.get("agent_kwargs") or {})),
        agent_version=None,
        reward=None,
        rewards=MappingProxyType({}),
        reward_valid=False,
        exception_type=None,
        exception_message=None,
        status=TrialStatus.DAMAGED,
        started_at=None,
        finished_at=None,
        duration_s=None,
        environment_setup_s=None,
        agent_setup_s=None,
        agent_execution_s=None,
        verifier_s=None,
        n_input_tokens=None,
        n_cache_tokens=None,
        n_output_tokens=None,
        cost_usd=None,
        cost_source=None,
        suspect_rate_limit=False,
        trial_dir=trial_dir,
        raw_path=trial_dir / "result.json",
        problem=problem,
        outcome_key="infra.damaged_result",
        outcome_class="infra",
    )


def _identity(trial_dir: Path) -> dict[str, Any]:
    """What the lock and config files say about a trial (both may be missing)."""
    lock, _ = _read_json(trial_dir / "lock.json")
    config, _ = _read_json(trial_dir / "config.json")
    task_lock = _dict(_dict(lock).get("task"))
    task_cfg = _dict(_dict(config).get("task"))
    agent = _agent_block(config, lock)
    task_path = _str(task_lock.get("path")) or _str(task_cfg.get("path"))
    dir_name = _str(task_lock.get("name"))
    if dir_name is None and task_path:
        dir_name = Path(task_path).name
    if dir_name is None and "__" in trial_dir.name:
        dir_name = trial_dir.name.rsplit("__", 1)[0]
    return {
        "task_dir_name": dir_name,
        "task_digest": _str(task_lock.get("digest")),
        "task_path": task_path,
        "agent": _str(agent.get("name")),
        "model": _str(agent.get("model_name")),
        "agent_kwargs": _dict(agent.get("kwargs")),
    }


def load_trial(trial_dir: str | Path, *, job_name: str | None = None) -> TrialRecord:
    """Read one trial directory.  Never raises for a damaged or incomplete directory."""
    directory = Path(trial_dir)
    name = job_name if job_name is not None else directory.parent.name
    try:
        return _load_trial(directory, name)
    except Exception as exc:  # the loader must never crash on a damaged directory
        return _damaged(name, directory, f"unexpected error while reading: {exc!r}")


def _load_trial(trial_dir: Path, job_name: str) -> TrialRecord:
    ident = _identity(trial_dir)
    result_path = trial_dir / "result.json"
    if not result_path.exists():
        return TrialRecord(
            job_name=job_name,
            trial_name=trial_dir.name,
            task_dir_name=ident["task_dir_name"],
            task_name=None,
            task_digest=ident["task_digest"],
            task_path=ident["task_path"],
            agent=ident["agent"],
            model=ident["model"],
            agent_kwargs=MappingProxyType(dict(ident["agent_kwargs"])),
            agent_version=None,
            reward=None,
            rewards=MappingProxyType({}),
            reward_valid=False,
            exception_type=None,
            exception_message=None,
            status=TrialStatus.KILLED,
            started_at=None,
            finished_at=None,
            duration_s=None,
            environment_setup_s=None,
            agent_setup_s=None,
            agent_execution_s=None,
            verifier_s=None,
            n_input_tokens=None,
            n_cache_tokens=None,
            n_output_tokens=None,
            cost_usd=None,
            cost_source=None,
            suspect_rate_limit=False,
            trial_dir=trial_dir,
            raw_path=result_path,
            problem="no result.json",
            outcome_key="cancelled.killed",
            outcome_class="cancelled",
            retryable=False,
        )
    result, problem = _read_json(result_path)
    if problem is not None:
        return _damaged(job_name, trial_dir, f"result.json {problem}", ident)
    try:
        status, valid, exception_type = classify_result(result)
    except ValueError as exc:
        return _damaged(job_name, trial_dir, f"result.json: {exc}", ident)

    info = _dict(result.get("exception_info"))
    message = _str(info.get("exception_message"))
    if message is not None and len(message) > 2000:
        message = message[:2000] + "..."
    rewards, _ = _rewards(_dict(result.get("verifier_result")).get("rewards"))
    config_agent = _dict(_dict(result.get("config")).get("agent"))
    agent_info = _dict(result.get("agent_info"))
    model_info = _dict(agent_info.get("model_info"))
    agent_result = _dict(result.get("agent_result"))
    metadata = _dict(agent_result.get("metadata"))
    started, finished = _time(result.get("started_at")), _time(result.get("finished_at"))
    phases = {phase: _span(result.get(phase)) for phase in _PHASES}

    outcome = classify_outcome(result, has_reward=bool(rewards), reward_valid=valid)
    row = outcome.rule
    suspect = exception_type in RATE_LIMIT_EXCEPTIONS
    outage = False
    if status is TrialStatus.GRADED_ERROR and exception_type in _RATE_LIMIT_SCAN_EXCEPTIONS:
        suspect = suspect or _mentions(trial_dir, message, RATE_LIMIT_PATTERN)
        outage = _mentions(trial_dir, message, OUTAGE_PATTERN)

    task_cfg = _dict(_dict(result.get("config")).get("task"))
    return TrialRecord(
        job_name=job_name,
        trial_name=_str(result.get("trial_name")) or trial_dir.name,
        task_dir_name=ident["task_dir_name"],
        task_name=_str(result.get("task_name")),
        task_digest=ident["task_digest"],
        task_path=ident["task_path"] or _str(task_cfg.get("path")),
        agent=_str(config_agent.get("name")) or _str(agent_info.get("name")) or ident["agent"],
        model=_str(config_agent.get("model_name"))
        or _str(model_info.get("name"))
        or ident["model"],
        agent_kwargs=MappingProxyType(
            dict(_dict(config_agent.get("kwargs")) if config_agent else ident["agent_kwargs"])
        ),
        agent_version=_str(agent_info.get("version")),
        reward=_headline(rewards) if valid else None,
        rewards=MappingProxyType(rewards),
        reward_valid=valid,
        exception_type=exception_type,
        exception_message=message,
        status=status,
        started_at=started,
        finished_at=finished,
        duration_s=(finished - started).total_seconds() if started and finished else None,
        environment_setup_s=phases["environment_setup"],
        agent_setup_s=phases["agent_setup"],
        agent_execution_s=phases["agent_execution"],
        verifier_s=phases["verifier"],
        n_input_tokens=_int(agent_result.get("n_input_tokens")),
        n_cache_tokens=_int(agent_result.get("n_cache_tokens")),
        n_output_tokens=_int(agent_result.get("n_output_tokens")),
        cost_usd=_cost(agent_result.get("cost_usd")),
        cost_source=_str(metadata.get("cost_source")),
        suspect_rate_limit=suspect,
        trial_dir=trial_dir,
        raw_path=result_path,
        outcome_key=row.key,
        outcome_class=row.outcome.value,
        retryable=row.retryable,
        wait=row.wait,
        gateway_code=outcome.gateway_code,
        suspect_outage=outage,
        outcome_detail=outcome.detail,
    )


def _is_trial_dir(path: Path) -> bool:
    try:
        return (
            path.is_dir()
            and not path.is_symlink()
            and any((path / marker).exists() for marker in _TRIAL_MARKERS)
        )
    except OSError:
        return False


def load_trials(job_dir: str | Path) -> list[TrialRecord]:
    """Return a record for every trial directory of a job, sorted by trial name.

    A subdirectory counts as a trial directory if it holds ``result.json``,
    ``config.json``, ``lock.json`` or ``trial.log``; anything else (loose
    files, foreign directories) is ignored.  A missing job directory gives an
    empty list.  Never raises for damaged content.
    """
    directory = Path(job_dir)
    try:
        children = sorted(directory.iterdir(), key=lambda path: path.name)
    except (FileNotFoundError, NotADirectoryError):
        return []
    return [
        load_trial(child, job_name=directory.name) for child in children if _is_trial_dir(child)
    ]


def read_session_id(trial_dir: str | Path) -> str | None:
    """The trial's Terminus-2 session id (``agent/trajectory.json``), or ``None``.

    With ``session_id_headers`` set, every request of the trial carries it as ``X-Session-ID``,
    and the gateway's request log records it as ``client_session`` (docs/GATEWAY.md 4).
    """
    document, problem = _read_json(Path(trial_dir) / "agent" / "trajectory.json")
    if problem is not None:
        return None
    value = _dict(document).get("session_id")
    return value if isinstance(value, str) and value else None


def dumps_record(record: TrialRecord) -> str:
    """One compact JSON line for ``record`` (helper for logs and tests)."""
    return json.dumps(record.to_dict(), sort_keys=True, separators=(",", ":"))
