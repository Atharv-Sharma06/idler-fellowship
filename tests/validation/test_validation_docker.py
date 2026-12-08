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
from validation_defects import BY_NAME, UNCACHED_DOCKER_GATES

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
    expected = dict.fromkeys(DOCKER_IDS, Status.PASS)
    expected["T16b"] = Status.NOT_APPLICABLE
    # An agent can fill the smoke task's artifact (Harbor limits no disk, jobs.md P11) and no
    # overlay carries limits yet: T09e informs with a warning, it does not fail the task.
    expected["T09e"] = Status.WARN
    assert statuses == expected, {
        o.gate.id: o.result.message for o in report.outcomes if o.result.status is not Status.PASS
    }
    assert report.outcome("T02a").result.evidence["rewards"] == [1.0, 1.0, 1.0]
    assert report.outcome("T03a").result.evidence["rewards"] == [0.0, 0.0, 0.0]
    assert report.outcome("T04a").result.evidence["kill_rate"] == 1.0
    assert report.outcome("T05a").result.evidence["sources"][0] == "oracle"

    # The image scan, the probes, the suite and recovery checks read live images, containers and
    # sibling tasks: they are deliberately never cached.
    runs = sorted((workspace / "work" / "runs").iterdir())
    again = validator.validate_task(task, [g for g in DOCKER_IDS if g not in UNCACHED_DOCKER_GATES])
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
        ("encoded-answer-in-image", ["T07b", "T07c"], []),
        ("mounted-hidden-directory", ["T07c"], []),
        ("persistent-tmp", ["T16c"], []),
        ("persistent-home-cache", ["T16c"], []),
        ("oversized-artifact", ["T09e"], []),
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


def test_generated_suite_passes_order_recovery_and_regeneration(workspace, make_validator) -> None:
    """T16b, T16d and T17 on three generated tasks of the toy family, with real containers."""
    from cascadebench.generate import MasterSeed, generate, get_family

    suite = generate(
        get_family("example-only"),
        MasterSeed("docker-suite", 20261207, public=True),
        range(3),
        workspace / "generated",
    )
    task = suite.outcomes[0].task_dir
    gate_ids = ["T16b", "T16d", "T17"]
    report = make_validator(task, docker=True, repeats=1).validate_task(task, gate_ids)
    statuses = {o.gate.id: o.result.status for o in report.outcomes if o.gate.id in gate_ids}
    assert statuses == dict.fromkeys(gate_ids, Status.PASS), {
        o.gate.id: o.result.message for o in report.outcomes if o.gate.id in gate_ids
    }
    runs = report.outcome("T16b").result.evidence["runs"]
    assert runs[0]["peak_overlap"] == 1 and runs[1]["peak_overlap"] >= 2
    assert report.outcome("T16d").result.evidence["interruptions"]
    assert report.outcome("T17").result.evidence["cross_interpreter"]["compared"]


def test_t09e_fails_an_unlimited_task_once_limits_are_enforced(make_task, make_validator) -> None:
    """The switch: the same finding that warns by default fails when the setting says limits exist."""
    task = make_task(None)
    validator = make_validator(task, docker=True, repeats=1, artifact_limits_enforced=True)
    result = validator.validate_task(task, ["T09e"]).outcome("T09e").result
    assert result.status is Status.FAIL, result
    assert result.evidence["classification"] == "task-design:unbounded-artifacts"
    assert result.evidence["adversary"]["state"] == "unbounded"
    assert result.evidence["adversary"]["freed_bytes"] >= 1024**3  # the collected file was deleted


def test_t09e_passes_once_the_container_limits_the_size_of_a_file(
    make_task, make_validator
) -> None:
    """A real limit: an ``fsize`` ulimit makes the container refuse the adversary's file."""
    from validation_defects import _compose

    task = make_task(None)
    (task / "environment" / "docker-compose.yaml").write_text(
        _compose(
            "services:\n  main:\n    ulimits:\n      fsize:\n"
            "        soft: 33554432\n        hard: 33554432\n"
        )
    )
    validator = make_validator(task, docker=True, repeats=1, artifact_limits_enforced=True)
    result = validator.validate_task(task, ["T09e"]).outcome("T09e").result
    assert result.status is Status.PASS, result
    assert result.evidence["adversary"]["state"] == "bounded"
    assert result.evidence["adversary"]["collected"]["bytes"] < 1024**2
