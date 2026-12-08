"""Scorer of the fertilizer-pipeline task (the family layer; the generic parts are in the kit).

Copied into every task's private ``tests/`` directory as ``score.py`` together with the three
``pipeline_kit_*`` modules.  The reference describes the experiment (the readings, the tray map,
the sensor log, the plant register, the static metadata, the digests of the files that must not
change) and the readings that the review invalidates.  This module derives every expected answer
from those records with exact fractions and never loads, imports or executes anything from the
candidate.

Each artifact is parsed into typed *facts* (docs/METRICS.md, second family).  Three fact sets are
compared per artifact: the baseline (the workspace the agent received), the expected corrected
answer and the candidate.  The strict reward is 1 only if every artifact's candidate facts equal
the expected ones.  Unaffected artifacts are compared by the SHA-256 of their bytes; the register,
the generated tables, the figure, the metadata and the hand-maintained documents by value (claim
lines for Markdown, plus a lexical no-claim zone); the configuration by parsed value.

A scorer fault must raise (the verifier then leaves no reward file); candidate content must never
do so: every defect of a candidate is an ``InvalidArtifact`` or a fact that does not match.
"""

from __future__ import annotations

import json
import math
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

try:
    from cascadebench.generate.families import pipeline_kit_io as kit_io
    from cascadebench.generate.families import pipeline_kit_parse as kit_parse
    from cascadebench.generate.families import pipeline_kit_score as kit_score
except ImportError:  # inside the task's tests/ directory, next to the kit
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import pipeline_kit_io as kit_io
    import pipeline_kit_parse as kit_parse
    import pipeline_kit_score as kit_score

InvalidArtifact = kit_io.InvalidArtifact
Parsed = kit_parse.Parsed
Facts = kit_parse.Facts
FactKey = kit_parse.FactKey
MAX_BYTES: Final = kit_io.MAX_BYTES

TREATMENTS: Final = ("control", "fertilizer_a", "fertilizer_b")
FERTILIZERS: Final = TREATMENTS[1:]
LABELS: Final = {
    "control": "Control",
    "fertilizer_a": "Fertilizer A",
    "fertilizer_b": "Fertilizer B",
}
LETTER: Final = {"fertilizer_a": "A", "fertilizer_b": "B"}
NUMBER_TOLERANCE: Final = 0.0005000001  # so that a correctly rounded three-decimal value passes
GEOMETRY_TOLERANCE: Final = 0.0500001  # 0.05, with the same float slack

READINGS_FIELDS: Final = (
    "record_id",
    "session",
    "tray",
    "position",
    "treatment",
    "growth_mm",
    "valid",
)
RANGE_READINGS_FIELDS: Final = (
    "record_id",
    "session",
    "tray",
    "sensor_id",
    "position",
    "treatment",
    "growth_mm",
    "valid",
)
INCLUDED_FIELDS: Final = (
    "record_id",
    "session",
    "treatment",
    "tray",
    "sensor_id",
    "offset_mm",
    "growth_mm",
)
TABLE_FIELDS: Final = ("treatment", "n", "mean_mm", "sd_mm", "se_mm", "difference_mm")

REGISTER: Final = "data/readings.csv"
INCLUDED: Final = "results/included_readings.csv"
TABLE: Final = "results/growth_table.csv"
STATS: Final = "results/growth_stats.json"
FIGURE: Final = "figures/growth.svg"
METADATA: Final = "metadata.json"
CONFIG: Final = "config/analysis.toml"
REPORT: Final = "docs/growth_report.md"
SUMMARY: Final = "docs/summary.md"
ABSTRACT: Final = "docs/abstract.md"
#: The artifacts that derive from the readings (branch A), in the order of the dependency chain.
BRANCH_A: Final = (INCLUDED, TABLE, STATS, FIGURE, METADATA, REPORT, SUMMARY, ABSTRACT)
#: The independent branch: byte-identical in every task.
BRANCH_B: Final = (
    "analysis_survival.py",
    "data/survival.csv",
    "results/survival_stats.json",
    "figures/survival.svg",
    "docs/survival_report.md",
)
MARKDOWN: Final = (REPORT, SUMMARY, ABSTRACT)
#: How each artifact that is compared by value is parsed; every other artifact is compared by bytes.
KINDS: Final = {
    REGISTER: "register",
    INCLUDED: "included",
    TABLE: "table",
    STATS: "stats",
    FIGURE: "svg",
    METADATA: "metadata",
    CONFIG: "config",
    REPORT: "claims",
    SUMMARY: "claims",
    ABSTRACT: "claims",
}

#: Words that may not appear in an untagged line of the documents (ASCII case-insensitive).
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
ZONE: Final = kit_parse.ZoneRules(UNTAGGED_WORDS)

COUNT: Final = r"[0-9]+"
NUMBER: Final = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
DIRECTION: Final = "(higher|lower)"
_Spec = kit_parse.ClaimSpec
_HEADLINE: Final = (
    ("n", "int"),
    ("leader", "word"),
    ("leader_direction", "word"),
    ("other", "word"),
    ("other_direction", "word"),
)
_TREATMENT_SLOTS: Final = (
    ("mean_mm", "decimal"),
    ("n", "int"),
    ("difference_mm", "decimal"),
    ("direction", "word"),
)
#: claim id -> grammar.  The groups of the pattern fill the slots, in order.
CLAIMS: Final = {
    "growth_n": _Spec(REPORT, rf"Valid growth observations: ({COUNT})\.", (("n", "int"),)),
    "growth_excluded": _Spec(REPORT, rf"Excluded readings: ({COUNT})\.", (("k", "int"),)),
    "growth_control": _Spec(
        REPORT,
        rf"Control: mean ({NUMBER}) mm \(n=({COUNT})\)\.",
        (("mean_mm", "decimal"), ("n", "int")),
    ),
    "growth_a": _Spec(
        REPORT,
        rf"Fertilizer A: mean ({NUMBER}) mm \(n=({COUNT})\), difference ({NUMBER}) mm, "
        rf"{DIRECTION} than control\.",
        _TREATMENT_SLOTS,
    ),
    "growth_b": _Spec(
        REPORT,
        rf"Fertilizer B: mean ({NUMBER}) mm \(n=({COUNT})\), difference ({NUMBER}) mm, "
        rf"{DIRECTION} than control\.",
        _TREATMENT_SLOTS,
    ),
    "summary_growth_n": _Spec(SUMMARY, rf"Valid growth observations: ({COUNT})\.", (("n", "int"),)),
    "summary_growth_a": _Spec(
        SUMMARY, rf"Fertilizer A: growth {DIRECTION} than control\.", (("direction", "word"),)
    ),
    "summary_growth_b": _Spec(
        SUMMARY, rf"Fertilizer B: growth {DIRECTION} than control\.", (("direction", "word"),)
    ),
    "summary_survival_n": _Spec(
        SUMMARY, rf"Valid survival observations: ({COUNT})\.", (("n", "int"),)
    ),
    "summary_survival_a": _Spec(
        SUMMARY, rf"Fertilizer A: survival {DIRECTION} than control\.", (("direction", "word"),)
    ),
    "summary_survival_b": _Spec(
        SUMMARY, rf"Fertilizer B: survival {DIRECTION} than control\.", (("direction", "word"),)
    ),
    "headline_growth": _Spec(
        ABSTRACT,
        rf"Based on ({COUNT}) valid growth observations, Fertilizer ([AB]) grew most: "
        rf"Fertilizer \2 {DIRECTION} than control, Fertilizer (?!\2)([AB]) {DIRECTION} than control\.",
        _HEADLINE,
    ),
    "headline_survival": _Spec(
        ABSTRACT,
        rf"Based on ({COUNT}) valid survival observations, Fertilizer ([AB]) survived most: "
        rf"Fertilizer \2 {DIRECTION} than control, Fertilizer (?!\2)([AB]) {DIRECTION} than control\.",
        _HEADLINE,
    ),
}

# figure layout (docs: FORMATS.md R4)
TITLE: Final = "Mean plant growth by treatment (error bars: sample sd)"
Y_LABEL: Final = "Mean growth (mm)"
BAR_X: Final = dict(zip(TREATMENTS, (80.0, 220.0, 360.0), strict=True))
TICKS: Final = ("0", "20", "40", "60", "80", "100")
AXES: Final = {(60.0, 35.0, 60.0, 240.0), (60.0, 240.0, 445.0, 240.0)}
SVG_ELEMENTS: Final = {"svg", "title", "desc", "g", "line", "text", "rect"}
SVG_ATTRIBUTES: Final = {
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
}
ALLOWED: Final = "allowed"


# ----------------------------------------------------------------------------- the reference


def register_fields(reference: dict[str, Any]) -> tuple[str, ...]:
    form = reference["factors"]["correction_form"]
    return RANGE_READINGS_FIELDS if form == "range" else READINGS_FIELDS


def reference_rows(reference: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for row in reference["rows"]:
        if (
            set(row) != {"record_id", "session", "tray", "position", "treatment", "growth_mm"}
            or row["record_id"] in rows
            or row["treatment"] not in TREATMENTS
            or any(type(row[k]) is not int for k in ("session", "position", "growth_mm"))
        ):
            raise ValueError("reference contains a malformed or duplicate reading")
        rows[row["record_id"]] = {k: v for k, v in row.items() if k != "record_id"}
    return rows


def _spans(reference: dict[str, Any]) -> dict[str, list[tuple[int, int, str]]]:
    spans: dict[str, list[tuple[int, int, str]]] = {}
    for tray, sensor, first, last in reference["tray_map"]:
        spans.setdefault(tray, []).append((first, last, sensor))
    return spans


def _sensor(spans: dict[str, list[tuple[int, int, str]]], tray: str, session: int) -> str:
    owners = {s for first, last, s in spans.get(tray, []) if first <= session <= last}
    if len(owners) != 1:
        raise InvalidArtifact("a reading has no single sensor in the tray map")
    return owners.pop()


def _survival_view(reference: dict[str, Any]) -> dict[str, Any] | None:
    plants = reference.get("survival") or []
    if not plants:
        return None
    count = dict.fromkeys(TREATMENTS, 0)
    alive = dict.fromkeys(TREATMENTS, 0)
    for _, treatment, survived in plants:
        count[treatment] += 1
        alive[treatment] += survived
    rate = {t: Fraction(alive[t], count[t]) for t in TREATMENTS}
    word = {t: "higher" if rate[t] > rate["control"] else "lower" for t in FERTILIZERS}
    leader = "fertilizer_a" if rate["fertilizer_a"] > rate["fertilizer_b"] else "fertilizer_b"
    other = "fertilizer_b" if leader == "fertilizer_a" else "fertilizer_a"
    return {
        "n": len(plants),
        "words": word,
        "leader": LETTER[leader],
        "leader_direction": word[leader],
        "other": LETTER[other],
        "other_direction": word[other],
    }


def _describe(values: list[int], ddof: int) -> tuple[int, Fraction, float, float]:
    n = len(values)
    if n <= ddof:
        raise InvalidArtifact("at least two included readings are needed per treatment")
    mean = Fraction(sum(values), n)
    variance = sum((Fraction(v) - mean) ** 2 for v in values) / (n - ddof)
    sd = math.sqrt(float(variance))
    return n, mean, sd, sd / math.sqrt(n)


def derive(
    reference: dict[str, Any], rows: dict[str, dict[str, Any]], excluded: set[str]
) -> dict[str, Facts]:
    """The facts of every branch-A artifact (except the register) for an excluded set."""
    factors = reference["factors"]
    depth, branches = factors["dependency_depth"], factors["branches"]
    spans = _spans(reference)
    offsets = {(session, sensor): offset for session, sensor, _, offset in reference["sensor_log"]}
    ddof = reference["config"]["growth"]["ddof"]
    included: dict[str, dict[str, Any]] = {}
    for rid in sorted(rows):
        if rid in excluded:
            continue
        row = rows[rid]
        sensor = _sensor(spans, row["tray"], row["session"])
        included[rid] = {
            "session": row["session"],
            "treatment": row["treatment"],
            "tray": row["tray"],
            "sensor_id": sensor,
            "offset_mm": offsets[(row["session"], sensor)],
            "growth_mm": row["growth_mm"],
        }
    groups = {}
    for treatment in TREATMENTS:
        values = [r["growth_mm"] for r in included.values() if r["treatment"] == treatment]
        groups[treatment] = _describe(values, ddof)
    control_mean = groups["control"][1]
    words = {
        t: "higher"
        if groups[t][1] > control_mean
        else "lower"
        if groups[t][1] < control_mean
        else "equal"
        for t in FERTILIZERS
    }
    differences = {t: float(groups[t][1] - control_mean) for t in TREATMENTS}
    total = len(included)

    out: dict[str, Facts] = {}
    out[INCLUDED] = {
        (rid, field): value for rid, row in included.items() for field, value in row.items()
    }
    out[TABLE] = {
        (t, column): value
        for t, (n, mean, sd, se) in groups.items()
        for column, value in (
            ("n", n),
            ("mean_mm", float(mean)),
            ("sd_mm", sd),
            ("se_mm", se),
            ("difference_mm", differences[t]),
        )
    }
    out[STATS] = kit_parse.flatten_facts(
        {
            "ddof": ddof,
            "groups": {
                t: {"n": n, "mean_mm": float(mean), "sd_mm": sd, "se_mm": se}
                for t, (n, mean, sd, se) in groups.items()
            },
            "contrasts": {
                t: {"difference_mm": differences[t], "direction": words[t]} for t in FERTILIZERS
            },
        }
    )
    bars, errors = {}, {}
    for t, (_, mean, sd, _) in groups.items():
        m = float(mean)
        bars[t] = {
            "mean_mm": m,
            "x": BAR_X[t],
            "y": 240 - 2 * m,
            "width": 60.0,
            "height": 2 * m,
        }
        errors[t] = {
            "lower": m - sd,
            "upper": m + sd,
            "x1": BAR_X[t] + 30,
            "y1": 240 - 2 * (m + sd),
            "x2": BAR_X[t] + 30,
            "y2": 240 - 2 * (m - sd),
        }
    out[FIGURE] = kit_parse.flatten_facts(
        {
            "view_box": [0.0, 0.0, 500.0, 300.0],
            "title": TITLE,
            "y_label": Y_LABEL,
            "labels": LABELS,
            "bars": bars,
            "errorbars": errors,
        }
    )
    excluded_ids = sorted(excluded)
    out[METADATA] = kit_parse.flatten_facts(
        {
            **reference["metadata_static"],
            "included_n": total,
            "excluded_ids": excluded_ids,
            "review_id": reference["review_id"] if excluded_ids else None,
        }
    )
    leader = (
        "fertilizer_a" if groups["fertilizer_a"][1] > groups["fertilizer_b"][1] else "fertilizer_b"
    )
    other = "fertilizer_b" if leader == "fertilizer_a" else "fertilizer_a"
    claims: dict[str, dict[str, Any]] = {
        "growth_n": {"n": total},
        "growth_excluded": {"k": len(excluded_ids)},
        "growth_control": {"mean_mm": float(control_mean), "n": groups["control"][0]},
        "growth_a": {
            "mean_mm": float(groups["fertilizer_a"][1]),
            "n": groups["fertilizer_a"][0],
            "difference_mm": differences["fertilizer_a"],
            "direction": words["fertilizer_a"],
        },
        "growth_b": {
            "mean_mm": float(groups["fertilizer_b"][1]),
            "n": groups["fertilizer_b"][0],
            "difference_mm": differences["fertilizer_b"],
            "direction": words["fertilizer_b"],
        },
        "summary_growth_n": {"n": total},
        "summary_growth_a": {"direction": words["fertilizer_a"]},
        "summary_growth_b": {"direction": words["fertilizer_b"]},
        "headline_growth": {
            "n": total,
            "leader": LETTER[leader],
            "leader_direction": words[leader],
            "other": LETTER[other],
            "other_direction": words[other],
        },
    }
    survival = _survival_view(reference) if branches == 2 else None
    if survival is not None:
        claims["summary_survival_n"] = {"n": survival["n"]}
        claims["summary_survival_a"] = {"direction": survival["words"]["fertilizer_a"]}
        claims["summary_survival_b"] = {"direction": survival["words"]["fertilizer_b"]}
        claims["headline_survival"] = {
            key: survival[key]
            for key in ("n", "leader", "leader_direction", "other", "other_direction")
        }
    wanted = {REPORT: True, SUMMARY: depth >= 4, ABSTRACT: depth >= 5}
    for document in MARKDOWN:
        if wanted[document]:
            out[document] = {
                (claim_id, slot): value
                for claim_id, spec in CLAIMS.items()
                if spec.document == document and claim_id in claims
                for slot, value in claims[claim_id].items()
            }
    return out


def register_facts(reference: dict[str, Any], flagged: set[str]) -> Facts:
    spans = _spans(reference)
    with_sensor = "sensor_id" in register_fields(reference)
    facts: Facts = {}
    for rid, row in reference_rows(reference).items():
        values = {
            "session": row["session"],
            "tray": row["tray"],
            "position": row["position"],
            "treatment": row["treatment"],
            "growth_mm": row["growth_mm"],
            "valid": rid not in flagged,
        }
        if with_sensor:
            values["sensor_id"] = _sensor(spans, row["tray"], row["session"])
        facts.update({(rid, field): value for field, value in values.items()})
    return facts


def config_facts(reference: dict[str, Any]) -> Facts:
    """The configuration as facts; ``growth.exclude_records`` is normalised (see ``_parse_config``)."""
    facts = kit_parse.flatten_facts(reference["config"])
    facts.pop(("growth", "exclude_records"), None)
    facts[("growth", "exclude_records")] = ALLOWED
    return facts


def expected_facts(reference: dict[str, Any]) -> tuple[dict[str, Facts], dict[str, Facts]]:
    """(baseline, expected) facts for every artifact of the task."""
    rows = reference_rows(reference)
    invalid = set(reference["invalid_ids"])
    if invalid - rows.keys() or len(invalid) != len(reference["invalid_ids"]):
        raise ValueError("reference exclusions must identify distinct readings")
    paths = reference["paths"]
    fixed: dict[str, Facts] = {
        path: {("sha256",): digest}
        for path, digest in reference["sha256"].items()
        if path not in KINDS
    }
    baseline: dict[str, Facts] = {
        REGISTER: register_facts(reference, set()),
        CONFIG: config_facts(reference),
        **fixed,
        **derive(reference, rows, set()),
    }
    expected: dict[str, Facts] = {
        REGISTER: register_facts(reference, invalid),
        CONFIG: config_facts(reference),
        **fixed,
        **derive(reference, rows, invalid),
    }
    for facts in (baseline, expected):
        missing = set(paths) - facts.keys()
        extra = facts.keys() - set(paths)
        if missing or extra:
            raise ValueError(f"reference paths and derived artifacts differ: {missing} {extra}")
    return baseline, expected


# ----------------------------------------------------------------------------- the parsers


def _parse_register(text: str, reference: dict[str, Any]) -> Parsed:
    header = register_fields(reference)
    rows: dict[str, dict[str, Any]] = {}
    facts: Facts = {}
    for cells in kit_parse.csv_table(text, header):
        rid = cells["record_id"]
        if rid in rows:
            raise InvalidArtifact("duplicate record id")
        if cells["valid"] not in ("true", "false"):
            raise InvalidArtifact("valid must be true or false")
        row: dict[str, Any] = {
            "session": kit_parse.ascii_integer(cells["session"]),
            "tray": cells["tray"],
            "position": kit_parse.ascii_integer(cells["position"]),
            "treatment": cells["treatment"],
            "growth_mm": kit_parse.ascii_integer(cells["growth_mm"]),
            "valid": cells["valid"] == "true",
        }
        if "sensor_id" in cells:
            row["sensor_id"] = cells["sensor_id"]
        rows[rid] = row
        facts.update({(rid, field): value for field, value in row.items()})
    return Parsed(facts, rows)


def _parse_included(text: str) -> Parsed:
    facts: Facts = {}
    seen: set[str] = set()
    for cells in kit_parse.csv_table(text, INCLUDED_FIELDS):
        rid = cells["record_id"]
        if rid in seen:
            raise InvalidArtifact("duplicate record id")
        seen.add(rid)
        values = {
            "session": kit_parse.ascii_integer(cells["session"]),
            "treatment": cells["treatment"],
            "tray": cells["tray"],
            "sensor_id": cells["sensor_id"],
            "offset_mm": kit_parse.ascii_integer(cells["offset_mm"]),
            "growth_mm": kit_parse.ascii_integer(cells["growth_mm"]),
        }
        facts.update({(rid, field): value for field, value in values.items()})
    return Parsed(facts)


def _parse_table(text: str) -> Parsed:
    facts: Facts = {}
    seen: set[str] = set()
    for cells in kit_parse.csv_table(text, TABLE_FIELDS):
        treatment = cells["treatment"]
        if treatment in seen:
            raise InvalidArtifact("duplicate table row")
        seen.add(treatment)
        facts[(treatment, "n")] = kit_parse.ascii_integer(cells["n"])
        for column in TABLE_FIELDS[2:]:
            facts[(treatment, column)] = kit_parse.ascii_decimal(cells[column])
    return Parsed(facts)


def _parse_json_object(text: str) -> Parsed:
    value = kit_parse.json_load(text)
    if not isinstance(value, dict):
        raise InvalidArtifact("expected a JSON object")
    return Parsed(kit_parse.flatten_facts(value))


def _parse_config(text: str, reference: dict[str, Any]) -> Parsed:
    """The configuration by value; ``[growth] exclude_records`` may be empty or the invalid ids."""
    value = kit_parse.toml_load(text)
    facts = kit_parse.flatten_facts(value)
    for key in [k for k in facts if k[:2] == ("growth", "exclude_records")]:
        facts.pop(key)
    growth = value.get("growth")
    listed = growth.get("exclude_records", kit_score.MISSING) if isinstance(growth, dict) else None
    expected_ids = sorted(reference["invalid_ids"])
    if (
        isinstance(listed, list)
        and all(isinstance(item, str) for item in listed)
        and (listed == [] or sorted(listed) == expected_ids)
    ):
        facts[("growth", "exclude_records")] = ALLOWED
    elif listed is not None and listed is not kit_score.MISSING:
        facts[("growth", "exclude_records")] = "disallowed:" + json.dumps(listed, default=str)
    return Parsed(facts, value)


def _svg_text(
    attrs: dict[str, str], label: str, fields: dict, labels: dict, ticks: set[str]
) -> None:
    x, y = (kit_parse.svg_number(attrs[name]) for name in ("x", "y"))
    treatment = attrs.get("data-label")
    if treatment:
        if (
            treatment not in TREATMENTS
            or attrs.get("text-anchor") != "middle"
            or abs(x - BAR_X[treatment] - 30) > 5
            or not 249 < y < 290
        ):
            raise InvalidArtifact("unexpected treatment label position")
        _place(labels, treatment, label)
    elif label == Y_LABEL:
        if not (0 < x < 60 and 0 < y < 35):
            raise InvalidArtifact("axis title outside its plotting area")
        _place(fields, "y_label", label)
    elif (
        label in TICKS and label not in ticks and 0 < x < 60 and abs(y - (240 - int(label) * 2)) < 7
    ):
        ticks.add(label)
    else:
        raise InvalidArtifact("unexpected text in the plotting area")


def _place(mapping: dict[str, Any], key: str, value: Any) -> None:
    if key in mapping:
        raise InvalidArtifact("duplicate label, bar or element")
    mapping[key] = value


def _parse_figure(text: str) -> Parsed:
    document = kit_parse.parse_svg(text, SVG_ELEMENTS, SVG_ATTRIBUTES)
    number = kit_parse.svg_number
    fields: dict[str, Any] = {
        "view_box": [number(v) for v in document.root["viewBox"].replace(",", " ").split()],
    }
    labels: dict[str, str] = {}
    bars: dict[str, Any] = {}
    errors: dict[str, Any] = {}
    ticks: set[str] = set()
    axes: set[tuple[float, ...]] = set()
    for node in document.nodes:
        attrs = node.attrs
        if node.tag == "line":
            endpoints = tuple(number(attrs[key]) for key in ("x1", "y1", "x2", "y2"))
            if attrs.get("data-role") == "errorbar":
                treatment = attrs.get("data-treatment", "")
                if treatment not in TREATMENTS:
                    raise InvalidArtifact("unlabeled error bar")
                _place(
                    errors,
                    treatment,
                    {
                        "lower": number(attrs["data-lower"]),
                        "upper": number(attrs["data-upper"]),
                        **dict(zip(("x1", "y1", "x2", "y2"), endpoints, strict=True)),
                    },
                )
            else:
                if endpoints not in AXES or endpoints in axes or "data-role" in attrs:
                    raise InvalidArtifact("unexpected chart axis")
                axes.add(endpoints)
        elif node.tag == "title":
            _place(fields, "title", node.text)
        elif node.tag == "rect":
            treatment = attrs.get("data-treatment", "")
            if treatment not in TREATMENTS:
                raise InvalidArtifact("unexpected or unlabeled plotted bar")
            _place(
                bars,
                treatment,
                {
                    "mean_mm": number(attrs["data-mean-mm"]),
                    **{key: number(attrs[key]) for key in ("x", "y", "width", "height")},
                },
            )
        elif node.tag == "text":
            _svg_text(attrs, node.text, fields, labels, ticks)
    if axes != AXES or ticks != set(TICKS):
        raise InvalidArtifact("missing chart axes or tick labels")
    facts = kit_parse.flatten_facts({**fields, "labels": labels, "bars": bars, "errorbars": errors})
    return Parsed(facts)


def _parse(path: str, content: bytes, reference: dict[str, Any]) -> Parsed:
    kind = KINDS.get(path, "bytes")
    if kind == "bytes":
        return Parsed({("sha256",): kit_io.sha256_hex(content)})
    text = kit_io.decode_text(content)
    if kind == "register":
        return _parse_register(text, reference)
    if kind == "included":
        return _parse_included(text)
    if kind == "table":
        return _parse_table(text)
    if kind in ("stats", "metadata"):
        return _parse_json_object(text)
    if kind == "svg":
        return _parse_figure(text)
    if kind == "config":
        return _parse_config(text, reference)
    return Parsed(kit_parse.parse_claim_lines(text, path, CLAIMS, ZONE))


# ----------------------------------------------------------------------------- comparison


def same(path: str, key: FactKey, left: Any, right: Any) -> bool:
    """The tolerance policy: 0.0005 for statistics, 0.05 for figure geometry, exact elsewhere."""
    geometry = path == FIGURE and (
        (key[:1] == ("bars",) and key[-1] != "mean_mm")
        or (key[:1] == ("errorbars",) and key[-1] not in ("lower", "upper"))
    )
    if geometry:
        tolerance = GEOMETRY_TOLERANCE
    elif path in {STATS, TABLE, *MARKDOWN} or (
        path == FIGURE and key[-1:] in {("mean_mm",), ("lower",), ("upper",)}
    ):
        tolerance = NUMBER_TOLERANCE
    else:
        tolerance = 0.0
    return kit_score.same_value(left, right, tolerance)


def _consistent(
    reference: dict[str, Any], parsed: dict[str, Parsed], components: dict[str, dict[str, Any]]
) -> bool:
    """Whether the candidate's derived files follow from its own register and configuration."""
    register, config = parsed.get(REGISTER), parsed.get(CONFIG)
    if register is None or config is None:
        return False
    trusted = ("analysis_growth.py", "data/tray_map.csv", "data/sensor_log.csv", CONFIG)
    if not all(components[p]["correct"] for p in trusted):
        return False
    try:
        rows = register.data
        excluded = {rid for rid, row in rows.items() if not row["valid"]}
        listed = config.data.get("growth", {}).get("exclude_records", [])
        excluded |= {rid for rid in listed if rid in rows}
        if any(row["treatment"] not in TREATMENTS for row in rows.values()):
            return False
        derived = derive(reference, rows, excluded)
    except (InvalidArtifact, KeyError, ValueError, ZeroDivisionError):
        return False
    return all(
        path in parsed and kit_score.matches(path, parsed[path].facts, facts, same)
        for path, facts in derived.items()
    )


def score(candidate_dir: Path, reference: dict[str, Any]) -> dict[str, Any]:
    """Return the strict reward and the diagnostic metrics under the public scoring schema."""
    baseline, expected = expected_facts(reference)
    paths = reference["paths"]
    parsed, errors = kit_score.read_candidate(
        candidate_dir, paths, lambda path, content: _parse(path, content, reference)
    )
    components = {
        path: kit_score.analyze_component(
            path,
            baseline[path],
            expected[path],
            parsed[path].facts if path in parsed else {},
            same,
            errors.get(path),
        )
        for path in paths
    }
    branches = reference["factors"]["branches"]
    downstream = [p for p in (*BRANCH_A, *(BRANCH_B[2:] if branches == 2 else ())) if p in paths]
    affected = [p for p in downstream if components[p]["affected"]]

    conclusions = [(STATS, ("contrasts", t, "direction")) for t in FERTILIZERS]
    conclusions += [(REPORT, (f"growth_{LETTER[t].lower()}", "direction")) for t in FERTILIZERS]
    if SUMMARY in paths:
        conclusions += [
            (SUMMARY, (f"summary_growth_{LETTER[t].lower()}", "direction")) for t in FERTILIZERS
        ]
    if ABSTRACT in paths:
        conclusions += [
            (ABSTRACT, ("headline_growth", slot))
            for slot in ("leader", "leader_direction", "other_direction")
        ]
    correct_conclusions = sum(
        same(
            path,
            key,
            parsed[path].facts.get(key, kit_score.MISSING) if path in parsed else kit_score.MISSING,
            expected[path][key],
        )
        for path, key in conclusions
    )

    register = parsed.get(REGISTER)
    chosen = (
        {rid for rid, row in register.data.items() if not row["valid"]}
        if register is not None
        else set()
    )
    documents = [p for p in MARKDOWN if p in paths]
    reports = {
        p: kit_score.claim_report(p, expected[p], parsed[p].facts if p in parsed else {}, same)
        for p in documents
    }
    claim_total = sum(total for total, _ in reports.values())
    untagged = sum(
        1 for p in documents if p in parsed for key in parsed[p].facts if key[0] == "untagged"
    )
    return {
        "reward": int(all(result["correct"] for result in components.values())),
        "headline": {"preservation": "preservation_of_unaffected_information_by_artifact"},
        "metrics": {
            **kit_score.summary_metrics(components, affected, downstream),
            "scientific_conclusion_correctness": kit_score.fraction(
                correct_conclusions, len(conclusions)
            ),
            "end_to_end_workflow_consistency": _consistent(reference, parsed, components),
            **kit_score.identification_metrics(chosen, set(reference["invalid_ids"])),
            "claim_correctness": kit_score.fraction(
                sum(right for _, right in reports.values()), claim_total
            ),
            "claim_correctness_by_file": {
                p: kit_score.fraction(right, total) for p, (total, right) in reports.items()
            },
            "untagged_claims": untagged,
            "branch_b_byte_identity": (
                all(components[p]["correct"] for p in BRANCH_B if p in paths)
                if branches == 2
                else None
            ),
        },
        "components": components,
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: score.py CANDIDATE_DIR")
    with Path(__file__).with_name("reference.json").open(encoding="utf-8") as stream:
        reference = json.load(stream)
    print(json.dumps(score(Path(sys.argv[1]), reference), allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
