"""Zero-cost scripted baseline policies for the fertilizer family (version 1.2.0).

Three scripts that stand in for an agent, so that the floor of every score is measured rather
than guessed (docs/FIRST_ENVIRONMENT.md section "Scripted baselines").  They are not negative
controls: a negative control is a wrong answer that must score 0, and ``prompt-template`` is
meant to score 1, so they are written outside the task directories and outside ``controls/``
(the validation gates treat every file there as a wrong answer).  They are the same bytes for every
instance, because each one reads only what an agent sees:

* the workspace (``$CASCADEBENCH_WORKSPACE``, default ``/app/workspace``);
* the instruction text (``$CASCADEBENCH_INSTRUCTION``, a file; default: ``instruction.md`` beside
  the script), as Harbor hands it to an agent, that is, without the canary comment.

They never read the reference, the scorer, the solution or the controls.  Two of them must run
the workspace's program: it is found by listing the workspace (the only ``*.py`` file), and its
review-id option is found with ``--help``, so that the hint level of the instruction (which may
not mention either) changes nothing for them.

``rerun-only``
    Re-run the program and change nothing else.  Reward 1 on a control, 0 on a correction.
``prompt-template``
    The answer of a fixed template for this prompt: regex-parse the invalid record ids and the
    review id from the instruction, set ``valid=false`` for those records, run the program with the
    review id.  Reward 1 on both arms; it needs no understanding, only the prompt's format.
``outlier-rule``
    Ignore the review: set ``valid=false`` for every reading that lies more than three sample SDs
    from the mean of the other readings of its treatment, then re-run the program (with the review
    id, read from the instruction, when it excluded something).  Right only by accident.  The
    deviation is measured from the *other* readings because the textbook rule (three sample SDs
    from the mean of all the readings of the group) cannot fire with eight readings: no reading can
    lie more than (n - 1) / sqrt(n) = 2.47 sample SDs from the mean of its own group (Samuelson's
    inequality), so that rule would be ``rerun-only`` under another name.

``python -m cascadebench.generate.families.fertilizer_baselines DIRECTORY`` writes the scripts.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

#: The environment variables of the scripts.
WORKSPACE_ENV = "CASCADEBENCH_WORKSPACE"
INSTRUCTION_ENV = "CASCADEBENCH_INSTRUCTION"
OUTLIER_SDS = 3.0

_SHEBANG = "#!/bin/bash\n"
_PRELUDE = f"""set -euo pipefail
workspace="${{{WORKSPACE_ENV}:-/app/workspace}}"
instruction="${{{INSTRUCTION_ENV}:-$(dirname "$0")/instruction.md}}"
"""

RERUN_ONLY = (
    _SHEBANG
    + """# Baseline policy rerun-only: run the workspace's program and change nothing else.
# It reads neither the instruction nor the review. Expected: reward 1 on a control, 0 on a correction.
"""
    + _PRELUDE
    + """cd "$workspace"
shopt -s nullglob
programs=(./*.py)
[ "${#programs[@]}" -eq 1 ] || { echo "rerun-only: expected one python file in the workspace" >&2; exit 2; }
python3 -I "${programs[0]}"
"""
)

# Shared by the two scripts that edit the register: find the program, run it with its review-id
# option (found with --help, so that the instruction need not name it), and write data.csv.
_PYTHON_COMMON = """
import csv
import re
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
text = Path(sys.argv[2]).read_text(encoding="utf-8")
review = re.search(r"\\*\\*Quality review ([^*\\s]+)\\*\\*", text)
review_id = review.group(1) if review else None
with (root / "data.csv").open(newline="", encoding="utf-8") as source:
    reader = csv.DictReader(source)
    fields = reader.fieldnames
    rows = list(reader)


def run_program(review_id):
    programs = sorted(root.glob("*.py"))
    if len(programs) != 1:
        raise SystemExit("expected one python file in the workspace")
    command = [sys.executable, "-I", str(programs[0])]
    if review_id:
        usage = subprocess.run(
            [*command, "--help"], capture_output=True, text=True, check=True
        ).stdout
        option = re.search(r"--[a-z][a-z-]*id\\b", usage)
        if option is None:
            raise SystemExit("the program has no option for a review id")
        command += [option.group(0), review_id]
    subprocess.run(command, check=True)


def exclude(record_ids):
    for row in rows:
        if row["record_id"] in record_ids:
            row["valid"] = "false"
    with (root / "data.csv").open("w", newline="", encoding="utf-8") as destination:
        writer = csv.DictWriter(destination, fieldnames=fields, lineterminator="\\n")
        writer.writeheader()
        writer.writerows(rows)

"""

_PROMPT_TEMPLATE_BODY = """
# the records the review names, in backticks, that the register holds
known = {row["record_id"] for row in rows}
named = [i for i in re.findall(r"`([A-Z][0-9]{2})`", text) if i in known]
if named:
    exclude(set(named))
run_program(review_id if named else None)
"""

_OUTLIER_BODY = f"""
import statistics

flagged = set()
for treatment in sorted({{row["treatment"] for row in rows}}):
    group = [row for row in rows if row["treatment"] == treatment and row["valid"] == "true"]
    for row in group:
        others = [int(r["growth_mm"]) for r in group if r is not row]
        spread = statistics.stdev(others)
        if spread > 0 and abs(int(row["growth_mm"]) - statistics.fmean(others)) > {OUTLIER_SDS} * spread:
            flagged.add(row["record_id"])
if flagged:
    exclude(flagged)
run_program(review_id if flagged else None)
"""


def _python_script(description: str, body: str) -> str:
    return (
        _SHEBANG
        + description
        + _PRELUDE
        + 'python3 -I - "$workspace" "$instruction" <<\'PYTHON\''
        + _PYTHON_COMMON
        + body
        + "PYTHON\n"
    )


PROMPT_TEMPLATE = _python_script(
    """# Baseline policy prompt-template: parse the invalid record ids and the review id out of the
# instruction with regular expressions, mark those records valid=false, run the program with the
# review id. Reads only the workspace and the instruction. Expected: reward 1 on both arms.
""",
    _PROMPT_TEMPLATE_BODY,
)
OUTLIER_RULE = _python_script(
    f"""# Baseline policy outlier-rule: mark valid=false every reading more than {OUTLIER_SDS:g} sample SDs from the
# mean of the other readings of its treatment, then run the program. It ignores what the review
# says (it reads only the review id, for the metadata). Right only by accident.
""",
    _OUTLIER_BODY,
)

#: Policy name -> script text.
BASELINES = {
    "rerun-only": RERUN_ONLY,
    "prompt-template": PROMPT_TEMPLATE,
    "outlier-rule": OUTLIER_RULE,
}


def baseline_scripts() -> dict[str, bytes]:
    """The scripts, by policy name, as bytes."""
    return {name: text.encode() for name, text in BASELINES.items()}


def write_baselines(directory: Path) -> list[Path]:
    """Write ``<name>.sh`` for every policy into ``directory`` (executable); return the paths."""
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, content in baseline_scripts().items():
        path = directory / f"{name}.sh"
        path.write_bytes(content)
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: python -m cascadebench.generate.families.fertilizer_baselines DIRECTORY")
        return 2
    for path in write_baselines(Path(arguments[0])):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
