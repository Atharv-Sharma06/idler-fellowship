"""Property tests (hypothesis), as listed in docs/research/eval_statistics.md section 4.6.

The ``cascadebench-stats`` profile (tests/stats/conftest.py) keeps no example
database.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from cascadebench import stats as cs
from cascadebench.stats.bootstrap import _replicates_clusters_only, _replicates_two_stage
from cascadebench.stats.data import as_task_scores

PROFILE = settings.get_profile("cascadebench-stats")

METHODS = ("wilson", "clopper-pearson", "agresti-coull", "jeffreys", "wald", "bayes-uniform")
counts = st.integers(min_value=1, max_value=400).flatmap(
    lambda n: st.tuples(st.integers(min_value=0, max_value=n), st.just(n))
)
levels = st.sampled_from([0.5, 0.8, 0.9, 0.95, 0.99, 0.999])
pvalue_lists = st.lists(
    st.one_of(st.floats(min_value=0.0, max_value=1.0), st.sampled_from([0.0, 0.01, 0.05, 1.0])),
    min_size=1,
    max_size=25,
)
quarter_diffs = st.lists(
    st.integers(min_value=-8, max_value=8).map(lambda v: v / 4), min_size=1, max_size=16
)
task_rows = st.lists(
    st.lists(st.sampled_from([0.0, 0.25, 0.5, 0.75, 1.0]), min_size=1, max_size=5),
    min_size=2,
    max_size=15,
)


# ---------------------------------------------------------------------------
# F1 binomial intervals
# ---------------------------------------------------------------------------


@PROFILE
@given(counts, levels, st.sampled_from(METHODS))
def test_f1_symmetry_bounds_and_containment(xn: tuple[int, int], level: float, method: str) -> None:
    """interval(x, n) = 1 - interval(n - x, n) reversed; limits in [0, 1]; contains x/n except
    Jeffreys and uniform-prior at 0 or n (section 4.5, pitfall 8)."""
    x, n = xn
    here = cs.binomial_interval(x, n, confidence=level, method=method)  # type: ignore[arg-type]
    mirror = cs.binomial_interval(n - x, n, confidence=level, method=method)  # type: ignore[arg-type]
    assert here.lo == pytest.approx(1 - mirror.hi, abs=1e-12)
    assert here.hi == pytest.approx(1 - mirror.lo, abs=1e-12)
    assert 0.0 <= here.lo <= here.hi <= 1.0
    exempt = method in ("jeffreys", "bayes-uniform") and x in (0, n)
    if not exempt:
        assert here.lo <= x / n + 1e-12 and x / n - 1e-12 <= here.hi


@PROFILE
@given(counts, st.sampled_from(METHODS))
def test_f1_nesting_in_confidence(xn: tuple[int, int], method: str) -> None:
    x, n = xn
    previous = None
    for level in (0.5, 0.8, 0.9, 0.95, 0.99):
        current = cs.binomial_interval(x, n, confidence=level, method=method)  # type: ignore[arg-type]
        if previous is not None:
            assert current.lo <= previous.lo + 1e-12 and current.hi >= previous.hi - 1e-12
        previous = current


@PROFILE
@given(
    st.floats(min_value=0.0, max_value=1.0),
    st.floats(min_value=1e-4, max_value=0.5),
    st.integers(min_value=1, max_value=500),
)
def test_f5_effective_wilson_is_a_wilson_interval(mean: float, se: float, n_fallback: int) -> None:
    result = cs.wilson_effective_interval(mean, se, n_fallback)
    assert 0.0 <= result.lo <= result.hi <= 1.0
    assert result.n_eff >= 1.0
    assert result.lo <= mean + 1e-12 and mean - 1e-12 <= result.hi


# ---------------------------------------------------------------------------
# F16 and F17 adjusted p-values
# ---------------------------------------------------------------------------


@PROFILE
@given(pvalue_lists, st.randoms(use_true_random=False))
def test_f16_f17_properties(pvalues: list[float], shuffler) -> None:
    """p <= adj <= 1; order preserved; permutation equivariant; BH <= BY and BH <= Holm."""
    p = np.array(pvalues)
    holm = cs.holm(p)
    bh = cs.benjamini_hochberg(p)
    by = cs.benjamini_hochberg(p, dependence="arbitrary")
    for adjusted in (holm, bh, by):
        assert np.all(p <= adjusted + 1e-15) and np.all(adjusted <= 1.0)
        order = np.argsort(p, kind="stable")
        assert np.all(np.diff(adjusted[order]) >= -1e-15)
    assert np.all(bh <= holm + 1e-15)
    assert np.all(bh <= by + 1e-15)
    permutation = list(range(p.size))
    shuffler.shuffle(permutation)
    np.testing.assert_allclose(cs.holm(p[permutation]), holm[permutation], atol=1e-15)
    np.testing.assert_allclose(cs.benjamini_hochberg(p[permutation]), bh[permutation], atol=1e-15)


# ---------------------------------------------------------------------------
# F10, F12 paired procedures
# ---------------------------------------------------------------------------


@PROFILE
@given(quarter_diffs, st.integers(min_value=0, max_value=6))
def test_f12_invariant_to_global_sign_flip_and_added_zeros(diffs: list[float], zeros: int) -> None:
    base = cs.sign_flip_pvalue(diffs)
    flipped = cs.sign_flip_pvalue([-d for d in diffs])
    padded = cs.sign_flip_pvalue(diffs + [0.0] * zeros)
    assert flipped.p == base.p == padded.p
    assert padded.n == len(diffs) + zeros and padded.n_nonzero == base.n_nonzero
    if base.n_nonzero:
        assert base.p >= 2 / 2**base.n_nonzero - 1e-15
    assert 0.0 < base.p <= 1.0


@PROFILE
@given(st.lists(st.tuples(st.floats(0, 1), st.floats(0, 1)), min_size=2, max_size=30))
def test_f10_antisymmetry(pairs: list[tuple[float, float]]) -> None:
    a = [x for x, _ in pairs]
    b = [y for _, y in pairs]
    forward = cs.paired_diff_ci(a, b)
    backward = cs.paired_diff_ci(b, a)
    assert forward.diff == pytest.approx(-backward.diff, abs=1e-15)
    assert forward.se == pytest.approx(backward.se, rel=1e-12, abs=1e-15)
    if not forward.degenerate:
        assert forward.lo == pytest.approx(-backward.hi, abs=1e-12)
        assert forward.p == pytest.approx(backward.p, rel=1e-12)
    assert forward.lo <= forward.diff <= forward.hi or math.isnan(forward.lo)


@PROFILE
@given(task_rows, task_rows)
def test_paired_comparison_equals_paired_t_on_task_means(
    first: list[list[float]], second: list[list[float]]
) -> None:
    """The attempt-level entry point is the paired t procedure on per-task differences."""
    n = min(len(first), len(second))
    first, second = first[:n], second[:n]
    result = cs.paired_comparison(first, second, max_exact_n=40)
    differences = np.array([np.mean(r) for r in first]) - np.array([np.mean(r) for r in second])
    direct = cs.paired_diff_ci(differences)
    assert result.difference.diff == pytest.approx(direct.diff, abs=1e-15)
    assert result.difference.se == pytest.approx(direct.se, rel=1e-12, abs=1e-15)


# ---------------------------------------------------------------------------
# Means, clustering and variance components
# ---------------------------------------------------------------------------


@PROFILE
@given(task_rows)
def test_cluster_weighted_cr1_is_the_task_level_standard_error(rows: list[list[float]]) -> None:
    """F4: with equal cluster weights CR1 equals s / sqrt(G) of the cluster means, whatever the
    cluster sizes; condition_mean reports the same standard error."""
    values = [v for row in rows for v in row]
    clusters = [i for i, row in enumerate(rows) for _ in row]
    clustered = cs.clustered_mean_se(values, clusters, weights="cluster")
    means = [float(np.mean(row)) for row in rows]
    direct = cs.mean_ci(means)
    assert clustered.mean == pytest.approx(direct.mean, abs=1e-15)
    assert clustered.se == pytest.approx(direct.se, rel=1e-12, abs=1e-15)
    assert cs.condition_mean(rows).se == pytest.approx(direct.se, rel=1e-12, abs=1e-15)


@PROFILE
@given(st.lists(st.floats(0, 1), min_size=2, max_size=40))
def test_singleton_clusters_give_the_ordinary_standard_error(values: list[float]) -> None:
    clustered = cs.clustered_mean_se(values, list(range(len(values))), weights="unit")
    assert clustered.se == pytest.approx(cs.mean_ci(values).se, rel=1e-12, abs=1e-15)


@PROFILE
@given(
    st.integers(min_value=2, max_value=12),
    st.integers(min_value=2, max_value=5),
    st.lists(st.sampled_from([0.0, 0.5, 1.0]), min_size=60, max_size=60),
)
def test_balanced_variance_components_methods_agree(n: int, k: int, pool: list[float]) -> None:
    """F7: for balanced data the unweighted estimator equals the ANOVA estimator (MSB - MSW)/K."""
    rows = [pool[i * k : (i + 1) * k] for i in range(n)]
    unweighted = cs.variance_components(rows)
    anova = cs.variance_components(rows, method="anova")
    assert unweighted.var_within == pytest.approx(anova.var_within, abs=1e-14)
    assert unweighted.var_between_raw == pytest.approx(anova.var_between_raw, abs=1e-14)
    se2 = unweighted.var_between_raw + unweighted.var_within / k
    assert se2 == pytest.approx(unweighted.s2_task_means, abs=1e-14)


# ---------------------------------------------------------------------------
# Design calculator
# ---------------------------------------------------------------------------

positive = st.floats(min_value=1e-3, max_value=1.0)


@PROFILE
@given(
    st.integers(1, 500),
    st.integers(1, 20),
    st.integers(1, 20),
    positive,
    positive,
    positive,
    st.integers(2, 9),
)
def test_f24_to_f26_scale_as_one_over_sqrt_n(
    n: int, k_a: int, k_b: int, v1: float, v2: float, v3: float, factor: int
) -> None:
    ratio = 1 / math.sqrt(factor)
    assert cs.se_mean(n * factor, k_a, v1, v2) == pytest.approx(
        cs.se_mean(n, k_a, v1, v2) * ratio, rel=1e-12
    )
    assert cs.se_diff_paired(n * factor, k_a, k_b, v1, v2, v3) == pytest.approx(
        cs.se_diff_paired(n, k_a, k_b, v1, v2, v3) * ratio, rel=1e-12
    )
    assert cs.se_diff_unpaired(n * factor, n * factor, k_a, k_b, v1, v2, v3, v1) == pytest.approx(
        cs.se_diff_unpaired(n, n, k_a, k_b, v1, v2, v3, v1) * ratio, rel=1e-12
    )


@PROFILE
@given(
    st.floats(min_value=0.0, max_value=8.0),
    st.floats(min_value=0.0, max_value=8.0),
    st.one_of(st.none(), st.integers(1, 300)),
    st.sampled_from([0.01, 0.05, 0.1]),
)
def test_f27_monotone_in_effect_and_alpha_at_zero(
    e1: float, e2: float, df: int | None, alpha: float
) -> None:
    low, high = sorted((e1, e2))
    p_low = cs.power_from_se(low, 1.0, alpha=alpha, df=df)
    p_high = cs.power_from_se(high, 1.0, alpha=alpha, df=df)
    assert p_low <= p_high + 1e-12
    assert cs.power_from_se(0.0, 1.0, alpha=alpha, df=df) == pytest.approx(alpha, abs=1e-12)


@PROFILE
@given(
    st.floats(min_value=1e-3, max_value=10.0),
    st.one_of(st.none(), st.integers(2, 500)),
    st.floats(min_value=0.1, max_value=0.99),
    st.sampled_from([0.001, 0.01, 0.05, 0.1]),
)
def test_f28_round_trip_with_f27(se: float, df: int | None, power: float, alpha: float) -> None:
    assume(power > alpha + 1e-3)
    effect = cs.mde_from_se(se, alpha=alpha, power=power, df=df)
    assert cs.power_from_se(effect, se, alpha=alpha, df=df) == pytest.approx(power, abs=1e-9)


@PROFILE
@given(
    st.floats(min_value=50.0, max_value=600.0),
    st.floats(min_value=0.0, max_value=0.1),
    st.floats(min_value=0.0, max_value=0.25),
    st.floats(min_value=0.0, max_value=0.25),
    st.floats(min_value=0.0, max_value=3.0),
    st.floats(min_value=0.05, max_value=2.0),
    st.floats(min_value=0.05, max_value=2.0),
    st.one_of(st.none(), st.integers(20, 300)),
    st.booleans(),
)
def test_f32_within_budget_and_no_better_design_in_the_grid(
    budget: float,
    omega2: float,
    s_a: float,
    s_b: float,
    c0: float,
    c_a: float,
    c_b: float,
    pool: int | None,
    equal: bool,
) -> None:
    assume(omega2 + s_a + s_b > 1e-6)
    max_k = 12
    try:
        best = cs.optimal_design(
            budget, omega2, s_a, s_b, c0, c_a, c_b, max_tasks=pool, max_k=max_k, equal_k=equal
        )
    except ValueError:
        assume(False)
        return
    assert best.cost <= budget * (1 + 1e-12)
    best_var = best.se**2
    for k_a in range(1, max_k + 1):
        for k_b in range(1, max_k + 1):
            if equal and k_a != k_b:
                continue
            per_task = c0 + k_a * c_a + k_b * c_b
            n = math.floor(budget / per_task + 1e-9)
            # the same affordability rule as the function: the additive 1e-9 forgives float error
            # in the quotient but does not buy a task that costs more than the budget
            while n > 0 and n * per_task > budget * (1 + 1e-12):
                n -= 1
            n = n if pool is None else min(n, pool)
            if n < 20:
                continue
            # optimal_design treats variances within a relative 1e-12 as tied (then prefers the
            # cheaper design), so "no better design" holds up to twice that tolerance plus rounding
            assert (omega2 + s_a / k_a + s_b / k_b) / n >= best_var * (1 - 1e-11)


# ---------------------------------------------------------------------------
# Bootstrap determinism
# ---------------------------------------------------------------------------


@PROFILE
@given(task_rows, st.integers(0, 2**32 - 1), st.integers(1, 7))
def test_bootstrap_does_not_depend_on_chunk_size(
    rows: list[list[float]], seed: int, chunk: int
) -> None:
    """The replicates are a fixed function of the generator state, whatever the internal chunking."""
    table = as_task_scores(rows)
    means = np.array(table.means)
    whole = _replicates_clusters_only(means, np.random.default_rng(seed), 37)
    chunked = _replicates_clusters_only(
        means, np.random.default_rng(seed), 37, chunk_cells=chunk * means.size
    )
    np.testing.assert_array_equal(whole, chunked)
    two = _replicates_two_stage([table], [1.0], np.random.default_rng(seed), 23)
    two_chunked = _replicates_two_stage(
        [table],
        [1.0],
        np.random.default_rng(seed),
        23,
        stage_one_chunk_cells=chunk,
        stage_two_chunk_cells=chunk,
    )
    np.testing.assert_allclose(two, two_chunked, rtol=0, atol=1e-15)


@PROFILE
@given(task_rows)
def test_aggregate_round_trip(rows: list[list[float]]) -> None:
    """aggregate_trials(records of rows).scores() returns the rows."""
    records = [
        {"task_id": i, "condition": "c", "attempt": j, "reward": r}
        for i, row in enumerate(rows)
        for j, r in enumerate(row)
    ]
    table = cs.aggregate_trials(records).scores("c")
    assert [a.tolist() for a in table.attempts] == rows
