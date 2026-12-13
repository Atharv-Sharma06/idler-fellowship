"""The fixes of the independent review of 1.1.0 (docs/reviews/engine_m4_review.md M4-01, 03, 04, 05).

* **M4-01 one contract.**  FORMATS.md has no rule that says "only" about the counts, means and
  standard deviations: R11 says every file that states one, R13 says it again with the three forms
  that a hidden dependent takes, R10 lists the files that are checked (R12 and R13 point to it) and
  the instruction says the same without naming a file.
* **M4-03 the figure, node by node.**  The text of the title, of the axis title, of every tick label
  and of every treatment label is the text of its own element, exactly (a ``desc`` cannot stand in
  for it); ``data-role`` is on axes and error bars and nowhere else.
* **M4-04 the layout of a hidden dependent.**  The README block and the claims of the methods note
  stay where they are among the other lines: moving every result line above the title is a change.
* **M4-05 diagnostics.**  The layout of the methods note is no claim: damage to its prose is no
  wrong claim; the reward is 0 and the component is an unnecessary modification.
"""

from __future__ import annotations

import re

import engine_support as support
import pytest

from cascadebench.generate.engine import model
from cascadebench.generate.scenarios import d1_growth_spec as spec

TITLE = spec.TITLE
#: the T2 pair whose hidden dependents are the methods note and the README block (carrier table)
BOTH = support.t2(7)


def _formats(pair: int) -> str:
    return support.text(support.render(3 * pair), "environment/workspace/FORMATS.md")


def _section(formats: str, rule: str) -> str:
    return formats.split(f"## {rule}. ", 1)[1].split("\n## R", 1)[0]


# ----------------------------------------------------------------------------- M4-01


@pytest.mark.parametrize("pair", [*support.T1_PAIRS[:4], *support.T2_PAIRS])
def test_no_rule_calls_a_place_the_only_one_for_the_counts_means_and_standard_deviations(
    pair: int,
) -> None:
    formats = _formats(pair)
    r11 = _section(formats, "R11")
    assert "and only there" not in formats and "| What | Where |" in r11
    row = next(line for line in r11.splitlines() if line.startswith("| new counts, means"))
    assert "every file that states one" in row and "R4" in row and "R5" in row
    assert ("R13" in row) == (
        support.reference(support.render(3 * pair))["factors"]["tier"] == "T2"
    )
    assert not re.search(r"\bonly\b", row)
    # the places that are exclusive say so by themselves: the review and the invalid reading
    review = next(line for line in r11.splitlines() if line.startswith("| the review"))
    assert "nowhere else" in review
    assert "no other column, note or file" in r11


@pytest.mark.parametrize("pair", [*support.T1_PAIRS[:4], *support.T2_PAIRS])
def test_r10_lists_the_files_that_are_checked_and_the_rules_that_point_to_it_are_true(
    pair: int,
) -> None:
    instance = support.render(3 * pair)
    formats = _formats(pair)
    r10 = _section(formats, "R10")
    checked = {
        path.removeprefix("environment/workspace/")
        for path in instance.files
        if path.startswith("environment/workspace/")
        and not path.startswith("environment/workspace/cache/")
    }
    sentence = r10.split("The checked files are", 1)[1].split(". A file that you add")[0]
    assert set(re.findall(r"`([^`]+)`", sentence)) == checked
    if "R12" in formats:  # the cache rule says that R10 lists the checked files: it does
        assert "R10 lists the files that are checked" in formats
        assert "neither is a file below `cache/` (R12)" in r10
    if "R13" in formats:  # and the graph rule says that a hidden dependent is in that list
        assert "in the list of R10" in formats
        factors = model.Factors.from_params(support.reference(instance)["factors"])
        hidden = set(spec.hidden_paths(factors))
        assert hidden and hidden <= checked


@pytest.mark.parametrize("pair", support.T2_PAIRS)
def test_r13_and_the_instruction_state_one_contract_without_naming_a_carrier(pair: int) -> None:
    instance = support.render(3 * pair)
    r13 = _section(_formats(pair), "R13")
    assert "One rule covers every file that states a count, a mean or a standard deviation" in r13
    for form in (
        "claim lines (R5)",
        "the rows of a table under its own header",
        "lines `key: value`",
    ):
        assert form in r13
    assert "each claim line and each `key: value` line where it was among the other lines" in r13
    text = support.text(instance, "instruction.md")
    before = text.split("The files in scope are:", 1)[0]
    assert (
        "states a count, a mean or a standard deviation that follows from the corrected" in before
    )
    assert "wherever it is and whether or not dependency_graph.json links it" in before
    assert "Every file that no script rebuilds is maintained by hand" in before
    assert "(R1, R13)" in before
    # a carrier is discoverable (it is in the files in scope) and unnamed (the text names none)
    for word in ("collaborator", "methods", "exports/", "key: value", "key:value"):
        assert word not in before, word
    assert "Every file that no script rebuilds" not in support.text(
        support.render(3 * support.T1_PAIRS[0]), "instruction.md"
    )


# ----------------------------------------------------------------------------- M4-03


def _mutants(text: str) -> dict[str, str]:
    title = f"<title>{TITLE}</title>"
    padded = TITLE.replace("plant growth", "plant  growth")
    return {
        "doubled space in the title, exact text in a desc": text.replace(
            title, f"<title>{padded}</title><desc>{TITLE}</desc>"
        ),
        "space before the title": text.replace(title, f"<title> {TITLE}</title>"),
        "newline after the title": text.replace(title, f"<title>{TITLE}\n</title>"),
        "title twice": text.replace(title, title + title),
        "role on a bar": text.replace("<rect ", '<rect data-role="axis" ', 1),
        "role on a label": text.replace("<text ", '<text data-role="axis" ', 1),
        "role on the title": text.replace("<title>", '<title data-role="axis">'),
        "role on the root": text.replace("<svg ", '<svg data-role="errorbar" ', 1),
        "padded axis title": text.replace(">Mean growth (mm)<", ">Mean growth  (mm)<").replace(
            "</svg>", "<desc>Mean growth (mm)</desc></svg>"
        ),
        "padded tick label": text.replace(">20<", "> 20<", 1),
        "padded treatment label": re.sub(r">Control<", "> Control<", text, count=1).replace(
            "</svg>", "<desc>Control</desc></svg>"
        ),
    }


@pytest.mark.parametrize("pair", [support.T1_PAIRS[5], support.T2_PAIRS[5]])
def test_the_figure_is_checked_node_by_node(pair: int) -> None:
    instance = support.render(3 * pair)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        chart = workspace / "figures/growth.svg"
        original = chart.read_text()
        assert support.score(workspace, instance)["reward"] == 1
        for name, text in _mutants(original).items():
            assert text != original, name
            chart.write_text(text)
            outcome = support.score(workspace, instance)
            assert outcome["reward"] == 0, name
            assert not outcome["components"]["figures/growth.svg"]["correct"], name
        # what stays free: a desc, and the role of the axes
        chart.write_text(original.replace("</svg>", f"<desc>{TITLE}</desc></svg>"))
        assert support.score(workspace, instance)["reward"] == 1
        chart.write_text(original.replace("<line x1", '<line data-role="axis" x1'))
        assert support.score(workspace, instance)["reward"] == 1


def test_the_published_figure_rule_says_what_is_checked() -> None:
    paragraph = spec.figure_paragraph()
    assert "the text of its own element is exactly the published text" in paragraph
    assert "a `desc` or any other element cannot stand in for it" in paragraph
    assert "appears nowhere else" in paragraph


# ----------------------------------------------------------------------------- M4-04 and M4-05


def _moved(text: str, pattern: str) -> str:
    lines = text.splitlines(keepends=True)
    result = [ln for ln in lines if re.match(pattern, ln)]
    assert result
    return "".join(result + [ln for ln in lines if not re.match(pattern, ln)])


def test_a_hidden_dependent_keeps_its_layout_and_free_prose_stays_free() -> None:
    instance = support.render(3 * BOTH)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        assert support.score(workspace, instance)["reward"] == 1
        for path, pattern in (
            ("README.md", r"n_valid:|mean_\w+_mm:"),
            ("docs/methods_note.md", r"- \[claim:"),
        ):
            file = workspace / path
            original = file.read_text()
            file.write_text(_moved(original, pattern))
            outcome = support.score(workspace, instance)
            assert outcome["reward"] == 0 and not outcome["components"][path]["correct"], path
            file.write_text(original)
        # the same lines in the same places with other spaces after the colon are the same layout
        readme = workspace / "README.md"
        original = readme.read_text()
        readme.write_text(re.sub(r"^(n_valid|mean_\w+_mm):", r"\1:  ", original, flags=re.M))
        assert support.score(workspace, instance)["reward"] == 1
        readme.write_text(original)
        # a document of free prose may be arranged as its author likes (R6): claims first is fine
        report = workspace / "docs/growth_report.md"
        report.write_text(_moved(report.read_text(), r"- \[claim:"))
        assert support.score(workspace, instance)["reward"] == 1


def test_damage_to_the_prose_of_the_methods_note_is_no_wrong_claim() -> None:
    instance = support.render(3 * BOTH)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        methods = workspace / "docs/methods_note.md"
        methods.write_text(methods.read_text().replace("# Methods note", "# Planning note"))
        outcome = support.score(workspace, instance)
        metrics = outcome["metrics"]
        component = outcome["components"]["docs/methods_note.md"]
        assert outcome["reward"] == 0 and component["unnecessary"] and not component["correct"]
        assert metrics["claim_correctness_by_file"]["docs/methods_note.md"] == 1
        assert metrics["claim_correctness"] == 1
        assert metrics["unnecessary_modified_artifacts"] == 1
        # a wrong value in a claim is a wrong claim, and the note has three claims
        text = methods.read_text().replace("# Planning note", "# Methods note")
        methods.write_text(
            re.sub(r"(Planning basis: )(\d+)", lambda m: f"{m[1]}{int(m[2]) + 1}", text)
        )
        wrong = support.score(workspace, instance)["metrics"]
        assert wrong["claim_correctness_by_file"]["docs/methods_note.md"] == pytest.approx(2 / 3)
