"""The fixes of the third independent review of 1.3.0 (docs/reviews/engine_m4c_review.md).

* **M4c-01 a line must be drawn (D-24).**  The effective ``stroke-width`` of every line (its own, an
  inherited one, or 1 when there is none) is at least ``stroke_width_min`` (1: half a pixel at the
  smallest viewport scale) and at most ``stroke_width_max``.
* **M4c-02 no two texts overlap (D-24).**  The rectangles of the published width calculation do not
  share an area, the axis title and the tick labels included.
* **M4c-03 the view box is a number list (D-24).**  Four numbers, white space or one comma between
  them; a repeated comma, a leading or a trailing comma is no view box.
* **M4c-04 deep nesting does not break the check (D-24).**  Inherited attributes are resolved
  without recursion, so no depth makes the scorer fail.  1.4.0 first published no limit but the size
  of the file; the independent check of 1.4.0 (FIG-4, D-26) found that librsvg stops drawing a
  figure at 49 nested groups, so R4 now bounds the nesting at 32 groups, a limit that M4c-04
  allowed ("If there is an intended nesting limit, publish it").  A deeper figure is refused with a
  clear verdict, never with a crash.
* The numbers of a view box are numbers of R3 (FIG-1, D-26): ``500.`` is no number any more.
* **M4c-05 one line-ending rule (D-25).**  LF or CRLF; a lone carriage return makes a CSV file
  unreadable for the scorer and for the scripts alike; R1 and R13 name the ordered export.

Every test fails on 1.3.0 and passes on 1.4.0.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate.scenarios import d1_growth_analysis as growth_script
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.generate.scenarios import d1_survival_analysis as survival_script

CHART = "figures/growth.svg"
EXPORT = "exports/collaborator_growth.csv"
PAIRS = {"T1": support.T1_PAIRS[5], "T2": support.T2_PAIRS[5]}
LIMIT = spec.MAX_BYTES


@functools.cache
def _solved(index: int) -> dict[str, bytes]:
    instance = support.render(index)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        assert support.score(workspace, instance)["reward"] == 1
        return support.read_tree(workspace)


def _outcome(index: int, change: Callable[[bytes], bytes], path: str = CHART) -> dict:
    """The score of the solved workspace of instance ``index`` after ``change`` rewrote ``path``.

    The verdict of the in-process scorer is compared with the shipped bundle's (``tests/score.py``).
    """
    instance = support.render(index)
    with support.scratch() as root:
        workspace = root / "workspace"
        support.write_tree(workspace, _solved(index))
        target = workspace / path
        target.write_bytes(change(target.read_bytes()))
        verdict = support.score(workspace, instance)
        tests = support.install_private_tests(instance, root / "tests")
        assert support.score_cli(workspace, tests) == verdict
        return verdict


def _reward(pair: int, change: Callable[[str], str], path: str = CHART) -> int:
    return _outcome(3 * pair, lambda raw: change(raw.decode()).encode(), path)["reward"]


@pytest.fixture(params=sorted(PAIRS), ids=sorted(PAIRS))
def pair(request: pytest.FixtureRequest) -> int:
    return PAIRS[request.param]


# ----------------------------------------------------------------------------- M4c-01


def _group_the_first_axis(text: str, group: str) -> str:
    line = re.search(r'<line x1="60" y1="35"[^>]*?/>', text)
    assert line
    bare = line[0].replace(' stroke="black"', "")
    assert bare != line[0]
    return text.replace(line[0], f"{group}{bare}</g>", 1)


def _stroke_width(text: str, where: str, width: str) -> str:
    if where == "own":  # on every line of the figure
        return re.sub(r'(<line [^>]*?stroke="black")', rf'\1 stroke-width="{width}"', text)
    if where == "group":  # the first axis, inherited from its group
        return _group_the_first_axis(text, f'<g stroke="black" stroke-width="{width}">')
    return text.replace("<svg ", f'<svg stroke-width="{width}" ', 1)  # every line, from the root


@pytest.mark.parametrize("where", ["own", "group", "root"])
@pytest.mark.parametrize("width", ["1e-100", "0.001", "0.5", "0.999", "0.9999999"])
def test_a_line_thinner_than_the_published_minimum_is_not_drawn_and_not_accepted(
    pair: int, where: str, width: str
) -> None:
    verdict = _outcome(3 * pair, lambda raw: _stroke_width(raw.decode(), where, width).encode())
    assert verdict["reward"] == 0
    assert not verdict["components"][CHART]["correct"]


@pytest.mark.parametrize("where", ["own", "group", "root"])
@pytest.mark.parametrize("width", ["1", "1.0", "1.001", "2.5", "5", "5.0"])
def test_a_line_at_or_above_the_minimum_and_within_the_maximum_is_accepted(
    pair: int, where: str, width: str
) -> None:
    assert _reward(pair, lambda t: _stroke_width(t, where, width)) == 1


@pytest.mark.parametrize("width", ["5.001", "6", "0", "-1"])
def test_the_maximum_and_the_positive_bound_stay(pair: int, width: str) -> None:
    assert _reward(pair, lambda t: _stroke_width(t, "group", width)) == 0


def test_a_local_width_overrides_the_inherited_one_in_both_directions(pair: int) -> None:
    thin_group_thick_line = lambda t: _group_the_first_axis(  # noqa: E731
        t, '<g stroke="black" stroke-width="0.001">'
    ).replace('<line x1="60" y1="35" ', '<line stroke-width="2" x1="60" y1="35" ', 1)
    thick_group_thin_line = lambda t: _group_the_first_axis(  # noqa: E731
        t, '<g stroke="black" stroke-width="2">'
    ).replace('<line x1="60" y1="35" ', '<line stroke-width="0.001" x1="60" y1="35" ', 1)
    assert _reward(pair, thin_group_thick_line) == 1  # the line is drawn with its own 2
    assert _reward(pair, thick_group_thin_line) == 0  # a thick group does not rescue a hairline


def test_the_minimum_is_published_declared_and_stated_at_the_smallest_viewport() -> None:
    assert spec.STROKE_WIDTH_MIN == 1.0
    entry = spec.TOLERANCES["stroke_width_min"]
    assert entry["rule"] == "R4" and entry["value"] == "1"
    paragraph = spec.figure_paragraph()
    assert "effective `stroke-width`" in paragraph
    assert f"at least {spec.STROKE_WIDTH_MIN:g} and at most {spec.MAX_STROKE_WIDTH:g}" in paragraph
    assert "smallest" in paragraph and "scale 0.5" in paragraph


# ----------------------------------------------------------------------------- M4c-02


def _attrs(text: str, label: str, **changes: str) -> str:
    """Add or replace attributes of the ``text`` element that carries ``data-label=label``."""
    match = re.search(rf'<text data-label="{label}"[^>]*>', text)
    assert match
    element = match[0]
    for name, value in changes.items():
        key = name.replace("_", "-")
        if re.search(rf' {key}="', element):
            element = re.sub(rf' {key}="[^"]*"', f' {key}="{value}"', element)
        else:
            element = element.replace("<text ", f'<text {key}="{value}" ', 1)
    return text.replace(match[0], element, 1)


def _labels(text: str, **per_label: dict[str, str]) -> str:
    for label, changes in per_label.items():
        text = _attrs(text, label, **changes)
    return text


OVERLAPS = {
    # the review's case: spans [84.4, 415.6] and [282, 498], each inside the view box
    "fertilizer_labels": lambda t: _labels(
        t, fertilizer_a={"font_size": "46"}, fertilizer_b={"font_size": "30"}
    ),
    "all_labels_large": lambda t: _labels(
        t,
        control={"font_size": "30"},
        fertilizer_a={"font_size": "30"},
        fertilizer_b={"font_size": "30"},
    ),
    # a hair: Control ends at 155 and Fertilizer A starts at 153.2
    "by_a_hair": lambda t: _labels(
        t,
        control={"x": "113", "font_size": "20"},
        fertilizer_a={"x": "245", "font_size": "25.5"},
    ),
    # the axis title (x 12 to 165.6, y 18 to 34) lies on the label of the top tick (31 to 59.8, 28 to 44)
    "axis_title_on_a_tick": lambda t: t.replace('<text x="12" y="20">', '<text x="12" y="34">', 1),
    # ticks at 44: the rectangles of the labels of 100 and 80 share 4 units of height
    "ticks_too_large": lambda t: t.replace(
        '  <text x="31" y="244">', '<g font-size="44">\n  <text x="31" y="244">', 1
    ).replace("</text>\n  <rect", "</text>\n</g>\n  <rect", 1),
    # the same position, but the whole figure in one large size: every pair overlaps
    "figure_font": lambda t: t.replace("<svg ", '<svg font-size="40" ', 1),
}


@pytest.mark.parametrize("name", sorted(OVERLAPS))
def test_texts_that_share_an_area_are_not_accepted(pair: int, name: str) -> None:
    verdict = _outcome(3 * pair, lambda raw: OVERLAPS[name](raw.decode()).encode())
    assert verdict["reward"] == 0, name
    assert not verdict["components"][CHART]["correct"], name


ACCEPTED = {
    # Control ends at 155, Fertilizer A runs from 155 to 335 and Fertilizer B starts at 337.4:
    # a shared edge is no overlap
    "touching_labels": lambda t: _labels(
        t,
        control={"x": "113", "font_size": "20"},
        fertilizer_a={"x": "245", "font_size": "25"},
        fertilizer_b={"x": "395"},
    ),
    # spans that cross horizontally on different lines (y 250 and 290) share no area
    "separate_lines": lambda t: _labels(
        t,
        control={"y": "290"},
        fertilizer_a={"y": "250", "font_size": "30"},
        fertilizer_b={"y": "290"},
    ),
    "the_published_figure": lambda t: t,
}


@pytest.mark.parametrize("name", sorted(ACCEPTED))
def test_texts_that_share_no_area_are_accepted(pair: int, name: str) -> None:
    assert _reward(pair, ACCEPTED[name]) == 1, name


def test_the_overlap_rule_is_published_with_the_width_calculation() -> None:
    paragraph = spec.figure_paragraph()
    assert "No two texts overlap" in paragraph
    assert "from `y - font-size` to `y`" in paragraph
    assert "axis title" in paragraph.split("No two texts overlap", 1)[1]
    assert "1e-12" in paragraph.split("No two texts overlap", 1)[1]


# ----------------------------------------------------------------------------- M4c-03


def _view_box(text: str, value: str, size: str | None = None) -> str:
    assert 'viewBox="0 0 500 300"' in text
    if size:
        text = text.replace("<svg ", f'<svg width="{size[0]}" height="{size[1]}" ', 1)
    return text.replace('viewBox="0 0 500 300"', f'viewBox="{value}"', 1)


BAD_VIEW_BOXES = [
    "0,,0,,500,,300",  # the review's value
    ",0 0 500 300",
    "0 0 500 300,",
    "0,0,,500,300",
    "0,, 0 500 300",
    "0 ,, 0 500 300",
    "0 0 500",
    "0 0 500 300 1",
    "0;0;500;300",
    "0 0 500 300x",
    "0 0 500-300",
    "0 0 5e2e0 300",
    "0 0 0x1F4 300",
    "0 0 500 300 ,",
    "0 0 500 300 , 1",
    # numbers of R3 only (the independent check of 1.4.0, FIG-1): a renderer drops these
    "+0 -0 500. 300.0",  # accepted until FIG-1
    "0 0 500. 300",
    "0 0 500 300.",
    "0. 0 500 300",
    "&#160;0 0 500 300",  # a non-breaking space around the list
    "0 0 500 300&#160;",
    "0 0&#160;500 300",
    "0 0 500px 300",
]
GOOD_VIEW_BOXES = [
    "0 0 500 300",
    "0,0,500,300",
    "0, 0, 500, 300",
    "0 ,0 ,500 ,300",
    " 0 0 500 300 ",
    "0.0 0 5e2 300",
    "+0 -0 500.0 300.0",
    "0 0 5E+2 3.0e2",
    "0   0\t500\n300",
]


@pytest.mark.parametrize("value", BAD_VIEW_BOXES)
@pytest.mark.parametrize("size", [None, ("250", "150")], ids=["no-size", "smallest"])
def test_a_malformed_view_box_list_is_refused(pair: int, value: str, size) -> None:
    assert _reward(pair, lambda t: _view_box(t, value, size)) == 0


@pytest.mark.parametrize("value", GOOD_VIEW_BOXES)
@pytest.mark.parametrize("size", [None, ("250", "150")], ids=["no-size", "smallest"])
def test_a_well_formed_view_box_list_is_compared_by_its_numbers(
    pair: int, value: str, size
) -> None:
    assert _reward(pair, lambda t: _view_box(t, value, size)) == 1


@pytest.mark.parametrize("value", ["0 0 500 301", "1,0,500,300", "0 0 500.1 300", "0,0,250,150"])
def test_a_well_formed_view_box_of_other_numbers_is_refused(pair: int, value: str) -> None:
    assert _reward(pair, lambda t: _view_box(t, value)) == 0


def test_the_published_view_box_grammar() -> None:
    paragraph = spec.figure_paragraph()
    assert "four numbers" in paragraph
    assert "white space or by one comma" in paragraph
    assert "a repeated, a leading or a trailing comma" in paragraph


# ----------------------------------------------------------------------------- M4c-04


def _nested(text: str, depth: int, group: str = '<g stroke="black">', inner: str = "<g>") -> str:
    """The first axis in ``depth`` groups; the outermost has ``group``, the others ``inner``."""
    line = re.search(r'<line x1="60" y1="35"[^>]*?/>', text)
    assert line
    bare = line[0].replace(' stroke="black"', "")
    wrapped = group + inner * (depth - 1) + bare + "</g>" * depth
    return text.replace(line[0], wrapped, 1)


def _largest_depth(text: str) -> int:
    base = len(_nested(text, 1).encode())
    depth = 1 + (LIMIT - base) // len("<g></g>")
    while len(_nested(text, depth + 1).encode()) <= LIMIT:
        depth += 1
    while len(_nested(text, depth).encode()) > LIMIT:
        depth -= 1
    return depth


DEEPEST = spec.MAX_GROUP_DEPTH  # 32 (R4, the check of 1.4.0)


@pytest.mark.parametrize("depth", [1, 2, DEEPEST - 1, DEEPEST])
def test_groups_nested_up_to_the_published_bound_resolve_the_inherited_stroke(
    pair: int, depth: int
) -> None:
    assert _reward(pair, lambda t: _nested(t, depth)) == 1


@pytest.mark.parametrize("depth", [DEEPEST + 1, 49, 256, 1101, 10_000])
def test_a_figure_nested_deeper_than_the_bound_is_refused_with_a_verdict(
    pair: int, depth: int
) -> None:
    """49 groups: librsvg stops drawing; 256: it cannot load the figure; 1,101: the review's
    example.  Each is a refusal of the figure alone, with the reason, in both entry points."""
    verdict = _outcome(3 * pair, lambda raw: _nested(raw.decode(), depth).encode())
    assert verdict["reward"] == 0
    component = verdict["components"][CHART]
    assert not component["correct"]
    assert "groups are nested deeper than the published bound" in str(component)
    others = [c for path, c in verdict["components"].items() if path != CHART]
    assert all(c["correct"] for c in others)


def test_the_deepest_nesting_the_file_size_allows_is_refused_without_a_crash(pair: int) -> None:
    solved = _solved(3 * pair)[CHART].decode()
    deepest = _largest_depth(solved)
    assert deepest > 15_000  # far beyond the recursion limit of an interpreter
    verdict = _outcome(3 * pair, lambda raw: _nested(raw.decode(), deepest).encode())
    assert verdict["reward"] == 0
    assert "groups are nested deeper than the published bound" in str(verdict["components"][CHART])


@pytest.mark.parametrize(
    ("group", "wanted"),
    [
        ('<g stroke="none">', 0),  # an invisible paint from the top of the chain
        ('<g stroke="black" stroke-width="0.5">', 0),  # a hairline from the top of the chain
        ('<g stroke="black" stroke-width="6">', 0),
        ('<g stroke="black" stroke-width="2">', 1),
    ],
)
def test_the_inheritance_through_a_deep_chain_is_still_checked(
    pair: int, group: str, wanted: int
) -> None:
    assert _reward(pair, lambda t: _nested(t, DEEPEST, group)) == wanted


def test_an_override_deep_in_the_chain_wins(pair: int) -> None:
    def change(text: str) -> str:
        inner = DEEPEST - 1
        return _nested(text, DEEPEST, '<g stroke="black" stroke-width="0.5">', "<g>").replace(
            "<g>" * inner + "<line", "<g>" * (inner - 1) + '<g stroke-width="3"><line', 1
        )

    assert _reward(pair, change) == 1


def test_the_published_rule_bounds_the_nesting() -> None:
    paragraph = spec.figure_paragraph()
    assert "nested except in `svg` and `g`" in paragraph
    assert "groups nest at most 32 deep" in paragraph
    assert "no element is inside more than 32 `g` elements" in paragraph
    assert "no limit but the size of the file" not in paragraph


# ----------------------------------------------------------------------------- M4c-05

CSV_FILES = {
    "register": "data/readings.csv",
    "included": "results/included_readings.csv",
    "table": "results/growth_table.csv",
}


def _pair_with_export() -> int:
    return next(
        p
        for p in support.T2_PAIRS
        if f"environment/workspace/{EXPORT}" in support.render(3 * p).files
    )


def _pair_without_export() -> int:
    return next(
        p
        for p in support.T2_PAIRS
        if f"environment/workspace/{EXPORT}" not in support.render(3 * p).files
    )


def _csv_index(name: str) -> tuple[int, str]:
    if name == "export":
        return 3 * _pair_with_export(), EXPORT
    return 3 * PAIRS["T2"], CSV_FILES[name]


@pytest.mark.parametrize("name", ["register", "included", "table", "export"])
def test_a_lone_carriage_return_makes_a_csv_file_unreadable(name: str) -> None:
    index, path = _csv_index(name)

    def reward(change: Callable[[bytes], bytes]) -> int:
        return _outcome(index, change, path)["reward"]

    assert reward(lambda b: b) == 1
    assert reward(lambda b: b.replace(b"\n", b"\r\n")) == 1  # CRLF is free
    assert reward(lambda b: b[:-1] + b"\r") == 0  # the final LF replaced by a bare CR
    assert reward(lambda b: b + b"\r") == 0  # a bare CR after the last line
    assert reward(lambda b: b.replace(b"\n", b"\r\n")[:-2] + b"\r") == 0
    assert reward(lambda b: b.replace(b"\n", b"\r", 1)) == 0  # the first line ends with a bare CR
    assert reward(lambda b: b.replace(b"\n", b"\r\r\n", 1)) == 0  # CR CR LF: the first is alone
    assert reward(lambda b: b.replace(b"\n", b" \r\n")) == 1  # trailing spaces then CRLF: free


def test_the_ordered_export_keeps_its_order_whatever_the_line_ending() -> None:
    index, path = _csv_index("export")

    def swapped(raw: bytes) -> bytes:
        header, *rows = raw.decode().splitlines()
        return ("\r\n".join([header, *rows[1:], rows[0]]) + "\r\n").encode()

    assert _outcome(index, swapped, path)["reward"] == 0  # CRLF alone does not excuse the order


@pytest.mark.parametrize("reader", [growth_script.read_csv, survival_script.read_csv])
def test_the_scripts_read_exactly_lf_and_crlf(reader) -> None:
    ok = [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]
    for text in (
        "a,b\n1,2\n3,4\n",
        "a,b\r\n1,2\r\n3,4\r\n",
        "a,b\n1,2 \t\n\n3,4",
        "a,b\r\n1,2\r\n\r\n3,4",
    ):
        assert reader(text) == ok, repr(text)
    for text in ("a,b\n1,2\n3,4\r", "a,b\r1,2\r3,4\r", "a,b\r\n1,2\r\r\n3,4", "a,b\n1,2\r3,4\n"):
        with pytest.raises(ValueError, match="carriage return"):
            reader(text)


def test_the_shipped_script_refuses_a_register_with_a_lone_carriage_return(tmp_path: Path) -> None:
    import subprocess
    import sys

    instance = support.render(0)
    workspace = support.materialise(instance, tmp_path)
    register = workspace / "data/readings.csv"
    register.write_bytes(register.read_bytes()[:-1] + b"\r")
    done = subprocess.run(
        [sys.executable, "analysis_growth.py"], cwd=workspace, capture_output=True, text=True
    )
    assert done.returncode != 0
    assert "carriage return" in done.stderr


def _formats(index: int) -> str:
    return support.text(support.render(index), "environment/workspace/FORMATS.md")


def _section(formats: str, rule: str, following: str) -> str:
    return formats.split(f"## {rule}. ", 1)[1].split(f"## {following}. ", 1)[0]


def test_r1_names_the_ordered_export_and_the_line_ending_rule() -> None:
    formats = _formats(3 * _pair_with_export())
    r1 = _section(formats, "R1", "R2")
    assert f"`{EXPORT}`" in r1 and "R13" in r1
    assert "row order (but not for `" in r1
    assert "a carriage return is accepted only as the first character of a CRLF line ending" in r1
    # where (the check of 1.4.0, TF-02): the files that a lone carriage return makes unreadable,
    # and the formats with their own syntax
    where = r1.split("a carriage return is accepted only", 1)[0].rsplit(". ", 1)[1]
    assert where.startswith("In a CSV file (the register included)")
    assert "a document with claim lines and a `key: value` file" in where
    assert "A JSON file and the SVG figure follow their own syntax" in r1
    assert "a TOML file follows TOML" in r1


def test_r13_names_the_export_and_leaves_the_other_tables_free() -> None:
    formats = _formats(3 * _pair_with_export())
    r13 = formats.split("## R13. ", 1)[1]
    assert f"`{EXPORT}`" in r13
    assert "its rows keep their order: `control`, `fertilizer_a`, `fertilizer_b`" in r13
    assert "No other file has an order of rows to keep" in r13
    assert "growth_table.csv" in r13  # named among the tables of the linked results that stay free
    assert "same lines in the same order" in formats  # the old sentence stays


@pytest.mark.parametrize("which", ["no_export", "t1"])
def test_without_an_export_no_rule_speaks_of_one(which: str) -> None:
    index = 3 * _pair_without_export() if which == "no_export" else 3 * PAIRS["T1"]
    formats = _formats(index)
    assert EXPORT not in formats
    assert "row order (but not for" not in formats
    assert "a carriage return is accepted only as the first character of a CRLF line ending" in (
        _section(formats, "R1", "R2")
    )
    if which == "no_export":  # R13 of every T2 task says that no table keeps an order (TF-03)
        r13 = formats.split("## R13. ", 1)[1]
        assert "No file has an order of rows to keep" in r13
        assert "the one table whose order" not in r13
        assert "growth_table.csv" in r13
    else:
        assert "## R13. " not in formats  # T1 has no R13
