"""The T2 mechanisms of docs/ENGINE_DESIGN.md C.1 that do not depend on a scenario.

Standard library only, generator side: nothing here is shipped in a task.  A tier is a parameter set
of the same generator (``Tier`` in ``engine/model.py``); this module holds what the parameters mean:

* **large registers** (``rows_class`` S, M, L): how many rows a register has and how they are shared
  among the trays (:func:`total_positions`, :func:`split_positions`);
* **the stale-cache trap** (``cache_key`` ``name`` or ``name_rows``): :func:`stale_cache` turns a
  shipped analysis script into one that keeps its results in ``cache/`` and silently reuses them
  while the key matches, and :func:`cache_key` is the key the script computes.  The behaviour is
  workspace behaviour, like a build tool's cache: it is described in ``README.md`` and in the
  script (a docstring and the printed line ``using cached results``); ``FORMATS.md`` R12 only says
  that ``cache/`` is never checked;
* **hidden dependents**: the vocabulary of carriers and the discoverability assertion, which
  checks that a search of the workspace for the values that the correction changes finds every
  hidden dependent (:func:`discoverable`).

Everything is a pure function of its arguments; the draws come from the RNG the caller hands in.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import textwrap
from collections.abc import Iterable, Mapping

from cascadebench.generate.engine.model import EngineError

__all__ = [
    "CARRIERS",
    "ROWS_RANGE",
    "cache_key",
    "discoverable",
    "id_width",
    "number_literals",
    "split_positions",
    "stale_cache",
    "total_positions",
]

#: Inclusive range of the number of readings of the register of each rows class
#: (docs/ENGINE_DESIGN.md C.1 a: S 300 to 600, M 600 to 1,200, L 1,200 to 3,000; the classes do not
#: overlap here, a register of exactly 600 or 1,200 rows belongs to the larger class).
ROWS_RANGE: dict[str, tuple[int, int]] = {"S": (300, 599), "M": (600, 1199), "L": (1200, 3000)}
#: The kinds of file that carry a hidden dependent (docs/ENGINE_DESIGN.md C.1).
CARRIERS = ("methods", "export", "readme")
MIN_POSITIONS = 3


def id_width(rows: int) -> int:
    """Digits of a record id: three up to 999 readings (``R042``), four beyond (``R1042``)."""
    return 3 if rows <= 999 else 4


def total_positions(rng: object, rows_class: str, sessions: int) -> int:
    """The number of readings per session of a register of ``rows_class`` (the plants of all trays).

    The register has ``sessions * total`` rows, which lies in ``ROWS_RANGE[rows_class]``; the draw
    is uniform over the totals that fit.
    """
    low, high = ROWS_RANGE[rows_class]
    first, last = math.ceil(low / sessions), high // sessions
    if first > last:
        raise EngineError(f"no register of class {rows_class} with {sessions} sessions")
    return rng.randint(first, last)  # type: ignore[attr-defined, no-any-return]


def split_positions(rng: object, total: int, trays: int) -> list[int]:
    """Share ``total`` plants among ``trays`` trays: every tray has at least ``MIN_POSITIONS``.

    Each tray gets a weight between 0.7 and 1.3 and the plants are shared by the largest remainder,
    so trays differ in size without being absurdly small or large.
    """
    if total < MIN_POSITIONS * trays:
        raise EngineError("too few plants for the trays")
    weights = [0.7 + 0.6 * rng.random() for _ in range(trays)]  # type: ignore[attr-defined]
    spare = total - MIN_POSITIONS * trays
    shares = [spare * w / sum(weights) for w in weights]
    counts = [int(s) for s in shares]
    order = sorted(range(trays), key=lambda i: (-(shares[i] - counts[i]), i))
    for i in order[: spare - sum(counts)]:
        counts[i] += 1
    return [MIN_POSITIONS + c for c in counts]


# ----------------------------------------------------------------------------- the stale cache


def cache_key(names: Iterable[str], rows: int | None = None) -> str:
    """The key of a cached result: the names of the input files and, for ``name_rows``, a row count.

    The key never depends on what the files hold, which is why the cache goes stale when a value
    of an input changes and nothing else does.
    """
    parts = [*names] if rows is None else [*names, str(rows)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def cache_text(script: str, key: str, outputs: Mapping[str, str], rows: int) -> str:
    """The cache file of the baseline workspace: what the wrapped script writes on the baseline inputs.

    ``outputs`` are the generated files of the baseline (path to text), ``rows`` the number of
    data rows of the script's main input (used only by the key ``name_rows``).
    """
    info = _SCRIPTS[script]
    stored = cache_key(info["inputs"], rows if key == "name_rows" else None)
    return json.dumps({"key": stored, "outputs": dict(outputs)}, indent=2, sort_keys=True) + "\n"


_CACHE_PARAGRAPH = """\

Results are cached in {cache}: a run that finds a cached result computed for the same {key_text}
prints "using cached results" and writes that result instead of computing it again. Pass --refresh
to recompute it (the cache is rewritten).
"""

_GROWTH_DOC_OLD = (
    "for the first time, so that metadata.json can name the review.\n"
    '"""\n\nfrom __future__ import annotations\n\nimport argparse\nimport csv\n'
)
_GROWTH_USAGE_OLD = "    python3 analysis_growth.py [--review-id QA-123]\n"
_GROWTH_REBUILD_OLD = """def rebuild(workspace: Path, review_id: str | None = None) -> None:
    def text(name: str) -> str:
        return (workspace / name).read_text(encoding="utf-8")

    config = tomllib.loads(text("config/analysis.toml"))
    metadata = json.loads(text("metadata.json"))
    outputs = derive(
        read_csv(text("data/readings.csv")),
        read_csv(text("data/tray_map.csv")),
        read_csv(text("data/sensor_log.csv")),
        config,
        metadata,
        review_id,
    )
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-id")
    rebuild(Path(__file__).resolve().parent, parser.parse_args().review_id)
"""
_SURVIVAL_DOC_OLD = (
    "part of the shared configuration that it uses. Running it twice, or on unchanged inputs, writes the\n"
    'same bytes.\n"""\n\nfrom __future__ import annotations\n\nimport csv\nimport io\n'
)
_SURVIVAL_USAGE_OLD = "    python3 analysis_survival.py\n"
_SURVIVAL_REBUILD_OLD = """def rebuild(workspace: Path) -> None:
    config = tomllib.loads((workspace / "config" / "analysis.toml").read_text(encoding="utf-8"))
    text = (workspace / "data" / "survival.csv").read_text(encoding="utf-8")
    outputs = derive(list(csv.DictReader(io.StringIO(text, newline=""))), config)
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    rebuild(Path(__file__).resolve().parent)
"""

_CACHE_CODE = '''def cache_key({rows_arg}) -> str:
    """The key of the cached results: the names of the input files{rows_doc}."""
    parts = [*CACHE_INPUTS{rows_part}]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def load_cache(workspace: Path, key: str, refresh: bool) -> dict[str, str] | None:
    """The cached outputs when the cache exists and has this key (and --refresh was not given)."""
    path = workspace / CACHE_FILE
    if refresh or not path.is_file():
        return None
    stored = json.loads(path.read_text(encoding="utf-8"))
    if stored.get("key") != key:
        return None
    print("using cached results")
    return stored["outputs"]


def save_cache(workspace: Path, key: str, outputs: dict[str, str]) -> None:
    path = workspace / CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({{"key": key, "outputs": outputs}}, indent=2, sort_keys=True) + "\\n"
    path.write_text(text, encoding="utf-8")


'''

_GROWTH_REBUILD_NEW = """def rebuild(workspace: Path, review_id: str | None = None, refresh: bool = False) -> None:
    def text(name: str) -> str:
        return (workspace / name).read_text(encoding="utf-8")

    config = tomllib.loads(text("config/analysis.toml"))
    metadata = json.loads(text("metadata.json"))
    readings = read_csv(text("data/readings.csv"))
    key = cache_key({rows_call})
    outputs = load_cache(workspace, key, refresh)
    if outputs is None:
        outputs = derive(
            readings,
            read_csv(text("data/tray_map.csv")),
            read_csv(text("data/sensor_log.csv")),
            config,
            metadata,
            review_id,
        )
        save_cache(workspace, key, outputs)
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-id")
    parser.add_argument("--refresh", action="store_true", help="ignore the cache and rewrite it")
    options = parser.parse_args()
    rebuild(Path(__file__).resolve().parent, options.review_id, options.refresh)
"""
_SURVIVAL_REBUILD_NEW = """def rebuild(workspace: Path, refresh: bool = False) -> None:
    config = tomllib.loads((workspace / "config" / "analysis.toml").read_text(encoding="utf-8"))
    text = (workspace / "data" / "survival.csv").read_text(encoding="utf-8")
    plants = list(csv.DictReader(io.StringIO(text, newline="")))
    key = cache_key({rows_call})
    outputs = load_cache(workspace, key, refresh)
    if outputs is None:
        outputs = derive(plants, config)
        save_cache(workspace, key, outputs)
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="ignore the cache and rewrite it")
    rebuild(Path(__file__).resolve().parent, parser.parse_args().refresh)
"""

_SCRIPTS = {
    "growth": {
        "doc": _GROWTH_DOC_OLD,
        "usage": (
            _GROWTH_USAGE_OLD,
            "    python3 analysis_growth.py [--review-id QA-123] [--refresh]\n",
        ),
        "rebuild": (_GROWTH_REBUILD_OLD, _GROWTH_REBUILD_NEW),
        "inputs": (
            "data/readings.csv",
            "data/tray_map.csv",
            "data/sensor_log.csv",
            "config/analysis.toml",
            "metadata.json",
        ),
        "cache": "cache/growth.json",
        "rows": "len(readings)",
        "rows_noun": "readings",
        "extra_import_after": "import csv\n",
    },
    "survival": {
        "doc": _SURVIVAL_DOC_OLD,
        "usage": (_SURVIVAL_USAGE_OLD, "    python3 analysis_survival.py [--refresh]\n"),
        "rebuild": (_SURVIVAL_REBUILD_OLD, _SURVIVAL_REBUILD_NEW),
        "inputs": ("data/survival.csv", "config/analysis.toml"),
        "cache": "cache/survival.json",
        "rows": "len(plants)",
        "rows_noun": "plants",
        "extra_import_after": "import csv\n",
    },
}


def _once(text: str, old: str, new: str, what: str) -> str:
    if text.count(old) != 1:
        raise EngineError(f"stale_cache: the anchor of {what} is not in the script exactly once")
    return text.replace(old, new)


def stale_cache(source: str, script: str, key: str) -> str:
    """The shipped script ``source`` (``growth`` or ``survival``) with a result cache added.

    The wrapper adds a ``cache/<script>.json`` memo keyed by the names of the input files
    (``key == "name"``) or by their names and the number of rows of the main input
    (``key == "name_rows"``), a ``--refresh`` option and the printed line ``using cached results``.
    It changes nothing else: the shipped T1 scripts are byte copies of the scripts of
    ``fertilizer-pipeline`` 1.0.0, and each anchor below must occur exactly once in them.

    Raises:
        EngineError: an anchor is missing (the script is not the one this wrapper was written for).
    """
    if key not in ("name", "name_rows"):
        raise EngineError(f"unknown cache key {key!r}")
    info = _SCRIPTS[script]
    rows = key == "name_rows"
    text = source
    old_doc = info["doc"]
    key_text = f"input file names{' and the number of ' + info['rows_noun'] if rows else ''}"
    paragraph = textwrap.fill(
        _CACHE_PARAGRAPH.format(cache=info["cache"], key_text=key_text).replace("\n", " ").strip(),
        width=100,
        break_long_words=False,
        break_on_hyphens=False,
    )
    head, _, tail = old_doc.partition('"""\n\nfrom __future__ import annotations\n\n')
    new_doc = head + "\n" + paragraph + '\n"""\n\nfrom __future__ import annotations\n\n' + tail
    imports = "import csv\nimport hashlib\n"
    if script == "survival":
        imports = "import argparse\n" + imports
    new_doc = new_doc.replace("import csv\n", imports, 1)
    text = _once(text, old_doc, new_doc, "the docstring and the imports")
    text = _once(text, *info["usage"], what="the usage line")
    constants = f'CACHE_FILE = "{info["cache"]}"\nCACHE_INPUTS = {tuple(info["inputs"])!r}\n'
    code = _CACHE_CODE.format(
        rows_arg="rows: int" if rows else "",
        rows_doc=f" and the number of {info['rows_noun']}" if rows else "",
        rows_part=", str(rows)" if rows else "",
    )
    new_rebuild = info["rebuild"][1].format(rows_call=info["rows"] if rows else "")
    text = _once(text, info["rebuild"][0], constants + "\n\n" + code + new_rebuild, "rebuild")
    return text


# ----------------------------------------------------------------------------- hidden dependents

_NUMBER = re.compile(r"(?<![0-9A-Za-z_.])[+-]?[0-9]+(?:\.[0-9]+)?(?![0-9A-Za-z_])")


def number_literals(text: str) -> set[str]:
    """The number literals of a text (``96``, ``31.250``), as the strings that a search would find."""
    return set(_NUMBER.findall(text))


def discoverable(
    baseline: Mapping[str, str],
    truth: Mapping[str, str],
    hidden: Iterable[str],
    affected: Iterable[str],
    minimum: int = 2,
) -> dict[str, list[str]]:
    """Check that a search for the old values finds every hidden dependent.

    ``baseline`` and ``truth`` map a path to the text of the workspace before and after the
    correction.  A *changed literal* is a number that an affected artifact states in the baseline
    and no longer states after the correction.  Every hidden dependent must hold at least
    ``minimum`` changed literals in the baseline, so that a search for the old values of the
    affected artifacts finds it (docs/ENGINE_DESIGN.md C.1).

    Returns:
        For each hidden path, the changed literals it holds.

    Raises:
        EngineError: a hidden dependent holds fewer than ``minimum`` changed literals.
    """
    old: set[str] = set()
    for path in affected:
        old |= number_literals(baseline[path]) - number_literals(truth[path])
    found: dict[str, list[str]] = {}
    for path in hidden:
        shared = sorted(number_literals(baseline[path]) & old)
        if len(shared) < minimum:
            raise EngineError(
                f"{path} holds {len(shared)} literals of the old values (need {minimum}): a search "
                "for the values that the correction changes would not find it"
            )
        found[path] = shared
    return found
