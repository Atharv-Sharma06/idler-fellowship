"""Seeded Monte Carlo checks of coverage, type I error and the variance formulas (marker: slow).

These repeat, on a few cells, the studies of docs/research/eval_statistics.md
section 5 with the package's own functions.  Every generator is seeded, so the
outcome is deterministic; the thresholds leave at least three Monte Carlo
standard errors of room around the values the specification reports.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from cascadebench import stats as cs

pytestmark = pytest.mark.slow


def beta_population(
    rng: np.random.Generator, theta: float, icc: float, size: tuple[int, ...]
) -> np.ndarray:
    """Task pass probabilities with mean theta and intraclass correlation icc (section 5.1)."""
    total = 1 / icc - 1
    return rng.beta(theta * total, (1 - theta) * total, size=size)


@pytest.mark.parametrize(
    ("theta", "icc", "n_tasks", "k", "floor"),
    [
        (0.5, 0.2, 20, 3, 0.92),
        (0.3, 0.5, 50, 5, 0.92),
        (0.9, 0.2, 100, 1, 0.92),
        (0.1, 0.8, 20, 3, 0.88),  # the worst cell of section 5.1 (reported 0.909)
    ],
)
def test_f5_wilson_effective_coverage(
    theta: float, icc: float, n_tasks: int, k: int, floor: float
) -> None:
    """Section 5.1: the Wilson interval with n_eff covers 0.909 to 0.975 for binary rewards."""
    rng = np.random.default_rng(51)
    replications = 2000
    covered = 0
    for _ in range(replications):
        p = beta_population(rng, theta, icc, (n_tasks,))
        rows = (rng.random((n_tasks, k)) < p[:, None]).astype(float)
        summary = cs.condition_mean(rows)
        covered += summary.wilson_lo <= theta <= summary.wilson_hi
    coverage = covered / replications
    assert floor <= coverage <= 0.985, coverage


def test_pooled_attempt_interval_under_covers() -> None:
    """Section 5.1 / 2.12: the Wald interval on pooled attempts covers about
    2 Phi(1.96 / sqrt(1 + (K - 1) ICC)) - 1 = 0.74 at K = 5, ICC = 0.5; the task-level
    intervals do not have that problem."""
    rng = np.random.default_rng(52)
    theta, icc, n_tasks, k, replications = 0.3, 0.5, 50, 5, 2000
    pooled = task_level = 0
    for _ in range(replications):
        p = beta_population(rng, theta, icc, (n_tasks,))
        rows = (rng.random((n_tasks, k)) < p[:, None]).astype(float)
        wald = cs.binomial_interval(int(rows.sum()), n_tasks * k, method="wald")
        pooled += wald.lo <= theta <= wald.hi
        summary = cs.condition_mean(rows)
        task_level += summary.wilson_lo <= theta <= summary.wilson_hi
    predicted = (
        2
        * 0.5
        * (1 + math.erf(1.959963984540 / math.sqrt(cs.design_effect(k, icc)) / math.sqrt(2)))
        - 1
    )
    assert abs(pooled / replications - predicted) < 0.04
    assert pooled / replications < 0.80
    assert task_level / replications > 0.92


def logit_paired_data(
    rng: np.random.Generator,
    beta: float,
    sigma_u: float,
    sigma_v: float,
    n_tasks: int,
    k: int,
    shift: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Section 5.2 model: logit p_ic = beta_c + u_i + v_ic, K Bernoulli attempts per task."""
    u = rng.normal(0, sigma_u, n_tasks)
    p_a = 1 / (1 + np.exp(-(beta + u + rng.normal(0, sigma_v, n_tasks))))
    p_b = 1 / (1 + np.exp(-(beta + shift + u + rng.normal(0, sigma_v, n_tasks))))
    a = (rng.random((n_tasks, k)) < p_a[:, None]).astype(float)
    b = (rng.random((n_tasks, k)) < p_b[:, None]).astype(float)
    return a, b


@pytest.mark.parametrize(
    ("beta", "sigma_u", "sigma_v", "n_tasks", "k"),
    [(0.0, 2.0, 1.0, 20, 3), (-1.5, 1.0, 1.0, 50, 1), (0.0, 3.0, 2.0, 20, 5)],
)
def test_f10_paired_t_type_one_error(
    beta: float, sigma_u: float, sigma_v: float, n_tasks: int, k: int
) -> None:
    """Sections 4.6 and 5.2: the paired t-test on per-task differences rejects at most about
    5% under the null (reported 0.041 to 0.056); the exact sign-flip test is valid too."""
    rng = np.random.default_rng(int(100 * sigma_u + 10 * k + n_tasks))
    replications = 4000
    t_rejections = flip_rejections = 0
    for _ in range(replications):
        a, b = logit_paired_data(rng, beta, sigma_u, sigma_v, n_tasks, k)
        differences = a.mean(axis=1) - b.mean(axis=1)
        result = cs.paired_diff_ci(differences)
        t_rejections += (not math.isnan(result.p)) and result.p <= 0.05
        flip_rejections += (
            cs.sign_flip_pvalue(
                differences, max_exact_n=20 if n_tasks <= 20 else 0, rng=rng, n_resamples=499
            ).p
            <= 0.05
        )
    t_rate = t_rejections / replications
    assert 0.03 <= t_rate <= 0.065, t_rate
    assert flip_rejections / replications <= 0.058


def test_attempt_level_mcnemar_is_anti_conservative() -> None:
    """Section 2.5 / 5.2: McNemar on N x K attempt pairs rejects far more than 5% under the null
    when the condition effect varies by task; the per-task analysis does not."""
    rng = np.random.default_rng(55)
    replications, n_tasks, k = 3000, 50, 5
    attempt_level = task_level = 0
    for _ in range(replications):
        a, b = logit_paired_data(rng, 0.0, 2.0, 1.0, n_tasks, k)
        b10 = int(np.sum((a == 1) & (b == 0)))
        c01 = int(np.sum((a == 0) & (b == 1)))
        attempt_level += cs.mcnemar(b10, c01, method="asymptotic").p <= 0.05
        task_level += cs.paired_comparison(a, b, rng=rng, n_resamples=199).difference.p <= 0.05
    assert attempt_level / replications > 0.08
    assert task_level / replications <= 0.065


def _uniform_shift_model(
    rng: np.random.Generator, n_tasks: int, k_a: np.ndarray, k_b: np.ndarray, delta: float
):
    """mu_A ~ U(0.2, 0.8); mu_B = mu_A + delta + e with e = +-0.1: omega^2 = 0.01 exactly."""
    mu_a = rng.uniform(0.2, 0.8, n_tasks)
    mu_b = mu_a + delta + rng.choice([-0.1, 0.1], n_tasks)
    rows_a = [list((rng.random(k) < m).astype(float)) for k, m in zip(k_a, mu_a, strict=True)]
    rows_b = [list((rng.random(k) < m).astype(float)) for k, m in zip(k_b, mu_b, strict=True)]
    return rows_a, rows_b


@pytest.mark.parametrize("balanced", [True, False])
def test_paired_variance_formula_and_power(balanced: bool) -> None:
    """Section 3.1 formula (2) and section 3.3 formula (4), checked by simulation (5.2 reports
    SD ratios 0.971 to 1.026 and power differences -0.014 to +0.019).  The unbalanced cell
    uses the mean of 1/K_i in place of 1/K (section 3.1), which the specification did not
    validate by simulation."""
    rng = np.random.default_rng(56 + balanced)
    n_tasks, delta = 100, 0.08
    k_a = np.full(n_tasks, 3)
    k_b = np.full(n_tasks, 3) if balanced else rng.integers(1, 6, n_tasks)
    sigma2_a = 0.5 - (0.03 + 0.25)  # E[mu (1 - mu)] for U(0.2, 0.8)
    mean_b = 0.5 + delta
    sigma2_b = mean_b - (0.03 + 0.01 + mean_b**2)
    variance = (0.01 + sigma2_a * np.mean(1 / k_a) + sigma2_b * np.mean(1 / k_b)) / n_tasks
    replications = 4000
    estimates = np.empty(replications)
    rejections = 0
    for r in range(replications):
        rows_a, rows_b = _uniform_shift_model(rng, n_tasks, k_a, k_b, delta)
        result = cs.paired_comparison(rows_b, rows_a, rng=rng, n_resamples=99)
        estimates[r] = result.difference.diff
        rejections += result.difference.p <= 0.05
    ratio = float(np.std(estimates, ddof=1)) / math.sqrt(variance)
    assert 0.965 <= ratio <= 1.035, ratio
    assert abs(float(np.mean(estimates)) - delta) < 4 * math.sqrt(variance / replications)
    predicted = cs.power_from_se(delta, math.sqrt(variance), df=n_tasks - 1)
    assert abs(rejections / replications - predicted) < 0.03, (rejections / replications, predicted)


def test_two_stage_bootstrap_inflates_the_standard_error() -> None:
    """Section 5.4: with identical tasks and K = 10 the two-stage bootstrap SE is about
    sqrt(1 + (K - 1)/K) = 1.38 times the task-only one (simulated there: 1.39); never above sqrt(2)."""
    rng = np.random.default_rng(57)
    ratios = []
    for _ in range(150):
        rows = (rng.random((50, 10)) < 0.5).astype(float)
        task_only = cs.cluster_bootstrap_ci(rows, rng=rng, n_resamples=400)
        two_stage = cs.cluster_bootstrap_ci(rows, rng=rng, n_resamples=400, resample_attempts=True)
        ratios.append(two_stage.se / task_only.se)
    mean_ratio = float(np.mean(ratios))
    assert 1.30 <= mean_ratio <= math.sqrt(2) + 0.02, mean_ratio


def test_cluster_bootstrap_coverage() -> None:
    """Section 5.1: the percentile cluster bootstrap covers like the t interval (0.93 on average)."""
    rng = np.random.default_rng(58)
    theta, replications = 0.3, 600
    covered = 0
    for _ in range(replications):
        p = beta_population(rng, theta, 0.5, (50,))
        rows = (rng.random((50, 3)) < p[:, None]).astype(float)
        interval = cs.cluster_bootstrap_ci(rows, rng=rng, n_resamples=1000)
        covered += interval.lo <= theta <= interval.hi
    assert 0.90 <= covered / replications <= 0.98


def test_group_sequential_constants_by_simulation() -> None:
    """Section 3.8: Monte Carlo with 400,000 paths reproduces the computed crossing probabilities."""
    rng = np.random.default_rng(59)
    paths = 400_000
    increments = rng.standard_normal((paths, 5)) * math.sqrt(1 / 5)
    z = np.cumsum(increments, axis=1) / np.sqrt(np.arange(1, 6) / 5)
    peeking = float(np.mean(np.any(np.abs(z) >= 1.959963984540, axis=1)))
    assert abs(peeking - cs.repeated_looks_alpha(5)) < 4 * math.sqrt(0.14 * 0.86 / paths)
    pocock = cs.group_sequential_bounds(5).bounds[0]
    crossing = float(np.mean(np.any(np.abs(z) >= pocock, axis=1)))
    assert abs(crossing - 0.05) < 4 * math.sqrt(0.05 * 0.95 / paths)
    obf = np.asarray(cs.group_sequential_bounds(5, kind="obrien-fleming").bounds)
    crossing = float(np.mean(np.any(np.abs(z) >= obf, axis=1)))
    assert abs(crossing - 0.05) < 4 * math.sqrt(0.05 * 0.95 / paths)
