"""Profiling task generator: expected values, determinism, committed files, and the real
solve.sh and test.sh scripts run on the host with small parameters (no Docker)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from cascadebench.profiling.taskgen import (
    BASE_IMAGE,
    TASK_NAMES,
    ProfilingTaskParams,
    check_tasks,
    expected_results,
    io_digest,
    lcg_value,
    main,
    mem_checksum,
    render_tasks,
    write_tasks,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "tasks" / "profiling"
SMALL = ProfilingTaskParams(
    cpu_seconds=1.0, cpu_iterations_per_second=5000, mem_mb=2, mem_hold_s=0, io_mb=1, io_files=4
)


def _naive_lcg(a: int, c: int, m: int, x: int, n: int) -> int:
    for _ in range(n):
        x = (a * x + c) % m
    return x


@pytest.mark.parametrize("n", [0, 1, 2, 3, 17, 1000, 65537])
def test_lcg_jump_matches_loop(n: int) -> None:
    assert lcg_value(48271, 12345, 67108859, 20261205, n) == _naive_lcg(
        48271, 12345, 67108859, 20261205, n
    )


def test_lcg_matches_value_measured_with_mawk() -> None:
    # mawk 1.3.4 on this workstation, 2026-12-05: 200,000,000 steps from 20261205 gave 45449664
    assert lcg_value(48271, 12345, 67108859, 20261205, 200_000_000) == 45449664


@pytest.mark.parametrize("mb", [1, 2, 3])
def test_mem_checksum_matches_brute_force(mb: int) -> None:
    buffer = bytearray(b"\x01" * (mb * 1024 * 1024))
    for page, offset in enumerate(range(0, len(buffer), 4096)):
        buffer[offset] = page % 256
    assert mem_checksum(mb) == sum(buffer) % 2**32


def test_mem_checksum_matches_value_measured_with_perl() -> None:
    # perl 5.40 probe on this workstation, 2026-12-05, 1024 MiB: checksum=1106903040
    assert mem_checksum(1024) == 1106903040


def test_io_digest_matches_direct_construction() -> None:
    params = replace(SMALL, io_mb=1, io_files=4, io_pattern="abc")
    line = b"abc\n"
    size = 1024 * 1024 // 4
    content = (line * (size // 4 + 1))[:size]
    assert io_digest(params) == hashlib.sha256(content * 4).hexdigest()


def test_rendering_is_deterministic_ascii_lf() -> None:
    first = render_tasks()
    assert first == render_tasks()
    for path, (content, mode) in first.items():
        assert content.isascii() and "\r" not in content, path
        assert mode == (0o755 if path.endswith(".sh") else 0o644)
    assert set(first) == {"README.md"} | {
        f"{name}/{rel}"
        for name in TASK_NAMES
        for rel in (
            "task.toml",
            "instruction.md",
            "README.md",
            ".gitignore",
            "environment/Dockerfile",
            "solution/solve.sh",
            "tests/test.sh",
            "tests/expected_result.txt",
        )
    }


def test_committed_tasks_are_up_to_date() -> None:
    assert check_tasks(COMMITTED) == []


@pytest.mark.parametrize("name", TASK_NAMES)
def test_task_toml_contract(name: str) -> None:
    config = tomllib.loads((COMMITTED / name / "task.toml").read_text())
    assert config["schema_version"] == "1.4"
    assert config["artifacts"] == ["/app/result.txt"]
    assert config["task"]["name"] == f"cascadebench-profiling/{name}"
    assert config["verifier"]["environment_mode"] == "separate"
    assert config["verifier"]["timeout_sec"] == 120.0
    assert config["agent"]["timeout_sec"] >= 120.0
    environment = config["environment"]
    assert environment["network_mode"] == "public"
    assert environment["cpus"] == 1
    assert environment["build_timeout_sec"] == 600.0
    expected_memory = 1536 if name == "pf-mem" else 512
    assert environment["memory_mb"] == expected_memory


def test_task_names_are_unique() -> None:
    names = [
        tomllib.loads((COMMITTED / n / "task.toml").read_text())["task"]["name"] for n in TASK_NAMES
    ]
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("name", TASK_NAMES)
def test_build_context_holds_only_a_pinned_dockerfile(name: str) -> None:
    context = COMMITTED / name / "environment"
    assert sorted(p.name for p in context.iterdir()) == ["Dockerfile"]
    from_lines = [
        line
        for line in (context / "Dockerfile").read_text().splitlines()
        if line.startswith("FROM ")
    ]
    assert from_lines == [f"FROM {BASE_IMAGE}"]
    smoke = (
        REPO_ROOT / "tasks" / "smoke" / "hello-smoke" / "environment" / "Dockerfile"
    ).read_text()
    assert f"FROM {BASE_IMAGE}" in smoke.splitlines()
    assert "@sha256:" in BASE_IMAGE
    assert not (COMMITTED / name / "tests" / "Dockerfile").exists()


def test_params_validation() -> None:
    with pytest.raises(ValueError, match="exact double"):
        ProfilingTaskParams(lcg_a=2**30, lcg_m=2**30)
    with pytest.raises(ValueError, match="split evenly"):
        ProfilingTaskParams(io_mb=1, io_files=3)
    with pytest.raises(ValueError, match="io_pattern"):
        ProfilingTaskParams(io_pattern="it's")
    with pytest.raises(ValueError, match="positive"):
        ProfilingTaskParams(cpu_seconds=0)


def test_check_detects_drift(tmp_path: Path) -> None:
    out = tmp_path / "profiling"
    write_tasks(out)
    assert check_tasks(out) == []
    (out / "pf-cpu" / "tests" / "expected_result.txt").write_text("iterations=1\nvalue=2\n")
    (out / "pf-io" / "environment" / "seed.txt").write_text("x")
    (out / "pf-mem" / "solution" / "solve.sh").chmod(0o644)
    (out / "pf-io" / "README.md").unlink()
    assert sorted(check_tasks(out)) == [
        "content differs: pf-cpu/tests/expected_result.txt",
        "executable bit differs: pf-mem/solution/solve.sh",
        "missing: pf-io/README.md",
        "unexpected file: pf-io/environment/seed.txt",
    ]


def test_cli_check_and_write(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "p"
    assert main(["--out", str(out), "--check"]) == 1
    assert main(["--out", str(out)]) == 0
    assert main(["--out", str(out), "--check"]) == 0
    assert "tasks are up to date" in capsys.readouterr().out


# --------------------------------------------------------------------------- real scripts, host

_TOOLS = ("bash", "awk", "perl", "dd", "sha256sum", "yes", "head", "seq", "stat", "find", "cmp")
needs_tools = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in _TOOLS), reason="host lacks a tool the scripts use"
)


def _run(script: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script)],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@needs_tools
@pytest.mark.parametrize("name", TASK_NAMES)
def test_oracle_and_verifier_scripts_on_host(tmp_path: Path, name: str) -> None:
    tasks = tmp_path / "tasks"
    write_tasks(tasks, SMALL)
    app, logs = tmp_path / "app", tmp_path / "logs"
    app.mkdir()
    logs.mkdir()
    env = {
        "PF_APP_DIR": str(app),
        "PF_TESTS_DIR": str(tasks / name / "tests"),
        "PF_REWARD_FILE": str(logs / "reward.txt"),
    }
    # nop: nothing written -> reward 0
    verify = _run(tasks / name / "tests" / "test.sh", env)
    assert verify.returncode == 0, verify.stderr
    assert (logs / "reward.txt").read_text() == "0\n"
    # oracle -> exactly the generator's expected result -> reward 1
    solve = _run(tasks / name / "solution" / "solve.sh", env)
    assert solve.returncode == 0, solve.stderr
    assert (app / "result.txt").read_text() == expected_results(SMALL)[name]
    assert not (app / "pf-io-data").exists()
    assert not (app / "result.txt.partial").exists()
    verify = _run(tasks / name / "tests" / "test.sh", env)
    assert (logs / "reward.txt").read_text() == "1\n", verify.stdout
    # a result that differs in one byte -> reward 0
    (app / "result.txt").write_text(expected_results(SMALL)[name].replace("=", ":", 1))
    _run(tasks / name / "tests" / "test.sh", env)
    assert (logs / "reward.txt").read_text() == "0\n"
    # a symbolic link is not accepted
    (app / "real.txt").write_text(expected_results(SMALL)[name])
    (app / "result.txt").unlink()
    (app / "result.txt").symlink_to(app / "real.txt")
    _run(tasks / name / "tests" / "test.sh", env)
    assert (logs / "reward.txt").read_text() == "0\n"


@needs_tools
def test_verifier_without_fixture_writes_no_reward(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    write_tasks(tasks, SMALL)
    (tasks / "pf-cpu" / "tests" / "expected_result.txt").unlink()
    reward = tmp_path / "reward.txt"
    result = _run(
        tasks / "pf-cpu" / "tests" / "test.sh",
        {
            "PF_APP_DIR": str(tmp_path),
            "PF_TESTS_DIR": str(tasks / "pf-cpu" / "tests"),
            "PF_REWARD_FILE": str(reward),
        },
    )
    assert result.returncode == 2
    assert "fixture" in result.stderr
    assert not reward.exists()
