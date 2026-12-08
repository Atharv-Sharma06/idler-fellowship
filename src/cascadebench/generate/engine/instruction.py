"""The instruction as a list of blocks, each mapped to the rule of ``FORMATS.md`` that explains it.

Standard library only.  An ``instruction.md`` is the same for the three instances of a pair except
for one block, the review statement (``Correction.statement``).  Every block either is narrative
(a title, the review heading) or names the ``FORMATS.md`` rules that it summarises; the fairness
test (``tests/generate/test_engine_fairness.py``) fails on a block that is neither, and on a rule
id that does not exist.  The "what is recorded where" paragraph is generated from the same rows as
``FORMATS.md`` R11, so the two cannot disagree (invariant I-1 of docs/ENGINE_DESIGN.md).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["Block", "check_blocks", "record_block", "render_text", "rule_map"]


@dataclass(frozen=True)
class Block:
    """One paragraph (or list) of the instruction; ``rules == ()`` means narrative."""

    id: str
    text: str
    rules: tuple[str, ...] = ()


def render_text(blocks: Sequence[Block]) -> str:
    """The instruction: the blocks separated by a blank line, one final newline."""
    return "\n\n".join(block.text for block in blocks) + "\n"


def rule_map(blocks: Sequence[Block]) -> dict[str, tuple[str, ...]]:
    """Block id to the FORMATS.md rules that explain it (the fairness test's map)."""
    return {block.id: block.rules for block in blocks}


def record_block(clauses: list[str], forbidden: list[str], nothing: str) -> Block:
    """The "record the review in one place" paragraph, from the rows of ``FORMATS.md`` R11."""
    where = ", and ".join(clauses)
    nowhere = ", ".join(forbidden[:-1]) + f", and {forbidden[-1]}"
    return Block(
        "record",
        f"Record the review in one place: {where}. Record it nowhere else: {nowhere} all fail the"
        f" check. {nothing} Files that you add are ignored.",
        ("R1", "R2", "R4", "R6", "R9", "R11"),
    )


def check_blocks(*, strict: list[str]) -> list[Block]:
    """The pointer to ``FORMATS.md`` and the three strict rules in short."""
    return [
        Block(
            "check",
            "The files are checked automatically against an independently computed answer."
            " FORMATS.md in the workspace publishes every format rule, vocabulary list and"
            " tolerance of that check; read it before you edit. In short:",
            ("R1", "R3", "R5", "R6"),
        ),
        Block("strict", "\n".join(f"- {line}" for line in strict), ("R1", "R3", "R5", "R6")),
    ]
