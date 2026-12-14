"""Deterministic semantic edits of one line of a text artifact (gate T04c).

An *unnecessary modification* is a change to something the reference solution leaves alone.  To
build one without knowing the artifact's format, a single line that the reference solution keeps
is changed so that its meaning changes a lot: a number on the line becomes three times itself plus
seven (a change far outside any numeric tolerance, in the same number format), and a line with no
number gets a different first letter in its longest word.  The result is still a plausible text
(valid JSON stays valid JSON, a CSV row stays a row), so a scorer has to judge its content rather
than reject it as malformed.

:func:`plan_edits` (version 1 of the gate) edits the last number of the first and the last numeric
line of an artifact; a scorer that was blind to any other line passed.  :func:`plan_all_edits`
(version 2) edits every eligible line (its last number, or a word) and samples evenly when an
artifact has more such lines than the cap.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Final

__all__ = [
    "LineEdit",
    "TokenEdit",
    "changed_token_edits",
    "edit_line",
    "plan_all_edits",
    "plan_edits",
    "preserved_lines",
]

_NUMBER: Final = re.compile(r"-?\d+(?:\.\d+)?")
_WORD: Final = re.compile(r"[A-Za-z]{4,}")
_CANARY: Final = "cascadebench-canary"
_NUMBERS_PER_LINE: Final = 12


@dataclass(frozen=True)
class LineEdit:
    """One edit: line ``index`` (0-based) of the text, ``before`` replaced by ``after``."""

    index: int
    before: str
    after: str


def _triple_and_seven(found: re.Match[str]) -> str:
    token = found.group()
    if "." in token:
        decimals = len(token.split(".", 1)[1])
        return f"{float(token) * 3 + 7:.{decimals}f}"
    return str(int(token) * 3 + 7)


def _word_edit(line: str) -> str | None:
    words = list(_WORD.finditer(line))
    if not words:
        return None
    word = max(words, key=lambda match: (len(match.group()), -match.start()))
    letter = "q" if word.group()[0].lower() != "q" else "z"
    return line[: word.start()] + letter + line[word.start() + 1 :]


def edit_line(line: str) -> str | None:
    """The line with its meaning changed, or None when it has no number and no long word."""
    numbers = list(_NUMBER.finditer(line))
    if numbers:
        found = numbers[-1]
        return line[: found.start()] + _triple_and_seven(found) + line[found.end() :]
    return _word_edit(line)


def line_variants(line: str) -> list[str]:
    """Every single-number edit of the line (the first :data:`_NUMBERS_PER_LINE` numbers), or its
    one word edit when it has no number; empty when it has neither."""
    numbers = list(_NUMBER.finditer(line))[:_NUMBERS_PER_LINE]
    if numbers:
        return [
            line[: found.start()] + _triple_and_seven(found) + line[found.end() :]
            for found in numbers
        ]
    edited = _word_edit(line)
    return [] if edited is None else [edited]


def _eligible(
    lines: list[str], keep: set[str] | None, preserved: set[int] | None = None
) -> list[int]:
    found = []
    for index, line in enumerate(lines):
        if not line.strip() or _CANARY in line:
            continue
        if keep is not None and line not in keep:
            continue
        if preserved is not None and index not in preserved:
            continue
        if edit_line(line) is not None:
            found.append(index)
    return found


def preserved_lines(baseline: str, solved: str) -> set[int]:
    """The lines of ``solved`` (0-based) that the reference solution kept from ``baseline``.

    The two texts are aligned line by line with ``difflib`` (no junk heuristic); a line is preserved
    only where it lies inside a block that the alignment found equal, at its own place.  A line whose
    text merely occurs somewhere in the baseline is not preserved for that: in a statistics file the
    line ``"n": 24,`` can belong to one group in the baseline and to another, changed group in the
    solution, and editing the changed one is a wrong update, not an unnecessary modification
    (gate T04c version 5; version 4 tested membership in the set of baseline lines).
    """
    old, new = baseline.split("\n"), solved.split("\n")
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return {
        j
        for tag, _i1, _i2, j1, j2 in matcher.get_opcodes()
        if tag == "equal"
        for j in range(j1, j2)
    }


def plan_edits(text: str, *, keep: set[str] | None = None, limit: int = 2) -> list[LineEdit]:
    """Up to ``limit`` edits of lines of ``text`` (only lines in ``keep`` when given).

    Lines with a number come first (the first and the last of them), then the first line with a
    long word.  The same text always gives the same edits.
    """
    lines = text.split("\n")
    eligible = _eligible(lines, keep)
    with_number = [i for i in eligible if _NUMBER.search(lines[i])]
    chosen: list[int] = []
    for index in [
        *with_number[:1],
        *with_number[-1:],
        *[i for i in eligible if i not in with_number][:1],
    ]:
        if index not in chosen:
            chosen.append(index)
    edits = []
    for index in chosen[:limit]:
        after = edit_line(lines[index])
        if after is not None and after != lines[index]:
            edits.append(LineEdit(index, lines[index], after))
    return edits


@dataclass(frozen=True)
class TokenEdit:
    """One edit of one token that the correction changed: ``before`` becomes ``after`` at
    characters ``start`` to ``end`` of line ``index`` (0-based) of the corrected text."""

    index: int
    start: int
    end: int
    before: str
    after: str
    line: str
    #: ``flip``: a direction word replaced by its opposite (a well-formed wrong conclusion);
    #: ``edit``: a number tripled and increased by seven, or a word's first letter changed.
    kind: str = "edit"

    @property
    def edited_line(self) -> str:
        return self.line[: self.start] + self.after + self.line[self.end :]


_TOKEN: Final = re.compile(r"-?\d+(?:\.\d+)?|[A-Za-z]{3,}")


#: Direction words and their opposites: swapping one gives a well-formed, wrong conclusion.
_OPPOSITES: Final = {
    "higher": "lower",
    "increase": "decrease",
    "increases": "decreases",
    "increased": "decreased",
    "above": "below",
    "more": "less",
    "greater": "smaller",
    "positive": "negative",
}
_OPPOSITES.update({value: key for key, value in list(_OPPOSITES.items())})


def _edit_token(token: str) -> tuple[str, str] | None:
    """``(edited token, kind)`` with the token's meaning changed, or None.

    A direction word becomes its opposite; any other number is tripled and increased by seven and
    any other word gets another first letter.
    """
    if token[:1].isdigit() or token[:1] == "-":
        found = _NUMBER.fullmatch(token)
        return None if found is None else (_triple_and_seven(found), "edit")
    opposite = _OPPOSITES.get(token.lower())
    if opposite is not None:
        return (opposite.capitalize() if token[0].isupper() else opposite), "flip"
    letter = "q" if token[0].lower() != "q" else "z"
    return letter + token[1:], "edit"


def _tokens(line: str) -> list[re.Match[str]]:
    return list(_TOKEN.finditer(line))


def _changed_in_pair(before: str, after: str) -> list[re.Match[str]]:
    """Tokens of ``after`` that the correction changed with respect to its counterpart ``before``."""
    old = [m.group() for m in _tokens(before)]
    new = _tokens(after)
    matcher = difflib.SequenceMatcher(None, old, [m.group() for m in new], autojunk=False)
    changed: list[re.Match[str]] = []
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            changed += new[j1:j2]
    return changed


def changed_token_edits(baseline: str, solved: str, *, limit: int = 40) -> list[TokenEdit]:
    """One edit for every token of ``solved`` that differs from ``baseline``: the values the
    correction produced.

    Lines are aligned with ``difflib`` (a line of ``solved`` that has a counterpart of at least
    half its text in a replaced block is compared token by token with it, a new line has every
    token changed); each changed number or word is edited on its own.  A value the correction
    changed is by definition one the scorer must judge, so, unlike an edit of a preserved line,
    this never reaches text a family leaves free.  With more than ``limit`` edits the plan is
    thinned out evenly (first and last kept).  The same texts always give the same edits.
    """
    old_lines, new_lines = baseline.split("\n"), solved.split("\n")
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    edits: list[TokenEdit] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("equal", "delete"):
            continue
        for j in range(j1, j2):
            line = new_lines[j]
            if not line.strip() or _CANARY in line:
                continue
            counterpart = None
            if tag == "replace":
                options = [
                    (difflib.SequenceMatcher(None, old_lines[i], line).ratio(), i)
                    for i in range(i1, i2)
                ]
                best = max(options, default=(0.0, -1))
                counterpart = old_lines[best[1]] if best[0] >= 0.5 else None
            found = _tokens(line) if counterpart is None else _changed_in_pair(counterpart, line)
            for match in found:
                edited = _edit_token(match.group())
                if edited is not None and edited[0] != match.group():
                    after, kind = edited
                    edits.append(
                        TokenEdit(j, match.start(), match.end(), match.group(), after, line, kind)
                    )
    if len(edits) <= limit:
        return edits
    if limit < 2:
        return edits[:limit]
    return [edits[round(k * (len(edits) - 1) / (limit - 1))] for k in range(limit)]


def plan_all_edits(
    text: str,
    *,
    keep: set[str] | None = None,
    preserved: set[int] | None = None,
    limit: int = 80,
    per_number: bool = False,
) -> list[LineEdit]:
    """One edit of every eligible line (:func:`edit_line`: its last number, or a word).

    ``keep`` limits the lines to those whose text is in it, ``preserved`` to those at the given
    positions (:func:`preserved_lines`).
    With ``per_number`` every number of the line is edited in turn instead (a word edit for a
    line without numbers); that also reaches presentation values a scorer may leave free on
    purpose (a colour, the position of an axis title), so the gate does not use it.  With more
    than ``limit`` edits the plan is thinned out evenly (always keeping the first and the last),
    so that every region of the artifact is still sampled.  The same text always gives the same
    edits.
    """
    lines = text.split("\n")
    edits = [
        LineEdit(index, lines[index], after)
        for index in _eligible(lines, keep, preserved)
        for after in (
            line_variants(lines[index]) if per_number else [edit_line(lines[index]) or ""]
        )
        if after and after != lines[index]
    ]
    if len(edits) <= limit:
        return edits
    if limit < 2:
        return edits[:limit]
    return [edits[round(k * (len(edits) - 1) / (limit - 1))] for k in range(limit)]
