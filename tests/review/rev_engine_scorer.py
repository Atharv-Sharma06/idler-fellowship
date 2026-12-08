"""Independent reward for the record-ID form of cascade-c1d1.

Written against the generated instruction and FORMATS.md before inspecting the
verifier. Requires only the standard library. Usage: python rev_engine_scorer.py
INSTRUCTION BASELINE_WORKSPACE SUBMITTED_WORKSPACE
"""

import argparse
import csv
import io
import json
import math
import re
import stat
import statistics
import tomllib
import unicodedata
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

REGISTER = "data/readings.csv"
CONFIG = "config/analysis.toml"
TABLE = "results/growth_table.csv"
STATS = "results/growth_stats.json"
INCLUDED = "results/included_readings.csv"
REPORT = "docs/growth_report.md"
FIGURE = "figures/growth.svg"
METADATA = "metadata.json"
AFFECTED = {REGISTER, CONFIG, TABLE, STATS, INCLUDED, REPORT, FIGURE, METADATA}
GROUPS = {"control": "Control", "fertilizer_a": "Fertilizer A", "fertilizer_b": "Fertilizer B"}
MEASURES = ("mean_mm", "sd_mm", "se_mm")
ROW = "record_id session tray position treatment growth_mm valid"
USED = "record_id session treatment tray sensor_id offset_mm growth_mm"
SUMMARY = "treatment n mean_mm sd_mm se_mm difference_mm"
INTEGER = r"[+-]?[0-9]+"
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
BANNED = re.compile(
    r"(?<![A-Za-z])(?:higher|lower|more|less|greater|fewer|increases?|increased|"
    r"decreases?|decreased|above|below|significant(?:ly)?|effects?|better|worse)(?![A-Za-z])",
    re.ASCII | re.IGNORECASE,
)
SVG = "{http://www.w3.org/2000/svg}"
ATTRIBUTES = set(
    [
        "aria-label",
        "aria-labelledby",
        "data-label",
        "data-lower",
        "data-mean-mm",
        "data-role",
        "data-treatment",
        "data-upper",
        "dominant-baseline",
        "fill",
        "font-family",
        "font-size",
        "font-weight",
        "height",
        "id",
        "role",
        "stroke",
        "stroke-width",
        "text-anchor",
        "version",
        "viewBox",
        "width",
        "x",
        "x1",
        "x2",
        "y",
        "y1",
        "y2",
    ]
)


def review_selection(instruction, known_ids):
    heading, statement = re.search(
        r"\*\*Quality review (QA-[0-9]+)\*\*\s*\n([^\n]+)", instruction
    ).groups()
    names = set(re.findall(r"\x60([^\x60]+)\x60", statement))
    return heading, names & known_ids


def file_bytes(path):
    info = path.lstat()
    assert stat.S_ISREG(info.st_mode) and info.st_size <= 128 * 1024
    payload = path.read_bytes()
    assert b"\0" not in payload and not payload.startswith(b"\xef\xbb\xbf")
    payload.decode("utf-8")
    return payload


def csv_rows(text, fields=None):
    source = csv.reader(
        io.StringIO("\n".join(line.rstrip(" \t\r") for line in text.split("\n"))), strict=True
    )
    header = next(source)
    if fields is not None:
        assert header == fields.split()
    rows = []
    for cells in source:
        if not cells:
            continue
        assert len(cells) == len(header)
        rows.append(dict(zip(header, cells, strict=True)))
    return rows


def unique_json(text):
    """Decode JSON; a repeated key within an object is refused (FORMATS.md R4)."""

    def pairs(items):
        keys = [key for key, _ in items]
        assert len(keys) == len(set(keys))
        return dict(items)

    return json.loads(text, object_pairs_hook=pairs)


def integer(text):
    assert re.fullmatch(INTEGER, text)
    return int(text)


def number(text):
    assert re.fullmatch(NUMBER, text)
    return Decimal(text)


def near(value, expected, tolerance=0.0005):
    assert type(value) in (int, float, Decimal)
    assert math.isfinite(value) and abs(float(value) - expected) <= tolerance + 1e-11


def exact_json(actual, expected):
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys()
        for key, value in expected.items():
            exact_json(actual[key], value)
    elif isinstance(expected, float):
        near(actual, expected)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and actual == expected
    else:
        assert type(actual) is type(expected) and actual == expected


def index_rows(rows, field):
    result = {row[field]: row for row in rows}
    assert len(result) == len(rows)
    return result


def checked_register(text, baseline, invalid):
    initial = index_rows(csv_rows(baseline, ROW), "record_id")
    actual = index_rows(csv_rows(text, ROW), "record_id")
    assert initial.keys() == actual.keys()
    for key, row in actual.items():
        original = initial[key]
        assert row["valid"] == ("false" if key in invalid else "true")
        for field in ("session", "position"):
            assert integer(row[field]) == integer(original[field])
        assert integer(row["growth_mm"]) == integer(original["growth_mm"])
        for field in ("tray", "treatment"):
            assert row[field] == original[field]
    return initial


def summarize(included):
    groups = {}
    for treatment in GROUPS:
        values = [float(row["growth_mm"]) for row in included if row["treatment"] == treatment]
        deviation = statistics.stdev(values)
        groups[treatment] = {
            "n": len(values),
            "mean_mm": statistics.mean(values),
            "sd_mm": deviation,
            "se_mm": deviation / math.sqrt(len(values)),
        }
    contrasts = {}
    for treatment in ("fertilizer_a", "fertilizer_b"):
        difference = groups[treatment]["mean_mm"] - groups["control"]["mean_mm"]
        contrasts[treatment] = {
            "difference_mm": difference,
            "direction": "higher" if difference > 0 else "lower",
        }
    return groups, contrasts


def colour(value):
    names = {
        "black", "gray", "grey", "silver", "maroon", "red", "purple", "green", "olive", "navy",
        "blue", "teal", "brown", "orange",
    }  # fmt: skip
    return value.lower() not in {"#fff", "#ffffff"} and bool(
        re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value) or value.lower() in names
    )


def svg_dimension(value):
    return float(value.removesuffix("px"))


def check_svg(text, groups):
    assert not re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text)
    root = ET.fromstring(text)
    assert root.tag == SVG + "svg"
    assert [float(value) for value in root.attrib["viewBox"].replace(",", " ").split()] == [
        0,
        0,
        500,
        300,
    ]
    allowed = {"svg", "title", "desc", "g", "line", "text", "rect"}
    elements = {tag: [] for tag in allowed}
    for item in root.iter():
        for paint in ("fill", "stroke"):
            if paint in item.attrib:
                assert colour(item.attrib[paint])

        if item is not root:
            assert item.tag != SVG + "svg"
        assert item.tag.startswith(SVG) and item.tag.removeprefix(SVG) in allowed
        tag = item.tag.removeprefix(SVG)
        assert set(item.keys()) <= ATTRIBUTES
        assert tag in ("svg", "g") or not len(item)
        for attribute in ("width", "height", "font-size"):
            if attribute in item.attrib:
                assert (
                    math.isfinite(svg_dimension(item.attrib[attribute]))
                    and svg_dimension(item.attrib[attribute]) > 0
                )
        elements[tag].append(item)

    assert len(elements["title"]) == 1
    assert elements["title"][0].text == "Mean plant growth by treatment (error bars: sample sd)"

    def geometry(item, **expected):
        for key, target in expected.items():
            near(float(item.attrib[key]), target, 0.05)

    axes = [line for line in elements["line"] if line.attrib.get("data-role") != "errorbar"]
    assert len(axes) == 2
    vertical, horizontal = sorted(axes, key=lambda line: float(line.attrib["y1"]))
    geometry(vertical, x1=60, y1=35, x2=60, y2=240)
    geometry(horizontal, x1=60, y1=240, x2=445, y2=240)
    for line in elements["line"]:
        assert colour(line.attrib["stroke"])
        assert 0 < svg_dimension(line.attrib.get("stroke-width", "1")) <= 5
    assert len(elements["rect"]) == 3 and len(elements["line"]) == 5
    assert len(elements["text"]) == 10
    labels = index_rows(
        [
            dict(item.attrib, label=item.text)
            for item in elements["text"]
            if "data-label" in item.attrib
        ],
        "data-label",
    )
    assert labels.keys() == GROUPS.keys()
    for treatment, x in zip(GROUPS, (80, 220, 360), strict=True):
        mean, sd = groups[treatment]["mean_mm"], groups[treatment]["sd_mm"]
        (bar,) = [
            item for item in elements["rect"] if item.attrib.get("data-treatment") == treatment
        ]
        (line,) = [
            item
            for item in elements["line"]
            if item.attrib.get("data-role") == "errorbar"
            and item.attrib.get("data-treatment") == treatment
        ]
        assert colour(bar.attrib.get("fill", "black"))
        near(float(bar.attrib["data-mean-mm"]), mean)
        geometry(bar, x=x, width=60, y=240 - 2 * mean, height=2 * mean)
        near(float(line.attrib["data-lower"]), mean - sd)
        near(float(line.attrib["data-upper"]), mean + sd)
        geometry(line, x1=x + 30, x2=x + 30, y1=240 - 2 * (mean + sd), y2=240 - 2 * (mean - sd))
        label = labels[treatment]
        assert label["label"] == GROUPS[treatment] and label["text-anchor"] == "middle"
        assert abs(float(label["x"]) - (x + 30)) <= 5 and 249 <= float(label["y"]) <= 290
    plain = index_rows(
        [
            dict(item.attrib, label=item.text)
            for item in elements["text"]
            if "data-label" not in item.attrib
        ],
        "label",
    )
    axis = plain.pop("Mean growth (mm)")
    assert 0 <= float(axis["x"]) <= 60 and 0 <= float(axis["y"]) <= 35
    assert set(plain) == {str(tick) for tick in range(0, 101, 20)}
    for tick, label in plain.items():
        assert 0 <= float(label["x"]) <= 60 and abs(float(label["y"]) - (240 - 2 * int(tick))) <= 7


def check_report(text, groups, contrasts, valid, excluded):
    count = r"([0-9]+)"
    decimal = f"({NUMBER})"
    claims = {
        "growth_n": (rf"Valid growth observations: {count}\.", (valid,)),
        "growth_excluded": (rf"Excluded readings: {count}\.", (excluded,)),
    }
    for key, treatment in zip(("growth_control", "growth_a", "growth_b"), GROUPS, strict=True):
        summary = groups[treatment]
        pattern = rf"{GROUPS[treatment]}: mean {decimal} mm \(n={count}\)"
        values = (summary["mean_mm"], summary["n"])
        if treatment in contrasts:
            pattern += rf", difference {decimal} mm, (higher|lower) than control"
            values += (contrasts[treatment]["difference_mm"], contrasts[treatment]["direction"])
        claims[key] = (pattern + r"\.", values)
    fence = None
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip(" \t")
        match = re.fullmatch(r"- \[claim:([a-z0-9_]+)\] (.*)", line)
        if match:
            pattern, values = claims.pop(match[1])
            parsed = re.fullmatch(pattern.replace(" ", r"[ \t]+"), match[2])
            assert parsed is not None
            for actual, expected in zip(parsed.groups(), values, strict=True):
                if isinstance(expected, int):
                    assert int(actual) == expected
                elif isinstance(expected, float):
                    near(number(actual), expected)
                else:
                    assert actual == expected
            continue
        marker = re.match(r" {0,3}(\x60{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and line.strip(" ") == token:
                fence = None
            continue
        if fence or not line.strip(" \t") or re.match(r"#{1,6}(?: |$)", line):
            continue
        assert not BANNED.search(line)
        assert not any(
            unicodedata.category(char)[0] == "N"
            or (char != "\t" and unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"})
            for char in line
        )
    assert not claims


def check(instruction, baseline, workspace):
    def read(name):
        return file_bytes(workspace / name).decode()

    def original(name):
        return file_bytes(baseline / name).decode()

    review_id, invalid = review_selection(
        instruction, {row["record_id"] for row in csv_rows(original(REGISTER), ROW)}
    )
    for path in baseline.rglob("*"):
        if path.is_file():
            relative = path.relative_to(baseline)
            candidate = file_bytes(workspace / relative)
            if not invalid or relative.as_posix() not in AFFECTED:
                assert candidate == file_bytes(path)
    if not invalid:
        return

    register = checked_register(read(REGISTER), original(REGISTER), invalid)
    config = tomllib.loads(read(CONFIG))
    exclusions = config["growth"]["exclude_records"]
    assert isinstance(exclusions, list)
    assert exclusions == [] or (len(exclusions) == len(invalid) and set(exclusions) == invalid)
    config["growth"]["exclude_records"] = []
    exact_json(config, {"growth": {"ddof": 1, "exclude_records": [], "exclude_sessions": []}})

    tray_map = {
        (session, row["tray"]): row["sensor_id"]
        for row in csv_rows(original("data/tray_map.csv"))
        for session in range(integer(row["from_session"]), integer(row["to_session"]) + 1)
    }
    offsets = {
        (integer(row["session"]), row["sensor_id"]): integer(row["offset_mm"])
        for row in csv_rows(original("data/sensor_log.csv"))
    }
    included = {}
    for key, row in register.items():
        if key in invalid:
            continue
        session = integer(row["session"])
        sensor = tray_map[session, row["tray"]]
        included[key] = dict(row, sensor_id=sensor, offset_mm=offsets[session, sensor])
    actual = index_rows(csv_rows(read(INCLUDED), USED), "record_id")
    assert actual.keys() == included.keys()
    for key, row in actual.items():
        reference = included[key]
        assert integer(row["session"]) == integer(reference["session"])
        assert integer(row["offset_mm"]) == reference["offset_mm"]
        assert integer(row["growth_mm"]) == integer(str(reference["growth_mm"]))
        for field in ("treatment", "tray", "sensor_id"):
            assert row[field] == reference[field]

    groups, contrasts = summarize(included.values())
    exact_json(unique_json(read(STATS)), {"groups": groups, "contrasts": contrasts, "ddof": 1})
    table = index_rows(csv_rows(read(TABLE), SUMMARY), "treatment")
    assert table.keys() == groups.keys()
    for treatment, row in table.items():
        reference = groups[treatment]
        assert integer(row["n"]) == reference["n"]
        for field in MEASURES:
            near(number(row[field]), reference[field])
        near(number(row["difference_mm"]), contrasts.get(treatment, {}).get("difference_mm", 0.0))
    metadata = json.loads(original(METADATA))
    metadata.update(included_n=len(included), excluded_ids=sorted(invalid), review_id=review_id)
    exact_json(unique_json(read(METADATA)), metadata)
    check_report(read(REPORT), groups, contrasts, len(included), len(invalid))
    check_svg(read(FIGURE), groups)


def reward(instruction, baseline, workspace):
    """Return the binary reward implied by the published rules."""
    try:
        check(instruction, baseline, workspace)
    except (
        AssertionError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        StopIteration,
        RecursionError,
        OSError,
        ET.ParseError,
        csv.Error,
        ArithmeticError,
    ):
        return 0
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("instruction", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    print(reward(args.instruction.read_text(encoding="utf-8"), args.baseline, args.workspace))
