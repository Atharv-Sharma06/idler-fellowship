"""Instance identity and rendering: from (family, version, master seed, index) to bytes.

The identity of an instance is ``(family name, family version, master seed,
index)``.  Everything else follows from it:

* ``instance_seed = derive_seed(master_seed, family, version, index)``;
* the instance name ``<slug>-<index>-<8 hex>``, the hex derived from the seed;
* the split, ``held-out`` or ``public`` (see :func:`_pure.is_held_out`);
* the parameters, from ``DeterministicRNG(instance_seed, "params")``;
* the task, from ``DeterministicRNG(instance_seed, "render")``;
* the negative controls, from a fresh ``DeterministicRNG(instance_seed, "render")``
  (the same stream, so a control can recompute what the task contains).

Together with the :class:`GenerationConfig` (organisation, canary, held-out
fraction) and :data:`_pure.FRAMEWORK_VERSION`, that fixes every byte.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cascadebench.generate import _pure
from cascadebench.generate.family import (
    FamilyError,
    TaskFamily,
    TaskFiles,
    seed_group_of,
    validate_family,
)
from cascadebench.generate.guards import purity_guard
from cascadebench.seeds import DeterministicRNG

__all__ = [
    "CanaryPolicy",
    "GenerationConfig",
    "InstanceIdentity",
    "MasterSeed",
    "RenderedInstance",
    "identify",
    "identity_from_seed",
    "render_identity",
    "render_instance",
]

PARAMS_STREAM = "params"
RENDER_STREAM = "render"
_SEED_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CanaryPolicy(_Strict):
    """The canary line and where it goes (see :func:`_pure.insert_canary` for the placement).

    The default text carries the CascadeBench canary GUID used by
    ``cascadebench.validation``.  Whether to keep it is a decision for the
    project (docs/GENERATION.md, "Decisions still open").
    """

    text: str = _pure.DEFAULT_CANARY_TEXT

    @field_validator("text")
    @classmethod
    def _valid(cls, value: str) -> str:
        try:
            return _pure.validate_canary_text(value)
        except _pure.GenerationError as exc:
            raise ValueError(str(exc)) from exc


class GenerationConfig(_Strict):
    """Settings that apply to every instance of an output root and change its bytes.

    Attributes:
        org: The ``org`` of ``[task].name = "<org>/<instance name>"``.
        canary: The canary policy, or ``None`` for no canary.
        held_out_fraction: Probability that an instance is assigned to the
            held-out split, ``0 <= f < 1``.  Decided per instance from its
            seed, so the held-out count is binomial.
    """

    org: str = Field(default="cascadebench", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    canary: CanaryPolicy | None = Field(default_factory=CanaryPolicy)
    held_out_fraction: float = Field(default=0.0, ge=0.0, lt=1.0, allow_inf_nan=False)


@dataclass(frozen=True)
class MasterSeed:
    """A named master seed.

    Attributes:
        name: A label, recorded in the manifest instead of the value.
        value: The seed itself.
        public: ``True`` records the value in the manifest.  A held-out split
            is only held out if its master seed is *not* public: anyone with
            the value and the (public) family code can regenerate every
            instance.  Secret seeds live in a :class:`~cascadebench.generate.splits.SecretStore`.
    """

    name: str
    value: int
    public: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _SEED_NAME.match(self.name):
            raise _pure.GenerationError(
                f"master seed name must match [a-z0-9][a-z0-9._-]{{0,63}}, got {self.name!r}"
            )
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            raise _pure.GenerationError("master seed value must be an int")
        if not isinstance(self.public, bool):
            raise _pure.GenerationError("MasterSeed.public must be a bool")

    @classmethod
    def new(cls, name: str, *, public: bool = False) -> Self:
        """A fresh 128-bit seed from the operating system's CSPRNG."""
        return cls(name=name, value=secrets.randbits(128), public=public)

    def __repr__(self) -> str:
        shown = str(self.value) if self.public else "<secret>"
        return f"MasterSeed(name={self.name!r}, value={shown}, public={self.public})"


@dataclass(frozen=True)
class InstanceIdentity:
    """Who an instance is; every field follows from (family, version, master seed, index)."""

    family: str
    family_version: str
    slug: str
    master_seed: str
    index: int
    instance_seed: int
    name: str
    split: str


@dataclass(frozen=True)
class RenderedInstance:
    """A fully assembled instance, ready to be written.

    Attributes:
        identity: See :class:`InstanceIdentity`.
        params: The family's parameter model instance.
        params_json: Its JSON dump, as recorded in the manifest.
        files: Final task files (relative path -> FileSpec), sorted.
        controls: Final negative-control files (``<name>.sh`` -> FileSpec).
        tree_digest: ``hash_tree`` digest of the task directory.
        harbor_digest: Harbor's content digest (``sha256:<hex>``).
        controls_digest: ``hash_tree`` digest of the controls directory, or
            ``None`` without controls.
        org: The organisation used in ``[task].name``.
    """

    identity: InstanceIdentity
    params: BaseModel
    params_json: Mapping[str, Any]
    files: Mapping[str, _pure.FileSpec]
    controls: Mapping[str, _pure.FileSpec]
    tree_digest: str
    harbor_digest: str
    controls_digest: str | None
    org: str

    @property
    def name(self) -> str:
        return self.identity.name


def identity_from_seed(
    family: TaskFamily, master_seed_name: str, index: int, seed: int, config: GenerationConfig
) -> InstanceIdentity:
    """The identity of an instance whose seed is already known (the master seed may be secret)."""
    validate_family(family)
    held_out = _pure.is_held_out(seed, config.held_out_fraction)
    return InstanceIdentity(
        family=family.name,
        family_version=family.version,
        slug=family.slug,
        master_seed=master_seed_name,
        index=index,
        instance_seed=seed,
        name=_pure.instance_name(family.slug, index, seed),
        split="held-out" if held_out else "public",
    )


def identify(
    family: TaskFamily, master_seed: MasterSeed, index: int, config: GenerationConfig
) -> InstanceIdentity:
    """Compute an instance's identity without rendering it."""
    validate_family(family)
    seed = _pure.instance_seed(
        master_seed.value, family.name, family.version, index, seed_group_of(family)
    )
    return identity_from_seed(family, master_seed.name, index, seed, config)


def render_instance(
    family: TaskFamily,
    master_seed: MasterSeed,
    index: int,
    config: GenerationConfig,
    *,
    guard: bool = True,
) -> RenderedInstance:
    """Render and assemble one instance in memory.  Nothing is written.

    Args:
        family: The family.
        master_seed: The master seed.
        index: The instance index, ``>= 0``.
        config: Organisation, canary and split settings.
        guard: Run the family's code under :func:`purity_guard` (default).

    Raises:
        FamilyError: if the family returns something unusable.
        PurityViolation: if the family reads the clock, environment, file
            system or network.
        GenerationError: if the task breaks a layout or house rule.
    """
    return render_identity(
        family, identify(family, master_seed, index, config), config, guard=guard
    )


def render_identity(
    family: TaskFamily, identity: InstanceIdentity, config: GenerationConfig, *, guard: bool = True
) -> RenderedInstance:
    """Render the instance ``identity`` describes (see :func:`render_instance`)."""
    if (identity.family, identity.family_version) != (family.name, family.version):
        raise FamilyError(
            f"identity is for {identity.family} {identity.family_version}, family is"
            f" {family.name} {family.version}"
        )
    index = identity.index
    seed = identity.instance_seed
    with purity_guard(guard):
        params = family.sample_params(index, DeterministicRNG(seed, PARAMS_STREAM))
        rendered = family.render(params, DeterministicRNG(seed, RENDER_STREAM))
        controls = family.negative_controls(params, DeterministicRNG(seed, RENDER_STREAM))
    if not isinstance(params, family.params_model):
        raise FamilyError(
            f"sample_params returned {type(params).__name__}, not {family.params_model.__name__}"
        )
    params_json = params.model_dump(mode="json")
    if family.params_model.model_validate(params_json) != params:
        raise FamilyError("the parameters do not survive a JSON round trip; use JSON types")
    if not isinstance(rendered, TaskFiles):
        raise FamilyError(f"render returned {type(rendered).__name__}, not TaskFiles")
    if not isinstance(controls, Mapping):
        raise FamilyError("negative_controls must return a mapping of name to FileSpec")
    files = _pure.assemble_task(
        rendered.spec.to_plain(),
        dict(rendered.files),
        task_name=f"{config.org}/{identity.name}",
        task_version=family.version,
        generator={
            "family": family.name,
            "family_version": family.version,
            "index": index,
            "instance_seed": str(seed),
        },
        canary=config.canary.text if config.canary is not None else None,
        build_context_files=bool(family.build_context_files),
    )
    control_files = _pure.assemble_controls(
        dict(controls), canary=config.canary.text if config.canary is not None else None
    )
    return RenderedInstance(
        identity=identity,
        params=params,
        params_json=MappingProxyType(params_json),
        files=MappingProxyType(files),
        controls=MappingProxyType(control_files),
        tree_digest=_pure.tree_digest(files),
        harbor_digest=_pure.harbor_digest(files),
        controls_digest=_pure.tree_digest(control_files) if control_files else None,
        org=config.org,
    )
