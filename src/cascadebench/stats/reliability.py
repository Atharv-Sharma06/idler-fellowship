"""Unbiased per-task estimators of pass@k and pass^k for binary rewards.

For a task with success probability ``p`` per attempt:

* pass@k is ``1 - (1 - p)^k``, the probability that at least one of k
  independent attempts succeeds;
* pass^k is ``p^k``, the probability that all k attempts succeed.

Both are nonlinear in ``p``, so plugging the observed pass rate into the
formula is biased, and applying the formula to a pass rate pooled over tasks
estimates a different quantity altogether.  The estimators here are computed
*per task* from that task's ``c`` successes in ``n`` attempts and are exactly
unbiased; the benchmark-level metric is their mean over tasks, analysed like
any other per-task value (``mean_ci``, ``paired_diff_ci``).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from cascadebench.stats._validation import FloatArray, check_int
from cascadebench.stats.data import as_task_scores

__all__ = ["pass_at_k", "pass_hat_k", "task_pass_at_k", "task_pass_hat_k"]


def _check_counts(c: Any, n: Any, k: Any) -> tuple[int, int, int]:
    attempts = check_int("n", n, minimum=1)
    successes = check_int("c", c, minimum=0)
    size = check_int("k", k, minimum=1)
    if successes > attempts:
        raise ValueError(f"c ({successes}) must not exceed n ({attempts})")
    if size > attempts:
        raise ValueError(
            f"k ({size}) must not exceed n ({attempts}): pass@k and pass^k for k attempts cannot "
            "be estimated without bias from fewer than k attempts"
        )
    return successes, attempts, size


def pass_at_k(c: Any, n: Any, k: Any) -> float:
    """Unbiased estimate of pass@k for one task: ``1 - C(n - c, k) / C(n, k)``.

    Estimand: ``1 - (1 - p)^k``, the probability that at least one of ``k``
    independent attempts on this task succeeds, where ``p`` is the task's
    success probability.

    ``c`` is the number of successes among the task's ``n`` attempts.  The
    estimate is the share of size-k subsets of the n attempts that contain a
    success; ``C(a, k)`` is 0 for ``a < k``.  Binomial coefficients are exact
    integers.

    Assumptions: the task's attempts are independent Bernoulli trials with a
    common success probability, and ``1 <= k <= n``.

    Raises
    ------
    ValueError
        If the counts are not whole numbers with ``0 <= c <= n`` and
        ``1 <= k <= n``.
    """
    successes, attempts, size = _check_counts(c, n, k)
    return 1.0 - math.comb(attempts - successes, size) / math.comb(attempts, size)


def pass_hat_k(c: Any, n: Any, k: Any) -> float:
    """Unbiased estimate of pass^k for one task: ``C(c, k) / C(n, k)``.

    Estimand: ``p^k``, the probability that ``k`` independent attempts on this
    task all succeed, where ``p`` is the task's success probability.

    ``c`` is the number of successes among the task's ``n`` attempts.  The
    estimate is the share of size-k subsets of the n attempts that consist of
    successes only; it is 0 when ``c < k``.

    Assumptions: the task's attempts are independent Bernoulli trials with a
    common success probability, and ``1 <= k <= n``.

    Raises
    ------
    ValueError
        If the counts are not whole numbers with ``0 <= c <= n`` and
        ``1 <= k <= n``.
    """
    successes, attempts, size = _check_counts(c, n, k)
    return math.comb(successes, size) / math.comb(attempts, size)


def _task_counts(scores: Any, k: Any) -> tuple[list[int], list[int], int]:
    size = check_int("k", k, minimum=1)
    table = as_task_scores(scores)
    if not table.is_binary:
        raise ValueError("pass@k and pass^k are defined for binary (0/1) rewards only")
    fewest = int(table.counts.min())
    if fewest < size:
        raise ValueError(
            f"every task needs at least k = {size} attempts; the smallest task has {fewest}"
        )
    successes = [round(float(attempts.sum())) for attempts in table.attempts]
    return successes, table.counts.tolist(), size


def task_pass_at_k(scores: Any, k: Any) -> FloatArray:
    """Per-task unbiased pass@k estimates from attempt-level binary scores.

    Estimand: for each task, ``1 - (1 - p_i)^k``.  The mean of the returned
    values estimates the benchmark-level pass@k ``E_i[1 - (1 - p_i)^k]``; pass
    them to ``mean_ci`` for a standard error and interval.

    Assumptions: as for ``pass_at_k``; rewards must be exactly 0 or 1 and every
    task needs at least ``k`` attempts.
    """
    successes, attempts, size = _task_counts(scores, k)
    return np.array(
        [pass_at_k(c, n, size) for c, n in zip(successes, attempts, strict=True)],
        dtype=np.float64,
    )


def task_pass_hat_k(scores: Any, k: Any) -> FloatArray:
    """Per-task unbiased pass^k estimates from attempt-level binary scores.

    Estimand: for each task, ``p_i^k``.  The mean of the returned values
    estimates the benchmark-level pass^k ``E_i[p_i^k]``; pass them to
    ``mean_ci`` for a standard error and interval.

    Assumptions: as for ``pass_hat_k``; rewards must be exactly 0 or 1 and
    every task needs at least ``k`` attempts.
    """
    successes, attempts, size = _task_counts(scores, k)
    return np.array(
        [pass_hat_k(c, n, size) for c, n in zip(successes, attempts, strict=True)],
        dtype=np.float64,
    )
