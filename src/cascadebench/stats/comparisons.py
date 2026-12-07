"""Comparing two conditions.

The primary analysis for two conditions run on the same tasks is the paired
t procedure on per-task differences of task means (``paired_diff_ci``).  Its
standard error ``s_D / sqrt(N)`` is the task-clustered standard error of the
difference: attempts are averaged within a task first, so correlation between
attempts on the same task is accounted for by construction.

``paired_comparison``
    Everything for one pair of conditions from attempt-level scores: the
    per-task mean difference with its clustered standard error, interval and
    t-test; the sign-flip randomization test; and, for one binary attempt per
    task, the McNemar tests and the Agresti-Min interval.
``paired_diff_ci``
    Paired t procedure on per-task values.
``sign_flip_pvalue``
    Randomization test on per-task differences (exact, or Monte Carlo with an
    explicit random generator).
``mcnemar``
    McNemar tests for paired binary outcomes with one attempt per task.
``paired_binary_table``, ``paired_binary_diff_ci``
    The paired 2x2 table and intervals for a difference of paired proportions.
``welch_diff_ci``
    Unpaired comparison, for conditions run on different task samples.

Never apply ``mcnemar`` or any other attempt-level test to several attempts per
task as if the attempt pairs were independent; analyse per-task differences
instead.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
from scipy import special

from cascadebench.stats._validation import (
    CONSTANT_RTOL,
    FloatArray,
    as_vector,
    check_choice,
    check_confidence,
    check_generator,
    check_int,
    critical_value,
    is_constant,
    mean_and_se,
    normal_quantile,
    student_two_sided_p,
)
from cascadebench.stats.data import as_pair

__all__ = [
    "McNemarResult",
    "PairedBinaryDifference",
    "PairedBinaryTable",
    "PairedComparison",
    "PairedDifference",
    "SignFlipResult",
    "WelchDifference",
    "mcnemar",
    "paired_binary_diff_ci",
    "paired_binary_table",
    "paired_comparison",
    "paired_diff_ci",
    "sign_flip_pvalue",
    "welch_diff_ci",
]

#: Largest number of non-zero differences the exact sign-flip test will enumerate
#: (two arrays of 2**20 partial sums).
MAX_EXACT_SIGN_FLIPS: Final = 40

#: Above this many discordant pairs the binomial tail is computed in floating
#: point instead of exact integer arithmetic.
_EXACT_BINOMIAL_LIMIT: Final = 10_000

_SIGN_FLIP_CHUNK_CELLS: Final = 1 << 22


@dataclass(frozen=True)
class PairedDifference:
    """Paired t procedure on per-task differences.

    ``diff`` is the mean difference (first minus second), ``se`` its standard
    error ``s_D / sqrt(n)``, ``lo``/``hi`` the Student-t interval with
    ``df = n - 1``, ``t`` and ``p`` the two-sided t-test of a zero mean
    difference.  ``degenerate`` is True when all differences are equal: then
    ``se`` is 0, the interval has zero width and ``t`` and ``p`` are NaN unless
    the differences are all zero (``t = 0``, ``p = 1``).  It is also True with
    a single difference (``n = 1``), where ``se``, the interval, ``t`` and ``p``
    are NaN.  A degenerate result must not be reported as certainty.
    """

    diff: float
    se: float
    lo: float
    hi: float
    t: float
    df: int
    p: float
    n: int
    degenerate: bool
    confidence: float


@dataclass(frozen=True)
class WelchDifference:
    """Welch's unequal-variance comparison of two independent samples (first minus second)."""

    diff: float
    se: float
    lo: float
    hi: float
    t: float
    df: float
    p: float
    n_first: int
    n_second: int
    degenerate: bool
    confidence: float


@dataclass(frozen=True)
class SignFlipResult:
    """Two-sided sign-flip randomization test.

    ``statistic`` is ``|sum of differences|``.  ``exact`` tells whether all
    ``2**n_nonzero`` sign assignments were enumerated; otherwise ``p`` is the
    Monte Carlo estimate from ``n_resamples`` random assignments
    (``n_resamples`` is None for an exact result).
    """

    p: float
    exact: bool
    n_nonzero: int
    n: int
    statistic: float
    n_resamples: int | None


@dataclass(frozen=True)
class McNemarResult:
    """A McNemar test of paired binary outcomes.

    ``b`` and ``c`` are the discordant counts (only the first condition
    succeeded; only the second did).  ``statistic`` is the chi-square statistic
    for the asymptotic methods and ``min(b, c)`` for the exact and mid-p
    methods; it is NaN when there are no discordant pairs (then ``p = 1``).
    """

    statistic: float
    p: float
    n_discordant: int
    b: int
    c: int
    method: str


@dataclass(frozen=True)
class PairedBinaryTable:
    """Paired 2x2 table: ``n10`` tasks where only the first condition succeeded, and so on."""

    n11: int
    n10: int
    n01: int
    n00: int

    @property
    def n(self) -> int:
        """Number of tasks."""
        return self.n11 + self.n10 + self.n01 + self.n00


@dataclass(frozen=True)
class PairedBinaryDifference:
    """Interval for a difference of paired proportions.

    ``diff`` is the plain estimate ``(n10 - n01) / n``; ``center`` and ``se``
    are the (possibly shrunk) centre and standard error the interval is built
    from.
    """

    diff: float
    center: float
    se: float
    lo: float
    hi: float
    n: int
    confidence: float
    method: str


@dataclass(frozen=True)
class PairedComparison:
    """All results for one pair of conditions on the same tasks (first minus second).

    Attributes
    ----------
    n_tasks:
        Number of paired tasks.
    mean_first, mean_second:
        Mean of the task means of each condition.
    difference:
        Paired t procedure on the per-task differences of task means: estimate,
        task-clustered standard error, interval, t and p.
    sign_flip:
        Sign-flip randomization test on the same differences.
    corr_task_means:
        Correlation of the two conditions' task means (NaN if either is
        constant).
    balanced:
        True when, within each condition, every task has the same number of
        attempts.
    binary_table, mcnemar_exact, mcnemar_midp, binary_difference:
        Only for one binary attempt per task under both conditions (None
        otherwise): the paired 2x2 table, the exact conditional and mid-p
        McNemar tests, and the Agresti-Min interval for the difference.
    first_attempt_difference:
        The fallback of eval_statistics.md section 2.4 for a degenerate
        comparison (every per-task difference equal, at least two tasks) of
        binary rewards with more than one attempt on some task: the
        Agresti-Min interval from the paired 2x2 table of each task's first
        analysed attempt (lowest attempt index that enters the analysis) under
        each condition, a valid one-attempt experiment.  None otherwise (for
        one attempt per task the same interval is ``binary_difference``).
    """

    n_tasks: int
    mean_first: float
    mean_second: float
    difference: PairedDifference
    sign_flip: SignFlipResult
    corr_task_means: float
    balanced: bool
    binary_table: PairedBinaryTable | None
    mcnemar_exact: McNemarResult | None
    mcnemar_midp: McNemarResult | None
    binary_difference: PairedBinaryDifference | None
    first_attempt_difference: PairedBinaryDifference | None = None


# ---------------------------------------------------------------------------
# Paired and unpaired t procedures
# ---------------------------------------------------------------------------


def _differences(first: Any, second: Any) -> FloatArray:
    values = as_vector("first", first)
    if second is None:
        return values
    other = as_vector("second", second)
    if other.size != values.size:
        raise ValueError(
            f"first and second must hold one value per task for the same tasks; "
            f"got {values.size} and {other.size} values"
        )
    return values - other


def paired_diff_ci(
    first: Any,
    second: Any = None,
    *,
    confidence: float = 0.95,
) -> PairedDifference:
    """Paired t interval and test for the mean per-task difference (first minus second).

    Estimand: the population paired difference ``Delta = E_i[mu_i,first -
    mu_i,second]``, the mean over the task population of the difference between
    a task's expected rewards under the two conditions.

    Pass one value per task for each condition (task means, in the same task
    order), or the per-task differences alone as ``first``.  With ``D_i`` the
    differences: ``diff = mean(D)``, ``se = s_D / sqrt(N)``, ``df = N - 1``,
    ``t = diff / se``, ``p = P(|T_df| >= |t|)`` and the interval
    ``diff +- t_{1 - alpha/2, df} * se``.  Because each ``D_i`` is computed
    from task means, ``se`` is the standard error clustered by task.

    Assumptions: tasks are independent draws from the task population and both
    conditions were run on every task; ``D_i`` are identically distributed with
    a mean that is approximately normal for the N at hand.  Unequal numbers of
    attempts across tasks are allowed, provided a task's number of attempts is
    unrelated to its difference.  For one binary attempt per task the test is
    algebraically the asymptotic McNemar test.

    Edge cases: with fewer than two tasks ``se``, the interval, ``t`` and ``p``
    are NaN and the result is flagged ``degenerate``.  If all differences are
    equal the result is flagged ``degenerate`` (see ``PairedDifference``);
    report ``sign_flip_pvalue`` alongside and never a p-value of 0.

    Raises
    ------
    ValueError
        If the inputs are empty, of different lengths or contain NaN.
    """
    differences = _differences(first, second)
    level = check_confidence(confidence)
    n = int(differences.size)
    mean, se, constant = mean_and_se(differences)
    if n < 2:
        return PairedDifference(
            diff=mean,
            se=math.nan,
            lo=math.nan,
            hi=math.nan,
            t=math.nan,
            df=0,
            p=math.nan,
            n=n,
            degenerate=True,
            confidence=level,
        )
    df = n - 1
    if constant:
        is_zero = abs(mean) <= CONSTANT_RTOL
        t, p = (0.0, 1.0) if is_zero else (math.nan, math.nan)
        lo = hi = mean
    else:
        t = mean / se
        p = student_two_sided_p(t, df)
        half = critical_value(level, df) * se
        lo, hi = mean - half, mean + half
    return PairedDifference(
        diff=mean, se=se, lo=lo, hi=hi, t=t, df=df, p=p, n=n, degenerate=constant, confidence=level
    )


def welch_diff_ci(first: Any, second: Any, *, confidence: float = 0.95) -> WelchDifference:
    """Welch interval and test for a difference of means of two independent samples.

    Estimand: ``theta_first - theta_second``, the difference of the two
    conditions' population mean rewards, when the conditions were run on
    *different, independent* samples of tasks.

    Pass one value per task (task means) for each sample.
    ``se^2 = s_1^2/n_1 + s_2^2/n_2`` and the Welch-Satterthwaite degrees of
    freedom ``(v_1 + v_2)^2 / (v_1^2/(n_1 - 1) + v_2^2/(n_2 - 1))`` with
    ``v = s^2/n``.

    Assumptions: the two samples are independent of each other and each holds
    independent values.  Do not use it for conditions run on the same tasks: it
    is valid there but ignores the pairing and loses most of the power.

    Edge cases: if both samples are constant, ``se`` is 0 and the result is
    flagged ``degenerate`` with NaN degrees of freedom.

    Raises
    ------
    ValueError
        If either sample has fewer than two values or contains NaN.
    """
    a = as_vector("first", first, min_size=2)
    b = as_vector("second", second, min_size=2)
    level = check_confidence(confidence)
    mean_a, se_a, _ = mean_and_se(a)
    mean_b, se_b, _ = mean_and_se(b)
    v_a, v_b = se_a * se_a, se_b * se_b
    diff = mean_a - mean_b
    se = math.sqrt(v_a + v_b)
    if se == 0.0:
        is_zero = abs(diff) <= CONSTANT_RTOL
        t, p = (0.0, 1.0) if is_zero else (math.nan, math.nan)
        df = math.nan
        lo = hi = diff
        degenerate = True
    else:
        df = (v_a + v_b) ** 2 / (v_a * v_a / (a.size - 1) + v_b * v_b / (b.size - 1))
        t = diff / se
        p = student_two_sided_p(t, df)
        half = critical_value(level, df) * se
        lo, hi = diff - half, diff + half
        degenerate = False
    return WelchDifference(
        diff=diff,
        se=se,
        lo=lo,
        hi=hi,
        t=t,
        df=df,
        p=p,
        n_first=int(a.size),
        n_second=int(b.size),
        degenerate=degenerate,
        confidence=level,
    )


# ---------------------------------------------------------------------------
# Sign-flip randomization test
# ---------------------------------------------------------------------------


def _signed_sums(magnitudes: FloatArray) -> FloatArray:
    """All ``2**len(magnitudes)`` sums of the magnitudes with signs +1 or -1."""
    sums = np.zeros(1)
    for magnitude in magnitudes:
        sums = np.concatenate((sums + magnitude, sums - magnitude))
    return sums


def _count_extreme_sign_flips(magnitudes: FloatArray, threshold: float) -> int:
    """Number of sign vectors ``s`` with ``|sum_i s_i m_i| >= threshold`` (threshold > 0).

    Meet in the middle: the partial sums of one half are sorted and searched for
    each partial sum of the other half.
    """
    split = magnitudes.size // 2
    left = _signed_sums(magnitudes[:split])
    right = np.sort(_signed_sums(magnitudes[split:]))
    at_or_above = right.size - np.searchsorted(right, threshold - left, side="left")
    at_or_below = np.searchsorted(right, -threshold - left, side="right")
    return int(at_or_above.sum()) + int(at_or_below.sum())


def sign_flip_pvalue(
    diffs: Any,
    rng: np.random.Generator | None = None,
    *,
    n_resamples: int = 9999,
    max_exact_n: int = 20,
) -> SignFlipResult:
    """Two-sided sign-flip (paired randomization) test on per-task differences.

    Estimand: the test concerns the population paired difference E_i[D_i]
    of per-task differences; it reports a p-value only, no estimate.

    Null hypothesis: each per-task difference is distributed symmetrically
    about zero, as it is when the two conditions are exchangeable within every
    task.  The test is exact under that hypothesis for any number of tasks and
    needs no normality; with coarse data and ties it is conservative.  For
    differences that are all +1, 0 or -1 it is the exact conditional McNemar
    test.

    Statistic: ``T = |sum_i d_i|``.  Differences equal to zero cannot change it
    and are left out (``m`` remain).

    * ``m <= max_exact_n``: all ``2**m`` sign assignments are enumerated,
      ``p = #{ |sum_i s_i |d_i|| >= T - tol } / 2**m``.  No random numbers are
      used; the smallest possible p is ``2 / 2**m``.
    * otherwise: ``n_resamples`` sign vectors are drawn from ``rng`` and
      ``p = (1 + #{T* >= T - tol}) / (n_resamples + 1)``, which never reports 0.

    ``tol = 1e-12 * max(1, sum_i |d_i|)`` guards against ties broken by
    floating-point rounding.

    Assumptions: the differences are independent across tasks (one value per
    task).

    Parameters
    ----------
    diffs:
        One difference per task.
    rng:
        A ``numpy.random.Generator``; required only for the Monte Carlo path.
    n_resamples:
        Number of random sign vectors for the Monte Carlo path.
    max_exact_n:
        Largest ``m`` handled by enumeration (at most 40).

    Raises
    ------
    TypeError
        If the Monte Carlo path is needed and ``rng`` is not a Generator.
    ValueError
        If ``diffs`` is empty or contains NaN.
    """
    differences = as_vector("diffs", diffs)
    exact_limit = check_int("max_exact_n", max_exact_n, minimum=0)
    if exact_limit > MAX_EXACT_SIGN_FLIPS:
        raise ValueError(f"max_exact_n must be at most {MAX_EXACT_SIGN_FLIPS}, got {exact_limit}")
    n = int(differences.size)
    absolute = np.abs(differences)
    nonzero = differences[absolute > CONSTANT_RTOL * float(absolute.max())]
    magnitudes = np.abs(nonzero)
    m = int(nonzero.size)
    total = float(magnitudes.sum())
    statistic = abs(float(nonzero.sum())) if m else 0.0
    tolerance = 1e-12 * max(1.0, total)
    threshold = statistic - tolerance
    if m == 0 or threshold <= 0.0:
        return SignFlipResult(
            p=1.0, exact=True, n_nonzero=m, n=n, statistic=statistic, n_resamples=None
        )
    if m <= exact_limit:
        count = _count_extreme_sign_flips(magnitudes, threshold)
        return SignFlipResult(
            p=count / 2**m, exact=True, n_nonzero=m, n=n, statistic=statistic, n_resamples=None
        )
    draws = check_int("n_resamples", n_resamples, minimum=1)
    generator = check_generator(
        rng,
        needed_for=(
            f"the Monte Carlo sign-flip test ({m} non-zero differences exceed "
            f"max_exact_n={exact_limit})"
        ),
    )
    rows_per_chunk = max(1, _SIGN_FLIP_CHUNK_CELLS // m)
    doubled = 2.0 * magnitudes
    count = 0
    for start in range(0, draws, rows_per_chunk):
        rows = min(rows_per_chunk, draws - start)
        positive = generator.integers(0, 2, size=(rows, m))
        sums = positive @ doubled - total
        count += int(np.count_nonzero(np.abs(sums) >= threshold))
    return SignFlipResult(
        p=(1 + count) / (draws + 1),
        exact=False,
        n_nonzero=m,
        n=n,
        statistic=statistic,
        n_resamples=draws,
    )


# ---------------------------------------------------------------------------
# Paired binary outcomes (one attempt per task)
# ---------------------------------------------------------------------------


def _binomial_half(n: int, k: int) -> tuple[float, float]:
    """``(P(X <= k), P(X = k))`` for ``X ~ Binomial(n, 1/2)``."""
    if n <= _EXACT_BINOMIAL_LIMIT:
        term = 1
        total = 1
        for j in range(k):
            term = term * (n - j) // (j + 1)
            total += term
        scale = 1 << n
        return total / scale, term / scale
    log_pmf = (
        special.gammaln(n + 1.0)
        - special.gammaln(k + 1.0)
        - special.gammaln(n - k + 1.0)
        - n * math.log(2.0)
    )
    return float(special.bdtr(k, n, 0.5)), float(math.exp(log_pmf))


def mcnemar(
    b: Any,
    c: Any,
    *,
    method: Literal["mid-p", "exact", "asymptotic", "asymptotic-cc"] = "mid-p",
) -> McNemarResult:
    """McNemar test for paired binary outcomes with one attempt per task.

    Estimand: the test concerns P(first = 1) - P(second = 1) over the task
    population (zero under the null hypothesis); for an interval for it use
    paired_binary_diff_ci.

    Null hypothesis: the two conditions have the same success probability,
    ``P(first = 1) = P(second = 1)``.  Only the discordant tasks carry
    information: ``b`` tasks where only the first condition succeeded and ``c``
    where only the second did.  Under the null, given ``n = b + c``, ``b`` is
    Binomial(n, 1/2); write ``f`` for its probability mass function and ``F``
    for its distribution function.

    ``"mid-p"`` (default)
        ``p = 2 F(min(b, c)) - f(min(b, c))`` if ``b != c``, else
        ``1 - f(b) / 2``: the probability of a more extreme split plus half the
        probability of an equally extreme one.  Recommended: close to the
        nominal level without the conservatism of the exact test.
    ``"exact"``
        The exact conditional (binomial) test, ``p = min(1, 2 F(min(b, c)))``.
        Its type I error never exceeds the nominal level but is often far
        below it, which costs power.
    ``"asymptotic"``
        ``(b - c)^2 / n`` referred to chi-square with 1 degree of freedom.
    ``"asymptotic-cc"``
        ``(|b - c| - 1)^2 / n``, the continuity-corrected version; overly
        conservative and kept only for comparison with other software (for
        ``b = c`` its statistic is ``1/n``, not 0).

    Assumptions: tasks are independent, and each task contributes exactly one
    pair of binary outcomes.  With several attempts per task the attempt pairs
    are not independent and this test is invalid (its type I error can exceed
    20% at a nominal 5%); use ``paired_diff_ci`` on per-task differences.

    Edge cases: with no discordant task ``p = 1`` and the statistic is NaN.

    Raises
    ------
    ValueError
        If a count is negative or not a whole number, or ``method`` is unknown.
    """
    first_only = check_int("b", b, minimum=0)
    second_only = check_int("c", c, minimum=0)
    check_choice("method", method, ("mid-p", "exact", "asymptotic", "asymptotic-cc"))
    n = first_only + second_only
    if n == 0:
        statistic, p = math.nan, 1.0
    elif method in ("asymptotic", "asymptotic-cc"):
        gap = abs(first_only - second_only) - (1 if method == "asymptotic-cc" else 0)
        statistic = gap * gap / n
        p = float(special.chdtrc(1.0, statistic))
    else:
        smaller = min(first_only, second_only)
        cumulative, point = _binomial_half(n, smaller)
        if method == "exact":
            p = min(1.0, 2.0 * cumulative)
        elif first_only == second_only:
            p = 1.0 - 0.5 * point
        else:
            p = min(1.0, 2.0 * cumulative - point)
        statistic = float(smaller)
    return McNemarResult(
        statistic=statistic,
        p=p,
        n_discordant=n,
        b=first_only,
        c=second_only,
        method=method,
    )


def _binary_vector(name: str, values: Any) -> FloatArray:
    outcomes = as_vector(name, values)
    if not np.all((outcomes == 0.0) | (outcomes == 1.0)):
        raise ValueError(f"{name} must contain only 0 and 1 (one binary outcome per task)")
    return outcomes


def paired_binary_table(first: Any, second: Any) -> PairedBinaryTable:
    """Cross-tabulate one binary outcome per task under two conditions.

    Estimand: none; the table is the input of mcnemar and
    paired_binary_diff_ci (its discordant cells carry the information
    about P(first = 1) - P(second = 1)).

    ``first`` and ``second`` hold one 0/1 outcome per task, in the same task
    order.  The result counts the tasks where both succeeded (``n11``), only
    the first (``n10``), only the second (``n01``) and neither (``n00``).

    Assumptions: one attempt per task and condition; the two inputs are aligned
    by task.

    Raises
    ------
    ValueError
        If the inputs differ in length or contain anything other than 0 and 1.
    """
    a = _binary_vector("first", first)
    b = _binary_vector("second", second)
    if a.size != b.size:
        raise ValueError(
            f"first and second must have one outcome per task; got {a.size} and {b.size}"
        )
    return PairedBinaryTable(
        n11=int(np.count_nonzero((a == 1.0) & (b == 1.0))),
        n10=int(np.count_nonzero((a == 1.0) & (b == 0.0))),
        n01=int(np.count_nonzero((a == 0.0) & (b == 1.0))),
        n00=int(np.count_nonzero((a == 0.0) & (b == 0.0))),
    )


def paired_binary_diff_ci(
    n11: Any,
    n10: Any,
    n01: Any,
    n00: Any,
    *,
    confidence: float = 0.95,
    method: Literal["wald+2", "wald"] = "wald+2",
) -> PairedBinaryDifference:
    """Interval for ``P(first = 1) - P(second = 1)`` from a paired 2x2 table.

    Estimand: the difference between the two conditions' success probabilities
    over the task population, for one binary attempt per task.

    ``n10`` counts tasks where only the first condition succeeded and ``n01``
    where only the second did; ``n = n11 + n10 + n01 + n00``::

        "wald":    b = n10,        c = n01,        m = n
        "wald+2":  b = n10 + 0.5,  c = n01 + 0.5,  m = n + 2      (Agresti and Min 2005)
        center = (b - c) / m
        se     = sqrt((b + c) - (b - c)^2 / m) / m
        interval = center +- z * se, clipped to [-1, 1]

    ``"wald+2"`` (default) adds half an observation to every cell before the
    Wald formula, which brings coverage close to nominal for small samples and
    gives a proper interval even without discordant tasks.  ``"wald"``
    under-covers and collapses to zero width without discordant tasks.  The
    reported ``diff`` is always the unshrunk ``(n10 - n01) / n``.

    Assumptions: tasks are independent; one pair of binary outcomes per task.

    Raises
    ------
    ValueError
        If a count is negative or not a whole number, or the table is empty.
    """
    counts = [
        check_int(name, value, minimum=0)
        for name, value in (("n11", n11), ("n10", n10), ("n01", n01), ("n00", n00))
    ]
    level = check_confidence(confidence)
    check_choice("method", method, ("wald+2", "wald"))
    n = sum(counts)
    if n == 0:
        raise ValueError("the paired table is empty")
    added = 0.5 if method == "wald+2" else 0.0
    b = counts[1] + added
    c = counts[2] + added
    m = n + 4.0 * added
    center = (b - c) / m
    se = math.sqrt(max(0.0, (b + c) - (b - c) ** 2 / m)) / m
    z = normal_quantile(1.0 - (1.0 - level) / 2.0)
    return PairedBinaryDifference(
        diff=(counts[1] - counts[2]) / n,
        center=center,
        se=se,
        lo=max(-1.0, center - z * se),
        hi=min(1.0, center + z * se),
        n=n,
        confidence=level,
        method=method,
    )


# ---------------------------------------------------------------------------
# Everything for one pair of conditions
# ---------------------------------------------------------------------------


def paired_comparison(
    first: Any,
    second: Any = None,
    *,
    rng: np.random.Generator | None = None,
    confidence: float = 0.95,
    n_resamples: int = 9999,
    max_exact_n: int = 20,
) -> PairedComparison:
    """Compare two conditions run on the same tasks, from attempt-level scores.

    Estimand: the population paired difference ``Delta = E_i[mu_i,first -
    mu_i,second]`` (first minus second), with every task weighted equally.

    Each task's attempts are averaged within the task and condition, and all
    inference is done on the N per-task differences ``D_i``:

    * ``difference``: ``paired_diff_ci(D)``, the estimate, its task-clustered
      standard error ``s_D / sqrt(N)``, the Student-t interval and the t-test.
      This is the primary analysis.
    * ``sign_flip``: ``sign_flip_pvalue(D)``, the randomization test, as a
      check that does not lean on normality.
    * For one binary attempt per task under both conditions only:
      ``binary_table``, the exact conditional and mid-p McNemar tests
      (``mcnemar_exact``, ``mcnemar_midp``) and the Agresti-Min interval
      (``binary_difference``).  With more attempts these are None, because
      attempt-level pairs are not independent.
    * For a degenerate comparison (all ``D_i`` equal, ``N >= 2``) of binary
      rewards with more attempts: ``first_attempt_difference``, the Agresti-Min
      interval from each task's first analysed attempt (eval_statistics.md 2.4).

    Pass a ``PairedScores`` (from ``aggregate_trials(...).paired(...)``), or two
    aligned score tables: ``TaskScores``, 2-D arrays (tasks x attempts, NaN for
    a missing attempt) or sequences of per-task sequences, with the same tasks
    in the same order.

    Assumptions: tasks are independent draws from the task population; attempts
    on a task are identically distributed and attempts under the two conditions
    are independent given the task; a task's number of attempts is unrelated to
    its rewards.  Tasks may differ in their number of attempts (``balanced``
    reports whether they do); every task must have at least one valid attempt
    under both conditions.

    ``rng`` is needed only when the sign-flip test cannot be enumerated (more
    than ``max_exact_n`` non-zero differences).

    Raises
    ------
    TypeError
        If the Monte Carlo sign-flip test is needed and ``rng`` is missing.
    ValueError
        If the conditions do not cover the same tasks or a task has no valid
        attempt under one of them.
    """
    table_first, table_second = as_pair(first, second)
    means_first, means_second = table_first.means, table_second.means
    differences = means_first - means_second
    difference = paired_diff_ci(differences, confidence=confidence)
    sign_flip = sign_flip_pvalue(differences, rng, n_resamples=n_resamples, max_exact_n=max_exact_n)
    if table_first.n_tasks < 2 or is_constant(means_first) or is_constant(means_second):
        correlation = math.nan
    else:
        correlation = float(np.corrcoef(means_first, means_second)[0, 1])
        correlation = max(-1.0, min(1.0, correlation))
    single_binary = (
        int(table_first.counts.max()) == 1
        and int(table_second.counts.max()) == 1
        and table_first.is_binary
        and table_second.is_binary
    )
    table: PairedBinaryTable | None = None
    exact: McNemarResult | None = None
    midp: McNemarResult | None = None
    binary_difference: PairedBinaryDifference | None = None
    if single_binary:
        table = paired_binary_table(means_first, means_second)
        exact = mcnemar(table.n10, table.n01, method="exact")
        midp = mcnemar(table.n10, table.n01, method="mid-p")
        binary_difference = paired_binary_diff_ci(
            table.n11, table.n10, table.n01, table.n00, confidence=confidence
        )
    first_attempt: PairedBinaryDifference | None = None
    if (
        difference.degenerate
        and difference.n >= 2
        and not single_binary
        and table_first.is_binary
        and table_second.is_binary
    ):
        # eval_statistics.md 2.4, degenerate case: the first attempt of each task and
        # condition is a valid K = 1 experiment.
        first_table = paired_binary_table(
            [row[0] for row in table_first.attempts], [row[0] for row in table_second.attempts]
        )
        first_attempt = paired_binary_diff_ci(
            first_table.n11, first_table.n10, first_table.n01, first_table.n00,
            confidence=confidence,
        )  # fmt: skip
    return PairedComparison(
        n_tasks=table_first.n_tasks,
        mean_first=float(means_first.mean()),
        mean_second=float(means_second.mean()),
        difference=difference,
        sign_flip=sign_flip,
        corr_task_means=correlation,
        balanced=table_first.is_balanced and table_second.is_balanced,
        binary_table=table,
        mcnemar_exact=exact,
        mcnemar_midp=midp,
        binary_difference=binary_difference,
        first_attempt_difference=first_attempt,
    )
