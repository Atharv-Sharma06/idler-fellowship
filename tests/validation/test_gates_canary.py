"""T15a and the generation framework's network-isolation overlay.

The overlay is ``environment/docker-compose.yaml`` with ``services: main: network_mode: none``:
fixed infrastructure the generation framework writes into every instance of a family that has a
build context.  It has no benchmark content, so it carries no canary, and T15a exempts it only
when its bytes equal the framework's constant exactly.  Everything else must carry the canary,
and a file that differs from the constant by a single byte is not the overlay.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from validation_defects import CANARY_LINE

from cascadebench.generate import _pure
from cascadebench.validation import Status

PATH = _pure._ISOLATED_COMPOSE_PATH
OVERLAY = _pure._ISOLATED_COMPOSE


def _write(task: Path, relative: str, content: bytes) -> None:
    target = task / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def _t15a(make_validator, task: Path, **options):
    return make_validator(task, **options).validate_task(task, ["T15a"]).outcome("T15a")


def test_the_constant_is_still_the_overlay_the_exemption_assumes() -> None:
    """A tripwire: if the framework's overlay ever says more, the exemption must be reviewed."""
    assert PATH == "environment/docker-compose.yaml"
    # Reviewed 2026-12-08 when the resource limits were added (framework version 1.1.0): the gate
    # imports the exact bytes and exempts exactly them, so adding keys needs no gate change.
    assert yaml.safe_load(OVERLAY) == {
        "services": {
            "main": {
                "network_mode": "none",
                "pids_limit": 1024,
                "ulimits": {
                    "nofile": {"soft": 65536, "hard": 65536},
                    "fsize": {"soft": 268435456, "hard": 268435456},
                },
                "memswap_limit": "1g",
            }
        }
    }


def test_a_task_without_a_compose_file_is_judged_as_before(make_task, make_validator) -> None:
    outcome = _t15a(make_validator, make_task(None))
    assert outcome.result.status is Status.PASS, outcome.result
    assert outcome.result.evidence["exempt"] == []


def test_the_overlay_byte_for_byte_needs_no_canary(make_task, make_validator) -> None:
    task = make_task(None)
    _write(task, PATH, OVERLAY)
    assert CANARY_LINE.encode() not in OVERLAY
    result = _t15a(make_validator, task).result
    assert result.status is Status.PASS, result
    assert result.evidence["exempt"] == [PATH]
    assert PATH not in result.evidence["files"]  # the files that do carry the canary
    assert "exempt" in result.message and PATH in result.message


VARIANTS = {
    "one extra newline": OVERLAY + b"\n",
    "a trailing space": OVERLAY.replace(b"none", b"none "),
    "crlf line endings": OVERLAY.replace(b"\n", b"\r\n"),
    "no final newline": OVERLAY.rstrip(b"\n"),
    "another service name": OVERLAY.replace(b"main", b"agent"),
    "network allowed": OVERLAY.replace(b"none", b"bridge"),
    "a second service": OVERLAY + b"  sidecar:\n    image: alpine:3.20\n",
    "a leading comment": b"# isolation\n" + OVERLAY,
    "one byte flipped": bytes([OVERLAY[0] ^ 0x20]) + OVERLAY[1:],
    "a byte appended": OVERLAY + b"\x00",
    "empty": b"",
}


@pytest.mark.parametrize("variant", sorted(VARIANTS))
def test_a_file_that_differs_from_the_overlay_must_carry_the_canary(
    variant, make_task, make_validator
) -> None:
    task = make_task(None)
    _write(task, PATH, VARIANTS[variant])
    result = _t15a(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.evidence["missing"] == [PATH], result
    assert result.evidence["exempt"] == []


@pytest.mark.parametrize(
    "path",
    [
        "environment/docker-compose.yml",
        "environment/compose.yaml",
        "environment/compose.yml",
        "tests/docker-compose.yaml",
    ],
)
def test_the_overlay_bytes_at_any_other_path_are_not_exempt(
    path, make_task, make_validator
) -> None:
    task = make_task(None)
    _write(task, path, OVERLAY)
    result = _t15a(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.evidence["missing"] == [path]
    assert result.evidence["exempt"] == []


def test_a_modified_overlay_with_the_canary_passes_without_any_exemption(
    make_task, make_validator
) -> None:
    task = make_task(None)
    _write(task, PATH, f"# {CANARY_LINE}\n".encode() + OVERLAY)
    result = _t15a(make_validator, task).result
    assert result.status is Status.PASS, result
    assert result.evidence["exempt"] == [] and PATH in result.evidence["files"]


def test_the_exemption_excuses_no_other_file(make_task, make_validator) -> None:
    task = make_task("missing-canary")  # tests/test.sh has no canary line
    _write(task, PATH, OVERLAY)
    result = _t15a(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.evidence["missing"] == ["tests/test.sh"]
    assert result.evidence["exempt"] == [PATH]


def test_the_canary_must_still_stay_out_of_what_the_agent_sees(make_task, make_validator) -> None:
    task = make_task(None)
    _write(task, PATH, OVERLAY)
    _write(task, "environment/notes.txt", f"{CANARY_LINE}\n".encode())
    result = _t15a(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.evidence["visible"] == ["environment/notes.txt (agent-visible environment file)"]


# ----------------------------------------------------- the constant is imported, never copied


def test_the_exemption_follows_the_framework_constant(
    make_task, make_validator, monkeypatch
) -> None:
    task = make_task(None)
    changed = OVERLAY + b"    read_only: true\n"
    monkeypatch.setattr(_pure, "_ISOLATED_COMPOSE", changed)
    _write(task, PATH, OVERLAY)  # the old bytes are no longer the framework's overlay
    old = _t15a(make_validator, task).result
    assert old.status is Status.FAIL and old.evidence["exempt"] == []
    _write(task, PATH, changed)  # and the new bytes are
    new = _t15a(make_validator, task).result
    assert new.status is Status.PASS and new.evidence["exempt"] == [PATH]


@pytest.mark.parametrize("breakage", ["bytes deleted", "path deleted", "empty", "not bytes"])
def test_nothing_is_exempt_when_the_constants_cannot_be_trusted(
    breakage, make_task, make_validator, monkeypatch
) -> None:
    task = make_task(None)
    _write(task, PATH, OVERLAY)
    if breakage == "bytes deleted":
        monkeypatch.delattr(_pure, "_ISOLATED_COMPOSE")
    elif breakage == "path deleted":
        monkeypatch.delattr(_pure, "_ISOLATED_COMPOSE_PATH")
    elif breakage == "empty":
        monkeypatch.setattr(_pure, "_ISOLATED_COMPOSE", b"")
        _write(task, PATH, b"")  # an empty compose file must not become "the overlay"
    else:
        monkeypatch.setattr(_pure, "_ISOLATED_COMPOSE", OVERLAY.decode())
    result = _t15a(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert result.evidence["exempt"] == []


def test_a_changed_constant_is_a_new_cache_key(make_task, make_validator, monkeypatch) -> None:
    task = make_task(None)
    _write(task, PATH, OVERLAY)
    first = _t15a(make_validator, task, cache=True)
    again = _t15a(make_validator, task, cache=True)
    assert first.result.status is Status.PASS and not first.cached
    assert again.result.status is Status.PASS and again.cached
    monkeypatch.setattr(_pure, "_ISOLATED_COMPOSE", OVERLAY + b"    read_only: true\n")
    after = _t15a(make_validator, task, cache=True)
    assert not after.cached  # a cached "exempt" must not outlive the constant it was judged by
    assert after.result.status is Status.FAIL
