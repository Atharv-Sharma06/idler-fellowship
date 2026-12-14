"""Claim lines, the no-claim zone and ``FORMATS.md``, generated from the spec objects of the scorer.

Standard library only.  ``FORMATS.md`` is the one file in which the agent can read every format rule,
vocabulary list and tolerance that the automatic check applies.  Two pipelines used to say the same
thing twice (a hand-written scorer and a hand-written ``FORMATS.md``) and the scorer enforced rules
that the text did not publish (docs/reviews/pipeline_final_review.md P1 to P6).  Here the generic
sections (R1, R5, R6, R10, R11) are computed from the same :class:`ArtifactSpec` and
:class:`ClaimSpec` objects and the same word list that the scorer imports, and the scenario and
correction contribute the sections that describe their own files and edits from their own spec
constants.  ``tests/generate/test_engine_fairness.py`` parses the generated text back and compares it
with the scorer's constants.

The section ids (``R1`` ...) are the rule ids that the instruction's blocks refer to
(``engine/instruction.py``).  The shapes that the independent scorer of fertilizer-pipeline 1.0.0
reads (the claim table rows, the word list between ``):`` and ``Put every``, the figure paragraph)
are kept.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Iterable, Mapping
from typing import Any

from cascadebench.generate.engine.model import ArtifactSpec, ClaimSpec, EngineError, Section

__all__ = ["claim_line", "claim_slot_text", "claim_table", "formats_text", "rule_ids", "zone_block"]

SECTION_ORDER = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12", "R13",
                 "R14", "R15", "R16", "R17")  # fmt: skip


def claim_line(claim: ClaimSpec, values: Mapping[str, Any]) -> str:
    """One claim line of a hand-maintained document: ``- [claim:ID] sentence`` (a renderer)."""
    return f"- [claim:{claim.id}] {claim.sentence(dict(values))}"


def claim_table(claims: Iterable[ClaimSpec]) -> str:
    """The Markdown table of claim ids, documents and sentences (the shape of FORMATS.md R5)."""
    return "\n".join(f"| `{c.id}` | `{c.document}` | `{c.template}` |" for c in claims)


def claim_slot_text(claims: Iterable[ClaimSpec]) -> str:
    """One sentence per kind of slot: integers, decimals and each closed word list."""
    names: dict[str, list[str]] = {"int": [], "decimal": []}
    words: dict[str, list[str]] = {}
    for claim in claims:
        for name, kind in claim.slots:
            bucket = names[kind] if kind in names else words.setdefault(kind[5:], [])
            if name not in bucket:
                bucket.append(name)

    def slots(items: list[str]) -> str:
        return ", ".join(f"`{{{item}}}`" for item in items)

    parts = []
    if names["int"]:
        parts.append(f"{slots(names['int'])} are integers")
    if names["decimal"]:
        parts.append(f"{slots(names['decimal'])} are decimals")
    for alternatives, items in words.items():
        options = alternatives.split("|")
        shown = " or ".join(f"`{o}`" for o in options)
        parts.append(f"{slots(items)} {'is' if len(items) == 1 else 'are'} {shown}")
    return "; ".join(parts) + "."


def zone_block(words: tuple[str, ...]) -> str:
    """The comma-separated word list of the no-claim zone, wrapped like the other FORMATS blocks."""
    return textwrap.fill(
        ", ".join(f"`{w}`" for w in words),
        width=98,
        break_long_words=False,
        break_on_hyphens=False,
    )


_R1_NO_CHANGE = (
    "If the review selects nothing, no file changes: every file that exists "
    "keeps its exact bytes, whatever a value comparison would accept."
)


def _r1(
    inputs: list[str],
    by_value: list[tuple[str, str]],
    subject: str,
    complete_graph: bool = True,
    no_change: str = _R1_NO_CHANGE,
    ordered: tuple[str, ...] = (),
) -> str:
    listed = ", ".join(f"`{p}`" for p in inputs)
    # the tables whose rows keep their order (R13): the one exception to "row order does not matter"
    kept = ", ".join(f"`{p}`" for p in ordered)
    row_order = (
        f"row order (but not for {kept}, whose rows keep their order, R13)" if kept else "row order"
    )
    extras = "".join(f"* `{path}` is compared by value, see {rule}.\n" for path, rule in by_value)
    if complete_graph:
        reach = (
            f"A correction affects {listed} and every file that can be reached from "
            "it by following the links of `dependency_graph.json` (from `from` to `to`, link "
            "after link)."
        )
    else:
        reach = (
            f"A correction affects {listed} and every file whose content follows from the "
            "corrected values: the files that can be reached from it by following the links of "
            "`dependency_graph.json` (from `from` to `to`, link after link) and, because that "
            "graph is not guaranteed to be complete (R13), any other file that states such a "
            "value."
        )
    return (
        f"{reach}\n\n"
        f"* **An affected file must be exactly what the corrected {subject} implies.** Its "
        "values are compared, not its bytes: line endings (LF or CRLF), trailing spaces and tabs, "
        f"column quoting, {row_order}, JSON key order and indentation, XML attribute order and "
        "quote style, and the prose around claim lines do not matter. In a CSV file (the "
        "register included), a document with claim lines and a `key: value` file, a carriage "
        "return is accepted only as the first character of a CRLF line ending: a lone carriage "
        "return makes the file unreadable. A JSON file and the SVG figure follow their own "
        "syntax, in which a carriage return is white space, and a TOML file follows TOML, which "
        "refuses a lone one. The scripts read every CSV file that the check accepts, and read "
        "the same values from it (spaces and tabs at the end of a line are ignored, blank lines "
        "are skipped, a lone carriage return is refused), so a file that is accepted can always "
        "be rerun; they may also read a file that the check refuses. Generate it with the "
        "scripts or write it by hand.\n"
        "* **Every other file must be byte-for-byte unchanged**, `FORMATS.md` and "
        "`dependency_graph.json` included. Running a script that rewrites such a file with "
        "identical bytes is fine; editing it, even only its line endings, is not.\n"
        f"* **{no_change}** A comment, a reformatted table or another row order is such a "
        "change. Running a script that rewrites a file with identical bytes is fine.\n"
        f"{extras}"
        "* Extra files elsewhere in the workspace are ignored.\n\n"
        "The task passes only if every file is right."
    )


def _r5(claims: list[ClaimSpec], notes: list[str]) -> str:
    slot_sentence = claim_slot_text(claims)
    note_text = "".join(note + "\n" for note in notes)
    return (
        "A claim line starts in the first column with `- [claim:` followed by an id in lower case "
        "letters, digits and underscores, `] ` and one sentence. The sentence must have exactly "
        "the grammar below (exactly one space follows `]`; spaces and tabs between words may be "
        "repeated; letter case is exact). "
        f"{slot_sentence} A claim line counts wherever it is, including inside a fenced block. The "
        "expected claim ids are exactly these, once each. A missing claim, a claim with a "
        "different sentence, an unknown id or a repeated id fails the document.\n\n"
        "| id | document | sentence |\n| --- | --- | --- |\n"
        f"{claim_table(claims)}\n\n{note_text}"
    )


def _r6(words: tuple[str, ...]) -> str:
    return (
        "Everything else in `docs/*.md` is free prose, with one rule: an untagged line must not "
        "contain a digit (any Unicode number character), an invisible character (a control "
        "character other than tab, a zero-width or other Unicode format character, a line or "
        "paragraph separator), or one of these words (compared without regard to the case of "
        "ASCII letters, as whole words: the characters next to the word must not be ASCII "
        f"letters):\n\n{zone_block(words)}\n\n"
        "Put every number and every comparison in a claim line. Exempt from this rule are blank "
        "lines, headings (a line that starts with 1 to 6 `#` followed by a space or by nothing) "
        "and lines inside a fenced code block (opened by a line that starts with up to three "
        "spaces and then three or more backquotes or tildes, the opening line included; closed "
        "by a line that holds the same character at least as many times, with up to three spaces "
        "before it and nothing but spaces or tabs after it). A carriage return is accepted only "
        "as the first character of a CRLF line ending: a lone carriage return fails the "
        "document. A violation fails the document and is counted. Prose is never judged for "
        "meaning: a statement without a digit or a listed word is not examined. A review id, a "
        "date or a count written in prose is a number: it has digits."
    )


def _r10(specs: list[ArtifactSpec]) -> str:
    limits: dict[int, list[str]] = {}
    for spec in specs:
        if spec.layer != "cache":  # scratch files are never checked
            limits.setdefault(spec.max_bytes, []).append(spec.path)
    default = max(limits, key=lambda size: len(limits[size]))
    exceptions = "".join(
        f" `{path}` may be up to {size // 1024} KiB."
        for size, paths in sorted(limits.items())
        if size != default
        for path in paths
    )
    checked = ", ".join(
        f"`{spec.path}`" for spec in sorted(specs, key=lambda s: s.path) if spec.layer != "cache"
    )
    scratch = (
        " and neither is a file below `cache/` (R12)"
        if any(spec.layer == "cache" for spec in specs)
        else ""
    )
    return (
        "Every checked file must be a regular file (no symbolic link, directory or special file), "
        f"at most {default // 1024} KiB,{exceptions and ' except where stated,'} UTF-8 text "
        "without NUL bytes and without a byte order mark. A file that cannot be read under its "
        f"format fails its check.{exceptions}\n\n"
        f"The checked files are {checked}. A file that you add is not checked{scratch}."
    )


def _r11(
    rows: list[tuple[str, str]],
    forbidden: list[str],
    ignored: str,
    nothing: str,
) -> str:
    table = "\n".join(f"| {what} | {where} |" for what, where in rows)
    return (
        f"| What | Where |\n| --- | --- |\n{table}\n\n"
        "A review id, a note, an audit line or a change log recorded anywhere else than where "
        "the table puts it fails the check where the check reads the place: "
        f"{', '.join(forbidden[:-1])}, and {forbidden[-1]}. {ignored}\n\n{nothing}"
    )


def rule_ids(text: str) -> list[str]:
    """The ids of the sections of a FORMATS.md text (``R1`` ... in order of appearance)."""
    return re.findall(r"^## (R[0-9]+)\.", text, flags=re.M)


def formats_text(
    *,
    specs: list[ArtifactSpec],
    claims: Mapping[str, ClaimSpec],
    claim_ids: list[str],
    words: tuple[str, ...],
    editable: list[str],
    subject: str,
    by_value: list[tuple[str, str]],
    sections: Mapping[str, Section],
    claim_notes: list[str],
    record_rows: list[tuple[str, str]],
    forbidden: list[str],
    ignored: str,
    nothing: str,
    intro: str,
    complete_graph: bool = True,
    no_change: str | None = None,
    ordered: tuple[str, ...] = (),
) -> str:
    """The text of ``FORMATS.md``; every argument comes from a spec object or a plug-in.

    ``ordered`` lists the tables whose rows keep their order; R1 names them as the exception to
    "row order does not matter".

    ``sections`` holds the scenario's and the correction's own sections (``R2`` to ``R4``, ``R7``
    to ``R9``, and tier sections ``R12`` and up).  The generic ones are computed here.

    Raises:
        EngineError: a section is supplied twice or an id is missing.
    """
    in_play = [claims[i] for i in claim_ids]
    generic = {
        "R1": Section(
            "R1",
            "Two kinds of files",
            _r1(
                editable,
                by_value,
                subject,
                complete_graph,
                no_change or _R1_NO_CHANGE,
                ordered,
            ),
        ),
        "R5": Section("R5", "Claim lines (`docs/*.md`)", _r5(in_play, claim_notes)),
        "R6": Section("R6", "The no-claim zone", _r6(words)),
        "R10": Section("R10", "Files", _r10(specs)),
        "R11": Section(
            "R11", "What is recorded where", _r11(record_rows, forbidden, ignored, nothing)
        ),
    }
    clash = set(generic) & set(sections)
    if clash:
        raise EngineError(f"sections {sorted(clash)} are generic and cannot be supplied")
    merged: dict[str, Section] = {**generic, **sections}
    missing = [r for r in ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11")
               if r not in merged]  # fmt: skip
    if missing:
        raise EngineError(f"FORMATS.md has no section for {missing}")
    parts: list[Any] = [intro.rstrip()]
    for rule in SECTION_ORDER:
        if rule in merged:
            section = merged[rule]
            parts.append(f"## {section.rule}. {section.title}\n\n{section.body.strip()}")
    unknown = set(merged) - set(SECTION_ORDER)
    if unknown:
        raise EngineError(f"unknown FORMATS.md sections {sorted(unknown)}")
    return "\n\n".join(parts) + "\n"
