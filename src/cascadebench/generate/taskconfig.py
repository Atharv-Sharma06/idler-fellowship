"""Validated task.toml models and the canonical task.toml builder.

:class:`TaskSpec` is what a family supplies: every task.toml field except the
identity the framework adds.  :class:`TaskToml` is a complete task.toml.  Both
mirror the house style of ``tasks/smoke/hello-smoke`` (docs/harbor/tasks.md
sections 2 and 12) and refuse anything else:

* ``schema_version = "1.4"``;
* explicit ``[agent].timeout_sec``, ``[verifier].timeout_sec`` and
  ``[environment].build_timeout_sec`` (Harbor has no agent default);
* explicit ``cpus`` and ``memory_mb`` (hard limits on local Docker);
* ``environment_mode = "separate"`` and at least one artifact;
* digest-pinned images only (``docker_image``; Dockerfile ``FROM`` lines are
  checked when the task is assembled);
* no ``${VAR}`` host templates in any ``env`` table;
* ``network_mode = "public"``, the only value Harbor can enforce on this
  workstation (any other aborts the whole job, tasks.md 4.5).

Unknown keys are errors here, although Harbor itself ignores them silently.

:func:`build_task_toml` emits canonical, comment-stable TOML: the same model
always gives the same bytes, with the same explanatory comments.  The bytes
come from :func:`cascadebench.generate._pure.emit_task_toml`, the single
implementation that the cross-interpreter check also runs.
"""

from __future__ import annotations

import math
import tomllib
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from cascadebench.generate import _pure

__all__ = [
    "AgentConfig",
    "EnvironmentConfig",
    "GeneratorInfo",
    "SolutionConfig",
    "TaskInfo",
    "TaskSpec",
    "TaskToml",
    "VerifierConfig",
    "build_task_toml",
    "parse_task_toml",
]


def _tuplify(value: Any) -> Any:
    return tuple(value) if isinstance(value, list) else value


def _seconds(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("a duration must be a number, not a bool")
    if isinstance(value, int):
        return float(value)
    return value


def _cpus(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("cpus must be a number, not a bool")
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def _check_env(value: dict[str, str]) -> dict[str, str]:
    _pure._env_table(value, "env")
    return value


StrTuple = Annotated[tuple[str, ...], BeforeValidator(_tuplify)]
Seconds = Annotated[float, BeforeValidator(_seconds), Field(gt=0, allow_inf_nan=False)]
Cpus = Annotated[int | float, BeforeValidator(_cpus), Field(gt=0, allow_inf_nan=False)]
EnvTable = Annotated[dict[str, str], Field(default_factory=dict)]
MetaValue = bool | int | float | str | StrTuple


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class AgentConfig(_Strict):
    """``[agent]``: the agent phase."""

    timeout_sec: Seconds = Field(description="Wall-clock limit of the agent phase. Required.")
    user: str | None = Field(default=None, min_length=1, description="User the agent runs as.")


class VerifierConfig(_Strict):
    """``[verifier]``: always a separate verifier without its own image."""

    timeout_sec: Seconds = Field(description="Wall-clock limit of one verification. Required.")
    environment_mode: Literal["separate"] = "separate"
    user: str | None = Field(default=None, min_length=1)
    env: EnvTable


class EnvironmentConfig(_Strict):
    """``[environment]``: image, limits and network policy."""

    build_timeout_sec: Seconds = Field(description="Image build plus container start. Required.")
    cpus: Cpus = Field(description="Hard CPU limit. Required.")
    memory_mb: int = Field(ge=1, description="Hard memory limit in MiB. Required.")
    network_mode: Literal["public"] = "public"
    docker_image: str | None = Field(default=None, description="Prebuilt image, digest-pinned.")
    workdir: str | None = None
    env: EnvTable


class SolutionConfig(_Strict):
    """``[solution]``: environment of the oracle's solve.sh."""

    env: EnvTable


class _SpecFields(_Strict):
    artifacts: StrTuple = Field(min_length=1)
    metadata: dict[str, MetaValue] = Field(default_factory=dict)
    agent: AgentConfig
    verifier: VerifierConfig
    environment: EnvironmentConfig
    solution: SolutionConfig = Field(default_factory=SolutionConfig)


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return {key: _plain(item) for key, item in value if item is not None}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items() if item is not None}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


class TaskSpec(_SpecFields):
    """Everything a family decides about task.toml.

    The framework adds ``[task].name`` (``<org>/<instance name>``),
    ``[task].version`` (the family version) and ``[metadata.generator]``.
    """

    description: str = Field(min_length=1)
    keywords: StrTuple = ()

    @model_validator(mode="after")
    def _house_rules(self) -> Self:
        try:
            _pure.canonical_spec(self.to_plain())
        except _pure.GenerationError as exc:
            raise ValueError(str(exc)) from exc
        return self

    def to_plain(self) -> dict[str, Any]:
        """Plain dictionaries and lists, as :func:`_pure.canonical_spec` takes them."""
        return _plain(self)


class TaskInfo(_Strict):
    """``[task]``."""

    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    version: str = Field(pattern=r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
    description: str = Field(min_length=1)
    keywords: StrTuple = ()


class GeneratorInfo(_Strict):
    """``[metadata.generator]``: where a generated task came from."""

    family: str
    family_version: str
    index: int = Field(ge=0)
    instance_seed: str = Field(pattern=r"^(0|[1-9][0-9]*)$")


class TaskToml(_SpecFields):
    """A complete task.toml in house style."""

    schema_version: Literal["1.4"] = "1.4"
    task: TaskInfo
    generator: GeneratorInfo | None = None

    @model_validator(mode="after")
    def _house_rules(self) -> Self:
        try:
            self.to_doc()
        except _pure.GenerationError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @classmethod
    def from_spec(
        cls, spec: TaskSpec, *, name: str, version: str, generator: GeneratorInfo | None = None
    ) -> TaskToml:
        """Complete a family's :class:`TaskSpec` with the task's identity."""
        data = spec.model_dump(exclude={"description", "keywords"})
        return cls(
            **data,
            task=TaskInfo(
                name=name, version=version, description=spec.description, keywords=spec.keywords
            ),
            generator=generator,
        )

    def to_doc(self) -> dict[str, Any]:
        """The canonical plain document that :func:`_pure.emit_task_toml` serialises."""
        spec = {
            "description": self.task.description,
            "keywords": list(self.task.keywords),
            "metadata": _plain(self.metadata),
            "artifacts": list(self.artifacts),
            "agent": _plain(self.agent),
            "verifier": _plain(self.verifier),
            "environment": _plain(self.environment),
            "solution": _plain(self.solution),
        }
        return _pure.canonical_task_doc(
            spec,
            task_name=self.task.name,
            task_version=self.task.version,
            generator=_plain(self.generator) if self.generator is not None else None,
        )


def build_task_toml(config: TaskToml, *, canary: str | None = None) -> bytes:
    """Return the canonical task.toml bytes of ``config``.

    Args:
        config: The validated model.
        canary: If given, the canary line is prepended as a TOML comment, as the
            framework does for generated tasks.
    """
    data = _pure.emit_task_toml(config.to_doc())
    if canary is not None:
        data = _pure.insert_canary("task.toml", data, canary)
    return data


def parse_task_toml(data: bytes | str) -> TaskToml:
    """Read a task.toml written by :func:`build_task_toml` back into a :class:`TaskToml`.

    Comments (including the canary) are ignored.  Keys outside the house
    schema are errors.  Use ``build_task_toml(parse_task_toml(b)) == b`` (with
    the same canary) to check that a file is canonical.
    """
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    raw = tomllib.loads(text)
    task = raw.pop("task", None)
    metadata = dict(raw.pop("metadata", {}) or {})
    generator = metadata.pop("generator", None)
    return TaskToml.model_validate(
        {**raw, "task": task, "metadata": metadata, "generator": generator}
    )
