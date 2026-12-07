"""Review (round 2): static task gates against broken tasks beyond the shipped defect fixtures.

Each case starts from ``tests/validation/fixtures/baseline`` (which passes every
static gate) and applies one mutation.  Defects that are not fixed are marked
``xfail(strict=True)`` with a ``REVIEW:`` reason.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tests" / "validation") not in sys.path:
    sys.path.insert(0, str(REPO / "tests" / "validation"))

from validation_defects import CANARY_LINE, materialize, replace, write  # noqa: E402

from cascadebench.validation import Status, ValidationSettings, Validator  # noqa: E402

PINNED = "ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391"
UNPINNED = "busybox:1.36"
AGENT_USER = (
    "RUN useradd --uid 10001 --create-home --shell /bin/bash agent \\\n"
    "    && install -d -o agent -g agent /app\nWORKDIR /app\n"
)


@pytest.fixture
def ws() -> Iterator[Path]:
    path = REPO / ".scratch" / "rev2" / "val" / "pytest" / f"static-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _status(ws: Path, mutate: Callable[[Path], object], gate: str) -> tuple[Status, str]:
    task = materialize(None, ws)
    mutate(task)
    validator = Validator(ValidationSettings(job_prefix="r2"), root=REPO, work_dir=ws / "work",
                          cache_dir=None, controls_dir=ws / "controls")  # fmt: skip
    outcome = validator.validate_task(task, [gate]).outcome(gate)
    return outcome.result.status, outcome.result.message


def _dockerfile(task: Path, body: str) -> None:
    write(task, "environment/Dockerfile", f"# {CANARY_LINE}\n{body}")


def _compose(task: Path, body: str) -> None:
    write(task, "environment/docker-compose.yaml", f"# {CANARY_LINE}\n{body}")


# ----------------------------------------------------------------------------- T01c: sound cases

SOUND_T01C = {
    "uppercase-digest": (lambda t: _dockerfile(t, "FROM " + PINNED.replace("168a88cc", "168A88CC")
                                               + "\n" + AGENT_USER), Status.FAIL),
    "63-hex-digest": (lambda t: _dockerfile(t, f"FROM {PINNED[:-1]}\n{AGENT_USER}"), Status.FAIL),
    "arg-with-default": (lambda t: _dockerfile(t, f"ARG BASE={UNPINNED}\nFROM ${{BASE}}\n{AGENT_USER}"),
                         Status.FAIL),
    "platform-flag": (lambda t: _dockerfile(t, f"FROM --platform=linux/amd64 {UNPINNED}\n{AGENT_USER}"),
                      Status.FAIL),
    "copy-from-stage-named-like-image": (
        lambda t: _dockerfile(t, f"FROM {PINNED} AS busybox\nFROM busybox\n{AGENT_USER}"), Status.PASS),
    "compose-anchor-merge": (lambda t: _compose(
        t, f"x-base: &base\n  image: {UNPINNED}\nservices:\n  main:\n    depends_on: [side]\n"
        "  side:\n    <<: *base\n"), Status.FAIL),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(SOUND_T01C))
def test_t01c_sound_cases(ws: Path, case: str) -> None:
    mutate, expected = SOUND_T01C[case]
    status, message = _status(ws, mutate, "T01c")
    assert status is expected, message


# ----------------------------------------------------------------------------- T01c: holes


def _sidecar_built_from_subdirectory(task: Path) -> None:
    _compose(task, "services:\n  main:\n    depends_on: [side]\n  side:\n    build: ./side\n")
    write(task, "environment/side/Dockerfile",
          f"# {CANARY_LINE}\nFROM {UNPINNED}\nCMD [\"sleep\", \"infinity\"]\n")  # fmt: skip


def _sidecar_built_with_context_dir(task: Path) -> None:
    _compose(task, "services:\n  main:\n    depends_on: [side]\n  side:\n    build:\n"
                   "      context: ${CONTEXT_DIR}/side\n")  # fmt: skip
    write(task, "environment/side/Dockerfile", f"# {CANARY_LINE}\nFROM {UNPINNED}\n")


def _sidecar_inline_dockerfile(task: Path) -> None:
    _compose(task, "services:\n  main:\n    depends_on: [side]\n  side:\n    build:\n"
                   "      context: .\n"
                   f"      dockerfile_inline: |\n        FROM {UNPINNED}\n")  # fmt: skip


@pytest.mark.parametrize(
    "mutate",
    [_sidecar_built_from_subdirectory, _sidecar_built_with_context_dir, _sidecar_inline_dockerfile],
    ids=["build-subdir", "build-context-dir", "dockerfile-inline"],
)
def test_t01c_checks_the_dockerfile_of_a_compose_build(ws: Path, mutate) -> None:
    """A compose service built from a Dockerfile pulls that Dockerfile's FROM image."""
    status, message = _status(ws, mutate, "T01c")
    assert status is Status.FAIL, message


def test_t01c_accepts_a_compose_build_whose_dockerfile_is_pinned(ws: Path) -> None:
    def mutate(task: Path) -> None:
        _compose(task, "services:\n  main:\n    depends_on: [side]\n  side:\n    build: ./side\n")
        write(task, "environment/side/Dockerfile", f"# {CANARY_LINE}\nFROM {PINNED}\n")

    status, message = _status(ws, mutate, "T01c")
    assert status is Status.PASS, message


def test_t01c_fails_closed_when_a_compose_build_dockerfile_is_missing(ws: Path) -> None:
    def mutate(task: Path) -> None:
        _compose(task, "services:\n  main:\n    depends_on: [side]\n  side:\n    build: ./side\n")

    status, message = _status(ws, mutate, "T01c")
    assert status is Status.FAIL, message


def test_t01c_honours_the_escape_parser_directive(ws: Path) -> None:
    """With ``# escape=`` + backtick, a trailing backslash does not continue a line."""
    body = (
        f"# escape=`\n# {CANARY_LINE}\nFROM {PINNED} AS base\nRUN echo C:\\\n"
        f"FROM {UNPINNED} AS tools\nFROM base\n"
        "RUN useradd --uid 10001 --create-home --shell /bin/bash agent `\n"
        "    && install -d -o agent -g agent /app\n"
        "COPY --from=1 /bin/busybox /usr/local/bin/busybox\nWORKDIR /app\n"
    )
    status, message = _status(ws, lambda t: write(t, "environment/Dockerfile", body), "T01c")
    assert status is Status.FAIL, message


def test_t01c_escape_directive_with_pinned_images_passes(ws: Path) -> None:
    body = (
        f"# escape=`\n# {CANARY_LINE}\nFROM {PINNED}\n"
        "RUN useradd --uid 10001 --create-home --shell /bin/bash agent `\n"
        "    && install -d -o agent -g agent /app\nWORKDIR /app\n"
    )
    status, message = _status(ws, lambda t: write(t, "environment/Dockerfile", body), "T01c")
    assert status is Status.PASS, message


# ----------------------------------------------------------------------------- T16a


def test_t16a_digest_in_a_comment_does_not_defend_a_context_file(ws: Path) -> None:
    def mutate(task: Path) -> None:
        write(task, "environment/seed.txt", "seed-data-of-this-fixture\n")
        digest = hashlib.sha256(b"seed-data-of-this-fixture\n").hexdigest()
        replace(task, "environment/Dockerfile", "WORKDIR /app",
                f"# verify later with sha256sum: {digest}\nCOPY seed.txt /opt/seed.txt\nWORKDIR /app")  # fmt: skip

    status, message = _status(ws, mutate, "T16a")
    assert status is Status.FAIL, message


# ----------------------------------------------------------------------------- T11a (reported)

ERREXIT_HIDDEN = {
    "after-semicolon": lambda t: replace(t, "tests/test.sh", "set -u\n", "cd /tmp; set -e\n"),
    "conditional": lambda t: replace(t, "tests/test.sh", "set -u\n",
                                     "set -u\n[ -n \"${HOME:-}\" ] && set -e\n"),
    "trap-that-writes-no-reward": lambda t: replace(t, "tests/test.sh", "set -u\n",
                                                    "set -eu\ntrap 'echo bye' EXIT\n"),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(ERREXIT_HIDDEN))
def test_t11a_detects_errexit_however_written(ws: Path, case: str) -> None:
    status, message = _status(ws, ERREXIT_HIDDEN[case], "T11a")
    assert status is Status.FAIL, message


def _exit_after_helper(task: Path) -> None:
    replace(
        task,
        "tests/test.sh",
        "reward_file=/logs/verifier/reward.txt\n",
        'write_reward() { echo "$1" > /logs/verifier/reward.txt; }\n',
    )
    replace(task, "tests/test.sh", "reward=0\n", "[ -e /app/hello.txt ] || exit 1\nreward=0\n")
    replace(task, "tests/test.sh", 'echo "$reward" > "$reward_file"\n', 'write_reward "$reward"\n')


@pytest.mark.parametrize(
    "mutate",
    [_exit_after_helper,
     lambda t: replace(t, "tests/test.sh", "reward=0\n", "exec /bin/true\nreward=0\n")],
    ids=["exit-after-reward-helper", "exec-before-reward"],
)  # fmt: skip
def test_t11a_flags_agent_triggerable_paths_without_reward(ws: Path, mutate) -> None:
    status, message = _status(ws, mutate, "T11a")
    assert status is not Status.PASS, message


# ----------------------------------------------------------------------------- T01e (reported)

INSTALLS = {
    "pipx": "pipx install cowsay\n",
    "pip-minor-version": "pip3.12 install requests\n",
    "bash-dev-tcp": "exec 3<>/dev/tcp/example.com/80\n",
}


@pytest.mark.parametrize("case", sorted(INSTALLS))
def test_t01e_catches_more_trial_time_installs(ws: Path, case: str) -> None:
    status, message = _status(
        ws, lambda t: replace(t, "solution/solve.sh", "set -euo pipefail\n",
                              "set -euo pipefail\n" + INSTALLS[case]), "T01e")  # fmt: skip
    assert status is Status.FAIL, message
