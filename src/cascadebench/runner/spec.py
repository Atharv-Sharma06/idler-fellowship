"""The experiment specification: what to run, how often, and under which rules.

An :class:`ExperimentSpec` is loaded from TOML with :func:`load_spec` (or built
in Python).  Relative paths in a TOML file are resolved against the directory
of that file.  Example::

    name = "smoke-free"
    tasks = ["../tasks/smoke/hello-smoke"]
    attempts = 2            # K: attempts per (task, condition)
    batch_size = 8          # blocks (task x attempt, all conditions) per Harbor job
    # concurrency = 4       # default: settings.concurrency.trials

    [retry]
    max_attempts = 3        # attempts that may end in a retryable status
    statuses = ["INFRA_ERROR", "DAMAGED"]
    # max_paid_reruns = 1   # re-runs of a paid unit after paid failures (cancelled, killed, ...)

    # [limits]              # operational; not part of the spec hash, changeable later
    # halt_factor = "2"     # stop paid batches when spend > 2 x expected (finished trials)
    # halt_min_completed = 3
    # max_no_progress_batches = 2

    [[conditions]]
    id = "oracle"
    agent = "oracle"

    [[conditions]]
    id = "nop"
    agent = "nop"

A paid condition (any agent but ``oracle`` and ``nop``) must name its model,
pin its agent version, and select its key by name; the experiment must point
at a secrets file::

    secrets_env_file = "../.env.experiment"
    # env_allow = []        # further names of the file to pass; all others are ignored

    [[conditions]]
    id = "opus-high"
    agent = "claude-code"
    model = "anthropic/claude-opus-5-5"
    agent_version = "2.1.100"
    effort = "high"
    api_key_name = "CASCADEBENCH_ANTHROPIC_API_KEY"
    kwargs = { max_turns = "50", disable_web_search = "true" }
    [conditions.cost]       # per-trial estimate, needed before the budget gate
    expected_usd = "0.80"
    upper_usd = "2.50"
    assumption = "pilot of 2026-12-06 not yet run; ..."

Agent kwargs are strings (Harbor's option models coerce them), never secrets:
a kwarg whose name looks like a credential is refused, because Harbor
redacts kwargs nowhere (agents.md 7.2).
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from cascadebench.budget.estimator import ASSUMPTION_LABEL, EstimateBasis, GroupEstimate
from cascadebench.budget.money import to_money
from cascadebench.harbor.env import FORBIDDEN_ENV_FILE_NAMES
from cascadebench.harbor.spec import is_free_agent
from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = [
    "DEFAULT_HALT_FACTOR",
    "DEFAULT_HALT_MIN_COMPLETED",
    "DEFAULT_MAX_NO_PROGRESS_BATCHES",
    "ConditionSpec",
    "CostAssumption",
    "ExperimentSpec",
    "RetryPolicy",
    "RunLimits",
    "SpecError",
    "load_spec",
    "spec_hash",
]

_IDENT: Final = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
# Harbor's own rule for sensitive names (utils/env.py:7-9): TOKEN but not TOKENS.
_SECRET_NAME: Final = re.compile(r"KEY|SECRET|TOKEN(?!S)|PASSWORD|CREDENTIAL|AUTH", re.IGNORECASE)
#: kwargs the runner sets itself from dedicated fields.
_RESERVED_KWARGS: Final = frozenset({"version", "reasoning_effort"})


class SpecError(ValueError):
    """The experiment specification is invalid."""


def _reject_empty_path(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        raise ValueError("a path must not be empty")
    return value


PathValue = Annotated[Path, BeforeValidator(_reject_empty_path), Field(strict=False)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CostAssumption(_Model):
    """A stated per-trial cost of one condition, used when no pilot data exists.

    Amounts are decimal strings in USD.  The estimate is labelled an
    assumption everywhere it is shown (``cascadebench.budget.estimator``).
    """

    expected_usd: StrictStr
    upper_usd: StrictStr
    assumption: StrictStr = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        expected = to_money(self.expected_usd, what="expected_usd")
        upper = to_money(self.upper_usd, what="upper_usd")
        if expected < 0 or upper <= 0 or upper < expected:
            raise ValueError("need 0 <= expected_usd <= upper_usd and upper_usd > 0")
        return self

    def group_estimate(self, group: str) -> GroupEstimate:
        """This assumption as a budget-package estimate for ``group``."""
        return GroupEstimate(
            group=group,
            basis=EstimateBasis.ASSUMPTION,
            label=f"{ASSUMPTION_LABEL}: {self.assumption}",
            expected=to_money(self.expected_usd),
            upper=to_money(self.upper_usd),
            assumptions=(self.assumption,),
        )


class ConditionSpec(_Model):
    """One experimental condition: an agent configuration.

    Attributes:
        id: Short identifier used in unit keys, job configs and outputs.
        agent: Harbor agent name.
        model: Full model id (required for paid agents).
        agent_version: Pinned agent version, sent as kwarg ``version``
            (required for paid agents; agents.md 4.1).
        effort: Sent as kwarg ``reasoning_effort``.
        kwargs: Further agent options, as strings.
        api_key_name: Variable in the secrets file that holds the model key
            (required for paid agents; Harbor's ``--api-key-name``).
        cost: Stated per-trial cost estimate (paid agents; see the budget gate).
        budget_kwarg: Agent option that receives the per-trial dollar cap
            (``max_budget_usd`` for ``claude-code``).
        allow_uncapped: Run a paid condition with ``budget_kwarg = None``,
            i.e. without a per-trial cap.  Off by default.
        n_concurrent_agents: Cap on trials of this condition inside the
            agent phase (Harbor's ``agents[].n_concurrent``).
    """

    id: StrictStr = Field(pattern=_IDENT, max_length=64)
    agent: StrictStr = Field(min_length=1)
    model: StrictStr | None = None
    agent_version: StrictStr | None = None
    effort: StrictStr | None = None
    kwargs: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    api_key_name: StrictStr | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    cost: CostAssumption | None = None
    budget_kwarg: StrictStr | None = "max_budget_usd"
    allow_uncapped: StrictBool = False
    n_concurrent_agents: StrictInt | None = Field(default=None, ge=1)

    @field_validator("id")
    @classmethod
    def _no_double_underscore(cls, value: str) -> str:
        if "__" in value:
            raise ValueError("a condition id must not contain '__'")
        return value

    @model_validator(mode="after")
    def _check(self) -> Self:
        for name in self.kwargs:
            if name in _RESERVED_KWARGS:
                raise ValueError(
                    f"kwarg {name!r} is set from a dedicated field (agent_version / effort)"
                )
            if self.budget_kwarg is not None and name == self.budget_kwarg:
                raise ValueError(f"kwarg {name!r} is set by the runner from the budget permit")
            if _SECRET_NAME.search(name):
                raise ValueError(
                    f"kwarg {name!r} looks like a credential; Harbor never redacts agent kwargs."
                    " Put secrets in the secrets file and select them with api_key_name"
                )
        if self.paid:
            missing = [
                field
                for field in ("model", "agent_version", "api_key_name")
                if getattr(self, field) is None
            ]
            if missing:
                raise ValueError(f"paid condition {self.id!r} must set {', '.join(missing)}")
            if self.budget_kwarg is None and not self.allow_uncapped:
                raise ValueError(
                    f"paid condition {self.id!r} has no per-trial cap (budget_kwarg = none);"
                    " set allow_uncapped = true to accept that"
                )
        else:
            if self.api_key_name is not None:
                raise ValueError(f"free condition {self.id!r} must not select an API key")
            if self.cost is not None:
                raise ValueError(f"free condition {self.id!r} costs nothing; remove [cost]")
        return self

    @property
    def paid(self) -> bool:
        """Whether this condition can spend money (any agent but ``oracle`` and ``nop``)."""
        return not is_free_agent(self.agent)

    def agent_kwargs(self, cap_usd: Decimal | None = None) -> dict[str, str]:
        """The kwargs sent to Harbor: ``kwargs`` + version + effort (+ the per-trial cap)."""
        merged = dict(self.kwargs)
        if self.agent_version is not None:
            merged["version"] = self.agent_version
        if self.effort is not None:
            merged["reasoning_effort"] = self.effort
        if cap_usd is not None and self.budget_kwarg is not None:
            merged[self.budget_kwarg] = format(cap_usd, "f")
        return dict(sorted(merged.items()))


class RetryPolicy(_Model):
    """What happens to a unit whose trial did not produce a genuine outcome.

    * A trial that never started (no trial directory) is always re-run and never
      counted: nothing ran, nothing was spent.
    * Free units (``oracle``, ``nop``): ``KILLED`` / ``CANCELLED`` are
      interruptions, not the unit's fault: re-run, up to ``max_interruptions``
      times.
    * Paid units: every trial that may have spent money without producing an
      accepted result is a *paid failure* and consumes an attempt: ``KILLED``
      or ``CANCELLED`` (a batch timeout, a stop, a crash: its agent phase may
      have started) as well as a retried ``INFRA_ERROR`` / ``DAMAGED``.  Its
      cost is booked (the recorded cost, else the full reservation), and the
      unit is re-run at most ``max_paid_reruns`` times in total (default 1);
      then its last trial is its final record.
    * A status in ``statuses`` (``INFRA_ERROR``, ``DAMAGED``) is re-run until
      the unit has ended in such a status ``max_attempts`` times (paid units:
      also within ``max_paid_reruns``); for ``INFRA_ERROR``,
      ``exception_types`` (if given) limits which exception types are retried.
    * ``VALID`` and ``GRADED_ERROR`` are final, never re-run (re-running a
      graded failure would bias the estimate).
    * Whatever is not retried becomes the unit's final, accepted record.
    """

    max_attempts: StrictInt = Field(default=3, ge=1)
    statuses: tuple[Literal["INFRA_ERROR", "DAMAGED"], ...] = ("INFRA_ERROR", "DAMAGED")
    exception_types: tuple[StrictStr, ...] | None = None
    max_interruptions: StrictInt = Field(default=10, ge=0)
    max_paid_reruns: StrictInt = Field(default=1, ge=0)


#: Default of :attr:`RunLimits.halt_factor`.
DEFAULT_HALT_FACTOR: Final = "2"
#: Default of :attr:`RunLimits.halt_min_completed`.
DEFAULT_HALT_MIN_COMPLETED: Final = 3
#: Default of :attr:`RunLimits.max_no_progress_batches`.
DEFAULT_MAX_NO_PROGRESS_BATCHES: Final = 2


class RunLimits(_Model):
    """Operational safety limits of a run (``[limits]`` in TOML).

    They are not part of the experiment's identity (:func:`spec_hash`): a human
    may change them for an existing run directory by calling ``run()`` with the
    changed spec; ``spec.json`` is then updated and the change is recorded as the
    event ``spec.limits_changed``.  ``resume()`` uses the values in ``spec.json``.

    Attributes:
        halt_factor: The budget halting rule
            (:class:`cascadebench.budget.HaltingRule`): before each paid batch,
            the run stops when the actual spend of this run's finished paid
            trials exceeds ``halt_factor`` times their expected cost.  A decimal
            string of at least 1 (default ``"2"``).
        halt_min_completed: The rule applies once this many paid trials of the
            run have finished with a booked cost (default 3).
        max_no_progress_batches: The run stops with
            :class:`~cascadebench.runner.NoProgressError` after this many
            consecutive batches in which no trial produced a result (default 2).
    """

    halt_factor: StrictStr = DEFAULT_HALT_FACTOR
    halt_min_completed: StrictInt = Field(default=DEFAULT_HALT_MIN_COMPLETED, ge=1)
    max_no_progress_batches: StrictInt = Field(default=DEFAULT_MAX_NO_PROGRESS_BATCHES, ge=1)

    @field_validator("halt_factor")
    @classmethod
    def _factor(cls, value: str) -> str:
        if to_money(value, what="halt_factor") < 1:
            raise ValueError("halt_factor must be at least 1")
        return value


class ExperimentSpec(_Model):
    """A whole experiment.  See the module docstring for the TOML form.

    Attributes:
        name: Experiment name; prefix of every Harbor job name and the
            experiment name on the budget ledger.
        tasks: Task directories (each with ``task.toml``).
        conditions: The conditions every task is run under.
        attempts: K, the number of attempts per (task, condition).
        batch_size: Maximum number of blocks (one task at one attempt index,
            all conditions) per Harbor job.
        concurrency: Harbor ``-n`` for new batches; ``None`` takes
            ``settings.concurrency.trials``.
        retry: :class:`RetryPolicy`.
        timeout_multiplier: Harbor's ``--timeout-multiplier`` for every batch.
        batch_timeout_s: Stop a batch (one SIGINT) after this many seconds.
        extra_compose: Compose overlay for every trial (copied into the run
            directory before first use).
        secrets_env_file: The experiment's key file (required if any
            condition is paid).
        env_allow: Names, besides each paid condition's ``api_key_name``, that
            pass from ``secrets_env_file`` to Harbor.  The env file is an
            allow-list: every other variable in it is ignored, with a warning
            that names it.
        limits: :class:`RunLimits` (halting rule, no-progress limit); not part
            of :func:`spec_hash`.
        description: Free text, recorded in the manifest.
    """

    name: StrictStr = Field(pattern=_IDENT, max_length=64)
    description: StrictStr = ""
    tasks: tuple[PathValue, ...] = Field(min_length=1)
    conditions: tuple[ConditionSpec, ...] = Field(min_length=1)
    attempts: StrictInt = Field(default=1, ge=1)
    batch_size: StrictInt = Field(default=8, ge=1)
    concurrency: StrictInt | None = Field(default=None, ge=1)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    timeout_multiplier: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    batch_timeout_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    extra_compose: PathValue | None = None
    secrets_env_file: PathValue | None = None
    env_allow: tuple[Annotated[StrictStr, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")], ...] = ()
    limits: RunLimits = Field(default_factory=RunLimits)

    @field_validator("name")
    @classmethod
    def _no_double_underscore(cls, value: str) -> str:
        if "__" in value:
            raise ValueError("an experiment name must not contain '__'")
        return value

    @model_validator(mode="after")
    def _check(self) -> Self:
        absolute = tuple(Path(path).absolute() for path in self.tasks)
        if len(set(absolute)) != len(absolute):
            raise ValueError("a task directory is listed twice")
        object.__setattr__(self, "tasks", absolute)
        for name in ("extra_compose", "secrets_env_file"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, Path(value).absolute())
        ids = [condition.id for condition in self.conditions]
        if len(set(ids)) != len(ids):
            raise ValueError(f"condition ids must be unique, got {ids}")
        keys = [
            (c.agent, c.model, tuple(sorted(c.agent_kwargs().items()))) for c in self.conditions
        ]
        if len(set(keys)) != len(keys):
            raise ValueError(
                "two conditions have the same agent, model and kwargs; Harbor could not tell"
                " their trials apart"
            )
        if self.paid and self.secrets_env_file is None:
            raise ValueError("a paid condition needs secrets_env_file (the experiment key file)")
        if self.env_allow and self.secrets_env_file is None:
            raise ValueError("env_allow names variables of secrets_env_file, which is not set")
        for name in (*self.env_allow, *(c.api_key_name for c in self.conditions if c.api_key_name)):
            if name in FORBIDDEN_ENV_FILE_NAMES or name.startswith("DOCKER_"):
                raise ValueError(
                    f"{name} may not come from the experiment env file (Harbor, Claude Code or"
                    " Compose read it implicitly); use a project-specific name"
                )
        return self

    @property
    def paid(self) -> bool:
        """Whether any condition is paid."""
        return any(condition.paid for condition in self.conditions)

    def condition(self, condition_id: str) -> ConditionSpec:
        """The condition with ``condition_id``."""
        for condition in self.conditions:
            if condition.id == condition_id:
                return condition
        raise KeyError(condition_id)


def _resolve(value: Any, base: Path) -> Any:
    if isinstance(value, str) and value.strip():
        path = Path(value).expanduser()
        return str(path if path.is_absolute() else (base / path))
    return value


def load_spec(path: str | Path, *, base_dir: str | Path | None = None) -> ExperimentSpec:
    """Load an :class:`ExperimentSpec` from a TOML file.

    Relative paths (``tasks``, ``extra_compose``, ``secrets_env_file``) are
    resolved against ``base_dir``, by default the directory of the file.

    Raises:
        SpecError: The file is unreadable, not TOML, or not a valid spec.
    """
    file = Path(path)
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SpecError(f"cannot read experiment spec {file}: {exc}") from exc
    return spec_from_mapping(data, base_dir=Path(base_dir) if base_dir else file.parent.absolute())


def spec_from_mapping(data: Mapping[str, Any], *, base_dir: Path) -> ExperimentSpec:
    """Build a spec from a parsed mapping, resolving relative paths against ``base_dir``."""
    raw = dict(data)
    if isinstance(raw.get("tasks"), list):
        raw["tasks"] = [_resolve(item, base_dir) for item in raw["tasks"]]
    for name in ("extra_compose", "secrets_env_file"):
        if name in raw:
            raw[name] = _resolve(raw[name], base_dir)
    try:
        return ExperimentSpec.model_validate(raw)
    except ValueError as exc:
        raise SpecError(str(exc)) from exc


def spec_hash(spec: ExperimentSpec) -> str:
    """SHA-256 of the canonical JSON of the spec (paths included, as absolute text).

    The experiment's identity: ``limits`` (operational, changeable) is left out,
    and so are ``env_allow`` and ``retry.max_paid_reruns`` while they hold their
    defaults, so a spec written before those fields existed keeps its hash.
    """
    data = spec.model_dump(mode="json")
    data.pop("limits", None)
    if not data.get("env_allow"):
        data.pop("env_allow", None)
    retry = data.get("retry") or {}
    if retry.get("max_paid_reruns") == RetryPolicy.model_fields["max_paid_reruns"].default:
        retry.pop("max_paid_reruns", None)
    return sha256_bytes(canonical_json(data))
