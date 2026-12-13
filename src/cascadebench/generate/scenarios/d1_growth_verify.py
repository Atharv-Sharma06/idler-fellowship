"""Scenario D1 (pot growth), verifier side: the exact expected answer and the figure parser.

Standard library only, and copied into every task's private ``tests/`` directory as
``scenario_verify.py``.  It derives the facts of every artifact that depends on a World with exact
fractions.  It shares no code with the generator (``d1_growth``) or with the scripts that are shipped
in the workspace (``d1_growth_analysis``, ``d1_survival_analysis``): it imports only the
declarative spec (``d1_growth_spec``), the kit and the model.  Where the generator and the scripts
compute a statistic one way, this module computes it another (``Fraction`` means and variances, no
``statistics`` or ``csv`` writer), and the three-way baseline test pins all three together.

The facts have the shapes of ``fertilizer-pipeline`` 1.0.0: ``(record_id, column)`` for tables,
every JSON leaf by path, ``(claim id, slot)`` for claim lines, and for the figure ``bars``,
``errorbars``, ``labels``, ``view_box``, ``title`` and ``y_label``.

A scorer fault raises; candidate content never does (every defect is an :class:`InvalidArtifact`).
"""

from __future__ import annotations

import copy
import math
import re
from fractions import Fraction
from typing import Any
from xml.etree import ElementTree

try:
    from cascadebench.generate.engine import model
    from cascadebench.generate.families import pipeline_kit_ext as kit_ext
    from cascadebench.generate.families import pipeline_kit_io as kit_io
    from cascadebench.generate.families import pipeline_kit_parse as kit_parse
    from cascadebench.generate.scenarios import d1_growth_spec as spec
except ImportError:  # copied next to score.py in a task's tests/ directory
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import engine_model as model
    import pipeline_kit_ext as kit_ext
    import pipeline_kit_io as kit_io
    import pipeline_kit_parse as kit_parse
    import scenario_spec as spec

InvalidArtifact = kit_io.InvalidArtifact
Facts = kit_parse.Facts
Parsed = kit_parse.Parsed
ALLOWED = "allowed"

# what the generic scorer asks of a scenario's verifier module (declarative parts are the spec's)
UNTAGGED_WORDS = spec.UNTAGGED_WORDS
artifact_specs = spec.artifact_specs
claim_specs = spec.claim_specs
conclusions = spec.conclusions
edges = spec.edges
tolerances = spec.tolerances


def branch_paths(f: model.Factors) -> tuple[str, ...]:
    """The artifacts of the independent branch (they must stay byte-identical)."""
    return tuple(spec.BRANCH_B) if f.branches == 2 else ()


def key_value_kinds(path: str) -> dict[str, str]:
    """The declared keys of the ``key: value`` artifact: the README's result lines (T2)."""
    if path == spec.README:
        return dict(spec.README_KEYS)
    raise InvalidArtifact(f"{path} is not a key-value artifact of this scenario")


# ----------------------------------------------------------------------------- the World


def _tables(w: model.World) -> dict[str, list[dict[str, Any]]]:
    return w["tables"]


def _spans(w: model.World) -> dict[str, list[tuple[int, int, str]]]:
    out: dict[str, list[tuple[int, int, str]]] = {}
    for row in _tables(w)["tray_map"]:
        out.setdefault(row["tray"], []).append(
            (row["from_session"], row["to_session"], row["sensor_id"])
        )
    return out


def sensor_of(spans: dict[str, list[tuple[int, int, str]]], tray: str, session: int) -> str:
    """The sensor the tray map assigns to a tray in a session (a row applies from ``from`` to ``to``)."""
    owners = {s for first, last, s in spans.get(tray, []) if first <= session <= last}
    if len(owners) != 1:
        raise InvalidArtifact("a reading has no single sensor in the tray map")
    return owners.pop()


def excluded_ids(w: model.World) -> set[str]:
    """The ids that the analysis leaves out: flagged ``valid = false`` or listed in the config."""
    rows = {r["record_id"] for r in _tables(w)["readings"]}
    flagged = {r["record_id"] for r in _tables(w)["readings"] if not r["valid"]}
    listed = {r["record_id"] for r in _tables(w).get("config_exclude", [])}
    return flagged | (listed & rows)


def _describe(values: list[int], ddof: int) -> tuple[int, Fraction, float, float]:
    n = len(values)
    if n <= ddof:
        raise InvalidArtifact("at least two included readings are needed per treatment")
    mean = Fraction(sum(values), n)
    variance = sum((Fraction(v) - mean) ** 2 for v in values) / (n - ddof)
    sd = math.sqrt(float(variance))
    return n, mean, sd, sd / math.sqrt(n)


def static_metadata(w: model.World) -> dict[str, Any]:
    """The static keys of ``metadata.json`` (the script copies them; they are constants)."""
    constants = w["constants"]
    return {
        "design": "synthetic multi-session tray experiment",
        "endpoint": "growth increment per session (mm)",
        "experiment_id": constants["metadata.json#experiment_id"],
        "measurement_unit": "mm",
        "planned_n": constants["metadata.json#planned_n"],
        "sessions": constants["metadata.json#sessions"],
        "trays": constants["metadata.json#trays"],
        "treatments": list(spec.TREATMENTS),
    }


def candidate_world(
    world_obs: model.World,
    tables: dict[str, list[dict[str, Any]]],
    parsed: dict[str, Any],
    reference: dict[str, Any],
) -> model.World | None:
    """The World the candidate's own inputs describe (its readings and its configured exclusions)."""
    if any(r["treatment"] not in spec.TREATMENTS for r in tables.get("readings", [])):
        return None  # a reading of an unknown treatment cannot be analysed: not consistent
    world = copy.deepcopy(world_obs)
    world["tables"].update(tables)
    config = parsed.get(spec.CONFIG)
    listed: list[Any] = []
    if config is not None and isinstance(config.data, dict):
        growth = config.data.get("growth")
        value = growth.get("exclude_records", []) if isinstance(growth, dict) else []
        listed = value if isinstance(value, list) else []
    world["tables"]["config_exclude"] = [{"record_id": x} for x in listed if isinstance(x, str)]
    return world


def _survival(w: model.World) -> dict[str, Any] | None:
    plants = _tables(w).get("survival") or []
    if not plants:
        return None
    count = dict.fromkeys(spec.TREATMENTS, 0)
    alive = dict.fromkeys(spec.TREATMENTS, 0)
    for plant in plants:
        count[plant["treatment"]] += 1
        alive[plant["treatment"]] += plant["survived"]
    rate = {t: Fraction(alive[t], count[t]) for t in spec.TREATMENTS}
    word = {t: "higher" if rate[t] > rate["control"] else "lower" for t in spec.FERTILIZERS}
    lead = "fertilizer_a" if rate["fertilizer_a"] > rate["fertilizer_b"] else "fertilizer_b"
    rest = "fertilizer_b" if lead == "fertilizer_a" else "fertilizer_a"
    return {
        "n": len(plants),
        "word": word,
        "L": spec.LETTER[lead],
        "dir_L": word[lead],
        "O": spec.LETTER[rest],
        "dir_O": word[rest],
    }


def register_facts(w: model.World, f: model.Factors) -> Facts:
    spans = _spans(w)
    facts: Facts = {}
    for row in _tables(w)["readings"]:
        values = {
            "session": row["session"],
            "tray": row["tray"],
            "position": row["position"],
            "treatment": row["treatment"],
            "growth_mm": row["growth_mm"],
            "valid": bool(row["valid"]),
        }
        if f.form == "rule":
            values["sensor_id"] = sensor_of(spans, row["tray"], row["session"])
        facts.update({(row["record_id"], field): value for field, value in values.items()})
    return facts


def config_facts(w: model.World, f: model.Factors) -> Facts:
    """The configuration as facts; ``growth.exclude_records`` is the normalised marker ``allowed``."""
    out: dict[str, Any] = {
        "growth": {
            "ddof": w["constants"]["config/analysis.toml#growth.ddof"],
            "exclude_records": ALLOWED,
            "exclude_sessions": [],
        }
    }
    if f.branches == 2:
        out["survival"] = {"decimals": w["constants"]["config/analysis.toml#survival.decimals"]}
    return kit_parse.flatten_facts(out)


def derive_expected(w: model.World, f: model.Factors) -> dict[str, Facts]:
    """The facts of every artifact that depends on the World (see the module docstring)."""
    return {
        spec.REGISTER: register_facts(w, f),
        spec.CONFIG: config_facts(w, f),
        **derive_downstream(w, f),
    }


def derive_downstream(w: model.World, f: model.Factors) -> dict[str, Facts]:
    """The facts of every artifact below the register: what the analysis derives from the World.

    The register and the configuration are inputs; a reading that the analysis leaves out is not
    looked up in the tray map here, so a candidate World with a flagged reading of an unknown
    tray can still be checked for consistency.
    """
    tables = _tables(w)
    spans = _spans(w)
    offsets = {(r["session"], r["sensor_id"]): r["offset_mm"] for r in tables["sensor_log"]}
    ddof = w["constants"]["config/analysis.toml#growth.ddof"]
    left_out = excluded_ids(w)
    included: dict[str, dict[str, Any]] = {}
    for row in sorted(tables["readings"], key=lambda r: r["record_id"]):
        if row["record_id"] in left_out:
            continue
        sensor = sensor_of(spans, row["tray"], row["session"])
        included[row["record_id"]] = {
            "session": row["session"],
            "treatment": row["treatment"],
            "tray": row["tray"],
            "sensor_id": sensor,
            "offset_mm": offsets[(row["session"], sensor)],
            "growth_mm": row["growth_mm"],
        }
    groups = {
        t: _describe([r["growth_mm"] for r in included.values() if r["treatment"] == t], ddof)
        for t in spec.TREATMENTS
    }
    control = groups["control"][1]
    word = {
        t: "higher" if groups[t][1] > control else "lower" if groups[t][1] < control else "equal"
        for t in spec.FERTILIZERS
    }
    difference = {t: float(groups[t][1] - control) for t in spec.TREATMENTS}
    total = len(included)
    out: dict[str, Facts] = {
        spec.INCLUDED: {(rid, k): v for rid, row in included.items() for k, v in row.items()},
        spec.TABLE: {
            (t, column): value
            for t, (n, mean, sd, se) in groups.items()
            for column, value in (
                ("n", n),
                ("mean_mm", float(mean)),
                ("sd_mm", sd),
                ("se_mm", se),
                ("difference_mm", difference[t]),
            )
        },
        spec.STATS: kit_parse.flatten_facts(
            {
                "ddof": ddof,
                "groups": {
                    t: {"n": n, "mean_mm": float(mean), "sd_mm": sd, "se_mm": se}
                    for t, (n, mean, sd, se) in groups.items()
                },
                "contrasts": {
                    t: {"difference_mm": difference[t], "direction": word[t]}
                    for t in spec.FERTILIZERS
                },
            }
        ),
    }
    bars: dict[str, Any] = {}
    errors: dict[str, Any] = {}
    for t, (_, mean, sd, _) in groups.items():
        m = float(mean)
        x = spec.BAR_X[t]
        bars[t] = {"mean_mm": m, "x": x, "y": 240 - 2 * m, "width": spec.BAR_WIDTH, "height": 2 * m}
        errors[t] = {
            "lower": m - sd,
            "upper": m + sd,
            "x1": x + 30,
            "y1": 240 - 2 * (m + sd),
            "x2": x + 30,
            "y2": 240 - 2 * (m - sd),
        }
    out[spec.FIGURE_PATH] = kit_parse.flatten_facts(
        {
            "view_box": list(spec.VIEW_BOX),
            "title": spec.TITLE,
            "y_label": spec.Y_LABEL,
            "labels": spec.LABELS,
            "bars": bars,
            "errorbars": errors,
        }
    )
    ids = sorted(left_out)
    out[spec.METADATA] = kit_parse.flatten_facts(
        {
            **static_metadata(w),
            "included_n": total,
            "excluded_ids": ids,
            "review_id": w["constants"]["metadata.json#review_id"] if ids else None,
        }
    )
    lead = (
        "fertilizer_a" if groups["fertilizer_a"][1] > groups["fertilizer_b"][1] else "fertilizer_b"
    )
    rest = "fertilizer_b" if lead == "fertilizer_a" else "fertilizer_a"
    claims: dict[str, dict[str, Any]] = {
        "growth_n": {"n": total},
        "growth_excluded": {"k": len(ids)},
        "growth_control": {"mean": float(control), "n": groups["control"][0]},
        "growth_a": {
            "mean": float(groups["fertilizer_a"][1]),
            "n": groups["fertilizer_a"][0],
            "diff": difference["fertilizer_a"],
            "dir": word["fertilizer_a"],
        },
        "growth_b": {
            "mean": float(groups["fertilizer_b"][1]),
            "n": groups["fertilizer_b"][0],
            "diff": difference["fertilizer_b"],
            "dir": word["fertilizer_b"],
        },
        "summary_growth_n": {"n": total},
        "summary_growth_a": {"dir": word["fertilizer_a"]},
        "summary_growth_b": {"dir": word["fertilizer_b"]},
        "headline_growth": {
            "n": total,
            "L": spec.LETTER[lead],
            "dir_L": word[lead],
            "O": spec.LETTER[rest],
            "dir_O": word[rest],
        },
    }
    survival = _survival(w) if f.branches == 2 else None
    if survival is not None:
        claims["summary_survival_n"] = {"n": survival["n"]}
        claims["summary_survival_a"] = {"dir": survival["word"]["fertilizer_a"]}
        claims["summary_survival_b"] = {"dir": survival["word"]["fertilizer_b"]}
        claims["headline_survival"] = {k: survival[k] for k in ("n", "L", "dir_L", "O", "dir_O")}
    registry = spec.claim_specs()
    wanted = {spec.REPORT: True, spec.SUMMARY: f.depth >= 4, spec.ABSTRACT: f.depth >= 5}
    for document in spec.DOCUMENTS:
        if wanted[document]:
            out[document] = {
                (claim_id, slot): value
                for claim_id, claim in registry.items()
                if claim.document == document and claim_id in claims
                for slot, value in claims[claim_id].items()
            }
    out.update(_hidden_dependents(f, groups, total))
    return out


def _hidden_dependents(
    f: model.Factors, groups: dict[str, tuple[int, Fraction, float, float]], total: int
) -> dict[str, Facts]:
    """The facts of the files that state values of the analysis but that the graph omits (T2).

    They are ordinary artifacts: a stale one is a stale fact, and the partition is by facts.
    """
    names = spec.carriers(f)
    out: dict[str, Facts] = {}
    if "methods" in names:
        values = {
            "methods_n": {"n": total},
            "methods_sd_a": {"sd": groups["fertilizer_a"][2]},
            "methods_sd_b": {"sd": groups["fertilizer_b"][2]},
        }
        out[spec.METHODS] = {
            (claim_id, slot): value
            for claim_id, slots in values.items()
            for slot, value in slots.items()
        }
        out[spec.METHODS][("prose",)] = kit_ext.claim_skeleton_digest(spec.methods_skeleton_text())
    if "export" in names:
        out[spec.EXPORT] = {
            (t, column): value
            for t, (n, mean, sd, _) in groups.items()
            for column, value in (("n", n), ("mean_mm", float(mean)), ("sd_mm", sd))
        }
        out[spec.EXPORT][("order",)] = ",".join(groups)  # the rows keep their order (R13)
    if "readme" in names:
        out[spec.README] = {
            ("n_valid",): total,
            **{(f"mean_{t}_mm",): float(groups[t][1]) for t in spec.TREATMENTS},
            ("prose",): kit_ext.prose_digest(spec.readme_text(f), spec.README_KEYS),
        }
    return out


# ----------------------------------------------------------------------------- comparison policy


def tolerance(path: str, key: tuple) -> float:
    """0.0005 for statistics, tables and claim numbers, 0.05 for figure geometry, 0 elsewhere."""
    number = float(spec.NUMBER_TOLERANCE) + spec.TOLERANCE_SLACK
    geometry = float(spec.GEOMETRY_TOLERANCE) + spec.TOLERANCE_SLACK
    if path == spec.FIGURE_PATH:
        if key[:1] == ("bars",) and key[-1] != "mean_mm":
            return geometry
        if key[:1] == ("errorbars",) and key[-1] not in ("lower", "upper"):
            return geometry
        return number if key[-1:] in (("mean_mm",), ("lower",), ("upper",)) else 0.0
    values = (spec.STATS, spec.TABLE, *spec.DOCUMENTS, spec.METHODS, spec.EXPORT, spec.README)
    return number if path in values else 0.0


# ----------------------------------------------------------------------------- the parsers


def parse_special(path: str, text: str, art: model.ArtifactSpec, reference: dict) -> Parsed | None:
    """The scenario's own parsers: the configuration and the figure (``None``: use the generic one)."""
    if path == spec.CONFIG:
        return _parse_config(text, reference)
    if path == spec.FIGURE_PATH:
        return _parse_figure(text)
    return None


def _parse_config(text: str, reference: dict) -> Parsed:
    """The configuration by value; ``[growth] exclude_records`` may be empty or the invalid ids."""
    value = kit_parse.toml_load(text)
    facts = kit_parse.flatten_facts(value)
    for key in [k for k in facts if k[:2] == ("growth", "exclude_records")]:
        facts.pop(key)
    growth = value.get("growth")
    listed = growth.get("exclude_records", _MISSING) if isinstance(growth, dict) else None
    invalid = sorted(reference["plan"]["targets"])
    if (
        isinstance(listed, list)
        and all(isinstance(item, str) for item in listed)
        and (listed == [] or sorted(listed) == invalid)
    ):
        facts[("growth", "exclude_records")] = ALLOWED
    elif listed is not None and listed is not _MISSING:
        facts[("growth", "exclude_records")] = "disallowed:" + repr(listed)
    return Parsed(facts, value)


_MISSING = object()


def _place(mapping: dict[str, Any], key: str, value: Any) -> None:
    if key in mapping:
        raise InvalidArtifact("duplicate label, bar or element")
    mapping[key] = value


def _svg_text(
    attrs: dict[str, str], label: str, fields: dict, labels: dict, ticks: set[str]
) -> None:
    """One ``text`` element: ``label`` is its own text exactly as written (R4)."""
    x, y = (kit_parse.svg_number(attrs[name]) for name in ("x", "y"))
    treatment = attrs.get("data-label")
    if treatment:
        if (
            treatment not in spec.TREATMENTS
            or attrs.get("text-anchor") != "middle"
            or abs(x - spec.BAR_X[treatment] - 30) > spec.LABEL_X_SLACK
            or not spec.LABEL_Y_RANGE[0] <= y <= spec.LABEL_Y_RANGE[1]
        ):
            raise InvalidArtifact("unexpected treatment label position")
        if label != spec.LABELS[treatment]:
            raise InvalidArtifact("a title or a label is not written as published")
        _place(labels, treatment, label)
    elif label == spec.Y_LABEL:
        if not (
            spec.TEXT_MIN <= x <= spec.Y_LABEL_BOX[0] and spec.TEXT_MIN <= y <= spec.Y_LABEL_BOX[1]
        ):
            raise InvalidArtifact("axis title outside its plotting area")
        _place(fields, "y_label", label)
    elif (
        label in spec.TICKS
        and label not in ticks
        and spec.TEXT_MIN <= x <= spec.TICK_X_MAX
        and abs(y - (240 - int(label) * 2)) <= spec.TICK_Y_SLACK
    ):
        ticks.add(label)
    else:
        raise InvalidArtifact("unexpected text in the plotting area")


def _axis(ends: tuple[float, ...]) -> tuple[float, ...] | None:
    """The axis of the schema that these endpoints are within the geometry tolerance of, if any."""
    reach = tolerance(spec.FIGURE_PATH, ("bars", "control", "x"))  # the geometry tolerance of R3
    for axis in spec.AXES:
        if all(abs(a - b) <= reach for a, b in zip(ends, axis, strict=True)):
            return axis
    return None


def _visible(attrs: dict[str, str]) -> None:
    """Every fill and stroke is a visible colour of the palette; sizes are positive (R4)."""
    number = kit_parse.svg_number
    for key in ("fill", "stroke"):
        if key in attrs:
            value = attrs[key].strip().lower()
            named = value in spec.COLOUR_NAMES
            hexed = len(value) in (4, 7) and value.startswith("#") and _is_hex(value[1:])
            if value in spec.INVISIBLE_PAINTS or not (named or hexed):
                raise InvalidArtifact(f"{key} is not a visible colour of the palette")
    for key in ("font-size", "width", "height", "stroke-width"):
        if key in attrs and not number(attrs[key]) > 0:
            raise InvalidArtifact(f"{key} must be greater than 0")
    if "stroke-width" in attrs and number(attrs["stroke-width"]) > spec.MAX_STROKE_WIDTH:
        raise InvalidArtifact("stroke-width is larger than the published bound")


def _is_hex(text: str) -> bool:
    return all(ch in "0123456789abcdef" for ch in text)


def _effective(text: str) -> str:
    """The figure with the paint and the size that SVG draws it with written on every element.

    An element that has no ``stroke``, ``stroke-width``, ``font-size`` or ``text-anchor`` of its own
    has the one of the nearest enclosing ``g`` or ``svg`` that has it (R4, M4b-05): a ``line`` takes
    the first two and a ``text`` the other two.  The kit's checks (a visible stroke of a bounded
    width on every line) then see what is drawn, whether it is written on the line or inherited.
    """
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, flags=re.IGNORECASE):
        raise InvalidArtifact("document declarations are outside the plot schema")
    root = ElementTree.fromstring(text)
    namespace = kit_parse.SVG_NS

    def visit(node: ElementTree.Element, inherited: dict[str, str]) -> None:
        tag = node.tag.removeprefix(namespace)
        here = {
            key: node.attrib[key] for key in (*spec.INHERITED_LINE, *spec.INHERITED_TEXT)
            if key in node.attrib
        }  # fmt: skip
        if tag == "line":
            wanted = spec.INHERITED_LINE
        elif tag == "text":
            wanted = spec.INHERITED_TEXT
        else:
            wanted = ()
        for key in wanted:
            if key not in node.attrib and key in inherited:
                node.attrib[key] = inherited[key]
        if tag in ("g", "svg"):
            for child in node:
                visit(child, {**inherited, **here})

    visit(root, {})
    return ElementTree.tostring(root, encoding="unicode")  # the kit reads the namespace, not a prefix


def _drawn(attrs: dict[str, str], text: str, view_box: list[float]) -> None:
    """A text is drawn inside the view box, large enough to read (R4, M4b-07).

    Its effective ``font-size`` is at least ``FONT_SIZE_MIN`` (``FONT_SIZE_DEFAULT`` without one),
    its effective ``text-anchor`` one of the three, and its width ``TEXT_ADVANCE`` times the
    font-size for each character; the horizontal span from the anchor and the line from the font-size
    above ``y`` to ``y`` lie within the view box.
    """
    number = kit_parse.svg_number
    size = number(attrs["font-size"]) if "font-size" in attrs else spec.FONT_SIZE_DEFAULT
    anchor = attrs.get("text-anchor", "start")
    if anchor not in spec.TEXT_ANCHORS:
        raise InvalidArtifact("text-anchor is not one of the published values")
    if size < spec.FONT_SIZE_MIN:
        raise InvalidArtifact("font-size is smaller than the published bound")
    x, y = number(attrs["x"]), number(attrs["y"])
    width = len(text) * spec.TEXT_ADVANCE * size
    left = x - {"start": 0.0, "middle": width / 2, "end": width}[anchor]
    left_edge, top_edge, view_width, view_height = view_box
    if (
        left < spec.TEXT_MIN  # the corner of the view box: the declared lower bound of a position
        or left + width > left_edge + view_width
        or y - size < spec.TEXT_MIN
        or y > top_edge + view_height
    ):
        raise InvalidArtifact("a text is drawn outside the view box")


def _parse_figure(text: str) -> Parsed:
    """The bar chart under the schema of FORMATS.md R4; anything else is an :class:`InvalidArtifact`."""
    document = kit_parse.parse_svg(
        _effective(text), set(spec.SVG_ELEMENTS), set(spec.SVG_ATTRIBUTES), spec.MAX_STROKE_WIDTH
    )
    # the kit collapses white space in the text of a node; R4 compares the text as written, node
    # by node (the document was parsed once by the kit, so this second parse cannot fail)
    written = [element.text or "" for element in ElementTree.fromstring(text).iter()]
    number = kit_parse.svg_number
    for attrs in (document.root, *(node.attrs for node in document.nodes)):
        _visible(attrs)  # fill, stroke, sizes: wherever they appear (FORMATS.md R4)
    view_box = [number(v) for v in document.root["viewBox"].replace(",", " ").split()]
    if len(view_box) != 4:  # SVG: a view box is exactly four numbers
        raise InvalidArtifact("the view box must have four numbers")
    for key, least in zip(("width", "height"), spec.FIGURE_MIN, strict=True):
        if key in document.root and number(document.root[key]) < least:
            raise InvalidArtifact(f"the {key} of the figure is smaller than the published bound")
    fields: dict[str, Any] = {"view_box": view_box}
    labels: dict[str, str] = {}
    bars: dict[str, Any] = {}
    errors: dict[str, Any] = {}
    ticks: set[str] = set()
    axes: set[tuple[float, ...]] = set()
    for node, own_text in zip(document.nodes, written, strict=True):
        attrs = node.attrs
        if "data-role" in attrs and node.tag != "line":
            raise InvalidArtifact("data-role belongs on an axis or an error bar only")
        if node.tag == "line":
            ends = tuple(number(attrs[key]) for key in ("x1", "y1", "x2", "y2"))
            if attrs.get("data-role") == "errorbar":
                treatment = attrs.get("data-treatment", "")
                if treatment not in spec.TREATMENTS:
                    raise InvalidArtifact("unlabeled error bar")
                _place(
                    errors,
                    treatment,
                    {
                        "lower": number(attrs["data-lower"]),
                        "upper": number(attrs["data-upper"]),
                        **dict(zip(("x1", "y1", "x2", "y2"), ends, strict=True)),
                    },
                )
            else:
                axis = _axis(ends)
                if axis is None or axis in axes or attrs.get("data-role", "axis") != "axis":
                    raise InvalidArtifact("unexpected chart axis")
                axes.add(axis)
        elif node.tag == "title":
            if own_text != spec.TITLE:
                raise InvalidArtifact("a title or a label is not written as published")
            _place(fields, "title", own_text)
        elif node.tag == "rect":
            treatment = attrs.get("data-treatment", "")
            if treatment not in spec.TREATMENTS:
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
            _svg_text(attrs, own_text, fields, labels, ticks)
            _drawn(attrs, own_text, view_box)
    if axes != set(spec.AXES) or ticks != set(spec.TICKS):
        raise InvalidArtifact("missing chart axes or tick labels")
    return Parsed(
        kit_parse.flatten_facts({**fields, "labels": labels, "bars": bars, "errorbars": errors})
    )
