"""What a reader of the three CSV files can compute about a window (test support, never shipped).

Decision D-20: the fault window and its look-alikes are drawn by one procedure, and which of them
the review names is drawn afterwards from nothing in the data.  This module is the other half of
that claim.  For every one of the three windows of a plan it computes *every* property that a
reader of ``data/readings.csv``, ``data/tray_map.csv`` and ``data/sensor_log.csv`` could compute
(its size and place, its tray-map structure, the statistics of its readings against the rest of
their fertilizer, what removing it would do to the conclusions, its entries in the sensor log and
every other large entry of the log in relation to it, its relations to the other two windows) and
``ranks`` of the windows under each of them.  ``tests/generate/test_engine_exchange.py`` then tests
that the fault's features are distributed like the look-alikes' and that its position under any
ordering by a feature is uniform.  Nothing here reads the review, the plan's private fields, the
solution or the reference: the windows are given as ``(sensor, first, last)``.

Standard library only; the statistics are in the test.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import model

__all__ = ["CATEGORICAL", "plan_features", "plan_windows", "ranks", "window_features"]

LARGE = 3  # mm: a logged offset that a reader of the log would call large
BAND = (2.0, 6.5)
#: Features with a handful of values; the test compares their counts, not their order.
CATEGORICAL = frozenset(
    {
        "treatment_is_a",
        "n_distinct_map_alts",
        "map_first_eq",
        "map_last_eq",
        "map_any_eq",
        "flips",
        "conclusion_changes",
        "offset_sign_matches_z",
        "ok_cells_in_range",
        "miss_position",
        "sensor_shares_window",
        "same_treatment_as_other",
        "same_sensor_as_other",
        "size_rank",
        "strength_rank",
        "offset_rank",
        "first_rank",
        "n_interior_empty",
        "n_sessions",
        "n_trays",
        "n_remap_trays",
        "n_large_in_interval_other_sensor",
        "adjacent_to_other",
    }
)


def plan_windows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The three windows of a plan as ``(role, sensor, first, last)``: the fault and its look-alikes."""
    out = [
        {"role": "fault", "sensor": plan["sensor"], "first": plan["first"], "last": plan["last"]}
    ]
    for window in plan["background"]:
        out.append(
            {
                "role": "lookalike",
                "sensor": window["sensor"],
                "first": window["first"],
                "last": window["last"],
            }
        )
    return out


class _View:
    """The three tables as a reader sees them, with the derived columns computed once."""

    def __init__(self, world: model.World) -> None:
        tables = world["tables"]
        self.rows = tables["readings"]
        self.sensor_of = c1_invalid._sensor_map(world)
        self.sessions = max(r["session"] for r in self.rows)
        self.log = {(r["session"], r["sensor_id"]): r for r in tables["sensor_log"]}
        self.spans: dict[str, list[tuple[int, int, str]]] = {}
        for row in tables["tray_map"]:
            self.spans.setdefault(row["tray"], []).append(
                (row["from_session"], row["to_session"], row["sensor_id"])
            )
        self.by_id = {r["record_id"]: r for r in self.rows}
        self.ledger = c1_invalid._Ledger(self.rows)
        self.large = {
            key: row["offset_mm"] for key, row in self.log.items() if abs(row["offset_mm"]) >= LARGE
        }
        self.sensors = sorted({r["sensor_id"] for r in tables["sensor_log"]})
        self.total = len(self.rows)

    def window_ids(self, sensor: str, first: int, last: int) -> list[str]:
        return sorted(
            r["record_id"]
            for r in self.rows
            if self.sensor_of[r["record_id"]] == sensor and first <= r["session"] <= last
        )


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _sd(values: list[float]) -> float:
    centre = _mean(values)
    return math.sqrt(sum((v - centre) ** 2 for v in values) / (len(values) - 1))


def window_features(
    view: _View, window: dict[str, Any], others: list[dict[str, Any]]
) -> dict[str, float]:
    """Every property of one window that the three tables give a reader (see the module)."""
    sensor, first, last = window["sensor"], window["first"], window["last"]
    ids = view.window_ids(sensor, first, last)
    chosen = set(ids)
    members = [view.by_id[rid] for rid in ids]
    treatment = members[0]["treatment"]
    out: dict[str, float] = {}
    # ---- shape and place
    out["n_readings"] = len(ids)
    out["n_sessions"] = last - first + 1
    out["first"] = first
    out["last"] = last
    out["sessions_after"] = view.sessions - last
    out["treatment_is_a"] = int(treatment == "fertilizer_a")
    count = sum(1 for r in view.rows if r["treatment"] == treatment)
    out["share_of_treatment"] = len(ids) / count
    trays = sorted({r["tray"] for r in members})
    out["n_trays"] = len(trays)
    cells = {r["session"] for r in members}
    out["n_cells"] = len(cells)
    out["n_interior_empty"] = out["n_sessions"] - len(cells)
    out["sensor_index"] = view.sensors.index(sensor)
    out["sensor_share"] = (
        sum(1 for r in view.rows if view.sensor_of[r["record_id"]] == sensor) / view.total
    )
    out["n_remap_trays"] = sum(1 for t in trays if len(view.spans[t]) > 1)
    out["n_map_rows"] = sum(len(view.spans[t]) for t in trays)
    # the tray map's three wrong readings of the window (each can equal it or not)
    alt_first = {
        r["record_id"]
        for r in view.rows
        if first <= r["session"] <= last and view.spans[r["tray"]][0][2] == sensor
    }
    alt_last = {
        r["record_id"]
        for r in view.rows
        if first <= r["session"] <= last and view.spans[r["tray"]][-1][2] == sensor
    }
    alt_any = {
        r["record_id"]
        for r in view.rows
        if first <= r["session"] <= last and any(s == sensor for _, _, s in view.spans[r["tray"]])
    }
    out["map_first_eq"] = int(alt_first == chosen)
    out["map_last_eq"] = int(alt_last == chosen)
    out["map_any_eq"] = int(alt_any == chosen)
    out["n_distinct_map_alts"] = 3 - out["map_first_eq"] - out["map_last_eq"] - out["map_any_eq"]
    out["map_symdiff"] = len(alt_first ^ chosen) + len(alt_last ^ chosen) + len(alt_any ^ chosen)
    # ---- statistics against the rest of the fertilizer
    n, mean, sd = view.ledger.moments(treatment, chosen)
    centre = float(mean)
    values = [r["growth_mm"] for r in members]
    z = [(v - centre) / sd for v in values]
    average = _mean(z)
    side = [v if average > 0 else -v for v in z]
    out["mean_z"] = average
    out["abs_mean_z"] = abs(average)
    out["min_abs_z"] = min(abs(v) for v in z)
    out["max_abs_z"] = max(abs(v) for v in z)
    out["sd_z"] = _sd(z) if len(z) > 1 else 0.0
    out["frac_in_band"] = sum(BAND[0] <= v <= BAND[1] for v in side) / len(side)
    out["strength"] = abs(average) * math.sqrt(len(z))
    out["estimated_offset"] = _mean(values) - centre
    out["abs_estimated_offset"] = abs(out["estimated_offset"])
    out["rest_sd"] = sd
    out["rest_n"] = n
    out["window_sd"] = _sd(values) if len(values) > 1 else 0.0
    out["sd_ratio"] = out["window_sd"] / sd
    top_tray = max(trays, key=lambda t: sum(1 for r in members if r["tray"] == t))
    out["top_tray_share"] = sum(1 for r in members if r["tray"] == top_tray) / len(members)
    # ---- what removing it would do to the conclusions
    before = view.ledger.state()
    after = view.ledger.state(chosen)
    means_after = sorted(float(m) for _, m, _ in after.values())
    means_before = sorted(float(m) for _, m, _ in before.values())
    out["min_contrast_after"] = min(b - a for a, b in itertools.pairwise(means_after))
    out["min_contrast_before"] = min(b - a for a, b in itertools.pairwise(means_before))
    out["flips"] = int(
        c1_invalid._sign(before[treatment][1] - before["control"][1])
        != c1_invalid._sign(after[treatment][1] - after["control"][1])
    )
    out["conclusion_changes"] = int(c1_invalid._conclusions_change(before, after))
    shift = float(before[treatment][1] - after[treatment][1])
    out["mean_shift_on_removal"] = shift
    out["gap_after"] = float(after[treatment][1] - after["control"][1])
    out["abs_shift_over_gap"] = abs(shift) / max(abs(out["gap_after"]), 1e-9)
    # ---- the sensor log
    in_range = [(s, sensor) for s in range(first, last + 1)]
    logged = [c for c in in_range if abs(view.log[c]["offset_mm"]) >= LARGE]
    oks = [c for c in in_range if view.log[c]["calibration_state"] == "ok"]
    out["logged_cells"] = len(logged)
    out["ok_cells_in_range"] = len(oks)
    if oks:
        index = oks[0][0] - first
        out["miss_position"] = 0 if index == 0 else (2 if oks[0][0] == last else 1)
    else:
        out["miss_position"] = -1
    offsets = [view.log[c]["offset_mm"] for c in logged]
    mode = max(set(offsets), key=offsets.count) if offsets else 0
    out["logged_offset"] = mode
    out["abs_logged_offset"] = abs(mode)
    out["offset_sign_matches_z"] = int(mode * average > 0)
    out["logged_over_estimated"] = abs(mode) / max(out["abs_estimated_offset"], 1e-9)
    out["small_drift_in_range"] = sum(
        1 for c in in_range if 0 < abs(view.log[c]["offset_mm"]) < LARGE
    )
    own = set(logged)
    rest = {c: o for c, o in view.large.items() if (c[0], c[1]) not in own}
    reference = max(abs(mode), 1)
    ratios = [abs(o) / reference for o in rest.values()]
    outside = {c: o for c, o in rest.items() if not first <= c[0] <= last}
    out["n_large_total"] = len(view.large)
    out["n_other_large"] = len(rest)
    out["n_large_outside_interval"] = len(outside)
    out["n_large_in_interval_other_sensor"] = len(rest) - len(outside)
    out["min_ratio"] = min(ratios) if ratios else 0.0
    out["max_ratio"] = max(ratios) if ratios else 0.0
    out["n_ratio_cells"] = sum(0.6 <= r <= 1.0 for r in ratios)
    ratio_outside = [c for c, o in outside.items() if 0.6 <= abs(o) / reference <= 1.0]
    out["n_ratio_cells_outside"] = len(ratio_outside)
    out["n_exact_offset_matches"] = sum(1 for o in rest.values() if o == mode)
    out["nearest_ratio_cell"] = (
        min(min(abs(c[0] - first), abs(c[0] - last)) for c in ratio_outside)
        if ratio_outside
        else -1
    )
    # ---- relations to the other windows
    shared = same_sensor = same_treatment = adjacent = 0
    for other in others:
        o_ids = view.window_ids(other["sensor"], other["first"], other["last"])
        o_treatment = view.by_id[o_ids[0]]["treatment"]
        span = set(range(other["first"], other["last"] + 1)) & set(range(first, last + 1))
        shared += len(span)
        same_sensor += int(other["sensor"] == sensor)
        same_treatment += int(o_treatment == treatment)
        adjacent += int(
            other["sensor"] == sensor and (other["first"] == last + 1 or other["last"] == first - 1)
        )
    out["sessions_shared_with_others"] = shared
    out["same_sensor_as_other"] = same_sensor
    out["same_treatment_as_other"] = same_treatment
    out["adjacent_to_other"] = adjacent
    out["sensor_shares_window"] = int(same_sensor > 0)
    return out


#: The properties by which the position of the fault among the three windows is tested.
RANKED = (
    "n_readings",
    "n_sessions",
    "first",
    "last",
    "sensor_index",
    "share_of_treatment",
    "n_trays",
    "n_map_rows",
    "map_symdiff",
    "mean_z",
    "abs_mean_z",
    "min_abs_z",
    "max_abs_z",
    "sd_z",
    "strength",
    "abs_estimated_offset",
    "window_sd",
    "top_tray_share",
    "min_contrast_after",
    "mean_shift_on_removal",
    "abs_shift_over_gap",
    "abs_logged_offset",
    "logged_over_estimated",
    "n_other_large",
    "max_ratio",
    "min_ratio",
    "n_ratio_cells",
    "n_ratio_cells_outside",
    "nearest_ratio_cell",
    "sessions_shared_with_others",
)


def ranks(rows: list[dict[str, float]], feature: str) -> list[int]:
    """The rank (0 is the smallest) of each of the three windows of a plan by one feature.

    A tie is broken by the window's place in the register (``first``, ``sensor_index``), which is
    a property of the data, never of the role."""
    order = sorted(
        range(len(rows)),
        key=lambda i: (rows[i][feature], rows[i]["first"], rows[i]["sensor_index"]),
    )
    out = [0] * len(rows)
    for rank, i in enumerate(order):
        out[i] = rank
    return out


def plan_features(world: model.World, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The features of the three windows of a plan: the fault first (``role``), the others after."""
    view = _View(world)
    windows = plan_windows(plan)
    rows = []
    for i, window in enumerate(windows):
        others = [w for j, w in enumerate(windows) if j != i]
        features = window_features(view, window, others)
        features["role"] = window["role"]
        rows.append(features)
    check = view.window_ids(windows[0]["sensor"], windows[0]["first"], windows[0]["last"])
    assert check == sorted(plan["targets"]), "the rule of the fault does not select its targets"
    for row in rows:  # the position of the window among the three under each ordering
        row["_positions"] = {}
    for feature in RANKED:
        position = ranks(rows, feature)
        for row, p in zip(rows, position, strict=True):
            row["_positions"][feature] = p
    return rows
