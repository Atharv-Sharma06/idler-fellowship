"""Gates B08 (reproducible environments, drift monitored) and B09 (standard run protocol shipped).

Real pools of the two frozen families and a copy of the evidence again; the live environment is a
fake one (a machine equal to the recorded one, or with a tool changed or missing), so what passes
here does not depend on what is installed on the machine that runs the tests.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from card_fixtures import REPO, World, edit, findings, quiet_probe, recorded_live

from cascadebench.validation import GateResult, Status
from cascadebench.validation.gates_environment import resolve_key, template_structure_problems

GATEWAY_TEMPLATE = "configs/experiments/gateway-pilot-template.toml"


def failed(result: GateResult, *phrases: str) -> None:
    assert result.status is Status.FAIL, (result.status, result.message)
    text = findings(result)
    for phrase in phrases:
        assert phrase in text, (phrase, text)


# =========================================================================== B08


def test_b08_passes_when_images_packages_pins_and_the_record_agree(world: World) -> None:
    result = world.run("B08")
    assert result.status is Status.PASS, result
    evidence = result.evidence
    assert [t["images"] for t in evidence["tasks"]] == ["pass"] * 4
    installs = [i for t in evidence["tasks"] for i in t["installs"]]
    assert installs and all(i["manager"] == "apt" and not i["unpinned"] for i in installs)
    assert installs[0]["packages"] == ["tmux=3.3a-3"]
    assert evidence["lock"] == {"harbor": "0.28.0", "litellm": "1.112.2",
                                "pyproject_harbor_pin": "0.28.0",
                                "card_harbor_version": "0.28.0"}  # fmt: skip
    assert evidence["fingerprint"]["drift"] == [] and evidence["fingerprint"]["recorded_on"]
    assert str(world.repo) not in json.dumps(result.to_dict())


def test_b08_does_not_need_a_generated_task(world: World, make_task) -> None:
    """Pinning is a property of any task's Dockerfile, so a hand-written task is judged too."""
    result = world.run("B08", [make_task(None)])
    assert result.status is Status.PASS, result


def test_b08_warns_about_live_drift_and_names_every_difference(world: World) -> None:
    probe = quiet_probe(docker_server="99.0.0", docker_compose=None, python="3.99.1")
    result = world.run("B08", probe=probe)
    assert result.status is Status.WARN, result
    assert result.evidence["problems"] == []
    warnings = " | ".join(result.evidence["warnings"])
    assert "docker_server changed" in warnings and "99.0.0" in warnings
    assert "docker_compose is not available now" in warnings and "python changed" in warnings
    drift = {d["key"]: d["kind"] for d in result.evidence["fingerprint"]["drift"]}
    assert drift == {
        "docker_server": "changed",
        "docker_compose": "unavailable",
        "python": "changed",
    }


def test_b08_warns_when_the_installed_harbor_is_not_the_pinned_one(world: World) -> None:
    result = world.run("B08", probe=quiet_probe(harbor="0.29.0"))
    assert result.status is Status.WARN
    warnings = " | ".join(result.evidence["warnings"])
    assert "installed-harbor-is-the-pin" in warnings and "'0.29.0'" in warnings


def test_b08_fails_when_the_drift_record_is_missing(world: World) -> None:
    (world.repo / "docs" / "validation" / "environment-fingerprint.json").unlink()
    result = world.run("B08")
    assert result.status is Status.FAIL
    assert (
        "environment-fingerprint.json" in result.message
        and "not in the repository" in result.message
    )


def test_b08_fails_when_the_drift_record_is_not_a_fingerprint(world: World) -> None:
    record = world.repo / "docs" / "validation" / "environment-fingerprint.json"
    record.write_text("{ not json", encoding="utf-8")
    failed(world.run("B08"), "fingerprint-readable")
    record.write_text('{"schema": "something else"}', encoding="utf-8")
    failed(world.run("B08"), "fingerprint-current", "is not a")


def test_b08_fails_when_the_lock_changed_after_the_record_was_written(world: World) -> None:
    with (world.repo / "uv.lock").open("a", encoding="utf-8") as lock:
        lock.write("# a line the record does not know\n")
    failed(world.run("B08"), "fingerprint-current", "uv_lock_sha256", "the record is stale")


def test_b08_fails_when_pyproject_pins_another_harbor_than_the_card(world: World) -> None:
    edit(world.repo / "pyproject.toml", '"harbor==0.28.0"', '"harbor==0.27.0"')
    failed(world.run("B08"), "pyproject-pins-harbor", "'0.27.0'")


def test_b08_fails_when_the_lock_locks_another_harbor_than_the_card(world: World) -> None:
    edit(world.repo / "uv.lock", 'name = "harbor"\nversion = "0.28.0"',
         'name = "harbor"\nversion = "0.27.9"')  # fmt: skip
    failed(world.run("B08"), "lock-pins-harbor", "'0.27.9'")


def test_b08_fails_when_the_card_names_another_harbor_than_the_files(world: World) -> None:
    edit(world.card, 'harbor_version = "0.28.0"', 'harbor_version = "0.28.1"')
    failed(world.run("B08"), "pyproject-pins-harbor", "lock-pins-harbor")


def test_b08_fails_when_a_task_installs_a_package_without_a_version(world: World) -> None:
    task = world.task("pipeline-0")
    edit(task / "environment" / "Dockerfile", "tmux=3.3a-3", "tmux")
    result = world.run("B08")
    failed(result, "packages-pinned", f"{task.name}/environment/Dockerfile", "tmux: no version")
    [bad] = [i for t in result.evidence["tasks"] for i in t["installs"] if i["unpinned"]]
    assert bad["packages"] == ["tmux"]


def test_b08_fails_when_a_task_image_is_not_pinned_by_digest(world: World) -> None:
    task = world.task("fertilizer-1")
    dockerfile = task / "environment" / "Dockerfile"
    dockerfile.write_text(re.sub(r"@sha256:[0-9a-f]{64}", "", dockerfile.read_text(), count=1))
    failed(world.run("B08"), "images-pinned", task.name, "not pinned by digest")


def test_b08_fails_when_the_recorded_base_image_is_not_the_generated_one(world: World) -> None:
    record = world.repo / "docs" / "validation" / "environment-fingerprint.json"
    data = json.loads(record.read_text())
    data["static"]["base_images"][0]["digest"] = "sha256:" + "0" * 64
    record.write_text(json.dumps(data))
    failed(world.run("B08"), "fingerprint-current", "static.base_images")


def test_b08_fails_when_the_drift_command_does_not_run_the_check_on_the_record(
    world: World,
) -> None:
    edit(world.card, "fingerprint --check docs/validation/environment-fingerprint.json",
         "fingerprint --print")  # fmt: skip
    failed(world.run("B08"), "drift-command-names-the-record")


# =========================================================================== B09


def test_b09_passes_when_the_protocol_ships_and_every_fixed_setting_is_found(world: World) -> None:
    result = world.run("B09")
    assert result.status is Status.PASS, result
    rows = result.evidence["fixed"]
    assert len(rows) == 19 and all(row["ok"] for row in rows)
    assert {row["setting"] for row in rows} == {
        "agent", "attempts", "concurrency policy", "error policy", "denominator rule",
        "timeouts", "resources", "network", "isolation overlay",
    }  # fmt: skip
    files = result.evidence["files"]
    assert files["experiment_placeholders"] > 0 and files["experiment_structure_problems"] == []
    assert "--prereg" in files["analysis_options"] and len(files["preregistration_sha256"]) == 64


def test_resolve_key_walks_dotted_paths_and_arrays_of_tables() -> None:
    data = {"a": {"b": 1}, "conditions": [{"agent": "oracle"}, {"agent": "nop", "x": {"y": 2}}]}
    assert resolve_key(data, "a.b") == [1]
    assert resolve_key(data, "conditions[].agent") == ["oracle", "nop"]
    assert resolve_key(data, "conditions[].x.y") is None  # the first element has no x
    assert resolve_key(data, "a.c") is None and resolve_key(data, "a.b.c") is None
    assert resolve_key({"conditions": []}, "conditions[].agent") is None  # nothing to show
    assert resolve_key({"conditions": {"agent": 1}}, "conditions[].agent") is None  # not an array


def test_the_structure_check_explains_a_placeholder_and_nothing_else() -> None:
    data = tomllib.loads((REPO / GATEWAY_TEMPLATE).read_text(encoding="utf-8"))
    assert template_structure_problems(data) == []
    data["batch_size"] = "eight"
    data["retry"]["unknown_key"] = 1
    del data["conditions"][0]["id"]
    problems = " | ".join(template_structure_problems(data))
    assert "batch_size: Input should be a valid integer" in problems
    assert "retry.unknown_key: Extra inputs are not permitted" in problems
    assert "conditions.0.id: Field required" in problems
    data = tomllib.loads((REPO / GATEWAY_TEMPLATE).read_text(encoding="utf-8"))
    data["unknown"] = "<<FILL: even a placeholder cannot excuse an unknown key>>"
    assert "unknown: Extra inputs are not permitted" in " | ".join(
        template_structure_problems(data)
    )


def test_b09_fails_when_the_experiment_template_is_missing(world: World) -> None:
    (world.repo / GATEWAY_TEMPLATE).unlink()
    result = world.run("B09")
    assert result.status is Status.FAIL and "gateway-pilot-template.toml" in result.message


def test_b09_fails_for_a_template_that_has_no_placeholder_and_could_run_as_shipped(
    world: World,
) -> None:
    path = world.repo / GATEWAY_TEMPLATE
    path.write_text(re.sub(r"<<[^<>]*>>", "x", path.read_text(encoding="utf-8")), encoding="utf-8")
    failed(world.run("B09"), "experiment-template-is-marked", "could run as shipped",
           "experiment-template-refused-by-cb-run")  # fmt: skip


def test_b09_fails_for_a_template_with_a_key_the_runners_schema_does_not_know(world: World) -> None:
    edit(world.repo / GATEWAY_TEMPLATE, "[retry]", "[retry]\nsurprise = 1")
    failed(world.run("B09"), "experiment-template-structure", "retry.surprise")


def test_b09_fails_when_a_condition_names_no_agent(world: World) -> None:
    edit(
        world.repo / GATEWAY_TEMPLATE,
        'id = "oracle"\nagent = "oracle"',
        'id = "oracle"\nagnt = "oracle"',
    )
    failed(world.run("B09"), "experiment-template-structure", "fixed-agent")


def test_b09_fails_when_the_template_leaves_out_a_fixed_setting(world: World) -> None:
    path = world.repo / GATEWAY_TEMPLATE
    path.write_text(re.sub(r"^max_paid_reruns = .*\n", "", path.read_text(), flags=re.M))
    failed(
        world.run("B09"),
        "fixed-error policy",
        "retry.max_paid_reruns is not in the experiment_template",
    )


def test_b09_fails_when_a_fixed_value_is_still_a_placeholder(world: World) -> None:
    edit(world.repo / GATEWAY_TEMPLATE, "max_attempts = 3", 'max_attempts = "<<FILL: how many>>"')
    failed(world.run("B09"), "fixed-error policy", "retry.max_attempts is still a placeholder")


def test_b09_fails_when_the_template_hard_codes_the_concurrency(world: World) -> None:
    edit(world.repo / GATEWAY_TEMPLATE, "batch_size = 8", "batch_size = 8\nconcurrency = 8")
    failed(
        world.run("B09"),
        "fixed-concurrency policy",
        "concurrency is set in the experiment_template",
    )


def test_b09_fails_when_the_preregistration_does_not_load_under_its_strict_schema(
    world: World,
) -> None:
    path = world.repo / "configs" / "prereg" / "pilot-v1.toml"
    path.write_text(path.read_text().replace('primary_invalid_policy = "exclude"\n', ""))
    failed(
        world.run("B09"),
        "preregistration-loads",
        "primary_invalid_policy",
        "fixed-denominator rule",
    )
    path.write_text(path.read_text() + "\nsurprise = 1\n")
    failed(world.run("B09"), "preregistration-loads")


def test_b09_fails_when_the_runbook_does_not_name_the_template(world: World) -> None:
    edit(
        world.repo / "docs" / "PILOT_RUNBOOK.md",
        "gateway-pilot-template.toml",
        "a-template.toml",
        every=True,
    )
    failed(world.run("B09"), "runbook-names", "the experiment template")


def test_b09_fails_for_an_analysis_command_the_cb_application_does_not_have(world: World) -> None:
    edit(world.card, 'analysis_command = "cb analyze"', 'analysis_command = "cb no-such-command"')
    failed(world.run("B09"), "analysis-command-exists", "cb no-such-command")


def test_b09_fails_when_a_task_does_not_fix_a_timeout(world: World) -> None:
    task = world.task("pipeline-1")
    path = task / "task.toml"
    path.write_text(re.sub(r"^build_timeout_sec = .*\n", "", path.read_text(), flags=re.M))
    result = world.run("B09")
    failed(result, "fixed-timeouts", "environment.build_timeout_sec", task.name)
    [row] = [r for r in result.evidence["fixed"] if r["key"] == "environment.build_timeout_sec"]
    assert row["ok"] is False and row["failing"] == [task.name]


def test_b09_fails_when_a_task_has_no_isolation_overlay_or_a_changed_one(world: World) -> None:
    first, second = world.task("fertilizer-0"), world.task("pipeline-0")
    (first / "environment" / "docker-compose.yaml").unlink()
    with (second / "environment" / "docker-compose.yaml").open("a", encoding="utf-8") as overlay:
        overlay.write("# one byte more than the framework's text\n")
    result = world.run("B09")
    failed(result, "fixed-isolation overlay")
    [row] = [r for r in result.evidence["fixed"] if r["setting"] == "isolation overlay"]
    assert row["failing"] == [first.name, second.name]


def test_b09_fails_when_the_settings_file_has_no_default_concurrency(world: World) -> None:
    edit(world.repo / "configs" / "default.toml", "trials = 4\n", "")
    failed(
        world.run("B09"), "fixed-concurrency policy", "concurrency.trials is not in the settings"
    )


def test_b09_is_not_run_for_a_set_without_a_generated_task(world: World, make_task) -> None:
    result = world.run("B09", [make_task(None)])
    assert (
        result.status is Status.NOT_RUN
        and "no task of the set records a generator" in result.message
    )


def test_the_recorded_live_facts_are_a_quiet_environment() -> None:
    assert quiet_probe()() == {k: v for k, v in recorded_live().items()}
    assert quiet_probe(git=None)()["git"] is None
    assert isinstance(Path(REPO), Path)
