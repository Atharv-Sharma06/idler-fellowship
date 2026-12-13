"""The engine's vocabulary: frozen dataclasses, the World specification and the two plug-in protocols.

Standard library only, and importable twice: as ``cascadebench.generate.engine.model`` in the
repository and as ``engine_model`` next to ``score.py`` in a task's ``tests/`` directory (the
generic scorer needs :class:`ArtifactSpec` and :class:`ClaimSpec`).  It builds nothing; it only
says what the other modules talk about.

* **World** (docs/ENGINE_DESIGN.md A.1): a plain JSON-like value with four keys, ``tables``
  (named lists of rows), ``constants`` (``"<file>#<key path>"`` to a scalar), ``impl`` (which
  estimator each script implements) and ``notes`` (text sources for inference corrections).  Every
  cell value is an ``int``, ``str`` or ``bool``; numbers that are not integers are stored as
  decimal strings, never as floats, so that two implementations cannot disagree in the last bit.
  :func:`validate_world` enforces this and nothing else.
* **Tier**, **Factors**: the controlled difficulty factors of one pair (a fixed function of the pair
  index, ``engine/factors.py``).
* **ArtifactSpec**: one file of the workspace, with its kind, layer, size limit and, for tables, the
  exact schema.  The same objects feed the dependency graph, the Dockerfile pins, ``FORMATS.md``
  and the scorer, so what the scorer enforces is what is published (invariant I-1).
* **ClaimSpec**: the grammar of one claim line, as a sentence template; the regular expression the
  scorer matches is built from the template, never written twice.
* **Scenario** and **Correction**: the protocols of docs/ENGINE_DESIGN.md A.3, made concrete.  A
  method is part of a protocol only if the engine, the scorer or a test calls it for every cell.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

__all__ = [
    "ALL_TIERS",
    "ARMS",
    "ArtifactSpec",
    "ClaimSpec",
    "Correction",
    "EditRule",
    "EngineError",
    "Factors",
    "Scenario",
    "Section",
    "Step",
    "Tier",
    "UnimplementedTier",
    "World",
    "WorldError",
    "clone_world",
    "validate_world",
    "world_digest",
]

World = dict[str, Any]
ARMS = ("correction", "control", "clean")
ALL_TIERS = ("T1", "T2", "T3")
LAYERS = ("input", "config", "code", "generated", "manual", "static", "cache")
KINDS = ("register", "csv", "json", "toml", "svg", "claims", "keyvalue", "script", "bytes")
#: Kinds whose artifacts are compared by the SHA-256 of their bytes when no correction reaches them.
BYTE_KINDS = ("script", "bytes")
_CONSTANT_KEY = re.compile(r"[^#\s]+#[A-Za-z0-9_.\[\]-]+")
_DECIMAL = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


class EngineError(Exception):
    """A cell, scenario or correction is malformed or asked for something not built yet."""


class UnimplementedTier(EngineError):
    """A tier whose mechanisms are a later milestone (T2: M4, T3: M5) was requested."""


class WorldError(ValueError):
    """A World violates the specification of docs/ENGINE_DESIGN.md A.1."""


# ----------------------------------------------------------------------------- the World


def validate_world(world: Any) -> None:
    """Check the shape of a World; raise :class:`WorldError` naming the first defect.

    Keys: exactly ``tables``, ``constants``, ``impl``, ``notes``.  Tables map a name to a list of
    row dicts; a row value is an ``int``, a ``str`` or a ``bool`` (no float, no None, no nesting).
    Constants map ``"<file>#<key path>"`` to such a scalar; ``impl`` maps a statistic name to a
    variant name; ``notes`` map a name to a list of lines.
    """
    if not isinstance(world, dict) or set(world) != {"tables", "constants", "impl", "notes"}:
        raise WorldError("a World has exactly the keys tables, constants, impl and notes")
    for name, rows in world["tables"].items():
        if not isinstance(name, str) or not isinstance(rows, list):
            raise WorldError(f"table {name!r} must be a list of rows")
        for row in rows:
            if not isinstance(row, dict):
                raise WorldError(f"table {name!r} has a row that is not a dict")
            for column, value in row.items():
                if (
                    not isinstance(column, str)
                    or isinstance(value, float)
                    or not isinstance(value, (int, str, bool))
                ):
                    raise WorldError(f"table {name!r}: {column!r} holds {value!r}")
    for key, value in world["constants"].items():
        if _CONSTANT_KEY.fullmatch(key) is None or isinstance(value, float):
            raise WorldError(f"constant {key!r} is malformed")
        if not isinstance(value, (int, str, bool)):
            raise WorldError(f"constant {key!r} holds {value!r}")
    for name, variant in world["impl"].items():
        if not isinstance(name, str) or not isinstance(variant, str):
            raise WorldError("impl maps a statistic to a variant name")
    for name, lines in world["notes"].items():
        if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
            raise WorldError(f"note {name!r} must be a list of lines")


def is_decimal_string(value: Any) -> bool:
    """Whether ``value`` is a decimal string such as ``"-3"`` or ``"12.5"`` (no exponent)."""
    return isinstance(value, str) and _DECIMAL.fullmatch(value) is not None


def clone_world(world: World) -> World:
    """A deep copy: a correction never mutates the World it was given."""
    return copy.deepcopy(world)


def world_digest(world: World) -> str:
    """SHA-256 of the canonical JSON of a World (sorted keys, no spaces)."""
    text = json.dumps(world, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# ----------------------------------------------------------------------------- tiers and factors


@dataclass(frozen=True)
class Tier:
    """The tier of a pair and the parameters its mechanisms take (docs/ENGINE_DESIGN.md C).

    A tier is a fixed function of the pair index, never of the seed.  At ``T1`` every mechanism is
    off.  ``rows_class`` (large registers), ``cache_key`` (stale-cache trap) and
    ``hidden_dependents`` are T2 parameters, and ``carriers`` says which kinds of file carry the
    hidden dependents (``export``, ``readme``, ``methods`` joined by ``+``, ``-`` for none);
    ``partner`` (a second correction to compose), ``code_fault`` and ``long_stage`` are T3
    parameters.
    """

    name: Literal["T1", "T2", "T3"]
    rows_class: Literal["-", "S", "M", "L"] = "-"
    cache_key: Literal["-", "name", "name_rows"] = "-"
    hidden_dependents: int = 0
    carriers: str = "-"
    partner: Literal["-", "criterion", "units"] = "-"
    code_fault: Literal["-", "lite", "full"] = "-"
    long_stage: bool = False


@dataclass(frozen=True)
class Factors:
    """Every controlled factor of one pair: its tier and the three within-tier factors.

    ``depth`` is the longest chain from the corrected artifact in the true dependency graph,
    ``branches`` the number of independent analysis branches (1 or 2) and ``form`` how the
    correction names its targets (``ids``, ``rule``, ``join``, ``inference``).
    """

    tier: Tier
    depth: int
    branches: int
    form: Literal["ids", "rule", "join", "inference"]

    def as_params(self) -> dict[str, Any]:
        """The flat dict that is recorded in the manifest and in ``task.toml`` (no seed content)."""
        return {
            "tier": self.tier.name,
            "dependency_depth": self.depth,
            "branches": self.branches,
            "correction_form": self.form,
            "rows_class": self.tier.rows_class,
            "cache_key": self.tier.cache_key,
            "hidden_dependents": self.tier.hidden_dependents,
            "hidden_carriers": self.tier.carriers,
            "partner": self.tier.partner,
            "code_fault": self.tier.code_fault,
            "long_stage": self.tier.long_stage,
        }

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> Factors:
        """The inverse of :meth:`as_params` (extra keys of ``params`` are ignored)."""
        tier = Tier(
            name=params["tier"],
            rows_class=params["rows_class"],
            cache_key=params["cache_key"],
            hidden_dependents=params["hidden_dependents"],
            carriers=params["hidden_carriers"],
            partner=params["partner"],
            code_fault=params["code_fault"],
            long_stage=params["long_stage"],
        )
        return cls(
            tier=tier,
            depth=params["dependency_depth"],
            branches=params["branches"],
            form=params["correction_form"],
        )


# ----------------------------------------------------------------------------- artifacts


@dataclass(frozen=True)
class ArtifactSpec:
    """One file of the workspace and everything the engine needs to know about it.

    ``kind`` says how the scorer reads it when a correction can reach it: ``register`` and ``csv``
    (a table under an exact header), ``json``, ``toml``, ``svg`` (a scenario parser), ``claims``
    (a Markdown document with claim lines and a no-claim zone), ``keyvalue`` (a ``key: value``
    block), ``script`` and ``bytes`` (always compared by SHA-256).  ``layer`` places it in the
    workflow; ``producer`` names the script that regenerates a ``generated`` file.  ``columns``
    lists ``(name, type)`` with type ``int``, ``decimal``, ``str`` or ``bool`` for a table, and
    ``key`` its key columns.  ``in_graph=False`` marks a hidden dependent (T2 and up): it exists and
    is scored, but ``dependency_graph.json`` does not list it.  ``exact_prose`` (``claims`` only):
    the skeleton of the file stays as it is: every line that is not a claim line, and each claim
    line in its own place among them (its sentence is the claim; its position is part of the
    layout), so that an edit of a sentence or a claim line moved out of its section is a change
    that the check sees (FORMATS.md R13).  The layout is no claim and no claim metric counts it.
    ordered (tables only): the rows keep their order, a fact of the artifact like its values
    (FORMATS.md R13: the collaborator export); every other table is compared by key (R1).
    """

    path: str
    kind: str
    layer: str
    producer: str | None = None
    max_bytes: int = 128 * 1024
    claims: tuple[str, ...] = ()
    in_graph: bool = True
    columns: tuple[tuple[str, str], ...] = ()
    key: tuple[str, ...] = ()
    exact_prose: bool = False
    ordered: bool = False

    def __post_init__(self) -> None:
        if self.kind not in KINDS or self.layer not in LAYERS:
            raise EngineError(f"{self.path}: unknown kind {self.kind!r} or layer {self.layer!r}")
        if not 1 <= self.max_bytes <= 8 * 1024 * 1024:
            raise EngineError(f"{self.path}: max_bytes out of range")

    @property
    def header(self) -> tuple[str, ...]:
        """The column names of a table artifact."""
        return tuple(name for name, _ in self.columns)


#: slot kind -> (regular expression body, kind that the kit parser uses)
_SLOT_BODIES = {
    "int": ("[0-9]+", "int"),
    "decimal": (r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", "decimal"),
}
_PLACEHOLDER = re.compile(r"(\{[A-Za-z][A-Za-z_]*\})")


@dataclass(frozen=True)
class ClaimSpec:
    """The grammar of one claim line: a sentence template with ``{slot}`` placeholders.

    ``slots`` lists each distinct placeholder once, in order of first occurrence, with its kind:
    ``int``, ``decimal`` or ``word:a|b|c`` (one of the listed words).  A placeholder that occurs
    twice must read the same text both times.  ``distinct`` lists pairs of slots that must differ
    (the leader and the other treatment).  :meth:`pattern` builds the regular expression of the
    whole normalised sentence (single spaces) and :meth:`kit_spec` the kit's own object.
    """

    id: str
    document: str
    template: str
    slots: tuple[tuple[str, str], ...]
    distinct: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        names = [name for name, _ in self.slots]
        found = [p[1:-1] for p in _PLACEHOLDER.findall(self.template)]
        first = list(dict.fromkeys(found))
        if first != names or len(set(names)) != len(names):
            raise EngineError(f"claim {self.id}: slots {names} do not match the template {found}")
        for name, kind in self.slots:
            if kind not in _SLOT_BODIES and not (kind.startswith("word:") and len(kind) > 5):
                raise EngineError(f"claim {self.id}: unknown slot kind {kind!r} for {name}")
        for left, right in self.distinct:
            if left not in names or right not in names:
                raise EngineError(f"claim {self.id}: distinct names an unknown slot")

    def kinds(self) -> dict[str, str]:
        return dict(self.slots)

    def words(self, name: str) -> tuple[str, ...]:
        """The allowed words of a ``word:`` slot."""
        return tuple(self.kinds()[name][5:].split("|"))

    def pattern(self) -> str:
        """The regular expression (no flags) that the normalised sentence must fully match."""
        number = {name: index + 1 for index, (name, _) in enumerate(self.slots)}
        kinds = self.kinds()
        guards = {right: left for left, right in self.distinct}
        seen: set[str] = set()
        out = []
        for piece in _PLACEHOLDER.split(self.template):
            if not piece:
                continue
            if piece.startswith("{") and piece.endswith("}"):
                name = piece[1:-1]
                if name in seen:
                    out.append(f"\\{number[name]}")
                    continue
                seen.add(name)
                kind = kinds[name]
                body = (
                    "|".join(re.escape(w) for w in kind[5:].split("|"))
                    if kind.startswith("word:")
                    else _SLOT_BODIES[kind][0]
                )
                guard = f"(?!\\{number[guards[name]]})" if name in guards else ""
                out.append(f"{guard}({body})")
            else:
                out.append(re.escape(piece))
        return "".join(out)

    def slot_kinds_for_kit(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (name, "word" if kind.startswith("word:") else _SLOT_BODIES[kind][1])
            for name, kind in self.slots
        )

    def sentence(self, values: dict[str, Any]) -> str:
        """The template with every placeholder replaced by ``values[name]`` (as given)."""
        text = self.template
        for name, _ in self.slots:
            text = text.replace("{" + name + "}", str(values[name]))
        return text


@dataclass(frozen=True)
class EditRule:
    """One published rule of what an edit may be (docs/ENGINE_DESIGN.md I-5), in plain text."""

    id: str
    text: str


@dataclass(frozen=True)
class Section:
    """One numbered section of ``FORMATS.md``: ``rule`` is its id (``R4``), ``body`` Markdown."""

    rule: str
    title: str
    body: str


@dataclass(frozen=True)
class Step:
    """One step of an oracle or of a named wrong route.

    ``python`` steps run ``code`` (a program that reads ``sys.argv[1]``, the workspace, and then
    ``args``) with ``python3 -I``; ``shell`` steps are one line of Bash in which ``$workspace`` is
    the workspace directory.  ``label`` is documentation only.
    """

    label: str
    code: str
    args: tuple[str, ...] = ()
    shell: bool = False


# ----------------------------------------------------------------------------- protocols


class Scenario(Protocol):
    """A scientific scenario (D1 growth, ...): its data model, files, scripts and statistics.

    A scenario is three modules.  The **spec** (``d1_growth_spec``) is declarative and shared by the
    generator, ``FORMATS.md`` and the scorer: ``artifact_specs(f)``, ``edges(f)`` (the TRUE graph as
    ``(source, destination, "generated" | "manual")``), ``claim_specs()``, ``claim_ids(f)``,
    ``conclusions(f)`` (the ``(path, fact key)`` pairs that count as scientific conclusions),
    ``format_sections(f)``, the vocabularies and the rows of "what is recorded where".  The
    **generator side** (``d1_growth``) is the methods below.  The **verifier side**
    (``d1_growth_verify``) shares no code with the generator: ``derive_expected`` (every artifact
    that depends on the World) and ``derive_downstream`` (those below the edited inputs, for the
    end-to-end check), ``tolerance``, ``parse_special``, ``candidate_world`` and ``branch_paths``.
    """

    slug: str
    domain: str

    def draw(self, rng: Any, f: Factors, pair: int, review_id: str) -> World:
        """A clean World ``W0``: no error anywhere, every record valid, calibrated in SD units."""

    def render(self, w: World, f: Factors, context: dict[str, Any]) -> dict[str, str]:
        """The baseline files of a World (all but ``FORMATS.md`` and the graph): the generator-side
        derivation of every artifact, the output of the shipped scripts on the baseline inputs."""

    def rebuild_steps(self, f: Factors, review_id: str) -> list[Step]:
        """The oracle's step that regenerates the generated files with the shipped scripts."""

    def document_steps(self, f: Factors, names: list[str] | None = None) -> list[Step]:
        """The oracle's step that rewrites the claim lines of the hand-maintained documents."""

    def head_blocks(self, f: Factors, review_id: str) -> list[Any]:
        """The opening blocks of the instruction (title, task, review heading)."""

    def tail_blocks(self, f: Factors, paths: list[str]) -> list[Any]:
        """The closing blocks of the instruction (scripts paragraph, files in scope)."""


class Correction(Protocol):
    """A correction (category 1 to 8): what is wrong, how it is injected, undone and scored.

    The invariants it must keep are the round trip ``apply(inject(truth(w0, plan), plan), plan) ==
    truth(w0, plan)``, a statement that selects the same truth as the plan, and misreadings that
    each select another truth.  ``mode`` is ``data``, ``value`` or ``code``.  Its verifier-side
    module (``c1_invalid_verify``) answers ``targets``, ``chosen``, ``e2e_tables`` and
    ``editable_cell`` from the reference and the candidate's parsed artifacts only.

    The flow for a pair (``Cell.build``): ``w0 = scenario.draw(...)``; ``plan = plan(...)``
    (``None`` redraws, at most 1,000 attempts); ``truth(w0, plan)`` is the correction arm's W*;
    ``inject(W*, plan)`` is W_obs; a control's truth is W_obs, a clean instance's truth and
    baseline are ``w0``.  ``truth`` is a hook beyond docs/ENGINE_DESIGN.md A.3: for category 1 the
    physical fault (offsets, a sensor log) is part of the world the laboratory recorded, and only
    the *flags* are the correction's business, so the fault cannot live in ``draw``.

    Two hooks are optional.  ``clean(w0, plan)`` plants what every arm shows beyond ``w0`` (the
    look-alike windows).  ``alternatives(obs, plan)`` lists the corrected World of every correction
    that the observed World allows (for category 1 the three windows, each as if it were the fault):
    a condition that the engine imposes on the corrected state after the draw (the discoverability of
    the hidden dependents) must then hold for all of them, so that the observed files never rule the
    fault's look-alikes out (decision D-22).
    """

    slug: str
    category: int
    category_name: str
    mode: str

    def plan(self, rng: Any, w0: World, f: Factors, attempt: int) -> dict | None:
        """Choose the correction for the clean World ``w0``; ``None`` makes the engine redraw."""

    def truth(self, w0: World, plan: dict) -> World:
        """The World W*: ``w0`` plus the physical fault, with the correct bookkeeping."""

    def inject(self, truth: World, plan: dict) -> World:
        """W_obs: the World with the error the laboratory made (the bookkeeping is missing)."""

    def apply(self, obs: World, plan: dict) -> World:
        """What the correction does to W_obs; must give back ``truth`` on the cells it edits."""

    def arm_plan(self, plan: dict, arm: str) -> dict:
        """The plan as an arm sees it: a control names what selects nothing, a clean one nothing."""

    def statement(self, plan: dict, f: Factors, *, arm: str) -> str:
        """The review paragraph of an arm; the ONLY text that differs between the arms."""

    def targets(self, plan: dict, arm: str = "correction") -> frozenset[str]:
        """The ground-truth identification set (empty in a control and in a clean instance)."""

    def editable(self, f: Factors) -> frozenset[str]:
        """The input artifacts the correction edits (their paths)."""

    def misreadings(self, plan: dict) -> dict[str, list[str]]:
        """Every wrong reading of the rule as the target set it would give (each differs)."""

    def forbidden_literals(self, plan: dict) -> list[str]:
        """Strings that may appear in no baseline file (invariant I-2)."""

    def steps(self, plan: dict, f: Factors, arm: str) -> list[Step]:
        """The oracle's edit: the rule of the statement applied by its own code path."""

    def wrong_routes(self, plan: dict, f: Factors) -> dict[str, list[Step]]:
        """The edits of the named wrong routes (each is followed by a rebuild and the documents)."""

    def format_sections(self, f: Factors) -> dict[str, Section]:
        """The correction's sections of ``FORMATS.md`` (R2, R7, R8 for category 1)."""

    def instruction_blocks(self, plan: dict, f: Factors, arm: str) -> list[Any]:
        """The correction's blocks of the instruction (statement, audit scope, protocol)."""


@dataclass
class Built:
    """What :func:`cascadebench.generate.engine.cell.Cell.build` returns for one pair.

    ``w0`` is the clean World, ``truth`` the correction arm's W*, ``obs`` the World the baseline
    workspace shows, and ``plan`` the plain-data correction.  An instance of arm ``a`` uses
    ``truth_for(a)`` as the World its expected answer is derived from and ``obs_for(a)`` for the
    baseline workspace.
    """

    w0: World
    truth: World
    obs: World
    plan: dict
    design: dict = field(default_factory=dict)

    def truth_for(self, arm: str) -> World:
        return {"correction": self.truth, "control": self.obs, "clean": self.w0}[arm]

    def obs_for(self, arm: str) -> World:
        return {"correction": self.obs, "control": self.obs, "clean": self.w0}[arm]
