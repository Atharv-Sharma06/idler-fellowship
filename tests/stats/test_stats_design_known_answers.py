"""Known answers for the design calculator, docs/research/eval_statistics.md sections 3 and 4.4.

Every expected value is copied from the specification as printed (the section
is named in each test).  The tables of sections 3.3, 3.6, 3.7 and 3.8 are
reproduced cell by cell.
"""

from __future__ import annotations

import math

import pytest
from scipy import stats as sps
from stats_toydata import assert_printed, close_to_printed

from cascadebench import stats as cs

SE_S2 = math.sqrt(0.0012)  # se_diff_paired(100, 3, 3, 0.02, 0.15, 0.15), section 4.4 F27

# ---------------------------------------------------------------------------
# F20 to F26
# ---------------------------------------------------------------------------


def test_f20_binary_variances() -> None:
    """Section 4.4, F20 [hand]."""
    split = cs.binary_variances(0.5, 0.5)
    assert (split.var_between, split.var_within) == (0.125, 0.125)
    split = cs.binary_variances(0.3, 0.2)
    assert split.var_between == pytest.approx(0.042, abs=1e-15)
    assert split.var_within == pytest.approx(0.168, abs=1e-15)


def test_f21_var_delta() -> None:
    """Section 4.4, F21 [hand]."""
    assert_printed(cs.var_delta(1 / 12, 1 / 12, 0.5), "0.083333333333")
    assert_printed(cs.var_delta(0.05, 0.08, 0.7), "0.041456225515")
    assert cs.var_delta(0.04, 0.04, 1.0) == pytest.approx(0.0, abs=1e-17)


def test_f22_f23_design_effect_and_effective_sample_size() -> None:
    """Section 4.4, F22 and F23 (Killip 2004: 4 clusters of 32, ICC 0.017)."""
    assert cs.design_effect(32, 0.017) == pytest.approx(1.527, abs=1e-12)
    assert cs.design_effect(5, 0.5) == 3.0
    assert_printed(cs.effective_sample_size(4, 32, 0.017), "83.824492468893")


@pytest.mark.parametrize(
    ("k", "icc", "printed"),
    [(3, 0.2, "0.90"), (5, 0.5, "0.74"), (5, 0.8, "0.66"), (10, 0.5, "0.60")],
)
def test_pooled_attempt_coverage_from_design_effect(k: int, icc: float, printed: str) -> None:
    """Sections 0 and 2.12: nominal-95% coverage of a pooled-attempt interval is
    2 Phi(1.96 / sqrt(design effect)) - 1."""
    coverage = 2 * sps.norm.cdf(sps.norm.ppf(0.975) / math.sqrt(cs.design_effect(k, icc))) - 1
    assert_printed(float(coverage), printed)


def test_f24_se_mean() -> None:
    """Section 4.4, F24 [hand] and the variance ratios of Miller 2024 section 3.1."""
    assert cs.se_mean(100, 1, 1 / 12, 1 / 6) == pytest.approx(0.05, abs=1e-15)
    assert_printed(cs.se_mean(100, 2, 1 / 12, 1 / 6), "0.040824829046")
    assert_printed(cs.se_mean(50, 4, 0.05, 0.2), "0.044721359550")
    base = cs.se_mean(100, 1, 1 / 12, 1 / 6) ** 2
    ratios = [cs.se_mean(100, k, 1 / 12, 1 / 6) ** 2 / base for k in (2, 4, 6)]
    assert ratios == pytest.approx([2 / 3, 1 / 2, 4 / 9], abs=1e-14)


def test_f25_se_diff_paired() -> None:
    """Section 4.4, F25 [hand]."""
    assert_printed(cs.se_diff_paired(198, 1, 1, 1 / 9, 1 / 6, 1 / 6), "0.047377936968")
    assert_printed(cs.se_diff_paired(198, 10, 10, 1 / 9, 1 / 6, 1 / 6), "0.027009579711")
    assert_printed(cs.se_diff_paired(100, 3, 3, 0.02, 0.15, 0.15), "0.034641016151")
    assert_printed(cs.se_diff_paired(40, 5, 6, 0.02, 0.15, 0.15), "0.043301270189")


def test_f26_se_diff_unpaired() -> None:
    """Section 4.4, F26 [hand]."""
    value = cs.se_diff_unpaired(100, 100, 1, 1, 1 / 12, 1 / 12, 1 / 6, 1 / 6)
    assert_printed(value, "0.070710678119")
    value = cs.se_diff_unpaired(60, 40, 2, 3, 0.05, 0.08, 0.2, 0.15)
    assert_printed(value, "0.075828754441")


# ---------------------------------------------------------------------------
# F27 power, F28 MDE, F29 required tasks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("effect", "se", "df", "printed"),
    [
        (0.10, 0.04, None, "0.705418001114"),
        (0.10, 0.04, 49, "0.688219349922"),
        (0.10, 0.04, 19, "0.659949876782"),
        (0.05, 0.04, 99, "0.235817296189"),
        (0.112, 0.04, None, "0.799556871436"),
        (2.8, 1.0, None, "0.799556871436"),
        (1.959963984540, 1.0, None, "0.500044287719"),
        (0.0, 1.0, None, "0.05"),
        (0.10, SE_S2, 99, "0.815588226135"),
    ],
)
def test_f27_power_from_se(effect: float, se: float, df: int | None, printed: str) -> None:
    """Section 4.4, F27 (= statsmodels normal_power and TTestPower().power)."""
    assert_printed(cs.power_from_se(effect, se, df=df), printed)


def test_f27_large_noncentrality_does_not_return_nan() -> None:
    """Section 4.5, pitfall 1: scipy's lower noncentral-t tail is NaN beyond nc ~ 8.

    The power must then equal the upper tail alone (the true lower tail is below 1e-17).
    """
    from scipy import special

    for df in (2, 9, 19, 499):
        critical = sps.t.ppf(0.975, df)
        upper = 1.0 - float(special.nctdtr(df, 15.8, critical))
        value = cs.power_from_se(15.8, 1.0, df=df)
        assert math.isfinite(value)
        assert value == pytest.approx(upper, abs=1e-15)
    # mde_from_se's root finder brackets up to large noncentralities and must not fail.
    assert math.isfinite(cs.mde_from_se(1.0, power=0.999999, df=2))


MDE_EXACT = {
    None: "2.8015817870",
    9: "3.1496328865",
    19: "2.9535848698",
    49: "2.8580054165",
    99: "2.8291263278",
    199: "2.8151925664",
}
MDE_MULTIPLIER = {
    None: "2.8015852181",
    9: "3.1455610225",
    19: "2.9539746047",
    49: "2.8585936357",
    99: "2.8294839835",
    199: "2.8153877442",
}


@pytest.mark.parametrize("df", list(MDE_EXACT))
def test_f28_mde_for_unit_se(df: int | None) -> None:
    """Section 4.4, F28: the table for se = 1; plugging the exact value back gives power 0.8."""
    exact = cs.mde_from_se(1.0, df=df)
    assert_printed(exact, MDE_EXACT[df])
    assert cs.power_from_se(exact, 1.0, df=df) == pytest.approx(0.8, abs=1e-11)
    assert_printed(cs.mde_from_se(1.0, df=df, method="multiplier"), MDE_MULTIPLIER[df])


def test_f28_mde_worked_values() -> None:
    """Section 4.4, F28: the S2 standard error and Miller 2024's examples."""
    assert_printed(cs.mde_from_se(SE_S2, df=99), "0.098003810816")
    assert_printed(cs.mde_from_se(SE_S2, df=99, method="multiplier"), "0.098016200374")
    assert_printed(cs.mde_from_se(SE_S2, method="multiplier"), "0.097049758790")
    se_k1 = cs.se_diff_paired(198, 1, 1, 1 / 9, 1 / 6, 1 / 6)
    se_k10 = cs.se_diff_paired(198, 10, 10, 1 / 9, 1 / 6, 1 / 6)
    assert_printed(cs.mde_from_se(se_k1, method="multiplier"), "0.132733327874")
    assert_printed(cs.mde_from_se(se_k10, method="multiplier"), "0.075669639267")


def test_section_3_7_miller_examples_with_omega_one_twelfth() -> None:
    """Section 3.7: with omega^2 = 1/12 the three numbers are 727, 0.12852 and 0.06801."""
    assert cs.required_tasks(0.03, 1, 1, 1 / 12, 0, 0, use_t=False).n == 727
    se_k1 = cs.se_diff_paired(198, 1, 1, 1 / 12, 1 / 6, 1 / 6)
    se_k10 = cs.se_diff_paired(198, 10, 10, 1 / 12, 1 / 6, 1 / 6)
    assert_printed(cs.mde_from_se(se_k1, method="multiplier"), "0.12852")
    assert_printed(cs.mde_from_se(se_k10, method="multiplier"), "0.06801")


@pytest.mark.parametrize(
    ("df", "exact", "bloom"),
    [
        (None, "2.8016", "2.8016"),
        (199, "2.8152", "2.8154"),
        (99, "2.8291", "2.8295"),
        (49, "2.8580", "2.8586"),
        (29, "2.8987", "2.8994"),
        (19, "2.9536", "2.9540"),
        (9, "3.1496", "3.1456"),
    ],
)
def test_section_3_3_multiplier_table(df: int | None, exact: str, bloom: str) -> None:
    """Section 3.3: multipliers at alpha 0.05 and power 0.80, exact (4) and Bloom's."""
    assert_printed(cs.mde_from_se(1.0, df=df), exact)
    assert_printed(cs.mde_from_se(1.0, df=df, method="multiplier"), bloom)


def test_section_3_3_other_multipliers() -> None:
    """Section 3.3: power 0.90 normal multiplier 3.2415; Bonferroni alpha 0.0125."""
    assert_printed(cs.mde_from_se(1.0, power=0.9, method="multiplier"), "3.2415")
    assert_printed(cs.mde_from_se(1.0, alpha=0.0125, method="multiplier"), "3.3393")
    assert_printed(cs.mde_from_se(1.0, alpha=0.0125, df=99), "3.3930")
    assert_printed(cs.mde_from_se(1.0, alpha=0.0125, df=19), "3.6430")


def test_f29_required_tasks() -> None:
    """Section 4.4, F29 (Miller 2024: about 969 tasks)."""
    normal = cs.required_tasks(0.03, 1, 1, 1 / 9, 0, 0, use_t=False)
    assert_printed(normal.n_real, "968.997498067789")
    assert normal.n == 969
    assert cs.required_tasks(0.03, 1, 1, 1 / 9, 0, 0).n == 971
    planned = cs.required_tasks(0.10, 3, 3, 0.02, 0.15, 0.15, use_t=False)
    assert_printed(planned.n_real, "94.186556812189")
    assert planned.n == 95
    assert cs.required_tasks(0.10, 3, 3, 0.02, 0.15, 0.15).n == 97


@pytest.mark.parametrize(
    ("effect", "k", "normal", "exact"),
    [
        (0.05, 1, 1005, 1007),
        (0.05, 3, 377, 379),
        (0.05, 5, 252, 254),
        (0.10, 1, 252, 254),
        (0.10, 3, 95, 97),
        (0.10, 5, 63, 65),
        (0.15, 1, 112, 114),
        (0.15, 3, 42, 44),
        (0.15, 5, 28, 30),
    ],
)
def test_section_3_7_tasks_needed_table(effect: float, k: int, normal: int, exact: int) -> None:
    """Section 3.7, 'Tasks needed' for 80% power with omega^2 0.02 and sigma^2 0.15."""
    assert cs.required_tasks(effect, k, k, 0.02, 0.15, 0.15, use_t=False).n == normal
    assert cs.required_tasks(effect, k, k, 0.02, 0.15, 0.15).n == exact


# ---------------------------------------------------------------------------
# Section 3.6 and 3.7 tables
# ---------------------------------------------------------------------------

SECTION_3_6 = {
    (0.5, 50): ("0.202", "0.175", "0.165", "0.157", "0.150"),
    (0.5, 100): ("0.141", "0.123", "0.115", "0.110", "0.105"),
    (0.5, 200): ("0.100", "0.086", "0.081", "0.077", "0.074"),
    (0.8, 50): ("0.202", "0.157", "0.138", "0.121", "0.107"),
    (0.8, 100): ("0.141", "0.110", "0.097", "0.085", "0.075"),
    (0.8, 200): ("0.100", "0.077", "0.068", "0.060", "0.053"),
    (0.95, 50): ("0.202", "0.146", "0.122", "0.099", "0.077"),
    (0.95, 100): ("0.141", "0.102", "0.086", "0.069", "0.054"),
    (0.95, 200): ("0.100", "0.072", "0.060", "0.049", "0.038"),
}


@pytest.mark.parametrize("cell", list(SECTION_3_6))
def test_section_3_6_mde_table(cell: tuple[float, int]) -> None:
    """Section 3.6: MDE with V1 = 0.25 split by the attempt share f, exact formula (4)."""
    share, n = cell
    for k, printed in zip((1, 2, 3, 5, 10), SECTION_3_6[cell], strict=True):
        se = cs.se_diff_paired(n, k, k, (1 - share) * 0.25, share * 0.125, share * 0.125)
        assert_printed(cs.mde_from_se(se, df=n - 1), printed, f"f={share} N={n} K={k}")


SECTION_3_7_BUDGET = {
    (150, 0.25): ((50, 6, "0.107", "0.75"), (100, 3, "0.098", "0.82"), (150, 2, "0.095", "0.84")),
    (150, 0.50): ((50, 3, "0.140", "0.52"), (75, 2, "0.135", "0.55"), (150, 1, "0.130", "0.58")),
    (150, 1.00): ((37, 2, "0.195", "0.30"), (75, 1, "0.185", "0.33"), (75, 1, "0.185", "0.33")),
    (300, 0.10): ((50, 30, "0.070", "0.98"), (100, 15, "0.057", "1.00"), (187, 8, "0.049", "1.00")),
    (300, 0.25): ((50, 12, "0.086", "0.90"), (100, 6, "0.075", "0.96"), (200, 3, "0.069", "0.98")),
    (300, 0.50): ((50, 6, "0.107", "0.75"), (100, 3, "0.098", "0.82"), (150, 2, "0.095", "0.84")),
    (300, 1.00): ((50, 3, "0.140", "0.52"), (75, 2, "0.135", "0.55"), (150, 1, "0.130", "0.58")),
    (300, 2.00): ((37, 2, "0.195", "0.30"), (75, 1, "0.185", "0.33"), (75, 1, "0.185", "0.33")),
    (600, 0.50): ((50, 12, "0.086", "0.90"), (100, 6, "0.075", "0.96"), (200, 3, "0.069", "0.98")),
    (600, 1.00): ((50, 6, "0.107", "0.75"), (100, 3, "0.098", "0.82"), (150, 2, "0.095", "0.84")),
    (600, 2.00): ((50, 3, "0.140", "0.52"), (75, 2, "0.135", "0.55"), (150, 1, "0.130", "0.58")),
}


@pytest.mark.parametrize("row", list(SECTION_3_7_BUDGET))
def test_section_3_7_what_a_budget_buys(row: tuple[float, float]) -> None:
    """Section 3.7, 'What a budget buys': N x K, MDE at 80% power, power for a difference of 0.10."""
    budget, cost = row
    for pool, (n, k, mde, power) in zip((50, 100, 200), SECTION_3_7_BUDGET[row], strict=True):
        design = cs.optimal_design(
            budget, 0.02, 0.15, 0.15, 0.0, cost, cost, max_tasks=pool, equal_k=True
        )
        assert (design.n_tasks, design.k_a, design.k_b) == (n, k, k), f"{row} pool {pool}"
        assert design.cost <= budget
        assert_printed(design.mde_t, mde, f"{row} pool {pool}")
        assert_printed(cs.power_from_se(0.10, design.se, df=n - 1), power, f"{row} pool {pool}")


def test_section_3_7_sensitivity_and_several_treatments() -> None:
    """Section 3.7: MDE at N = 100, K = 3 for four variance splits and for m treatments."""
    for omega2, sigma2, printed in (
        (0.005, 0.12, "0.082"),
        (0.02, 0.15, "0.098"),
        (0.05, 0.10, "0.097"),
        (0.10, 0.075, "0.110"),
    ):
        se = cs.se_diff_paired(100, 3, 3, omega2, sigma2, sigma2)
        assert_printed(cs.mde_from_se(se, df=99), printed)
    for m, printed in ((1, "0.098"), (2, "0.108"), (3, "0.114"), (4, "0.118")):
        assert_printed(cs.mde_from_se(SE_S2, alpha=0.05 / m, df=99), printed)


def test_section_3_7_small_true_effects() -> None:
    """Section 3.7: at N = 100, K = 3 a true 0.03 has power 0.139; 0.10 has 0.816 (normal 0.823)."""
    assert_printed(SE_S2, "0.0346")
    small = cs.type_s_m(0.03, SE_S2)
    assert_printed(small.power, "0.139")
    assert_printed(small.type_s, "0.017")
    assert_printed(small.exaggeration, "2.84")
    assert_printed(cs.power_from_se(0.10, SE_S2, df=99), "0.816")
    assert_printed(cs.power_from_se(0.10, SE_S2), "0.823")


# ---------------------------------------------------------------------------
# F30 to F32
# ---------------------------------------------------------------------------


def test_f30_optimal_k_continuous() -> None:
    """Section 4.4, F30 (List, Sadoff & Wagner 2010 eq. 10) and its edge cases."""
    assert_printed(cs.optimal_k_continuous(0.2, 0.8, 10, 1), "6.324555320337")
    assert_printed(cs.optimal_k_continuous(0.02, 0.15, 2.0, 0.5), "5.477225575052")
    assert cs.optimal_k_continuous(0.05, 0.2, 1.0, 0.25) == pytest.approx(4.0, abs=1e-14)
    assert cs.optimal_k_continuous(0.0, 0.15, 2.0, 0.5) == math.inf
    assert cs.optimal_k_continuous(0.02, 0.15, 0.0, 0.5) == 0.0
    with pytest.raises(ValueError, match="cost_attempt"):
        cs.optimal_k_continuous(0.02, 0.15, 2.0, 0.0)


@pytest.mark.parametrize(
    ("printed_triplet",),
    [
        ((2.8, 1.0, "0.799556871436", "1.210842623e-06", "1.12521878"),),
        ((2.0, 8.1, "0.0570129406", "0.2396176545", "9.53662759"),),
        ((0.1, 3.28, "0.0501064821", "0.464422843", "76.68916411"),),
        ((1.0, 1.0, "0.1700750458", "0.009045271963", "2.49092844"),),
        ((0.65, 1.0, "0.0996315976", "0.04544329191", "3.72548418"),),
        ((0.03, SE_S2, "0.139347699510", "0.016912667264", "2.844410493509"),),
    ],
)
def test_f31_type_s_m(printed_triplet: tuple[float, float, str, str, str]) -> None:
    """Section 4.4, F31 (Gelman & Carlin 2014, closed form)."""
    effect, se, power, type_s, exaggeration = printed_triplet
    result = cs.type_s_m(effect, se)
    assert_printed(result.power, power)
    assert_printed(result.type_s, type_s)
    assert_printed(result.exaggeration, exaggeration)


F32_SCENARIOS = {
    "S1": (
        dict(sa=0.15, sb=0.15, c0=0.0, ca=0.5, cb=0.5, pool=None, equal=False),
        (300, 1, 1),
        ("0.0326598632", "0.0914993901", "0.0917944734"),
    ),
    "S2": (
        dict(sa=0.15, sb=0.15, c0=0.0, ca=0.5, cb=0.5, pool=100, equal=False),
        (100, 3, 3),
        ("0.0346410162", "0.0970497588", "0.0980038108"),
    ),
    "S3": (
        dict(sa=0.15, sb=0.15, c0=2.0, ca=0.5, cb=0.5, pool=None, equal=False),
        (40, 5, 6),
        ("0.0433012702", "0.1213121985", "0.1244033864"),
    ),
    "S4": (
        dict(sa=0.20, sb=0.05, c0=1.0, ca=0.2, cb=0.8, pool=None, equal=False),
        (75, 7, 2),
        ("0.0313201593", "0.0877460954", "0.0889054083"),
    ),
    "S5": (
        dict(sa=0.15, sb=0.15, c0=0.0, ca=0.5, cb=0.5, pool=100, equal=True),
        (100, 3, 3),
        ("0.0346410162", "0.0970497588", "0.0980038108"),
    ),
}


@pytest.mark.parametrize("scenario", list(F32_SCENARIOS))
def test_f32_optimal_design_scenarios(scenario: str) -> None:
    """Section 4.4, F32 table (budget 300, omega^2 0.02; = brute-force enumeration)."""
    p, design, (se, mde_normal, mde_t) = F32_SCENARIOS[scenario]
    result = cs.optimal_design(
        300,
        0.02,
        p["sa"],
        p["sb"],
        p["c0"],
        p["ca"],
        p["cb"],
        max_tasks=p["pool"],
        equal_k=p["equal"],
    )
    assert (result.n_tasks, result.k_a, result.k_b) == design
    assert result.cost == pytest.approx(300, abs=1e-9)
    assert_printed(result.se, se)
    assert_printed(result.mde_normal, mde_normal)
    assert_printed(result.mde_t, mde_t)


def test_f32_fewer_tasks_one_more_attempt() -> None:
    """Section 3.5 consequence 3 and F32: pool 100, 150 attempts per condition -> 75 x 2."""
    result = cs.optimal_design(300, 0.02, 0.15, 0.15, 0.0, 1.0, 1.0, max_tasks=100, equal_k=True)
    assert (result.n_tasks, result.k_a, result.k_b) == (75, 2, 2)
    assert_printed(result.se, "0.0476095229")
    assert_printed(cs.se_diff_paired(100, 1, 1, 0.02, 0.15, 0.15), "0.0566")


@pytest.mark.parametrize(
    ("sa", "sb", "c0", "ca", "cb", "k_a", "k_b", "n_star", "var_min"),
    [
        (0.15, 0.15, 2.0, 0.5, 0.5, "5.477226", "5.477226", "40.1218", "0.001863630077"),
        (0.20, 0.05, 1.0, 0.2, 0.8, "7.071068", "1.767767", "78.3612", "0.000977123617"),
    ],
)
def test_f32_continuous_optimum(
    sa: float,
    sb: float,
    c0: float,
    ca: float,
    cb: float,
    k_a: str,
    k_b: str,
    n_star: str,
    var_min: str,
) -> None:
    """Section 3.5 formulas (8) and (9) for S3 and S4."""
    omega2, budget = 0.02, 300.0
    ka = cs.optimal_k_continuous(omega2, sa, c0, ca)
    kb = cs.optimal_k_continuous(omega2, sb, c0, cb)
    assert_printed(ka, k_a)
    assert_printed(kb, k_b)
    assert_printed(budget / (c0 + ka * ca + kb * cb), n_star)
    formula9 = (math.sqrt(omega2 * c0) + math.sqrt(sa * ca) + math.sqrt(sb * cb)) ** 2 / budget
    assert_printed(formula9, var_min)
    n = budget / (c0 + ka * ca + kb * cb)
    achieved = (omega2 + sa / ka + sb / kb) / n
    assert achieved == pytest.approx(formula9, rel=1e-12)


def test_section_3_5_many_to_one_allocation() -> None:
    """Section 3.5 consequence 6: with m = 4 treatments, control K = 4 and K = 2 per treatment
    (sqrt(m) times the attempts) give attempt variance 0.1125 per comparison, against 0.15 for
    K = 2 everywhere."""
    sqrt_m_rule = cs.se_diff_paired(1, 4, 2, 0.0, 0.15, 0.15) ** 2
    equal = cs.se_diff_paired(1, 2, 2, 0.0, 0.15, 0.15) ** 2
    assert sqrt_m_rule == pytest.approx(0.1125, abs=1e-15)
    assert equal == pytest.approx(0.15, abs=1e-15)


# ---------------------------------------------------------------------------
# F33, F34 and the table of section 3.8
# ---------------------------------------------------------------------------

SECTION_3_8_LOOKS = {
    1: "0.0500",
    2: "0.0831",
    3: "0.1073",
    4: "0.1262",
    5: "0.1417",
    10: "0.1934",
    20: "0.2479",
    50: "0.3205",
}


@pytest.mark.parametrize("looks", list(SECTION_3_8_LOOKS))
def test_f34_repeated_looks_alpha(looks: int) -> None:
    """Section 3.8 table and F34 (accept +-1e-4)."""
    value = cs.repeated_looks_alpha(looks)
    assert abs(value - float(SECTION_3_8_LOOKS[looks])) <= 1e-4


def test_f34_alpha_one_percent_and_bottom_line() -> None:
    """Section 4.4, F34: (5, 0.01) -> 0.032740506; section 0: five looks give 14.2%."""
    assert abs(cs.repeated_looks_alpha(5, alpha=0.01) - 0.032740506) <= 1e-6
    assert_printed(cs.repeated_looks_alpha(5), "0.142")


SECTION_3_8_BOUNDS = {
    ("pocock", 2): ("2.1783",) * 2,
    ("pocock", 3): ("2.2895",) * 3,
    ("pocock", 4): ("2.3613",) * 4,
    ("pocock", 5): ("2.4132",) * 5,
    ("obrien-fleming", 2): ("2.7965", "1.9774"),
    ("obrien-fleming", 3): ("3.4711", "2.4544", "2.0040"),
    ("obrien-fleming", 4): ("4.0486", "2.8628", "2.3375", "2.0243"),
    ("obrien-fleming", 5): ("4.5617", "3.2256", "2.6337", "2.2809", "2.0401"),
}


@pytest.mark.parametrize("key", list(SECTION_3_8_BOUNDS))
def test_f33_boundaries_table(key: tuple[str, int]) -> None:
    """Section 3.8 table of two-sided z boundaries (accept +-1e-4)."""
    kind, looks = key
    result = cs.group_sequential_bounds(looks, kind=kind)  # type: ignore[arg-type]
    assert len(result.bounds) == looks
    for value, printed in zip(result.bounds, SECTION_3_8_BOUNDS[key], strict=True):
        assert abs(value - float(printed)) <= 1e-4
    assert cs.crossing_probability(result.bounds) == pytest.approx(0.05, abs=1e-9)


def test_f33_pocock_nominal_p_values() -> None:
    """Section 3.8: Pocock nominal p 0.0294, 0.0221, 0.0182, 0.0158 (Albers 2019: 0.029)."""
    for looks, printed in ((2, "0.0294"), (3, "0.0221"), (4, "0.0182"), (5, "0.0158")):
        result = cs.group_sequential_bounds(looks)
        assert close_to_printed(result.nominal_p[0], printed)


def test_f33_other_known_answers() -> None:
    """Section 4.4, F33: unequal information, alpha 0.01, one look."""
    assert abs(cs.group_sequential_bounds(2, info=[0.5, 1.0]).bounds[0] - 2.17827) <= 1e-4
    obf = cs.group_sequential_bounds(3, kind="obrien-fleming", info=[0.3, 0.6, 1.0]).bounds
    for value, printed in zip(obf, (3.63831, 2.57268, 1.99279), strict=True):
        assert abs(value - printed) <= 1e-4
    assert abs(cs.group_sequential_bounds(3, alpha=0.01).bounds[0] - 2.87296) <= 1e-4
    one = cs.group_sequential_bounds(1)
    assert one.bounds[0] == pytest.approx(1.959963984540, abs=1e-12)
