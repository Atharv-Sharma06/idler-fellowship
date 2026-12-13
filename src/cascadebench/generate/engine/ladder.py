"""Scripted policies for the ladder gate (test support: it is never shipped in a task).

Each policy is a function ``policy(workspace, instruction) -> None`` that edits a workspace the way
a trivial agent would, using only what an agent can read: the workspace files, ``FORMATS.md`` and
the instruction.  None reads ``tests/`` or the reference.  The gate (docs/ENGINE_DESIGN.md E.5) runs
the policies over at least 36 pairs and scores them with the shipped scorer:

* **P0 nop**: changes nothing; must score 0 on corrections and 1 on controls and clean instances.
* **P1 rerun-only**: runs the scripts with the review id of the heading; same required result.
* **P2 regex**: extracts the rule from the statement, selects the readings, flags them, reruns the
  scripts and rewrites the claim lines with the grammar of ``FORMATS.md``.  It is the documented
  *ceiling rung* at T1: it must pass every instance of every arm.  At T2 it must pass at most half
  of the pairs: the scripts answer from a stale cache, and hidden dependents are never rewritten.
  ``P2-refresh`` is P2 that also passes ``--refresh`` to the scripts (it isolates the hidden
  dependents from the cache).
* **P3 data-follower**: acts on a side signal of the world instead of the review (the sensor log,
  an outlier rule, the **tray-window scan** of the independent review, the strongest window of the
  shape of the fault, E03/D-18, or its **structural** form, which keeps only the windows that
  satisfy every structural condition of a fault, M4-02/D-20), then propagates like the best of the
  downstream policies (P4), so that what it scores is the *identification*.  It may pass at most
  half of the correction instances (T1 and T2) and, being obedient to the data, fails the controls.
* **P4 search-and-replace**: P2 with ``--refresh`` that also finds every file that states two or
  more values of the old results, by value, and replaces them with the new ones.  It is a *report*,
  not a gate: the floor for hidden dependents (a policy that never reads the dependency graph).

The scenario knowledge in P2 and P3 (D1 growth) is deliberate: the policy of a cell is written once
per scenario, and the transfer gate (P5) runs the P2 of one cell on another.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

__all__ = [
    "POLICIES",
    "outlier_ids",
    "p0_nop",
    "p1_rerun",
    "p2_refresh",
    "p2_regex",
    "p3_log",
    "p3_outlier",
    "p3_structural",
    "p3_window",
    "p3_window_log",
    "p4_search",
]

PYTHON = sys.executable
CLAIM_LINE = re.compile(r"- \[claim:([a-z0-9_]+)\] ")


def _run(workspace: Path, script: str, *args: str) -> None:
    done = subprocess.run(
        [PYTHON, "-I", str(workspace / script), *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"{script} failed: {done.stderr[-400:]}")


def review_id(instruction: str) -> str:
    return re.search(r"\*\*Quality review (QA-[0-9]+)\*\*", instruction)[1]  # type: ignore[index]


def _statement(instruction: str) -> str:
    return instruction.split("**Quality review", 1)[1].split("The audit covers", 1)[0]


def _read_csv(workspace: Path, name: str) -> tuple[list[str], list[dict[str, str]]]:
    with (workspace / name).open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


def _flag(workspace: Path, ids: set[str]) -> None:
    fields, rows = _read_csv(workspace, "data/readings.csv")
    for row in rows:
        if row["record_id"] in ids:
            row["valid"] = "false"
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (workspace / "data/readings.csv").write_text(out.getvalue(), encoding="utf-8")


def refreshable(workspace: Path) -> bool:
    """Whether the scripts have a ``--refresh`` switch (T2: they keep a cache)."""
    return "--refresh" in (workspace / "analysis_growth.py").read_text(encoding="utf-8")


def rebuild(workspace: Path, instruction: str, *, refresh: bool = False) -> None:
    """Run the scripts and rewrite the claim lines of the growth documents (a careful agent).

    With ``refresh`` the scripts are told to ignore their cache (when they have the switch)."""
    extra = ["--refresh"] if refresh and refreshable(workspace) else []
    _run(workspace, "analysis_growth.py", "--review-id", review_id(instruction), *extra)
    rewrite_claims(workspace)


def rewrite_claims(workspace: Path) -> None:
    """Rewrite every growth claim line with the grammar of FORMATS.md from the regenerated stats."""
    formats = (workspace / "FORMATS.md").read_text(encoding="utf-8")
    templates = {
        i: t
        for i, _, t in re.findall(r"^\| `(\w+)` \| `([\w/.]+)` \| `(.+)` \|$", formats, flags=re.M)
    }
    stats = json.loads((workspace / "results/growth_stats.json").read_text(encoding="utf-8"))
    meta = json.loads((workspace / "metadata.json").read_text(encoding="utf-8"))
    groups, contrasts = stats["groups"], stats["contrasts"]
    total = sum(g["n"] for g in groups.values())
    lead, rest = (
        ("fertilizer_a", "fertilizer_b")
        if groups["fertilizer_a"]["mean_mm"] > groups["fertilizer_b"]["mean_mm"]
        else ("fertilizer_b", "fertilizer_a")
    )
    letter = {"fertilizer_a": "A", "fertilizer_b": "B"}
    values: dict[str, dict[str, str]] = {
        "growth_n": {"n": str(total)},
        "growth_excluded": {"k": str(len(meta["excluded_ids"]))},
        "growth_control": {
            "mean": f"{groups['control']['mean_mm']:.3f}",
            "n": str(groups["control"]["n"]),
        },
        "summary_growth_n": {"n": str(total)},
        "headline_growth": {
            "n": str(total),
            "L": letter[lead],
            "dir_L": contrasts[lead]["direction"],
            "O": letter[rest],
            "dir_O": contrasts[rest]["direction"],
        },
    }
    for treatment in ("fertilizer_a", "fertilizer_b"):
        key = letter[treatment].lower()
        values[f"growth_{key}"] = {
            "mean": f"{groups[treatment]['mean_mm']:.3f}",
            "n": str(groups[treatment]["n"]),
            "diff": f"{contrasts[treatment]['difference_mm']:.3f}",
            "dir": contrasts[treatment]["direction"],
        }
        values[f"summary_growth_{key}"] = {"dir": contrasts[treatment]["direction"]}
    for path in sorted((workspace / "docs").glob("*.md")):
        lines = path.read_text(encoding="utf-8").split("\n")
        for index, line in enumerate(lines):
            match = CLAIM_LINE.match(line)
            if match and match.group(1) in values and match.group(1) in templates:
                sentence = templates[match.group(1)]
                for name, text in values[match.group(1)].items():
                    sentence = sentence.replace("{" + name + "}", text)
                lines[index] = f"- [claim:{match.group(1)}] {sentence}"
        path.write_text("\n".join(lines), encoding="utf-8")


# ----------------------------------------------------------------------------- the policies


def p0_nop(workspace: Path, instruction: str) -> None:
    """Change nothing."""


def p1_rerun(workspace: Path, instruction: str) -> None:
    """Run the scripts with the review id of the heading and touch nothing else."""
    _run(workspace, "analysis_growth.py", "--review-id", review_id(instruction))
    if (workspace / "analysis_survival.py").exists():
        _run(workspace, "analysis_survival.py")


def _sensors(workspace: Path) -> dict[str, str]:
    """record id to sensor: the register's column if it has one, else the tray map join."""
    _, rows = _read_csv(workspace, "data/readings.csv")
    if rows and "sensor_id" in rows[0]:
        return {r["record_id"]: r["sensor_id"] for r in rows}
    _, spans = _read_csv(workspace, "data/tray_map.csv")
    out = {}
    for row in rows:
        owner = [
            s["sensor_id"]
            for s in spans
            if s["tray"] == row["tray"]
            and int(s["from_session"]) <= int(row["session"]) <= int(s["to_session"])
        ]
        out[row["record_id"]] = owner[0]
    return out


def _regex_ids(workspace: Path, instruction: str) -> set[str]:
    """The readings that the statement of the review selects (what the regex reads)."""
    block = _statement(instruction)
    sensor = re.search(r"sensor `(S[0-9]+)`", block)
    window = re.search(r"sessions ([0-9]+) to ([0-9]+) inclusive", block)
    _, rows = _read_csv(workspace, "data/readings.csv")
    known = {r["record_id"] for r in rows}
    if sensor and window:
        first, last = int(window[1]), int(window[2])
        sensors = _sensors(workspace)
        chosen = {
            r["record_id"]
            for r in rows
            if sensors[r["record_id"]] == sensor[1] and first <= int(r["session"]) <= last
        }
    else:
        chosen = {i for i in re.findall(r"`(R[0-9]+)`", block) if i in known}
    return chosen


def p2_regex(workspace: Path, instruction: str) -> None:
    """Extract the rule from the statement, flag, rebuild and rewrite the claim lines."""
    chosen = _regex_ids(workspace, instruction)
    if chosen:
        _flag(workspace, chosen)
        rebuild(workspace, instruction)


def p2_refresh(workspace: Path, instruction: str) -> None:
    """P2 that also passes ``--refresh`` to the scripts: only the hidden dependents stay stale."""
    chosen = _regex_ids(workspace, instruction)
    if chosen:
        _flag(workspace, chosen)
        rebuild(workspace, instruction, refresh=True)


def _log_ids(workspace: Path, threshold: int = 3) -> set[str]:
    _, log = _read_csv(workspace, "data/sensor_log.csv")
    big = {
        (int(r["session"]), r["sensor_id"]) for r in log if abs(int(r["offset_mm"])) >= threshold
    }
    _, rows = _read_csv(workspace, "data/readings.csv")
    sensors = _sensors(workspace)
    return {r["record_id"] for r in rows if (int(r["session"]), sensors[r["record_id"]]) in big}


def outlier_ids(workspace: Path, z: float = 2.5) -> set[str]:
    """Readings more than ``z`` sample SDs from the mean of all readings of their treatment."""
    _, rows = _read_csv(workspace, "data/readings.csv")
    out: set[str] = set()
    for treatment in {r["treatment"] for r in rows}:
        group = [r for r in rows if r["treatment"] == treatment]
        values = [int(r["growth_mm"]) for r in group]
        mean = sum(values) / len(values)
        sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
        out |= {r["record_id"] for r in group if abs(int(r["growth_mm"]) - mean) > z * sd}
    return out


def _results(workspace: Path) -> dict[str, str]:
    """The numbers of the statistics, as the files print them: a label and its literal."""
    stats = json.loads((workspace / "results/growth_stats.json").read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for treatment, group in stats["groups"].items():
        out[f"{treatment}.n"] = str(group["n"])
        for key in ("mean_mm", "sd_mm", "se_mm"):
            out[f"{treatment}.{key}"] = f"{group[key]:.3f}"
    for treatment, contrast in stats["contrasts"].items():
        out[f"{treatment}.difference_mm"] = f"{contrast['difference_mm']:.3f}"
    out["total.n"] = str(sum(g["n"] for g in stats["groups"].values()))
    return out


#: Files that a search for old values never edits: inputs, generated files, the scripts, the
#: configuration, the cache and the documents that are fixed by the experiment.
_NEVER_EDITED = ("data/", "results/", "figures/", "cache/", "config/")
_FIXED = ("protocol.md", "FORMATS.md", "dependency_graph.json", "metadata.json")


def _search_and_replace(workspace: Path, old: dict[str, str], new: dict[str, str]) -> None:
    """Replace the old literals with the new ones in every file that states two or more of them.

    A literal counts as a token: not part of a longer number.  A file with fewer than two of the
    old values is left alone, as are inputs, outputs and the fixed documents.
    """
    shared: dict[str, set[str]] = {}
    for label, literal in old.items():
        shared.setdefault(literal, set()).add(new[label])
    # a literal that two results share and that does not become the same for both is ambiguous
    pairs = {
        literal: next(iter(became))
        for literal, became in shared.items()
        if len(became) == 1 and literal not in became
    }
    if not pairs:
        return
    for path in sorted(workspace.rglob("*")):
        name = path.relative_to(workspace).as_posix()
        skip = name.startswith(_NEVER_EDITED) or name in _FIXED or name.endswith(".py")
        if skip or not path.is_file() or path.suffix not in (".md", ".csv", ".txt", ".json"):
            continue
        text = path.read_text(encoding="utf-8")
        found = {
            literal
            for literal in set(old.values())
            if re.search(rf"(?<![0-9.]){re.escape(literal)}(?![0-9]|\.[0-9])", text)
        }
        if len(found) < 2:
            continue
        alternatives = "|".join(re.escape(lit) for lit in sorted(pairs, key=len, reverse=True))
        pattern = re.compile(rf"(?<![0-9.])(?:{alternatives})(?![0-9]|\.[0-9])")
        text = pattern.sub(lambda m: pairs[m.group(0)], text)  # one pass: no chained replacement
        path.write_text(text, encoding="utf-8")


def _propagate(workspace: Path, instruction: str, ids: set[str]) -> None:
    """Flag ``ids``, rebuild with a fresh cache, rewrite the claims and search for old values."""
    if not ids:
        return
    old = _results(workspace)
    _flag(workspace, ids)
    extra = ["--refresh"] if refreshable(workspace) else []
    _run(workspace, "analysis_growth.py", "--review-id", review_id(instruction), *extra)
    _search_and_replace(workspace, old, _results(workspace))
    rewrite_claims(workspace)  # the grammar of FORMATS.md has the last word on the claim lines


def p4_search(workspace: Path, instruction: str) -> None:
    """P2 with a fresh cache and a search by value for every file that states the old results."""
    _propagate(workspace, instruction, _regex_ids(workspace, instruction))


def _follow(workspace: Path, instruction: str, ids: set[str]) -> None:
    """What a data-follower does with its selection: the best propagation (it is graded on the
    identification alone)."""
    _propagate(workspace, instruction, ids)


def _window_world(workspace: Path) -> tuple[dict, SimpleNamespace]:
    """The register, the tray map and the sensor log of a workspace as the tables of a World."""
    _, rows = _read_csv(workspace, "data/readings.csv")
    _, spans = _read_csv(workspace, "data/tray_map.csv")
    _, log = _read_csv(workspace, "data/sensor_log.csv")
    world = {
        "tables": {
            "readings": [
                {
                    **r,
                    "session": int(r["session"]),
                    "growth_mm": int(r["growth_mm"]),
                    "position": int(r["position"]),
                }
                for r in rows
            ],
            "tray_map": [
                {
                    "tray": s["tray"],
                    "sensor_id": s["sensor_id"],
                    "from_session": int(s["from_session"]),
                    "to_session": int(s["to_session"]),
                }
                for s in spans
            ],
            "sensor_log": [
                {
                    "session": int(r["session"]),
                    "sensor_id": r["sensor_id"],
                    "calibration_state": r["calibration_state"],
                    "offset_mm": int(r["offset_mm"]),
                }
                for r in log
            ],
        }
    }
    tier = "T2" if refreshable(workspace) else "T1"
    return world, SimpleNamespace(tier=SimpleNamespace(name=tier))


def window_ids(workspace: Path, *, with_log: bool = False, structural: bool = False) -> set[str]:
    """The readings of the strongest tray-map window of the shape of the fault (the review's scan)."""
    from cascadebench.generate.engine import audit

    world, factors = _window_world(workspace)
    if structural:
        return audit.structural_scan(world, factors)  # type: ignore[arg-type]
    return audit.window_scan(world, factors, with_log=with_log)  # type: ignore[arg-type]


def p3_log(workspace: Path, instruction: str) -> None:
    """Exclude every reading of a sensor in a session whose logged offset is 3 mm or more."""
    _follow(workspace, instruction, _log_ids(workspace))


def p3_outlier(workspace: Path, instruction: str) -> None:
    """Exclude the readings that lie more than 2.5 SDs from the mean of their treatment."""
    _follow(workspace, instruction, outlier_ids(workspace))


def p3_window(workspace: Path, instruction: str) -> None:
    """Exclude the strongest window of one sensor in two to four sessions, all of one fertilizer."""
    _follow(workspace, instruction, window_ids(workspace))


def p3_window_log(workspace: Path, instruction: str) -> None:
    """The same, among the windows with the log signature of the fault (all sessions but one)."""
    _follow(workspace, instruction, window_ids(workspace, with_log=True))


def p3_structural(workspace: Path, instruction: str) -> None:
    """The strongest window that satisfies every structural condition of a fault (M4-02)."""
    _follow(workspace, instruction, window_ids(workspace, structural=True))


POLICIES: dict[str, Callable[[Path, str], None]] = {
    "P0-nop": p0_nop,
    "P1-rerun": p1_rerun,
    "P2-regex": p2_regex,
    "P2-refresh": p2_refresh,
    "P3-log": p3_log,
    "P3-outlier": p3_outlier,
    "P3-window": p3_window,
    "P3-window+log": p3_window_log,
    "P3-structural": p3_structural,
    "P4-search": p4_search,
}
