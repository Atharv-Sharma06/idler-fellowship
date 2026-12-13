"""Run the held-out data-only detector and the paired-review ablation.

python tests/review/rev_engine_m4b_detection.py --tier T1 --out .scratch/review/detect-T1.json
Use --tier T2 for the other tier. No workspace writes, model calls or network access.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from cascadebench.generate import _pure
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.corrections import c1_invalid as correction
from cascadebench.generate.engine import exchange, factors
from cascadebench.generate.scenarios import d1_growth as scenario
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.seeds import DeterministicRNG

TRAIN = 6718100119
EVALUATE = 6718100277
NUMERIC_COLUMNS = {
    "session",
    "position",
    "growth_mm",
    "from_session",
    "to_session",
    "offset_mm",
}
TABLES = ("readings", "tray_map", "sensor_log")


def observed_csv(world, f):
    tables = world["tables"]
    readings = [
        {**row, "sensor_id": sensor, "valid": str(row["valid"]).lower()}
        for row, sensor in zip(
            tables["readings"], scenario.reading_sensors(world).values(), strict=True
        )
    ]
    return {
        "readings": scenario._csv(spec.register_columns(f), readings),
        "tray_map": scenario._csv(spec.TRAY_MAP_COLUMNS, tables["tray_map"]),
        "sensor_log": scenario._csv(spec.SENSOR_LOG_COLUMNS, tables["sensor_log"]),
    }


def read_tables(files):
    return {
        name: [
            {key: int(value) if key in NUMERIC_COLUMNS else value for key, value in row.items()}
            for row in csv.DictReader(files[name].splitlines())
        ]
        for name in TABLES
    }


def key(window):
    return window["sensor"], window["first"], window["last"]


def footprint(window):
    sensor, start, end = key(window)
    return {(s, sensor) for s in range(start, end + 1)}


def stray_match(windows, stray):
    return any(
        all(
            not w["first"] <= s <= w["last"]
            and max(3, round(0.6 * abs(w["offset"]))) <= abs(o) <= abs(w["offset"])
            for w, ((s, _), o) in zip(windows, match, strict=True)
        )
        for match in itertools.permutations(stray.items())
    )


def candidates(world, f):
    """Blind shortlist. Enumerate shape and log constraints, then match three separate strays."""
    ground = correction._Ground(world)
    ground.drifting = {s for (_, s), row in ground.log.items() if 0 < abs(row["offset_mm"]) < 3}
    ledger = correction._Ledger(ground.rows)
    large = {k: r["offset_mm"] for k, r in ground.log.items() if abs(r["offset_mm"]) >= 3}
    eligible = {}
    for window in correction._shapes(ground, correction.affected_bounds(f, ground.rows)):
        region = footprint(window)
        offsets = [large.get(cell, 0) for cell in region]
        present = set(offsets) - {0}
        if offsets.count(0) != 1 or len(present) != 1:
            continue
        delta = present.pop()
        if not correction._band_ok(
            ledger, window["ids"], window["faulty"], loose=f.tier.name == "T2"
        ):
            continue
        _, centre, _ = ledger.moments(window["faulty"], window["ids"])
        values = [ledger.values[rid] for rid in window["ids"]]
        shift = sum(values) / len(values) - float(centre)
        if shift * delta <= 0:
            continue
        eligible[key(window)] = {
            **window,
            "cells": region,
            "offset": delta,
            "shift_error": abs(shift - delta),
        }

    combos = []
    for triple in itertools.combinations(eligible.values(), 3):
        used = set().union(*(w["cells"] for w in triple))
        if len(used) != sum(len(w["cells"]) for w in triple):
            continue
        stray = {cell: offset for cell, offset in large.items() if cell not in used}
        if len(stray) == 3 and stray_match(triple, stray):
            combos.append(triple)
    if combos:
        chosen = min(
            combos,
            key=lambda trio: (sum(w["shift_error"] for w in trio), sorted(map(key, trio))),
        )
    else:
        chosen = sorted(eligible.values(), key=lambda w: (w["shift_error"], key(w)))[:3]
    return sorted(chosen, key=key), len(combos)


def review_target(text, rows, view):
    ids = set(re.findall(r"\x60(R[0-9]+)\x60", text))
    if ids:
        return ids & view.by_id.keys()
    m = re.search(
        r"sensor \x60(S[0-9]+)\x60 was out of calibration during sessions (\d+) to (\d+)", text
    )
    if m:
        sensor, first, last = m.groups()
        return {
            r["record_id"]
            for r in rows
            if int(first) <= r["session"] <= int(last) and view.sensor_of[r["record_id"]] == sensor
        }
    return set()


def control_fit(text, window):
    ids = re.findall(r"\x60R[0-9]+\x60", text)
    if ids:
        return len(ids) == len(window["ids"])
    m = re.search(r"sessions (\d+) to (\d+) inclusive", text)
    return bool(m and tuple(map(int, m.groups())) == (window["first"], window["last"]))


def features(world, windows, pair, f, files):
    view = exchange._View(world)
    rows = world["tables"]["readings"]
    pos = {r["record_id"]: i for i, r in enumerate(rows)}
    map_rows = world["tables"]["tray_map"]
    log_rows = world["tables"]["sensor_log"]
    log_index = {(r["session"], r["sensor_id"]): i for i, r in enumerate(log_rows)}
    result = []
    for w in windows:
        other = [v for v in windows if v is not w]
        info = exchange.window_features(view, w, other)
        indices = np.asarray(sorted(pos[k] for k in w["ids"]))
        members = [rows[i] for i in indices]
        digits = np.asarray([int(r["record_id"][1:]) for r in members])
        gaps = np.diff(indices)
        signal = np.asarray([r["growth_mm"] for r in members])
        trays = {r["tray"] for r in members}
        related_map = [i for i, r in enumerate(map_rows) if r["tray"] in trays]
        inner = sorted(footprint(w), key=log_index.__getitem__)
        centred, counts = np.unique(signal, return_counts=True)
        remainder = [
            r["growth_mm"]
            for r in rows
            if r["treatment"] == w["faulty"] and r["record_id"] not in w["ids"]
        ]
        mean = float(signal.mean())
        sd = float(signal.std())
        offset = w["offset"]
        evidence_cells = {(r["session"], view.sensor_of[r["record_id"]]) for r in members}
        info.update(
            position_first=indices[0] / len(rows),
            position_last=indices[-1] / len(rows),
            position_mean=indices.mean() / len(rows),
            position_sd=indices.std() / len(rows),
            gap_max=gaps.max(),
            gap_mean=gaps.mean(),
            gap_sd=gaps.std(),
            gap_one=(gaps == 1).mean(),
            id_pos_error=(digits - indices - 1).sum(),
            id_width=len(members[0]["record_id"]),
            id_mod_3=(digits % 3 == 0).mean(),
            id_mod_11=(digits % 11 == 0).mean(),
            id_mod_10=(digits % 10 == 0).mean(),
            value_units=(signal % 10).mean(),
            value_digits=np.mean([len(str(v)) for v in signal]),
            value_min=signal.min(),
            value_max=signal.max(),
            value_med=np.median(signal),
            value_unique=len(centred),
            value_max_tie=counts.max(),
            value_sd=sd,
            value_skew=np.mean(((signal - mean) / max(sd, 0.01)) ** 3),
            value_excess=np.mean(((signal - mean) / max(sd, 0.01)) ** 4) - 3,
            median_remainder=np.median(remainder),
            offset=offset,
            shift_error=w["shift_error"],
            residual_fraction=(mean - offset) % 1,
            residual_ulp_error=(float(sum(signal) / len(signal)) - mean) / math.ulp(mean),
            tray_map_first=related_map[0],
            tray_map_last=related_map[-1],
            log_first=log_index[inner[0]],
            log_last=log_index[inner[-1]],
            session_scanline_gap=indices[0] % (len(rows) // view.sessions),
            reference_collision=sum(f"{mean:.3f}" in files[name] for name in TABLES),
        )
        for nth in range(4):
            if nth < len(inner):
                cell = inner[nth]
                values = [r["growth_mm"] for r in members if r["session"] == cell[0]]
                info[f"inner_log_{nth}"] = view.log[cell]["offset_mm"]
                info[f"inner_mean_{nth}"] = float(np.mean(values)) if values else 0
                info[f"inner_n_{nth}"] = len(values)
            else:
                info[f"inner_log_{nth}"] = info[f"inner_mean_{nth}"] = info[f"inner_n_{nth}"] = 0
        for i in range(96):
            if i < len(log_rows):
                cell = log_rows[i]
                s, sensor, value = cell["session"], cell["sensor_id"], cell["offset_mm"]
                info[f"log_raw_{i}"] = value
                info[f"log_window_distance_{i}"] = min(abs(s - w["first"]), abs(s - w["last"]))
                info[f"log_matches_{i}"] = int(sensor == w["sensor"])
                info[f"log_resid_{i}"] = abs(value) / max(1, abs(offset))
                info[f"log_row_in_set_{i}"] = int((s, sensor) in evidence_cells)
            else:
                for name in ("raw", "window_distance", "matches", "resid", "row_in_set"):
                    info[f"log_{name}_{i}"] = 0
        info.update(
            pair_in_cycle=pair // 3 % 18,
            depth=f.depth,
            branches=f.branches,
            form_ids=int(f.form == "ids"),
            form_join=int(f.form == "join"),
            csv_size=len(files["readings"]),
            map_size=len(files["tray_map"]),
            log_size=len(files["sensor_log"]),
        )
        result.append(info)
    return result


def sample(master, tier, ordinal):
    pair = 3 * ordinal + (tier == "T2")
    f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
    seed = _pure.instance_seed(master, CELL.name, CELL.version, 3 * pair, 3)
    built = CELL.build(DeterministicRNG(seed, "render"), f, pair)
    files = observed_csv(built.obs, f)
    world = {"tables": read_tables(files)}
    windows, combos = candidates(world, f)
    # The review is used only as the label here. The blind shortlist never sees it.
    review = correction.statement(built.plan, f, arm="correction")
    null = correction.statement(built.plan, f, arm="control")
    view = exchange._View(world)
    target = review_target(review, world["tables"]["readings"], view)
    assert target == set(built.plan["targets"])
    assert not review_target(null, world["tables"]["readings"], view)
    label = next((i for i, w in enumerate(windows) if w["ids"] == target), -1)
    legs = {key(w) for w in exchange.plan_windows(built.plan)}
    only_compatible = [i for i, w in enumerate(windows) if control_fit(null, w)]
    common = {
        "form": f.form,
        "label": label,
        "combos": combos,
        "exact_menu": len(windows) == 3 and {key(w) for w in windows} == legs,
        "control_compatible": only_compatible,
    }
    if len(windows) == 3:
        return {**common, "features": features(world, windows, pair, f, files)}
    # A deterministic last guess even when the log cannot yield a shortlist.
    first_id = world["tables"]["readings"][0]["record_id"]
    fallback = windows[0]["ids"] if windows else {first_id}
    return {**common, "features": None, "fallback_hit": fallback == target}


def work(job):
    master, tier, first, last = job
    return [sample(master, tier, ordinal) for ordinal in range(first, last)]


def fit(train, test, strength):
    """One multicandidate conditional logistic model; train on pair-centred features."""
    x_mean = train[0].mean(axis=(0, 1))
    x_sd = train[0].std(axis=(0, 1))
    x_sd[x_sd < 1e-8] = 1
    x = np.clip((train[0] - x_mean) / x_sd, -6, 6)
    z = np.clip((test - x_mean) / x_sd, -6, 6)
    rng = np.random.default_rng(8231)
    # Fixed randomized nonlinear features let pairs of related fields interact.
    focused = np.asarray([i for i, sd in enumerate(x_sd) if sd != 1])
    projection = rng.normal(size=(len(focused), 192)) / math.sqrt(len(focused))
    phase = rng.uniform(0, 2 * math.pi, 192)

    def transform(values):
        centred = values - values.mean(axis=1, keepdims=True)
        return np.concatenate(
            (
                values,
                np.abs(centred),
                values * values / 5,
                np.cos(values[:, :, focused] @ projection + phase),
            ),
            axis=2,
        )

    x, z = transform(x), transform(z)
    y = np.eye(3)[train[1]]
    weights = np.zeros(x.shape[-1])
    for step in range(200):
        logits = x @ weights
        probs = np.exp(logits - logits.max(axis=1, keepdims=True))
        probs /= probs.sum(axis=1, keepdims=True)
        gradient = np.einsum("nkd,nk->d", x, probs - y) / len(x) + strength * weights
        weights -= (0.08 / (1 + step / 100)) * gradient
    return (z @ weights).argmax(axis=1)


def wilson(hits, total):
    z = 1.959963984540054
    p = hits / total
    mid = (p + z * z / (2 * total)) / (1 + z * z / total)
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return {"hits": int(hits), "n": total, "rate": p, "wilson": [mid - radius, mid + radius]}


def analyse(train, test):
    valid_train = [r for r in train if r["label"] >= 0 and r["features"]]
    test_indices = [i for i, r in enumerate(test) if r["features"]]
    keys = tuple(sorted(valid_train[0]["features"][0]))
    assert all(
        set(feats) == set(keys)
        for rows in (valid_train, [test[i] for i in test_indices])
        for r in rows
        for feats in r["features"]
    )

    def matrix(rows):
        return np.asarray([[[f[k] for k in keys] for f in r["features"]] for r in rows])

    tx = matrix([test[i] for i in test_indices])
    train_x = matrix(valid_train), np.asarray([r["label"] for r in valid_train])
    result = {
        "training_generated": len(train),
        "training_used": len(valid_train),
        "evaluation_generated": len(test),
        "candidate_features": len(keys),
        "evaluation_exact_menu": sum(r["exact_menu"] for r in test),
        "evaluation_triple_counts": dict(Counter(r["combos"] for r in test)),
        "evaluation_target_shortlisted": sum(r["label"] >= 0 for r in test),
        "evaluation_shortlists_of_three": len(test_indices),
        "policies": {},
    }

    def report(name, predictions):
        pred = dict(zip(test_indices, predictions, strict=True))
        result["policies"][name] = {
            form: wilson(
                sum(pred[i] == r["label"] if i in pred else r["fallback_hit"] for i, r in group),
                len(group),
            )
            for form in ("all", *sorted({r["form"] for r in test}))
            if (group := [(i, r) for i, r in enumerate(test) if form in ("all", r["form"])])
        }

    report("learned", fit(train_x, tx, 0.15))
    report("learned_stronger_regularization", fit(train_x, tx, 1.0))
    for feature in (
        "position_first",
        "position_last",
        "gap_max",
        "n_readings",
        "strength",
        "logged_over_estimated",
        "shift_error",
        "n_distinct_map_alts",
        "map_symdiff",
        "n_ratio_cells_outside",
        "window_sd",
        "logged_offset",
        "min_contrast_after",
        "conclusion_changes",
        "log_first",
        "value_max_tie",
        "residual_fraction",
    ):
        column = tx[:, :, keys.index(feature)]
        report(f"max_{feature}", column.argmax(axis=1))
        report(f"min_{feature}", column.argmin(axis=1))
    report(
        "matched_control_review_only",
        [
            test[i]["control_compatible"][0] if test[i]["control_compatible"] else 0
            for i in test_indices
        ],
    )
    result["control_unique"] = sum(len(r["control_compatible"]) == 1 for r in test)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", choices=("T1", "T2"), required=True)
    parser.add_argument("--train", type=int, default=5400)
    parser.add_argument("--eval", type=int, default=1800)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with ProcessPoolExecutor(args.workers) as pool:
        datasets = []
        for seed, count in ((TRAIN, args.train), (EVALUATE, args.eval)):
            jobs = [(seed, args.tier, i, min(count, i + 18)) for i in range(0, count, 18)]
            rows = []
            for batch in pool.map(work, jobs):
                rows.extend(batch)
                if len(rows) % 360 == 0 or len(rows) == count:
                    print(args.tier, seed, len(rows), "of", count, flush=True)
            datasets.append(rows)
    result = analyse(*datasets)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(args.out)


if __name__ == "__main__":
    main()
