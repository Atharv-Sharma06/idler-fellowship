"""Design calculators: precision, power and budget split before any money is spent.

Model.  Task i has expected reward ``mu_ic`` under condition c and
attempt-to-attempt variance ``sigma_ic^2``; tasks are independent draws from a
task population.  The planning quantities are

* ``tau_c^2 = Var_i(mu_ic)``, the between-task variance of condition c,
* ``sigma_c^2 = E_i[sigma_ic^2]``, its mean within-task variance,
* ``omega^2 = Var_i(mu_iA - mu_iB)``, the between-task variance of the true
  per-task difference of two conditions.

With N tasks and K attempts per task the variances of the estimators are::

    one condition          Var = (tau^2 + sigma^2 / K) / N
    paired difference      Var = (omega^2 + sigma_A^2 / K_A + sigma_B^2 / K_B) / N
    unpaired difference    Var = (tau_A^2 + sigma_A^2/K_A) / N_A + (tau_B^2 + sigma_B^2/K_B) / N_B

More attempts shrink only the ``sigma^2`` terms; more tasks shrink everything.
The cost model is ``cost = N * (cost_task + sum_c K_c * cost_attempt_c)``: a
fixed cost for having a task in the experiment at all, plus a cost per attempt.

Planning values come from a pilot analysed with
``cascadebench.stats.variance.paired_variance_components``, from earlier runs,
or, for binary rewards, from a guessed pass rate and intraclass correlation
(``binary_variances``).  Every number these functions return is only as good as
those inputs.  All functions are pure and take counts as real numbers where
that is useful for planning.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

from scipy import optimize, special

from cascadebench.stats._validation import (
    check_choice,
    check_int,
    check_nonnegative,
    check_open_unit,
    check_positive,
    check_real,
    check_unit_interval,
    normal_quantile,
    student_quantile,
)

__all__ = [
    "PairedDesign",
    "RequiredTasks",
    "SingleDesign",
    "TypeSM",
    "VarianceSplit",
    "binary_variances",
    "design_effect",
    "effective_sample_size",
    "mde_from_se",
    "optimal_design",
    "optimal_design_single",
    "optimal_k_continuous",
    "paired_design",
    "power_from_se",
    "required_tasks",
    "se_diff_paired",
    "se_diff_unpaired",
    "se_mean",
    "type_s_m",
    "var_delta",
]

#: Relative tolerance within which two candidate designs count as tied.
_TIE_RTOL: Final = 1e-12


@dataclass(frozen=True)
class VarianceSplit:
    """Between-task and within-task variance of a binary reward."""

    var_between: float
    var_within: float


@dataclass(frozen=True)
class RequiredTasks:
    """Number of tasks for a target power: the real-valued normal answer and the integer."""

    n_real: float
    n: int
    use_t: bool


@dataclass(frozen=True)
class TypeSM:
    """Design analysis of a planned comparison.

    ``power``: probability of a significant result.  ``type_s``: probability
    that a significant estimate has the wrong sign.  ``exaggeration``: expected
    absolute value of a significant estimate divided by the true effect.
    """

    power: float
    type_s: float
    exaggeration: float


@dataclass(frozen=True)
class PairedDesign:
    """A paired design and its precision.

    ``se`` is the standard error of the estimated difference; ``mde_normal`` the
    minimum detectable effect from the normal multiplier; ``mde_t`` the exact
    one for the paired t-test with ``n_tasks - 1`` degrees of freedom.
    """

    n_tasks: int
    k_a: int
    k_b: int
    cost: float
    se: float
    mde_normal: float
    mde_t: float


@dataclass(frozen=True)
class SingleDesign:
    """A single-condition design and the standard error of its mean reward."""

    n_tasks: int
    k: int
    cost: float
    se: float


# ---------------------------------------------------------------------------
# Variances and standard errors
# ---------------------------------------------------------------------------


def binary_variances(p: Any, icc: Any) -> VarianceSplit:
    """Split the variance of a binary reward into between-task and within-task parts.

    Estimands: ``tau^2`` and ``sigma^2`` of a condition with mean pass rate
    ``p`` and intraclass correlation ``icc``.  For binary rewards
    ``tau^2 + sigma^2 = p (1 - p)`` exactly, so ``tau^2 = icc * p (1 - p)`` and
    ``sigma^2 = (1 - icc) * p (1 - p)``.

    Assumptions: rewards are 0 or 1; ``0 <= p <= 1`` and ``0 <= icc <= 1``.
    """
    rate = check_unit_interval("p", p)
    share = check_unit_interval("icc", icc)
    total = rate * (1.0 - rate)
    return VarianceSplit(var_between=share * total, var_within=(1.0 - share) * total)


def var_delta(var_between_a: Any, var_between_b: Any, corr: Any) -> float:
    """Between-task variance of the true per-task difference of two conditions.

    Estimand: ``omega^2 = Var_i(mu_iA - mu_iB) = tau_A^2 + tau_B^2 -
    2 * corr * tau_A * tau_B``, where ``corr`` is the correlation over tasks of
    the *true* task means under the two conditions (not of the observed task
    means, which attempt noise attenuates).

    Assumptions: the variances are not negative and ``-1 <= corr <= 1``.
    """
    tau2_a = check_nonnegative("var_between_a", var_between_a)
    tau2_b = check_nonnegative("var_between_b", var_between_b)
    rho = check_real("corr", corr)
    if not -1.0 <= rho <= 1.0:
        raise ValueError(f"corr must lie in [-1, 1], got {rho!r}")
    return max(0.0, tau2_a + tau2_b - 2.0 * rho * math.sqrt(tau2_a * tau2_b))


def design_effect(k: Any, icc: Any) -> float:
    """Factor by which repeated attempts inflate the variance of a mean: ``1 + (k - 1) * icc``.

    Estimand: the ratio of the true variance of the mean of N tasks with ``k``
    attempts each to the variance it would have if the ``N * k`` attempts were
    independent.  Treating attempts as independent understates the standard
    error by the square root of this factor.

    Assumptions: every task has the same number of attempts ``k >= 1`` and the
    intraclass correlation ``icc`` lies in [0, 1].
    """
    attempts = check_positive("k", k)
    share = check_unit_interval("icc", icc)
    return 1.0 + (attempts - 1.0) * share


def effective_sample_size(n_tasks: Any, k: Any, icc: Any) -> float:
    """Number of independent attempts worth as much as ``n_tasks * k`` clustered ones.

    Estimand: ``n_tasks * k / design_effect(k, icc)``.

    Assumptions: as for ``design_effect``.
    """
    tasks = check_positive("n_tasks", n_tasks)
    attempts = check_positive("k", k)
    return tasks * attempts / design_effect(attempts, icc)


def se_mean(n_tasks: Any, k: Any, var_between: Any, var_within: Any) -> float:
    """Standard error of one condition's mean of task means: ``sqrt((tau^2 + sigma^2/k) / N)``.

    Estimand: the standard deviation, over repetitions of the whole experiment
    with new tasks and new attempts, of the mean of the task means.

    Assumptions: tasks are independent draws from the task population; attempts
    on a task are independent given the task; every task has ``k`` attempts.
    """
    tasks = check_positive("n_tasks", n_tasks)
    attempts = check_positive("k", k)
    tau2 = check_nonnegative("var_between", var_between)
    sigma2 = check_nonnegative("var_within", var_within)
    return math.sqrt((tau2 + sigma2 / attempts) / tasks)


def _paired_variance_per_task(
    k_a: Any, k_b: Any, omega2: Any, var_within_a: Any, var_within_b: Any
) -> float:
    attempts_a = check_positive("k_a", k_a)
    attempts_b = check_positive("k_b", k_b)
    return (
        check_nonnegative("omega2", omega2)
        + check_nonnegative("var_within_a", var_within_a) / attempts_a
        + check_nonnegative("var_within_b", var_within_b) / attempts_b
    )


def se_diff_paired(
    n_tasks: Any, k_a: Any, k_b: Any, omega2: Any, var_within_a: Any, var_within_b: Any
) -> float:
    """Standard error of a paired difference of task means.

    Estimand: the standard deviation of the estimated difference between two
    conditions run on the same ``n_tasks`` tasks, with ``k_a`` and ``k_b``
    attempts per task::

        sqrt((omega^2 + sigma_A^2 / k_a + sigma_B^2 / k_b) / n_tasks)

    Assumptions: tasks are independent draws from the task population; attempts
    are independent given the task, also across conditions; every task has the
    stated numbers of attempts.
    """
    tasks = check_positive("n_tasks", n_tasks)
    per_task = _paired_variance_per_task(k_a, k_b, omega2, var_within_a, var_within_b)
    return math.sqrt(per_task / tasks)


def se_diff_unpaired(
    n_a: Any,
    n_b: Any,
    k_a: Any,
    k_b: Any,
    var_between_a: Any,
    var_between_b: Any,
    var_within_a: Any,
    var_within_b: Any,
) -> float:
    """Standard error of a difference of means of two conditions run on different tasks.

    Estimand: the standard deviation of ``mean_A - mean_B`` when condition A is
    run on ``n_a`` tasks and condition B on ``n_b`` *other*, independently
    sampled tasks::

        sqrt((tau_A^2 + sigma_A^2 / k_a) / n_a + (tau_B^2 + sigma_B^2 / k_b) / n_b)

    Assumptions: the two task samples are independent; otherwise as for
    ``se_mean``.
    """
    variance_a = se_mean(n_a, k_a, var_between_a, var_within_a) ** 2
    variance_b = se_mean(n_b, k_b, var_between_b, var_within_b) ** 2
    return math.sqrt(variance_a + variance_b)


# ---------------------------------------------------------------------------
# Power and minimum detectable effect
# ---------------------------------------------------------------------------


def _check_df(df: Any) -> float | None:
    return None if df is None else check_positive("df", df)


def power_from_se(effect: Any, se: Any, *, alpha: float = 0.05, df: Any = None) -> float:
    """Power of a two-sided level-``alpha`` test of a zero effect.

    Estimand: the probability that the test rejects when the true effect is
    ``effect`` and the estimator has standard error ``se``.  With
    ``lambda = |effect| / se``:

    * ``df=None`` (normal test): ``Phi(lambda - z) + Phi(-lambda - z)`` with
      ``z = z_{1 - alpha/2}``;
    * ``df`` given (t-test, for example ``n_tasks - 1`` for the paired t-test):
      ``1 - F(t_c; df, lambda) + F(-t_c; df, lambda)`` with ``F`` the
      noncentral-t distribution function and ``t_c = t_{1 - alpha/2, df}``.

    Both tails are counted, so the power at ``effect = 0`` is ``alpha``.

    Assumptions: the estimator is normally distributed around the true effect
    and ``se`` is its true standard error (for the t version: the estimated
    standard error is independent of the estimate and chi-distributed with
    ``df`` degrees of freedom).  Power computed from an *observed* effect after
    the experiment is not informative.

    Raises
    ------
    ValueError
        If ``se`` or ``df`` is not positive, or ``alpha`` is not strictly
        between 0 and 1.
    """
    magnitude = abs(check_real("effect", effect))
    spread = check_positive("se", se)
    level = check_open_unit("alpha", alpha)
    freedom = _check_df(df)
    noncentrality = magnitude / spread
    if freedom is None:
        z = normal_quantile(1.0 - level / 2.0)
        return min(1.0, float(special.ndtr(noncentrality - z) + special.ndtr(-noncentrality - z)))
    critical = student_quantile(1.0 - level / 2.0, freedom)
    upper = 1.0 - float(special.nctdtr(freedom, noncentrality, critical))
    lower = float(special.nctdtr(freedom, noncentrality, -critical))
    # scipy returns NaN for the far tail once the noncentrality is large (about 8 and up),
    # where the true value is below 1e-17.
    if not math.isfinite(lower) or lower < 0.0:
        lower = 0.0
    if not math.isfinite(upper):
        upper = 1.0 if noncentrality > critical else 0.0
    return min(1.0, max(0.0, upper + lower))


def _multiplier(alpha: float, power: float, df: float | None) -> float:
    if df is None:
        return normal_quantile(1.0 - alpha / 2.0) + normal_quantile(power)
    return student_quantile(1.0 - alpha / 2.0, df) + student_quantile(power, df)


def mde_from_se(
    se: Any,
    *,
    alpha: float = 0.05,
    power: float = 0.8,
    df: Any = None,
    method: Literal["exact", "multiplier"] = "exact",
) -> float:
    """Minimum detectable effect: the true effect at which the test has the target power.

    Estimand: the smallest absolute effect that a two-sided level-``alpha`` test
    detects with probability ``power``, for an estimator with standard error
    ``se``.

    ``method="exact"`` (default)
        The effect at which ``power_from_se`` equals ``power``, found by root
        finding.
    ``method="multiplier"``
        ``(q_{1 - alpha/2} + q_{power}) * se`` with normal quantiles
        (``df=None``) or Student-t quantiles.  The usual textbook value; it
        ignores the far rejection tail and differs from the exact value in the
        third or fourth digit.

    Assumptions: as for ``power_from_se``.  ``power`` must exceed ``alpha``
    (at a zero effect the power is ``alpha``).

    Raises
    ------
    ValueError
        If ``se`` or ``df`` is not positive, ``alpha`` or ``power`` is not
        strictly between 0 and 1, or ``power <= alpha``.
    """
    spread = check_positive("se", se)
    level = check_open_unit("alpha", alpha)
    target = check_open_unit("power", power)
    freedom = _check_df(df)
    check_choice("method", method, ("exact", "multiplier"))
    if target <= level:
        raise ValueError(f"power ({target}) must exceed alpha ({level})")
    multiplier = _multiplier(level, target, freedom)
    if method == "multiplier":
        return multiplier * spread

    def shortfall(noncentrality: float) -> float:
        return power_from_se(noncentrality, 1.0, alpha=level, df=freedom) - target

    upper = 4.0 * (abs(multiplier) + 1.0)
    root = optimize.brentq(shortfall, 0.0, upper, xtol=1e-13, rtol=1e-13)
    return float(root) * spread


def required_tasks(
    effect: Any,
    k_a: Any,
    k_b: Any,
    omega2: Any,
    var_within_a: Any,
    var_within_b: Any,
    *,
    alpha: float = 0.05,
    power: float = 0.8,
    use_t: bool = True,
) -> RequiredTasks:
    """Number of tasks a paired design needs to detect ``effect`` with the target power.

    Estimand: the smallest N for which a two-sided level-``alpha`` test of the
    paired difference has power at least ``power`` when the true difference is
    ``effect``, with ``k_a`` and ``k_b`` attempts per task.

    ``n_real = (z_{1 - alpha/2} + z_{power})^2 * (omega^2 + sigma_A^2/k_a +
    sigma_B^2/k_b) / effect^2`` is the normal-approximation answer and
    ``ceil(n_real)`` the integer returned with ``use_t=False``.  With
    ``use_t=True`` (default) the integer is the smallest N at which the paired
    t-test with ``N - 1`` degrees of freedom reaches the power
    (``power_from_se(effect, sqrt(V / N), df=N - 1)``); it is typically two
    tasks more.

    Assumptions: as for ``se_diff_paired`` and ``power_from_se``; the variance
    inputs are the true values.  They never are, so plan with a range.

    Raises
    ------
    ValueError
        If ``effect`` is zero, the total variance is zero, ``power <= alpha``
        or an argument is out of range.
    """
    magnitude = abs(check_real("effect", effect))
    if magnitude == 0.0:
        raise ValueError("effect must not be 0: no number of tasks detects a zero difference")
    level = check_open_unit("alpha", alpha)
    target = check_open_unit("power", power)
    if target <= level:
        raise ValueError(f"power ({target}) must exceed alpha ({level})")
    if not isinstance(use_t, bool):
        raise TypeError("use_t must be True or False")
    per_task = _paired_variance_per_task(k_a, k_b, omega2, var_within_a, var_within_b)
    if per_task <= 0.0:
        raise ValueError("the variance per task is 0; there is nothing to plan")
    n_real = _multiplier(level, target, None) ** 2 * per_task / magnitude**2
    n = max(1, math.ceil(n_real - 1e-9))
    if use_t:

        def reaches(tasks: int) -> bool:
            achieved = power_from_se(
                magnitude, math.sqrt(per_task / tasks), alpha=level, df=tasks - 1
            )
            return achieved >= target

        n = max(2, n)
        while not reaches(n):
            n += 1
        while n > 2 and reaches(n - 1):
            n -= 1
    return RequiredTasks(n_real=n_real, n=n, use_t=use_t)


def type_s_m(effect: Any, se: Any, *, alpha: float = 0.05) -> TypeSM:
    """Power, wrong-sign probability and exaggeration ratio of a planned comparison.

    Estimands, for an estimate ``X ~ Normal(effect, se^2)`` declared
    significant when ``|X| > z_{1 - alpha/2} * se``:

    * ``power = P(significant)``;
    * ``type_s = P(X has the wrong sign | significant)``;
    * ``exaggeration = E[|X| | significant] / effect``.

    With ``lambda = effect / se`` and ``z = z_{1 - alpha/2}``:
    ``p_hi = 1 - Phi(z - lambda)``, ``p_lo = Phi(-z - lambda)``,
    ``power = p_hi + p_lo``, ``type_s = p_lo / power`` and
    ``exaggeration = (effect (p_hi - p_lo) + se (phi(z - lambda) +
    phi(-z - lambda))) / (power * effect)``.  This is the design analysis of
    Gelman and Carlin (2014) in closed form.

    Assumptions: the estimate is normal with known standard error; ``effect``
    is the true effect (pass its absolute value) and is positive.  The message
    for small experiments: when power is low, an estimate that reaches
    significance overstates the effect several-fold.

    Raises
    ------
    ValueError
        If ``effect`` or ``se`` is not positive.
    """
    magnitude = check_positive("effect", effect)
    spread = check_positive("se", se)
    level = check_open_unit("alpha", alpha)
    z = normal_quantile(1.0 - level / 2.0)
    noncentrality = magnitude / spread
    p_hi = float(special.ndtr(noncentrality - z))
    p_lo = float(special.ndtr(-noncentrality - z))
    power = p_hi + p_lo
    density = math.exp(-0.5 * (z - noncentrality) ** 2) + math.exp(-0.5 * (z + noncentrality) ** 2)
    expected_magnitude = magnitude * (p_hi - p_lo) + spread * density / math.sqrt(2.0 * math.pi)
    return TypeSM(
        power=power, type_s=p_lo / power, exaggeration=expected_magnitude / (power * magnitude)
    )


# ---------------------------------------------------------------------------
# Splitting a budget between tasks and attempts
# ---------------------------------------------------------------------------


def optimal_k_continuous(
    var_between: Any, var_within: Any, cost_task: Any, cost_attempt: Any
) -> float:
    """Cost-optimal number of attempts per task, before rounding.

    Estimand: the ``K`` that minimises the variance ``(tau^2 + sigma^2 / K) / N``
    for a fixed total cost ``N * (cost_task + K * cost_attempt)``::

        K* = sqrt((var_within / var_between) * (cost_task / cost_attempt))

    It does not depend on the budget: choose K, then buy as many tasks as the
    budget allows.  For a paired design call it once per condition with
    ``var_between = omega^2`` and that condition's within-task variance and
    attempt cost.

    Reading the result: ``0.0`` (no fixed cost per task, or no attempt noise)
    means a single attempt per task is best for as long as unused tasks remain;
    ``inf`` (no between-task variance) means the budget is best spent on
    attempts, not tasks; NaN means the split does not matter (neither
    between-task variance nor a reason to prefer attempts).  The value is a
    real number: round it and check neighbours with ``optimal_design``, which
    also handles a limited task pool.

    Assumptions: the variance model of the module docstring; costs are linear
    as stated; the number of available tasks is unlimited.

    Raises
    ------
    ValueError
        If a variance or ``cost_task`` is negative or ``cost_attempt`` is not
        positive.
    """
    tau2 = check_nonnegative("var_between", var_between)
    sigma2 = check_nonnegative("var_within", var_within)
    fixed = check_nonnegative("cost_task", cost_task)
    per_attempt = check_positive("cost_attempt", cost_attempt)
    numerator = sigma2 * fixed
    if tau2 == 0.0:
        return math.nan if numerator == 0.0 else math.inf
    return math.sqrt((sigma2 / tau2) * (fixed / per_attempt))


def _mde_pair(se: float, n_tasks: int, alpha: float, power: float) -> tuple[float, float]:
    if se == 0.0:
        return 0.0, 0.0
    normal = mde_from_se(se, alpha=alpha, power=power, method="multiplier")
    exact = mde_from_se(se, alpha=alpha, power=power, df=n_tasks - 1) if n_tasks >= 2 else math.nan
    return normal, exact


def paired_design(
    n_tasks: Any,
    k_a: Any,
    k_b: Any,
    omega2: Any,
    var_within_a: Any,
    var_within_b: Any,
    *,
    cost_task: Any = 0.0,
    cost_attempt_a: Any = 0.0,
    cost_attempt_b: Any = 0.0,
    alpha: float = 0.05,
    power: float = 0.8,
) -> PairedDesign:
    """Standard error, minimum detectable effect and cost of a given paired design.

    Estimands: for ``n_tasks`` tasks with ``k_a`` and ``k_b`` attempts per
    task, the standard error of the estimated paired difference
    (``se_diff_paired``), the minimum detectable effect at level ``alpha`` and
    the target ``power`` (normal multiplier, and exact for the paired t-test
    with ``n_tasks - 1`` degrees of freedom), and the total cost
    ``n_tasks * (cost_task + k_a * cost_attempt_a + k_b * cost_attempt_b)``.

    Assumptions: as for ``se_diff_paired`` and ``mde_from_se``.

    Raises
    ------
    ValueError
        If a count is not a positive whole number or another argument is out
        of range.
    """
    tasks = check_int("n_tasks", n_tasks, minimum=1)
    attempts_a = check_int("k_a", k_a, minimum=1)
    attempts_b = check_int("k_b", k_b, minimum=1)
    level = check_open_unit("alpha", alpha)
    target = check_open_unit("power", power)
    se = se_diff_paired(tasks, attempts_a, attempts_b, omega2, var_within_a, var_within_b)
    per_task_cost = (
        check_nonnegative("cost_task", cost_task)
        + attempts_a * check_nonnegative("cost_attempt_a", cost_attempt_a)
        + attempts_b * check_nonnegative("cost_attempt_b", cost_attempt_b)
    )
    mde_normal, mde_t = _mde_pair(se, tasks, level, target)
    return PairedDesign(
        n_tasks=tasks,
        k_a=attempts_a,
        k_b=attempts_b,
        cost=tasks * per_task_cost,
        se=se,
        mde_normal=mde_normal,
        mde_t=mde_t,
    )


#: Relative tolerance on "cost <= budget": a few orders above float rounding, far below a cent.
_BUDGET_RTOL = 1e-12


def _affordable_tasks(budget: float, per_task_cost: float, max_tasks: int | None) -> int:
    # The additive 1e-9 only forgives float error in the quotient (0.3 / 0.1 is
    # 2.9999999999999996, not 3).  It must not buy a task the budget cannot pay for: a design
    # whose cost exceeds the budget by more than float noise loses one task.
    tasks = math.floor(budget / per_task_cost + 1e-9)
    while tasks > 0 and tasks * per_task_cost > budget * (1.0 + _BUDGET_RTOL):
        tasks -= 1
    return tasks if max_tasks is None else min(tasks, max_tasks)


def _best(candidates: list[tuple[float, float, tuple[int, ...]]]) -> tuple[int, ...]:
    """Smallest variance; ties (relative 1e-12) by lower cost, then by the last key."""
    smallest = min(variance for variance, _, _ in candidates)
    tied = [item for item in candidates if item[0] <= smallest * (1.0 + _TIE_RTOL)]
    cheapest = min(cost for _, cost, _ in tied)
    tied = [item for item in tied if item[1] <= cheapest * (1.0 + _TIE_RTOL)]
    return min(key for _, _, key in tied)


def _check_search(
    budget: Any, max_tasks: Any, min_tasks: Any, max_k: Any
) -> tuple[float, int | None, int, int]:
    return (
        check_positive("budget", budget),
        None if max_tasks is None else check_int("max_tasks", max_tasks, minimum=1),
        max(2, check_int("min_tasks", min_tasks, minimum=1)),
        check_int("max_k", max_k, minimum=1),
    )


def optimal_design(
    budget: Any,
    omega2: Any,
    var_within_a: Any,
    var_within_b: Any,
    cost_task: Any,
    cost_attempt_a: Any,
    cost_attempt_b: Any,
    *,
    max_tasks: int | None = None,
    min_tasks: int = 20,
    max_k: int = 50,
    equal_k: bool = False,
    alpha: float = 0.05,
    power: float = 0.8,
) -> PairedDesign:
    """Cheapest-variance paired design within a budget, by integer search.

    Estimand: the numbers of tasks and of attempts per task and condition that
    minimise the variance of the estimated paired difference,
    ``(omega^2 + sigma_A^2 / k_a + sigma_B^2 / k_b) / N``, subject to
    ``N * (cost_task + k_a * cost_attempt_a + k_b * cost_attempt_b) <= budget``.

    Search: for every ``(k_a, k_b)`` with ``1 <= k <= max_k`` (only
    ``k_a = k_b`` when ``equal_k``), take the largest affordable
    ``N = floor(budget / cost per task)``, capped at ``max_tasks`` (the size of
    the task pool); skip designs with fewer than ``max(2, min_tasks)`` tasks;
    keep the smallest variance.  Ties are broken by lower cost, then smaller
    ``k_a + k_b``, then smaller ``k_a``.

    What to expect: without a fixed cost per task and with tasks to spare the
    answer is one attempt per task.  Attempts per task rise with attempt noise,
    with the fixed cost of a task and once the task pool is exhausted; with a
    limited pool, fewer tasks with one more attempt each can beat using every
    task.  ``min_tasks`` exists because the search drives N down when
    ``omega2`` is small, and ``omega2`` is rarely known well enough to justify
    a very small N.

    Assumptions: as for ``se_diff_paired``; the planning variances are the true
    ones; costs are linear.

    Raises
    ------
    ValueError
        If no design with at least ``max(2, min_tasks)`` tasks fits the budget,
        all three variances are 0, or an argument is out of range.
    """
    money, pool, floor_tasks, largest_k = _check_search(budget, max_tasks, min_tasks, max_k)
    if not isinstance(equal_k, bool):
        raise TypeError("equal_k must be True or False")
    variance_between = check_nonnegative("omega2", omega2)
    sigma2_a = check_nonnegative("var_within_a", var_within_a)
    sigma2_b = check_nonnegative("var_within_b", var_within_b)
    if variance_between + sigma2_a + sigma2_b <= 0.0:
        raise ValueError("omega2, var_within_a and var_within_b are all 0; nothing to optimise")
    fixed = check_nonnegative("cost_task", cost_task)
    cost_a = check_positive("cost_attempt_a", cost_attempt_a)
    cost_b = check_positive("cost_attempt_b", cost_attempt_b)
    candidates: list[tuple[float, float, tuple[int, ...]]] = []
    for attempts_a in range(1, largest_k + 1):
        for attempts_b in range(1, largest_k + 1):
            if equal_k and attempts_a != attempts_b:
                continue
            per_task_cost = fixed + attempts_a * cost_a + attempts_b * cost_b
            tasks = _affordable_tasks(money, per_task_cost, pool)
            if tasks < floor_tasks:
                continue
            variance = (variance_between + sigma2_a / attempts_a + sigma2_b / attempts_b) / tasks
            candidates.append(
                (
                    variance,
                    tasks * per_task_cost,
                    (attempts_a + attempts_b, attempts_a, attempts_b, tasks),
                )
            )
    if not candidates:
        raise ValueError(
            f"no feasible design: the budget {money!r} does not pay for {floor_tasks} tasks "
            "with one attempt per condition"
        )
    _, attempts_a, attempts_b, tasks = _best(candidates)
    return paired_design(
        tasks,
        attempts_a,
        attempts_b,
        variance_between,
        sigma2_a,
        sigma2_b,
        cost_task=fixed,
        cost_attempt_a=cost_a,
        cost_attempt_b=cost_b,
        alpha=alpha,
        power=power,
    )


def optimal_design_single(
    budget: Any,
    var_between: Any,
    var_within: Any,
    cost_task: Any,
    cost_attempt: Any,
    *,
    max_tasks: int | None = None,
    min_tasks: int = 20,
    max_k: int = 50,
) -> SingleDesign:
    """Cheapest-variance design for one condition's mean reward, by integer search.

    Estimand: the number of tasks N and of attempts per task K that minimise
    ``(tau^2 + sigma^2 / K) / N`` subject to
    ``N * (cost_task + K * cost_attempt) <= budget``.

    Search: for every ``K`` from 1 to ``max_k`` take the largest affordable N,
    capped at ``max_tasks``; skip designs with fewer than ``max(2, min_tasks)``
    tasks; keep the smallest variance, breaking ties by lower cost and then by
    smaller K.  The unconstrained real-valued optimum is
    ``optimal_k_continuous``.

    Assumptions: as for ``se_mean``; the planning variances are the true ones;
    costs are linear.

    Raises
    ------
    ValueError
        If no design with at least ``max(2, min_tasks)`` tasks fits the budget,
        both variances are 0, or an argument is out of range.
    """
    money, pool, floor_tasks, largest_k = _check_search(budget, max_tasks, min_tasks, max_k)
    tau2 = check_nonnegative("var_between", var_between)
    sigma2 = check_nonnegative("var_within", var_within)
    if tau2 + sigma2 <= 0.0:
        raise ValueError("var_between and var_within are both 0; nothing to optimise")
    fixed = check_nonnegative("cost_task", cost_task)
    per_attempt = check_positive("cost_attempt", cost_attempt)
    candidates: list[tuple[float, float, tuple[int, ...]]] = []
    for attempts in range(1, largest_k + 1):
        per_task_cost = fixed + attempts * per_attempt
        tasks = _affordable_tasks(money, per_task_cost, pool)
        if tasks < floor_tasks:
            continue
        variance = (tau2 + sigma2 / attempts) / tasks
        candidates.append((variance, tasks * per_task_cost, (attempts, tasks)))
    if not candidates:
        raise ValueError(
            f"no feasible design: the budget {money!r} does not pay for {floor_tasks} tasks "
            "with one attempt each"
        )
    attempts, tasks = _best(candidates)
    return SingleDesign(
        n_tasks=tasks,
        k=attempts,
        cost=tasks * (fixed + attempts * per_attempt),
        se=se_mean(tasks, attempts, tau2, sigma2),
    )
