"""Design audits of a cell over many seeds: calibration bands and data-only detectability (I-4).

Test support (never shipped).  For every pair of a range of pairs of one master seed it draws the
experiment exactly as the framework does (the instance seed of ``3p`` and the render stream) and
measures

* **the z-band**: the distance of every affected reading from the mean of the valid readings of its
  treatment, in valid SDs, on the side of the offset (the generator guarantees 2.0 to 6.5);
* **detectability**: whether a *data-only* detector, one that never reads the review, reproduces the
  set of readings that the correction invalidates.  Detectors: a log reader (a sensor in a session
  whose logged offset is at least ``t`` mm), an outlier rule (a reading more than ``z`` SDs from the
  mean of its treatment), a group-shift detector (a sensor in a session whose readings sit more
  than ``z`` SDs from their treatment means on average) and the **tray-window scan** of the
  independent review (E03, D-18): it tries every window of the shape of the fault (the readings of
  one sensor in two to four sessions, all of one fertilizer, as many as the generator allows),
  keeps those that lie in the published band of 2.0 to 6.5 SDs from the rest of their fertilizer
  and takes the one whose mean z times the root of its size is the largest (``window-scan``), or
  the one that also carries the log signature of the fault (``window-scan+log``: the same maximal
  offset in every session of the window but one) and the **structural scan** (``window-structural``,
  M4-02): the windows that also satisfy every structural condition that a reader of the three CSV
  files can check (no misreading of the session range selects the same set, the scenario's own
  harmless drift is not on the sensor, the contrasts of the register stay apart once it is removed)
  and that a large entry of the log which no window explains fits (outside the window's sessions,
  60 to 100% of its offset).  Invariant I-4 requires that none of them solves the correction arm in
  more than half of the instances; since D-20 the fault is a window drawn at random from three of
  the same shape, so the best of them solves about one in three
  (``tests/generate/test_engine_exchange.py`` tests the claim itself).

At T2 a window has tens or hundreds of readings, whose spread is wider than the band: the scan
accepts a window whose *mean* lies 2.5 to 6.0 SDs out with nine in ten readings in the band, the
same guarantee that the generator gives (``corrections/c1_invalid._in_band``).  The scan uses the
generator's own limits on the size of a window, the strongest reader that knows the design.

``python scripts/engine_audit.py N`` runs 30,000 seeds in parallel; the test runs 3,000.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from cascadebench.generate import _pure
from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import factors as factors_module
from cascadebench.generate.engine import model
from cascadebench.seeds import DeterministicRNG

__all__ = [
    "DETECTORS",
    "WINDOW_DETECTORS",
    "detector_sets",
    "merge",
    "pairs_of",
    "simulate",
    "structural_scan",
    "window_scan",
    "z_values",
]

LOG_THRESHOLDS = (2, 3, 5, 8)
OUTLIER_Z = (2.0, 2.5, 3.0)
GROUP_Z = (1.5, 2.0, 2.5)
WINDOW_DETECTORS = ("window-scan", "window-scan+log", "window-structural")
DETECTORS = (
    *(f"log>={t}" for t in LOG_THRESHOLDS),
    *(f"outlier>{z}" for z in OUTLIER_Z),
    *(f"group-shift>{z}" for z in GROUP_Z),
    *WINDOW_DETECTORS,
)
BAND = (2.0, 6.5)
LOOSE_MEAN = (2.5, 6.0)
LOOSE_SHARE = 0.9
MIN_REST = 12
LARGE_OFFSET = 3  # mm: what the log reader of the review calls a large logged offset


def _stats(values: list[float]) -> tuple[float, float]:
    mean = sum(values) / len(values)
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def pairs_of(tier: str, count: int, start: int = 0) -> list[int]:
    """``count`` pair numbers of ``tier`` from the pair ``start`` on (docs/ENGINE_DESIGN.md A.5)."""
    wanted = factors_module.ALL_TIERS.index(tier)
    return [
        p for p in range(start, start + 3 * count) if p % len(factors_module.ALL_TIERS) == wanted
    ]


def _in_band(z: list[float], loose: bool) -> bool:
    """The scan's own copy of the band that a window of the fault lies in (either side)."""
    low, high = BAND
    for sign in (1, -1):
        side = [sign * v for v in z]
        if not loose:
            if all(low <= v <= high for v in side):
                return True
        elif LOOSE_MEAN[0] <= sum(side) / len(side) <= LOOSE_MEAN[1] and sum(
            low <= v <= high for v in side
        ) >= LOOSE_SHARE * len(side):
            return True
    return False


def _windows(world: model.World, f: model.Factors) -> list[dict[str, Any]]:
    """Every window of the shape of the fault that lies in the band, with what a reader can say.

    Every window of ``c1_invalid.WINDOW_LENGTHS`` sessions of one sensor, with as many readings as
    the generator allows, all of one fertilizer other than the control; its z is measured against
    the mean and the sample SD of the *other* readings of that fertilizer.
    """
    rows = world["tables"]["readings"]
    sensor_of = c1_invalid._sensor_map(world)
    sessions = max(r["session"] for r in rows)
    bounds = c1_invalid.affected_bounds(f, rows)
    loose = f.tier.name != "T1"
    cells: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for r in rows:
        cells.setdefault((sensor_of[r["record_id"]], r["session"]), []).append(r)
    out = []
    for sensor in sorted({r["sensor_id"] for r in world["tables"]["sensor_log"]}):
        for length in sorted(set(c1_invalid.WINDOW_LENGTHS)):
            for first in range(2, sessions - length + 1):
                last = first + length - 1
                hit = [r for s in range(first, last + 1) for r in cells.get((sensor, s), ())]
                treatments = {r["treatment"] for r in hit}
                if not bounds[0] <= len(hit) <= bounds[1] or len(treatments) != 1:
                    continue
                (treatment,) = treatments
                if treatment == "control":
                    continue
                ids = {r["record_id"] for r in hit}
                rest = [
                    r["growth_mm"]
                    for r in rows
                    if r["treatment"] == treatment and r["record_id"] not in ids
                ]
                if len(rest) < MIN_REST:
                    continue
                mean, sd = _stats(rest)
                if not sd:
                    continue
                z = [(r["growth_mm"] - mean) / sd for r in hit]
                if not _in_band(z, loose):
                    continue
                out.append(
                    {
                        "sensor": sensor,
                        "first": first,
                        "last": last,
                        "length": length,
                        "ids": ids,
                        "treatment": treatment,
                        "z": z,
                        "sd": sd,
                        "strength": abs(sum(z) / len(z)) * len(z) ** 0.5,
                    }
                )
    return out


def window_scan(world: model.World, f: model.Factors, *, with_log: bool = False) -> set[str]:
    """The tray-window scan of the independent review: the readings of the strongest window.

    A candidate whose readings are in the band competes with the strength ``|mean z| * sqrt(n)``.
    With ``with_log`` only candidates with the log signature of the fault compete: all but one
    session logged with the same offset, the largest of the log, on the side of the shift.
    """
    large = {
        (r["session"], r["sensor_id"]): r["offset_mm"]
        for r in world["tables"]["sensor_log"]
        if abs(r["offset_mm"]) >= LARGE_OFFSET
    }
    best: tuple[float, tuple[str, ...]] = (0.0, ())
    for window in _windows(world, f):
        z, sd = window["z"], window["sd"]
        strength = window["strength"]
        if with_log:
            sensor, first, last, length = (
                window["sensor"],
                window["first"],
                window["last"],
                window["length"],
            )
            values = [large.get((s, sensor), 0) for s in range(first, last + 1)]
            given = [v for v in values if v]
            if not (
                len(given) == length - 1
                and len(set(given)) == 1
                and large
                and abs(given[0]) == max(abs(v) for v in large.values())
                and given[0] * sum(z) > 0
            ):
                continue
            # the reading must also fit its treatment once the offset is removed
            strength = 1 / (1 + sum((v - given[0] / sd) ** 2 for v in z) / len(z))
        if strength > best[0]:
            best = (strength, tuple(sorted(window["ids"])))
    return set(best[1])


def structural_scan(world: model.World, f: model.Factors) -> set[str]:
    """The strongest window that satisfies every structural condition of a fault (M4-02).

    A reader of the three CSV files who knows the design keeps the windows of the shape of the
    fault in the band that (1) carry the log signature (all sessions but one logged with one offset
    of 3 mm or more, on the side of the shift), (2) are not on the sensor of the scenario's own
    small drift, (3) are selected by none of the four misreadings of the session range, (4) leave
    the three means of the register 1.5 mm apart once removed; and then, of those, the ones that a
    large entry of the log which no kept window explains *fits* (outside the window's sessions, 60
    to 100% of its offset).  It takes the strongest of the last set (or of the first, if the last
    is empty).  The review's own detector is stricter than this (it needs exactly one such entry);
    this one needs none and accepts any number, so that it is not a detector of one design.
    """
    rows = world["tables"]["readings"]
    log = world["tables"]["sensor_log"]
    sensor_of = c1_invalid._sensor_map(world)
    large = {
        (r["session"], r["sensor_id"]): r["offset_mm"]
        for r in log
        if abs(r["offset_mm"]) >= LARGE_OFFSET
    }
    small = {r["sensor_id"] for r in log if 0 < abs(r["offset_mm"]) < LARGE_OFFSET}
    kept = []
    for window in _windows(world, f):
        sensor, first, last, length = (
            window["sensor"],
            window["first"],
            window["last"],
            window["length"],
        )
        if sensor in small:
            continue
        cells = [(s, sensor) for s in range(first, last + 1) if (s, sensor) in large]
        values = {large[c] for c in cells}
        if (
            len(cells) != length - 1
            or len(values) != 1
            or next(iter(values)) * sum(window["z"]) <= 0
        ):
            continue
        ids = window["ids"]

        def selected(a: int, b: int, sensor: str = sensor) -> set[str]:
            return {
                r["record_id"]
                for r in rows
                if sensor_of[r["record_id"]] == sensor and a <= r["session"] <= b
            }

        if any(
            selected(a, b) == ids
            for a, b in ((first + 1, last), (first, last - 1), (first - 1, last), (first, last + 1))
        ):
            continue
        means = []
        for treatment in sorted({r["treatment"] for r in rows}):
            kept_values = [
                r["growth_mm"]
                for r in rows
                if r["treatment"] == treatment and r["record_id"] not in ids
            ]
            means.append(sum(kept_values) / len(kept_values))
        if min(abs(a - b) for i, a in enumerate(means) for b in means[i + 1 :]) < 1.5:
            continue
        kept.append({**window, "offset": next(iter(values)), "cells": set(cells)})
    owned = set().union(*(k["cells"] for k in kept)) if kept else set()
    strays = {c: o for c, o in large.items() if c not in owned}

    def fits(k: dict[str, Any]) -> bool:
        return any(
            not k["first"] <= c[0] <= k["last"] and 0.6 <= abs(o) / abs(k["offset"]) <= 1.0
            for c, o in strays.items()
        )

    pool = [k for k in kept if fits(k)] or kept
    best = max(pool, key=lambda k: (k["strength"], sorted(k["ids"])), default=None)
    return set(best["ids"]) if best else set()


def detector_sets(world: model.World, f: model.Factors | None = None) -> dict[str, set[str]]:
    """What each data-only detector invalidates in the baseline World of a correction instance.

    The window scans need the factors (the tier sets the size of a window and the band)."""
    rows = world["tables"]["readings"]
    sensor_of = c1_invalid._sensor_map(world)
    out: dict[str, set[str]] = {}
    for threshold in LOG_THRESHOLDS:
        out[f"log>={threshold}"] = c1_invalid.log_reader(world, threshold)
    treatment_stats = {
        t: _stats([r["growth_mm"] for r in rows if r["treatment"] == t])
        for t in {r["treatment"] for r in rows}
    }
    for z in OUTLIER_Z:
        out[f"outlier>{z}"] = {
            r["record_id"]
            for r in rows
            if abs(r["growth_mm"] - treatment_stats[r["treatment"]][0])
            > z * treatment_stats[r["treatment"]][1]
        }
    groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["session"], sensor_of[r["record_id"]]), []).append(r)
    for z in GROUP_Z:
        flagged: set[str] = set()
        for members in groups.values():
            residuals = [
                (m["growth_mm"] - treatment_stats[m["treatment"]][0])
                / treatment_stats[m["treatment"]][1]
                for m in members
            ]
            if abs(sum(residuals) / len(residuals)) > z:
                flagged |= {m["record_id"] for m in members}
        out[f"group-shift>{z}"] = flagged
    if f is not None:
        out["window-scan"] = window_scan(world, f)
        out["window-scan+log"] = window_scan(world, f, with_log=True)
        out["window-structural"] = structural_scan(world, f)
    return out


def z_values(world: model.World, plan: dict) -> list[float]:
    """Signed distance of each affected reading from the valid mean of its treatment, in valid SDs."""
    rows = world["tables"]["readings"]
    targets = set(plan["targets"])
    valid = [
        r["growth_mm"]
        for r in rows
        if r["treatment"] == plan["faulty"] and r["record_id"] not in targets
    ]
    mean, sd = _stats(valid)
    return [plan["sign"] * (r["growth_mm"] - mean) / sd for r in rows if r["record_id"] in targets]


def simulate(cell: Any, master: int, pairs: Any) -> dict[str, Any]:
    """Draw the correction arm of each pair and measure the audit quantities (see the module).

    ``pairs`` are the real pair numbers (the tier of a pair is ``pairs_of``'s rule, A.5)."""
    solved: Counter[str] = Counter()
    z_all: list[float] = []
    z_means: list[float] = []
    attempts: Counter[int] = Counter()
    flips = changes = n_targets = 0
    flip_solved: Counter[str] = Counter()
    for pair in pairs:
        f = factors_module.factors_for_pair(pair, cell.tiers, cell.category)
        seed = _pure.instance_seed(master, cell.name, cell.version, 3 * pair, 3)
        built = cell.build(DeterministicRNG(seed, "render"), f, pair)
        plan = built.plan
        targets = set(plan["targets"])
        for name, found in detector_sets(built.obs, f).items():
            solved[name] += found == targets
            flip_solved[name] += bool(plan["flips"]) and found == targets
        zs = z_values(built.obs, plan)
        z_means.append(sum(zs) / len(zs))
        z_all += zs
        attempts[min(built.design["attempt"], 100) // 10] += 1
        flips += plan["flips"]
        changes += plan["conclusion_changes"]
        n_targets += len(targets)
    return {
        "pairs": len(pairs),
        "solved": dict(solved),
        "z": [min(z_all), max(z_all)],
        "z_mean": [min(z_means), max(z_means)],
        "z_values": sorted(z_all)[:: max(1, len(z_all) // 2000)],
        "attempt_buckets": dict(attempts),
        "flips": flips,
        "flip_solved": dict(flip_solved),
        "conclusion_changes": changes,
        "targets": n_targets,
    }


def merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine the results of several ranges of pairs (the parallel script)."""
    solved: Counter[str] = Counter()
    flip_solved: Counter[str] = Counter()
    attempts: Counter[int] = Counter()
    for part in parts:
        solved.update(part["solved"])
        flip_solved.update(part.get("flip_solved", {}))
        attempts.update({int(k): v for k, v in part["attempt_buckets"].items()})
    z_values_ = sorted(v for part in parts for v in part["z_values"])
    return {
        "pairs": sum(p["pairs"] for p in parts),
        "solved": dict(solved),
        "z": [min(p["z"][0] for p in parts), max(p["z"][1] for p in parts)],
        "z_mean": [min(p["z_mean"][0] for p in parts), max(p["z_mean"][1] for p in parts)],
        "z_values": z_values_,
        "attempt_buckets": dict(attempts),
        "flips": sum(p["flips"] for p in parts),
        "flip_solved": dict(flip_solved),
        "conclusion_changes": sum(p["conclusion_changes"] for p in parts),
        "targets": sum(p["targets"] for p in parts),
    }
