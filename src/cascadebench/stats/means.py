"""Means of rewards with standard errors that respect the task structure.

The task is the unit of analysis.  Attempts on the same task are repeated
measurements of that task, so the uncertainty of a mean reward comes from how
much the *task means* vary, not from the number of attempts:

``condition_mean``
    The mean reward of one condition from attempt-level scores: the mean of the
    task means, its task-clustered standard error, a Student-t interval and a
    Wilson interval with an effective sample size.
``mean_ci``
    Mean, standard error and interval for one value per independent unit (task
    means, per-task differences, family means).
``clustered_mean_se``
    The same from one value per unit plus a cluster label per unit, with the
    cluster-robust variance (CR0, or CR1 with the small-sample correction).
``stratified_mean_se``
    Mean and standard error when the groups are a fixed, exhaustive set of
    strata.
``conditional_se``
    The standard error for the *fixed-benchmark* estimand, where the task set
    is not regarded as a sample.
``task_means``
    Per-task means and attempt counts.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from cascadebench.stats._validation import (
    FloatArray,
    IndexArray,
    as_vector,
    check_choice,
    check_confidence,
    check_real,
    critical_value,
    factorize,
    is_constant,
    mean_and_se,
)
from cascadebench.stats.data import as_task_scores, parse_rows
from cascadebench.stats.proportions import wilson_effective_interval

__all__ = [
    "ClusteredMean",
    "ConditionMean",
    "MeanEstimate",
    "StratifiedMean",
    "TaskMeans",
    "clustered_mean_se",
    "condition_mean",
    "conditional_se",
    "mean_ci",
    "stratified_mean_se",
    "task_means",
]


@dataclass(frozen=True, eq=False)
class TaskMeans:
    """Per-task mean reward and number of valid attempts, in task order."""

    means: FloatArray
    counts: IndexArray


@dataclass(frozen=True)
class MeanEstimate:
    """A mean of independent values with its standard error and interval.

    ``se`` is ``s / sqrt(n)`` with the ``n - 1`` sample variance.  For a single
    value ``se``, ``lo`` and ``hi`` are NaN and ``df`` is 0.
    """

    mean: float
    se: float
    lo: float
    hi: float
    df: int
    n: int
    confidence: float
    dist: str


@dataclass(frozen=True)
class ClusteredMean:
    """A mean with a cluster-robust standard error and a Student-t interval.

    ``df`` is ``n_clusters - 1``.  With a single cluster the variance cannot be
    estimated: ``se``, ``lo`` and ``hi`` are NaN.
    """

    mean: float
    se: float
    lo: float
    hi: float
    df: int
    n_units: int
    n_clusters: int
    weights: str
    correction: str
    confidence: float


@dataclass(frozen=True)
class StratifiedMean:
    """A stratified mean and its standard error; ``se`` is NaN if a stratum has one unit."""

    mean: float
    se: float
    n_units: int
    n_strata: int


@dataclass(frozen=True)
class ConditionMean:
    """Mean reward of one condition with task-level uncertainty.

    ``mean`` is the mean of the task means, ``se`` its task-clustered standard
    error, ``lo``/``hi`` the Student-t interval with ``df = n_tasks - 1``, and
    ``wilson_lo``/``wilson_hi`` the Wilson interval with effective sample size
    ``n_eff``.  ``degenerate`` is True when the task means do not vary (or
    there is a single task): the standard error is then 0 (or NaN) and carries
    no information about between-task variation.
    """

    mean: float
    se: float
    lo: float
    hi: float
    df: int
    wilson_lo: float
    wilson_hi: float
    n_eff: float
    n_tasks: int
    n_attempts: int
    min_attempts: int
    max_attempts: int
    binary: bool
    degenerate: bool
    confidence: float

    @property
    def balanced(self) -> bool:
        """True when every task has the same number of attempts."""
        return self.min_attempts == self.max_attempts


def task_means(scores: Any) -> TaskMeans:
    """Per-task mean reward over the valid attempts, and the number of valid attempts.

    Estimand: for each task, its expected reward under the condition.  The
    per-task mean is unbiased for it when the attempts on a task are
    identically distributed.

    ``scores`` is a 2-D array (tasks x attempts) with NaN for missing attempts,
    a sequence of per-task sequences, or a ``TaskScores``.  A task without a
    valid attempt gets mean NaN and count 0; this is the only function in the
    package that accepts such a task, so that it can be used to inspect data.

    Assumptions: the attempts on a task are identically distributed; with few
    attempts a task mean is a noisy estimate of the task's expected reward.

    Raises
    ------
    ValueError
        If a reward lies outside [0, 1] or the input is not one row per task.
    """
    rows = parse_rows(scores)
    means = np.array([row.mean() if row.size else np.nan for row in rows], dtype=np.float64)
    counts = np.array([row.size for row in rows], dtype=np.intp)
    return TaskMeans(means=means, counts=counts)


def mean_ci(
    values: Any,
    *,
    confidence: float = 0.95,
    dist: Literal["t", "z"] = "t",
) -> MeanEstimate:
    """Mean, standard error and confidence interval from one value per independent unit.

    Estimand: the population mean of the values, for example the mean over the
    task population of a task's expected reward (pass task means) or of the
    per-task difference between two conditions (pass per-task differences).

    Assumptions: the values are independent draws from one population, one per
    unit.  Passing several attempts of the same task as separate values
    violates this and understates the standard error.  The interval is
    ``mean +- q * se`` with ``se = s / sqrt(n)`` (``n - 1`` variance) and ``q``
    the Student-t quantile with ``n - 1`` degrees of freedom (``dist="t"``) or
    the normal quantile (``dist="z"``); it relies on the mean being
    approximately normal, which is poor for small ``n`` when the mean is near
    0 or 1.

    Edge cases: a single value gives NaN for ``se``, ``lo`` and ``hi``; values
    that are all equal give ``se = 0`` and a zero-width interval, which callers
    should report as degenerate rather than as certainty.

    Raises
    ------
    ValueError
        If ``values`` is empty or contains NaN or infinity.
    """
    sample = as_vector("values", values)
    level = check_confidence(confidence)
    check_choice("dist", dist, ("t", "z"))
    mean, se, _ = mean_and_se(sample)
    n = int(sample.size)
    df = n - 1
    if n < 2:
        lo = hi = math.nan
    else:
        half = critical_value(level, df if dist == "t" else None) * se
        lo, hi = mean - half, mean + half
    return MeanEstimate(mean=mean, se=se, lo=lo, hi=hi, df=df, n=n, confidence=level, dist=dist)


def clustered_mean_se(
    values: Any,
    clusters: Any,
    *,
    weights: Literal["unit", "cluster"],
    correction: Literal["cr1", "cr0"] = "cr1",
    confidence: float = 0.95,
) -> ClusteredMean:
    """Mean with a cluster-robust standard error.

    Use it for attempt-level rewards clustered by task, or for task-level
    values clustered by task family.

    Estimand: ``weights`` chooses it and has no default, because the two
    choices estimate different quantities whenever cluster sizes differ.

    ``weights="cluster"``
        The mean of the cluster means: every cluster counts equally.  For
        attempts clustered by task this is the mean over tasks of the task's
        expected reward, the package's primary estimand.
    ``weights="unit"``
        The mean of all values: every unit counts equally, so a cluster counts
        in proportion to its size.  This is what regressing the values on a
        constant with cluster-robust errors reports, and is the natural choice
        for task-level values clustered by family.

    With weight ``w_j`` for unit ``j`` (1, or one over the size of its
    cluster), ``mean = sum_j w_j y_j / sum_j w_j`` and::

        V_CR0 = sum_g ( sum_{j in g} w_j (y_j - mean) )^2 / ( sum_j w_j )^2
        V_CR1 = G / (G - 1) * V_CR0

    ``correction="cr1"`` (default) applies the small-sample factor
    ``G / (G - 1)``; ``"cr0"`` is the uncorrected sandwich estimator, which is
    biased downward with few clusters.  The interval uses Student-t critical
    values with ``G - 1`` degrees of freedom in both cases.

    Facts worth knowing: with ``weights="cluster"`` the CR1 standard error is
    exactly ``s / sqrt(G)`` of the cluster means, whatever the cluster sizes.
    With equal cluster sizes the two weightings coincide.  With one unit per
    cluster CR1 is the ordinary ``s / sqrt(n)``.

    Assumptions: clusters are independent draws from the population of
    clusters; nothing is assumed about the dependence within a cluster.  The
    variance estimate is unreliable with fewer than roughly 20 clusters even
    with the correction, and with ``weights="unit"`` and unequal cluster sizes
    CR1 is not exactly unbiased.  A cluster-robust standard error can be
    smaller than the naive one in a small sample; that is noise, not evidence
    of negative correlation.

    Edge cases: with a single cluster the variance is not estimable and ``se``
    and the interval are NaN for either correction.

    Raises
    ------
    ValueError
        If the inputs are empty, of different lengths, contain non-finite
        values or a missing label, or an option is unknown.
    """
    y = as_vector("values", values)
    index, labels = factorize("clusters", clusters, y.size)
    check_choice("weights", weights, ("unit", "cluster"))
    check_choice("correction", correction, ("cr1", "cr0"))
    level = check_confidence(confidence)
    n_units = int(y.size)
    n_clusters = len(labels)
    if weights == "unit":
        mean = float(y.mean())
        sums = np.bincount(index, weights=y - mean, minlength=n_clusters)
        v_cr0 = 0.0 if is_constant(y) else float(np.sum(sums * sums)) / (n_units * n_units)
    else:
        sizes = np.bincount(index, minlength=n_clusters)
        cluster_means = np.bincount(index, weights=y, minlength=n_clusters) / sizes
        mean = float(cluster_means.mean())
        deviations = cluster_means - mean
        v_cr0 = (
            0.0
            if is_constant(cluster_means)
            else float(np.sum(deviations * deviations)) / (n_clusters * n_clusters)
        )
    df = n_clusters - 1
    if n_clusters < 2:
        se = lo = hi = math.nan
    else:
        variance = v_cr0 * n_clusters / (n_clusters - 1) if correction == "cr1" else v_cr0
        se = math.sqrt(variance)
        half = critical_value(level, df) * se
        lo, hi = mean - half, mean + half
    return ClusteredMean(
        mean=mean,
        se=se,
        lo=lo,
        hi=hi,
        df=df,
        n_units=n_units,
        n_clusters=n_clusters,
        weights=weights,
        correction=correction,
        confidence=level,
    )


def stratified_mean_se(
    values: Any,
    strata: Any,
    *,
    weights: Mapping[Hashable, float] | None = None,
) -> StratifiedMean:
    """Stratified mean and standard error for a fixed, exhaustive set of strata.

    Estimand: ``sum_f W_f * mu_f``, the weighted mean of the stratum means,
    where the strata (for example task families) are *fixed*: the same strata
    would appear in any replication and only the units inside them are a
    sample.  If the families are themselves a sample from a population of
    families, use ``clustered_mean_se`` instead.

    ``mean = sum_f W_f m_f`` and ``se^2 = sum_f W_f^2 s_f^2 / n_f`` with stratum
    means ``m_f``, sample variances ``s_f^2`` (``n - 1``) and sizes ``n_f``.
    ``weights`` maps every stratum label to its weight; the default is
    proportional allocation ``W_f = n_f / n``, which makes ``mean`` the plain
    mean of all values.

    Assumptions: units are independent within and across strata, and the
    weights are known constants, not estimated from the same data.

    Edge cases: a stratum with a single unit has no variance estimate and makes
    ``se`` NaN.

    Raises
    ------
    ValueError
        If the weights are negative, do not sum to 1 (tolerance 1e-9), or do
        not cover exactly the strata present.
    """
    y = as_vector("values", values)
    index, labels = factorize("strata", strata, y.size)
    n_strata = len(labels)
    sizes = np.bincount(index, minlength=n_strata)
    if weights is None:
        shares = sizes / y.size
    else:
        if not isinstance(weights, Mapping):
            raise TypeError("weights must be a mapping from stratum label to weight")
        unknown = [label for label in weights if label not in set(labels)]
        absent = [label for label in labels if label not in weights]
        if unknown or absent:
            raise ValueError(
                "weights must cover exactly the strata present; "
                f"missing {absent!r}, unknown {unknown!r}"
            )
        shares = np.array([check_real("weight", weights[label]) for label in labels])
        if np.any(shares < 0.0):
            raise ValueError("weights must not be negative")
        if abs(float(shares.sum()) - 1.0) > 1e-9:
            raise ValueError(f"weights must sum to 1, got {float(shares.sum())!r}")
    stratum_means = np.bincount(index, weights=y, minlength=n_strata) / sizes
    deviations = y - stratum_means[index]
    sums_of_squares = np.bincount(index, weights=deviations * deviations, minlength=n_strata)
    mean = float(np.sum(shares * stratum_means))
    if np.any(sizes < 2):
        se = math.nan
    else:
        stratum_variances = sums_of_squares / (sizes - 1)
        se = math.sqrt(float(np.sum(shares * shares * stratum_variances / sizes)))
    return StratifiedMean(mean=mean, se=se, n_units=int(y.size), n_strata=n_strata)


def conditional_se(scores: Any) -> float:
    """Standard error of the mean of task means with the task set held fixed.

    Estimand: the fixed-benchmark mean ``(1/N) sum_i mu_i`` over exactly the N
    tasks that were run, where ``mu_i`` is task i's expected reward.  Only
    attempt-to-attempt noise is random for this estimand, so the standard error
    is ``sqrt(sum_i s_i^2 / K_i) / N`` with ``s_i^2`` the sample variance of
    task i's ``K_i`` attempts.  It shrinks to zero as attempts are added and
    says nothing about how the result would change on other tasks; it must not
    be presented as the uncertainty of the population mean reward.

    For a paired difference on a fixed task set combine the two conditions as
    ``sqrt(conditional_se(a)**2 + conditional_se(b)**2)``.

    Assumptions: attempts on a task are independent and identically
    distributed, and attempts under different conditions are independent.

    Returns NaN if any task has fewer than two attempts.
    """
    table = as_task_scores(scores)
    if int(table.counts.min()) < 2:
        return math.nan
    return math.sqrt(float(np.sum(table.variances / table.counts))) / table.n_tasks


def condition_mean(scores: Any, *, confidence: float = 0.95) -> ConditionMean:
    """Mean reward of one condition from attempt-level scores, clustered by task.

    Estimand: the population mean reward ``theta = E_i[mu_i]``, the mean over
    the task population of a task's expected reward.  Every task has weight
    1/N whatever its number of attempts.

    The estimate is the mean of the task means.  Its standard error is
    ``s / sqrt(N)`` with ``s`` the sample standard deviation of the N task
    means; this is the cluster-robust (CR1) standard error for attempts
    clustered by task with equal task weights, and estimates
    ``sqrt((tau^2 + mean_i sigma_i^2 / K_i) / N)`` without needing variance
    components.  Two intervals are returned:

    * ``lo``, ``hi``: Student-t with ``N - 1`` degrees of freedom.  Adequate for
      mean rewards away from 0 and 1; it under-covers near the boundaries
      unless N is around 100.
    * ``wilson_lo``, ``wilson_hi``: Wilson interval with the effective sample
      size ``n_eff = mean (1 - mean) / se^2`` (see
      ``wilson_effective_interval``); for binary rewards ``n_eff`` is capped at
      the number of attempts.  Preferred for pass rates; for fractional rewards
      it is a heuristic.  When every task mean is 0 or every one is 1 it uses
      ``n_eff = N`` (the plan template's rule for that degenerate case).

    Assumptions: tasks are independent draws from the task population; the
    attempts on a task are identically distributed; the number of attempts a
    task received is unrelated to its expected reward.

    ``scores`` is a ``TaskScores``, a 2-D array (tasks x attempts) with NaN for
    missing attempts, or a sequence of per-task sequences.

    Edge cases: with a single task no interval for the population mean exists;
    ``se`` and both intervals are NaN and the result is ``degenerate``.

    Raises
    ------
    ValueError
        If a task has no valid attempt or a reward lies outside [0, 1].
    """
    table = as_task_scores(scores)
    estimate = mean_ci(table.means, confidence=confidence)
    if table.n_tasks < 2:
        wilson_lo = wilson_hi = n_eff = math.nan
    else:
        wilson = wilson_effective_interval(
            min(1.0, max(0.0, estimate.mean)),
            estimate.se,
            table.n_tasks,
            confidence=confidence,
            n_max=table.n_attempts if table.is_binary else None,
        )
        wilson_lo, wilson_hi, n_eff = wilson.lo, wilson.hi, wilson.n_eff
    return ConditionMean(
        mean=estimate.mean,
        se=estimate.se,
        lo=estimate.lo,
        hi=estimate.hi,
        df=estimate.df,
        wilson_lo=wilson_lo,
        wilson_hi=wilson_hi,
        n_eff=n_eff,
        n_tasks=table.n_tasks,
        n_attempts=table.n_attempts,
        min_attempts=int(table.counts.min()),
        max_attempts=int(table.counts.max()),
        binary=table.is_binary,
        degenerate=table.n_tasks < 2 or estimate.se == 0.0,
        confidence=estimate.confidence,
    )
