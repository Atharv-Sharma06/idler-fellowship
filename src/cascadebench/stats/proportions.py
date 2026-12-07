"""Confidence intervals for a binomial proportion.

``binomial_interval`` is for ``x`` successes in ``n`` *independent* Bernoulli
trials with a common success probability: tasks scored once each, or the
attempts on a single task.  It is not for attempts pooled over tasks: attempts
on the same task are correlated, and an interval that counts them as
independent is too narrow by the factor ``sqrt(1 + (K - 1) * ICC)``.

``wilson_effective_interval`` is the interval for a pass rate estimated from
several attempts per task.  It keeps the Wilson shape, which behaves well near
0 and 1, but takes its width from the task-level standard error.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

from scipy import special

from cascadebench.stats._validation import (
    check_choice,
    check_confidence,
    check_int,
    check_nonnegative,
    check_positive,
    check_unit_interval,
    normal_quantile,
)

__all__ = [
    "BINOMIAL_METHODS",
    "BinomialInterval",
    "BinomialMethod",
    "EffectiveWilsonInterval",
    "binomial_interval",
    "wilson_effective_interval",
]

BinomialMethod = Literal[
    "wilson", "clopper-pearson", "agresti-coull", "jeffreys", "wald", "bayes-uniform"
]

BINOMIAL_METHODS: Final[tuple[str, ...]] = (
    "wilson",
    "clopper-pearson",
    "agresti-coull",
    "jeffreys",
    "wald",
    "bayes-uniform",
)


@dataclass(frozen=True)
class BinomialInterval:
    """A two-sided interval for a binomial proportion.

    ``estimate`` is ``successes / n``.  The Jeffreys and uniform-prior
    intervals do not contain it when ``successes`` is 0 or ``n``.
    """

    successes: int
    n: int
    estimate: float
    lo: float
    hi: float
    confidence: float
    method: str


@dataclass(frozen=True)
class EffectiveWilsonInterval:
    """A Wilson interval computed with an effective sample size ``n_eff``."""

    mean: float
    lo: float
    hi: float
    n_eff: float
    confidence: float


def wilson_bounds(p: float, n: float, z: float) -> tuple[float, float]:
    """Wilson score limits for a proportion ``p`` observed on ``n`` (possibly fractional) trials."""
    denominator = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denominator
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denominator
    lo = 0.0 if p <= 0.0 else max(0.0, center - half)
    hi = 1.0 if p >= 1.0 else min(1.0, center + half)
    return lo, hi


def binomial_interval(
    successes: Any,
    n: Any,
    *,
    confidence: float = 0.95,
    method: BinomialMethod = "wilson",
) -> BinomialInterval:
    """Two-sided confidence interval for a binomial proportion.

    Estimand: the success probability ``p`` of ``n`` independent Bernoulli
    trials that share it.

    Assumptions: the trials are independent and identically distributed.  Use
    it for tasks attempted once each or for the attempts on one task, never for
    attempts pooled across tasks.

    With ``p_hat = successes / n``, ``alpha = 1 - confidence`` and
    ``z = Phi^-1(1 - alpha / 2)``:

    ``"wilson"`` (default)
        ``(p_hat + z^2/(2n) +- z sqrt(p_hat (1 - p_hat)/n + z^2/(4 n^2))) / (1 + z^2/n)``.
        Close to nominal coverage for small ``n``; recommended.
    ``"clopper-pearson"``
        ``lo = BetaInv(alpha/2; x, n - x + 1)`` (0 if ``x = 0``),
        ``hi = BetaInv(1 - alpha/2; x + 1, n - x)`` (1 if ``x = n``).  Coverage
        is at least nominal for every ``p``, and usually well above it.
    ``"agresti-coull"``
        ``n~ = n + z^2``, ``p~ = (x + z^2/2) / n~``, ``p~ +- z sqrt(p~ (1 - p~)/n~)``.
    ``"jeffreys"``
        The ``alpha/2`` and ``1 - alpha/2`` quantiles of ``Beta(x + 1/2, n - x + 1/2)``.
    ``"wald"``
        ``p_hat +- z sqrt(p_hat (1 - p_hat)/n)``.  For comparison only: it
        under-covers badly and has zero width at 0 or ``n`` successes.
    ``"bayes-uniform"``
        The same quantiles of ``Beta(x + 1, n - x + 1)`` (uniform prior).

    Every limit is clipped to [0, 1].

    Raises
    ------
    ValueError
        If ``n < 1``, ``successes`` is outside ``0..n``, either is not a whole
        number, ``confidence`` is not strictly between 0 and 1, or ``method``
        is unknown.
    """
    trials = check_int("n", n, minimum=1)
    x = check_int("successes", successes, minimum=0)
    if x > trials:
        raise ValueError(f"successes ({x}) must not exceed n ({trials})")
    level = check_confidence(confidence)
    check_choice("method", method, BINOMIAL_METHODS)
    alpha = 1.0 - level
    z = normal_quantile(1.0 - alpha / 2.0)
    p_hat = x / trials
    if method == "wilson":
        lo, hi = wilson_bounds(p_hat, trials, z)
    elif method == "wald":
        half = z * math.sqrt(p_hat * (1.0 - p_hat) / trials)
        lo, hi = p_hat - half, p_hat + half
    elif method == "agresti-coull":
        n_tilde = trials + z * z
        p_tilde = (x + z * z / 2.0) / n_tilde
        half = z * math.sqrt(p_tilde * (1.0 - p_tilde) / n_tilde)
        lo, hi = p_tilde - half, p_tilde + half
    elif method == "clopper-pearson":
        lo = 0.0 if x == 0 else float(special.betaincinv(x, trials - x + 1, alpha / 2.0))
        hi = 1.0 if x == trials else float(special.betaincinv(x + 1, trials - x, 1.0 - alpha / 2.0))
    else:
        prior = 0.5 if method == "jeffreys" else 1.0
        a, b = x + prior, trials - x + prior
        lo = float(special.betaincinv(a, b, alpha / 2.0))
        hi = float(special.betaincinv(a, b, 1.0 - alpha / 2.0))
    return BinomialInterval(
        successes=x,
        n=trials,
        estimate=p_hat,
        lo=min(1.0, max(0.0, lo)),
        hi=min(1.0, max(0.0, hi)),
        confidence=level,
        method=method,
    )


def wilson_effective_interval(
    mean: Any,
    se: Any,
    n_fallback: Any,
    *,
    confidence: float = 0.95,
    n_max: Any = None,
) -> EffectiveWilsonInterval:
    """Wilson interval for a mean pass rate, with the sample size implied by its standard error.

    Estimand: the population mean reward of one condition (the mean over the
    task population of each task's expected reward).

    The effective sample size is the number of independent Bernoulli trials
    that would give the observed standard error::

        n_eff = mean * (1 - mean) / se**2      if se > 0 and 0 < mean < 1
        n_eff = n_fallback                     otherwise
        n_eff = min(n_eff, n_max) if n_max is given;  then  n_eff = max(n_eff, 1)

    and the interval is the Wilson interval for proportion ``mean`` on
    ``n_eff`` trials.  Pass the task-level ``mean`` and ``se`` (``mean_ci`` of
    the task means), the number of tasks as ``n_fallback`` (used when every
    task mean is 0 or every one is 1, where ``se`` is 0), and the total number
    of attempts as ``n_max`` for binary rewards (the interval is then never
    narrower than the Wilson interval that treats all attempts as independent).

    Assumptions: tasks are independent; ``se`` is a valid standard error of
    ``mean``.  The effective-sample-size idea is the one Inspect documents for
    its clustered Wilson interval; this formula for ``n_eff`` is this project's
    choice and is supported by simulation only, for binary rewards (coverage of
    nominal 95% intervals between 0.91 and 0.98 for 20 to 100 tasks).  For
    fractional rewards it is a heuristic.

    A standard error of NaN (a single task) is treated like 0: the interval
    falls back to ``n_fallback``.
    """
    centre = check_unit_interval("mean", mean)
    level = check_confidence(confidence)
    fallback = check_positive("n_fallback", n_fallback)
    is_nan = isinstance(se, float) and math.isnan(se)
    spread = 0.0 if is_nan else check_nonnegative("se", se)
    if spread > 0.0 and 0.0 < centre < 1.0:
        n_eff = centre * (1.0 - centre) / (spread * spread)
    else:
        n_eff = fallback
    if n_max is not None:
        n_eff = min(n_eff, check_positive("n_max", n_max))
    n_eff = max(n_eff, 1.0)
    z = normal_quantile(1.0 - (1.0 - level) / 2.0)
    lo, hi = wilson_bounds(centre, n_eff, z)
    return EffectiveWilsonInterval(mean=centre, lo=lo, hi=hi, n_eff=n_eff, confidence=level)
