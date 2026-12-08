"""Static gates: the baseline passes them all, and each defect fixture fails exactly its gates."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from validation_defects import CONTRACT_GATES, DEFECTS

from cascadebench.validation import REGISTRY, Level, Status
from cascadebench.validation.gates_static import unknown_keys
from cascadebench.validation.session import NetworkIsolationError, isolate_network
from cascadebench.validation.taskfiles import dockerfile_instructions

STATIC_IDS = [g.id for g in REGISTRY.select(Level.TASK) if g.implemented and not g.needs_docker]


def _static(make_validator, task: Path):
    return make_validator(task).validate_task(task, STATIC_IDS)


def test_baseline_passes_every_static_gate(make_task, make_validator) -> None:
    task = make_task(None)
    report = _static(make_validator, task)
    statuses = {o.gate.id: o.result.status for o in report.outcomes}
    expected = dict.fromkeys(STATIC_IDS, Status.PASS)
    expected.update(dict.fromkeys(CONTRACT_GATES, Status.NOT_APPLICABLE))
    assert statuses == expected, {
        o.gate.id: o.result.message for o in report.outcomes if o.result.status is not Status.PASS
    }


@pytest.mark.parametrize("defect", DEFECTS, ids=[d.name for d in DEFECTS])
def test_defect_fails_exactly_its_static_gates(defect, make_task, make_validator) -> None:
    task = make_task(defect.name)
    report = _static(make_validator, task)
    failed = {o.gate.id for o in report.outcomes if o.result.status is Status.FAIL}
    details = {o.gate.id: o.result.message for o in report.outcomes if o.gate.id in failed}
    assert failed == set(defect.static), details


def test_every_static_gate_is_proven_by_a_defect() -> None:
    proven = set().union(*(d.static for d in DEFECTS), CONTRACT_GATES)
    # T07a, T09a, ...: every implemented static gate has a fixture that it catches.
    assert set(STATIC_IDS) <= proven, sorted(set(STATIC_IDS) - proven)


def test_the_gates_proven_elsewhere_have_dedicated_broken_fixture_tests() -> None:
    tests = Path(__file__).parent
    text = "\n".join(
        (tests / name).read_text()
        for name in (
            "test_gates_scorer.py",
            "test_gates_semantic.py",
            "test_gates_family.py",
            "test_gates_suite.py",
            "test_gates_nested.py",
            "test_gates_pipeline.py",
        )
    )
    for gate_id in CONTRACT_GATES:
        assert f'"{gate_id}"' in text or f"_{gate_id.lower()}(" in text, gate_id


def test_every_docker_gate_is_targeted_by_a_defect_or_the_smoke_task() -> None:
    docker_ids = {g.id for g in REGISTRY.select(Level.TASK) if g.needs_docker}
    targeted = set().union(*(d.dynamic for d in DEFECTS))
    # T02b, T03a, T05a and T05b are exercised on the smoke task; see test_validation_docker.py.
    # T16b and T16d have fake-runner tests in test_gates_suite.py and real runs in
    # test_validation_docker.py; T07b, T07c and T16c are targeted by defects of their own.
    assert docker_ids - targeted == {"T02b", "T03a", "T05a", "T05b", "T16b", "T16d"}


def test_lint_ignore_list_is_honoured(make_task, make_validator) -> None:
    task = make_task("root-agent")
    report = make_validator(task, lint_ignore=("root-agent",)).validate_task(task, ["T01a"])
    assert report.status_of("T01a") is Status.PASS


def test_lint_ignore_list_rejects_unknown_rules(make_task, make_validator) -> None:
    task = make_task(None)
    report = make_validator(task, lint_ignore=("no-such-rule",)).validate_task(task, ["T01a"])
    assert report.status_of("T01a") is Status.FAIL
    assert "no-such-rule" in report.outcome("T01a").result.message


def test_task_lint_suppressions_produce_a_warning(make_task, make_validator) -> None:
    task = make_task(None)
    with (task / "task.toml").open("a", encoding="utf-8") as handle:
        handle.write('\n[metadata.harbor.lint]\nignore = ["root-agent"]\n')
    report = make_validator(task).validate_task(task, ["T01a"])
    assert report.status_of("T01a") is Status.WARN


def test_unmarked_early_exit_in_test_script_warns(make_task, make_validator) -> None:
    task = make_task(None)
    path = task / "tests/test.sh"
    path.write_text(
        path.read_text().replace(
            "  # verifier-broken: without the fixture no honest reward exists", ""
        )
    )
    report = make_validator(task).validate_task(task, ["T11a"])
    assert report.status_of("T11a") is Status.WARN


# V12: T11a reads commands, not lines. Each case is one edit of the baseline test.sh
# (old text, new text) and the status T11a must give.
T11A_CASES = {
    # still sound: no false positives
    "pipefail-only": ("set -u\n", "set -uo pipefail\n", Status.PASS),
    "quoted-set-e": ("set -u\n", "set -u\necho \"run: cd x; set -e\" >&2\n", Status.PASS),
    "exec-redirect-only": ("set -u\n", "set -u\nexec >/tmp/verifier.log 2>&1\n", Status.PASS),
    "exec-fd-redirect": ("set -u\n", "set -u\nexec 3>&1\n", Status.PASS),
    "trap-writes-reward": ("set -u\n", "set -eu\ntrap 'echo 0 > /logs/verifier/reward.txt' EXIT\n",
                           Status.PASS),
    "trap-calls-writer": ("set -u\n", "set -eu\nfinish() {\n  echo 0 > /logs/verifier/reward.txt\n}\n"
                          "trap finish EXIT\n", Status.PASS),
    "exit-right-after-write": ("reward=0\n", "[ -d /app ] || { echo 0 > \"$reward_file\"; exit 0; }\n"
                               "reward=0\n", Status.PASS),
    "writer-function-called-last": (
        'echo "$reward" > "$reward_file"\n',
        'write_reward() {\n  echo "$1" > "$reward_file"\n  exit 0\n}\nwrite_reward "$reward"\n',
        Status.PASS),
    # caught
    "errexit-after-and": ("set -u\n", "set -u\ntrue && set -e\n", Status.FAIL),
    "errexit-long-option": ("set -u\n", "set -u\nset -o errexit\n", Status.FAIL),
    "errexit-in-braces": ("set -u\n", "set -u\n{ set -e; }\n", Status.FAIL),
    "trap-without-reward": ("set -u\n", "set -eu\ntrap 'rm -f /tmp/x' EXIT\n", Status.FAIL),
    "writer-never-called": ('echo "$reward" > "$reward_file"\n',
                            'write_reward() { echo "$1" > "$reward_file"; }\n', Status.FAIL),
    "exec-program-early": ("reward=0\n", "exec /bin/true\nreward=0\n", Status.WARN),
    "exit-in-and-list": ("reward=0\n", "[ -f /app/hello.txt ] || exit 1\nreward=0\n", Status.WARN),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(T11A_CASES))
def test_t11a_reads_commands(make_task, make_validator, case: str) -> None:
    old, new, expected = T11A_CASES[case]
    task = make_task(None)
    path = task / "tests/test.sh"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))
    outcome = make_validator(task).validate_task(task, ["T11a"]).outcome("T11a")
    assert outcome.result.status is expected, outcome.result.message


# V13: more trial-time installs and downloads, and look-alikes that must not match.
T01E_CASES = {
    "pip3.12": ("pip3.12 install requests", Status.FAIL),
    "python -m pip with options": ("python3 -I -m pip -q install x", Status.FAIL),
    "pipx": ("pipx run cowsay", Status.FAIL),
    "poetry": ("poetry install --no-root", Status.FAIL),
    "bunx": ("bunx cowsay", Status.FAIL),
    "go mod download": ("go mod download", Status.FAIL),
    "dpkg -i": ("dpkg -i /tmp/x.deb", Status.FAIL),
    "dev tcp": ("cat < /dev/tcp/example.com/80", Status.FAIL),
    "nc in pipeline": ("printf 'GET /' | nc example.com 80", Status.FAIL),
    "scp": ("scp host:/x /app/x", Status.FAIL),
    "git -C fetch": ("git -C /app fetch origin", Status.FAIL),
    "ssh-keygen is local": ("ssh-keygen -t ed25519 -N '' -f /tmp/k", Status.PASS),
    "echo of a word": ('echo "pip is not used; nc neither"', Status.PASS),
    "https in a string": ('echo "see https://example.com"', Status.PASS),
    "git log": ("git -C /app log --oneline", Status.PASS),
}


@pytest.mark.parametrize("case", sorted(T01E_CASES))
def test_t01e_patterns(make_task, make_validator, case: str) -> None:
    line, expected = T01E_CASES[case]
    task = make_task(None)
    path = task / "solution/solve.sh"
    path.write_text(path.read_text().replace("set -euo pipefail\n", f"set -euo pipefail\n{line}\n"))
    outcome = make_validator(task).validate_task(task, ["T01e"]).outcome("T01e")
    assert outcome.result.status is expected, outcome.result.message


def test_canary_policy_can_be_disabled(make_task, make_validator) -> None:
    task = make_task("missing-canary")
    report = make_validator(task, canary_required=False).validate_task(task, ["T15a"])
    assert report.status_of("T15a") is Status.NOT_APPLICABLE


def test_digest_defended_build_context_file_passes(make_task, make_validator) -> None:
    import hashlib

    task = make_task("stale-context-file")
    digest = hashlib.sha256((task / "environment/seed.txt").read_bytes()).hexdigest()
    path = task / "environment/Dockerfile"
    path.write_text(path.read_text().replace(
        "COPY seed.txt /opt/seed.txt\n",
        f"COPY seed.txt /opt/seed.txt\nRUN echo '{digest}  /opt/seed.txt' | sha256sum --check --strict -\n",
    ))  # fmt: skip
    report = make_validator(task).validate_task(task, ["T16a"])
    assert report.status_of("T16a") is Status.PASS


def test_sibling_tasks_with_the_same_name_fail_t15b(make_task, make_validator, workspace) -> None:
    first = make_task(None)
    twin = first.parent / "twin"
    import shutil

    shutil.copytree(first, twin)
    report = make_validator(first).validate_task(first, ["T15b"])
    assert report.status_of("T15b") is Status.FAIL
    assert "twin" in report.outcome("T15b").result.message


def test_dockerfile_instructions_join_continuations_and_skip_comments() -> None:
    text = "# c\nFROM a@sha256:x AS build\nRUN one \\\n  # inner comment\n  two\nCOPY --from=build /x /y\n"
    parsed = [(i.line, i.keyword, i.args) for i in dockerfile_instructions(text)]
    assert parsed == [
        (2, "FROM", "a@sha256:x AS build"),
        (3, "RUN", "one two"),
        (6, "COPY", "--from=build /x /y"),
    ]


def test_unknown_keys_walks_nested_tables_and_lists() -> None:
    from cascadebench.validation._harbor import task_config_model

    data = {
        "schema_version": "1.4",
        "agent": {"timout_sec": 1},
        "environment": {"memory": "1G", "healthcheck": {"command": "true", "retires": 2}},
        "artifacts": ["/a", {"source": "/b", "destinaton": "x"}],
        "metadata": {"anything": {"goes": 1}},
    }
    assert sorted(unknown_keys(data, task_config_model())) == [
        "agent.timout_sec",
        "artifacts[1].destinaton",
        "environment.healthcheck.retires",
    ]


def test_isolate_network_creates_or_merges_the_overlay(tmp_path: Path) -> None:
    single = tmp_path / "single"
    (single / "environment").mkdir(parents=True)
    assert isolate_network(single)["mode"] == "none"
    data = yaml.safe_load((single / "environment/docker-compose.yaml").read_text())
    assert data == {"services": {"main": {"network_mode": "none"}}}

    # V14: every service, sidecars included, loses its network (it used to be an
    # internal default network, which left task-declared networks open).
    multi = tmp_path / "multi"
    (multi / "environment").mkdir(parents=True)
    (multi / "environment/docker-compose.yaml").write_text(
        "services:\n  main:\n    depends_on: [db]\n    networks: [outside]\n    ports: ['8080:80']\n"
        "  db:\n    image: x@sha256:" + "0" * 64 + "\n"
        "  probe:\n    image: x@sha256:" + "0" * 64 + "\n    network_mode: service:db\n"
        "networks:\n  outside: {}\n"
    )
    overlay = isolate_network(multi)
    assert overlay["mode"] == "none" and overlay["services"] == ["db", "main", "probe"]
    data = yaml.safe_load((multi / "environment/docker-compose.yaml").read_text())
    assert "networks" not in data
    assert data["services"]["main"] == {"depends_on": ["db"], "network_mode": "none"}
    assert data["services"]["db"]["network_mode"] == "none"
    assert data["services"]["probe"]["network_mode"] == "service:db"  # shares db's empty namespace


@pytest.mark.parametrize(
    "compose",
    [
        "include: [other.yaml]\nservices:\n  main: {}\n",
        "services:\n  main:\n    extends:\n      file: base.yaml\n      service: main\n",
        "services:\n  main: {}\n  side:\n    network_mode: container:elsewhere\n",
        "services:\n  main:\n    network_mode: service:ghost\n",
        "services: [main]\n",
        "services:\n  main: {\n",
    ],
    ids=[
        "include",
        "extends",
        "container-mode",
        "unknown-service-mode",
        "not-a-mapping",
        "bad-yaml",
    ],
)
def test_isolate_network_refuses_what_it_cannot_cover(tmp_path: Path, compose: str) -> None:
    """V14: a structure the overlay cannot cover raises (T08c then reports not_run), unchanged."""
    path = tmp_path / "environment" / "docker-compose.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(compose)
    with pytest.raises(NetworkIsolationError):
        isolate_network(tmp_path)
    assert path.read_text() == compose
