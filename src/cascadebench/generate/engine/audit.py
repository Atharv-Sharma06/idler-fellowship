"""Design audits of a cell over many seeds: calibration bands and data-only detectability (I-4).

Test support (never shipped).  For every pair of a range of pairs of one master seed it draws the
experiment exactly as the framework does (the instance seed of ``3p`` and the render stream) and
measures

* **the z-band**: the distance of every affected reading from the mean of the valid readings of its
  treatment, in valid SDs, on the side of the offset (the generator guarantees 2.0 to 6.5);
* **detectability**: whether a *data-only* detector, one that never reads the review, reproduces the
  set of readings that the correction invalidates.  Detectors: a log reader (a sensor in a session
  whose logged offset is at least ``t`` mm), an outlier rule (a reading more than ``z`` SDs from the
  mean of its treatment) and a group-shift detector (a sensor in a session whose readings sit more
  than ``z`` SDs from their treatment means on average).  Invariant I-4 requires that none of them
  solves the correction arm in more than half of the instances.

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

__all__ = ["DETECTORS", "detector_sets", "merge", "simulate", "z_values"]

LOG_THRESHOLDS = (2, 3, 5, 8)
OUTLIER_Z = (2.0, 2.5, 3.0)
GROUP_Z = (1.5, 2.0, 2.5)
DETECTORS = (
    *(f"log>={t}" for t in LOG_THRESHOLDS),
    *(f"outlier>{z}" for z in OUTLIER_Z),
    *(f"group-shift>{z}" for z in GROUP_Z),
)


def _stats(values: list[float]) -> tuple[float, float]:
    mean = sum(values) / len(values)
    return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def detector_sets(world: model.World) -> dict[str, set[str]]:
    """What each data-only detector invalidates in the baseline World of a correction instance."""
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


def simulate(cell: Any, master: int, pairs: range) -> dict[str, Any]:
    """Draw the correction arm of each pair and measure the audit quantities (see the module)."""
    solved: Counter[str] = Counter()
    z_all: list[float] = []
    attempts: Counter[int] = Counter()
    flips = changes = n_targets = 0
    for pair in pairs:
        f = factors_module.factors_for_pair(pair, cell.tiers, cell.category)
        seed = _pure.instance_seed(master, cell.name, cell.version, 3 * pair, 3)
        built = cell.build(DeterministicRNG(seed, "render"), f, pair)
        plan = built.plan
        targets = set(plan["targets"])
        for name, found in detector_sets(built.obs).items():
            solved[name] += found == targets
        z_all += z_values(built.obs, plan)
        attempts[min(built.design["attempt"], 100) // 10] += 1
        flips += plan["flips"]
        changes += plan["conclusion_changes"]
        n_targets += len(targets)
    return {
        "pairs": len(pairs),
        "solved": dict(solved),
        "z": [min(z_all), max(z_all)],
        "z_values": sorted(z_all)[:: max(1, len(z_all) // 2000)],
        "attempt_buckets": dict(attempts),
        "flips": flips,
        "conclusion_changes": changes,
        "targets": n_targets,
    }


def merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine the results of several ranges of pairs (the parallel script)."""
    solved: Counter[str] = Counter()
    attempts: Counter[int] = Counter()
    for part in parts:
        solved.update(part["solved"])
        attempts.update({int(k): v for k, v in part["attempt_buckets"].items()})
    z_values_ = sorted(v for part in parts for v in part["z_values"])
    return {
        "pairs": sum(p["pairs"] for p in parts),
        "solved": dict(solved),
        "z": [min(p["z"][0] for p in parts), max(p["z"][1] for p in parts)],
        "z_values": z_values_,
        "attempt_buckets": dict(attempts),
        "flips": sum(p["flips"] for p in parts),
        "conclusion_changes": sum(p["conclusion_changes"] for p in parts),
        "targets": sum(p["targets"] for p in parts),
    }
