"""Scenario D1 (pot growth), generator side: the clean World, the baseline files, the oracle's steps.

Standard library only (plus ``cascadebench.seeds`` through the RNG it is handed).  It uses the
shipped analysis scripts (``d1_growth_analysis``, ``d1_survival_analysis``) as libraries to render
the baseline workspace, so the baseline files are what a person who runs the scripts would get; it
shares no code with the verifier's exact derivation (``d1_growth_verify``), and the three-way test
(baseline files, script output, verifier facts) pins them together.

``draw`` returns a *clean* World ``W0``: trays of three treatments measured in 8 or 9 sessions by
sensors that the tray map moves between trays, one sensor with a small harmless drift (a decoy that
a correction must leave alone), every reading valid.  Corrections add their fault on top
(``corrections/c1_invalid``).  Data are calibrated in standard-deviation units: the reading of a
treatment is its centre plus a tray effect, a session effect (each uniform on -2..2) and uniform
integer noise of half-width 4 to 7 mm, so the SD within a treatment is 3.3 to 4.8 mm.
"""

from __future__ import annotations

import json
import math
import shlex
import tomllib
from pathlib import Path
from typing import Any

from cascadebench.generate.engine import model, tiers
from cascadebench.generate.engine.documents import claim_line
from cascadebench.generate.engine.instruction import Block
from cascadebench.generate.scenarios import d1_growth_analysis as growth
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.generate.scenarios import d1_survival_analysis as survival

SLUG = spec.SLUG
SLUG_MODULE = "d1_growth"
DOMAIN = spec.DOMAIN
WORKSPACE = "/app/workspace"
SESSION_COUNTS = (8, 9)
SENSOR_COUNTS = (4, 5)
REMAP_SHARE = 0.65
CONTROL_CENTER = (30, 45)
NOISE_WIDTHS = (4, 5, 6, 7)
EFFECT_WIDTH = 2
SURVIVAL_PLANTS = 12
#: Sources of the two scripts that are shipped in the workspace (read at import, never in render).
GROWTH_SOURCE = Path(growth.__file__).read_bytes().decode()
SURVIVAL_SOURCE = Path(survival.__file__).read_bytes().decode()
SOURCE_FILES = (Path(__file__).resolve(), Path(growth.__file__), Path(survival.__file__))


def nominal_sd(width: int) -> float:
    """The SD (mm) of one reading within its treatment: noise, tray effect and session effect."""
    spread = EFFECT_WIDTH * (EFFECT_WIDTH + 1) / 3  # variance of a uniform integer on -w..w
    return math.sqrt(width * (width + 1) / 3 + 2 * spread)


# ----------------------------------------------------------------------------- the clean World


def reading_sensors(w: model.World) -> dict[str, str]:
    """``record_id -> sensor`` through the tray map (a row applies from ``from`` to ``to``)."""
    spans: dict[str, list[tuple[int, int, str]]] = {}
    for row in w["tables"]["tray_map"]:
        spans.setdefault(row["tray"], []).append(
            (row["from_session"], row["to_session"], row["sensor_id"])
        )
    out = {}
    for row in w["tables"]["readings"]:
        owners = [s for a, b, s in spans[row["tray"]] if a <= row["session"] <= b]
        if len(owners) != 1:
            raise model.EngineError(f"{row['record_id']}: {len(owners)} sensors in the tray map")
        out[row["record_id"]] = owners[0]
    return out


def draw(rng: Any, f: model.Factors, pair: int, review_id: str) -> model.World:
    """A clean World: no fault anywhere, every reading valid (see the module docstring)."""
    sessions = rng.choice(SESSION_COUNTS)
    arrangement = [
        "control",
        "control",
        "fertilizer_a",
        "fertilizer_a",
        "fertilizer_b",
        "fertilizer_b",
    ]
    rng.shuffle(arrangement)
    if f.tier.name == "T1":
        trays = [
            {"tray": f"T{i + 1}", "treatment": t, "positions": rng.randint(1, 2)}
            for i, t in enumerate(arrangement)
        ]
    else:  # T2: a register of hundreds to thousands of rows, N from the seed within the class
        counts = tiers.split_positions(
            rng, tiers.total_positions(rng, f.tier.rows_class, sessions), len(arrangement)
        )
        trays = [
            {"tray": f"T{i + 1}", "treatment": t, "positions": counts[i]}
            for i, t in enumerate(arrangement)
        ]
    width = tiers.id_width(sessions * sum(t["positions"] for t in trays))
    sensors = [f"S{i}" for i in range(1, rng.choice(SENSOR_COUNTS) + 1)]
    tray_map = []
    for tray in trays:
        first = rng.choice(sensors)
        if rng.random() < REMAP_SHARE:
            at = rng.randint(2, sessions)
            second = rng.choice([s for s in sensors if s != first])
            segments = [(first, 1, at - 1), (second, at, sessions)]
        else:
            segments = [(first, 1, sessions)]
        tray_map += [
            {"tray": tray["tray"], "sensor_id": s, "from_session": a, "to_session": b}
            for s, a, b in segments
        ]
    base_world: model.World = {
        "tables": {"readings": [], "tray_map": tray_map, "sensor_log": [], "survival": [],
                   "config_exclude": []},
        "constants": {},
        "impl": {"sd": "sample"},
        "notes": {},
    }  # fmt: skip
    readings = []
    for session in range(1, sessions + 1):
        for tray in trays:
            for position in range(1, tray["positions"] + 1):
                readings.append(
                    {
                        "record_id": f"R{len(readings) + 1:0{width}d}",
                        "session": session,
                        "tray": tray["tray"],
                        "position": position,
                        "treatment": tray["treatment"],
                        "growth_mm": 0,
                        "valid": True,
                    }
                )
    base_world["tables"]["readings"] = readings
    sensor_of = reading_sensors(base_world)
    # a decoy: one sensor reads a little high or low for one or two sessions, and says so in its log
    options = [
        (s, a, a + length - 1)
        for s in sensors
        for length in (1, 2)
        for a in range(1, sessions - length + 2)
        if any(
            sensor_of[r["record_id"]] == s and a <= r["session"] <= a + length - 1 for r in readings
        )
    ]
    decoy, decoy_first, decoy_last = rng.choice(options)
    decoy_offset = rng.choice((-2, -1, 1, 2))
    width = rng.choice(NOISE_WIDTHS)
    sigma = nominal_sd(width)
    base = rng.randint(*CONTROL_CENTER)
    centres = {"control": base}
    low, high = max(2, math.ceil(0.75 * sigma)), round(2.75 * sigma)
    for treatment in spec.FERTILIZERS:
        # the square of a uniform draw: small true effects are likelier, so that corrections that
        # flip a conclusion (which need a true effect smaller than the fault's shift) are not rare
        share = rng.random()
        gap = low + int(share * share * (high - low + 1))
        centres[treatment] = base + rng.choice((1, -1)) * gap
    tray_effect = {t["tray"]: rng.randint(-EFFECT_WIDTH, EFFECT_WIDTH) for t in trays}
    session_effect = {s: rng.randint(-EFFECT_WIDTH, EFFECT_WIDTH) for s in range(1, sessions + 1)}
    for row in readings:
        row["growth_mm"] = (
            centres[row["treatment"]]
            + tray_effect[row["tray"]]
            + session_effect[row["session"]]
            + rng.randint(-width, width)
        )
        if sensor_of[row["record_id"]] == decoy and decoy_first <= row["session"] <= decoy_last:
            row["growth_mm"] += decoy_offset
    base_world["tables"]["sensor_log"] = [
        {
            "session": session,
            "sensor_id": sensor,
            "calibration_state": "drift"
            if (sensor == decoy and decoy_first <= session <= decoy_last)
            else "ok",
            "offset_mm": decoy_offset
            if (sensor == decoy and decoy_first <= session <= decoy_last)
            else 0,
        }
        for session in range(1, sessions + 1)
        for sensor in sensors
    ]
    if f.branches == 2:
        base_world["tables"]["survival"] = _draw_survival(rng.spawn("survival"))
        base_world["constants"]["config/analysis.toml#survival.decimals"] = 3
    base_world["constants"].update(
        {
            "config/analysis.toml#growth.ddof": 1,
            "metadata.json#experiment_id": f"EXP-{pair:03d}",
            "metadata.json#planned_n": len(readings),
            "metadata.json#sessions": sessions,
            "metadata.json#trays": len(trays),
            "metadata.json#review_id": review_id,
        }
    )
    return base_world


def _draw_survival(rng: Any) -> list[dict[str, Any]]:
    for _ in range(64):
        survivors = {
            "control": rng.randint(6, 10),
            "fertilizer_a": rng.randint(3, 11),
            "fertilizer_b": rng.randint(3, 11),
        }
        if len(set(survivors.values())) == 3:  # no tie: every direction and the leader are clear
            break
    else:
        survivors = {"control": 7, "fertilizer_a": 5, "fertilizer_b": 9}
    plants = []
    for treatment in spec.TREATMENTS:
        flags = [1] * survivors[treatment] + [0] * (SURVIVAL_PLANTS - survivors[treatment])
        rng.shuffle(flags)
        for flag in flags:
            plants.append(
                {"plant_id": f"P{len(plants) + 1:03d}", "treatment": treatment, "survived": flag}
            )
    return plants


# ----------------------------------------------------------------------------- the baseline files


def _csv(columns: tuple[tuple[str, str], ...], rows: list[dict[str, Any]]) -> str:
    fields = tuple(name for name, _ in columns)
    return growth.csv_text(fields, [{k: r[k] for k in fields} for r in rows])


def config_text(f: model.Factors) -> str:
    text = (
        "# Settings of the analysis scripts. The [growth] table is read by analysis_growth.py only\n"
        "# and the [survival] table by analysis_survival.py only.\n"
        "[growth]\n"
        "ddof = 1\n"
        "exclude_records = []\n"
        "exclude_sessions = []\n"
    )
    if f.branches == 2:
        text += "\n[survival]\ndecimals = 3\n"
    return text


def _claim_lines(claim_id: str, values: dict[str, str]) -> str:
    return claim_line(spec.claim_specs()[claim_id], values)


def claim_texts(stats: dict[str, Any], excluded: int) -> dict[str, dict[str, str]]:
    """Slot texts of every growth claim from the content of ``results/growth_stats.json``."""
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())

    def fertilizer(treatment: str) -> dict[str, str]:
        g, c = groups[treatment], contrasts[treatment]
        return {
            "mean": f"{g['mean_mm']:.3f}",
            "n": str(g["n"]),
            "diff": f"{c['difference_mm']:.3f}",
            "dir": c["direction"],
        }

    word = {
        "A": contrasts["fertilizer_a"]["direction"],
        "B": contrasts["fertilizer_b"]["direction"],
    }
    lead, rest = (
        ("A", "B")
        if groups["fertilizer_a"]["mean_mm"] > groups["fertilizer_b"]["mean_mm"]
        else ("B", "A")
    )
    return {
        "growth_n": {"n": str(total)},
        "growth_excluded": {"k": str(excluded)},
        "growth_control": {
            "mean": f"{groups['control']['mean_mm']:.3f}",
            "n": str(groups["control"]["n"]),
        },
        "growth_a": fertilizer("fertilizer_a"),
        "growth_b": fertilizer("fertilizer_b"),
        "summary_growth_n": {"n": str(total)},
        "summary_growth_a": {"dir": word["A"]},
        "summary_growth_b": {"dir": word["B"]},
        "headline_growth": {
            "n": str(total),
            "L": lead,
            "dir_L": word[lead],
            "O": rest,
            "dir_O": word[rest],
        },
    }


def survival_texts(stats: dict[str, Any]) -> dict[str, dict[str, str]]:
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())
    rates = {t: g["survivors"] / g["n"] for t, g in groups.items()}
    lead, rest = ("A", "B") if rates["fertilizer_a"] > rates["fertilizer_b"] else ("B", "A")
    word = {
        "A": contrasts["fertilizer_a"]["direction"],
        "B": contrasts["fertilizer_b"]["direction"],
    }
    return {
        "summary_survival_n": {"n": str(total)},
        "summary_survival_a": {"dir": word["A"]},
        "summary_survival_b": {"dir": word["B"]},
        "headline_survival": {
            "n": str(total),
            "L": lead,
            "dir_L": word[lead],
            "O": rest,
            "dir_O": word[rest],
        },
    }


def _survival_report_lines(stats: dict[str, Any]) -> list[str]:
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())

    def fertilizer(treatment: str, label: str) -> str:
        g, c = groups[treatment], contrasts[treatment]
        return (
            f"{label}: survival {g['rate']:.3f} (n={g['n']}), "
            f"difference {c['difference']:.3f}, {c['direction']} than control."
        )

    sentences = {
        "survival_n": f"Valid survival observations: {total}.",
        "survival_control": f"Control: survival {groups['control']['rate']:.3f} (n={groups['control']['n']}).",
        "survival_a": fertilizer("fertilizer_a", "Fertilizer A"),
        "survival_b": fertilizer("fertilizer_b", "Fertilizer B"),
    }
    return [f"- [claim:{k}] {v}" for k, v in sentences.items()]


def _document(
    title: str, intro: list[str], sections: list[tuple[str, list[str]]], tail: list[str]
) -> str:
    lines = [f"# {title}", "", *intro]
    for heading, body in sections:
        lines += ["", f"## {heading}", "", *body]
    if tail:
        lines += ["", *tail]
    return "\n".join([*lines, ""])


def documents(
    f: model.Factors, texts: dict[str, dict[str, str]], survival_stats: dict[str, Any] | None
) -> dict[str, str]:
    """The hand-maintained documents of the baseline workspace (claim lines inside prose)."""

    def lines(*ids: str) -> list[str]:
        return [_claim_lines(i, texts[i]) for i in ids]

    out = {
        spec.REPORT: _document(
            "Growth report",
            [
                "This report summarises the growth readings of the pot experiment as they stand after",
                "the latest instrument review. Readings that failed a review stay in the register and",
                "are left out of every summary in this report.",
            ],
            [
                (
                    "Results",
                    lines("growth_n", "growth_excluded", "growth_control", "growth_a", "growth_b"),
                )
            ],
            [
                "## Scope",
                "",
                "The figures are descriptive. No test of statistical inference is made and no cause is",
                "claimed. The standard error and the standard deviation are listed in the results table.",
            ],
        )
    }
    if f.depth >= 4:
        body = [
            ("Growth", lines("summary_growth_n", "summary_growth_a", "summary_growth_b")),
        ]
        if f.branches == 2:
            body.append(
                (
                    "Survival",
                    lines("summary_survival_n", "summary_survival_a", "summary_survival_b"),
                )
            )
        out[spec.SUMMARY] = _document(
            "Summary",
            [
                "Findings of the pot experiment in short form. Every statement in this summary is taken",
                "from the report of its branch.",
            ],
            body,
            [],
        )
    if f.depth >= 5:
        keys = ["headline_growth"] + (["headline_survival"] if f.branches == 2 else [])
        out[spec.ABSTRACT] = "\n".join(
            [
                "# Abstract",
                "",
                "Headline findings of the pot experiment, written for readers of the summary.",
                "",
                *lines(*keys),
                "",
            ]
        )
    if f.branches == 2 and survival_stats is not None:
        out[spec.SURVIVAL_REPORT] = _document(
            "Survival report",
            [
                "This report states the survival of the plants of the pot experiment. The survival",
                "branch is independent of the growth branch and is not touched by readings reviews.",
            ],
            [("Results", _survival_report_lines(survival_stats))],
            [],
        )
    return out


PROTOCOL = """# Pot experiment protocol

Six trays hold the plants of three treatments: control, fertilizer A and fertilizer B. In every
session each plant is measured once by the sensor that the tray map assigns to its tray in that
session. The endpoint of the growth branch is the growth increment of the session in millimetres.
A second, independent branch records whether each plant of a separate set survived.

## Register

Every reading is one row of data/readings.csv. A quality review can invalidate readings. Invalid
readings stay in the register with valid=false and are left out of every summary of usable
measurements. A measurement is never edited, whatever offset a sensor log records. A reading is
invalid only when a quality review says so: calibration states and offsets in
data/sensor_log.csv are recorded for information.

## Sensors

data/tray_map.csv assigns each tray to a sensor. A row applies from from_session to to_session,
both inclusive, and a tray can change its sensor between sessions. data/sensor_log.csv records the
calibration state and the offset of every sensor in every session.

## Analysis

Report counts, arithmetic means, sample standard deviations using n-1, standard errors and
unadjusted differences in mean growth from the control, for the valid readings only. These are
descriptive summaries, with no tests of significance or causal claims.

Commands, run from the workspace directory:

    python3 analysis_growth.py --review-id <id>

rebuilds results/included_readings.csv, results/growth_table.csv, results/growth_stats.json,
figures/growth.svg and metadata.json from the register and config/analysis.toml. Pass the id of
the review when readings are excluded.
{survival}
The documents under docs/ are written and updated by hand. {graph}
"""
GRAPH_COMPLETE = """dependency_graph.json lists every file,
which files each one depends on and whether each link is rebuilt by a script (generated) or
maintained by hand (manual)."""
GRAPH_PARTIAL = """dependency_graph.json lists the direct dependencies of the main
artifacts and whether each link is rebuilt by a script (generated) or maintained by hand (manual).
It is not guaranteed to be complete: a file that states values that follow from the register is
maintained by hand and updated with them, linked or not."""
SURVIVAL_PROTOCOL = """
    python3 analysis_survival.py

rebuilds results/survival_stats.json and figures/survival.svg from data/survival.csv. The survival
branch does not depend on the readings register, the tray map or the sensor log.
"""


def render(w: model.World, f: model.Factors, context: dict[str, Any]) -> dict[str, str]:
    """The baseline files of a World, except ``FORMATS.md`` and ``dependency_graph.json``.

    The derived files are the output of the shipped scripts on the baseline inputs (so the
    baseline is what running the workflow gives), the documents state the claims of those outputs.
    """
    tables = w["tables"]
    registers = [
        {**row, "sensor_id": sensor, "valid": "true" if row["valid"] else "false"}
        for row, sensor in zip(tables["readings"], reading_sensors(w).values(), strict=True)
    ]
    files: dict[str, str] = {
        spec.REGISTER: _csv(spec.register_columns(f), registers),
        spec.TRAY_MAP: _csv(spec.TRAY_MAP_COLUMNS, tables["tray_map"]),
        spec.SENSOR_LOG: _csv(spec.SENSOR_LOG_COLUMNS, tables["sensor_log"]),
        spec.CONFIG: config_text(f),
        spec.PROTOCOL: PROTOCOL.format(
            survival=SURVIVAL_PROTOCOL if f.branches == 2 else "",
            graph=GRAPH_COMPLETE if f.tier.name == "T1" else GRAPH_PARTIAL,
        ),
        spec.GROWTH_SCRIPT: script_source(f, "growth"),
    }
    config = tomllib.loads(files[spec.CONFIG])
    constants = w["constants"]
    static = {
        "design": "synthetic multi-session tray experiment",
        "endpoint": "growth increment per session (mm)",
        "experiment_id": constants["metadata.json#experiment_id"],
        "measurement_unit": "mm",
        "planned_n": constants["metadata.json#planned_n"],
        "sessions": constants["metadata.json#sessions"],
        "trays": constants["metadata.json#trays"],
        "treatments": list(spec.TREATMENTS),
    }
    review_id = w["constants"]["metadata.json#review_id"] or None
    outputs = growth.derive(
        growth.read_csv(files[spec.REGISTER]),
        growth.read_csv(files[spec.TRAY_MAP]),
        growth.read_csv(files[spec.SENSOR_LOG]),
        config,
        static,
        review_id,
    )
    files.update(outputs)
    stats = json.loads(outputs[spec.STATS])
    excluded = len(json.loads(outputs[spec.METADATA])["excluded_ids"])
    texts = claim_texts(stats, excluded)
    survival_stats = None
    derived: dict[str, str] = {}
    if f.branches == 2:
        files[spec.SURVIVAL_CSV] = _csv(spec.SURVIVAL_COLUMNS, tables["survival"])
        files[spec.SURVIVAL_SCRIPT] = script_source(f, "survival")
        derived = survival.derive(growth.read_csv(files[spec.SURVIVAL_CSV]), config)
        files.update(derived)
        survival_stats = json.loads(derived[spec.SURVIVAL_STATS])
        texts.update(survival_texts(survival_stats))
    files.update(documents(f, texts, survival_stats))
    files.update(tier_files(f, files, outputs, derived))
    return files


# ----------------------------------------------------------------------------- the T2 files


def script_source(f: model.Factors, script: str) -> str:
    """The shipped script: 1.0.0's with its file readers changed at T1 (docs/ENGINE.md section 7),
    with the stale cache at T2."""
    source = GROWTH_SOURCE if script == "growth" else SURVIVAL_SOURCE
    return (
        source if f.tier.cache_key == "-" else tiers.stale_cache(source, script, f.tier.cache_key)
    )


def _cell_values(outputs: dict[str, str]) -> tuple[dict[str, dict[str, str]], int]:
    """The rows of ``results/growth_table.csv`` as text by treatment, and the valid readings."""
    by = {row["treatment"]: row for row in growth.read_csv(outputs[spec.TABLE])}
    return by, sum(int(row["n"]) for row in by.values())


def methods_text(by: dict[str, dict[str, str]], total: int) -> str:
    """``docs/methods_note.md``: the planning basis of the follow-up trial, as claim lines."""
    values = {
        "methods_n": {"n": str(total)},
        "methods_sd_a": {"sd": by["fertilizer_a"]["sd_mm"]},
        "methods_sd_b": {"sd": by["fertilizer_b"]["sd_mm"]},
    }
    claim_lines = [_claim_lines(i, v) for i, v in values.items()]
    return "\n".join([*spec.METHODS_HEAD, *claim_lines, *spec.METHODS_TAIL, ""])


def export_text(by: dict[str, dict[str, str]]) -> str:
    """``exports/collaborator_growth.csv``: three columns of the growth table, as sent out."""
    rows = [{k: by[t][k] for k in ("treatment", "n", "mean_mm", "sd_mm")} for t in spec.TREATMENTS]
    return growth.csv_text(tuple(name for name, _ in spec.EXPORT_COLUMNS), rows)


def tier_files(
    f: model.Factors,
    files: dict[str, str],
    outputs: dict[str, str],
    survival_outputs: dict[str, str],
) -> dict[str, str]:
    """README.md at every tier; at T2 also the hidden dependents and the cache of the scripts."""
    by, total = _cell_values(outputs)
    names = spec.carriers(f)
    values = {"n_valid": str(total), **{f"mean_{t}_mm": by[t]["mean_mm"] for t in spec.TREATMENTS}}
    out = {spec.README: spec.readme_text(f, values if "readme" in names else None)}
    if "methods" in names:
        out[spec.METHODS] = methods_text(by, total)
    if "export" in names:
        out[spec.EXPORT] = export_text(by)
    if f.tier.cache_key != "-":
        readings = len(growth.read_csv(files[spec.REGISTER]))
        out[spec.CACHE_GROWTH] = tiers.cache_text("growth", f.tier.cache_key, outputs, readings)
        if f.branches == 2:
            plants = len(growth.read_csv(files[spec.SURVIVAL_CSV]))
            out[spec.CACHE_SURVIVAL] = tiers.cache_text(
                "survival", f.tier.cache_key, survival_outputs, plants
            )
    return out


def assert_discoverable(
    f: model.Factors,
    obs: model.World,
    truth: model.World,
    context: dict[str, Any],
    before: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Every hidden dependent holds at least two literals that the correction changes.

    A search of the workspace for the values of an affected artifact (``results/``, the figure,
    the documents) finds each hidden dependent (docs/ENGINE_DESIGN.md C.1).  ``before`` is the
    rendering of ``obs`` when the caller has it already (the engine tests three corrected Worlds
    against one observed one).

    Raises:
        EngineError: a hidden dependent cannot be found by its values (the engine redraws).
    """
    before = render(obs, f, context) if before is None else before
    after = render(truth, f, context)
    affected = [
        p
        for p in (spec.INCLUDED, spec.TABLE, spec.STATS, spec.METADATA, *spec.DOCUMENTS)
        if p in before
    ]
    return tiers.discoverable(before, after, spec.hidden_paths(f), affected)


def head_blocks(f: model.Factors, review_id: str) -> list[Block]:
    """The opening of the instruction: title, the task and the heading of the review."""
    branch_text = (
        " with a growth branch and an independent survival branch" if f.branches == 2 else ""
    )
    return [
        Block("title", "# Review a multi-session growth experiment"),
        Block(
            "task",
            f"The workspace at {WORKSPACE} contains a completed synthetic pot experiment"
            f"{branch_text}. Reconcile the workspace with the quality review below. Leave every"
            " file of the workspace in place when finished so that the completed workflow can be"
            " rerun and audited.",
            ("R1",),
        ),
        Block("review-heading", f"**Quality review {review_id}**"),
    ]


def tail_blocks(f: model.Factors, paths: list[str]) -> list[Block]:
    """The end of the instruction: the scripts and the files in scope."""
    scripts = (
        "The scripts analysis_growth.py and analysis_survival.py rebuild"
        if f.branches == 2
        else "The script analysis_growth.py rebuilds"
    )
    if f.tier.name == "T1":
        graph = (
            " dependency_graph.json shows which files depend on which and whether each link is"
            " rebuilt by a script (generated) or maintained by hand (manual)."
        )
        rules: tuple[str, ...] = ("R1", "R4")
    else:
        graph = (
            " The review affects every file that states a count, a mean or a standard deviation"
            " that follows from the corrected readings, wherever it is and whether or not"
            " dependency_graph.json links it; after the review that file states the corrected"
            " value (R1, R13). dependency_graph.json lists the direct dependencies of the main"
            " artifacts and whether each link is rebuilt by a script (generated) or maintained by"
            " hand (manual); it is not guaranteed to be complete (R13)."
        )
        rules = ("R1", "R4", "R13")
    hand = (
        "The documents under docs/ are written by hand."
        if f.tier.name == "T1"
        else "Every file that no script rebuilds is maintained by hand, the documents under docs/"
        " among them."
    )
    regenerate = (
        "Regenerate every generated file with the scripts described in README.md and check that"
        " each reflects your edit."
    )
    return [
        Block(
            "scripts",
            f"{scripts} the generated files. {hand}{graph}",
            rules,
        ),
        Block(
            "regenerate",
            regenerate,
            ("R4",) if f.tier.cache_key == "-" else ("R4", "R12"),
        ),
        Block("scope", "The files in scope are:"),
        Block("files", "\n".join(f"- {WORKSPACE}/{p}" for p in sorted(paths)), ("R1",)),
    ]


def script_sources(f: model.Factors | None = None) -> dict[str, str]:
    """The two shipped scripts by workspace path (for tests that run them): T1's unless ``f`` says T2."""
    if f is None:
        return {spec.GROWTH_SCRIPT: GROWTH_SOURCE, spec.SURVIVAL_SCRIPT: SURVIVAL_SOURCE}
    return {
        spec.GROWTH_SCRIPT: script_source(f, "growth"),
        spec.SURVIVAL_SCRIPT: script_source(f, "survival"),
    }


# ----------------------------------------------------------------------------- the oracle's steps


def _py(code: str, *args: str) -> model.Step:
    return model.Step("python", code, tuple(args))


def rebuild_steps(
    f: model.Factors, review_id: str, refresh: bool | None = None
) -> list[model.Step]:
    """Regenerate the growth branch with the scripts, passing the review id.

    Where the scripts keep a cache (T2) the oracle passes ``--refresh`` and puts the cache back as
    it was; ``refresh=False`` is the careless run that the stale cache silently answers (a
    negative control).
    """
    use = f.tier.cache_key != "-" if refresh is None else refresh
    line = f'python3 -I "$workspace/analysis_growth.py" --review-id {shlex.quote(review_id)}'
    steps = [model.Step("rebuild-growth", line + (" --refresh" if use else ""), shell=True)]
    if f.tier.cache_key == "-":
        return steps
    # The cache is scratch space that the check never reads: the oracle leaves it as it found it,
    # so that its workspace differs from the baseline in the files that the review affects only.
    keep = (
        'rm -rf "$workspace/.cache-kept"; '
        'if [ -d "$workspace/cache" ]; then cp -a "$workspace/cache" "$workspace/.cache-kept"; fi'
    )
    back = (
        'if [ -d "$workspace/.cache-kept" ]; then '
        'rm -rf "$workspace/cache"; mv "$workspace/.cache-kept" "$workspace/cache"; fi'
    )
    return [
        model.Step("keep-cache", keep, shell=True),
        *steps,
        model.Step("restore-cache", back, shell=True),
    ]


_DOCS = r"""import json
import re
import sys
from pathlib import Path

root, names = Path(sys.argv[1]), sys.argv[2:]
stats = json.loads((root / "results" / "growth_stats.json").read_text(encoding="utf-8"))
meta = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
groups, contrasts = stats["groups"], stats["contrasts"]
total = sum(g["n"] for g in groups.values())


def treatment_line(key, label):
    g, c = groups[key], contrasts[key]
    return (
        f"{label}: mean {g['mean_mm']:.3f} mm (n={g['n']}), "
        f"difference {c['difference_mm']:.3f} mm, {c['direction']} than control."
    )


a_word, b_word = contrasts["fertilizer_a"]["direction"], contrasts["fertilizer_b"]["direction"]
if groups["fertilizer_a"]["mean_mm"] > groups["fertilizer_b"]["mean_mm"]:
    lead, lead_word, rest, rest_word = "A", a_word, "B", b_word
else:
    lead, lead_word, rest, rest_word = "B", b_word, "A", a_word
claims = {
    "growth_n": f"Valid growth observations: {total}.",
    "growth_excluded": f"Excluded readings: {len(meta['excluded_ids'])}.",
    "growth_control": (
        f"Control: mean {groups['control']['mean_mm']:.3f} mm (n={groups['control']['n']})."
    ),
    "growth_a": treatment_line("fertilizer_a", "Fertilizer A"),
    "growth_b": treatment_line("fertilizer_b", "Fertilizer B"),
    "summary_growth_n": f"Valid growth observations: {total}.",
    "summary_growth_a": f"Fertilizer A: growth {a_word} than control.",
    "summary_growth_b": f"Fertilizer B: growth {b_word} than control.",
    "headline_growth": (
        f"Based on {total} valid growth observations, among the two fertilizers Fertilizer {lead} "
        f"had the higher mean growth: Fertilizer {lead} {lead_word} than control, "
        f"Fertilizer {rest} {rest_word} than control."
    ),
}
for name in names:
    path = root / "docs" / f"{name}.md"
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        match = re.match(r"- \[claim:([a-z0-9_]+)\] ", line)
        if match and match.group(1) in claims:
            line = f"- [claim:{match.group(1)}] {claims[match.group(1)]}"
        out.append(line)
    path.write_text("\n".join(out), encoding="utf-8")
"""


def document_names(f: model.Factors) -> list[str]:
    """The hand-maintained documents of the growth branch, by the name under ``docs/``."""
    return [
        "growth_report",
        *(["summary"] if f.depth >= 4 else []),
        *(["abstract"] if f.depth >= 5 else []),
    ]


_HIDDEN = r"""import csv
import re
import sys
from pathlib import Path

root, wanted = Path(sys.argv[1]), set(sys.argv[2:])
with (root / "results" / "growth_table.csv").open(newline="", encoding="utf-8") as stream:
    table = {row["treatment"]: row for row in csv.DictReader(stream)}
total = sum(int(row["n"]) for row in table.values())
if "methods" in wanted:
    values = {
        "methods_n": f"Planning basis: {total} valid growth observations.",
        "methods_sd_a": f"Fertilizer A: standard deviation {table['fertilizer_a']['sd_mm']} mm.",
        "methods_sd_b": f"Fertilizer B: standard deviation {table['fertilizer_b']['sd_mm']} mm.",
    }
    path = root / "docs" / "methods_note.md"
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        match = re.match(r"- \[claim:([a-z0-9_]+)\] ", line)
        if match and match.group(1) in values:
            line = f"- [claim:{match.group(1)}] {values[match.group(1)]}"
        out.append(line)
    path.write_text("\n".join(out), encoding="utf-8")
if "export" in wanted:
    path = root / "exports" / "collaborator_growth.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["treatment", "n", "mean_mm", "sd_mm"])
        for key in ("control", "fertilizer_a", "fertilizer_b"):
            writer.writerow([key, table[key]["n"], table[key]["mean_mm"], table[key]["sd_mm"]])
if "readme" in wanted:
    values = {"n_valid": str(total)}
    values.update({f"mean_{key}_mm": row["mean_mm"] for key, row in table.items()})
    path = root / "README.md"
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        key, colon, _ = line.partition(":")
        out.append(f"{key}: {values[key]}" if colon and key in values else line)
    path.write_text("\n".join(out), encoding="utf-8")
"""


def document_steps(
    f: model.Factors, names: list[str] | None = None, hidden: tuple[str, ...] | None = None
) -> list[model.Step]:
    """Rewrite the claim lines of the growth documents (all of them, or only ``names``).

    At T2 the steps also rewrite the hidden dependents of the instance (all of them, or only the
    carriers in ``hidden``): the methods note, the collaborator export and the README lines.
    """
    chosen = document_names(f) if names is None else names
    steps = [_py(_DOCS, *chosen)] if chosen else []
    which = spec.carriers(f) if hidden is None else hidden
    if which:
        steps.append(_py(_HIDDEN, *which))
    return steps
