"""Fixtures for workspaces with sub-directories: a nested version of the mini workflow.

``NESTED_BASELINE`` / ``NESTED_SOLVED`` are five artifacts in four directories (raw data, statistics,
a summary, a protocol and a configuration), with a reference solution and ``nested_scorer``, a
scorer that reads every artifact by its relative path without following a link in any component
(the way a hardened scorer of a nested workspace must).  Each fault the gates must catch is a flag.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from artifact_fixtures import MINI_SCORER, add_contract

NESTED_BASELINE = {
    "data/raw.csv": "id,value,valid\nr1,10,true\nr2,20,true\nr3,90,true\n",
    "results/stats.json": '{\n  "mean": 40.0,\n  "n": 3\n}\n',
    "docs/summary.md": "# Summary\nMean value: 40.0 over 3 rows.\n",
    "docs/protocol.md": "# Protocol\nExclude invalid rows from every statistic.\n",
    "config/settings.toml": "# settings of the analysis\nddof = 1\n",
}
NESTED_SOLVED = {
    "data/raw.csv": "id,value,valid\nr1,10,true\nr2,20,true\nr3,90,false\n",
    "results/stats.json": '{\n  "mean": 15.0,\n  "n": 2\n}\n',
    "docs/summary.md": "# Summary\nMean value: 15.0 over 2 rows.\n",
    "docs/protocol.md": NESTED_BASELINE["docs/protocol.md"],
    "config/settings.toml": NESTED_BASELINE["config/settings.toml"],
}

#: Reads one artifact by relative path; every directory component is opened without following a
#: link, so a linked directory is refused.
NESTED_READ = """def read(directory, name):
    try:
        parts = name.split("/")
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        os.close(fd)
        with os.fdopen(leaf, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                return None
            return stream.read(65537).decode("utf-8")
    except (OSError, ValueError):
        return None


"""
#: The fault of a scorer that follows a linked directory (and any link below it).
NESTED_FOLLOWING_READ = """def read(directory, name):
    try:
        return (Path(directory) / name).read_text()
    except (OSError, ValueError):
        return None


"""


def nested_scorer(
    *flags: str,
    baseline: Mapping[str, str] = NESTED_BASELINE,
    solved: Mapping[str, str] = NESTED_SOLVED,
) -> str:
    """The mini scorer for the nested workflow (artifacts are named by relative path).

    Flags, besides those of ``mini_scorer``: ``ignore-protocol`` leaves ``docs/protocol.md``
    unjudged, ``follow-links`` reads through a linked directory, ``wrong-number-ok`` accepts any
    mean in ``results/stats.json`` (a scorer blind to one *changed* value).
    """
    source = MINI_SCORER
    for old, new in (
        ("data.csv", "data/raw.csv"),
        ("stats.json", "results/stats.json"),
        ("summary.md", "docs/summary.md"),
        ("protocol.md", "docs/protocol.md"),
    ):
        source = source.replace(f'"{old}"', f'"{new}"')
    source = source.replace(
        "except (ValueError, ZeroDivisionError, IndexError, TypeError):",
        "except (ValueError, ZeroDivisionError, IndexError, TypeError, RecursionError):",
    )
    head, _sep, tail = source.partition("def read(directory, name):")
    _skipped, _sep, rest = tail.partition("def lines(text):")
    reader = NESTED_FOLLOWING_READ if "follow-links" in flags else NESTED_READ
    source = head + reader + "def lines(text):" + rest
    if "wrong-number-ok" in flags:
        # The corrected statistics are compared with the number blanked out of both sides.
        source = source.replace(
            "correct = {name: candidate[name] == SOLVED[name] for name in checked}",
            "import re\n"
            "def blank(text):\n"
            "    return re.sub(r'\"mean\": [0-9.]+', '\"mean\": 0', text) if text else text\n"
            "correct = {name: (blank(candidate[name]) == blank(SOLVED[name]) if name == "
            "'results/stats.json' else candidate[name] == SOLVED[name]) for name in checked}",
        )
    return (
        source.replace("@@BASELINE@@", repr(json.dumps(dict(baseline))))
        .replace("@@SOLVED@@", repr(json.dumps(dict(solved))))
        .replace("@@FLAGS@@", repr(list(flags)))
    )


def add_nested_contract(
    task: Path, *, workspace: Mapping[str, str], solve: str, scorer: str
) -> Path:
    """``add_contract`` for artifacts named by relative path: the directories are made first."""
    base = task / "environment" / "workspace"
    for name in workspace:
        (base / name).parent.mkdir(parents=True, exist_ok=True)
    return add_contract(task, workspace=workspace, solve=solve, scorer=scorer)
