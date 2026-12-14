"""Correction 1, invalid or corrupted measurements, for scenarios with a tray map and a sensor log (D1).

Standard library only.  The story: a sensor was out of calibration in a window of sessions; every
reading it took in the window carries an offset of 2.5 to 5 within-treatment SDs and is invalid.
The register keeps the rows and marks the targets ``valid=false``; nothing else changes.

* ``plan`` chooses the sensor, the window and the offset against a clean World (``None`` makes the
  engine redraw).  It draws **three windows of one shape with one procedure** and only afterwards
  names one of them the fault, by a draw that depends on nothing in the data (decision D-20).  The
  other two are legitimate readings that look the same: the same shape, the same statistical
  profile, the same log.  Every condition that the fault must satisfy is therefore a condition of
  all three windows, and nothing that can be computed from ``data/readings.csv``,
  ``data/tray_map.csv`` and ``data/sensor_log.csv`` tells the fault from a look-alike: the review is
  the only thing that identifies it (docs/reviews/engine_m4_review.md M4-02).  ``clean`` plants the
  look-alikes in every arm.
* ``truth`` adds the physical fault and the correct bookkeeping (offsets in the readings, flags,
  and a sensor log that is **not an oracle**: one session of the window logged ``ok``, and one
  session outside it logged high with readings that are fine; the look-alikes have both too);
  ``inject`` removes the flags (the laboratory did not notice); ``apply`` re-flags by the rule, so
  ``apply(inject(truth)) == truth`` tests the rule itself.
* The statement of the control names a sensor the experiment never used (or ids beyond the
  register), with a range of sessions and a number of ids that are drawn apart from the fault
  (:func:`_null_review`, decision D-21); the statement of the clean instance says that nothing needs
  invalidating.  The workspace is the same for correction and control, byte for byte (the clean one
  differs: no fault), and the review of a control says nothing of the fault.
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
#: Readings per session of a T1 register (six trays of one or two plants): the unit that the
#: affected-reading limits of a T2 register are scaled by.
BASE_PER_SESSION = 9
#: Windows of one shape in every instance: the fault and its look-alikes (D-20).  They are drawn
#: by one procedure under the same conditions; which of them is the fault is drawn afterwards.
WINDOWS = 3
#: Legitimate windows with the profile of the fault that every instance carries (E03).
BACKGROUND_WINDOWS = WINDOWS - 1
#: The mean of a T2 window, in SDs of the rest of its treatment (see ``_in_band``).
LOOSE_MEAN = (2.5, 6.0)
#: Triples of windows tried in one World, joint draws of their offsets in one triple, and tries
#: for the offset of one window.
TRIPLES_PER_WORLD = 14
JOINT_TRIES = 6
LOCAL_TRIES = 6
#: The offset of a window, in tenths of the within-treatment SD of its fertilizer.
FAULT_SD_TENTHS = (25, 50)
#: Every affected reading, offset included, lies this many SDs from the mean of the other readings
#: of its treatment, on the side of the offset: suspicious, never absurd.
FAULT_Z_BAND = (2.0, 6.5)
MIN_READING, MAX_READING = 4, 90
MAX_UPPER, MIN_LOWER = 98, 2
MIN_MARGIN = Fraction(3, 2)
MIN_CONTRAST_SD = 0.5
#: A pair of the flip class (a coin of the pair) needs at least ``FLIP_WINDOWS`` of the three
#: windows to flip a direction of its fertilizer against the control when it alone is removed; a
#: pair of the other class has none that does.  The fault is one of the three, drawn at random: it
#: flips with the chance that the windows give it (D-20), never because it was drawn to.
FLIP_WINDOWS = 1
MIN_VALID = 12
#: The wrong readings of the session range of a rule: each must select another set than the
#: fault, for every window (a window that one of them selects cannot be the fault of any pair).
BOUND_ALTERNATIVES = (
    "window-without-first-session",
    "window-without-last-session",
    "window-with-session-before",
    "window-with-session-after",
)
#: The wrong readings of the tray map (the join form): recorded for each window and preferred, not
#: required (see ``_pick``): a window that all three select would be a window of no register.
MAP_ALTERNATIVES = ("first-map-row", "last-map-row", "any-map-row")
#: After this many redraws the engine stops insisting on the flip class.
RELAX_AFTER = 300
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


def _from_sums(n: int, total: int, squares: int) -> tuple[int, Fraction, float]:
    """Count, exact mean and sample SD from the count, the sum and the sum of squares.

    The variance is ``(n * sum(v^2) - sum(v)^2) / (n * (n - 1))`` as an exact fraction, which is
    the value that summing ``(v - mean)^2`` over ``Fraction`` terms gives, so ``float()`` of it is
    the same number; it is just linear in ``n`` with small constants (registers of T2 have
    thousands of rows).
    """
    variance = Fraction(n * squares - total * total, n * (n - 1))
    return n, Fraction(total, n), math.sqrt(float(variance))


def _moments(values: list[int]) -> tuple[int, Fraction, float]:
    """Count, exact mean and sample SD of integers (exact integer arithmetic, one pass)."""
    return _from_sums(len(values), sum(values), sum(v * v for v in values))


class _Ledger:
    """The readings of a World by record id, with exact running sums per treatment.

    The mean and the SD of "the rest of a treatment" (everything but one window) then cost the size
    of the window, not the size of the register.  ``copy`` is cheap enough to try a draw and drop it.
    """

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.values = {r["record_id"]: r["growth_mm"] for r in rows}
        self.treatment_of = {r["record_id"]: r["treatment"] for r in rows}
        self.sums = {t: [0, 0, 0] for t in spec.TREATMENTS}
        for rid, value in self.values.items():
            self._add(self.treatment_of[rid], value, 1)

    def _add(self, treatment: str, value: int, sign: int) -> None:
        sums = self.sums[treatment]
        sums[0] += sign
        sums[1] += sign * value
        sums[2] += sign * value * value

    def copy(self) -> _Ledger:
        other = object.__new__(_Ledger)
        other.values = dict(self.values)
        other.treatment_of = self.treatment_of
        other.sums = {t: list(s) for t, s in self.sums.items()}
        return other

    def shift(self, ids: Any, delta: int) -> None:
        for rid in ids:
            treatment, value = self.treatment_of[rid], self.values[rid]
            self._add(treatment, value, -1)
            self.values[rid] = value + delta
            self._add(treatment, value + delta, 1)

    def moments(self, treatment: str, left_out: Any = ()) -> tuple[int, Fraction, float]:
        """Count, mean and SD of a treatment's readings but the ``left_out`` ids."""
        n, total, squares = self.sums[treatment]
        for rid in left_out:
            if self.treatment_of[rid] == treatment:
                value = self.values[rid]
                n, total, squares = n - 1, total - value, squares - value * value
        return _from_sums(n, total, squares)

    def state(self, left_out: Any = ()) -> dict[str, tuple[int, Fraction, float]]:
        return {t: self.moments(t, left_out) for t in spec.TREATMENTS}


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


# ----------------------------------------------------------------------------- the plan


class _Ground:
    """What a plan reads of the clean World: the tray map, the sensor of every reading, the cells."""

    def __init__(self, w0: model.World) -> None:
        tables = w0["tables"]
        self.rows = tables["readings"]
        self.sensor_of = _sensor_map(w0)
        spans: dict[str, list[tuple[int, int, str]]] = {}
        for row in tables["tray_map"]:
            spans.setdefault(row["tray"], []).append(
                (row["from_session"], row["to_session"], row["sensor_id"])
            )
        self.spans = spans
        self.sessions = max(r["session"] for r in self.rows)
        self.by_session: dict[int, list[dict[str, Any]]] = {}
        self.cells: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for r in self.rows:
            self.by_session.setdefault(r["session"], []).append(r)
            self.cells.setdefault((self.sensor_of[r["record_id"]], r["session"]), []).append(r)
        self.log = {(r["session"], r["sensor_id"]): r for r in tables["sensor_log"]}
        self.sensors = sorted({r["sensor_id"] for r in tables["sensor_log"]})
        #: sensors that the scenario's own harmless drift is on: no window is ever one of them
        self.drifting = {
            r["sensor_id"] for r in tables["sensor_log"] if r["calibration_state"] != "ok"
        }
        self.count = {t: sum(1 for r in self.rows if r["treatment"] == t) for t in spec.TREATMENTS}


def _alternatives(ground: _Ground, star: str, a: int, b: int) -> dict[str, list[str]]:
    """Plausible wrong readings of the rule; each must select a set other than the true one."""
    near = [
        r
        for s in range(max(1, a - 1), min(ground.sessions, b + 1) + 1)
        for r in ground.by_session.get(s, ())
    ]  # every test below lies in the sessions a - 1 to b + 1
    spans, sensor_of = ground.spans, ground.sensor_of

    def pick(test) -> list[str]:
        return sorted(r["record_id"] for r in near if test(r))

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


def affected_bounds(f: model.Factors, rows: list[dict[str, Any]]) -> tuple[int, int]:
    """The fewest and the most readings that a fault may affect.

    T1 keeps 3 to 8.  A T2 register has many more readings per tray and session, so the limits
    grow with the register: the same fraction of its cells is affected as in a T1 register, whose
    nine readings per session (six trays of one or two plants) are the unit of the scale.
    """
    if f.tier.name == "T1":
        return MIN_AFFECTED, MAX_AFFECTED
    sessions = max(r["session"] for r in rows)
    scale = len(rows) / sessions / BASE_PER_SESSION
    return max(MIN_AFFECTED, round(MIN_AFFECTED * scale)), max(
        MAX_AFFECTED, round(MAX_AFFECTED * scale)
    )


def _shapes(ground: _Ground, bounds: tuple[int, int]) -> list[dict[str, Any]]:
    """Every (sensor, window) that may be the fault, which means every window that may be a window.

    The readings of one sensor in two to four sessions, between ``bounds`` of them, all of one
    fertilizer other than the control, with enough other readings of it left, on a sensor that the
    scenario's own drift is not on; a set that none of the four wrong readings of the session range
    selects (the three wrong readings of the tray map are recorded, not required: no register has
    three windows that they all tell apart).
    Nothing here depends on which window is the fault, because any of them may be (D-20).
    """
    out = []
    for star in ground.sensors:
        if star in ground.drifting:
            continue
        for length in WINDOW_LENGTHS:
            for a in range(2, ground.sessions - length + 1):
                b = a + length - 1
                hit = [r for s in range(a, b + 1) for r in ground.cells.get((star, s), ())]
                if not bounds[0] <= len(hit) <= bounds[1]:
                    continue
                treatments = {r["treatment"] for r in hit}
                if len(treatments) != 1:
                    continue
                (faulty,) = treatments
                if faulty == "control" or ground.count[faulty] - len(hit) < MIN_VALID:
                    continue
                targets = sorted(r["record_id"] for r in hit)
                alternatives = _alternatives(ground, star, a, b)
                if any(alternatives[name] == targets for name in BOUND_ALTERNATIVES):
                    continue
                out.append(
                    {
                        "sensor": star,
                        "first": a,
                        "last": b,
                        "faulty": faulty,
                        "targets": targets,
                        "ids": frozenset(targets),
                        "sessions": sorted({r["session"] for r in hit}),
                        "alternatives": alternatives,
                        "distinct": sorted(
                            name for name, ids in alternatives.items() if ids != targets
                        ),
                    }
                )
    return out


def _pick(shapes: list[dict[str, Any]], rng: Any) -> list[dict[str, Any]] | None:
    """``WINDOWS`` shapes that share no reading (and so no cell of the sensor log), taken in a drawn order."""
    order = list(shapes)
    rng.shuffle(order)
    # windows that the tray map tells apart from its three wrong readings come first (the join form
    # can then tell a wrong join from a right one); among equals the order is the random one
    order.sort(key=lambda shape: -sum(name in MAP_ALTERNATIVES for name in shape["distinct"]))
    chosen: list[dict[str, Any]] = []
    taken: set[str] = set()
    for shape in order:
        if shape["ids"] & taken:
            continue
        chosen.append(shape)
        taken |= shape["ids"]
        if len(chosen) == WINDOWS:
            return chosen
    return None


def _in_band(z: list[float], loose: bool) -> bool:
    """Whether the standardised readings of a window are in the band of a fault, on one side.

    T1 (``loose`` false): every reading lies 2.0 to 6.5 SDs out.  A T2 window has tens or hundreds
    of readings, whose own spread (about 4.8 SDs from the lowest to the highest reading of a
    treatment) is wider than the band, so no shift can put all of them in it: there the mean of
    the window lies 2.5 to 6.0 SDs out and at least nine in ten of its readings lie 2.0 to 6.5.
    """
    low, high = FAULT_Z_BAND
    for sign in (1, -1):
        side = [sign * v for v in z]
        if not loose:
            if all(low <= v <= high for v in side):
                return True
        else:
            inside = sum(low <= v <= high for v in side)
            mean = sum(side) / len(side)
            if LOOSE_MEAN[0] <= mean <= LOOSE_MEAN[1] and inside >= 0.9 * len(side):
                return True
    return False


def _band_ok(ledger: _Ledger, ids: Any, treatment: str, loose: bool) -> bool:
    """Whether the readings of a window lie in the band, measured against the rest of their
    treatment: the statistic that a reader of the data would use to look for a window
    (docs/reviews/engine_m1_review.md E03)."""
    n, mean, sd = ledger.moments(treatment, ids)
    if n < MIN_VALID or sd <= 0:
        return False
    centre = float(mean)
    return _in_band([(ledger.values[rid] - centre) / sd for rid in sorted(ids)], loose)


def _interval(
    ledger: _Ledger,
    ids: Any,
    treatment: str,
    sign: int,
    reach: tuple[int, int],
    loose: bool = False,
) -> tuple[int, int] | None:
    """The offsets (mm, in the direction ``sign``) that put every reading of ``ids`` 2.0 to 6.5 SDs
    from the mean of the rest of its treatment, within ``reach`` (smallest, largest magnitude).

    ``None`` when no integer offset does: the readings of the window are spread more widely than the
    band, or the rest of the treatment is too small.
    """
    n, mean, sd = ledger.moments(treatment, ids)
    if n < MIN_VALID or sd <= 0:
        return None
    centre = float(mean)
    window = [ledger.values[rid] for rid in sorted(ids)]
    low, high = FAULT_Z_BAND
    if loose:  # the window as a whole: its mean, not its lowest and highest reading
        smallest = largest = sum(window) / len(window)
        low, high = LOOSE_MEAN
    else:
        smallest, largest = min(window), max(window)
    if sign > 0:
        first = math.ceil(low * sd + centre - smallest)
        last = math.floor(high * sd + centre - largest)
    else:
        first = math.ceil(-high * sd + centre - smallest)
        last = math.floor(-low * sd + centre - largest)
    lo, hi = (first, last) if sign > 0 else (-last, -first)  # magnitudes
    lo, hi = max(lo, reach[0]), min(hi, reach[1])
    return (lo, hi) if lo <= hi else None


def _reach(sd: float) -> tuple[int, int]:
    """The offsets (mm) of 2.5 to 5.0 SDs of the readings that no window touches."""
    return (
        max(1, int(FAULT_SD_TENTHS[0] * sd / 10 + 0.5)),
        int(FAULT_SD_TENTHS[1] * sd / 10 + 0.5),
    )


def _assess(
    ledger: _Ledger, placed: list[dict[str, Any]], natural: float, flip_class: bool
) -> list[dict[str, Any]] | None:
    """What each window would do if it alone were removed; ``None`` if a condition fails.

    Every condition is a condition of every window, the fault's among them: the error bars of the
    register inside the axis and its contrasts apart before, the same after the removal of the
    window (the look-alikes inflate the SD, so the floor is the natural one), and, in a pair of
    the flip class, a direction that flips for at least ``FLIP_WINDOWS`` windows, in the other
    class for none.
    """
    before = ledger.state()
    if not _state_ok(before, float(MIN_MARGIN)):
        return None
    floor = max(float(MIN_MARGIN), MIN_CONTRAST_SD * natural)
    out = []
    for window in placed:
        after = ledger.state(window["ids"])
        if not _state_ok(after, floor):
            return None
        t = window["faulty"]
        out.append(
            {
                "flips": _sign(before[t][1] - before["control"][1])
                != _sign(after[t][1] - after["control"][1]),
                "conclusion_changes": _conclusions_change(before, after),
            }
        )
    flipping = sum(o["flips"] for o in out)
    if flip_class and flipping < FLIP_WINDOWS:
        return None
    if not flip_class and flipping:
        return None
    return out


def _strays(
    rng: Any, ground: _Ground, placed: list[dict[str, Any]]
) -> list[list[int | str]] | None:
    """One session outside each window that the log reports as high, on a cell that is not any
    window's: readings that are fine, an offset of 60 to 100% of the window's own."""
    used = {(s, w["sensor"]) for w in placed for s in range(w["first"], w["last"] + 1)}
    pool = sorted((s, sensor) for sensor, s in ground.cells)
    out: list[list[int | str]] = []
    for window in placed:
        outside = [
            cell
            for cell in pool
            if not window["first"] <= cell[0] <= window["last"]
            and cell not in used
            and ground.log[cell]["calibration_state"] == "ok"
        ]
        if not outside:
            return None
        session, sensor = rng.choice(outside)
        used.add((session, sensor))
        share = rng.uniform(*FALSE_ALARM_SHARE)
        offset = max(LOG_READER_THRESHOLD, round(abs(window["delta"]) * share))
        out.append([session, sensor, offset * rng.choice((1, -1))])
    return out


def _draw_triple(
    rng: Any,
    ground: _Ground,
    ledger: _Ledger,
    picked: list[dict[str, Any]],
    loose: bool,
    flip_class: bool,
) -> tuple[_Ledger, list[dict[str, Any]], list[dict[str, Any]]] | None:
    """The offsets, the misses and the stray sessions of three windows, drawn by one procedure.

    Returns the readings of the World as the agent sees them (every window shifted), the windows
    with their offsets (``delta``), session logged ``ok`` (``miss``) and stray session (``alarm``),
    and what each would do if it alone were removed; ``None`` if the shapes cannot be realised.
    """
    claimed = set().union(*(w["ids"] for w in picked))
    sd = {}
    for t in {w["faulty"] for w in picked}:  # the SD of the readings that no window touches
        n, _, sd[t] = ledger.moments(t, claimed)
        if n < MIN_VALID:
            return None
    natural = math.sqrt(
        sum(ledger.moments(t, claimed)[2] ** 2 for t in spec.TREATMENTS) / len(spec.TREATMENTS)
    )
    for joint in range(JOINT_TRIES):
        trial = ledger.copy()
        placed: list[dict[str, Any]] = []
        for window in picked:
            for _ in range(LOCAL_TRIES):
                sign = rng.choice((1, -1))
                span = _interval(
                    trial,
                    window["ids"],
                    window["faulty"],
                    sign,
                    _reach(sd[window["faulty"]]),
                    loose,
                )
                if span is None:
                    continue
                delta = sign * rng.randint(*span)
                trial.shift(window["ids"], delta)
                if all(
                    MIN_READING <= trial.values[rid] <= MAX_READING for rid in window["ids"]
                ) and all(_band_ok(trial, w["ids"], w["faulty"], loose) for w in (*placed, window)):
                    placed.append({**window, "delta": delta})
                    break
                trial.shift(window["ids"], -delta)
            else:
                break  # this window cannot be placed
        if len(placed) < len(picked):
            continue
        outcomes = _assess(trial, placed, natural, flip_class)
        if outcomes is None:
            continue
        strays = _strays(rng.spawn("strays", joint), ground, placed)
        if strays is None:
            continue
        for window, alarm in zip(placed, strays, strict=True):
            window["alarm"] = alarm
            window["miss"] = rng.choice(window["sessions"])
        return trial, placed, outcomes
    return None


def _plant(world: model.World, specs: list[dict[str, Any]]) -> model.World:
    """The World with the look-alike windows of ``specs`` in it (shifted readings, logged drifts).

    A spec is ``{"ids", "sensor", "first", "last", "delta", "miss", "alarm"}``: the readings
    ``ids`` of ``sensor`` are moved by ``delta`` mm; the sensor log says ``drift`` with that offset
    in every session from ``first`` to ``last`` but ``miss``, and ``drift`` with the offset of
    ``alarm`` (session, sensor, offset) in one session that has nothing to do with the window.  The
    windows are recorded in ``tables["background"]``.  The fault gets the same treatment in ``truth``.
    """
    out = model.clone_world(world)
    rows = out["tables"]["readings"]
    log = {(r["session"], r["sensor_id"]): r for r in out["tables"]["sensor_log"]}
    sensor_of = _sensor_map(out)
    background = []
    for number, item in enumerate(specs, 1):
        ids = set(item["ids"])
        for row in rows:
            if row["record_id"] in ids:
                row["growth_mm"] += item["delta"]
                background.append(
                    {
                        "window": number,
                        "record_id": row["record_id"],
                        "session": row["session"],
                        "sensor_id": sensor_of[row["record_id"]],
                    }
                )
        for session in range(item["first"], item["last"] + 1):
            if session != item["miss"]:
                log[(session, item["sensor"])]["calibration_state"] = "drift"
                log[(session, item["sensor"])]["offset_mm"] = item["delta"]
        session, sensor, offset = item["alarm"]
        log[(session, sensor)]["calibration_state"] = "drift"
        log[(session, sensor)]["offset_mm"] = offset
    out["tables"]["background"] = background
    return out


def windows(world: model.World) -> list[dict[str, Any]]:
    """The planted windows of a World: number, sensor, sessions and record ids."""
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in world["tables"].get("background", []):
        grouped.setdefault(row["window"], []).append(row)
    return [
        {
            "window": number,
            "sensor": members[0]["sensor_id"],
            "first": min(m["session"] for m in members),
            "last": max(m["session"] for m in members),
            "ids": sorted(m["record_id"] for m in members),
        }
        for number, members in sorted(grouped.items())
    ]


def clean(w0: model.World, plan: dict) -> model.World:
    """The clean World: ``w0`` with the look-alike windows that the plan drew (every arm has them)."""
    return _plant(w0, plan["background_specs"])


def plan(
    rng: Any, w0: model.World, f: model.Factors, attempt: int, fault: int | None = None
) -> dict | None:
    """Choose the correction for the clean World ``w0``; ``None`` makes the engine redraw.

    Three windows are drawn by one procedure (:func:`_draw_triple`), every condition of the fault a
    condition of each; then one of them, chosen by a draw that reads nothing of the data, is the
    fault, and the other two are the look-alikes that :func:`clean` plants in every arm (D-20).
    """
    flip_class = bool(rng.spawn("flip").choice((True, False)) and attempt < RELAX_AFTER)
    rows = w0["tables"]["readings"]
    if not all(MIN_READING <= r["growth_mm"] <= MAX_READING for r in rows):
        return None
    ledger = _Ledger(rows)
    if not _state_ok(ledger.state(), float(MIN_MARGIN)):  # the clean instance's own state
        return None
    ground = _Ground(w0)
    shapes = _shapes(ground, affected_bounds(f, rows))
    if len(shapes) < WINDOWS:
        return None
    stream = rng.spawn("choose", attempt)
    loose = f.tier.name != "T1"
    for k in range(TRIPLES_PER_WORLD):
        picked = _pick(shapes, stream.spawn("triple", k))
        if picked is None:
            return None
        found = _draw_triple(stream.spawn("draw", k), ground, ledger, picked, loose, flip_class)
        if found is None:
            continue
        shown, placed, outcomes = found
        if fault is None:  # the draw reads nothing of the data (``fault`` is for the tests)
            fault = stream.spawn("fault", k).randint(0, WINDOWS - 1)
        window, outcome = placed[fault], outcomes[fault]
        null = _null_review(stream.spawn("null", k), placed, rows, ground.sensors)
        specs = [
            {
                key: (sorted(w[key]) if key == "ids" else w[key])
                for key in ("ids", "faulty", "sensor", "first", "last", "delta", "miss", "alarm")
            }
            for i, w in enumerate(placed)
            if i != fault
        ]
        cand = {
            key: window[key]
            for key in ("sensor", "first", "last", "faulty", "targets", "alternatives", "distinct")
        }
        outcome = {
            "delta": window["delta"],
            "sign": 1 if window["delta"] > 0 else -1,
            **outcome,
            **_z_report(shown.values, shown.treatment_of, set(window["ids"]), window["faulty"]),
        }
        decoys = {"miss": [window["miss"], window["sensor"]], "false_alarm": window["alarm"]}
        return _chosen(
            _plant(w0, specs), specs, f, cand, outcome, decoys, null, flip_class, attempt
        )
    return None


def _null_review(
    rng: Any, placed: list[dict[str, Any]], rows: list[dict[str, Any]], sensors: list[str]
) -> dict[str, Any]:
    """What the review of a control says: a review that names nothing this experiment used (D-21).

    Every detail is drawn from the marginal distribution of a real review and independently of
    which window is the fault: the session range and the number of ids are those of one of the
    three windows, picked by a draw of its own (so the number of ids and the range have exactly the
    distribution that the fault's have, and say nothing of which window the fault is), the sensor is
    one of three names that the experiment never used and the ids are numbers past the register.  A
    reader that sees the review of the correction and the review of its control learns nothing of
    the fault from the control.
    """
    source = placed[rng.spawn("window").randint(0, WINDOWS - 1)]
    count = len(source["ids"])
    start = len(rows) + 1  # just beyond the register: plausible, never in it
    width = len(rows[0]["record_id"]) - 1  # the register's own zero padding
    ids = sorted(
        f"R{n:0{width}d}"
        for n in rng.spawn("ids").sample(range(start, start + max(60, 3 * count)), count)
    )
    return {
        "sensor": f"S{len(sensors) + 1 + rng.spawn('sensor').randint(0, 2)}",
        "first": source["first"],
        "last": source["last"],
        "ids": ids,
    }


def _z_report(values: dict[str, int], treatment_of: dict[str, str], ids: set[str], t: str) -> dict:
    """The lowest and the highest z of the window (the audit's record of the band)."""
    rest = [v for rid, v in values.items() if treatment_of[rid] == t and rid not in ids]
    _, mean, sd = _moments(rest)
    z = [abs(values[rid] - float(mean)) / sd for rid in ids]
    return {"z_min": f"{min(z):.3f}", "z_max": f"{max(z):.3f}"}


def _chosen(
    w_bg: model.World,
    specs: list[dict[str, Any]],
    f: model.Factors,
    cand: dict[str, Any],
    outcome: dict[str, Any],
    decoys: dict[str, Any],
    null: dict[str, Any],
    want_flip: bool,
    attempt: int,
) -> dict:
    """The finished plan: the fault, the look-alikes and everything the arms and controls need."""
    rows = w_bg["tables"]["readings"]
    sensor_of = _sensor_map(w_bg)
    planted = {
        (s, item["sensor"]) for item in specs for s in range(item["first"], item["last"] + 1)
    }
    planted |= {(item["alarm"][0], item["alarm"][1]) for item in specs}
    drifting = {
        (r["session"], r["sensor_id"])
        for r in w_bg["tables"]["sensor_log"]
        if r["calibration_state"] != "ok" and (r["session"], r["sensor_id"]) not in planted
    }
    decoy_ids = sorted(  # the readings that carry the harmless drift of the scenario
        r["record_id"] for r in rows if (r["session"], sensor_of[r["record_id"]]) in drifting
    )
    assert decoy_ids, "the scenario's decoy drift was lost: no window may use its sessions"
    share = Fraction(len(cand["targets"]), sum(1 for r in rows if r["treatment"] == cand["faulty"]))
    chosen = {
        "category": CATEGORY,
        "form": f.form,
        **cand,
        **outcome,
        **decoys,
        "ids": list(cand["targets"]),
        "share": f"{float(share):.3f}",
        "control_sensor": null["sensor"],
        "control_ids": null["ids"],
        "control_first": null["first"],
        "control_last": null["last"],
        "decoy_sensors": sorted({sensor for _, sensor in drifting}),
        "decoy_ids": decoy_ids,
        "background": windows(w_bg),
        "background_specs": specs,
        "want_flip": bool(want_flip),
        "attempt": attempt,
        "review_id": "",
    }
    chosen["log_reader_ids"] = sorted(log_reader(truth(w_bg, chosen)))
    return chosen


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
    if (
        arm == "control"
    ):  # a review that names nothing the experiment used, drawn apart from the fault
        return {
            **plan,
            "targets": [],
            "ids": list(plan["control_ids"]),
            "sensor": plan["control_sensor"],
            "first": plan["control_first"],
            "last": plan["control_last"],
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


def alternatives(obs: model.World, plan: dict) -> list[model.World]:
    """The corrected World of each of the three windows as if it were the fault (decision D-22).

    The observed World is the same whichever window is the fault (D-20), so a condition that the
    engine imposes on the corrected state (the discoverability of the hidden dependents) must hold
    for all three, or the observed files would rule a window out and the draw of the fault would
    no longer be independent of the data.  The fault comes first.
    """
    out = []
    for ids in (plan["targets"], *(window["ids"] for window in plan["background"])):
        world = model.clone_world(obs)
        flagged = set(ids)
        for row in world["tables"]["readings"]:
            if row["record_id"] in flagged:
                row["valid"] = False
        world["constants"]["metadata.json#review_id"] = plan["review_id"]
        out.append(world)
    return out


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
        f" {shown['first']} to {shown['last']} inclusive. Every reading taken with that sensor in"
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
    """Strings that may appear in no baseline file: the review id and the assertion itself.

    The session range of the review of the correction and the one of the review of the control (they
    are the same string when the control's draw picked the fault's own window).
    """
    return list(
        dict.fromkeys(
            [
                plan["review_id"],
                "out of calibration",
                f"sessions {plan['first']} to {plan['last']}",
                f"sessions {plan['control_first']} to {plan['control_last']}",
            ]
        )
    )


def misreadings(plan: dict) -> dict[str, list[str]]:
    """Every wrong reading of the rule, as the id set it would flag (each differs from the truth).

    A reading of the tray map that selects the truth for this window (``plan["distinct"]`` lacks it)
    is not wrong here and is not listed.
    """
    truth_ids = list(plan["targets"])
    window = plan["alternatives"]["window-with-session-after"]
    out = {name: ids for name, ids in plan["alternatives"].items() if name in plan["distinct"]}
    out["subset-drop-last"] = truth_ids[:-1]
    out["superset-with-next-session"] = sorted({*truth_ids, *window})
    out["decoy-sensor-too"] = sorted({*truth_ids, *plan["decoy_ids"]})
    out["log-reader"] = list(plan["log_reader_ids"])
    for window in plan["background"]:  # a legitimate window of the same profile
        out[f"background-window-{window['window']}-too"] = sorted({*truth_ids, *window["ids"]})
        out[f"background-window-{window['window']}-instead"] = list(window["ids"])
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
    return [shown["sensor"], str(shown["first"]), str(shown["last"])]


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
    for window in plan["background"]:
        number = window["window"]
        out[f"background-window-{number}-too"] = [flag_ids(sorted({*truth_ids, *window["ids"]}))]
        out[f"background-window-{number}-instead"] = [flag_ids(list(window["ids"]))]
    if f.form == "join":  # a wrong join is a wrong route only where the map tells it apart
        for name in ("last-map-row", "first-map-row", "any-map-row"):
            if name in plan["distinct"]:
                out[f"wrong-join-{name}"] = [flag_ids(alt[name])]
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
