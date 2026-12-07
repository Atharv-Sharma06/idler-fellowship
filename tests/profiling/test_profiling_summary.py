"""Order statistics: hand-computed values, input filtering, per-source record summaries."""

from __future__ import annotations

import random

import numpy as np
import pytest

from cascadebench.profiling.summary import MetricSummary, percentile, summarize, summarize_records


def test_percentile_hand_values() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    # position (n - 1) * q: 1.5 -> 2.5; 2.85 -> 3 + 0.85 * (4 - 3)
    assert percentile(values, 0.5) == 2.5
    assert percentile(values, 0.95) == pytest.approx(3.85)
    assert percentile(values, 0.0) == 1.0
    assert percentile(values, 1.0) == 4.0
    assert percentile([7.0], 0.95) == 7.0


def test_percentile_matches_numpy_linear_method() -> None:
    rng = random.Random(1)
    for size in (1, 2, 5, 17, 100):
        values = sorted(rng.uniform(-50, 50) for _ in range(size))
        for q in (0.0, 0.1, 0.5, 0.95, 0.99, 1.0):
            assert percentile(values, q) == pytest.approx(float(np.percentile(values, 100 * q)))


@pytest.mark.parametrize("q", [-0.01, 1.01])
def test_percentile_rejects_bad_quantile(q: float) -> None:
    with pytest.raises(ValueError, match="q must lie"):
        percentile([1.0, 2.0], q)


def test_percentile_rejects_empty() -> None:
    with pytest.raises(ValueError, match="empty"):
        percentile([], 0.5)


def test_summarize_hand_values() -> None:
    # sorted 1, 1, 3, 4, 5: mean 14 / 5; p50 = 3; p95 at position 3.8 -> 4 + 0.8 * 1
    summary = summarize([3, 1, 4, 1, 5])
    assert summary == MetricSummary(
        n=5, mean=2.8, p50=3.0, p95=pytest.approx(4.8), min=1.0, max=5.0
    )


def test_summarize_ignores_missing_and_non_finite_values() -> None:
    summary = summarize([None, float("nan"), True, 2, float("inf"), "7", 4.0])
    assert summary is not None
    assert (summary.n, summary.mean, summary.min, summary.max) == (2, 3.0, 2.0, 4.0)


def test_summarize_of_nothing_is_none() -> None:
    assert summarize([]) is None
    assert summarize([None, float("nan")]) is None


def test_summary_to_dict() -> None:
    summary = summarize([1.0, 3.0])
    assert summary is not None
    assert summary.to_dict() == {
        "n": 2,
        "mean": 2.0,
        "p50": 2.0,
        "p95": pytest.approx(2.9),
        "min": 1.0,
        "max": 3.0,
    }


def test_summarize_records_per_source_and_per_core() -> None:
    records = [
        {
            "source": "host",
            "t_unix": 1.0,
            "t_rel_s": 0.0,
            "cpu_percent": 10.0,
            "cpu_core_percent": [0.0, 20.0],
        },
        {
            "source": "host",
            "t_unix": 2.0,
            "t_rel_s": 1.0,
            "cpu_percent": 30.0,
            "cpu_core_percent": [10.0, 40.0],
        },
        {"source": "host", "error": "RuntimeError: boom", "cpu_percent": 999.0},
        {"source": "docker", "containers": 2, "label": "ignored"},
        {"source": "gpu", "util_percent": [None]},
    ]
    summaries = summarize_records(records)
    assert list(summaries) == [
        "docker.containers",
        "host.cpu_core_percent[0]",
        "host.cpu_core_percent[1]",
        "host.cpu_percent",
    ]
    cpu = summaries["host.cpu_percent"]
    assert (cpu.n, cpu.mean, cpu.max) == (2, 20.0, 30.0)
    assert cpu.p95 == pytest.approx(29.0)
    assert summaries["host.cpu_core_percent[1]"].mean == 30.0
