"""Review (round 2): the overall verdict, gate selection, benchmark aggregation and the CLI.

Defects that are not fixed are marked ``xfail(strict=True)`` with a ``REVIEW:``
reason, so the suite stays green and documents them.
"""

from __future__ import annotations

import shutil
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tests" / "validation") not in sys.path:
    sys.path.insert(0, str(REPO / "tests" / "validation"))

from validation_defects import materialize  # noqa: E402

from cascadebench.validation import (  # noqa: E402
    REGISTRY,
    Level,
    Status,
    TrialRecord,
    ValidationSettings,
    Validator,
)
from cascadebench.validation.__main__ import main  # noqa: E402

STATIC_IDS = [g.id for g in REGISTRY.select(Level.TASK) if g.implemented and not g.needs_docker]


@pytest.fixture
def ws() -> Iterator[Path]:
    path = REPO / ".scratch" / "rev2" / "val" / "pytest" / f"verdict-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _validator(root: Path) -> Validator:
    return Validator(ValidationSettings(job_prefix="r2"), root=REPO, work_dir=root / "work",
                     cache_dir=None, controls_dir=root / "controls")  # fmt: skip


# ----------------------------------------------------------------------------- gate selection


def test_a_single_selected_gate_never_reads_as_accepted(ws: Path) -> None:
    """``--gate T01f`` evaluated one gate; the verdict must not say the task is accepted."""
    task = materialize(None, ws)
    report = _validator(ws).validate_task(task, ["T01f"])
    assert report.status_of("T01f") is Status.PASS
    assert report.verdict()["verdict"] not in ("accepted", "pass-auto0")


def test_every_static_gate_selected_is_still_not_pass_auto0(ws: Path) -> None:
    """All static gates pass, but no Docker gate and no outstanding gate was even listed."""
    task = materialize(None, ws)
    report = _validator(ws).validate_task(task, STATIC_IDS)
    assert report.verdict()["verdict"] not in ("accepted", "pass-auto0")


def test_selected_result_gate_never_reads_as_accepted(ws: Path) -> None:
    trials = [TrialRecord(trial_name="a__1", trial_dir="", status="ok", task_name="t/a",
                          agent="oracle", rewards={"reward": 1.0}, reward_valid=True)]  # fmt: skip
    report = _validator(ws).validate_results(trials=trials, gate_ids=["R06a"])
    assert report.status_of("R06a") is Status.PASS
    assert report.verdict()["verdict"] not in ("accepted", "pass-auto0")


def test_full_evaluation_keeps_its_verdict(ws: Path) -> None:
    """Sound: without a selection the verdict logic is unchanged (Docker skipped: incomplete)."""
    task = materialize(None, ws)
    report = _validator(ws).validate_task(task)
    assert report.verdict()["verdict"] == "incomplete"
    assert report.verdict()["scope"] == "all"


# ----------------------------------------------------------------------------- B02c aggregation


def _passing_report(name: str, tree_digest: str = "x", selection: str = "all") -> dict:
    gates = [{"id": g.id, "status": "pass", "deferred": False, "evidence": {}}
             for g in REGISTRY.select(Level.TASK) if g.implemented and g.check is not None]  # fmt: skip
    return {"subject": {"dir_name": name, "tree_digest": tree_digest, "gate_selection": selection},
            "gates": gates}  # fmt: skip


def _two_tasks(ws: Path) -> tuple[Path, Path]:
    first = materialize(None, ws / "a")
    second = ws / "a" / "tasks" / "second"
    shutil.copytree(first, second)
    text = (second / "task.toml").read_text()
    (second / "task.toml").write_text(text.replace("fixtures/baseline", "fixtures/second"))
    return first, second


def test_b02c_requires_a_report_for_every_task(ws: Path) -> None:
    first, second = _two_tasks(ws)
    report = _validator(ws).validate_benchmark(
        [first, second], ["B02c"], task_reports=[_passing_report(first.name)]
    )
    assert report.status_of("B02c") is not Status.PASS


def test_b02c_rejects_reports_of_a_gate_selection(ws: Path) -> None:
    task = materialize(None, ws)
    validator = _validator(ws)
    partial = validator.validate_task(
        task, STATIC_IDS
    )  # every static gate passes, nothing else ran
    report = validator.validate_benchmark([task], ["B02c"], task_reports=[partial])
    assert report.status_of("B02c") is not Status.PASS


def test_b02c_rejects_stale_reports(ws: Path) -> None:
    task = materialize(None, ws)
    stale = _passing_report(task.name, tree_digest="0" * 64)
    report = _validator(ws).validate_benchmark([task], ["B02c"], task_reports=[stale])
    assert report.status_of("B02c") is not Status.PASS


# ----------------------------------------------------------------------------- CLI exit status


def test_cli_exit_status_distinguishes_incomplete(ws: Path, capsys) -> None:
    task = materialize(None, ws)
    code = main(["task", str(task), "--no-cache", "--work-dir", str(ws / "work"),
                 "--controls-dir", str(ws / "controls"), "--job-prefix", "r2"])  # fmt: skip
    assert "verdict: incomplete" in capsys.readouterr().out
    assert code != 0
