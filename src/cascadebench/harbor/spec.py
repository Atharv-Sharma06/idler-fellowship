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

Paid agents (anything but ``oracle`` and ``nop``) get two extra settings in
their entry: ``model_api_key_name`` (the fail-closed key selector, agents.md
4.7) and ``env`` forcing ``CLAUDE_CODE_OAUTH_TOKEN`` and ``ANTHROPIC_AUTH_TOKEN``
to the empty string (agents.md 11.2 step 4).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

__all__ = [
    "FORCED_EMPTY_AGENT_ENV",
    "FREE_AGENTS",
    "AgentSpec",
    "JobSpec",
    "JobSpecError",
    "harbor_command",
    "harbor_config",
    "is_free_agent",
]

#: Agents that never call a model and therefore never cost money.
FREE_AGENTS: Final = frozenset({"oracle", "nop"})

#: Variables set to the empty string in the agent environment of every paid agent, so a
#: developer's subscription token can never reach a trial container (agents.md 4.7, 11.2).
FORCED_EMPTY_AGENT_ENV: Final = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN")

_JOB_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class JobSpecError(ValueError):
    """A :class:`JobSpec` or :class:`AgentSpec` is invalid."""


def is_free_agent(name: str) -> bool:
    """Whether the agent ``name`` is free (``oracle`` or ``nop``); everything else is paid."""
    return name in FREE_AGENTS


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


@dataclass(frozen=True)
class AgentSpec:
    """One entry of Harbor's ``agents`` list.

    Attributes:
        name: Harbor agent name (``oracle``, ``nop``, ``claude-code``, ...).
        model: Model id passed as ``model_name`` (``None``: not set).
        kwargs: Agent options, as strings; see the module docstring.
        api_key_name: Name of the environment variable that holds the model
            key (Harbor's ``--api-key-name`` / ``model_api_key_name``).
            Required for paid agents.
        n_concurrent: Optional cap on trials of this agent inside the agent
            phase (Harbor's ``--n-concurrent-agents``).
    """

    name: str
    model: str | None = None
    kwargs: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    api_key_name: str | None = None
    n_concurrent: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise JobSpecError(f"agent name must be a non-empty string, got {self.name!r}")
        if self.model is not None and (not isinstance(self.model, str) or not self.model):
            raise JobSpecError(f"model must be a non-empty string or None, got {self.model!r}")
        object.__setattr__(self, "kwargs", _frozen_str_map(self.kwargs, "agent kwargs"))
        if self.api_key_name is not None and not _ENV_NAME.fullmatch(str(self.api_key_name)):
            raise JobSpecError(f"api_key_name is not a variable name: {self.api_key_name!r}")
        if self.n_concurrent is not None and (
            isinstance(self.n_concurrent, bool)
            or not isinstance(self.n_concurrent, int)
            or self.n_concurrent < 1
        ):
            raise JobSpecError(f"n_concurrent must be a positive int, got {self.n_concurrent!r}")
        if self.paid and self.api_key_name is None:
            raise JobSpecError(
                f"agent {self.name!r} is paid: select its key by name with api_key_name"
                " (Harbor's --api-key-name), never implicitly"
            )

    @property
    def paid(self) -> bool:
        """Whether this agent can spend money (anything but ``oracle`` and ``nop``)."""
        return not is_free_agent(self.name)

    def match_key(self) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
        """The identity Harbor records for this entry: name, model and kwargs.

        Trials are attributed to agent entries by comparing this key with the
        ``agent`` block of the trial's ``lock.json`` or ``config.json``.
        """
        return (self.name, self.model, tuple(sorted(self.kwargs.items())))

    def harbor_entry(self) -> dict[str, Any]:
        """Return this agent as an entry of Harbor's ``agents`` list."""
        entry: dict[str, Any] = {"name": self.name, "kwargs": dict(self.kwargs)}
        if self.model is not None:
            entry["model_name"] = self.model
        if self.api_key_name is not None:
            entry["model_api_key_name"] = self.api_key_name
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
            Required when any agent is paid; never used otherwise.
        api_key_name: ``api_key_name`` of the first agent (required if paid).
        extra_agents: Further agent entries; the job then runs every task
            with every agent.
        n_concurrent_agents: Applied as ``n_concurrent`` to every agent entry
            that does not set its own.
        agent_n_concurrent: ``n_concurrent`` of the first agent entry.
        env_allow: Names, besides the ``api_key_name`` of each paid agent,
            that may pass from ``env_file`` to Harbor (an allow-list; every
            other variable of the file is ignored with a warning).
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
        agents = self.agents  # builds and validates the primary AgentSpec
        for agent in agents:
            cap = agent.n_concurrent if agent.n_concurrent is not None else self.n_concurrent_agents
            if cap is not None and cap > self.n_concurrent:
                # Harbor refuses this at config validation (models/job/config.py).
                raise JobSpecError(
                    f"agent {agent.name!r}: n_concurrent ({cap}) cannot exceed the job's"
                    f" n_concurrent ({self.n_concurrent})"
                )
        keys = [agent.match_key() for agent in agents]
        if len(set(keys)) != len(keys):
            raise JobSpecError(
                "two agent entries have the same name, model and kwargs; their trials could"
                " not be told apart"
            )
        if self.paid and self.env_file is None:
            raise JobSpecError(
                "a job with a paid agent needs env_file (the experiment's key file); the"
                " Harbor process gets no other credentials"
            )
        if isinstance(self.env_allow, str):
            raise JobSpecError("env_allow must be a sequence of names, not a string")
        allow = tuple(self.env_allow)
        for name in allow:
            if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
                raise JobSpecError(f"env_allow holds a name that is not a variable name: {name!r}")
        object.__setattr__(self, "env_allow", tuple(sorted(set(allow))))

    @property
    def env_file_names(self) -> frozenset[str]:
        """The names that may pass from ``env_file``: paid agents' key names and ``env_allow``."""
        keys = {agent.api_key_name for agent in self.agents if agent.paid and agent.api_key_name}
        return frozenset(keys | set(self.env_allow))

    @property
    def n_paid_trials(self) -> int:
        """Number of trials of paid agents: samples x tasks x paid agents."""
        return self.n_samples * len(self.task_paths) * sum(1 for a in self.agents if a.paid)

    @property
    def agents(self) -> tuple[AgentSpec, ...]:
        """Every agent entry: the primary one first, then ``extra_agents``."""
        primary = AgentSpec(
            name=self.agent,
            model=self.model,
            kwargs=self.agent_kwargs,
            api_key_name=self.api_key_name,
            n_concurrent=self.agent_n_concurrent,
        )
        return (primary, *self.extra_agents)

    @property
    def paid(self) -> bool:
        """Whether any agent of the job is paid."""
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
    ``config.json``.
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
