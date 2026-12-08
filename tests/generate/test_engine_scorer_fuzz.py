"""Mutation and fuzz test of the generic scorer over every artifact kind.

In process: structured mutants of every value-compared artifact of 36 instances (12 pairs, three
arms) and random byte mutants.  Every structured mutant carries the verdict it was built to get
(a format variant is accepted, a changed fact or a changed unaffected file is rejected); the scorer
never raises; every mutant that is accepted is re-derived by the independent 1.0.0 scorer, which
reads only the baseline and the instruction (docs/ENGINE_DESIGN.md E.1).
"""

from __future__ import annotations

import csv
import io
import json
import os
import random
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

import engine_support as support
import pytest
import test_pipeline_oracle_indep as indep

from cascadebench.generate.engine import model, scorer

PAIRS = range(12)
Mutation = tuple[str, bytes | None, str]  # label, new content (None: delete), verdict
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _csv_ops(text: str) -> list[Mutation]:
    rows = list(csv.reader(io.StringIO(text)))
    header, body = rows[0], rows[1:]

    def dump(rows_: list[list[str]], **options) -> bytes:
        out = io.StringIO(newline="")
        csv.writer(out, lineterminator=options.pop("eol", "\n"), **options).writerows(rows_)
        return out.getvalue().encode()

    def with_cell(row: int, col: int, value: str) -> bytes:
        copy = [r[:] for r in rows]
        copy[row][col] = value
        return dump(copy)

    numeric = next(c for c in range(len(header) - 1, -1, -1) if body[0][c].lstrip("-").isdigit())
    ops: list[Mutation] = [
        ("csv.crlf", dump(rows, eol="\r\n"), "accept"),
        ("csv.quote-all", dump(rows, quoting=csv.QUOTE_ALL), "accept"),
        ("csv.trailing-blanks", text.replace("\n", " \t\n").encode(), "accept"),
        ("csv.blank-lines", ("\n" + text.replace("\n", "\n\n")).encode(), "accept"),
        ("csv.rows-reversed", dump([header, *reversed(body)]), "accept"),
        ("csv.cell-plus-one", with_cell(1, numeric, str(int(body[0][numeric]) + 1)), "reject"),
        ("csv.cell-empty", with_cell(1, 0, ""), "reject"),
        ("csv.cell-unicode-digit", with_cell(1, numeric, chr(0x661)), "reject"),
        ("csv.row-dropped", dump([header, *body[1:]]), "reject"),
        ("csv.row-duplicated", dump([header, body[0], *body]), "reject"),
        ("csv.column-dropped", dump([r[:-1] for r in rows]), "reject"),
        ("csv.header-renamed", dump([[*header[:-1], header[-1] + "x"], *body]), "reject"),
        ("csv.header-only", dump([header]), "reject"),
        ("csv.lone-cr", text.replace("\n", "\r", 1).encode(), "reject"),
        ("csv.bom", b"\xef\xbb\xbf" + text.encode(), "reject"),
        ("csv.nul", text.encode().replace(b",", b",\x00", 1), "reject"),
        ("csv.too-large", text.encode() + b" " * (128 * 1024), "reject"),
        ("csv.not-utf8", text.encode() + b"\xff\xfe", "reject"),
    ]
    return ops


def _leaves(value, prefix=()):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, (*prefix, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaves(item, (*prefix, index))
    else:
        yield prefix, value


def _set(value, path, new):
    for part in path[:-1]:
        value = value[part]
    value[path[-1]] = new


def _json_ops(text: str) -> list[Mutation]:
    value = json.loads(text)
    leaves = list(_leaves(value))
    floats = [p for p, v in leaves if isinstance(v, float)]
    ints = [p for p, v in leaves if isinstance(v, int) and not isinstance(v, bool)]
    strings = [p for p, v in leaves if isinstance(v, str)]

    def dumped(**options) -> bytes:
        return (json.dumps(value, **options) + "\n").encode()

    def edited(path, new) -> bytes:
        copy = json.loads(text)
        _set(copy, path, new)
        return json.dumps(copy, indent=2, sort_keys=True).encode()

    ops: list[Mutation] = [
        ("json.compact", dumped(separators=(",", ":"), sort_keys=True), "accept"),
        ("json.unsorted", dumped(indent=4), "accept"),
        ("json.crlf", dumped(indent=2).replace(b"\n", b"\r\n"), "accept"),
        ("json.nan", text.replace(text.strip().split(":")[-1], "NaN", 1).encode(), "reject"),
        ("json.truncated", text.encode()[: len(text) // 2], "reject"),
        ("json.array-root", b"[]", "reject"),
        ("json.deep", b"[" * 3000 + b"]" * 3000, "reject"),
        ("json.duplicate-key", text.replace("{", '{"ddof": 1, "ddof": 1,', 1).encode(), "reject"),
    ]
    if floats:
        ops.append(
            ("json.float-tiny", edited(floats[0], _get(value, floats[0]) + 0.0002), "accept")
        )
        ops.append(("json.float-off", edited(floats[0], _get(value, floats[0]) + 0.01), "reject"))
        ops.append(("json.float-exponent", edited(floats[0], _get(value, floats[0])), "accept"))
    if ints:
        ops.append(("json.int-plus-one", edited(ints[0], _get(value, ints[0]) + 1), "reject"))
        ops.append(("json.int-as-float", edited(ints[0], float(_get(value, ints[0]))), "reject"))
    if strings:
        ops.append(
            ("json.string-changed", edited(strings[0], "x" + _get(value, strings[0])), "reject")
        )
    ops.append(
        (
            "json.key-added",
            edited((next(iter(value)),), value[next(iter(value))]).replace(b"{", b'{"zz": 1,', 1),
            "reject",
        )
    )
    return ops


def _get(value, path):
    for part in path:
        value = value[part]
    return value


def _toml_ops(text: str) -> list[Mutation]:
    ops: list[Mutation] = [
        ("toml.comment", ("# a note\n" + text).encode(), "accept"),
        ("toml.crlf", text.replace("\n", "\r\n").encode(), "accept"),
        ("toml.key-added", text.replace("ddof = 1", 'ddof = 1\nnote = "x"').encode(), "reject"),
        ("toml.value-changed", text.replace("ddof = 1", "ddof = 0").encode(), "reject"),
        ("toml.duplicate-key", text.replace("ddof = 1", "ddof = 1\nddof = 1").encode(), "reject"),
        ("toml.broken", text.replace("[growth]\nddof", "[growth\nddof", 1).encode(), "reject"),
        (
            "toml.sessions-excluded",
            text.replace("exclude_sessions = []", "exclude_sessions = [2]").encode(),
            "reject",
        ),
        ("toml.bomb", b"a = " + b"[" * 4000 + b"]" * 4000, "reject"),
    ]
    return ops


def _svg_ops(text: str) -> list[Mutation]:
    def tree() -> ET.Element:
        return ET.fromstring(text)

    def dump(root: ET.Element, declaration: bool = False) -> bytes:
        body = ET.tostring(root, encoding="unicode")
        return (
            ('<?xml version="1.0" encoding="UTF-8"?>\n' if declaration else "") + body + "\n"
        ).encode()

    def first(root: ET.Element, tag: str, **attrs: str) -> ET.Element:
        return next(
            n for n in root.iter("{" + SVG_NS + "}" + tag)
            if all(n.attrib.get(k) == v for k, v in attrs.items())
        )  # fmt: skip

    ops: list[Mutation] = [("svg.declaration", dump(tree(), True), "accept")]
    root = tree()
    for node in root.iter():
        node.attrib = dict(reversed(list(node.attrib.items())))
    ops.append(("svg.attributes-reversed", dump(root), "accept"))
    root = tree()
    ET.SubElement(root, "{" + SVG_NS + "}desc").text = "a description"
    ops.append(("svg.desc-added", dump(root), "accept"))
    root = tree()
    bar = first(root, "rect", **{"data-treatment": "control"})
    bar.set("x", f"{float(bar.get('x')) + 0.02:.3f}")
    ops.append(("svg.geometry-within-tolerance", dump(root), "accept"))
    for label, change, verdict in (
        ("svg.geometry-off", lambda b: b.set("x", f"{float(b.get('x')) + 0.2:.3f}"), "reject"),
        (
            "svg.mean-off",
            lambda b: b.set("data-mean-mm", f"{float(b.get('data-mean-mm')) + 0.01:.3f}"),
            "reject",
        ),
        ("svg.fill-none", lambda b: b.set("fill", "none"), "reject"),
        ("svg.fill-rgb", lambda b: b.set("fill", "rgb(0,0,0)"), "reject"),
        ("svg.bad-treatment", lambda b: b.set("data-treatment", "other"), "reject"),
        ("svg.unknown-attribute", lambda b: b.set("onclick", "x()"), "reject"),
    ):
        root = tree()
        change(first(root, "rect", **{"data-treatment": "fertilizer_a"}))
        ops.append((label, dump(root), verdict))
    root = tree()
    ET.SubElement(root, "{" + SVG_NS + "}circle")
    ops.append(("svg.circle-added", dump(root), "reject"))
    root = tree()
    root.remove(first(root, "rect", **{"data-treatment": "control"}))
    ops.append(("svg.bar-removed", dump(root), "reject"))
    root = tree()
    root.append(first(root, "rect", **{"data-treatment": "control"}))
    ops.append(("svg.bar-duplicated", dump(root), "reject"))
    ops.append(
        (
            "svg.doctype",
            text.replace("<svg", '<!DOCTYPE svg [<!ENTITY x "y">]>\n<svg', 1).encode(),
            "reject",
        )
    )
    ops.append(
        (
            "svg.entity-bomb",
            text.replace("<svg", '<!DOCTYPE s [<!ENTITY a "&b;&b;">]><svg', 1).encode(),
            "reject",
        )
    )
    ops.append(
        (
            "svg.nested",
            ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'>" * 200).encode(),
            "reject",
        )
    )
    ops.append(("svg.empty", b"", "reject"))
    return ops


def _claims_ops(text: str) -> list[Mutation]:
    lines = text.split("\n")
    claim = next(
        i
        for i, ln in enumerate(lines)
        if ln.startswith("- [claim:growth_n]")
        or ln.startswith("- [claim:summary_growth_n]")
        or ln.startswith("- [claim:headline_growth]")
    )
    numeric = next(
        (
            i
            for i, ln in enumerate(lines)
            if ln.startswith("- [claim:") and re.search(r"[0-9]+\.[0-9]{3}", ln)
        ),
        None,
    )

    def replace(i: int, new: str) -> bytes:
        copy = lines[:]
        copy[i] = new
        return "\n".join(copy).encode()

    def number_shift(delta: float) -> bytes:
        return replace(
            numeric,
            re.sub(
                r"([0-9]+\.[0-9]{3})",
                lambda m: f"{float(m.group(1)) + delta:.4f}",
                lines[numeric],
                count=1,
            ),
        )

    ops: list[Mutation] = [
        ("claims.crlf", text.replace("\n", "\r\n").encode(), "accept"),
        (
            "claims.prose-added",
            (text + "\nA note without figures, said plainly.\n").encode(),
            "accept",
        ),
        ("claims.heading-with-digit", (text + "\n# Section 2\n").encode(), "accept"),
        ("claims.fence-with-digit", (text + "\n```\n42 more than 7\n```\n").encode(), "accept"),
        (
            "claims.spaces-in-claim",
            replace(
                claim,
                lines[claim].split("] ", 1)[0]
                + "] "
                + lines[claim].split("] ", 1)[1].replace(" ", "  "),
            ),
            "accept",
        ),
        (
            "claims.count-plus-one",
            replace(
                claim, re.sub(r"[0-9]+", lambda m: str(int(m.group()) + 1), lines[claim], count=1)
            ),
            "reject",
        ),
        ("claims.line-deleted", "\n".join(lines[:claim] + lines[claim + 1 :]).encode(), "reject"),
        ("claims.line-duplicated", "\n".join([*lines, lines[claim]]).encode(), "reject"),
        ("claims.grammar-drift", replace(claim, lines[claim] + " Approximately."), "reject"),
        (
            "claims.unknown-id",
            (text + "\n- [claim:invented] Valid growth observations: 3.\n").encode(),
            "reject",
        ),
        ("claims.untagged-digit", (text + "\nWe looked at 12 trays.\n").encode(), "reject"),
        ("claims.untagged-word", (text + "\nThe fertilizer did better.\n").encode(), "reject"),
        ("claims.zero-width", (text + "\nplain​text\n").encode(), "reject"),
        ("claims.indented-claim", replace(claim, " " + lines[claim]), "reject"),
        (
            "claims.huge-number",
            replace(claim, re.sub(r"[0-9]+", "9" * 5000, lines[claim], count=1)),
            "reject",
        ),
    ]
    if numeric is not None:
        ops += [
            ("claims.more-decimals", number_shift(0.0), "accept"),
            ("claims.number-off", number_shift(0.002), "reject"),
        ]
    flip = next(
        (i for i, ln in enumerate(lines) if " higher than" in ln or " lower than" in ln), None
    )
    if flip is not None:
        swapped = (
            lines[flip]
            .replace(" higher than", " X than")
            .replace(" lower than", " higher than")
            .replace(" X than", " lower than")
        )
        ops.append(("claims.direction-flipped", replace(flip, swapped), "reject"))
    return ops


def _byte_ops(data: bytes) -> list[Mutation]:
    return [
        ("bytes.appended", data + b" ", "reject"),
        ("bytes.crlf", data.replace(b"\n", b"\r\n"), "reject"),
        ("bytes.first-byte", bytes([data[0] ^ 1]) + data[1:], "reject"),
        ("bytes.truncated", data[:-1], "reject"),
        ("bytes.deleted", None, "reject"),
    ]


def _file_ops(path_kind: str) -> list[tuple[str, Callable[[Path], None], str]]:
    def to_dir(target: Path) -> None:
        target.unlink()
        target.mkdir()

    def to_link(target: Path) -> None:
        data = target.read_bytes()
        target.unlink()
        sibling = target.with_name(target.name + ".real")
        sibling.write_bytes(data)
        target.symlink_to(sibling.name)

    def to_fifo(target: Path) -> None:
        target.unlink()
        os.mkfifo(target)

    return [
        ("file.directory", to_dir, "reject"),
        ("file.symlink", to_link, "reject"),
        ("file.fifo", to_fifo, "reject"),
    ]


def _structured(art: model.ArtifactSpec, data: bytes) -> list[Mutation]:
    text = data.decode()
    if art.kind in ("register", "csv"):
        return _csv_ops(text)
    if art.kind == "json":
        return _json_ops(text)
    if art.kind == "toml":
        return _toml_ops(text)
    if art.kind == "svg":
        return _svg_ops(text)
    if art.kind == "claims":
        return _claims_ops(text)
    return _byte_ops(data)


def _score(workspace: Path, instance) -> dict:
    return scorer.score_instance(workspace, support.reference(instance))


@pytest.mark.parametrize("pair", PAIRS)
def test_every_structured_mutant_of_every_artifact_gets_its_verdict(pair: int) -> None:
    checked = 0
    for instance in support.trio(pair):
        ref = support.reference(instance)
        f = model.Factors.from_params(ref["factors"])
        scn, _ = scorer.load_hooks(ref)
        by_value = set(scn.derive_expected(ref["world_truth"], f))
        arts = {a.path: a for a in scn.artifact_specs(f)}
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            assert support.score(workspace, instance)["reward"] == 1
            for path, art in sorted(arts.items()):
                target = workspace / path
                original = target.read_bytes()
                kinds = art if path in by_value else model.ArtifactSpec(path, "bytes", art.layer)
                for label, content, verdict in _structured(kinds, original):
                    if content is None:
                        target.unlink()
                    else:
                        target.write_bytes(content)
                    try:
                        result = _score(workspace, instance)
                    finally:
                        target.write_bytes(original) if target.is_file() else None
                        if not target.exists():
                            target.write_bytes(original)
                    expected = 1 if verdict == "accept" else 0
                    assert result["reward"] == expected, (
                        instance.name,
                        path,
                        label,
                        result["components"][path],
                    )
                    checked += 1
                for label, change, verdict in _file_ops(art.kind):
                    try:
                        change(target)
                        result = _score(workspace, instance)
                    finally:
                        _clear(target)
                        _clear(target.with_name(target.name + ".real"))
                        target.write_bytes(original)
                    assert result["reward"] == (1 if verdict == "accept" else 0), (
                        instance.name,
                        path,
                        label,
                    )
                    checked += 1
    assert checked > 500


def _clear(target: Path) -> None:
    """Remove a file, a link, a FIFO or an empty directory; never follow a link or open a FIFO."""
    if target.is_symlink() or not (target.exists() and target.is_dir()):
        target.unlink(missing_ok=True)
    else:
        target.rmdir()


@pytest.mark.parametrize("pair", PAIRS)
def test_random_byte_mutants_never_crash_the_scorer_and_accepted_ones_are_re_derived(
    pair: int,
) -> None:
    rng = random.Random(4242 + pair)
    tokens = [
        b"<",
        b">",
        b"&",
        b'"',
        b",",
        b"\n",
        b"\r",
        b"\x00",
        b"\xff",
        b"NaN",
        b"1e999",
        b"true",
        b"- [claim:",
        b"```",
        b"9" * 40,
    ]
    for instance in support.trio(pair):
        ref = support.reference(instance)
        task = indep.Task(
            support.workspace_bytes(instance), support.text(instance, "instruction.md")
        )
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            files = sorted(p for p in workspace.rglob("*") if p.is_file())
            accepted = 0
            for _ in range(60):
                chosen = rng.sample(files, rng.choice((1, 1, 2)))
                originals = {p: p.read_bytes() for p in chosen}
                for p in chosen:
                    data = bytearray(originals[p])
                    for _step in range(rng.choice((1, 2, 3))):
                        if not data:
                            break
                        at = rng.randrange(len(data))
                        op = rng.choice(("flip", "insert", "delete", "token", "swap"))
                        if op == "flip":
                            data[at] = rng.randrange(256)
                        elif op == "insert":
                            data[at:at] = bytes([rng.randrange(256)])
                        elif op == "delete":
                            del data[at : at + rng.choice((1, 3))]
                        elif op == "token":
                            data[at:at] = rng.choice(tokens)
                        else:
                            other = rng.randrange(len(data))
                            data[at], data[other] = data[other], data[at]
                    p.write_bytes(bytes(data))
                try:
                    result = scorer.score_instance(workspace, ref)  # must not raise
                    if result["reward"] == 1:
                        accepted += 1
                        assert indep.score(workspace, task)["reward"] == 1, (instance.name, chosen)
                finally:
                    for p, data in originals.items():
                        p.write_bytes(data)
            assert accepted >= 0


def test_the_generic_parsers_cover_the_key_value_kind() -> None:
    """The one artifact kind that no T1 file has: a ``key: value`` block (hidden dependents, T2)."""

    class Scenario:
        @staticmethod
        def key_value_kinds(path: str) -> dict[str, str]:
            return {"n": "int", "mean": "decimal", "leader": "word"}

    art = model.ArtifactSpec("notes/readme.md", "keyvalue", "manual", in_graph=False)
    parsed = scorer._generic_parse(
        "notes/readme.md", "Prose.\nn: 40\nmean: 31.250\nleader: B\n", art, Scenario, None, {}
    )
    assert parsed.facts == {("n",): 40, ("mean",): 31.25, ("leader",): "B"}
    bad = scorer._generic_parse("notes/readme.md", "n: 4\nn: 5\n", art, Scenario, None, {})
    assert ("extra", 0) in bad.facts and bad.facts[("n",)] == 4
