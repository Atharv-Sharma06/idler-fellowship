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
    max_attempts = 3        # attempts per unit that may end in an infrastructure failure
    backoff = "exponential" # constant or exponential; waits apply to outage-class failures
    backoff_initial_s = 30
    backoff_factor = 2
    backoff_max_s = 300
    # max_paid_reruns = 1   # re-runs of a paid unit after paid failures (cancelled, killed, ...)

    # [limits]              # operational; not part of the spec hash, changeable later
    # halt_factor = "2"     # stop paid batches when spend > 2 x expected (finished trials)
    # halt_min_completed = 3
    # max_no_progress_batches = 2
    # min_free_disk_gib = 20  # no batch starts, and a running one stops, below this free space

    [[conditions]]
    id = "oracle"
    agent = "oracle"

    [[conditions]]
    id = "nop"
    agent = "nop"

Every condition has a **route** (``route = "..."``; see :mod:`cascadebench.harbor.routes`):
``free`` (``oracle`` and ``nop``, implied), ``direct`` (an in-container agent that talks to the
provider itself, implied for every other agent), ``local`` (zero cost: Terminus-2 against a model
server on the WSL loopback) and ``gateway`` (paid: Terminus-2 through the spend-bounding
gateway on the WSL loopback).  A ``direct`` condition must name its model, pin its agent
version, and select its key by name; the experiment must point at a secrets file::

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

A ``local`` condition holds everything the model call needs in the spec itself (nothing secret)::

    [[conditions]]
    id = "local-qwen"
    agent = "terminus-2"
    route = "local"
    model = "openai/cb-qwen36-35b-a3b-q4km-c64k"
    base_url = "http://127.0.0.1:11435/v1"
    api_key_name = "CB_LOCAL_DUMMY"
    api_key_value = "dummy"
    [conditions.sampling]
    temperature = 1.0
    max_tokens = 8192
    seed = "unseeded"
    [conditions.model_info]
    max_input_tokens = 57344
    max_output_tokens = 8192

A ``gateway`` condition (paid, Terminus-2 through the spend-bounding gateway) writes its sampling
the same way, except that it sends **no temperature**: the Claude 5.5 models reject a non-default
``temperature``, ``top_p`` or ``top_k`` with HTTP 400 (Opus 5.5 any value), so ``temperature``
is the word ``"provider-default"`` (not sent; it is part of the spec hash and of the manifest) or,
for the few models that take one, a number the route rule allows (``harbor/routes.py``
``PAID_SAMPLING``)::

    [conditions.sampling]
    temperature = "provider-default"
    max_tokens = 4096
    seed = "unseeded"

The allow-lists of aliases and ports a local route is checked against, and the gateway's port
and configuration, are the optional ``[routes]`` table (defaults: the alias and relay port of this
workstation).  Agent kwargs are strings (Harbor's option models coerce them), never secrets:
a kwarg whose name looks like a credential is refused, because Harbor redacts kwargs nowhere
(agents.md 7.2).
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
from cascadebench.harbor.routes import (
    DEFAULT_ROUTE_POLICY,
    ENDPOINT_KWARGS,
    GATEWAY_SESSION_HEADERS,
    PROVIDER_DEFAULT,
    RouteError,
    RoutePolicy,
    RouteRequest,
    check_route,
    default_route,
    is_host_side_agent,
    model_kind,
    route_is_paid,
)
from cascadebench.harbor.spec import kwarg_text
from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = [
    "DEFAULT_BACKOFF_FACTOR",
    "DEFAULT_BACKOFF_INITIAL_S",
    "DEFAULT_BACKOFF_MAX_S",
    "DEFAULT_HALT_FACTOR",
    "DEFAULT_HALT_MIN_COMPLETED",
    "DEFAULT_MAX_INFRA_BATCHES",
    "DEFAULT_MAX_NO_PROGRESS_BATCHES",
    "DEFAULT_MIN_FREE_DISK_GIB",
    "ConditionSpec",
    "CostAssumption",
    "ExperimentSpec",
    "ModelInfoSpec",
    "RetryPolicy",
    "RoutePolicy",
    "RunLimits",
    "SamplingSpec",
    "SpecError",
    "load_spec",
    "spec_hash",
]

_IDENT: Final = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
# Harbor's own rule for sensitive names (utils/env.py:7-9): TOKEN but not TOKENS.
_SECRET_NAME: Final = re.compile(r"KEY|SECRET|TOKEN(?!S)|PASSWORD|CREDENTIAL|AUTH", re.IGNORECASE)
#: kwargs the runner sets itself from dedicated fields.
_RESERVED_KWARGS: Final = frozenset({"version", "reasoning_effort"})
#: further kwargs a host-side route sets itself from ``sampling``, ``model_info`` and the route.
_HOST_RESERVED_KWARGS: Final = frozenset(
    {
        "temperature",
        "llm_call_kwargs",
        "model_info",
        "record_terminal_session",
        "session_id_headers",
    }
)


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


def _temperature(value: Any) -> Any:
    """A number from 0 to 2 (numeric text too), or the word ``"provider-default"``; else refused.

    A function and not a union of a bounded float and a literal, so that an error is the field's
    own (with no member of a union in its location) and the template check can tell a placeholder
    from a mistake.
    """
    wanted = f'a number from 0 to 2, or the word "{PROVIDER_DEFAULT}" (sent as no temperature)'
    if isinstance(value, bool):
        raise ValueError(f"temperature must be {wanted}, not true or false")
    if isinstance(value, str):
        if value == PROVIDER_DEFAULT:
            return value
        try:
            value = float(value)
        except ValueError:
            raise ValueError(f"temperature must be {wanted}") from None
    if not isinstance(value, (int, float)):
        raise ValueError(f"temperature must be {wanted}")
    if not 0 <= value <= 2:  # a NaN fails both comparisons; infinity fails the second
        raise ValueError(
            f"temperature must be greater than or equal to 0 and less than or equal to 2, got {value}"
        )
    return float(value)


class SamplingSpec(_Model):
    """The explicit sampling settings of a host-side condition (nothing is left unsaid).

    Attributes:
        temperature: A number from 0 to 2, sent as the agent's ``temperature``, or the word
            ``"provider-default"``: no temperature is sent and the provider's own default applies.
            It must be written either way.  The ``local`` route takes a number (a local server's
            default is not a recorded setting); the ``gateway`` route takes the word for every
            model and a number only where ``harbor/routes.py`` ``PAID_SAMPLING`` says the model
            accepts it (the Claude 5.5 models reject a non-default value, Opus 5.5 any).
        max_tokens: Sent as ``llm_call_kwargs.max_tokens``: without it a thinking model can run to
            the end of its context, and LiteLLM asks the provider for 128,000 tokens.  With
            adaptive thinking (the default of the Claude 5.5 models) the thinking tokens are billed
            as output and count against it.
        seed: An integer sent as ``llm_call_kwargs.seed`` (local route), or the word
            ``"unseeded"``: no seed is sent.  It must be written either way.  A fixed seed makes
            attempts of the same unit near-identical on a deterministic server; the provider API of
            the gateway route has no seed at all.
    """

    temperature: Annotated[float | Literal["provider-default"], BeforeValidator(_temperature)]
    max_tokens: StrictInt = Field(ge=1)
    seed: StrictInt | Literal["unseeded"]

    @field_validator("seed")
    @classmethod
    def _seed(cls, value: int | str) -> int | str:
        if isinstance(value, int) and value < 0:
            raise ValueError('seed must be a non-negative integer or "unseeded"')
        return value


class ModelInfoSpec(_Model):
    """LiteLLM ``model_info`` of the model: what Terminus-2 needs to manage its context.

    Without it Terminus-2 assumes a 1,000,000-token context for a model LiteLLM does not know
    (docs/harbor/agents.md 5.3).  On the local route the costs are zero by definition; on the
    gateway route they are optional (LiteLLM knows the model's prices).
    """

    max_input_tokens: StrictInt = Field(ge=1)
    max_output_tokens: StrictInt = Field(ge=1)
    input_cost_per_token: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_cost_per_token: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    def as_json(self, *, zero_cost: bool) -> dict[str, Any]:
        """The ``model_info`` object sent to Harbor."""
        data: dict[str, Any] = {
            "max_input_tokens": self.max_input_tokens,
            "max_output_tokens": self.max_output_tokens,
        }
        if zero_cost:
            data["input_cost_per_token"] = 0
            data["output_cost_per_token"] = 0
        else:
            if self.input_cost_per_token is not None:
                data["input_cost_per_token"] = self.input_cost_per_token
            if self.output_cost_per_token is not None:
                data["output_cost_per_token"] = self.output_cost_per_token
        return data


class ConditionSpec(_Model):
    """One experimental condition: an agent configuration and where its model calls go.

    Attributes:
        id: Short identifier used in unit keys, job configs and outputs.
        agent: Harbor agent name.
        route: ``free``, ``direct``, ``local`` or ``gateway`` (default: ``free`` for ``oracle`` and
            ``nop``, else ``direct``; :attr:`effective_route`).
        model: Full model id (required for every agent that calls a model; LiteLLM id
            ``openai/<alias>`` on the local route, ``anthropic/<model>`` on the gateway route).
        agent_version: Pinned agent version, sent as kwarg ``version``
            (required on the ``direct`` route; not allowed on host-side routes).
        effort: Sent as kwarg ``reasoning_effort``.
        kwargs: Further agent options, as strings.
        api_key_name: Variable that holds the model key (``direct``: in the secrets file;
            ``local``: ``CB_LOCAL_*``, the dummy; ``gateway``: where the gateway token is put).
        api_key_value: The literal dummy key of a ``local`` condition.
        base_url: Loopback endpoint of a ``local`` or ``gateway`` condition.
        sampling: Explicit temperature, max_tokens and seed of a host-side condition.
        model_info: Context sizes of the model (required on the local route).
        record_terminal_session: Host-side routes only; must stay ``false``.
        cost: Stated per-trial cost estimate (paid conditions; see the budget gate).
        budget_kwarg: Agent option that receives the per-trial dollar cap
            (``max_budget_usd`` for ``claude-code``; ``direct`` route only).
        allow_uncapped: Run a ``direct`` condition with ``budget_kwarg = None``,
            i.e. without a per-trial cap.  Off by default.
        n_concurrent_agents: Cap on trials of this condition inside the
            agent phase (Harbor's ``agents[].n_concurrent``).
    """

    id: StrictStr = Field(pattern=_IDENT, max_length=64)
    agent: StrictStr = Field(min_length=1)
    route: Literal["free", "direct", "local", "gateway"] | None = None
    model: StrictStr | None = None
    agent_version: StrictStr | None = None
    effort: StrictStr | None = None
    kwargs: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    api_key_name: StrictStr | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    api_key_value: StrictStr | None = None
    base_url: StrictStr | None = None
    sampling: SamplingSpec | None = None
    model_info: ModelInfoSpec | None = None
    record_terminal_session: StrictBool = False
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
        route = self.effective_route
        host_side = route in ("local", "gateway")
        reserved = _RESERVED_KWARGS | (_HOST_RESERVED_KWARGS if host_side else frozenset())
        for name in self.kwargs:
            if name in ENDPOINT_KWARGS:
                raise ValueError(
                    f"kwarg {name!r} would set an endpoint or key; use the condition's base_url"
                    " and api_key_name"
                )
            if name in reserved:
                raise ValueError(
                    f"kwarg {name!r} is set from a dedicated field"
                    " (agent_version / effort / sampling / model_info / route)"
                )
            if self.budget_kwarg is not None and name == self.budget_kwarg and not host_side:
                raise ValueError(f"kwarg {name!r} is set by the runner from the budget permit")
            if _SECRET_NAME.search(name):
                raise ValueError(
                    f"kwarg {name!r} looks like a credential; Harbor never redacts agent kwargs."
                    " Put secrets in the secrets file and select them with api_key_name"
                )
        if "budget_kwarg" in self.model_fields_set and host_side and self.budget_kwarg is not None:
            raise ValueError(
                f"a {route} condition has no per-trial cap option (budget_kwarg): a host-side"
                " agent is bounded by the model server or the gateway, not by an agent flag"
            )
        if host_side:
            object.__setattr__(self, "budget_kwarg", None)
        if self.record_terminal_session and not host_side:
            raise ValueError("record_terminal_session applies to host-side routes only")
        if route == "direct":
            self._check_direct()
        elif route == "free":
            self._check_free()
        elif route == "local":
            self._check_local()
        else:
            self._check_gateway()
        return self

    def _check_free(self) -> None:
        if self.api_key_name is not None:
            raise ValueError(f"free condition {self.id!r} must not select an API key")
        if self.cost is not None:
            raise ValueError(f"free condition {self.id!r} costs nothing; remove [cost]")
        self._no_host_fields()

    def _check_direct(self) -> None:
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
        self._no_host_fields()

    def _check_local(self) -> None:
        if self.cost is not None:
            raise ValueError(f"local condition {self.id!r} costs nothing; remove [cost]")
        if self.agent_version is not None:
            raise ValueError(
                f"local condition {self.id!r}: {self.agent} is part of Harbor itself and has no"
                " version option; remove agent_version"
            )
        self._need_host_fields(require_model_info=True)
        if self.sampling is not None and self.sampling.temperature == PROVIDER_DEFAULT:
            raise ValueError(
                f"local condition {self.id!r}: sampling.temperature must be a number: a local"
                f' server\'s own default is not a recorded setting (the word "{PROVIDER_DEFAULT}"'
                " is for the gateway route)"
            )

    def _check_gateway(self) -> None:
        if self.agent_version is not None:
            raise ValueError(
                f"gateway condition {self.id!r}: {self.agent} is part of Harbor itself and has"
                " no version option; remove agent_version"
            )
        if self.cost is None:
            raise ValueError(
                f"gateway condition {self.id!r} must state a per-trial [cost] estimate: the"
                " plan, the authorization check and the halting rule use it"
            )
        if self.api_key_value is not None:
            raise ValueError(
                f"gateway condition {self.id!r}: api_key_value is only for route local; the"
                " gateway token is read from the gateway's token file"
            )
        self._need_host_fields(require_model_info=False)

    def _no_host_fields(self) -> None:
        for name in ("base_url", "api_key_value", "sampling", "model_info"):
            if getattr(self, name) is not None:
                raise ValueError(
                    f"{self.effective_route} condition {self.id!r} must not set {name}"
                    + ("; it never sets an endpoint" if name == "base_url" else "")
                )

    def _need_host_fields(self, *, require_model_info: bool) -> None:
        missing = [
            field
            for field in ("model", "base_url", "api_key_name", "sampling")
            if getattr(self, field) is None
        ]
        if require_model_info and self.model_info is None:
            missing.append("model_info")
        if self.effective_route == "local" and self.api_key_value is None:
            missing.append("api_key_value")
        if missing:
            raise ValueError(
                f"{self.effective_route} condition {self.id!r} must set {', '.join(missing)}"
            )

    # ----------------------------------------------------------------- derived properties

    @property
    def effective_route(self) -> str:
        """The declared route, or the one the agent implies."""
        return self.route if self.route is not None else default_route(self.agent)

    @property
    def paid(self) -> bool:
        """Whether this condition can spend money (routes ``direct`` and ``gateway``)."""
        return route_is_paid(self.effective_route)

    @property
    def reserved(self) -> bool:
        """Whether every trial needs a budget reservation (route ``direct``)."""
        return self.effective_route == "direct"

    @property
    def model_kind(self) -> str | None:
        """``"local"``, ``"api"`` or ``None`` (no model is called)."""
        return model_kind(self.effective_route)

    def agent_kwargs(self, cap_usd: Decimal | None = None) -> dict[str, str]:
        """The string kwargs sent to Harbor: ``kwargs`` + version + effort (+ the per-trial cap)."""
        merged = dict(self.kwargs)
        if self.agent_version is not None:
            merged["version"] = self.agent_version
        if self.effort is not None:
            merged["reasoning_effort"] = self.effort
        if cap_usd is not None and self.budget_kwarg is not None:
            merged[self.budget_kwarg] = format(cap_usd, "f")
        return dict(sorted(merged.items()))

    def agent_json_kwargs(self) -> dict[str, Any]:
        """The kwargs Harbor wants as JSON values (host-side routes): sampling, model_info, ..."""
        if self.effective_route not in ("local", "gateway") or self.sampling is None:
            return {}
        call: dict[str, Any] = {"max_tokens": self.sampling.max_tokens}
        if isinstance(self.sampling.seed, int):
            call["seed"] = self.sampling.seed
        data: dict[str, Any] = {
            "llm_call_kwargs": call,
            "record_terminal_session": self.record_terminal_session,
        }
        if self.sampling.temperature != PROVIDER_DEFAULT:
            # "provider-default" leaves the option out: Terminus-2 sends no temperature without it
            data["temperature"] = self.sampling.temperature
        if self.model_info is not None:
            data["model_info"] = self.model_info.as_json(zero_cost=self.effective_route == "local")
        if self.effective_route == "gateway":
            data["session_id_headers"] = list(GATEWAY_SESSION_HEADERS)
        return dict(sorted(data.items()))

    def all_kwargs(self, cap_usd: Decimal | None = None) -> dict[str, Any]:
        """Every agent option, string and JSON."""
        return {**self.agent_kwargs(cap_usd), **self.agent_json_kwargs()}

    def route_request(self) -> RouteRequest:
        """This condition as the flat view the route check reads."""
        return RouteRequest(
            agent=self.agent,
            route=self.effective_route,
            model=self.model,
            base_url=self.base_url,
            api_key_name=self.api_key_name,
            api_key_value=self.api_key_value,
            kwargs=self.all_kwargs(),
        )

    def identity(self) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
        """Agent, model and kwargs as text: what must differ between two conditions."""
        merged = {key: kwarg_text(value) for key, value in self.all_kwargs().items()}
        return (self.agent, self.model, tuple(sorted(merged.items())))


#: Defaults of the infrastructure backoff (see :class:`RetryPolicy`).
DEFAULT_BACKOFF_INITIAL_S: Final = 30.0
DEFAULT_BACKOFF_FACTOR: Final = 2.0
DEFAULT_BACKOFF_MAX_S: Final = 300.0


class RetryPolicy(_Model):
    """What happens to a unit whose trial did not produce a genuine outcome.

    The policy is part of the experiment spec (and of its hash) so it can be preregistered.
    ``docs/ERROR_POLICY.md`` has the table that decides which outcomes are infrastructure
    failures at all.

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
      ``exception_types`` (if given) limits which exception types are retried.  A kind of
      failure that a retry cannot fix (a rejected credential, a malformed request, a missing
      model) is not retried at all.  A unit that runs out of attempts is *unresolved*: its row
      stays in ``results.jsonl`` with status ``unresolved-infra`` and is counted in the
      infrastructure failure rate.
    * **Backoff.** Before a retry of an outage-class failure (rate limit, provider or model
      server unreachable or failing) the unit waits ``backoff_initial_s`` seconds (constant) or
      ``backoff_initial_s * backoff_factor ** (n - 1)`` for the n-th retry (exponential), never
      more than ``backoff_max_s``.  Other infrastructure failures are retried at once.
    * ``VALID`` and ``GRADED_ERROR`` are final, never re-run (re-running a
      graded failure would bias the estimate).
    * Whatever is not retried becomes the unit's final, accepted record.
    """

    max_attempts: StrictInt = Field(default=3, ge=1, le=20)
    statuses: tuple[Literal["INFRA_ERROR", "DAMAGED"], ...] = ("INFRA_ERROR", "DAMAGED")
    exception_types: tuple[StrictStr, ...] | None = None
    max_interruptions: StrictInt = Field(default=10, ge=0)
    max_paid_reruns: StrictInt = Field(default=1, ge=0)
    backoff: Literal["constant", "exponential"] = "exponential"
    backoff_initial_s: float = Field(
        default=DEFAULT_BACKOFF_INITIAL_S, ge=0, le=3600, allow_inf_nan=False
    )
    backoff_factor: float = Field(default=DEFAULT_BACKOFF_FACTOR, ge=1, le=10, allow_inf_nan=False)
    backoff_max_s: float = Field(default=DEFAULT_BACKOFF_MAX_S, ge=0, le=3600, allow_inf_nan=False)

    @model_validator(mode="after")
    def _bounded(self) -> Self:
        if self.backoff_initial_s > self.backoff_max_s:
            raise ValueError("backoff_initial_s must not exceed backoff_max_s")
        return self

    def backoff_seconds(self, retry_number: int) -> float:
        """The wait before retry number ``retry_number`` (1 for the first retry); never above the cap."""
        if retry_number < 1:
            raise ValueError("retry_number counts from 1")
        if self.backoff == "constant":
            return min(self.backoff_initial_s, self.backoff_max_s)
        wait = self.backoff_initial_s * self.backoff_factor ** (retry_number - 1)
        return min(wait, self.backoff_max_s)


#: Default of :attr:`RunLimits.halt_factor`.
DEFAULT_HALT_FACTOR: Final = "2"
#: Default of :attr:`RunLimits.halt_min_completed`.
DEFAULT_HALT_MIN_COMPLETED: Final = 3
#: Default of :attr:`RunLimits.max_no_progress_batches`.
DEFAULT_MAX_NO_PROGRESS_BATCHES: Final = 2
#: Default of :attr:`RunLimits.max_infra_batches`.
DEFAULT_MAX_INFRA_BATCHES: Final = 3
#: Default of :attr:`RunLimits.min_free_disk_gib`: a **proposal** (docs/RUNNER.md 5.6 gives the
#: reasoning), to be confirmed by the owner before an unattended run.
DEFAULT_MIN_FREE_DISK_GIB: Final = 20.0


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
        max_infra_batches: The run stops (it can be resumed) after this many consecutive
            batches in which every trial that produced a result ended in an infrastructure
            failure: something systemic is down, and going on would only fill the results with
            unresolved failures (default 3).
        min_free_disk_gib: The free-space floor in GiB (docs/RUNNER.md 5.6): no batch starts
            while the file system of the run directory, or the Windows drive at ``/mnt/c`` when
            it exists, has less free; a watch reads free space while a batch runs and stops the
            run (resumable) when it falls below.  Default 20, a proposal; at least 1.
    """

    halt_factor: StrictStr = DEFAULT_HALT_FACTOR
    halt_min_completed: StrictInt = Field(default=DEFAULT_HALT_MIN_COMPLETED, ge=1)
    max_no_progress_batches: StrictInt = Field(default=DEFAULT_MAX_NO_PROGRESS_BATCHES, ge=1)
    max_infra_batches: StrictInt = Field(default=DEFAULT_MAX_INFRA_BATCHES, ge=1)
    min_free_disk_gib: float = Field(
        default=DEFAULT_MIN_FREE_DISK_GIB, ge=1, le=100_000, allow_inf_nan=False
    )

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
            condition uses the ``direct`` route).
        env_allow: Names, besides each ``direct`` condition's ``api_key_name``, that
            pass from ``secrets_env_file`` to Harbor.  The env file is an
            allow-list: every other variable in it is ignored, with a warning
            that names it.
        routes: :class:`~cascadebench.harbor.routes.RoutePolicy`: the allow-lists of local aliases
            and ports, the gateway's port and the path of its configuration.
        limits: :class:`RunLimits` (halting rule, no-progress limit, free-space floor); not
            part of :func:`spec_hash`.
        preregistered: The run's results are reported under a preregistration.  Such a run,
            like every paid run, marks each generated instance it runs as used before its first
            batch (``cascadebench.runner.marking``; docs/RUNNER.md 7.6); a free run that is
            not preregistered marks nothing.  Part of the experiment's identity when true.
        description: Free text, recorded in the manifest.
    """

    name: StrictStr = Field(pattern=_IDENT, max_length=64)
    description: StrictStr = ""
    preregistered: StrictBool = False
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
    routes: RoutePolicy = Field(default_factory=RoutePolicy)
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
        identities = [condition.identity() for condition in self.conditions]
        if len(set(identities)) != len(identities):
            raise ValueError(
                "two conditions have the same agent, model and kwargs; Harbor could not tell"
                " their trials apart"
            )
        for condition in self.conditions:
            try:
                check_route(condition.route_request(), self.routes)
            except RouteError as exc:
                raise ValueError(f"condition {condition.id!r}: {exc}") from exc
        if self.needs_secrets_file and self.secrets_env_file is None:
            raise ValueError("a paid condition needs secrets_env_file (the experiment key file)")
        if self.env_allow and self.secrets_env_file is None:
            raise ValueError("env_allow names variables of secrets_env_file, which is not set")
        if self.needs_secrets_file and (self.gateway_conditions or self.local_conditions):
            raise ValueError(
                "a provider key must not share a process with a host-side agent: a `direct`"
                " condition (its key is in the environment of the Harbor process) cannot be in"
                " the same experiment as a `local` or `gateway` condition (their Terminus-2 runs"
                " inside that process); use separate experiments"
            )
        if self.gateway_conditions and self.routes.gateway_config is None:
            raise ValueError(
                "a gateway condition needs [routes] gateway_config: the gateway's own TOML, from"
                " which the runner reads its status file, token file and request log"
            )
        for name in (*self.env_allow, *(c.api_key_name for c in self.conditions if c.api_key_name)):
            if name in FORBIDDEN_ENV_FILE_NAMES or name.startswith("DOCKER_"):
                raise ValueError(
                    f"{name} may not come from the experiment env file (Harbor, Claude Code or"
                    " Compose read it implicitly); use a project-specific name"
                )
        return self

    @property
    def paid(self) -> bool:
        """Whether any condition is paid (route ``direct`` or ``gateway``)."""
        return any(condition.paid for condition in self.conditions)

    @property
    def needs_secrets_file(self) -> bool:
        """Whether any condition takes its key from the experiment env file (route ``direct``)."""
        return any(condition.reserved for condition in self.conditions)

    @property
    def gateway_conditions(self) -> tuple[ConditionSpec, ...]:
        """The conditions on the ``gateway`` route."""
        return tuple(c for c in self.conditions if c.effective_route == "gateway")

    @property
    def local_conditions(self) -> tuple[ConditionSpec, ...]:
        """The conditions on the ``local`` route."""
        return tuple(c for c in self.conditions if c.effective_route == "local")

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

    Relative paths (``tasks``, ``extra_compose``, ``secrets_env_file``, ``[routes]
    gateway_config``) are resolved against ``base_dir``, by default the directory of the file.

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
    routes = raw.get("routes")
    if isinstance(routes, dict):
        resolved = dict(routes)
        for name in ("gateway_config", "gateway_plan"):
            if name in resolved:
                resolved[name] = _resolve(resolved[name], base_dir)
        raw["routes"] = resolved
    try:
        spec = ExperimentSpec.model_validate(raw)
    except ValueError as exc:
        raise SpecError(str(exc)) from exc
    _check_gateway_files(spec)
    return spec


def _check_gateway_files(spec: ExperimentSpec) -> None:
    """Refuse a spec whose gateway conditions do not fit the gateway configuration it names.

    The configuration is read through the gateway package (``cascadebench.gateway.config``): it
    must set ``per_session_cap_usd`` and must not switch off ``halt_on_account_error``, and it
    must allow each condition's model and ``max_tokens`` (docs/GATEWAY.md 5.8, 6, 13).  The
    estimate and the running gateway are checked later, right before a run.
    """
    if not spec.gateway_conditions:
        return
    from cascadebench.runner.gateway_setup import config_problems

    problems, _, _ = config_problems(spec)
    if problems:
        raise SpecError("; ".join(problems))


#: Fields added after the first spec format; they are left out of the hash while they hold
#: their defaults, so a spec (or ``spec.json``) written before they existed keeps its hash.
_RETRY_DEFAULTS: Final = (
    "max_paid_reruns",
    "backoff",
    "backoff_initial_s",
    "backoff_factor",
    "backoff_max_s",
)
_CONDITION_DEFAULTS: Final = (
    ("base_url", None),
    ("api_key_value", None),
    ("sampling", None),
    ("model_info", None),
    ("record_terminal_session", False),
)


def spec_hash(spec: ExperimentSpec) -> str:
    """SHA-256 of the canonical JSON of the spec (paths included, as absolute text).

    The experiment's identity: ``limits`` (operational, changeable) is left out, and so are the
    fields added after the first format while they hold their defaults (``env_allow``,
    ``preregistered``, ``retry.max_paid_reruns`` and the backoff, ``routes``, and a condition's route when it is the
    one its agent implies, ``base_url``, ``sampling``, ``model_info``, ...), so a spec written
    before those fields existed keeps its hash.
    """
    data = spec.model_dump(mode="json")
    data.pop("limits", None)
    if not data.get("env_allow"):
        data.pop("env_allow", None)
    if not data.get("preregistered"):
        data.pop("preregistered", None)
    if spec.routes == DEFAULT_ROUTE_POLICY:
        data.pop("routes", None)
    elif isinstance(data.get("routes"), dict):
        routes = data["routes"]
        if routes.get("gateway_plan") is None:
            routes.pop("gateway_plan", None)
        if not routes.get("accepted_estimate_flags"):
            routes.pop("accepted_estimate_flags", None)
    retry = data.get("retry") or {}
    defaults = RetryPolicy()
    for name in _RETRY_DEFAULTS:
        if retry.get(name) == getattr(defaults, name):
            retry.pop(name, None)
    for condition, original in zip(data.get("conditions", []), spec.conditions, strict=True):
        if original.route is None or original.route == default_route(original.agent):
            condition.pop("route", None)
        for name, default in _CONDITION_DEFAULTS:
            if condition.get(name) == default:
                condition.pop(name, None)
        if original.budget_kwarg is None and is_host_side_agent(original.agent):
            condition.pop("budget_kwarg", None)
    return sha256_bytes(canonical_json(data))
