"""The benchmark card: a strict, machine-readable declaration of the benchmark as a whole.

``configs/benchmark/cascadebench.toml`` declares what the benchmark is made of (its families and
their versions), how it is split and protected from contamination, how it is versioned, in which
environment it runs and under which protocol agents are evaluated.  Four benchmark gates compare the
declaration with the files that are the evidence (B06 to B09, ``gates_card.py``): a declaration alone
proves nothing, and a gate that only read it would pass whatever it said.

The schema is strict.  Every key is required, an unknown key is an error, a value of the wrong type
is an error, and a path must be relative to the repository root, free of ``..`` and (``load_card``
with a root, or ``missing_paths`` per section) must exist.  The card is public: it never holds a
secret, a seed or an answer.  It says where a secret lives, never what it is, and the loader refuses
a long number or a long hexadecimal run anywhere in it.

Nothing here judges the declaration.  This module reads and validates it; ``gates_card.py`` decides
what is consistent with the repository.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Final, Literal, NamedTuple

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

__all__ = [
    "CARD_FORMAT",
    "DEFAULT_CARD_PATH",
    "BenchmarkCard",
    "CardError",
    "CardPath",
    "card_digest",
    "card_paths",
    "load_card",
    "missing_paths",
    "parse_card",
    "read_card",
]

#: The format tag every card starts with (``format = "..."``); it names the schema version.
CARD_FORMAT: Final = "cascadebench.benchmark-card/1"
#: Where the card lives, relative to the repository root.
DEFAULT_CARD_PATH: Final = "configs/benchmark/cascadebench.toml"

#: A string that looks like a secret seed (a 128-bit seed has 39 digits, an instance seed 19 to 20)
#: or a key (32 or more hexadecimal digits in a row).  A public seed such as 20261209 is shorter.
_SECRET_LIKE: Final = re.compile(r"\d{20,}|[0-9a-fA-F]{32,}")
_KEY_SEGMENT: Final = r"[A-Za-z_][A-Za-z0-9_-]*(?:\[\])?"
_KEY: Final = re.compile(rf"^{_KEY_SEGMENT}(?:\.{_KEY_SEGMENT})*$")
_SEMVER: Final = r"^\d+\.\d+\.\d+$"
_GUID: Final = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_DECISION_ID: Final = r"^[A-Z]-\d+$"


class CardError(ValueError):
    """A card is missing, unreadable or does not follow the schema.

    ``problems`` lists every problem found (the file is checked completely, not up to the first
    error), so one run shows everything to fix.
    """

    def __init__(self, source: str, problems: Iterable[str]) -> None:
        self.source = source
        self.problems = list(problems)
        super().__init__(f"{source}: " + "; ".join(self.problems))


def _relative_posix(value: str) -> str:
    """A repository-relative path in POSIX form: no ``..``, no absolute or drive path."""
    if not value or value != value.strip():
        raise ValueError("a path must not be empty or padded with blanks")
    if "\\" in value or ":" in value or any(ord(char) < 32 for char in value):
        raise ValueError(f"{value!r} is not a plain POSIX path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value == ".":
        raise ValueError(f"{value!r} must be relative to the repository root, normalised, no '..'")
    return value


RepoPath = Annotated[str, AfterValidator(_relative_posix)]
SemVer = Annotated[str, Field(pattern=_SEMVER)]


def _text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


Text = Annotated[str, Field(min_length=1, max_length=4000), AfterValidator(_text)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, populate_by_name=False)


class BenchmarkInfo(_Strict):
    """What the benchmark is called, its own version and whether it has been released."""

    name: Text
    version: SemVer
    state: Literal["unreleased", "released"]
    purpose: Text


class FamilyDecl(_Strict):
    """One task family of the benchmark.

    ``status`` says how strictly the gates hold the declaration: a ``calibration`` or ``frozen``
    family must agree in every version it is recorded in (code, manifest, task, golden pin,
    changelog), a ``draft`` family only warns (it is under construction and not yet part of any
    claim)."""

    name: Text
    version: SemVer
    status: Literal["calibration", "frozen", "draft"]
    role: Text
    golden_pin: RepoPath
    design_document: RepoPath


class SplitDecl(_Strict):
    """How the benchmark is split into public and held-out instances."""

    policy: Literal["public-seeds-only", "held-out"]
    held_out_fraction: float = Field(ge=0.0, lt=1.0, allow_inf_nan=False)
    reason: Text
    decision_document: RepoPath
    decision_id: str = Field(pattern=_DECISION_ID)
    commitment: Text
    secret_seed_custody: Text
    refresh_policy: Text

    @model_validator(mode="after")
    def _fraction_matches_policy(self) -> SplitDecl:
        if self.policy == "public-seeds-only" and self.held_out_fraction != 0.0:
            raise ValueError("policy public-seeds-only needs held_out_fraction = 0.0")
        if self.policy == "held-out" and self.held_out_fraction <= 0.0:
            raise ValueError("policy held-out needs a held_out_fraction above 0")
        return self


class ContaminationDecl(_Strict):
    """The canary, the documents that explain the contamination plan, what is and is not public."""

    canary_text: Text
    canary_guid: str = Field(pattern=_GUID)
    documents: list[RepoPath] = Field(min_length=1)
    published: Text
    withheld: Text
    never_committed: list[Text] = Field(min_length=1)

    @field_validator("never_committed")
    @classmethod
    def _patterns(cls, value: list[str]) -> list[str]:
        for item in value:
            if item.startswith("/") or ".." in item.split("/") or "\\" in item:
                raise ValueError(f"{item!r}: a repository-relative path prefix or glob, no '..'")
        return value


class VersioningDecl(_Strict):
    """Where versions are recorded and which change bumps which version."""

    changelog: RepoPath
    framework_version: SemVer
    framework_golden_pin: RepoPath
    results_glob: Text
    bump_family: Text
    bump_framework: Text
    bump_benchmark: Text


class EnvironmentDecl(_Strict):
    """The pinned environment and the record that monitors its drift."""

    lockfile: RepoPath
    pyproject: RepoPath
    harbor_version: SemVer
    fingerprint: RepoPath
    drift_command: Text
    drift_policy: Text


class FixedSetting(_Strict):
    """One setting the standard run protocol fixes, and where the files must show it.

    ``source`` names the file (or, for ``tasks``, every task of the set under test) and ``key`` the
    TOML path in it (``conditions[].agent``: in every element of the table array).  ``expect`` is
    ``value`` (present and concrete), ``slot`` (present, a placeholder to fill before a run is
    allowed), ``absent`` (the file must not hard-code it) or ``framework-overlay`` (``key`` is a
    task file that must be the generation framework's isolation overlay, byte for byte).
    """

    setting: Text
    source: Literal["experiment_template", "preregistration_template", "settings", "tasks"]
    key: Text
    expect: Literal["value", "slot", "absent", "framework-overlay"]

    @model_validator(mode="after")
    def _key_fits_the_expectation(self) -> FixedSetting:
        if self.expect == "framework-overlay":
            if self.source != "tasks":
                raise ValueError("framework-overlay applies to source = tasks")
            _relative_posix(self.key)
        elif not _KEY.match(self.key):
            raise ValueError(f"{self.key!r} is not a dotted TOML key (a[] means every element)")
        if self.source == "tasks" and self.expect == "slot":
            raise ValueError("a task of the set under test has no slots")
        if self.source == "tasks" and "[" in self.key:
            raise ValueError("a key into task.toml is a plain dotted path (no [])")
        return self


class ProtocolDecl(_Strict):
    """The standard run protocol: the files that ship it and the settings it must fix."""

    experiment_template: RepoPath
    preregistration_template: RepoPath
    runbook: RepoPath
    analysis_command: str = Field(pattern=r"^cb [a-z][a-z-]*$")
    error_policy_document: RepoPath
    isolation_document: RepoPath
    settings_file: RepoPath
    fixed: list[FixedSetting] = Field(min_length=1)


class BenchmarkCard(_Strict):
    """The whole declaration; see the module docstring."""

    format: Literal["cascadebench.benchmark-card/1"]
    benchmark: BenchmarkInfo
    families: list[FamilyDecl] = Field(min_length=1)
    split: SplitDecl
    contamination: ContaminationDecl
    versioning: VersioningDecl
    environment: EnvironmentDecl
    protocol: ProtocolDecl

    @model_validator(mode="after")
    def _consistent(self) -> BenchmarkCard:
        names = [family.name for family in self.families]
        if len(set(names)) != len(names):
            raise ValueError("a family is declared twice")
        if all(family.status == "draft" for family in self.families):
            raise ValueError("the benchmark needs at least one calibration or frozen family")
        rows = [(f.setting, f.source, f.key) for f in self.protocol.fixed]
        if len(set(rows)) != len(rows):
            raise ValueError("a protocol setting is listed twice for the same source and key")
        return self

    def family(self, name: str) -> FamilyDecl | None:
        """The declaration of family ``name``, or None."""
        for family in self.families:
            if family.name == name:
                return family
        return None


class CardPath(NamedTuple):
    """A repository path the card names, with the section that owns it.

    ``soft`` marks a path of a draft family: a draft is under construction, so a file of it that is
    not there (yet, or any more) must not fail a gate for every set; the gate that judges the draft
    reports it as a warning when a task of the draft is in the set.
    """

    section: str
    field: str
    path: str
    soft: bool = False


def card_paths(card: BenchmarkCard) -> list[CardPath]:
    """Every repository path the card names, by section (the paths a gate may read)."""
    found: list[CardPath] = []
    for family in card.families:
        draft = family.status == "draft"
        found += [
            CardPath("families", f"{family.name}.golden_pin", family.golden_pin, draft),
            CardPath("families", f"{family.name}.design_document", family.design_document, draft),
        ]
    found.append(CardPath("split", "decision_document", card.split.decision_document))
    found += [CardPath("contamination", "documents", p) for p in card.contamination.documents]
    found += [
        CardPath("versioning", "changelog", card.versioning.changelog),
        CardPath("versioning", "framework_golden_pin", card.versioning.framework_golden_pin),
    ]
    env = card.environment
    found += [
        CardPath("environment", "lockfile", env.lockfile),
        CardPath("environment", "pyproject", env.pyproject),
        CardPath("environment", "fingerprint", env.fingerprint),
    ]
    proto = card.protocol
    found += [
        CardPath("protocol", "experiment_template", proto.experiment_template),
        CardPath("protocol", "preregistration_template", proto.preregistration_template),
        CardPath("protocol", "runbook", proto.runbook),
        CardPath("protocol", "error_policy_document", proto.error_policy_document),
        CardPath("protocol", "isolation_document", proto.isolation_document),
        CardPath("protocol", "settings_file", proto.settings_file),
    ]
    return found


def missing_paths(
    card: BenchmarkCard,
    root: Path,
    sections: Iterable[str] | None = None,
    *,
    soft: bool = False,
) -> list[str]:
    """Problems with the paths of ``sections`` (all if None): missing, or outside ``root``.

    The paths of a draft family (``CardPath.soft``) are left out unless ``soft`` is True.
    """
    wanted = None if sections is None else set(sections)
    base = Path(root).resolve()
    problems: list[str] = []
    for item in card_paths(card):
        if (wanted is not None and item.section not in wanted) or (item.soft and not soft):
            continue
        target = base / item.path
        where = f"{item.section}.{item.field}: {item.path}"
        try:
            inside = target.resolve().is_relative_to(base)
        except OSError:
            inside = False
        if not inside:
            problems.append(f"{where} resolves outside the repository")
        elif not target.exists():
            problems.append(f"{where} does not exist")
    return problems


def _problems(error: ValidationError) -> Iterator[str]:
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"]) or "(card)"
        yield f"{where}: {item['msg']}"


def _strings(value: Any, where: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(item, f"{where}.{key}" if where else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{where}[{index}]")


def parse_card(data: Mapping[str, Any], *, source: str = "benchmark card") -> BenchmarkCard:
    """Validate parsed card data against the strict schema.

    Raises:
        CardError: listing every problem (the schema's, and any secret-looking value).
    """
    problems = [
        f"{where}: looks like a secret seed or key (the card is public: describe where it lives)"
        for where, text in _strings(data)
        if _SECRET_LIKE.search(text)
    ]
    try:
        card = BenchmarkCard.model_validate(dict(data))
    except ValidationError as exc:
        problems += list(_problems(exc))
        raise CardError(source, problems) from None
    if problems:
        raise CardError(source, problems)
    return card


def read_card(path: str | Path) -> BenchmarkCard:
    """Read and validate a card file (the schema only; see :func:`load_card` for the paths)."""
    file = Path(path)
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CardError(str(file), [f"cannot read the card: {exc}"]) from None
    return parse_card(data, source=str(file))


def load_card(path: str | Path, *, root: str | Path | None = None) -> BenchmarkCard:
    """Read, validate and (with ``root``) check that every path the card names exists."""
    card = read_card(path)
    if root is not None:
        problems = missing_paths(card, Path(root), soft=True)
        if problems:
            raise CardError(str(path), problems)
    return card


def card_digest(path: str | Path) -> str:
    """SHA-256 of the card file's bytes: what a report records of the declaration it judged."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
