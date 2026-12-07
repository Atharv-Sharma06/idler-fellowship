"""Bootstrap confidence intervals that resample tasks, not attempts.

The statistic is always a mean of per-task values: the mean of the task means
for one condition, or the mean per-task difference of task means for two
conditions on the same tasks.  One bootstrap replicate draws N tasks with
replacement from the N observed tasks and recomputes the statistic.

``bootstrap_mean_ci``
    One value per independent unit (task means, per-task differences, family
    means).
``cluster_bootstrap_ci``
    Attempt-level scores of one condition; whole tasks are resampled.
``paired_cluster_bootstrap_ci``
    Attempt-level scores of two conditions on the same tasks; a drawn task
    brings its attempts under both conditions, which preserves the pairing.

Intervals: ``"percentile"`` (the ``alpha/2`` and ``1 - alpha/2`` quantiles of
the replicates) and ``"bca"`` (bias-corrected and accelerated; the acceleration
comes from the delete-one-task jackknife).

The optional second stage (``resample_attempts=True``) also resamples the
attempts inside every drawn task.  It is provided for sensitivity analyses and
is off by default for a reason: the spread of the observed task means already
contains the attempt noise once, and resampling attempts adds it a second
time.  The bootstrap variance of the mean then exceeds the task-only value by
``(1/N^2) * sum_i ((K_i - 1)/K_i) * s_i^2 / K_i``, which makes the standard
error up to ``sqrt(2)`` times too large when tasks do not differ.

Every function takes an explicit ``numpy.random.Generator``.  The result is a
deterministic function of the data, the arguments and the generator's state,
and does not depend on the internal chunk size.  The bootstrap is a
large-sample method: with about 20 tasks its intervals under-cover about as
much as the Student-t interval, so it is a sensitivity analysis, not a remedy
for a small number of tasks.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
from scipy import special

from cascadebench.stats._validation import (
    CONSTANT_RTOL,
    FloatArray,
    IndexArray,
    as_vector,
    check_choice,
    check_confidence,
    check_generator,
    check_int,
    is_constant,
)
from cascadebench.stats.data import TaskScores, as_pair, as_task_scores

__all__ = [
    "BootstrapCI",
    "bootstrap_mean_ci",
    "cluster_bootstrap_ci",
    "paired_cluster_bootstrap_ci",
]

BootstrapMethod = Literal["percentile", "bca"]

_METHODS: Final = ("percentile", "bca")
_STAGE_ONE_CHUNK_CELLS: Final = 1 << 22
_STAGE_TWO_CHUNK_CELLS: Final = 1 << 20


@dataclass(frozen=True)
class BootstrapCI:
    """A bootstrap confidence interval for a mean of per-cluster values.

    Attributes
    ----------
    estimate:
        The statistic on the observed data.
    se:
        Standard deviation (``n - 1``) of the bootstrap replicates.
    lo, hi:
        The interval.
    confidence, method, n_resamples:
        As requested.
    n_clusters:
        Number of resampled units (tasks).
    resample_attempts:
        Whether attempts were resampled within drawn tasks.
    bias_correction, acceleration:
        The BCa constants ``z0`` and ``a``; NaN for the percentile method.
    degenerate:
        True when the interval carries no information about between-task
        variation: a single cluster, identical cluster values, or a BCa
        correction that is undefined (then ``lo`` and ``hi`` are NaN).
    """

    estimate: float
    se: float
    lo: float
    hi: float
    confidence: float
    method: str
    n_resamples: int
    n_clusters: int
    resample_attempts: bool
    bias_correction: float
    acceleration: float
    degenerate: bool


# ---------------------------------------------------------------------------
# Resampling
# ---------------------------------------------------------------------------


def _cluster_index_chunks(
    rng: np.random.Generator, n_resamples: int, n_clusters: int, chunk_cells: int
) -> Iterator[IndexArray]:
    """Yield ``(rows, n_clusters)`` arrays of cluster indices drawn with replacement.

    The concatenation of the chunks is the same stream of draws as the single
    call ``rng.integers(0, n_clusters, size=(n_resamples, n_clusters))``.
    """
    rows_per_chunk = max(1, chunk_cells // n_clusters)
    for start in range(0, n_resamples, rows_per_chunk):
        rows = min(rows_per_chunk, n_resamples - start)
        yield rng.integers(0, n_clusters, size=(rows, n_clusters))


def _replicates_clusters_only(
    cluster_values: FloatArray,
    rng: np.random.Generator,
    n_resamples: int,
    chunk_cells: int = _STAGE_ONE_CHUNK_CELLS,
) -> FloatArray:
    """Means of ``n_resamples`` resamples of the cluster values."""
    replicates = np.empty(n_resamples)
    position = 0
    for index in _cluster_index_chunks(rng, n_resamples, cluster_values.size, chunk_cells):
        replicates[position : position + index.shape[0]] = cluster_values[index].mean(axis=1)
        position += index.shape[0]
    return replicates


def _padded_attempts(table: TaskScores) -> FloatArray:
    """Attempts as a (tasks x max attempts) matrix, padded with zeros."""
    width = int(table.counts.max())
    padded = np.zeros((table.n_tasks, width))
    for row, attempts in enumerate(table.attempts):
        padded[row, : attempts.size] = attempts
    return padded


def _replicates_two_stage(
    tables: Sequence[TaskScores],
    signs: Sequence[float],
    rng: np.random.Generator,
    n_resamples: int,
    stage_one_chunk_cells: int = _STAGE_ONE_CHUNK_CELLS,
    stage_two_chunk_cells: int = _STAGE_TWO_CHUNK_CELLS,
) -> FloatArray:
    """Replicates of ``mean_i sum_c signs[c] * (task mean of condition c)``.

    Stage one draws the task indices of every replicate, exactly as the
    task-only bootstrap does.  Stage two then draws, for every drawn task and
    condition, as many attempts with replacement as the task has.  A task drawn
    twice gets two independent attempt resamples.
    """
    n_tasks = tables[0].n_tasks
    drawn = np.empty((n_resamples, n_tasks), dtype=np.min_scalar_type(max(n_tasks - 1, 0)))
    position = 0
    for index in _cluster_index_chunks(rng, n_resamples, n_tasks, stage_one_chunk_cells):
        drawn[position : position + index.shape[0]] = index
        position += index.shape[0]
    padded = [_padded_attempts(table) for table in tables]
    widths = [matrix.shape[1] for matrix in padded]
    total_width = sum(widths)
    rows_per_chunk = max(1, stage_two_chunk_cells // (n_tasks * total_width))
    replicates = np.empty(n_resamples)
    for start in range(0, n_resamples, rows_per_chunk):
        index = drawn[start : start + rows_per_chunk].astype(np.intp)
        uniforms = rng.random((index.shape[0], n_tasks, total_width))
        values = np.zeros(index.shape)
        offset = 0
        for table, sign, matrix, width in zip(tables, signs, padded, widths, strict=True):
            sizes = table.counts[index][:, :, None]
            picks = (uniforms[:, :, offset : offset + width] * sizes).astype(np.intp)
            np.minimum(picks, sizes - 1, out=picks)
            attempts = matrix[index[:, :, None], picks]
            in_use = np.arange(width) < sizes
            values += sign * (np.where(in_use, attempts, 0.0).sum(axis=2) / sizes[:, :, 0])
            offset += width
        replicates[start : start + index.shape[0]] = values.mean(axis=1)
    return replicates


# ---------------------------------------------------------------------------
# Intervals
# ---------------------------------------------------------------------------


def _bca_levels(
    estimate: float, replicates: FloatArray, cluster_values: FloatArray, alpha: float
) -> tuple[float, float, float, float]:
    """Adjusted quantile levels of the BCa interval, with ``z0`` and the acceleration.

    ``z0 = Phi^-1`` of the share of replicates below the estimate (replicates
    equal to it count one half).  The acceleration is
    ``sum_i d_i^3 / (6 (sum_i d_i^2)^1.5)`` with ``d_i`` the mean of the
    delete-one jackknife values minus the i-th of them.  The levels are
    ``Phi(z0 + (z0 + z) / (1 - a (z0 + z)))`` for ``z = z_{alpha/2}`` and
    ``z_{1 - alpha/2}``.  Levels are NaN when the correction is undefined.
    """
    tolerance = CONSTANT_RTOL * max(1.0, abs(estimate))
    below = int(np.count_nonzero(replicates < estimate - tolerance))
    at_or_below = int(np.count_nonzero(replicates <= estimate + tolerance))
    z0 = float(special.ndtri((below + at_or_below) / (2.0 * replicates.size)))
    n = cluster_values.size
    if n < 2 or is_constant(cluster_values):
        acceleration = 0.0
    else:
        jackknife = (cluster_values.sum() - cluster_values) / (n - 1)
        deviations = jackknife.mean() - jackknife
        sum_squares = float(np.sum(deviations**2))
        acceleration = float(np.sum(deviations**3)) / (6.0 * sum_squares**1.5)
    levels = []
    for z in (float(special.ndtri(alpha / 2.0)), -float(special.ndtri(alpha / 2.0))):
        shifted = z0 + z
        denominator = 1.0 - acceleration * shifted
        if not math.isfinite(z0) or denominator <= 0.0:
            levels.append(math.nan)
        else:
            levels.append(float(special.ndtr(z0 + shifted / denominator)))
    return levels[0], levels[1], z0, acceleration


def _summarise(
    cluster_values: FloatArray,
    replicates: FloatArray,
    *,
    confidence: float,
    method: str,
    resample_attempts: bool,
) -> BootstrapCI:
    estimate = float(cluster_values.mean())
    alpha = 1.0 - confidence
    degenerate = cluster_values.size < 2 or is_constant(cluster_values)
    spread = 0.0 if is_constant(replicates) else float(replicates.std(ddof=1))
    if method == "percentile":
        lo, hi = (float(q) for q in np.quantile(replicates, [alpha / 2.0, 1.0 - alpha / 2.0]))
        z0 = acceleration = math.nan
    else:
        level_lo, level_hi, z0, acceleration = _bca_levels(
            estimate, replicates, cluster_values, alpha
        )
        if math.isnan(level_lo) or math.isnan(level_hi):
            lo = hi = math.nan
            degenerate = True
        else:
            lo, hi = (float(q) for q in np.quantile(replicates, [level_lo, level_hi]))
    return BootstrapCI(
        estimate=estimate,
        se=spread,
        lo=lo,
        hi=hi,
        confidence=confidence,
        method=method,
        n_resamples=int(replicates.size),
        n_clusters=int(cluster_values.size),
        resample_attempts=resample_attempts,
        bias_correction=z0,
        acceleration=acceleration,
        degenerate=degenerate,
    )


def _check_options(
    rng: Any, confidence: Any, n_resamples: Any, method: Any
) -> tuple[np.random.Generator, float, int, str]:
    generator = check_generator(rng, needed_for="a bootstrap")
    level = check_confidence(confidence)
    draws = check_int("n_resamples", n_resamples, minimum=2)
    return generator, level, draws, check_choice("method", method, _METHODS)


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------


def bootstrap_mean_ci(
    values: Any,
    *,
    rng: np.random.Generator,
    confidence: float = 0.95,
    n_resamples: int = 9999,
    method: BootstrapMethod = "percentile",
) -> BootstrapCI:
    """Bootstrap interval for the mean of one value per independent unit.

    Estimand: the population mean of the values (task means, per-task
    differences of task means, family means).

    Each replicate draws ``n`` values with replacement and takes their mean:
    ``index = rng.integers(0, n, size=(n_resamples, n))``,
    ``replicates = values[index].mean(axis=1)``.

    Assumptions: the values are independent and identically distributed, one
    per unit, and ``n`` is large enough for the bootstrap distribution to
    approximate the sampling distribution (a few dozen units at least).

    Raises
    ------
    TypeError
        If ``rng`` is not a ``numpy.random.Generator``.
    ValueError
        If ``values`` is empty or contains NaN, or an option is invalid.
    """
    generator, level, draws, chosen = _check_options(rng, confidence, n_resamples, method)
    sample = as_vector("values", values)
    replicates = _replicates_clusters_only(sample, generator, draws)
    return _summarise(sample, replicates, confidence=level, method=chosen, resample_attempts=False)


def cluster_bootstrap_ci(
    scores: Any,
    *,
    rng: np.random.Generator,
    confidence: float = 0.95,
    n_resamples: int = 9999,
    method: BootstrapMethod = "percentile",
    resample_attempts: bool = False,
) -> BootstrapCI:
    """Task-level (cluster) bootstrap interval for the mean reward of one condition.

    Estimand: the population mean reward ``theta = E_i[mu_i]``; the statistic
    is the mean of the task means, with every task weighted equally.

    Each replicate draws N tasks with replacement and keeps every drawn task's
    attempts intact.  With ``resample_attempts=False`` (default) the result is
    identical to ``bootstrap_mean_ci`` applied to the task means.

    Caveat for ``resample_attempts=True`` (opt-in two-stage bootstrap): each
    drawn task's ``K_i`` attempts are in turn resampled ``K_i`` times with
    replacement.  The spread of the observed task means already contains the
    attempt noise, so this counts it twice: the bootstrap variance of the mean
    exceeds the correct one by ``(1/N^2) sum_i ((K_i - 1)/K_i) s_i^2 / K_i``,
    which inflates the standard error by up to a factor ``sqrt(2)`` (reached
    when tasks do not differ and K is large).  Use it only as a deliberately
    conservative sensitivity analysis, never as the primary interval.

    Assumptions: tasks are independent draws from the task population; attempts
    on a task are identically distributed; N is a few dozen at least.

    ``scores`` is a ``TaskScores``, a 2-D array (tasks x attempts) with NaN for
    missing attempts, or a sequence of per-task sequences.

    Raises
    ------
    TypeError
        If ``rng`` is not a ``numpy.random.Generator``.
    ValueError
        If a task has no valid attempt, a reward lies outside [0, 1] or an
        option is invalid.
    """
    generator, level, draws, chosen = _check_options(rng, confidence, n_resamples, method)
    if not isinstance(resample_attempts, bool):
        raise TypeError("resample_attempts must be True or False")
    table = as_task_scores(scores)
    cluster_values = np.array(table.means)
    if resample_attempts:
        replicates = _replicates_two_stage([table], [1.0], generator, draws)
    else:
        replicates = _replicates_clusters_only(cluster_values, generator, draws)
    return _summarise(
        cluster_values,
        replicates,
        confidence=level,
        method=chosen,
        resample_attempts=resample_attempts,
    )


def paired_cluster_bootstrap_ci(
    first: Any,
    second: Any = None,
    *,
    rng: np.random.Generator,
    confidence: float = 0.95,
    n_resamples: int = 9999,
    method: BootstrapMethod = "percentile",
    resample_attempts: bool = False,
) -> BootstrapCI:
    """Task-level bootstrap interval for the paired difference of two conditions.

    Estimand: the population paired difference ``Delta = E_i[mu_i,first -
    mu_i,second]`` (first minus second); the statistic is the mean per-task
    difference of task means.

    Each replicate draws N tasks with replacement; a drawn task brings its
    attempts under *both* conditions, so the pairing is kept.

    Caveat for ``resample_attempts=True`` (opt-in two-stage bootstrap): the
    attempts of each drawn task are also resampled, independently for the two
    conditions.  As for one condition this counts the attempt noise twice and
    inflates the standard error by up to a factor ``sqrt(2)``; it is meant for
    conservative sensitivity analyses only.

    Assumptions: tasks are independent draws from the task population; attempts
    under the two conditions are independent given the task; N is a few dozen
    at least.

    Pass a ``PairedScores`` or two aligned score tables (same tasks, same
    order).

    Raises
    ------
    TypeError
        If ``rng`` is not a ``numpy.random.Generator``.
    ValueError
        If the conditions do not cover the same tasks, a task has no valid
        attempt under one of them, or an option is invalid.
    """
    generator, level, draws, chosen = _check_options(rng, confidence, n_resamples, method)
    if not isinstance(resample_attempts, bool):
        raise TypeError("resample_attempts must be True or False")
    table_first, table_second = as_pair(first, second)
    cluster_values = table_first.means - table_second.means
    if resample_attempts:
        replicates = _replicates_two_stage(
            [table_first, table_second], [1.0, -1.0], generator, draws
        )
    else:
        replicates = _replicates_clusters_only(cluster_values, generator, draws)
    return _summarise(
        cluster_values,
        replicates,
        confidence=level,
        method=chosen,
        resample_attempts=resample_attempts,
    )
