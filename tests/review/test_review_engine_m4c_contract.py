"""Independent 1.3.0 contract probes. Only the generated scratch candidates are edited."""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest
from test_review_engine_m4_contract import generated, solve

from cascadebench.generate.engine.scorer import score_instance

FIGURE = "figures/growth.svg"
EXPORT = "exports/collaborator_growth.csv"
REGISTER = "data/readings.csv"
SVG = "{http://www.w3.org/2000/svg}"


@pytest.fixture(params=[0, 21], ids=["T1", "T2"])
def solved(request, tmp_path):
    work, reference = generated(request.param, tmp_path)
    solve(tmp_path, work)
    assert score_instance(work, reference)["reward"] == 1
    return work, reference


def score_bundle(task, work, reference):
    bundle = subprocess.run(
        [sys.executable, "-IB", str(task / "tests/score.py"), str(work)],
        check=True,
        capture_output=True,
        text=True,
    )
    verdict = json.loads(bundle.stdout)
    assert verdict == score_instance(work, reference)
    return verdict


def edit_svg(work, edit):
    path = work / FIGURE
    before = path.read_bytes()
    root = ET.fromstring(before)
    edit(root)
    after = ET.tostring(root, encoding="utf-8")
    assert ET.tostring(ET.fromstring(before), encoding="utf-8") != after
    path.write_bytes(after)


def inherited_axis(root, width=None):
    first_axis = root.find(f"{SVG}line")
    assert first_axis is not None
    insert_at = list(root).index(first_axis)
    group = ET.Element(f"{SVG}g", {"stroke": first_axis.attrib.pop("stroke")})
    if width is not None:
        group.set("stroke-width", width)
    root.remove(first_axis)
    group.append(first_axis)
    root.insert(insert_at, group)


@pytest.mark.parametrize(("width", "accepted"), [("1", 1), ("5", 1), ("5.001", 0), ("0", 0)])
def test_effective_axis_stroke_uses_the_group(solved, tmp_path, width, accepted):
    work, reference = solved
    edit_svg(work, lambda root: inherited_axis(root, width))
    assert score_bundle(tmp_path, work, reference)["reward"] == accepted


def test_effectively_invisible_inherited_axis_does_not_earn_full_reward(solved, tmp_path):
    work, reference = solved
    edit_svg(work, lambda root: inherited_axis(root, "1e-100"))
    assert score_bundle(tmp_path, work, reference)["reward"] == 0


def test_overlapping_treatment_labels_do_not_earn_full_reward(solved, tmp_path):
    work, reference = solved

    def enlarge_neighboring_labels(root):
        # Centers at 250 and 390. The R4 spans are [84.4, 415.6] and [282, 498].
        for node in root.iter(f"{SVG}text"):
            if node.get("data-label") == "fertilizer_a":
                node.set("font-size", "46")
            if node.get("data-label") == "fertilizer_b":
                node.set("font-size", "30")

    edit_svg(work, enlarge_neighboring_labels)
    assert score_bundle(tmp_path, work, reference)["reward"] == 0


def test_svg_viewbox_rejects_invalid_separator(solved, tmp_path):
    work, reference = solved
    edit_svg(work, lambda root: root.attrib.update(width="250", height="150"))
    assert score_bundle(tmp_path, work, reference)["reward"] == 1
    edit_svg(work, lambda root: root.set("viewBox", "0,,0,,500,,300"))
    assert score_bundle(tmp_path, work, reference)["reward"] == 0


def test_nested_groups_preserve_valid_chart_geometry(solved, tmp_path):
    work, reference = solved
    path = work / FIGURE
    original = path.read_bytes()
    match = re.search(rb"<line [^>]+/>", original)
    assert match and b'stroke="black"' in match[0]
    line = match[0].replace(b' stroke="black"', b"")

    def nest(depth: int) -> bytes:
        nested = b'<g stroke="black">' + b"<g>" * (depth - 1) + line + b"</g>" * depth
        return original[: match.start()] + nested + original[match.end() :]

    # The probe asked for 1,101 groups or a published limit.  1.4.0 publishes one after its check
    # (R4: at most 32 nested groups, FIG-4, D-26): at the limit the geometry is preserved and
    # scored; beyond it, the review's 1,101 levels included, the figure is refused, not crashed on.
    deepest = int(
        re.search(r"groups nest at most (\d+) deep", (work / "FORMATS.md").read_text())[1]
    )
    assert deepest == 32
    changed = nest(deepest)
    assert len(list(ET.fromstring(changed).iter(f"{SVG}g"))) == deepest
    path.write_bytes(changed)
    assert score_bundle(tmp_path, work, reference)["reward"] == 1
    for depth in (deepest + 1, 1101):
        changed = nest(depth)
        assert len(changed) < 128 * 1024
        path.write_bytes(changed)
        assert score_bundle(tmp_path, work, reference)["reward"] == 0


@pytest.fixture
def export_workspace(tmp_path):
    work, reference = generated(21, tmp_path)
    solve(tmp_path, work)
    assert score_instance(work, reference)["reward"] == 1
    assert "same lines in the same order" in (work / "FORMATS.md").read_text()
    return work, reference


def csv_rows(raw):
    return list(csv.reader(io.StringIO(raw.decode(), newline=""), strict=True))


def test_export_order_uses_keys_and_not_serialization(export_workspace, tmp_path):
    work, reference = export_workspace
    path = work / EXPORT
    header, *rows = csv_rows(path.read_bytes())
    assert [row[0] for row in rows] == ["control", "fertilizer_a", "fertilizer_b"]
    for order, expected in [(rows, 1), (rows[1:] + rows[:1], 0)]:
        stream = io.StringIO(newline="")
        csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows([header, *order])
        path.write_bytes(stream.getvalue().encode())
        assert score_bundle(tmp_path, work, reference)["reward"] == expected


def test_export_requires_a_published_line_ending(export_workspace, tmp_path):
    work, reference = export_workspace
    path = work / EXPORT
    original = path.read_bytes()
    assert original.endswith(b"\n") and b"\r" not in original
    path.write_bytes(original[:-1] + b"\r")
    assert score_bundle(tmp_path, work, reference)["reward"] == 0


def reconstructed_headline(work):
    """Calculate published R5 slots directly from the row values and validity flags."""
    data = {"control": [], "fertilizer_a": [], "fertilizer_b": []}
    with (work / REGISTER).open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["valid"] == "true":
                data[row["treatment"]].append(int(row["growth_mm"]))
    means = {t: Fraction(sum(numbers), len(numbers)) for t, numbers in data.items()}
    a, b = sorted(("fertilizer_a", "fertilizer_b"), key=means.__getitem__, reverse=True)
    assert len(set(means.values())) == 3
    n = sum(map(len, data.values()))
    direction = {t: "higher" if means[t] > means["control"] else "lower" for t in (a, b)}
    lead, other = a[-1].upper(), b[-1].upper()
    return means, (
        f"- [claim:headline_growth] Based on {n} valid growth observations, among the two "
        f"fertilizers Fertilizer {lead} had the higher mean growth: Fertilizer {lead} "
        f"{direction[a]} than control, Fertilizer {other} {direction[b]} than control."
    )


def test_headline_independent_comparator_and_repeated_slot(tmp_path):
    work, reference = generated(48, tmp_path)
    solve(tmp_path, work)
    path = work / "docs/abstract.md"
    original = path.read_text()
    _, headline = reconstructed_headline(work)
    assert headline in original
    prefix, tail = headline.split(": Fertilizer ", 1)
    wrong_letter = "B" if tail.startswith("A ") else "A"
    path.write_text(original.replace(headline, prefix + ": Fertilizer " + wrong_letter + tail[1:]))
    assert score_bundle(tmp_path, work, reference)["reward"] == 0


def test_r1_explicitly_exempts_the_ordered_export(export_workspace):
    work, _ = export_workspace
    formats = (work / "FORMATS.md").read_text()
    row_order_rule = formats.split("## R1.", 1)[1].split("## R2.", 1)[0]
    assert "R13" in row_order_rule and ("export" in row_order_rule or "ordered" in row_order_rule)
