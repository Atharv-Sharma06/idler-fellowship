"""Artifact-scorer fixtures: small tasks that follow the host-callable scorer contract.

``add_contract`` writes ``environment/workspace/``, ``solution/solve.sh`` and ``tests/score.py``
into a task made by the ``make_task`` fixture.  ``ROBUST_SCORER`` is a correct, hardened scorer
for one JSON artifact; ``MINI`` is a four-artifact workflow (raw data, statistics, summary and an
unaffected protocol) with a reference solution and a scorer that reports the documented
metrics.  Each fault the gates must catch is a one-line change of one of these.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

# --------------------------------------------------------------------------- one JSON artifact

ROBUST_SCORER = """import json
import os
import stat
import sys
from pathlib import Path


def load(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096:
            raise ValueError("unacceptable file")
        return json.loads(stream.read(4097).decode("utf-8"))


try:
    data = load(Path(sys.argv[1]) / "value.json")
except (ValueError, OSError, RecursionError):
    data = None
reward = float(type(data) is int and data == 7)
print(json.dumps({"reward": reward}))
"""

VALUE_SOLVE = 'printf "7\\n" > "$CASCADEBENCH_WORKSPACE/value.json"\n'


def add_contract(task: Path, *, workspace: Mapping[str, str], solve: str, scorer: str) -> Path:
    """Add the artifact-scorer contract to a task directory; returns ``environment/workspace``."""
    directory = task / "environment" / "workspace"
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in workspace.items():
        (directory / name).write_text(text)
    (task / "solution" / "solve.sh").write_text(solve)
    (task / "tests" / "score.py").write_text(scorer)
    if "score.py" not in (task / "tests" / "test.sh").read_text():
        # The verifier script of the contract runs the scorer; the fixture's own checks stay below.
        (task / "tests" / "test.sh").write_text(
            "#!/bin/bash\n"
            "python3 -I /tests/score.py /app/workspace > /logs/verifier/science_metrics.json "
            "|| exit 1  # verifier-broken\n"
            "echo \"$(python3 -I -c 'import json;print(json.load(open("
            '"/logs/verifier/science_metrics.json"))["reward"])\')" > /logs/verifier/reward.txt\n'
        )
    return directory


def set_metadata(task: Path, **values: object) -> None:
    """Append ``[metadata]`` values to task.toml (booleans and strings only)."""
    lines = ["", "[metadata]"]
    for key, value in values.items():
        text = str(value).lower() if isinstance(value, bool) else f'"{value}"'
        lines.append(f"{key} = {text}")
    path = task / "task.toml"
    path.write_text(path.read_text() + "\n".join(lines) + "\n")


# --------------------------------------------------------------------------- the mini workflow

MINI_BASELINE = {
    "data.csv": "id,value,valid\nr1,10,true\nr2,20,true\nr3,90,true\n",
    "stats.json": '{\n  "mean": 40.0,\n  "n": 3\n}\n',
    "summary.md": "# Summary\nMean value: 40.0 over 3 rows.\n",
    "protocol.md": "# Protocol\nExclude invalid rows from every statistic.\n",
}
MINI_SOLVED = {
    "data.csv": "id,value,valid\nr1,10,true\nr2,20,true\nr3,90,false\n",
    "stats.json": '{\n  "mean": 15.0,\n  "n": 2\n}\n',
    "summary.md": "# Summary\nMean value: 15.0 over 2 rows.\n",
    "protocol.md": MINI_BASELINE["protocol.md"],
}


def mini_solve(
    solved: Mapping[str, str] = MINI_SOLVED, baseline: Mapping[str, str] = MINI_BASELINE
) -> str:
    """A reference solution that writes the files that differ from the baseline."""
    lines = [
        "#!/bin/bash",
        "set -euo pipefail",
        'workspace="${CASCADEBENCH_WORKSPACE:-/app/workspace}"',
    ]
    for name, text in solved.items():
        if baseline.get(name) == text:
            continue
        lines += [f"cat > \"$workspace/{name}\" <<'CB_EOF'", text.rstrip("\n"), "CB_EOF"]
    return "\n".join(lines) + "\n"


MINI_SCORER = """import json
import os
import stat
import sys
from pathlib import Path

BASELINE = json.loads(@@BASELINE@@)
SOLVED = json.loads(@@SOLVED@@)
FLAGS = set(@@FLAGS@@)


def read(directory, name):
    try:
        fd = os.open(Path(directory) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                return None
            return stream.read(65537).decode("utf-8")
    except (OSError, ValueError):
        return None


def lines(text):
    return [line for line in (text or "").splitlines() if line.strip()]


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


directory = sys.argv[1]
candidate = {name: read(directory, name) for name in SOLVED}
IGNORED = {"summary.md"} if "ignore-summary" in FLAGS else {"protocol.md"} if "ignore-protocol" in FLAGS else set()
checked = [name for name in SOLVED if name not in IGNORED]
correct = {name: candidate[name] == SOLVED[name] for name in checked}
affected = [name for name in SOLVED if BASELINE[name] != SOLVED[name]]
stale = [name for name in affected if candidate[name] == BASELINE[name]]
unchanged_facts = {}
for name in SOLVED:
    unchanged_facts[name] = [line for line in lines(SOLVED[name]) if line in lines(BASELINE[name])]
scope = [name for name in SOLVED if unchanged_facts[name]]
preserved = {name: [l for l in unchanged_facts[name] if l in lines(candidate[name])] for name in scope}
modified = [name for name in scope if len(preserved[name]) < len(unchanged_facts[name])]
rows = [line.split(",") for line in lines(candidate["data.csv"])[1:]]
consistent = False
try:
    values = [float(r[1]) for r in rows if r[2] == "true"]
    consistent = (
        candidate["stats.json"] is not None
        and json.loads(candidate["stats.json"]) == {"mean": sum(values) / len(values), "n": len(values)}
        and f"Mean value: {sum(values) / len(values)} over {len(values)} rows." in (candidate["summary.md"] or "")
    )
except (ValueError, ZeroDivisionError, IndexError, TypeError):
    pass
metrics = {
    "correction_propagation_completeness": fraction(sum(correct[n] for n in affected if n in correct), len(affected)),
    "stale_artifact_rate": fraction(len(stale), len(affected)),
    "unnecessary_modification_rate": fraction(len(modified), len(scope)),
    "preservation_of_unaffected_information": fraction(
        sum(len(v) for v in preserved.values()), sum(len(v) for v in unchanged_facts.values())
    ),
    "end_to_end_workflow_consistency": consistent,
}
if "frozen-metrics" in FLAGS:
    metrics = {"stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0}
if "unnecessary-not-flagged" in FLAGS:
    metrics["unnecessary_modification_rate"] = 0.0
    metrics["preservation_of_unaffected_information"] = 1.0
if "stale-not-flagged" in FLAGS:
    metrics["stale_artifact_rate"] = 0.0
    metrics["correction_propagation_completeness"] = 1.0
    metrics["end_to_end_workflow_consistency"] = True
result = {"reward": int(all(correct.values()))}
if "partial-credit" in FLAGS:
    result = {"reward": sum(correct.values()) / len(correct)}
if "no-metrics" not in FLAGS:
    result["metrics"] = metrics
print(json.dumps(result))
"""


def mini_scorer(
    *flags: str,
    baseline: Mapping[str, str] = MINI_BASELINE,
    solved: Mapping[str, str] = MINI_SOLVED,
) -> str:
    import json

    return (
        MINI_SCORER.replace("@@BASELINE@@", repr(json.dumps(dict(baseline))))
        .replace("@@SOLVED@@", repr(json.dumps(dict(solved))))
        .replace("@@FLAGS@@", repr(list(flags)))
    )
