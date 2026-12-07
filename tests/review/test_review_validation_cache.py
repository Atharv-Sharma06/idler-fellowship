"""Review (round 2): what the result cache key covers.

Defects that are not fixed are marked ``xfail(strict=True)`` with a ``REVIEW:``
reason.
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

from cascadebench.hashing import hash_tree  # noqa: E402
from cascadebench.validation import (  # noqa: E402
    REGISTRY,
    GateResult,
    Status,
    ValidationSettings,
    Validator,
    _harbor,
)


@pytest.fixture
def ws() -> Iterator[Path]:
    path = REPO / ".scratch" / "rev2" / "val" / "pytest" / f"cache-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _validator(root: Path) -> Validator:
    return Validator(ValidationSettings(job_prefix="r2"), root=REPO, work_dir=root / "work",
                     cache_dir=root / "cache", controls_dir=root / "controls")  # fmt: skip


def test_content_behind_a_symlink_that_harbor_follows_is_part_of_the_key(ws: Path) -> None:
    """instruction.md symlinked to a file outside the task: Harbor (and T01f) read the target."""
    task = materialize(None, ws)
    outside = ws / "shared" / "instruction.md"
    outside.parent.mkdir()
    shutil.copy2(task / "instruction.md", outside)
    (task / "instruction.md").unlink()
    (task / "instruction.md").symlink_to(outside)
    validator = _validator(ws)
    assert validator.validate_task(task, ["T01f"]).status_of("T01f") is Status.PASS
    before = hash_tree(task).digest, _harbor.harbor_digest(task)
    outside.write_text("")  # the agent would now receive an empty instruction
    after = hash_tree(task).digest, _harbor.harbor_digest(task)
    assert before[0] == after[0] and before[1] != after[1]  # hash_tree alone cannot see it
    outcome = validator.validate_task(task, ["T01f"]).outcome("T01f")
    assert not outcome.cached
    assert outcome.result.status is Status.FAIL


def test_a_changed_gate_implementation_is_not_served_a_stale_pass(ws: Path) -> None:
    task = materialize(None, ws)
    validator = _validator(ws)
    assert validator.validate_task(task, ["T01f"]).status_of("T01f") is Status.PASS
    gate = REGISTRY.get("T01f")
    original = gate.check
    object.__setattr__(gate, "check", lambda _ctx: GateResult.failed("stricter check"))
    try:
        outcome = validator.validate_task(task, ["T01f"]).outcome("T01f")
    finally:
        object.__setattr__(gate, "check", original)
    assert not outcome.cached and outcome.result.status is Status.FAIL


def test_cache_key_changes_with_controls_and_settings(ws: Path) -> None:
    """Sound: the negative controls and the declared settings are key material."""
    task = materialize(None, ws)
    validator = _validator(ws)
    ctx_gate = REGISTRY.get("T04a")
    from cascadebench.validation.contexts import TaskContext
    from cascadebench.validation.taskfiles import TaskFiles

    ctx = TaskContext(files=TaskFiles(task), settings=validator.settings,
                      controls_dir=ws / "controls", tamper_dir=validator.tamper_dir)  # fmt: skip
    key = validator._key(ctx_gate, "subject", ctx)
    (ws / "controls" / task.name / "extra.sh").write_text("#!/bin/bash\ntrue\n")
    assert validator._key(ctx_gate, "subject", ctx) != key
    other = Validator(ValidationSettings(job_prefix="r2", min_negative_controls=3), root=REPO,
                      work_dir=ws / "work", cache_dir=ws / "cache",
                      controls_dir=ws / "controls")  # fmt: skip
    assert other._key(ctx_gate, "subject", ctx) != validator._key(ctx_gate, "subject", ctx)
