"""Command line: rate-limit arithmetic, the sweep plan, and recomputing a recommendation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cascadebench.profiling.cli import main
from cascadebench.profiling.harbor_adapter import JobRun, load_trial
from cascadebench.profiling.recommend import GIB, RecommendationCriteria
from cascadebench.profiling.report import write_sweep_report
from cascadebench.profiling.sampler import ResourceSampler
from cascadebench.profiling.sweep import SweepConfig, run_sweep


def _task(root: Path, name: str = "pf-cpu") -> Path:
    path = root / "tasks" / name
    path.mkdir(parents=True, exist_ok=True)
    (path / "task.toml").write_text("", encoding="utf-8")
    return path


def test_rate_limit_command(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "rate-limit",
            "--rpm", "4000", "--itpm", "500000", "--otpm", "100000",
            "--requests-per-min", "4", "--input-tokens-per-min", "8200", "--output-tokens-per-min", "2400",
        ]
    )  # fmt: skip
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["max_concurrency"], data["binding"]) == (41, "otpm")
    assert data["per_limit"]["rpm"] == 1000.0


def test_sweep_dry_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _task(tmp_path, "pf-a")
    _task(tmp_path, "pf-b")
    code = main(
        [
            "sweep", "--tasks", str(tmp_path / "tasks"), "--levels", "1,4", "--trials-per-level", "4",
            "--repeats", "2", "--sweep-id", "plan", "--results-dir", str(tmp_path / "r"), "--dry-plan",
        ]
    )  # fmt: skip
    assert code == 0
    out = capsys.readouterr().out
    assert "4 jobs of 4 trials each" in out
    assert (
        out.index("pf-sweep-plan-c01-r1")
        < out.index("pf-sweep-plan-c04-r1")
        < out.index("pf-sweep-plan-c04-r2")
    )
    assert not (tmp_path / "r" / "runs.jsonl").exists()


def test_sweep_rejects_bad_levels(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["sweep", "--levels", "1,x", "--dry-plan"])
    assert "comma-separated integers" in capsys.readouterr().err


def test_recommend_recomputes_with_new_criteria(
    tmp_path: Path, write_trial, primed_reader, capsys
) -> None:
    config = SweepConfig(
        task_paths=(_task(tmp_path),), results_dir=tmp_path / "results", levels=(4, 8),
        trials_per_level=2, repeats=2, sweep_id="cli", cooldown_s=0.0,
    )  # fmt: skip

    def runner(
        spec, *, tmp_dir, log_path, timeout_s, stop_event, backend, on_process_start
    ) -> JobRun:
        trials = tuple(
            load_trial(write_trial(spec.job_dir, f"pf-cpu__{i:07d}")) for i in range(spec.n_planned)
        )
        wall = {4: 60.0, 8: 50.0}[spec.n_concurrent]  # 2.0 vs 2.4 trials per minute
        return JobRun(spec, "fake", "", wall, 0, None, None, trials, (), 0.0, wall)

    def sampler(path, container_filter, pid):
        values = {"mem_used_bytes": 2 * GIB, "swap_used_bytes": 0}
        return ResourceSampler(path, readers=[primed_reader("host", 0.01, values)])

    criteria = RecommendationCriteria(vm_memory_bytes=32 * GIB)
    result = run_sweep(
        config, criteria, job_runner=runner, sampler_factory=sampler,
        write_report=write_sweep_report, log=lambda m: None,
    )  # fmt: skip
    # 8 is 20 % better and its zero-width interval lies above 4's
    assert result.recommendation.level == 8

    code = main(
        [
            "recommend",
            "--results-dir",
            str(config.results_dir),
            "--vm-memory-gib",
            "32",
            "--tolerance",
            "0.25",
            "--write",
        ]
    )
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    # with 25 % tolerance level 4 (2.0 >= 0.75 * 2.4) is good enough: stay at the baseline
    assert (data["level"], data["rule"]) == (4, "baseline")
    summary = json.loads((config.results_dir / "summary.json").read_text())
    assert summary["recommendation"]["level"] == 4
    assert summary["recommendation"]["criteria"]["throughput_tolerance"] == 0.25
