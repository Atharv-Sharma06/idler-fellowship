"""Evidence gates for generated suites and artifact scorers (T11b, T16b, T17)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import cascadebench as cascadebench_package
from cascadebench.generate.manifest import ManifestError, load_manifest
from cascadebench.hashing import canonical_json, hash_tree
from cascadebench.validation import _harbor
from cascadebench.validation.artifacts import (
    Score,
    detect_contract,
    parent_directories,
    prepare_workspaces,
    relative_files,
    score_directory,
    scratch_dir,
)
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.corruptions import DIRECTORY_KINDS, Case, Skip, generate_cases
from cascadebench.validation.gates_dynamic import DYNAMIC_PREREQUISITES
from cascadebench.validation.model import GateResult, Level, gate
from cascadebench.validation.scratch import resolve as resolve_scratch
from cascadebench.validation.sources import sources
from cascadebench.validation.taskfiles import TaskFiles, get_path

# =============================================================================== T11 fuzzing

#: Corruptions that must have been scored for every artifact before T11b may pass.
_REQUIRED_KINDS: Final = (
    "missing",
    "directory",
    "symlink-to-correct-content",
    "empty",
    "garbage-bytes",
    "truncated",
    "oversized",
)


def _judge(case: Case, score: Score, full: float) -> str | None:
    """Why the scorer's answer for ``case`` is not acceptable, or None."""
    if score.error:
        return f"{score.error}{': ' + score.detail if score.detail else ''}"
    reward = score.reward
    if reward is None or not 0 <= reward <= full + 1e-9:
        return f"reward {reward} is outside [0, {full}]"
    if case.expect == "reject" and reward >= full - 1e-9:
        return "full reward for a corrupted submission"
    return None


@gate(
    "T11b",
    "scoring function fuzzed",
    level=Level.TASK,
    rigor="T11",
    sources=sources("T11"),
    what="A host-callable artifact scorer returns a finite reward and never crashes, hangs or "
    "runs candidate data, and awards less than full credit to every real corruption of every "
    "artifact: missing, wrong type or link, pipe, unreadable, empty, undecodable, random, "
    "truncated, oversized, another artifact's content, a data line written twice, malformed or "
    "hostile documents; in a "
    "workspace with sub-directories also every directory that holds artifacts missing, a file "
    "or a link.",
    how="Run the trusted solution on a copy of environment/workspace, require full reward for "
    "it, then change one artifact at a time (src/cascadebench/validation/corruptions.py: "
    "inventory, type, encoding, structure, executable payloads that create a sentinel file, "
    "harmless variations that may only not crash; artifacts are the regular files of the tree "
    "by relative path, and each directory of a nested workspace gets the group tree) and score "
    "each candidate with isolated Python under time and memory limits. A payload equal to the "
    "original apart from whitespace is skipped and listed, never counted. Passes only when "
    "every required corruption was scored for every artifact and every directory. Never "
    "cached; a solution that cannot run on this host is not_run; a workspace layout the gates "
    "cannot handle (links, special files, limits of artifacts.WorkspaceLimits) fails. "
    "Files the task declares scratch in tests/scratch.json "
    "(src/cascadebench/validation/scratch.py) are no artifacts once the declaration is "
    "verified (only cache/ may be declared; no declared path may be a program or named in the "
    "instruction or task.toml; every perturbation of a declared path, in the solved workspace "
    "and the baseline, must leave the scorer's reward and metrics unchanged); a declaration "
    "that fails a check fails the gate.",
    version=6,
    settings_keys=("reward_key", "full_reward", "scorer_timeout_sec"),
)
def fuzz_artifact_scorer(ctx: TaskContext) -> GateResult:
    contract = detect_contract(ctx.root)
    if not contract.applicable:
        return GateResult.not_applicable("task does not use the artifact-scorer contract")
    if contract.problem:
        return GateResult.failed(contract.problem).uncached()
    settings = ctx.settings
    full, key, limit = settings.full_reward, settings.reward_key, settings.scorer_timeout_sec
    with scratch_dir(ctx.work_dir, "scorer-fuzz-") as temp:
        work = Path(temp)
        prepared = prepare_workspaces(contract, work, timeout_s=limit)
        if prepared.error:
            return GateResult.skipped(f"no evidence: {prepared.error}")
        if prepared.problem or prepared.solved is None:
            return GateResult.failed(prepared.problem or "no solved workspace").uncached()
        positive = score_directory(
            contract.scorer, prepared.solved, work=work, reward_key=key, timeout_s=limit
        )
        if positive.error or positive.reward is None or abs(positive.reward - full) > 1e-9:
            return GateResult.failed(
                "the trusted scorer did not award full reward to the trusted solution",
                scorer_error=positive.error,
                reward=positive.reward,
            ).uncached()
        assert prepared.baseline is not None
        scratch, refused = resolve_scratch(
            ctx, contract.scorer, prepared.baseline, prepared.solved, work
        )
        if refused is not None:
            return refused
        sentinel = work / "SENTINEL"
        problems: list[str] = []
        skipped: list[dict[str, str]] = []
        ran: dict[str, set[str]] = defaultdict(set)
        by_group: Counter[str] = Counter()
        cases = 0
        for item in generate_cases(prepared.solved, work, sentinel, scratch.paths):
            if isinstance(item, Skip):
                skipped.append({"case": item.name, "reason": item.reason})
                continue
            cases += 1
            by_group[item.group] += 1
            ran[item.artifact or ""].add(item.kind)
            score = score_directory(
                contract.scorer, item.path, work=work, reward_key=key, timeout_s=limit
            )
            issue = _judge(item, score, full)
            if sentinel.exists():
                sentinel.unlink()
                issue = "; ".join(filter(None, [issue, "the scorer executed candidate data"]))
            if issue:
                problems.append(f"{item.name}: {issue}")
        artifacts = scratch.artifacts(relative_files(prepared.solved))
    directories = [f"{d}/" for d in parent_directories(artifacts)]
    evidence: dict[str, Any] = {
        "cases": cases,
        "artifacts": artifacts,
        "directories": directories,
        "by_group": dict(by_group),
        "skipped": skipped,
    }
    if scratch.evidence is not None:
        evidence["scratch"] = scratch.evidence
    if problems:
        return GateResult.failed(
            f"{len(problems)} of {cases} corrupted or hostile submissions were not handled",
            problems=problems[:50],
            problem_count=len(problems),
            **evidence,
        ).uncached()
    uncovered = [f"{a}:{k}" for a in artifacts for k in _REQUIRED_KINDS if k not in ran[a]]
    uncovered += [f"{d}:{k}" for d in directories for k in DIRECTORY_KINDS if k not in ran[d]]
    if uncovered:
        return GateResult.skipped(
            "no evidence: required corruptions were not scored", uncovered=uncovered, **evidence
        )
    return GateResult.passed(
        f"the scorer rejected or survived all {cases} corrupted submissions of "
        f"{len(artifacts)} artifact(s)",
        **evidence,
    ).uncached()


# =============================================================================== T16 suite order


def _manifest_path(ctx: TaskContext) -> Path:
    return ctx.root.parent.parent / "manifest.json"


def _generated(ctx: TaskContext) -> bool:
    return get_path(ctx.files.raw, "metadata", "generator") is not None


def _started_finished(trial_dir: str) -> tuple[float, float] | None:
    """``(start, end)`` of a trial in epoch seconds, from its result.json, or None."""
    try:
        data = json.loads((Path(trial_dir) / "result.json").read_text(encoding="utf-8"))
        start = datetime.fromisoformat(str(data["started_at"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(data["finished_at"]).replace("Z", "+00:00"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return start.timestamp(), end.timestamp()


def _timeline(job: _harbor.JobOutcome) -> list[tuple[str, float, float]] | None:
    """``(task, start, end)`` per trial ordered by start; None when a time cannot be read."""
    rows = []
    for trial in job.trials:
        span = _started_finished(trial.trial_dir)
        if span is None or not trial.task_name:
            return None
        rows.append((trial.task_name, *span))
    return sorted(rows, key=lambda row: row[1])


def _peak_overlap(rows: list[tuple[str, float, float]]) -> int:
    """The most trials that ran at the same moment."""
    events = sorted([(start, 1) for _t, start, _e in rows] + [(end, -1) for _t, _s, end in rows])
    peak = current = 0
    for _time, step in sorted(events, key=lambda event: (event[0], event[1])):
        current += step
        peak = max(peak, current)
    return peak


def _oracle_suite_result(
    ctx: TaskContext, paths: tuple[Path, ...], label: str, concurrency: int
) -> tuple[_harbor.JobOutcome, dict[str, bytes]]:
    if ctx.session is None:
        raise RuntimeError("oracle suite requires a Docker validation session")
    request = _harbor.JobRequest(
        paths, "oracle", f"{ctx.settings.job_prefix}-{label}-{ctx.session.run_id}",
        ctx.session.jobs_dir, concurrency,
    )  # fmt: skip
    # Only the project launcher takes an explicit task list and so honours the order given.
    job = _harbor.run_job(
        request,
        tmp_dir=ctx.session.tmp_dir,
        cwd=ctx.session.cwd,
        timeout_s=ctx.settings.job_timeout_sec,
        backend="module",
    )
    results = {}
    for trial in job.trials:
        reward = trial.reward(ctx.settings.reward_key)
        if trial.task_name and trial.status == "ok" and reward == ctx.settings.full_reward:
            results[trial.task_name] = canonical_json(trial.rewards)
    return job, results


@gate(
    "T16b",
    "results independent of order and concurrency",
    level=Level.TASK,
    rigor="T16",
    sources=sources("T16"),
    what="A generated task and its nearest suite peers all earn identical full oracle rewards "
    "in a serial run and in a reversed run at the configured concurrency, and the runs really "
    "differed: trials never overlapped in the serial run and did overlap in the concurrent one.",
    how="Use the containing generator manifest to pick the task and up to "
    "settings.suite_order_max_tasks - 1 peers. Submit explicit task lists in opposite order at "
    "concurrency one and settings.n_concurrent (at most the number of tasks) with the project "
    "launcher. Require one exception-free full reward and a matching task digest per task and "
    "job, identical rewards across jobs, and trial start and end times (from result.json) that "
    "show the serial job never ran two trials at once and the other job did. Never cached.",
    version=3,
    needs_docker=True,
    settings_keys=("full_reward", "reward_key", "suite_order_max_tasks"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def compare_suite_order(ctx: TaskContext) -> GateResult:
    if not _generated(ctx):
        return GateResult.not_applicable("task does not declare a generated suite")
    if ctx.settings.n_concurrent < 2:
        return GateResult.skipped("suite comparison needs a concurrency limit of at least two")
    try:
        manifest = load_manifest(_manifest_path(ctx))
    except (ManifestError, OSError):
        return GateResult.failed(
            "generator manifest is missing or fails schema/digest validation"
        ).uncached()
    instances = list(manifest.instances)
    names = [record.name for record in instances]
    if ctx.files.dir_name not in names:
        return GateResult.failed("generated task is missing from its suite manifest").uncached()
    if len(instances) < 2:
        return GateResult.skipped("suite comparison needs at least two generated tasks")
    start = names.index(ctx.files.dir_name)
    chosen = [
        instances[(start + step) % len(instances)]
        for step in range(min(len(instances), ctx.settings.suite_order_max_tasks))
    ]
    paths = tuple(ctx.root.parent / record.name for record in chosen)
    absent = [path.name for path in paths if not path.is_dir()]
    if absent:
        return GateResult.skipped(f"no evidence: suite task directories are missing: {absent}")
    task_names = [TaskFiles(path).task_name for path in paths]
    if None in task_names or len(set(task_names)) != len(task_names):
        return GateResult.failed("suite tasks need distinct valid task names").uncached()
    expected = {
        str(name): _harbor.harbor_digest(path) for name, path in zip(task_names, paths, strict=True)
    }
    if any(
        expected[str(name)] != record.harbor_digest
        for name, record in zip(task_names, chosen, strict=True)
    ):
        return GateResult.failed("suite task digests disagree with the manifest").uncached()
    task_name_of = dict(zip(paths, task_names, strict=True))
    parallel = min(ctx.settings.n_concurrent, len(paths))
    evidence: list[dict[str, Any]] = []
    baseline: dict[str, bytes] | None = None
    for ordered, label, concurrency in ((paths, "serial", 1), (paths[::-1], "reverse", parallel)):
        try:
            job, rewards = _oracle_suite_result(ctx, ordered, label, concurrency)
        except RuntimeError as exc:
            return GateResult.skipped(f"no evidence: the suite could not be run: {exc}")
        timeline = _timeline(job)
        evidence.append(
            {
                "job": ctx.session.show(job.job_dir),
                "requested_order": [str(task_name_of[path]) for path in ordered],
                "concurrency": concurrency,
                "trials": len(job.trials),
                "observed_order": [task for task, _s, _e in timeline] if timeline else None,
                "peak_overlap": _peak_overlap(timeline) if timeline else None,
            }
        )
        matched = Counter((trial.task_name, trial.task_digest) for trial in job.trials)
        if not job.ok or matched != Counter(expected.items()) or set(rewards) != set(expected):
            return GateResult.failed(
                f"{label} run did not record one valid full reward for each expected digest",
                runs=evidence,
            ).uncached()
        if baseline is not None and baseline != rewards:
            return GateResult.failed(
                "the oracle rewards changed between suite runs", runs=evidence
            ).uncached()
        baseline = rewards
    serial, concurrent = evidence
    if serial["peak_overlap"] is None or concurrent["peak_overlap"] is None:
        return GateResult.skipped(
            "no evidence: trial start and end times are unreadable, so it is unknown whether "
            "the two runs differed",
            runs=evidence,
        )
    if serial["peak_overlap"] != 1 or (parallel > 1 and concurrent["peak_overlap"] < 2):
        return GateResult.skipped(
            "no evidence: the runs did not differ in concurrency (serial peak "
            f"{serial['peak_overlap']}, concurrent peak {concurrent['peak_overlap']})",
            runs=evidence,
        )
    return GateResult.passed(
        f"{len(paths)} tasks earned identical full rewards in a serial run and a reversed run "
        f"with up to {concurrent['peak_overlap']} trials at once",
        runs=evidence,
    ).uncached()


# =============================================================================== T17 regeneration

#: Hash seeds of the fresh processes that regenerate the suite (any two distinct values would do).
_HASH_SEEDS: Final = ("11", "97")


def _regeneration_run(
    ctx: TaskContext, command: list[str], hash_seed: str, *, cross: bool
) -> tuple[dict[str, Any] | None, str | None]:
    """Run the regeneration helper in a fresh process; ``(its JSON report, problem)``."""
    package_root = str(Path(cascadebench_package.__file__).resolve().parent.parent)
    with scratch_dir(ctx.work_dir, "regen-check-") as temp:
        try:
            done = subprocess.run(
                [*command, *(["--cross"] if cross else [])],
                cwd=temp,
                env={
                    "LC_ALL": "C.UTF-8",
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "PYTHONHASHSEED": hash_seed,
                    "PYTHONNOUSERSITE": "1",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": package_root,
                    "TMPDIR": temp,
                },
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"the regeneration process could not finish: {exc}"
    lines = done.stdout.strip().splitlines()
    try:
        report = json.loads(lines[-1]) if lines else None
    except ValueError:
        report = None
    if not isinstance(report, dict):
        return None, f"the regeneration process printed no report (exit {done.returncode}): " + (
            done.stderr.strip()[-300:]
        )
    return report, None


@gate(
    "T17",
    "generated task regenerates byte-identically",
    level=Level.TASK,
    rigor="T17",
    sources=sources("T17"),
    what="The generator reproduces its manifest's recorded bytes in separate fresh processes "
    "with different Python hash seeds and, where installed, under other Python versions; the "
    "task on disk matches the manifest.",
    how="Check the task directory against its manifest record (tree and Harbor digests). Run "
    "src/cascadebench/validation/_regenerate.py (the manifest verifier) in two fresh "
    "interpreter processes with PYTHONHASHSEED 11 and 97; each regenerates every instance from "
    "(family, version, seed, index) and compares name, split, parameters, both digests and the "
    "negative controls with the manifest. The first also runs the family's standard-library core "
    "under python3.11 and python3.14 with two hash seeds each and compares the digests with the "
    "manifest. Passing needs both processes to match; if no other interpreter is installed the "
    "result is a warning. A task without its manifest fails. Never cached.",
    version=3,
)
def verify_regeneration(ctx: TaskContext) -> GateResult:
    if not _generated(ctx):
        return GateResult.not_applicable("task does not declare generator provenance")
    path = _manifest_path(ctx)
    try:
        manifest = load_manifest(path)
    except (ManifestError, OSError):
        return GateResult.failed(
            "generator manifest is missing or fails schema/digest validation"
        ).uncached()
    record = manifest.record(ctx.files.dir_name)
    if record is None or hash_tree(ctx.root).digest != record.tree_digest:
        return GateResult.failed(
            "task tree is missing from or differs from its manifest"
        ).uncached()
    if _harbor.harbor_digest(ctx.root) != record.harbor_digest:
        return GateResult.failed("Harbor's digest of the task differs from its manifest").uncached()
    secret_store = path.with_name("secrets.key")
    private_seeds = any(not seed.public for seed in manifest.master_seeds.values())
    if private_seeds and not secret_store.is_file():
        return GateResult.skipped(
            "no evidence: the private master seed store is required to verify seed derivation"
        )
    command = [
        sys.executable, "-m", "cascadebench.validation._regenerate", str(path), str(path.parent),
    ]  # fmt: skip
    if private_seeds:
        command += ["--secrets", str(secret_store)]
    runs: list[dict[str, Any]] = []
    cross: dict[str, Any] | None = None
    for index, seed in enumerate(_HASH_SEEDS):
        report, problem = _regeneration_run(ctx, command, seed, cross=index == 0)
        if report is None:
            return GateResult.skipped(f"no evidence: {problem}", runs=runs)
        mine = next((i for i in report.get("instances", []) if i.get("name") == record.name), None)
        runs.append(
            {
                "hash_seed": seed,
                "python": report.get("python"),
                "pid": report.get("pid"),
                "ok": report.get("ok"),
                "checked": (mine or {}).get("checked"),
                "problems": report.get("problems", []) + (mine or {}).get("problems", []),
            }
        )
        if not report.get("ok") or mine is None or mine.get("problems"):
            return GateResult.failed(
                "deterministic manifest regeneration failed", runs=runs
            ).uncached()
        if "tree digest (regenerated in scratch)" not in (mine.get("checked") or []):
            return GateResult.skipped(
                "no evidence: the process did not regenerate and compare this task's bytes",
                runs=runs,
            )
        if private_seeds and any("not checked" in w for w in report.get("warnings", [])):
            return GateResult.skipped(
                "no evidence: private seed derivation or commitment could not be verified",
                runs=runs,
            )
        cross = cross if cross is not None else report.get("cross")
    assert cross is not None
    evidence = {
        "manifest_digest": manifest.digest,
        "task_digest": record.tree_digest,
        "runs": runs,
        "cross_interpreter": cross,
    }
    if cross.get("problems"):
        return GateResult.failed(
            "another Python interpreter did not reproduce the manifest", **evidence
        ).uncached()
    others = [version for version in cross.get("compared", []) if version != runs[0]["python"]]
    if not others:
        return GateResult.warned(
            "two fresh processes reproduced the manifest, but no other Python interpreter "
            f"could be compared ({cross.get('notes') or cross.get('missing') or 'none installed'})",
            **evidence,
        ).uncached()
    return GateResult.passed(
        "the manifest was reproduced by two fresh processes and by Python "
        f"{', '.join(others)}, and the task on disk matches it",
        **evidence,
    ).uncached()
