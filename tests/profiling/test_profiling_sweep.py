"""Sweep driver: planning, per-run measurement, aggregation with confidence intervals,
resume, and the report, all with a fake job runner and fake readers (no Docker)."""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any

import pytest

from cascadebench.profiling.harbor_adapter import HarborJobSpec, JobRun, load_trial
from cascadebench.profiling.recommend import GIB, MIB, RecommendationCriteria
from cascadebench.profiling.report import render_markdown, write_sweep_report
from cascadebench.profiling.sampler import ResourceSampler
from cascadebench.profiling.sweep import (
    LevelRun,
    SweepConfig,
    aggregate_level,
    expand_task_paths,
    load_runs,
    measure_run,
    plan_runs,
    run_sweep,
    summarize_sweep,
)


def _tasks(root: Path, names=("pf-cpu", "pf-mem")) -> tuple[Path, ...]:
    paths = []
    for name in names:
        path = root / "tasks" / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "task.toml").write_text("", encoding="utf-8")
        paths.append(path)
    return tuple(paths)


def _config(tmp_path: Path, **kwargs: Any) -> SweepConfig:
    defaults: dict[str, Any] = {
        "task_paths": _tasks(tmp_path),
        "results_dir": tmp_path / "results",
        "levels": (1, 2, 4),
        "trials_per_level": 4,
        "repeats": 2,
        "sweep_id": "test",
        "cooldown_s": 0.0,
    }
    defaults.update(kwargs)
    return SweepConfig(**defaults)


# --------------------------------------------------------------------------- config and plan


def test_plan_alternates_direction_between_rounds(tmp_path: Path) -> None:
    config = _config(tmp_path, levels=(4, 1, 2), repeats=3)
    plan = plan_runs(config)
    assert [(p.round, p.level) for p in plan] == [
        (1, 1), (1, 2), (1, 4),
        (2, 4), (2, 2), (2, 1),
        (3, 1), (3, 2), (3, 4),
    ]  # fmt: skip
    assert plan[0].job_name == "pf-sweep-test-c01-r1"
    assert plan[3].job_name == "pf-sweep-test-c04-r2"
    assert len({p.job_name for p in plan}) == len(plan)


def test_plan_ascending_and_shuffled_are_deterministic(tmp_path: Path) -> None:
    ascending = plan_runs(_config(tmp_path, order="ascending"))
    assert [p.level for p in ascending] == [1, 2, 4, 1, 2, 4]
    shuffled = plan_runs(
        _config(tmp_path, order="shuffled", seed=7, repeats=4, levels=(1, 2, 4, 6, 8))
    )
    again = plan_runs(
        _config(tmp_path, order="shuffled", seed=7, repeats=4, levels=(1, 2, 4, 6, 8))
    )
    assert shuffled == again
    for round_index in range(1, 5):
        assert sorted(p.level for p in shuffled if p.round == round_index) == [1, 2, 4, 6, 8]


def test_config_validation_and_defaults(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config.n_samples == 2
    assert config.expected_reward == 1.0
    assert config.jobs_dir == (tmp_path / "results" / "jobs").resolve()
    assert config.tmp_dir == (tmp_path / "results" / "tmp").resolve()
    assert _config(tmp_path, agent="nop").expected_reward == 0.0
    with pytest.raises(ValueError, match="multiple of the number of tasks"):
        _config(tmp_path, trials_per_level=3)
    with pytest.raises(ValueError, match="agent must be one of"):
        _config(tmp_path, agent="claude-code")
    with pytest.raises(ValueError, match="pf-"):
        _config(tmp_path, job_prefix="sweep")
    with pytest.raises(ValueError, match="distinct"):
        _config(tmp_path, levels=(2, 2))
    assert SweepConfig.from_dict(config.to_dict()) == config
    generated = _config(tmp_path, sweep_id="")
    assert generated.sweep_id.endswith("Z")


def test_expand_task_paths(tmp_path: Path) -> None:
    tasks = _tasks(tmp_path, ("pf-b", "pf-a"))
    (tmp_path / "tasks" / "README.md").write_text("not a task")
    (tmp_path / "tasks" / "notes").mkdir()
    assert expand_task_paths([tmp_path / "tasks"]) == tuple(sorted(tasks))
    assert expand_task_paths([tasks[0]]) == (tasks[0].resolve(),)
    with pytest.raises(ValueError, match="no task directories"):
        expand_task_paths([tmp_path / "tasks" / "notes"])
    with pytest.raises(ValueError, match="not a directory"):
        expand_task_paths([tmp_path / "missing"])
    with pytest.raises(ValueError, match="more than once"):
        expand_task_paths([tasks[0], tasks[0]])


# --------------------------------------------------------------------------- one run


def _job(
    tmp_path: Path,
    write_trial,
    *,
    level: int,
    wall_s: float,
    rewards: list[float | None],
    name: str = "pf-job",
    exceptions: list[str | None] | None = None,
    planned: int | None = None,
) -> JobRun:
    tasks = _tasks(tmp_path, ("pf-cpu",))
    n = planned if planned is not None else len(rewards)
    spec = HarborJobSpec(
        task_paths=tasks,
        agent="oracle",
        job_name=name,
        jobs_dir=tmp_path / "jobs",
        n_concurrent=level,
        n_samples=n,
    )
    trials = []
    for index, reward in enumerate(rewards):
        exception = (exceptions or [None] * len(rewards))[index]
        path = write_trial(
            spec.job_dir,
            f"pf-cpu__{index:07d}",
            reward=reward,
            exception_type=exception,
            env_s=2.0,
            agent_s=10.0 + index,
            verifier_s=6.0,
            total_s=22.0 + index,
        )
        trials.append(load_trial(path))
    return JobRun(
        spec=spec,
        backend="fake",
        backend_note="",
        wall_s=wall_s,
        exit_code=0,
        interrupted=None,
        error=None,
        trials=tuple(trials),
        incomplete_trials=(),
        started_unix=1000.0,
        finished_unix=1000.0 + wall_s,
    )


def _host(mem_used: int, swap_used: int, cpu: float) -> dict[str, Any]:
    return {
        "source": "host",
        "t_unix": 0.0,
        "t_rel_s": 0.0,
        "cpu_percent": cpu,
        "mem_used_bytes": mem_used,
        "swap_used_bytes": swap_used,
        "load1": 1.0,
    }


def test_measure_run_hand_computed(tmp_path: Path, write_trial) -> None:
    # 5 planned, 4 results: correct, correct, wrong reward, infrastructure error; 1 missing
    job = _job(
        tmp_path,
        write_trial,
        level=2,
        wall_s=60.0,
        rewards=[1.0, 1.0, 0.0, None],
        exceptions=[None, None, None, "RuntimeError"],
        planned=5,
    )
    records = [
        {"source": "sampler", "event": "start"},
        _host(10 * GIB, 100 * MIB, 20.0),
        _host(12 * GIB, 150 * MIB, 60.0),
        _host(11 * GIB, 120 * MIB, 40.0),
        {"source": "host", "error": "RuntimeError: x"},
        {"source": "docker", "containers": 2, "cpu_percent": 150.0, "mem_bytes": 5 * MIB},
        {"source": "mark", "label": "job_end"},
    ]
    run = measure_run(
        job, records, level=2, repeat=1, expected_reward=1.0, sampler_errors={"host": 1}
    )
    assert (run.n_planned, run.n_results, run.n_correct, run.n_missing) == (5, 4, 2, 1)
    assert (run.n_infra_errors, run.n_wrong_rewards, run.n_timeouts, run.n_agent_errors) == (
        2,
        1,
        0,
        0,
    )
    assert run.throughput_per_min == 2.0  # 2 correct in 1 minute
    assert run.completed_per_min == 4.0
    assert run.exception_types == {"RuntimeError": 1}
    assert run.mem_used_start_bytes == 10 * GIB
    assert (run.swap_used_start_bytes, run.swap_growth_bytes) == (100 * MIB, 50 * MIB)
    assert run.resource("host.mem_used_bytes", "max") == 12 * GIB
    assert run.resource("host.cpu_percent", "mean") == 40.0
    assert run.resource("docker.containers", "max") == 2
    assert run.resource("nothing.here", "max") is None
    assert run.phase_values["agent_execution"] == [10.0, 11.0, 12.0, 13.0]
    assert run.phase_values["total"] == [22.0, 23.0, 24.0, 25.0]
    assert run.trial_span_s == pytest.approx(25.0)  # all trials start at the same instant here
    assert run.sampler_errors == {"host": 1}
    assert LevelRun.from_dict(json.loads(json.dumps(run.to_dict()))) == run


def _level_run(level: int, repeat: int, throughput: float, **kwargs: Any) -> LevelRun:
    values: dict[str, Any] = {
        "level": level, "repeat": repeat, "job_name": f"pf-j-c{level}-r{repeat}", "backend": "fake",
        "wall_s": 60.0, "n_planned": 8, "n_results": 8, "n_correct": 8, "n_infra_errors": 0, "n_missing": 0,
        "n_timeouts": 0, "n_agent_errors": 0, "n_wrong_rewards": 0, "throughput_per_min": throughput,
        "completed_per_min": throughput, "trial_span_s": 55.0, "exit_code": 0, "interrupted": None,
        "error": None, "started_unix": 1000.0 + 100 * repeat + level, "finished_unix": 1060.0 + 100 * repeat + level,
        "phase_values": {"agent_execution": [10.0, 12.0]},
        "resources": {
            "host.cpu_percent": {"n": 3, "mean": 30.0, "p50": 30.0, "p95": 40.0 + repeat, "min": 20.0, "max": 50.0},
            "host.mem_used_bytes": {"n": 3, "mean": 1.0, "p50": 1.0, "p95": 9.0 * GIB, "min": 1.0, "max": (10 + repeat) * GIB},
        },
        "mem_used_start_bytes": 8 * GIB, "swap_used_start_bytes": 0, "swap_growth_bytes": repeat * MIB,
    }  # fmt: skip
    values.update(kwargs)
    return LevelRun(**values)


def test_aggregate_level_t_interval_hand_computed() -> None:
    runs = [
        _level_run(4, 1, 10.0),
        _level_run(4, 2, 12.0),
        _level_run(4, 3, 14.0, n_infra_errors=1),
    ]
    result = aggregate_level(runs)
    # mean 12, sd 2, se 2 / sqrt(3), t(0.975, df 2) = 4.302652729749464
    half = 4.302652729749464 * 2 / math.sqrt(3)
    assert result.throughput_mean == pytest.approx(12.0)
    assert result.throughput_sd == pytest.approx(2.0)
    assert result.throughput_ci_low == pytest.approx(12.0 - half)
    assert result.throughput_ci_high == pytest.approx(12.0 + half)
    assert result.throughput_ci_low == pytest.approx(7.0317, abs=1e-4)
    assert result.n_repeats == 3 and result.n_planned == 24 and result.n_infra_errors == 1
    assert result.cpu_percent_p95 == 43.0  # worst repeat
    assert result.mem_used_peak_bytes == 13 * GIB
    assert result.mem_used_increase_peak_bytes == 5 * GIB
    assert result.swap_growth_bytes == 3 * MIB
    assert result.phases["agent_execution"]["n"] == 6
    assert result.phases["agent_execution"]["mean"] == 11.0


def test_aggregate_single_repeat_has_no_interval() -> None:
    result = aggregate_level([_level_run(2, 1, 9.0)])
    assert (result.throughput_mean, result.throughput_ci_low, result.throughput_ci_high, result.throughput_sd) == (
        9.0, None, None, None,
    )  # fmt: skip


def test_aggregate_rejects_mixed_levels() -> None:
    with pytest.raises(ValueError, match="several levels"):
        aggregate_level([_level_run(2, 1, 9.0), _level_run(4, 1, 9.0)])
    with pytest.raises(ValueError, match="no runs"):
        aggregate_level([])


def test_summarize_sweep_speedup_and_recommendation() -> None:
    runs = [
        _level_run(level, repeat, base * (1 + 0.01 * repeat))
        for level, base in ((1, 5.0), (2, 9.5), (4, 17.0), (8, 26.0))
        for repeat in (1, 2, 3)
    ]
    criteria = RecommendationCriteria(vm_memory_bytes=32 * GIB)
    result = summarize_sweep(runs, criteria)
    by_level = {r.level: r for r in result.levels}
    assert by_level[1].speedup_vs_level1 == 1.0
    assert by_level[4].speedup_vs_level1 == pytest.approx(3.4, abs=1e-3)
    assert by_level[4].efficiency == pytest.approx(0.85, abs=1e-3)
    assert result.recommendation.level == 8
    assert result.recommendation.rule == "raised"


# --------------------------------------------------------------------------- whole sweep with fakes


def _fake_runner(write_trial, calls: list[str], error_level: int | None = None):
    def run(
        spec: HarborJobSpec, *, tmp_dir, log_path, timeout_s, stop_event, backend, on_process_start
    ) -> JobRun:
        calls.append(spec.job_name)
        on_process_start(12345)
        level = spec.n_concurrent
        trials = []
        for index in range(spec.n_planned):
            exception = "RuntimeError" if level == error_level and index == 0 else None
            reward = None if exception else 1.0
            path = write_trial(
                spec.job_dir, f"pf-cpu__{index:07d}", reward=reward, exception_type=exception
            )
            trials.append(load_trial(path))
        wall = 120.0 / min(level, 4)  # throughput stops growing after level 4
        return JobRun(
            spec=spec,
            backend="fake",
            backend_note="",
            wall_s=wall,
            exit_code=0,
            interrupted=None,
            error=None,
            trials=tuple(trials),
            incomplete_trials=(),
            started_unix=0.0,
            finished_unix=wall,
        )

    return run


def _fake_sampler(primed_reader):
    def build(path: Path, container_filter, pid) -> ResourceSampler:
        assert pid() == 12345 or pid() is None
        reader = primed_reader(
            "host", 0.01, {"mem_used_bytes": 10 * GIB, "swap_used_bytes": 0, "cpu_percent": 30.0}
        )
        return ResourceSampler(path, readers=[reader])

    return build


def test_run_sweep_with_fakes_writes_results_and_resumes(
    tmp_path: Path, write_trial, primed_reader
) -> None:
    config = _config(tmp_path, levels=(1, 2, 4, 8), repeats=2)
    criteria = RecommendationCriteria(vm_memory_bytes=32 * GIB)
    calls: list[str] = []
    result = run_sweep(
        config,
        criteria,
        job_runner=_fake_runner(write_trial, calls),
        sampler_factory=_fake_sampler(primed_reader),
        environment={"vm_memory_gib": 32},
        write_report=write_sweep_report,
        log=lambda message: None,
    )
    assert len(calls) == 8
    assert calls[:4] == [f"pf-sweep-test-c{n:02d}-r1" for n in (1, 2, 4, 8)]
    assert calls[4:] == [f"pf-sweep-test-c{n:02d}-r2" for n in (8, 4, 2, 1)]
    by_level = {r.level: r for r in result.levels}
    # 4 trials per job; wall 120, 60, 30, 30 s -> 2, 4, 8, 8 correct trials per minute
    assert [by_level[n].throughput_mean for n in (1, 2, 4, 8)] == [2.0, 4.0, 8.0, 8.0]
    # both 4 and 8 are best; ties go to the smaller level, which is the baseline
    assert (result.recommendation.level, result.recommendation.rule) == (4, "baseline")
    results_dir = config.results_dir
    assert len(load_runs(results_dir)) == 8
    for name in ("sweep.json", "summary.json", "summary.md"):
        assert (results_dir / name).is_file()
    summary = json.loads((results_dir / "summary.json").read_text())
    assert summary["recommendation"]["level"] == 4 and summary["representative"] is True
    samples = (results_dir / "samples" / "pf-sweep-test-c01-r1.jsonl").read_text().splitlines()
    marks = [json.loads(line)["label"] for line in samples if '"mark"' in line]
    assert marks == ["job_start", "job_end"]

    # same sweep again: everything is recorded, nothing runs
    again_calls: list[str] = []
    again = run_sweep(
        config,
        criteria,
        job_runner=_fake_runner(write_trial, again_calls),
        sampler_factory=_fake_sampler(primed_reader),
        log=lambda message: None,
    )
    assert again_calls == []
    assert again.recommendation.level == 4


def test_run_sweep_errors_gate_levels(tmp_path: Path, write_trial, primed_reader) -> None:
    config = _config(tmp_path, levels=(2, 4, 8), repeats=2)
    criteria = RecommendationCriteria(vm_memory_bytes=32 * GIB, baseline_level=2)
    result = run_sweep(
        config,
        criteria,
        job_runner=_fake_runner(write_trial, [], error_level=4),
        sampler_factory=_fake_sampler(primed_reader),
        log=lambda message: None,
    )
    verdicts = {v.level: v for v in result.recommendation.verdicts}
    assert not verdicts[4].eligible
    assert verdicts[4].reasons == ("2 infrastructure error(s) (allowed 0)",)
    assert result.recommendation.level == 8


def test_run_sweep_stops_before_starting(tmp_path: Path, write_trial, primed_reader) -> None:
    stop = threading.Event()
    stop.set()
    calls: list[str] = []
    with pytest.raises(RuntimeError, match="without any recorded run"):
        run_sweep(
            _config(tmp_path),
            RecommendationCriteria(vm_memory_bytes=32 * GIB),
            job_runner=_fake_runner(write_trial, calls),
            sampler_factory=_fake_sampler(primed_reader),
            stop_event=stop,
            log=lambda message: None,
        )
    assert calls == []


def test_existing_job_dir_gets_a_new_attempt_name(
    tmp_path: Path, write_trial, primed_reader
) -> None:
    config = _config(tmp_path, levels=(1,), repeats=1)
    (config.jobs_dir / "pf-sweep-test-c01-r1").mkdir(parents=True)  # left by a crashed run
    calls: list[str] = []
    run_sweep(
        config,
        RecommendationCriteria(vm_memory_bytes=32 * GIB),
        job_runner=_fake_runner(write_trial, calls),
        sampler_factory=_fake_sampler(primed_reader),
        log=lambda message: None,
    )
    assert calls == ["pf-sweep-test-c01-r1-a2"]

    # resuming again: the "-a2" job counts as the finished run of (level 1, repeat 1)
    again_calls: list[str] = []
    run_sweep(
        config,
        RecommendationCriteria(vm_memory_bytes=32 * GIB),
        job_runner=_fake_runner(write_trial, again_calls),
        sampler_factory=_fake_sampler(primed_reader),
        log=lambda message: None,
    )
    assert again_calls == []


def test_report_marks_non_representative_runs(tmp_path: Path) -> None:
    config = _config(tmp_path, representative=False, note="functional check only")
    runs = [_level_run(1, 1, 5.0), _level_run(2, 1, 9.0)]
    result = summarize_sweep(runs, RecommendationCriteria(vm_memory_bytes=32 * GIB))
    text = render_markdown(
        config,
        result,
        {
            "static_capacity": {
                "cpus_per_trial": 2.0,
                "memory_mb_per_trial": 4096,
                "by_memory": 5,
                "by_cpu": 12,
            }
        },
    )
    assert "NON-REPRESENTATIVE NUMBERS" in text and "functional check only" in text
    assert "allow at most 5 concurrent trials by memory and 12 by CPU" in text
    assert "| 2 | 1 | 9.00 |" in text
