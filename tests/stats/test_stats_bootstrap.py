"""Task-level bootstrap: equivalences, the BCa constants and the two-stage caveat.

docs/research/eval_statistics.md section 2.4 ("Bootstrap") and section 5.4:
resampling tasks is the default; resampling attempts inside resampled tasks adds
``(1/N^2) sum_i ((K_i - 1)/K_i) s_i^2 / K_i`` to the bootstrap variance.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from stats_toydata import T2A, T3B

from cascadebench import stats as cs
from cascadebench.stats.data import as_task_scores


def test_cluster_bootstrap_equals_bootstrap_of_task_means() -> None:
    rows = T2A
    means = np.mean(rows, axis=1)
    a = cs.cluster_bootstrap_ci(rows, rng=np.random.default_rng(5), n_resamples=3000)
    b = cs.bootstrap_mean_ci(means, rng=np.random.default_rng(5), n_resamples=3000)
    assert (a.estimate, a.se, a.lo, a.hi) == (b.estimate, b.se, b.lo, b.hi)
    assert not a.resample_attempts and a.n_clusters == 8


def test_paired_bootstrap_resamples_tasks_with_both_conditions() -> None:
    differences = np.mean(T2A, axis=1) - np.mean(T3B, axis=1)
    paired = cs.paired_cluster_bootstrap_ci(
        T2A, T3B, rng=np.random.default_rng(2), n_resamples=4000
    )
    direct = cs.bootstrap_mean_ci(differences, rng=np.random.default_rng(2), n_resamples=4000)
    assert (paired.estimate, paired.se, paired.lo, paired.hi) == (
        direct.estimate,
        direct.se,
        direct.lo,
        direct.hi,
    )
    pair = cs.PairedScores.from_rows(T2A, T3B)
    again = cs.paired_cluster_bootstrap_ci(pair, rng=np.random.default_rng(2), n_resamples=4000)
    assert again.se == paired.se


def test_two_stage_equals_task_only_when_attempts_do_not_vary() -> None:
    """With no within-task variation the second stage adds nothing (same first-stage draws)."""
    rows = [[0.3] * 3, [1.0] * 2, [0.0] * 4, [0.6] * 3, [0.9]]
    task_only = cs.cluster_bootstrap_ci(rows, rng=np.random.default_rng(8), n_resamples=500)
    two_stage = cs.cluster_bootstrap_ci(
        rows, rng=np.random.default_rng(8), n_resamples=500, resample_attempts=True
    )
    assert two_stage.resample_attempts
    assert two_stage.se == pytest.approx(task_only.se, rel=1e-12)
    assert two_stage.lo == pytest.approx(task_only.lo, abs=1e-12)


def test_two_stage_variance_inflation_matches_the_formula() -> None:
    """Section 2.4: the two-stage bootstrap variance exceeds the task-only one by
    (1/N^2) sum_i ((K_i - 1)/K_i) s_i^2 / K_i (unbalanced attempts included)."""
    rng = np.random.default_rng(31)
    n_tasks = 30
    sizes = rng.integers(2, 7, size=n_tasks)
    rows = [
        list((rng.random(k) < p).astype(float))
        for k, p in zip(sizes, rng.uniform(0.2, 0.8, n_tasks), strict=True)
    ]
    table = as_task_scores(rows)
    means = np.asarray(table.means)
    task_only_var = (
        float(np.mean((means - means.mean()) ** 2)) / n_tasks
    )  # exact bootstrap variance
    extra = (
        float(np.sum((table.counts - 1) / table.counts * table.variances / table.counts))
        / n_tasks**2
    )
    draws = 120_000
    task_only = cs.cluster_bootstrap_ci(rows, rng=np.random.default_rng(1), n_resamples=draws)
    two_stage = cs.cluster_bootstrap_ci(
        rows, rng=np.random.default_rng(2), n_resamples=draws, resample_attempts=True
    )
    assert task_only.se**2 == pytest.approx(task_only_var, rel=0.03)
    assert two_stage.se**2 == pytest.approx(task_only_var + extra, rel=0.03)
    assert two_stage.se > task_only.se


def test_paired_two_stage_inflation_matches_the_formula() -> None:
    first, second = as_task_scores(T2A), as_task_scores(T3B)
    d = np.asarray(first.means) - np.asarray(second.means)
    n = d.size
    base = float(np.mean((d - d.mean()) ** 2)) / n
    extra = sum(
        float(np.sum((t.counts - 1) / t.counts * np.nan_to_num(t.variances) / t.counts)) / n**2
        for t in (first, second)
    )
    result = cs.paired_cluster_bootstrap_ci(
        T2A, T3B, rng=np.random.default_rng(3), n_resamples=120_000, resample_attempts=True
    )
    assert result.se**2 == pytest.approx(base + extra, rel=0.03)


def test_bca_constants() -> None:
    """BCa: z0 from the share of replicates below the estimate, acceleration from the jackknife."""
    values = np.array([0.0, 0.0, 0.1, 0.1, 0.2, 0.2, 0.3, 0.9, 1.0, 1.0, 0.15, 0.05])
    result = cs.bootstrap_mean_ci(
        values, rng=np.random.default_rng(4), n_resamples=20_000, method="bca"
    )
    centred = values - values.mean()
    expected_a = float(np.sum(centred**3)) / (6 * float(np.sum(centred**2)) ** 1.5)
    assert result.acceleration == pytest.approx(expected_a, rel=1e-12)
    assert math.isfinite(result.bias_correction) and abs(result.bias_correction) < 0.2
    assert result.lo < result.estimate < result.hi
    percentile = cs.bootstrap_mean_ci(values, rng=np.random.default_rng(4), n_resamples=20_000)
    assert math.isnan(percentile.acceleration)
    # Right-skewed data: BCa moves both limits to the right of the percentile limits.
    assert result.lo > percentile.lo and result.hi > percentile.hi


def test_bootstrap_is_reproducible_and_validates_options() -> None:
    first = cs.cluster_bootstrap_ci(T2A, rng=np.random.default_rng(9), n_resamples=999)
    second = cs.cluster_bootstrap_ci(T2A, rng=np.random.default_rng(9), n_resamples=999)
    np.testing.assert_equal(
        dataclasses.astuple(first), dataclasses.astuple(second)
    )  # NaN == NaN here
    with pytest.raises(ValueError, match="method"):
        cs.cluster_bootstrap_ci(T2A, rng=np.random.default_rng(0), method="basic")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="n_resamples"):
        cs.cluster_bootstrap_ci(T2A, rng=np.random.default_rng(0), n_resamples=1)
    with pytest.raises(TypeError, match="resample_attempts"):
        cs.cluster_bootstrap_ci(T2A, rng=np.random.default_rng(0), resample_attempts=1)  # type: ignore[arg-type]
