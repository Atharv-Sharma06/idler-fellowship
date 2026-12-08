"""Every breakage of the mutation review must still find the code it is meant to break.

``tests/gateway/tools/mutation_review.py`` takes about twenty minutes and breaks the gateway one
place at a time to prove that the tests notice.  A breakage is a text replacement: when a
refactoring moves or rewords the code it names, the breakage silently stops testing anything and
only shows as ``SKIPPED`` at the end of the run.  This finds that in a tenth of a second.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tests" / "gateway" / "tools" / "mutation_review.py"


def _load_tool() -> Any:
    spec = importlib.util.spec_from_file_location("gateway_mutation_review_tool", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass resolves its string annotations through it
    spec.loader.exec_module(module)
    return module


MUTATIONS = _load_tool().MUTATIONS


@pytest.mark.parametrize("mutation", MUTATIONS, ids=[m.name for m in MUTATIONS])
def test_every_breakage_still_finds_exactly_one_place_to_break(mutation: Any) -> None:
    path = REPO / "src" / "cascadebench" / mutation.package / mutation.file
    source = path.read_text("utf-8")
    assert source.count(mutation.old) == 1, (
        f"{mutation.name!r}: the code it breaks ({path.name}) was moved or reworded; "
        "update the breakage in tests/gateway/tools/mutation_review.py"
    )
    assert mutation.new != mutation.old


def test_the_breakages_have_distinct_names() -> None:
    names = [mutation.name for mutation in MUTATIONS]
    assert len(names) == len(set(names))
    # the review of 2026-12-08: 68 before the cancellation work, 11 after, 30 for the independent
    # review of the spend controls (I01 to I08, docs/GATEWAY.md 16.2) and 27 for its second round
    # (the six survivors of the reviewer's own table, R2-F1, R2-F3, R2-F4 and the API version)
    assert len(names) >= 136
