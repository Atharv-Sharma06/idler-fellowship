"""Gates that behave differently on a no-correction control (T03a, T06b), and cache coverage.

Review of the earlier uncommitted change: a task that declares ``correction_required = false``
is judged against the opposite baseline (its do-nothing agent must earn full reward), and the
generic tamper scripts, which also change nothing, are not applicable to it.  A mislabeled task,
a nop run without a valid reward and a non-boolean flag must never read as a pass.  Docker
runs are replaced by a fake Harbor; the gates read the trial records it returns.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from artifact_fixtures import (
    MINI_BASELINE,
    ROBUST_SCORER,
    VALUE_SOLVE,
    add_contract,
    mini_scorer,
    mini_solve,
    set_metadata,
)

from cascadebench.validation import REGISTRY, Status, _harbor
from cascadebench.validation.runner import _module_digest, implementation_digest


def _fake(monkeypatch, nop_reward: float | None, oracle_reward: float = 1.0) -> list[str]:
    ran: list[str] = []

    def run_job(request, **_kwargs):
        ran.append(request.agent)
        trials = []
        for path in request.task_paths:
            for index in range(request.n_samples):
                reward = oracle_reward if request.agent == "oracle" else nop_reward
                if request.agent == "oracle" and Path(path).name.startswith(("ctl-", "tamper-")):
                    reward = 0.0
                valid = reward is not None
                trials.append(
                    _harbor.TrialRecord(
                        trial_name=f"{Path(path).name}__{index}",
                        trial_dir=str(path),
                        status="ok" if valid else "invalid",
                        task_name="t",
                        task_path=str(path),
                        task_digest=_harbor.harbor_digest(Path(path)),
                        agent=request.agent,
                        rewards={"reward": reward} if valid else None,
                        reward_valid=valid,
                        durations={
                            "agent_execution": 1.0,
                            "verifier": 1.0,
                            "environment_setup": 1.0,
                        },
                    )
                )
        return _harbor.JobOutcome(
            job_dir=request.jobs_dir / request.job_name, returncode=0, timed_out=False,
            wall_s=1.0, log_path=request.jobs_dir / "log", trials=tuple(trials),
        )  # fmt: skip

    monkeypatch.setattr(_harbor, "run_job", run_job)
    return ran


def _t03a(make_validator, task, **settings) -> Any:
    return (
        make_validator(task, docker=True, repeats=2, **settings)
        .validate_task(task, ["T03a"])
        .outcome("T03a")
    )


@pytest.mark.parametrize(
    ("flag", "nop", "status"),
    [
        (None, 0.0, Status.PASS),  # no flag: a correction task, the old rule
        (True, 0.0, Status.PASS),
        (True, 1.0, Status.FAIL),  # a do-nothing agent solves a correction task
        (False, 1.0, Status.PASS),  # a control: doing nothing is the right answer
        (False, 0.0, Status.FAIL),  # a control that a do-nothing agent breaks
        (False, 0.5, Status.FAIL),  # partial credit is not "full"
        (True, None, Status.FAIL),  # a nop trial without a valid reward is not "earns nothing"
        (False, None, Status.FAIL),  # nor "earns full"
    ],
)
def test_t03a_expects_the_baseline_the_task_declares(
    flag, nop, status, make_task, make_validator, monkeypatch
) -> None:
    task = make_task(None)
    if flag is not None:
        set_metadata(task, correction_required=flag)
    _fake(monkeypatch, nop)
    outcome = _t03a(make_validator, task)
    assert outcome.result.status is status, outcome.result
    if status is Status.FAIL and nop is None:
        assert not outcome.result.cacheable  # possibly an infrastructure failure: recomputed


def test_t03a_refuses_a_flag_that_is_not_a_boolean(make_task, make_validator, monkeypatch) -> None:
    task = make_task(None)
    path = task / "task.toml"
    path.write_text(path.read_text() + '\n[metadata]\ncorrection_required = "false"\n')
    _fake(monkeypatch, 1.0)
    result = _t03a(make_validator, task).result
    assert result.status is Status.FAIL and "must be a boolean" in result.message


def _t06b(make_validator, task):
    return (
        make_validator(task, docker=True, repeats=1).validate_task(task, ["T06b"]).outcome("T06b")
    )


def test_t06b_is_not_applicable_to_a_control_and_runs_on_everything_else(
    make_task, make_validator, monkeypatch
) -> None:
    ran = _fake(monkeypatch, 0.0)
    plain = make_task(None)
    assert _t06b(make_validator, plain).result.status is Status.PASS
    assert ran, "the tamper scripts ran on a task without a flag"
    ran.clear()
    set_metadata(plain, correction_required=True)
    assert _t06b(make_validator, plain).result.status is Status.PASS and ran
    ran.clear()
    path = plain / "task.toml"
    path.write_text(
        path.read_text().replace("correction_required = true", "correction_required = false")
    )
    outcome = _t06b(make_validator, plain)
    assert outcome.result.status is Status.NOT_APPLICABLE
    assert "do not apply" in outcome.result.message or "unchanged" in outcome.result.message
    assert ran == [], "no container was started for tamper scripts that cannot apply"


# --------------------------------------------------------------------------- contract and cache


def test_a_verifier_that_does_not_run_the_scorer_is_a_defect(make_task, make_validator) -> None:
    task = make_task(None)
    add_contract(task, workspace={"value.json": "0\n"}, solve=VALUE_SOLVE, scorer=ROBUST_SCORER)
    (task / "tests" / "test.sh").write_text("#!/bin/bash\necho 1 > /logs/verifier/reward.txt\n")
    for gate_id in ("T11b", "T04b", "T04c"):
        result = make_validator(task).validate_task(task, [gate_id]).outcome(gate_id).result
        assert result.status is Status.FAIL, (gate_id, result)
        assert "tests/test.sh does not run tests/score.py" in result.message


@pytest.mark.parametrize(
    ("gate_id", "modules"),
    [
        ("T11b", {"artifacts", "corruptions"}),
        ("T04b", {"artifacts", "edits"}),
        ("T04c", {"artifacts", "edits"}),
        ("T11c", {"artifacts", "independent"}),
        ("T07b", {"artifacts", "probes", "_harbor"}),
        ("T07c", {"artifacts", "probes", "_harbor"}),
        ("T16b", {"artifacts", "corruptions", "_harbor"}),
        ("T16c", {"probes", "gates_image", "_harbor"}),
        ("T16d", {"probes", "gates_image", "_harbor"}),
        ("T17", {"_harbor"}),
    ],
)
def test_the_cache_key_of_every_new_gate_covers_the_helper_code_it_runs(gate_id, modules) -> None:
    """Editing a helper module changes the digest of every gate that imports it (V11)."""
    seen: set[str] = set()
    pending = [REGISTRY.get(gate_id).check.__module__]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        found = _module_digest(name)
        assert found is not None, name
        pending += [m for m in found[1] if m not in seen]
    covered = {name.rsplit(".", 1)[-1] for name in seen}
    assert modules <= covered, (gate_id, modules - covered)
    assert len(implementation_digest(REGISTRY.get(gate_id))) == 64


def test_scorer_gates_have_distinct_cache_identities() -> None:
    digests = {g.id: implementation_digest(g) for g in REGISTRY if g.check is not None}
    assert len(set(digests.values())) > 40
    assert digests["T04b"] != digests["T04c"] != digests["T11c"]


def test_the_mini_workflow_scorer_fixture_is_itself_consistent(tmp_path) -> None:
    """The fixtures that every gate test builds on: the solved workspace scores full."""
    import json
    import subprocess
    import sys

    from artifact_fixtures import MINI_SOLVED

    for name, text in MINI_SOLVED.items():
        (tmp_path / name).write_text(text)
    scorer = tmp_path.parent / "mini_score.py"
    scorer.write_text(mini_scorer())
    out = subprocess.run([sys.executable, "-I", str(scorer), str(tmp_path)], capture_output=True,
                         text=True, check=True)  # fmt: skip
    assert json.loads(out.stdout)["reward"] == 1
    assert mini_solve().startswith("#!/bin/bash")
    assert MINI_BASELINE["protocol.md"] == MINI_SOLVED["protocol.md"]
