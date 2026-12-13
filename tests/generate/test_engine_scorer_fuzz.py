"""Mutation and fuzz test of the generic scorer over every artifact kind.

In process: structured mutants of every artifact of 72 instances (12 pairs, six of each tier, three
arms) and random byte mutants.  Every structured mutant carries the verdict it was built to get
(a format variant is accepted in the correction arm, a changed fact or a changed unaffected file is
rejected); in the two arms that change nothing every existing file must keep its bytes (D-17, E01):
any mutant that changes a byte is rejected there, and a mutant of ``cache/`` is accepted everywhere
(R12).  The scorer never raises; every mutant of a T1 instance that is accepted is re-derived by the
independent 1.0.0 scorer, which reads only the baseline and the instruction (docs/ENGINE_DESIGN.md
E.1; it knows no T2 mechanism, so T2 instances are only checked for crashes).
"""

from __future__ import annotations

import csv
import hashlib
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
from cascadebench.generate.scenarios import d1_growth_spec as spec

PAIRS = [*support.T1_PAIRS[:6], *support.T2_PAIRS[:6]]
Mutation = tuple[str, bytes | None, str]  # label, new content (None: delete), verdict
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _csv_ops(text: str, limit: int, ordered: bool = False) -> list[Mutation]:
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
        ("csv.rows-reversed", dump([header, *reversed(body)]), "reject" if ordered else "accept"),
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
        ("csv.too-large", text.encode() + b" " * limit, "reject"),  # more than the limit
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
    claim = next(i for i, ln in enumerate(lines) if ln.startswith("- [claim:"))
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
        (  # free prose may be arranged as the author likes (R6); the methods note may not (R13)
            "claims.claims-moved-first",
            "\n".join(
                [ln for ln in lines if ln.startswith("- [claim:")]
                + [ln for ln in lines if not ln.startswith("- [claim:")]
            ).encode(),
            "accept",
        ),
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


def _keyvalue_ops(text: str, baseline: str, exact: dict | None = None) -> list[Mutation]:
    """The README block of ``key: value`` lines (T2): the result lines by value, the prose as it is.

    ``exact`` holds the exact expected values of the file (``derive_expected``): the small shift that
    must be accepted is taken from the exact value, not from the three-decimal value of the file,
    which may already lie up to 0.0005 from it (a shift of the rounded value can leave the
    tolerance: 33.713 + 0.0002 is 0.00056 from 33.71264, found when cell 1.1.1 redrew the pairs).
    """
    lines = text.split("\n")
    keyed = [
        i for i, ln in enumerate(lines) if ln.partition(":")[0] in spec.README_KEYS and ": " in ln
    ]
    count = next(i for i in keyed if lines[i].partition(":")[0] == "n_valid")
    before = baseline.split("\n")
    # a result that the correction changes may move within the tolerance; one that it does not
    # change must stay as it is (an edit of it is an unnecessary modification)
    decimals = [i for i in keyed if spec.README_KEYS[lines[i].partition(":")[0]] == "decimal"]
    decimal = next((i for i in decimals if before[i] != lines[i]), decimals[0])
    prose = next(i for i, ln in enumerate(lines) if ln.strip() and i not in keyed)

    def replace(i: int, new: str | None) -> bytes:
        copy = lines[:]
        if new is None:
            del copy[i]
        else:
            copy[i] = new
        return "\n".join(copy).encode()

    def shifted(delta: float, digits: int, *, from_exact: bool = False) -> bytes:
        key, _, value = lines[decimal].partition(": ")
        base = float(value)
        if from_exact and exact is not None and (key,) in exact:
            base = float(exact[(key,)])
        return replace(decimal, f"{key}: {base + delta:.{digits}f}")

    key, _, value = lines[count].partition(": ")
    return [
        ("kv.crlf", text.replace("\n", "\r\n").encode(), "accept"),
        ("kv.tab-separator", replace(count, f"{key}:\t{value}"), "accept"),
        ("kv.more-decimals", shifted(0.0, 5), "accept"),
        ("kv.decimal-tiny", shifted(0.0002, 4, from_exact=True), "accept"),
        ("kv.decimal-off", shifted(0.002, 4), "reject"),
        ("kv.count-plus-one", replace(count, f"{key}: {int(value) + 1}"), "reject"),
        ("kv.count-not-a-number", replace(count, f"{key}: many"), "reject"),
        ("kv.count-huge", replace(count, f"{key}: " + "9" * 5000), "reject"),
        ("kv.key-deleted", replace(count, None), "reject"),
        ("kv.key-duplicated", replace(count, lines[count] + "\n" + lines[count]), "reject"),
        ("kv.key-indented", replace(count, " " + lines[count]), "reject"),
        (
            "kv.block-moved-first",
            "\n".join(
                [lines[i] for i in keyed]
                + [ln for i, ln in enumerate(lines) if i not in set(keyed)]
            ).encode(),
            "reject",
        ),
        ("kv.prose-edited", replace(prose, lines[prose] + " (revised)"), "reject"),
        ("kv.prose-deleted", replace(prose, None), "reject"),
        ("kv.prose-added", (text + "\nA new sentence.\n").encode(), "reject"),
        ("kv.deleted", None, "reject"),
    ]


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


def _structured(
    art: model.ArtifactSpec, data: bytes, baseline: bytes, exact: dict | None = None
) -> list[Mutation]:
    text = data.decode()
    if art.kind in ("register", "csv"):
        return _csv_ops(text, art.max_bytes, art.ordered)
    if art.kind == "json":
        return _json_ops(text)
    if art.kind == "toml":
        return _toml_ops(text)
    if art.kind == "svg":
        return _svg_ops(text)
    if art.kind == "claims":
        ops = _claims_ops(text)
        if (
            art.exact_prose
        ):  # a hidden dependent: every line that is not a claim line stays as it is
            changed = {
                "claims.prose-added",
                "claims.heading-with-digit",
                "claims.fence-with-digit",
                "claims.claims-moved-first",
            }
            ops = [(n, c, "reject" if n in changed else v) for n, c, v in ops]
        return ops
    if art.kind == "keyvalue":
        return _keyvalue_ops(text, baseline.decode(), exact)
    return _byte_ops(data)


def _score(workspace: Path, instance) -> dict:
    return scorer.score_instance(workspace, support.reference(instance))


def _wanted(
    art: model.ArtifactSpec, arm: str, verdict: str, content: bytes | None, original: bytes
) -> int:
    """The reward that a mutant must get.

    ``cache/`` is never checked (R12).  An arm that changes nothing (control, clean) requires every
    existing file to keep its bytes (D-17): a mutant that changes none is accepted, any other is
    not.  In the correction arm the verdict of the mutant is the one it was built to get.
    """
    if art.layer == "cache" or (content is not None and content == original):
        return 1
    if arm != "correction":
        return 0
    return 1 if verdict == "accept" else 0


@pytest.mark.parametrize("pair", PAIRS)
def test_every_structured_mutant_of_every_artifact_gets_its_verdict(pair: int) -> None:
    checked = 0
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        ref = support.reference(instance)
        f = model.Factors.from_params(ref["factors"])
        scn, _ = scorer.load_hooks(ref)
        expected = scn.derive_expected(ref["world_truth"], f)
        by_value = set(expected)
        arts = {a.path: a for a in scn.artifact_specs(f)}
        before = support.workspace_bytes(instance)
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            assert support.score(workspace, instance)["reward"] == 1
            for path, art in sorted(arts.items()):
                target = workspace / path
                original = target.read_bytes()
                kinds = art if path in by_value else model.ArtifactSpec(path, "bytes", art.layer)
                mutants = _structured(kinds, original, before[path], expected.get(path))
                for label, content, verdict in mutants:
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
                    assert result["reward"] == _wanted(art, arm, verdict, content, original), (
                        instance.name,
                        arm,
                        path,
                        label,
                        result["components"].get(path),
                    )
                    checked += 1
                for label, change, _verdict in _file_ops(art.kind):
                    try:
                        change(target)
                        result = _score(workspace, instance)
                    finally:
                        _clear(target)
                        _clear(target.with_name(target.name + ".real"))
                        target.write_bytes(original)
                    assert result["reward"] == (1 if art.layer == "cache" else 0), (
                        instance.name,
                        arm,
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
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        ref = support.reference(instance)
        tier = ref["factors"]["tier"]
        task = (  # the independent scorer of 1.0.0 knows no T2 file (its grammar has no methods claim)
            indep.Task(support.workspace_bytes(instance), support.text(instance, "instruction.md"))
            if tier == "T1"
            else None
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
                        if arm != "correction":  # D-17: only a change of ``cache/`` can be accepted
                            changed = [p for p, data in originals.items() if p.read_bytes() != data]
                            assert all(
                                p.relative_to(workspace).parts[0] == "cache" for p in changed
                            ), (instance.name, arm, changed)
                        if tier == "T1":
                            assert indep.score(workspace, task)["reward"] == 1, (
                                instance.name,
                                chosen,
                            )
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
    # the lines of the text, each result line reduced to its key (a NUL and the key)
    prose = hashlib.sha256(b"Prose.\n\0n\n\0mean\n\0leader\n").hexdigest()
    assert parsed.facts == {("n",): 40, ("mean",): 31.25, ("leader",): "B", ("prose",): prose}
    bad = scorer._generic_parse("notes/readme.md", "n: 4\nn: 5\n", art, Scenario, None, {})
    assert ("extra", 0) in bad.facts and bad.facts[("n",)] == 4
