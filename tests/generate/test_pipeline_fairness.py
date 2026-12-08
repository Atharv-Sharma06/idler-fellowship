"""The fairness checklist of the review (section 9.7), checked mechanically.

Every hidden format that the scorer applies must be stated in the instruction and published in
FORMATS.md, and what FORMATS.md says must be what the scorer does.  The tests parse FORMATS.md and
the instruction, compare them with the scorer's constants and grammar, and drive the scorer with
compliant candidates.  Nothing is checked by eye: a paragraph of the instruction that no rule
explains makes the first test fail.  The violating candidates for each rule are in
test_pipeline_verifier.py (every case there names the FORMATS.md rule it breaks).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import test_pipeline_support as support
from test_pipeline_support import core, pair, reference, text, verifier

from cascadebench.generate.families import pipeline_kit_parse as kit_parse

V = verifier

#: rule id -> (a phrase of the instruction, the heading of the FORMATS.md section that explains it)
RULES = {
    "claims": (
        "Every number or comparison in docs/*.md goes in a claim line, and nowhere else",
        "## R5. Claim lines",
    ),
    "no-claim-zone": (
        "Every number or comparison in docs/*.md goes in a claim line, and nowhere else",
        "## R6. The no-claim zone",
    ),
    "decimals-and-tolerance": (
        "Give numbers to three decimals, as the existing files do.",
        "## R3. Numbers",
    ),
    "unaffected-byte-identical": (
        "Leave every artifact the review does not affect byte-for-byte unchanged.",
        "## R1. Two kinds of files",
    ),
    "register": (
        "Keep every reading in data/readings.csv: mark each invalid reading valid=false, and"
        " never edit a measurement or any other value of the register.",
        "## R2. The register",
    ),
    "review-rule": (
        "such a statement requires no change here. All other readings passed the review,"
        " whatever data/sensor_log.csv records for other sensors or sessions.",
        "## R7. The review rule",
    ),
    "generated-vs-manual": (
        "The documents under docs/ are written by hand. dependency_graph.json shows which files"
        " depend on which and whether each link is rebuilt by a script (generated) or maintained"
        " by hand (manual).",
        "## R1. Two kinds of files",
    ),
    "formats-file": (
        "FORMATS.md in the workspace publishes every format rule, vocabulary list and tolerance",
        "# FORMATS.md",
    ),
    "recording": (
        "Record the review in one place: metadata.json carries the review id in `review_id`",
        "## R11. What is recorded where",
    ),
}
#: paragraphs of the instruction that state the task rather than a hidden rule
NARRATIVE = (
    "# Review a multi-session growth experiment",
    "The workspace at /app/workspace contains a completed synthetic pot experiment",
    "**Quality review QA-",
    "The audit found that",
    "The files in scope are:",
    "- /app/workspace/",
)


def _sections(formats: str) -> dict[str, str]:
    parts = re.split(r"^(## R\d+\. .*)$", formats, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def _section(formats: str, prefix: str) -> str:
    sections = _sections(formats)
    return sections[next(h for h in sections if h.startswith(prefix))]


def test_every_paragraph_of_every_instruction_is_narrative_or_explained_by_a_rule() -> None:
    for k in range(18):
        for instance in pair(k):
            body = text(instance, "instruction.md")
            formats = text(instance, "environment/workspace/FORMATS.md")
            unexplained = []
            for paragraph in body.split("\n\n"):
                if not paragraph.strip() or paragraph.startswith("<!--"):
                    continue
                if any(paragraph.startswith(n) for n in NARRATIVE):
                    continue
                if paragraph.startswith("- Every number"):  # the three bullets: one rule each
                    lines = paragraph.split("\n")
                    explained = [
                        any(phrase in line for phrase, _ in RULES.values()) for line in lines
                    ]
                    if all(explained) and len(lines) == 3:
                        continue
                if any(phrase in paragraph for phrase, _ in RULES.values()):
                    continue
                unexplained.append(paragraph[:80])
            assert not unexplained, (instance.name, unexplained)
            for rule, (phrase, heading) in RULES.items():
                assert phrase in body, (instance.name, rule)
                assert heading in formats, (instance.name, rule, heading)


def test_the_instruction_states_the_rule_of_its_own_correction_form_and_nothing_else() -> None:
    for k in range(18):
        correction, control = pair(k)
        form = reference(correction)["factors"]["correction_form"]
        for instance in (correction, control):
            body = text(instance, "instruction.md")
            review = body.split("**Quality review")[1].split("The audit covers")[0]
            if form == "ids":
                assert "sessions" not in review and "tray" not in review
            else:
                assert "inclusive" in review and "session" in review
                assert ("`sensor_id`" in review) == (form == "range")
                for word in ("`tray`", "`from_session`", "`to_session`", "tray_map.csv"):
                    assert (word in review) == (form == "join"), (form, word)
            # the keys the review names exist as columns of the files it names
            workspace = support.workspace_bytes(instance)
            register_header = workspace["data/readings.csv"].decode().split("\n")[0].split(",")
            assert ("sensor_id" in register_header) == (form == "range")
            assert (
                workspace["data/tray_map.csv"]
                .decode()
                .startswith("tray,sensor_id,from_session,to_session\n")
            )
            assert (
                workspace["data/sensor_log.csv"]
                .decode()
                .startswith("session,sensor_id,calibration_state,offset_mm\n")
            )


def test_the_affected_files_of_the_rule_in_formats_md_are_the_scorers_partition() -> None:
    """R1 states a rule, not a list: the files reachable from the register are the affected ones."""
    for k in range(18):
        instance = pair(k)[0]
        formats = text(instance, "environment/workspace/FORMATS.md")
        r1 = _section(formats, "## R1.")
        assert "reached" in r1 and "`dependency_graph.json`" in r1
        assert "byte-for-byte unchanged" in r1
        assert "`config/analysis.toml` is compared by value" in r1
        named = set(re.findall(r"`((?:data|docs|results|figures)/[\w./-]+)`", r1))
        assert named == {"data/readings.csv"}  # the register is the only file that R1 names
        workspace = set(support.workspace_bytes(instance))
        graph = json.loads(text(instance, "environment/workspace/dependency_graph.json"))
        reach: set[str] = set()
        frontier = {V.REGISTER}
        while frontier:
            frontier = {e["to"] for e in graph["edges"] if e["from"] in frontier} - reach
            reach |= frontier
        affected = reach | {V.REGISTER}
        # the scorer compares exactly these files by value and every other file by its bytes ...
        by_value = {p for p in workspace if p in V.KINDS and p != V.CONFIG}
        assert by_value == affected
        # ... and a correction changes facts in exactly these files and in no other
        ref = reference(instance)
        baseline, expected = V.expected_facts(ref)
        changed = {
            p
            for p in workspace
            if {key for key in baseline[p] | expected[p]}
            and any(
                key not in baseline[p]
                or key not in expected[p]
                or not V.same(p, key, baseline[p][key], expected[p][key])
                for key in baseline[p].keys() | expected[p].keys()
            )
        }
        assert changed == affected


def test_the_vocabulary_tolerances_limits_and_schema_of_formats_md_are_the_scorers() -> None:
    assert core.UNTAGGED_WORDS == V.UNTAGGED_WORDS
    assert core.MAX_FILE_BYTES == V.MAX_BYTES
    assert float(core.NUMBER_TOLERANCE) < V.NUMBER_TOLERANCE < float(core.NUMBER_TOLERANCE) * 1.001
    assert (
        float(core.GEOMETRY_TOLERANCE)
        < V.GEOMETRY_TOLERANCE
        < float(core.GEOMETRY_TOLERANCE) * 1.001
    )
    for k in range(18):
        instance = pair(k)[0]
        formats = text(instance, "environment/workspace/FORMATS.md")
        zone = _section(formats, "## R6.")
        words = re.search(r"\):\n\n(.*?)\n\nPut every", zone, re.S)[1]
        assert tuple(re.findall(r"`([a-z]+)`", words)) == V.UNTAGGED_WORDS
        numbers = _section(formats, "## R3.")
        assert f"within {core.NUMBER_TOLERANCE}" in numbers
        assert f"accepted within {core.GEOMETRY_TOLERANCE}" in numbers
        assert f"{V.MAX_BYTES // 1024} KiB" in _section(formats, "## R10.")
        generated = _section(formats, "## R4.")
        elements = re.search(r"Allowed elements: (.*?)\. Allowed attributes", generated, re.S)[1]
        attributes = re.search(r"Allowed attributes: (.*?)\. The root", generated, re.S)[1]
        assert set(re.findall(r"`([\w:-]+)`", elements)) == V.SVG_ELEMENTS
        assert set(re.findall(r"`([\w:-]+)`", attributes)) == V.SVG_ATTRIBUTES
        for header in (",".join(V.INCLUDED_FIELDS), ",".join(V.TABLE_FIELDS)):
            assert f"`{header}`" in generated
        header = ",".join(V.register_fields(reference(instance)))
        assert f"`{header}`" in _section(formats, "## R2.")


def test_every_claim_grammar_of_formats_md_is_the_scorers_and_its_example_parses() -> None:
    for k in range(18):
        factors = core.factors_for_pair(k)
        instance = pair(k)[0]
        formats = text(instance, "environment/workspace/FORMATS.md")
        table = re.findall(r"^\| `(\w+)` \| `([\w/.]+)` \| `(.+)` \|$", formats, flags=re.M)
        ids = [row[0] for row in table]
        assert ids == core.claim_ids(factors["dependency_depth"], factors["branches"])
        assert len(set(ids)) == len(ids)
        for claim_id, document, template in table:
            spec = V.CLAIMS[claim_id]
            assert spec.document == document == core.CLAIM_GRAMMAR[claim_id][0]
            assert template == core.CLAIM_GRAMMAR[claim_id][1]
            sentence = (
                template.replace("{n}", "7")
                .replace("{k}", "2")
                .replace("{mean}", "12.500")
                .replace("{diff}", "-1.250")
                .replace("{dir_L}", "lower")
                .replace("{dir_O}", "higher")
                .replace("{dir}", "higher")
                .replace("{L}", "A")
                .replace("{O}", "B")
            )
            facts = kit_parse.parse_claim_lines(
                f"- [claim:{claim_id}] {sentence}\n", document, V.CLAIMS, V.ZONE
            )
            slots = [name for name, _ in spec.slots]
            assert sorted(key[1] for key in facts) == sorted(slots), (claim_id, facts)
            assert all(key[0] == claim_id for key in facts)
            slot_values = {key[1]: value for key, value in facts.items()}
            assert slot_values.get("n", 7) == 7 and slot_values.get("k", 2) == 2
            assert slot_values.get("mean_mm", 12.5) == 12.5
            assert slot_values.get("difference_mm", -1.25) == -1.25
            # the example is the whole grammar: any other wording is not a claim
            broken = kit_parse.parse_claim_lines(
                f"- [claim:{claim_id}] {sentence.rstrip('.')} indeed.\n", document, V.CLAIMS, V.ZONE
            )
            assert [key for key in broken if key[0] == "extra"], claim_id
        # the claims of the generated documents are exactly the documented ones, in order
        found: list[str] = []
        for name in ("growth_report", "summary", "abstract"):
            path = f"environment/workspace/docs/{name}.md"
            if path in instance.files:
                found += re.findall(r"^- \[claim:(\w+)\]", text(instance, path), flags=re.M)
        assert found == ids


def test_the_baseline_prose_obeys_its_own_zone_and_nothing_public_names_the_answer() -> None:
    record, sensor = re.compile(r"\bR[0-9]{3}\b"), re.compile(r"\bS[0-9]\b")
    for k in range(18):
        for instance in pair(k):
            for name in ("growth_report", "summary", "abstract"):
                path = f"environment/workspace/docs/{name}.md"
                if path not in instance.files:
                    continue
                facts = kit_parse.parse_claim_lines(
                    text(instance, path), "docs/" + name + ".md", V.CLAIMS, V.ZONE
                )
                assert not [key for key in facts if key[0] in {"extra", "untagged"}], path
            for name in ("FORMATS.md", "protocol.md", "dependency_graph.json"):
                body = text(instance, f"environment/workspace/{name}")
                assert not record.search(body) and not sensor.search(body), name


def test_oracle_config_route_rewritten_report_and_crlf_pass_on_every_combination(
    tmp_path: Path,
) -> None:
    """Section 9.7: every oracle output and every plausible alternative route must pass."""
    for k in range(18):
        instance = pair(k)[0]
        ref = reference(instance)
        workspace = support.solved(instance, tmp_path / f"k{k}")
        assert support.score(workspace, instance)["reward"] == 1, k
        report = workspace / "docs" / "growth_report.md"
        claims = [line for line in report.read_text().split("\n") if line.startswith("- [claim:")]
        report.write_text(
            "# New wording\n\nThe laboratory reviewed the readings.\n\n" + "\n".join(claims) + "\n"
        )
        for name in (V.REGISTER, V.TABLE):
            path = workspace / name
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        config = workspace / V.CONFIG
        ids = ", ".join(f'"{i}"' for i in ref["invalid_ids"])
        config.write_text(
            config.read_text().replace("exclude_records = []", f"exclude_records = [{ids}]")
        )
        result = support.score(workspace, instance)
        assert result["reward"] == 1, (k, ref["factors"])
