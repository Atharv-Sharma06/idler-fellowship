"""The preregistration file of ``cb analyze --prereg`` (docs/METRICS.md section 11.5).

A preregistration freezes, before any paid result is looked at, the numbers that decide whether a
pilot's results are *interpretable* and which claims they may license (docs/reviews/
scientific_validity_review.md, P3, P5, P9 and P11).  It is a small TOML file with a **strict
schema**: every key below is required, an unknown key is rejected, and a value of the wrong type
or outside its range is rejected, so a typo can never silently fall back to a default.  The
SHA-256 of the file's bytes is what the report prints and what the project owner records at the
freeze.

This module only reads and validates the file.  It decides nothing about any data: the claim
rules that use these numbers are in :mod:`cascadebench.cli.claims`.
"""

from __future__ import annotations

import hashlib
import math
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

__all__ = [
    "INTERVAL_METHODS",
    "INVALID_POLICIES",
    "PREREG_KEYS",
    "PREREG_SCHEMA",
    "PreregError",
    "Preregistration",
    "describe",
    "load_prereg",
    "parse_prereg",
]

#: The format tag every preregistration file starts with (``schema = "..."``).  It is not a
#: threshold; it says which version of this schema the file follows.
PREREG_SCHEMA: Final = "cascadebench.prereg/1"

#: The only values the policy keys may take.  The primary policy leaves unresolved cells out, the
#: sensitivity policy counts them as failures (docs/ERROR_POLICY.md section 5); the pair is fixed
#: so that the report's two analyses always mean the same thing.
INVALID_POLICIES: Final = ("exclude", "count_as_zero")
#: The only interval the pair-level analysis implements (docs/STATISTICS.md).
INTERVAL_METHODS: Final = ("wilson_effective",)

#: Every key of the file, in the order the template lists them, with its kind.
PREREG_KEYS: Final[dict[str, str]] = {
    "schema": "text",
    "purpose": "text",
    "confidence": "fraction",
    "attempts_per_cell": "count",
    "min_valid_attempts": "count",
    "min_analysable_cell_fraction": "fraction",
    "max_unresolved_infra_fraction": "fraction",
    "support_lower_bound": "fraction",
    "support_min_valid_trials": "count",
    "support_min_pairs": "count",
    "saturation_min_failure_free_pairs": "count",
    "primary_invalid_policy": "choice",
    "sensitivity_invalid_policy": "choice",
    "interval": "choice",
}
_PURPOSE_MAX: Final = 4000
#: For each fraction key: the test a value must pass, and how the message says it.
_FRACTION_RANGES: Final[dict[str, tuple[Callable[[float], bool], str]]] = {
    "confidence": (lambda x: 0.5 <= x <= 0.9999, "between 0.5 and 0.9999"),
    "min_analysable_cell_fraction": (lambda x: 0.0 < x <= 1.0, "above 0 and at most 1"),
    "max_unresolved_infra_fraction": (lambda x: 0.0 <= x < 1.0, "at least 0 and below 1"),
    "support_lower_bound": (lambda x: 0.0 < x < 1.0, "strictly between 0 and 1"),
}


class PreregError(ValueError):
    """A preregistration file is missing, unreadable or does not follow the schema.

    ``problems`` lists every problem found (the file is checked completely, not up to the first
    error), so one run of the command shows everything to fix.
    """

    def __init__(self, source: str, problems: list[str]) -> None:
        self.source = source
        self.problems = list(problems)
        super().__init__(f"{source}: " + "; ".join(problems))


@dataclass(frozen=True)
class Preregistration:
    """The validated thresholds of one preregistration file, with the hash of its bytes."""

    purpose: str
    confidence: float
    attempts_per_cell: int
    min_valid_attempts: int
    min_analysable_cell_fraction: float
    max_unresolved_infra_fraction: float
    support_lower_bound: float
    support_min_valid_trials: int
    support_min_pairs: int
    saturation_min_failure_free_pairs: int
    primary_invalid_policy: str
    sensitivity_invalid_policy: str
    interval: str
    sha256: str
    source: str

    def values(self) -> dict[str, Any]:
        """The thresholds as a JSON-safe mapping (the file's keys, in the template's order)."""
        out: dict[str, Any] = {"schema": PREREG_SCHEMA}
        for key in PREREG_KEYS:
            if key != "schema":
                out[key] = getattr(self, key)
        return out


def _number(value: Any) -> float | None:
    """``value`` as a finite float if it is a TOML integer or float (never a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _check(key: str, kind: str, value: Any, problems: list[str]) -> Any:
    """Validate one value; append a message to ``problems`` and return None when it is wrong."""
    if kind == "text":
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{key} must be a non-empty string")
            return None
        if key == "purpose" and len(value) > _PURPOSE_MAX:
            problems.append(f"{key} is longer than {_PURPOSE_MAX} characters")
            return None
        return value
    if kind == "count":
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            problems.append(f"{key} must be an integer of at least 1, got {value!r}")
            return None
        return value
    if kind == "fraction":
        accepts, shape = _FRACTION_RANGES[key]
        number = _number(value)
        if number is None or not accepts(number):
            problems.append(f"{key} must be a number {shape}, got {value!r}")
            return None
        return number
    allowed = {
        "primary_invalid_policy": ("exclude",),
        "sensitivity_invalid_policy": ("count_as_zero",),
        "interval": INTERVAL_METHODS,
    }[key]
    if value not in allowed:
        problems.append(
            f"{key} must be {' or '.join(repr(a) for a in allowed)} (the only value this version"
            f" of cb analyze implements), got {value!r}"
        )
        return None
    return value


def parse_prereg(raw: bytes, *, source: str = "<preregistration>") -> Preregistration:
    """Validate the bytes of a preregistration file.

    Raises :class:`PreregError` listing every problem: bytes that are not UTF-8 TOML, an unknown
    key, a missing key, a value of the wrong type or outside its range, a ``schema`` tag that is
    not :data:`PREREG_SCHEMA`, and ``min_valid_attempts`` above ``attempts_per_cell`` (no cell
    could ever be analysable).
    """
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PreregError(source, [f"not valid UTF-8 TOML: {exc}"]) from exc
    problems: list[str] = []
    unknown = sorted(set(data) - set(PREREG_KEYS))
    if unknown:
        problems.append(
            f"unknown key(s) {unknown} (the schema is strict; a misspelt key must not fall back to"
            " a default)"
        )
    missing = [key for key in PREREG_KEYS if key not in data]
    if missing:
        problems.append(f"missing key(s) {missing} (every number is written in the file)")
    checked: dict[str, Any] = {}
    for key, kind in PREREG_KEYS.items():
        if key in data:
            checked[key] = _check(key, kind, data[key], problems)
    if "schema" in data and data["schema"] != PREREG_SCHEMA:
        problems.append(f"schema must be {PREREG_SCHEMA!r}, got {data['schema']!r}")
    attempts, minimum = checked.get("attempts_per_cell"), checked.get("min_valid_attempts")
    if isinstance(attempts, int) and isinstance(minimum, int) and minimum > attempts:
        problems.append(
            f"min_valid_attempts ({minimum}) is above attempts_per_cell ({attempts}): no cell"
            " could ever be analysable"
        )
    if problems:
        raise PreregError(source, problems)
    return Preregistration(
        purpose=checked["purpose"].strip(),
        confidence=checked["confidence"],
        attempts_per_cell=checked["attempts_per_cell"],
        min_valid_attempts=checked["min_valid_attempts"],
        min_analysable_cell_fraction=checked["min_analysable_cell_fraction"],
        max_unresolved_infra_fraction=checked["max_unresolved_infra_fraction"],
        support_lower_bound=checked["support_lower_bound"],
        support_min_valid_trials=checked["support_min_valid_trials"],
        support_min_pairs=checked["support_min_pairs"],
        saturation_min_failure_free_pairs=checked["saturation_min_failure_free_pairs"],
        primary_invalid_policy=checked["primary_invalid_policy"],
        sensitivity_invalid_policy=checked["sensitivity_invalid_policy"],
        interval=checked["interval"],
        sha256=hashlib.sha256(raw).hexdigest(),
        source=source,
    )


def load_prereg(path: str | Path) -> Preregistration:
    """Read and validate the preregistration at ``path`` (see :func:`parse_prereg`)."""
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise PreregError(str(target), [f"cannot be read: {exc.strerror or exc}"]) from exc
    return parse_prereg(raw, source=str(target))


def describe(prereg: Preregistration | None) -> Mapping[str, Any]:
    """The ``preregistration`` block of the analysis document (without the run's deviations)."""
    if prereg is None:
        return {
            "status": "exploratory",
            "file": None,
            "sha256": None,
            "values": None,
            "note": (
                "NOT preregistered: exploratory analysis. The thresholds below the report's"
                " configuration table are code defaults, no claim rule is evaluated and no claim"
                " check is printed."
            ),
        }
    return {
        "status": "preregistered",
        "file": prereg.source,
        "sha256": prereg.sha256,
        "values": prereg.values(),
        "note": (
            "The claim rules of docs/METRICS.md section 11.5 are evaluated mechanically with"
            " these numbers. A number changed after results were seen is a different"
            " preregistration (it has a different hash)."
        ),
    }
