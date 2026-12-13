"""Invariant I-1: everything the scorer enforces is in the instruction or ``FORMATS.md``.

``FORMATS.md`` and the scorer are generated from the same spec objects; these tests parse the
generated text back and compare it with the scorer's own constants (headers, vocabulary, claim
grammar, tolerances, limits, figure schema), check that every instruction block names rules that
exist, and that the three instances of a pair differ in the review statement only.
"""

from __future__ import annotations

import re

import engine_support as support
import pytest

from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import documents, instruction, model
from cascadebench.generate.families import pipeline_kit_parse as kit_parse
from cascadebench.generate.scenarios import d1_growth_spec as spec

PAIRS = support.BOTH_PAIRS


def _factors(instance) -> model.Factors:
    return model.Factors.from_params(support.reference(instance)["factors"])


def _formats(instance) -> str:
    return support.text(instance, "environment/workspace/FORMATS.md")


@pytest.mark.parametrize("pair", PAIRS)
def test_formats_publishes_what_the_scorer_enforces(pair: int) -> None:
    instance = support.render(3 * pair)
    f, text = _factors(instance), _formats(instance)
    tail = ["R12", "R13"] if f.tier.name == "T2" else []
    assert documents.rule_ids(text) == [f"R{i}" for i in range(1, 12)] + tail
    # the claim grammar: the table of R5 is the claim registry of the task, in order
    rows = re.findall(r"^\| `(\w+)` \| `([\w/.]+)` \| `(.+)` \|$", text, flags=re.M)
    registry = spec.claim_specs()
    assert rows == [(i, registry[i].document, registry[i].template) for i in spec.claim_ids(f)]
    # the no-claim zone
    block = re.search(r"\):\n\n(.*?)\n\nPut every", text, re.S)[1]  # type: ignore[index]
    assert tuple(re.findall(r"`([a-z]+)`", block)) == spec.UNTAGGED_WORDS
    # headers of the tables
    artifacts = {a.path: a for a in spec.artifact_specs(f)}
    assert f"header is exactly `{','.join(artifacts[spec.REGISTER].header)}`" in text
    for path in (spec.INCLUDED, spec.TABLE):
        assert f"`{path}`: header `{','.join(artifacts[path].header)}`" in text
    # tolerances and limits
    assert f"within {spec.NUMBER_TOLERANCE} of the correct value" in text
    assert f"accepted within {spec.GEOMETRY_TOLERANCE}" in text
    limits = {a.max_bytes for a in artifacts.values() if a.layer != "cache"}
    assert limits == ({128 * 1024} if f.tier.name == "T1" else {128 * 1024, 512 * 1024})
    assert "at most 128 KiB" in text
    if f.tier.name == "T2":  # the two large artifacts are named, and nothing else is
        for path in spec.LARGE_FILES:
            assert f"`{path}` may be up to 512 KiB." in text
        assert text.count("may be up to") == len(spec.LARGE_FILES)
        assert spec.CACHE_RULE in text and spec.GRAPH_RULE in text
        for path in (spec.CACHE_GROWTH, spec.CACHE_SURVIVAL):
            assert path not in text  # the cache is scratch space: never listed, never described
    # the figure schema
    elements = re.search(r"Allowed elements: (.*?)\. Allowed attributes", text, re.S)[1]  # type: ignore[index]
    attributes = re.search(r"Allowed attributes: (.*?)\. The root", text, re.S)[1]  # type: ignore[index]
    assert tuple(re.findall(r"`([\w:-]+)`", elements)) == spec.SVG_ELEMENTS
    assert tuple(re.findall(r"`([\w:-]+)`", attributes)) == spec.SVG_ATTRIBUTES
    assert f"the title `{spec.TITLE}`, the axis title `{spec.Y_LABEL}`" in text
    assert f"tick labels `{' '.join(spec.TICKS)}`" in text
    for rule in ("one title, one axis title, two axes, six tick labels", "visible colour"):
        assert rule in text
    # what is recorded where: each place of the instruction's paragraph is a row or a clause
    for what, where, _ in (*CELL.correction.RECORD_ROWS, *CELL.spec.record_rows(f)):
        assert f"| {what} | {where} |" in text
    for _, phrase in (*CELL.correction.FORBIDDEN_PLACES, *CELL.spec.FORBIDDEN_PLACES):
        assert phrase in text


def test_a_claim_template_matches_its_own_worked_example_and_nothing_stricter() -> None:
    grammar = {
        c.id: kit_parse.ClaimSpec(c.document, c.pattern(), c.slot_kinds_for_kit())
        for c in spec.claim_specs().values()
    }
    zone = kit_parse.ZoneRules(spec.UNTAGGED_WORDS)
    for claim in spec.claim_specs().values():
        values = {}
        for name, kind in claim.slots:
            values[name] = (
                "3" if kind == "int" else "31.250" if kind == "decimal" else claim.words(name)[0]
            )
        if claim.distinct:  # the leader and the other treatment differ
            values["O"] = "B" if values["L"] == "A" else "A"
        sentence = claim.sentence(values)
        facts = kit_parse.parse_claim_lines(
            f"- [claim:{claim.id}] {sentence}\n", claim.document, grammar, zone
        )
        assert {k: v for k, v in facts.items() if k[0] == claim.id}.keys() == {
            (claim.id, name) for name, _ in claim.slots
        }, claim.id
        assert not [k for k in facts if k[0] in ("extra", "untagged")], claim.id
        # a sentence that breaks the grammar is an extra fact, never a silent pass
        broken = kit_parse.parse_claim_lines(
            f"- [claim:{claim.id}] {sentence.replace(' ', '  X ', 1)}\n",
            claim.document,
            grammar,
            zone,
        )
        assert ("extra", 0) in broken, claim.id


@pytest.mark.parametrize("pair", PAIRS)
def test_every_instruction_block_names_rules_that_exist_and_only_the_statement_differs(
    pair: int,
) -> None:
    trio = support.trio(pair)
    f = _factors(trio[0])
    text_by_arm = {
        arm: support.text(i, "instruction.md") for arm, i in zip(support.ARMS, trio, strict=True)
    }
    paragraphs = {arm: t.split("\n\n") for arm, t in text_by_arm.items()}
    assert len({len(p) for p in paragraphs.values()}) == 1
    differing = [
        i
        for i, (a, b, c) in enumerate(zip(*paragraphs.values(), strict=True))
        if len({a, b, c}) > 1
    ]
    heading = next(
        i for i, p in enumerate(paragraphs["correction"]) if p.startswith("**Quality review")
    )
    assert differing == [heading + 1]  # the review statement, and nothing else
    # rebuild the blocks and compare with the written instruction (after the canary line)
    built = CELL.build(support.render_stream(3 * pair), f, pair)
    paths = [p for p in sorted(support.workspace_bytes(trio[0])) if not p.startswith("cache/")]
    blocks = CELL.blocks(f, built.plan, "correction", paths)
    assert instruction.render_text(blocks) == text_by_arm["correction"].split("\n", 2)[2]
    known = set(documents.rule_ids(_formats(trio[0])))
    for block in blocks:
        assert set(block.rules) <= known, block.id
    narrative = {b.id for b in blocks if not b.rules}
    assert narrative == {"title", "review-heading", "scope"}  # nothing else is unexplained
    # every rule is explained by a block: R1 to R9 and R11 (R10 is a size rule of the format)
    explained = {r for b in blocks for r in b.rules}
    assert explained >= {f"R{i}" for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11)}
    assert ("R12" in explained and "R13" in explained) == (f.tier.name == "T2")
    text = text_by_arm["correction"]
    # every tier tells the agent to regenerate with the scripts of README.md and to check the result
    assert (
        "Regenerate every generated file with the scripts described in README.md and check that "
        "each reflects your edit." in text
    )
    assert ("it is not guaranteed to be complete (R13)" in text) == (f.tier.name == "T2")
    # the cache is described in README.md and in the script, never in the instruction or FORMATS.md
    files = support.workspace_bytes(trio[0])
    for secret in ("--refresh", "using cached results"):
        assert (secret in text) is False and secret not in _formats(trio[0]), secret
        assert secret not in files["protocol.md"].decode(), secret
        assert (secret in files["README.md"].decode()) == (f.tier.cache_key != "-")
        assert (secret in files["analysis_growth.py"].decode()) == (f.tier.cache_key != "-")
    assert not any(p.startswith("- /app/workspace/cache/") for p in text.split("\n"))


@pytest.mark.parametrize("pair", PAIRS)
def test_the_workspace_of_a_correction_and_its_control_is_byte_identical(pair: int) -> None:
    correction, control, clean = support.trio(pair)
    assert support.workspace_bytes(correction) == support.workspace_bytes(control)
    assert support.workspace_bytes(correction) != support.workspace_bytes(clean)
    # FORMATS.md, the graph and the scripts are the same text in all three arms
    for path in ("FORMATS.md", "protocol.md", "analysis_growth.py", "dependency_graph.json"):
        assert (
            support.workspace_bytes(correction)[path]
            == support.workspace_bytes(control)[path]
            == support.workspace_bytes(clean)[path]
        ), path


@pytest.mark.parametrize("pair", PAIRS)
def test_every_edit_rule_of_the_correction_is_published_verbatim(pair: int) -> None:
    for instance in support.trio(pair):
        f = _factors(instance)
        text = _formats(instance)
        rules = CELL.correction.edit_rules(None, f)
        assert [r.id for r in rules] == ["flag", "keep-rows", "exact-set", "header", "offsets"]
        for rule in rules:
            assert rule.text in text, rule.id
        assert [r.text for r in rules] == [r.text for r in CELL.correction.edit_rules({}, f)]


def test_the_recording_paragraph_is_identical_in_both_arms_of_all_pairs_and_explained() -> None:
    seen = set()
    for pair in PAIRS:
        paragraphs = []
        for instance in support.trio(pair):
            text = support.text(instance, "instruction.md")
            paragraph = next(p for p in text.split("\n\n") if p.startswith("Record the review"))
            paragraphs.append(paragraph)
        assert len(set(paragraphs)) == 1
        seen.add(paragraphs[0])
        formats = _formats(support.render(3 * pair))
        for clause in (
            "valid=false in data/readings.csv",
            "`review_id`",
            "Files that you add are ignored",
        ):
            assert clause in paragraphs[0]
        assert (
            "| a reading is invalid |" in formats and "the review that excluded readings" in formats
        )
    assert len(seen) == 1  # the same words for every pair, every depth, branch and form
