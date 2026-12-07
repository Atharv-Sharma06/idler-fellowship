"""Edge cases and input validation (docs/research/eval_statistics.md sections 2.4, 4.1 and 4.3).

Zero successes, all successes, one task, constant data, unbalanced attempts and
NaN handling, plus the error messages for invalid arguments.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from stats_toydata import RAGGED, T1, row_means

from cascadebench import stats as cs

# ---------------------------------------------------------------------------
# Zero and all successes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0.0, 1.0])
def test_all_tasks_fail_or_all_succeed(value: float) -> None:
    """Section 2.4 degenerate case: se 0, Wilson interval with n_eff = N."""
    rows = [[value] * 3 for _ in range(10)]
    summary = cs.condition_mean(rows)
    assert summary.mean == value and summary.se == 0.0 and summary.degenerate
    assert summary.n_eff == 10
    plain = cs.binomial_interval(int(value) * 10, 10)
    assert (summary.wilson_lo, summary.wilson_hi) == pytest.approx((plain.lo, plain.hi), abs=1e-15)
    assert (summary.lo, summary.hi) == (value, value)  # zero-width t interval, flagged degenerate


def test_binomial_interval_extremes() -> None:
    for method in ("wilson", "clopper-pearson", "agresti-coull", "jeffreys"):
        low = cs.binomial_interval(0, 25, method=method)  # type: ignore[arg-type]
        high = cs.binomial_interval(25, 25, method=method)  # type: ignore[arg-type]
        assert 0.0 <= low.lo < low.hi < 1.0
        assert 0.0 < high.lo < high.hi <= 1.0
    assert cs.binomial_interval(0, 25, method="clopper-pearson").lo == 0.0
    assert cs.binomial_interval(25, 25, method="clopper-pearson").hi == 1.0


def test_paired_comparison_without_discordant_tasks() -> None:
    """K = 1 binary data where the conditions always agree."""
    a = [[1], [1], [0], [0], [1]]
    result = cs.paired_comparison(a, a)
    assert result.difference.diff == 0.0 and result.difference.p == 1.0
    assert result.difference.degenerate
    assert result.sign_flip.p == 1.0 and result.sign_flip.n_nonzero == 0
    assert result.mcnemar_midp is not None and result.mcnemar_midp.p == 1.0
    assert (
        result.binary_difference is not None
        and result.binary_difference.lo < 0 < result.binary_difference.hi
    )


# ---------------------------------------------------------------------------
# One task
# ---------------------------------------------------------------------------


def test_one_task() -> None:
    """Section 4.1: quantities that are undefined for valid data are NaN, flagged degenerate."""
    summary = cs.condition_mean([[1, 0, 1]])
    assert summary.mean == pytest.approx(2 / 3)
    assert all(
        math.isnan(v)
        for v in (summary.se, summary.lo, summary.hi, summary.wilson_lo, summary.n_eff)
    )
    assert summary.degenerate and summary.df == 0
    single = cs.mean_ci([0.4])
    assert math.isnan(single.se) and single.df == 0
    paired = cs.paired_diff_ci([0.5], [0.25])
    assert paired.diff == 0.25 and math.isnan(paired.p) and math.isnan(paired.lo)
    clustered = cs.clustered_mean_se([1, 0, 1], [7, 7, 7], weights="unit")
    assert clustered.n_clusters == 1 and math.isnan(clustered.se)
    with pytest.raises(ValueError, match="at least two tasks"):
        cs.variance_components([[1, 0]])
    with pytest.raises(ValueError, match="at least two tasks"):
        cs.paired_variance_components([[1, 0]], [[0, 0]])
    boot = cs.bootstrap_mean_ci([0.3], rng=np.random.default_rng(0), n_resamples=10)
    assert boot.degenerate and boot.se == 0.0 and boot.lo == boot.hi == 0.3


# ---------------------------------------------------------------------------
# Constant data
# ---------------------------------------------------------------------------


def test_constant_values() -> None:
    estimate = cs.mean_ci([0.3] * 6)
    assert estimate.se == 0.0 and estimate.lo == estimate.hi == pytest.approx(0.3)
    paired = cs.paired_diff_ci([0.5] * 5, [0.25] * 5)
    assert paired.degenerate and math.isnan(paired.t) and math.isnan(paired.p)
    assert paired.lo == paired.hi == 0.25
    # Rounding noise does not turn a constant sample into a tiny standard error.
    noisy = [0.1 + 0.2, 0.3, 0.6 - 0.3]
    assert cs.mean_ci(noisy).se == 0.0
    welch = cs.welch_diff_ci([0.2, 0.2], [0.2, 0.2])
    assert welch.degenerate and welch.p == 1.0
    welch = cs.welch_diff_ci([0.4, 0.4], [0.2, 0.2])
    assert welch.degenerate and math.isnan(welch.p)
    boot = cs.cluster_bootstrap_ci(
        [[0.5, 0.5]] * 6, rng=np.random.default_rng(1), n_resamples=50, method="bca"
    )
    assert boot.degenerate


# ---------------------------------------------------------------------------
# Unbalanced attempts and missing attempts
# ---------------------------------------------------------------------------


def test_unbalanced_attempts_weight_tasks_equally() -> None:
    """Section 2.3: tasks with unequal attempt counts still get weight 1/N."""
    summary = cs.condition_mean(RAGGED)
    means = row_means(RAGGED)
    assert summary.mean == pytest.approx(float(np.mean(means)))
    assert summary.se == pytest.approx(cs.mean_ci(means).se)
    assert (summary.min_attempts, summary.max_attempts, summary.balanced) == (1, 4, False)
    pooled = sum(sum(r) for r in RAGGED) / sum(len(r) for r in RAGGED)
    assert summary.mean != pytest.approx(
        pooled
    )  # the attempt-weighted ratio is a different estimand
    values = [v for row in RAGGED for v in row]
    clusters = [i for i, row in enumerate(RAGGED) for _ in row]
    unit = cs.clustered_mean_se(values, clusters, weights="unit")
    assert unit.mean == pytest.approx(pooled)


def test_nan_marks_missing_attempts_in_matrices_only() -> None:
    matrix = np.array([[1.0, np.nan, 1.0], [0.0, 0.0, np.nan], [1.0, 0.0, 1.0]])
    summary = cs.condition_mean(matrix)
    assert summary.n_attempts == 7
    assert summary.mean == pytest.approx(np.mean([1.0, 0.0, 2 / 3]))
    ragged_with_none = [[1.0, None, 1.0], [0.0, 0.0], [1.0, 0.0, 1.0]]
    assert cs.condition_mean(ragged_with_none).mean == pytest.approx(summary.mean)
    for function in (cs.mean_ci, cs.paired_diff_ci, cs.sign_flip_pvalue, cs.holm):
        with pytest.raises(ValueError, match=r"NaN|finite"):
            function([0.1, math.nan, 0.3])
    with pytest.raises(ValueError, match="no valid attempt"):
        cs.condition_mean(np.array([[1.0, 0.0], [np.nan, np.nan]]))


# ---------------------------------------------------------------------------
# Validation of arguments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "error", "match"),
    [
        (lambda: cs.binomial_interval(5, 0), ValueError, "n must be at least 1"),
        (lambda: cs.binomial_interval(-1, 5), ValueError, "successes"),
        (lambda: cs.binomial_interval(6, 5), ValueError, "must not exceed"),
        (lambda: cs.binomial_interval(2.5, 5), ValueError, "whole number"),
        (lambda: cs.binomial_interval(2, 5, confidence=1.0), ValueError, "confidence"),
        (lambda: cs.binomial_interval(2, 5, method="exact"), ValueError, "method"),
        (lambda: cs.binomial_interval(True, 5), TypeError, "bool"),
        (lambda: cs.mean_ci([]), ValueError, "at least 1"),
        (lambda: cs.mean_ci([0.1], dist="normal"), ValueError, "dist"),
        (lambda: cs.paired_diff_ci([0.1, 0.2], [0.1]), ValueError, "same tasks"),
        (lambda: cs.clustered_mean_se([1, 0], [0], weights="unit"), ValueError, "labels"),
        (
            lambda: cs.clustered_mean_se([1, 0], [0, None], weights="unit"),
            ValueError,
            "missing label",
        ),
        (lambda: cs.clustered_mean_se([1, 0], [0, 1], weights="tasks"), ValueError, "weights"),
        (
            lambda: cs.stratified_mean_se([1, 0], ["a", "b"], weights={"a": 0.7, "b": 0.7}),
            ValueError,
            "sum to 1",
        ),
        (
            lambda: cs.stratified_mean_se([1, 0], ["a", "b"], weights={"a": 1.0}),
            ValueError,
            "exactly the strata",
        ),
        (lambda: cs.wilson_effective_interval(1.2, 0.1, 5), ValueError, r"\[0, 1\]"),
        (lambda: cs.mcnemar(-1, 2), ValueError, "at least 0"),
        (lambda: cs.paired_binary_diff_ci(0, 0, 0, 0), ValueError, "empty"),
        (lambda: cs.paired_binary_table([1, 0.5], [1, 0]), ValueError, "only 0 and 1"),
        (lambda: cs.sign_flip_pvalue([0.1], max_exact_n=41), ValueError, "at most 40"),
        (lambda: cs.holm([0.2, 1.2]), ValueError, r"\[0, 1\]"),
        (lambda: cs.benjamini_hochberg([0.2], dependence="any"), ValueError, "dependence"),
        (lambda: cs.pass_at_k(3, 5, 6), ValueError, "must not exceed n"),
        (lambda: cs.pass_hat_k(6, 5, 2), ValueError, "must not exceed n"),
        (lambda: cs.task_pass_at_k([[1, 0.5]], 1), ValueError, "binary"),
        (lambda: cs.task_pass_at_k([[1, 0], [1]], 2), ValueError, "at least k"),
        (lambda: cs.binary_variances(1.2, 0.5), ValueError, "p must lie"),
        (lambda: cs.var_delta(0.1, 0.1, 1.5), ValueError, "corr"),
        (lambda: cs.se_mean(0, 1, 0.1, 0.1), ValueError, "n_tasks"),
        (lambda: cs.se_diff_paired(10, 1, 1, -0.1, 0.1, 0.1), ValueError, "omega2"),
        (lambda: cs.se_mean(10, 1, math.inf, 0.1), ValueError, "finite"),
        (lambda: cs.power_from_se(0.1, 0.0), ValueError, "se"),
        (lambda: cs.power_from_se(0.1, 0.1, alpha=0.0), ValueError, "alpha"),
        (lambda: cs.power_from_se(0.1, 0.1, df=0), ValueError, "df"),
        (lambda: cs.mde_from_se(0.1, power=0.04), ValueError, "must exceed alpha"),
        (lambda: cs.required_tasks(0.0, 1, 1, 0.1, 0.1, 0.1), ValueError, "effect"),
        (lambda: cs.required_tasks(0.1, 1, 1, 0.0, 0.0, 0.0), ValueError, "variance per task"),
        (lambda: cs.type_s_m(-0.1, 1.0), ValueError, "effect"),
        (
            lambda: cs.optimal_design(1.0, 0.02, 0.15, 0.15, 0.0, 0.5, 0.5),
            ValueError,
            "no feasible design",
        ),
        (lambda: cs.optimal_design(300, 0.0, 0.0, 0.0, 0.0, 0.5, 0.5), ValueError, "all 0"),
        (
            lambda: cs.optimal_design_single(5.0, 0.02, 0.15, 0.0, 0.5),
            ValueError,
            "no feasible design",
        ),
        (lambda: cs.group_sequential_bounds(0), ValueError, "n_looks"),
        (lambda: cs.group_sequential_bounds(2, info=[0.6, 0.5]), ValueError, "fractions"),
        (lambda: cs.group_sequential_bounds(2, info=[0.5, 0.9]), ValueError, "must be 1"),
        (lambda: cs.group_sequential_bounds(2, info=[0.0, 1.0]), ValueError, r"\(0, 1\]"),
        (lambda: cs.group_sequential_bounds(2, info=[0.5]), ValueError, "fractions for 2 looks"),
        (lambda: cs.group_sequential_bounds(2, kind="haybittle"), ValueError, "kind"),
        (lambda: cs.repeated_looks_alpha(3, alpha=1.5), ValueError, "alpha"),
        (lambda: cs.crossing_probability([2.0, -1.0]), ValueError, "positive"),
    ],
)
def test_invalid_arguments_raise_clear_errors(call, error: type, match: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(error, match=match):
        call()


def test_randomness_needs_an_explicit_generator() -> None:
    """No global random state: a bootstrap or a Monte Carlo test without a Generator fails."""
    with pytest.raises(TypeError, match="Generator"):
        cs.bootstrap_mean_ci(T1[0], rng=None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Generator"):
        cs.cluster_bootstrap_ci(T1, rng=np.random.RandomState(0))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Generator"):
        cs.paired_cluster_bootstrap_ci(T1, T1, rng=3)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Generator"):
        cs.sign_flip_pvalue([0.25] * 25)
    # An exact sign-flip test needs no random numbers at all.
    assert cs.sign_flip_pvalue([0.25] * 20).exact


def test_optimal_design_single_and_paired_design() -> None:
    """Single-condition integer search agrees with the continuous optimum's neighbourhood."""
    design = cs.optimal_design_single(300, 0.02, 0.15, 2.0, 0.5)
    k_star = cs.optimal_k_continuous(0.02, 0.15, 2.0, 0.5)
    assert abs(design.k - k_star) < 1.5
    assert design.cost <= 300
    fixed = cs.paired_design(100, 3, 3, 0.02, 0.15, 0.15, cost_attempt_a=0.5, cost_attempt_b=0.5)
    assert fixed.cost == pytest.approx(300.0)
    assert fixed.se == pytest.approx(math.sqrt(0.0012))
    zero = cs.paired_design(50, 2, 2, 0.0, 0.0, 0.0)
    assert zero.se == 0.0 and zero.mde_t == 0.0


def test_task_means_is_the_only_function_accepting_an_empty_task() -> None:
    """Section 4.3 F2: a task with no valid attempt has mean NaN and count 0."""
    result = cs.task_means([[math.nan], [1.0, 0.0]])
    assert math.isnan(result.means[0]) and result.counts.tolist() == [0, 2]
