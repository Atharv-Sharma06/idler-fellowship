"""Independent binary scorer for generated T1/T2 workspaces.

Given the visible instruction and baseline, rebuild the expected scientific facts
without using the verifier, its reference, or the workspace's executable code.
The T2 export retains its treatment-row order under the specific rule in R13.
"""

from __future__ import annotations

import csv
import math
import re
import stat
import tomllib
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import rev_engine_scorer as m1

EXPORT = "exports/collaborator_growth.csv"
METHODS = "docs/methods_note.md"
README = "README.md"
CLAIM = re.compile(r"- \[claim:([a-z0-9_]+)\] ([^ \t].*)")
KEY_LINE = re.compile(r"([a-z_]+):[ \t]+(.+)")
KEYS = {"n_valid", *(f"mean_{t}_mm" for t in m1.GROUPS)}
FIGURE_TITLE = "Mean plant growth by treatment (error bars: sample sd)"
NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
ARITHMETIC_SLOTS = {
    "n": r"[0-9]+",
    "k": r"[0-9]+",
    "mean": m1.NUMBER,
    "diff": m1.NUMBER,
    "sd": m1.NUMBER,
    "rate": m1.NUMBER,
    "dir": "higher|lower",
    "dir_L": "higher|lower",
    "dir_O": "higher|lower",
    "L": "A|B",
    "O": "A|B",
}


def read(root, path, large=()):
    target = root / path
    assert all(
        stat.S_ISDIR(p.lstat().st_mode)
        for p in (root, *target.parents)
        if p == root or p.is_relative_to(root)
    ), path
    info = target.lstat()
    assert stat.S_ISREG(info.st_mode), path
    assert info.st_size <= (512 if path in large else 128) * 1024, path
    data = target.read_bytes()
    assert b"\0" not in data and not data.startswith(b"\xef\xbb\xbf"), path
    data.decode("utf-8")
    return data


def table(text, fields=None):
    rows = (line.rstrip(" \r\t") for line in text.split("\n"))
    contents = [r for r in csv.reader(rows, strict=True) if r]
    header, *body = contents
    assert body and (fields is None or header == fields.split())
    assert all(len(r) == len(header) and all(r) for r in body)
    return [dict(zip(header, r, strict=True)) for r in body]


def review(instruction, register, sensors):
    match = re.search(r"\*\*Quality review (QA-[0-9]+)\*\*\s*\n([^\n]+)", instruction)
    review_id, statement = match.groups()
    names = set(re.findall(r"\x60(R[0-9]+)\x60", statement))
    if names:
        return review_id, names & register.keys()
    sensor = re.search(r"sensor \x60(S[0-9]+)\x60", statement)
    if not sensor:
        return review_id, set()
    bounds = re.search(r"sessions ([0-9]+) to ([0-9]+) inclusive", statement)
    start, end = map(int, bounds.groups())
    return review_id, {
        rid
        for rid, row in register.items()
        if start <= m1.integer(row["session"]) <= end
        and sensors[row["tray"], m1.integer(row["session"])] == sensor[1]
    }


def evidence(baseline, instruction):
    def original(p):
        return (baseline / p).read_text(encoding="utf-8")

    formats = original("FORMATS.md")
    sensors = {
        (r["tray"], s): r["sensor_id"]
        for r in table(original("data/tray_map.csv"))
        for s in range(m1.integer(r["from_session"]), m1.integer(r["to_session"]) + 1)
    }
    register = m1.index_rows(table(original(m1.REGISTER)), "record_id")
    review_id, invalid = review(instruction, register, sensors)
    return formats, sensors, register, review_id, invalid


def near(value, expected, delta=0.0005):
    assert type(value) in (int, float, Decimal)
    assert math.isfinite(value) and abs(float(value) - expected) <= delta + 1e-12


def json_values(actual, expected):
    if type(expected) is dict:
        assert type(actual) is dict and actual.keys() == expected.keys()
        for key, value in expected.items():
            json_values(actual[key], value)
    elif type(expected) is float:
        assert type(actual) in (int, float)
        near(actual, expected)
    elif type(expected) is list:
        assert type(actual) is list and len(actual) == len(expected)
        for value, wanted in zip(actual, expected, strict=True):
            json_values(value, wanted)
    else:
        assert type(actual) is type(expected) and actual == expected


def stats(register, invalid):
    return m1.summarize([row for row in register.values() if row["record_id"] not in invalid])


def claims(groups, contrasts):
    n = sum(row["n"] for row in groups.values())
    lead, other = sorted(contrasts, key=lambda t: groups[t]["mean_mm"], reverse=True)
    slots = {
        "growth_n": {"n": n},
        "summary_growth_n": {"n": n},
        "methods_n": {"n": n},
        "headline_growth": {
            "n": n,
            "L": lead[-1].upper(),
            "O": other[-1].upper(),
            "dir_L": contrasts[lead]["direction"],
            "dir_O": contrasts[other]["direction"],
        },
    }
    for t, key in zip(groups, ("control", "a", "b"), strict=True):
        item = slots[f"growth_{key}"] = {"n": groups[t]["n"], "mean": groups[t]["mean_mm"]}
        if key != "control":
            item.update(diff=contrasts[t]["difference_mm"], dir=contrasts[t]["direction"])
            slots[f"summary_growth_{key}"] = {"dir": contrasts[t]["direction"]}
            slots[f"methods_sd_{key}"] = {"sd": groups[t]["sd_mm"]}
    return slots


def claim_templates(formats):
    result = defaultdict(dict)
    for name, path, template in re.findall(
        r"^\| \x60([^\x60]+)\x60 \| \x60([^\x60]+)\x60 \| \x60([^\x60]+)\x60 \|$", formats, re.M
    ):
        if path.startswith("docs/"):
            result[path][name] = template
    return result


def numbered_lines(text, match):
    return {i: m[1] for i, line in enumerate(text.split("\n")) if (m := match(line))}


def claim_file(text, initial, templates, facts, *, strict_structure=False):
    assert "\r" not in text.replace("\r\n", "\n")
    text, initial = (s.replace("\r\n", "\n") for s in (text, initial))
    if strict_structure:
        new_lines = numbered_lines(text, CLAIM.fullmatch)
        assert new_lines == numbered_lines(initial, CLAIM.fullmatch)
        assert [s for i, s in enumerate(text.split("\n")) if i not in new_lines] == [
            s for i, s in enumerate(initial.split("\n")) if i not in new_lines
        ]
    old_claims = {m[1]: m[2] for s in initial.split("\n") if (m := CLAIM.fullmatch(s))}
    seen = set()
    fence = None
    for raw in text.split("\n"):
        line = raw.rstrip(" \t")
        if claim := CLAIM.fullmatch(line):
            ident, sentence = claim.groups()
            assert ident not in seen and ident in templates
            seen.add(ident)
            sentence = re.sub(r"[ \t]+", " ", sentence)
            if ident not in facts:
                assert sentence == old_claims[ident]
                continue
            template = templates[ident]
            tokens = re.split(r"\{([a-zA-Z_]+)\}", template)
            pattern = "".join(
                re.escape(t) if i % 2 == 0 else f"({ARITHMETIC_SLOTS[t]})"
                for i, t in enumerate(tokens)
            )
            got = re.fullmatch(pattern, sentence)
            assert got
            for field, value in zip(tokens[1::2], got.groups(), strict=True):
                expected = facts[ident][field]
                if type(expected) is float:
                    near(m1.number(value), expected)
                elif type(expected) is int:
                    assert int(value) == expected
                else:
                    assert value == expected
            continue
        fence_token = re.match(r" {0,3}(\x60{3,}|~{3,})", line)
        if fence is not None:
            if (
                fence_token
                and fence_token[1][0] == fence[0]
                and len(fence_token[1]) >= len(fence)
                and line.lstrip(" ") == fence_token[1]
            ):
                fence = None
            continue
        if fence_token:
            fence = fence_token[1]
            continue
        if not line or re.match(r"#{1,6}(?: |$)", line):
            continue
        assert not m1.BANNED.search(line)
        assert not any(
            unicodedata.category(c).startswith("N")
            or (c != "\t" and unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"})
            for c in line
        )
    assert seen == templates.keys()


def readme_file(text, initial, groups):
    assert "\r" not in text.replace("\r\n", "\n")
    text, initial = (s.replace("\r\n", "\n") for s in (text, initial))

    def parse(line):
        found = KEY_LINE.fullmatch(line)
        return found if found and found[1] in KEYS else None

    new_lines = numbered_lines(text, parse)
    assert new_lines == numbered_lines(initial, parse)
    for i, (now, before) in enumerate(zip(text.split("\n"), initial.split("\n"), strict=True)):
        if i not in new_lines:
            assert now == before
            continue
        key, value = parse(now).groups()
        value = value.rstrip(" \t")
        if key == "n_valid":
            assert m1.integer(value) == sum(r["n"] for r in groups.values())
        else:
            near(m1.number(value), groups[key.removeprefix("mean_").removesuffix("_mm")]["mean_mm"])


def figure(text, groups):
    assert not re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I)
    root = ET.fromstring(text)
    parents = {child: parent for parent in root.iter() for child in parent}
    coordinates = {"x", "y", "x1", "y1", "x2", "y2", "data-mean-mm", "data-lower", "data-upper"}
    for value in root.attrib["viewBox"].replace(",", " ").split():
        assert NUMERIC.fullmatch(value)
    for elt in root.iter():
        for name in coordinates & elt.attrib.keys():
            assert NUMERIC.fullmatch(elt.attrib[name].strip())
        for name in {"width", "height", "font-size", "stroke-width"} & elt.attrib.keys():
            value = elt.attrib[name].strip()
            assert NUMERIC.fullmatch(value) and math.isfinite(float(value)) and float(value) > 0
            if name == "stroke-width":
                assert float(value) <= 5
        if "data-role" in elt.attrib:
            assert elt.tag == m1.SVG + "line" and elt.attrib["data-role"] in {"axis", "errorbar"}
    for line in root.iter(m1.SVG + "line"):
        # SVG stroke is inherited. R4 publishes visible paint and permits groups.
        if "stroke" not in line.attrib:
            ancestor = parents.get(line)
            while ancestor is not None and "stroke" not in ancestor.attrib:
                ancestor = parents.get(ancestor)
            if ancestor is not None:
                line.attrib["stroke"] = ancestor.attrib["stroke"]
    m1.check_svg(ET.tostring(root, encoding="unicode"), groups)


def check(instruction: str, baseline: Path, candidate: Path):
    formats, sensors, register, review_id, invalid = evidence(baseline, instruction)
    large = {p for p in (m1.REGISTER, m1.INCLUDED) if f"`{p}` may be up to 512 KiB" in formats}
    templates = claim_templates(formats)
    readme = (baseline / README).read_text()
    has_readme = bool(KEYS & {line.partition(":")[0] for line in readme.splitlines()})
    affected = m1.AFFECTED | (set(templates) - {"docs/survival_report.md"}) | {EXPORT}
    if has_readme:
        affected.add(README)
    for path in baseline.rglob("*"):
        rel = path.relative_to(baseline).as_posix()
        if path.is_file() and not rel.startswith("cache/"):
            changed = read(candidate, rel, large)
            if not invalid or rel not in affected:
                assert changed == read(baseline, rel, large), rel
    if not invalid:
        return

    def text(path):
        return read(candidate, path, large).decode()

    observed = m1.index_rows(table(text(m1.REGISTER)), "record_id")
    int_columns = {"session", "position", "growth_mm"}
    assert observed.keys() == register.keys()
    for rid, row in observed.items():
        old = register[rid]
        assert row.keys() == old.keys()
        assert row["valid"] == ("false" if rid in invalid else "true")
        for key, value in row.items():
            if key in int_columns:
                assert m1.integer(value) == m1.integer(old[key])
            elif key != "valid":
                assert value == old[key]
    ordered = table(text(m1.REGISTER))
    assert list(ordered[0]) == list(next(iter(register.values())))
    config = tomllib.loads(text(m1.CONFIG))
    selected = config["growth"]["exclude_records"]
    assert type(selected) is list
    assert not selected or (len(selected) == len(invalid) and set(selected) == invalid)
    config["growth"]["exclude_records"] = []
    json_values(config, tomllib.loads((baseline / m1.CONFIG).read_text()))

    offsets = {
        (m1.integer(r["session"]), r["sensor_id"]): m1.integer(r["offset_mm"])
        for r in table((baseline / "data/sensor_log.csv").read_text())
    }
    included = m1.index_rows(table(text(m1.INCLUDED), m1.USED), "record_id")
    assert included.keys() == register.keys() - invalid
    for rid, row in included.items():
        original = register[rid]
        for key in ("session", "growth_mm"):
            assert m1.integer(row[key]) == m1.integer(original[key])
        for key in ("treatment", "tray"):
            assert row[key] == original[key]
        session = m1.integer(row["session"])
        assert row["sensor_id"] == sensors[row["tray"], session]
        assert m1.integer(row["offset_mm"]) == offsets[session, row["sensor_id"]]

    groups, contrasts = stats(register, invalid)
    json_values(
        m1.unique_json(text(m1.STATS)), {"groups": groups, "contrasts": contrasts, "ddof": 1}
    )
    for path, columns in ((m1.TABLE, m1.SUMMARY), (EXPORT, "treatment n mean_mm sd_mm")):
        if not (baseline / path).is_file():
            continue
        rows = m1.index_rows(table(text(path), columns), "treatment")
        assert rows.keys() == groups.keys()
        if path == EXPORT:
            before = table((baseline / path).read_text(), columns)
            assert list(rows) == [r["treatment"] for r in before], path
        for t, row in rows.items():
            assert m1.integer(row["n"]) == groups[t]["n"]
            for field in set(row) - {"n", "treatment"}:
                expected = (
                    contrasts.get(t, {}).get(field, 0.0)
                    if field == "difference_mm"
                    else groups[t][field]
                )
                near(m1.number(row[field]), expected)
    old_meta = m1.unique_json((baseline / m1.METADATA).read_text())
    old_meta.update(review_id=review_id, included_n=len(included), excluded_ids=sorted(invalid))
    json_values(m1.unique_json(text(m1.METADATA)), old_meta)
    facts = claims(groups, contrasts)
    facts["growth_excluded"] = {"k": len(invalid)}
    for path, grammar in templates.items():
        if path != "docs/survival_report.md":
            claim_file(
                text(path),
                (baseline / path).read_text(),
                grammar,
                facts,
                strict_structure=path == METHODS,
            )
    if has_readme:
        readme_file(text(README), readme, groups)
    figure(text(m1.FIGURE), groups)


def reward(instruction, baseline, candidate):
    try:
        check(instruction, baseline, candidate)
    except (
        AssertionError,
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
        OSError,
        ET.ParseError,
        csv.Error,
        RecursionError,
        ArithmeticError,
        AttributeError,
    ):
        return 0
    return 1
