"""T16b, T16c, T16d and T17: order, freshness, recovery and regeneration, each with its defects.

No container starts here.  Harbor's job runner is replaced by a fake that writes real
``result.json`` files (with start and end times) and probe logs; the regeneration helper runs for
real, in fresh processes, on a generated suite of the toy family.  Real Docker runs of the same
gates are in ``test_validation_docker.py``.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.generate.manifest import load_manifest, save_manifest
from cascadebench.hashing import hash_tree
from cascadebench.validation import Status, _harbor, gates_acceptance, gates_clean
from cascadebench.validation.probes import parse_probe
from cascadebench.validation.taskfiles import TaskFiles

T0 = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def suite(workspace):
    return generate(
        get_family("example-only"),
        MasterSeed("gate-test", 20261207, public=True),
        range(5),
        workspace / "generated",
    )


# --------------------------------------------------------------------------- T16b


def _fake_suite_runner(monkeypatch, tmp_path: Path, fault: str | None = None) -> list[tuple]:
    """Replace Harbor's job runner; every trial gets a result.json with start and end times."""
    calls: list[tuple] = []

    def run(request, **_kwargs):
        calls.append((tuple(p.name for p in request.task_paths), request.n_concurrent))
        serial = request.n_concurrent == 1
        trials = []
        for index, path in enumerate(request.task_paths):
            if fault == "missing-trial" and index == 1:
                continue
            start = T0 + timedelta(seconds=10 * (index // request.n_concurrent))
            if fault == "serial-overlaps" and serial:
                start = T0
            if fault == "never-concurrent" and not serial:
                start = T0 + timedelta(seconds=10 * index)
            trial_dir = tmp_path / f"{request.job_name}-{index}"
            trial_dir.mkdir(parents=True, exist_ok=True)
            if fault != "no-times":
                (trial_dir / "result.json").write_text(
                    json.dumps(
                        {
                            "started_at": start.isoformat(),
                            "finished_at": (start + timedelta(seconds=5)).isoformat(),
                        }
                    )
                )
            rewards = {"reward": 1.0, "check": 1.0}
            if fault == "reward-differs" and not serial:
                rewards["check"] = 0.0
            digest = _harbor.harbor_digest(path)
            if fault == "wrong-digest" and index == 0:
                digest = "sha256:" + "0" * 64
            trials.append(
                _harbor.TrialRecord(
                    trial_name=f"trial-{index}",
                    trial_dir=str(trial_dir),
                    status="ok",
                    task_name=TaskFiles(path).task_name,
                    task_digest=digest,
                    rewards=rewards,
                    reward_valid=True,
                )
            )
        return _harbor.JobOutcome(
            job_dir=request.jobs_dir / request.job_name,
            returncode=1 if fault == "failed-job" else 0,
            timed_out=False,
            wall_s=1.0,
            log_path=request.jobs_dir / "log",
            trials=tuple(trials),
        )

    monkeypatch.setattr(_harbor, "run_job", run)
    return calls


def _t16b(make_validator, task, **settings):
    validator = make_validator(task, docker=True, **settings)
    return validator.validate_task(task, ["T16b"]).outcome("T16b")


def test_t16b_compares_two_really_different_runs(
    suite, make_validator, monkeypatch, tmp_path
) -> None:
    calls = _fake_suite_runner(monkeypatch, tmp_path)
    task = suite.outcomes[0].task_dir
    outcome = _t16b(make_validator, task, n_concurrent=3)
    assert outcome.result.status is Status.PASS, outcome.result
    (serial_names, serial_n), (reverse_names, reverse_n) = calls
    # Four tasks (the cap), reversed order, and the concurrency of the settings, never a constant.
    assert len(serial_names) == 4 and reverse_names == serial_names[::-1]
    assert (serial_n, reverse_n) == (1, 3)
    runs = outcome.result.evidence["runs"]
    assert [r["peak_overlap"] for r in runs] == [1, 3]
    assert runs[0]["observed_order"] == runs[0]["requested_order"]
    assert not outcome.result.cacheable


def test_t16b_takes_its_peers_from_the_settings_and_wraps_around(
    suite, make_validator, monkeypatch, tmp_path
) -> None:
    calls = _fake_suite_runner(monkeypatch, tmp_path)
    task = suite.outcomes[4].task_dir  # the last instance: its peers wrap to the first ones
    names = [o.task_dir.name for o in suite.outcomes]
    outcome = _t16b(make_validator, task, n_concurrent=2, suite_order_max_tasks=3)
    assert outcome.result.status is Status.PASS
    assert list(calls[0][0]) == [names[4], names[0], names[1]]
    assert calls[1] == (tuple(reversed(calls[0][0])), 2)


@pytest.mark.parametrize(
    ("fault", "status", "text"),
    [
        ("reward-differs", Status.FAIL, "rewards changed between suite runs"),
        ("missing-trial", Status.FAIL, "did not record one valid full reward"),
        ("wrong-digest", Status.FAIL, "did not record one valid full reward"),
        ("failed-job", Status.FAIL, "did not record one valid full reward"),
        ("serial-overlaps", Status.NOT_RUN, "did not differ in concurrency"),
        ("never-concurrent", Status.NOT_RUN, "did not differ in concurrency"),
        ("no-times", Status.NOT_RUN, "start and end times are unreadable"),
    ],
)
def test_t16b_defects(fault, status, text, suite, make_validator, monkeypatch, tmp_path) -> None:
    _fake_suite_runner(monkeypatch, tmp_path, fault)
    outcome = _t16b(make_validator, suite.outcomes[0].task_dir, n_concurrent=2)
    assert outcome.result.status is status, outcome.result
    assert text in outcome.result.message
    assert not outcome.result.cacheable  # no stale verdict after a sibling task changes


def test_t16b_scope(suite, make_validator, monkeypatch, tmp_path, make_task) -> None:
    calls = _fake_suite_runner(monkeypatch, tmp_path)
    task = suite.outcomes[0].task_dir
    assert _t16b(make_validator, task, n_concurrent=1).result.status is Status.NOT_RUN
    shutil.rmtree(suite.outcomes[1].task_dir)
    absent = _t16b(make_validator, task, n_concurrent=2)
    assert absent.result.status is Status.NOT_RUN and "missing" in absent.result.message
    assert calls == []
    # A task that does not come from a generator has no suite.
    plain = make_task(None)
    assert _t16b(make_validator, plain, n_concurrent=2).result.status is Status.NOT_APPLICABLE


# --------------------------------------------------------------------------- T17


def _t17(make_validator, task):
    return make_validator(task).validate_task(task, ["T17"]).outcome("T17")


def test_t17_reproduces_the_manifest_in_fresh_processes_and_other_interpreters(
    suite, make_validator
) -> None:
    outcome = _t17(make_validator, suite.outcomes[0].task_dir)
    result = outcome.result
    assert result.status in (Status.PASS, Status.WARN), result
    runs = result.evidence["runs"]
    assert [r["hash_seed"] for r in runs] == ["11", "97"]
    assert len({r["pid"] for r in runs} | {os.getpid()}) == 3  # two processes, none this one
    assert all(r["ok"] and "tree digest (regenerated in scratch)" in r["checked"] for r in runs)
    cross = result.evidence["cross_interpreter"]
    if shutil.which("python3.11") or shutil.which("python3.14"):
        assert result.status is Status.PASS, result
        assert len(cross["compared"]) >= 2
    assert not result.cacheable


def test_t17_fails_a_task_changed_after_generation(suite, make_validator) -> None:
    task = suite.outcomes[0].task_dir
    path = task / "instruction.md"
    path.write_text(path.read_text() + "\nChanged outside the generator.\n")
    result = _t17(make_validator, task).result
    assert result.status is Status.FAIL
    assert "differs from its manifest" in result.message


def test_t17_fails_when_task_and_manifest_were_changed_together(suite, make_validator) -> None:
    # An edited task with a re-sealed manifest is consistent on disk, but the generator no longer
    # reproduces it: only a real regeneration can see that.
    task = suite.outcomes[0].task_dir
    path = task / "instruction.md"
    path.write_text(path.read_text() + "\nEdited by hand.\n")
    manifest_path = task.parent.parent / "manifest.json"
    manifest = load_manifest(manifest_path)
    record = manifest.record(task.name)
    edited = record.model_copy(
        update={
            "tree_digest": hash_tree(task).digest,
            "harbor_digest": _harbor.harbor_digest(task),
        }
    )
    others = [r for r in manifest.instances if r.name != task.name]
    save_manifest(manifest.with_changes(instances=[edited, *others]), manifest_path)
    result = _t17(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.message == "deterministic manifest regeneration failed"
    assert any("differs from the manifest" in p for p in result.evidence["runs"][0]["problems"])


def test_t17_needs_a_valid_manifest_next_to_the_task(suite, make_validator) -> None:
    task = suite.outcomes[0].task_dir
    manifest_path = task.parent.parent / "manifest.json"
    manifest_path.write_text(manifest_path.read_text().replace("example-only", "example-xxxx", 1))
    assert _t17(make_validator, task).result.status is Status.FAIL
    manifest_path.unlink()
    result = _t17(make_validator, task).result
    assert result.status is Status.FAIL and "manifest is missing" in result.message


def test_t17_is_not_applicable_to_a_hand_written_task(make_task, make_validator) -> None:
    assert _t17(make_validator, make_task(None)).result.status is Status.NOT_APPLICABLE


def _regen_report(name: str, **change) -> dict:
    report = {
        "python": "3.13.1",
        "pid": 4242,
        "hash_seed": "x",
        "ok": True,
        "problems": [],
        "warnings": [],
        "instances": [
            {
                "name": name,
                "checked": ["tree digest (regenerated in scratch)"],
                "problems": [],
                "warnings": [],
            }
        ],
        "cross": {"compared": ["3.13.1", "3.11.4"], "missing": [], "problems": [], "notes": []},
    }
    report.update(change)
    return report


def _instance(name: str, checked=("tree digest (regenerated in scratch)",), problems=()) -> list:
    return [{"name": name, "checked": list(checked), "problems": list(problems), "warnings": []}]


T17_CASES = {
    "ok": ({}, {}, Status.PASS, "reproduced by two fresh processes and by Python 3.11.4"),
    "second-process-fails": (
        {}, {"ok": False, "problems": ["x"]}, Status.FAIL, "regeneration failed",
    ),
    "second-process-task-problem": (
        {}, {"instances": "PROBLEM"}, Status.FAIL, "regeneration failed",
    ),
    "task-absent-from-the-report": ({}, {"instances": []}, Status.FAIL, "regeneration failed"),
    "no-bytes-were-compared": (
        {}, {"instances": "NOTHING"}, Status.NOT_RUN, "did not regenerate and compare",
    ),
    "no-other-interpreter": (
        {"cross": {"compared": ["3.13.1"], "missing": ["python3.11"], "problems": [], "notes": []}},
        {}, Status.WARN, "no other Python interpreter could be compared",
    ),
    "interpreter-mismatch": (
        {"cross": {"compared": ["3.13.1"], "missing": [], "notes": [],
                   "problems": ["python3.14 hash seed 0: mismatch: tree_digest differs"]}},
        {}, Status.FAIL, "another Python interpreter did not reproduce",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(T17_CASES))
def test_t17_decides_from_the_processes_and_interpreters_it_got(
    case, suite, make_validator, monkeypatch
) -> None:
    first_change, second_change, status, text = T17_CASES[case]
    task = suite.outcomes[0].task_dir
    seen = []

    def fake(_ctx, _command, hash_seed, *, cross):
        seen.append((hash_seed, "cross" if cross else "plain"))
        change = dict(first_change if hash_seed == "11" else second_change)
        if change.get("instances") == "PROBLEM":
            change["instances"] = _instance(task.name, problems=["tree digest differs"])
        elif change.get("instances") == "NOTHING":
            change["instances"] = _instance(task.name, checked=["seed derivation"])
        report = _regen_report(task.name, **change)
        return report, None

    monkeypatch.setattr(gates_acceptance, "_regeneration_run", fake)
    result = _t17(make_validator, task).result
    assert result.status is status, result
    assert text in result.message
    assert seen[0] == ("11", "cross")
    assert seen[1:] in ([("97", "plain")], [])  # a failure of the first process stops at once


def test_t17_a_missing_report_is_no_evidence(suite, make_validator, monkeypatch) -> None:
    monkeypatch.setattr(
        gates_acceptance, "_regeneration_run", lambda *a, **k: (None, "the process printed nothing")
    )
    result = _t17(make_validator, suite.outcomes[0].task_dir).result
    assert result.status is Status.NOT_RUN and result.message.startswith("no evidence")


def test_t17_private_seeds_need_their_store(suite, make_validator, workspace) -> None:
    from cascadebench.generate.splits import SecretStore

    root = workspace / "private-generated"
    store = SecretStore(root / "secrets.key")
    private = generate(
        get_family("example-only"), MasterSeed.new("private-test"), range(2), root, secrets=store
    )
    task = private.outcomes[0].task_dir
    with_store = _t17(make_validator, task).result
    # With the store the secret seed's derivation is verified and the other interpreters are
    # compared too (the helper passes the store on).
    assert with_store.status in (Status.PASS, Status.WARN), with_store
    (root / "secrets.key").rename(root / "secrets.key.moved")
    without = _t17(make_validator, task).result
    assert without.status is Status.NOT_RUN
    assert "private master seed store is required" in without.message


# --------------------------------------------------------------------------- T16c


def _probe_log(**change) -> str:
    facts = {
        "user": ["10001"], "hostname": ["h1"], "pid1start": ["100"], "uuid": ["u1"],
        "marker-written": ["/tmp/cbp-marker", "/var/tmp/cbp-marker", "/cbp-marker-x"],
        "workspace-dir": ["/app/workspace"], "file": ["aa:/app/workspace/a.txt"],
    }  # fmt: skip
    facts.update(change)
    lines = ["cbp:begin"] + [f"cbp:{k}:{v}" for k, vs in facts.items() for v in vs] + ["cbp:end"]
    return "\n".join(lines) + "\n"


EXPECTED = {"a.txt": "aa"}


def test_fresh_probe_judgement() -> None:
    first = parse_probe(_probe_log())
    second = parse_probe(_probe_log(hostname=["h2"], pid1start=["200"], uuid=["u2"]))
    assert gates_clean.judge_fresh(first, second, EXPECTED, "/app/workspace") == ([], [])
    # The same container twice.
    problems, _gaps = gates_clean.judge_fresh(first, first, EXPECTED, "/app/workspace")
    assert {"hostname", "pid1start", "uuid"} <= {
        p.split()[-4].strip("()") for p in problems
    } or any("same container" in p for p in problems)
    # A marker survived.
    survived = parse_probe(_probe_log(**{"marker-found": ["/tmp/cbp-marker:u1"],
                                         "hostname": ["h2"], "pid1start": ["2"], "uuid": ["u"]}))  # fmt: skip
    problems, _gaps = gates_clean.judge_fresh(first, survived, EXPECTED, "/app/workspace")
    assert any("found a marker from another trial" in p for p in problems)
    # The workspace is not the build context's.
    dirty = parse_probe(_probe_log(file=["aa:/app/workspace/a.txt", "bb:/app/workspace/extra"],
                                   hostname=["h2"], pid1start=["2"], uuid=["u"]))  # fmt: skip
    problems, _gaps = gates_clean.judge_fresh(first, dirty, EXPECTED, "/app/workspace")
    assert any("did not start from the build context's workspace" in p for p in problems)
    # Too few markers or no identity cannot show anything.
    weak = parse_probe(_probe_log(**{"marker-written": ["/tmp/cbp-marker"], "hostname": []}))
    _problems, gaps = gates_clean.judge_fresh(first, weak, EXPECTED, "/app/workspace")
    assert any("fewer than 3 places" in g for g in gaps) and any("no hostname" in g for g in gaps)


def _fake_fresh_job(monkeypatch, tmp_path, logs: list[str | None], *, returncode: int = 0):
    def run_job(request, **_kwargs):
        trials = []
        for index, log in enumerate(logs):
            trial_dir = tmp_path / f"fresh-{index}"
            (trial_dir / "agent").mkdir(parents=True, exist_ok=True)
            (trial_dir / "agent" / "oracle.txt").unlink(missing_ok=True)
            if log is not None:
                (trial_dir / "agent" / "oracle.txt").write_text(log)
            trials.append(_harbor.TrialRecord(
                trial_name=f"fresh__{index}", trial_dir=str(trial_dir), status="ok",
                rewards={"reward": 0.0}, reward_valid=True))  # fmt: skip
        assert request.n_concurrent == 1 and request.n_samples == 2
        return _harbor.JobOutcome(
            job_dir=request.jobs_dir / request.job_name, returncode=returncode, timed_out=False,
            wall_s=1.0, log_path=request.jobs_dir / "log", trials=tuple(trials),
        )  # fmt: skip

    monkeypatch.setattr(_harbor, "run_job", run_job)
    monkeypatch.setattr(_harbor, "find_trial_projects", lambda names: [])
    monkeypatch.setattr(_harbor, "sweep_trial_projects", lambda names: [])


def _t16c(make_validator, task):
    return make_validator(task, docker=True).validate_task(task, ["T16c"]).outcome("T16c")


def test_t16c_decisions(make_task, make_validator, monkeypatch, tmp_path) -> None:
    task = make_task(None)
    second = _probe_log(hostname=["h2"], pid1start=["200"], uuid=["u2"])
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log(), second])
    result = _t16c(make_validator, task).result
    # The baseline fixture declares no workspace; the other facts decide.
    assert result.status is Status.PASS, result
    assert result.evidence["hostnames"] == ["h1", "h2"] and not result.cacheable
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log(), _probe_log()])
    assert _t16c(make_validator, task).result.status is Status.FAIL
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log(), None])
    assert _t16c(make_validator, task).result.status is Status.NOT_RUN
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log()])
    assert _t16c(make_validator, task).result.status is Status.NOT_RUN
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log(), second], returncode=1)
    assert _t16c(make_validator, task).result.status is Status.NOT_RUN


def test_t16c_fails_when_a_trial_leaves_containers_behind(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    second = _probe_log(hostname=["h2"], pid1start=["200"], uuid=["u2"])
    _fake_fresh_job(monkeypatch, tmp_path, [_probe_log(), second])
    swept = []
    monkeypatch.setattr(_harbor, "find_trial_projects", lambda names: ["fresh__0__abc"])
    monkeypatch.setattr(_harbor, "sweep_trial_projects", lambda names: swept.append(names) or ["x"])
    result = _t16c(make_validator, task).result
    assert result.status is Status.FAIL and "left behind" in " ".join(result.evidence["problems"])
    assert swept == [["fresh__0", "fresh__1"]]  # removed again, the machine is left clean


# --------------------------------------------------------------------------- T16d


def _journal(done: list[str], fails: list[str]) -> list[dict]:
    return [{"type": "done", "unit_id": unit} for unit in done] + [
        {"type": "fail", "unit_id": "x", "error": error} for error in fails
    ]


def _rows(**change) -> list[dict]:
    rows = [
        {
            "unit_id": "u-oracle",
            "condition": "oracle",
            "status": "VALID",
            "valid": True,
            "reward": 1.0,
        },
        {"unit_id": "u-nop", "condition": "nop", "status": "VALID", "valid": True, "reward": 0.0},
    ]
    for row in rows:
        row.update(change.get(row["condition"], {}))
    return rows


def _assess(monkeypatch, tmp_path, rows, journal):
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    # The real read_journal is a generator: it can be read once (a list would hide that).
    monkeypatch.setattr("cascadebench.checkpoint.read_journal", lambda path: iter(journal))
    return gates_clean.assess_recovery(tmp_path, {"oracle": 1.0, "nop": 0.0})


def test_recovery_needs_one_accepted_result_per_unit(monkeypatch, tmp_path) -> None:
    done = ["u-oracle", "u-nop"]
    problems, facts = _assess(monkeypatch, tmp_path, _rows(), _journal(done, ["INTERRUPTED: x"]))
    assert problems == []
    assert facts["units"] == 2 and facts["interruptions"] == ["INTERRUPTED: x"]
    # Accepted twice (the interrupted trial was also accepted): the unit would count double.
    problems, _ = _assess(
        monkeypatch, tmp_path, _rows(), _journal([*done, "u-nop"], ["INTERRUPTED"])
    )
    assert any("accepted results per unit" in p for p in problems)
    # A unit with no accepted result.
    problems, _ = _assess(monkeypatch, tmp_path, _rows(), _journal(["u-oracle"], ["INTERRUPTED"]))
    assert any("accepted results per unit" in p for p in problems)
    # A duplicate or missing result row.
    problems, _ = _assess(
        monkeypatch, tmp_path, _rows() + _rows()[:1], _journal(done, ["INTERRUPTED"])
    )
    assert any("result row" in p for p in problems)
    problems, _ = _assess(monkeypatch, tmp_path, _rows()[:1], _journal(done, ["INTERRUPTED"]))
    assert any("result row" in p for p in problems)
    # A wrong reward, and a trial that is not valid.
    problems, _ = _assess(
        monkeypatch, tmp_path, _rows(nop={"reward": 1.0}), _journal(done, ["INTERRUPTED"])
    )
    assert any("earned 1.0, expected 0.0" in p for p in problems)
    problems, _ = _assess(
        monkeypatch,
        tmp_path,
        _rows(oracle={"status": "INFRA_ERROR", "valid": False}),
        _journal(done, ["INTERRUPTED"]),
    )
    assert any("has status INFRA_ERROR" in p for p in problems)
    # Without an interruption on record the run did not exercise recovery (the gate: not_run).
    _, facts = _assess(monkeypatch, tmp_path, _rows(), _journal(done, []))
    assert facts["interruptions"] == []


def test_the_recovery_check_is_registered_with_the_runner_in_mind() -> None:
    from cascadebench.validation import REGISTRY

    gate = REGISTRY.get("T16d")
    assert gate.needs_docker and gate.rigor == "T16"
    assert {"T16b", "T16c", "T16d", "T17", "T07b", "T07c"} <= {g.id for g in REGISTRY}
