"""The environment fingerprint: the record B08 compares with the repository and the machine.

Static facts (the lock's digest, the pins, the images and packages of the Dockerfiles) must agree
with the repository, or the record is stale; live facts (the versions of the tools on the machine)
may drift, and every difference must be reported.  The drift tests use a fake environment, so they
do not depend on what is installed here.
"""

from __future__ import annotations

import getpass
import json
import socket
from pathlib import Path

import pytest
from card_fixtures import REPO, copy_evidence, edit, recorded_live

from cascadebench.validation.card import DEFAULT_CARD_PATH, read_card
from cascadebench.validation.fingerprint import (
    FINGERPRINT_SCHEMA,
    LIVE_KEYS,
    _version_of,
    build_fingerprint,
    check_fingerprint,
    collect_live,
    collect_static,
    main,
    render_dockerfiles,
    run_command,
)

CARD = read_card(REPO / DEFAULT_CARD_PATH)
COMMITTED = REPO / CARD.environment.fingerprint
GOOD_DOCKERFILE = (
    "FROM python:3.13-slim-bookworm@sha256:" + "ab" * 32 + "\n"
    "RUN apt-get update && apt-get install -y --no-install-recommends tmux=3.3a-3\n"
)


def committed() -> dict:
    return json.loads(COMMITTED.read_text(encoding="utf-8"))


def test_the_committed_fingerprint_agrees_with_the_repository_now() -> None:
    """The record is current: uv.lock, the pins and the Dockerfiles are what it says.

    A change of any of them without writing the record again fails here, and B08.
    """
    report = check_fingerprint(committed(), REPO, CARD, live=recorded_live())
    assert report.static_problems == []
    assert report.live_drift == []
    assert report.recorded_on and len(report.recorded_on) == 10


def test_the_committed_fingerprint_holds_the_facts_the_card_promises() -> None:
    data = committed()
    assert data["schema"] == FINGERPRINT_SCHEMA
    assert set(data["live"]) == set(LIVE_KEYS)
    static = data["static"]
    assert (
        static["locked"]["harbor"]
        == static["pyproject_harbor_pin"]
        == CARD.environment.harbor_version
    )
    assert static["apt_packages"] == {"tmux": "3.3a-3"}
    [image] = static["base_images"]
    assert image["digest"].startswith("sha256:") and len(image["digest"]) == 71
    assert "fertilizer-pipeline" in image["used_by"] and "cascade-c1d1" not in image["used_by"]
    assert len(static["uv_lock_sha256"]) == 64 and len(static["isolation_overlay_sha256"]) == 64


def test_the_committed_fingerprint_holds_nothing_personal() -> None:
    """No user name, host name, absolute path or drive: what was installed, not who or where."""
    text = COMMITTED.read_text(encoding="utf-8")
    for needle in (getpass.getuser(), Path.home().name, socket.gethostname(), str(Path.home()),
                   str(REPO), "/home/", "/Users/", "C:\\", "\\\\"):  # fmt: skip
        assert needle not in text, needle


def test_a_record_built_now_agrees_with_the_repository_and_the_machine(tmp_path: Path) -> None:
    root = copy_evidence(tmp_path)
    document, problems = build_fingerprint(root, CARD, live=recorded_live(), today="2026-01-02")
    assert problems == []
    assert document["recorded_on"] == "2026-01-02" and document["static"] == committed()["static"]
    report = check_fingerprint(document, root, CARD, live=recorded_live())
    assert report.static_problems == [] and report.live_drift == []


def test_a_changed_lock_makes_the_record_stale(tmp_path: Path) -> None:
    root = copy_evidence(tmp_path)
    with (root / CARD.environment.lockfile).open("a", encoding="utf-8") as lock:
        lock.write("# a line that changes the digest and nothing else\n")
    report = check_fingerprint(committed(), root, CARD, live=recorded_live())
    assert [p for p in report.static_problems if "uv_lock_sha256" in p]
    assert "the record is stale" in report.static_problems[0]
    assert report.live_drift == []


def test_a_changed_harbor_pin_or_lock_is_a_static_problem(tmp_path: Path) -> None:
    root = copy_evidence(tmp_path)
    edit(root / "pyproject.toml", '"harbor==0.28.0"', '"harbor==0.27.0"')
    text = " | ".join(
        check_fingerprint(committed(), root, CARD, live=recorded_live()).static_problems
    )
    assert "pyproject_harbor_pin" in text
    lock = root / CARD.environment.lockfile
    edit(lock, 'name = "harbor"\nversion = "0.28.0"', 'name = "harbor"\nversion = "0.27.9"')
    text = " | ".join(
        check_fingerprint(committed(), root, CARD, live=recorded_live()).static_problems
    )
    assert "static.locked" in text and "uv_lock_sha256" in text


def test_a_changed_base_image_digest_is_a_static_problem() -> None:
    texts = {name: render_dockerfiles(name) for name in ("fertilizer-measurements",)}
    swapped = {
        name: [t.replace("sha256:f0fa218d", "sha256:00000000") for t in items]
        for name, items in texts.items()
    }
    assert swapped != texts
    report = check_fingerprint(committed(), REPO, CARD, live=recorded_live(), dockerfiles=swapped)
    assert any("static.base_images" in p for p in report.static_problems)


def test_an_unpinned_install_or_image_in_a_family_dockerfile_is_a_static_problem() -> None:
    unpinned_apt = {"fertilizer-measurements": [GOOD_DOCKERFILE.replace("tmux=3.3a-3", "tmux")]}
    report = check_fingerprint(
        committed(), REPO, CARD, live=recorded_live(), dockerfiles=unpinned_apt
    )
    assert any("tmux: no version" in p for p in report.static_problems)
    unpinned_image = {
        "fertilizer-measurements": [GOOD_DOCKERFILE.replace("@sha256:" + "ab" * 32, "")]
    }
    report = check_fingerprint(
        committed(), REPO, CARD, live=recorded_live(), dockerfiles=unpinned_image
    )
    assert any("is not pinned by digest" in p for p in report.static_problems)
    static, problems = collect_static(REPO, CARD, dockerfiles=unpinned_apt)
    assert problems and static["base_images"][0]["used_by"] == ["fertilizer-measurements"]


def test_drift_is_reported_one_difference_at_a_time() -> None:
    now = {**recorded_live(), "docker_server": "99.0.0", "python": "3.99.0", "git": None}
    report = check_fingerprint(committed(), REPO, CARD, live=now)
    assert report.static_problems == []
    found = {item["key"]: item for item in report.live_drift}
    assert set(found) == {"docker_server", "python", "git"}
    assert found["docker_server"] == {"key": "docker_server", "recorded": recorded_live()["docker_server"],
                                      "live": "99.0.0", "kind": "changed"}  # fmt: skip
    assert found["git"]["kind"] == "unavailable" and found["git"]["live"] is None
    lines = report.lines()
    assert any(line.startswith("drift: docker_server changed") for line in lines)
    assert any("drift: git not available now" in line for line in lines)


def test_a_fact_the_record_never_had_is_not_drift() -> None:
    recorded = committed()
    recorded["live"]["docker_server"] = None  # Docker was not reachable when it was written
    now = {**recorded_live(), "docker_server": "29.9.9"}
    assert check_fingerprint(recorded, REPO, CARD, live=now).live_drift == []


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {"schema": "other"},
        {"schema": FINGERPRINT_SCHEMA},
        {"schema": FINGERPRINT_SCHEMA, "static": {}, "live": 3},
    ],
)
def test_a_document_that_is_not_a_fingerprint_is_a_static_problem(document) -> None:
    report = check_fingerprint(document, REPO, CARD, live=recorded_live())
    assert len(report.static_problems) == 1 and "is not a" in report.static_problems[0]


def test_a_missing_or_extra_static_key_is_found() -> None:
    recorded = committed()
    del recorded["static"]["apt_packages"]
    recorded["static"]["invented"] = 1
    text = " | ".join(check_fingerprint(recorded, REPO, CARD, live=recorded_live()).static_problems)
    assert "static.apt_packages is missing from the record" in text
    assert "static.invented is in the record but no longer collected" in text


def test_live_facts_come_from_the_tools_and_a_missing_tool_is_none() -> None:
    calls: list[list[str]] = []

    def runner(argv, timeout):
        calls.append(list(argv))
        if argv[0] == "docker" and "Client.Version" in argv[-1]:
            return 0, "27.1.2\n", ""
        if argv[0] == "docker" and argv[1] == "info":
            return 1, "", "Cannot connect to the Docker daemon at unix:///var/run/docker.sock"
        if argv[0] == "git":
            return 0, "git version 2.50.1 (Apple Git-155)\n", ""
        return 127, "", "OSError"

    live = collect_live(runner)
    assert live["docker_client"] == "27.1.2" and live["git"] == "2.50.1"
    assert live["docker_server"] is None and live["docker_compose"] is None and live["uv"] is None
    assert set(live) == set(LIVE_KEYS)
    assert all(isinstance(argv, list) and "sh" not in argv[:1] for argv in calls)


def test_a_version_is_the_first_version_word_never_a_path_or_a_user() -> None:
    assert _version_of("uv 0.13.13 (/home/someone/.local/bin/uv abc 2026-01-01)") == "0.13.13"
    assert _version_of("v2.40.3-desktop.1") == "v2.40.3-desktop.1"
    assert _version_of("no digits here") is None


def test_a_command_that_cannot_run_is_127_not_an_exception() -> None:
    assert run_command(["no-such-program-b0609"], 5)[0] == 127


# --------------------------------------------------------------------------- command line


def run_main(*args: str) -> int:
    return main(list(args))


def test_the_command_line_writes_checks_and_exits_with_the_documented_status(
    tmp_path: Path, capsys
) -> None:
    root = copy_evidence(tmp_path / "repo")
    target = tmp_path / "record.json"
    assert run_main("--write", str(target), "--root", str(root)) == 0
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["static"] == committed()["static"]  # the copy has the same lock and images
    assert run_main("--check", str(target), "--root", str(root)) == 0
    assert "has not drifted" in capsys.readouterr().out
    # drift only: the machine is not the recorded one
    document["live"]["python"] = "2.7.18"
    target.write_text(json.dumps(document), encoding="utf-8")
    assert run_main("--check", str(target), "--root", str(root)) == 2
    assert "drift: python changed" in capsys.readouterr().out
    # a static problem wins over drift
    document["static"]["uv_lock_sha256"] = "0" * 64
    target.write_text(json.dumps(document), encoding="utf-8")
    assert run_main("--check", str(target), "--root", str(root)) == 1
    assert "static problem" in capsys.readouterr().out
    assert run_main("--check", str(tmp_path / "missing.json"), "--root", str(root)) == 1


def test_the_command_line_prints_without_writing_and_refuses_bad_usage(
    tmp_path: Path, capsys
) -> None:
    root = copy_evidence(tmp_path / "repo")
    assert run_main("--print", "--root", str(root)) == 0
    assert json.loads(capsys.readouterr().out)["schema"] == FINGERPRINT_SCHEMA
    assert run_main("--root", str(root)) == 64  # no action
    assert run_main("--print", "--write", "x.json") == 64  # two actions
    broken = tmp_path / "card.toml"
    broken.write_text("format = 1\n", encoding="utf-8")
    assert run_main("--print", "--root", str(root), "--card", str(broken)) == 64
