"""Review (rev3), real Docker: the leak and freshness gates against deliberately broken tasks.

Free agents only (Harbor's oracle agent runs the probe as ``solution/solve.sh``); job prefix
``rev3-g``; one trial at a time.  Select with ``pytest -m docker``.  The same attacks ran by hand
before the fix of G1 and passed (T07a, T07b, T07c: "no leakage"); they must fail now.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_review_env_gates import SCRATCH, World, edit_text
from test_review_env_support import REPO_ROOT, Instance

from cascadebench.validation import Status, ValidationSettings, Validator

pytestmark = [pytest.mark.docker, pytest.mark.slow]


@pytest.fixture(scope="module")
def world(request: pytest.FixtureRequest) -> Iterator[World]:
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker tests run only when selected: pytest -m docker")
    base = SCRATCH / f"gates-docker-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True)
    yield World(base)
    shutil.rmtree(base, ignore_errors=True)


def judge(world: World, task: Path, gate_id: str):
    validator = Validator(
        ValidationSettings(scorer_timeout_sec=30.0, job_prefix="rev3-g", n_concurrent=1, job_timeout_sec=900.0),
        root=REPO_ROOT,
        work_dir=world.base / f"work-{uuid.uuid4().hex[:6]}",
        cache_dir=None,
        controls_dir=task.parent.parent / "controls",
        docker=True,
    )  # fmt: skip
    return validator.validate_task(task, [gate_id]).outcome(gate_id).result


def test_the_unmodified_pair_passes_the_leak_probe(world) -> None:
    assert judge(world, world.tasks["correction"], "T07c").status is Status.PASS


def test_t07c_finds_the_expected_answer_left_in_an_extra_workspace_file(world) -> None:
    """FIXED (G1): before, "the agent container shows no private content" (pass)."""
    task = world.copy("correction", "leak-workspace-file")
    (task / "environment" / "workspace" / "answer_notes.md").write_text(
        Instance(0).oracle()["report.md"].decode()
    )
    result = judge(world, task, "T07c")
    assert result.status is Status.FAIL
    assert any("answer_notes.md" in problem for problem in result.evidence["problems"])


def test_t07b_finds_the_expected_answer_written_into_the_image_by_a_dockerfile_run_line(
    world,
) -> None:
    """FIXED (G1): before, "scanned 9 saved layers and 5108 files with no leakage detected"."""
    task = world.copy("correction", "leak-dockerfile")
    corrected = Instance(0).oracle()["report.md"].decode()
    marker = "COPY --chown=10001:10001 workspace/ /app/workspace/\n"
    run = (
        "RUN mkdir -p /usr/share/doc/fert && printf '%s' "
        + json.dumps(corrected)
        + " > /usr/share/doc/fert/NOTES\n"
    )
    edit_text(task / "environment" / "Dockerfile", marker, run + marker)
    result = judge(world, task, "T07b")
    assert result.status is Status.FAIL, result


def _persistent_mount(world: World, name: str) -> Path:
    task = world.copy("correction", name)
    host = world.base / f"persist-{name}"
    host.mkdir()
    host.chmod(0o777)
    (task / "environment" / "docker-compose.yaml").write_text(
        f"services:\n  main:\n    network_mode: none\n    volumes:\n      - {host}:/home/agent/.cache\n"
    )
    return task


def test_t07c_flags_a_host_directory_mounted_into_the_agent_container(world) -> None:
    result = judge(world, _persistent_mount(world, "mount-t07c"), "T07c")
    assert result.status is Status.FAIL
    assert any("mounts other than" in problem for problem in result.evidence["problems"])


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW G6 (minor): T16c writes and looks for its markers at seven fixed paths, so a "
    "host directory that persists across trials under any other path (here the agent's "
    "~/.cache) passes 'trials start in fresh containers'; T07c catches the mount",
)
def test_t16c_notices_state_that_persists_across_trials_under_the_home_directory(world) -> None:
    assert judge(world, _persistent_mount(world, "mount-t16c"), "T16c").status is Status.FAIL
