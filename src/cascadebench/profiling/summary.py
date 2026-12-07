"""Order statistics for resource samples and trial timings.

Every summary is computed from the raw values only: no smoothing, no outlier
removal.  Percentiles use linear interpolation between the two nearest ranks
(the default method of ``numpy.percentile``), so ``p50`` of ``[1, 2, 3, 4]``
is 2.5 and ``p95`` is 3.85.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

__all__ = [
    "NON_METRIC_FIELDS",
    "MetricSummary",
    "percentile",
    "summarize",
    "summarize_records",
]

#: Record fields that describe a sample rather than measure something.
NON_METRIC_FIELDS = frozenset({"t_unix", "t_rel_s", "source", "error", "label", "event"})


@dataclass(frozen=True)
class MetricSummary:
    """Count, mean, median, 95th percentile, minimum and maximum of one metric."""

    n: int
    mean: float
    p50: float
    p95: float
    min: float
    max: float

    def to_dict(self) -> dict[str, float | int]:
        """Return the summary as a plain dictionary (for JSON)."""
        return asdict(self)


def percentile(sorted_values: list[float], q: float) -> float:
    """Return the ``q``-quantile (``0 <= q <= 1``) of already sorted values.

    Linear interpolation between closest ranks: the quantile sits at the
    fractional index ``(n - 1) * q``.

    Raises:
        ValueError: If ``sorted_values`` is empty or ``q`` is outside [0, 1].
    """
    if not sorted_values:
        raise ValueError("percentile of an empty sequence")
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"q must lie in [0, 1], got {q!r}")
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    fraction = position - lower
    low_value = sorted_values[lower]
    return low_value + (sorted_values[upper] - low_value) * fraction


def _finite(values: Iterable[Any]) -> list[float]:
    kept: list[float] = []
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        if not isinstance(value, int | float):
            continue
        number = float(value)
        if math.isfinite(number):
            kept.append(number)
    return kept


def summarize(values: Iterable[Any]) -> MetricSummary | None:
    """Summarize numeric values; ``None``, booleans, NaN and infinities are ignored.

    Returns ``None`` when no finite value remains.
    """
    kept = sorted(_finite(values))
    if not kept:
        return None
    return MetricSummary(
        n=len(kept),
        mean=math.fsum(kept) / len(kept),
        p50=percentile(kept, 0.50),
        p95=percentile(kept, 0.95),
        min=kept[0],
        max=kept[-1],
    )


def summarize_records(records: Iterable[Mapping[str, Any]]) -> dict[str, MetricSummary]:
    """Summarize every numeric field of sampler records, per source.

    A record ``{"source": "host", "cpu_percent": 12.5, ...}`` contributes to
    the metric ``host.cpu_percent``.  A list-valued field (per-core CPU, for
    example) contributes one metric per position: ``host.cpu_core_percent[3]``.
    Records with an ``error`` key, and fields in :data:`NON_METRIC_FIELDS`, are
    skipped.  Metrics are returned in sorted order of their names.
    """
    columns: dict[str, list[Any]] = {}
    for record in records:
        if "error" in record:
            continue
        source = str(record.get("source", "unknown"))
        for field, value in record.items():
            if field in NON_METRIC_FIELDS:
                continue
            if isinstance(value, list | tuple):
                for index, item in enumerate(value):
                    columns.setdefault(f"{source}.{field}[{index}]", []).append(item)
            else:
                columns.setdefault(f"{source}.{field}", []).append(value)
    summaries: dict[str, MetricSummary] = {}
    for name in sorted(columns):
        result = summarize(columns[name])
        if result is not None:
            summaries[name] = result
    return summaries
