"""``solve.sh`` skeletons, step renderers and the generic negative-control operators.

Standard library only.  An *oracle* is a list of :class:`Step` objects (a correction's edit, the
scenario's rebuild and document steps); this module turns the list into a Bash script that follows
the instruction and never reads the hidden reference.  A *negative control* is a plausible wrong or
partial answer: the oracle with one step left out, replaced or followed by a harmful one.  The
operators here are generic (they act on paths and claim ids, not on a scenario); a cell composes
them with its correction's named wrong routes and the validation gate T04a requires every one to
score below full reward in a real trial.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence

from cascadebench.generate.engine.model import Step

__all__ = [
    "HEAD",
    "add_csv_column",
    "append_line",
    "bump_csv_cell",
    "drop_claim",
    "flip_word",
    "remove_file",
    "render_script",
    "render_step",
    "replace_claim",
    "replace_text",
]

HEAD = '#!/bin/bash\nset -euo pipefail\nworkspace="${CASCADEBENCH_WORKSPACE:-/app/workspace}"\n'


def render_step(step: Step) -> str:
    """One step as Bash: a shell line, or a Python program run with ``python3 -I`` on the workspace."""
    if step.shell:
        return step.code.rstrip("\n") + "\n"
    arguments = "".join(" " + shlex.quote(a) for a in step.args)
    return f"python3 -I - \"$workspace\"{arguments} <<'PYTHON'\n{step.code}PYTHON\n"


def render_script(steps: Sequence[Step]) -> str:
    """The whole ``solve.sh`` (or a negative control): the head and the steps in order."""
    return HEAD + "".join(render_step(step) for step in steps)


# ----------------------------------------------------------------------------- operators

_REWRITE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
old, new = sys.argv[3], sys.argv[4]
text = path.read_text(encoding="utf-8")
if old not in text:
    raise SystemExit(f"{old!r} not found in {path}")
path.write_text(text.replace(old, new, 1), encoding="utf-8")
"""
_DROP_LINE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
lines = path.read_text(encoding="utf-8").split("\n")
kept = [line for line in lines if not line.startswith(sys.argv[3])]
if len(kept) == len(lines):
    raise SystemExit("no line starts with " + sys.argv[3])
path.write_text("\n".join(kept), encoding="utf-8")
"""
_REPLACE_LINE = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
lines = path.read_text(encoding="utf-8").split("\n")
out = [sys.argv[4] if line.startswith(sys.argv[3]) else line for line in lines]
if out == lines:
    raise SystemExit("no line starts with " + sys.argv[3])
path.write_text("\n".join(out), encoding="utf-8")
"""
_FLIP_WORD = r"""import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
first, second = sys.argv[4], sys.argv[5]
lines = path.read_text(encoding="utf-8").split("\n")
for index, line in enumerate(lines):
    if line.startswith(sys.argv[3]):
        if first in line:
            lines[index] = line.replace(first, second, 1)
        else:
            lines[index] = line.replace(second, first, 1)
        break
else:
    raise SystemExit("claim not found")
path.write_text("\n".join(lines), encoding="utf-8")
"""
_BUMP = r"""import csv
import io
import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"), newline="")))
cell = rows[1][-1]
rows[1][-1] = str(int(cell) + 1) if cell.lstrip("-").isdigit() else cell + "x"
out = io.StringIO(newline="")
csv.writer(out, lineterminator="\n").writerows(rows)
path.write_text(out.getvalue(), encoding="utf-8")
"""
_ADD_COLUMN = r"""import csv
import io
import sys
from pathlib import Path

path = Path(sys.argv[1]) / sys.argv[2]
rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"), newline="")))
rows[0].append(sys.argv[3])
for row in rows[1:]:
    row.append("")
out = io.StringIO(newline="")
csv.writer(out, lineterminator="\n").writerows(rows)
path.write_text(out.getvalue(), encoding="utf-8")
"""


def append_line(path: str, text: str) -> Step:
    """Append a line to a file (a note, a digit in prose, an edit of a script)."""
    return Step("append-line", f'echo {shlex.quote(text)} >> "$workspace/{path}"', shell=True)


def remove_file(path: str) -> Step:
    """Delete a file of the workspace."""
    return Step("remove-file", f'rm -- "$workspace/{path}"', shell=True)


def replace_text(path: str, old: str, new: str) -> Step:
    """Replace the first occurrence of ``old`` in a file (fails if there is none)."""
    return Step("replace-text", _REWRITE, (path, old, new))


def drop_claim(path: str, claim_id: str) -> Step:
    """Delete the claim line of ``claim_id``."""
    return Step("drop-claim", _DROP_LINE, (path, f"- [claim:{claim_id}]"))


def replace_claim(path: str, claim_id: str, sentence: str) -> Step:
    """Replace the claim line of ``claim_id`` by another sentence (a grammar drift)."""
    return Step(
        "replace-claim",
        _REPLACE_LINE,
        (path, f"- [claim:{claim_id}]", f"- [claim:{claim_id}] {sentence}"),
    )


def flip_word(path: str, claim_id: str, first: str, second: str) -> Step:
    """Swap one word of a claim line for its opposite (``higher`` for ``lower``)."""
    return Step(
        "flip-word",
        _FLIP_WORD,
        (path, f"- [claim:{claim_id}] ", f" {first} than", f" {second} than"),
    )


def bump_csv_cell(path: str) -> Step:
    """Change the last cell of the first data row of a CSV file (an edit of an unaffected input)."""
    return Step("bump-csv-cell", _BUMP, (path,))


def add_csv_column(path: str, name: str) -> Step:
    """Add an empty column to a CSV file (a recording that the formats forbid)."""
    return Step("add-csv-column", _ADD_COLUMN, (path, name))
