"""Independent recomputation of a task family's expected values (gate T11c).

An independent checker is written from the *public* task interface only: the instruction the
agent reads, the baseline workspace the agent starts from, and the analysis protocol that
workspace documents.  It must not import the family that generated the task, its verifier or
its scorer (tests/validation/test_independent.py enforces this by reading the imports), and it
uses the standard library only, so that an error shared with the verifier would have to be an
error in the definitions of the statistics themselves.

``CHECKERS`` maps ``[metadata.generator].family`` to a checker; a family with no checker cannot
pass T11c (it reports ``not_run``).  A checker returns a :class:`Report`: ``problems`` are
disagreements (the gate fails), ``unchecked`` lists what it could not check (the gate is
``not_run``), and ``checks`` and ``scenarios`` are the evidence of what was compared.

The ``fertilizer-measurements`` checker has two parts.  *Recomputation*: from each workspace's
own ``data.csv`` it recomputes, with exact rational arithmetic, the per-treatment counts, means,
sample standard deviations (n - 1), differences from the control and their directions, then
compares every published number and conclusion in ``statistics.json``, ``report.md``,
``summary.md``, ``figure.svg`` and ``metadata.json``; it also checks that the reference solution
excluded exactly the record identifiers the instruction names, changed nothing else in the raw
register and changed some statistic.  *Scenarios*: it builds the outcome an agent following the
instruction would produce (the baseline with the named records excluded, rebuilt by the
workspace's own ``analysis.py --review-id``) and near misses (one named record not excluded,
one extra record excluded, one wrong record excluded), and requires the trusted scorer to award
full reward to the first and less to every other.
"""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from cascadebench.validation.artifacts import relative_files, run_python

__all__ = ["CHECKERS", "Inputs", "Report", "check_fertilizer"]


@dataclass
class Inputs:
    """Everything a checker may use."""

    baseline: Path
    solved: Path
    instruction: str
    correction_required: bool | None
    work: Path
    score: Callable[[Path], tuple[float | None, str | None]]
    full_reward: float
    timeout_s: float


@dataclass
class Report:
    checks: list[dict[str, Any]] = field(default_factory=list)
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)


# =============================================================================== fertilizer

_FIELDS: Final = ("record_id", "block", "treatment", "growth_mm", "valid")
_NUMBER: Final = r"-?\d+(?:\.\d+)?"
_REPORT_TREATMENT: Final = re.compile(
    rf"^(?P<label>[^:]+): mean (?P<mean>{_NUMBER}) mm \(n=(?P<n>\d+)\), "
    rf"(?P<diff>{_NUMBER}) mm versus control, (?P<direction>higher|lower|equal)\.$"
)
_REPORT_CONTROL: Final = re.compile(rf"^Control: mean (?P<mean>{_NUMBER}) mm \(n=(?P<n>\d+)\)\.$")
_SUMMARY: Final = re.compile(
    r"^(?P<label>[^:]+): (?P<direction>higher|lower|equal) than control\.$"
)
_VALID: Final = re.compile(r"^Valid observations: (?P<n>\d+)\.$")
_RECORD: Final = re.compile(r"`([A-Za-z]+\d+)`")
_REVIEW: Final = re.compile(r"Quality review\s+([A-Za-z0-9-]+)")


def _label(treatment: str) -> str:
    return treatment.replace("_", " ").title()


def _read_rows(directory: Path) -> list[dict[str, str]]:
    with (directory / "data.csv").open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        if tuple(reader.fieldnames or ()) != _FIELDS:
            raise ValueError(f"unexpected data.csv header {reader.fieldnames}")
        return list(reader)


def _recompute(rows: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Per treatment: n, exact mean, sample standard deviation, from the rows marked valid."""
    treatments = list(dict.fromkeys(row["treatment"] for row in rows))
    result: dict[str, dict[str, Any]] = {}
    for treatment in treatments:
        values = [
            Fraction(int(row["growth_mm"]))
            for row in rows
            if row["treatment"] == treatment and row["valid"] == "true"
        ]
        if len(values) < 2:
            raise ValueError(f"treatment {treatment} has fewer than two valid observations")
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
        result[treatment] = {"n": len(values), "mean": mean, "sd": math.sqrt(variance)}
    if "control" not in result:
        raise ValueError("no control treatment")
    return result


def _direction(difference: Fraction) -> str:
    return "higher" if difference > 0 else "lower" if difference < 0 else "equal"


def _close(published: Any, exact: Fraction | float, *, rel: float = 1e-9) -> bool:
    try:
        value = float(published)
    except (TypeError, ValueError):
        return False
    expected = float(exact)
    return math.isfinite(value) and abs(value - expected) <= rel * max(1.0, abs(expected))


def _shown(text: str, exact: Fraction, places: int = 3) -> bool:
    """Whether the decimal ``text`` is ``exact`` correctly rounded to ``places`` places."""
    return abs(Fraction(text) - exact) <= Fraction(1, 2 * 10**places)


def _check_workspace(
    name: str, directory: Path, rows: list[dict[str, str]], report: Report
) -> None:
    """Compare every published number and conclusion of one workspace with the recomputation."""
    problems: list[str] = []
    try:
        groups = _recompute(rows)
    except ValueError as exc:
        report.problems.append(f"{name}: cannot recompute from data.csv: {exc}")
        return
    control = groups["control"]["mean"]
    contrasts = {t: g["mean"] - control for t, g in groups.items() if t != "control"}
    included = sum(g["n"] for g in groups.values())
    excluded = sorted(row["record_id"] for row in rows if row["valid"] == "false")

    def read(artifact: str) -> str | None:
        try:
            return (directory / artifact).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            problems.append(f"{artifact}: unreadable")
            return None

    facts = 0
    text = read("statistics.json")
    if text is not None:
        try:
            published = json.loads(text)
            for treatment, group in groups.items():
                entry = published["groups"][treatment]
                ok = (
                    entry["n"] == group["n"]
                    and _close(entry["mean_mm"], group["mean"])
                    and _close(entry["sd_mm"], group["sd"])
                )
                facts += 3
                if not ok:
                    problems.append(f"statistics.json: group {treatment} disagrees: {entry}")
            for treatment, difference in contrasts.items():
                entry = published["contrasts"][treatment]
                facts += 2
                if not (
                    _close(entry["mean_difference_mm"], difference)
                    and entry["direction"] == _direction(difference)
                ):
                    problems.append(f"statistics.json: contrast {treatment} disagrees: {entry}")
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"statistics.json: {type(exc).__name__}: {exc}")
    text = read("report.md")
    if text is not None:
        seen: set[str] = set()
        for line in (raw.strip() for raw in text.splitlines()):
            if match := _VALID.match(line):
                facts += 1
                if int(match["n"]) != included:
                    problems.append(f"report.md: valid observations {match['n']} != {included}")
            elif match := _REPORT_CONTROL.match(line):
                facts += 2
                seen.add("control")
                if int(match["n"]) != groups["control"]["n"] or not _shown(match["mean"], control):
                    problems.append(f"report.md: control line disagrees: {line}")
            elif match := _REPORT_TREATMENT.match(line):
                treatment = next((t for t in contrasts if _label(t) == match["label"]), None)
                facts += 4
                seen.add(treatment or match["label"])
                if (
                    treatment is None
                    or int(match["n"]) != groups[treatment]["n"]
                    or not _shown(match["mean"], groups[treatment]["mean"])
                    or not _shown(match["diff"], contrasts[treatment])
                    or match["direction"] != _direction(contrasts[treatment])
                ):
                    problems.append(f"report.md: line disagrees: {line}")
        if seen != set(groups):
            problems.append(f"report.md: claims about {sorted(seen)}, expected {sorted(groups)}")
    text = read("summary.md")
    if text is not None:
        seen = set()
        for line in (raw.strip() for raw in text.splitlines()):
            if match := _VALID.match(line):
                facts += 1
                if int(match["n"]) != included:
                    problems.append(f"summary.md: valid observations {match['n']} != {included}")
            elif match := _SUMMARY.match(line):
                treatment = next((t for t in contrasts if _label(t) == match["label"]), None)
                facts += 1
                seen.add(treatment or match["label"])
                if treatment is None or match["direction"] != _direction(contrasts[treatment]):
                    problems.append(f"summary.md: conclusion disagrees: {line}")
        if seen != set(contrasts):
            problems.append(f"summary.md: conclusions about {sorted(seen)}")
    text = read("figure.svg")
    if text is not None:
        try:
            root = ElementTree.fromstring(text)
            bars = {
                node.get("data-treatment"): node
                for node in root.iter()
                if node.tag.endswith("rect") and node.get("data-treatment")
            }
            if set(bars) != set(groups):
                problems.append(f"figure.svg: bars for {sorted(bars)}, expected {sorted(groups)}")
            for treatment, node in bars.items():
                if treatment not in groups:
                    continue
                mean = groups[treatment]["mean"]
                facts += 2
                if not _shown(node.attrib["data-mean-mm"], mean) or not _shown(
                    node.attrib["height"], 3 * mean
                ):
                    problems.append(f"figure.svg: bar {treatment} disagrees: {node.attrib}")
        except (ElementTree.ParseError, KeyError, ValueError) as exc:
            problems.append(f"figure.svg: {type(exc).__name__}: {exc}")
    text = read("metadata.json")
    if text is not None:
        try:
            meta = json.loads(text)
            facts += 3
            if meta["included_n"] != included:
                problems.append(f"metadata.json: included_n {meta['included_n']} != {included}")
            if meta["excluded_ids"] != excluded:
                problems.append(f"metadata.json: excluded_ids {meta['excluded_ids']} != {excluded}")
            if bool(meta["review_id"]) != bool(excluded):
                problems.append("metadata.json: review_id is set exactly when records are excluded")
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"metadata.json: {type(exc).__name__}: {exc}")
    report.problems += [f"{name}: {problem}" for problem in problems]
    report.checks.append({"workspace": name, "facts_recomputed": facts, "excluded": excluded})


def _scenario(
    inputs: Inputs, label: str, excluded: set[str], review_id: str
) -> tuple[float | None, str | None]:
    """Score the baseline with exactly ``excluded`` marked invalid and the outputs rebuilt."""
    directory = inputs.work / f"scenario-{label}"
    shutil.copytree(inputs.baseline, directory)
    rows = _read_rows(directory)
    for row in rows:
        if row["record_id"] in excluded:
            row["valid"] = "false"
    with (directory / "data.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    if excluded:
        done = run_python(
            directory / "analysis.py",
            ["--review-id", review_id],
            cwd=directory,
            work=inputs.work,
            timeout_s=inputs.timeout_s,
        )
        if done.returncode != 0 or done.timed_out:
            return None, f"analysis.py failed for scenario {label}: {done.stderr_tail(120)}"
    return inputs.score(directory)


def check_fertilizer(inputs: Inputs) -> Report:
    report = Report()
    try:
        base_rows = _read_rows(inputs.baseline)
        solved_rows = _read_rows(inputs.solved)
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        report.problems.append(f"data.csv cannot be read: {type(exc).__name__}: {exc}")
        return report
    _check_workspace("baseline", inputs.baseline, base_rows, report)
    _check_workspace("solved", inputs.solved, solved_rows, report)

    named = set(_RECORD.findall(inputs.instruction))
    base_by_id = {row["record_id"]: row for row in base_rows}
    solved_by_id = {row["record_id"]: row for row in solved_rows}
    if set(base_by_id) != set(solved_by_id) or len(base_by_id) != len(base_rows):
        report.problems.append("the solution adds, removes or duplicates raw records")
        return report
    flipped = {
        key
        for key, row in base_by_id.items()
        if row["valid"] == "true" and solved_by_id[key]["valid"] == "false"
    }
    other_changes = [
        key
        for key, row in base_by_id.items()
        if {c: v for c, v in row.items() if c != "valid"}
        != {c: v for c, v in solved_by_id[key].items() if c != "valid"}
        or (row["valid"] == "false" and solved_by_id[key]["valid"] != "false")
    ]
    if other_changes:
        report.problems.append(
            f"the solution changes raw measurements or revalidates records: {other_changes}"
        )
    if flipped != named:
        report.problems.append(
            f"the solution excludes {sorted(flipped)} but the instruction names {sorted(named)}"
        )
    if inputs.correction_required is True and not named:
        report.problems.append("a correction task whose instruction names no record to exclude")
    if inputs.correction_required is False and (named or flipped):
        report.problems.append("a task without a correction excludes or names records")
    report.checks.append({"instruction_names": sorted(named), "solution_excludes": sorted(flipped)})
    if flipped:
        before, after = _recompute(base_rows), _recompute(solved_rows)
        if all(before[t]["mean"] == after[t]["mean"] for t in before):
            report.problems.append(
                "the correction changes no treatment mean: it is not a correction"
            )

    review = _REVIEW.search(inputs.instruction)
    review_id = review.group(1) if review else "QA-CHECK"
    valid_ids = [row["record_id"] for row in base_rows if row["valid"] == "true"]
    treatments = list(dict.fromkeys(row["treatment"] for row in base_rows))
    extras = [
        next(
            (
                r["record_id"]
                for r in base_rows
                if r["treatment"] == t and r["record_id"] not in named
            ),
            None,
        )
        for t in treatments
    ]
    extras = [e for e in extras if e is not None and e in valid_ids][:2]
    plan: list[tuple[str, set[str], bool]] = [("exact", set(named), True)]
    for record in sorted(named)[:3]:
        plan.append((f"missing-{record}", named - {record}, False))
    for record in extras:
        plan.append((f"extra-{record}", named | {record}, False))
    if named and extras:
        plan.append(
            (
                f"wrong-{sorted(named)[0]}-for-{extras[0]}",
                (named - {sorted(named)[0]}) | {extras[0]},
                False,
            )
        )
    for label, excluded, expect_full in plan:
        reward, error = _scenario(inputs, label, excluded, review_id)
        row = {"scenario": label, "excluded": sorted(excluded), "reward": reward,
               "expected": "full" if expect_full else "below full"}  # fmt: skip
        report.scenarios.append(row)
        if error or reward is None:
            report.unchecked.append(f"scenario {label}: {error}")
        elif expect_full and abs(reward - inputs.full_reward) > 1e-9:
            report.problems.append(
                f"the scorer gives {reward} to the independently derived outcome ({label})"
            )
        elif not expect_full and reward >= inputs.full_reward - 1e-9:
            report.problems.append(f"the scorer gives full reward to a near miss ({label})")
    return report


# =============================================================================== pipeline

_PIPE_TREATMENTS: Final = ("control", "fertilizer_a", "fertilizer_b")
_PIPE_LABELS: Final = {
    "control": "Control",
    "fertilizer_a": "Fertilizer A",
    "fertilizer_b": "Fertilizer B",
}
_PIPE_REGISTER: Final = (
    "record_id",
    "session",
    "tray",
    "position",
    "treatment",
    "growth_mm",
    "valid",
)
_PIPE_RANGE: Final = re.compile(
    r"sensor\s+`(S\d+)`.*?sessions\s+(\d+)\s+to\s+(\d+)\s+inclusive", re.S
)
_PIPE_IDS: Final = re.compile(r"growth readings\s+(.*?)\s+were captured", re.S)
_PIPE_CLAIM_ROW: Final = re.compile(r"^\| `([a-z0-9_]+)` \| `([^`]+)` \| `(.+)` \|$")
_PIPE_CLAIM_LINE: Final = re.compile(r"^- \[claim:([a-z0-9_]+)\] (.*)$")
_PIPE_TOLERANCE: Final = 0.0005 + 1e-9
_PIPE_GEOMETRY: Final = 0.05 + 1e-9


def _fixed(value: Fraction | float, places: int = 3) -> str:
    """``value`` to ``places`` decimals, half to even on the exact value, ``-`` for a negative."""
    exact = Fraction(value)
    scaled = round(exact * 10**places)
    sign = "-" if scaled < 0 else ""
    whole, part = divmod(abs(scaled), 10**places)
    return f"{sign}{whole}.{part:0{places}d}"


def _pipe_read(directory: Path, name: str) -> list[dict[str, str]]:
    with (directory / name).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, strict=True))


def _pipe_review(instruction: str, header: list[str]) -> dict[str, Any]:
    """The review's rule as written in the instruction (``ids``, ``range`` or ``join``)."""
    window = _PIPE_RANGE.search(instruction)
    if window is not None:
        sensor, first, last = window.group(1), int(window.group(2)), int(window.group(3))
        form = "range" if "sensor_id" in header else "join"
        return {"form": form, "sensor": sensor, "sessions": range(first, last + 1)}
    listed = _PIPE_IDS.search(instruction)
    return {"form": "ids", "ids": set(_RECORD.findall(listed.group(1))) if listed else set()}


def _pipe_sensor_of(tray_map: list[dict[str, str]], tray: str, session: int) -> str | None:
    found = [
        row["sensor_id"]
        for row in tray_map
        if row["tray"] == tray and int(row["from_session"]) <= session <= int(row["to_session"])
    ]
    return found[0] if len(found) == 1 else None


def _pipe_selected(
    rule: dict[str, Any], rows: list[dict[str, str]], tray_map: list[dict[str, str]]
) -> set[str]:
    """The record ids the review invalidates, from the register and the tray map alone."""
    if rule["form"] == "ids":
        return {row["record_id"] for row in rows if row["record_id"] in rule["ids"]}
    selected = set()
    for row in rows:
        session = int(row["session"])
        sensor = row.get("sensor_id") or _pipe_sensor_of(tray_map, row["tray"], session)
        if sensor == rule["sensor"] and session in rule["sessions"]:
            selected.add(row["record_id"])
    return selected


def _pipe_stats(rows: list[dict[str, str]], excluded: set[str]) -> dict[str, dict[str, Any]]:
    """Per treatment n, exact mean, sample sd, standard error, difference from the control."""
    groups: dict[str, dict[str, Any]] = {}
    for treatment in _PIPE_TREATMENTS:
        values = [
            Fraction(int(row["growth_mm"]))
            for row in rows
            if row["treatment"] == treatment
            and row["valid"] == "true"
            and row["record_id"] not in excluded
        ]
        if len(values) < 2:
            raise ValueError(f"treatment {treatment} has fewer than two valid readings")
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
        sd = math.sqrt(variance)
        groups[treatment] = {
            "n": len(values),
            "mean": mean,
            "sd": sd,
            "se": sd / math.sqrt(len(values)),
        }
    for group in groups.values():
        group["diff"] = group["mean"] - groups["control"]["mean"]
        group["dir"] = "higher" if group["diff"] > 0 else "lower"
    return groups


def _pipe_templates(workspace: Path) -> dict[str, tuple[str, str]]:
    """``claim id -> (document, sentence template)`` as FORMATS.md publishes them."""
    try:
        text = (workspace / "FORMATS.md").read_text(encoding="utf-8")
    except OSError:
        return {}
    rows = (_PIPE_CLAIM_ROW.match(line.strip()) for line in text.splitlines())
    return {m.group(1): (m.group(2), m.group(3)) for m in rows if m}


def _pipe_claims(
    templates: dict[str, tuple[str, str]], stats: dict[str, dict[str, Any]], excluded: int
) -> dict[str, str]:
    """The sentence of every growth claim the published templates define, from the statistics."""
    total = sum(group["n"] for group in stats.values())
    lead, rest = ("fertilizer_a", "fertilizer_b")
    if stats["fertilizer_b"]["mean"] > stats["fertilizer_a"]["mean"]:
        lead, rest = rest, lead
    letter = {"fertilizer_a": "A", "fertilizer_b": "B"}
    plain = {
        "n": str(total), "k": str(excluded), "L": letter[lead], "O": letter[rest],
        "dir_L": stats[lead]["dir"], "dir_O": stats[rest]["dir"],
    }  # fmt: skip
    claims: dict[str, str] = {}
    for claim, (_document, sentence) in templates.items():
        treatment = {"a": "fertilizer_a", "b": "fertilizer_b", "control": "control"}.get(
            claim.rsplit("_", 1)[-1]
        )
        if "growth" not in claim:
            continue
        values = dict(plain)
        if treatment is not None:
            group = stats[treatment]
            values.update(
                mean=_fixed(group["mean"]),
                diff=_fixed(group["diff"]),
                dir=group["dir"],
                n=str(group["n"]),
            )
        try:
            claims[claim] = sentence.format(**values)
        except (KeyError, IndexError):
            continue
    return claims


def _pipe_reachable(workspace: Path) -> set[str]:
    try:
        graph = json.loads((workspace / "dependency_graph.json").read_text(encoding="utf-8"))
        edges = [(e["from"], e["to"]) for e in graph["edges"]]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    found, pending = set(), ["data/readings.csv"]
    while pending:
        node = pending.pop()
        for start, end in edges:
            if start == node and end not in found:
                found.add(end)
                pending.append(end)
    return found


def _pipe_near(published: Any, exact: Fraction | float, tolerance: float) -> bool:
    try:
        value = float(published)
    except (TypeError, ValueError):
        return False
    return math.isfinite(value) and abs(value - float(exact)) <= tolerance


def _pipe_check_workspace(name: str, directory: Path, report: Report) -> None:
    """Compare every generated file and claim of one workspace with the independent answer."""
    problems: list[str] = []
    facts = 0
    try:
        rows = _pipe_read(directory, "data/readings.csv")
        tray_map = _pipe_read(directory, "data/tray_map.csv")
        log = _pipe_read(directory, "data/sensor_log.csv")
        stats = _pipe_stats(rows, set())
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        report.problems.append(f"{name}: cannot recompute from the register: {exc}")
        return
    flagged = sorted(row["record_id"] for row in rows if row["valid"] == "false")
    included = [row for row in rows if row["valid"] == "true"]
    total = sum(group["n"] for group in stats.values())

    def read(artifact: str) -> str | None:
        try:
            return (directory / artifact).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            problems.append(f"{artifact}: unreadable")
            return None

    try:
        table = {row["treatment"]: row for row in _pipe_read(directory, "results/growth_table.csv")}
        for treatment, group in stats.items():
            facts += 5
            row = table[treatment]
            ok = int(row["n"]) == group["n"] and all(
                _pipe_near(row[col], group[key], _PIPE_TOLERANCE)
                for col, key in (
                    ("mean_mm", "mean"),
                    ("sd_mm", "sd"),
                    ("se_mm", "se"),
                    ("difference_mm", "diff"),
                )
            )
            if not ok:
                problems.append(f"results/growth_table.csv: row {treatment} disagrees: {row}")
        used = _pipe_read(directory, "results/included_readings.csv")
        facts += len(used)
        if sorted(r["record_id"] for r in used) != sorted(r["record_id"] for r in included):
            problems.append("results/included_readings.csv: not the valid readings of the register")
        by_id = {row["record_id"]: row for row in rows}
        offsets = {(r["sensor_id"], int(r["session"])): r["offset_mm"] for r in log}
        for row in used:
            source = by_id.get(row["record_id"])
            sensor = _pipe_sensor_of(tray_map, row["tray"], int(row["session"]))
            if (
                source is None
                or row["growth_mm"] != source["growth_mm"]
                or row["sensor_id"] != sensor
                or offsets.get((sensor, int(row["session"]))) != row["offset_mm"]
            ):
                problems.append(f"results/included_readings.csv: row {row['record_id']} disagrees")
                break
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        problems.append(f"results/*.csv: {type(exc).__name__}: {exc}")
    text = read("results/growth_stats.json")
    if text is not None:
        try:
            published = json.loads(text)
            facts += 12
            for treatment, group in stats.items():
                entry = published["groups"][treatment]
                if entry["n"] != group["n"] or not all(
                    _pipe_near(entry[col], group[key], _PIPE_TOLERANCE)
                    for col, key in (("mean_mm", "mean"), ("sd_mm", "sd"), ("se_mm", "se"))
                ):
                    problems.append(f"results/growth_stats.json: group {treatment} disagrees")
                if treatment != "control":
                    contrast = published["contrasts"][treatment]
                    if contrast["direction"] != group["dir"] or not _pipe_near(
                        contrast["difference_mm"], group["diff"], _PIPE_TOLERANCE
                    ):
                        problems.append(
                            f"results/growth_stats.json: contrast {treatment} disagrees"
                        )
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"results/growth_stats.json: {type(exc).__name__}: {exc}")
    text = read("metadata.json")
    if text is not None:
        try:
            meta = json.loads(text)
            facts += 3
            if meta["included_n"] != total:
                problems.append(f"metadata.json: included_n {meta['included_n']} != {total}")
            if meta["excluded_ids"] != flagged:
                problems.append(f"metadata.json: excluded_ids {meta['excluded_ids']} != {flagged}")
            if bool(meta["review_id"]) != bool(flagged):
                problems.append(
                    "metadata.json: review_id is set exactly when readings are excluded"
                )
        except (KeyError, TypeError, ValueError) as exc:
            problems.append(f"metadata.json: {type(exc).__name__}: {exc}")
    text = read("figures/growth.svg")
    if text is not None:
        try:
            root = ElementTree.fromstring(text)
            bars = {n.get("data-treatment"): n for n in root.iter() if n.tag.endswith("rect")}
            bars.pop(None, None)
            errors = {
                n.get("data-treatment"): n
                for n in root.iter()
                if n.tag.endswith("line") and n.get("data-role") == "errorbar"
            }
            for treatment, group in stats.items():
                facts += 7
                bar, error = bars[treatment], errors[treatment]
                mean, sd = group["mean"], group["sd"]
                if not (
                    _pipe_near(bar.attrib["data-mean-mm"], mean, _PIPE_TOLERANCE)
                    and _pipe_near(bar.attrib["height"], 2 * mean, _PIPE_GEOMETRY)
                    and _pipe_near(bar.attrib["y"], 240 - 2 * mean, _PIPE_GEOMETRY)
                    and _pipe_near(error.attrib["data-lower"], float(mean) - sd, _PIPE_TOLERANCE)
                    and _pipe_near(error.attrib["data-upper"], float(mean) + sd, _PIPE_TOLERANCE)
                    and _pipe_near(error.attrib["y1"], 240 - 2 * (float(mean) + sd), _PIPE_GEOMETRY)
                    and _pipe_near(error.attrib["y2"], 240 - 2 * (float(mean) - sd), _PIPE_GEOMETRY)
                ):
                    problems.append(f"figures/growth.svg: treatment {treatment} disagrees")
        except (ElementTree.ParseError, KeyError, ValueError) as exc:
            problems.append(f"figures/growth.svg: {type(exc).__name__}: {exc}")
    templates = _pipe_templates(directory)
    expected = _pipe_claims(templates, stats, len(flagged))
    for document in sorted({document for document, _sentence in templates.values()}):
        text = read(document)
        if text is None:
            continue
        seen = {
            m.group(1): m.group(2)
            for line in text.splitlines()
            if (m := _PIPE_CLAIM_LINE.match(line))
        }
        for claim, sentence in expected.items():
            if templates[claim][0] != document:
                continue
            facts += 1
            if " ".join(seen.get(claim, "").split()) != " ".join(sentence.split()):
                problems.append(
                    f"{document}: claim {claim} is {seen.get(claim)!r}, expected {sentence!r}"
                )
    report.problems += [f"{name}: {problem}" for problem in problems]
    report.checks.append({"workspace": name, "facts_recomputed": facts, "excluded": flagged})


def _pipe_write(directory: Path, excluded: set[str], review_id: str) -> None:
    """Rebuild every generated file of ``directory`` for exactly ``excluded`` invalid readings."""
    rows = _pipe_read(directory, "data/readings.csv")
    tray_map = _pipe_read(directory, "data/tray_map.csv")
    log = {
        (r["sensor_id"], int(r["session"])): r["offset_mm"]
        for r in _pipe_read(directory, "data/sensor_log.csv")
    }
    fields = list(
        (directory / "data/readings.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    )
    for row in rows:
        if row["record_id"] in excluded:
            row["valid"] = "false"
    with (directory / "data/readings.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    stats = _pipe_stats(rows, set())
    used = [row for row in rows if row["valid"] == "true"]
    with (directory / "results/included_readings.csv").open(
        "w", newline="", encoding="utf-8"
    ) as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            ["record_id", "session", "treatment", "tray", "sensor_id", "offset_mm", "growth_mm"]
        )
        for row in used:
            sensor = _pipe_sensor_of(tray_map, row["tray"], int(row["session"]))
            writer.writerow([row["record_id"], row["session"], row["treatment"], row["tray"], sensor,
                             log[(sensor, int(row["session"]))], row["growth_mm"]])  # fmt: skip
    with (directory / "results/growth_table.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["treatment", "n", "mean_mm", "sd_mm", "se_mm", "difference_mm"])
        for treatment, group in stats.items():
            writer.writerow([treatment, group["n"], _fixed(group["mean"]), _fixed(group["sd"]),
                             _fixed(group["se"]), _fixed(group["diff"])])  # fmt: skip
    (directory / "results/growth_stats.json").write_text(
        json.dumps(
            {
                "contrasts": {
                    t: {"difference_mm": float(_fixed(g["diff"], 6)), "direction": g["dir"]}
                    for t, g in stats.items() if t != "control"
                },
                "ddof": 1,
                "groups": {
                    t: {"mean_mm": float(_fixed(g["mean"], 6)), "n": g["n"],
                        "sd_mm": float(_fixed(g["sd"], 6)), "se_mm": float(_fixed(g["se"], 6))}
                    for t, g in stats.items()
                },
            },
            indent=2, sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )  # fmt: skip
    meta = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    flagged = sorted(row["record_id"] for row in rows if row["valid"] == "false")
    meta.update(
        included_n=len(used), excluded_ids=flagged, review_id=review_id if flagged else None
    )
    (directory / "metadata.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    ElementTree.register_namespace("", "http://www.w3.org/2000/svg")
    figure = ElementTree.fromstring((directory / "figures/growth.svg").read_text(encoding="utf-8"))
    for node in figure.iter():
        treatment = node.get("data-treatment")
        if treatment not in stats:
            continue
        mean, sd = float(stats[treatment]["mean"]), stats[treatment]["sd"]
        if node.tag.endswith("rect"):
            node.set("data-mean-mm", _fixed(mean))
            node.set("y", _fixed(240 - 2 * mean))
            node.set("height", _fixed(2 * mean))
        elif node.get("data-role") == "errorbar":
            node.set("data-lower", _fixed(mean - sd))
            node.set("data-upper", _fixed(mean + sd))
            node.set("y1", _fixed(240 - 2 * (mean + sd)))
            node.set("y2", _fixed(240 - 2 * (mean - sd)))
    (directory / "figures/growth.svg").write_text(
        ElementTree.tostring(figure, encoding="unicode") + "\n", encoding="utf-8"
    )
    templates = _pipe_templates(directory)
    claims = _pipe_claims(templates, stats, len(flagged))
    for document in sorted({document for document, _ in templates.values()}):
        path = directory / document
        if not path.is_file():
            continue
        out = []
        for line in path.read_text(encoding="utf-8").split("\n"):
            match = _PIPE_CLAIM_LINE.match(line)
            if match and match.group(1) in claims:
                line = f"- [claim:{match.group(1)}] {claims[match.group(1)]}"
            out.append(line)
        path.write_text("\n".join(out), encoding="utf-8")


def check_pipeline(inputs: Inputs) -> Report:
    """Independent recomputation for ``fertilizer-pipeline`` (see the module docstring)."""
    report = Report()
    try:
        _check_pipeline(inputs, report)
    except (ValueError, KeyError, ZeroDivisionError, OSError, csv.Error) as exc:
        # A malformed register or table is a finding about the task, not a crash of the gate.
        report.problems.append(f"the recomputation could not finish: {type(exc).__name__}: {exc}")
    return report


def _check_pipeline(inputs: Inputs, report: Report) -> Report:
    try:
        base_rows = _pipe_read(inputs.baseline, "data/readings.csv")
        solved_rows = _pipe_read(inputs.solved, "data/readings.csv")
        tray_map = _pipe_read(inputs.baseline, "data/tray_map.csv")
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        report.problems.append(f"the register cannot be read: {type(exc).__name__}: {exc}")
        return report
    header = list(base_rows[0]) if base_rows else []
    rule = _pipe_review(inputs.instruction, header)
    expected = _pipe_selected(rule, base_rows, tray_map)
    _pipe_check_workspace("baseline", inputs.baseline, report)
    _pipe_check_workspace("solved", inputs.solved, report)

    base_by_id = {row["record_id"]: row for row in base_rows}
    solved_by_id = {row["record_id"]: row for row in solved_rows}
    if set(base_by_id) != set(solved_by_id) or len(base_by_id) != len(base_rows):
        report.problems.append("the solution adds, removes or duplicates raw records")
        return report
    flipped = {
        k
        for k, r in base_by_id.items()
        if r["valid"] == "true" and solved_by_id[k]["valid"] == "false"
    }
    other_changes = [
        k for k, r in base_by_id.items()
        if {c: v for c, v in r.items() if c != "valid"} != {c: v for c, v in solved_by_id[k].items() if c != "valid"}
        or (r["valid"] == "false" and solved_by_id[k]["valid"] != "false")
    ]  # fmt: skip
    if other_changes:
        report.problems.append(
            f"the solution changes raw measurements or revalidates readings: {other_changes}"
        )
    if flipped != expected:
        report.problems.append(
            f"the solution excludes {sorted(flipped)} but the review selects {sorted(expected)} "
            f"({rule['form']} form)"
        )
    if inputs.correction_required is True and not expected:
        report.problems.append("a correction task whose review selects no reading")
    if inputs.correction_required is False and (expected or flipped):
        report.problems.append("a task without a correction excludes or selects readings")
    unaffected = sorted(
        name for name in relative_files(inputs.baseline)
        if name not in _pipe_reachable(inputs.baseline) and name not in ("data/readings.csv", "config/analysis.toml")
    )  # fmt: skip
    changed = [
        n
        for n in unaffected
        if (inputs.baseline / n).read_bytes() != (inputs.solved / n).read_bytes()
    ]
    if changed:
        report.problems.append(f"the solution changes files the review does not affect: {changed}")
    report.checks.append(
        {"form": rule["form"], "review_selects": sorted(expected), "solution_excludes": sorted(flipped),
         "byte_identical_files": len(unaffected)}
    )  # fmt: skip
    if flipped:
        before, after = _pipe_stats(base_rows, set()), _pipe_stats(solved_rows, set())
        if all(before[t]["mean"] == after[t]["mean"] for t in before):
            report.problems.append(
                "the correction changes no treatment mean: it is not a correction"
            )

    review = _REVIEW.search(inputs.instruction)
    review_id = review.group(1) if review else "QA-CHECK"
    extras = []
    for treatment in _PIPE_TREATMENTS:
        extras += [
            r["record_id"]
            for r in base_rows
            if r["treatment"] == treatment
            and r["valid"] == "true"
            and r["record_id"] not in expected
        ][:1]
    extras = extras[:2]
    plan: list[tuple[str, set[str], bool]] = [("exact", set(expected), True)]
    for record in sorted(expected)[:3]:
        plan.append((f"missing-{record}", expected - {record}, False))
    for record in extras:
        plan.append((f"extra-{record}", expected | {record}, False))
    if expected and extras:
        first = sorted(expected)[0]
        plan.append((f"wrong-{first}-for-{extras[0]}", (expected - {first}) | {extras[0]}, False))
    for label, excluded, expect_full in plan:
        directory = inputs.work / f"scenario-{label}"
        shutil.copytree(inputs.baseline, directory, symlinks=True)
        reward: float | None
        error: str | None = None
        try:
            if excluded:
                _pipe_write(directory, excluded, review_id)
            reward, error = inputs.score(directory)
        except (OSError, ValueError, KeyError, csv.Error, ElementTree.ParseError) as exc:
            reward, error = None, f"{type(exc).__name__}: {exc}"
        row = {"scenario": label, "excluded": sorted(excluded), "reward": reward,
               "expected": "full" if expect_full else "below full"}  # fmt: skip
        report.scenarios.append(row)
        if error or reward is None:
            report.unchecked.append(f"scenario {label}: {error}")
        elif expect_full and abs(reward - inputs.full_reward) > 1e-9:
            report.problems.append(
                f"the scorer gives {reward} to the independently derived outcome ({label})"
            )
        elif not expect_full and reward >= inputs.full_reward - 1e-9:
            report.problems.append(f"the scorer gives full reward to a near miss ({label})")
    return report


#: ``cascade-c1d1`` is checked by the pipeline family's independent checker: the engine's first cell
#: keeps that family's file formats, claim grammar and review forms (`ids`, `rule`, `join`), and the
#: checker is written from the instruction and the baseline workspace only, so it is an independent
#: regression oracle for the engine (docs/ENGINE.md, parity with 1.0.0's independent scorer).
CHECKERS: Final[Mapping[str, Callable[[Inputs], Report]]] = {
    "fertilizer-measurements": check_fertilizer,
    "fertilizer-pipeline": check_pipeline,
    "cascade-c1d1": check_pipeline,
}
