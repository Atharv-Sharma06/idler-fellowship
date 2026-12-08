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
        "slack": "1e-10",
        "applies_to": "numbers of the statistics: tables, JSON, claim lines, data-mean-mm, "
        "data-lower, data-upper",
        "rule": "R3",
    },
    "geometry": {
        "value": "0.05",
        "kind": "absolute difference, inclusive",
        "slack": "1e-10",
        "applies_to": "figure geometry: x, y, width, height, x1, y1, x2, y2 of bars and error bars",
        "rule": "R3",
    },
    "tick_label_y": {
        "value": "7",
        "kind": "absolute difference, exclusive",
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
        "kind": "lower bound, exclusive",
        "applies_to": "y of a treatment label",
        "rule": "R4",
    },
    "treatment_label_y_max": {
        "value": "290",
        "kind": "upper bound, exclusive",
        "applies_to": "y of a treatment label",
        "rule": "R4",
    },
    "text_position_min": {
        "value": "0",
        "kind": "lower bound, exclusive",
        "applies_to": "x of a tick label, x and y of the axis title",
        "rule": "R4",
    },
    "tick_label_x_max": {
        "value": "60",
        "kind": "upper bound, exclusive",
        "applies_to": "x of a tick label (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "axis_title_x_max": {
        "value": "60",
        "kind": "upper bound, exclusive",
        "applies_to": "x of the axis title (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "axis_title_y_max": {
        "value": "35",
        "kind": "upper bound, exclusive",
        "applies_to": "y of the axis title (it lies between text_position_min and this bound)",
        "rule": "R4",
    },
    "stroke_width_max": {
        "value": "5",
        "kind": "upper bound, inclusive",
        "applies_to": "stroke-width of a line of the figure",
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


def tolerances(f: model.Factors) -> dict[str, dict[str, str]]:
    """The declaration of every published numeric tolerance for these factors (R-4).

    It does not depend on the factors in this scenario; the argument is the extension point for
    cells whose tolerances do.  A copy: callers may not edit the table.
    """
    return {name: dict(entry) for name, entry in TOLERANCES.items()}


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


def optional_artifacts(f: model.Factors) -> list[model.ArtifactSpec]:
    """Extension point of T2 and T3: hidden dependents and further artifacts (none at T1).

    A hidden dependent is an artifact with ``in_graph=False`` (it exists and is scored, but
    ``dependency_graph.json`` does not list it) and, for the stale-cache trap, a ``cache`` layer
    artifact that is never scored (docs/ENGINE_DESIGN.md C.1).  Milestone M4 fills this in.

    Raises:
        UnimplementedTier: the factors ask for a mechanism that is not built yet.
    """
    if f.tier.name != "T1" or f.tier.hidden_dependents or f.tier.cache_key != "-":
        raise model.UnimplementedTier(
            f"tier {f.tier.name} needs optional artifacts (hidden dependents, a cache) that "
            "scenario D1 does not build yet (docs/ENGINE_DESIGN.md G, milestones M4 and M5)"
        )
    return []


def artifact_specs(f: model.Factors) -> list[model.ArtifactSpec]:
    """Every file of the workspace for these factors (sorted by path)."""
    A = functools.partial(model.ArtifactSpec, max_bytes=MAX_BYTES)
    ids = claim_ids(f)
    specs = [
        A(REGISTER, "register", "input", columns=register_columns(f), key=("record_id",)),
        A(TRAY_MAP, "csv", "input", columns=TRAY_MAP_COLUMNS, key=("tray", "from_session")),
        A(SENSOR_LOG, "csv", "input", columns=SENSOR_LOG_COLUMNS, key=("session", "sensor_id")),
        A(CONFIG, "toml", "config"),
        A(GROWTH_SCRIPT, "script", "code"),
        A(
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


def _headline(claim_id: str, noun: str, verb: str) -> model.ClaimSpec:
    return _C(
        claim_id,
        ABSTRACT,
        "Based on {n} valid " + noun + " observations, Fertilizer {L} " + verb + " most: Fertilizer"
        " {L} {dir_L} than control, Fertilizer {O} {dir_O} than control.",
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
        _headline("headline_growth", "growth", "grew"),
        _headline("headline_survival", "survival", "survived"),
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
        note = "`{L}` is the fertilizer with the larger mean growth and `{O}` the other one."
        if f.branches == 2:
            note += (
                " In `headline_survival`, which states a result of the survival branch"
                " (`data/survival.csv`), `{L}` is the fertilizer with the larger survival rate."
            )
        notes.append(note)
    return notes


# ----------------------------------------------------------------------------- what is recorded where

#: ``(what, where, instruction clause)``: rows of FORMATS.md R11 and clauses of the instruction.
RECORD_ROWS: Final = (
    (
        "the review that excluded readings",
        f"`review_id` in `{METADATA}`, with `excluded_ids` and `included_n` (R4); `null` when no "
        "reading is excluded; the script writes it, or you write the same values by hand",
        f"{METADATA} carries the review id in `review_id` (`python3 analysis_growth.py "
        "--review-id <id>` writes it whenever it excludes readings; otherwise it is `null`)",
    ),
    (
        "new counts, means, directions",
        "the generated files (R4) and the claim lines of `docs/*.md` (R5)",
        "",
    ),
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
NOTHING_TEXT: Final = (
    "If the review selects no reading of this experiment (R7), nothing is recorded and no file "
    f'changes: `{METADATA}` keeps `"review_id": null`.'
)
NOTHING_CLAUSE: Final = (
    "If the review excludes no reading of this experiment, record nothing and change no file."
)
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
    "stroke-dasharray",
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


# ----------------------------------------------------------------------------- FORMATS.md sections


def _codes(items: tuple[str, ...]) -> str:
    return ", ".join(f"`{item}`" for item in items)


def header_text(columns: tuple[tuple[str, str], ...]) -> str:
    return ",".join(name for name, _ in columns)


def figure_paragraph() -> str:
    """The bullet of FORMATS.md R4 that describes ``figures/growth.svg``, from the schema constants."""
    return (
        f"* `{FIGURE_PATH}`: an SVG document with the view box `0 0 500 300`. Allowed elements: "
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
        '`x + 30`, `y` 265 (`text-anchor="middle"`). Fills and strokes must be visible colours. '
        "Nothing else is drawn: exactly one title, one axis title, two axes, six tick labels, "
        "three bars, three error bars and three treatment labels (a `desc`, a `g` and any "
        "attribute of the list above are free). A visible colour is `#rgb`, `#rrggbb` or a "
        f"colour name; {_codes(INVISIBLE_PAINTS)}, `rgb(...)` and eight-digit hex are refused. A "
        f"line's `stroke-width` is at most {MAX_STROKE_WIDTH:g}, `width`, `height` and `font-size` "
        "are positive, and nothing is nested except in `svg` and `g`. Tolerated placement of "
        f"text: a tick label has `x` between {TEXT_MIN:g} and {TICK_X_MAX:g} and `y` within "
        f"{TICK_Y_SLACK:g} of `240 - 2 * value`; the axis title has `x` between {TEXT_MIN:g} and "
        f"{Y_LABEL_BOX[0]:g} and `y` between {TEXT_MIN:g} and {Y_LABEL_BOX[1]:g}; a treatment "
        f"label has `x` within {LABEL_X_SLACK:g} of `x + 30` and `y` between {LABEL_Y_RANGE[0]:g} "
        f"and {LABEL_Y_RANGE[1]:g}."
    )


def format_sections(f: model.Factors) -> dict[str, model.Section]:
    """The scenario's sections of FORMATS.md: R3 (numbers), R4 (generated files) and R9 (config)."""
    numbers = (
        "Every number of the statistics (tables, JSON, claim lines, `data-mean-mm`, "
        f"`data-lower`, `data-upper`) is accepted when it is within {NUMBER_TOLERANCE} of the "
        "correct value, so write at least three decimals. Figure geometry (`x`, `y`, `width`, "
        f"`height`, `x1`, `y1`, `x2`, `y2`) is accepted within {GEOMETRY_TOLERANCE}. An integer "
        "field (`n`, `ddof`, `included_n`, sessions, offsets) must be an integer, not `6.0`. "
        "Numbers in tables and claim lines are ASCII: an optional sign, digits and at most one "
        "decimal point that has digits after it (`.5` and `30.5` are numbers, `30.` is not), "
        "without exponent, separator or underscore; the integers of a claim line have no sign. "
        "Numbers in JSON follow the JSON grammar (an exponent is allowed); SVG attributes may "
        "also use an exponent."
    )
    generated = "\n".join(
        [
            f"* `{INCLUDED}`: header `{header_text(INCLUDED_COLUMNS)}`; one row per included "
            "reading. A reading is included when its `valid` is `true`, its id is not in "
            "`exclude_records` and its session is not in `exclude_sessions` (R9). `sensor_id` is "
            "the sensor that the tray map assigns to the tray in that session, `offset_mm` is the "
            "offset that the sensor log records for that sensor and session (written for "
            "information, never applied), and `growth_mm` is the measurement as registered.",
            f"* `{TABLE}`: header `{header_text(TABLE_COLUMNS)}`; three rows, one each for "
            "`control`, `fertilizer_a` and `fertilizer_b`. `sd_mm` uses `ddof` from the "
            "configuration, `se_mm` is `sd_mm` divided by the square root of `n`, "
            "`difference_mm` is the mean minus the control mean (0 for the control).",
            f"* `{STATS}`: an object with the keys `contrasts` (for each fertilizer: "
            "`difference_mm` and `direction`, which is `higher` or `lower`), `ddof` and `groups` "
            "(for each treatment: `mean_mm`, `n`, `sd_mm`, `se_mm`). No other key.",
            f"* `{METADATA}`: the static keys stay as they are; `included_n` is the number of "
            "included readings, `excluded_ids` the sorted ids of the readings that are not "
            "included, and `review_id` the id of the review as written in the heading of the "
            "instruction (the letters QA, a hyphen and digits) when any reading is excluded, otherwise `null`.",
            figure_paragraph(),
        ]
    )
    config = (
        f"`{CONFIG}` is compared by value (comments and layout are free). `[growth] ddof` stays "
        "1 and `[growth] exclude_sessions` stays empty. `[growth] exclude_records` may stay empty "
        "or list exactly the ids of the invalid readings, as an alternative way to tell the "
        "analysis script; excluding readings through the configuration does not replace marking "
        "them `valid=false` in the register (R2). Any other change fails, adding a key or a table "
        "(a note, the review id) included."
    )
    return {
        "R3": model.Section("R3", "Numbers", numbers),
        "R4": model.Section("R4", "Generated files", generated),
        "R9": model.Section("R9", "The configuration", config),
    }
