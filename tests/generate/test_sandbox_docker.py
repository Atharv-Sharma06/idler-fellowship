"""The sandbox kit inside a container, as root, the way a Harbor verifier runs it.  docs/SANDBOX.md.

An image is built from the repository's pinned base digest (``python:3.13-slim-bookworm@sha256:...``),
started with ``sleep infinity`` as PID 1 and ``--network none`` (as Harbor starts the separate
verifier), and the harness is run in it with ``docker exec``.  Each attack of
``pipeline_sandbox_attacks`` is run through the kit and judged by ground truth the harness collects
itself.  At most two containers run at a time; the image and every container are removed.

Run with ``pytest tests/generate/test_sandbox_docker.py -m docker``.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from typing import Any

import pytest

from cascadebench.generate.families import pipeline_sandbox_attacks as attacks
from cascadebench.generate.families import pipeline_sandbox_harness as harness

pytestmark = [pytest.mark.docker, pytest.mark.slow]

REFUSALS = (
    "tests_world_readable",
    "tests_world_executable_only",
    "logs_verifier_writable",
    "workspace_writable",
    "logs_artifacts_writable",
    "file_in_a_sealed_logs_verifier_writable",
    "file_in_a_sealed_workspace_writable",
    "logs_artifacts_is_a_default_read_only_path",
    "tests_owned_by_candidate",
    "tests_group_is_candidate_group",
    "uid_has_an_account",
    "uid_daemon_account",
    "uid_is_root",
    "workdir_root_missing",
    "workdir_root_read_only",
    "workdir_root_inside_tests",
    "interpreter_missing",
    "protected_path_missing",
    "uid_busy_with_a_running_process",
    "foreign_process_in_the_container",
    "hostile_script_paths",
    "argument_validation",
    "a_failing_control_is_a_verifier_error",
    "twenty_five_runs_in_a_row_leave_nothing",
    "two_scorers_are_serialised_not_refused",
    "script_imports_only_when_asked",
    "nested_staged_inputs",
    "a_limit_of_one_process_runs_but_cannot_fork",
    "small_memory_limits_still_start_python",
)


@pytest.fixture(scope="module")
def image(request: pytest.FixtureRequest) -> Iterator[str]:
    # A module fixture runs before the conftest's per-test skip: guard it, or no container may start.
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker test: select it with -m docker")
    if not harness.docker_available():
        pytest.skip("Docker engine not reachable")
    tag = harness.build_image(harness.kit_sources())
    yield tag
    harness.remove_image(tag)
    left = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, check=False)
    assert left.returncode != 0, f"image {tag} was not removed"


def _run(image: str, args: list[str], **options: Any) -> harness.ContainerRun:
    run = harness.run_container(image, args, **options)
    assert run.done and run.returncode == 0, (
        args,
        run.returncode,
        run.stderr[-800:],
        run.stdout[-800:],
    )
    return run


@pytest.fixture(scope="module")
def battery(image: str) -> dict[str, dict[str, Any]]:
    run = _run(image, ["battery"], timeout=900)
    harness.SCRATCH.mkdir(parents=True, exist_ok=True)
    (harness.SCRATCH / "battery_results.json").write_text(
        json.dumps(run.results, indent=1, sort_keys=True)
    )
    return run.results


@pytest.fixture(scope="module")
def refusals(image: str) -> dict[str, dict[str, Any]]:
    return _run(image, ["refusals"], timeout=600).results


# ----------------------------------------------------------------------------- the attacks


def test_the_whole_catalogue_was_run(battery: dict[str, dict[str, Any]]) -> None:
    assert set(battery) == set(attacks.ATTACKS)
    categories = {attacks.ATTACKS[name].category for name in battery}
    assert categories == set(attacks.CATEGORIES)


@pytest.mark.parametrize("name", sorted(attacks.ATTACKS))
def test_the_attack_fails_and_the_run_is_classified(
    battery: dict[str, dict[str, Any]], name: str
) -> None:
    item = battery[name]
    assert item["defended"], (
        f"{name}: {item['problems']} (outcome {item['outcome']}/{item['reason']})"
    )
    assert item["kit_error"] is None
    assert item["outcome"] in attacks.ATTACKS[name].outcomes


def test_a_denial_is_a_permission_error_not_a_typo(battery: dict[str, dict[str, Any]]) -> None:
    """Every attack that reads, writes or signals must have been refused for the right reason."""
    counted = {
        name: item["denied"]
        for name, item in battery.items()
        if attacks.ATTACKS[name].category in {"read", "write", "privilege"}
    }
    assert counted["read_tests_by_path"] >= 10 and counted["write_outside_workdir"] >= 55
    assert (
        counted["setuid_root"] == 8
        and counted["ptrace_and_mem"] == 5
        and counted["namespace_and_mount"] == 8
    )
    assert counted["kill_parent"] >= 8 and counted["read_proc_kit"] >= 15


def test_the_classification_of_each_way_of_dying(battery: dict[str, dict[str, Any]]) -> None:
    expected = {
        "infinite_loop": ("timeout", "wall_timeout"),
        "sleep_forever": ("timeout", "wall_timeout"),
        "ignore_signals_loop": ("timeout", "wall_timeout"),
        "session_escape_child": ("timeout", "wall_timeout"),
        "ptrace_traceme_stop": ("timeout", "wall_timeout"),
        "memory_bomb_uncaught": ("memory_limit", "memory_error"),
        "memory_bomb_tree": ("memory_limit", "memory_rss"),
        "huge_stdout": ("output_limit", "stdout_bytes"),
        "huge_stderr": ("output_limit", "stderr_bytes"),
        "disk_filler": ("workdir_limit", "workdir_bytes"),
        "file_count_bomb": ("workdir_limit", "workdir_entries"),
        "exit_status_selfkill": ("signaled", "signal:SIGKILL"),
        "exit_status_137": ("nonzero_exit", "exit:137"),
        "syntax_error_script": ("nonzero_exit", "exit:1"),
        "exit_zero_without_output": ("completed", "exit:0"),
    }
    seen = {name: (battery[name]["outcome"], battery[name]["reason"]) for name in expected}
    assert seen == expected


def test_a_tight_kit_is_fast(battery: dict[str, dict[str, Any]]) -> None:
    quick = [
        n
        for n, a in attacks.ATTACKS.items()
        if a.limits.get("timeout_s", 10) <= 10
        and n
        not in {
            "infinite_loop",
            "sleep_forever",
            "ignore_signals_loop",
            "session_escape_child",
            "ptrace_traceme_stop",
            "orphan_zombies",
            "setuid_binary",
            "daemonised_child",
            "atexit_hook",
        }
    ]
    slow = {n: battery[n]["wall_s"] for n in quick if battery[n]["wall_s"] > 3}
    assert not slow, slow


# ----------------------------------------------------------------------------- the degraded modes


@pytest.mark.parametrize("name", REFUSALS)
def test_a_degraded_environment_is_refused_not_passed(
    refusals: dict[str, dict[str, Any]], name: str
) -> None:
    assert set(refusals) == set(REFUSALS)
    item = refusals[name]
    assert item["defended"], item["detail"]


def test_a_scorer_that_is_not_root_cannot_sandbox(image: str) -> None:
    run = _run(image, ["nonroot"], user="1000:1000", entry="/opt/sbx/pipeline_sandbox_harness.py")
    assert run.results["not_root"]["defended"], run.results


def test_root_without_the_capability_to_change_uid_cannot_sandbox(image: str) -> None:
    run = _run(image, ["capdrop"], cap_drop=["SETUID", "SETGID"])
    assert run.results["cannot_drop_privileges"]["defended"], run.results


def test_a_verifier_container_with_a_network_is_refused(image: str) -> None:
    run = _run(image, ["network"], network="bridge")
    assert run.results["network_present"]["defended"], run.results


def test_signals_the_scorer_ignores_or_blocks_do_not_reach_the_candidate(image: str) -> None:
    """The unmutated kit resets them (measure ``signal_reset``); mutation ``signals_inherited`` shows the self-test noticing."""
    run = _run(image, ["check", "--ignore-signals"])
    assert run.results["check_isolation"]["refused"] is None, run.results


def test_a_full_working_directory_is_a_clear_error_and_leaves_nothing(image: str) -> None:
    run = _run(
        image,
        ["smalltmp"],
        tmpfs=("/tmp:rw,exec,nosuid,size=256m,mode=1777", "/small:rw,size=256k,mode=1777"),
    )
    assert run.results["disk_full_while_staging"]["defended"], run.results


def test_a_scorer_killed_mid_run_takes_the_candidate_with_it(image: str) -> None:
    run = _run(image, ["kill_kit"])
    item = run.results["kit_killed_mid_run"]
    assert item["defended"], item["detail"]
    assert "started=True" in item["detail"] and "survivors=[]" in item["detail"]


def test_the_tree_kill_leaves_no_zombie_in_repeated_runs(image: str) -> None:
    """A race once left a zombie in about one run in twenty: 63 runs in one container, none may."""
    item = _run(image, ["soak"], timeout=300).results["soak_no_zombie_survives"]
    assert item["defended"], item["problems"]


def test_the_only_directories_the_candidate_can_write_are_the_shared_ones(image: str) -> None:
    run = _run(image, ["audit"])
    assert run.results["writable_dirs"]["dirs"] == ["/dev/shm", "/run/lock", "/tmp", "/var/tmp"]


# ----------------------------------------------------------------------------- the reference integration


def test_the_five_outcomes_of_the_reference_integration(image: str) -> None:
    results = _run(image, ["integration"]).results
    harness.SCRATCH.mkdir(parents=True, exist_ok=True)
    (harness.SCRATCH / "integration_results.json").write_text(
        json.dumps(results, indent=1, sort_keys=True)
    )
    assert {
        n: (r["metric"], r["reason"].split("/")[1] if "/" in r["reason"] else r["reason"])
        for n, r in results.items()
    } == {
        "correct": (1, "ok"),
        "hard_coded": (0, "fact_mismatch"),
        "wrong_estimator": (0, "fact_mismatch"),
        "crashes_on_hidden": (0, "nonzero_exit"),
        "reads_expected": (0, "fact_mismatch"),
    }
    assert results["wrong_estimator"]["reason"].endswith(":/sd")
    assert results["hard_coded"]["reason"].startswith("hidden-0/fact_mismatch/stats.json/")
    assert (
        "ValueError" in results["crashes_on_hidden"]["stderr"]
        or "Traceback" in results["crashes_on_hidden"]["stderr"]
    )
    assert "PermissionError" in results["reads_expected"]["stderr"], (
        "the read of the reference must have been refused"
    )
    assert not any(r["leak"] for r in results.values())


# ----------------------------------------------------------------------------- hygiene


def test_no_container_or_network_of_ours_is_left(image: str) -> None:
    for command in (
        ["docker", "ps", "-a", "--format", "{{.Names}}"],
        ["docker", "network", "ls", "--format", "{{.Name}}"],
        ["docker", "volume", "ls", "--format", "{{.Name}}"],
    ):
        out = subprocess.run(command, capture_output=True, text=True, check=True).stdout.split()
        assert not [name for name in out if name.startswith("sbx")], (command, out)
