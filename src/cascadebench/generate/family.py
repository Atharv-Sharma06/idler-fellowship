"""The task-family protocol, the registry of families and code hashes.

A *task family* turns ``(params, rng)`` into one task.  The framework gives
each instance its own seed, draws its parameters, renders it, and takes care
of everything else (task.toml identity, .gitignore, canary, normalisation,
writing, digests, manifest).  See docs/GENERATION.md, "Writing a family".

A family implements :class:`TaskFamily`:

``name``
    Identity string, part of every instance seed.  Printable ASCII.
``version``
    Semantic version ``MAJOR.MINOR.PATCH``.  Bump it whenever the output
    for some ``(master seed, index)`` can change; the old version's instances
    stay reproducible only from the old code.
``slug``
    Short prefix of instance names (at most 12 characters, ``[a-z0-9-]``).
``params_model``
    A pydantic model of the family's parameters.  Its JSON dump is recorded
    in the manifest.
``sample_params(index, rng)``
    Draw the parameters of instance ``index``.  The default returns
    ``params_model()``.
``render(params, rng) -> TaskFiles``
    The task: a :class:`~cascadebench.generate.taskconfig.TaskSpec` and the
    files (``instruction.md``, ``tests/...``, ``solution/...``,
    ``environment/Dockerfile``, optionally ``README.md``).
``negative_controls(params, rng)``
    Optional: wrong or partial replacements for ``solution/solve.sh``, keyed
    by a short name.  They are written outside the task directory.
``source_files()``
    The files whose content is hashed into the manifest's generator code hash.
``pure_module``
    Optional dotted name of a standard-library-only module with
    ``sample_params``, ``render`` and ``negative_controls`` working on plain
    dicts.  Families that have one can be checked under other interpreters
    (:func:`cascadebench.generate.verify.check_cross_interpreter`);
    :class:`PureCoreFamily` builds a family around such a module.
``build_context_files``
    ``False`` (the default) forbids files in ``environment/`` other than the
    Dockerfile, which keeps per-task data out of Docker build contexts
    (docs/harbor/tasks.md 4.3).
``seed_group``
    ``1`` (the default): every index has its own instance seed.  A family of
    matched groups (a correction task and its no-correction control at indices
    ``2k`` and ``2k + 1``) sets the group size: indices ``i // seed_group`` share
    one seed, so the members share their dataset and their public/held-out
    split, and ``sample_params`` derives the member's role from
    ``index % seed_group``.

Family code must not read the clock, the environment, the file system or the
network; the framework renders under :func:`~cascadebench.generate.guards.purity_guard`.
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar, Protocol, runtime_checkable

from pydantic import BaseModel

from cascadebench.generate import _pure
from cascadebench.generate.families import BUILTIN_FAMILIES
from cascadebench.generate.taskconfig import TaskSpec
from cascadebench.hashing import sha256_json
from cascadebench.seeds import DeterministicRNG

__all__ = [
    "FamilyBase",
    "FamilyError",
    "PureCoreFamily",
    "TaskFamily",
    "TaskFiles",
    "family_code_hash",
    "framework_code_hash",
    "get_family",
    "known_families",
    "register_family",
    "seed_group_of",
    "validate_family",
]

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]  # src/cascadebench


class FamilyError(_pure.GenerationError):
    """A family is malformed or returned something the framework cannot use."""


@dataclass(frozen=True)
class TaskFiles:
    """What :meth:`TaskFamily.render` returns.

    Attributes:
        spec: The family's part of task.toml.
        files: Relative POSIX path to :class:`~cascadebench.generate._pure.FileSpec`
            (bytes and executable flag).  ``task.toml`` and ``.gitignore`` are
            added by the framework and must not be included.
    """

    spec: TaskSpec
    files: Mapping[str, _pure.FileSpec] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.spec, TaskSpec):
            raise FamilyError(f"TaskFiles.spec must be a TaskSpec, not {type(self.spec).__name__}")
        if not isinstance(self.files, Mapping):
            raise FamilyError("TaskFiles.files must be a mapping")
        for path, spec in self.files.items():
            if not isinstance(path, str) or not isinstance(spec, _pure.FileSpec):
                raise FamilyError(f"TaskFiles.files[{path!r}] must map a str to a FileSpec")
        object.__setattr__(
            self, "files", MappingProxyType({p: self.files[p] for p in sorted(self.files)})
        )


@runtime_checkable
class TaskFamily(Protocol):
    """The interface every task family implements (see the module docstring)."""

    name: str
    version: str
    slug: str
    params_model: type[BaseModel]
    pure_module: str | None
    build_context_files: bool
    #: Instances ``index // seed_group`` share one instance seed (default 1: no sharing).
    seed_group: int

    def sample_params(self, index: int, rng: DeterministicRNG) -> BaseModel: ...

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles: ...

    def negative_controls(
        self, params: BaseModel, rng: DeterministicRNG
    ) -> Mapping[str, _pure.FileSpec]: ...

    def source_files(self) -> Sequence[Path]: ...


class FamilyBase:
    """Convenience base class with the protocol's defaults."""

    name: ClassVar[str]
    version: ClassVar[str]
    slug: ClassVar[str]
    params_model: ClassVar[type[BaseModel]]
    pure_module: ClassVar[str | None] = None
    build_context_files: ClassVar[bool] = False
    #: ``index // seed_group`` selects the instance seed.  A family of matched groups (a
    #: task and its control) sets this to the group size so the members share one dataset
    #: and one split; ``sample_params`` then derives the member's role from
    #: ``index % seed_group`` (see :func:`cascadebench.generate._pure.instance_seed`).
    seed_group: ClassVar[int] = 1

    def sample_params(self, index: int, rng: DeterministicRNG) -> BaseModel:
        """Default: every instance uses the parameter model's defaults."""
        return self.params_model()

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles:
        raise NotImplementedError

    def negative_controls(
        self, params: BaseModel, rng: DeterministicRNG
    ) -> Mapping[str, _pure.FileSpec]:
        """Default: no negative controls."""
        return {}

    def source_files(self) -> Sequence[Path]:
        """Default: the file that defines the family's class."""
        return (Path(inspect.getfile(type(self))).resolve(),)


class PureCoreFamily(FamilyBase):
    """A family whose logic lives in a standard-library-only module.

    ``pure_module`` must define three functions on plain JSON-like data:

    * ``sample_params(index, rng) -> dict``: must equal
      ``params_model.model_validate(d).model_dump(mode="json")``;
    * ``render(params: dict, rng) -> {"spec": dict, "files": {path: (bytes, executable)}}``;
    * ``negative_controls(params: dict, rng) -> {name: bytes}``.

    This class validates their results with pydantic; the cross-interpreter
    check runs the module itself under other Python versions.
    """

    def _core(self) -> Any:
        if not self.pure_module:
            raise FamilyError(f"{type(self).__name__} sets no pure_module")
        return importlib.import_module(self.pure_module)

    def sample_params(self, index: int, rng: DeterministicRNG) -> BaseModel:
        raw = self._core().sample_params(index, rng)
        params = self.params_model.model_validate(raw)
        if params.model_dump(mode="json") != raw:
            raise FamilyError(
                f"{self.pure_module}.sample_params returned non-canonical parameters {raw!r};"
                " return exactly the model's JSON dump"
            )
        return params

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles:
        out = self._core().render(params.model_dump(mode="json"), rng)
        files = {
            path: _pure.FileSpec(content, executable=executable)
            for path, (content, executable) in out["files"].items()
        }
        return TaskFiles(spec=TaskSpec.model_validate(out["spec"]), files=files)

    def negative_controls(
        self, params: BaseModel, rng: DeterministicRNG
    ) -> Mapping[str, _pure.FileSpec]:
        raw = self._core().negative_controls(params.model_dump(mode="json"), rng)
        return {name: _pure.FileSpec(content, executable=True) for name, content in raw.items()}

    def source_files(self) -> Sequence[Path]:
        own = Path(inspect.getfile(type(self))).resolve()
        core = Path(inspect.getfile(self._core())).resolve()
        return (own, core) if core != own else (own,)


def validate_family(family: object) -> TaskFamily:
    """Check the static attributes of a family and return it.

    Raises:
        FamilyError: if an attribute is missing or invalid.
    """
    for attribute in ("name", "version", "slug", "params_model", "render", "source_files"):
        if not hasattr(family, attribute):
            raise FamilyError(f"{type(family).__name__} has no attribute {attribute!r}")
    try:
        _pure.validate_family_name(family.name)  # type: ignore[attr-defined]
        _pure.validate_version(family.version)  # type: ignore[attr-defined]
        _pure.validate_slug(family.slug)  # type: ignore[attr-defined]
    except _pure.GenerationError as exc:
        raise FamilyError(f"{type(family).__name__}: {exc}") from exc
    model = family.params_model  # type: ignore[attr-defined]
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise FamilyError(f"{type(family).__name__}.params_model must be a pydantic model class")
    for attribute, default in (("pure_module", None), ("build_context_files", False)):
        if not hasattr(family, attribute):
            raise FamilyError(f"{type(family).__name__} has no attribute {attribute!r}"
                              f" (FamilyBase provides the default {default!r})")  # fmt: skip
    seed_group_of(family)  # raises FamilyError when present and invalid
    return family  # type: ignore[return-value]


def seed_group_of(family: object) -> int:
    """The family's ``seed_group`` (1 when it does not define one), validated.

    Raises:
        FamilyError: if the attribute is not an int >= 1.
    """
    try:
        return _pure.require_seed_group(getattr(family, "seed_group", 1))
    except _pure.GenerationError as exc:
        raise FamilyError(f"{type(family).__name__}: {exc}") from exc


def _hash_files(paths: Sequence[Path]) -> str:
    records = []
    for path in sorted({Path(p).resolve() for p in paths}):
        try:
            shown = path.relative_to(_PACKAGE_ROOT).as_posix()
        except ValueError:
            shown = path.name
        records.append({"path": shown, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return sha256_json(records)


def family_code_hash(family: TaskFamily) -> str:
    """SHA-256 over the family's source files (paths relative to the package, contents).

    Informational: any edit, even to a comment, changes it.  The family
    version is the contract for output changes; :func:`verify_manifest`
    reports a changed code hash with unchanged outputs as a warning only.
    """
    return _hash_files(list(family.source_files()))


def framework_code_hash() -> str:
    """SHA-256 over the framework's own source (``generate/*.py``, ``seeds.py``, ``hashing.py``)."""
    here = Path(__file__).resolve().parent
    files = [p for p in here.glob("*.py")]
    files += [_PACKAGE_ROOT / "seeds.py", _PACKAGE_ROOT / "hashing.py"]
    return _hash_files(files)


_REGISTERED: dict[str, Callable[[], TaskFamily]] = {}


def register_family(factory: Callable[[], TaskFamily], *, name: str | None = None) -> None:
    """Make a family available to :func:`get_family` (and so to ``verify_manifest``).

    Args:
        factory: A family class or any callable returning a family instance.
        name: The family name; read from ``factory.name`` when omitted.
    """
    key = name if name is not None else getattr(factory, "name", None)
    if not isinstance(key, str):
        raise FamilyError("register_family() needs the family's name")
    _REGISTERED[key] = factory


def known_families() -> list[str]:
    """Names of the built-in and registered families."""
    return sorted(set(BUILTIN_FAMILIES) | set(_REGISTERED))


def _load(reference: str) -> TaskFamily:
    module_name, _, attribute = reference.partition(":")
    factory = getattr(importlib.import_module(module_name), attribute)
    return validate_family(factory())


def get_family(name_or_slug: str) -> TaskFamily:
    """Return a family instance by its name or its slug.

    Raises:
        FamilyError: if no built-in or registered family matches.
    """
    if name_or_slug in _REGISTERED:
        return validate_family(_REGISTERED[name_or_slug]())
    if name_or_slug in BUILTIN_FAMILIES:
        return _load(BUILTIN_FAMILIES[name_or_slug])
    for name in known_families():
        family = get_family(name)
        if family.slug == name_or_slug:
            return family
    raise FamilyError(f"unknown family {name_or_slug!r}; known: {known_families()}")
