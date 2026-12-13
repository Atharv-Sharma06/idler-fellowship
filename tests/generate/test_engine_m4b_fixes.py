"""The fixes of the second independent review of 1.2.0 (docs/reviews/engine_m4b_review.md).

* **M4b-01 the admission is a condition of all three windows (D-22).**  The observed files must
  leave every hidden dependent discoverable whichever of the three windows is the fault; a window
  that the files rule out would tell the fault from its look-alikes.
* **M4b-02 the review of a control says nothing of the fault (D-21).**  Its session range and the
  number of its ids are drawn apart from the fault.
* **M4b-03 the headline names its comparison set (D-23).**  "among the two fertilizers ... the
  higher mean growth": a control that grew most is no contradiction.
* **M4b-04 the export keeps its row order (D-23).**  R13 and the scorer agree.
* **M4b-05 and M4b-07 the figure as it is drawn (D-23).**  The paint, the size and the anchor that
  an element inherits from its nearest ``g`` or ``svg`` are the ones it is drawn with, and every
  text is drawn inside the view box and large enough to read.
* **M4b-06 a lone carriage return is no line ending (D-23)** at the end of the README either.
"""

from __future__ import annotations

import functools
import re
from typing import Any

import engine_support as support
import pytest

from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import model
from cascadebench.generate.scenarios import d1_growth
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.seeds import DeterministicRNG

CHART = "figures/growth.svg"
EXPORT = "exports/collaborator_growth.csv"
README = "README.md"


@functools.cache
def _pair_with(path: str) -> int:
    for pair in support.T2_PAIRS:
        if path in {p.removeprefix("environment/workspace/") for p in _files(pair)}:
            return pair
    raise AssertionError(path)


def _files(pair: int) -> list[str]:
    return list(support.render(3 * pair).files)


def _score(pair: int, change: Any, path: str) -> dict[str, Any]:
    """The score of the solved workspace of ``pair`` after ``change`` rewrote ``path``."""
    instance = support.render(3 * pair)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        assert support.score(workspace, instance)["reward"] == 1
        file = workspace / path
        file.write_bytes(change(file.read_bytes()))
        return support.score(workspace, instance)


# ----------------------------------------------------------------------------- M4b-05 and M4b-07


def _axis_in_group(text: str, group: str = '<g stroke="black">') -> str:
    line = re.search(r'<line [^>]*stroke="([^"]+)"[^>]*/>', text)
    assert line
    bare = line[0].replace(f' stroke="{line[1]}"', "")
    return text.replace(line[0], f"{group}{bare}</g>", 1)


def _ticks_in_group(text: str, group: str) -> str:
    ticks = re.findall(r'  <text x="31" y="[0-9]+">[0-9]+</text>\n', text)
    assert len(ticks) == 6
    joined = "".join(ticks)
    return text.replace(joined, f"{group}\n{joined}</g>\n", 1)


@pytest.mark.parametrize("pair", [support.T1_PAIRS[5], support.T2_PAIRS[5]])
def test_a_line_that_inherits_a_visible_stroke_is_drawn_and_accepted(pair: int) -> None:
    """M4b-05: the same pixels as the published figure, the same reward."""
    for group in ('<g stroke="black">', '<g stroke="#336699" stroke-width="2">'):
        assert (
            _score(pair, lambda b, group=group: _axis_in_group(b.decode(), group).encode(), CHART)[
                "reward"
            ]
            == 1
        ), group
    # the root's own stroke is inherited by every line that gives none (here the bars' error bars
    # carry their own, the axes take the root's)
    stripped = lambda b: re.sub(  # noqa: E731
        r'(<line x1="60" y1="35"[^>]*?) stroke="[^"]+"',
        r"\1",
        b.decode().replace("<svg ", '<svg stroke="navy" ', 1),
    ).encode()
    assert _score(pair, stripped, CHART)["reward"] == 1


@pytest.mark.parametrize("pair", [support.T1_PAIRS[5], support.T2_PAIRS[5]])
@pytest.mark.parametrize(
    "group",
    [
        '<g stroke="none">',  # inherited paint that is not drawn
        '<g stroke="white">',
        '<g stroke="black" stroke-width="6">',  # wider than the published bound
        '<g stroke="black" stroke-width="0">',
        "<g>",  # no stroke anywhere: SVG draws nothing
    ],
)
def test_an_inherited_paint_must_be_visible_too(pair: int, group: str) -> None:
    if group == "<g>":
        # a line that gives none and has no enclosing paint
        change = lambda b: re.sub(  # noqa: E731
            r'(<line x1="60" y1="35"[^>]*?) stroke="[^"]+"', r"\1", b.decode(), count=1
        ).encode()
    else:
        change = lambda b: _axis_in_group(b.decode(), group).encode()  # noqa: E731
    outcome = _score(pair, change, CHART)
    assert outcome["reward"] == 0
    assert not outcome["components"][CHART]["correct"]


def _clipped(text: str) -> str:
    return re.sub(
        r'<text x="[^"]+" (y="[^"]+")>([0-9]+)</text>',
        r'<text x="0" text-anchor="end" \1>\2</text>',
        text,
    )


def _resized(text: str, size: str) -> str:
    return text.replace("<svg ", f'<svg font-size="{size}" ', 1)


@pytest.mark.parametrize("pair", [support.T1_PAIRS[5], support.T2_PAIRS[5]])
@pytest.mark.parametrize(
    "name",
    [
        "ticks_at_x0_anchored_end",  # M4b-07: outside the view box
        "ticks_anchored_end_by_a_group",  # the anchor is inherited: the span leaves the view box
        "font_too_small_by_the_root",
        "font_too_large_for_the_title",
        "unknown_anchor",
        "axis_title_anchored_end",
        "tiny_figure",
        "short_figure",
    ],
)
def test_a_text_outside_the_view_box_or_too_small_is_refused(pair: int, name: str) -> None:
    def change(raw: bytes) -> bytes:
        text = raw.decode()
        if name == "ticks_at_x0_anchored_end":
            return _clipped(text).encode()
        if name == "ticks_anchored_end_by_a_group":
            grouped = _ticks_in_group(text, '<g text-anchor="end">')
            return grouped.replace('<text x="31" y=', '<text x="3" y=').encode()
        if name == "font_too_small_by_the_root":
            return _resized(text, "7").encode()
        if name == "font_too_large_for_the_title":
            return text.replace(
                '<text x="12" y="20"', '<text font-size="24" x="12" y="20"'
            ).encode()
        if name == "unknown_anchor":
            return text.replace('text-anchor="middle"', 'text-anchor="center"', 1).encode()
        if name == "axis_title_anchored_end":
            return text.replace(
                '<text x="12" y="20"', '<text text-anchor="end" x="12" y="20"'
            ).encode()
        if name == "tiny_figure":
            return text.replace("<svg ", '<svg width="100" height="150" ', 1).encode()
        return text.replace("<svg ", '<svg width="500" height="100" ', 1).encode()

    outcome = _score(pair, change, CHART)
    assert outcome["reward"] == 0, name
    assert not outcome["components"][CHART]["correct"], name


@pytest.mark.parametrize("pair", [support.T1_PAIRS[5], support.T2_PAIRS[5]])
def test_what_is_drawn_inside_the_view_box_stays_accepted(pair: int) -> None:
    def change(raw: bytes) -> bytes:
        text = raw.decode()
        text = _resized(text, "12")  # a smaller font, inherited by every text
        text = text.replace("<svg ", '<svg width="500" height="300" ', 1)  # the size of the box
        # the treatment labels centre by an anchor that their enclosing group gives
        labels = re.findall(
            r'  <text data-label="[a-z_]+" x="[0-9]+" y="265" text-anchor="middle">[^<]*</text>\n',
            text,
        )
        assert len(labels) == 3
        grouped = "".join(label.replace(' text-anchor="middle"', "") for label in labels)
        return text.replace("".join(labels), f'<g text-anchor="middle">\n{grouped}</g>\n').encode()

    assert _score(pair, change, CHART)["reward"] == 1


def test_the_published_figure_rule_states_inheritance_and_visibility() -> None:
    paragraph = spec.figure_paragraph()
    for needle in (
        "an element that gives no `stroke`, `stroke-width`, `font-size` or `text-anchor` has the one of",
        "nearest enclosing `g` (or of the `svg`)",
        "every text is drawn inside the view box",
        f"{spec.FONT_SIZE_MIN:g}",
        f"{spec.TEXT_ADVANCE:g}",
        "is refused",
    ):
        assert needle in paragraph, needle
    for name in ("font_size_min", "font_size_default", "text_advance", "figure_width_min"):
        assert name in spec.TOLERANCES  # a published tolerance, like every other bound


# ----------------------------------------------------------------------------- M4b-06


@pytest.mark.parametrize("pair", [support.T2_PAIRS[7]])
def test_a_lone_carriage_return_is_no_line_ending_in_the_readme(pair: int) -> None:
    assert _score(pair, lambda b: b + b"\r", README)["reward"] == 0
    assert _score(pair, lambda b: b.replace(b"\n", b"\r\n"), README)["reward"] == 1  # CRLF is free
    assert _score(pair, lambda b: b.replace(b"\n", b"\r\n")[:-2] + b"\r", README)["reward"] == 0


# ----------------------------------------------------------------------------- M4b-04


def test_the_export_keeps_its_row_order_and_r13_says_so() -> None:
    pair = _pair_with(EXPORT)
    formats = support.text(support.render(3 * pair), "environment/workspace/FORMATS.md")
    assert "same order" in formats.split("## R13. ", 1)[1]

    def reverse(raw: bytes) -> bytes:
        header, *rows = raw.decode().splitlines()
        return ("\n".join([header, *rows[::-1]]) + "\n").encode()

    outcome = _score(pair, reverse, EXPORT)
    assert outcome["reward"] == 0 and not outcome["components"][EXPORT]["correct"]
    # the values of every row are still right: the order alone is the fault
    assert outcome["metrics"]["claim_correctness"] == 1
    # the row order is no demand on a file that has no order to keep (R1): a table is by key
    assert _score(pair, lambda b: b.replace(b"\n", b"\r\n"), EXPORT)["reward"] == 1


# ----------------------------------------------------------------------------- M4b-03


def _headline(pair: int, text: str) -> str:
    return next(line for line in text.splitlines() if line.startswith("- [claim:headline_growth]"))


def test_the_headline_names_its_comparison_set() -> None:
    pair = next(p for p in support.T2_PAIRS if _factors(p).depth >= 5)  # R5's slot note is in play
    instance = support.render(3 * pair)
    claim = spec.claim_specs()["headline_growth"]
    assert "among the two fertilizers Fertilizer {L} had the higher mean growth" in claim.template
    assert "grew most" not in claim.template
    assert spec.claim_specs()["headline_survival"].template.count("had the higher survival rate")
    formats = support.text(instance, "environment/workspace/FORMATS.md")
    assert "never the control, whatever its mean is" in formats


def test_the_old_wording_is_no_longer_a_claim() -> None:
    pair = support.T2_PAIRS[5]
    old = lambda b: re.sub(  # noqa: E731
        rb"among the two fertilizers Fertilizer ([AB]) had the higher mean growth",
        rb"Fertilizer \1 grew most",
        b,
    )
    assert _score(pair, lambda b: b, "docs/abstract.md")["reward"] == 1
    assert _score(pair, old, "docs/abstract.md")["reward"] == 0


# ----------------------------------------------------------------------------- M4b-02


def _built(pair: int) -> model.Built:
    f = support.factors_of(pair) if hasattr(support, "factors_of") else None
    from cascadebench.generate import _pure
    from cascadebench.generate.engine import factors

    f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
    seed = _pure.instance_seed(support.PUBLIC.value, CELL.name, CELL.version, 3 * pair, 3)
    return CELL.build(DeterministicRNG(seed, "render"), f, pair)


def test_the_review_of_a_control_is_drawn_apart_from_the_fault() -> None:
    differs = 0
    seen: set[int] = set()
    for pair in (*support.T1_PAIRS, *support.T2_PAIRS):
        plan = _built(pair).plan
        windows = [(plan["first"], plan["last"], len(plan["targets"]))] + [
            (w["first"], w["last"], len(w["ids"])) for w in plan["background"]
        ]
        shown = CELL.correction.arm_plan(plan, "control")
        control = (shown["first"], shown["last"], len(shown["ids"]))
        assert control in windows  # the marginal distribution of a real review, no other
        assert shown["sensor"] == plan["control_sensor"] and shown["targets"] == []
        assert not set(shown["ids"]) & set(plan["ids"])
        differs += control != windows[0]
        seen.add(windows.index(control))
    assert differs  # it is not the fault's own range or count
    assert seen == {0, 1, 2}  # and each of the three windows is the source sometimes


def test_the_statement_of_a_control_is_the_same_whichever_window_is_the_fault() -> None:
    from cascadebench.generate import _pure
    from cascadebench.generate.engine import factors

    for pair in (support.T1_PAIRS[1], support.T2_PAIRS[1], support.T2_PAIRS[2]):
        f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
        built = _built(pair)
        seed = _pure.instance_seed(support.PUBLIC.value, CELL.name, CELL.version, 3 * pair, 3)
        rng = DeterministicRNG(seed, "render")
        attempt = built.design["attempt"]
        world = CELL.scenario.draw(rng.spawn("world", attempt), f, pair, built.plan["review_id"])
        texts = {
            CELL.correction.statement(
                CELL.correction.plan(rng.spawn("plan"), world, f, attempt, fault=i),
                f,
                arm="control",
            )
            for i in range(3)
        }
        assert len(texts) == 1, pair


# ----------------------------------------------------------------------------- M4b-01


def test_the_admission_is_a_condition_of_all_three_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    pair = support.T2_PAIRS[3]
    f_plan = _built(pair)
    assert CELL.spec.hidden_paths(_factors(pair))
    # each of the three corrected worlds of the plan is discoverable against the one observed world
    worlds = CELL.correction.alternatives(f_plan.obs, f_plan.plan)
    assert len(worlds) == 3
    context = {"pair": pair, "review_id": f_plan.plan["review_id"], "arm": "correction"}
    for world in worlds:
        d1_growth.assert_discoverable(_factors(pair), f_plan.obs, world, context)
    # and the engine asks for every one of them: a window that the files rule out is redrawn
    calls: list[list[Any]] = []
    real = d1_growth.assert_discoverable
    state = {"failed": False}

    def refuse_one_rival(f, obs, truth, context, before=None):  # type: ignore[no-untyped-def]
        calls.append(truth)
        if len(calls) == 2 and not state["failed"]:  # the second world, of the first draw
            state["failed"] = True
            raise model.EngineError("a look-alike that the observed files rule out")
        return real(f, obs, truth, context, before=before)

    monkeypatch.setattr(d1_growth, "assert_discoverable", refuse_one_rival)
    from cascadebench.generate import _pure

    seed = _pure.instance_seed(support.PUBLIC.value, CELL.name, CELL.version, 3 * pair, 3)
    built = CELL._draw(DeterministicRNG(seed, "render"), _factors(pair), pair)  # no memory
    assert state["failed"] and built.design["refused"] >= 1
    assert built.design["attempt"] > f_plan.design["attempt"]  # the plan was drawn again


def _factors(pair: int):  # type: ignore[no-untyped-def]
    from cascadebench.generate.engine import factors

    return factors.factors_for_pair(pair, CELL.tiers, CELL.category)
