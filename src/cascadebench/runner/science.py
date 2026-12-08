"""The scientific diagnostic metrics of a trial: reading the verifier's ``science_metrics.json``.

A task's verifier (``tests/test.sh``) writes ``/logs/verifier/science_metrics.json`` next to
``reward.txt``: the strict ``reward``, the diagnostic ``metrics`` (docs/METRICS.md section 3:
CPC, DAC, SAR, UMR, PUI, SCC, E2E; a metric that is undefined by construction is ``null``) and the
per-artifact ``components``.  Harbor keeps it in the trial's ``verifier/`` directory.  The runner
reads it for every accepted trial and puts it into the row of ``results.jsonl``:

``science_file``      ``ok``, ``missing``, ``unparsable``, ``invalid`` (it parsed but is not a
                      metrics document), ``not-applicable`` (the task's verifier does not write
                      one), ``not-run`` (no verifier ran: a trial that hit its cost cap) or
                      ``not-read`` (the trial is not an accepted result)
``science_problem``   why a file that should be there is not usable, or where it disagrees with
                      Harbor's ``reward.txt``; never silent
``science_metrics``   the whole ``metrics`` object, **with ``null`` kept as ``null``, never as 0**
``science_components`` the per-artifact ``components`` object (affected, correct, stale, ...)
``science_reward``    the ``reward`` the scorer put in the file

A task *declares* that it has science metrics when its ``tests/`` directory mentions the file
name; for such a task a missing or unusable file is a recorded problem.  The task's
``[metadata]`` factors (:data:`FACTORS`) are copied into the row as ``task_metadata``, so the
analysis can study how performance changes with them; nothing else of the metadata is copied (it
may be answer-bearing).
"""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

__all__ = [
    "FACTORS",
    "SCIENCE_FILE",
    "ScienceRecord",
    "read_science",
    "science_fields",
    "task_declares_science",
    "task_metadata",
    "task_role",
]

SCIENCE_FILE: Final = "science_metrics.json"

#: ``task.toml`` ``[metadata]`` keys copied into a result row (when present): the role of the task
#: (correction or control) and the recorded difficulty factors.
FACTORS: Final = (
    "correction_required",
    "dependency_depth",
    "correction_form",
    "branches",
    "conclusion_changes",
    "invalid_records",
    "artifact_count",
    "hint_level",
    "tier",
    "domain",
    "arm",
    "difficulty",
    "category",
    "matched_pair",
    # tier T2 of an engine cell (docs/ENGINE.md): vocabularies and counts, never an id or a value
    "register_rows",
    "rows_class",
    "hidden_dependents",
    "hidden_carriers",
    "cache_key",
)
_SCAN_LIMIT: Final = 256 * 1024


@dataclass(frozen=True)
class ScienceRecord:
    """What reading one trial's ``science_metrics.json`` found."""

    status: str
    metrics: dict[str, float | bool | dict[str, float | bool | None] | None] | None = None
    components: dict[str, Any] | None = None
    reward: float | None = None
    problem: str | None = None


@lru_cache(maxsize=256)
def task_declares_science(task_dir: str) -> bool:
    """Whether a task's verifier writes ``science_metrics.json`` (its ``tests/`` names the file)."""
    root = Path(task_dir) / "tests"
    try:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.stat().st_size > _SCAN_LIMIT:
                continue
            try:
                if SCIENCE_FILE in path.read_text(encoding="utf-8", errors="ignore"):
                    return True
            except OSError:
                continue
    except OSError:
        return False
    return False


@lru_cache(maxsize=256)
def _metadata(task_dir: str) -> tuple[tuple[str, Any], ...]:
    try:
        data = tomllib.loads((Path(task_dir) / "task.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    table = data.get("metadata")
    if not isinstance(table, Mapping):
        return ()
    return tuple(
        (key, table[key])
        for key in FACTORS
        if key in table and isinstance(table[key], (str, int, float, bool))
    )


def task_metadata(task_dir: str | Path) -> dict[str, Any]:
    """The whitelisted ``[metadata]`` factors of a task (:data:`FACTORS`), ``{}`` if none."""
    return dict(_metadata(str(task_dir)))


def task_role(metadata: Mapping[str, Any]) -> str | None:
    """``"correction"``, ``"control"`` or ``"clean"`` for a task, else ``None``.

    ``"clean"`` when ``arm = "clean"`` (the third arm of a pair, docs/DECISIONS.md R-2 and
    M4-10): it records ``correction_required = false`` but is not a control, and a consumer of
    the row's ``role`` must not mix it into the controls.  Otherwise the role follows
    ``correction_required``.
    """
    if metadata.get("arm") == "clean":
        return "clean"
    required = metadata.get("correction_required")
    if isinstance(required, bool):
        return "correction" if required else "control"
    return None


def _no_constants(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _scalar(value: Any) -> bool:
    """A number, a boolean or ``null``: what a metric value is made of."""
    return value is None or isinstance(value, bool) or _number(value)


def _metric_value_ok(value: Any) -> bool:
    """A scalar, or one level of ``{name: scalar}`` (a per-file or per-group diagnostic).

    The pipeline family's verifier writes ``claim_correctness_by_file`` this way
    (docs/METRICS.md section 10).  Deeper nesting, lists and strings stay invalid: a metric file
    is data for the analysis, never free text.
    """
    if _scalar(value):
        return True
    return isinstance(value, dict) and all(
        isinstance(name, str) and _scalar(item) for name, item in value.items()
    )


def read_science(
    trial_dir: str | Path, *, declared: bool, harbor_reward: float | None
) -> ScienceRecord:
    """Read ``<trial>/verifier/science_metrics.json``.

    ``declared``: the task's verifier writes the file, so its absence is a problem.
    ``harbor_reward``: the reward Harbor read from ``reward.txt``; a different ``reward`` in the
    file is reported as a problem (the two come from one scorer run and must agree), never
    resolved silently.
    """
    path = Path(trial_dir) / "verifier" / SCIENCE_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if not declared:
            return ScienceRecord("not-applicable")
        return ScienceRecord(
            "missing", problem=f"{SCIENCE_FILE} is missing from the verifier output"
        )
    except OSError as exc:
        return ScienceRecord("missing", problem=f"{SCIENCE_FILE} cannot be read: {exc}")
    try:
        document = json.loads(raw.decode("utf-8"), parse_constant=_no_constants)
    except (ValueError, UnicodeDecodeError) as exc:
        return ScienceRecord("unparsable", problem=f"{SCIENCE_FILE} is not valid JSON: {exc}")
    if not isinstance(document, dict) or not isinstance(document.get("metrics"), dict):
        return ScienceRecord("invalid", problem=f"{SCIENCE_FILE} has no metrics object")
    metrics = document["metrics"]
    bad = sorted(key for key, value in metrics.items() if not _metric_value_ok(value))
    if bad:
        return ScienceRecord(
            "invalid",
            problem=(
                f"metric(s) {bad} are not numbers, booleans or null"
                " (or one level of such values under names)"
            ),
        )
    components = document.get("components")
    problems: list[str] = []
    if components is not None and not isinstance(components, dict):
        problems.append("components is not an object (ignored)")
        components = None
    reward = document.get("reward")
    reward_value = float(reward) if _number(reward) else None
    if reward is not None and reward_value is None:
        problems.append(f"reward {reward!r} is not a number")
    if (
        reward_value is not None
        and harbor_reward is not None
        and not math.isclose(reward_value, harbor_reward, abs_tol=1e-9)
    ):
        problems.append(
            f"the scorer's reward ({reward_value:g}) differs from reward.txt ({harbor_reward:g})"
        )
    return ScienceRecord(
        "ok",
        metrics=dict(metrics),
        components=components,
        reward=reward_value,
        problem="; ".join(problems) or None,
    )


def science_fields(record: ScienceRecord) -> dict[str, Any]:
    """The ``results.jsonl`` fields for one trial (``null`` stays ``null``)."""
    return {
        "science_file": record.status,
        "science_problem": record.problem,
        "science_metrics": record.metrics,
        "science_components": record.components,
        "science_reward": record.reward,
    }
