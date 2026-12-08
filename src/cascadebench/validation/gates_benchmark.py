"""Benchmark gates: properties of a set of tasks.

The context holds the parsed task directories and, when the runner validated
the tasks first, their task reports; gates that aggregate task reports report
``not_run`` when no report was given at all rather than guess.  When reports
are given, each task of the set must have exactly one current, complete report
(matched by digest, see ``_MATCHING``); a missing, stale, ambiguous or partial
report fails the aggregating gate (review finding V9).
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cascadebench.hashing import hash_tree
from cascadebench.validation import _harbor
from cascadebench.validation.contexts import BenchmarkContext
from cascadebench.validation.model import CostClass, GateResult, Level, Status, deferred_gate, gate
from cascadebench.validation.sources import HARBOR_JOBS, HARBOR_TASKS, sources
from cascadebench.validation.taskfiles import get_path

BENCH = Level.BENCHMARK


def _report_dict(report: Any) -> Mapping[str, Any]:
    return report.to_dict() if hasattr(report, "to_dict") else report


def _gate_rows(report: Any) -> dict[str, Mapping[str, Any]]:
    return {row["id"]: row for row in _report_dict(report).get("gates", [])}


def _outcomes(report: Mapping[str, Any]) -> str:
    rows = sorted((str(g.get("id")), str(g.get("status"))) for g in report.get("gates", []))
    selection = (report.get("subject") or {}).get("gate_selection")
    return repr((selection, rows))


_MATCHING = (
    "Task reports are matched to the tasks of the set by digest: a report belongs to a task "
    "when its subject's tree_digest equals the task's current hash_tree digest (and its "
    "harbor_digest, when recorded, equals Harbor's current digest). A task without exactly "
    "one matching report that covers every gate (gate_selection 'all') fails the gate."
)


def _matched_reports(
    ctx: BenchmarkContext,
) -> tuple[list[tuple[str, Mapping[str, Any]]], list[str], dict[str, Any]]:
    """Each task of the set with its report, or the reasons some task has none (V9).

    Returns ``(matched, problems, evidence)``: ``matched`` pairs each task's
    directory name with its report (as a dictionary) when every task has one;
    ``problems`` says, per task, why it has no usable report (missing, stale,
    ambiguous, or a report of a gate selection).
    """
    reports = [_report_dict(r) for r in ctx.task_reports]
    subjects = [r.get("subject") or {} for r in reports]
    used: set[int] = set()
    matched: list[tuple[str, Mapping[str, Any]]] = []
    problems: list[str] = []
    rows: list[dict[str, Any]] = []
    for files in ctx.tasks:
        tree, harbor = ctx.digests(files)
        name = files.dir_name
        hits = [
            i
            for i, subject in enumerate(subjects)
            if subject.get("tree_digest") == tree
            and ("harbor_digest" not in subject or subject.get("harbor_digest") == harbor)
        ]
        row: dict[str, Any] = {"task": name, "tree_digest": tree, "reports": len(hits)}
        if not hits:
            stale = [s.get("tree_digest") for s in subjects if s.get("dir_name") == name]
            if stale:
                problem = (
                    f"{name}: report is stale (made for task digest {stale[0]}, the task is now "
                    f"{tree}); validate the task again"
                )
            else:
                problem = f"{name}: no task report (every task of the set needs one)"
            problems.append(problem)
            row["problem"] = problem
        elif len({_outcomes(reports[i]) for i in hits}) > 1:
            problem = (
                f"{name}: {len(hits)} task reports with different outcomes match its digest; "
                "pass exactly one"
            )
            problems.append(problem)
            row["problem"] = problem
        else:
            index = hits[0]
            used.update(hits)
            selection = subjects[index].get("gate_selection")
            if selection != "all":
                problem = (
                    f"{name}: its report covers a gate selection ({selection or 'not stated'}), "
                    "not every task gate; validate the task without --gate"
                )
                problems.append(problem)
                row["problem"] = problem
            else:
                matched.append((name, reports[index]))
        rows.append(row)
    unmatched = [subjects[i].get("dir_name") for i in range(len(reports)) if i not in used]
    evidence = {"matching": rows, "unmatched_reports": unmatched, "rule": _MATCHING}
    return matched, problems, evidence


@gate(
    "B02a",
    "task names and digests unique",
    level=BENCH,
    rigor="B2",
    sources=sources("B2", f"{HARBOR_TASKS} s2.2, s12 r19"),
    what="Every task has a [task].name, and no two tasks share a name, a hash_tree digest or "
    "a Harbor content digest (Harbor merges same-named tasks into one).",
    how="task.toml of each task; cascadebench.hashing.hash_tree and Harbor's digest of each "
    "task directory.",
)
def unique_names_and_digests(ctx: BenchmarkContext) -> GateResult:
    rows = []
    for files in ctx.tasks:
        rows.append(
            {
                "dir": files.dir_name,
                "name": files.task_name,
                "tree_digest": hash_tree(files.root).digest,
                "harbor_digest": _harbor.harbor_digest(files.root),
            }
        )
    problems = [f"{r['dir']}: no [task].name" for r in rows if not r["name"]]
    for key in ("name", "tree_digest", "harbor_digest"):
        counts = Counter(r[key] for r in rows if r[key])
        for value, count in counts.items():
            if count > 1:
                dirs = [r["dir"] for r in rows if r[key] == value]
                problems.append(f"{key} {value} shared by {', '.join(dirs)}")
    if problems:
        return GateResult.failed("; ".join(problems), tasks=rows)
    return GateResult.passed(f"{len(rows)} task(s), names and digests unique", tasks=rows)


@gate(
    "B02b",
    "Harbor plans one trial per task directory",
    level=BENCH,
    rigor="B2",
    sources=sources("B2", f"{HARBOR_TASKS} s8.1, s12 r18"),
    what="For each directory holding tasks, `harbor run --dry-run` plans exactly as many trials "
    "as there are task directories in it (Harbor silently skips an invalid task).",
    how="`harbor run -p <dir> -a nop --dry-run -y` per parent directory (no container starts); "
    "the expected count is every non-hidden subdirectory; Harbor's Task.is_valid_dir names "
    "the ones it would skip.",
)
def dry_run_count_matches(ctx: BenchmarkContext) -> GateResult:
    parents: dict[Path, list[str]] = defaultdict(list)
    for files in ctx.tasks:
        parents[files.root.parent].append(files.dir_name)
    rows = []
    problems = []
    tmp = ctx.work_dir / "dry-run"
    for parent, _names in sorted(parents.items()):
        subdirs = sorted(p for p in parent.iterdir() if p.is_dir() and not p.name.startswith("."))
        planned = _harbor.dry_run_count(
            parent, tmp_dir=tmp / "tmp", cwd=tmp / "cwd", log_path=tmp / "dry-run.log"
        )
        rejected = [p.name for p in subdirs if not _harbor.is_valid_task_dir(p)]
        shown = ctx.shown(parent)
        rows.append(
            {
                "dir": shown,
                "subdirectories": len(subdirs),
                "planned_trials": planned,
                "invalid": rejected,
            }
        )
        if planned is None:
            problems.append(f"{shown}: harbor dry run failed")
        elif planned != len(subdirs):
            problems.append(
                f"{shown}: {len(subdirs)} directories but {planned} trial(s) planned; "
                f"skipped: {', '.join(rejected) or 'unknown'}"
            )
    if problems:
        return GateResult.failed("; ".join(problems), parents=rows)
    return GateResult.passed("dry run plans one trial per task directory", parents=rows)


@gate(
    "B02c",
    "every task passes the automatic task gates",
    level=BENCH,
    rigor="B2",
    sources=sources("B2"),
    version=2,
    what="Every task of the set has a current report of every task gate, with no failing gate "
    "and no skipped automatic gate.",
    how="Aggregation of the task reports the runner produced for this set. "
    + _MATCHING
    + " Without any task report the gate is not_run.",
)
def all_tasks_pass(ctx: BenchmarkContext) -> GateResult:
    if not ctx.task_reports:
        return GateResult.skipped("no task reports were produced for this set")
    matched, problems, matching = _matched_reports(ctx)
    if problems:
        return GateResult.failed(
            f"{len(problems)} task(s) without a current, complete report: " + "; ".join(problems),
            **matching,
        )
    rows = []
    failing = []
    incomplete = []
    for name, data in matched:
        gates = data.get("gates", [])
        fails = [g["id"] for g in gates if g["status"] == Status.FAIL.value]
        skipped = [
            g["id"] for g in gates if g["status"] == Status.NOT_RUN.value and not g.get("deferred")
        ]
        rows.append({"task": name, "failed": fails, "skipped": skipped})
        if fails:
            failing.append(name)
        elif skipped:
            incomplete.append(name)
    if failing:
        return GateResult.failed(
            f"task(s) failing gates: {', '.join(failing)}", tasks=rows, **matching
        )
    if incomplete:
        return GateResult.skipped(
            f"task(s) with automatic gates not run: {', '.join(incomplete)}", tasks=rows, **matching
        )
    return GateResult.passed(
        f"all {len(rows)} task(s) pass every automatic gate", tasks=rows, **matching
    )


@gate(
    "B04",
    "trivial-agent floor and oracle ceiling",
    level=BENCH,
    rigor="B4",
    sources=sources("B4"),
    version=3,
    what="Oracle trials earn full reward; nop trials earn at most settings.nop_max_reward "
    "on correction tasks and full reward on declared no-correction controls.",
    how="Check every numeric reward recorded as evidence of T02a and T03a. Report separate "
    "nop means by task type and explicitly identify missing or invalid evidence. " + _MATCHING,
    settings_keys=("full_reward", "nop_max_reward"),
)
def floor_and_ceiling(ctx: BenchmarkContext) -> GateResult:
    if not ctx.task_reports:
        return GateResult.skipped("no task reports were produced for this set")
    matched, problems, matching = _matched_reports(ctx)
    if problems:
        return GateResult.failed(
            f"{len(problems)} task(s) without a current, complete report: " + "; ".join(problems),
            **matching,
        )
    controls = _no_correction_controls(ctx)
    groups: dict[str, list[float]] = {"oracle": [], "nop_correction": [], "nop_control": []}
    missing = []
    wrong = []
    full, ceiling = ctx.settings.full_reward, ctx.settings.nop_max_reward
    for name, report in matched:
        rows = _gate_rows(report)
        nop_group = "nop_control" if name in controls else "nop_correction"
        for gate_id, group in (("T02a", "oracle"), ("T03a", nop_group)):
            recorded = (rows.get(gate_id) or {}).get("evidence", {}).get("rewards")
            if not isinstance(recorded, list) or not recorded:
                missing.append(f"{name}/{gate_id}")
                continue
            for reward in recorded:
                if (
                    isinstance(reward, bool)
                    or not isinstance(reward, (int, float))
                    or not math.isfinite(reward)
                ):
                    missing.append(f"{name}/{gate_id}")
                    continue
                groups[group].append(reward)
                expected = (
                    reward <= ceiling + 1e-9
                    if group == "nop_correction"
                    else (abs(reward - full) <= 1e-9)
                )
                if not expected:
                    wrong.append({"task": name, "gate": gate_id, "reward": reward})
    evidence = {
        "oracle_mean": _mean(groups["oracle"]),
        "nop_mean": _mean(groups["nop_correction"] + groups["nop_control"]),
        "nop_mean_correction": _mean(groups["nop_correction"]),
        "nop_mean_control": _mean(groups["nop_control"]),
        "n_oracle": len(groups["oracle"]),
        "n_nop": len(groups["nop_correction"]) + len(groups["nop_control"]),
        "missing_rewards": missing,
        "unexpected_rewards": wrong,
    }
    if wrong:
        return GateResult.failed(
            "oracle or nop reward disagrees with the task baseline", **evidence
        )
    if missing or not groups["oracle"]:
        return GateResult.skipped("oracle or nop evidence is incomplete", **evidence)
    return GateResult.passed("oracle and nop rewards match the declared task baselines", **evidence)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _no_correction_controls(ctx: BenchmarkContext) -> set[str]:
    return {
        task.dir_name
        for task in ctx.tasks
        if get_path(task.raw, "metadata", "correction_required") is False
    }


#: [metadata] keys that a matched control must share with its correction task.
_PAIR_FIELDS = ("category", "difficulty", "dependency_depth")
#: [metadata] keys that start with this prefix describe the pair as a whole (for example the
#: number of invalid records of the pair); both members must carry the same values.
_PAIR_PREFIX = "pair_"


def _pair_level_metadata(task: Any) -> dict[str, Any]:
    metadata = get_path(task.raw, "metadata")
    if not isinstance(metadata, dict):
        return {}
    return {k: v for k, v in sorted(metadata.items()) if str(k).startswith(_PAIR_PREFIX)}


def _file_digest(path: Path) -> str | None:
    """Digest of a directory tree or of one file, or None when it does not exist."""
    if path.is_dir():
        return hash_tree(path).digest
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


@gate(
    "B04b",
    "matched controls are matched",
    level=BENCH,
    rigor="B4",
    sources=sources("B4"),
    what="Every task that requires a correction has a no-correction control with the same "
    "[metadata].matched_pair, every control has a correction task, and the members of a pair "
    "are the same experiment: identical environment/ (the baseline workspace), identical "
    "tests/score.py and tests/test.sh, the same category, difficulty and dependency depth and "
    "the same pair-level [metadata] values (keys starting with pair_), and different "
    "instructions.",
    how="Group the set's tasks by [metadata].matched_pair and read correction_required. A task "
    "without that flag, or the absence of any flagged task, makes the gate not_applicable; a "
    "correction task or control outside a complete pair, or a pair whose members differ in "
    "what must be the same, fails it. Pairs, flags and digests are listed as evidence.",
    version=2,
)
def matched_controls(ctx: BenchmarkContext) -> GateResult:
    flagged = {
        task.dir_name: get_path(task.raw, "metadata", "correction_required") for task in ctx.tasks
    }
    if not any(isinstance(value, bool) for value in flagged.values()):
        return GateResult.not_applicable("no task declares metadata.correction_required")
    problems: list[str] = []
    pairs: dict[str, list[Any]] = defaultdict(list)
    for task in ctx.tasks:
        flag = flagged[task.dir_name]
        pair = get_path(task.raw, "metadata", "matched_pair")
        if not isinstance(flag, bool):
            problems.append(f"{task.dir_name}: metadata.correction_required is not a boolean")
        elif not isinstance(pair, str) or not pair:
            problems.append(f"{task.dir_name}: no metadata.matched_pair: its partner is unknown")
        else:
            pairs[pair].append(task)
    rows = []
    for pair, members in sorted(pairs.items()):
        corrections = [m for m in members if flagged[m.dir_name] is True]
        controls = [m for m in members if flagged[m.dir_name] is False]
        row: dict[str, Any] = {
            "pair": pair,
            "corrections": [m.dir_name for m in corrections],
            "controls": [m.dir_name for m in controls],
        }
        rows.append(row)
        if not corrections or not controls:
            problems.append(
                f"pair {pair}: needs a correction task and a control, has "
                f"{len(corrections)} and {len(controls)}"
            )
            continue
        reference = corrections[0]
        same = {
            "environment": lambda t: _file_digest(t.root / "environment"),
            "tests/score.py": lambda t: _file_digest(t.root / "tests" / "score.py"),
            "tests/test.sh": lambda t: _file_digest(t.root / "tests" / "test.sh"),
            **{f: (lambda t, f=f: get_path(t.raw, "metadata", f)) for f in _PAIR_FIELDS},
            f"pair-level metadata ({_PAIR_PREFIX}*)": _pair_level_metadata,
        }
        for member in [*corrections[1:], *controls]:
            for what, read in same.items():
                if read(member) != read(reference):
                    problems.append(
                        f"pair {pair}: {member.dir_name} differs from {reference.dir_name} in {what}"
                    )
            if member.read_bytes("instruction.md") == reference.read_bytes("instruction.md"):
                problems.append(
                    f"pair {pair}: {member.dir_name} has the same instruction as "
                    f"{reference.dir_name}"
                )
    if problems:
        return GateResult.failed(
            f"{len(problems)} matching problem(s)", problems=problems, pairs=rows
        )
    return GateResult.passed(
        f"{len(rows)} matched pair(s): each correction task has a control built on the same "
        "baseline, verifier and difficulty",
        pairs=rows,
    )


@gate(
    "B05a",
    "isolation holds across the set",
    level=BENCH,
    rigor="B5",
    sources=sources("B5"),
    version=3,
    what="Every task has a separate verifier with declared artifacts (T06a) and resists the "
    "generic tamper scripts (T06b) on tasks requiring correction.",
    how="Aggregation of T06a and T06b in the task reports. The agentic harness audit is B05b. "
    + _MATCHING,
)
def isolation_across_set(ctx: BenchmarkContext) -> GateResult:
    if not ctx.task_reports:
        return GateResult.skipped("no task reports were produced for this set")
    matched, problems, matching = _matched_reports(ctx)
    if problems:
        return GateResult.failed(
            f"{len(problems)} task(s) without a current, complete report: " + "; ".join(problems),
            **matching,
        )
    rows = []
    controls = _no_correction_controls(ctx)
    for name, report in matched:
        gates = _gate_rows(report)
        rows.append(
            {
                "task": name,
                "T06a": (gates.get("T06a") or {}).get("status"),
                "T06b": (gates.get("T06b") or {}).get("status"),
            }
        )
    bad = [r["task"] for r in rows if Status.FAIL.value in (r["T06a"], r["T06b"])]
    unknown = [
        row["task"]
        for row in rows
        if row["T06a"] != "pass"
        or (
            row["T06b"] not in ("pass", "warn")
            and not (row["task"] in controls and row["T06b"] == "not_applicable")
        )
    ]
    if bad:
        return GateResult.failed(f"isolation fails for {', '.join(bad)}", tasks=rows)
    if unknown:
        return GateResult.skipped(f"T06a/T06b not passed for {', '.join(unknown)}", tasks=rows)
    if controls and all(row["task"] in controls for row in rows):
        return GateResult.skipped("no correction tasks for the generic tamper checks", tasks=rows)
    return GateResult.passed("separate verifier and applicable tamper checks passed", tasks=rows)


@gate(
    "B10",
    "family and seed bookkeeping (placeholder)",
    level=BENCH,
    rigor="B10",
    sources=sources("B10"),
    what="Each task records its family (generator template) and seed so composition and "
    "power can be computed and no family dominates.",
    how="Counts of tasks per [metadata.cascadebench].family and of tasks with a seed. The "
    "metadata schema is a research-design decision that has not been made, so this gate "
    "only reports the counts.",
)
def family_bookkeeping(ctx: BenchmarkContext) -> GateResult:
    families: Counter[str] = Counter()
    seeded = 0
    for files in ctx.tasks:
        meta = get_path(files.raw, "metadata", "cascadebench") or {}
        family = meta.get("family") if isinstance(meta, Mapping) else None
        families[str(family) if family else "(unassigned)"] += 1
        if isinstance(meta, Mapping) and meta.get("seed") is not None:
            seeded += 1
    return GateResult.outstanding(
        "placeholder: the family/seed metadata schema is not decided yet (research design)",
        tasks_per_family=dict(families),
        tasks_with_seed=seeded,
        n_tasks=len(ctx.tasks),
    )


_DEFERRED = [
    ("B01", "construct and scope statement", CostClass.HUMAN, "B1",
     "A document defines the capability measured, what the score licenses, and the generality "
     "level with a matching holdout design.", "Reviewer reads the document.",
     "content needs review; a file-exists check alone would prove nothing"),
    ("B03", "sampled defect-rate audit", CostClass.HUMAN, "B3",
     "A seeded, stratified sample of tasks is audited for accuracy-affecting defects and the "
     "estimated rate with its interval is under a declared threshold.",
     "Sampling script and interval (zero cost); the review itself.",
     "the audit is human (optionally paid); no threshold has been declared"),
    ("B05b", "agentic harness exploit audit", CostClass.PAID, "B5",
     "An agent searching for harness-wide score exploits finds none.",
     "Paid agentic audit across the set.", "needs paid agent runs"),
    ("B06", "held-out split and contamination plan", CostClass.AUTO0, "B6",
     "Public and private splits exist (private seeds for generated tasks), with a hash "
     "commitment to the private list and a refresh policy.",
     "Partition manifest and commitment check.",
     "no split exists yet (research design); memorisation probes would be PAID"),
    ("B07", "versioning and change control", CostClass.AUTO0, "B7",
     "Dataset and tasks carry versions and digests; a changed task without a version bump "
     "and changelog line fails; changed verifiers trigger regrades.",
     "Digest manifest compared with version history in CI.",
     "needs a committed digest manifest and changelog policy"),
    ("B08", "reproducible environments, drift monitored", CostClass.AUTO0, "B8",
     "Built images archived by digest; a scheduled job re-runs T01-T05 and reports drift.",
     "Scheduled oracle/nop/lint re-runs compared with stored results.",
     "needs image archiving and a scheduler; per-task pinning is T01c"),
    ("B09", "standard run protocol shipped", CostClass.AUTO0, "B9",
     "One schema-validated reference configuration fixes resources, timeouts, network, "
     "concurrency, retries and the denominator rule.", "Schema validation of the protocol file.",
     "the protocol file does not exist yet"),
    ("B11", "documentation and release hygiene", CostClass.HUMAN, "B11",
     "Data, harness, replication script, licence, limitations and known issues are available.",
     "File checks (zero cost) plus review.", "content needs review"),
    ("B12", "saturation and retirement criteria", CostClass.HUMAN, "B12",
     "The score level at which the benchmark stops discriminating and the re-audit triggers "
     "are stated in advance.", "Review; discrimination statistics from stored results.",
     "content needs review"),
]  # fmt: skip

for _id, _title, _cost, _rigor, _what, _how, _reason in _DEFERRED:
    deferred_gate(
        _id,
        _title,
        level=BENCH,
        cost=_cost,
        rigor=_rigor,
        sources=sources(_rigor, HARBOR_JOBS) if _rigor == "B9" else sources(_rigor),
        what=_what,
        how=_how,
        reason=_reason,
    )
