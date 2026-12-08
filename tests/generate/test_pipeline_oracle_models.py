"""Models for the pipeline mutation corpus: parse, edit and render the artifacts.

A test-library module (no tests of its own).  It shares no code with the shipped scorer or the
verifier kit.  Documents are edited as lines, tables as lists of cells, JSON as Python values, the
figure as an ElementTree and the configuration as text; renderers write plain valid files in the
formats of the workspace (or, on request, a different valid format).
"""

from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import test_pipeline_oracle_indep as indep

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
CLAIM = re.compile(r"- \[claim:([a-z0-9_]+)\] (.+)")


# ------------------------------------------------------------------------------ CSV


def csv_load(text: str) -> tuple[list[str], list[list[str]]]:
    rows = [r for r in csv.reader(io.StringIO(text)) if r]
    return rows[0], rows[1:]


def csv_dump(
    header: list[str],
    rows: list[list[str]],
    *,
    eol: str = "\n",
    quote_all: bool = False,
    trailing: str = "",
) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(
        buffer, lineterminator=eol, quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL
    )
    writer.writerow(header)
    writer.writerows(rows)
    text = buffer.getvalue()
    return text.replace(eol, trailing + eol) if trailing else text


# ------------------------------------------------------------------------------ JSON


def json_load(text: str):
    return json.loads(text)


def json_dump(value, *, indent: int | None = 2, sort_keys: bool = True, eol: str = "\n") -> str:
    text = json.dumps(value, indent=indent, sort_keys=sort_keys, default=float)
    return text.replace("\n", eol) + eol


def leaf_paths(value, prefix=()):
    """Paths of every leaf of nested dicts and lists (an empty container is a leaf)."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from leaf_paths(item, (*prefix, key))
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from leaf_paths(item, (*prefix, index))
    else:
        yield prefix


def get_path(value, path):
    for part in path:
        value = value[part]
    return value


def set_path(value, path, new):
    for part in path[:-1]:
        value = value[part]
    value[path[-1]] = new


def del_path(value, path):
    for part in path[:-1]:
        value = value[part]
    del value[path[-1]]


# ------------------------------------------------------------------------------ SVG


def svg_load(text: str) -> ET.Element:
    return ET.fromstring(text)


def svg_dump(root: ET.Element, *, declaration: bool = False, quote: str = '"') -> str:
    text = ET.tostring(root, encoding="unicode")
    if quote == "'":
        text = re.sub(r'(\s[\w:-]+)="([^"]*)"', lambda m: f"{m.group(1)}='{m.group(2)}'", text)
    prefix = '<?xml version="1.0" encoding="UTF-8"?>\n' if declaration else ""
    return prefix + text + "\n"


def svg_find(root: ET.Element, tag: str, **attrs: str) -> list[ET.Element]:
    wanted = {"{" + SVG_NS + "}" + tag}
    return [
        node
        for node in root.iter()
        if node.tag in wanted and all(node.attrib.get(k) == v for k, v in attrs.items())
    ]


# ------------------------------------------------------------------------------ documents


def claim_templates(formats_text: str) -> dict[str, tuple[str, str]]:
    """claim id -> (document, sentence template) from the table of FORMATS.md."""
    return {
        claim_id: (document, template)
        for claim_id, document, template in re.findall(
            r"^\| `(\w+)` \| `([\w/.]+)` \| `(.+)` \|$", formats_text, flags=re.M
        )
    }


def claim_line(templates: dict, claim_id: str, values: dict[str, str]) -> str:
    sentence = templates[claim_id][1]
    for name, text in values.items():
        sentence = sentence.replace("{" + name + "}", text)
    return f"- [claim:{claim_id}] {sentence}"


def claim_values(formats: indep.Formats, claim_id: str, line: str) -> dict[str, str] | None:
    """The placeholder texts of a claim line, or ``None`` if it does not parse."""
    match = CLAIM.fullmatch(line)
    if not match or match[1] != claim_id:
        return None
    entry = formats.grammar.get(claim_id)
    found = entry[1].fullmatch(re.sub(r"[ \t]+", " ", match[2]).strip(" \t")) if entry else None
    return {name: found.group(name) for name in entry[2]} if found else None


def decimal_text(value: Decimal | float | int, places: int = 3) -> str:
    return f"{Decimal(str(value)):.{places}f}"


# ------------------------------------------------------------------------------ files


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
