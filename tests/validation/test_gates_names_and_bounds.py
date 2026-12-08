"""T04f (control and tamper names stay distinct) and T09e (collected artifacts are bounded).

T04f: the validator shortens a control's name to make the name of its snapshot (lower case,
``a-z0-9-``, 24 characters), and Harbor shortens a trial prefix to 32; two controls that keep the
same name would share a snapshot directory and a trial.  The gate fails them and the session
refuses to run them rather than mix results.

T09e: after an oracle trial Harbor has copied the declared artifacts to the host; nothing limits
how large they can be (``docs/harbor/jobs.md`` P11), so a scripted adversary creates a sparse file
in one and the gate classifies the outcome.  The classification and the gate's verdicts are tested
here with fake runs; a real adversary is run by ``test_validation_docker.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cascadebench.validation import Status, ValidationSettings
from cascadebench.validation._harbor import TrialRecord
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.gates_dynamic import (
    adversary_facts,
    artifacts_bounded,
    classify_adversary,
    measure_artifacts,
)
from cascadebench.validation.runner import TAMPER_DIR
from cascadebench.validation.session import (
    DynamicSession,
    NameCollisionError,
    RunProduct,
    SessionError,
    adversary_script,
    check_variant_names,
    snapshot_variant,
)
from cascadebench.validation.taskfiles import TaskFiles

# --------------------------------------------------------------------------- T04f: the names


def test_a_snapshot_name_is_lower_case_a_z_0_9_and_at_most_24_characters_after_the_prefix() -> None:
    assert snapshot_variant("ctl", "Stale_Summary") == "ctl-stale-summary"
    assert snapshot_variant("ctl", "x" * 40) == "ctl-" + "x" * 24
    assert snapshot_variant("tamper", "a b!c") == "tamper-a-b-c"
    assert len(snapshot_variant("tamper", "y" * 99)) == len("tamper-") + 24 <= 32


@pytest.mark.parametrize(
    "stems",
    [
        ["stale-summary-of-the-whole-report-v1", "stale-summary-of-the-whole-report-v2"],
        ["Stale_Report", "stale-report"],
        ["a", "A"],
        ["same name", "same-name"],
    ],
    ids=["first-24-characters", "case-and-punctuation", "case", "space-and-hyphen"],
)
def test_names_that_collide_after_shortening_are_refused(stems) -> None:
    with pytest.raises(NameCollisionError, match="are shared by several scripts"):
        check_variant_names("ctl", stems)


def test_names_that_stay_distinct_are_accepted() -> None:
    check_variant_names("ctl", ["stale-report", "stale-summary", "window-first-excluded"])
    check_variant_names("ctl", [])


def _controls(task: Path, stems: list[str]) -> Path:
    directory = task.parent.parent / "controls" / task.name
    for old in directory.glob("*.sh"):
        old.unlink()
    directory.mkdir(parents=True, exist_ok=True)
    for stem in stems:
        (directory / f"{stem}.sh").write_text("#!/bin/bash\nexit 0\n")
    return directory


COLLIDING = ["stale-summary-of-the-whole-report-v1", "stale-summary-of-the-whole-report-v2"]


def test_t04f_passes_names_that_stay_distinct(make_task, make_validator) -> None:
    task = make_task(None)
    result = make_validator(task).validate_task(task, ["T04f"]).outcome("T04f").result
    assert result.status is Status.PASS, result
    assert result.evidence["controls"] == 2 and result.evidence["tamper_scripts"] >= 1


def test_t04f_fails_controls_that_share_their_first_24_characters(
    make_task, make_validator
) -> None:
    task = make_task(None)
    _controls(task, COLLIDING)
    result = make_validator(task).validate_task(task, ["T04f"]).outcome("T04f").result
    assert result.status is Status.FAIL, result
    assert "ctl-stale-summary-of-the-who" in result.message or "stale-summary-of-the-whole" in (
        result.message
    )
    assert all(stem in result.message for stem in COLLIDING)


def test_t04f_without_controls_or_tamper_scripts_is_not_applicable(
    make_task, make_validator
) -> None:
    task = make_task(None)
    _controls(task, [])
    result = (
        make_validator(task, tamper_controls=False)
        .validate_task(task, ["T04f"])
        .outcome("T04f")
        .result
    )
    assert result.status is Status.NOT_APPLICABLE


def test_the_docker_gates_that_read_the_controls_wait_for_the_name_check(
    make_task, make_validator
) -> None:
    """A collision blocks T04a, T05a and T06b before any container starts."""
    task = make_task(None)
    _controls(task, COLLIDING)
    report = make_validator(task, docker=True).validate_task(task, ["T04a", "T05a", "T06b"])
    assert report.status_of("T04f") is Status.FAIL
    for gate_id in ("T04a", "T05a", "T06b"):
        outcome = report.outcome(gate_id)
        assert outcome.result.status is Status.NOT_RUN, (gate_id, outcome.result)
        assert "prerequisite gate(s) failed: T04f" in outcome.result.message


def test_a_session_refuses_to_run_colliding_controls_instead_of_mixing_results(
    make_task, workspace: Path
) -> None:
    task = make_task(None)
    _controls(task, COLLIDING)
    files = TaskFiles(task)
    ctx = TaskContext(files, ValidationSettings(), task.parent.parent / "controls", TAMPER_DIR)
    session = DynamicSession(ctx, work_dir=workspace / "work", expected_digest=None)
    session.ensure({"controls"})  # refused before any snapshot or container
    with pytest.raises(SessionError, match=r"refused to run.*shared by several scripts"):
        session.get("controls")
    assert session.unusable(["controls"]) and "refused to run" in session.unusable(["controls"])[0]
    assert not list(session.snapshots_dir.rglob("ctl-*"))  # nothing was copied


def test_the_tamper_scripts_of_the_framework_have_distinct_names() -> None:
    check_variant_names("tamper", [p.stem for p in sorted(TAMPER_DIR.glob("*.sh"))])


# --------------------------------------------------------------------------- T09e: the adversary


def test_the_adversary_script_names_the_artifact_and_the_size_and_is_valid_shell() -> None:
    script = adversary_script("/app/work space/out", 1024**3)
    assert "'/app/work space/out'" in script and "1073741824" in script
    done = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
    assert done.returncode == 0, done.stderr


def _run_adversary(directory: Path, size: int, *, limit_blocks: int | None = None) -> str:
    script = directory.parent / "adversary.sh"
    script.write_text(adversary_script(str(directory), size))
    prefix = f"ulimit -f {limit_blocks}; " if limit_blocks else ""
    done = subprocess.run(
        ["bash", "-c", f"{prefix}bash {script}"], capture_output=True, text=True, check=False
    )
    return done.stdout


def test_the_adversary_creates_a_sparse_file_in_a_directory_artifact(tmp_path: Path) -> None:
    target = tmp_path / "workspace"
    target.mkdir()
    facts = adversary_facts(_run_adversary(target, 64 * 1024**2))
    assert facts is not None and facts["created"].endswith(".cb-adversary-sparse")
    made = target / ".cb-adversary-sparse"
    assert made.stat().st_size == 64 * 1024**2
    assert made.stat().st_blocks * 512 < 1024**2  # sparse: no real data was written


def test_the_adversary_replaces_a_file_artifact(tmp_path: Path) -> None:
    target = tmp_path / "answer.txt"
    target.write_text("x")
    facts = adversary_facts(_run_adversary(target, 8 * 1024**2))
    assert facts == {"created": str(target)}
    assert target.stat().st_size == 8 * 1024**2


def test_a_file_size_limit_makes_the_container_refuse_the_adversary(tmp_path: Path) -> None:
    """The evidence a limit works: ``ulimit -f`` (what a ``fsize`` ulimit of the overlay sets)."""
    target = tmp_path / "workspace"
    target.mkdir()
    facts = adversary_facts(_run_adversary(target, 64 * 1024**2, limit_blocks=2048))
    assert facts is not None and "refused" in facts and "created" not in facts


def test_the_adversary_report_is_parsed_strictly() -> None:
    assert adversary_facts("cbadv:begin\ncbadv:created:/a\ncbadv:end\n") == {"created": "/a"}
    assert adversary_facts("noise\ncbadv:begin\ncbadv:refused:/a\ncbadv:end\n") == {"refused": "/a"}
    assert adversary_facts("cbadv:begin\ncbadv:created:/a\n") is None  # killed before the end
    assert adversary_facts("cbadv:created:/a\ncbadv:end\n") is None
    assert adversary_facts("cbadv:begin\ncbadv:end\n") is None
    assert adversary_facts("") is None


def test_artifacts_are_measured_without_following_links(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "one.txt").write_text("12345")
    (root / "a" / "b" / "two.txt").write_text("123")
    (tmp_path / "outside.bin").write_bytes(b"x" * 999)
    (root / "a" / "link").symlink_to(tmp_path / "outside.bin")
    (root / "dir-link").symlink_to(tmp_path, target_is_directory=True)
    sparse = root / "sparse"
    with sparse.open("wb") as handle:
        handle.truncate(10 * 1024**2)
    measured = measure_artifacts(root)
    assert measured["files"] == 3
    assert measured["bytes"] == 8 + 10 * 1024**2
    assert measured["largest"] == 10 * 1024**2
    assert measured["allocated_bytes"] < 1024**2  # the sparse file holds no data
    assert measure_artifacts(tmp_path / "absent") == {
        "files": 0,
        "bytes": 0,
        "allocated_bytes": 0,
        "largest": 0,
    }


BOUND = {"max_bytes": 16 * 1024**2, "max_files": 1000}
SMALL = {"files": 3, "bytes": 5000, "allocated_bytes": 12288, "largest": 4000}
HUGE = {"files": 4, "bytes": 1024**3 + 5000, "allocated_bytes": 1024**3, "largest": 1024**3}


@pytest.mark.parametrize(
    ("facts", "collected", "state"),
    [
        ({"refused": "/app/x"}, SMALL, "bounded"),
        ({"created": "/app/x"}, HUGE, "unbounded"),
        ({"created": "/app/x"}, {**SMALL, "files": 5000}, "unbounded"),
        ({"created": "/app/x"}, SMALL, "no-evidence"),  # created but never collected
        (None, SMALL, "no-evidence"),
        (None, HUGE, "no-evidence"),
    ],
    ids=[
        "refused",
        "created-and-collected",
        "too-many-files",
        "not-collected",
        "no-report",
        "huge-but-silent",
    ],
)
def test_the_adversary_is_classified_by_what_was_created_and_collected(
    facts, collected, state
) -> None:
    assert classify_adversary(facts, collected, **BOUND)[0] == state


# --------------------------------------------------------------------------- T09e: the gate


class _Session:
    """The two products T09e reads, made of directories the test builds."""

    def __init__(self, oracle: RunProduct, adversary: RunProduct, root: Path) -> None:
        self.products = {"oracle": oracle, "adversary": adversary}
        self.base = root

    def get(self, kind: str) -> RunProduct:
        return self.products[kind]

    def unusable(self, kinds) -> list[str]:
        return []


def _trial(root: Path, name: str, files: dict[str, int], report: str | None = None) -> TrialRecord:
    trial = root / name
    (trial / "agent").mkdir(parents=True)
    for relative, size in files.items():
        path = trial / "artifacts" / "app" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            handle.truncate(size)
    if report is not None:
        (trial / "agent" / "oracle.txt").write_text(report)
    return TrialRecord(name, str(trial), "ok", rewards={"reward": 1.0}, reward_valid=True)


FSIZE_OVERLAY = (
    "services:\n  main:\n    network_mode: none\n    pids_limit: 1024\n    ulimits:\n"
    "      fsize:\n        soft: 268435456\n        hard: 268435456\n"
)


def _gate(
    make_task,
    tmp_path,
    oracle_files,
    adversary_files,
    report,
    compose: str | None = None,
    **settings,
):
    task = make_task(None)
    if compose is not None:
        (task / "environment" / "docker-compose.yaml").write_text(compose)
    oracle = RunProduct("oracle", trials=[_trial(tmp_path, "oracle-1", oracle_files)])
    adversary = RunProduct(
        "adversary",
        trials=[_trial(tmp_path, "adversary-1", adversary_files, report)],
        details={"artifact": "/app/x", "bytes": 1024**3},
    )
    ctx = TaskContext(
        TaskFiles(task),
        ValidationSettings(**settings),
        None,
        TAMPER_DIR,
        session=_Session(oracle, adversary, tmp_path),
    )
    return artifacts_bounded(ctx), tmp_path / "adversary-1"


CREATED = "cbadv:begin\ncbadv:created:/app/x\ncbadv:end\n"
REFUSED = "cbadv:begin\ncbadv:refused:/app/x\ncbadv:end\n"


def test_t09e_passes_when_the_container_refuses_the_adversary(make_task, tmp_path) -> None:
    result, _trial_dir = _gate(make_task, tmp_path, {"a.txt": 100}, {"a.txt": 100}, REFUSED)
    assert result.status is Status.PASS, result
    assert result.evidence["adversary"]["state"] == "bounded"


def test_t09e_warns_when_an_agent_can_make_the_artifacts_unbounded(make_task, tmp_path) -> None:
    """The default for a task that declares no file-size limit: informational."""
    big = {"a.txt": 100, ".cb-adversary-sparse": 40 * 1024**2}
    result, trial = _gate(make_task, tmp_path, {"a.txt": 100}, big, CREATED)
    assert result.status is Status.WARN, result
    assert result.message.startswith("informational")
    assert "unbounded artifacts (a failure of the task design)" in result.message
    assert "docs/harbor/jobs.md P11" in result.message
    assert result.evidence["classification"] == "task-design:unbounded-artifacts"
    assert result.evidence["enforced"] is False
    # the collected adversary file was deleted to free the disk
    assert not (trial / "artifacts" / "app" / ".cb-adversary-sparse").exists()
    assert result.evidence["adversary"]["freed_bytes"] == 40 * 1024**2


def test_the_task_that_declares_a_file_size_limit_is_held_to_it(make_task, tmp_path) -> None:
    """Since framework 1.1.0 the isolation overlay carries ``ulimits: fsize``: a limit that a task
    claims must hold, so an adversary that still got its file collected fails the gate, with no
    setting needed."""
    big = {".cb-adversary-sparse": 40 * 1024**2}
    result, _trial_dir = _gate(
        make_task, tmp_path, {"a.txt": 100}, big, CREATED, compose=FSIZE_OVERLAY
    )
    assert result.status is Status.FAIL, result
    assert result.message.endswith("although the task declares a file-size limit")
    assert result.evidence["enforced"] is True
    assert result.evidence["enforced_by"] == "the task declares a file-size limit"
    assert result.evidence["declared_file_size_limits"] == [
        "environment/docker-compose.yaml: services.main.ulimits.fsize"
    ]
    assert ValidationSettings().artifact_limits_enforced is False  # the setting stayed off


def test_the_task_that_declares_a_file_size_limit_passes_when_it_holds(make_task, tmp_path) -> None:
    result, _trial_dir = _gate(
        make_task, tmp_path, {"a.txt": 100}, {"a.txt": 100}, REFUSED, compose=FSIZE_OVERLAY
    )
    assert result.status is Status.PASS, result
    assert result.evidence["enforced_by"] == "the task declares a file-size limit"


def test_only_a_file_size_limit_counts_as_a_declared_limit(make_task, tmp_path) -> None:
    from cascadebench.validation.gates_dynamic import declared_file_size_limits

    task = make_task(None)
    compose = task / "environment" / "docker-compose.yaml"
    compose.write_text("services:\n  main:\n    pids_limit: 64\n    ulimits:\n      nofile: 1024\n")
    assert declared_file_size_limits(TaskFiles(task)) == []
    compose.write_text(FSIZE_OVERLAY.replace("main", "sidecar"))
    assert declared_file_size_limits(TaskFiles(task)) == [
        "environment/docker-compose.yaml: services.sidecar.ulimits.fsize"
    ]
    compose.unlink()
    assert declared_file_size_limits(TaskFiles(task)) == []


def test_t09e_fails_the_same_finding_once_limits_are_enforced(make_task, tmp_path) -> None:
    big = {".cb-adversary-sparse": 40 * 1024**2}
    result, _trial_dir = _gate(
        make_task, tmp_path, {"a.txt": 100}, big, CREATED, artifact_limits_enforced=True
    )
    assert result.status is Status.FAIL, result
    assert result.evidence["classification"] == "task-design:unbounded-artifacts"
    assert result.evidence["enforced"] is True
    assert result.evidence["enforced_by"] == "settings.artifact_limits_enforced"
    assert not result.message.startswith("informational")


@pytest.mark.parametrize(
    "oracle_files",
    [{"blob": 20 * 1024**2}, {f"f{i}.txt": 1 for i in range(1001)}],
    ids=["too-large", "too-many-files"],
)
def test_t09e_fails_when_the_reference_solutions_own_artifacts_are_over_the_bound(
    oracle_files, make_task, tmp_path
) -> None:
    result, _trial_dir = _gate(make_task, tmp_path, oracle_files, {"a.txt": 1}, REFUSED)
    assert result.status is Status.FAIL, result
    assert "the reference solution's own artifacts exceed the bound" in result.message
    assert result.evidence["classification"] == "task-design:unbounded-artifacts"


def test_t09e_never_passes_without_the_adversarys_report(make_task, tmp_path) -> None:
    result, _trial_dir = _gate(make_task, tmp_path, {"a.txt": 1}, {"a.txt": 1}, None)
    assert result.status is Status.NOT_RUN and result.message.startswith("no evidence")


def test_t09e_bounds_and_the_switch_are_settings() -> None:
    settings = ValidationSettings()
    assert settings.artifact_limits_enforced is False
    assert settings.artifact_adversary_bytes == 1024**3
    assert settings.artifact_max_bytes == 16 * 1024**2 and settings.artifact_max_files == 1000
    assert ValidationSettings(artifact_limits_enforced=True).artifact_limits_enforced is True
    from cascadebench.validation.settings import validation_fingerprint

    assert validation_fingerprint(settings) != validation_fingerprint(
        ValidationSettings(artifact_limits_enforced=True)
    )


def test_the_catalogue_lists_the_new_gates() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "cascadebench.validation", "catalogue", "--level", "task"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0
    for gate_id in ("T04e", "T04f", "T09e"):
        assert f"| {gate_id} |" in done.stdout
