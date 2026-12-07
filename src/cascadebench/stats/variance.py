"""Variance components for attempts nested in tasks (one-way random effects).

The model, for one condition: task i has an expected reward ``mu_i`` and an
attempt-to-attempt variance ``sigma_i^2``; the tasks are independent draws from
a task population.  The components are

* ``tau^2 = Var_i(mu_i)``, the between-task variance,
* ``sigma^2 = E_i[sigma_i^2]``, the mean within-task variance,
* ``ICC = tau^2 / (tau^2 + sigma^2)``, the intraclass correlation: the share of
  the single-attempt variance that is between tasks.  For binary rewards
  ``tau^2 + sigma^2 = theta (1 - theta)``.

They tell how the variance of a mean reward, ``(tau^2 + sigma^2 / K) / N``,
would change with a different number of tasks N or attempts K, which is what
the design calculators in ``cascadebench.stats.design`` need.  They are *not*
needed to compute a standard error: ``condition_mean`` and ``paired_diff_ci``
get that directly from the task means.

Both functions accept unbalanced data (tasks with different numbers of
attempts).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from cascadebench.stats._validation import check_choice, is_constant
from cascadebench.stats.data import TaskScores, as_pair, as_task_scores

__all__ = [
    "PairedVarianceComponents",
    "VarianceComponents",
    "paired_variance_components",
    "variance_components",
]


@dataclass(frozen=True)
class VarianceComponents:
    """Between-task and within-task variance of one condition.

    Attributes
    ----------
    mean:
        Mean of the task means.
    n_tasks, n_attempts:
        Number of tasks and total number of attempts.
    s2_task_means:
        Sample variance (``n - 1``) of the task means.
    se_mean:
        ``sqrt(s2_task_means / n_tasks)``, the standard error of ``mean``.
    var_within:
        Estimate of ``sigma^2``.  NaN when no task has two attempts.
    var_between_raw:
        Estimate of ``tau^2`` before truncation; it can be negative, and the
        raw value is the one to report and to average over studies.
    var_between:
        ``max(0, var_between_raw)``.
    icc:
        ``var_between / (var_between + var_within)``; NaN when both are 0 or
        ``var_within`` is NaN.
    method:
        ``"unweighted"`` or ``"anova"``.
    balanced:
        True when every task has the same number of attempts.
    """

    mean: float
    n_tasks: int
    n_attempts: int
    s2_task_means: float
    se_mean: float
    var_within: float
    var_between_raw: float
    var_between: float
    icc: float
    method: str
    balanced: bool


@dataclass(frozen=True)
class PairedVarianceComponents:
    """Variance components of a paired comparison (``first - second``).

    Attributes
    ----------
    mean_diff:
        Mean of the per-task differences of task means.
    n_tasks:
        Number of paired tasks.
    s2_diff, se_diff:
        Sample variance of the per-task differences and the standard error
        ``sqrt(s2_diff / n_tasks)`` of ``mean_diff``.
    var_within_first, var_within_second:
        Estimates of the mean within-task variance of each condition.
    omega2_raw, omega2:
        Estimate of ``omega^2 = Var_i(mu_i,first - mu_i,second)``, the
        between-task variance of the true per-task difference, before and
        after truncation at 0.
    var_between_first_raw, var_between_second_raw:
        Untruncated estimates of each condition's between-task variance.
    cov_task_means:
        Sample covariance of the two conditions' task means; unbiased for the
        covariance of the true task means because attempt noise is independent
        between conditions.
    corr_task_means_observed:
        Correlation of the observed task means (attenuated by attempt noise).
    corr_task_means_disattenuated:
        ``cov_task_means / sqrt(var_between_first_raw * var_between_second_raw)``
        clipped to [-1, 1]: an estimate of the correlation of the true task
        means.  NaN when either raw variance is not positive.
    """

    mean_diff: float
    n_tasks: int
    s2_diff: float
    se_diff: float
    var_within_first: float
    var_within_second: float
    omega2_raw: float
    omega2: float
    var_between_first_raw: float
    var_between_second_raw: float
    cov_task_means: float
    corr_task_means_observed: float
    corr_task_means_disattenuated: float


def _within_and_noise(table: TaskScores) -> tuple[float, float]:
    """Unweighted mean of the per-task variances, and the mean of ``s_i^2 / K_i``.

    A task with a single attempt has no variance of its own; its noise term
    uses the average within-task variance instead.  Both values are NaN when no
    task has two attempts.
    """
    variances = table.variances
    repeated = ~np.isnan(variances)
    if not repeated.any():
        return math.nan, math.nan
    var_within = float(variances[repeated].mean())
    noise = np.where(repeated, variances, var_within) / table.counts
    return var_within, float(noise.mean())


def _sample_variance(values: np.ndarray) -> float:
    return 0.0 if is_constant(values) else float(values.var(ddof=1))


def variance_components(
    scores: Any,
    *,
    method: Literal["unweighted", "anova"] = "unweighted",
) -> VarianceComponents:
    """Method-of-moments estimates of the between-task and within-task variance.

    Estimands: ``tau^2 = Var_i(mu_i)``, ``sigma^2 = E_i[sigma_i^2]`` and
    ``ICC = tau^2 / (tau^2 + sigma^2)`` for one condition (see the module
    docstring).

    With per-task means ``ybar_i``, attempt counts ``K_i`` and attempt
    variances ``s_i^2`` (``n - 1``, defined when ``K_i >= 2``):

    ``method="unweighted"`` (default)
        Every task has the same weight, as in the mean of task means::

            var_within      = mean of s_i^2 over tasks with K_i >= 2
            noise_i         = s_i^2 / K_i   (var_within / K_i if K_i = 1)
            var_between_raw = s2_task_means - mean_i(noise_i)

        This decomposes exactly the variance that ``se_mean`` reports
        (``se_mean^2 = (var_between_raw + mean noise) / N``).  It is unbiased
        for ``tau^2`` and ``sigma^2`` even when the within-task variance
        differs from task to task, as it must for binary rewards.
    ``method="anova"``
        The classical one-way random-effects ANOVA estimator for unbalanced
        data.  With ``n = sum_i K_i``, grand mean ``ybar`` of all attempts::

            MSB = sum_i K_i (ybar_i - ybar)^2 / (N - 1)
            MSW = sum_i (K_i - 1) s_i^2 / (n - N)
            n0  = (n - sum_i K_i^2 / n) / (N - 1)
            var_within = MSW,   var_between_raw = (MSB - MSW) / n0

        It weights tasks by their number of attempts.  Provided for
        comparison with standard software.

    For balanced data the two methods coincide and equal ``(MSB - MSW) / K``.

    Assumptions: tasks are independent draws from the task population; attempts
    on a task are independent and identically distributed; the number of
    attempts a task received is unrelated to its mean and variance.  The
    estimates are noisy: with 20 to 30 tasks ``var_between_raw`` is often
    negative when the true value is small.

    ``mean``, ``s2_task_means`` and ``se_mean`` do not depend on ``method``.

    Edge cases: when no task has two attempts the components and the ICC are
    NaN while ``se_mean`` stays valid.

    Raises
    ------
    ValueError
        If there are fewer than two tasks, a task has no valid attempt, or a
        reward lies outside [0, 1].
    """
    check_choice("method", method, ("unweighted", "anova"))
    table = as_task_scores(scores)
    n_tasks = table.n_tasks
    if n_tasks < 2:
        raise ValueError("variance components need at least two tasks")
    means = table.means
    counts = table.counts
    mean = float(means.mean())
    s2_means = _sample_variance(means)
    n_attempts = table.n_attempts
    if method == "unweighted":
        var_within, mean_noise = _within_and_noise(table)
        var_between_raw = s2_means - mean_noise
    elif n_attempts == n_tasks:
        var_within = var_between_raw = math.nan
    else:
        variances = np.where(counts >= 2, table.variances, 0.0)
        var_within = float(np.sum((counts - 1) * variances)) / (n_attempts - n_tasks)
        grand_mean = float(np.sum(counts * means)) / n_attempts
        ms_between = float(np.sum(counts * (means - grand_mean) ** 2)) / (n_tasks - 1)
        n0 = (n_attempts - float(np.sum(counts * counts)) / n_attempts) / (n_tasks - 1)
        var_between_raw = (ms_between - var_within) / n0
    if math.isnan(var_between_raw):
        var_between = icc = math.nan
    else:
        var_between = max(0.0, var_between_raw)
        total = var_between + var_within
        icc = var_between / total if total > 0.0 else math.nan
    return VarianceComponents(
        mean=mean,
        n_tasks=n_tasks,
        n_attempts=n_attempts,
        s2_task_means=s2_means,
        se_mean=math.sqrt(s2_means / n_tasks),
        var_within=var_within,
        var_between_raw=var_between_raw,
        var_between=var_between,
        icc=icc,
        method=method,
        balanced=table.is_balanced,
    )


def paired_variance_components(first: Any, second: Any = None) -> PairedVarianceComponents:
    """Variance components of the per-task difference between two conditions.

    Estimands, for conditions run on the same tasks:

    * ``omega^2 = Var_i(mu_i,first - mu_i,second)``, the between-task variance of
      the true per-task difference;
    * ``sigma^2`` of each condition (mean within-task variance);
    * the correlation of the two conditions' true task means.

    These are the planning quantities of the paired design: the variance of the
    estimated difference is ``(omega^2 + sigma_first^2 / K_first +
    sigma_second^2 / K_second) / N``.

    With ``D_i`` the difference of task i's two means and ``noise_i`` as in
    ``variance_components`` (unweighted method), per condition::

        s2_diff     = sample variance of D_i,   se_diff = sqrt(s2_diff / N)
        omega2_raw  = s2_diff - mean_i(noise_i,first) - mean_i(noise_i,second)
        omega2      = max(0, omega2_raw)

    For balanced data ``omega2_raw = var_between_first_raw +
    var_between_second_raw - 2 * cov_task_means`` exactly.

    Assumptions: as for ``variance_components``, and attempts under the two
    conditions are independent given the task.  ``omega2_raw`` from a few dozen
    tasks is noisy and often negative; report the raw value and plan with a
    range.

    Pass a ``PairedScores``, or two aligned score tables (same tasks, same
    order).

    Edge cases: a condition in which no task has two attempts makes its
    within-task variance, ``omega2`` and its between-task variance NaN.

    Raises
    ------
    ValueError
        If the conditions do not cover the same tasks, there are fewer than two
        tasks, or a task has no valid attempt under one of them.
    """
    table_first, table_second = as_pair(first, second)
    n_tasks = table_first.n_tasks
    if n_tasks < 2:
        raise ValueError("paired variance components need at least two tasks")
    means_first, means_second = table_first.means, table_second.means
    differences = means_first - means_second
    s2_diff = _sample_variance(differences)
    within_first, noise_first = _within_and_noise(table_first)
    within_second, noise_second = _within_and_noise(table_second)
    omega2_raw = s2_diff - noise_first - noise_second
    between_first_raw = _sample_variance(means_first) - noise_first
    between_second_raw = _sample_variance(means_second) - noise_second
    centred_first = means_first - means_first.mean()
    centred_second = means_second - means_second.mean()
    covariance = float(np.sum(centred_first * centred_second)) / (n_tasks - 1)
    if is_constant(means_first) or is_constant(means_second):
        corr_observed = math.nan
    else:
        corr_observed = covariance / math.sqrt(
            float(means_first.var(ddof=1)) * float(means_second.var(ddof=1))
        )
        corr_observed = max(-1.0, min(1.0, corr_observed))
    if between_first_raw > 0.0 and between_second_raw > 0.0:
        corr_true = covariance / math.sqrt(between_first_raw * between_second_raw)
        corr_true = max(-1.0, min(1.0, corr_true))
    else:
        corr_true = math.nan
    return PairedVarianceComponents(
        mean_diff=float(differences.mean()),
        n_tasks=n_tasks,
        s2_diff=s2_diff,
        se_diff=math.sqrt(s2_diff / n_tasks),
        var_within_first=within_first,
        var_within_second=within_second,
        omega2_raw=omega2_raw,
        omega2=math.nan if math.isnan(omega2_raw) else max(0.0, omega2_raw),
        var_between_first_raw=between_first_raw,
        var_between_second_raw=between_second_raw,
        cov_task_means=covariance,
        corr_task_means_observed=corr_observed,
        corr_task_means_disattenuated=corr_true,
    )
