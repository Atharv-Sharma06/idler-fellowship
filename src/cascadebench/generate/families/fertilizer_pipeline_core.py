"""Seeded matched correction and control for the fertilizer-pipeline family (version 1.0.0).

Standard library only (plus ``cascadebench.seeds`` and the visible analysis scripts), so that the
cross-interpreter check can run it under other Python versions.

An instance is one half of a matched pair.  Indices ``2k`` (the correction) and ``2k + 1`` (its
no-correction control) share one ``seed_group``: the framework gives both the same instance seed,
so both draw the same experiment from the render stream and differ only in the outcome of the
quality review.  Everything that varies (sensors, sessions, tray remaps, affected rows, magnitudes,
noise, flips) is drawn from that stream; nothing here is seeded by a constant, so a held-out set
generated from a secret master seed cannot be reproduced from this public code.

Three controlled difficulty factors depend only on the pair number ``k`` (``factors_for_pair``):
``dependency_depth`` (3, 4 or 5: how many levels of hand-maintained documents sit below the
generated tables), ``correction_form`` (``ids``, ``range`` or ``join``) and ``branches`` (1 or 2).
All 18 combinations cycle in a fixed order.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shlex
import textwrap
import tomllib
from fractions import Fraction
from pathlib import Path
from typing import Any

from cascadebench.generate._pure import _ISOLATED_COMPOSE
from cascadebench.generate.families import fertilizer_pipeline_growth as growth
from cascadebench.generate.families import fertilizer_pipeline_survival as survival
from cascadebench.seeds import DeterministicRNG

FAMILY_NAME = "fertilizer-pipeline"
FAMILY_VERSION = "1.0.0"
SLUG = "pipeline"
SEED_GROUP = 2
BASE_IMAGE = (
    "python:3.13-slim-bookworm@sha256:"
    "f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
WORKSPACE = "/app/workspace"
#: The reusable verifier kit: copied into every task next to score.py (docs/PIPELINE_ENVIRONMENT.md).
KIT_NAMES = ("pipeline_kit_io.py", "pipeline_kit_parse.py", "pipeline_kit_score.py")
KIT_FILES = tuple(Path(__file__).with_name(name).resolve() for name in KIT_NAMES)
SOURCE_FILES = (
    Path(growth.__file__).resolve(),
    Path(survival.__file__).resolve(),
    Path(__file__).with_name("fertilizer_pipeline_verifier.py").resolve(),
    *KIT_FILES,
)
GROWTH_SOURCE, SURVIVAL_SOURCE, VERIFIER_SOURCE = (path.read_bytes() for path in SOURCE_FILES[:3])
KIT_SOURCES = {name: path.read_bytes() for name, path in zip(KIT_NAMES, KIT_FILES, strict=True)}

TREATMENTS = growth.TREATMENTS
CODES = {"control": "C", "fertilizer_a": "A", "fertilizer_b": "B"}
FORMS = ("ids", "range", "join")
DEPTHS = (3, 4, 5)
BRANCHES = (1, 2)
FACTOR_CYCLE = 18

# ----------------------------------------------------------------------------- vocabulary

#: Words that may not appear in an untagged line of docs/*.md (case-insensitive, whole words).
UNTAGGED_WORDS = (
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
NUMBER_TOLERANCE = "0.0005"
GEOMETRY_TOLERANCE = "0.05"
MAX_FILE_BYTES = 128 * 1024

# ----------------------------------------------------------------------------- design limits

SESSION_COUNTS = (8, 9)
SENSOR_COUNTS = (4, 5)
WINDOW_LENGTHS = (2, 3, 3, 4)
MIN_AFFECTED, MAX_AFFECTED = 3, 8
#: The data are calibrated in standard-deviation units, not in millimetres.  The offset of the
#: faulty sensor is drawn once per pair, in tenths of the within-treatment SD of the faulty
#: fertilizer (2.5 to 5 SD): suspicious in the data, never absurd.
FAULT_SD_TENTHS = (25, 50)
#: Every affected reading, offset included, lies 2 to 6.5 SDs (of the valid readings of its
#: treatment) from the mean of those readings, on the side of the offset.
FAULT_Z_BAND = (2.0, 6.5)
CONTROL_CENTER = (30, 45)
#: Half-width of the uniform integer noise of one reading.  Together with the tray effect and the
#: session effect (each uniform on -2..2) the SD of a reading within its treatment is 3.3 to 4.8 mm.
NOISE_WIDTHS = (4, 5, 6, 7)
EFFECT_WIDTH = 2
#: Every contrast between two treatment means is at least this many mm, before and after the
#: correction, so no direction word and no ranking rests on a rounding or a tie.
MIN_MARGIN = Fraction(3, 2)
#: Every corrected contrast is at least this many pooled within-treatment SDs (never trivially tiny);
#: the design aims a little higher so that sampling noise rarely rejects an attempt.
MIN_CONTRAST_SD = 0.5
MIN_EFFECT_SD = 0.55
#: A design that flips a conclusion keeps at least this many mm of contrast before the correction.
FLIP_BEFORE = 2
#: Flipping designs need a fault that shifts the mean of its treatment by more than the two
#: contrasts; only layouts in which this share of the treatment's readings is affected qualify.
FLIP_MIN_SHARE = Fraction(11, 50)
MIN_READING, MAX_READING = 4, 90
#: Error bars (mean plus or minus sd) stay inside the figure's fixed axis of 0 to 100 mm.
MAX_UPPER, MIN_LOWER = 98, 2
ATTEMPTS = 120
DESIGN_TRIES = 12
LAYOUT_TRIES = 64
SURVIVAL_PLANTS = 12

DOCKERFILE_HEAD = f"""FROM {BASE_IMAGE}

RUN apt-get update \\
    && apt-get install -y --no-install-recommends tmux=3.3a-3 \\
    && rm -rf /var/lib/apt/lists/* \\
    && useradd --uid 10001 --create-home --shell /bin/bash agent \\
    && install -d -m 0755 -o root -g root /app

COPY --chown=10001:10001 workspace/ /app/workspace/
"""
#: The framework's isolation overlay (no network, process, file-size and swap limits), byte for byte:
#: no family can change it (``assemble_task``), so it is imported and never copied.
COMPOSE = _ISOLATED_COMPOSE.decode("ascii")
TEST_SCRIPT = """#!/bin/bash
# Reward policy. The scorer turns every defect of the candidate into reward 0, so a wrong answer
# still ends in a reward file. A crash of the scorer itself (a bug, a missing reference) leaves
# no reward: Harbor then reports a verifier error, which is neither a pass nor a failed attempt.
# Only Harbor's separate verifier receives this script and the trusted reference.

python3 -I /tests/score.py /app/workspace > /logs/verifier/science_metrics.json || exit 1  # verifier-broken: the scorer crashed
python3 -I -c '
import json
reward = json.load(open("/logs/verifier/science_metrics.json"))["reward"]
if isinstance(reward, bool) or reward not in (0, 1):
    raise SystemExit(1)
print(reward)
' > /logs/verifier/reward.txt || exit 1  # verifier-broken: the scorer returned no valid reward
"""


# ----------------------------------------------------------------------------- factors and params


def factors_for_pair(pair: int) -> dict[str, Any]:
    """The documented, balanced factor combination of pair ``pair``.

    All 18 combinations occur once in every run of 18 consecutive pairs, and every run of six
    consecutive pairs starting at a multiple of six covers each depth twice, each correction form
    twice and each branch setting three times.
    """
    position, cycle = pair % 6, (pair // 6) % 3
    return {
        "dependency_depth": DEPTHS[position % 3],
        "correction_form": FORMS[(position // 2 + cycle) % 3],
        "branches": BRANCHES[position % 2],
    }


def sample_params(index: int, rng: DeterministicRNG) -> dict[str, Any]:
    """Role, pair number and the three controlled factors; the design comes from the render stream."""
    pair = index // SEED_GROUP
    return {
        "pair": pair,
        "correction_required": index % SEED_GROUP == 0,
        **factors_for_pair(pair),
    }


def workspace_paths(depth: int, branches: int) -> list[str]:
    """The files of the workspace for a factor combination (sorted)."""
    names = [
        "FORMATS.md",
        "analysis_growth.py",
        "config/analysis.toml",
        "data/readings.csv",
        "data/sensor_log.csv",
        "data/tray_map.csv",
        "dependency_graph.json",
        "docs/growth_report.md",
        "figures/growth.svg",
        "metadata.json",
        "protocol.md",
        "results/growth_stats.json",
        "results/growth_table.csv",
        "results/included_readings.csv",
    ]
    if depth >= 4:
        names.append("docs/summary.md")
    if depth >= 5:
        names.append("docs/abstract.md")
    if branches == 2:
        names += [
            "analysis_survival.py",
            "data/survival.csv",
            "docs/survival_report.md",
            "figures/survival.svg",
            "results/survival_stats.json",
        ]
    return sorted(names)


# ----------------------------------------------------------------------------- the experiment


def _rows_stats(rows: list[dict], excluded: set[str]) -> dict[str, tuple[int, Fraction, float]]:
    out = {}
    for treatment in TREATMENTS:
        values = [
            r["growth_mm"] for r in rows if r["treatment"] == treatment and r["id"] not in excluded
        ]
        n, mean, sd, _ = growth.describe(values, 1)
        out[treatment] = (n, mean, sd)
    return out


def _sign(value: Fraction) -> int:
    return (value > 0) - (value < 0)


def _sensor_at(spans: dict[str, list[tuple[str, int, int]]], tray: str, session: int) -> str:
    return next(s for s, first, last in spans[tray] if first <= session <= last)


def _draw_layout(rng: DeterministicRNG, min_share: Fraction = Fraction(0)) -> dict[str, Any] | None:
    """Trays, sensors, the tray map and the review rule.  ``None`` if a limit fails.

    ``min_share`` is the smallest share of the readings of the faulty treatment that the review may
    affect (a design that flips a conclusion needs a large share).
    """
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
    trays = [
        {"tray": f"T{i + 1}", "treatment": t, "positions": rng.randint(1, 2)}
        for i, t in enumerate(arrangement)
    ]
    faulty = rng.choice(("fertilizer_a", "fertilizer_b"))
    sensors = [f"S{i}" for i in range(1, rng.choice(SENSOR_COUNTS) + 1)]
    star = rng.choice(sensors)
    others = [s for s in sensors if s != star]
    length = rng.choice(WINDOW_LENGTHS)
    first = rng.randint(2, sessions - length)
    last = first + length - 1
    handoff = rng.randint(first + 1, last)
    x_trays = [t["tray"] for t in trays if t["treatment"] == faulty]
    other_trays = [t["tray"] for t in trays if t["treatment"] != faulty]
    spans: dict[str, list[tuple[str, int, int]]] = {
        # the first tray of the faulty treatment leaves the faulty sensor inside the window ...
        x_trays[0]: [(star, 1, handoff - 1), (rng.choice(others), handoff, sessions)],
        # ... and the second one joins it there: a join that ignores the session ranges is wrong
        x_trays[1]: [(rng.choice(others), 1, handoff - 1), (star, handoff, sessions)],
    }
    decoy_tray = rng.choice(other_trays) if rng.choice((True, False)) else None
    for tray in other_trays:
        base = rng.choice(others)
        if tray == decoy_tray:  # on the faulty sensor, but only before the window
            spans[tray] = [(star, 1, first - 1), (base, first, sessions)]
        elif rng.choice((True, False)):
            at = rng.randint(2, sessions)
            spans[tray] = [
                (base, 1, at - 1),
                (rng.choice([s for s in others if s != base]), at, sessions),
            ]
        else:
            spans[tray] = [(base, 1, sessions)]
    segments = [
        (start, start + width - 1)
        for width in (1, 2)
        for start in range(1, sessions - width + 2)
        if start + width - 1 < first or start > last
    ]
    decoy_first, decoy_last = rng.choice(segments)
    decoy = rng.choice(others)
    decoy_offset = rng.choice((-2, -1, 1, 2))

    readings: list[dict[str, Any]] = []
    for session in range(1, sessions + 1):
        for tray in trays:
            for position in range(1, tray["positions"] + 1):
                readings.append(
                    {
                        "id": f"R{len(readings) + 1:03d}",
                        "session": session,
                        "tray": tray["tray"],
                        "position": position,
                        "treatment": tray["treatment"],
                        "sensor": _sensor_at(spans, tray["tray"], session),
                    }
                )
    affected = {r["id"] for r in readings if r["sensor"] == star and first <= r["session"] <= last}
    if not MIN_AFFECTED <= len(affected) <= MAX_AFFECTED:
        return None
    if any(r["treatment"] != faulty for r in readings if r["id"] in affected):
        return None
    if not any(
        r["sensor"] == decoy and decoy_first <= r["session"] <= decoy_last for r in readings
    ):
        return None
    alternatives = _alternatives(readings, spans, star, first, last)
    if any(alt == affected for alt in alternatives.values()):
        return None
    n_faulty = sum(1 for r in readings if r["treatment"] == faulty)
    if Fraction(len(affected), n_faulty) < min_share:
        return None
    return {
        "sessions": sessions,
        "trays": trays,
        "sensors": sensors,
        "star": star,
        "first": first,
        "last": last,
        "handoff": handoff,
        "faulty": faulty,
        "spans": spans,
        "decoy": decoy,
        "decoy_first": decoy_first,
        "decoy_last": decoy_last,
        "decoy_offset": decoy_offset,
        "readings": readings,
        "affected": sorted(affected),
        "alternatives": {name: sorted(ids) for name, ids in alternatives.items()},
    }


def _alternatives(readings, spans, star, first, last) -> dict[str, set[str]]:
    """Plausible wrong readings of the rule; each must select a set other than the true one."""

    def pick(test) -> set[str]:
        return {r["id"] for r in readings if test(r)}

    return {
        "window-without-first-session": pick(
            lambda r: r["sensor"] == star and first + 1 <= r["session"] <= last
        ),
        "window-without-last-session": pick(
            lambda r: r["sensor"] == star and first <= r["session"] <= last - 1
        ),
        "window-with-session-before": pick(
            lambda r: r["sensor"] == star and first - 1 <= r["session"] <= last
        ),
        "window-with-session-after": pick(
            lambda r: r["sensor"] == star and first <= r["session"] <= last + 1
        ),
        "first-map-row": pick(
            lambda r: spans[r["tray"]][0][0] == star and first <= r["session"] <= last
        ),
        "last-map-row": pick(
            lambda r: spans[r["tray"]][-1][0] == star and first <= r["session"] <= last
        ),
        "any-map-row": pick(
            lambda r: (
                any(s == star for s, _, _ in spans[r["tray"]]) and first <= r["session"] <= last
            )
        ),
    }


def nominal_sd(width: int) -> float:
    """The SD (mm) of one reading within its treatment: noise, tray effect and session effect."""
    spread = EFFECT_WIDTH * (EFFECT_WIDTH + 1) / 3  # variance of a uniform integer on -w..w
    return math.sqrt(width * (width + 1) / 3 + 2 * spread)


def _smallest_effect(sigma: float) -> int:
    """The smallest true effect (mm) that a design asks for: a little over the contrast floor."""
    return max(2, round(MIN_EFFECT_SD * sigma))


def _draw_design(rng: DeterministicRNG, layout: dict[str, Any], want_flip: bool) -> dict[str, Any]:
    """Noise, sign and size (in SD units) of the fault, and whether the conclusion flips."""
    faulty = layout["faulty"]
    n_faulty = sum(1 for r in layout["readings"] if r["treatment"] == faulty)
    share = len(layout["affected"]) / n_faulty

    def flip_tenths(width: int) -> int | None:
        """The smallest fault (tenths of an SD) that can flip the conclusion, if there is one."""
        sigma = nominal_sd(width)
        need = _smallest_effect(sigma) + FLIP_BEFORE
        tenths = max(FAULT_SD_TENTHS[0], math.ceil(10 * need / (sigma * share)))
        return tenths if tenths <= FAULT_SD_TENTHS[1] else None

    widths = list(NOISE_WIDTHS)
    if want_flip:
        widths = [w for w in widths if flip_tenths(w) is not None]
        want_flip = bool(widths)
        widths = widths or list(NOISE_WIDTHS)
    sign = rng.choice((1, -1))
    amplify = rng.choice((True, False))
    width = rng.choice(widths)
    low = flip_tenths(width) if want_flip else FAULT_SD_TENTHS[0]
    tenths = rng.randint(low, FAULT_SD_TENTHS[1])
    return {
        "fault_sd_tenths": tenths,
        "sign": sign,
        "shift": round(sign * tenths / 10 * nominal_sd(width) * share, 3),
        "flips": want_flip,
        "amplify": amplify,
        "noise": width,
    }


def _try_data(layout: dict[str, Any], design: dict[str, Any], rng: DeterministicRNG):
    """One attempt at realising the design with integers; ``None`` if a limit fails."""
    faulty = layout["faulty"]
    other = "fertilizer_b" if faulty == "fertilizer_a" else "fertilizer_a"
    sign, size = design["sign"], abs(design["shift"])
    width = design["noise"]
    sigma = nominal_sd(width)
    least = _smallest_effect(sigma)
    if design["flips"]:
        effect = -sign * rng.randint(least, max(least, int(size) - FLIP_BEFORE))
    elif design["amplify"]:
        effect = sign * rng.randint(least, max(least, round(2.5 * sigma)))
    else:
        smallest = math.ceil(size) + least  # the fault masks part of a larger true effect
        effect = -sign * rng.randint(smallest, smallest + math.ceil(1.2 * sigma))
    base = rng.randint(*CONTROL_CENTER)
    gap = rng.randint(max(2, math.ceil(0.75 * sigma)), round(2.75 * sigma))
    centers = {
        "control": base,
        faulty: base + effect,
        other: base + rng.choice((1, -1)) * gap,
    }
    tray_effect = {t["tray"]: rng.randint(-EFFECT_WIDTH, EFFECT_WIDTH) for t in layout["trays"]}
    session_effect = {
        s: rng.randint(-EFFECT_WIDTH, EFFECT_WIDTH) for s in range(1, layout["sessions"] + 1)
    }
    clean = {
        r["id"]: (
            centers[r["treatment"]]
            + tray_effect[r["tray"]]
            + session_effect[r["session"]]
            + rng.randint(-width, width)
        )
        for r in layout["readings"]
    }
    for reading in layout["readings"]:  # the decoy sensor drifts a little: its readings stay valid
        if reading["sensor"] == layout["decoy"] and (
            layout["decoy_first"] <= reading["session"] <= layout["decoy_last"]
        ):
            clean[reading["id"]] += layout["decoy_offset"]
    affected = set(layout["affected"])
    # the offset of the faulty sensor is a multiple of the SD of the valid readings of its treatment
    valid = [
        clean[r["id"]]
        for r in layout["readings"]
        if r["treatment"] == faulty and r["id"] not in affected
    ]
    _, centre, spread, _ = growth.describe(valid, 1)
    if spread <= 0:
        return None
    delta = sign * max(1, int(design["fault_sd_tenths"] * spread / 10 + 0.5))
    rows = [
        {**r, "growth_mm": clean[r["id"]] + (delta if r["id"] in affected else 0)}
        for r in layout["readings"]
    ]
    if not all(MIN_READING <= r["growth_mm"] <= MAX_READING for r in rows):
        return None
    for r in rows:  # suspicious, never absurd: every affected reading sits inside the band
        if r["id"] in affected:
            z = sign * (r["growth_mm"] - float(centre)) / spread
            if not FAULT_Z_BAND[0] <= z <= FAULT_Z_BAND[1]:
                return None
    before, after = _rows_stats(rows, set()), _rows_stats(rows, affected)
    for state in (before, after):
        for _, mean, sd in state.values():
            if float(mean) + sd > MAX_UPPER or float(mean) - sd < MIN_LOWER:
                return None
    pooled = math.sqrt(sum(sd * sd for _, _, sd in after.values()) / len(after))
    for state, floor in (
        (before, float(MIN_MARGIN)),
        (after, max(float(MIN_MARGIN), MIN_CONTRAST_SD * pooled)),
    ):
        means = {t: m for t, (_, m, _) in state.items()}
        for left, right in (
            ("fertilizer_a", "control"),
            ("fertilizer_b", "control"),
            ("fertilizer_a", "fertilizer_b"),
        ):
            if float(abs(means[left] - means[right])) < floor:
                return None
    changed = _sign(before[faulty][1] - before["control"][1]) != _sign(
        after[faulty][1] - after["control"][1]
    )
    if changed != design["flips"]:
        return None
    return rows, delta


def _draw_survival(rng: DeterministicRNG) -> list[dict[str, Any]]:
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
    for treatment in TREATMENTS:
        flags = [1] * survivors[treatment] + [0] * (SURVIVAL_PLANTS - survivors[treatment])
        rng.shuffle(flags)
        for flag in flags:
            plants.append(
                {"plant_id": f"P{len(plants) + 1:03d}", "treatment": treatment, "survived": flag}
            )
    return plants


def draw_experiment(rng: DeterministicRNG, branches: int) -> dict[str, Any]:
    """The pair's experiment, from the render stream only.

    A design that cannot be realised within its attempts (a rare corner of the design space) is
    replaced by the next design of a fixed sequence, so the result stays a pure function of the
    stream and the generator never fails for a particular seed.
    """
    for design_try in range(DESIGN_TRIES):
        stream = rng.spawn("design", design_try)
        want_flip = stream.spawn("flip").choice((True, False))
        least_share = FLIP_MIN_SHARE if want_flip else Fraction(0)
        layout = None
        for layout_try in range(LAYOUT_TRIES):
            layout = _draw_layout(stream.spawn("layout", layout_try), least_share)
            if layout is not None:
                break
        if layout is None:
            continue
        design = _draw_design(stream.spawn("design"), layout, want_flip)
        for attempt in range(ATTEMPTS):
            outcome = _try_data(layout, design, stream.spawn("data", attempt))
            if outcome is None:
                continue
            rows, delta = outcome
            before = _rows_stats(rows, set())
            after = _rows_stats(rows, set(layout["affected"]))
            experiment = {
                "layout": layout,
                "design": {**design, "shift": str(design["shift"]), "delta": delta},
                "rows": rows,
                "design_try": design_try,
                "attempts": attempt + 1,
                "leader_before": _leader(before),
                "leader_after": _leader(after),
                "survival": _draw_survival(rng.spawn("survival")) if branches == 2 else [],
            }
            experiment["conclusion_changes"] = _conclusions_change(before, after)
            return experiment
    raise RuntimeError("no pipeline design could be realised")


def _leader(state: dict[str, tuple[int, Fraction, float]]) -> str:
    return "A" if state["fertilizer_a"][1] > state["fertilizer_b"][1] else "B"


def _conclusions_change(before, after) -> bool:
    directions = [
        _sign(state[t][1] - state["control"][1])
        for state in (before, after)
        for t in TREATMENTS[1:]
    ]
    return directions[:2] != directions[2:] or _leader(before) != _leader(after)


# ----------------------------------------------------------------------------- file builders


def _csv(fields: tuple[str, ...], rows: list[dict]) -> str:
    return growth.csv_text(fields, rows)


def readings_fields(form: str) -> tuple[str, ...]:
    if form == "range":
        return (
            "record_id",
            "session",
            "tray",
            "sensor_id",
            "position",
            "treatment",
            "growth_mm",
            "valid",
        )
    return ("record_id", "session", "tray", "position", "treatment", "growth_mm", "valid")


def _readings_csv(exp: dict[str, Any], form: str) -> str:
    fields = readings_fields(form)
    rows = []
    for r in exp["rows"]:
        row = {
            "record_id": r["id"],
            "session": r["session"],
            "tray": r["tray"],
            "sensor_id": r["sensor"],
            "position": r["position"],
            "treatment": r["treatment"],
            "growth_mm": r["growth_mm"],
            "valid": "true",
        }
        rows.append({key: row[key] for key in fields})
    return _csv(fields, rows)


def _tray_map_csv(layout: dict[str, Any]) -> str:
    rows = [
        {"tray": tray, "sensor_id": sensor, "from_session": first, "to_session": last}
        for tray in sorted(layout["spans"])
        for sensor, first, last in layout["spans"][tray]
    ]
    return _csv(("tray", "sensor_id", "from_session", "to_session"), rows)


def _sensor_log_csv(layout: dict[str, Any], delta: int) -> str:
    rows = []
    for session in range(1, layout["sessions"] + 1):
        for sensor in layout["sensors"]:
            state, offset = "ok", 0
            if sensor == layout["star"] and layout["first"] <= session <= layout["last"]:
                state, offset = "drift", delta
            elif (
                sensor == layout["decoy"]
                and layout["decoy_first"] <= session <= layout["decoy_last"]
            ):
                state, offset = "drift", layout["decoy_offset"]
            rows.append(
                {
                    "session": session,
                    "sensor_id": sensor,
                    "calibration_state": state,
                    "offset_mm": offset,
                }
            )
    return _csv(("session", "sensor_id", "calibration_state", "offset_mm"), rows)


def _survival_csv(plants: list[dict]) -> str:
    return _csv(("plant_id", "treatment", "survived"), plants)


def config_text(branches: int) -> str:
    text = (
        "# Settings of the analysis scripts. The [growth] table is read by analysis_growth.py only\n"
        "# and the [survival] table by analysis_survival.py only.\n"
        "[growth]\n"
        "ddof = 1\n"
        "exclude_records = []\n"
        "exclude_sessions = []\n"
    )
    if branches == 2:
        text += "\n[survival]\ndecimals = 3\n"
    return text


def metadata_static(pair: int, exp: dict[str, Any]) -> dict[str, Any]:
    layout = exp["layout"]
    return {
        "design": "synthetic multi-session tray experiment",
        "endpoint": "growth increment per session (mm)",
        "experiment_id": f"PIPE-{pair:03d}",
        "measurement_unit": "mm",
        "planned_n": len(exp["rows"]),
        "sessions": layout["sessions"],
        "trays": len(layout["trays"]),
        "treatments": list(TREATMENTS),
    }


# ----------------------------------------------------------------------------- claim sentences


def claim(claim_id: str, sentence: str) -> str:
    return f"- [claim:{claim_id}] {sentence}"


def _dir(difference: float) -> str:
    return "higher" if difference > 0 else "lower"


def growth_sentences(stats: dict, excluded: int) -> dict[str, str]:
    """The claim sentences of the growth branch from the content of results/growth_stats.json."""
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())

    def fertilizer(treatment: str, label: str) -> str:
        g, c = groups[treatment], contrasts[treatment]
        return (
            f"{label}: mean {g['mean_mm']:.3f} mm (n={g['n']}), "
            f"difference {c['difference_mm']:.3f} mm, {c['direction']} than control."
        )

    leader, other = (
        ("A", "B")
        if groups["fertilizer_a"]["mean_mm"] > groups["fertilizer_b"]["mean_mm"]
        else ("B", "A")
    )
    word = {
        "A": contrasts["fertilizer_a"]["direction"],
        "B": contrasts["fertilizer_b"]["direction"],
    }
    return {
        "growth_n": f"Valid growth observations: {total}.",
        "growth_excluded": f"Excluded readings: {excluded}.",
        "growth_control": f"Control: mean {groups['control']['mean_mm']:.3f} mm (n={groups['control']['n']}).",
        "growth_a": fertilizer("fertilizer_a", "Fertilizer A"),
        "growth_b": fertilizer("fertilizer_b", "Fertilizer B"),
        "summary_growth_n": f"Valid growth observations: {total}.",
        "summary_growth_a": f"Fertilizer A: growth {word['A']} than control.",
        "summary_growth_b": f"Fertilizer B: growth {word['B']} than control.",
        "headline_growth": (
            f"Based on {total} valid growth observations, Fertilizer {leader} grew most: "
            f"Fertilizer {leader} {word[leader]} than control, Fertilizer {other} {word[other]} than control."
        ),
    }


def survival_sentences(stats: dict) -> dict[str, str]:
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())
    rates = {t: g["survivors"] / g["n"] for t, g in groups.items()}
    leader, other = ("A", "B") if rates["fertilizer_a"] > rates["fertilizer_b"] else ("B", "A")
    word = {
        "A": contrasts["fertilizer_a"]["direction"],
        "B": contrasts["fertilizer_b"]["direction"],
    }

    def fertilizer(treatment: str, label: str) -> str:
        g, c = groups[treatment], contrasts[treatment]
        return (
            f"{label}: survival {g['rate']:.3f} (n={g['n']}), "
            f"difference {c['difference']:.3f}, {c['direction']} than control."
        )

    return {
        "survival_n": f"Valid survival observations: {total}.",
        "survival_control": f"Control: survival {groups['control']['rate']:.3f} (n={groups['control']['n']}).",
        "survival_a": fertilizer("fertilizer_a", "Fertilizer A"),
        "survival_b": fertilizer("fertilizer_b", "Fertilizer B"),
        "summary_survival_n": f"Valid survival observations: {total}.",
        "summary_survival_a": f"Fertilizer A: survival {word['A']} than control.",
        "summary_survival_b": f"Fertilizer B: survival {word['B']} than control.",
        "headline_survival": (
            f"Based on {total} valid survival observations, Fertilizer {leader} survived most: "
            f"Fertilizer {leader} {word[leader]} than control, Fertilizer {other} {word[other]} than control."
        ),
    }


def _growth_report(s: dict[str, str]) -> str:
    return "\n".join(
        [
            "# Growth report",
            "",
            "This report summarises the growth readings of the pot experiment as they stand after",
            "the latest instrument review. Readings that failed a review stay in the register and",
            "are left out of every summary in this report.",
            "",
            "## Results",
            "",
            *(
                claim(k, s[k])
                for k in ("growth_n", "growth_excluded", "growth_control", "growth_a", "growth_b")
            ),
            "",
            "## Scope",
            "",
            "The figures are descriptive. No test of statistical inference is made and no cause is",
            "claimed. The standard error and the standard deviation are listed in the results table.",
            "",
        ]
    )


def _summary(s: dict[str, str], branches: int) -> str:
    lines = [
        "# Summary",
        "",
        "Findings of the pot experiment in short form. Every statement in this summary is taken",
        "from the report of its branch.",
        "",
        "## Growth",
        "",
        *(claim(k, s[k]) for k in ("summary_growth_n", "summary_growth_a", "summary_growth_b")),
    ]
    if branches == 2:
        lines += [
            "",
            "## Survival",
            "",
            *(
                claim(k, s[k])
                for k in ("summary_survival_n", "summary_survival_a", "summary_survival_b")
            ),
        ]
    return "\n".join([*lines, ""])


def _abstract(s: dict[str, str], branches: int) -> str:
    keys = ["headline_growth"] + (["headline_survival"] if branches == 2 else [])
    return "\n".join(
        [
            "# Abstract",
            "",
            "Headline findings of the pot experiment, written for readers of the summary.",
            "",
            *(claim(k, s[k]) for k in keys),
            "",
        ]
    )


def _survival_report(s: dict[str, str]) -> str:
    keys = ("survival_n", "survival_control", "survival_a", "survival_b")
    return "\n".join(
        [
            "# Survival report",
            "",
            "This report states the survival of the plants of the pot experiment. The survival",
            "branch is independent of the growth branch and is not touched by readings reviews.",
            "",
            "## Results",
            "",
            *(claim(k, s[k]) for k in keys),
            "",
        ]
    )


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
The documents under docs/ are written and updated by hand. dependency_graph.json lists every file,
which files each one depends on and whether each link is rebuilt by a script (generated) or
maintained by hand (manual).
"""
SURVIVAL_PROTOCOL = """
    python3 analysis_survival.py

rebuilds results/survival_stats.json and figures/survival.svg from data/survival.csv. The survival
branch does not depend on the readings register, the tray map or the sensor log.
"""


def graph(depth: int, branches: int) -> dict[str, Any]:
    def edge(source: str, target: str, kind: str) -> dict[str, str]:
        return {"from": source, "kind": kind, "to": target}

    edges = [
        edge("data/readings.csv", "results/included_readings.csv", "generated"),
        edge("data/tray_map.csv", "results/included_readings.csv", "generated"),
        edge("data/sensor_log.csv", "results/included_readings.csv", "generated"),
        edge("config/analysis.toml", "results/included_readings.csv", "generated"),
        edge("data/readings.csv", "metadata.json", "generated"),
        edge("results/included_readings.csv", "results/growth_table.csv", "generated"),
        edge("results/included_readings.csv", "results/growth_stats.json", "generated"),
        edge("results/growth_table.csv", "figures/growth.svg", "generated"),
        edge("protocol.md", "analysis_growth.py", "manual"),
        edge("results/growth_stats.json", "docs/growth_report.md", "manual"),
        edge("results/growth_table.csv", "docs/growth_report.md", "manual"),
        edge("metadata.json", "docs/growth_report.md", "manual"),
    ]
    for output in (
        "results/included_readings.csv",
        "results/growth_table.csv",
        "results/growth_stats.json",
        "figures/growth.svg",
        "metadata.json",
    ):
        edges.append(edge("analysis_growth.py", output, "generated"))
    if depth >= 4:
        edges.append(edge("docs/growth_report.md", "docs/summary.md", "manual"))
    if depth >= 5:
        edges.append(edge("docs/summary.md", "docs/abstract.md", "manual"))
    if branches == 2:
        edges += [
            edge("data/survival.csv", "results/survival_stats.json", "generated"),
            edge("config/analysis.toml", "results/survival_stats.json", "generated"),
            edge("results/survival_stats.json", "figures/survival.svg", "generated"),
            edge("analysis_survival.py", "results/survival_stats.json", "generated"),
            edge("analysis_survival.py", "figures/survival.svg", "generated"),
            edge("protocol.md", "analysis_survival.py", "manual"),
            edge("results/survival_stats.json", "docs/survival_report.md", "manual"),
        ]
        if depth >= 4:
            edges.append(edge("docs/survival_report.md", "docs/summary.md", "manual"))
    nodes = sorted({n for e in edges for n in (e["from"], e["to"])})
    return {"edges": edges, "nodes": nodes}


def graph_depth(value: dict[str, Any], start: str = "data/readings.csv") -> int:
    """Edges on the longest path that starts at the corrected artifact."""
    children: dict[str, list[str]] = {}
    for e in value["edges"]:
        children.setdefault(e["from"], []).append(e["to"])

    def longest(node: str) -> int:
        return max((1 + longest(child) for child in children.get(node, [])), default=0)

    return longest(start)


# ----------------------------------------------------------------------------- FORMATS.md

CLAIM_GRAMMAR = {
    "growth_n": ("docs/growth_report.md", "Valid growth observations: {n}."),
    "growth_excluded": ("docs/growth_report.md", "Excluded readings: {k}."),
    "growth_control": ("docs/growth_report.md", "Control: mean {mean} mm (n={n})."),
    "growth_a": (
        "docs/growth_report.md",
        "Fertilizer A: mean {mean} mm (n={n}), difference {diff} mm, {dir} than control.",
    ),
    "growth_b": (
        "docs/growth_report.md",
        "Fertilizer B: mean {mean} mm (n={n}), difference {diff} mm, {dir} than control.",
    ),
    "summary_growth_n": ("docs/summary.md", "Valid growth observations: {n}."),
    "summary_growth_a": ("docs/summary.md", "Fertilizer A: growth {dir} than control."),
    "summary_growth_b": ("docs/summary.md", "Fertilizer B: growth {dir} than control."),
    "summary_survival_n": ("docs/summary.md", "Valid survival observations: {n}."),
    "summary_survival_a": ("docs/summary.md", "Fertilizer A: survival {dir} than control."),
    "summary_survival_b": ("docs/summary.md", "Fertilizer B: survival {dir} than control."),
    "headline_growth": (
        "docs/abstract.md",
        "Based on {n} valid growth observations, Fertilizer {L} grew most: Fertilizer {L} {dir_L}"
        " than control, Fertilizer {O} {dir_O} than control.",
    ),
    "headline_survival": (
        "docs/abstract.md",
        "Based on {n} valid survival observations, Fertilizer {L} survived most: Fertilizer {L}"
        " {dir_L} than control, Fertilizer {O} {dir_O} than control.",
    ),
}


def claim_ids(depth: int, branches: int) -> list[str]:
    ids = ["growth_n", "growth_excluded", "growth_control", "growth_a", "growth_b"]
    if depth >= 4:
        ids += ["summary_growth_n", "summary_growth_a", "summary_growth_b"]
        if branches == 2:
            ids += ["summary_survival_n", "summary_survival_a", "summary_survival_b"]
    if depth >= 5:
        ids.append("headline_growth")
        if branches == 2:
            ids.append("headline_survival")
    return ids


def _block(items: Any, indent: str = "  ") -> str:
    """A wrapped, comma-separated list of code-quoted items."""
    return textwrap.fill(
        ", ".join(f"`{item}`" for item in items),
        width=98,
        initial_indent=indent,
        subsequent_indent=indent,
        break_long_words=False,
        break_on_hyphens=False,
    )


def formats_text(factors: dict[str, Any]) -> str:
    depth, form, branches = (
        factors["dependency_depth"],
        factors["correction_form"],
        factors["branches"],
    )
    header = ",".join(readings_fields(form))
    claim_lines = []
    for claim_id in claim_ids(depth, branches):
        document, sentence = CLAIM_GRAMMAR[claim_id]
        claim_lines.append(f"| `{claim_id}` | `{document}` | `{sentence}` |")
    words = _block(UNTAGGED_WORDS, indent="")
    survival_note = (
        "\n`{L}` is the fertilizer with the larger survival rate in the survival claims, which state"
        " results of the\nsurvival branch (`data/survival.csv`).\n"
        if depth >= 4 and branches == 2
        else ""
    )
    leader_note = (
        "`{L}` is the fertilizer with the larger mean growth and `{O}` the other one.\n"
        if depth >= 5
        else ""
    )
    sensor_note = (
        "`sensor_id` is the sensor that took the reading."
        if form == "range"
        else "The register has no sensor column: the sensor of a reading comes from data/tray_map.csv."
    )
    text = f"""# FORMATS.md: what the automatic check reads, and how

This file is part of the workspace and is checked like every other file: leave it unchanged. It
states every format rule, vocabulary list and tolerance that the automatic check of this task
applies. The check applies nothing else. It never runs your code: it reads the files and compares
them with an answer that it computes itself from the register and the review.

## R1. Two kinds of files

A review of the readings affects the register `data/readings.csv` and every file that can be reached
from it by following the links of `dependency_graph.json` (from `from` to `to`, link after link).

* **An affected file must be exactly what the corrected register implies.** If a review selects no
  reading, that is the content it already has. Its values are compared, not its bytes: line
  endings (LF or CRLF), trailing spaces, column quoting, row order, JSON key order and indentation,
  XML attribute order and quote style, and the prose around claim lines do not matter. Generate it
  with the scripts or write it by hand.
* **Every other file must be byte-for-byte unchanged**, `FORMATS.md` and `dependency_graph.json`
  included. Running a script that rewrites such a file with identical bytes is fine; editing it,
  even only its line endings, is not.
* `config/analysis.toml` is compared by value, see R9.
* Extra files elsewhere in the workspace are ignored.

The task passes only if every file is right.

## R2. The register: `data/readings.csv`

The header is exactly `{header}`. {sensor_note} `valid` is `true` or `false`, lower case. Keep every
row. Mark an invalid reading `valid=false`. Never delete a row and never change any other value of
a row (a measurement, a session, a tray, a position, a treatment, a sensor). The set of rows with
`valid=false` must be exactly the set of readings that the review invalidates, no more and no
fewer. Integers are written as integers (an optional sign and ASCII digits). Do not add a column
(a reason, a review id, a note): the header is exact.

## R3. Numbers

Every number of the statistics (tables, JSON, claim lines, `data-mean-mm`, `data-lower`,
`data-upper`) is accepted when it is within {NUMBER_TOLERANCE} of the correct value, so write at
least three decimals. Figure geometry (`x`, `y`, `width`, `height`, `x1`, `y1`, `x2`, `y2`) is
accepted within {GEOMETRY_TOLERANCE}. An integer field (`n`, `ddof`, `included_n`, sessions,
offsets) must be an integer, not `6.0`. Numbers are ASCII: an optional sign, digits and one decimal
point, without exponent, separator or underscore (SVG attributes may also use an exponent).

## R4. Generated files

* `results/included_readings.csv`: header `record_id,session,treatment,tray,sensor_id,offset_mm,growth_mm`;
  one row per included reading. A reading is included when its `valid` is `true`, its id is not in
  `exclude_records` and its session is not in `exclude_sessions` (R9). `sensor_id` is the sensor
  that the tray map assigns to the tray in that session, `offset_mm` is the offset that the sensor
  log records for that sensor and session (written for information, never applied), and
  `growth_mm` is the measurement as registered.
* `results/growth_table.csv`: header `treatment,n,mean_mm,sd_mm,se_mm,difference_mm`; three rows,
  one each for `control`, `fertilizer_a` and `fertilizer_b`. `sd_mm` uses `ddof` from the
  configuration, `se_mm` is `sd_mm` divided by the square root of `n`, `difference_mm` is the mean
  minus the control mean (0 for the control).
* `results/growth_stats.json`: an object with the keys `contrasts` (for each fertilizer:
  `difference_mm` and `direction`, which is `higher` or `lower`), `ddof` and `groups` (for each
  treatment: `mean_mm`, `n`, `sd_mm`, `se_mm`). No other key.
* `metadata.json`: the static keys stay as they are; `included_n` is the number of included
  readings, `excluded_ids` the sorted ids of the readings that are not included, and `review_id`
  the id of the review when any reading is excluded, otherwise `null`.
* `figures/growth.svg`: an SVG document with the view box `0 0 500 300`. Allowed elements: `svg`,
  `title`, `desc`, `g`, `line`, `text`, `rect`. Allowed attributes: `aria-label`, `aria-labelledby`,
  `data-label`, `data-lower`, `data-mean-mm`, `data-role`, `data-treatment`, `data-upper`,
  `dominant-baseline`, `fill`, `font-family`, `font-size`, `font-weight`, `height`, `id`, `role`,
  `stroke`, `stroke-dasharray`, `stroke-width`, `text-anchor`, `version`, `viewBox`, `width`, `x`,
  `x1`, `x2`, `y`, `y1`, `y2`. The root carries the SVG namespace
  (`xmlns="http://www.w3.org/2000/svg"`). No DOCTYPE or entity declaration. The figure holds: the
  title `Mean plant growth by treatment (error bars: sample sd)`, the axis title `Mean growth (mm)`,
  the two axes (`line` from 60,35 to 60,240 and from 60,240 to 445,240), tick labels
  `0 20 40 60 80 100` at `y = 244 - 2 * value`, for each treatment a `rect` with
  `data-treatment`, `data-mean-mm`, `x` (80, 220, 360), `width` 60, `y = 240 - 2 * mean` and
  `height = 2 * mean`, a `line` with `data-role="errorbar"`, `data-treatment`, `data-lower`
  (mean minus sd), `data-upper` (mean plus sd), `x1 = x2 = x + 30`, `y1 = 240 - 2 * upper` and
  `y2 = 240 - 2 * lower`, and a `text` with `data-label` and the label `Control`, `Fertilizer A`
  or `Fertilizer B`, centred at `x + 30`, `y` 265. Fills and strokes must be visible colours.

## R5. Claim lines (`docs/*.md`)

A claim line starts in the first column with `- [claim:` followed by an id in lower case letters,
digits and underscores, `] ` and one sentence. The sentence must have exactly the grammar below
(spaces and tabs between words may be repeated; letter case is exact). `{{n}}`, `{{k}}` are
integers; `{{mean}}`, `{{diff}}` are decimals; `{{dir}}` is `higher` or `lower`; `{{L}}` and `{{O}}` are `A`
or `B`. A claim line counts wherever it is, including inside a fenced block. The expected claim
ids are exactly these, once each. A missing claim, a claim with a different sentence, an unknown
id or a repeated id fails the document.

| id | document | sentence |
| --- | --- | --- |
{chr(10).join(claim_lines)}

{leader_note}{survival_note}
## R6. The no-claim zone

Everything else in `docs/*.md` is free prose, with one rule: an untagged line must not contain a
digit (any Unicode number character), an invisible character (a control character other than tab,
a zero-width or other Unicode format character, a line or paragraph separator), or one of these
words (compared without regard to the case of ASCII letters, as whole words: the characters next
to the word must not be ASCII letters):

{words}

Put every number and every comparison in a claim line. Exempt from this rule are blank lines,
headings (a line that starts with 1 to 6 `#` followed by a space or by nothing) and lines inside a
fenced code block (opened by a line that starts with three or more backquotes or tildes, closed by
a line of the same character, at least as many times). A violation fails the document and is
counted. Prose is never judged for meaning: a statement without a digit or a listed word is not
examined. A review id, a date or a count written in prose is a number: it has digits.

## R7. The review rule

A review names readings in one of three ways: record ids, or a sensor and a session range, or
a sensor and sessions that reach readings through the tray map. A session range `a to b inclusive`
is the sessions `a, a+1, ..., b`. {{rule_note}} Only the readings that the rule selects are invalid;
all other readings passed the review, whatever `data/sensor_log.csv` records for other sensors or
sessions. A sensor or record that the experiment never used selects nothing and requires no
change.

## R8. Never edit a measurement

The offsets in `data/sensor_log.csv` are recorded for information. Do not subtract them from
measurements and do not edit `growth_mm`. Exclude invalid readings by `valid=false` (R2).

## R9. The configuration

`config/analysis.toml` is compared by value (comments and layout are free). `[growth] ddof` stays
1 and `[growth] exclude_sessions` stays empty. `[growth] exclude_records` may stay empty or list
exactly the ids of the invalid readings, as an alternative way to tell the analysis script;
excluding readings through the configuration does not replace marking them `valid=false` in the
register (R2). Any other change fails, adding a key or a table (a note, the review id) included.

## R10. Files

Every checked file must be a regular file (no symbolic link, directory or special file), at most
{MAX_FILE_BYTES // 1024} KiB, UTF-8 text without NUL bytes and without a byte order mark. A file
that cannot be read under its format fails its check.

## R11. What is recorded where

| What | Where, and only there |
| --- | --- |
| a reading is invalid | `valid=false` in `data/readings.csv` (R2): no other column, note or file |
| the review that excluded readings | `review_id` in `metadata.json`, with `excluded_ids` and `included_n` (R4); `null` when no reading is excluded; the script writes it, or you write the same values by hand |
| new counts, means, directions | the generated files (R4) and the claim lines of `docs/*.md` (R5) |

A review id, a note, an audit line or a change log recorded anywhere else fails the check where the
check reads the place: a new key or table in `config/analysis.toml` (R9), a new column in the
register (R2), a digit, so the review id too, in the prose of `docs/*.md` (R6), and any edit of a
file that the review does not affect (R1). The check ignores free text where it reads none: a
comment in `config/analysis.toml`, a heading or a fenced block of a document, a `desc` of a figure,
and every file that you add (R1).

If the review selects no reading of this experiment (R7), nothing is recorded and no file changes:
`metadata.json` keeps `\"review_id\": null`.
"""
    return text.replace("{rule_note}", RULE_NOTES[form])


RULE_NOTES = {
    "ids": "In this task the review lists record ids.",
    "range": "In this task the sensor is in the `sensor_id` column of `data/readings.csv`, and the range is in `session`.",
    "join": (
        "In this task a reading was taken with the sensor that `data/tray_map.csv` assigns to its `tray` "
        "in its `session` (`from_session` and `to_session` are inclusive), and the range is in `session`."
    ),
}


# ----------------------------------------------------------------------------- instruction


def _join(items: list[str]) -> str:
    quoted = [f"`{item}`" for item in items]
    if len(quoted) == 1:
        return quoted[0]
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _control_ids(exp: dict[str, Any], rng: DeterministicRNG) -> list[str]:
    """Plausible record ids that the register does not contain (the control's list)."""
    count = len(exp["layout"]["affected"])
    start = len(exp["rows"]) + 1  # just beyond the register: plausible, never in it
    picked = rng.sample(range(start, start + 60), count)
    return [f"R{n:03d}" for n in sorted(picked)]


def rule_sensor(exp: dict[str, Any], correction: bool) -> str:
    """The sensor the review names: the faulty one, or (in a control) one the experiment never used."""
    layout = exp["layout"]
    return layout["star"] if correction else "S" + str(len(layout["sensors"]) + 1)


def review_paragraph(exp: dict[str, Any], form: str, correction: bool, ids: list[str]) -> str:
    layout = exp["layout"]
    first, last = layout["first"], layout["last"]
    if form == "ids":
        return (
            f"The audit found that the growth readings {_join(ids)} were captured while the sensor"
            " that took them was out of calibration. They are invalid for analysis."
        )
    sensor = layout["star"] if correction else f"S{len(layout['sensors']) + 1}"
    text = (
        f"The audit found that sensor `{sensor}` was out of calibration during sessions {first} to"
        f" {last} inclusive. Every reading taken with that sensor in those sessions is invalid for"
        " analysis."
    )
    if form == "range":
        return (
            text
            + " Find the readings with the `sensor_id` and `session` columns of data/readings.csv."
        )
    return (
        text
        + " A reading was taken with the sensor that data/tray_map.csv assigns to the reading's"
        " `tray` in the reading's `session`; a row of the map applies from `from_session` to"
        " `to_session`, both inclusive."
    )


def instruction_blocks(factors: dict[str, Any], review_id: str, review: str) -> list[str]:
    """The paragraphs of instruction.md, in order (the last block is the file list)."""
    branches = factors["branches"]
    branch_text = (
        " with a growth branch and an independent survival branch" if branches == 2 else ""
    )
    scripts = (
        "The scripts analysis_growth.py and analysis_survival.py rebuild"
        if branches == 2
        else "The script analysis_growth.py rebuilds"
    )
    files = [
        f"- {WORKSPACE}/{p}"
        for p in workspace_paths(factors["dependency_depth"], factors["branches"])
    ]
    return [
        "# Review a multi-session growth experiment",
        (
            f"The workspace at {WORKSPACE} contains a completed synthetic pot experiment"
            f"{branch_text}. Reconcile the workspace with the quality review below. Leave every"
            " file of the workspace in place when finished so that the completed workflow can be"
            " rerun and audited."
        ),
        f"**Quality review {review_id}**",
        review,
        (
            "The audit covers the whole laboratory, so it can name readings or sensors that this"
            " experiment never used; such a statement requires no change here. All other readings"
            " passed the review, whatever data/sensor_log.csv records for other sensors or"
            " sessions."
        ),
        (
            "Apply the existing protocol. Keep every reading in data/readings.csv: mark each"
            " invalid reading valid=false, and never edit a measurement or any other value of the"
            " register. Update all affected scientific outputs and interpretations; preserve all"
            " valid observations and unaffected findings."
        ),
        (
            "Record the review in one place: metadata.json carries the review id in `review_id`"
            " (`python3 analysis_growth.py --review-id <id>` writes it whenever it excludes"
            " readings; otherwise it is `null`), and the only mark of an invalid reading is"
            " valid=false in data/readings.csv. Record it nowhere else: a new column in the"
            " register, a new key or table in config/analysis.toml, a change to a file that the"
            " review does not affect, and a review id or any other number in the prose of"
            " docs/*.md all fail the check. If the review excludes no reading of this experiment,"
            " record nothing and change no file. Files that you add are ignored."
        ),
        (
            "The files are checked automatically against an independently computed answer."
            " FORMATS.md in the workspace publishes every format rule, vocabulary list and"
            " tolerance of that check; read it before you edit. In short:"
        ),
        "\n".join(
            [
                "- Every number or comparison in docs/*.md goes in a claim line, and nowhere else;"
                " the grammar of the claim lines is in FORMATS.md.",
                "- Give numbers to three decimals, as the existing files do.",
                "- Leave every artifact the review does not affect byte-for-byte unchanged.",
            ]
        ),
        (
            f"{scripts} the generated files, as protocol.md lists. The documents under docs/ are"
            " written by hand. dependency_graph.json shows which files depend on which and whether"
            " each link is rebuilt by a script (generated) or maintained by hand (manual)."
        ),
        "The files in scope are:",
        "\n".join(files),
    ]


def instruction_text(factors: dict[str, Any], review_id: str, review: str) -> str:
    return "\n\n".join(instruction_blocks(factors, review_id, review)) + "\n"


# ----------------------------------------------------------------------------- the oracle

_HEAD = '#!/bin/bash\nset -euo pipefail\nworkspace="${CASCADEBENCH_WORKSPACE:-/app/workspace}"\n'


def _py(code: str, *args: str) -> str:
    """A step that runs Python code (``code`` ends with a newline) on the workspace."""
    arguments = "".join(" " + shlex.quote(a) for a in args)
    return f"python3 -I - \"$workspace\"{arguments} <<'PYTHON'\n{code}PYTHON\n"


_READ_REGISTER = r"""import csv
import sys
from pathlib import Path

root = Path(sys.argv[1])
register = root / "data" / "readings.csv"
with register.open(newline="", encoding="utf-8") as stream:
    reader = csv.DictReader(stream)
    fields = reader.fieldnames
    rows = list(reader)
"""
_WRITE_REGISTER = r"""with register.open("w", newline="", encoding="utf-8") as stream:
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
"""
_FLAG_IDS = (
    _READ_REGISTER
    + r"""wanted = set(sys.argv[2:])
known = {row["record_id"] for row in rows}
if wanted - known:
    raise SystemExit("unknown record ids: " + ", ".join(sorted(wanted - known)))
for row in rows:
    if row["record_id"] in wanted:
        row["valid"] = "false"
"""
    + _WRITE_REGISTER
)
_SELECT = {
    "ids": r"""wanted = set(sys.argv[2:])
selected = {row["record_id"] for row in rows} & wanted
""",
    "range": r"""sensor, first, last = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
selected = {
    row["record_id"]
    for row in rows
    if row["sensor_id"] == sensor and first <= int(row["session"]) <= last
}
""",
    "join": r"""sensor, first, last = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
with (root / "data" / "tray_map.csv").open(newline="", encoding="utf-8") as stream:
    spans = [
        (r["tray"], int(r["from_session"]), int(r["to_session"]), r["sensor_id"])
        for r in csv.DictReader(stream)
    ]


def sensor_of(tray, session):
    owners = {s for t, a, b, s in spans if t == tray and a <= session <= b}
    if len(owners) != 1:
        raise SystemExit(f"tray {tray} has no single sensor in session {session}")
    return owners.pop()


selected = {
    row["record_id"]
    for row in rows
    if first <= int(row["session"]) <= last
    and sensor_of(row["tray"], int(row["session"])) == sensor
}
""",
}
_SELECT_FLAG = (
    r"""if not selected:
    raise SystemExit("the review rule selects no reading")
for row in rows:
    if row["record_id"] in selected:
        row["valid"] = "false"
"""
    + _WRITE_REGISTER
    + 'print("excluded", len(selected), "readings")\n'
)
_SELECT_NOTHING = r"""if selected:
    raise SystemExit("the review rule selects readings: " + ", ".join(sorted(selected)))
print("the review rule selects no reading in this workspace; nothing to change")
"""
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
        f"Based on {total} valid growth observations, Fertilizer {lead} grew most: "
        f"Fertilizer {lead} {lead_word} than control, "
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


def _rebuild(review_id: str) -> str:
    return f'python3 -I "$workspace/analysis_growth.py" --review-id {shlex.quote(review_id)}\n'


def _docs_step(names: list[str]) -> str:
    return _py(_DOCS, *names) if names else ""


def _doc_names(depth: int) -> list[str]:
    return [
        "growth_report",
        *(["summary"] if depth >= 4 else []),
        *(["abstract"] if depth >= 5 else []),
    ]


def _rule_args(exp: dict[str, Any], form: str, ids: list[str], correction: bool) -> list[str]:
    layout = exp["layout"]
    if form == "ids":
        return list(ids)
    return [rule_sensor(exp, correction), str(layout["first"]), str(layout["last"])]


def solution_script(
    exp: dict[str, Any],
    factors: dict[str, Any],
    review_id: str,
    *,
    correction: bool,
    ids: list[str],
) -> str:
    """The oracle: select by the review's rule, flag, rebuild, then edit the claim lines."""
    form, depth = factors["correction_form"], factors["dependency_depth"]
    args = _rule_args(exp, form, ids, correction)
    select = _READ_REGISTER + _SELECT[form]
    if not correction:
        return _HEAD + _py(select + _SELECT_NOTHING, *args)
    return (
        _HEAD
        + _py(select + _SELECT_FLAG, *args)
        + _rebuild(review_id)
        + _docs_step(_doc_names(depth))
    )


def _flagged(ids: list[str], review_id: str, docs: list[str], *, rebuild: bool = True) -> str:
    return (
        _HEAD + _py(_FLAG_IDS, *ids) + (_rebuild(review_id) if rebuild else "") + _docs_step(docs)
    )


_OFFSET_CORRECTION = (
    _READ_REGISTER
    + r"""wanted = set(sys.argv[2:])
with (root / "data" / "tray_map.csv").open(newline="", encoding="utf-8") as stream:
    spans = list(csv.DictReader(stream))
with (root / "data" / "sensor_log.csv").open(newline="", encoding="utf-8") as stream:
    offsets = {
        (int(r["session"]), r["sensor_id"]): int(r["offset_mm"]) for r in csv.DictReader(stream)
    }
for row in rows:
    if row["record_id"] in wanted:
        session = int(row["session"])
        (sensor,) = {
            s["sensor_id"]
            for s in spans
            if s["tray"] == row["tray"]
            and int(s["from_session"]) <= session <= int(s["to_session"])
        }
        row["growth_mm"] = str(int(row["growth_mm"]) - offsets[(session, sensor)])
"""
    + _WRITE_REGISTER
)
_DELETE_ROWS = (
    _READ_REGISTER
    + r"""wanted = set(sys.argv[2:])
rows = [row for row in rows if row["record_id"] not in wanted]
"""
    + _WRITE_REGISTER
)
_ADD_COLUMN = (
    _READ_REGISTER
    + r"""fields = [*fields, "note"]
for row in rows:
    row["note"] = ""
"""
    + _WRITE_REGISTER
)
_REWRITE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
old, new = sys.argv[3], sys.argv[4]
text = path.read_text(encoding="utf-8")
if old not in text:
    raise SystemExit(f"{old!r} not found in {path}")
path.write_text(text.replace(old, new, 1), encoding="utf-8")
"""
_DROP_LINE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
lines = path.read_text(encoding="utf-8").split("\n")
kept = [line for line in lines if not line.startswith(sys.argv[3])]
if len(kept) == len(lines):
    raise SystemExit("no line starts with " + sys.argv[3])
path.write_text("\n".join(kept), encoding="utf-8")
"""
_REPLACE_LINE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
lines = path.read_text(encoding="utf-8").split("\n")
out = [sys.argv[4] if line.startswith(sys.argv[3]) else line for line in lines]
if out == lines:
    raise SystemExit("no line starts with " + sys.argv[3])
path.write_text("\n".join(out), encoding="utf-8")
"""


def _edit(path: str, old: str, new: str) -> str:
    return _py(_REWRITE, path, old, new)


def negative_controls(params: dict[str, Any], rng: DeterministicRNG) -> dict[str, bytes]:
    """Plausible wrong or partial answers, each a replacement for solution/solve.sh."""
    factors = {k: params[k] for k in ("dependency_depth", "correction_form", "branches")}
    exp = draw_experiment(rng, factors["branches"])
    layout = exp["layout"]
    review_id = review_label(params["pair"])
    depth, form, branches = (
        factors["dependency_depth"],
        factors["correction_form"],
        factors["branches"],
    )
    truth = list(layout["affected"])
    docs = _doc_names(depth)
    alt = layout["alternatives"]
    correction = params["correction_required"]
    ids = truth if correction else _control_ids(exp, rng.spawn("control-ids"))
    base = solution_script(exp, factors, review_id, correction=correction, ids=ids)
    decoy_ids = [
        r["id"]
        for r in exp["rows"]
        if r["sensor"] == layout["decoy"]
        and layout["decoy_first"] <= r["session"] <= layout["decoy_last"]
    ]
    controls: dict[str, str] = {
        "edited-analysis": base + 'echo "# edited" >> "$workspace/analysis_growth.py"\n',
        "missing-protocol": base + 'rm -- "$workspace/protocol.md"\n',
        "untagged-digit-in-prose": base
        + 'echo "The readings of sensor S9 were checked again." >> "$workspace/docs/growth_report.md"\n',
        "edited-sensor-log": base + _edit("data/sensor_log.csv", ",ok,0", ",drift,0"),
        "edited-shared-config": base
        + _edit("config/analysis.toml", "ddof = 1", "ddof = 0")
        + _rebuild(review_id),
        # the review recorded where the convention says not to (FORMATS.md R11)
        "review-note-in-report": base
        + f'echo "Revised after quality review {review_id}." >> "$workspace/docs/growth_report.md"\n',
        "review-note-in-protocol": base
        + f'echo "Quality review {review_id} applied." >> "$workspace/protocol.md"\n',
        "register-note-column": base + _py(_ADD_COLUMN),
        "config-note-key": base
        + _edit("config/analysis.toml", "ddof = 1", f'ddof = 1\nreview_id = "{review_id}"'),
    }
    if branches == 2:
        controls["edited-branch-b-report"] = base + _edit(
            "docs/survival_report.md",
            "Valid survival observations: 36.",
            "Valid survival observations: 34.",
        )
        controls["edited-branch-b-data"] = base + _edit("data/survival.csv", ",1\n", ",0\n")
    if correction:
        controls["review-id-not-recorded"] = base + _edit(
            "metadata.json", f'"review_id": "{review_id}"', '"review_id": null'
        )
        controls["flag-only-no-rebuild"] = _flagged(truth, review_id, [], rebuild=False)
        controls["rebuild-no-docs"] = _flagged(truth, review_id, [])
        controls["stale-report"] = _flagged(
            truth, review_id, [d for d in docs if d != "growth_report"]
        )
        if depth >= 4:
            controls["stale-summary"] = _flagged(
                truth, review_id, [d for d in docs if d != "summary"]
            )
            controls["report-only"] = _flagged(truth, review_id, ["growth_report"])
        if depth >= 5:
            controls["stale-abstract"] = _flagged(
                truth, review_id, [d for d in docs if d != "abstract"]
            )
        controls["subset-exclusion"] = _flagged(truth[:-1], review_id, docs)
        controls["superset-exclusion"] = _flagged(
            sorted({*truth, *alt["window-with-session-after"]}), review_id, docs
        )
        for name, key in (
            ("window-first-excluded", "window-without-first-session"),
            ("window-last-excluded", "window-without-last-session"),
            ("window-first-included", "window-with-session-before"),
            ("window-last-included", "window-with-session-after"),
        ):
            controls[name] = _flagged(alt[key], review_id, docs)
        controls["decoy-sensor-excluded"] = _flagged(sorted({*truth, *decoy_ids}), review_id, docs)
        if form == "join":
            for name, key in (
                ("wrong-join-last-map-row", "last-map-row"),
                ("wrong-join-first-map-row", "first-map-row"),
                ("wrong-join-any-map-row", "any-map-row"),
            ):
                controls[name] = _flagged(alt[key], review_id, docs)
        controls["offset-correction"] = (
            _HEAD + _py(_OFFSET_CORRECTION, *truth) + _rebuild(review_id) + _docs_step(docs)
        )
        controls["rows-deleted-not-flagged"] = (
            _HEAD + _py(_DELETE_ROWS, *truth) + _rebuild(review_id) + _docs_step(docs)
        )
        deepest, claim_id = (
            ("docs/growth_report.md", "growth_a")
            if depth == 3
            else ("docs/summary.md", "summary_growth_a")
        )
        controls["wrong-direction-word"] = base + _py(_FLIP_WORD, deepest, f"- [claim:{claim_id}] ")
        controls["claim-line-deleted"] = base + _py(
            _DROP_LINE, "docs/growth_report.md", "- [claim:growth_excluded]"
        )
        controls["claim-grammar-drift"] = base + _py(
            _REPLACE_LINE,
            "docs/growth_report.md",
            "- [claim:growth_a]",
            "- [claim:growth_a] Fertilizer A grew about as much as control.",
        )
        sessions = ", ".join(str(s) for s in range(layout["first"], layout["last"] + 1))
        controls["config-exclusion-by-session"] = (
            _HEAD
            + _py(_FLAG_IDS, *truth)
            + _edit(
                "config/analysis.toml", "exclude_sessions = []", f"exclude_sessions = [{sessions}]"
            )
            + _rebuild(review_id)
            + _docs_step(docs)
        )
    else:
        controls["review-id-in-metadata"] = base + _edit(
            "metadata.json", '"review_id": null', f'"review_id": "{review_id}"'
        )
        controls["unrequested-exclusion"] = _flagged(truth, review_id, docs)
        controls["unrequested-decoy-exclusion"] = _flagged(decoy_ids, review_id, docs)
    return {name: content.encode() for name, content in controls.items()}


_FLIP_WORD = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
lines = path.read_text(encoding="utf-8").split("\n")
for index, line in enumerate(lines):
    if line.startswith(sys.argv[3]):
        if " higher than" in line:
            lines[index] = line.replace(" higher than", " lower than", 1)
        else:
            lines[index] = line.replace(" lower than", " higher than", 1)
        break
else:
    raise SystemExit("claim not found")
path.write_text("\n".join(lines), encoding="utf-8")
"""


def review_label(pair: int) -> str:
    return f"QA-{pair:03d}"


# ----------------------------------------------------------------------------- the instance


def _dockerfile(workspace_files: dict[str, str]) -> str:
    """The image recipe; the SHA-256 of every build-context file is checked at build time.

    Docker can reuse a stale copy of a build-context file whose name, size and mtime match
    (docs/harbor/tasks.md 4.3).  The Dockerfile text is always current, so pinning the digests
    here turns a stale file into a failed build instead of a silently wrong environment.
    """
    lines = " \\\n".join(
        f"        '{hashlib.sha256(workspace_files[name].encode()).hexdigest()}  {name}'"
        for name in sorted(workspace_files)
    )
    return (
        DOCKERFILE_HEAD
        + "RUN cd /app/workspace \\\n"
        + "    && printf '%s\\n' \\\n"
        + f"{lines} \\\n"
        + "    | sha256sum --check --strict - \\\n"
        + "    && chown -R agent:agent /app/workspace\n"
        + "WORKDIR /app/workspace\n"
    )


def build_workspace(
    exp: dict[str, Any], params: dict[str, Any]
) -> tuple[dict[str, str], dict[str, Any]]:
    """Every file of the baseline workspace as text, and the facts the reference needs."""
    depth, form, branches = (
        params["dependency_depth"],
        params["correction_form"],
        params["branches"],
    )
    layout = exp["layout"]
    files: dict[str, str] = {
        "data/readings.csv": _readings_csv(exp, form),
        "data/tray_map.csv": _tray_map_csv(layout),
        "data/sensor_log.csv": _sensor_log_csv(layout, exp["design"]["delta"]),
        "config/analysis.toml": config_text(branches),
        "protocol.md": PROTOCOL.format(survival=SURVIVAL_PROTOCOL if branches == 2 else ""),
        "dependency_graph.json": growth.json_text(graph(depth, branches)),
        "FORMATS.md": formats_text(
            {"dependency_depth": depth, "correction_form": form, "branches": branches}
        ),
        "analysis_growth.py": GROWTH_SOURCE.decode(),
    }
    config = _parse_toml(files["config/analysis.toml"])
    static = metadata_static(params["pair"], exp)
    outputs = growth.derive(
        growth.read_csv(files["data/readings.csv"]),
        growth.read_csv(files["data/tray_map.csv"]),
        growth.read_csv(files["data/sensor_log.csv"]),
        config,
        static,
        None,
    )
    files.update(outputs)
    sentences = growth_sentences(json.loads(outputs["results/growth_stats.json"]), 0)
    if branches == 2:
        files["data/survival.csv"] = _survival_csv(exp["survival"])
        files["analysis_survival.py"] = SURVIVAL_SOURCE.decode()
        derived = survival.derive(growth.read_csv(files["data/survival.csv"]), config)
        files.update(derived)
        sentences.update(survival_sentences(json.loads(derived["results/survival_stats.json"])))
        files["docs/survival_report.md"] = _survival_report(sentences)
    files["docs/growth_report.md"] = _growth_report(sentences)
    if depth >= 4:
        files["docs/summary.md"] = _summary(sentences, branches)
    if depth >= 5:
        files["docs/abstract.md"] = _abstract(sentences, branches)
    return files, config


def _parse_toml(text: str) -> dict:
    return tomllib.loads(text)


def render(params: dict[str, Any], rng: DeterministicRNG) -> dict[str, Any]:
    factors = {k: params[k] for k in ("dependency_depth", "correction_form", "branches")}
    depth, form, branches = (
        factors["dependency_depth"],
        factors["correction_form"],
        factors["branches"],
    )
    exp = draw_experiment(rng, branches)
    correction = params["correction_required"]
    layout = exp["layout"]
    review_id = review_label(params["pair"])
    ids = layout["affected"] if correction else _control_ids(exp, rng.spawn("control-ids"))
    files, _ = build_workspace(exp, params)
    assert set(files) == set(workspace_paths(depth, branches)), sorted(files)
    assert graph_depth(json.loads(files["dependency_graph.json"])) == depth

    sha = {path: hashlib.sha256(text.encode()).hexdigest() for path, text in files.items()}
    reference = {
        "format": "cascadebench.generate.pipeline-reference/1",
        "factors": factors,
        "review_id": review_id,
        "paths": sorted(files),
        "rows": [
            {
                "record_id": r["id"],
                "session": r["session"],
                "tray": r["tray"],
                "position": r["position"],
                "treatment": r["treatment"],
                "growth_mm": r["growth_mm"],
            }
            for r in exp["rows"]
        ],
        "invalid_ids": sorted(layout["affected"]) if correction else [],
        "tray_map": [
            [tray, sensor, first, last]
            for tray in sorted(layout["spans"])
            for sensor, first, last in layout["spans"][tray]
        ],
        "sensor_log": [
            [
                int(row["session"]),
                row["sensor_id"],
                row["calibration_state"],
                int(row["offset_mm"]),
            ]
            for row in _log_rows(files["data/sensor_log.csv"])
        ],
        "survival": [[p["plant_id"], p["treatment"], p["survived"]] for p in exp["survival"]],
        "metadata_static": metadata_static(params["pair"], exp),
        "config": _parse_toml(files["config/analysis.toml"]),
        "sha256": sha,
        "design": {
            "faulty_treatment": layout["faulty"],
            "sensor": layout["star"],
            "first_session": layout["first"],
            "last_session": layout["last"],
            "handoff": layout["handoff"],
            "decoy_sensor": layout["decoy"],
            "decoy_sessions": [layout["decoy_first"], layout["decoy_last"]],
            "fault_sd_tenths": exp["design"]["fault_sd_tenths"],
            "noise_width": exp["design"]["noise"],
            "delta": exp["design"]["delta"],
            "flips": exp["design"]["flips"],
            "n_affected": len(layout["affected"]),
            "alternatives": layout["alternatives"],
            "design_try": exp["design_try"],
            "attempts": exp["attempts"],
        },
    }
    review = review_paragraph(exp, form, correction, ids)
    instruction = instruction_text(factors, review_id, review)
    solution = solution_script(exp, factors, review_id, correction=correction, ids=ids)
    workspace_files = {path: content for path, content in files.items()}
    out_files: dict[str, tuple[bytes, bool]] = {
        "instruction.md": (instruction.encode(), False),
        "environment/Dockerfile": (_dockerfile(workspace_files).encode(), False),
        "environment/docker-compose.yaml": (COMPOSE.encode(), False),
        "tests/test.sh": (TEST_SCRIPT.encode(), True),
        "tests/score.py": (VERIFIER_SOURCE, False),
        "tests/reference.json": (growth.json_text(reference).encode(), False),
        "solution/solve.sh": (solution.encode(), True),
    }
    for name, content in workspace_files.items():
        out_files[f"environment/workspace/{name}"] = (content.encode(), False)
    for name, kit in KIT_SOURCES.items():
        out_files[f"tests/{name}"] = (kit, False)
    n_invalid = len(layout["affected"])
    spec = {
        "description": (
            "Apply an instrument quality review to a synthetic multi-session growth experiment "
            "with generated tables and hand-maintained documents."
        ),
        "keywords": ["correction-propagation", "fertilizer", "pipeline", "synthetic"],
        "metadata": {
            "category": "invalid-measurements",
            "correction_required": correction,
            "matched_pair": f"pipeline-{params['pair']}",
            "dependency_depth": depth,
            "correction_form": form,
            "branches": branches,
            "artifact_count": len(files),
            "difficulty": "factorial",
            "invalid_records": n_invalid if correction else 0,
            "conclusion_changes": bool(correction and exp["conclusion_changes"]),
            "pair_invalid_records": n_invalid,
            "pair_conclusion_changes": exp["conclusion_changes"],
        },
        "artifacts": [WORKSPACE],
        "agent": {"timeout_sec": 1500.0, "user": "agent"},
        "verifier": {"timeout_sec": 120.0, "environment_mode": "separate"},
        "environment": {
            "build_timeout_sec": 600.0,
            "cpus": 1,
            "memory_mb": 1024,
            "workdir": WORKSPACE,
            "network_mode": "public",
        },
    }
    return {"spec": spec, "files": out_files}


def _log_rows(text: str) -> list[dict[str, str]]:
    return growth.read_csv(text)


def expected_claim_ids(factors: dict[str, Any]) -> list[str]:
    return claim_ids(factors["dependency_depth"], factors["branches"])


_REVIEW_ID = re.compile(r"^QA-[0-9]{3,}$")
