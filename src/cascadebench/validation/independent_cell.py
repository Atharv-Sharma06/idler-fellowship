"""Independent ground truth for cascade-c1d1 at T1 and T2.

The review, register, tray map and public protocol define the growth results. The
pipeline recomputation supplies the shared statistics and main artifacts. Beyond
the published graph, the baseline's claim templates, CSV headers and README keys
identify results that must also change. The checker builds these results itself
and asks the scorer to distinguish the completed correction from partial updates.

This is a checker for the cell's published result formats. It cannot discover
dependencies in arbitrary prose or opaque files without recognized result fields.
The cache is scratch space. The checker probes its observable effect on outputs
by rerunning the documented growth script.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import tomllib
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from string import Formatter
from typing import Any

from cascadebench.validation import independent as pipeline
from cascadebench.validation.artifacts import relative_files, run_python

_REGISTER = "data/readings.csv"
_CONFIG = "config/analysis.toml"
_EXPORT_FIELDS = {"treatment", "n", "mean_mm", "sd_mm"}
_EXPORT_STATS = {"n": "n", "mean_mm": "mean", "sd_mm": "sd"}
_README_RESULT = re.compile(r"^(n_valid|mean_(?:control|fertilizer_[ab])_mm):[ \t]*(.*)$")
_NUMBER = r"[+-]?(?:[0-9]*\.[0-9]+|[0-9]+)"
_TOLERANCE = 0.0005 + 1e-12
_Stats = dict[str, dict[str, Any]]
_Number = int | float | Fraction
_Targets = dict[str, tuple[str, dict[str, _Number]]]


@dataclass(frozen=True)
class _Dependent:
    path: str
    kind: str
    claims: dict[str, str] = field(default_factory=dict)


def _discover(baseline: Path, files: set[str], downstream: set[str]) -> list[_Dependent]:
    """Find structured growth results outside the graph using only the baseline."""
    claims: dict[str, dict[str, str]] = {}
    for claim, (document, sentence) in pipeline._pipe_templates(baseline).items():
        if claim.startswith("methods_"):
            claims.setdefault(document, {})[claim] = sentence
    dependents = []
    for path in sorted(files - downstream):
        if path in claims:
            dependents.append(_Dependent(path, "methods", claims[path]))
        elif path == "README.md" and any(
            _README_RESULT.fullmatch(line)
            for line in (baseline / path).read_text(encoding="utf-8").splitlines()
        ):
            dependents.append(_Dependent(path, "readme"))
        elif path.endswith(".csv"):
            with (baseline / path).open(newline="", encoding="utf-8") as stream:
                header = next(csv.reader(stream), [])
            if set(header) == _EXPORT_FIELDS:
                dependents.append(_Dependent(path, "export"))
    return dependents


def _shown(text: str, value: _Number, *, unsigned: bool = False) -> bool:
    if isinstance(value, int):
        integer = r"[0-9]+" if unsigned else r"[+-]?[0-9]+"
        return bool(re.fullmatch(integer, text)) and int(text) == value
    return bool(re.fullmatch(_NUMBER, text)) and pipeline._pipe_near(text, value, _TOLERANCE)


def _matches(text: str, template: str, values: dict[str, _Number]) -> bool:
    """Match the public sentence grammar and compare its numeric slots by value."""
    pattern, expected = [], []
    for literal, slot, _, _ in Formatter().parse(template):
        pattern.append(r"[ \t]+".join(re.escape(part) for part in literal.split(" ")))
        if slot is not None:
            pattern.append(f"({_NUMBER})")
            expected.append(values[slot])
    match = re.fullmatch("".join(pattern), text.rstrip(" \t"))
    return match is not None and all(
        _shown(value, target, unsigned=True)
        for value, target in zip(match.groups(), expected, strict=True)
    )


def _text_targets(dependent: _Dependent, stats: _Stats) -> tuple[re.Pattern[str], _Targets]:
    total = sum(group["n"] for group in stats.values())
    if dependent.kind == "readme":
        targets = {f"mean_{t}_mm": ("{value}", {"value": g["mean"]}) for t, g in stats.items()}
        targets["n_valid"] = ("{value}", {"value": total})
        return _README_RESULT, targets
    by_suffix = {"a": "fertilizer_a", "b": "fertilizer_b"}
    targets = {}
    for claim, template in dependent.claims.items():
        values = {"n": total}
        if treatment := by_suffix.get(claim.rsplit("_", 1)[-1]):
            values["sd"] = stats[treatment]["sd"]
        targets[claim] = (template, values)
    return pipeline._PIPE_CLAIM_LINE, targets


def _exports(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        return reader.fieldnames or [], list(reader)


def _text_results(path: Path, pattern: re.Pattern[str]) -> tuple[list[re.Match[str]], list[str]]:
    """Read structured lines, retaining the other lines verbatim for R13."""
    matches, prose = [], []
    with path.open(encoding="utf-8", newline="") as stream:
        for line in stream:
            if match := pattern.fullmatch(line.rstrip("\r\n")):
                matches.append(match)
            else:
                prose.append(line)
    return matches, prose


def _check_dependent(
    dependent: _Dependent, directory: Path, baseline: Path, stats: _Stats
) -> list[str]:
    path, original = directory / dependent.path, baseline / dependent.path
    if dependent.kind == "export":
        header, rows = _exports(path)
        original_header, _ = _exports(original)
        groups = [row["treatment"] for row in rows]
        if (
            header != original_header
            or sorted(groups) != sorted(stats)
            or any(set(row) != _EXPORT_FIELDS or None in row.values() for row in rows)
        ):
            return ["header or treatment rows disagree"]
        return [
            f"{row['treatment']}.{column} disagrees"
            for row in rows
            for column, key in _EXPORT_STATS.items()
            if not _shown(row[column], stats[row["treatment"]][key])
        ]
    pattern, targets = _text_targets(dependent, stats)
    matches, prose = _text_results(path, pattern)
    problems = []
    if prose != _text_results(original, pattern)[1]:
        problems.append("non-result lines changed")
    if sorted(match[1] for match in matches) != sorted(targets):
        return [*problems, "result keys or claim identifiers disagree"]
    for match in matches:
        template, values = targets[match[1]]
        if not _matches(match[2], template, values):
            problems.append(f"{match[1]} disagrees with the growth results")
    return problems


def _rewrite_dependent(dependent: _Dependent, directory: Path, stats: _Stats) -> None:
    path = directory / dependent.path
    if dependent.kind == "export":
        header, rows = _exports(path)
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                group = stats[row["treatment"]]
                row.update(n=str(group["n"]), mean_mm=pipeline._fixed(group["mean"]),
                           sd_mm=pipeline._fixed(group["sd"]))  # fmt: skip
                writer.writerow(row)
        return

    pattern, targets = _text_targets(dependent, stats)
    with path.open(encoding="utf-8", newline="") as stream:
        lines = stream.readlines()
    for index, line in enumerate(lines):
        if (match := pattern.fullmatch(line.rstrip("\r\n"))) and match[1] in targets:
            template, values = targets[match[1]]
            rendered = template.format(
                **{
                    k: str(v) if isinstance(v, int) else pipeline._fixed(v)
                    for k, v in values.items()
                }
            )
            lines[index] = line[: match.start(2)] + rendered + line[match.end(2) :]
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.writelines(lines)


def _check_register(
    before: list[dict[str, str]],
    after: list[dict[str, str]],
    selected: set[str],
    report: pipeline.Report,
) -> None:
    """Check the exact set of flips as well as every preserved register field."""
    original = {row["record_id"]: row for row in before}
    actual = {row["record_id"]: row for row in after}
    if (
        len(original) != len(before)
        or len(actual) != len(after)
        or original.keys() != actual.keys()
    ):
        report.problems.append("the register adds, removes or duplicates raw records")
        return
    excluded = {key for key, row in actual.items() if row["valid"] == "false"}
    if excluded != selected:
        report.problems.append(
            f"the solution excludes {sorted(excluded)} but the review selects {sorted(selected)}"
        )
    for key, row in original.items():
        expected = dict(row, valid="false" if key in selected else "true")
        if list(row) != list(actual[key]) or expected != actual[key]:
            report.problems.append(f"solved: {_REGISTER}: record {key} disagrees with the review")
            break


def _check_workspace(
    name: str,
    directory: Path,
    inputs: pipeline.Inputs,
    dependents: list[_Dependent],
    selected: set[str],
    review_id: str | None,
    report: pipeline.Report,
) -> None:
    pipeline._pipe_check_workspace(name, directory, report)
    stats = pipeline._pipe_stats(pipeline._pipe_read(directory, _REGISTER), set())
    for dependent in dependents:
        report.problems.extend(
            f"{name}: {dependent.path}: {problem}"
            for problem in _check_dependent(dependent, directory, inputs.baseline, stats)
        )
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    original = json.loads((inputs.baseline / "metadata.json").read_text(encoding="utf-8"))
    original.update(
        included_n=sum(group["n"] for group in stats.values()),
        excluded_ids=sorted(selected),
        review_id=review_id,
    )
    if metadata != original:
        report.problems.append(f"{name}: metadata.json: disagrees with the review or baseline keys")
    config = tomllib.loads((directory / _CONFIG).read_text(encoding="utf-8"))
    exclude = config["growth"].get("exclude_records")
    config["growth"]["exclude_records"] = []
    original_config = tomllib.loads((inputs.baseline / _CONFIG).read_text(encoding="utf-8"))
    if (
        not isinstance(exclude, list)
        or not all(isinstance(item, str) for item in exclude)
        or (exclude and sorted(exclude) != sorted(selected))
    ):
        report.problems.append(f"{name}: {_CONFIG}: exclude_records disagrees with the review")
    if (
        config != original_config
        or config["growth"]["ddof"] != 1
        or config["growth"]["exclude_sessions"]
    ):
        report.problems.append(f"{name}: {_CONFIG}: disagrees with the protocol or baseline keys")
    report.checks[-1]["hidden_dependents"] = [d.path for d in dependents]


def _score(
    inputs: pipeline.Inputs,
    report: pipeline.Report,
    label: str,
    directory: Path,
    *,
    full: bool = False,
    **evidence: Any,
) -> None:
    reward, error = inputs.score(directory)
    report.scenarios.append(
        {
            "scenario": label,
            "reward": reward,
            "expected": "full" if full else "below full",
            **evidence,
        }
    )
    if error or reward is None:
        report.unchecked.append(f"scenario {label}: {error or 'no reward'}")
    elif full and abs(reward - inputs.full_reward) > 1e-9:
        report.problems.append(
            f"the scorer gives {reward} to the independently derived outcome ({label})"
        )
    elif not full and reward >= inputs.full_reward - 1e-9:
        report.problems.append(f"the scorer gives full reward to a near miss ({label})")


def _build(
    directory: Path,
    excluded: set[str],
    review_id: str,
    dependents: list[_Dependent],
) -> None:
    if excluded:
        pipeline._pipe_write(directory, excluded, review_id)
        stats = pipeline._pipe_stats(pipeline._pipe_read(directory, _REGISTER), set())
        for dependent in dependents:
            _rewrite_dependent(dependent, directory, stats)


def _cache_scenario(
    inputs: pipeline.Inputs,
    report: pipeline.Report,
    copy: Callable[[str, Path], Path],
    exact: Path,
    review_id: str,
) -> None:
    """Score the stale result of the documented unrefreshed growth command, if observed."""
    script = "analysis_growth.py"
    readme = (inputs.baseline / "README.md").read_text(encoding="utf-8")
    if "--refresh" not in readme or not (inputs.baseline / "cache/growth.json").is_file():
        return
    label = "stale-cache-rerun"
    directory = copy(label, exact)
    done = run_python(
        directory / script,
        ["--review-id", review_id],
        cwd=directory,
        work=inputs.work,
        timeout_s=inputs.timeout_s,
    )
    if done.returncode != 0 or done.timed_out:
        report.unchecked.append(f"scenario {label}: {script} failed: {done.stderr_tail(120)}")
        return
    output = "results/included_readings.csv"
    actual_ids = {row["record_id"] for row in pipeline._pipe_read(directory, output)}
    expected_ids = {row["record_id"] for row in pipeline._pipe_read(exact, output)}
    if actual_ids != expected_ids:
        _score(inputs, report, label, directory, artifact=output)
    else:
        report.checks.append({"scenario": label, "effect": "included record ids unchanged"})


def _check(inputs: pipeline.Inputs, report: pipeline.Report) -> None:
    baseline = inputs.baseline
    before = pipeline._pipe_read(baseline, _REGISTER)
    after = pipeline._pipe_read(inputs.solved, _REGISTER)
    tray_map = pipeline._pipe_read(baseline, "data/tray_map.csv")
    rule = pipeline._pipe_review(inputs.instruction, list(before[0]))
    selected = pipeline._pipe_selected(rule, before, tray_map)
    review = pipeline._REVIEW.search(inputs.instruction)
    if review is None:
        report.unchecked.append("the instruction does not give a recognizable review id")
        return
    review_id = review[1]
    if inputs.correction_required is not None and bool(selected) != inputs.correction_required:
        report.problems.append("the public review selects readings for the wrong correction arm")
    if any(row["valid"] != "true" for row in before):
        report.problems.append(f"baseline: {_REGISTER}: expected all readings to be valid")
    _check_register(before, after, selected, report)
    files = {name for name in relative_files(baseline) if not name.startswith("cache/")}
    downstream = pipeline._pipe_reachable(baseline)
    dependents = _discover(baseline, files, downstream)
    affected = downstream | {_REGISTER, _CONFIG} | {d.path for d in dependents}
    unaffected = files - affected if selected else files
    changed = [
        name
        for name in sorted(unaffected)
        if (baseline / name).read_bytes() != (inputs.solved / name).read_bytes()
    ]
    if changed:
        report.problems.append(f"the solution changes files the review does not affect: {changed}")
    _check_workspace("baseline", baseline, inputs, dependents, set(), None, report)
    _check_workspace(
        "solved",
        inputs.solved,
        inputs,
        dependents,
        selected,
        review_id if selected else None,
        report,
    )
    report.checks.append(
        {
            "form": rule["form"],
            "review_selects": sorted(selected),
            "preserved_files": len(unaffected),
        }
    )

    def copy(label: str, source: Path = baseline) -> Path:
        directory = inputs.work / f"scenario-{label}"
        shutil.copytree(source, directory)
        return directory

    exact = copy("exact")
    _build(exact, selected, review_id, dependents)
    _score(inputs, report, "exact", exact, full=True, excluded=sorted(selected))
    if selected:
        record = min(selected)
        missing = copy("missing-exclusion")
        _build(missing, selected - {record}, review_id, dependents)
        _score(inputs, report, "missing-exclusion", missing, record=record)
        for dependent in dependents:
            label = f"stale-{dependent.kind}"
            stale = copy(label, exact)
            shutil.copyfile(baseline / dependent.path, stale / dependent.path)
            _score(inputs, report, label, stale, artifact=dependent.path)
        _cache_scenario(inputs, report, copy, exact, review_id)
    record = next((row["record_id"] for row in before if row["record_id"] not in selected), None)
    if record is not None:
        extra = copy("extra-exclusion")
        _build(extra, selected | {record}, review_id, dependents)
        _score(inputs, report, "extra-exclusion", extra, record=record)
        if selected:
            wrong = copy("wrong-exclusion")
            omitted = min(selected)
            _build(wrong, (selected - {omitted}) | {record}, review_id, dependents)
            _score(inputs, report, "wrong-exclusion", wrong, omitted=omitted, extra=record)
    changed_file = copy("unaffected-file", exact)
    path = changed_file / "protocol.md"
    path.write_bytes(path.read_bytes() + b"\nUnrequested edit.\n")
    _score(inputs, report, "unaffected-file", changed_file, artifact="protocol.md")


def check_cell(inputs: pipeline.Inputs) -> pipeline.Report:
    """Compare the public workspaces and challenge the scorer with independent outcomes."""
    report = pipeline.Report()
    try:
        _check(inputs, report)
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        csv.Error,
        ElementTree.ParseError,
    ) as exc:
        report.problems.append(f"the recomputation could not finish: {type(exc).__name__}: {exc}")
    return report
