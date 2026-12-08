"""File-backed policy probes written from the published design and workspace formats."""

from __future__ import annotations

import csv
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from test_review_engine_policies import detectors as old_detectors
from test_review_engine_policies import observed

TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")


@dataclass(frozen=True)
class Window:
    sensor: str
    first: int
    last: int
    treatment: str
    ids: frozenset[str]
    strength: float
    offset: int
    logged: frozenset[tuple[int, str]]


def windows(rows, log):
    """Enumerate the documented fault shape using only register, tray map, and log."""
    end = max(row["session"] for row in rows)
    scale = len(rows) / end / 9
    large = len(rows) >= 300
    low, high = (round(3 * scale), round(8 * scale)) if large else (3, 8)
    groups = defaultdict(list)
    cells = defaultdict(list)
    for row in rows:
        groups[row["treatment"]].append(row)
        cells[row["session"], row["sensor_id"]].append(row)
    offsets = {(int(row["session"]), row["sensor_id"]): int(row["offset_mm"]) for row in log}
    for sensor in sorted({row["sensor_id"] for row in log}):
        for size in (2, 3, 4):
            for first in range(2, end - size + 1):
                last = first + size - 1
                span = range(first, last + 1)
                match = [row for s in span for row in cells[s, sensor]]
                treatments = {row["treatment"] for row in match}
                if not low <= len(match) <= high or len(treatments) != 1 or "control" in treatments:
                    continue
                treatment = treatments.pop()
                ids = frozenset(row["record_id"] for row in match)
                rest = [
                    row["growth_mm"] for row in groups[treatment] if row["record_id"] not in ids
                ]
                if len(rest) < 12:
                    continue
                center, sd = statistics.mean(rest), statistics.stdev(rest)
                if not sd:
                    continue
                z = [(row["growth_mm"] - center) / sd for row in match]
                average = statistics.mean(z)
                same_side = [value if average > 0 else -value for value in z]
                fraction = sum(2 <= value <= 6.5 for value in same_side) / len(z)
                if large and not (2.5 <= abs(average) <= 6 and fraction >= 0.9):
                    continue
                if not large and fraction != 1:
                    continue
                logged = frozenset((s, sensor) for s in span if abs(offsets[s, sensor]) >= 3)
                values = {offsets[cell] for cell in logged}
                offset = next(iter(values)) if len(values) == 1 else 0
                if len(logged) != size - 1 or offset * average <= 0:
                    offset = 0
                yield Window(
                    sensor,
                    first,
                    last,
                    treatment,
                    ids,
                    abs(average) * math.sqrt(len(z)),
                    offset,
                    logged,
                )


def differs_from_wrong_rules(window, rows, by_tray):
    sensor, first, last = window.sensor, window.first, window.last
    bound_variants = ((first + 1, last), (first, last - 1), (first - 1, last), (first, last + 1))
    candidates = (
        {r["record_id"] for r in rows if a <= r["session"] <= b and r["sensor_id"] == sensor}
        for a, b in bound_variants
    )
    if any(window.ids == ids for ids in candidates):
        return False
    in_span = [r for r in rows if first <= r["session"] <= last]
    return all(
        window.ids != {r["record_id"] for r in in_span if matches(by_tray[r["tray"]], sensor)}
        for matches in (
            lambda spans, owner: spans[0] == owner,
            lambda spans, owner: spans[-1] == owner,
            lambda spans, owner: owner in spans,
        )
    )


def structural_fault_candidates(workspace: Path, rows, log, plausible):
    """Filter by the asymmetries of the generator's real-fault and false-alarm rules."""
    with (workspace / "data/tray_map.csv").open(newline="") as source:
        by_tray = defaultdict(list)
        for span in csv.DictReader(source):
            by_tray[span["tray"]].append(span["sensor_id"])
    large = {
        (int(row["session"]), row["sensor_id"]): abs(int(row["offset_mm"]))
        for row in log
        if abs(int(row["offset_mm"])) >= 3
    }
    small_drift = {row["sensor_id"] for row in log if 0 < abs(int(row["offset_mm"])) <= 2}
    options = []
    for window in plausible:
        if not window.offset or window.sensor in small_drift:
            continue
        if not differs_from_wrong_rules(window, rows, by_tray):
            continue
        remaining = {
            t: statistics.mean(
                r["growth_mm"]
                for r in rows
                if r["treatment"] == t and r["record_id"] not in window.ids
            )
            for t in TREATMENTS
        }
        if (
            min(
                abs(a - b)
                for i, a in enumerate(remaining.values())
                for b in list(remaining.values())[i + 1 :]
            )
            < 1.5
        ):
            continue
        options.append(window)
    # Explain every large logged offset by three disjoint windows and exactly one false alarm.
    # That alarm is outside the true window's sessions and is at most its logged offset.
    explained = set()
    for fault in options:
        decoys = [
            w
            for w in plausible
            if w.offset and not w.ids & fault.ids and not w.logged & fault.logged
        ]
        for i, first in enumerate(decoys):
            for second in decoys[i + 1 :]:
                if first.ids & second.ids or first.logged & second.logged:
                    continue
                extra = large.keys() - fault.logged - first.logged - second.logged
                if len(extra) != 1:
                    continue
                alarm = next(iter(extra))
                if fault.first <= alarm[0] <= fault.last:
                    continue
                if max(3, round(0.6 * abs(fault.offset))) <= large[alarm] <= abs(fault.offset):
                    explained.add(fault)
    return options, sorted(explained, key=lambda w: (w.strength, sorted(w.ids)), reverse=True)


def select_policies(workspace: Path):
    rows, log = observed(workspace)
    selections = {k: v for k, v in old_detectors(rows, log).items() if not k.startswith("tray")}
    candidates = list(windows(rows, log))
    largest = max(abs(int(row["offset_mm"])) for row in log)
    filtered = [w for w in candidates if w.offset and abs(w.offset) == largest]
    structural, explained = structural_fault_candidates(workspace, rows, log, candidates)
    for name, options in (
        ("tray-window scan", candidates),
        ("tray-window + log signature", filtered),
        ("structural fault", structural),
        ("structural fault + false alarm", explained),
    ):
        best = max(options, key=lambda w: (w.strength, sorted(w.ids)), default=None)
        selections[name] = best.ids if best else set()
    return rows, selections
