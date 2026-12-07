"""Layered, validated settings for the harness.

Every tunable number lives here, in one typed object, so that nothing is
hardcoded elsewhere and every run can record exactly which settings it used.

Layers
------
:func:`load_settings` merges five layers, later ones winning key by key:

1. the built-in defaults declared on the models in this module;
2. ``configs/default.toml`` (committed; mirrors the built-in defaults);
3. ``configs/local.toml`` (optional, machine-local, not committed);
4. environment variables named ``CASCADEBENCH__SECTION__KEY``, for example
   ``CASCADEBENCH__CONCURRENCY__TRIALS=8``;
5. explicit overrides passed by the caller.

Guarantees
----------
* **Typos are errors.**  An unknown section or key in a file, an environment
  variable or an override raises :class:`ConfigError`, which names the source
  and suggests the nearest valid key.
* **Types are exact.**  Values from files and overrides are validated strictly:
  ``trials = "4"`` or ``trials = 4.0`` is an error, not a silent conversion.
  Environment variables are text, so they are parsed according to the type of
  the field they set.
* **Settings are immutable** once loaded.
* **Paths are absolute.**  The entries of ``settings.paths`` are resolved
  against the repository root unless they are already absolute (``~`` is
  expanded), purely lexically: nothing is created and symlinks are not
  followed.
* **The fingerprint ignores where things are stored.**
  :func:`settings_fingerprint` hashes the resolved settings without the
  machine-local parts (``root`` and the whole ``paths`` section), so the same
  experimental settings have the same fingerprint on every machine.

The repository root is taken from the ``root`` argument, else from the
``CASCADEBENCH_ROOT`` environment variable (set by ``scripts/env.sh``), else
found by walking up from this file and then from the working directory.
"""

from __future__ import annotations

import difflib
import os
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = [
    "CONFIG_DIRNAME",
    "DEFAULT_CONFIG_NAME",
    "ENV_PREFIX",
    "LOCAL_CONFIG_NAME",
    "ROOT_ENV_VAR",
    "BudgetSettings",
    "ConcurrencySettings",
    "ConfigError",
    "LimitsSettings",
    "LoggingSettings",
    "PathsSettings",
    "Settings",
    "find_repo_root",
    "fingerprint_payload",
    "load_settings",
    "overrides_from_strings",
    "settings_fingerprint",
]

#: Prefix of the environment variables that override settings.
ENV_PREFIX: Final = "CASCADEBENCH__"
#: Environment variable that names the repository root.
ROOT_ENV_VAR: Final = "CASCADEBENCH_ROOT"
#: Directory, relative to the repository root, that holds the configuration files.
CONFIG_DIRNAME: Final = "configs"
#: The committed configuration file.
DEFAULT_CONFIG_NAME: Final = "default.toml"
#: The optional machine-local configuration file.
LOCAL_CONFIG_NAME: Final = "local.toml"


class ConfigError(ValueError):
    """The configuration is invalid.

    Attributes:
        source: Where the problem was found (a file, the environment, ...).
        problems: One message per problem.
    """

    def __init__(self, source: str, problems: Sequence[str]) -> None:
        self.source = source
        self.problems = tuple(problems)
        details = "".join(f"\n  - {problem}" for problem in self.problems)
        super().__init__(f"invalid configuration in {source}:{details}")

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (self.source, self.problems))


# --------------------------------------------------------------------------- the settings model


def _reject_empty_path(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        raise ValueError("a path must not be empty")
    return value


# A path may be given as text or as a Path (the one deliberate exception to strict typing,
# because TOML and the environment have no path type); nothing else is converted.
PathValue = Annotated[Path, BeforeValidator(_reject_empty_path), Field(strict=False)]


class _Section(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ConcurrencySettings(_Section):
    """How many things run at once."""

    trials: int = Field(default=4, ge=1, description="Benchmark trials run concurrently.")
    dev_agents: int = Field(default=4, ge=1, description="Development agents run concurrently.")
    test_workers: int = Field(default=4, ge=1, description="Parallel test workers (pytest -n).")


class LimitsSettings(_Section):
    """Resource and time limits applied to each trial."""

    cpus: float = Field(default=2.0, gt=0, allow_inf_nan=False, description="CPU cores per trial.")
    memory_mb: int = Field(default=4096, ge=1, description="Memory per trial, in MiB.")
    storage_mb: int = Field(default=10240, ge=1, description="Disk space per trial, in MiB.")
    agent_timeout_sec: float = Field(
        default=1800.0, gt=0, allow_inf_nan=False, description="Time allowed for the agent to run."
    )
    agent_setup_timeout_sec: float = Field(
        default=360.0, gt=0, allow_inf_nan=False, description="Time allowed for agent setup."
    )
    verifier_timeout_sec: float = Field(
        default=600.0, gt=0, allow_inf_nan=False, description="Time allowed for the verifier."
    )
    build_timeout_sec: float = Field(
        default=600.0,
        gt=0,
        allow_inf_nan=False,
        description="Time allowed for building the environment image.",
    )


class PathsSettings(_Section):
    """Where the harness reads and writes; relative entries are resolved against the root."""

    jobs: PathValue = Field(default=Path("jobs"), description="Raw job and trial directories.")
    results: PathValue = Field(default=Path("results"), description="Aggregated results.")
    generated_tasks: PathValue = Field(
        default=Path("generated"), description="Generated benchmark tasks."
    )
    cache: PathValue = Field(default=Path(".cache"), description="Regenerable caches.")


class BudgetSettings(_Section):
    """Spending limits for paid model APIs.

    The two settings are stored as floats (TOML has no decimal type).  Code
    that does money arithmetic should use the ``*_decimal`` properties, which
    give exactly the decimal numbers that were written in the configuration.
    """

    total_usd: float = Field(
        default=200.0, ge=0, allow_inf_nan=False, description="Total budget, in US dollars."
    )
    safety_margin: float = Field(
        default=0.10,
        ge=0,
        lt=1,
        allow_inf_nan=False,
        description="Fraction of the total budget that is held back and never spent.",
    )

    @property
    def total_usd_decimal(self) -> Decimal:
        """``total_usd`` as the decimal number that was written (``200.0`` -> ``Decimal("200.0")``)."""
        return Decimal(repr(self.total_usd))

    @property
    def safety_margin_decimal(self) -> Decimal:
        """``safety_margin`` as the decimal number that was written (``0.1`` -> ``Decimal("0.1")``)."""
        return Decimal(repr(self.safety_margin))

    @property
    def spendable_usd_decimal(self) -> Decimal:
        """The budget minus the safety margin, exactly: ``total * (1 - safety_margin)``."""
        return self.total_usd_decimal * (1 - self.safety_margin_decimal)

    @property
    def spendable_usd(self) -> float:
        """The budget minus the safety margin as a float; see ``spendable_usd_decimal``."""
        return float(self.spendable_usd_decimal)


class LoggingSettings(_Section):
    """Logging behaviour."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO", description="Minimum level of console log messages."
    )
    events_filename: str = Field(
        default="events.jsonl",
        min_length=1,
        pattern=r"^[^/\\]+$",
        description="File name of the structured event log inside a run directory.",
    )
    fsync: bool = Field(default=False, description="Flush every event to stable storage.")


class _Schema(_Section):
    """The keys that configuration files, environment variables and overrides may set."""

    concurrency: ConcurrencySettings = Field(default_factory=ConcurrencySettings)
    limits: LimitsSettings = Field(default_factory=LimitsSettings)
    paths: PathsSettings = Field(default_factory=PathsSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)


_SECTIONS: Final[dict[str, type[_Section]]] = {
    "concurrency": ConcurrencySettings,
    "limits": LimitsSettings,
    "paths": PathsSettings,
    "budget": BudgetSettings,
    "logging": LoggingSettings,
}
_MACHINE_LOCAL: Final = frozenset({"root", "paths"})


def _resolve_under(root: Path, path: Path) -> Path:
    try:
        expanded = path.expanduser()
    except RuntimeError as exc:
        raise ValueError(f"cannot expand the home directory in path {str(path)!r}: {exc}") from exc
    combined = expanded if expanded.is_absolute() else root / expanded
    return Path(os.path.normpath(combined))


class Settings(_Schema):
    """The resolved settings of one run.

    Sections: ``concurrency``, ``limits``, ``paths``, ``budget`` and
    ``logging``, plus ``root`` (the repository root).  Instances are immutable,
    and every entry of ``paths`` is an absolute path however the instance was
    created.  Use :func:`load_settings` to build one from the configuration
    layers.
    """

    root: PathValue = Field(description="Absolute path of the repository root (machine-local).")

    @model_validator(mode="after")
    def _make_paths_absolute(self) -> Self:
        if not self.root.is_absolute():
            raise ValueError(f"root must be an absolute path, got {str(self.root)!r}")
        resolved = {
            name: _resolve_under(self.root, getattr(self.paths, name))
            for name in PathsSettings.model_fields
        }
        # The model is frozen; this runs during construction, before the instance escapes.
        object.__setattr__(self, "paths", PathsSettings(**resolved))
        return self


# --------------------------------------------------------------------------- fingerprint


def fingerprint_payload(settings: Settings) -> dict[str, Any]:
    """Return exactly the data that :func:`settings_fingerprint` hashes.

    This is the resolved settings without the machine-local parts (``root`` and
    ``paths``).  Store it next to the fingerprint so that two runs with
    different fingerprints can be compared key by key.
    """
    if not isinstance(settings, Settings):
        raise TypeError(f"expected Settings, not {type(settings).__name__}")
    return settings.model_dump(mode="python", exclude=set(_MACHINE_LOCAL))


def settings_fingerprint(settings: Settings) -> str:
    """Return the SHA-256 of the canonical JSON of the resolved settings.

    Machine-local paths (``root`` and the ``paths`` section) are excluded, so
    the fingerprint identifies the experimental settings, not the machine or
    the directory they were run in.  Two settings objects have the same
    fingerprint exactly when all other values are equal.
    """
    return sha256_bytes(canonical_json(fingerprint_payload(settings)))


# --------------------------------------------------------------------------- layers


def _suggest(name: str, candidates: Iterable[str]) -> str:
    close = difflib.get_close_matches(name, list(candidates), n=1)
    return f" (did you mean {close[0]!r}?)" if close else ""


def _shape_problems(data: Mapping[str, Any], labels: Mapping[tuple[str, str], str]) -> list[str]:
    """Return a message for every unknown section, unknown key or malformed section."""
    problems: list[str] = []
    for section, body in data.items():
        if section not in _SECTIONS:
            problems.append(f"unknown section {section!r}{_suggest(str(section), _SECTIONS)}")
            continue
        if not isinstance(body, Mapping):
            problems.append(f"{section}: expected a table of settings, got {type(body).__name__}")
            continue
        known = _SECTIONS[section].model_fields
        for key in body:
            if key not in known:
                label = labels.get((section, key), f"{section}.{key}")
                problems.append(f"{label}: unknown key{_suggest(str(key), known)}")
    return problems


def _validation_problems(
    error: ValidationError, labels: Mapping[tuple[str, str], str]
) -> list[str]:
    problems: list[str] = []
    for detail in error.errors():
        location = tuple(str(part) for part in detail["loc"])
        label = ".".join(location) or "settings"
        if len(location) == 2:
            label = labels.get((location[0], location[1]), label)
        problems.append(f"{label}: {detail['msg']} (got {detail.get('input')!r})")
    return problems


def _typed_layer(
    data: Mapping[str, Any],
    source: str,
    *,
    strings: bool = False,
    labels: Mapping[tuple[str, str], str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate one layer on its own and return the keys it sets, with typed values."""
    names = labels or {}
    problems = _shape_problems(data, names)
    if problems:
        raise ConfigError(source, problems)
    try:
        model = _Schema.model_validate_strings(data) if strings else _Schema.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(source, _validation_problems(exc, names)) from exc
    return {
        section: {key: getattr(getattr(model, section), key) for key in body}
        for section, body in data.items()
    }


def _file_layer(path: Path) -> dict[str, dict[str, Any]]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(str(path), [f"not valid TOML: {exc}"]) from exc
    return _typed_layer(data, str(path))


def _env_layer(environ: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    raw: dict[str, dict[str, str]] = {}
    labels: dict[tuple[str, str], str] = {}
    problems: list[str] = []
    for name in sorted(environ):
        if not name.startswith(ENV_PREFIX):
            continue
        parts = name[len(ENV_PREFIX) :].split("__")
        if len(parts) != 2 or not all(parts):
            problems.append(f"{name}: expected the form {ENV_PREFIX}SECTION__KEY")
            continue
        section, key = parts[0].lower(), parts[1].lower()
        if (section, key) in labels:
            problems.append(f"{name}: sets the same key as {labels[(section, key)]}")
            continue
        labels[(section, key)] = name
        raw.setdefault(section, {})[key] = environ[name]
    if problems:
        raise ConfigError("environment variables", problems)
    return _typed_layer(raw, "environment variables", strings=True, labels=labels)


def _override_layer(overrides: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    if not isinstance(overrides, Mapping):
        raise TypeError(f"overrides must be a mapping, not {type(overrides).__name__}")
    nested: dict[str, dict[str, Any]] = {}
    problems: list[str] = []

    def put(section: str, key: str, value: Any) -> None:
        body = nested.setdefault(section, {})
        if key in body:
            problems.append(f"{section}.{key}: given more than once")
        body[key] = value

    for name, value in overrides.items():
        if not isinstance(name, str):
            problems.append(f"{name!r}: override keys must be strings")
        elif "." in name:
            section, _, key = name.partition(".")
            if not section or not key or "." in key:
                problems.append(f"{name!r}: expected the form 'section.key'")
            else:
                put(section, key, value)
        elif isinstance(value, Mapping):
            nested.setdefault(name, {})
            for key, item in value.items():
                put(name, key, item)
        else:
            problems.append(
                f"{name!r}: expected a table of settings or the dotted form 'section.key'"
            )
    if problems:
        raise ConfigError("overrides", problems)
    return _typed_layer(nested, "overrides")


def overrides_from_strings(assignments: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Parse ``"section.key=value"`` strings into typed overrides for :func:`load_settings`.

    The text after ``=`` is parsed according to the type of the setting, exactly
    like an environment variable: ``"concurrency.trials=8"`` gives the integer
    8 and ``"logging.fsync=true"`` the boolean ``True``.

    Raises:
        ConfigError: For a malformed assignment, an unknown key or a value that
            cannot be parsed as the setting's type.
    """
    if isinstance(assignments, str):
        raise TypeError("pass a list of 'section.key=value' strings, not a single string")
    raw: dict[str, dict[str, str]] = {}
    labels: dict[tuple[str, str], str] = {}
    problems: list[str] = []
    for item in assignments:
        name, equals, value = item.partition("=")
        section, dot, key = name.strip().partition(".")
        if not equals or not dot or not section or not key or "." in key:
            problems.append(f"{item!r}: expected the form 'section.key=value'")
            continue
        if (section, key) in labels:
            problems.append(f"{item!r}: sets the same key as {labels[(section, key)]!r}")
            continue
        labels[(section, key)] = f"{section}.{key}"
        raw.setdefault(section, {})[key] = value
    if problems:
        raise ConfigError("override strings", problems)
    return _typed_layer(raw, "override strings", strings=True, labels=labels)


# --------------------------------------------------------------------------- loading


def _is_repo_root(candidate: Path) -> bool:
    return (candidate / "pyproject.toml").is_file() and (candidate / CONFIG_DIRNAME).is_dir()


def find_repo_root(
    root: str | os.PathLike[str] | None = None, *, env: Mapping[str, str] | None = None
) -> Path:
    """Return the absolute path of the repository root.

    Order: the ``root`` argument; the ``CASCADEBENCH_ROOT`` environment
    variable; the nearest directory above this file, then above the working
    directory, that contains ``pyproject.toml`` and ``configs/``.

    Raises:
        ConfigError: If the given root is not a directory or none can be found.
    """
    environ = os.environ if env is None else env
    explicit = root if root is not None else environ.get(ROOT_ENV_VAR) or None
    if explicit is not None:
        source = "the root argument" if root is not None else ROOT_ENV_VAR
        if not os.fspath(explicit):
            raise ConfigError(source, ["the repository root must not be an empty path"])
        chosen = Path(explicit).expanduser()
        if not chosen.is_dir():
            raise ConfigError(source, [f"{str(chosen)!r} is not a directory"])
        return chosen.resolve()
    for start in (Path(__file__).resolve().parent, Path.cwd()):
        for candidate in (start, *start.parents):
            if _is_repo_root(candidate):
                return candidate
    raise ConfigError(
        "repository root discovery",
        [f"no repository root found; set {ROOT_ENV_VAR} or pass root= to load_settings()"],
    )


def load_settings(
    overrides: Mapping[str, Any] | None = None,
    *,
    root: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    """Build the :class:`Settings` from all configuration layers.

    Precedence, lowest to highest: built-in defaults, ``configs/default.toml``,
    ``configs/local.toml`` (if present), ``CASCADEBENCH__SECTION__KEY``
    environment variables, ``overrides``.  A missing ``default.toml`` is not an
    error, because the built-in defaults are complete.

    Args:
        overrides: Values that beat every other layer, either nested
            (``{"concurrency": {"trials": 2}}``) or dotted
            (``{"concurrency.trials": 2}``).  Values must have the exact type
            of the setting; use :func:`overrides_from_strings` for text.
        root: Repository root; see :func:`find_repo_root` for the default.
        env: Environment to read instead of ``os.environ`` (for tests).

    Raises:
        ConfigError: For an unknown key, a value of the wrong type or range,
            malformed TOML, or a missing repository root.  The message names
            the layer at fault.
    """
    environ = os.environ if env is None else env
    root_path = find_repo_root(root, env=environ)
    merged: dict[str, dict[str, Any]] = {}
    layers: list[dict[str, dict[str, Any]]] = []
    for name in (DEFAULT_CONFIG_NAME, LOCAL_CONFIG_NAME):
        config_file = root_path / CONFIG_DIRNAME / name
        if config_file.is_file():
            layers.append(_file_layer(config_file))
    layers.append(_env_layer(environ))
    if overrides is not None:
        layers.append(_override_layer(overrides))
    for layer in layers:
        for section, body in layer.items():
            merged.setdefault(section, {}).update(body)
    try:
        return Settings.model_validate({**merged, "root": root_path})
    except ValidationError as exc:
        raise ConfigError("the merged settings", _validation_problems(exc, {})) from exc
