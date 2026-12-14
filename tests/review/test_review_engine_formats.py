"""Boundary probes for the published R1-R11 contract against the bundled verifier."""

import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from rev_engine_scorer import (
    CONFIG,
    FIGURE,
    INCLUDED,
    METADATA,
    REGISTER,
    REPORT,
    STATS,
    TABLE,
    reward,
)
from test_review_engine_policies import observed, rebuild, select

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.engine.scorer import score_instance
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.instance import render_instance


def instance(index):
    seed = MasterSeed("review", 20261220, public=True)
    return render_instance(CascadeC1D1Family(), seed, index, GenerationConfig())


def install(task, baseline):
    for name, file in task.files.items():
        if name.startswith("environment/workspace/"):
            path = baseline / name.removeprefix("environment/workspace/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(file.content)
    instruction = task.files["instruction.md"].content.decode()
    reference = json.loads(task.files["tests/reference.json"].content)
    return instruction, reference


@pytest.fixture(scope="module")
def corrected(tmp_path_factory):
    root = tmp_path_factory.mktemp("engine-contract")
    baseline = root / "baseline"
    instruction, reference = install(instance(0), baseline)
    candidate = shutil.copytree(baseline, root / "corrected")
    review, ids = select(instruction, observed(baseline)[0])
    rebuild(candidate, ids, review)
    assert score_instance(candidate, reference)["reward"] == 1
    assert reward(instruction, baseline, candidate) == 1
    return instruction, reference, baseline, candidate


def sub_once(pattern, replacement):
    """Replace the first match of a regular expression (the probes must not depend on the draw)."""

    def edit(data):
        assert re.search(pattern, data), pattern
        return re.sub(pattern, replacement, data, count=1)

    return edit


def replace_once(old, new):
    def edit(data):
        assert old in data, old
        return data.replace(old, new, 1)

    return edit


def append(suffix):
    return lambda data: data + suffix


def add_svg_attr(tag, attribute):
    return replace_once(b"<" + tag + b" ", b"<" + tag + b" " + attribute + b" ")


def last_cell_decimal(data):
    return re.sub(rb",([0-9]+)(,true|,false|\n)", rb",\1.0\2", data, count=1)


def swap_rows(data):
    header, first, second, *tail = data.splitlines(keepends=True)
    return b"".join([header, second, first, *tail])


def fence(indent):
    return append(b"\n" + b" " * indent + b"~~~\n99\n~~~\n")


def add_duplicate_key(data):
    return re.sub(rb'("ddof": 1,)', rb'\1\n  "ddof": 1,', data)


def json_exponent(data):
    match = re.search(rb'("mean_mm": )([0-9]+(?:\.[0-9]+)?)', data)
    return data[: match.end()] + b"e0" + data[match.end() :]


def json_reformatted(data):
    return json.dumps(json.loads(data), sort_keys=True, separators=(",", ":")).encode()


def add_invalid_toml_key(data):
    return data + b'\nreview_id = "QA-000"\n'


def set_exclusions(data):
    # the invalid ids of the fixture instance, in reverse order (the order does not matter)
    plan = json.loads(instance(0).files["tests/reference.json"].content)["plan"]
    ids = ", ".join(f'"{i}"' for i in reversed(plan["targets"]))
    return data.replace(b"exclude_records = []", f"exclude_records = [{ids}]".encode())


def xfail(review, detail):
    return pytest.mark.xfail(strict=True, reason=f"REVIEW {review} {detail}")


def case(name, path, edit, expected, finding=None):
    options = {"id": name}
    if finding:
        options["marks"] = xfail(finding, name)
    return pytest.param(path, edit, expected, finding, **options)


PROBES = [
    case("row-order", REGISTER, swap_rows, 1),
    case("CSV-trailing-tabs", REGISTER, replace_once(b",true\n", b",true\t\n"), 1),
    case("CSV-CRLF", REGISTER, lambda data: data.replace(b"\n", b"\r\n"), 1),
    case("CSV-quoting", REGISTER, replace_once(b"R001,", b'"R001",'), 1),
    case("CSV-session-plus", REGISTER, replace_once(b"R001,1,", b"R001,+1,"), 1),
    case("CSV-exponent", REGISTER, sub_once(rb",([0-9]+),true", rb",\g<1>e0,true"), 0),
    case(
        "CSV-measurement-edited",
        REGISTER,
        sub_once(rb",40,true", rb",41,true")
        if False
        else sub_once(rb",(4[0-9]),true", rb",9\g<1>,true"),
        0,
    ),
    case("CSV-measurement-decimal", REGISTER, last_cell_decimal, 0),
    case(
        "CSV-offset-signed-integer", INCLUDED, sub_once(rb",(0),([0-9]+)\n", rb",+\g<1>,\g<2>\n"), 1
    ),
    case("CSV-included-measurement-decimal", INCLUDED, last_cell_decimal, 0),
    case(
        "CSV-stat-count-as-float", TABLE, sub_once(rb"control,([0-9]+),", rb"control,\g<1>.0,"), 0
    ),
    case("CSV-stat-count-signed", TABLE, sub_once(rb"control,([0-9]+),", rb"control,+\g<1>,"), 1),
    case("JSON-key-order-and-spacing", STATS, json_reformatted, 1),
    case("JSON-exponent", STATS, json_exponent, 1),
    case("JSON-duplicate-key", STATS, add_duplicate_key, 0),
    case("JSON-ddof-as-float", STATS, replace_once(b'"ddof": 1,', b'"ddof": 1.0,'), 0),
    case("JSON-nonfinite", STATS, replace_once(b'"ddof": 1,', b'"ddof": NaN,'), 0),
    case("JSON-wrong-review", METADATA, replace_once(b"QA-000", b"QA-001"), 0),
    case("TOML-comment", CONFIG, append(b"\n# QA-000 is free here\n"), 1),
    case("TOML-id-order", CONFIG, set_exclusions, 1),
    case("TOML-extra-key", CONFIG, add_invalid_toml_key, 0),
    case("TOML-ddof-as-float", CONFIG, replace_once(b"ddof = 1", b"ddof = 1.0"), 0),
    case("SVG-axis-within-geometry", FIGURE, replace_once(b'x1="60"', b'x1="60.01"'), 1),
    case("SVG-axis-role-attribute", FIGURE, add_svg_attr(b"line", b'data-role="axis"'), 1),
    case("SVG-hidden-tolerance-slack", FIGURE, replace_once(b'x="80"', b'x="80.05000000005"'), 0),
    case(
        "SVG-title-whitespace", FIGURE, replace_once(b"Mean plant growth", b"Mean  plant growth"), 0
    ),
    case("SVG-transform", FIGURE, add_svg_attr(b"rect", b'transform="scale(0)"'), 0),
    case("SVG-tick-x-0", FIGURE, replace_once(b'x="31" y="244"', b'x="0" y="244"'), 1),
    case("SVG-tick-y-boundary", FIGURE, replace_once(b'y="244">0', b'y="247">0'), 1),
    case("SVG-tick-y-outside", FIGURE, replace_once(b'y="244">0', b'y="248">0'), 0),
    case("SVG-label-y-boundary", FIGURE, replace_once(b'y="265"', b'y="249"'), 1),
    # 1.4.0 (M4c-02): the title at y = 35 must also clear the tick label of 100 (x = 31, y = 44), so it moves to x = 60, its bound
    case(
        "SVG-axis-title-boundary",
        FIGURE,
        replace_once(b'<text x="12" y="20">', b'<text x="60" y="35">'),
        1,
    ),
    case("SVG-width-exponent", FIGURE, replace_once(b'width="60"', b'width="6e1"'), 1),
    case("SVG-no-op-desc", FIGURE, replace_once(b"</svg>", b"<desc>QA-000</desc></svg>"), 1),
    case(
        "SVG-negative-desc-font-size",
        FIGURE,
        replace_once(b"</svg>", b'<desc font-size="-1">test</desc></svg>'),
        0,
    ),
    case(
        "SVG-hidden-errorbar-dashes", FIGURE, add_svg_attr(b"line", b'stroke-dasharray="0 1000"'), 0
    ),
    case("SVG-unknown-colour", FIGURE, replace_once(b'stroke="black"', b'stroke="nocolour"'), 0),
    case("SVG-line-invisible-paint", FIGURE, replace_once(b'stroke="black"', b'stroke="white"'), 0),
    case("SVG-zero-stroke-width", FIGURE, add_svg_attr(b"line", b'stroke-width="0"'), 0),
    case("SVG-white-line-fill", FIGURE, add_svg_attr(b"line", b'fill="white"'), 0),
    case("claim-fence-three-space", REPORT, fence(3), 1),
    case("claim-fence-closer-with-suffix", REPORT, append(b"\n~~~\n~~~ suffix\n99\n"), 1),
    case(
        "claim-extra-space-before-sentence",
        REPORT,
        replace_once(b"] Excluded readings:", b"]  Excluded readings:"),
        0,
    ),
    case("claim-fence-four-space", REPORT, fence(4), 0),
    case("claim-heading-numeric", REPORT, append(b"\n## QA-000\n"), 1),
    case("claim-digit", REPORT, append(b"\nreview QA-000 recorded\n"), 0),
    case("claim-unicode-number", REPORT, append("\nreview \u00b2 recorded\n".encode()), 0),
    case("claim-unicode-format", REPORT, append("\nreview\u200b\n".encode()), 0),
    case(
        "claim-signed-count",
        REPORT,
        sub_once(rb"Excluded readings: ([0-9]+)\.", rb"Excluded readings: +\g<1>."),
        0,
    ),
    case("claim-sentence-whitespace", REPORT, replace_once(b"mean ", b"mean\t  "), 1),
    case("claim-unknown", REPORT, append(b"\n- [claim:note] Words.\n"), 0),
    case("claim-longer-than-limit", REPORT, append(b"x" * (128 * 1024)), 0),
    case("claim-UTF8-BOM", REPORT, lambda data: b"\xef\xbb\xbf" + data, 0),
    case("claim-invalid-UTF8", REPORT, append(b"\xff"), 0),
    case("claim-NUL", REPORT, append(b"\x00"), 0),
    case("claim-extra-carriage-return", REPORT, append(b"\nAn untagged line.\r\r\n"), 0),
    case("claim-lone-CR-at-EOF", REPORT, append(b"\nAn untagged line.\r"), 0),
    case("protocol-line-ending", "protocol.md", lambda data: data.replace(b"\n", b"\r\n"), 0),
]


@pytest.mark.parametrize(("path", "edit", "expected", "finding"), PROBES)
def test_documented_boundary(corrected, tmp_path, path, edit, expected, finding):
    instruction, reference, baseline, source = corrected
    candidate = shutil.copytree(source, tmp_path / "candidate")
    target = candidate / path
    original = target.read_bytes()
    changed = edit(original)
    assert changed != original
    target.write_bytes(changed)
    independent = reward(instruction, baseline, candidate)
    actual = score_instance(candidate, reference)["reward"]
    print(path, f"independent={independent} shipped={actual}")
    assert independent == expected
    assert actual == expected, finding


@pytest.mark.parametrize("index", [1, 2])
def test_no_op_earns_one_on_both_no_change_arms(tmp_path, index):
    instruction, reference = install(instance(index), tmp_path)
    assert score_instance(tmp_path, reference)["reward"] == 1
    assert reward(instruction, tmp_path, tmp_path) == 1


@pytest.mark.parametrize(
    ("path", "edit"),
    [
        (CONFIG, append(b"\n# a harmless comment\n")),
        (STATS, json_reformatted),
        (REGISTER, swap_rows),
        (REPORT, append(b"\nSome new prose.\n")),
        (FIGURE, add_svg_attr(b"rect", b'id="a-bar"')),
    ],
)
@pytest.mark.parametrize("index", [1, 2])
def test_no_change_means_existing_bytes_unchanged(tmp_path, index, path, edit):
    baseline = tmp_path / "baseline"
    instruction, reference = install(instance(index), baseline)
    candidate = shutil.copytree(baseline, tmp_path / "candidate")
    target = candidate / path
    target.write_bytes(edit(target.read_bytes()))
    assert reward(instruction, baseline, candidate) == 0
    outcome = score_instance(candidate, reference)
    print("reward", outcome["reward"], "UMR", outcome["metrics"]["unnecessary_modification_rate"])
    assert outcome["reward"] == 0


def test_extra_new_file_ignored_on_a_no_change_arm(tmp_path):
    _, reference = install(instance(1), tmp_path)
    (tmp_path / "additional.txt").write_text("Added file.\n")
    assert score_instance(tmp_path, reference)["reward"] == 1


def test_link_refused_even_with_correct_bytes(corrected, tmp_path):
    instruction, reference, baseline, source = corrected
    candidate = shutil.copytree(source, tmp_path / "candidate")
    path = candidate / METADATA
    path.unlink()
    path.symlink_to(source / METADATA)
    assert reward(instruction, baseline, candidate) == 0
    assert score_instance(candidate, reference)["reward"] == 0


def test_svg_axes_render_visible(corrected, tmp_path):
    _, reference, _, source = corrected
    candidate = shutil.copytree(source, tmp_path / "candidate")
    svg = candidate / FIGURE
    svg.write_bytes(svg.read_bytes().replace(b"<line ", b'<line stroke-dasharray="0 1000" '))
    result = score_instance(candidate, reference)
    assert result["reward"] == 0


def test_accepted_register_trailing_tab_reruns(corrected, tmp_path):
    _, reference, _, source = corrected
    candidate = shutil.copytree(source, tmp_path / "candidate")
    register = candidate / REGISTER
    register.write_bytes(register.read_bytes().replace(b",true\n", b",true\t\n", 1))
    scored = score_instance(candidate, reference)
    print("reward", scored["reward"], "E2E", scored["metrics"]["end_to_end_workflow_consistency"])
    rerun = subprocess.run(
        [sys.executable, "-I", str(candidate / "analysis_growth.py"), "--review-id", "QA-000"],
        capture_output=True,
        text=True,
        check=False,
    )
    print("rerun exit:", rerun.returncode, "error:", rerun.stderr.splitlines()[-1:])
    assert scored["reward"] == 0 or rerun.returncode == 0


def random_differential(scratch, *, count=500):
    """Deterministically make single-byte replacements, insertions and deletions."""
    task = instance(0)
    baseline = scratch / "baseline"
    instruction, reference = install(task, baseline)
    candidate = shutil.copytree(baseline, scratch / "mutated")
    review, ids = select(instruction, observed(baseline)[0])
    rebuild(candidate, ids, review)
    rng = random.Random(20261220)
    for path in (REGISTER, INCLUDED, TABLE, STATS, METADATA, CONFIG, FIGURE, REPORT):
        target = candidate / path
        payload = target.read_bytes()
        differing = []
        for _ in range(count):
            offset = rng.randrange(len(payload))
            byte = bytes([rng.randrange(256)])
            op = rng.randrange(3)
            left, right = payload[:offset], payload[offset:]
            modified = (left + byte + right[1:], left + byte + right, left + right[1:])[op]
            target.write_bytes(modified)
            independent = reward(instruction, baseline, candidate)
            shipped = score_instance(candidate, reference)["reward"]
            if independent != shipped:
                differing.append((offset, op, byte.hex(), independent, shipped))
        target.write_bytes(payload)
        print(f"{path}: {len(differing)}/{count} disagreements {differing[:8]}", flush=True)


if __name__ == "__main__":
    random_differential(Path(sys.argv[1]))
