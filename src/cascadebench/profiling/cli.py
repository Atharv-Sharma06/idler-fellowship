"""Command line: ``python -m cascadebench.profiling <command>``.

Commands
--------
``sweep``       run (or resume) a concurrency sweep and write its report
``recommend``   recompute the report of a finished sweep with other criteria
``rate-limit``  bound concurrency by provider rate limits (pure arithmetic)
``sample``      record resource samples for a while (no Harbor)
``tasks``       generate or check the synthetic profiling tasks
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict
from importlib import metadata
from pathlib import Path
from typing import Any

import psutil

from cascadebench.profiling import taskgen
from cascadebench.profiling.harbor_adapter import (
    HarborJobSpec,
    api_backend_status,
    preflight_dry_run,
)
from cascadebench.profiling.readers import run_command
from cascadebench.profiling.recommend import (
    GIB,
    MIB,
    RecommendationCriteria,
    rate_limit_concurrency,
    static_capacity,
)
from cascadebench.profiling.report import write_sweep_report
from cascadebench.profiling.sampler import ResourceSampler
from cascadebench.profiling.sweep import (
    SweepConfig,
    expand_task_paths,
    load_runs,
    plan_runs,
    run_sweep,
    summarize_sweep,
)

__all__ = ["build_parser", "main"]


def _repo_root() -> Path:
    root = os.environ.get("CASCADEBENCH_ROOT")
    return Path(root) if root else Path.cwd()


def _levels(text: str) -> tuple[int, ...]:
    try:
        levels = tuple(int(part) for part in text.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"levels must be comma-separated integers: {text!r}"
        ) from exc
    if not levels or any(level < 1 for level in levels):
        raise argparse.ArgumentTypeError("levels must be positive integers")
    return levels


def _optional_interval(text: str) -> float | None:
    value = float(text)
    if value < 0:
        raise argparse.ArgumentTypeError("an interval must not be negative")
    return value or None


def _add_criteria(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("recommendation criteria")
    group.add_argument(
        "--tolerance",
        type=float,
        default=0.10,
        help="throughput within this fraction of the best counts as equal (default 0.10)",
    )
    group.add_argument(
        "--headroom-gib",
        type=float,
        default=8.0,
        help="VM memory that must stay free at the peak (default 8)",
    )
    group.add_argument(
        "--vm-memory-gib",
        type=float,
        default=None,
        help="VM memory (default: MemTotal of this system)",
    )
    group.add_argument(
        "--max-swap-growth-mib",
        type=float,
        default=64.0,
        help="allowed growth of swap use during a job (default 64)",
    )
    group.add_argument(
        "--max-cpu-p95", type=float, default=None, help="optional cap on p95 VM CPU percent"
    )
    group.add_argument("--max-infra-errors", type=int, default=0)
    group.add_argument("--max-timeouts", type=int, default=0)
    group.add_argument("--max-wrong-rewards", type=int, default=0)
    group.add_argument(
        "--baseline", type=int, default=4, help="the level the policy starts from (default 4)"
    )
    group.add_argument(
        "--no-significance",
        action="store_true",
        help="raise above the baseline without requiring non-overlapping 95%% intervals",
    )


def _criteria(args: argparse.Namespace) -> RecommendationCriteria:
    vm_memory = (
        round(args.vm_memory_gib * GIB)
        if args.vm_memory_gib is not None
        else int(psutil.virtual_memory().total)
    )
    return RecommendationCriteria(
        vm_memory_bytes=vm_memory,
        memory_headroom_bytes=round(args.headroom_gib * GIB),
        throughput_tolerance=args.tolerance,
        max_infra_errors=args.max_infra_errors,
        max_timeouts=args.max_timeouts,
        max_wrong_rewards=args.max_wrong_rewards,
        max_swap_growth_bytes=round(args.max_swap_growth_mib * MIB),
        max_cpu_p95_percent=args.max_cpu_p95,
        baseline_level=args.baseline,
        require_significant_gain=not args.no_significance,
    )


def _environment_snapshot(headroom_bytes: int) -> dict[str, Any]:
    """Machine state at the start of a sweep, for the record and the quiet-window check."""
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    load1, load5, load15 = os.getloadavg()
    snapshot: dict[str, Any] = {
        "vm_memory_gib": round(memory.total / GIB, 2),
        "vm_memory_available_gib": round(memory.available / GIB, 2),
        "vm_cpus": psutil.cpu_count(),
        "swap_used_mib": round(swap.used / MIB, 1),
        "load_average": f"{load1:.2f} {load5:.2f} {load15:.2f}",
    }
    try:
        snapshot["harbor_version"] = metadata.version("harbor")
    except metadata.PackageNotFoundError:
        snapshot["harbor_version"] = "not installed"
    try:
        output = run_command(["docker", "ps", "--format", "{{.Names}}"], 30.0)
        names = (
            [line for line in output.stdout.splitlines() if line.strip()]
            if output.returncode == 0
            else []
        )
        snapshot["containers_running_at_start"] = (
            len(names) if output.returncode == 0 else "unknown"
        )
        if names:
            snapshot["containers_at_start_examples"] = ", ".join(names[:5])
        version = run_command(["docker", "version", "--format", "{{.Server.Version}}"], 30.0)
        snapshot["docker_server_version"] = version.stdout.strip() or "unknown"
    except (OSError, ValueError) as exc:
        snapshot["containers_running_at_start"] = f"unknown ({exc})"
    available, note = api_backend_status()
    snapshot["harbor_api_backend"] = note if available else f"unavailable: {note}"
    try:
        from cascadebench.config import load_settings

        settings = load_settings()
        snapshot["settings_concurrency_trials"] = settings.concurrency.trials
        capacity = static_capacity(
            memory_mb_per_trial=settings.limits.memory_mb,
            vm_memory_bytes=int(memory.total),
            memory_headroom_bytes=headroom_bytes,
            cpus_per_trial=settings.limits.cpus,
            vm_cpus=psutil.cpu_count(),
        )
        snapshot["static_capacity"] = {
            "cpus_per_trial": settings.limits.cpus,
            "memory_mb_per_trial": settings.limits.memory_mb,
            "by_memory": capacity.by_memory,
            "by_cpu": capacity.by_cpu,
        }
    except Exception as exc:  # the sweep does not depend on the settings
        snapshot["settings"] = f"not loaded ({type(exc).__name__}: {exc})"
    return snapshot


def _install_stop_handlers(stop: threading.Event) -> None:
    def handler(signum: int, _frame: Any) -> None:
        if stop.is_set():
            print(
                "[prof] already stopping; waiting for Harbor to tear down",
                file=sys.stderr,
                flush=True,
            )
            return
        print(
            f"[prof] signal {signum}: stopping after the running job is interrupted",
            file=sys.stderr,
            flush=True,
        )
        stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


def _cmd_sweep(args: argparse.Namespace) -> int:
    root = _repo_root()
    tasks = expand_task_paths(args.tasks or [root / "tasks" / "profiling"])
    sweep_id = args.sweep_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    results_dir = (
        Path(args.results_dir)
        if args.results_dir
        else root / ".scratch" / "prof" / "sweeps" / sweep_id
    )
    config = SweepConfig(
        task_paths=tasks,
        results_dir=results_dir,
        agent=args.agent,
        levels=args.levels,
        trials_per_level=args.trials_per_level,
        repeats=args.repeats,
        sweep_id=sweep_id,
        job_prefix=args.job_prefix,
        jobs_dir=Path(args.jobs_dir) if args.jobs_dir else None,
        tmp_dir=Path(args.tmp_dir) if args.tmp_dir else None,
        order=args.order,
        seed=args.seed,
        sample_interval_s=args.sample_interval,
        docker_interval_s=args.docker_interval,
        docker_info_interval_s=args.docker_info_interval,
        gpu_interval_s=args.gpu_interval,
        job_timeout_s=args.job_timeout or None,
        cooldown_s=args.cooldown,
        backend=args.backend,
        representative=not args.non_representative,
        note=args.note,
    )
    criteria = _criteria(args)
    environment = _environment_snapshot(criteria.memory_headroom_bytes)
    print(
        json.dumps(
            {"sweep_id": config.sweep_id, "results_dir": str(config.results_dir), **environment},
            indent=2,
            default=str,
        )
    )
    plan = plan_runs(config)
    print(
        f"[prof] {len(plan)} jobs of {config.trials_per_level} trials each; levels {list(config.levels)}; repeats {config.repeats}"
    )
    if args.dry_plan:
        for planned in plan:
            print(f"  round {planned.round}: level {planned.level:>3}  {planned.job_name}")
        return 0

    foreign = environment.get("containers_running_at_start")
    load1 = float(str(environment["load_average"]).split()[0])
    not_quiet = []
    if isinstance(foreign, int) and foreign > 0:
        not_quiet.append(f"{foreign} container(s) already running")
    if load1 > args.quiet_load:
        not_quiet.append(f"load average {load1:.2f} above {args.quiet_load}")
    if not_quiet:
        message = "the machine is not quiet: " + "; ".join(not_quiet)
        if args.require_quiet:
            print(
                f"[prof] refusing to start: {message} (pass --no-require-quiet to run anyway)",
                file=sys.stderr,
            )
            return 3
        print(f"[prof] WARNING: {message}; measurements will be contaminated", file=sys.stderr)
        environment["quiet_window_warning"] = message

    if args.preflight and config.backend != "api":
        first = plan[0]
        spec = HarborJobSpec(
            task_paths=config.task_paths,
            agent=config.agent,
            job_name=first.job_name + "-preflight",
            jobs_dir=config.jobs_dir or config.results_dir / "jobs",
            n_concurrent=first.level,
            n_samples=config.n_samples,
        )
        ok, tail = preflight_dry_run(spec, tmp_dir=config.tmp_dir or config.results_dir / "tmp")
        print(f"[prof] harbor --dry-run: {'OK' if ok else 'FAILED'}\n{tail}")
        if not ok:
            return 2

    stop = threading.Event()
    _install_stop_handlers(stop)
    result = run_sweep(
        config, criteria, stop_event=stop, environment=environment, write_report=write_sweep_report
    )
    rec = result.recommendation
    print(f"[prof] report: {config.results_dir / 'summary.md'}")
    print(
        f"[prof] recommended concurrency: {rec.level} (rule {rec.rule})"
        + ("" if config.representative else "  [NON-REPRESENTATIVE RUN]")
    )
    return 130 if stop.is_set() else 0


def _cmd_recommend(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    sweep = json.loads((results_dir / "sweep.json").read_text(encoding="utf-8"))
    config = SweepConfig.from_dict(sweep["config"])
    runs = load_runs(results_dir)
    if not runs:
        print(f"no runs recorded in {results_dir / 'runs.jsonl'}", file=sys.stderr)
        return 2
    criteria = _criteria(args)
    result = summarize_sweep(runs, criteria)
    environment = sweep.get("environment_at_start", {})
    if args.write:
        write_sweep_report(results_dir, config, result, environment)
    print(json.dumps(result.recommendation.to_dict(), indent=2, default=str))
    return 0


def _cmd_rate_limit(args: argparse.Namespace) -> int:
    bound = rate_limit_concurrency(
        rpm=args.rpm,
        itpm=args.itpm,
        otpm=args.otpm,
        requests_per_min_per_trial=args.requests_per_min,
        uncached_input_tokens_per_min_per_trial=args.input_tokens_per_min,
        output_tokens_per_min_per_trial=args.output_tokens_per_min,
        utilization=args.utilization,
    )
    data = asdict(bound)
    data["per_limit"] = {
        key: (round(value, 3) if value != float("inf") else "unbounded")
        for key, value in bound.per_limit.items()
    }
    print(json.dumps(data, indent=2))
    return 0


def _cmd_sample(args: argparse.Namespace) -> int:
    stop = threading.Event()
    _install_stop_handlers(stop)
    with ResourceSampler(
        args.out,
        interval_s=args.interval,
        docker_interval_s=args.docker_interval,
        docker_info_interval_s=args.docker_info_interval,
        gpu_interval_s=args.gpu_interval,
        process_pid=args.pid,
    ) as sampler:
        stop.wait(args.duration)
    summary = {name: s.to_dict() for name, s in sampler.summary().items() if "[" not in name}
    print(json.dumps(summary, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m cascadebench.profiling",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    sweep = commands.add_parser("sweep", help="run or resume a concurrency sweep")
    sweep.add_argument(
        "--tasks",
        nargs="+",
        default=None,
        help="task directories or directories of tasks (default tasks/profiling)",
    )
    sweep.add_argument("--agent", choices=("oracle", "nop"), default="oracle")
    sweep.add_argument(
        "--levels",
        type=_levels,
        default=(1, 2, 4, 6, 8, 12),
        help="comma-separated levels (default 1,2,4,6,8,12)",
    )
    sweep.add_argument(
        "--trials-per-level",
        type=int,
        default=24,
        help="trials per job; a multiple of the number of tasks (default 24)",
    )
    sweep.add_argument("--repeats", type=int, default=3, help="jobs per level (default 3)")
    sweep.add_argument(
        "--results-dir", default=None, help="default .scratch/prof/sweeps/<sweep-id>"
    )
    sweep.add_argument(
        "--sweep-id", default=None, help="reuse an id (and results dir) to resume a sweep"
    )
    sweep.add_argument("--job-prefix", default="pf-sweep")
    sweep.add_argument("--jobs-dir", default=None)
    sweep.add_argument("--tmp-dir", default=None)
    sweep.add_argument(
        "--order", choices=("alternating", "ascending", "shuffled"), default="alternating"
    )
    sweep.add_argument("--seed", type=int, default=0)
    sweep.add_argument("--sample-interval", type=float, default=1.0)
    sweep.add_argument(
        "--docker-interval", type=_optional_interval, default=5.0, help="0 disables docker stats"
    )
    sweep.add_argument(
        "--docker-info-interval",
        type=_optional_interval,
        default=30.0,
        help="0 disables docker info",
    )
    sweep.add_argument(
        "--gpu-interval", type=_optional_interval, default=10.0, help="0 disables nvidia-smi"
    )
    sweep.add_argument(
        "--job-timeout",
        type=float,
        default=3600.0,
        help="seconds per job before one SIGINT (0: none)",
    )
    sweep.add_argument("--cooldown", type=float, default=10.0, help="seconds between jobs")
    sweep.add_argument("--backend", choices=("auto", "api", "cli"), default="auto")
    sweep.add_argument(
        "--non-representative", action="store_true", help="mark the numbers as a functional check"
    )
    sweep.add_argument("--note", default="")
    sweep.add_argument(
        "--require-quiet",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="refuse to start if containers run or the load is high (default: only warn)",
    )
    sweep.add_argument(
        "--quiet-load",
        type=float,
        default=2.0,
        help="load average above which the machine is not quiet",
    )
    sweep.add_argument(
        "--no-preflight", dest="preflight", action="store_false", help="skip harbor --dry-run"
    )
    sweep.add_argument("--dry-plan", action="store_true", help="print the job plan and exit")
    _add_criteria(sweep)
    sweep.set_defaults(func=_cmd_sweep)

    recommend = commands.add_parser("recommend", help="recompute a finished sweep's recommendation")
    recommend.add_argument("--results-dir", required=True)
    recommend.add_argument(
        "--write", action="store_true", help="rewrite summary.json and summary.md"
    )
    _add_criteria(recommend)
    recommend.set_defaults(func=_cmd_recommend)

    rate = commands.add_parser(
        "rate-limit", help="concurrency allowed by RPM, ITPM and OTPM limits"
    )
    rate.add_argument("--rpm", type=float, required=True)
    rate.add_argument(
        "--itpm",
        type=float,
        required=True,
        help="input tokens per minute limit (uncached + cache writes)",
    )
    rate.add_argument("--otpm", type=float, required=True)
    rate.add_argument(
        "--requests-per-min", type=float, required=True, help="requests per minute of one trial"
    )
    rate.add_argument(
        "--input-tokens-per-min",
        type=float,
        required=True,
        help="uncached input + cache-write tokens per minute of one trial",
    )
    rate.add_argument(
        "--output-tokens-per-min",
        type=float,
        required=True,
        help="output tokens per minute of one trial",
    )
    rate.add_argument(
        "--utilization", type=float, default=1.0, help="fraction of each limit to use (default 1.0)"
    )
    rate.set_defaults(func=_cmd_rate_limit)

    sample = commands.add_parser("sample", help="record resource samples for a while")
    sample.add_argument("--out", required=True)
    sample.add_argument("--duration", type=float, default=60.0)
    sample.add_argument("--interval", type=float, default=1.0)
    sample.add_argument("--docker-interval", type=_optional_interval, default=5.0)
    sample.add_argument("--docker-info-interval", type=_optional_interval, default=30.0)
    sample.add_argument("--gpu-interval", type=_optional_interval, default=10.0)
    sample.add_argument("--pid", type=int, default=None, help="also follow this process tree")
    sample.set_defaults(func=_cmd_sample)

    tasks = commands.add_parser("tasks", help="generate or check tasks/profiling")
    tasks.add_argument(
        "rest", nargs=argparse.REMAINDER, help="arguments for cascadebench.profiling.taskgen"
    )
    tasks.set_defaults(func=lambda a: taskgen.main(a.rest))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))
