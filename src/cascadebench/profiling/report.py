"""Write a sweep's ``summary.json`` and ``summary.md``."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cascadebench.profiling.recommend import GIB, MIB
from cascadebench.profiling.sweep import LevelResult, SweepConfig, SweepResult

__all__ = ["render_markdown", "write_sweep_report"]


def _fmt(value: float | None, digits: int = 1, scale: float = 1.0) -> str:
    if value is None:
        return "-"
    return f"{value / scale:.{digits}f}"


def _every(interval: float | None) -> str:
    return f"every {interval:g} s" if interval else "off"


def _phase(result: LevelResult, key: str) -> str:
    stats = result.phases.get(key)
    if not stats:
        return "-"
    return f"{stats['mean']:.1f} / {stats['p95']:.1f}"


def _throughput(result: LevelResult) -> str:
    text = f"{result.throughput_mean:.2f}"
    if result.throughput_ci_low is not None and result.throughput_ci_high is not None:
        text += f" [{result.throughput_ci_low:.2f}, {result.throughput_ci_high:.2f}]"
    return text


def render_markdown(
    config: SweepConfig, result: SweepResult, environment: Mapping[str, Any]
) -> str:
    """The human-readable report of a sweep."""
    rec = result.recommendation
    lines: list[str] = [f"# Concurrency sweep `{config.sweep_id}`", ""]
    lines.append(f"Written {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC.")
    lines.append("")
    if not config.representative:
        lines.append(
            "> **NON-REPRESENTATIVE NUMBERS.** This run was a functional check, not a measurement"
            + (f" ({config.note.rstrip('.')})." if config.note else ".")
            + " Do not use these figures to choose a concurrency level."
        )
        lines.append("")
    elif config.note:
        lines.append(f"Note: {config.note}")
        lines.append("")
    tasks = ", ".join(path.name for path in config.task_paths)
    lines += [
        "## Setup",
        "",
        "| Item | Value |",
        "| --- | --- |",
        f"| Agent | `{config.agent}` (expected reward {config.expected_reward}) |",
        f"| Tasks | {tasks} |",
        f"| Levels | {', '.join(str(level) for level in config.levels)} |",
        f"| Trials per level | {config.trials_per_level} ({config.n_samples} samples x {len(config.task_paths)} tasks) |",
        f"| Repeats | {config.repeats} (order: {config.order}) |",
        f"| Sampling | host {_every(config.sample_interval_s)}, docker stats "
        f"{_every(config.docker_interval_s)}, docker info {_every(config.docker_info_interval_s)}, "
        f"GPU {_every(config.gpu_interval_s)} |",
        f"| Results | `{config.results_dir}` |",
    ]
    backends = sorted({run.backend for run in result.runs})
    lines.append(f"| Harbor backend | {', '.join(backends) or '-'} |")
    for key, value in environment.items():
        if key in ("static_capacity",):
            continue
        lines.append(f"| {key} | {value} |")
    lines.append("")

    lines += ["## Recommendation", ""]
    if rec.level is None:
        lines.append(f"**No level can be recommended** (rule `{rec.rule}`).")
    else:
        lines.append(
            f"**Recommended concurrency from this sweep: {rec.level}** (rule `{rec.rule}`)."
        )
    if rec.needs_attention:
        lines.append("")
        lines.append("This result needs attention: read the gates below before using it.")
    lines.append("")
    for note in rec.explanation:
        lines.append(f"- {note}")
    crit = rec.criteria
    lines += [
        "",
        f"Criteria: throughput within {crit.throughput_tolerance:.0%} of the best eligible level; "
        f"at most {crit.max_infra_errors} infrastructure errors, {crit.max_timeouts} timeouts and "
        f"{crit.max_wrong_rewards} wrong rewards per level; peak memory at most "
        f"{crit.memory_ceiling_bytes / GIB:.2f} GiB (VM {crit.vm_memory_bytes / GIB:.2f} GiB minus "
        f"{crit.memory_headroom_bytes / GIB:.2f} GiB headroom); swap growth at most "
        f"{crit.max_swap_growth_bytes / MIB:.0f} MiB"
        + (
            f"; p95 CPU at most {crit.max_cpu_p95_percent:.0f}%"
            if crit.max_cpu_p95_percent is not None
            else ""
        )
        + f"; baseline {crit.baseline_level}"
        + (
            "; a raise needs non-overlapping 95% intervals."
            if crit.require_significant_gain
            else "."
        ),
        "",
    ]
    static = environment.get("static_capacity")
    if isinstance(static, Mapping):
        lines += [
            "Declared limits of the real benchmark (independent of this sweep): "
            f"{static.get('cpus_per_trial')} CPUs and {static.get('memory_mb_per_trial')} MiB per trial allow at most "
            f"{static.get('by_memory')} concurrent trials by memory and {static.get('by_cpu')} by CPU. "
            "Use the smallest of the sweep's recommendation, this bound and, for paid runs, the rate-limit bound "
            "(`python -m cascadebench.profiling rate-limit ...`).",
            "",
        ]

    lines += [
        "## Per level",
        "",
        "Throughput counts trials that finished without an exception and with the expected reward, per minute "
        "of job wall time (Harbor start to exit). CPU is the whole VM (100% = all CPUs busy). Memory is VM "
        "memory in use (total minus available).",
        "",
        "| Level | Repeats | Throughput, trials/min (mean [95% CI]) | Speed-up vs 1 | Wall s (mean) | Correct / planned | Infra errors | Timeouts | Wrong rewards | Agent errors | CPU % p95 / max | Peak mem used GiB | Mem increase GiB | Swap growth MiB | Peak containers |",
        "| ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for r in result.levels:
        lines.append(
            f"| {r.level} | {r.n_repeats} | {_throughput(r)} | {_fmt(r.speedup_vs_level1, 2)} | {r.wall_s_mean:.1f} | "
            f"{r.n_correct} / {r.n_planned} | {r.n_infra_errors} | {r.n_timeouts} | {r.n_wrong_rewards} | "
            f"{r.n_agent_errors} | {_fmt(r.cpu_percent_p95)} / {_fmt(r.cpu_percent_max)} | "
            f"{_fmt(r.mem_used_peak_bytes, 2, GIB)} | {_fmt(r.mem_used_increase_peak_bytes, 2, GIB)} | "
            f"{_fmt(r.swap_growth_bytes, 1, MIB)} | {_fmt(r.containers_peak, 0)} |"
        )
    lines += [
        "",
        "## Per-trial phase timings (seconds, mean / p95 over all trials of the level)",
        "",
        "`overhead` is trial time outside the four phases (log copies and the `docker compose down` teardown).",
        "",
        "| Level | Environment setup | Agent setup | Agent execution | Verifier | Overhead | Total |",
        "| ---: | --- | --- | --- | --- | --- | --- |",
    ]
    for r in result.levels:
        lines.append(
            f"| {r.level} | {_phase(r, 'environment_setup')} | {_phase(r, 'agent_setup')} | "
            f"{_phase(r, 'agent_execution')} | {_phase(r, 'verifier')} | {_phase(r, 'overhead')} | {_phase(r, 'total')} |"
        )
    lines += [
        "",
        "## Other resources (worst repeat)",
        "",
        "| Level | Load1 max | Busiest core max % | Disk write p95 MB/s | Disk read p95 MB/s | Docker CPU peak % | Docker mem peak MiB | Harbor process tree RSS peak MiB | Processes peak | GPU util max % | Leftover projects |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in result.levels:
        lines.append(
            f"| {r.level} | {_fmt(r.load1_max, 2)} | {_fmt(r.cpu_core_percent_max)} | "
            f"{_fmt(r.disk_write_p95_bytes_per_s, 1, 1e6)} | {_fmt(r.disk_read_p95_bytes_per_s, 1, 1e6)} | "
            f"{_fmt(r.docker_cpu_percent_peak)} | {_fmt(r.docker_mem_peak_bytes, 1, MIB)} | "
            f"{_fmt(r.harbor_rss_peak_bytes, 1, MIB)} | {_fmt(r.harbor_processes_peak, 0)} | "
            f"{_fmt(r.gpu_util_max, 0)} | {r.leftover_projects} |"
        )
    lines += [
        "",
        "## Gates",
        "",
        "| Level | Eligible | Within tolerance of best | Reasons |",
        "| ---: | --- | --- | --- |",
    ]
    for verdict in rec.verdicts:
        reasons = "; ".join(verdict.reasons) or "-"
        lines.append(
            f"| {verdict.level} | {'yes' if verdict.eligible else 'no'} | "
            f"{'yes' if verdict.within_tolerance else 'no'} | {reasons} |"
        )
    lines += [
        "",
        "## Runs",
        "",
        "| Job | Level | Round | Wall s | Correct / planned | Trials/min | Exit | Interrupted | Exceptions | Error |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | --- | --- | --- |",
    ]
    for run in sorted(result.runs, key=lambda r: r.started_unix):
        exceptions = ", ".join(f"{k} x{v}" for k, v in run.exception_types.items()) or "-"
        lines.append(
            f"| `{run.job_name}` | {run.level} | {run.repeat} | {run.wall_s:.1f} | {run.n_correct} / {run.n_planned} | "
            f"{run.throughput_per_min:.2f} | {run.exit_code} | {run.interrupted or '-'} | {exceptions} | "
            f"{(run.error or '-').replace('|', '/')} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_sweep_report(
    results_dir: Path, config: SweepConfig, result: SweepResult, environment: Mapping[str, Any]
) -> None:
    """Write ``summary.json`` and ``summary.md`` (atomically replaced)."""
    payload = {
        "sweep_id": config.sweep_id,
        "representative": config.representative,
        "note": config.note,
        "config": config.to_dict(),
        "environment_at_start": dict(environment),
        **result.to_dict(),
    }
    for name, text in (
        ("summary.json", json.dumps(payload, indent=2, default=str) + "\n"),
        ("summary.md", render_markdown(config, result, environment)),
    ):
        target = Path(results_dir) / name
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(target)
