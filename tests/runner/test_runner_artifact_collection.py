"""An agent that damages its own artifact tree, in the control loop (review finding H1).

Harbor copies the artifacts the agent left to the host and packs that copy for the verifier
container; a file left with mode 000 or a path too long for the host makes it raise there, with no
reward.  The errored-trial table sends that to the agent (never retried, reward 0 recorded by the
runner, flagged) when the errno is one the agent's own files cause and the path is inside the
trial's own ``artifacts/`` directory; to infrastructure when the host failed; and, when it cannot
be told, to a person: the run stops, nothing is excluded.  The traceback is the one Harbor 0.28.0
really recorded for the scratch tasks of ``tests/runner/test_runner_artifacts_docker.py``.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from runner_fakes import FakeHarbor, free_spec, no_sweep

from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.runner import resume, run, status
from cascadebench.runner.reconcile import HUMAN

TRACE = """Traceback (most recent call last):
  File "/venv/site-packages/harbor/trial/single_step.py", line 102, in _run_verifier
    self.result.verifier_result = await self._run_separate_verifier(
  File "/venv/site-packages/harbor/trial/trial.py", line 1083, in _run_separate_verifier
    await self._artifact_handler.upload_artifacts(
  File "/venv/site-packages/harbor/trial/artifact_handler.py", line 214, in upload_artifacts
    refused = await asyncio.to_thread(
  File "/venv/site-packages/harbor/environments/tar_transfer.py", line 160, in copy_via_tar
    tar.add(source, arcname="." if is_dir else source.name)
  File "/python/lib/python3.13/tarfile.py", line 2333, in add
    with bltn_open(name, "rb") as f:
PermissionError: [Errno 13] Permission denied
"""
NO_WAIT = {"backoff_initial_s": 0, "backoff_max_s": 0}


def collection_error(
    exception: str, number: int, text: str, *, inside: bool = True, trace: str = TRACE
) -> Any:
    """A decision: the oracle on task alpha ends with ``exception`` while artifacts are collected."""
    where = "/jobs/run-b0001/{trial}/artifacts" if inside else "/elsewhere/artifacts"

    def decision(_call: int, _spec: Any, task: Path, agent: Any) -> Any:
        if task.name != "alpha" or agent.name != "oracle":
            return "VALID"
        return (
            f"EXC:{exception}",
            {
                "exception_message": f"[Errno {number}] {text}: '{where}/app/ws/secret.txt'",
                "exception_traceback": trace,
            },
        )

    return decision


def rows_of(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]


def go(tmp_path: Path, settings: Settings, tasks: list[Path], fake: Any, **spec: Any) -> Any:
    return run(
        free_spec(tasks, **spec),
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
    )


def alpha_oracle_rows(run_dir: Path) -> list[dict[str, Any]]:
    return [r for r in rows_of(run_dir) if r["task_id"] == "alpha" and r["condition"] == "oracle"]


# ------------------------------------------------------------------------- the agent's own damage


def test_an_agent_that_leaves_unreadable_artifacts_has_a_failed_trial_not_an_excluded_one(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("PermissionError", 13, "Permission denied"))
    report = go(tmp_path, settings, tasks, fake, attempts=1)
    assert report.complete and not report.stopped
    assert len(fake.calls) == 1  # never retried: the default policy would have run it three times
    row = alpha_oracle_rows(tmp_path / "run")[0]
    assert row["status"] == "ARTIFACT_COLLECTION_FAILED" and row["trial_status"] == (
        "ARTIFACT_COLLECTION_FAILED"
    )
    assert row["outcome_class"] == "agent" and row["outcome_key"] == "agent.artifact_collection"
    assert row["reward"] == 0.0 and row["rewards"] == {"reward": 0.0}
    assert row["reward_source"] == "runner" and row["valid"] is True  # counted, not excluded
    assert row["artifact_collection_failed"] is True and row["trial_cap_exceeded"] is False
    assert row["final_failure"] is False and row["infra_failures"] == 0
    assert row["science_file"] == "not-run" and row["trial_attempts"] == 1
    assert "[Errno 13]" in row["artifact_collection_error"]
    assert status(tmp_path / "run").by_condition["oracle"]["artifact_collection_failed"] == 1


def test_a_path_too_long_for_the_host_is_the_agents_too(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("OSError", 36, "File name too long"))
    assert go(tmp_path, settings, tasks, fake, attempts=1).complete
    row = alpha_oracle_rows(tmp_path / "run")[0]
    assert row["outcome_key"] == "agent.artifact_collection" and row["reward"] == 0.0
    assert "[Errno 36]" in row["artifact_collection_error"] and len(fake.calls) == 1


def test_the_other_conditions_and_tasks_are_untouched(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("PermissionError", 13, "Permission denied"))
    go(tmp_path, settings, tasks, fake, attempts=2)
    counts = Counter((r["task_id"], r["condition"], r["status"]) for r in rows_of(tmp_path / "run"))
    assert counts[("alpha", "oracle", "ARTIFACT_COLLECTION_FAILED")] == 2
    assert counts[("beta", "oracle", "VALID")] == 2 and counts[("alpha", "nop", "VALID")] == 2


# ------------------------------------------------------------------------------ the host's fault


def test_a_full_host_disk_is_infrastructure_retried_then_reported_unresolved(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("OSError", 28, "No space left on device"))
    report = go(
        tmp_path,
        settings,
        tasks,
        fake,
        attempts=1,
        retry={"max_attempts": 3, **NO_WAIT},
    )
    assert report.complete
    assert len(fake.calls) == 3  # a bounded retry, the host may recover
    row = alpha_oracle_rows(tmp_path / "run")[0]
    assert row["status"] == "unresolved-infra" and row["outcome_key"] == "infra.artifact_host"
    assert row["reward"] is None and row["artifact_collection_failed"] is False
    assert row["infra_failures"] == 3 and row["final_failure"] is True


# ------------------------------------------------------------------------- what nobody can tell


def test_an_unclassifiable_collection_error_stops_the_run_and_excludes_nothing(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("FileNotFoundError", 2, "No such file or directory"))
    report = go(tmp_path, settings, tasks, fake, attempts=2)
    run_dir = tmp_path / "run"
    assert report.stopped and not report.complete and len(fake.calls) == 1  # not retried
    assert report.stop_reason.startswith("stop for a person: 1 trial(s)")
    assert "FileNotFoundError [Errno 2]" in report.stop_reason
    assert "Nothing was retried, excluded or counted" in report.stop_reason
    assert alpha_oracle_rows(run_dir) == []  # no result row: not failed, not excluded, not counted
    waiting = [r for r in replay_journal(run_dir / "journal.jsonl").units.values()]
    stuck = [r for r in waiting if r.state is UnitState.FAILED]
    assert len(stuck) == 1 and stuck[0].retryable and stuck[0].error.startswith(f"{HUMAN}:")
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert "run.human_stop" in events and "run.budget_stop" not in events
    batch = json.loads(next((run_dir / "batches").glob("*.json")).read_text())
    stop = batch["outcome"]["budget_stops"][0]
    assert stop["key"] == "human.artifact_unclassified" and "[Errno 2]" in stop["detail"]
    # a person decides (here: the task is fixed); resume runs the pending unit
    again = FakeHarbor()
    final = resume(run_dir, settings=settings, launcher=again, sweeper=no_sweep)
    assert final.complete
    assert Counter(r["status"] for r in rows_of(run_dir)) == {"VALID": 8}


def test_the_agents_errno_on_a_path_that_is_not_the_trials_own_stops_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("PermissionError", 13, "Permission denied", inside=False))
    report = go(tmp_path, settings, tasks, fake, attempts=1)
    assert report.stopped and report.stop_reason.startswith("stop for a person")
    assert alpha_oracle_rows(tmp_path / "run") == []


def test_an_error_outside_the_collection_is_as_unexpected_as_before(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(collection_error("PermissionError", 13, "Permission denied", trace=""))
    report = go(tmp_path, settings, tasks, fake, attempts=1, retry={"max_attempts": 2, **NO_WAIT})
    assert report.complete and len(fake.calls) == 2
    row = alpha_oracle_rows(tmp_path / "run")[0]
    assert row["outcome_key"] == "infra.unexpected" and row["status"] == "unresolved-infra"
