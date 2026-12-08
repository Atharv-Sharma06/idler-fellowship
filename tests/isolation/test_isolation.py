import json
from pathlib import Path

import pytest

from cascadebench.generate._pure import _ISOLATED_COMPOSE
from cascadebench.isolation import prepare_probe, verify_probe


@pytest.fixture
def task(tmp_path: Path) -> Path:
    source = tmp_path / "task"
    environment = source / "environment"
    environment.mkdir(parents=True)
    (environment / "docker-compose.yaml").write_bytes(_ISOLATED_COMPOSE)
    (environment / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (source / "task.toml").write_text(
        '[agent]\nuser = "agent"\n[verifier]\nenvironment_mode = "separate"\n',
        encoding="utf-8",
    )
    return source


def test_probe_reuses_only_environment(task: Path, tmp_path: Path) -> None:
    (task / "instruction.md").write_text("original task\n", encoding="utf-8")
    (task / "tests").mkdir()
    (task / "tests" / "expected.txt").write_text("original hidden fixture\n", encoding="utf-8")

    probe = prepare_probe(task, tmp_path / "probe")
    assert (probe / "instruction.md").read_text(encoding="utf-8") == "Check the network boundary.\n"
    assert (probe / "environment" / "Dockerfile").read_bytes() == (
        task / "environment" / "Dockerfile"
    ).read_bytes()
    assert not (probe / "tests" / "expected.txt").exists()


@pytest.mark.parametrize(
    "overlay",
    [
        "services: {main: {network_mode: bridge}}",
        "services: {main: {network_mode: none}, extra: {image: alpine}}",
        "services: {main: {network_mode: none, volumes: [/var/run/docker.sock]}}",
        # the network-only overlay of earlier versions lacks the resource limits: no longer the
        # framework's overlay, so the probe refuses it
        "services:\n  main:\n    network_mode: none\n",
    ],
)
def test_probe_refuses_unisolated_overlay(task: Path, tmp_path: Path, overlay: str) -> None:
    (task / "environment" / "docker-compose.yaml").write_text(overlay, encoding="utf-8")
    with pytest.raises(ValueError, match="single-service"):
        prepare_probe(task, tmp_path / "probe")


@pytest.mark.parametrize(
    ("requests", "exception", "reward", "passes"),
    [
        ([1, 2], None, 1.0, True),
        ([1, 2], None, 0.0, False),
        ([1, 2], {"exception_type": "AgentTimeoutError"}, 1.0, False),
        ([1], None, 1.0, False),
    ],
)
def test_boundary_requires_complete_positive_evidence(
    tmp_path: Path, requests: list[int], exception: dict | None, reward: float, passes: bool
) -> None:
    trial = tmp_path / "trial"
    trial.mkdir()
    (trial / "result.json").write_text(
        json.dumps(
            {"exception_info": exception, "verifier_result": {"rewards": {"reward": reward}}}
        ),
        encoding="utf-8",
    )
    if passes:
        verify_probe(tmp_path, requests)
    else:
        with pytest.raises(RuntimeError):
            verify_probe(tmp_path, requests)
