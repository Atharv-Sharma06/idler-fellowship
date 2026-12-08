"""Correction 1, invalid or corrupted measurements, for scenarios with a tray map and a sensor log (D1).

Standard library only.  The story: a sensor was out of calibration in a window of sessions; every
reading it took in the window carries an offset of 2.5 to 5 within-treatment SDs and is invalid.
The register keeps the rows and marks the targets ``valid=false``; nothing else changes.

* ``plan`` chooses the sensor, the window and the offset against a clean World (``None`` makes the
  engine redraw); ``truth`` adds the physical fault and the correct bookkeeping (offsets in the
  readings, flags, and a sensor log that is **not an oracle**: one window session logged ``ok`` and
  one session outside the window logged high with readings that are fine); ``inject`` removes the
  flags (the laboratory did not notice); ``apply`` re-flags by the rule, so
  ``apply(inject(truth)) == truth`` tests the rule itself.
* The statement of the control names a sensor the experiment never used (or ids beyond the
  register); the statement of the clean instance says that nothing needs invalidating.  The
  workspace is the same for correction and control, byte for byte (the clean one differs: no fault).
* Every misreading of the rule (an exclusive or a wider bound, the first, last or any row of the
  tray map, the decoy sensor, the log) selects another set; ``plan`` rejects ties.

Nothing here reads the verifier's derivation.  The verifier-side hooks are in ``c1_invalid_verify``.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from cascadebench.generate.engine import model
from cascadebench.generate.engine.instruction import Block
from cascadebench.generate.scenarios import d1_growth_spec as spec

SLUG = "c1"
SLUG_MODULE = "c1_invalid"
CATEGORY = 1
CATEGORY_NAME = "invalid-measurements"
MODE = "data"
WINDOW_LENGTHS = (2, 3, 3, 4)
MIN_AFFECTED, MAX_AFFECTED = 3, 8
#: The offset of the faulty sensor, in tenths of the within-treatment SD of the faulty fertilizer.
FAULT_SD_TENTHS = (25, 50)
#: Every affected reading, offset included, lies this many SDs from the mean of the valid readings
#: of its treatment, on the side of the offset: suspicious, never absurd.
FAULT_Z_BAND = (2.0, 6.5)
MIN_READING, MAX_READING = 4, 90
MAX_UPPER, MIN_LOWER = 98, 2
MIN_MARGIN = Fraction(3, 2)
MIN_CONTRAST_SD = 0.5
FLIP_BEFORE = 2
FLIP_MIN_SHARE = Fraction(11, 50)
MIN_VALID = 12
#: After this many redraws the engine stops insisting on a conclusion-flipping design.
RELAX_AFTER = 300
CANDIDATES_PER_TRY = 14
TRIES_PER_CANDIDATE = 6
FALSE_ALARM_SHARE = (0.6, 1.0)
LOG_READER_THRESHOLD = 3


# ----------------------------------------------------------------------------- world helpers


def _sensor_map(w: model.World) -> dict[str, str]:
    spans: dict[str, list[tuple[int, int, str]]] = {}
    for row in w["tables"]["tray_map"]:
        spans.setdefault(row["tray"], []).append(
            (row["from_session"], row["to_session"], row["sensor_id"])
        )
    out = {}
    for row in w["tables"]["readings"]:
        owners = [s for a, b, s in spans[row["tray"]] if a <= row["session"] <= b]
        if len(owners) != 1:
            raise model.EngineError("a reading has no single sensor in the tray map")
        out[row["record_id"]] = owners[0]
    return out


def _stats(
    rows: list[dict[str, Any]], left_out: set[str]
) -> dict[str, tuple[int, Fraction, float]]:
    out = {}
    for treatment in spec.TREATMENTS:
        values = [
            r["growth_mm"]
            for r in rows
            if r["treatment"] == treatment and r["record_id"] not in left_out
        ]
        n = len(values)
        mean = Fraction(sum(values), n)
        variance = sum((Fraction(v) - mean) ** 2 for v in values) / (n - 1)
        out[treatment] = (n, mean, math.sqrt(float(variance)))
    return out


def _leader(state: dict[str, tuple[int, Fraction, float]]) -> str:
    return "A" if state["fertilizer_a"][1] > state["fertilizer_b"][1] else "B"


def _sign(value: Fraction) -> int:
    return (value > 0) - (value < 0)


def _conclusions_change(before: dict, after: dict) -> bool:
    directions = [
        _sign(state[t][1] - state["control"][1])
        for state in (before, after)
        for t in spec.FERTILIZERS
    ]
    return directions[:2] != directions[2:] or _leader(before) != _leader(after)


def _state_ok(state: dict, floor: float) -> bool:
    """Error bars inside the axis and every contrast between two means at least ``floor`` mm."""
    for _, mean, sd in state.values():
        if float(mean) + sd > MAX_UPPER or float(mean) - sd < MIN_LOWER:
            return False
    means = {t: m for t, (_, m, _) in state.items()}
    pairs = (
        ("fertilizer_a", "control"),
        ("fertilizer_b", "control"),
        ("fertilizer_a", "fertilizer_b"),
    )
    return all(float(abs(means[a] - means[b])) >= floor for a, b in pairs)


def _pooled(state: dict) -> float:
    return math.sqrt(sum(sd * sd for _, _, sd in state.values()) / len(state))


# ----------------------------------------------------------------------------- the plan


def _alternatives(
    rows: list[dict[str, Any]],
    spans: dict[str, list[tuple[int, int, str]]],
    star: str,
    a: int,
    b: int,
    sensor_of: dict[str, str],
) -> dict[str, list[str]]:
    """Plausible wrong readings of the rule; each must select a set other than the true one."""

    def pick(test) -> list[str]:
        return sorted(r["record_id"] for r in rows if test(r))

    def at(r: dict[str, Any]) -> str:
        return sensor_of[r["record_id"]]

    return {
        "window-without-first-session": pick(
            lambda r: at(r) == star and a + 1 <= r["session"] <= b
        ),
        "window-without-last-session": pick(lambda r: at(r) == star and a <= r["session"] <= b - 1),
        "window-with-session-before": pick(lambda r: at(r) == star and a - 1 <= r["session"] <= b),
        "window-with-session-after": pick(lambda r: at(r) == star and a <= r["session"] <= b + 1),
        "first-map-row": pick(lambda r: spans[r["tray"]][0][2] == star and a <= r["session"] <= b),
        "last-map-row": pick(lambda r: spans[r["tray"]][-1][2] == star and a <= r["session"] <= b),
        "any-map-row": pick(
            lambda r: any(s == star for _, _, s in spans[r["tray"]]) and a <= r["session"] <= b
        ),
    }


def _candidates(w0: model.World, want_flip: bool) -> list[dict[str, Any]]:
    """Every (sensor, window) whose affected set satisfies the structural limits."""
    tables = w0["tables"]
    rows = tables["readings"]
    sessions = max(r["session"] for r in rows)
    spans: dict[str, list[tuple[int, int, str]]] = {}
    for row in tables["tray_map"]:
        spans.setdefault(row["tray"], []).append(
            (row["from_session"], row["to_session"], row["sensor_id"])
        )
    sensor_of = _sensor_map(w0)
    sensors = sorted({r["sensor_id"] for r in tables["sensor_log"]})
    drifting = {r["sensor_id"] for r in tables["sensor_log"] if r["calibration_state"] != "ok"}
    count = {t: sum(1 for r in rows if r["treatment"] == t) for t in spec.TREATMENTS}
    out = []
    for star in sensors:
        if star in drifting:
            continue
        for length in WINDOW_LENGTHS:
            for a in range(2, sessions - length + 1):
                b = a + length - 1
                hit = [
                    r for r in rows if sensor_of[r["record_id"]] == star and a <= r["session"] <= b
                ]
                if not MIN_AFFECTED <= len(hit) <= MAX_AFFECTED:
                    continue
                treatments = {r["treatment"] for r in hit}
                if len(treatments) != 1 or "control" in treatments:
                    continue
                faulty = treatments.pop()
                if count[faulty] - len(hit) < MIN_VALID:
                    continue
                if want_flip and Fraction(len(hit), count[faulty]) < FLIP_MIN_SHARE:
                    continue
                targets = sorted(r["record_id"] for r in hit)
                alternatives = _alternatives(rows, spans, star, a, b, sensor_of)
                if any(alt == targets for alt in alternatives.values()):
                    continue
                out.append(
                    {
                        "sensor": star,
                        "first": a,
                        "last": b,
                        "faulty": faulty,
                        "targets": targets,
                        "alternatives": alternatives,
                    }
                )
    return out


def _realise(w0: model.World, cand: dict[str, Any], sign: int, tenths: int, want_flip: bool):
    """Offset, z-band and the three states of a candidate; ``None`` if a limit fails."""
    rows = w0["tables"]["readings"]
    targets = set(cand["targets"])
    faulty = cand["faulty"]
    valid_values = [
        r["growth_mm"] for r in rows if r["treatment"] == faulty and r["record_id"] not in targets
    ]
    n = len(valid_values)
    mean = Fraction(sum(valid_values), n)
    sd = math.sqrt(float(sum((Fraction(v) - mean) ** 2 for v in valid_values) / (n - 1)))
    if sd <= 0:
        return None
    delta = sign * max(1, int(tenths * sd / 10 + 0.5))
    observed = [
        {**r, "growth_mm": r["growth_mm"] + (delta if r["record_id"] in targets else 0)}
        for r in rows
    ]
    if not all(MIN_READING <= r["growth_mm"] <= MAX_READING for r in observed):
        return None
    zs = [sign * (r["growth_mm"] - float(mean)) / sd for r in observed if r["record_id"] in targets]
    if not all(FAULT_Z_BAND[0] <= z <= FAULT_Z_BAND[1] for z in zs):
        return None
    before, after = _stats(observed, set()), _stats(observed, targets)
    if not _state_ok(before, float(MIN_MARGIN)):
        return None
    if not _state_ok(after, max(float(MIN_MARGIN), MIN_CONTRAST_SD * _pooled(after))):
        return None
    flips = _sign(before[faulty][1] - before["control"][1]) != _sign(
        after[faulty][1] - after["control"][1]
    )
    if flips != want_flip:
        return None
    return {
        "delta": delta,
        "sign": sign,
        "tenths": tenths,
        "flips": flips,
        "conclusion_changes": _conclusions_change(before, after),
        "z_min": f"{min(zs):.3f}",
        "z_max": f"{max(zs):.3f}",
    }


def _log_decoys(
    rng: Any, w0: model.World, cand: dict[str, Any], delta: int
) -> dict[str, Any] | None:
    """One window session that the log misses and one outside session that it reports as high."""
    rows = w0["tables"]["readings"]
    sensor_of = _sensor_map(w0)
    targets = set(cand["targets"])
    window_sessions = sorted({r["session"] for r in rows if r["record_id"] in targets})
    sessions = sorted({r["session"] for r in rows})
    log = {(r["session"], r["sensor_id"]): r for r in w0["tables"]["sensor_log"]}
    outside = [
        (s, sensor)
        for s in sessions
        if not cand["first"] <= s <= cand["last"]
        for sensor in sorted({sensor_of[r["record_id"]] for r in rows if r["session"] == s})
        if log[(s, sensor)]["calibration_state"] == "ok"
    ]
    if not window_sessions or not outside:
        return None
    miss = rng.choice(window_sessions)
    session, sensor = rng.choice(outside)
    share = rng.uniform(*FALSE_ALARM_SHARE)
    offset = max(LOG_READER_THRESHOLD, round(abs(delta) * share)) * rng.choice((1, -1))
    return {"miss": [miss, cand["sensor"]], "false_alarm": [session, sensor, offset]}


def plan(rng: Any, w0: model.World, f: model.Factors, attempt: int) -> dict | None:
    """Choose the correction for the clean World ``w0``; ``None`` makes the engine redraw."""
    want_flip = rng.spawn("flip").choice((True, False)) and attempt < RELAX_AFTER
    rows = w0["tables"]["readings"]
    if not all(MIN_READING <= r["growth_mm"] <= MAX_READING for r in rows):
        return None
    if not _state_ok(_stats(rows, set()), float(MIN_MARGIN)):  # the clean instance's own state
        return None
    stream = rng.spawn("choose", attempt)
    candidates = _candidates(w0, want_flip)
    if not candidates:
        return None
    stream.spawn("order").shuffle(candidates)
    tries = stream.spawn("numbers")
    for cand in candidates[:CANDIDATES_PER_TRY]:
        for _ in range(TRIES_PER_CANDIDATE):
            sign = tries.choice((1, -1))
            tenths = tries.randint(*FAULT_SD_TENTHS)
            outcome = _realise(w0, cand, sign, tenths, want_flip)
            if outcome is None:
                continue
            decoys = _log_decoys(stream.spawn("log"), w0, cand, outcome["delta"])
            if decoys is None:
                continue
            sensors = sorted({r["sensor_id"] for r in w0["tables"]["sensor_log"]})
            start = len(rows) + 1  # just beyond the register: plausible, never in it
            control_ids = sorted(
                f"R{n:03d}"
                for n in stream.spawn("control-ids").sample(
                    range(start, start + 60), len(cand["targets"])
                )
            )
            sensor_of = _sensor_map(w0)
            drifting = {
                (r["session"], r["sensor_id"])
                for r in w0["tables"]["sensor_log"]
                if r["calibration_state"] != "ok"
            }
            decoy_sensors = {sensor for _, sensor in drifting}
            decoy_ids = sorted(  # the readings that carry the harmless drift of the scenario
                r["record_id"]
                for r in rows
                if (r["session"], sensor_of[r["record_id"]]) in drifting
            )
            share = Fraction(
                len(cand["targets"]), sum(1 for r in rows if r["treatment"] == cand["faulty"])
            )
            chosen = {
                "category": CATEGORY,
                "form": f.form,
                **cand,
                **outcome,
                **decoys,
                "ids": list(cand["targets"]),
                "share": f"{float(share):.3f}",
                "control_sensor": f"S{len(sensors) + 1}",
                "control_ids": control_ids,
                "decoy_sensors": sorted(decoy_sensors),
                "decoy_ids": decoy_ids,
                "want_flip": bool(want_flip),
                "attempt": attempt,
                "review_id": "",
            }
            chosen["log_reader_ids"] = sorted(log_reader(truth(w0, chosen)))
            return chosen
    return None


def log_reader(w: model.World, threshold: int = LOG_READER_THRESHOLD) -> set[str]:
    """What a log reader flags: every reading of a sensor in a session logged with a large offset."""
    big = {
        (r["session"], r["sensor_id"])
        for r in w["tables"]["sensor_log"]
        if abs(r["offset_mm"]) >= threshold
    }
    sensor_of = _sensor_map(w)
    return {
        r["record_id"]
        for r in w["tables"]["readings"]
        if (r["session"], sensor_of[r["record_id"]]) in big
    }


# ----------------------------------------------------------------------------- the three Worlds


def arm_plan(plan: dict, arm: str) -> dict:
    """The plan as an arm sees it: a control names things that select nothing, a clean one nothing."""
    if arm == "correction":
        return plan
    if arm == "control":
        return {
            **plan,
            "targets": [],
            "ids": list(plan["control_ids"]),
            "sensor": plan["control_sensor"],
        }
    return {**plan, "targets": [], "ids": [], "sensor": "", "null": True}


def truth(w0: model.World, plan: dict) -> model.World:
    """W*: ``w0`` plus the physical fault (offsets, log) and the correct flags."""
    world = model.clone_world(w0)
    targets = set(plan["targets"])
    for row in world["tables"]["readings"]:
        if row["record_id"] in targets:
            row["growth_mm"] += plan["delta"]
            row["valid"] = False
    log = {(r["session"], r["sensor_id"]): r for r in world["tables"]["sensor_log"]}
    miss = tuple(plan["miss"])
    for session in range(plan["first"], plan["last"] + 1):
        row = log[(session, plan["sensor"])]
        if (session, plan["sensor"]) == miss:
            continue  # the log missed this session: it still says ``ok``
        row["calibration_state"], row["offset_mm"] = "drift", plan["delta"]
    session, sensor, offset = plan["false_alarm"]
    log[(session, sensor)]["calibration_state"] = "drift"
    log[(session, sensor)]["offset_mm"] = offset
    world["constants"]["metadata.json#review_id"] = plan["review_id"]
    return world


def inject(truth_world: model.World, plan: dict) -> model.World:
    """W_obs: the error that the laboratory made, a fault nobody flagged."""
    world = model.clone_world(truth_world)
    targets = set(plan["targets"])
    for row in world["tables"]["readings"]:
        if row["record_id"] in targets:
            row["valid"] = True
    return world


def selected_by_rule(w: model.World, plan: dict) -> set[str]:
    """The readings the review names, from its text alone: ids, or a sensor and sessions."""
    if plan.get("null"):
        return set()
    known = {r["record_id"] for r in w["tables"]["readings"]}
    if plan["form"] == "ids":
        return known & set(plan["ids"])
    sensor_of = _sensor_map(w)
    return {
        r["record_id"]
        for r in w["tables"]["readings"]
        if sensor_of[r["record_id"]] == plan["sensor"]
        and plan["first"] <= r["session"] <= plan["last"]
    }


def apply(obs: model.World, plan: dict) -> model.World:
    """What the correction does: flag ``valid=false`` on exactly the readings the rule selects."""
    world = model.clone_world(obs)
    chosen = selected_by_rule(world, plan)
    for row in world["tables"]["readings"]:
        if row["record_id"] in chosen:
            row["valid"] = False
    return world


def targets(plan: dict, arm: str = "correction") -> frozenset[str]:
    return frozenset(plan["targets"]) if arm == "correction" else frozenset()


def editable(f: model.Factors) -> frozenset[str]:
    """The input artifacts the correction edits: the register, and in it only ``valid``."""
    return frozenset({spec.REGISTER})


# ----------------------------------------------------------------------------- statements


def _join(items: list[str]) -> str:
    quoted = [f"`{item}`" for item in items]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def statement(plan: dict, f: model.Factors, *, arm: str) -> str:
    """The review paragraph: the only text that differs between the three instances of a pair."""
    shown = arm_plan(plan, arm)
    if arm == "clean":
        return (
            "The audit of the sensors found no reading of this experiment that must be invalidated"
            " for analysis."
        )
    if f.form == "ids":
        return (
            f"The audit found that the growth readings {_join(shown['ids'])} were captured while the"
            " sensor that took them was out of calibration. They are invalid for analysis."
        )
    text = (
        f"The audit found that sensor `{shown['sensor']}` was out of calibration during sessions"
        f" {plan['first']} to {plan['last']} inclusive. Every reading taken with that sensor in"
        " those sessions is invalid for analysis."
    )
    if f.form == "rule":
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


def instruction_blocks(plan: dict, f: model.Factors, arm: str) -> list[Block]:
    """The correction's blocks of the instruction: the review, the audit scope, the protocol."""
    return [
        Block("statement", statement(plan, f, arm=arm), ("R7",)),
        Block(
            "audit",
            "The audit covers the whole laboratory, so it can name readings or sensors that this"
            " experiment never used; such a statement requires no change here. All other readings"
            " passed the review, whatever data/sensor_log.csv records for other sensors or"
            " sessions.",
            ("R7",),
        ),
        Block(
            "protocol",
            "Apply the existing protocol. Keep every reading in data/readings.csv: mark each"
            " invalid reading valid=false, and never edit a measurement or any other value of the"
            " register. Update all affected scientific outputs and interpretations; preserve all"
            " valid observations and unaffected findings.",
            ("R2", "R8"),
        ),
    ]


def forbidden_literals(plan: dict) -> list[str]:
    """Strings that may appear in no baseline file: the review id and the assertion itself."""
    return [plan["review_id"], "out of calibration", f"sessions {plan['first']} to {plan['last']}"]


def misreadings(plan: dict) -> dict[str, list[str]]:
    """Every wrong reading of the rule, as the id set it would flag (each differs from the truth)."""
    truth_ids = list(plan["targets"])
    window = plan["alternatives"]["window-with-session-after"]
    out = dict(plan["alternatives"])
    out["subset-drop-last"] = truth_ids[:-1]
    out["superset-with-next-session"] = sorted({*truth_ids, *window})
    out["decoy-sensor-too"] = sorted({*truth_ids, *plan["decoy_ids"]})
    out["log-reader"] = list(plan["log_reader_ids"])
    return out


# ----------------------------------------------------------------------------- steps (the oracle)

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
    "rule": r"""sensor, first, last = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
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


def _py(code: str, *args: str) -> model.Step:
    return model.Step("python", code, tuple(args))


def rule_args(plan: dict, f: model.Factors, arm: str) -> list[str]:
    """The arguments an agent reads from the statement of an arm."""
    shown = arm_plan(plan, arm)
    if f.form == "ids":
        return list(shown["ids"])
    return [shown["sensor"], str(plan["first"]), str(plan["last"])]


def steps(plan: dict, f: model.Factors, arm: str) -> list[model.Step]:
    """The edit of the oracle: select by the rule of the statement, then flag (or check nothing)."""
    if arm == "clean":
        return [
            model.Step(
                "nothing", 'echo "the review names no reading; nothing to change"', shell=True
            )
        ]
    select = _READ_REGISTER + _SELECT[f.form]
    args = rule_args(plan, f, arm)
    if arm == "control":
        return [_py(select + _SELECT_NOTHING, *args)]
    return [_py(select + _SELECT_FLAG, *args)]


def flag_ids(ids: list[str]) -> model.Step:
    return _py(_FLAG_IDS, *ids)


def wrong_routes(plan: dict, f: model.Factors) -> dict[str, list[model.Step]]:
    """The edits of the named wrong routes of a correction instance (each followed by rebuild + docs)."""
    truth_ids = list(plan["targets"])
    alt = plan["alternatives"]
    out: dict[str, list[model.Step]] = {
        "subset-exclusion": [flag_ids(truth_ids[:-1])],
        "superset-exclusion": [flag_ids(sorted({*truth_ids, *alt["window-with-session-after"]}))],
        "window-first-excluded": [flag_ids(alt["window-without-first-session"])],
        "window-last-excluded": [flag_ids(alt["window-without-last-session"])],
        "window-first-included": [flag_ids(alt["window-with-session-before"])],
        "window-last-included": [flag_ids(alt["window-with-session-after"])],
        "decoy-sensor-excluded": [flag_ids(sorted({*truth_ids, *plan["decoy_ids"]}))],
        "offset-correction": [_py(_OFFSET_CORRECTION, *truth_ids)],
        "rows-deleted-not-flagged": [_py(_DELETE_ROWS, *truth_ids)],
        "log-reader": [flag_ids(plan["log_reader_ids"])],
    }
    if f.form == "join":
        out["wrong-join-last-map-row"] = [flag_ids(alt["last-map-row"])]
        out["wrong-join-first-map-row"] = [flag_ids(alt["first-map-row"])]
        out["wrong-join-any-map-row"] = [flag_ids(alt["any-map-row"])]
    return out


def add_register_column() -> model.Step:
    """A recording that FORMATS.md R11 forbids: a new ``note`` column in the register."""
    return _py(_ADD_COLUMN)


# ----------------------------------------------------------------------------- published text

RULE_NOTES = {
    "ids": "In this task the review lists record ids.",
    "rule": (
        "In this task the sensor is in the `sensor_id` column of `data/readings.csv`, and the range"
        " is in `session`."
    ),
    "join": (
        "In this task a reading was taken with the sensor that `data/tray_map.csv` assigns to its"
        " `tray` in its `session` (`from_session` and `to_session` are inclusive), and the range is"
        " in `session`."
    ),
}


def edit_rules(plan: dict | None, f: model.Factors) -> list[model.EditRule]:
    """The rules of what an edit may be, published verbatim in FORMATS.md (R2 and R8).

    They are the same for every arm of a pair (they depend on the factors, never on the plan).
    """
    return [
        model.EditRule("flag", "Mark an invalid reading `valid=false`."),
        model.EditRule(
            "keep-rows",
            "Keep every row. Never delete a row and never change any other value of a row (a"
            " measurement, a session, a tray, a position, a treatment, a sensor).",
        ),
        model.EditRule(
            "exact-set",
            "The set of rows with `valid=false` must be exactly the set of readings that the"
            " review invalidates, no more and no fewer.",
        ),
        model.EditRule(
            "header",
            "Do not add a column (a reason, a review id, a note): the header is exact.",
        ),
        model.EditRule(
            "offsets",
            "The offsets in `data/sensor_log.csv` are recorded for information. Do not subtract"
            " them from measurements and do not edit `growth_mm`. Exclude invalid readings by"
            " `valid=false` (R2).",
        ),
    ]


def format_sections(f: model.Factors) -> dict[str, model.Section]:
    """The correction's sections of FORMATS.md: R2 (the register), R7 (the rule), R8 (measurements)."""
    columns = spec.register_columns(f)
    rules = {rule.id: rule.text for rule in edit_rules(None, f)}
    sensor_note = (
        "`sensor_id` is the sensor that took the reading."
        if f.form == "rule"
        else "The register has no sensor column: the sensor of a reading comes from data/tray_map.csv."
    )
    register = (
        f"The header is exactly `{spec.header_text(columns)}`. {sensor_note} `valid` is `true` or"
        f" `false`, lower case. {rules['keep-rows']} {rules['flag']} {rules['exact-set']} Integers"
        f" are written as integers (an optional sign and ASCII digits). {rules['header']}"
    )
    rule = (
        "A review names readings in one of three ways: record ids, or a sensor and a session range,"
        " or a sensor and sessions that reach readings through the tray map. A session range `a to"
        f" b inclusive` is the sessions `a, a+1, ..., b`. {RULE_NOTES[f.form]} Only the readings that"
        " the rule selects are invalid; all other readings passed the review, whatever"
        " `data/sensor_log.csv` records for other sensors or sessions. A sensor or record that the"
        " experiment never used selects nothing and requires no change."
    )
    return {
        "R2": model.Section("R2", "The register: `data/readings.csv`", register),
        "R7": model.Section("R7", "The review rule", rule),
        "R8": model.Section("R8", "Never edit a measurement", rules["offsets"]),
    }


#: What is recorded where, for FORMATS.md R11 and the instruction (what, where, instruction clause).
RECORD_ROWS = (
    (
        "a reading is invalid",
        "`valid=false` in `data/readings.csv` (R2): no other column, note or file",
        "the only mark of an invalid reading is valid=false in data/readings.csv",
    ),
)
FORBIDDEN_PLACES = (("a new column in the register", "a new column in the register (R2)"),)
