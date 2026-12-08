"""Review rev4: the shipped scorer against the third, independent scorer and against FORMATS.md.

``rev4_scorer`` was written from ``instruction.md`` and ``FORMATS.md`` alone. Over 125,000 structured
and 12,000 byte-level mutants the two scorers agreed on every question of scientific content (the
invalid set, every number, every direction, every stale or foreign file); they differ only where
FORMATS.md is silent, loose or stricter in the shipped scorer. The classes are pinned here:

* a **strict xfail** records a finding where the shipped scorer departs from what FORMATS.md says
  (the test states the behaviour FORMATS.md promises; it fails today);
* a plain test pins a documented ambiguity (the shipped behaviour is reasonable and stays).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import rev4_scorer
from test_review_pipe_ladder import regex_policy, write_task

from cascadebench.generate.families import fertilizer_pipeline_verifier as verifier

INDEX = 10  # join form, two branches, depth 5: every artifact kind is present


class Case:
    def __init__(self, root: Path) -> None:
        self.task, self.pristine, self.instruction = write_task(INDEX, root / "inst")
        self.correct = root / "correct"
        shutil.copytree(self.pristine, self.correct)
        regex_policy(self.correct, self.instruction)
        self.reference = json.loads((self.task / "tests" / "reference.json").read_text())
        self.third = rev4_scorer.PairScorer(self.pristine, self.task / "instruction.md")
        self.n = 0
        self.root = root

    def candidate(self, edits: dict[str, bytes | str | None]) -> Path:
        self.n += 1
        target = self.root / f"cand{self.n}"
        shutil.copytree(self.correct, target)
        for rel, data in edits.items():
            path = target / rel
            if data is None:
                path.unlink()
            else:
                path.write_bytes(data.encode() if isinstance(data, str) else data)
        return target

    def text(self, rel: str) -> str:
        return (self.correct / rel).read_text()

    def scores(self, edits: dict[str, bytes | str | None]) -> tuple[int, int]:
        """(shipped reward, third scorer reward) of the correct workspace with ``edits``."""
        target = self.candidate(edits)
        shipped = verifier.score(target, self.reference)["reward"]
        return shipped, self.third.score_safe(target).reward

    def figure(self, old: str, new: str) -> dict[str, str]:
        svg = self.text("figures/growth.svg")
        assert old in svg, old
        return {"figures/growth.svg": svg.replace(old, new, 1)}


@pytest.fixture(scope="module")
def case(tmp_path_factory: pytest.TempPathFactory) -> Case:
    return Case(tmp_path_factory.mktemp("rev4-scorer"))


def test_both_scorers_pass_the_correct_workspace_and_fail_the_stale_original(case: Case) -> None:
    assert case.scores({}) == (1, 1)
    stale = {
        rel: (case.pristine / rel).read_bytes()
        for rel in ("data/readings.csv", "results/growth_table.csv", "docs/growth_report.md")
    }
    for rel, data in stale.items():
        assert case.scores({rel: data}) == (0, 0), rel


def test_the_review_id_must_be_the_heading_id_in_the_exact_form(case: Case) -> None:
    meta = json.loads(case.text("metadata.json"))
    assert meta["review_id"] == case.third.review_id
    for wrong in ("qa-005", "QA-5", "005", "QA005", ""):
        edited = json.dumps({**meta, "review_id": wrong}, indent=2, sort_keys=True) + "\n"
        assert case.scores({"metadata.json": edited}) == (0, 0), wrong


# ----------------------------------------------------------------- findings: deviations from FORMATS.md


def test_formats_md_promises_a_figure_tolerance_of_0_05(case: Case) -> None:
    """R3: figure geometry is accepted within 0.05."""
    formats = (case.pristine / "FORMATS.md").read_text()
    assert "within 0.05" in formats
    assert case.scores(case.figure('x="31" y="204">20<', 'x="31" y="204.04">20<')) == (1, 1)


@pytest.mark.xfail(strict=True, reason="rev4 P1: tick labels are accepted within +-7, not 0.05")
def test_a_tick_label_four_units_off_is_rejected(case: Case) -> None:
    shipped, third = case.scores(case.figure('y="204">20<', 'y="200">20<'))
    assert third == 0
    assert shipped == 0


@pytest.mark.xfail(
    strict=True, reason="rev4 P2: treatment labels are accepted within 5 in x and 249..290 in y"
)
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('data-label="control" x="110"', 'data-label="control" x="113"'),
        (' y="265" text-anchor="middle">Control', ' y="270" text-anchor="middle">Control'),
    ],
)
def test_a_treatment_label_off_its_published_position_is_rejected(
    case: Case, old: str, new: str
) -> None:
    shipped, third = case.scores(case.figure(old, new))
    assert third == 0
    assert shipped == 0


@pytest.mark.xfail(strict=True, reason="rev4 P3: JSON numbers with an exponent are accepted")
def test_a_json_number_with_an_exponent_is_rejected(case: Case) -> None:
    """R3: numbers are ASCII, an optional sign, digits and one decimal point, without exponent."""
    stats = case.text("results/growth_stats.json")
    value = re.search(r'"sd_mm": ([0-9.]+)', stats).group(1)
    edited = stats.replace(f'"sd_mm": {value}', f'"sd_mm": {float(value) / 10:.7f}e1', 1)
    shipped, third = case.scores({"results/growth_stats.json": edited})
    assert third == 0
    assert shipped == 0


@pytest.mark.xfail(
    strict=True,
    reason="rev4 P4: an indented fence (1 to 3 spaces) exempts its lines; R6 says 'starts with'",
)
def test_an_indented_fence_does_not_hide_digits(case: Case) -> None:
    report = case.text("docs/growth_report.md").replace(
        "\n## Results", "\n   ```\nreview 2026 found 5\n   ```\n## Results", 1
    )
    shipped, third = case.scores({"docs/growth_report.md": report})
    assert third == 0
    assert shipped == 0


# ----------------------------------------------------------------- findings: requirements FORMATS.md never states

HIDDEN = {
    "an extra drawing element (a `text`, `line` or `rect`) fails": (
        lambda c: c.figure("</svg>", '<text x="300" y="20">note</text></svg>'),
        "no other element",
    ),
    "a colour must be hex or a name (`rgb(...)` fails, `white` fails)": (
        lambda c: c.figure('fill="#265f63"', 'fill="rgb(38,95,99)"'),
        "rgb(",
    ),
    "a line stroke wider than 5 fails": (
        lambda c: c.figure('stroke="black"', 'stroke="black" stroke-width="9"'),
        "stroke wider",
    ),
    "`data-label` must be the treatment key (`control`), not the label": (
        lambda c: c.figure('data-label="control"', 'data-label="Control"'),
        "data-label` is the treatment",
    ),
    "a tick label needs x between 0 and 60, the axis title x < 60 and y < 35": (
        lambda c: c.figure('x="31" y="204"', 'x="80" y="204"'),
        "x < 60",
    ),
}


@pytest.mark.parametrize("name", sorted(HIDDEN))
@pytest.mark.xfail(
    strict=True, reason="rev4 P5: a rule the scorer enforces that FORMATS.md does not publish"
)
def test_formats_md_publishes_every_figure_requirement_the_scorer_enforces(
    case: Case, name: str
) -> None:
    mutate, phrase = HIDDEN[name]
    shipped, third = case.scores(mutate(case))
    assert third == 1  # a reader of FORMATS.md has no reason to avoid it
    assert shipped == 1 or phrase in (case.pristine / "FORMATS.md").read_text()


# ----------------------------------------------------------------- pinned ambiguities (kept as they are)


def test_a_signed_count_in_a_claim_line_is_refused_but_a_signed_integer_in_a_table_is_not(
    case: Case,
) -> None:
    report = case.text("docs/growth_report.md")
    signed = re.sub(r"(Valid growth observations: )(\d+)", r"\1+\2", report, count=1)
    assert case.scores({"docs/growth_report.md": signed}) == (0, 1)  # R3 allows a sign on integers


def test_trailing_tabs_on_csv_lines_are_tolerated(case: Case) -> None:
    table = case.text("results/growth_table.csv").replace("\n", "\t\n")
    assert case.scores({"results/growth_table.csv": table}) == (1, 0)  # R1 mentions spaces only


def test_the_opening_fence_line_is_exempt_from_the_no_claim_zone(case: Case) -> None:
    report = case.text("docs/growth_report.md").replace(
        "\n## Results", "\n```py3 higher\ncode\n```\n## Results", 1
    )
    assert case.scores({"docs/growth_report.md": report}) == (1, 0)


def test_a_lone_cr_line_ending_is_refused_by_the_shipped_scorer(case: Case) -> None:
    table = case.text("results/growth_table.csv").replace("\n", "\r")
    assert case.scores({"results/growth_table.csv": table})[0] == 0
