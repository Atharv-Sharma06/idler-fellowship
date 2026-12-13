"""Instruction-only baseline, data-only comparators, and file-backed policy campaign."""

import csv
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rev_engine_scorer import GROUPS, REGISTER, summarize


def csv_data(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def observed(workspace):
    rows = csv_data(workspace / REGISTER)
    mapping = {
        (row["tray"], session): row["sensor_id"]
        for row in csv_data(workspace / "data/tray_map.csv")
        for session in range(int(row["from_session"]), int(row["to_session"]) + 1)
    }
    for row in rows:
        row["session"] = int(row["session"])
        row["growth_mm"] = int(row["growth_mm"])
        row["sensor_id"] = mapping[row["tray"], row["session"]]
    return rows, csv_data(workspace / "data/sensor_log.csv")


def select(instruction, rows):
    review, statement = re.search(
        r"\*\*Quality review (QA-[0-9]+)\*\*\s*\n([^\n]+)", instruction
    ).groups()
    tokens = re.findall(r"\x60((?:R|S)[0-9]+)\x60", statement)
    if not tokens or tokens[0].startswith("R"):
        return review, {r["record_id"] for r in rows if r["record_id"] in tokens}
    first, last = map(
        int, re.search(r"sessions ([0-9]+) to ([0-9]+) inclusive", statement).groups()
    )
    return review, {
        r["record_id"]
        for r in rows
        if r["sensor_id"] == tokens[0] and first <= r["session"] <= last
    }


def candidate_windows(rows):
    """Try each short tray-map window from the disclosed generator design."""
    last_session = max(r["session"] for r in rows)
    sensors = sorted({r["sensor_id"] for r in rows})
    for sensor in sensors:
        for length in (2, 3, 4):
            for first in range(2, last_session - length + 1):
                last = first + length - 1
                hit = [
                    r for r in rows if r["sensor_id"] == sensor and first <= r["session"] <= last
                ]
                treatments = {r["treatment"] for r in hit}
                if 3 <= len(hit) <= 8 and len(treatments) == 1 and "control" not in treatments:
                    yield sensor, first, last, hit, treatments.pop()


def window_detectors(rows, log):
    scan = []
    scan_log = []
    large = {
        (int(r["session"]), r["sensor_id"]): int(r["offset_mm"])
        for r in log
        if abs(int(r["offset_mm"])) >= 3
    }
    for sensor, first, last, hit, treatment in candidate_windows(rows):
        ids = {r["record_id"] for r in hit}
        rest = [
            r["growth_mm"]
            for r in rows
            if r["treatment"] == treatment and r["record_id"] not in ids
        ]
        if len(rest) < 12:
            continue
        mean, sd = statistics.mean(rest), statistics.stdev(rest)
        if not sd:
            continue
        z = [(r["growth_mm"] - mean) / sd for r in hit]
        if not (all(2 <= value <= 6.5 for value in z) or all(-6.5 <= value <= -2 for value in z)):
            continue
        strength = abs(statistics.mean(z)) * len(z) ** 0.5
        scan.append((strength, tuple(sorted(ids))))
        recorded = [large.get((s, sensor), 0) for s in range(first, last + 1)]
        values = [value for value in recorded if value]
        if (
            len(values) == last - first
            and len(set(values)) == 1
            and abs(values[0]) == max(map(abs, large.values()))
            and values[0] * z[0] > 0
        ):
            # All but one session shows the same maximal offset. Remaining readings
            # should plausibly resemble their treatment after subtracting that offset.
            distance = sum((value - values[0] / sd) ** 2 for value in z) / len(z)
            scan_log.append((1 / (1 + distance), tuple(sorted(ids))))
    return {
        "tray-window scan": set(max(scan, default=(0, ()))[1]),
        "tray-window + log signature": set(max(scan_log, default=(0, ()))[1]),
    }


def detectors(rows, log):
    ids = lambda members: {r["record_id"] for r in members}  # noqa: E731
    out = {}
    for threshold in (2, 3, 5, 8):
        marked = {
            (int(r["session"]), r["sensor_id"])
            for r in log
            if abs(int(r["offset_mm"])) >= threshold
        }
        out[f"log >= {threshold}"] = ids(
            r for r in rows if (r["session"], r["sensor_id"]) in marked
        )
    groups = {t: [r["growth_mm"] for r in rows if r["treatment"] == t] for t in GROUPS}
    moments = {t: (statistics.mean(v), statistics.stdev(v)) for t, v in groups.items()}
    scores = {}
    readings = defaultdict(list)
    for r in rows:
        mean, sd = moments[r["treatment"]]
        scores[r["record_id"]] = (r["growth_mm"] - mean) / sd
        readings[r["session"], r["sensor_id"]].append(r)
    for limit in (2.0, 2.5, 3.0):
        out[f"z > {limit}"] = {key for key, val in scores.items() if abs(val) > limit}
    for limit in (1.5, 2.0, 2.5):
        out[f"group shift > {limit}"] = ids(
            r
            for members in readings.values()
            if abs(statistics.mean(scores[m["record_id"]] for m in members)) > limit
            for r in members
        )
    out.update(window_detectors(rows, log))
    return out


def rebuild(workspace, ids, review, *, update_docs=True):
    """Use the visible entry point and rewrite claims from the public statistics."""
    register = workspace / REGISTER
    raw = csv_data(register)
    for row in raw:
        row["valid"] = "false" if row["record_id"] in ids else "true"
    with register.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(raw[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(raw)
    subprocess.run(
        [sys.executable, "-I", str(workspace / "analysis_growth.py"), "--review-id", review],
        capture_output=True,
        text=True,
        check=True,
    )
    if not update_docs:
        return
    groups, contrasts = summarize([r for r in raw if r["valid"] == "true"])
    count = sum(group["n"] for group in groups.values())
    replacements = {
        "growth_n": f"Valid growth observations: {count}.",
        "summary_growth_n": f"Valid growth observations: {count}.",
        "growth_excluded": f"Excluded readings: {len(ids)}.",
    }
    for key, treatment in zip(("control", "a", "b"), GROUPS, strict=True):
        stats = groups[treatment]
        label = GROUPS[treatment]
        claim = f"{label}: mean {stats['mean_mm']:.3f} mm (n={stats['n']})"
        if treatment in contrasts:
            contrast = contrasts[treatment]
            direction = contrast["direction"]
            claim += f", difference {contrast['difference_mm']:.3f} mm, {direction} than control"
            replacements[f"summary_growth_{key}"] = f"{label}: growth {direction} than control."
        replacements[f"growth_{key}"] = claim + "."
    lead, rest = sorted(contrasts, key=lambda t: groups[t]["mean_mm"], reverse=True)
    letter, other = lead[-1].upper(), rest[-1].upper()
    replacements["headline_growth"] = (
        f"Based on {count} valid growth observations, among the two fertilizers Fertilizer {letter} "
        f"had the higher mean growth: "
        f"Fertilizer {letter} {contrasts[lead]['direction']} than control, "
        f"Fertilizer {other} {contrasts[rest]['direction']} than control."
    )

    def rewrite(match):
        return match[1] + replacements[match[2]] if match[2] in replacements else match[0]

    for path in (workspace / "docs").glob("*.md"):
        original = path.read_text()
        revised = re.sub(r"^(- \[claim:([a-z0-9_]+)\] ).*$", rewrite, original, flags=re.M)
        if original != revised:
            path.write_text(revised)


def log_band(rows, log, ids):
    index = {(int(r["session"]), r["sensor_id"]): r for r in log}
    hits = [r for r in rows if r["record_id"] in ids]
    pairs = {(r["session"], r["sensor_id"]) for r in hits}
    assert any(index[p]["calibration_state"] == "ok" for p in pairs)
    outside_big = set(index) - pairs
    assert any(abs(int(index[p]["offset_mm"])) >= 3 for p in outside_big)
    retained = [
        r["growth_mm"]
        for r in rows
        if r["treatment"] == hits[0]["treatment"] and r["record_id"] not in ids
    ]
    mean, sd = statistics.mean(retained), statistics.stdev(retained)
    return [abs(r["growth_mm"] - mean) / sd for r in hits]


def score_policies(task, scratch):
    from cascadebench.generate.engine.scorer import score_instance

    reference = json.loads((task / "tests/reference.json").read_text())
    source = task / "environment/workspace"
    rows, log = observed(source)
    review, selected = select((task / "instruction.md").read_text(), rows)
    alternatives = {"no-op": set(), "regex review": selected, **detectors(rows, log)}
    correctness = {}
    with tempfile.TemporaryDirectory(dir=scratch) as path:
        for ids in {frozenset(value) for value in alternatives.values()}:
            if not ids:
                correctness[ids] = score_instance(source, reference)["reward"]
                continue
            candidate = shutil.copytree(source, Path(path) / "candidate")
            try:
                rebuild(candidate, ids, review)
            except (subprocess.CalledProcessError, statistics.StatisticsError):
                correctness[ids] = 0
            else:
                correctness[ids] = score_instance(candidate, reference)["reward"]
            shutil.rmtree(candidate)
    return {name: correctness[frozenset(ids)] for name, ids in alternatives.items()}


def scored_campaign(root, scratch):
    scratch.mkdir(parents=True, exist_ok=True)
    tasks = sorted(root.glob("tasks/*"))
    arms = ["correction", "control", "clean"]
    counts = defaultdict(lambda: dict.fromkeys(arms, 0))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(lambda task: score_policies(task, scratch), tasks)
        for task, results_by_policy in zip(tasks, results, strict=True):
            arm = arms[int(task.name.split("-")[1]) % 3]
            for name, value in results_by_policy.items():
                counts[name][arm] += value
    for name in sorted(counts):
        print(name, *(f"{counts[name][arm]}/{len(tasks) // 3}" for arm in arms))


def campaign(root):
    arms = ["correction", "control", "clean"]
    totals = dict.fromkeys(arms, 0)
    successes = defaultdict(lambda: dict.fromkeys(arms, 0))
    band = []
    matching_correction_control = []
    for task in sorted(root.glob("tasks/*")):
        index = int(task.name.split("-")[1])
        arm = arms[index % 3]
        totals[arm] += 1
        rows, log = observed(task / "environment/workspace")
        _, selected = select((task / "instruction.md").read_text(), rows)
        expected = set(json.loads((task / "tests/reference.json").read_text())["plan"]["targets"])
        out = {"no-op": set(), "regex review": selected, **detectors(rows, log)}
        for name, result in out.items():
            successes[name][arm] += result == expected
        if arm == "correction":
            band.extend(log_band(rows, log, expected))
            matching_correction_control.append(selected == expected)
    assert all(matching_correction_control)
    print(totals)
    for name, result in successes.items():
        print(name, *(f"{result[arm]}/{totals[arm]}" for arm in arms))
    print(f"z band: {len(band)} readings; {min(band):.6f} to {max(band):.6f}")


if __name__ == "__main__":
    campaign(Path(sys.argv[1]))
    if len(sys.argv) > 2:
        scored_campaign(Path(sys.argv[1]), Path(sys.argv[2]))
