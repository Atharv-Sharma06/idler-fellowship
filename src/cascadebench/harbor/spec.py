"""What one Harbor job is: :class:`JobSpec`, and how it becomes a Harbor command.

A :class:`JobSpec` describes exactly one ``harbor run`` invocation: a fixed list
of task directories, one or more agent entries, a concurrency, and where the
job directory goes.  :func:`harbor_config` turns it into the Harbor 0.28.0
``JobConfig`` document that :func:`harbor_command` passes with ``-c``; the
mandatory flags (``--job-name``, ``-o``, ``-n``, ``-k``, ``-y``, ``--quiet``) are
repeated on the command line, where they override the file.

Why a config file and not ``-a/-m/--ak`` flags (docs/harbor/jobs.md 1.5,
docs/harbor/agents.md 4.1):

* ``-a`` replaces the whole agent list and ``--ak`` applies to every entry, so
  two conditions with different kwargs cannot share one job on the command
  line; in a file each agent entry has its own ``kwargs`` and ``env``.
* ``--ak`` values are JSON-parsed (``version=2.10`` becomes the number 2.1); in
  the file every kwarg stays the string it was given, and Harbor's agent option
  models coerce strings to their declared types.

Every agent entry has a *route* (:mod:`cascadebench.harbor.routes`): where its
model calls go.  Paid agents (routes ``direct`` and ``gateway``) get two extra
settings in their entry: ``model_api_key_name`` (the fail-closed key selector,
agents.md 4.7) and ``env`` forcing ``CLAUDE_CODE_OAUTH_TOKEN`` and
``ANTHROPIC_AUTH_TOKEN`` to the empty string (agents.md 11.2 step 4).  Agents on
the ``local`` and ``gateway`` routes also carry a loopback ``base_url``.  The
route rules are checked when an :class:`AgentSpec` is built, when a
:class:`JobSpec` is built, and once more on the generated Harbor document
(:func:`harbor_config`).  Kwargs that Harbor wants as JSON objects or numbers
(``model_info``, ``llm_call_kwargs``, ``temperature``) travel in ``json_kwargs``;
``kwargs`` stays a map of strings.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from cascadebench.harbor.routes import (
    DEFAULT_ROUTE_POLICY,
    FREE_AGENTS,
    RouteError,
    RoutePolicy,
    RouteRequest,
    check_harbor_config,
    check_route,
    default_route,
    is_free_agent,
    route_is_paid,
)

__all__ = [
    "FORCED_EMPTY_AGENT_ENV",
    "FREE_AGENTS",
    "AgentSpec",
    "JobSpec",
    "JobSpecError",
    "harbor_command",
    "harbor_config",
    "is_free_agent",
    "kwarg_text",
]

#: Variables set to the empty string in the agent environment of every paid agent, so a
#: developer's subscription token can never reach a trial container (agents.md 4.7, 11.2).
FORCED_EMPTY_AGENT_ENV: Final = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN")

_JOB_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class JobSpecError(ValueError):
    """A :class:`JobSpec` or :class:`AgentSpec` is invalid."""


def _canonical(value: Any) -> Any:
    """``value`` with every number as its normalised decimal text (1.0, 1 and Decimal("1.00") agree)."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (int, float, Decimal)):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, Mapping):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    return str(value)


def kwarg_text(value: Any) -> str:
    """A kwarg value as comparable text: strings as they are, anything else as sorted compact JSON.

    Numbers are normalised, so the value in our spec (a float) and the value Harbor recorded (which
    the exact JSON reader returns as a Decimal) compare equal.
    """
    if isinstance(value, str):
        return value
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _frozen_str_map(value: Mapping[str, Any] | None, what: str) -> Mapping[str, str]:
    data = dict(value or {})
    for key, item in data.items():
        if not isinstance(key, str) or not key:
            raise JobSpecError(f"{what}: keys must be non-empty strings, got {key!r}")
        if not isinstance(item, str):
            raise JobSpecError(
                f"{what}[{key!r}] must be a string (Harbor coerces it to the option's type),"
                f" got {type(item).__name__}"
            )
    return MappingProxyType(dict(sorted(data.items())))


def _frozen_json_map(value: Mapping[str, Any] | None, what: str) -> Mapping[str, Any]:
    data = dict(value or {})
    for key in data:
        if not isinstance(key, str) or not key:
            raise JobSpecError(f"{what}: keys must be non-empty strings, got {key!r}")
    try:
        text = json.dumps(data, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise JobSpecError(f"{what} must hold JSON values: {exc}") from exc
    return MappingProxyType(dict(sorted(json.loads(text).items())))


@dataclass(frozen=True)
class AgentSpec:
    """One entry of Harbor's ``agents`` list.

    Attributes:
        name: Harbor agent name (``oracle``, ``nop``, ``claude-code``, ``terminus-2``, ...).
        model: Model id passed as ``model_name`` (``None``: not set).
        kwargs: Agent options, as strings; see the module docstring.
        api_key_name: Name of the environment variable that holds the model
            key (Harbor's ``--api-key-name`` / ``model_api_key_name``).
            Required for paid agents and for the dummy key of local agents.
        n_concurrent: Optional cap on trials of this agent inside the agent
            phase (Harbor's ``--n-concurrent-agents``).
        route: ``free``, ``direct``, ``local`` or ``gateway`` (default: ``free`` for
            ``oracle``/``nop``, else ``direct``), see :mod:`cascadebench.harbor.routes`.
        base_url: The loopback endpoint of a ``local`` or ``gateway`` agent (never set on
            ``free`` or ``direct``).
        api_key_value: The literal dummy key of a ``local`` agent (put into Harbor's
            environment under ``api_key_name``); nothing secret.
        json_kwargs: Agent options Harbor wants as JSON values (``model_info``,
            ``llm_call_kwargs``, ``temperature``, ``record_terminal_session``, ...).
        route_policy: The configured allow-lists the route is checked against.
    """

    name: str
    model: str | None = None
    kwargs: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    api_key_name: str | None = None
    n_concurrent: int | None = None
    route: str | None = None
    base_url: str | None = None
    api_key_value: str | None = field(default=None, repr=False)
    json_kwargs: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    route_policy: RoutePolicy = field(default=DEFAULT_ROUTE_POLICY, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise JobSpecError(f"agent name must be a non-empty string, got {self.name!r}")
        if self.model is not None and (not isinstance(self.model, str) or not self.model):
            raise JobSpecError(f"model must be a non-empty string or None, got {self.model!r}")
        object.__setattr__(self, "kwargs", _frozen_str_map(self.kwargs, "agent kwargs"))
        object.__setattr__(self, "json_kwargs", _frozen_json_map(self.json_kwargs, "json_kwargs"))
        overlap = sorted(set(self.kwargs) & set(self.json_kwargs))
        if overlap:
            raise JobSpecError(f"agent options {overlap} are given both as string and JSON values")
        if self.api_key_name is not None and not _ENV_NAME.fullmatch(str(self.api_key_name)):
            raise JobSpecError(f"api_key_name is not a variable name: {self.api_key_name!r}")
        if self.n_concurrent is not None and (
            isinstance(self.n_concurrent, bool)
            or not isinstance(self.n_concurrent, int)
            or self.n_concurrent < 1
        ):
            raise JobSpecError(f"n_concurrent must be a positive int, got {self.n_concurrent!r}")
        route = self.route if self.route is not None else default_route(self.name)
        object.__setattr__(self, "route", route)
        if self.paid and self.api_key_name is None:
            raise JobSpecError(
                f"agent {self.name!r} is paid: select its key by name with api_key_name"
                " (Harbor's --api-key-name), never implicitly"
            )
        try:
            check_route(self.route_request(), self.route_policy)
        except RouteError as exc:
            raise JobSpecError(str(exc)) from exc

    @property
    def paid(self) -> bool:
        """Whether this agent can spend money (routes ``direct`` and ``gateway``)."""
        return route_is_paid(str(self.route))

    @property
    def needs_reservation(self) -> bool:
        """Whether every trial needs a budget reservation (route ``direct``).

        A ``gateway`` agent is paid too, but its spend is reserved request by request by the
        gateway itself, so the runner reserves nothing per trial for it.
        """
        return self.route == "direct"

    def all_kwargs(self) -> dict[str, Any]:
        """Every agent option as sent to Harbor: the string ones and the JSON ones."""
        return {**dict(self.kwargs), **dict(self.json_kwargs)}

    def route_request(self) -> RouteRequest:
        """This agent as the flat view :func:`~cascadebench.harbor.routes.check_route` reads."""
        return RouteRequest(
            agent=self.name,
            route=str(self.route),
            model=self.model,
            base_url=self.base_url,
            api_key_name=self.api_key_name,
            api_key_value=self.api_key_value,
            kwargs=self.all_kwargs(),
        )

    def match_key(self) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
        """The identity Harbor records for this entry: name, model and kwargs.

        Trials are attributed to agent entries by comparing this key with the
        ``agent`` block of the trial's ``lock.json`` or ``config.json``.  Structured kwargs
        compare as sorted compact JSON.
        """
        merged = {key: kwarg_text(value) for key, value in self.all_kwargs().items()}
        return (self.name, self.model, tuple(sorted(merged.items())))

    def harbor_entry(self) -> dict[str, Any]:
        """Return this agent as an entry of Harbor's ``agents`` list."""
        entry: dict[str, Any] = {"name": self.name, "kwargs": self.all_kwargs()}
        if self.model is not None:
            entry["model_name"] = self.model
        if self.api_key_name is not None:
            entry["model_api_key_name"] = self.api_key_name
        if self.base_url is not None:
            entry["base_url"] = self.base_url
        if self.n_concurrent is not None:
            entry["n_concurrent"] = self.n_concurrent
        if self.paid:
            entry["env"] = dict.fromkeys(FORCED_EMPTY_AGENT_ENV, "")
        return entry


@dataclass(frozen=True)
class JobSpec:
    """Everything that defines one Harbor job (one immutable batch).

    The first eleven fields are the stable interface; the rest are additions.

    Attributes:
        task_paths: Task directories, in plan order.  Made absolute.
        agent: Harbor name of the (first) agent.
        job_name: Name of the job directory under ``jobs_dir``.
        jobs_dir: Parent of the job directory.  Made absolute.
        n_concurrent: Harbor's ``-n``: trials in flight at once.
        n_samples: Harbor's ``-k``: trials per (task, agent).
        model: Model of the first agent.
        agent_kwargs: Options of the first agent, as strings.
        extra_compose: A Compose overlay passed as ``--extra-docker-compose``.
        timeout_multiplier: Harbor's ``--timeout-multiplier`` (``None``: 1.0).
        env_file: File with the experiment's secrets (``KEY=value`` lines).
            Required when any agent needs a reservation (route ``direct``); never used otherwise.
        api_key_name: ``api_key_name`` of the first agent (required if paid).
        extra_agents: Further agent entries; the job then runs every task
            with every agent.
        n_concurrent_agents: Applied as ``n_concurrent`` to every agent entry
            that does not set its own.
        agent_n_concurrent: ``n_concurrent`` of the first agent entry.
        env_allow: Names, besides the ``api_key_name`` of each ``direct`` agent,
            that may pass from ``env_file`` to Harbor (an allow-list; every
            other variable of the file is ignored with a warning).
        primary_agent: The first agent as a full :class:`AgentSpec` (route, base URL, JSON
            kwargs).  When given, ``agent``, ``model``, ``agent_kwargs``, ``api_key_name`` and
            ``agent_n_concurrent`` must agree with it.
        route_policy: The configured allow-lists every agent's route is checked against.
    """

    task_paths: tuple[Path, ...]
    agent: str
    job_name: str
    jobs_dir: Path
    n_concurrent: int
    n_samples: int = 1
    model: str | None = None
    agent_kwargs: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    extra_compose: Path | None = None
    timeout_multiplier: float | None = None
    env_file: Path | None = None
    api_key_name: str | None = None
    extra_agents: tuple[AgentSpec, ...] = ()
    n_concurrent_agents: int | None = None
    agent_n_concurrent: int | None = None
    env_allow: tuple[str, ...] = ()
    primary_agent: AgentSpec | None = None
    route_policy: RoutePolicy = field(default=DEFAULT_ROUTE_POLICY, repr=False, compare=False)

    def __post_init__(self) -> None:
        paths = tuple(Path(path).absolute() for path in self.task_paths)
        if not paths:
            raise JobSpecError("a job needs at least one task path")
        if len(set(paths)) != len(paths):
            raise JobSpecError("a task path appears twice in one job")
        object.__setattr__(self, "task_paths", paths)
        if not isinstance(self.job_name, str) or not _JOB_NAME.fullmatch(self.job_name):
            raise JobSpecError(
                f"job_name must match {_JOB_NAME.pattern} (it becomes a directory name),"
                f" got {self.job_name!r}"
            )
        object.__setattr__(self, "jobs_dir", Path(self.jobs_dir).absolute())
        for name in ("n_concurrent", "n_samples"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise JobSpecError(f"{name} must be a positive int, got {value!r}")
        if self.n_concurrent_agents is not None and (
            isinstance(self.n_concurrent_agents, bool)
            or not isinstance(self.n_concurrent_agents, int)
            or self.n_concurrent_agents < 1
        ):
            raise JobSpecError(
                f"n_concurrent_agents must be a positive int, got {self.n_concurrent_agents!r}"
            )
        object.__setattr__(self, "agent_kwargs", _frozen_str_map(self.agent_kwargs, "agent_kwargs"))
        if self.extra_compose is not None:
            object.__setattr__(self, "extra_compose", Path(self.extra_compose).absolute())
        if self.env_file is not None:
            object.__setattr__(self, "env_file", Path(self.env_file).absolute())
        if self.timeout_multiplier is not None and (
            isinstance(self.timeout_multiplier, bool)
            or not isinstance(self.timeout_multiplier, (int, float))
            or not self.timeout_multiplier > 0
        ):
            raise JobSpecError(
                f"timeout_multiplier must be a positive number, got {self.timeout_multiplier!r}"
            )
        extras = tuple(self.extra_agents)
        for extra in extras:
            if not isinstance(extra, AgentSpec):
                raise JobSpecError("extra_agents must hold AgentSpec values")
        object.__setattr__(self, "extra_agents", extras)
        if self.primary_agent is not None:
            self._check_primary(self.primary_agent)
        agents = self.agents  # builds and validates the primary AgentSpec
        for agent in agents:
            cap = agent.n_concurrent if agent.n_concurrent is not None else self.n_concurrent_agents
            if cap is not None and cap > self.n_concurrent:
                # Harbor refuses this at config validation (models/job/config.py).
                raise JobSpecError(
                    f"agent {agent.name!r}: n_concurrent ({cap}) cannot exceed the job's"
                    f" n_concurrent ({self.n_concurrent})"
                )
            try:
                check_route(agent.route_request(), self.route_policy)
            except RouteError as exc:
                raise JobSpecError(str(exc)) from exc
        keys = [agent.match_key() for agent in agents]
        if len(set(keys)) != len(keys):
            raise JobSpecError(
                "two agent entries have the same name, model and kwargs; their trials could"
                " not be told apart"
            )
        if self.reserved_agents and self.env_file is None:
            raise JobSpecError(
                "a job with a paid agent needs env_file (the experiment's key file); the"
                " Harbor process gets no other credentials"
            )
        if self.reserved_agents and (self.gateway_agents or self.local_agents):
            raise JobSpecError(
                "a provider key must not share a process with a host-side agent: a `direct`"
                " agent (its key is in the environment of the Harbor process) cannot be in the"
                " same job as a `local` or `gateway` agent (their Terminus-2 runs inside that"
                " process); use separate jobs"
            )
        if isinstance(self.env_allow, str):
            raise JobSpecError("env_allow must be a sequence of names, not a string")
        allow = tuple(self.env_allow)
        for name in allow:
            if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
                raise JobSpecError(f"env_allow holds a name that is not a variable name: {name!r}")
        object.__setattr__(self, "env_allow", tuple(sorted(set(allow))))
        self.local_env  # noqa: B018 - validates that local agents agree on their dummy keys

    def _check_primary(self, primary: AgentSpec) -> None:
        flat = (self.agent, self.model, dict(self.agent_kwargs), self.api_key_name)
        given = (primary.name, primary.model, dict(primary.kwargs), primary.api_key_name)
        if flat != given or self.agent_n_concurrent != primary.n_concurrent:
            raise JobSpecError(
                "primary_agent disagrees with agent, model, agent_kwargs, api_key_name or"
                " agent_n_concurrent"
            )

    @property
    def reserved_agents(self) -> tuple[AgentSpec, ...]:
        """Agents whose trials need a budget reservation (route ``direct``)."""
        return tuple(agent for agent in self.agents if agent.needs_reservation)

    @property
    def gateway_agents(self) -> tuple[AgentSpec, ...]:
        """Agents on the ``gateway`` route (paid; bounded by the gateway, not by a reservation)."""
        return tuple(agent for agent in self.agents if agent.route == "gateway")

    @property
    def local_agents(self) -> tuple[AgentSpec, ...]:
        """Agents on the ``local`` route (zero cost)."""
        return tuple(agent for agent in self.agents if agent.route == "local")

    @property
    def env_file_names(self) -> frozenset[str]:
        """The names that may pass from ``env_file``: ``direct`` agents' key names and ``env_allow``."""
        keys = {agent.api_key_name for agent in self.reserved_agents if agent.api_key_name}
        return frozenset(keys | set(self.env_allow))

    @property
    def local_env(self) -> dict[str, str]:
        """The dummy keys of local agents, by variable name (what is added to Harbor's environment)."""
        env: dict[str, str] = {}
        for agent in self.local_agents:
            name, value = str(agent.api_key_name), str(agent.api_key_value)
            if env.setdefault(name, value) != value:
                raise JobSpecError(f"two local agents give {name} different dummy values")
        return env

    @property
    def gateway_key_names(self) -> frozenset[str]:
        """The variable names under which gateway agents select the gateway token."""
        return frozenset(str(agent.api_key_name) for agent in self.gateway_agents)

    @property
    def n_paid_trials(self) -> int:
        """Number of trials that need a budget reservation: samples x tasks x ``direct`` agents."""
        return self.n_samples * len(self.task_paths) * len(self.reserved_agents)

    @property
    def n_gateway_trials(self) -> int:
        """Number of trials of ``gateway`` agents: samples x tasks x gateway agents."""
        return self.n_samples * len(self.task_paths) * len(self.gateway_agents)

    @property
    def agents(self) -> tuple[AgentSpec, ...]:
        """Every agent entry: the primary one first, then ``extra_agents``."""
        primary = self.primary_agent or AgentSpec(
            name=self.agent,
            model=self.model,
            kwargs=self.agent_kwargs,
            api_key_name=self.api_key_name,
            n_concurrent=self.agent_n_concurrent,
            route_policy=self.route_policy,
        )
        return (primary, *self.extra_agents)

    @property
    def paid(self) -> bool:
        """Whether any agent of the job is paid (route ``direct`` or ``gateway``)."""
        return any(agent.paid for agent in self.agents)

    @property
    def job_dir(self) -> Path:
        """``jobs_dir / job_name``."""
        return self.jobs_dir / self.job_name

    @property
    def n_trials(self) -> int:
        """Number of trials Harbor will plan: samples x tasks x agents."""
        return self.n_samples * len(self.task_paths) * len(self.agents)


def harbor_config(spec: JobSpec) -> dict[str, Any]:
    """Return the Harbor ``JobConfig`` document (schema version 2) for ``spec``.

    Only keys that exist in Harbor 0.28.0's models are written; Harbor fills
    in every default and saves the resolved result as the job's
    ``config.json``.  The finished document is checked against the declared routes
    (:func:`~cascadebench.harbor.routes.check_harbor_config`): no endpoint appears anywhere
    that a route does not allow.

    Raises:
        JobSpecError: The document does not match the agents' routes.
    """
    agents = []
    for agent in spec.agents:
        entry = agent.harbor_entry()
        if spec.n_concurrent_agents is not None and "n_concurrent" not in entry:
            entry["n_concurrent"] = spec.n_concurrent_agents
        agents.append(entry)
    config: dict[str, Any] = {
        "schema_version": 2,
        "job_name": spec.job_name,
        "jobs_dir": str(spec.jobs_dir),
        "n_samples": spec.n_samples,
        "n_concurrent_trials": spec.n_concurrent,
        "quiet": True,
        "agents": agents,
        "tasks": [{"path": str(path)} for path in spec.task_paths],
    }
    if spec.timeout_multiplier is not None:
        config["timeout_multiplier"] = float(spec.timeout_multiplier)
    if spec.extra_compose is not None:
        config["environment"] = {"extra_docker_compose": [str(spec.extra_compose)]}
    try:
        check_harbor_config(
            config,
            [str(agent.route) for agent in spec.agents],
            spec.route_policy,
            declared_urls=[agent.base_url for agent in spec.agents],
        )
    except RouteError as exc:
        raise JobSpecError(str(exc)) from exc
    return config


def harbor_command(spec: JobSpec, *, config_path: Path, harbor_bin: str | Path) -> list[str]:
    """Return the ``harbor run`` argument vector for ``spec``.

    ``config_path`` is where :func:`harbor_config` was written.  The flags the
    runner relies on are always given explicitly: ``--job-name``, ``-o``,
    ``-n``, ``-k``, ``-y`` (never stop at a prompt) and ``--quiet``.
    """
    return [
        str(harbor_bin),
        "run",
        "-c",
        str(config_path),
        "--job-name",
        spec.job_name,
        "-o",
        str(spec.jobs_dir),
        "-n",
        str(spec.n_concurrent),
        "-k",
        str(spec.n_samples),
        "-y",
        "--quiet",
    ]
