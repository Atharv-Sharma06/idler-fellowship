"""Scenario D1 (pot growth): the declarative part that the generator, ``FORMATS.md`` and the scorer share.

Standard library only.  This module holds *data*: the files of the workspace and their schemas, the
claim grammar, the vocabulary of the no-claim zone, the figure schema, the tolerances, the true
dependency graph and the text of the ``FORMATS.md`` sections that describe them.  It computes no
statistic: the generator's derivation (``d1_growth``) and the verifier's exact one
(``d1_growth_verify``) are separate modules that import these definitions and nothing from each
other.  Because the scorer and ``FORMATS.md`` read the same objects, a rule cannot be enforced
without being published (invariant I-1 of docs/ENGINE_DESIGN.md).

It is importable twice: as ``cascadebench.generate.scenarios.d1_growth_spec`` and, copied into a
task's ``tests/`` directory, as ``scenario_spec``.
"""

from __future__ import annotations

import functools
from typing import Final

try:
    from cascadebench.generate.engine import model
except ImportError:  # copied next to score.py in a task's tests/ directory
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import engine_model as model

SLUG: Final = "d1"
DOMAIN: Final = "growth"
TREATMENTS: Final = ("control", "fertilizer_a", "fertilizer_b")
FERTILIZERS: Final = TREATMENTS[1:]
LABELS: Final = {
    "control": "Control",
    "fertilizer_a": "Fertilizer A",
    "fertilizer_b": "Fertilizer B",
}
LETTER: Final = {"fertilizer_a": "A", "fertilizer_b": "B"}

# the workspace
REGISTER: Final = "data/readings.csv"
TRAY_MAP: Final = "data/tray_map.csv"
SENSOR_LOG: Final = "data/sensor_log.csv"
CONFIG: Final = "config/analysis.toml"
GROWTH_SCRIPT: Final = "analysis_growth.py"
INCLUDED: Final = "results/included_readings.csv"
TABLE: Final = "results/growth_table.csv"
STATS: Final = "results/growth_stats.json"
FIGURE_PATH: Final = "figures/growth.svg"
METADATA: Final = "metadata.json"
REPORT: Final = "docs/growth_report.md"
SUMMARY: Final = "docs/summary.md"
ABSTRACT: Final = "docs/abstract.md"
SURVIVAL_CSV: Final = "data/survival.csv"
SURVIVAL_SCRIPT: Final = "analysis_survival.py"
SURVIVAL_STATS: Final = "results/survival_stats.json"
SURVIVAL_FIGURE: Final = "figures/survival.svg"
SURVIVAL_REPORT: Final = "docs/survival_report.md"
PROTOCOL: Final = "protocol.md"
FORMATS: Final = "FORMATS.md"
GRAPH: Final = "dependency_graph.json"
README: Final = "README.md"
# T2: the hidden dependents (files that state values of the analysis and that the graph omits) and
# the scratch cache of the scripts (docs/ENGINE_DESIGN.md C.1)
METHODS: Final = "docs/methods_note.md"
EXPORT: Final = "exports/collaborator_growth.csv"
CACHE_GROWTH: Final = "cache/growth.json"
CACHE_SURVIVAL: Final = "cache/survival.json"
CARRIER_PATHS: Final = {"methods": METHODS, "export": EXPORT, "readme": README}
DOCUMENTS: Final = (REPORT, SUMMARY, ABSTRACT)
GROWTH_DERIVED: Final = (INCLUDED, TABLE, STATS, FIGURE_PATH, METADATA)
BRANCH_B: Final = (
    SURVIVAL_CSV,
    SURVIVAL_SCRIPT,
    SURVIVAL_STATS,
    SURVIVAL_FIGURE,
    SURVIVAL_REPORT,
)

#: Words that may not appear in an untagged line of docs/*.md (ASCII case-insensitive, whole words).
UNTAGGED_WORDS: Final = (
    "higher",
    "lower",
    "more",
    "less",
    "greater",
    "fewer",
    "increase",
    "increases",
    "increased",
    "decrease",
    "decreases",
    "decreased",
    "above",
    "below",
    "significant",
    "significantly",
    "effect",
    "effects",
    "better",
    "worse",
)
MAX_BYTES: Final = 128 * 1024
#: Every numeric tolerance and bound that ``FORMATS.md`` publishes, declared once (docs/DECISIONS.md
#: R-4).  This table is the source of three things: the numbers in the text of ``FORMATS.md``, the
#: constants that the scorer compares with, and the task's machine-readable ``tests/tolerances.json``,
#: so a scorer whose tolerance was loosened can be told from the declaration.  Values are decimal
#: strings.  ``kind`` says how the scorer compares: an *absolute difference* is accepted up to the
#: value (``inclusive``) or below it (``exclusive``); a *bound* is a limit of a position or a size.
#: ``slack`` is the float slack that the scorer adds to an absolute difference, so that a correctly
#: rounded three-decimal value passes (a probe just inside the tolerance is far from it).
TOLERANCES: Final[dict[str, dict[str, str]]] = {
    "number": {
        "value": "0.0005",
        "kind": "absolute difference, inclusive",
        "slack": "1e-12",
        "applies_to": "numbers of the statistics: tables, JSON, claim lines, data-mean-mm, "
        "data-lower, data-upper",
        "rule": "R3",
    },
    "geometry": {
        "value": "0.05",
        "kind": "absolute difference, inclusive",
        "slack": "1e-12",
        "applies_to": "figure geometry: x, y, width, height, x1, y1, x2, y2 of bars and error bars",
        "rule": "R3",
    },
    "tick_label_y": {
        "value": "7",
        "kind": "absolute difference, inclusive",
        "applies_to": "y of a tick label from 240 - 2 * value",
        "rule": "R4",
    },
    "treatment_label_x": {
        "value": "5",
        "kind": "absolute difference, inclusive",
        "applies_to": "x of a treatment label from the bar x + 30",
        "rule": "R4",
    },
    "treatment_label_y_min": {
        "value": "249",
        "kind": "lower bound, inclusive",
        "applies_to": "y of a treatment label",
        "rule": "R4",
    },
    "treatment_label_y_max": {
        "value": "290",
        "kind": "upper bound, inclusive",
        "applies_to": "y of a treatment label",
        "rule": "R4",
    },
    "text_position_min": {
        "value": "0",
        "kind": "lower bound, inclusive",
        "applies_to": "x of a tick label, x and y of the axis title, the left and the top edge of every text",
        "rule": "R4",
    },
    "tick_label_x_max": {
        "value": "60",
        "kind": "upper bound, inclusive",
        "applies_to": "x of a tick label (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "axis_title_x_max": {
        "value": "60",
        "kind": "upper bound, inclusive",
        "applies_to": "x of the axis title (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "axis_title_y_max": {
        "value": "35",
        "kind": "upper bound, inclusive",
        "applies_to": "y of the axis title (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "stroke_width_max": {
        "value": "5",
        "kind": "upper bound, inclusive",
        "applies_to": "stroke-width of a line of the figure",
        "rule": "R4",
    },
    "stroke_width_min": {
        "value": "1",
        "kind": "lower bound, inclusive",
        "applies_to": "effective stroke-width of a line of the figure (its own, an inherited one, or "
        "1 when there is none): at the smallest viewport scale it is drawn half a pixel wide",
        "rule": "R4",
    },
    "group_depth_max": {
        "value": "32",
        "kind": "upper bound, inclusive",
        "applies_to": "number of g elements that enclose one element of the figure (the nesting of "
        "groups); renderers stop drawing a figure nested much deeper",
        "rule": "R4",
    },
    "font_size_min": {
        "value": "8",
        "kind": "lower bound, inclusive",
        "applies_to": "font-size of a text of the figure (its own or inherited)",
        "rule": "R4",
    },
    "font_size_default": {
        "value": "16",
        "kind": "default value",
        "applies_to": "font-size of a text that has none, for the visibility rule",
        "rule": "R4",
    },
    "text_advance": {
        "value": "0.6",
        "kind": "factor",
        "applies_to": "width of a text: this times its font-size for each of its characters",
        "rule": "R4",
    },
    "figure_width_min": {
        "value": "250",
        "kind": "lower bound, inclusive",
        "applies_to": "width of the svg element when it has one",
        "rule": "R4",
    },
    "figure_height_min": {
        "value": "150",
        "kind": "lower bound, inclusive",
        "applies_to": "height of the svg element when it has one",
        "rule": "R4",
    },
    "file_size": {
        "value": str(MAX_BYTES),
        "kind": "upper bound, inclusive",
        "applies_to": "bytes of every checked file",
        "rule": "R10",
    },
}
NUMBER_TOLERANCE: Final = TOLERANCES["number"]["value"]
GEOMETRY_TOLERANCE: Final = TOLERANCES["geometry"]["value"]
TOLERANCE_SLACK: Final = float(TOLERANCES["number"]["slack"])


#: The larger size limit that T2 gives to the two artifacts that grow with the register (R10).
LARGE_BYTES: Final = 512 * 1024
LARGE_FILES: Final = (REGISTER, INCLUDED)


def tolerances(f: model.Factors) -> dict[str, dict[str, str]]:
    """The declaration of every published numeric tolerance for these factors (R-4).

    The table is the same at every tier except for the size limit of the two large artifacts
    (T2).  A copy: callers may not edit the table.
    """
    table = {name: dict(entry) for name, entry in TOLERANCES.items()}
    if f.tier.name != "T1":
        table["file_size_large"] = {
            "value": str(LARGE_BYTES),
            "kind": "upper bound, inclusive",
            "applies_to": f"bytes of {REGISTER} and {INCLUDED}",
            "rule": "R10",
        }
    return table


# the register and the tables
TRAY_MAP_COLUMNS: Final = (
    ("tray", "str"),
    ("sensor_id", "str"),
    ("from_session", "int"),
    ("to_session", "int"),
)
SENSOR_LOG_COLUMNS: Final = (
    ("session", "int"),
    ("sensor_id", "str"),
    ("calibration_state", "str"),
    ("offset_mm", "int"),
)
SURVIVAL_COLUMNS: Final = (("plant_id", "str"), ("treatment", "str"), ("survived", "int"))
INCLUDED_COLUMNS: Final = (
    ("record_id", "str"),
    ("session", "int"),
    ("treatment", "str"),
    ("tray", "str"),
    ("sensor_id", "str"),
    ("offset_mm", "int"),
    ("growth_mm", "int"),
)
TABLE_COLUMNS: Final = (
    ("treatment", "str"),
    ("n", "int"),
    ("mean_mm", "decimal"),
    ("sd_mm", "decimal"),
    ("se_mm", "decimal"),
    ("difference_mm", "decimal"),
)
CALIBRATION_STATES: Final = ("ok", "drift")
#: The collaborator's export: three columns of ``results/growth_table.csv``.
EXPORT_COLUMNS: Final = (
    ("treatment", "str"),
    ("n", "int"),
    ("mean_mm", "decimal"),
    ("sd_mm", "decimal"),
)
#: The result lines of ``README.md`` (when it carries a hidden dependent): key to value kind.
README_KEYS: Final = {
    "n_valid": "int",
    "mean_control_mm": "decimal",
    "mean_fertilizer_a_mm": "decimal",
    "mean_fertilizer_b_mm": "decimal",
}


#: The lines of ``docs/methods_note.md`` around its three claim lines (the layout of the note).
METHODS_HEAD: Final = (
    "# Methods note",
    "",
    "This note records the numbers on which the planning of the follow-up trial rests. The",
    "project statistician keeps it in step with the growth report.",
    "",
    "## Planning basis",
    "",
)
METHODS_TAIL: Final = (
    "",
    "## Scope",
    "",
    "The note is for planning only. No statistical test is made here.",
)


METHODS_CLAIMS: Final = ("methods_n", "methods_sd_a", "methods_sd_b")


def methods_skeleton_text() -> str:
    """The methods note with a stub in each claim line: the layout that must stay as it is.

    Its digest (``pipeline_kit_ext.claim_skeleton_digest``) holds the prose lines and the id of
    each claim line in its place, so a claim line moved out of its section changes it.
    """
    stubs = [f"- [claim:{claim_id}] x" for claim_id in METHODS_CLAIMS]
    return "\n".join([*METHODS_HEAD, *stubs, *METHODS_TAIL, ""])


def readme_prose(f: model.Factors) -> list[str]:
    """The lines of ``README.md`` that are not result lines (they never change)."""
    refresh = " [--refresh]" if f.tier.cache_key != "-" else ""
    lines = [
        "# Pot experiment workspace",
        "",
        "This workspace holds the files of a finished synthetic pot experiment: data, configuration,",
        "scripts, generated results and hand-written documents. protocol.md describes the experiment",
        "and its analysis.",
        "",
        "## Regenerating the results",
        "",
        "Run the scripts from the workspace directory:",
        "",
        f"    python3 analysis_growth.py [--review-id ID]{refresh}",
    ]
    if f.branches == 2:
        lines.append(f"    python3 analysis_survival.py{refresh}")
    lines += [
        "",
        "analysis_growth.py rebuilds results/included_readings.csv, results/growth_table.csv,",
        "results/growth_stats.json, figures/growth.svg and metadata.json from data/readings.csv,",
        "data/tray_map.csv, data/sensor_log.csv and config/analysis.toml; pass the id of the review",
        "when readings are excluded.",
    ]
    if f.branches == 2:
        lines += [
            "analysis_survival.py rebuilds results/survival_stats.json and figures/survival.svg from",
            "data/survival.csv.",
        ]
    lines.append("The documents under docs/ are written by hand.")
    if f.tier.cache_key != "-":
        counted = (
            " and the number of rows of its main input" if f.tier.cache_key == "name_rows" else ""
        )
        lines += [
            "",
            "## Cache",
            "",
            "The scripts keep their results in cache/ so that repeated runs are fast. A script that",
            f"finds a cached result computed for the same input file names{counted} writes that",
            'result instead of computing it again and prints "using cached results". Pass --refresh',
            "to ignore the cache and rewrite it; deleting the files of cache/ has the same effect.",
        ]
    if "readme" in carriers(f):
        lines += [
            "",
            "## Results of the last analysis",
            "",
            "The numbers of the valid readings, as the analysis reports them:",
            "",
        ]
    return lines


def readme_text(f: model.Factors, values: dict[str, str] | None = None) -> str:
    """The text of ``README.md``: its prose, then the result lines when it carries a dependent."""
    lines = readme_prose(f)
    if "readme" in carriers(f):
        shown = values or dict.fromkeys(README_KEYS, "0")
        lines += [f"{key}: {shown[key]}" for key in README_KEYS]
    return "\n".join(lines) + "\n"


def register_columns(f: model.Factors) -> tuple[tuple[str, str], ...]:
    """The exact header of ``data/readings.csv``: the sensor column exists only in the ``rule`` form."""
    sensor = (("sensor_id", "str"),) if f.form == "rule" else ()
    return (
        ("record_id", "str"),
        ("session", "int"),
        ("tray", "str"),
        *sensor,
        ("position", "int"),
        ("treatment", "str"),
        ("growth_mm", "int"),
        ("valid", "bool"),
    )


def carriers(f: model.Factors) -> tuple[str, ...]:
    """The kinds of file that carry the hidden dependents of these factors (none at T1)."""
    return () if f.tier.carriers == "-" else tuple(f.tier.carriers.split("+"))


def hidden_paths(f: model.Factors) -> tuple[str, ...]:
    """The paths of the hidden dependents: files that state values that the graph does not link."""
    return tuple(CARRIER_PATHS[c] for c in carriers(f))


def optional_artifacts(f: model.Factors) -> list[model.ArtifactSpec]:
    """The artifacts that only T2 has: two hidden dependents at most and the scratch cache.

    A hidden dependent is an artifact with ``in_graph=False`` (it exists and is scored, but
    ``dependency_graph.json`` does not list it); the README block is the third kind of carrier and
    is built with the README in :func:`artifact_specs`.  The files of ``cache/`` are artifacts of
    the ``cache`` layer: they are in the workspace and never scored (docs/ENGINE_DESIGN.md C.1).

    Raises:
        UnimplementedTier: T3 asks for mechanisms that are not built yet.
    """
    if f.tier.name == "T3":
        raise model.UnimplementedTier(
            "tier T3 needs mechanisms that scenario D1 does not build yet "
            "(docs/ENGINE_DESIGN.md G, milestone M5)"
        )
    A = functools.partial(model.ArtifactSpec, max_bytes=LARGE_BYTES)
    names = carriers(f)
    out = []
    if "methods" in names:
        out.append(
            A(
                METHODS,
                "claims",
                "manual",
                claims=METHODS_CLAIMS,
                in_graph=False,
                max_bytes=MAX_BYTES,
                exact_prose=True,
            )
        )
    if "export" in names:
        out.append(
            A(
                EXPORT,
                "csv",
                "manual",
                columns=EXPORT_COLUMNS,
                key=("treatment",),
                in_graph=False,
                max_bytes=MAX_BYTES,
                ordered=True,
            )
        )
    if f.tier.cache_key != "-":
        out.append(A(CACHE_GROWTH, "bytes", "cache"))
        if f.branches == 2:
            out.append(A(CACHE_SURVIVAL, "bytes", "cache"))
    return out


def artifact_specs(f: model.Factors) -> list[model.ArtifactSpec]:
    """Every file of the workspace for these factors (sorted by path)."""
    A = functools.partial(model.ArtifactSpec, max_bytes=MAX_BYTES)
    large = functools.partial(
        model.ArtifactSpec, max_bytes=MAX_BYTES if f.tier.name == "T1" else LARGE_BYTES
    )
    ids = claim_ids(f)
    specs = [
        large(REGISTER, "register", "input", columns=register_columns(f), key=("record_id",)),
        A(TRAY_MAP, "csv", "input", columns=TRAY_MAP_COLUMNS, key=("tray", "from_session")),
        A(SENSOR_LOG, "csv", "input", columns=SENSOR_LOG_COLUMNS, key=("session", "sensor_id")),
        A(CONFIG, "toml", "config"),
        A(GROWTH_SCRIPT, "script", "code"),
        large(
            INCLUDED,
            "csv",
            "generated",
            GROWTH_SCRIPT,
            columns=INCLUDED_COLUMNS,
            key=("record_id",),
        ),
        A(TABLE, "csv", "generated", GROWTH_SCRIPT, columns=TABLE_COLUMNS, key=("treatment",)),
        A(STATS, "json", "generated", GROWTH_SCRIPT),
        A(FIGURE_PATH, "svg", "generated", GROWTH_SCRIPT),
        A(METADATA, "json", "generated", GROWTH_SCRIPT),
        A(REPORT, "claims", "manual", claims=tuple(i for i in ids if i.startswith("growth_"))),
        A(PROTOCOL, "bytes", "static"),
        A(FORMATS, "bytes", "static"),
        A(GRAPH, "bytes", "static"),
        (
            A(README, "keyvalue", "manual", in_graph=False)
            if "readme" in carriers(f)
            else A(README, "bytes", "static")
        ),
    ]
    if f.depth >= 4:
        specs.append(
            A(SUMMARY, "claims", "manual", claims=tuple(i for i in ids if i.startswith("summary_")))
        )
    if f.depth >= 5:
        specs.append(
            A(
                ABSTRACT,
                "claims",
                "manual",
                claims=tuple(i for i in ids if i.startswith("headline_")),
            )
        )
    if f.branches == 2:
        specs += [
            A(SURVIVAL_CSV, "csv", "input", columns=SURVIVAL_COLUMNS, key=("plant_id",)),
            A(SURVIVAL_SCRIPT, "script", "code"),
            A(SURVIVAL_STATS, "json", "generated", SURVIVAL_SCRIPT),
            A(SURVIVAL_FIGURE, "svg", "generated", SURVIVAL_SCRIPT),
            A(SURVIVAL_REPORT, "bytes", "manual"),
        ]
    specs += optional_artifacts(f)
    return sorted(specs, key=lambda spec: spec.path)


def edges(f: model.Factors) -> list[tuple[str, str, str]]:
    """The TRUE dependency graph of the workspace (``generated`` = a script rebuilds the link)."""
    out = [
        (REGISTER, INCLUDED, "generated"),
        (TRAY_MAP, INCLUDED, "generated"),
        (SENSOR_LOG, INCLUDED, "generated"),
        (CONFIG, INCLUDED, "generated"),
        (REGISTER, METADATA, "generated"),
        (INCLUDED, TABLE, "generated"),
        (INCLUDED, STATS, "generated"),
        (TABLE, FIGURE_PATH, "generated"),
        (PROTOCOL, GROWTH_SCRIPT, "manual"),
        (STATS, REPORT, "manual"),
        (TABLE, REPORT, "manual"),
        (METADATA, REPORT, "manual"),
        *((GROWTH_SCRIPT, path, "generated") for path in GROWTH_DERIVED),
    ]
    if f.depth >= 4:
        out.append((REPORT, SUMMARY, "manual"))
    if f.depth >= 5:
        out.append((SUMMARY, ABSTRACT, "manual"))
    if f.branches == 2:
        out += [
            (SURVIVAL_CSV, SURVIVAL_STATS, "generated"),
            (CONFIG, SURVIVAL_STATS, "generated"),
            (SURVIVAL_STATS, SURVIVAL_FIGURE, "generated"),
            (SURVIVAL_SCRIPT, SURVIVAL_STATS, "generated"),
            (SURVIVAL_SCRIPT, SURVIVAL_FIGURE, "generated"),
            (PROTOCOL, SURVIVAL_SCRIPT, "manual"),
            (SURVIVAL_STATS, SURVIVAL_REPORT, "manual"),
        ]
        if f.depth >= 4:
            out.append((SURVIVAL_REPORT, SUMMARY, "manual"))
    names = carriers(f)  # the hidden dependents: true links that the published graph omits
    if "methods" in names:
        out.append((STATS, METHODS, "manual"))
    if "export" in names:
        out.append((TABLE, EXPORT, "manual"))
    if "readme" in names:
        out.append((TABLE, README, "manual"))
    return out


# ----------------------------------------------------------------------------- claims

_DIRECTION = "word:higher|lower"
_LETTER = "word:A|B"
_C = model.ClaimSpec


def _growth_claim(claim_id: str, label: str) -> model.ClaimSpec:
    return _C(
        claim_id,
        REPORT,
        label + ": mean {mean} mm (n={n}), difference {diff} mm, {dir} than control.",
        (("mean", "decimal"), ("n", "int"), ("diff", "decimal"), ("dir", _DIRECTION)),
    )


def _headline(claim_id: str, noun: str, quantity: str) -> model.ClaimSpec:
    """A headline: the comparison set is named, so that it cannot be read as a claim about the control."""
    return _C(
        claim_id,
        ABSTRACT,
        "Based on {n} valid " + noun + " observations, among the two fertilizers Fertilizer {L} had"
        " the higher " + quantity + ": Fertilizer {L} {dir_L} than control, Fertilizer {O} {dir_O}"
        " than control.",
        (
            ("n", "int"),
            ("L", _LETTER),
            ("dir_L", _DIRECTION),
            ("O", _LETTER),
            ("dir_O", _DIRECTION),
        ),
        distinct=(("L", "O"),),
    )


def claim_specs() -> dict[str, model.ClaimSpec]:
    """Every claim id of the scenario with its grammar (the table of FORMATS.md R5)."""
    specs = [
        _C("growth_n", REPORT, "Valid growth observations: {n}.", (("n", "int"),)),
        _C("growth_excluded", REPORT, "Excluded readings: {k}.", (("k", "int"),)),
        _C(
            "growth_control",
            REPORT,
            "Control: mean {mean} mm (n={n}).",
            (("mean", "decimal"), ("n", "int")),
        ),
        _growth_claim("growth_a", "Fertilizer A"),
        _growth_claim("growth_b", "Fertilizer B"),
        _C("summary_growth_n", SUMMARY, "Valid growth observations: {n}.", (("n", "int"),)),
        _C(
            "summary_growth_a",
            SUMMARY,
            "Fertilizer A: growth {dir} than control.",
            (("dir", _DIRECTION),),
        ),
        _C(
            "summary_growth_b",
            SUMMARY,
            "Fertilizer B: growth {dir} than control.",
            (("dir", _DIRECTION),),
        ),
        _C("summary_survival_n", SUMMARY, "Valid survival observations: {n}.", (("n", "int"),)),
        _C(
            "summary_survival_a",
            SUMMARY,
            "Fertilizer A: survival {dir} than control.",
            (("dir", _DIRECTION),),
        ),
        _C(
            "summary_survival_b",
            SUMMARY,
            "Fertilizer B: survival {dir} than control.",
            (("dir", _DIRECTION),),
        ),
        _headline("headline_growth", "growth", "mean growth"),
        _headline("headline_survival", "survival", "survival rate"),
        _C("methods_n", METHODS, "Planning basis: {n} valid growth observations.", (("n", "int"),)),
        _C(
            "methods_sd_a",
            METHODS,
            "Fertilizer A: standard deviation {sd} mm.",
            (("sd", "decimal"),),
        ),
        _C(
            "methods_sd_b",
            METHODS,
            "Fertilizer B: standard deviation {sd} mm.",
            (("sd", "decimal"),),
        ),
    ]
    return {spec.id: spec for spec in specs}


def claim_ids(f: model.Factors) -> list[str]:
    """The claim ids that the documents of a task carry, in document order."""
    ids = ["growth_n", "growth_excluded", "growth_control", "growth_a", "growth_b"]
    if f.depth >= 4:
        ids += ["summary_growth_n", "summary_growth_a", "summary_growth_b"]
        if f.branches == 2:
            ids += ["summary_survival_n", "summary_survival_a", "summary_survival_b"]
    if f.depth >= 5:
        ids.append("headline_growth")
        if f.branches == 2:
            ids.append("headline_survival")
    if "methods" in carriers(f):
        ids += ["methods_n", "methods_sd_a", "methods_sd_b"]
    return ids


def conclusions(f: model.Factors) -> list[tuple[str, tuple]]:
    """The facts that count as scientific conclusions (metric SCC): directions and the leader."""
    out: list[tuple[str, tuple]] = [(STATS, ("contrasts", t, "direction")) for t in FERTILIZERS]
    out += [(REPORT, (f"growth_{LETTER[t].lower()}", "dir")) for t in FERTILIZERS]
    if f.depth >= 4:
        out += [(SUMMARY, (f"summary_growth_{LETTER[t].lower()}", "dir")) for t in FERTILIZERS]
    if f.depth >= 5:
        out += [(ABSTRACT, ("headline_growth", slot)) for slot in ("L", "dir_L", "dir_O")]
    return out


def claim_notes(f: model.Factors) -> list[str]:
    """Sentences under the claim table of FORMATS.md R5 that explain a slot of a claim in play."""
    notes = []
    if f.depth >= 5:
        note = (
            "`{L}` is the one of the two fertilizers (never the control, whatever its mean is) with"
            " the larger mean growth and `{O}` the other fertilizer; the entry of `{L}` comes first"
            " in the list after the colon."
        )
        if f.branches == 2:
            note += (
                " In `headline_survival`, which states a result of the survival branch"
                " (`data/survival.csv`), `{L}` is the fertilizer with the larger survival rate."
            )
        notes.append(note)
    if "methods" in carriers(f):
        notes.append(
            "In `methods_n`, `{n}` counts the valid readings of the three treatments together; in"
            " `methods_sd_a` and `methods_sd_b`, `{sd}` is the standard deviation of the valid"
            " readings of that fertilizer, as `sd_mm` is defined in R4."
        )
    return notes


# ----------------------------------------------------------------------------- what is recorded where

#: ``(what, where, instruction clause)``: rows of FORMATS.md R11 and clauses of the instruction.
RECORD_ROWS: Final = (
    (
        "the review that excluded readings",
        f"`review_id` in `{METADATA}`, with `excluded_ids` and `included_n` (R4); `null` when no "
        "reading is excluded; the script writes it, or you write the same values by hand; "
        "nowhere else",
        f"{METADATA} carries the review id in `review_id` (`python3 analysis_growth.py "
        "--review-id <id>` writes it whenever it excludes readings; otherwise it is `null`)",
    ),
    (
        "new counts, means, standard deviations, directions",
        "every file that states one, wherever it is (R1): the generated files (R4), the claim "
        "lines of `docs/*.md` (R5), and the claim lines, table rows or `key: value` lines of any "
        "other file that states one",
        "",
    ),
)


def record_rows(f: model.Factors) -> tuple[tuple[str, str, str], ...]:
    """The rows of FORMATS.md R11 for these factors: ``RECORD_ROWS``, and at T2 a pointer to R13.

    The counts, means and standard deviations that follow from the register go into every file
    that states them: with a complete graph (T1) that is what R1 says, and where the graph is not
    complete (T2) R13 says which files and in what form.
    """
    if f.tier.name == "T1":
        return RECORD_ROWS
    return tuple(
        (what, where.replace("(R1)", "(R1, R13)"), clause) for what, where, clause in RECORD_ROWS
    )


#: ``(instruction phrase, FORMATS phrase)`` of places where recording something fails the check.
FORBIDDEN_PLACES: Final = (
    (
        f"a new key or table in {CONFIG}",
        f"a new key or table in `{CONFIG}` (R9)",
    ),
    (
        "a change to a file that the review does not affect",
        "any edit of a file that the review does not affect (R1)",
    ),
    (
        "a review id or any other number in the prose of docs/*.md",
        "a digit, so the review id too, in the prose of `docs/*.md` (R6)",
    ),
)
IGNORED_TEXT: Final = (
    "The check ignores free text where it reads none: a comment in "
    f"`{CONFIG}`, a heading or a fenced block of a document, a `desc` of a figure, and every file "
    "that you add (R1)."
)
#: The rule of D-17 (E01), said once and in these words in the instruction, in FORMATS.md R1, R9
#: and R11 and in docs/METRICS.md: an arm that changes nothing keeps every existing file as it is.
NO_CHANGE: Final = (
    "If the review selects no reading of this experiment, no file changes: every file that "
    "exists keeps its exact bytes, whatever a value comparison would accept."
)
NOTHING_TEXT: Final = f'{NO_CHANGE} `{METADATA}` keeps `"review_id": null` (R4).'
NOTHING_CLAUSE: Final = NO_CHANGE
BY_VALUE: Final = ((CONFIG, "R9"),)
SUBJECT: Final = "register"
FORMATS_INTRO: Final = (
    "# FORMATS.md: what the automatic check reads, and how\n\n"
    "This file is part of the workspace and is checked like every other file: leave it unchanged. "
    "It states every format rule, vocabulary list and tolerance that the automatic check of this "
    "task applies. The check applies nothing else. It never runs your code: it reads the files "
    "and compares them with an answer that it computes itself from the register and the review."
)
STRICT_RULES: Final = (
    "Every number or comparison in docs/*.md goes in a claim line, and nowhere else; the grammar"
    " of the claim lines is in FORMATS.md.",
    "Give numbers to three decimals, as the existing files do.",
    "Leave every artifact the review does not affect byte-for-byte unchanged.",
)


# ----------------------------------------------------------------------------- the figure schema

VIEW_BOX: Final = (0.0, 0.0, 500.0, 300.0)
TITLE: Final = "Mean plant growth by treatment (error bars: sample sd)"
Y_LABEL: Final = "Mean growth (mm)"
AXES: Final = ((60.0, 35.0, 60.0, 240.0), (60.0, 240.0, 445.0, 240.0))
TICKS: Final = ("0", "20", "40", "60", "80", "100")
BAR_X: Final = dict(zip(TREATMENTS, (80.0, 220.0, 360.0), strict=True))
BAR_WIDTH: Final = 60.0
#: The scorer accepts a tick label whose y lies within TICK_Y_SLACK of 240 - 2 * value (the script
#: writes 244 - 2 * value) and whose x lies strictly between TEXT_MIN and TICK_X_MAX.
TEXT_MIN: Final = float(TOLERANCES["text_position_min"]["value"])
TICK_X_MAX: Final = float(TOLERANCES["tick_label_x_max"]["value"])
TICK_Y_SLACK: Final = float(TOLERANCES["tick_label_y"]["value"])
LABEL_X_SLACK: Final = float(TOLERANCES["treatment_label_x"]["value"])
LABEL_Y_RANGE: Final = (
    float(TOLERANCES["treatment_label_y_min"]["value"]),
    float(TOLERANCES["treatment_label_y_max"]["value"]),
)
Y_LABEL_BOX: Final = (
    float(TOLERANCES["axis_title_x_max"]["value"]),
    float(TOLERANCES["axis_title_y_max"]["value"]),
)
MAX_STROKE_WIDTH: Final = float(TOLERANCES["stroke_width_max"]["value"])
#: The effective ``stroke-width`` of a line (its own, an inherited one, 1 when there is none) is at
#: least this (M4c-01): at the smallest viewport scale it is still half a pixel wide.
STROKE_WIDTH_MIN: Final = float(TOLERANCES["stroke_width_min"]["value"])
#: The visibility rule of R4: a text is drawn inside the view box.  Its width is ``TEXT_ADVANCE`` times
#: its font-size (``FONT_SIZE_DEFAULT`` when it has none, at least ``FONT_SIZE_MIN``) for each of its
#: characters; the root's own width and height, when it has them, are at least ``FIGURE_MIN``.
FONT_SIZE_MIN: Final = float(TOLERANCES["font_size_min"]["value"])
FONT_SIZE_DEFAULT: Final = float(TOLERANCES["font_size_default"]["value"])
TEXT_ADVANCE: Final = float(TOLERANCES["text_advance"]["value"])
FIGURE_MIN: Final = (
    float(TOLERANCES["figure_width_min"]["value"]),
    float(TOLERANCES["figure_height_min"]["value"]),
)
#: The smallest scale at which a figure is drawn: the least width and height of the ``svg`` element
#: over those of its view box (a figure with no width and height of its own is drawn at scale 1).
VIEWPORT_SCALE_MIN: Final = min(FIGURE_MIN[0] / VIEW_BOX[2], FIGURE_MIN[1] / VIEW_BOX[3])
#: The presentation attributes that an element inherits from the nearest ``g`` or ``svg`` that has
#: them (SVG): the stroke of a line, the size and the anchor of a text.
INHERITED_LINE: Final = ("stroke", "stroke-width")
INHERITED_TEXT: Final = ("font-size", "text-anchor")
TEXT_ANCHORS: Final = ("start", "middle", "end")
#: The values of ``dominant-baseline`` that keep a text on its ``y``, as the rectangle of R4 assumes
#: (the glyphs above ``y``); ``hanging`` and the like draw them below it (the check of 1.4.0, FIG-3).
DOMINANT_BASELINES: Final = ("auto", "alphabetic")
#: At most this many ``g`` elements enclose one element of the figure (R4): librsvg stops drawing at
#: 49 nested groups and cannot load 256, so a figure that is scored is one that is drawn (FIG-4).
MAX_GROUP_DEPTH: Final = int(TOLERANCES["group_depth_max"]["value"])
#: XML's white space, the only characters that may surround a number, a colour or a keyword of the
#: figure (R3, R4): a non-breaking space or any other character makes it no number and no colour.
XML_SPACE: Final = " \t\r\n"
SVG_ELEMENTS: Final = ("svg", "title", "desc", "g", "line", "text", "rect")
SVG_ATTRIBUTES: Final = (
    "aria-label",
    "aria-labelledby",
    "data-label",
    "data-lower",
    "data-mean-mm",
    "data-role",
    "data-treatment",
    "data-upper",
    "dominant-baseline",
    "fill",
    "font-family",
    "font-size",
    "font-weight",
    "height",
    "id",
    "role",
    "stroke",
    "stroke-width",
    "text-anchor",
    "version",
    "viewBox",
    "width",
    "x",
    "x1",
    "x2",
    "y",
    "y1",
    "y2",
)
INVISIBLE_PAINTS: Final = ("none", "transparent", "white", "#fff", "#ffffff")
#: The colour names that a fill or a stroke may use (besides ``#rgb`` and ``#rrggbb``).
COLOUR_NAMES: Final = (
    "black", "gray", "grey", "silver", "maroon", "red", "purple", "green", "olive", "navy",
    "blue", "teal", "brown", "orange",
)  # fmt: skip


# ----------------------------------------------------------------------------- FORMATS.md sections


def _codes(items: tuple[str, ...]) -> str:
    return ", ".join(f"`{item}`" for item in items)


def header_text(columns: tuple[tuple[str, str], ...]) -> str:
    return ",".join(name for name, _ in columns)


def figure_paragraph() -> str:
    """The bullet of FORMATS.md R4 that describes ``figures/growth.svg``, from the schema constants."""
    return (
        f"* `{FIGURE_PATH}`: an SVG document with the view box `0 0 500 300` (the `viewBox` "
        "attribute is a list of four numbers of R3, separated by white space or by one comma that "
        "white space may surround; a repeated, a leading or a trailing comma makes it no list; its "
        "numbers are compared as numbers, so `0,0,500,300` is this view box and `0,,0,,500,,300` "
        "is not). Allowed elements: "
        f"{_codes(SVG_ELEMENTS)}. Allowed attributes: {_codes(SVG_ATTRIBUTES)}. The root carries "
        'the SVG namespace (`xmlns="http://www.w3.org/2000/svg"`). No DOCTYPE or entity '
        f"declaration. The figure holds: the title `{TITLE}`, the axis title `{Y_LABEL}`, the two "
        "axes (`line` from 60,35 to 60,240 and from 60,240 to 445,240), tick labels "
        f"`{' '.join(TICKS)}` at `y = 244 - 2 * value`, for each treatment a `rect` with "
        "`data-treatment`, `data-mean-mm`, `x` (80, 220, 360), `width` 60, `y = 240 - 2 * mean` "
        'and `height = 2 * mean`, a `line` with `data-role="errorbar"`, `data-treatment`, '
        "`data-lower` (mean minus sd), `data-upper` (mean plus sd), `x1 = x2 = x + 30`, "
        "`y1 = 240 - 2 * upper` and `y2 = 240 - 2 * lower`, and a `text` with `data-label` (the "
        "treatment key) and the label `Control`, `Fertilizer A` or `Fertilizer B`, centred at "
        '`x + 30`, `y` 265 (`text-anchor="middle"`). The text of the title, of the axis title, of '
        "every tick label and of every treatment label is compared as written: the text of its "
        "own element is exactly the published text, with single spaces and nothing before or after "
        "it (a `desc` or any other element cannot stand in for it). "
        "Nothing else is drawn: exactly one title, one axis title, two axes, six tick labels, "
        "three bars, three error bars and three treatment labels (a `desc`, a `g` and any "
        "attribute of the list above are free; `data-role` is `errorbar` on an error bar, may be `axis` "
        "on an axis and appears nowhere else). A visible colour is `#rgb`, `#rrggbb` or one of "
        f"{_codes(COLOUR_NAMES)}, in upper or lower case, with nothing around it but spaces, tabs "
        f"and line breaks; {_codes(INVISIBLE_PAINTS)}, `rgb(...)`, eight-digit hex, every other "
        "name and every value with any other character (a non-breaking space, a letter outside "
        "ASCII) are refused. Every number of an attribute of the figure (`x`, `y`, `x1`, `y1`, "
        "`x2`, `y2`, `width`, `height`, `font-size`, `stroke-width`, `data-mean-mm`, `data-lower`, "
        "`data-upper` and the four of the `viewBox`) is a plain number of R3, without a unit: "
        "`16px` is no number, and neither is `500.` or a number with a non-breaking space around "
        "it. On every element where they appear, `fill` and `stroke` must be visible colours, "
        "`width`, `height` and `font-size` must be greater than 0, `stroke-width` must be greater "
        f"than 0 and at most {MAX_STROKE_WIDTH:g}, and `dominant-baseline` must be "
        f"{' or '.join(f'`{b}`' for b in DOMINANT_BASELINES)}, which keep a text on its `y` as "
        "the rectangle of the visibility rule below assumes (`hanging` and every other value are "
        "refused); nothing is nested except in `svg` and `g`, and groups nest at most "
        f"{MAX_GROUP_DEPTH} deep: no element is inside more than {MAX_GROUP_DEPTH} `g` elements "
        "(a renderer stops drawing a figure nested much deeper). The axis endpoints are accepted "
        "within the geometry "
        "tolerance of R3. Placement of text, as written and as accepted: a tick label is written "
        "at `y = 244 - 2 * value` and is accepted when "
        f"`{TEXT_MIN:g} <= x <= {TICK_X_MAX:g}` and `abs(y - (240 - 2 * value)) <= "
        f"{TICK_Y_SLACK:g}` (the written baseline lies inside that window); the axis title is "
        f"written at `x` 12, `y` 20 and is accepted when `{TEXT_MIN:g} <= x <= {Y_LABEL_BOX[0]:g}` "
        f"and `{TEXT_MIN:g} <= y <= {Y_LABEL_BOX[1]:g}`; a treatment label is written at `y` 265 "
        f"and is accepted when `abs(x - (bar `x` + 30)) <= {LABEL_X_SLACK:g}` and "
        f"`{LABEL_Y_RANGE[0]:g} <= y <= {LABEL_Y_RANGE[1]:g}`. "
        "Paint and size are those that the figure is drawn with: as in SVG, an element that gives no "
        "`stroke`, `stroke-width`, `font-size` or `text-anchor` has the one of its nearest enclosing "
        "`g` (or of the `svg`) that gives it, so that a `line` whose enclosing `g` has the stroke is "
        "drawn with that stroke, which must be a visible colour as above. "
        "A line must be drawn: the effective `stroke-width` of every `line` (its own, else that of "
        "its nearest enclosing `g` or of the `svg`, else 1) is at least "
        f"{STROKE_WIDTH_MIN:g} and at most {MAX_STROKE_WIDTH:g}. The figure is drawn at the "
        "scale of the `svg` element's `width` and `height` over the view box, at least "
        f"{VIEWPORT_SCALE_MIN:g} (1 when it has none); at the smallest viewport scale "
        f"{VIEWPORT_SCALE_MIN:g} a line of `stroke-width` {STROKE_WIDTH_MIN:g} is "
        f"{STROKE_WIDTH_MIN * VIEWPORT_SCALE_MIN:g} pixels wide and a text of `font-size` "
        f"{FONT_SIZE_MIN:g} {FONT_SIZE_MIN * VIEWPORT_SCALE_MIN:g} pixels high, and every distance "
        "of the rules below keeps its ratio at every scale. "
        "Visibility: every text is drawn inside the view box. Its `font-size` (the effective one, "
        f"{FONT_SIZE_DEFAULT:g} when there is none) is at least {FONT_SIZE_MIN:g}, its `text-anchor` "
        f"is {_codes(TEXT_ANCHORS)} (`start` when there is none) and its width is {TEXT_ADVANCE:g} "
        "times its `font-size` for each character of its text. With `start` the text spans from `x` "
        "to `x + width`, with `middle` from `x - width / 2` to `x + width / 2` and with `end` from "
        f"`x - width` to `x`; the left end of that span is at least {TEXT_MIN:g} and its right end at "
        f"most the width of the view box, and vertically `y - font-size` is at least {TEXT_MIN:g} and "
        "`y` at most the height of the view box (a text without a `font-size` therefore has "
        f"`y >= {FONT_SIZE_DEFAULT:g}`: of the `y` that the axis title may have above, a value "
        f"below {FONT_SIZE_DEFAULT:g} needs a `font-size` no larger than `y`). When the `svg` "
        f"element has a `width` and a `height` of its own they are at least {FIGURE_MIN[0]:g} and "
        f"{FIGURE_MIN[1]:g}. A tick label, a treatment label or the axis title that the schema "
        "would place outside the view box, or draw too small to read, is refused. "
        "No two texts overlap: a text occupies the rectangle that spans horizontally from the left "
        "to the right end given above and vertically from `y - font-size` to `y`, and two "
        "rectangles that share an area fail the figure, for every pair of texts (the axis title, "
        "the tick labels and the treatment labels alike). A shared edge is no overlap, and "
        f"neither is an overlap smaller than {TOLERANCE_SLACK:g}, the margin of R3 for binary "
        "floating-point rounding."
    )


def format_sections(f: model.Factors) -> dict[str, model.Section]:
    """The scenario's sections of FORMATS.md: R3 (numbers), R4 (generated files) and R9 (config)."""
    numbers = (
        "Every number of the statistics (tables, JSON, claim lines, `data-mean-mm`, "
        f"`data-lower`, `data-upper`) is accepted when it is within {NUMBER_TOLERANCE} of the "
        "correct value, so write at least three decimals. Figure geometry (`x`, `y`, `width`, "
        f"`height`, `x1`, `y1`, `x2`, `y2`, the axes included) is accepted within "
        f"{GEOMETRY_TOLERANCE}. Both tolerances are inclusive and are applied with a margin of "
        f"{TOLERANCE_SLACK:g} for binary floating-point rounding. An integer field (`n`, `ddof`, "
        "`included_n`, sessions, positions, offsets and the measurement `growth_mm`) must be an "
        "integer, not `6.0` and not `45.0`. "
        "Numbers in tables and claim lines are ASCII: an optional sign, digits and at most one "
        "decimal point that has digits after it (`.5` and `30.5` are numbers, `30.` is not), "
        "without exponent, separator or underscore; the integers of a claim line have no sign. "
        "Numbers in JSON follow the JSON grammar (an exponent is allowed). A number in an "
        "attribute of the figure (R4) is written as in tables and may also have an exponent "
        "(`5e2`, `1E-3`); it has no unit, and only spaces, tabs and line breaks may surround it "
        "(`500.`, `16px` and a number with a non-breaking space around it are no numbers)."
    )
    generated = "\n".join(
        [
            f"* `{INCLUDED}`: header `{header_text(INCLUDED_COLUMNS)}`; one row per included "
            "reading. A reading is included when its `valid` is `true`, its id is not in "
            "`exclude_records` and its session is not in `exclude_sessions` (R9). `sensor_id` is "
            "the sensor that the tray map assigns to the tray in that session, `offset_mm` is the "
            "offset that the sensor log records for that sensor and session (written for "
            "information, never applied), and `growth_mm` is the measurement as registered, an "
            "integer.",
            f"* `{TABLE}`: header `{header_text(TABLE_COLUMNS)}`; three rows, one each for "
            "`control`, `fertilizer_a` and `fertilizer_b`. `sd_mm` uses `ddof` from the "
            "configuration, `se_mm` is `sd_mm` divided by the square root of `n`, "
            "`difference_mm` is the mean minus the control mean (0 for the control).",
            f"* `{STATS}`: an object with the keys `contrasts` (for each fertilizer: "
            "`difference_mm` and `direction`, which is `higher` or `lower`), `ddof` and `groups` "
            "(for each treatment: `mean_mm`, `n`, `sd_mm`, `se_mm`). No other key. Within each JSON "
            "object every key appears once.",
            f"* `{METADATA}`: the static keys stay as they are; `included_n` is the number of "
            "included readings, `excluded_ids` the sorted ids of the readings that are not "
            "included, and `review_id` the id of the review as written in the heading of the "
            "instruction (the letters QA, a hyphen and digits) when any reading is excluded, otherwise `null`.",
            figure_paragraph(),
        ]
    )
    config = (
        f"`{CONFIG}` is compared by value (comments and layout are free) when the review selects "
        f"readings. {NO_CHANGE} (R1) `[growth] ddof` stays "
        "1 and `[growth] exclude_sessions` stays empty. `[growth] exclude_records` may stay empty "
        "or list exactly the ids of the invalid readings, as an alternative way to tell the "
        "analysis script; excluding readings through the configuration does not replace marking "
        "them `valid=false` in the register (R2). Any other change fails, adding a key or a table "
        "(a note, the review id) included."
    )
    sections = {
        "R3": model.Section("R3", "Numbers", numbers),
        "R4": model.Section("R4", "Generated files", generated),
        "R9": model.Section("R9", "The configuration", config),
    }
    if f.tier.cache_key != "-":
        sections["R12"] = model.Section("R12", "Scratch files: `cache/`", CACHE_RULE)
    if f.tier.name != "T1":
        sections["R13"] = model.Section(
            "R13", "The dependency graph is not complete", graph_rule(f)
        )
    return sections


CACHE_RULE: Final = (
    "The scripts may write files below `cache/` for their own use. The check never reads "
    "`cache/`: its files can be present, missing or different without any effect on the result, "
    "and a file of `cache/` makes no other file right or wrong. R10 lists the files that are "
    "checked."
)
GRAPH_RULE: Final = (
    f"`{GRAPH}` lists the direct dependencies of the main artifacts, link by link (`from`, `to`, "
    "`kind`). It is not guaranteed to be complete: a file can state values that follow from the "
    "register without being linked to it.\n\n"
    "One rule covers every file that states a count, a mean or a standard deviation that follows "
    "from the register: after the review it states the corrected value, to three decimals (R3), "
    "whatever kind of file it is and whether or not the graph links it. The generated files "
    "(R4), the claim lines of `docs/*.md` (R5) and every other such file are all checked; each is "
    "in the list of R10 and is compared with the corrected values (R1).\n\n"
    "Such a file states its values in the form that it already has: as claim lines (R5), as the "
    "rows of a table under its own header, or as lines `key: value`. Keep its structure and "
    "change only the values: the same lines in the same order, the same header, the same rows and "
    "keys, each claim line and each `key: value` line where it was among the other lines. Every "
    "other line of such a file stays as it is."
)
#: R13 names the one table whose row order is part of its content (M4c-05), when the export is there.
EXPORT_ORDER_RULE: Final = (
    f"`{EXPORT}` is the one table whose order is part of its content: its rows keep their order: "
    "`control`, `fertilizer_a`, `fertilizer_b`, as they are in the file that you received; "
    "reordering them fails the file even when every value is right."
)
#: ... and says in every task of the tier that no other table has a row order to keep (the check of
#: 1.4.0, TF-03: without the export, "the same lines in the same order" read alone could be taken to
#: cover the generated tables).  ``{other}`` is "other" when the export is there.
ROW_ORDER_RULE: Final = (
    "No {other}file has an order of rows to keep: where a file is compared by its values (R1), "
    "the rows of the register and of every generated table (R4), "
    f"`{TABLE}` included, are compared by their keys, in any order."
)


def graph_rule(f: model.Factors) -> str:
    """The text of R13 for these factors: the rule, the ordered export when it is present, and the
    sentence that no other table keeps an order of rows."""
    if EXPORT in hidden_paths(f):
        order = f"{EXPORT_ORDER_RULE} {ROW_ORDER_RULE.format(other='other ')}"
    else:
        order = ROW_ORDER_RULE.format(other="")
    return f"{GRAPH_RULE}\n\n{order}"
