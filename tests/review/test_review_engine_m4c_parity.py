"""Check the published R4 equations and earlier independent reward implementation."""

from __future__ import annotations

import re
import shutil
import xml.etree.ElementTree as ET
from decimal import Decimal

import pytest
import rev_engine_m4b_scorer as previous
from test_review_engine_m4_contract import generated, solve
from test_review_engine_m4b_parity import (
    clip_tick_labels,
    extra_cases,
)
from test_review_engine_m4c_contract import FIGURE, SVG, inherited_axis

from cascadebench.generate.engine.scorer import score_instance

OLD_FIGURE_CHECK = previous.figure
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
SEPARATOR = r"(?:[ \t\r\n]*,[ \t\r\n]*|[ \t\r\n]+)"
VIEWBOX = re.compile(r"[ \t\r\n]*" + SEPARATOR.join([f"({NUMBER})"] * 4) + r"[ \t\r\n]*")


def check_svg(text, groups):
    """Interpret R4 independently, with exact decimal arithmetic for visibility spans."""
    root = ET.fromstring(text)
    viewbox = VIEWBOX.fullmatch(root.attrib["viewBox"])
    assert viewbox and tuple(map(Decimal, viewbox.groups())) == (0, 0, 500, 300)
    for name, minimum in (("width", 250), ("height", 150)):
        if name in root.attrib:
            assert Decimal(root.attrib[name]) >= minimum
    parents = {node: parent for parent in root.iter() for node in parent}

    def effective(node, key, default):
        while node is not None:
            if key in node.attrib:
                return node.attrib[key]
            node = parents.get(node)
        return default

    for node in root.iter(f"{SVG}text"):
        if "text-anchor" not in node.attrib:
            node.set("text-anchor", effective(node, "text-anchor", "start"))
        anchor = node.attrib["text-anchor"]
        size = Decimal(effective(node, "font-size", "16"))
        x, y = (Decimal(node.attrib[key]) for key in ("x", "y"))
        span = Decimal(".6") * size * len(node.text or "")
        assert anchor in {"start", "middle", "end"} and size >= 8
        start = x - {"start": 0, "middle": span / 2, "end": span}[anchor]
        assert 0 <= start <= start + span <= 500 and size <= y <= 300
    for node in root.iter(f"{SVG}line"):
        stroke_width = effective(node, "stroke-width", "1")
        assert 0 < Decimal(stroke_width) <= 5
        node.set("stroke-width", stroke_width)
    OLD_FIGURE_CHECK(ET.tostring(root, encoding="unicode"), groups)


def figure_variants(content):
    svg = content.decode()
    yield "fixed clipped labels", clip_tick_labels(svg).encode()
    for size in (7, 8, 12, 40):
        yield (
            f"inherited font size {size}",
            svg.replace("<svg ", f'<svg font-size="{size}" ', 1).encode(),
        )
    for width in (0, 1, 5, 6):
        root = ET.fromstring(svg)
        inherited_axis(root, str(width))
        yield f"inherited stroke width {width}", ET.tostring(root, encoding="utf-8")


@pytest.mark.parametrize("index", [0, 3, 9, 12, 18, 21, 48, 49, 50])
def test_independent_reward_agrees_on_published_contract_and_prior_mutations(
    monkeypatch, tmp_path, index
):
    monkeypatch.setattr(previous, "figure", check_svg)
    work, reference = generated(index, tmp_path)
    baseline = shutil.copytree(work, tmp_path / "baseline")
    instruction = (tmp_path / "instruction.md").read_text()
    assert previous.reward(instruction, baseline, work) == score_instance(work, reference)["reward"]
    solve(tmp_path, work)
    assert (
        previous.reward(instruction, baseline, work)
        == score_instance(work, reference)["reward"]
        == 1
    )
    cases = list(extra_cases(work, index % 3 == 0))
    if index % 3 == 0:
        cases += [
            (FIGURE, variant, raw) for variant, raw in figure_variants((work / FIGURE).read_bytes())
        ]
    for path, variant, raw in cases:
        target = work / path
        before = target.read_bytes()
        try:
            target.write_bytes(raw)
            own = previous.reward(instruction, baseline, work)
            assert own == score_instance(work, reference)["reward"], (index, path, variant)
        finally:
            target.write_bytes(before)
