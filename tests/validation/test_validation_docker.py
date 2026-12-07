"""Docker gates against real Harbor runs (oracle and nop agents only; no paid calls).

Run with ``pytest tests/validation -m docker``.  Every test starts containers
through Harbor with at most ``n_concurrent`` (default 4) trials at a time, job
names prefixed ``vg-``, and TMPDIR under .scratch/gates/.  All three can be
changed from the environment without touching what is checked
(``CB_VALIDATION_N_CONCURRENT``, ``CB_VALIDATION_JOB_PREFIX``,
``CB_VALIDATION_SCRATCH``; see conftest.py), for example::

    CB_VALIDATION_JOB_PREFIX=fx CB_VALIDATION_N_CONCURRENT=2 \\
        CB_VALIDATION_SCRATCH=.scratch/fix2/pytest pytest tests/validation -m docker
"""

from __future__ import annotations

from pathlib import Path

import pytest
from validation_defects import BY_NAME

from cascadebench.validation import REGISTRY, Level, Status, ValidationSettings, Validator

pytestmark = [pytest.mark.docker, pytest.mark.slow]

DOCKER_IDS = [g.id for g in REGISTRY.select(Level.TASK) if g.needs_docker]


def test_smoke_task_passes_every_docker_gate_and_is_served_from_cache_after(
    repo_root: Path, workspace: Path, operational: dict[str, object]
) -> None:
    validator = Validator(
        ValidationSettings(**operational),
        root=repo_root,
        work_dir=workspace / "work",
        cache_dir=workspace / "cache",
        controls_dir=repo_root / "controls",
        docker=True,
    )
    task = repo_root / "tasks/smoke/hello-smoke"
    report = validator.validate_task(task, DOCKER_IDS)
    statuses = {o.gate.id: o.result.status for o in report.outcomes if o.gate.id in DOCKER_IDS}
    assert statuses == dict.fromkeys(DOCKER_IDS, Status.PASS), {
        o.gate.id: o.result.message for o in report.outcomes if o.result.status is not Status.PASS
    }
    assert report.outcome("T02a").result.evidence["rewards"] == [1.0, 1.0, 1.0]
    assert report.outcome("T03a").result.evidence["rewards"] == [0.0, 0.0, 0.0]
    assert report.outcome("T04a").result.evidence["kill_rate"] == 1.0
    assert report.outcome("T05a").result.evidence["sources"][0] == "oracle"

    runs = sorted((workspace / "work" / "runs").iterdir())
    again = validator.validate_task(task, DOCKER_IDS)
    assert all(o.cached for o in again.outcomes)
    assert sorted((workspace / "work" / "runs").iterdir()) == runs  # nothing was run again


@pytest.mark.parametrize(
    ("defect", "gates", "must_pass"),
    [
        ("existence-only-test", ["T04a"], []),
        ("wrong-oracle", ["T02a"], []),
        ("network-dependent", ["T02a", "T08c"], ["T02a"]),
        ("tight-timeout", ["T02a", "T09c"], ["T02a"]),
        ("shared-verifier", ["T06b"], []),
    ],
)
def test_docker_gate_catches_its_defect(
    defect, gates, must_pass, make_task, make_validator
) -> None:
    task = make_task(defect)
    report = make_validator(task, docker=True, repeats=1).validate_task(task, gates)
    for gate_id in BY_NAME[defect].dynamic:
        outcome = report.outcome(gate_id)
        assert outcome.result.status is Status.FAIL, (gate_id, outcome.result.message)
    for gate_id in must_pass:
        assert report.status_of(gate_id) is Status.PASS, report.outcome(gate_id).result.message
