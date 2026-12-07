"""Independent cross-checks against scipy.stats and statsmodels on seeded random inputs.

docs/research/eval_statistics.md section 4.6 asks for these comparisons for F1,
F3, F4, F7, F10, F11, F12 (exact path), F13, F16, F17, F27, F28 and F33.  statsmodels
and pandas are used here only; the package itself never imports them.
"""

from __future__ import annotations

import itertools
import math
import warnings

import numpy as np
import pytest
from scipy import stats as sps

from cascadebench import stats as cs

sm = pytest.importorskip("statsmodels.api")
from statsmodels.stats import multitest  # noqa: E402
from statsmodels.stats.contingency_tables import mcnemar as sm_mcnemar  # noqa: E402
from statsmodels.stats.power import TTestPower, normal_power  # noqa: E402
from statsmodels.stats.proportion import proportion_confint  # noqa: E402

SEEDS = range(12)


@pytest.mark.parametrize("seed", SEEDS)
def test_f1_against_statsmodels_and_scipy(seed: int) -> None:
    """F1 = statsmodels proportion_confint and scipy binomtest().proportion_ci."""
    rng = np.random.default_rng(seed)
    for _ in range(20):
        n = int(rng.integers(1, 200))
        x = int(rng.integers(0, n + 1))
        confidence = float(rng.choice([0.8, 0.9, 0.95, 0.99]))
        alpha = 1 - confidence
        for ours, theirs in (
            ("wilson", "wilson"),
            ("clopper-pearson", "beta"),
            ("agresti-coull", "agresti_coull"),
            ("jeffreys", "jeffreys"),
            ("wald", "normal"),
        ):
            result = cs.binomial_interval(x, n, confidence=confidence, method=ours)  # type: ignore[arg-type]
            lo, hi = proportion_confint(x, n, alpha=alpha, method=theirs)
            if theirs == "jeffreys":
                # statsmodels pins the Jeffreys limits to 0 or 1 at x = 0 or n; we do not
                # (section 4.5, pitfall 8): compare only the interior limits there.
                lo = lo if x > 0 else result.lo
                hi = hi if x < n else result.hi
            assert result.lo == pytest.approx(max(0.0, lo), abs=1e-12), (ours, x, n)
            assert result.hi == pytest.approx(min(1.0, hi), abs=1e-12), (ours, x, n)
        for ours, theirs in (("wilson", "wilson"), ("clopper-pearson", "exact")):
            ci = sps.binomtest(x, n).proportion_ci(confidence_level=confidence, method=theirs)
            result = cs.binomial_interval(x, n, confidence=confidence, method=ours)  # type: ignore[arg-type]
            assert result.lo == pytest.approx(ci.low, abs=1e-12)
            assert result.hi == pytest.approx(ci.high, abs=1e-12)


@pytest.mark.parametrize("seed", SEEDS)
def test_f3_and_f10_against_scipy(seed: int) -> None:
    """F3 = scipy.stats.t.interval/sem; F10 = scipy.stats.ttest_rel with its interval."""
    rng = np.random.default_rng(seed)
    n = int(rng.integers(3, 60))
    a = rng.random(n)
    b = np.clip(a + rng.normal(0, 0.2, n), 0, 1)
    estimate = cs.mean_ci(a, confidence=0.9)
    lo, hi = sps.t.interval(0.9, n - 1, loc=a.mean(), scale=sps.sem(a))
    assert estimate.se == pytest.approx(sps.sem(a), rel=1e-12)
    assert (estimate.lo, estimate.hi) == pytest.approx((lo, hi), rel=1e-12, abs=1e-14)
    ours = cs.paired_diff_ci(a, b)
    theirs = sps.ttest_rel(a, b)
    interval = theirs.confidence_interval(0.95)
    assert ours.t == pytest.approx(theirs.statistic, rel=1e-11)
    assert ours.p == pytest.approx(theirs.pvalue, rel=1e-10, abs=1e-15)
    assert (ours.lo, ours.hi) == pytest.approx((interval.low, interval.high), rel=1e-11, abs=1e-14)
    one = sps.ttest_1samp(a - b, 0.0)
    assert cs.paired_diff_ci(a - b).p == pytest.approx(one.pvalue, rel=1e-10, abs=1e-15)


@pytest.mark.parametrize("seed", SEEDS)
def test_f11_against_scipy_welch(seed: int) -> None:
    """F11 = scipy.stats.ttest_ind(equal_var=False) with its interval."""
    rng = np.random.default_rng(seed)
    a = rng.random(int(rng.integers(2, 40)))
    b = rng.random(int(rng.integers(2, 40))) * 0.8
    ours = cs.welch_diff_ci(a, b)
    theirs = sps.ttest_ind(a, b, equal_var=False)
    interval = theirs.confidence_interval(0.95)
    assert ours.t == pytest.approx(theirs.statistic, rel=1e-11)
    assert ours.p == pytest.approx(theirs.pvalue, rel=1e-10, abs=1e-15)
    assert ours.df == pytest.approx(theirs.df, rel=1e-11)
    assert (ours.lo, ours.hi) == pytest.approx((interval.low, interval.high), rel=1e-11)


@pytest.mark.parametrize("seed", SEEDS)
def test_f4_against_statsmodels_cluster_ols(seed: int) -> None:
    """F4 = statsmodels OLS(y, 1).fit(cov_type='cluster'), CR1 (default) and CR0
    (use_correction=False), on unbalanced clusters with unit weights."""
    rng = np.random.default_rng(seed)
    sizes = rng.integers(1, 6, size=int(rng.integers(3, 25)))
    clusters = np.repeat(np.arange(sizes.size), sizes)
    effects = rng.normal(0, 0.3, sizes.size)[clusters]
    y = (rng.random(clusters.size) < 1 / (1 + np.exp(-effects))).astype(float)
    if y.min() == y.max():
        y[0] = 1 - y[0]
    exog = np.ones((y.size, 1))
    for correction, use_correction in (("cr1", True), ("cr0", False)):
        fit = sm.OLS(y, exog).fit(
            cov_type="cluster", cov_kwds={"groups": clusters, "use_correction": use_correction}
        )
        ours = cs.clustered_mean_se(y, clusters, weights="unit", correction=correction)  # type: ignore[arg-type]
        assert ours.mean == pytest.approx(float(fit.params[0]), rel=1e-12)
        assert ours.se == pytest.approx(float(fit.bse[0]), rel=1e-10)


def test_f7_against_statsmodels_mixedlm_reml() -> None:
    """F7: on balanced data with a positive estimate the moment estimator equals REML
    (statsmodels MixedLM, default optimiser; section 4.3 F7 quotes 0.1074087, 0.1666662 for T1)."""
    import pandas as pd

    rng = np.random.default_rng(7)
    n_tasks, k = 30, 4
    task_effect = rng.normal(0.5, 0.25, n_tasks)
    scores = np.clip(task_effect[:, None] + rng.normal(0, 0.2, (n_tasks, k)), 0, 1)
    ours = cs.variance_components(scores)
    assert ours.var_between_raw > 0
    frame = pd.DataFrame(
        {"y": scores.ravel(), "task": np.repeat(np.arange(n_tasks), k), "one": 1.0}
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = sm.MixedLM(frame["y"], frame[["one"]], groups=frame["task"]).fit(reml=True)
    assert float(fit.cov_re.iloc[0, 0]) == pytest.approx(ours.var_between, rel=1e-4)
    assert float(fit.scale) == pytest.approx(ours.var_within, rel=1e-4)


def _scipy_sign_flip(diffs: np.ndarray) -> float:
    def statistic(x: np.ndarray, axis: int = -1) -> np.ndarray:
        return np.sum(x, axis=axis)

    result = sps.permutation_test(
        (diffs,), statistic, permutation_type="samples", n_resamples=np.inf, alternative="two-sided"
    )
    return float(result.pvalue)


@pytest.mark.parametrize("seed", SEEDS)
def test_f12_exact_against_scipy_permutation_test(seed: int) -> None:
    """F12 exact path = scipy permutation_test(permutation_type='samples', n_resamples=inf).

    Differences are multiples of 1/12 (task means of up to 4 attempts), so ties are exact.
    """
    rng = np.random.default_rng(seed)
    m = int(rng.integers(1, 13))
    diffs = rng.integers(-12, 13, size=m) / 12.0
    if not np.any(diffs):
        diffs[0] = 0.25
    ours = cs.sign_flip_pvalue(diffs)
    nonzero = diffs[diffs != 0]
    assert ours.p == pytest.approx(_scipy_sign_flip(nonzero), abs=1e-12)


def _brute_force_sign_flip(diffs: list[float]) -> float:
    values = [d for d in diffs if d != 0]
    observed = abs(sum(values))
    hits = sum(
        abs(sum(s * abs(d) for s, d in zip(signs, values, strict=True))) >= observed - 1e-9
        for signs in itertools.product((1, -1), repeat=len(values))
    )
    return hits / 2 ** len(values)


@pytest.mark.parametrize("seed", SEEDS)
def test_f12_meet_in_the_middle_equals_brute_force(seed: int) -> None:
    """F12: the split enumeration equals a plain enumeration over all sign vectors."""
    rng = np.random.default_rng(100 + seed)
    diffs = (rng.integers(-4, 5, size=int(rng.integers(1, 15))) / 4.0).tolist()
    assert cs.sign_flip_pvalue(diffs).p == pytest.approx(_brute_force_sign_flip(diffs), abs=1e-12)


@pytest.mark.parametrize("seed", SEEDS)
def test_f13_against_statsmodels_and_direct_summation(seed: int) -> None:
    """F13: exact and chi-square variants = statsmodels mcnemar; mid-p = direct summation."""
    rng = np.random.default_rng(seed)
    b, c = (int(v) for v in rng.integers(0, 40, size=2))
    if b + c == 0:
        b = 1
    table = [[10, b], [c, 10]]
    exact = sm_mcnemar(table, exact=True)
    assert cs.mcnemar(b, c, method="exact").p == pytest.approx(exact.pvalue, abs=1e-12)
    for method, correction in (("asymptotic", False), ("asymptotic-cc", True)):
        chi2 = sm_mcnemar(table, exact=False, correction=correction)
        ours = cs.mcnemar(b, c, method=method)  # type: ignore[arg-type]
        assert ours.statistic == pytest.approx(chi2.statistic, abs=1e-12)
        assert ours.p == pytest.approx(chi2.pvalue, abs=1e-12)
    n = b + c
    pmf = sps.binom.pmf(np.arange(n + 1), n, 0.5)
    observed = pmf[b]
    more_extreme = pmf[pmf < observed * (1 - 1e-12)].sum()
    equally = pmf[np.isclose(pmf, observed, rtol=1e-12)].sum()
    midp = more_extreme + 0.5 * equally
    assert cs.mcnemar(b, c).p == pytest.approx(min(1.0, midp), abs=1e-12)


@pytest.mark.parametrize("seed", SEEDS)
def test_f16_f17_against_statsmodels_and_scipy(seed: int) -> None:
    """F16 = multipletests('holm'); F17 = 'fdr_bh', 'fdr_by' and scipy false_discovery_control."""
    rng = np.random.default_rng(seed)
    p = rng.random(int(rng.integers(1, 30))) ** 3
    if p.size > 3:
        p[1] = p[0]  # a tie
    np.testing.assert_allclose(cs.holm(p), multitest.multipletests(p, method="holm")[1], atol=1e-15)
    np.testing.assert_allclose(
        cs.benjamini_hochberg(p), multitest.multipletests(p, method="fdr_bh")[1], atol=1e-15
    )
    np.testing.assert_allclose(
        cs.benjamini_hochberg(p, dependence="arbitrary"),
        multitest.multipletests(p, method="fdr_by")[1],
        atol=1e-15,
    )
    np.testing.assert_allclose(cs.benjamini_hochberg(p), sps.false_discovery_control(p), atol=2e-16)


@pytest.mark.parametrize("seed", SEEDS)
def test_f27_f28_against_statsmodels_power(seed: int) -> None:
    """F27 = statsmodels normal_power and TTestPower().power; F28 exact = solve_power (1e-5)."""
    rng = np.random.default_rng(seed)
    nobs = int(rng.integers(5, 200))
    effect = float(rng.uniform(0.05, 0.6))
    # A one-sample t-test on nobs values with standardized effect d has noncentrality d sqrt(n).
    se = 1 / math.sqrt(nobs)
    theirs = TTestPower().power(effect_size=effect, nobs=nobs, alpha=0.05, alternative="two-sided")
    assert cs.power_from_se(effect, se, df=nobs - 1) == pytest.approx(theirs, abs=1e-12)
    normal = normal_power(effect * math.sqrt(nobs), 1, 0.05, alternative="two-sided")
    assert cs.power_from_se(effect, se) == pytest.approx(normal, abs=1e-12)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        solved = TTestPower().solve_power(nobs=nobs, alpha=0.05, power=0.8, alternative="two-sided")
    assert cs.mde_from_se(se, df=nobs - 1) == pytest.approx(solved, abs=1e-5)


@pytest.mark.parametrize(
    ("bounds", "info"),
    [
        ((2.1783, 2.1783), (0.5, 1.0)),
        ((2.5, 2.2, 2.0), (0.3, 0.6, 1.0)),
        ((3.0, 2.8, 2.4, 2.0), (0.2, 0.45, 0.7, 1.0)),
        ((1.96,) * 5, (0.2, 0.4, 0.6, 0.8, 1.0)),
    ],
)
def test_f33_crossing_against_multivariate_normal(
    bounds: tuple[float, ...], info: tuple[float, ...]
) -> None:
    """F33: the recursive integration = scipy multivariate_normal rectangle probability (1e-6).

    scipy's default quasi-Monte Carlo tolerance is about 1e-5, so it is tightened here.
    """
    t = np.asarray(info)
    cov = np.sqrt(np.minimum.outer(t, t) / np.maximum.outer(t, t))
    b = np.asarray(bounds)
    mvn = sps.multivariate_normal(
        mean=np.zeros(t.size), cov=cov, maxpts=4_000_000, abseps=1e-9, releps=1e-9
    )
    inside = mvn.cdf(b, lower_limit=-b, rng=np.random.default_rng(0))
    assert cs.crossing_probability(bounds, info) == pytest.approx(1 - inside, abs=1e-6)


@pytest.mark.parametrize("seed", range(4))
def test_bca_against_scipy_bootstrap(seed: int) -> None:
    """BCa interval close to scipy.stats.bootstrap(method='BCa') on continuous task means.

    The two use different random resamples, so agreement is to Monte Carlo accuracy.
    """
    rng = np.random.default_rng(seed)
    values = rng.beta(2, 5, size=40)
    ours = cs.bootstrap_mean_ci(
        values, rng=np.random.default_rng(1000 + seed), n_resamples=40_000, method="bca"
    )
    theirs = sps.bootstrap(
        (values,), np.mean, n_resamples=40_000, method="BCa", rng=np.random.default_rng(2000 + seed)
    )
    width = theirs.confidence_interval.high - theirs.confidence_interval.low
    assert abs(ours.lo - theirs.confidence_interval.low) < 0.03 * width
    assert abs(ours.hi - theirs.confidence_interval.high) < 0.03 * width
    percentile = cs.bootstrap_mean_ci(
        values, rng=np.random.default_rng(3000 + seed), n_resamples=40_000
    )
    scipy_percentile = sps.bootstrap(
        (values,),
        np.mean,
        n_resamples=40_000,
        method="percentile",
        rng=np.random.default_rng(4000 + seed),
    )
    assert abs(percentile.lo - scipy_percentile.confidence_interval.low) < 0.03 * width
    assert percentile.se == pytest.approx(scipy_percentile.standard_error, rel=0.02)
