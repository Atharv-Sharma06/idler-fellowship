"""Review rev2: estimators recomputed from first principles on adversarial inputs.

Every test here recomputes a published number of ``cascadebench.stats`` by an
independent route (textbook formula, brute-force enumeration, statsmodels or
scipy) on inputs the builders' known answers do not cover: unbalanced attempts,
ragged rows, ties, rewards exactly 0/1, fractional rewards, constant data.
They passed on first run; they are kept as regression guards.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
import scipy.stats as ss

from cascadebench import stats

statsmodels = pytest.importorskip("statsmodels.api")
multitest = pytest.importorskip("statsmodels.stats.multitest")


def _ragged(rng: np.random.Generator, n: int, binary: bool) -> list[list[float]]:
    rows = []
    for _ in range(n):
        k = int(rng.integers(1, 7))
        if binary:
            rows.append([float(v) for v in rng.integers(0, 2, k)])
        else:
            rows.append([float(v) for v in np.round(rng.random(k), 2)])
    return rows


@pytest.mark.parametrize("seed", range(40))
def test_condition_mean_unbalanced_from_first_principles(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 40))
    binary = seed % 2 == 0
    rows = _ragged(rng, n, binary)
    means = np.array([np.mean(r) for r in rows])
    m = float(means.mean())
    se = float(means.std(ddof=1) / math.sqrt(n)) if np.ptp(means) > 1e-12 else 0.0
    q = float(ss.t.ppf(0.975, n - 1))
    res = stats.condition_mean(rows)
    assert res.mean == pytest.approx(m, abs=1e-12)
    assert res.se == pytest.approx(se, abs=1e-12)
    assert res.lo == pytest.approx(m - q * se, abs=1e-10)
    assert res.hi == pytest.approx(m + q * se, abs=1e-10)
    n_attempts = sum(len(r) for r in rows)
    n_eff = m * (1 - m) / se**2 if se > 0 and 0 < m < 1 else n
    if binary:
        n_eff = min(n_eff, n_attempts)
    assert res.n_eff == pytest.approx(max(n_eff, 1.0), rel=1e-10)


@pytest.mark.parametrize("seed", range(30))
def test_clustered_mean_se_matches_statsmodels_for_both_weightings(seed: int) -> None:
    """CR1 = G/(G-1) * CR0 equals statsmodels' cluster-robust OLS/WLS with an intercept only."""
    rng = np.random.default_rng(100 + seed)
    rows = _ragged(rng, int(rng.integers(3, 30)), binary=seed % 3 == 0)
    y = np.concatenate([np.asarray(r) for r in rows])
    if np.ptp(y) == 0:
        pytest.skip("constant draw")
    groups = np.concatenate([[i] * len(r) for i, r in enumerate(rows)])
    ones = np.ones_like(y)
    unit = stats.clustered_mean_se(y, groups, weights="unit")
    fit = statsmodels.OLS(y, ones).fit(cov_type="cluster", cov_kwds={"groups": groups})
    assert unit.se == pytest.approx(float(fit.bse[0]), rel=1e-9)
    unit0 = stats.clustered_mean_se(y, groups, weights="unit", correction="cr0")
    fit0 = statsmodels.OLS(y, ones).fit(
        cov_type="cluster", cov_kwds={"groups": groups, "use_correction": False}
    )
    assert unit0.se == pytest.approx(float(fit0.bse[0]), rel=1e-9)
    cluster = stats.clustered_mean_se(y, groups, weights="cluster")
    w = 1.0 / np.bincount(groups)[groups]
    fitw = statsmodels.WLS(y, ones, weights=w).fit(cov_type="cluster", cov_kwds={"groups": groups})
    assert cluster.se == pytest.approx(float(fitw.bse[0]), rel=1e-8)
    assert cluster.se == pytest.approx(stats.condition_mean(rows).se, rel=1e-12)


def _brute_sign_flip(d: np.ndarray) -> float:
    nonzero = d[d != 0]
    if nonzero.size == 0:
        return 1.0
    observed = abs(float(nonzero.sum()))
    hits = sum(
        abs(float(np.dot(signs, np.abs(nonzero)))) >= observed - 1e-9
        for signs in itertools.product((1.0, -1.0), repeat=nonzero.size)
    )
    return hits / 2**nonzero.size


@pytest.mark.parametrize("seed", range(60))
def test_sign_flip_exact_equals_brute_force_with_ties_and_zeros(seed: int) -> None:
    rng = np.random.default_rng(200 + seed)
    n = int(rng.integers(1, 13))
    kind = seed % 3
    if kind == 0:
        d = rng.integers(-1, 2, n).astype(float)
    elif kind == 1:  # thirds: sums that are equal in exact arithmetic but not in floating point
        d = rng.integers(-3, 4, n) / 3.0 - rng.integers(-3, 4, n) / 3.0
    else:
        d = rng.choice([0.2, 0.4, -0.2, 0.6, 0.0, -0.4], n)
    result = stats.sign_flip_pvalue(d)
    assert result.exact
    assert result.p == pytest.approx(_brute_sign_flip(d), abs=1e-12)
    assert stats.sign_flip_pvalue(-d).p == result.p
    assert stats.sign_flip_pvalue(np.concatenate([d, np.zeros(4)])).p == result.p


def test_sign_flip_monte_carlo_agrees_with_enumeration_and_never_reports_zero() -> None:
    d = np.random.default_rng(7).choice([0.25, 0.5, -0.25, 0.75, -0.5, 1.0], 26)
    exact = stats.sign_flip_pvalue(d, max_exact_n=40)
    mc = stats.sign_flip_pvalue(d, np.random.default_rng(8), n_resamples=100_000)
    assert not mc.exact and exact.exact
    assert abs(mc.p - exact.p) < 5 * math.sqrt(exact.p * (1 - exact.p) / 100_000) + 1e-5
    extreme = stats.sign_flip_pvalue(np.ones(30), np.random.default_rng(9), n_resamples=999)
    assert extreme.p == pytest.approx(1 / 1000)  # the +1 correction: never 0


@pytest.mark.parametrize(
    "b,c", [(1, 7), (6, 16), (3, 3), (0, 5), (10, 10), (0, 1), (2, 9), (40, 61)]
)
def test_mcnemar_exact_and_midp_from_the_binomial(b: int, c: int) -> None:
    n = b + c
    exact = stats.mcnemar(b, c, method="exact")
    assert exact.p == pytest.approx(ss.binomtest(b, n, 0.5).pvalue, abs=1e-12)
    pmf = [math.comb(n, x) / 2**n for x in range(n + 1)]
    observed = pmf[b]
    mid_p = sum(p for p in pmf if p < observed * (1 - 1e-12)) + 0.5 * sum(
        p for p in pmf if abs(p - observed) <= observed * 1e-12
    )
    assert stats.mcnemar(b, c).p == pytest.approx(mid_p, abs=1e-12)
    # for +-1 differences the sign-flip test is the exact conditional test
    if n <= 40:
        flips = stats.sign_flip_pvalue([1.0] * b + [-1.0] * c + [0.0] * 3, max_exact_n=40)
        assert flips.p == pytest.approx(exact.p, abs=1e-12)


@pytest.mark.parametrize("seed", range(60))
def test_holm_and_bh_match_statsmodels_with_ties_and_restore_order(seed: int) -> None:
    rng = np.random.default_rng(300 + seed)
    m = int(rng.integers(1, 12))
    ties = [0.0, 0.001, 0.01, 0.02, 0.04, 0.05, 0.3, 1.0]
    p = rng.choice(ties, m) if seed % 2 else rng.random(m)
    holm = stats.holm(p)
    bh = stats.benjamini_hochberg(p)
    by = stats.benjamini_hochberg(p, dependence="arbitrary")
    np.testing.assert_allclose(
        holm, multitest.multipletests(p, method="holm")[1], atol=1e-15, rtol=0
    )
    np.testing.assert_allclose(
        bh, multitest.multipletests(p, method="fdr_bh")[1], atol=1e-15, rtol=0
    )
    np.testing.assert_allclose(
        by, multitest.multipletests(p, method="fdr_by")[1], atol=1e-15, rtol=0
    )
    assert np.all(holm <= 1.0) and np.all(by <= 1.0) and np.all(bh <= holm + 1e-15)
    order = np.argsort(p, kind="stable")
    assert np.all(np.diff(holm[order]) >= -1e-15) and np.all(np.diff(bh[order]) >= -1e-15)


@pytest.mark.parametrize("seed", range(30))
def test_variance_components_match_the_textbook_unbalanced_anova(seed: int) -> None:
    rng = np.random.default_rng(400 + seed)
    rows = [[float(v) for v in rng.integers(0, 2, int(rng.integers(1, 6)))] for _ in range(20)]
    k = np.array([len(r) for r in rows])
    if np.all(k == 1):
        pytest.skip("no repeated attempts")
    ybar = np.array([np.mean(r) for r in rows])
    total = k.sum()
    grand = sum(sum(r) for r in rows) / total
    msb = np.sum(k * (ybar - grand) ** 2) / (len(rows) - 1)
    msw = sum(sum((x - np.mean(r)) ** 2 for x in r) for r in rows) / (total - len(rows))
    n0 = (total - np.sum(k**2) / total) / (len(rows) - 1)
    anova = stats.variance_components(rows, method="anova")
    assert anova.var_within == pytest.approx(msw, rel=1e-10)
    assert anova.var_between_raw == pytest.approx((msb - msw) / n0, rel=1e-9, abs=1e-12)
    unweighted = stats.variance_components(rows)
    within = np.mean([np.var(r, ddof=1) for r in rows if len(r) >= 2])
    noise = np.mean([np.var(r, ddof=1) / len(r) if len(r) >= 2 else within / len(r) for r in rows])
    assert unweighted.var_between_raw == pytest.approx(np.var(ybar, ddof=1) - noise, abs=1e-12)
    assert unweighted.var_between == max(0.0, unweighted.var_between_raw)


def test_negative_between_task_estimate_is_reported_raw_and_truncated() -> None:
    result = stats.variance_components([[1, 0], [0, 1], [1, 0], [0, 1]])
    assert result.var_between_raw == pytest.approx(-0.25)
    assert result.var_between == 0.0 and result.icc == 0.0


@pytest.mark.parametrize("method", ["percentile", "bca"])
@pytest.mark.parametrize("seed", [0, 3, 8])
def test_cluster_bootstrap_matches_scipy_up_to_floating_point_ties(
    method: str, seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the tie tolerance set to 0, the BCa and percentile intervals equal scipy's.

    With the default tolerance, resample means that equal the estimate in exact
    arithmetic count as ties (half below), which scipy does not do; that is the
    only difference found, and the package's choice is the textbook one.
    """
    from cascadebench.stats import bootstrap as module

    monkeypatch.setattr(module, "CONSTANT_RTOL", 0.0)
    rng = np.random.default_rng(seed)
    rows = [[float(v) for v in rng.integers(0, 2, int(rng.integers(1, 5)))] for _ in range(37)]
    means = np.array([np.mean(r) for r in rows])
    ours = stats.cluster_bootstrap_ci(
        rows, rng=np.random.default_rng(seed + 1), n_resamples=3000, method=method
    )
    ref = ss.bootstrap(
        (means,),
        np.mean,
        n_resamples=3000,
        method="BCa" if method == "bca" else "percentile",
        rng=np.random.default_rng(seed + 1),
        vectorized=True,
    )
    assert ours.lo == pytest.approx(float(ref.confidence_interval.low), abs=1e-12)
    assert ours.hi == pytest.approx(float(ref.confidence_interval.high), abs=1e-12)
    assert ours.se == pytest.approx(float(ref.standard_error), abs=1e-12)


@pytest.mark.parametrize("df", [2, 9, 19, 49])
@pytest.mark.parametrize("lam", [0.0, 2.0, 2.8, 7.9, 8.7, 12.0, 25.0])
def test_power_from_se_matches_numerical_integration_in_the_nan_tail_region(
    df: int, lam: float
) -> None:
    """Independent route: integrate the normal tail over the chi-square density."""
    from scipy import integrate

    tc = float(ss.t.ppf(0.975, df))
    a, b = max(0.0, df - 40 * math.sqrt(2 * df)), df + 40 * math.sqrt(2 * df) + 50

    def tail(sign: float) -> float:
        def integrand(v: float) -> float:
            shift = tc * math.sqrt(v / df)
            prob = ss.norm.sf(shift - lam) if sign > 0 else ss.norm.cdf(-shift - lam)
            return float(prob * ss.chi2.pdf(v, df))

        return integrate.quad(integrand, a, b, limit=800, epsabs=1e-15, points=[df])[0]

    reference = tail(1.0) + tail(-1.0)
    assert stats.power_from_se(lam, 1.0, df=df) == pytest.approx(reference, abs=1e-7)


def _brute_design(budget, omega2, va, vb, c0, ca, cb, pool, min_tasks, max_k, equal_k):
    best = None
    for ka in range(1, max_k + 1):
        for kb in range(1, max_k + 1):
            if equal_k and ka != kb:
                continue
            per = c0 + ka * ca + kb * cb
            top = math.floor(budget / per + 1e-9)
            top = top if pool is None else min(top, pool)
            for n in range(max(2, min_tasks), top + 1):  # every N, not only the largest
                key = ((omega2 + va / ka + vb / kb) / n, n * per, ka + kb, ka)
                if best is None or key < best:
                    best = key
    return best


@pytest.mark.parametrize(
    "args",
    [
        (300, 0.02, 0.15, 0.15, 0, 0.5, 0.5, 100, 20, 50, False),
        (300, 0.02, 0.15, 0.15, 2.0, 0.5, 0.5, None, 20, 50, False),
        (300, 0.02, 0.15, 0.15, 0, 1.0, 1.0, 100, 20, 50, True),
        (157, 0.0, 0.2, 0.2, 0.3, 0.7, 0.1, 30, 20, 20, False),
        (500, 0.05, 0.0, 0.25, 0.0, 1.0, 1.0, 60, 10, 30, False),
    ],
)
def test_optimal_design_equals_exhaustive_search_over_all_n(args) -> None:
    design = stats.optimal_design(
        *args[:7], max_tasks=args[7], min_tasks=args[8], max_k=args[9], equal_k=args[10]
    )
    best = _brute_design(*args)
    assert design.se**2 == pytest.approx(best[0], rel=1e-12)
    assert design.cost <= args[0] * (1 + 1e-9)


@pytest.mark.parametrize(
    "effect,k_a,k_b,omega2,va,vb",
    [
        (0.03, 1, 1, 1 / 9, 0.0, 0.0),
        (0.10, 3, 3, 0.02, 0.15, 0.15),
        (0.4, 1, 1, 0.05, 0.2, 0.2),
        (0.9, 1, 1, 0.1, 0.1, 0.1),
        (0.05, 2, 5, 0.0, 0.2, 0.1),
    ],
)
def test_required_tasks_is_the_smallest_n_reaching_power(effect, k_a, k_b, omega2, va, vb) -> None:
    per_task = omega2 + va / k_a + vb / k_b
    n = 2
    while stats.power_from_se(effect, math.sqrt(per_task / n), df=n - 1) < 0.8:
        n += 1
    assert stats.required_tasks(effect, k_a, k_b, omega2, va, vb).n == n


@pytest.mark.parametrize("df", [None, 1, 2, 9, 99, 10_000])
@pytest.mark.parametrize("power", [0.5, 0.8, 0.99])
def test_mde_exact_round_trips_through_power_including_tiny_df(df, power) -> None:
    mde = stats.mde_from_se(1.0, power=power, df=df)
    assert stats.power_from_se(mde, 1.0, df=df) == pytest.approx(power, abs=1e-9)
