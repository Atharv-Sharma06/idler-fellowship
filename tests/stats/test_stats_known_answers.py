"""Known answers for estimation and testing, docs/research/eval_statistics.md section 4.3.

Every expected value below is copied from the specification as printed there
(the section is named in each test).  Those values were produced by the
researcher's reference implementation and confirmed by a second route
(statsmodels, scipy, a published table or a hand calculation).
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest
from stats_toydata import (
    C18,
    D8,
    D10,
    D18,
    FAMILIES8,
    P6,
    P15,
    RAGGED,
    T1,
    T2A,
    T2B,
    T3B,
    U18,
    V5,
    V8,
    W6,
    assert_printed,
    row_means,
)

from cascadebench import stats as cs

# ---------------------------------------------------------------------------
# F1 binomial_interval (section 4.3, F1)
# ---------------------------------------------------------------------------

F1_TABLE = {
    (0, 10): {
        "wilson": ("0", "0.277532799863"),
        "clopper-pearson": ("0", "0.308497107819"),
        "jeffreys": ("0.000047890433", "0.217196267509"),
        "agresti-coull": ("0", "0.320887305751"),
    },
    (1, 10): {
        "wilson": ("0.017876213095", "0.404150026795"),
        "clopper-pearson": ("0.002528578544", "0.445016117028"),
        "jeffreys": ("0.011011673763", "0.381314771067"),
        "agresti-coull": ("0", "0.425967737395"),
    },
    (7, 20): {
        "wilson": ("0.181191824101", "0.567145723315"),
        "clopper-pearson": ("0.153909204785", "0.592188534533"),
        "jeffreys": ("0.172276213632", "0.567766093841"),
        "agresti-coull": ("0.179926361438", "0.568411185978"),
    },
    (20, 20): {
        "wilson": ("0.838874841947", "1"),
        "clopper-pearson": ("0.831566529017", "1"),
        "jeffreys": ("0.883361017095", "0.999975753522"),
        "agresti-coull": ("0.810190439458", "1"),
    },
    (15, 50): {
        "wilson": ("0.191035535009", "0.437503504645"),
        "clopper-pearson": ("0.178617845664", "0.446082325661"),
        "jeffreys": ("0.186877132536", "0.435527907702"),
        "agresti-coull": ("0.190270703423", "0.438268336230"),
    },
    (0, 1): {
        "wilson": ("0", "0.793450685623"),
        "clopper-pearson": ("0", "0.975"),
        "jeffreys": ("0.000385580981", "0.853253683690"),
        "agresti-coull": ("0", "0.832500514521"),
    },
}


@pytest.mark.parametrize(
    ("counts", "method"),
    [(counts, method) for counts, row in F1_TABLE.items() for method in row],
)
def test_f1_binomial_interval_table(counts: tuple[int, int], method: str) -> None:
    """Section 4.3, F1: the 95% table (= statsmodels proportion_confint)."""
    x, n = counts
    result = cs.binomial_interval(x, n, method=method)  # type: ignore[arg-type]
    lo, hi = F1_TABLE[counts][method]
    assert_printed(result.lo, lo, f"{method} {counts} lo")
    assert_printed(result.hi, hi, f"{method} {counts} hi")
    assert result.estimate == x / n


@pytest.mark.parametrize(
    ("x", "n", "confidence", "method", "lo", "hi"),
    [
        (7, 20, 0.95, "wald", "0.140962696905", "0.559037303095"),
        (7, 20, 0.95, "bayes-uniform", "0.181071625540", "0.569675482904"),
        (0, 10, 0.95, "bayes-uniform", "0.002298972214", "0.284914152918"),
        (7, 20, 0.90, "wilson", "0.202260040057", "0.533487311152"),
        (7, 20, 0.90, "clopper-pearson", "0.177310917574", "0.558034511315"),
        (7, 20, 0.99, "wilson", "0.146393441377", "0.628338178953"),
        (7, 20, 0.99, "clopper-pearson", "0.113879763267", "0.656568584232"),
    ],
)
def test_f1_binomial_interval_other_methods_and_levels(
    x: int, n: int, confidence: float, method: str, lo: str, hi: str
) -> None:
    """Section 4.3, F1: the 'Also' and 90%/99% values."""
    result = cs.binomial_interval(x, n, confidence=confidence, method=method)  # type: ignore[arg-type]
    assert_printed(result.lo, lo)
    assert_printed(result.hi, hi)


def test_f1_wilson_lower_limit_is_exactly_zero_at_zero_successes() -> None:
    """Section 4.3, F1 edge cases: at x = 0 the Wilson lower limit is exactly 0."""
    assert cs.binomial_interval(0, 10).lo == 0.0
    assert cs.binomial_interval(10, 10).hi == 1.0
    wald = cs.binomial_interval(0, 10, method="wald")
    assert (wald.lo, wald.hi) == (0.0, 0.0)


# ---------------------------------------------------------------------------
# F2 task_means
# ---------------------------------------------------------------------------


def test_f2_task_means() -> None:
    """Section 4.3, F2 [hand]: T1, RAGGED and a matrix with NaN for missing attempts."""
    result = cs.task_means(T1)
    np.testing.assert_allclose(result.means, [1, 2 / 3, 0, 1 / 3, 1, 1 / 3], atol=1e-15)
    assert result.counts.tolist() == [3] * 6
    result = cs.task_means(RAGGED)
    np.testing.assert_allclose(result.means, [1, 0.5, 0, 1, 2 / 3], atol=1e-15)
    assert result.counts.tolist() == [3, 2, 4, 1, 3]
    nan = math.nan
    result = cs.task_means(np.array([[1, 0, nan], [nan, nan, nan], [0.5, 0.25, 1.0]]))
    assert result.means[0] == 0.5
    assert math.isnan(result.means[1])
    assert_printed(float(result.means[2]), "0.583333333333")
    assert result.counts.tolist() == [2, 0, 3]


# ---------------------------------------------------------------------------
# F3 mean_ci
# ---------------------------------------------------------------------------


def test_f3_mean_ci_v8() -> None:
    """Section 4.3, F3 (= scipy.stats.sem and scipy.stats.t.interval): V8."""
    t = cs.mean_ci(V8)
    assert t.mean == pytest.approx(0.5, abs=1e-15)
    assert_printed(t.se, "0.113389341903")
    assert t.df == 7
    assert_printed(t.lo, "0.231876812265")
    assert_printed(t.hi, "0.768123187735")
    z = cs.mean_ci(V8, dist="z")
    assert_printed(z.lo, "0.277760973640")
    assert_printed(z.hi, "0.722239026360")


def test_f3_mean_ci_t1_task_means() -> None:
    """Section 4.3, F3: task means of T1."""
    result = cs.mean_ci(row_means(T1))
    assert_printed(result.mean, "0.555555555556")
    assert_printed(result.se, "0.164804410824")
    assert result.df == 5
    assert_printed(result.lo, "0.131912330658")
    assert_printed(result.hi, "0.979198780453")


# ---------------------------------------------------------------------------
# F4 clustered_mean_se
# ---------------------------------------------------------------------------


def test_f4_clustered_u18() -> None:
    """Section 4.3, F4 (= statsmodels OLS cluster): U18 clustered by C18, CR1 and CR0."""
    cr1 = cs.clustered_mean_se(U18, C18, weights="unit")
    assert_printed(cr1.mean, "0.555555555556")
    assert_printed(cr1.se, "0.106916716517")
    assert (cr1.n_clusters, cr1.df, cr1.n_units) == (6, 5, 18)
    cr0 = cs.clustered_mean_se(U18, C18, weights="unit", correction="cr0")
    assert_printed(cr0.se, "0.097601162351")


def test_f4_t1_attempts_clustered_by_task_equals_task_level_se() -> None:
    """Section 4.3, F4: the 18 attempts of T1 clustered by task give the F3 value."""
    values = [r for row in T1 for r in row]
    tasks = [i for i, row in enumerate(T1) for _ in row]
    for weights in ("unit", "cluster"):
        result = cs.clustered_mean_se(values, tasks, weights=weights)  # type: ignore[arg-type]
        assert_printed(result.se, "0.164804410824")
    naive = cs.mean_ci(values)
    assert_printed(naive.se, "0.120516921010")


def test_f4_d8_clustered_by_family() -> None:
    """Section 4.3, F4: D8 with families (0,0,1,1,2,2,3,3)."""
    result = cs.clustered_mean_se(D8, FAMILIES8, weights="unit")
    assert_printed(result.se, "0.059839194235")
    assert result.df == 3
    assert_printed(cs.mean_ci(D8).se, "0.148935958193")


# ---------------------------------------------------------------------------
# F5 wilson_effective_interval
# ---------------------------------------------------------------------------


def test_f5_wilson_effective_t1() -> None:
    """Section 4.3, F5: T1 (mean 0.5556, se 0.1648, n_fallback 6); se passed unrounded."""
    se = cs.mean_ci(row_means(T1)).se
    assert_printed(se, "0.164804410824")
    result = cs.wilson_effective_interval(5 / 9, se, 6)
    assert_printed(result.n_eff, "9.090909090909")
    assert_printed(result.lo, "0.267730384475")
    assert_printed(result.hi, "0.810376039422")
    summary = cs.condition_mean(T1)
    assert_printed(summary.n_eff, "9.090909090909")
    assert_printed(summary.wilson_lo, "0.267730384475")
    assert_printed(summary.wilson_hi, "0.810376039422")


def test_f5_wilson_effective_degenerate() -> None:
    """Section 4.3, F5: mean 1.0, se 0.0, n_fallback 6 equals binomial_interval(6, 6)."""
    result = cs.wilson_effective_interval(1.0, 0.0, 6)
    assert result.n_eff == 6
    assert_printed(result.lo, "0.609665712098")
    assert result.hi == 1.0
    plain = cs.binomial_interval(6, 6)
    assert result.lo == pytest.approx(plain.lo, abs=1e-15)


# ---------------------------------------------------------------------------
# F6 stratified_mean_se
# ---------------------------------------------------------------------------


def test_f6_stratified() -> None:
    """Section 4.3, F6 [numpy and hand calculation]."""
    result = cs.stratified_mean_se(D8, FAMILIES8)
    assert_printed(result.mean, "0.15625")
    assert_printed(result.se, "0.190086329072")
    weighted = cs.stratified_mean_se(D8, FAMILIES8, weights={0: 0.4, 1: 0.3, 2: 0.2, 3: 0.1})
    assert_printed(weighted.mean, "0.1625")
    assert_printed(weighted.se, "0.228103594886")
    labels = ["a", "a", "a", "b", "b", "b", "b", "c", "c"]
    third = cs.stratified_mean_se([1, 0, 1, 1, 0, 0, 1, 0.5, 0.5], labels)
    assert_printed(third.mean, "0.555555555556")
    assert_printed(third.se, "0.169725025739")


# ---------------------------------------------------------------------------
# F7 variance_components
# ---------------------------------------------------------------------------


def test_f7_variance_components_t1() -> None:
    """Section 4.3, F7: T1 (ANOVA by hand: MSB 0.4889, MSW 0.1667)."""
    for method in ("unweighted", "anova"):
        result = cs.variance_components(T1, method=method)  # type: ignore[arg-type]
        assert_printed(result.mean, "0.555555555556")
        assert_printed(result.s2_task_means, "0.162962962963")
        assert_printed(result.se_mean, "0.164804410824")
        assert_printed(result.var_within, "0.166666666667")
        assert_printed(result.var_between, "0.107407407407")
        assert_printed(result.icc, "0.391891891892")
    msb, msw = 0.488888888889, 0.166666666667
    assert_printed((msb - msw) / 3, "0.107407407407")


def test_f7_variance_components_ragged() -> None:
    """Section 4.3, F7 [hand]: RAGGED."""
    result = cs.variance_components(RAGGED)
    assert_printed(result.mean, "0.633333333333")
    assert_printed(result.s2_task_means, "0.172222222222")
    assert_printed(result.se_mean, "0.185592145428")
    assert_printed(result.var_within, "0.208333333333")
    assert_printed(result.var_between, "0.058333333333")
    assert_printed(result.icc, "0.21875")
    assert not result.balanced


def test_f7_variance_components_single_attempts_and_negative_raw() -> None:
    """Section 4.3, F7: one attempt per task gives NaN components; a negative raw value is kept."""
    single = cs.variance_components([[1], [0], [1], [1]])
    assert single.se_mean == 0.25
    assert all(math.isnan(v) for v in (single.var_within, single.var_between, single.icc))
    assert math.isnan(single.var_between_raw)
    negative = cs.variance_components([[1, 0], [0, 1], [1, 0], [0, 1]])
    assert negative.var_within == pytest.approx(0.5, abs=1e-15)
    assert negative.var_between_raw == pytest.approx(-0.25, abs=1e-15)
    assert negative.var_between == 0.0
    assert negative.icc == 0.0


# ---------------------------------------------------------------------------
# F8 paired_variance_components
# ---------------------------------------------------------------------------


def test_f8_paired_components_t2a_t3b() -> None:
    """Section 4.3, F8: (T2A, T3B)."""
    r = cs.paired_variance_components(T2A, T3B)
    assert_printed(r.mean_diff, "0.15625")
    assert_printed(r.s2_diff, "0.177455357143")
    assert_printed(r.se_diff, "0.148935958193")
    assert_printed(r.var_within_first, "0.1875")
    assert_printed(r.var_within_second, "0.09375")
    assert_printed(r.omega2, "0.107142857143")
    assert_printed(r.var_between_first_raw, "0.073660714286")
    assert_printed(r.var_between_second_raw, "0.171875")
    assert_printed(r.cov_task_means, "0.069196428571")
    assert_printed(r.corr_task_means_observed, "0.450983639821")
    assert_printed(r.corr_task_means_disattenuated, "0.614977690665")
    identity = r.var_between_first_raw + r.var_between_second_raw - 2 * r.cov_task_means
    assert r.omega2_raw == pytest.approx(identity, abs=1e-14)


def test_f8_paired_components_t2a_t2b() -> None:
    """Section 4.3, F8: (T2A, T2B), negative raw omega^2 and a clipped correlation."""
    r = cs.paired_variance_components(T2A, T2B)
    assert_printed(r.mean_diff, "0.21875")
    assert_printed(r.s2_diff, "0.043526785714")
    assert_printed(r.se_diff, "0.073762105544")
    assert_printed(r.var_within_first, "0.1875")
    assert_printed(r.var_within_second, "0.21875")
    assert_printed(r.omega2_raw, "-0.058035714286")
    assert r.omega2 == 0.0
    assert_printed(r.var_between_second_raw, "0.015625")
    assert_printed(r.cov_task_means, "0.073660714286")
    assert_printed(r.corr_task_means_observed, "0.800132264199")
    assert r.corr_task_means_disattenuated == 1.0


# ---------------------------------------------------------------------------
# F9 conditional_se
# ---------------------------------------------------------------------------


def test_f9_conditional_se() -> None:
    """Section 4.3, F9 [hand]."""
    assert_printed(cs.conditional_se(T1), "0.096225044865")
    assert cs.conditional_se(T1) == pytest.approx(math.sqrt((1 / 3) / 36), abs=1e-15)
    combined = math.hypot(cs.conditional_se(T2A), cs.conditional_se(T3B))
    assert_printed(combined, "0.09375")
    combined = math.hypot(cs.conditional_se(T2A), cs.conditional_se(T2B))
    assert_printed(combined, "0.112673477358")
    assert math.isnan(cs.conditional_se(RAGGED))


# ---------------------------------------------------------------------------
# F10 paired_diff_ci, F11 welch_diff_ci
# ---------------------------------------------------------------------------


def test_f10_paired_t2a_t3b() -> None:
    """Section 4.3, F10 (= scipy.stats.ttest_rel): means(T2A), means(T3B)."""
    r = cs.paired_diff_ci(row_means(T2A), row_means(T3B))
    assert_printed(r.diff, "0.15625")
    assert_printed(r.se, "0.148935958193")
    assert_printed(r.lo, "-0.195927578677")
    assert_printed(r.hi, "0.508427578677")
    assert_printed(r.t, "1.049108636328")
    assert r.df == 7
    assert_printed(r.p, "0.328993310584")
    assert not r.degenerate


def test_f10_paired_t2a_t2b() -> None:
    """Section 4.3, F10: means(T2A), means(T2B)."""
    r = cs.paired_diff_ci(row_means(T2A), row_means(T2B))
    assert_printed(r.diff, "0.21875")
    assert_printed(r.se, "0.073762105544")
    assert_printed(r.lo, "0.044330336382")
    assert_printed(r.hi, "0.393169663618")
    assert_printed(r.t, "2.965614910077")
    assert_printed(r.p, "0.020937570207")


def test_f10_paired_d10_differences_alone() -> None:
    """Section 4.3, F10: D10 passed as differences."""
    r = cs.paired_diff_ci(D10)
    assert_printed(r.diff, "0.24")
    assert_printed(r.se, "0.118509258898")
    assert_printed(r.lo, "-0.028086568873")
    assert_printed(r.hi, "0.508086568873")
    assert_printed(r.t, "2.025158221667")
    assert r.df == 9
    assert_printed(r.p, "0.073507134117")


def test_f10_paired_comparison_from_attempts_matches() -> None:
    """Section 4.3, F10 via the attempt-level entry point paired_comparison."""
    r = cs.paired_comparison(T2A, T3B)
    assert_printed(r.difference.se, "0.148935958193")
    assert_printed(r.difference.p, "0.328993310584")
    assert r.binary_table is None  # four attempts per task: no McNemar on attempt pairs
    assert_printed(r.corr_task_means, "0.450983639821")


def test_f11_welch() -> None:
    """Section 4.3, F11 (= scipy.stats.ttest_ind(equal_var=False))."""
    r = cs.welch_diff_ci(V8, W6)
    assert_printed(r.diff, "0.266666666667")
    assert_printed(r.se, "0.148216915257")
    assert_printed(r.df, "11.999816711868")
    assert_printed(r.t, "1.799164867280")
    assert_printed(r.p, "0.097171167788")
    assert_printed(r.lo, "-0.056270796942")
    assert_printed(r.hi, "0.589604130276")
    r = cs.welch_diff_ci(row_means(T2A), row_means(T3B))
    assert_printed(r.se, "0.198698331110")
    assert_printed(r.df, "13.256946250798")
    assert_printed(r.p, "0.445481662014")


# ---------------------------------------------------------------------------
# F12 sign_flip_pvalue
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("diffs", "expected", "n_nonzero"),
    [
        (D10, Fraction(54, 512), 9),
        (D8, Fraction(28, 64), 6),
        ([0.25, 0.25, 0.25, 0.25, 0.25, 0.25, -0.25, 0.5], Fraction(16, 256), 8),
        ([1] + [-1] * 7 + [0] * 13, Fraction(18, 256), 8),
        (D18, Fraction(366, 262144), 18),
    ],
)
def test_f12_sign_flip_exact(diffs: list[float], expected: Fraction, n_nonzero: int) -> None:
    """Section 4.3, F12 (= scipy permutation_test with n_resamples=inf)."""
    r = cs.sign_flip_pvalue(diffs)
    assert r.exact
    assert r.n_nonzero == n_nonzero
    assert r.p == pytest.approx(float(expected), abs=1e-15)


def test_f12_t2a_minus_t2b_differences() -> None:
    """Section 4.3, F12: means(T2A) - means(T2B) gives 16/256."""
    diffs = np.array(row_means(T2A)) - np.array(row_means(T2B))
    assert cs.sign_flip_pvalue(diffs).p == pytest.approx(16 / 256, abs=1e-15)


def test_f12_twenty_seven_differences_exact_enumeration() -> None:
    """Section 4.3, F12: D10 repeated three times has exact p 245274 / 2**27."""
    diffs = D10 * 3
    r = cs.sign_flip_pvalue(diffs, max_exact_n=30)
    assert r.exact and r.n_nonzero == 27
    assert r.p == pytest.approx(245274 / 2**27, abs=1e-16)
    assert_printed(r.p, "0.001827433705")


def test_f12_twenty_seven_differences_monte_carlo() -> None:
    """Section 4.3, F12 Monte Carlo path: B = 99,999 accepts 0.00183 +- 0.0007."""
    r = cs.sign_flip_pvalue(D10 * 3, np.random.default_rng(20261205), n_resamples=99_999)
    assert not r.exact
    assert r.n_resamples == 99_999
    assert abs(r.p - 0.00183) <= 0.0007


# ---------------------------------------------------------------------------
# F13 mcnemar, F14 paired_binary_diff_ci
# ---------------------------------------------------------------------------

F13_TABLE = {
    (1, 7): ("0.033894853525", "0.077099871744", "0.0703125", "0.0390625"),
    (6, 16): ("0.033006257661", "0.055008833629", "0.052478790283", "0.034689664841"),
    (3, 3): ("1.0", "0.683091398310", "1.0", "0.84375"),
    (0, 5): ("0.025347318677", "0.073638270120", "0.0625", "0.03125"),
    (10, 10): ("1.0", "0.823063273758", "1.0", "0.911901473999"),
    (0, 1): ("0.317310507863", "1.0", "1.0", "0.5"),
}


@pytest.mark.parametrize("counts", list(F13_TABLE))
def test_f13_mcnemar_table(counts: tuple[int, int]) -> None:
    """Section 4.3, F13 (= statsmodels mcnemar and Fagerland 2013 table 6)."""
    b, c = counts
    methods = ("asymptotic", "asymptotic-cc", "exact", "mid-p")
    for method, printed in zip(methods, F13_TABLE[counts], strict=True):
        result = cs.mcnemar(b, c, method=method)  # type: ignore[arg-type]
        assert_printed(result.p, printed, f"{method} {counts}")
        assert result.n_discordant == b + c


def test_f13_mcnemar_no_discordant_pairs() -> None:
    """Section 4.3, F13 edge cases: n = 0 gives p = 1 and a NaN statistic; cc statistic at b = c."""
    result = cs.mcnemar(0, 0)
    assert result.p == 1.0 and math.isnan(result.statistic)
    assert cs.mcnemar(3, 3, method="asymptotic-cc").statistic == pytest.approx(1 / 6)


def test_f14_agresti_min_table_v() -> None:
    """Section 4.3, F14 (= Agresti & Min 2005 table V): table (53, 16, 8, 9)."""
    wald = cs.paired_binary_diff_ci(53, 16, 8, 9, method="wald")
    assert_printed(wald.diff, "0.093023255814")
    assert_printed(wald.se, "0.056074746764")
    assert_printed(wald.lo, "-0.016881228286")
    assert_printed(wald.hi, "0.202927739914")
    plus = cs.paired_binary_diff_ci(53, 16, 8, 9)
    assert plus.method == "wald+2"
    assert_printed(plus.diff, "0.093023255814")
    assert_printed(plus.center, "0.090909090909")
    assert_printed(plus.se, "0.055985635970")
    assert_printed(plus.lo, "-0.018820739244")
    assert_printed(plus.hi, "0.200638921063")


def test_f14_edge_tables() -> None:
    """Section 4.3, F14: no discordant pairs, and an interval clipped at 1."""
    none = cs.paired_binary_diff_ci(10, 0, 0, 10)
    assert none.center == 0.0
    assert_printed(none.se, "0.045454545455")
    assert_printed(none.lo, "-0.089089272025")
    assert_printed(none.hi, "0.089089272025")
    wald = cs.paired_binary_diff_ci(10, 0, 0, 10, method="wald")
    assert (wald.lo, wald.hi) == (0.0, 0.0)
    clipped = cs.paired_binary_diff_ci(0, 5, 0, 0)
    assert_printed(clipped.center, "0.714285714286")
    assert_printed(clipped.se, "0.222626777850")
    assert_printed(clipped.lo, "0.277945247706")
    assert clipped.hi == 1.0


# ---------------------------------------------------------------------------
# F15 cluster bootstrap
# ---------------------------------------------------------------------------


def test_f15_reference_call_sequence_seed_3() -> None:
    """Section 4.3, F15: numpy 2.5.5, seed 3, B = 20,000, 80%: se 0.14974440138211265, (0.2, 0.6)."""
    r = cs.bootstrap_mean_ci(V5, rng=np.random.default_rng(3), confidence=0.80, n_resamples=20_000)
    assert r.estimate == pytest.approx(0.4, abs=1e-15)
    assert r.se == pytest.approx(0.14974440138211265, rel=1e-12)
    assert r.lo == pytest.approx(0.2, abs=1e-12)
    assert r.hi == pytest.approx(0.6, abs=1e-12)
    # The attempt-level entry point resamples tasks with the same draws.
    same = cs.cluster_bootstrap_ci(
        [[v] for v in V5], rng=np.random.default_rng(3), confidence=0.80, n_resamples=20_000
    )
    assert same.se == r.se and (same.lo, same.hi) == (r.lo, r.hi)


def test_f15_exact_bootstrap_sd_within_two_percent() -> None:
    """Section 4.3, F15: exact bootstrap SD of V5 is 0.149666295471 (+-2% at B = 20,000)."""
    exact = math.sqrt(sum((v - 0.4) ** 2 for v in V5)) / len(V5)
    assert_printed(exact, "0.149666295471")
    r = cs.bootstrap_mean_ci(V5, rng=np.random.default_rng(11), n_resamples=20_000)
    assert abs(r.se / exact - 1) < 0.02


def test_f15_clustered_example() -> None:
    """Section 4.3, F15: values clustered in pairs; cluster means (0.1, 0.4, 0.8), exact SD 0.16555."""
    scores = [[0.0, 0.2], [0.4, 0.4], [1.0, 0.6]]
    r = cs.cluster_bootstrap_ci(scores, rng=np.random.default_rng(0), n_resamples=50_000)
    assert_printed(r.estimate, "0.433333333333")
    assert abs(r.se / 0.165551826953 - 1) < 0.02
    assert r.n_clusters == 3


# ---------------------------------------------------------------------------
# F16 holm, F17 benjamini_hochberg
# ---------------------------------------------------------------------------


def test_f16_holm() -> None:
    """Section 4.3, F16 (= statsmodels multipletests holm)."""
    expected = [0.0015, 0.0056, 0.0247, 0.114, 0.2211, 0.278, 0.278, 0.278, 0.3213]
    expected += [1.0] * 6
    adjusted = cs.holm(P15)
    np.testing.assert_allclose(adjusted, expected, atol=1e-12)
    assert int(np.sum(adjusted <= 0.05)) == 3
    np.testing.assert_allclose(cs.holm(P6), [0.12, 0.006, 0.12, 0.12, 0.5, 0.06], atol=1e-12)
    np.testing.assert_allclose(cs.holm([0.03]), [0.03])
    assert cs.holm([]).size == 0


def test_f17_benjamini_hochberg() -> None:
    """Section 4.3, F17 (= statsmodels fdr_bh/fdr_by; Benjamini & Hochberg 1995 example)."""
    printed = [
        "0.0015",
        "0.003",
        "0.0095",
        "0.035625",
        "0.0603",
        "0.063857142857",
        "0.063857142857",
        "0.0645",
        "0.0765",
        "0.486",
        "0.581181818182",
        "0.714875",
        "0.753230769231",
        "0.813214285714",
        "1.0",
    ]
    adjusted = cs.benjamini_hochberg(P15)
    for value, text in zip(adjusted, printed, strict=True):
        assert_printed(float(value), text)
    assert int(np.sum(adjusted <= 0.05)) == 4
    by = cs.benjamini_hochberg(P15, dependence="arbitrary")
    for value, text in zip(
        by[:4], ["0.0049773435", "0.0099546870", "0.0315231754", "0.1182119079"], strict=True
    ):
        assert_printed(float(value), text)
    assert int(np.sum(by <= 0.05)) == 3
    np.testing.assert_allclose(
        cs.benjamini_hochberg(P6), [0.048, 0.006, 0.048, 0.048, 0.5, 0.036], atol=1e-12
    )
    np.testing.assert_allclose(
        cs.benjamini_hochberg(P6, dependence="arbitrary"),
        [0.1176, 0.0147, 0.1176, 0.1176, 1.0, 0.0882],
        atol=1e-12,
    )


# ---------------------------------------------------------------------------
# F18 pass_at_k, F19 pass_hat_k
# ---------------------------------------------------------------------------

F18_TABLE = [
    (3, 10, 1, "0.3", "0.3"),
    (3, 10, 2, "0.533333333333", "0.066666666667"),
    (3, 10, 3, "0.708333333333", "0.008333333333"),
    (3, 10, 5, "0.916666666667", "0"),
    (7, 10, 3, "0.991666666667", "0.291666666667"),
    (4, 5, 2, "1", "0.6"),
    (0, 5, 2, "0", "0"),
    (5, 5, 3, "1", "1"),
]


@pytest.mark.parametrize(("c", "n", "k", "at", "hat"), F18_TABLE)
def test_f18_f19_table(c: int, n: int, k: int, at: str, hat: str) -> None:
    """Section 4.3, F18/F19 [exact arithmetic]."""
    assert_printed(cs.pass_at_k(c, n, k), at)
    assert_printed(cs.pass_hat_k(c, n, k), hat)


def test_f18_f19_t1_per_task() -> None:
    """Section 4.3, F18/F19: T1 with k = 2."""
    at = cs.task_pass_at_k(T1, 2)
    np.testing.assert_allclose(at, [1, 1, 0, 2 / 3, 1, 2 / 3], atol=1e-15)
    assert_printed(float(at.mean()), "0.722222222222")
    hat = cs.task_pass_hat_k(T1, 2)
    np.testing.assert_allclose(hat, [1, 1 / 3, 0, 0, 1, 0], atol=1e-15)
    assert_printed(float(hat.mean()), "0.388888888889")


def test_f18_f19_unbiasedness_and_plug_in_bias() -> None:
    """Section 4.3, F18/F19 expectations at p = 0.3, n = 10, k = 3 (summed over the binomial)."""
    p, n, k = 0.3, 10, 3
    pmf = [math.comb(n, c) * p**c * (1 - p) ** (n - c) for c in range(n + 1)]
    e_at = sum(w * cs.pass_at_k(c, n, k) for c, w in enumerate(pmf))
    e_hat = sum(w * cs.pass_hat_k(c, n, k) for c, w in enumerate(pmf))
    assert e_at == pytest.approx(1 - 0.7**3, abs=1e-15)
    assert_printed(e_at, "0.657")
    assert e_hat == pytest.approx(0.3**3, abs=1e-15)
    var_hat = sum(w * cs.pass_hat_k(c, n, k) ** 2 for c, w in enumerate(pmf)) - e_hat**2
    assert_printed(var_hat, "0.002401875")
    plug_at = sum(w * (1 - (1 - c / n) ** k) for c, w in enumerate(pmf))
    plug_hat = sum(w * (c / n) ** k for c, w in enumerate(pmf))
    assert_printed(plug_at, "0.613740")
    assert_printed(plug_hat, "0.046740")
