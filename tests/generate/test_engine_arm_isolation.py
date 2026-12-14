"""M4c-06: what an agent can see, and what it cannot, in each arm of a matched trio.

The pilot runs the three arms of a pair (correction, control, clean) on workspaces that carry the
same QA number.  A reader who held the clean arm's register next to the control's would find the
rows that differ, and so the fault (the review's probe, ``test_review_engine_m4c_arms.py``, holds
that if both files were accessible).  Whether anything can carry one arm's files to another is
therefore a property of the run, and the part of it that a task can guarantee is tested here:

* what reaches the agent's image is the directory ``environment/workspace/`` of that one arm and
  nothing else.  In that tree there is no seed and no task name of any arm of the trio, and no
  private content of the arm's own ``tests/`` or ``solution/``.  A file of another arm is there
  only where it is the same bytes at the same path: the correction and the control trees are
  identical by design (D-21), and the files that make the clean arm differ (its register, its
  sensor log and what is derived from them) never appear in the other two trees, nor theirs in
  the clean one;
* the isolation overlay of the task keeps ``network_mode: none`` on the only service, so an agent
  cannot fetch another arm's files from anywhere;
* every instance has its own task directory, its own image build context and its own name.

That each attempt is a fresh container and a fresh agent conversation, and that no matched CSV and
no transcript is an input of any agent, is a property of Harbor's trials and of the runner
(docs/ENGINE.md section 17.3, docs/PILOT_RUNBOOK.md phase 4.0).  No test here runs Harbor or reads
its code: the two tests at the end only check that the documents state the guarantee and name the
run-time check (the gateway's session-collision stop), and that the runner's docstring and
docs/RUNNER.md carry the sentences that the documents cite.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import engine_support as support
import pytest
import yaml

from cascadebench.generate import _pure
from cascadebench.harbor.routes import task_network_isolated

ROOT = support.ROOT
WORKSPACE = "environment/workspace/"
#: The tiers and arms of the pilot: two pairs of each tier (the second has other factors).
PAIRS = [support.T1_PAIRS[0], support.T1_PAIRS[5], support.T2_PAIRS[0], support.T2_PAIRS[5]]
ARMS = support.ARMS


def _instances(pair: int) -> dict[str, object]:
    return dict(zip(ARMS, support.trio(pair), strict=True))


def _agent_tree(instance) -> dict[str, bytes]:
    """Everything the agent's image holds of the task: the files that the Dockerfile copies."""
    return {
        path.removeprefix(WORKSPACE): spec.content
        for path, spec in instance.files.items()
        if path.startswith(WORKSPACE)
    }


def _private(instance) -> dict[str, bytes]:
    return {
        path: spec.content
        for path, spec in instance.files.items()
        if path.startswith(("tests/", "solution/"))
    }


@pytest.mark.parametrize("pair", PAIRS)
def test_the_build_context_holds_the_workspace_the_dockerfile_and_the_overlay_only(
    pair: int,
) -> None:
    for arm, instance in _instances(pair).items():
        environment = sorted(p for p in instance.files if p.startswith("environment/"))
        outside = [
            p
            for p in environment
            if not p.startswith(WORKSPACE)
            and p not in ("environment/Dockerfile", "environment/docker-compose.yaml")
        ]
        assert outside == [], (arm, outside)
        # nothing the agent can read is a link or a hidden file of the test side
        assert not any("tests" in p.split("/") or "solution" in p.split("/") for p in environment)


@pytest.mark.parametrize("pair", PAIRS)
def test_the_dockerfile_copies_the_workspace_and_nothing_else(pair: int) -> None:
    for arm, instance in _instances(pair).items():
        dockerfile = instance.files["environment/Dockerfile"].content.decode()
        copies = re.findall(r"^(?:COPY|ADD)\b.*$", dockerfile, flags=re.MULTILINE)
        assert len(copies) == 1 and copies[0].startswith("COPY ") and " workspace/ " in copies[0], (
            arm
        )
        assert "tests" not in copies[0] and "solution" not in copies[0]
        assert "--from" not in dockerfile  # no stage, no other image
        # every file of the workspace is pinned by the image build: the tree is exactly what is listed
        listed = set(re.findall(r"^\s*'[0-9a-f]{64}  ([^']+)' \\$", dockerfile, flags=re.MULTILINE))
        scripts = {p for p in _agent_tree(instance) if not p.startswith("cache/")}
        assert listed <= set(_agent_tree(instance)) and scripts <= listed | {
            p for p in scripts if p.startswith("cache/")
        }, arm


@pytest.mark.parametrize("pair", PAIRS)
def test_no_seed_no_private_content_and_no_other_arm_in_the_agents_tree(pair: int) -> None:
    trio = _instances(pair)
    for arm, instance in trio.items():
        tree = _agent_tree(instance)
        blob = b"\x00".join(tree[name] for name in sorted(tree))
        identity = instance.identity
        # seeds and names: the instance seed in every common form, the master seed, the task name
        tokens = {
            str(identity.instance_seed).encode(),
            f"{identity.instance_seed:x}".encode(),
            identity.name.encode(),
            str(support.PUBLIC.value).encode(),
            support.PUBLIC.name.encode(),
            b"world_truth",
            b"world_obs",
            b"reference.json",
            b"solve.sh",
        }
        for other_arm, other in trio.items():
            if other_arm == arm:
                continue
            tokens |= {
                str(other.identity.instance_seed).encode(),
                other.identity.name.encode(),
                other.identity.name.rsplit("-", 1)[1].encode(),
            }
        for token in sorted(tokens):
            assert token not in blob, (arm, token)
        # nothing of tests/ or solution/: no file, no digest of one, no long run of its bytes
        for name, content in _private(instance).items():
            assert content not in tree.values(), (arm, name)
            digest = hashlib.sha256(content).hexdigest().encode()
            assert digest not in blob, (arm, name)
            # A run of the file's bytes.  The verifier's Python modules share signatures with the
            # scripts that the workspace ships and the declarative spec is the text of FORMATS.md
            # (both by design), so only the data and the shell files are judged by runs of bytes;
            # the oracle shares short snippets with the scripts too, so its runs are longer.
            if name.endswith(".py"):
                continue
            run = 64 if name.startswith("tests/") else 512
            for start in range(0, max(len(content) - run + 1, 0), run // 2):
                assert content[start : start + run] not in blob, (arm, name, start)
        # the instruction is not in the tree either
        for line in instance.files["instruction.md"].content.decode().splitlines():
            if len(line) > 60:
                assert line.encode() not in blob, (arm, line[:40])


@pytest.mark.parametrize("pair", PAIRS)
def test_no_file_of_another_arm_is_in_the_tree(pair: int) -> None:
    trio = _instances(pair)
    trees = {arm: _agent_tree(instance) for arm, instance in trio.items()}
    for arm, tree in trees.items():
        # one path set: an arm has no file of its own that another arm lacks
        assert set(tree) == set(trees["correction"]), arm
        values = set(tree.values())
        for other_arm, other in trees.items():
            if other_arm == arm:
                continue
            for name, content in other.items():
                # a file of another arm is here only where it is the same bytes at the same path
                # (the shared scripts, the data every arm receives): never as another path or a
                # different version of one
                if content in values:
                    assert tree[name] == content, (arm, other_arm, name)
    # the correction and the control receive the same workspace, byte for byte (D-21: the review of
    # a control says nothing of the fault, and the two differ only in what is scored)
    assert trees["correction"] == trees["control"]
    # the files that make the clean arm differ are its own: the register and the sensor log (the
    # two matched CSVs of the review's probe) and what is derived from them never appear in the other
    # two trees, at any path, and theirs never appear in the clean tree
    clean = trees["clean"]
    differ = sorted(p for p in clean if clean[p] != trees["correction"][p])
    assert {"data/readings.csv", "data/sensor_log.csv"} <= set(differ), differ
    for other in ("correction", "control"):
        for path in differ:
            assert clean[path] not in trees[other].values(), (other, path)
            assert trees[other][path] not in clean.values(), (other, path)


@pytest.mark.parametrize("pair", PAIRS)
def test_the_overlay_keeps_network_mode_none_on_the_only_service(pair: int, tmp_path: Path) -> None:
    for arm, instance in _instances(pair).items():
        overlay = instance.files["environment/docker-compose.yaml"].content
        assert overlay == _pure._ISOLATED_COMPOSE, arm  # byte for byte the framework's overlay
        document = yaml.safe_load(overlay)
        assert set(document) == {"services"} and set(document["services"]) == {"main"}
        assert document["services"]["main"]["network_mode"] == "none"
        task = tmp_path / arm
        (task / "environment").mkdir(parents=True)
        (task / "environment/docker-compose.yaml").write_bytes(overlay)
        assert task_network_isolated(task), arm  # as the runner judges it
        # and the task's own configuration does not override it
        config = instance.files["task.toml"].content.decode()
        assert 'network_mode = "public"' in config  # Harbor's value; the overlay has the last word
        assert "allow_internet" not in config


@pytest.mark.parametrize("pair", PAIRS)
def test_every_instance_is_its_own_task_with_a_name_a_seed_and_a_context(pair: int) -> None:
    trio = list(_instances(pair).values())
    assert len({i.identity.name for i in trio}) == 3
    # the arms of a pair are drawn from one instance seed (a matched design); the seed never
    # reaches an agent (above), and the trees are three
    assert len({i.identity.instance_seed for i in trio}) == 1
    assert len({i.tree_digest for i in trio}) == 3
    # the three build contexts are three directories of a pool: nothing links one to another
    names = {i.identity.name for i in trio}
    for instance in trio:
        assert not any(
            spec.content and any(name.encode() in spec.content for name in names)
            for path, spec in instance.files.items()
            if path.startswith("environment/")
        )


# ----------------------------------------------------------------------------- the run


def test_the_documents_say_what_the_runner_guarantees() -> None:
    """A check of the documents only: they state the guarantee, say whose it is (Harbor's trial,
    with the file, the function and the Harbor version that ``pyproject.toml`` pins), say what a
    trial is, and name the run-time check of the runner: ENGINE 17.3, the runbook's 4.0 and the
    decision D-25 (the verification of the amendment of 1.4.0 found D-25 without the version and
    the definition of a trial)."""
    engine = (ROOT / "docs/ENGINE.md").read_text()
    runbook = (ROOT / "docs/PILOT_RUNBOOK.md").read_text()
    decisions = (ROOT / "docs/DECISIONS.md").read_text().splitlines()
    [d25] = [line for line in decisions if line.startswith("| D-25 |")]
    pin = re.search(r'"harbor==([0-9.]+)"', (ROOT / "pyproject.toml").read_text())
    assert pin is not None
    for text in (engine, runbook):
        assert "matched CSVs and transcripts never reach an agent" in text
    assert "matched CSVs and transcripts of the other arms never reach an agent" in d25
    for text in (engine, runbook, d25):
        assert "fresh container" in text
        assert "fresh agent conversation" in text
        assert "harbor/trial/trial.py" in text and "Trial._init_agent" in text
        assert "gateway.session_collision" in text
        assert "(task, condition, attempt)" in text
        assert f"Harbor ({pin[1]})" in text or f"Harbor {pin[1]}" in text
    assert "network_mode: none" in engine
    assert "## 17." in engine


def test_a_trial_is_one_container_and_one_conversation_in_the_code_the_pilot_uses() -> None:
    """The sentences that the documents cite, in the runner's docstring and in docs/RUNNER.md.

    This is a check of text, not of behaviour: it does not run Harbor or read Harbor's code (a
    runner that resumed jobs and shared one session would pass it; the independent check of 1.4.0,
    ISO-3).  What makes a trial fresh is Harbor's own: a new agent and a session id
    ``<trial name>__agent`` per trial (``harbor/trial/trial.py``, ``Trial._init_agent``), whether
    the job is new or resumed; what the runner adds at run time is the gateway's check of the keys:
    no attribution for a key that two trials recorded (``gateway.session_collision``) and a stop
    after a batch whose trial spent tokens without attribution (docs/RUNNER.md)."""
    runner = (ROOT / "src/cascadebench/runner/engine.py").read_text()
    # fresh Harbor jobs (never a resumed one) carry every unit that has no accepted result; the
    # reasons are operational (docs/RUNNER.md 5.1), not the freshness of a trial
    assert "never resumed in place" in runner and "*fresh* batch" in runner
    gateway = (ROOT / "docs/RUNNER.md").read_text()
    assert (
        "`<trial name>__agent`, unique" in gateway
    )  # one session key per trial, so per conversation
    assert "never `harbor job resume`" in gateway
    # the runner states what it knows of a trial's containers by the compose project of the trial
    assert "com.docker.compose.project" in gateway
    # and gives no attribution to two trials of a batch that recorded one session key
    assert "gateway.session_collision" in gateway
