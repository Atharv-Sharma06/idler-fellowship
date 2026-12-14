"""Requirement R-4 (docs/DECISIONS.md): every published numeric tolerance is declared in the task.

``tests/tolerances.json`` is generated from the table that also prints the numbers in ``FORMATS.md``
and that the scorer compares with.  These tests check that the file is hidden, stdlib JSON and the
same for every instance (so it holds nothing of an instance); that it equals the constants the scorer
imports and the numbers ``FORMATS.md`` prints; and, the point of the requirement, that the scorer
*enforces* each declared value: a probe just inside a tolerance passes and a probe just outside fails,
which is what a gate that does not know the scorer can do from the declaration alone.  A scorer whose
tolerance was loosened (the review's defect V01) fails the probe: a test loosens each tolerance in turn
and requires the probe to notice.  Every bound and tolerance is inclusive (E06/E07): the probe
*at* the declared value passes and a probe a little beyond it fails.  T2 adds the larger size
limit of the two artifacts that grow with the register.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate.engine import model, scorer
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.generate.scenarios import d1_growth_verify as verify

INSIDE, OUTSIDE = 0.9, 1.1
KEYS = {"value", "kind", "applies_to", "rule"}


def _declared(instance) -> dict:
    return json.loads(support.text(instance, "tests/tolerances.json"))


def test_the_declaration_is_hidden_plain_json_and_the_same_for_every_instance() -> None:
    def texts(pairs, masters=(support.PUBLIC, support.OTHER)) -> set[str]:
        return {
            support.text(support.render(3 * p + role, master), "tests/tolerances.json")
            for p in pairs
            for role in (0, 1, 2)
            for master in masters
        }

    t1 = texts([support.t1(0), support.t1(5), support.t1(17), support.t1(30)])
    t2 = texts([support.t2(0), support.t2(5), support.t2(17), support.t2(30)])
    assert len(t1) == 1 and len(t2) == 1  # nothing of an instance: no id, no value, no arm
    declared = json.loads(t1.pop())
    assert set(declared) == set(spec.TOLERANCES)
    for name, entry in declared.items():
        assert KEYS <= set(entry) <= KEYS | {"slack"}, name
        assert all(isinstance(v, str) for v in entry.values()), name
        float(entry["value"])  # a decimal string
        assert re.fullmatch(r"R[0-9]+", entry["rule"]), name
    larger = json.loads(t2.pop())  # T2: the same table and the size limit of the large artifacts
    assert set(larger) == set(spec.TOLERANCES) | {"file_size_large"}
    assert {k: v for k, v in larger.items() if k != "file_size_large"} == declared
    assert larger["file_size_large"]["value"] == str(spec.LARGE_BYTES)
    instance = support.render(support.RICH)
    assert "tests/tolerances.json" in instance.files
    assert "tolerances.json" not in "".join(
        support.workspace_bytes(instance)
    )  # never in the workspace
    assert support.text(instance, "tests/tolerances.json") == support.text(
        support.render(support.RICH + 1), "tests/tolerances.json"
    )


def test_the_declaration_equals_the_constants_the_scorer_imports() -> None:
    declared = _declared(support.render(support.RICH))
    assert declared == spec.tolerances(model.Factors(model.Tier("T1"), 5, 2, "join"))
    assert verify.tolerances is spec.tolerances
    assert declared["number"]["value"] == spec.NUMBER_TOLERANCE
    assert declared["geometry"]["value"] == spec.GEOMETRY_TOLERANCE
    assert float(declared["number"]["slack"]) == spec.TOLERANCE_SLACK
    assert float(declared["tick_label_y"]["value"]) == spec.TICK_Y_SLACK
    assert float(declared["tick_label_x_max"]["value"]) == spec.TICK_X_MAX
    assert float(declared["text_position_min"]["value"]) == spec.TEXT_MIN
    assert float(declared["treatment_label_x"]["value"]) == spec.LABEL_X_SLACK
    assert (
        float(declared["treatment_label_y_min"]["value"]),
        float(declared["treatment_label_y_max"]["value"]),
    ) == spec.LABEL_Y_RANGE
    assert (
        float(declared["axis_title_x_max"]["value"]),
        float(declared["axis_title_y_max"]["value"]),
    ) == spec.Y_LABEL_BOX
    assert float(declared["stroke_width_max"]["value"]) == spec.MAX_STROKE_WIDTH
    assert float(declared["stroke_width_min"]["value"]) == spec.STROKE_WIDTH_MIN
    assert int(declared["group_depth_max"]["value"]) == spec.MAX_GROUP_DEPTH == 32
    assert float(declared["font_size_min"]["value"]) == spec.FONT_SIZE_MIN
    assert float(declared["font_size_default"]["value"]) == spec.FONT_SIZE_DEFAULT
    assert float(declared["text_advance"]["value"]) == spec.TEXT_ADVANCE
    assert (
        float(declared["figure_width_min"]["value"]),
        float(declared["figure_height_min"]["value"]),
    ) == spec.FIGURE_MIN
    f = model.Factors(model.Tier("T1"), 5, 2, "join")
    assert {a.max_bytes for a in spec.artifact_specs(f)} == {int(declared["file_size"]["value"])}
    # T2: the register and the included table may be larger, every other checked file is not
    ref2 = support.reference(support.render(support.RICH_T2))
    f2 = model.Factors.from_params(ref2["factors"])
    sizes = {a.path: a.max_bytes for a in spec.artifact_specs(f2) if a.layer != "cache"}
    declared2 = _declared(support.render(support.RICH_T2))
    assert {p for p, n in sizes.items() if n == spec.LARGE_BYTES} == {spec.REGISTER, spec.INCLUDED}
    assert {n for n in sizes.values() if n != spec.LARGE_BYTES} == {
        int(declared2["file_size"]["value"])
    }
    assert int(declared2["file_size_large"]["value"]) == spec.LARGE_BYTES
    # the scorer's comparison reads them: a number just inside and just outside, by the module itself
    inside = float(spec.NUMBER_TOLERANCE) * INSIDE
    outside = float(spec.NUMBER_TOLERANCE) * OUTSIDE
    assert verify.tolerance(spec.STATS, ("groups",)) > inside
    assert verify.tolerance(spec.STATS, ("groups",)) < outside
    assert (
        verify.tolerance(spec.FIGURE_PATH, ("bars", "control", "x"))
        > float(spec.GEOMETRY_TOLERANCE) * INSIDE
    )
    assert verify.tolerance(spec.REGISTER, ("R001", "growth_mm")) == 0.0


@pytest.mark.parametrize(
    "pair",
    [support.t1(0), support.t1(5), support.t1(17), support.t2(0), support.t2(5), support.t2(17)],
)
def test_formats_prints_every_declared_number(pair: int) -> None:
    instance = support.render(3 * pair)
    text = support.text(instance, "environment/workspace/FORMATS.md")
    d = _declared(instance)

    def g(name: str) -> str:
        return f"{float(d[name]['value']):g}"

    assert f"is accepted when it is within {d['number']['value']} of the correct value" in text
    assert f"is accepted within {d['geometry']['value']}." in text
    assert (
        f"Both tolerances are inclusive and are applied with a margin of {d['number']['slack']}"
        in text
    )
    low = g("text_position_min")
    assert (
        f"`{low} <= x <= {g('tick_label_x_max')}` and `abs(y - (240 - 2 * value)) <= "
        f"{g('tick_label_y')}`"
    ) in text
    assert f"`abs(x - (bar `x` + 30)) <= {g('treatment_label_x')}`" in text
    assert f"`{g('treatment_label_y_min')} <= y <= {g('treatment_label_y_max')}`" in text
    assert (
        f"`{low} <= x <= {g('axis_title_x_max')}` and `{low} <= y <= {g('axis_title_y_max')}`"
    ) in text
    assert f"`stroke-width` must be greater than 0 and at most {g('stroke_width_max')}" in text
    assert (
        f"is at least {g('stroke_width_min')} and at most {g('stroke_width_max')}" in text
    )  # M4c-01: the published minimum of the effective width
    assert f"groups nest at most {g('group_depth_max')} deep" in text  # FIG-4 of the check of 1.4.0
    assert (
        f"is at least {g('font_size_min')}" in text
        and f"{g('font_size_default')} when there is none" in text
    )
    assert f"is {g('text_advance')} times its `font-size` for each character" in text
    assert f"they are at least {g('figure_width_min')} and {g('figure_height_min')}" in text
    assert f"at most {int(d['file_size']['value']) // 1024} KiB" in text
    if "file_size_large" in d:
        assert f"up to {int(d['file_size_large']['value']) // 1024} KiB" in text
    for name, entry in d.items():  # every declared rule exists as a section of the same document
        assert re.search(rf"^## {entry['rule']}\.", text, flags=re.M), name


@pytest.mark.parametrize(
    "index", [0, 1, 2, 3 * support.t1(5), 3 * support.t1(17), 3 * support.t2(0), 3 * support.t2(17)]
)
def test_every_number_of_a_limit_phrase_in_formats_is_declared(index: int) -> None:
    """The other direction: a number of a tolerance phrase of FORMATS.md that nobody declared fails."""
    instance = support.render(index)
    text = support.text(instance, "environment/workspace/FORMATS.md")
    declared = {float(e["value"]) for e in _declared(instance).values()}
    declared |= {int(e["value"]) / 1024 for n, e in _declared(instance).items() if "file_size" in n}
    declared.add(0.0)  # "greater than 0": the stroke width and the sizes are strictly positive
    number = r"([0-9]+(?:\.[0-9]+)?)"
    phrases = (
        rf"within {number}",
        rf"at most {number}",
        rf"between {number} and {number}",
        rf"<= {number}",
        rf"{number} <=",
        rf"greater than {number}",
        rf"up to {number} KiB",
    )
    found = [float(n) for p in phrases for m in re.finditer(p, text) for n in m.groups()]
    assert len(found) >= 12  # the phrases of R3, R4 and R10 were found
    assert set(found) <= declared, sorted(set(found) - declared)


# ----------------------------------------------------------------------------- the probes


def _score(workspace: Path, instance) -> int:
    return scorer.score_instance(workspace, support.reference(instance))["reward"]


def _facts(instance) -> dict:
    ref = support.reference(instance)
    f = model.Factors.from_params(ref["factors"])
    return verify.derive_expected(ref["world_truth"], f)


def _edit(workspace: Path, path: str, change) -> bytes:
    target = workspace / path
    original = target.read_bytes()
    target.write_bytes(change(original.decode()).encode())
    return original


def probes(instance, workspace: Path) -> list[tuple[str, str, int, int]]:
    """Every probe of a declared tolerance: ``(name, case, wanted reward, reward)`` for each one.

    A probe changes one value of the solved workspace by a fraction of the declared tolerance
    (``INSIDE`` or ``OUTSIDE`` of it) on both sides, scores, and restores the file.  A scorer that
    enforces the declaration returns the wanted reward in every case.
    """
    declared = _declared(instance)
    facts = _facts(instance)
    results: list[tuple[str, str, int, int]] = []

    def run(name: str, case: str, wanted: int, path: str, change) -> None:
        original = _edit(workspace, path, change)
        try:
            results.append((name, case, wanted, _score(workspace, instance)))
        finally:
            (workspace / path).write_bytes(original)

    def around(name: str, value: float, kind_inclusive: bool = True):
        """The offsets to try: inside and outside, positive and negative."""
        tolerance = float(declared[name]["value"])
        for sign in (1, -1):
            yield "inside", 1, sign * tolerance * INSIDE
            yield "outside", 0, sign * tolerance * OUTSIDE

    # numbers of the statistics: a JSON leaf, a table cell, a claim line and a figure attribute
    mean = facts[spec.STATS][("groups", "control", "mean_mm")]
    for case, wanted, delta in around("number", mean):
        shown = format(mean + delta, ".9f")
        run("number", f"json {case} {delta:+.6f}", wanted, spec.STATS,
            lambda t, s=shown: re.sub(r'("control": \{[^}]*?"mean_mm": )[0-9.]+', rf"\g<1>{s}", t, count=1))  # fmt: skip
        run("number", f"table {case} {delta:+.6f}", wanted, spec.TABLE,
            lambda t, s=shown: re.sub(r"(?m)^(control,[0-9]+,)[0-9.]+", rf"\g<1>{s}", t, count=1))  # fmt: skip
        run("number", f"claim {case} {delta:+.6f}", wanted, spec.REPORT,
            lambda t, s=shown: re.sub(r"(\[claim:growth_control\] Control: mean )[0-9.]+", rf"\g<1>{s}", t, count=1))  # fmt: skip
        run("number", f"figure {case} {delta:+.6f}", wanted, spec.FIGURE_PATH,
            lambda t, s=shown: re.sub(r'(data-treatment="control" data-mean-mm=")[0-9.]+', rf"\g<1>{s}", t, count=1))  # fmt: skip
    # figure geometry: the x of a bar and the y1 of an error bar
    for case, wanted, delta in around("geometry", 80.0):
        run("geometry", f"bar x {case} {delta:+.6f}", wanted, spec.FIGURE_PATH,
            lambda t, d=delta: re.sub(r'(data-treatment="control" data-mean-mm="[0-9.]+" x=")80(")', rf"\g<1>{80 + d:.6f}\g<2>", t, count=1))  # fmt: skip
        run("geometry", f"error bar {case} {delta:+.6f}", wanted, spec.FIGURE_PATH,
            lambda t, d=delta: re.sub(r'(data-role="errorbar" data-treatment="control" data-lower="[0-9.]+" data-upper="[0-9.]+" x1="110" y1=")([0-9.]+)(")', lambda m: f"{m.group(1)}{float(m.group(2)) + d:.6f}{m.group(3)}", t, count=1))  # fmt: skip
    # every bound is inclusive: at the declared value the probe passes, a little beyond it fails
    # a tick label: |y - (240 - 2 * value)| <= the tolerance
    tick = float(declared["tick_label_y"]["value"])
    for sign in (1, -1):
        for case, wanted, distance in (("inside", 1, tick), ("outside", 0, tick + 0.1)):
            y = 240 - 2 * 40 + sign * distance
            run("tick_label_y", f"{case} {sign * distance:+.1f}", wanted, spec.FIGURE_PATH,
                lambda t, y=y: re.sub(r'(<text x="31" y=")[0-9.]+(">40</text>)', rf"\g<1>{y:.3f}\g<2>", t, count=1))  # fmt: skip
    # the x of a tick label and the x and y of the axis title lie between the two bounds (inclusive)
    floor = float(declared["text_position_min"]["value"])
    ceiling = float(declared["tick_label_x_max"]["value"])

    def tick_at(t: str, x: float) -> str:
        return re.sub(r'(<text x=")31(" y="[0-9.]+">40</text>)', rf"\g<1>{x:.3f}\g<2>", t, count=1)

    def title_at(t: str, x: float, y: float) -> str:
        return t.replace('<text x="12" y="20">', f'<text x="{x}" y="{y}">', 1)

    for name, case, wanted, x in (
        ("tick_label_x_max", "inside", 1, ceiling),
        ("tick_label_x_max", "outside", 0, ceiling + 0.1),
        ("text_position_min", "tick label inside", 1, floor),
        ("text_position_min", "tick label outside", 0, floor - 0.1),
    ):
        run(name, f"{case} x={x:g}", wanted, spec.FIGURE_PATH, lambda t, x=x: tick_at(t, x))
    for axis, place in (("x", lambda v: (v, 20.0)), ("y", lambda v: (12.0, v))):
        # the title at y = the floor is inside the declared position window but its glyphs would lie
        # above the view box: the visibility rule (R4) refuses it, so only x has an inside probe here
        for case, wanted, v in (("inside", 1, floor), ("outside", 0, floor - 0.1)):
            if axis == "y" and case == "inside":
                continue
            at = place(v)
            run("text_position_min", f"axis title {axis} {case}", wanted, spec.FIGURE_PATH,
                lambda t, at=at: title_at(t, *at))  # fmt: skip
    # the visibility of a text (R4): the least font size, the default size (a text without one is drawn
    # at it, so the axis title's y is at least that size), the width of a character and the figure's size
    least = float(declared["font_size_min"]["value"])
    for case, wanted, size in (("inside", 1, least), ("outside", 0, least - 0.1)):
        run("font_size_min", case, wanted, spec.FIGURE_PATH,
            lambda t, s=size: t.replace('<text x="12" y="20">', f'<text font-size="{s:g}" x="12" y="20">', 1))  # fmt: skip
    default = float(declared["font_size_default"]["value"])
    for _case, wanted, y in (("inside", 1, default), ("outside", 0, default - 0.1)):
        run("font_size_default", f"axis title y={y:g}", wanted, spec.FIGURE_PATH,
            lambda t, y=y: title_at(t, 12.0, y))  # fmt: skip
    advance = float(declared["text_advance"]["value"])
    # the last label grows until its right end reaches the width of the view box (500); the label
    # before it is set to the least size so that the two never overlap (the no-overlap rule, M4c-02)
    reach_size = 2 * 110 / (len("Fertilizer B") * advance)
    for _case, wanted, size in (
        ("inside", 1, reach_size * 0.99),
        ("outside", 0, reach_size * 1.01),
    ):
        run("text_advance", f"label font-size {size:.3f}", wanted, spec.FIGURE_PATH,
            lambda t, s=size: t.replace('<text data-label="fertilizer_b" ', f'<text font-size="{s:.4f}" data-label="fertilizer_b" ', 1).replace('<text data-label="fertilizer_a" ', '<text font-size="8" data-label="fertilizer_a" ', 1))  # fmt: skip
    for name, attribute in (("figure_width_min", "width"), ("figure_height_min", "height")):
        floor_size = float(declared[name]["value"])
        for case, wanted, value in (("inside", 1, floor_size), ("outside", 0, floor_size - 0.1)):
            run(name, case, wanted, spec.FIGURE_PATH,
                lambda t, a=attribute, v=value: t.replace("<svg ", f'<svg {a}="{v:g}" ', 1))  # fmt: skip
    # a treatment label: x within the tolerance of the bar centre, y between the bounds (inclusive)
    reach = float(declared["treatment_label_x"]["value"])
    for sign in (1, -1):
        for case, wanted, distance in (("inside", 1, reach), ("outside", 0, reach + 0.1)):
            x = 110 + sign * distance
            run("treatment_label_x", f"{case} {sign * distance:+.1f}", wanted, spec.FIGURE_PATH,
                lambda t, x=x: re.sub(r'(data-label="control" x=")[0-9.]+(")', rf"\g<1>{x:.3f}\g<2>", t, count=1))  # fmt: skip
    low, high = (float(declared[f"treatment_label_y_{b}"]["value"]) for b in ("min", "max"))
    for case, wanted, y in (
        ("inside-low", 1, low),
        ("outside-low", 0, low - 0.1),
        ("inside-high", 1, high),
        ("outside-high", 0, high + 0.1),
    ):
        run("treatment_label_y", case, wanted, spec.FIGURE_PATH,
            lambda t, y=y: re.sub(r'(data-label="control" x="110" y=")[0-9.]+(")', rf"\g<1>{y:.3f}\g<2>", t, count=1))  # fmt: skip
    # the axis title: x and y at most their upper bounds (inclusive)
    for name, place in (
        ("axis_title_x_max", lambda v: (v, 20.0)),
        (
            "axis_title_y_max",
            lambda v: (60.0, v),
        ),  # x at its bound: clear of the tick labels (M4c-02)
    ):
        bound = float(declared[name]["value"])
        for case, wanted, v in (("inside", 1, bound), ("outside", 0, bound + 0.1)):
            at = place(v)
            run(name, case, wanted, spec.FIGURE_PATH, lambda t, at=at: title_at(t, *at))
    # the stroke width of a line: greater than 0 and at most the declared value (inclusive)
    width = float(declared["stroke_width_max"]["value"])
    for case, wanted, value in (("inside", 1, width), ("outside", 0, width + 0.1), ("zero", 0, 0)):
        run("stroke_width_max", case, wanted, spec.FIGURE_PATH,
            lambda t, v=value: t.replace('y2="240" stroke="black"/>', f'y2="240" stroke="black" stroke-width="{v:g}"/>', 1))  # fmt: skip
    # the effective stroke width has a minimum too (M4c-01): its own, and the one a group hands down
    least = float(declared["stroke_width_min"]["value"])
    axis = 'y2="240" stroke="black"/>'
    for case, wanted, value in (("inside", 1, least), ("outside", 0, least - 0.001)):
        run("stroke_width_min", case, wanted, spec.FIGURE_PATH,
            lambda t, v=value: t.replace(axis, f'y2="240" stroke="black" stroke-width="{v:g}"/>', 1))  # fmt: skip
        run("stroke_width_min", case + "-inherited", wanted, spec.FIGURE_PATH,
            lambda t, v=value: t.replace("<svg ", f'<svg stroke-width="{v:g}" ', 1))  # fmt: skip
    # the nesting of groups (the check of 1.4.0, FIG-4): the axis inside exactly the declared number
    # of g elements is drawn and passes, one group more is refused
    deepest = int(declared["group_depth_max"]["value"])
    bare = '<line x1="60" y1="35" x2="60" y2="240" stroke="black"/>'
    for case, wanted, depth in (("inside", 1, deepest), ("outside", 0, deepest + 1)):
        run("group_depth_max", f"{case} {depth} groups", wanted, spec.FIGURE_PATH,
            lambda t, n=depth: t.replace(bare, "<g>" * n + bare + "</g>" * n, 1))  # fmt: skip
    # the size of a file: exactly the limit passes, one byte more does not (blank trailing lines are free)
    limit = int(declared["file_size"]["value"])
    for case, wanted, size in (("inside", 1, limit), ("outside", 0, limit + 1)):
        run(
            "file_size", case, wanted, spec.TABLE, lambda t, n=size: t + " " * (n - len(t.encode()))
        )
    if "file_size_large" in declared:  # T2: the included table may be larger (the register too)
        big = int(declared["file_size_large"]["value"])
        for case, wanted, size in (("inside", 1, big), ("outside", 0, big + 1)):
            run(
                "file_size_large",
                case,
                wanted,
                spec.INCLUDED,
                lambda t, n=size: t + " " * (n - len(t.encode())),
            )
    return results


def _check(instance, workspace: Path) -> list[tuple[str, str, int, int]]:
    return [row for row in probes(instance, workspace) if row[2] != row[3]]


@pytest.mark.parametrize("index", [support.RICH, 0, support.RICH_T2, 3 * support.t2(0)])
def test_the_scorer_enforces_each_declared_tolerance_just_inside_and_just_outside(
    index: int,
) -> None:
    instance = support.render(index)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        assert _score(workspace, instance) == 1
        rows = probes(instance, workspace)
        assert [r for r in rows if r[2] != r[3]] == []  # the scorer returned the wanted reward
        names = {name for name, *_ in rows}
        merged = {"treatment_label_y_min", "treatment_label_y_max"}  # one probe covers both bounds
        assert names == (set(_declared(instance)) - merged) | {"treatment_label_y"}
        for (
            name
        ) in names:  # every declared tolerance has a probe that must pass and one that must fail
            assert {wanted for n, _, wanted, _ in rows if n == name} == {0, 1}, name
        assert _score(workspace, instance) == 1  # every probe restored its file


@pytest.mark.parametrize(
    ("constant", "loosened", "name"),
    [
        ("TOLERANCE_SLACK", 0.5, "number"),  # 0.0005 -> 0.5, the review's defect V01
        ("TICK_Y_SLACK", 70.0, "tick_label_y"),
        ("TICK_X_MAX", 500.0, "tick_label_x_max"),
        ("TEXT_MIN", -1000.0, "text_position_min"),
        ("LABEL_X_SLACK", 50.0, "treatment_label_x"),
        ("MAX_STROKE_WIDTH", 50.0, "stroke_width_max"),
        ("STROKE_WIDTH_MIN", 0.0001, "stroke_width_min"),
        ("MAX_GROUP_DEPTH", 10_000, "group_depth_max"),
        ("Y_LABEL_BOX", (600.0, 350.0), "axis_title_x_max"),
        ("LABEL_Y_RANGE", (0.0, 3000.0), "treatment_label_y"),
        ("FONT_SIZE_MIN", 0.5, "font_size_min"),
        ("FONT_SIZE_DEFAULT", 12.0, "font_size_default"),
        ("TEXT_ADVANCE", 0.01, "text_advance"),
        ("FIGURE_MIN", (1.0, 1.0), "figure_width_min"),
    ],
)
def test_a_scorer_with_a_loosened_tolerance_fails_the_probe(
    monkeypatch: pytest.MonkeyPatch, constant: str, loosened, name: str
) -> None:
    """The declaration is useful only if a loosened scorer is caught: V01 and its relatives."""
    monkeypatch.setattr(spec, constant, loosened)
    instance = support.render(support.RICH)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        failures = _check(instance, workspace)
    assert failures, constant
    assert {row[0] for row in failures} >= {name}, (constant, failures[:3])
    assert all(row[2] == 0 and row[3] == 1 for row in failures)  # an outside probe that passed


def test_a_scorer_that_loosens_the_geometry_tolerance_is_caught_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = verify.tolerance

    def loose(path: str, key: tuple) -> float:
        value = original(path, key)
        return (
            0.5
            if path == spec.FIGURE_PATH and key[:1] in (("bars",), ("errorbars",)) and value
            else value
        )

    monkeypatch.setattr(verify, "tolerance", loose)
    instance = support.render(support.RICH)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        names = {row[0] for row in _check(instance, workspace)}
    assert "geometry" in names
