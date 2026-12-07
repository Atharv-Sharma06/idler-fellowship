"""``cb analyze``, ``cb status`` and ``cb stop`` on synthetic run directories (no Docker)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import SMOKE, result_row, write_results

import cascadebench.runner as runner
from cascadebench.cli.runs import SEED_NAMESPACE, analysis_seed, find_runner, flock_holders
from cascadebench.runner import ConditionSpec, ExperimentSpec, RunStatus, spec_hash
from cascadebench.seeds import derive_seed


def _spec(attempts: int = 2) -> ExperimentSpec:
    return ExperimentSpec(
        name="cli-analyze",
        tasks=(SMOKE,),
        attempts=attempts,
        conditions=(
            ConditionSpec(id="oracle", agent="oracle"),
            ConditionSpec(id="nop", agent="nop"),
        ),
    )


def _run_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, complete: bool = True, attempts: int = 2
) -> Path:
    spec = _spec(attempts)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "spec.json").write_text(json.dumps(spec.model_dump(mode="json")), encoding="utf-8")
    fake = RunStatus(
        experiment=spec.name,
        run_dir=run_dir,
        spec_hash=spec_hash(spec),
        n_units=0,
        states={"done": 1},
        statuses={},
        by_condition={},
        open_batches=(),
        closed_batches=(),
        damaged_trials=(),
        complete=complete,
    )
    monkeypatch.setattr(runner, "status", lambda _path: fake)
    return run_dir


def _oracle_nop_rows(tasks: int = 3, attempts: int = 2) -> list[dict[str, Any]]:
    rows = []
    for t in range(tasks):
        for a in range(attempts):
            rows.append(result_row(f"task-{t}", "oracle", a, 1.0))
            rows.append(result_row(f"task-{t}", "nop", a, 0.0))
    return rows


def test_analyze_oracle_vs_nop(cli, tmp_path: Path, monkeypatch) -> None:
    run_dir = _run_dir(tmp_path, monkeypatch)
    write_results(run_dir, _oracle_nop_rows())
    result = cli("analyze", str(run_dir), "--pair", "oracle:nop")
    assert result.exit_code == 0, result.output
    document = json.loads((run_dir / "analysis.json").read_text(encoding="utf-8"))
    report = document["report"]
    means = {c["condition"]: c["mean"] for c in report["conditions"]}
    assert means == {"oracle": 1.0, "nop": 0.0}
    counts = {c["condition"]: c["counts"]["n_records"] for c in report["conditions"]}
    assert counts == {"oracle": 6, "nop": 6}
    assert report["comparisons"][0]["diff"] == 1.0
    assert document["rng"]["seed"] == analysis_seed(document["spec_hash"])
    assert document["rng"]["seed"] == derive_seed(int(document["spec_hash"], 16), *SEED_NAMESPACE)
    assert document["n_records"] == 12
    assert "oracle - nop: diff 1.000" in result.output


def test_analysis_is_reproducible_and_the_seed_can_be_overridden(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = _run_dir(tmp_path, monkeypatch)
    write_results(run_dir, _oracle_nop_rows())
    out_a, out_b, out_c = (tmp_path / f"{n}.json" for n in "abc")
    for out in (out_a, out_b):
        assert (
            cli("analyze", str(run_dir), "--pair", "oracle:nop", "--out", str(out)).exit_code == 0
        )
    a, b = (json.loads(p.read_text()) for p in (out_a, out_b))
    a.pop("generated_at"), b.pop("generated_at")
    assert a == b
    assert cli("analyze", str(run_dir), "--seed", "7", "--out", str(out_c)).exit_code == 0
    c = json.loads(out_c.read_text())
    assert c["rng"]["seed"] == 7 and c["rng"]["derivation"] == "given with --seed"


def test_incomplete_runs_and_invalid_trials_need_explicit_choices(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = _run_dir(tmp_path, monkeypatch, complete=False)
    rows = _oracle_nop_rows()
    rows[0] = result_row("task-0", "oracle", 0, None, valid=False)
    write_results(run_dir, rows)
    result = cli("analyze", str(run_dir))
    assert result.exit_code == 1 and "not complete" in result.output
    result = cli("analyze", str(run_dir), "--allow-incomplete")
    assert result.exit_code == 1 and "invalid" in result.output.lower()
    result = cli("analyze", str(run_dir), "--allow-incomplete", "--invalid-policy", "exclude",
                 "--pair", "oracle:nop")  # fmt: skip
    assert result.exit_code == 0, result.output
    document = json.loads((run_dir / "analysis.json").read_text())
    assert document["complete"] is False
    oracle = next(c for c in document["report"]["conditions"] if c["condition"] == "oracle")
    assert oracle["counts"]["n_flagged_invalid"] == 1


def test_analyze_argument_errors(cli, tmp_path: Path, monkeypatch) -> None:
    run_dir = _run_dir(tmp_path, monkeypatch)
    write_results(run_dir, _oracle_nop_rows())
    assert cli("analyze", str(run_dir), "--pair", "oracle").exit_code == 2
    assert cli("analyze", str(run_dir), "--invalid-policy", "zero").exit_code == 2
    result = cli("analyze", str(run_dir), "--pair", "oracle:claude")
    assert result.exit_code == 1 and "claude" in result.output
    (run_dir / "results.jsonl").write_text("", encoding="utf-8")
    assert cli("analyze", str(run_dir)).exit_code == 1


# --------------------------------------------------------------------------- status / stop


def test_flock_holders_parses_proc_locks(tmp_path: Path) -> None:
    target = tmp_path / "runner.lock"
    target.write_text("")
    info = target.stat()
    dev = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    locks = tmp_path / "locks"
    locks.write_text(
        f"1: FLOCK  ADVISORY  WRITE 4242 {dev} 0 EOF\n"
        f"1: -> FLOCK  ADVISORY  WRITE 4343 {dev} 0 EOF\n"
        "2: POSIX  ADVISORY  WRITE 99 00:01:1 0 EOF\n"
    )
    assert flock_holders(target, locks) == [4242]
    assert flock_holders(tmp_path / "missing", locks) == []
    assert flock_holders(target, tmp_path / "no-such-locks") is None


_HOLDER = r"""
import fcntl, os, signal, sys, time, pathlib
d = pathlib.Path(sys.argv[1])
fd = os.open(d / "runner.lock", os.O_RDWR | os.O_CREAT)
fcntl.flock(fd, fcntl.LOCK_EX)
signals = []
signal.signal(signal.SIGINT, lambda *a: signals.append(a[0]))
(d / "ready").write_text("1")
deadline = time.time() + 60
while not (d / "stop.request").exists() and time.time() < deadline:
    time.sleep(0.05)
(d / "stopped").write_text("request" if (d / "stop.request").exists() else "timeout")
(d / "signals").write_text(str(signals))
"""


@pytest.mark.skipif(not Path("/proc/locks").exists(), reason="needs /proc/locks")
def test_stop_signals_the_lock_holder_once_and_waits(cli, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "spec.json").write_text("{}")
    assert cli("stop", str(run_dir)).exit_code == 0  # nothing running: nothing to do
    proc = subprocess.Popen([sys.executable, "-c", _HOLDER, str(run_dir)])
    try:
        deadline = time.time() + 30
        while not (run_dir / "ready").exists() and time.time() < deadline:
            time.sleep(0.05)
        found = find_runner(run_dir)
        assert found.running and found.pid == proc.pid
        result = cli("stop", str(run_dir), "--timeout", "30")
        assert result.exit_code == 0, result.output
        assert f"pid {proc.pid}" in result.output
        proc.wait(timeout=30)
        # cb stop writes the runner's stop request and never signals the runner itself.
        assert (run_dir / "stopped").read_text() == "request"
        assert (run_dir / "signals").read_text() == "[]"
        assert not find_runner(run_dir).running
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_status_of_a_run_directory_reports_the_runner(cli, tmp_path: Path, monkeypatch) -> None:
    run_dir = _run_dir(tmp_path, monkeypatch)
    result = cli("status", str(run_dir))
    assert result.exit_code == 0, result.output
    assert "not running" in result.output and "complete: yes" in result.output
    data = json.loads(cli("status", str(run_dir), "--json").output)
    assert data["complete"] is True and data["runner"]["running"] is False
