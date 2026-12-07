"""Concurrency sweep: run each concurrency level as its own Harbor job while sampling resources.

A sweep runs ``repeats`` rounds; each round runs every level once, as a
separate Harbor job of ``trials_per_level`` trials (every task of the task
set ``trials_per_level / n_tasks`` times).  Rounds alternate between
ascending and descending order by default, so slow drift in background load
does not line up with the level.  For every job the sampler of
:mod:`cascadebench.profiling.sampler` records the machine, and the job's trial
results are read back from disk.

Per level the sweep reports wall time, throughput (correct trials per minute)
with a Student-t 95 % interval across repeats, per-trial phase timings,
infrastructure errors, timeouts, wrong rewards, and peak and p95 CPU, memory
and swap.  :func:`cascadebench.profiling.recommend.recommend_concurrency` then
turns that into a level.

Output layout under ``results_dir``::

    sweep.json            configuration and machine state at the start
    runs.jsonl            one record per finished job (appended; used to resume)
    summary.json          per-level results and the recommendation
    summary.md            the same as a readable report
    samples/<job>.jsonl   raw resource samples of each job
    logs/<job>.log        Harbor's console output (CLI backend) and its config
    jobs/<job>/           Harbor job directories (unless jobs_dir is given)
    tmp/                  TMPDIR of the Harbor processes
"""

from __future__ import annotations

import json
import math
import random
import re
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from cascadebench.profiling.harbor_adapter import (
    ALLOWED_AGENTS,
    HarborJobSpec,
    JobRun,
    classify_trial,
    job_container_filter,
    run_harbor_job,
)
from cascadebench.profiling.recommend import (
    LevelEvidence,
    Recommendation,
    RecommendationCriteria,
    recommend_concurrency,
)
from cascadebench.profiling.sampler import ResourceSampler
from cascadebench.profiling.summary import MetricSummary, summarize, summarize_records
from cascadebench.stats.means import mean_ci

__all__ = [
    "LevelResult",
    "LevelRun",
    "PlannedRun",
    "SweepConfig",
    "SweepResult",
    "aggregate_level",
    "evidence_from_result",
    "expand_task_paths",
    "load_runs",
    "measure_run",
    "plan_runs",
    "run_sweep",
    "summarize_sweep",
]

Order = Literal["alternating", "ascending", "shuffled"]
PHASE_KEYS: tuple[str, ...] = (
    "environment_setup",
    "agent_setup",
    "agent_execution",
    "verifier",
    "total",
    "overhead",
)


def expand_task_paths(paths: Iterable[str | Path]) -> tuple[Path, ...]:
    """Task directories from a mix of task directories and directories of tasks.

    A directory containing ``task.toml`` is a task; any other directory
    contributes every immediate subdirectory that contains ``task.toml``
    (sorted by name).

    Raises:
        ValueError: If a path is not a directory or no task is found.
    """
    found: list[Path] = []
    for raw in paths:
        path = Path(raw).resolve()
        if not path.is_dir():
            raise ValueError(f"not a directory: {path}")
        if (path / "task.toml").is_file():
            found.append(path)
            continue
        children = sorted(p for p in path.iterdir() if p.is_dir() and (p / "task.toml").is_file())
        if not children:
            raise ValueError(f"no task directories in {path}")
        found.extend(children)
    if not found:
        raise ValueError("no task paths given")
    if len(set(found)) != len(found):
        raise ValueError("a task appears more than once")
    return tuple(found)


@dataclass(frozen=True)
class SweepConfig:
    """Everything that defines a sweep.  All paths are resolved to absolute paths."""

    task_paths: tuple[Path, ...]
    results_dir: Path
    agent: str = "oracle"
    levels: tuple[int, ...] = (1, 2, 4, 6, 8, 12)
    trials_per_level: int = 24
    repeats: int = 3
    sweep_id: str = ""
    job_prefix: str = "pf-sweep"
    jobs_dir: Path | None = None
    tmp_dir: Path | None = None
    expected_reward: float | None = None
    order: Order = "alternating"
    seed: int = 0
    sample_interval_s: float = 1.0
    docker_interval_s: float | None = 5.0
    docker_info_interval_s: float | None = 30.0
    gpu_interval_s: float | None = 10.0
    job_timeout_s: float | None = 3600.0
    cooldown_s: float = 10.0
    backend: str = "auto"
    representative: bool = True
    note: str = ""

    def __post_init__(self) -> None:
        if self.agent not in ALLOWED_AGENTS:
            raise ValueError(
                f"agent must be one of {sorted(ALLOWED_AGENTS)} for profiling, got {self.agent!r}"
            )
        if not self.task_paths:
            raise ValueError("task_paths must not be empty")
        if not self.levels or any(level < 1 for level in self.levels):
            raise ValueError("levels must be positive integers")
        if len(set(self.levels)) != len(self.levels):
            raise ValueError("levels must be distinct")
        if self.trials_per_level < 1 or self.repeats < 1:
            raise ValueError("trials_per_level and repeats must be at least 1")
        if self.trials_per_level % len(self.task_paths) != 0:
            raise ValueError(
                f"trials_per_level ({self.trials_per_level}) must be a multiple of the number of "
                f"tasks ({len(self.task_paths)})"
            )
        if not self.job_prefix.startswith("pf-"):
            raise ValueError("job_prefix must start with 'pf-'")
        if self.order not in ("alternating", "ascending", "shuffled"):
            raise ValueError(f"unknown order {self.order!r}")
        if self.sample_interval_s <= 0 or self.cooldown_s < 0:
            raise ValueError("sample_interval_s must be positive and cooldown_s non-negative")
        if self.backend not in ("auto", "api", "cli"):
            raise ValueError(f"unknown backend {self.backend!r}")
        sweep_id = self.sweep_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", sweep_id):
            raise ValueError(f"invalid sweep id {sweep_id!r}")
        results = Path(self.results_dir).resolve()
        object.__setattr__(self, "sweep_id", sweep_id)
        object.__setattr__(self, "results_dir", results)
        object.__setattr__(self, "task_paths", tuple(Path(p).resolve() for p in self.task_paths))
        object.__setattr__(self, "levels", tuple(int(level) for level in self.levels))
        object.__setattr__(
            self, "jobs_dir", Path(self.jobs_dir).resolve() if self.jobs_dir else results / "jobs"
        )
        object.__setattr__(
            self, "tmp_dir", Path(self.tmp_dir).resolve() if self.tmp_dir else results / "tmp"
        )
        if self.expected_reward is None:
            object.__setattr__(self, "expected_reward", 1.0 if self.agent == "oracle" else 0.0)

    @property
    def n_samples(self) -> int:
        """Harbor ``n_samples`` per job: trials per level divided by the number of tasks."""
        return self.trials_per_level // len(self.task_paths)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return json.loads(json.dumps(data, default=str))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SweepConfig:
        """Rebuild a configuration saved by :meth:`to_dict` (``sweep.json``)."""
        known = set(cls.__dataclass_fields__)
        values = {key: value for key, value in data.items() if key in known}
        values["task_paths"] = tuple(Path(p) for p in values.get("task_paths", ()))
        values["levels"] = tuple(int(level) for level in values.get("levels", ()))
        for key in ("results_dir", "jobs_dir", "tmp_dir"):
            if values.get(key) is not None:
                values[key] = Path(values[key])
        return cls(**values)


@dataclass(frozen=True)
class PlannedRun:
    """One job of the sweep."""

    round: int
    level: int
    job_name: str


def plan_runs(config: SweepConfig) -> list[PlannedRun]:
    """The jobs of a sweep in execution order (pure; depends only on the configuration)."""
    runs: list[PlannedRun] = []
    ascending = sorted(config.levels)
    for round_index in range(config.repeats):
        if config.order == "ascending":
            order = ascending
        elif config.order == "alternating":
            order = ascending if round_index % 2 == 0 else list(reversed(ascending))
        else:
            order = list(ascending)
            random.Random(config.seed * 1000 + round_index).shuffle(order)
        for level in order:
            name = f"{config.job_prefix}-{config.sweep_id}-c{level:02d}-r{round_index + 1}"
            runs.append(PlannedRun(round=round_index + 1, level=level, job_name=name))
    return runs


# --------------------------------------------------------------------------- one run


@dataclass(frozen=True)
class LevelRun:
    """Measurements of one job (one level, one repeat)."""

    level: int
    repeat: int
    job_name: str
    backend: str
    wall_s: float
    n_planned: int
    n_results: int
    n_correct: int
    n_infra_errors: int
    n_missing: int
    n_timeouts: int
    n_agent_errors: int
    n_wrong_rewards: int
    throughput_per_min: float
    completed_per_min: float
    trial_span_s: float | None
    exit_code: int | None
    interrupted: str | None
    error: str | None
    started_unix: float
    finished_unix: float
    exception_types: dict[str, int] = field(default_factory=dict)
    leftover_projects: list[str] = field(default_factory=list)
    phase_values: dict[str, list[float]] = field(default_factory=dict)
    resources: dict[str, dict[str, float]] = field(default_factory=dict)
    mem_used_start_bytes: int | None = None
    swap_used_start_bytes: int | None = None
    swap_growth_bytes: int | None = None
    sampler_errors: dict[str, int] = field(default_factory=dict)

    def resource(self, metric: str, stat: str) -> float | None:
        """One statistic (``mean``, ``p50``, ``p95``, ``min``, ``max``, ``n``) of one sampled metric."""
        value = self.resources.get(metric, {}).get(stat)
        return float(value) if value is not None else None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LevelRun:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def measure_run(
    job: JobRun,
    records: Sequence[Mapping[str, Any]],
    *,
    level: int,
    repeat: int,
    expected_reward: float | None,
    sampler_errors: Mapping[str, int] | None = None,
) -> LevelRun:
    """Combine a finished job with its resource samples into a :class:`LevelRun`."""
    counts: Counter[str] = Counter()
    exceptions: Counter[str] = Counter()
    wrong = 0
    correct = 0
    phase_values: dict[str, list[float]] = {key: [] for key in PHASE_KEYS}
    for trial in job.trials:
        status = classify_trial(trial, expected_reward)
        counts[status.category] += 1
        wrong += int(status.wrong_reward)
        correct += int(status.correct)
        if trial.exception_type:
            exceptions[trial.exception_type] += 1
        for phase, value in trial.phases.items():
            if value is not None:
                phase_values[phase].append(round(value, 3))
        if trial.total_s is not None:
            phase_values["total"].append(round(trial.total_s, 3))
        overhead = trial.overhead_s
        if overhead is not None:
            phase_values["overhead"].append(round(overhead, 3))
    starts = [t.started_at for t in job.trials if t.started_at is not None]
    ends = [t.finished_at for t in job.trials if t.finished_at is not None]
    span = (max(ends) - min(starts)).total_seconds() if starts and ends else None

    measured = [
        r
        for r in records
        if "error" not in r and "event" not in r and r.get("source") not in ("mark", "sampler")
    ]
    resources = {name: s.to_dict() for name, s in summarize_records(measured).items()}
    host = [r for r in measured if r.get("source") == "host"]
    mem_start = host[0].get("mem_used_bytes") if host else None
    swap_values = [
        r.get("swap_used_bytes") for r in host if isinstance(r.get("swap_used_bytes"), int)
    ]
    swap_start = swap_values[0] if swap_values else None
    swap_growth = max(max(swap_values) - swap_values[0], 0) if swap_values else None

    minutes = job.wall_s / 60.0 if job.wall_s > 0 else math.nan
    n_missing = job.n_missing
    return LevelRun(
        level=level,
        repeat=repeat,
        job_name=job.spec.job_name,
        backend=job.backend,
        wall_s=round(job.wall_s, 3),
        n_planned=job.spec.n_planned,
        n_results=len(job.trials),
        n_correct=correct,
        n_infra_errors=counts["infra_error"] + n_missing,
        n_missing=n_missing,
        n_timeouts=counts["timeout"],
        n_agent_errors=counts["agent_error"],
        n_wrong_rewards=wrong,
        throughput_per_min=round(correct / minutes, 4) if minutes == minutes else 0.0,
        completed_per_min=round(len(job.trials) / minutes, 4) if minutes == minutes else 0.0,
        trial_span_s=round(span, 3) if span is not None else None,
        exit_code=job.exit_code,
        interrupted=job.interrupted,
        error=job.error,
        started_unix=job.started_unix,
        finished_unix=job.finished_unix,
        exception_types=dict(sorted(exceptions.items())),
        leftover_projects=list(job.leftover_projects),
        phase_values=phase_values,
        resources=resources,
        mem_used_start_bytes=mem_start,
        swap_used_start_bytes=swap_start,
        swap_growth_bytes=swap_growth,
        sampler_errors=dict(sampler_errors or {}),
    )


# --------------------------------------------------------------------------- per level


def _none_if_nan(value: float) -> float | None:
    return None if value is None or not math.isfinite(value) else float(value)


def _max_of(values: Iterable[float | int | None]) -> float | None:
    present = [float(v) for v in values if v is not None]
    return max(present) if present else None


@dataclass(frozen=True)
class LevelResult:
    """All repeats of one level, aggregated."""

    level: int
    n_repeats: int
    throughput_values: list[float]
    throughput_mean: float
    throughput_sd: float | None
    throughput_ci_low: float | None
    throughput_ci_high: float | None
    wall_s_values: list[float]
    wall_s_mean: float
    completed_per_min_mean: float
    n_planned: int
    n_results: int
    n_correct: int
    n_infra_errors: int
    n_missing: int
    n_timeouts: int
    n_agent_errors: int
    n_wrong_rewards: int
    exception_types: dict[str, int]
    leftover_projects: int
    phases: dict[str, dict[str, float]]
    cpu_percent_p95: float | None
    cpu_percent_max: float | None
    cpu_core_percent_max: float | None
    load1_max: float | None
    mem_used_p95_bytes: float | None
    mem_used_peak_bytes: float | None
    mem_used_increase_peak_bytes: float | None
    swap_used_peak_bytes: float | None
    swap_growth_bytes: float | None
    disk_write_p95_bytes_per_s: float | None
    disk_read_p95_bytes_per_s: float | None
    containers_peak: float | None
    docker_cpu_percent_peak: float | None
    docker_mem_peak_bytes: float | None
    harbor_rss_peak_bytes: float | None
    harbor_processes_peak: float | None
    gpu_util_max: float | None
    speedup_vs_level1: float | None = None
    efficiency: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def aggregate_level(runs: Sequence[LevelRun]) -> LevelResult:
    """Aggregate the repeats of one level.

    Throughput: mean over repeats with a Student-t 95 % interval
    (``cascadebench.stats.means.mean_ci``; no interval for a single repeat).
    Counts are summed.  Resource figures take the worst repeat (the largest
    p95 and the largest maximum).  Phase timings pool every trial of every
    repeat.
    """
    if not runs:
        raise ValueError("no runs to aggregate")
    levels = {run.level for run in runs}
    if len(levels) != 1:
        raise ValueError(f"runs of several levels: {sorted(levels)}")
    throughput = [run.throughput_per_min for run in runs]
    estimate = mean_ci(throughput)
    sd = None
    if len(throughput) > 1:
        mean = math.fsum(throughput) / len(throughput)
        sd = math.sqrt(math.fsum((x - mean) ** 2 for x in throughput) / (len(throughput) - 1))
    pooled: dict[str, list[float]] = {key: [] for key in PHASE_KEYS}
    for run in runs:
        for key, values in run.phase_values.items():
            pooled.setdefault(key, []).extend(values)
    phases: dict[str, dict[str, float]] = {}
    for key, values in pooled.items():
        summary: MetricSummary | None = summarize(values)
        if summary is not None:
            phases[key] = summary.to_dict()
    exceptions: Counter[str] = Counter()
    for run in runs:
        exceptions.update(run.exception_types)

    def worst(metric: str, stat: str) -> float | None:
        return _max_of(run.resource(metric, stat) for run in runs)

    increases = [
        (run.resource("host.mem_used_bytes", "max") or 0) - run.mem_used_start_bytes
        for run in runs
        if run.mem_used_start_bytes is not None
        and run.resource("host.mem_used_bytes", "max") is not None
    ]
    return LevelResult(
        level=runs[0].level,
        n_repeats=len(runs),
        throughput_values=throughput,
        throughput_mean=float(estimate.mean),
        throughput_sd=sd,
        throughput_ci_low=_none_if_nan(estimate.lo),
        throughput_ci_high=_none_if_nan(estimate.hi),
        wall_s_values=[run.wall_s for run in runs],
        wall_s_mean=math.fsum(run.wall_s for run in runs) / len(runs),
        completed_per_min_mean=math.fsum(run.completed_per_min for run in runs) / len(runs),
        n_planned=sum(run.n_planned for run in runs),
        n_results=sum(run.n_results for run in runs),
        n_correct=sum(run.n_correct for run in runs),
        n_infra_errors=sum(run.n_infra_errors for run in runs),
        n_missing=sum(run.n_missing for run in runs),
        n_timeouts=sum(run.n_timeouts for run in runs),
        n_agent_errors=sum(run.n_agent_errors for run in runs),
        n_wrong_rewards=sum(run.n_wrong_rewards for run in runs),
        exception_types=dict(sorted(exceptions.items())),
        leftover_projects=sum(len(run.leftover_projects) for run in runs),
        phases=phases,
        cpu_percent_p95=worst("host.cpu_percent", "p95"),
        cpu_percent_max=worst("host.cpu_percent", "max"),
        cpu_core_percent_max=worst("host.cpu_core_percent_max", "max"),
        load1_max=worst("host.load1", "max"),
        mem_used_p95_bytes=worst("host.mem_used_bytes", "p95"),
        mem_used_peak_bytes=worst("host.mem_used_bytes", "max"),
        mem_used_increase_peak_bytes=max(increases) if increases else None,
        swap_used_peak_bytes=worst("host.swap_used_bytes", "max"),
        swap_growth_bytes=_max_of(run.swap_growth_bytes for run in runs),
        disk_write_p95_bytes_per_s=worst("host.disk_write_bytes_per_s", "p95"),
        disk_read_p95_bytes_per_s=worst("host.disk_read_bytes_per_s", "p95"),
        containers_peak=worst("docker.containers", "max"),
        docker_cpu_percent_peak=worst("docker.cpu_percent", "max"),
        docker_mem_peak_bytes=worst("docker.mem_bytes", "max"),
        harbor_rss_peak_bytes=worst("proctree.rss_bytes", "max"),
        harbor_processes_peak=worst("proctree.processes", "max"),
        gpu_util_max=worst("gpu.util_percent[0]", "max"),
    )


def evidence_from_result(result: LevelResult) -> LevelEvidence:
    """The inputs of the recommendation for one level."""
    return LevelEvidence(
        level=result.level,
        throughput_mean=result.throughput_mean,
        throughput_ci_low=result.throughput_ci_low,
        throughput_ci_high=result.throughput_ci_high,
        n_repeats=result.n_repeats,
        infra_errors=result.n_infra_errors,
        timeouts=result.n_timeouts,
        wrong_rewards=result.n_wrong_rewards,
        peak_memory_bytes=int(result.mem_used_peak_bytes)
        if result.mem_used_peak_bytes is not None
        else None,
        swap_growth_bytes=int(result.swap_growth_bytes)
        if result.swap_growth_bytes is not None
        else None,
        cpu_p95_percent=result.cpu_percent_p95,
    )


# --------------------------------------------------------------------------- whole sweep


@dataclass(frozen=True)
class SweepResult:
    """Per-level results and the recommendation of a sweep."""

    levels: list[LevelResult]
    recommendation: Recommendation
    runs: list[LevelRun]

    def to_dict(self) -> dict[str, Any]:
        return {
            "levels": [level.to_dict() for level in self.levels],
            "recommendation": self.recommendation.to_dict(),
            "n_runs": len(self.runs),
        }


def summarize_sweep(runs: Sequence[LevelRun], criteria: RecommendationCriteria) -> SweepResult:
    """Aggregate finished runs per level and apply the recommendation."""
    by_level: dict[int, list[LevelRun]] = {}
    for run in runs:
        by_level.setdefault(run.level, []).append(run)
    results = [
        aggregate_level(sorted(by_level[level], key=lambda r: r.repeat))
        for level in sorted(by_level)
    ]
    base = next((r for r in results if r.level == 1), None)
    if base is not None and base.throughput_mean > 0:
        results = [
            LevelResult(
                **{
                    **r.to_dict(),
                    "speedup_vs_level1": round(r.throughput_mean / base.throughput_mean, 3),
                    "efficiency": round(r.throughput_mean / base.throughput_mean / r.level, 3),
                }
            )
            for r in results
        ]
    recommendation = recommend_concurrency([evidence_from_result(r) for r in results], criteria)
    return SweepResult(levels=results, recommendation=recommendation, runs=list(runs))


def load_runs(results_dir: Path) -> list[LevelRun]:
    """Every run recorded in ``results_dir/runs.jsonl`` (a truncated last line is ignored)."""
    path = Path(results_dir) / "runs.jsonl"
    runs: list[LevelRun] = []
    if not path.is_file():
        return runs
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            runs.append(LevelRun.from_dict(json.loads(line)))
        except (json.JSONDecodeError, TypeError):
            continue
    return runs


SamplerFactory = Callable[[Path, Callable[[str], bool], Callable[[], int | None]], ResourceSampler]
JobRunner = Callable[..., JobRun]


def _default_sampler_factory(config: SweepConfig) -> SamplerFactory:
    def build(
        path: Path, container_filter: Callable[[str], bool], pid: Callable[[], int | None]
    ) -> ResourceSampler:
        return ResourceSampler(
            path,
            interval_s=config.sample_interval_s,
            docker_interval_s=config.docker_interval_s,
            docker_info_interval_s=config.docker_info_interval_s,
            gpu_interval_s=config.gpu_interval_s,
            container_filter=container_filter,
            process_pid=pid,
        )

    return build


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def run_sweep(
    config: SweepConfig,
    criteria: RecommendationCriteria,
    *,
    job_runner: JobRunner = run_harbor_job,
    sampler_factory: SamplerFactory | None = None,
    stop_event: threading.Event | None = None,
    environment: Mapping[str, Any] | None = None,
    write_report: Callable[[Path, SweepConfig, SweepResult, Mapping[str, Any]], None] | None = None,
    log: Callable[[str], None] = _stderr,
) -> SweepResult:
    """Run (or resume) a sweep and write its results under ``config.results_dir``.

    Jobs already recorded in ``runs.jsonl`` are skipped, so re-running the
    same command with the same ``sweep_id`` resumes an interrupted sweep.
    ``environment`` (machine state at the start) is stored in ``sweep.json``.
    ``stop_event`` stops the sweep: the running job is interrupted with one
    SIGINT and no further job starts.
    """
    results_dir = config.results_dir
    results_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("samples", "logs"):
        (results_dir / sub).mkdir(exist_ok=True)
    assert config.jobs_dir is not None and config.tmp_dir is not None
    config.jobs_dir.mkdir(parents=True, exist_ok=True)
    config.tmp_dir.mkdir(parents=True, exist_ok=True)
    stop = stop_event or threading.Event()
    factory = sampler_factory or _default_sampler_factory(config)
    env_info = dict(environment or {})

    sweep_file = results_dir / "sweep.json"
    if not sweep_file.exists():
        sweep_file.write_text(
            json.dumps(
                {
                    "config": config.to_dict(),
                    "criteria": criteria.to_dict(),
                    "environment_at_start": env_info,
                },
                indent=2,
                default=str,
            )
            + "\n",
            encoding="utf-8",
        )

    runs = load_runs(results_dir)
    # Match finished jobs by (level, repeat), not by name: a job re-run under an "-aN" name
    # (because its directory was left by an interrupted attempt) must still count as done.
    done = {(run.level, run.repeat) for run in runs}
    plan = plan_runs(config)
    pending = [p for p in plan if (p.level, p.round) not in done]
    log(
        f"[prof] sweep {config.sweep_id}: {len(plan)} jobs planned, {len(plan) - len(pending)} already done"
    )

    for index, planned in enumerate(pending):
        if stop.is_set():
            log("[prof] stop requested; not starting further jobs")
            break
        job_name = planned.job_name
        attempt = 1
        while (config.jobs_dir / job_name).exists():
            attempt += 1
            job_name = f"{planned.job_name}-a{attempt}"
        spec = HarborJobSpec(
            task_paths=config.task_paths,
            agent=config.agent,
            job_name=job_name,
            jobs_dir=config.jobs_dir,
            n_concurrent=planned.level,
            n_samples=config.n_samples,
        )
        pid_holder: dict[str, int | None] = {"pid": None}

        def remember(pid: int, holder: dict[str, int | None] = pid_holder) -> None:
            holder["pid"] = pid

        sampler = factory(
            results_dir / "samples" / f"{job_name}.jsonl",
            job_container_filter(spec.job_dir),
            lambda holder=pid_holder: holder["pid"],
        )
        log(
            f"[prof] job {job_name}: level {planned.level}, round {planned.round}, {spec.n_planned} trials"
        )
        with sampler:
            sampler.mark("job_start", job_name=job_name, level=planned.level, round=planned.round)
            job = job_runner(
                spec,
                tmp_dir=config.tmp_dir,
                log_path=results_dir / "logs" / f"{job_name}.log",
                timeout_s=config.job_timeout_s,
                stop_event=stop,
                backend=config.backend,
                on_process_start=remember,
            )
            sampler.mark("job_end", job_name=job_name, wall_s=job.wall_s)
        run = measure_run(
            job,
            sampler.records,
            level=planned.level,
            repeat=planned.round,
            expected_reward=config.expected_reward,
            sampler_errors=sampler.error_counts,
        )
        runs.append(run)
        with (results_dir / "runs.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(run.to_dict(), default=str) + "\n")
        log(
            f"[prof]   wall {run.wall_s:.1f} s, {run.n_correct}/{run.n_planned} correct, "
            f"{run.throughput_per_min:.2f} trials/min, infra {run.n_infra_errors}, timeouts {run.n_timeouts}, "
            f"wrong {run.n_wrong_rewards}, backend {job.backend}"
            + (f", error: {run.error}" if run.error else "")
        )
        result = summarize_sweep(runs, criteria)
        if write_report is not None:
            write_report(results_dir, config, result, env_info)
        if index < len(pending) - 1 and config.cooldown_s > 0:
            stop.wait(config.cooldown_s)

    result = summarize_sweep(runs, criteria) if runs else None
    if result is None:
        raise RuntimeError("the sweep finished without any recorded run")
    if write_report is not None:
        write_report(results_dir, config, result, env_info)
    return result
