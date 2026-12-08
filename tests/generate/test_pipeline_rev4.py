"""Behaviours of the pipeline scorer and kit that only the byte-pinning golden tests protected.

Review rev4 broke the scorer and kit on purpose (54 mutants) and ran the behavioural tests of this
family without the golden tests: the mutants below survived, because changing any shipped byte fails
a golden test whether or not the behaviour matters.  Each test here passes on the shipped code and
fails under the mutant named in its docstring (``docs/reviews/pipeline_final_review.md``, section 7).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
import test_pipeline_support as support
from test_pipeline_support import pair, verifier

V = verifier
RICH = 5  # depth 5, join, two branches: every artifact kind is present


def _workspace(tmp_path: Path):
    instance = pair(RICH)[0]
    return instance, support.solved(instance, tmp_path)


def _edit(workspace: Path, name: str, fn: Callable[[str], str]) -> None:
    path = workspace / name
    new = fn(path.read_text(encoding="utf-8"))
    assert new != path.read_text(encoding="utf-8"), f"the edit of {name} changed nothing"
    path.write_text(new, encoding="utf-8")


def _reward(workspace: Path, instance) -> int:
    return support.score(workspace, instance)["reward"]


def test_the_correct_workspace_scores_one(tmp_path: Path) -> None:
    instance, workspace = _workspace(tmp_path)
    assert _reward(workspace, instance) == 1


def test_a_treatment_label_far_from_its_bar_is_refused(tmp_path: Path) -> None:
    """V14: the label position slack must not be unlimited (R4: centred at ``x + 30``)."""
    instance, workspace = _workspace(tmp_path)
    _edit(
        workspace,
        V.FIGURE,
        lambda t: t.replace('data-label="control" x="110"', 'data-label="control" x="210"'),
    )
    assert _reward(workspace, instance) == 0


def test_a_tilde_line_does_not_close_a_backtick_fence(tmp_path: Path) -> None:
    """K05: R6 closes a fence with a line of the same character, so the lines after ``~~~`` stay inside."""
    instance, workspace = _workspace(tmp_path)
    block = "\n```\nnumbers 5\n~~~\nmore 6 higher\n```\n"
    _edit(workspace, V.REPORT, lambda t: t.replace("\n## Results", block + "\n## Results", 1))
    assert _reward(workspace, instance) == 1
    _edit(
        workspace,
        V.REPORT,
        lambda t: t.replace("~~~\nmore 6 higher\n```", "```\nmore 6 higher\n```"),
    )
    assert (
        _reward(workspace, instance) == 0
    )  # a real closing line puts the next line back in the zone


def test_a_number_with_an_exponent_in_a_table_is_refused(tmp_path: Path) -> None:
    """K07: R3 numbers have no exponent (``3.0278e1`` is the value 30.278)."""
    instance, workspace = _workspace(tmp_path)
    _edit(
        workspace,
        "results/growth_table.csv",
        lambda t: re.sub(r"(\d+\.\d+)", lambda m: f"{float(m.group(1)) / 10:.7f}e1", t, count=1),
    )
    assert _reward(workspace, instance) == 0


def test_a_white_bar_is_refused_as_hiding_content(tmp_path: Path) -> None:
    """K11: R4 'fills and strokes must be visible colours'; white on the white page is not."""
    instance, workspace = _workspace(tmp_path)
    _edit(workspace, V.FIGURE, lambda t: t.replace('fill="#265f63"', 'fill="white"', 1))
    assert _reward(workspace, instance) == 0


def test_an_arabic_indic_digit_in_the_register_is_refused(tmp_path: Path) -> None:
    """K12: R3/R2 numbers are ASCII: the digit U+0661 has the value 1 but is not an integer."""
    instance, workspace = _workspace(tmp_path)
    _edit(workspace, V.REGISTER, lambda t: t.replace("R001,1,", "R001,\U00000661,", 1))
    assert _reward(workspace, instance) == 0


def test_a_hash_without_a_space_is_not_a_heading(tmp_path: Path) -> None:
    """K13: R6 headings are one to six ``#`` followed by a space or by nothing."""
    instance, workspace = _workspace(tmp_path)
    _edit(workspace, V.REPORT, lambda t: t.replace("\n## Results", "\n#5 is a tag\n## Results", 1))
    assert _reward(workspace, instance) == 0
    _edit(workspace, V.REPORT, lambda t: t.replace("\n#5 is a tag\n", "\n## 5 is a heading\n"))
    assert _reward(workspace, instance) == 1  # a real heading is exempt


def test_a_claim_of_another_document_is_one_extra_fact(tmp_path: Path) -> None:
    """K04: an id that belongs to another document is the line itself, not four claim facts."""
    instance, workspace = _workspace(tmp_path)
    foreign = "- [claim:growth_a] Fertilizer A: mean 1.000 mm (n=1), difference 0.000 mm, higher than control.\n"
    _edit(workspace, V.SUMMARY, lambda t: t.rstrip("\n") + "\n" + foreign)
    result = support.score(workspace, instance)
    assert result["reward"] == 0
    assert result["components"][V.SUMMARY]["extra_facts"] == 1


def test_a_long_s_does_not_spell_a_listed_word(tmp_path: Path) -> None:
    """K15: R6 compares 'without regard to the case of ASCII letters': U+017F is not an ``s``."""
    instance, workspace = _workspace(tmp_path)
    long_s = "Not le\U0000017fs here."
    _edit(workspace, V.REPORT, lambda t: t.replace("\n## Results", f"\n{long_s}\n## Results", 1))
    assert _reward(workspace, instance) == 1
    _edit(workspace, V.REPORT, lambda t: t.replace(long_s, "Not less here."))
    assert _reward(workspace, instance) == 0


@pytest.mark.parametrize("symbol", ["#", "~", "`"])
def test_only_a_line_of_the_opening_character_closes_a_fence(tmp_path: Path, symbol: str) -> None:
    """K05 again: a fence opened by three backquotes or tildes is closed by its own character."""
    instance, workspace = _workspace(tmp_path)
    opener = "```" if symbol != "~" else "~~~"
    other = "~~~" if opener == "```" else "```"
    block = f"\n{opener}\nnumbers 5\n{other}\nmore 6 higher\n{opener}\n"
    if symbol == "#":
        block = f"\n{opener}\nnumbers 5\n# heading line 6\nmore 6 higher\n{opener}\n"
    _edit(workspace, V.REPORT, lambda t: t.replace("\n## Results", block + "\n## Results", 1))
    assert _reward(workspace, instance) == 1
