"""The fixes of the independent check of 1.4.0 (docs/ENGINE.md section 17.6, D-26).

The check found figures that the scorer accepted and a renderer does not draw as scored, and text
rules that said more or less than the check does:

* **FIG-1 numbers.**  Every number of an attribute of the figure, the four of the ``viewBox``
  included, is a number of R3 (an exponent allowed), ASCII only, with at most spaces, tabs and
  line breaks around it: ``500.``, ``60.``, a non-breaking space around a number and a unit are
  refused (a renderer drops such an attribute and draws the element as if it were absent).
* **FIG-2 paints.**  A colour is compared after the XML white space around it is removed, in
  upper or lower case; a non-breaking space or a letter outside ASCII (the Kelvin sign, which
  ``str.lower`` turns into ``k``) makes it no colour.
* **FIG-3 dominant-baseline.**  ``auto`` and ``alphabetic`` only: ``hanging`` draws a text below
  its ``y``, outside the rectangle that the visibility and overlap rules check.
* **FIG-4 nesting.**  At most 32 nested groups (librsvg stops drawing at 49); see
  ``test_engine_m4c_fixes.py`` and the tolerance probes.
* **FIG-6 units.**  R3 and R4 say that a number of the figure has no unit.
* **TF-01 hidden dependents.**  A README or methods note that states values is compared line by
  line as R1 frees: the line ending of the last line and spaces at the end of a prose line do not
  count, an added blank line does.
* **TF-04 the survival script** reads its configuration as the check does: a lone carriage return
  is refused by TOML and by the script.

The cases that the check reported (a refused number, paint or baseline that was accepted, a
hidden dependent's free layout that was refused, a configuration that the survival script read)
went the other way on the 1.4.0 that the check read; the other cases pin what stays as it was.
"""

from __future__ import annotations

import functools
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate.engine import model
from cascadebench.generate.scenarios import d1_growth_spec as spec

CHART = spec.FIGURE_PATH
PAIRS = {"T1": support.T1_PAIRS[5], "T2": support.T2_PAIRS[5]}
VAXIS = '<line x1="60" y1="35" x2="60" y2="240" stroke="black"/>'
HAXIS = '<line x1="60" y1="240" x2="445" y2="240" stroke="black"/>'
TITLE = '<text x="12" y="20">'


@functools.cache
def _solved(index: int) -> dict[str, bytes]:
    instance = support.render(index)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        assert support.score(workspace, instance)["reward"] == 1
        return support.read_tree(workspace)


def _outcome(index: int, change: Callable[[bytes], bytes], path: str = CHART) -> dict:
    """The score of the solved workspace after ``change`` rewrote ``path``; the in-process scorer
    and the shipped bundle (``tests/score.py``) must agree."""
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


def _figure(pair: int, change: Callable[[str], str]) -> dict:
    def edit(raw: bytes) -> bytes:
        text = raw.decode()
        changed = change(text)
        assert changed != text, "the edit did not apply"
        return changed.encode()

    return _outcome(3 * pair, edit)


def _reward(pair: int, change: Callable[[str], str]) -> int:
    return _figure(pair, change)["reward"]


def _error(verdict: dict) -> str:
    return str(verdict["components"][CHART]["error"])


@pytest.fixture(params=sorted(PAIRS), ids=sorted(PAIRS))
def pair(request: pytest.FixtureRequest) -> int:
    return PAIRS[request.param]


def _bars(text: str, old: str, new: str) -> str:
    for key in spec.TREATMENTS:
        bar = re.search(rf'<rect data-treatment="{key}"[^>]*/>', text)
        assert bar
        text = text.replace(bar[0], bar[0].replace(old, new), 1)
    return text


def _label(text: str, key: str = "control") -> str:
    found = re.search(rf'<text data-label="{key}"[^>]*>[^<]*</text>', text)
    assert found
    return found[0]


def _tick(text: str, value: str) -> str:
    found = re.search(rf'<text x="31" y="[0-9.]+">{value}</text>', text)
    assert found
    return found[0]


# ----------------------------------------------------------------------------- FIG-1 and FIG-6

#: ``(name, edit)``: each writes a number that a renderer does not read as one
NOT_NUMBERS: dict[str, Callable[[str], str]] = {
    "bar width 60.": lambda t: _bars(t, 'width="60"', 'width="60."'),
    "bar width nbsp 60": lambda t: _bars(t, 'width="60"', 'width="&#160;60"'),
    "bar width 60 nbsp": lambda t: _bars(t, 'width="60"', 'width="60&#160;"'),
    "bar width 60px": lambda t: _bars(t, 'width="60"', 'width="60px"'),
    "label y 265.": lambda t: t.replace(_label(t), _label(t).replace('y="265"', 'y="265."')),
    "label x nbsp": lambda t: t.replace(_label(t), _label(t).replace('x="110"', 'x="&#160;110"')),
    "root width 250.": lambda t: t.replace("<svg ", '<svg width="250." height="150" ', 1),
    "root height nbsp": lambda t: t.replace("<svg ", '<svg width="250" height="&#160;150" ', 1),
    "title font-size 16.": lambda t: t.replace(TITLE, '<text x="12" y="20" font-size="16.">', 1),
    "title font-size nbsp": lambda t: t.replace(
        TITLE, '<text x="12" y="20" font-size="&#160;16">', 1
    ),
    "title font-size 16px": lambda t: t.replace(TITLE, '<text x="12" y="20" font-size="16px">', 1),
    "axis stroke-width 1.": lambda t: t.replace(VAXIS, VAXIS.replace("/>", ' stroke-width="1."/>')),
    "axis stroke-width nbsp": lambda t: t.replace(
        VAXIS, VAXIS.replace("/>", ' stroke-width="&#160;1"/>')
    ),
    "axis stroke-width 1px": lambda t: t.replace(
        VAXIS, VAXIS.replace("/>", ' stroke-width="1px"/>')
    ),
    # the finding's case: the own width that a renderer drops leaves the group's hairline
    "axis stroke-width 1. in a hairline group": lambda t: t.replace(
        VAXIS, '<g stroke-width="1e-100">' + VAXIS.replace("/>", ' stroke-width="1."/>') + "</g>"
    ),
    "axis x1 60.": lambda t: t.replace(VAXIS, VAXIS.replace('x1="60"', 'x1="60."')),
    "view box 500.": lambda t: t.replace('viewBox="0 0 500 300"', 'viewBox="0 0 500. 300"', 1),
    "view box 300. at the smallest size": lambda t: t.replace(
        'viewBox="0 0 500 300"', 'viewBox="0 0 500 300." width="250" height="150"', 1
    ),
    "view box nbsp": lambda t: t.replace('viewBox="0 0 500 300"', 'viewBox="0 0 500&#160;300"', 1),
}

#: the same attributes written as numbers of R3: accepted
NUMBERS: dict[str, Callable[[str], str]] = {
    "bar width with spaces": lambda t: _bars(t, 'width="60"', 'width=" 60 "'),
    "bar width 60.0": lambda t: _bars(t, 'width="60"', 'width="60.0"'),
    "bar width 6e1": lambda t: _bars(t, 'width="60"', 'width="6e1"'),
    "label y 2.65E2": lambda t: t.replace(_label(t), _label(t).replace('y="265"', 'y="2.65E2"')),
    "label x with a tab": lambda t: t.replace(
        _label(t), _label(t).replace('x="110"', 'x="&#9;110"')
    ),
    "root size": lambda t: t.replace("<svg ", '<svg width="250.0" height=" 150 " ', 1),
    "title font-size 16.0": lambda t: t.replace(TITLE, '<text x="12" y="20" font-size="16.0">', 1),
    "title font-size 1.6e1": lambda t: t.replace(
        TITLE, '<text x="12" y="20" font-size="1.6e1">', 1
    ),
    "axis stroke-width 1": lambda t: t.replace(VAXIS, VAXIS.replace("/>", ' stroke-width=" 1 "/>')),
    "axis stroke-width 1.0": lambda t: t.replace(
        VAXIS, VAXIS.replace("/>", ' stroke-width="1.0"/>')
    ),
    "axis stroke-width 1e0": lambda t: t.replace(
        VAXIS, VAXIS.replace("/>", ' stroke-width="1e0"/>')
    ),
    "view box 5e2": lambda t: t.replace('viewBox="0 0 500 300"', 'viewBox="0 0 5e2 300.0"', 1),
}


@pytest.mark.parametrize("name", sorted(NOT_NUMBERS))
def test_a_number_that_a_renderer_drops_is_refused(pair: int, name: str) -> None:
    verdict = _figure(pair, NOT_NUMBERS[name])
    assert verdict["reward"] == 0
    assert not verdict["components"][CHART]["correct"]
    assert verdict["components"][CHART]["error"], "the figure is refused, not judged by value"


@pytest.mark.parametrize("name", sorted(NUMBERS))
def test_a_number_of_r3_is_accepted_in_every_attribute(pair: int, name: str) -> None:
    assert _reward(pair, NUMBERS[name]) == 1


def test_the_number_grammar_is_published_in_r3_and_r4() -> None:
    r3 = spec.format_sections(model.Factors(model.Tier("T1"), 5, 2, "join"))["R3"].body
    assert "may also have an exponent (`5e2`, `1E-3`)" in r3
    assert "it has no unit, and only spaces, tabs and line breaks may surround it" in r3
    assert "`500.`, `16px` and a number with a non-breaking space around it are no numbers" in r3
    paragraph = spec.figure_paragraph()
    assert "is a plain number of R3, without a unit" in paragraph
    assert "a list of four numbers of R3" in paragraph


# ----------------------------------------------------------------------------- FIG-2


@pytest.mark.parametrize(
    ("name", "change", "wanted"),
    [
        (
            "nbsp before black",
            lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"&#160;black"')),
            0,
        ),
        (
            "nbsp after black",
            lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"black&#160;"')),
            0,
        ),
        (
            "Kelvin sign",
            lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"blac&#x212A;"')).replace(
                HAXIS, HAXIS.replace('"black"', '"blac&#x212A;"')
            ),
            0,
        ),
        ("fill nbsp", lambda t: _bars(t, 'fill="#', 'fill="&#160;#'), 0),
        ("Black", lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"Black"')), 1),
        ("BLACK", lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"BLACK"')), 1),
        (
            "spaces around black",
            lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '" black "')),
            1,
        ),
        ("#000", lambda t: t.replace(VAXIS, VAXIS.replace('"black"', '"#000"')), 1),
        ("fill in upper case", lambda t: _bars(t, 'fill="#265f63"', 'fill="#265F63"'), 1),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_a_paint_is_compared_in_ascii_only(
    pair: int, name: str, change: Callable[[str], str], wanted: int
) -> None:
    assert _reward(pair, change) == wanted, name


def test_the_paint_rule_is_published() -> None:
    paragraph = spec.figure_paragraph()
    assert "in upper or lower case, with nothing around it but spaces, tabs and line breaks" in (
        paragraph
    )
    assert "(a non-breaking space, a letter outside ASCII) are refused" in paragraph


# ----------------------------------------------------------------------------- FIG-3


def _hanging_label(t: str, value: str | None) -> str:
    extra = f' dominant-baseline="{value}"' if value else ""
    return t.replace(_label(t), _label(t).replace('y="265"', f'y="290" font-size="36"{extra}'))


def _hanging_ticks(t: str, value: str | None) -> str:
    extra = f' dominant-baseline="{value}"' if value else ""
    first = f'<text x="0" y="204" font-size="40"{extra}>20</text>'
    return t.replace(_tick(t, "20"), first).replace(
        _tick(t, "0"), '<text x="31" y="233" font-size="29">0</text>'
    )


@pytest.mark.parametrize("case", ["label", "ticks"])
@pytest.mark.parametrize(
    ("value", "wanted"),
    [
        ("hanging", 0),
        ("HANGING", 0),
        ("middle", 0),
        ("central", 0),
        ("text-before-edge", 0),
        (None, 1),
        ("auto", 1),
        ("alphabetic", 1),
        (" Alphabetic ", 1),
    ],
)
def test_dominant_baseline_keeps_a_text_on_its_y(
    pair: int, case: str, value: str | None, wanted: int
) -> None:
    """The two cases of the finding: the Control label at y 290 with size 36, drawn below the view
    box when it hangs, and the tick 20 hanging over the tick 0, whose rectangles touch only."""
    change = _hanging_label if case == "label" else _hanging_ticks
    verdict = _figure(pair, lambda t: change(t, value))
    assert verdict["reward"] == wanted
    if not wanted:
        assert "dominant-baseline is not one of the published values" in _error(verdict)


def test_the_baselines_are_published() -> None:
    paragraph = spec.figure_paragraph()
    assert "`dominant-baseline` must be `auto` or `alphabetic`" in paragraph
    assert "`hanging` and every other value are refused" in paragraph
    assert spec.DOMINANT_BASELINES == ("auto", "alphabetic")


# ----------------------------------------------------------------------------- TF-01


def _pair_with(path: str) -> int:
    for p in support.T2_PAIRS:
        ref = support.reference(support.render(3 * p))
        if path in spec.hidden_paths(model.Factors.from_params(ref["factors"])):
            return p
    raise AssertionError(f"no T2 pair has {path} as a hidden dependent")


def _title_space(raw: bytes) -> bytes:
    first, rest = raw.split(b"\n", 1)
    return first + b" \t\n" + rest


LAYOUTS: dict[str, tuple[Callable[[bytes], bytes], int]] = {
    "final LF removed": (lambda b: b[:-1], 1),
    "CRLF": (lambda b: b.replace(b"\n", b"\r\n"), 1),
    "CRLF, final CRLF removed": (lambda b: b.replace(b"\n", b"\r\n")[:-2], 1),
    "trailing space and tab on the title": (_title_space, 1),
    "an extra blank line at the end": (lambda b: b + b"\n", 0),
    "an extra blank line at the end, CRLF": (lambda b: b.replace(b"\n", b"\r\n") + b"\r\n", 0),
    # a last line of blanks is an added line whether or not it has a line ending
    "an extra line of a space at the end, no line ending": (lambda b: b + b" ", 0),
    "an extra line of a tab at the end, no line ending": (lambda b: b + b"\t", 0),
    "an extra line of a space at the end": (lambda b: b + b" \n", 0),
    "a blank line inserted after the title": (lambda b: b.replace(b"\n", b"\n\n", 1), 0),
}


@pytest.mark.parametrize("path", [spec.README, spec.METHODS])
@pytest.mark.parametrize("name", sorted(LAYOUTS))
def test_a_hidden_dependent_is_compared_as_r1_frees_its_layout(path: str, name: str) -> None:
    change, wanted = LAYOUTS[name]
    index = 3 * _pair_with(path)
    original = _solved(index)[path]
    assert original.endswith(b"\n") and b"\r" not in original
    verdict = _outcome(index, change, path)
    assert verdict["reward"] == wanted, (path, name)
    assert verdict["components"][path]["correct"] is bool(wanted)


# ----------------------------------------------------------------------------- TF-04


SCRIPTS = ("analysis_growth.py", spec.SURVIVAL_SCRIPT)


def _shipped(instance) -> list[str]:
    return [s for s in SCRIPTS if f"{support.WORKSPACE_PREFIX}{s}" in instance.files]


@pytest.mark.parametrize("pair_number", support.BOTH_PAIRS)
def test_a_script_reads_its_configuration_as_the_check_does(
    tmp_path: Path, pair_number: int
) -> None:
    """A lone carriage return in ``config/analysis.toml``: TOML refuses it (R1), and so does every
    script that the correction instance of the pair ships; a CRLF configuration is read by each.

    Every pair of ``BOTH_PAIRS``: the T1 scripts and the T2 wrappers of ``tiers.py`` (with and
    without ``--refresh``: the wrapper reads the configuration before it looks at its cache), so a
    reader of either kind that went back to universal newlines fails here, not only in the pins.
    """
    instance = support.render(3 * pair_number)
    tier = support.reference(instance)["factors"]["tier"]
    scripts = _shipped(instance)
    assert "analysis_growth.py" in scripts
    options = [[], ["--refresh"]] if tier == "T2" else [[]]
    workspace = support.materialise(instance, tmp_path)
    config = workspace / spec.CONFIG
    raw = config.read_bytes()
    assert b"\r" not in raw

    def run(script: str, extra: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", script, *extra], cwd=workspace, capture_output=True, text=True
        )

    for script in scripts:
        for extra in options:
            config.write_bytes(raw.replace(b"\n", b"\r\n"))
            done = run(script, extra)
            assert done.returncode == 0, (script, extra, done.stderr[-600:])
            config.write_bytes(raw.replace(b"\n", b"\r", 1))
            before = support.read_tree(workspace)
            done = run(script, extra)
            assert done.returncode != 0, (script, extra)
            assert "TOMLDecodeError" in done.stderr, (script, extra, done.stderr[-600:])
            assert support.read_tree(workspace) == before  # a refused configuration writes nothing


def test_the_configuration_test_reaches_both_scripts_at_both_tiers() -> None:
    """``BOTH_PAIRS`` ships the growth script in every pair and the survival script in half of each
    tier's pairs, so the test above runs each script's T1 reader and its T2 wrapper."""
    shipped = {(t, s): 0 for t in ("T1", "T2") for s in SCRIPTS}
    for p in support.BOTH_PAIRS:
        instance = support.render(3 * p)
        for script in _shipped(instance):
            shipped[support.reference(instance)["factors"]["tier"], script] += 1
    assert shipped == {
        ("T1", "analysis_growth.py"): 18,
        ("T2", "analysis_growth.py"): 18,
        ("T1", spec.SURVIVAL_SCRIPT): 9,
        ("T2", spec.SURVIVAL_SCRIPT): 9,
    }


def test_the_check_refuses_a_configuration_with_a_lone_carriage_return() -> None:
    index = 3 * PAIRS["T2"]
    assert _outcome(index, lambda b: b.replace(b"\n", b"\r\n"), spec.CONFIG)["reward"] == 1
    assert _outcome(index, lambda b: b.replace(b"\n", b"\r", 1), spec.CONFIG)["reward"] == 0
