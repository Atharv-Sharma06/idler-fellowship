"""Review rev2: coverage of the default report's intervals and size of its paired test.

The full study is ``.scratch/rev2/sim_coverage.py`` (5,000 replications per cell,
master seed 20261205; results in docs/reviews/stats_validation_review.md).  The
tests here re-run a few representative cells through ``evaluation_report``
itself, from trial records, so the whole pipeline (aggregation, policies,
interval choice) is covered and not only the estimator functions.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.special import expit

from cascadebench import stats

MASTER_SEED = 20261205


def _records(rewards: dict[str, np.ndarray], missing: np.ndarray | None = None) -> list[dict]:
    out = []
    for condition, matrix in rewards.items():
        n, k = matrix.shape
        for task in range(n):
            for attempt in range(k):
                valid = True if missing is None else not bool(missing[task, attempt])
                out.append(
                    {
                        "task_id": task,
                        "condition": condition,
                        "attempt": attempt,
                        "reward": float(matrix[task, attempt]),
                        "valid": valid,
                    }
                )
    return out


def test_report_numbers_equal_the_estimator_functions() -> None:
    """The report path and the direct estimators agree to the last bit (no hidden step)."""
    rng = np.random.default_rng(MASTER_SEED)
    p = rng.beta(0.6, 0.9, 40)
    a = (rng.random((40, 3)) < p[:, None]).astype(float)
    b = (rng.random((40, 3)) < np.clip(p[:, None] + 0.1, 0, 1)).astype(float)
    report = stats.evaluation_report(
        _records({"A": a, "B": b}), pairs=[("B", "A")], rng=np.random.default_rng(1)
    )
    direct = stats.condition_mean(a)
    est = report.condition("A")
    assert (est.mean, est.se, est.lo, est.hi) == (
        direct.mean,
        direct.se,
        direct.wilson_lo,
        direct.wilson_hi,
    )
    pair = report.comparison("B", "A")
    ref = stats.paired_comparison(b, a, rng=np.random.default_rng(1))
    assert (pair.diff, pair.se, pair.lo, pair.hi, pair.p) == (
        ref.difference.diff,
        ref.difference.se,
        ref.difference.lo,
        ref.difference.hi,
        ref.difference.p,
    )


@pytest.mark.slow
@pytest.mark.parametrize(
    "theta,icc,n,k,missing",
    [
        (0.3, 0.5, 30, 3, 0.0),
        (0.85, 0.2, 50, 5, 0.0),
        (0.3, 0.5, 30, 5, 0.2),  # unbalanced after excluding 20% of attempts as invalid
    ],
)
def test_report_primary_interval_covers_binary_pass_rate(
    theta: float, icc: float, n: int, k: int, missing: float
) -> None:
    reps = 2000
    rng = np.random.default_rng([MASTER_SEED, n, k, int(100 * theta)])
    s = 1.0 / icc - 1.0
    hits = 0
    for _ in range(reps):
        p = rng.beta(theta * s, (1 - theta) * s, n)
        x = (rng.random((n, k)) < p[:, None]).astype(float)
        drop = rng.random((n, k)) < missing
        drop[:, 0] = False
        report = stats.evaluation_report(
            _records({"A": x}, drop), invalid_policy="exclude", rng=np.random.default_rng(0)
        )
        est = report.condition("A")
        assert est.interval_method == "wilson-effective"
        hits += est.lo <= theta <= est.hi
    # 2,000 replications: Monte Carlo SE about 0.005 at 0.95.
    assert hits / reps >= 0.93


@pytest.mark.slow
@pytest.mark.parametrize(
    "beta_a,sv,n,k", [(0.0, 1.0, 30, 3), (-1.5, 1.0, 50, 1), (-3.0, 0.0, 30, 5)]
)
def test_report_paired_test_holds_its_size(beta_a: float, sv: float, n: int, k: int) -> None:
    reps = 2000
    rng = np.random.default_rng([MASTER_SEED, 7, n, k])
    rejections = 0
    for _ in range(reps):
        u = rng.normal(0, 2.0, n)
        pa = expit(beta_a + u + rng.normal(0, sv, n))
        pb = expit(beta_a + u + rng.normal(0, sv, n))
        xa = (rng.random((n, k)) < pa[:, None]).astype(float)
        xb = (rng.random((n, k)) < pb[:, None]).astype(float)
        report = stats.evaluation_report(
            _records({"A": xa, "B": xb}),
            pairs=[("B", "A")],
            rng=rng,
            n_resamples=199,
        )
        p = report.comparison("B", "A").p_adjusted
        rejections += (not math.isnan(p)) and p < 0.05
    # 2,000 replications: Monte Carlo SE about 0.005 at 0.05.
    assert rejections / reps <= 0.065


def test_s2_fractional_rewards_primary_interval_near_the_boundary() -> None:
    """S2, resolved by a warning (the policy keeps the interval method).

    Resolution of S2: this test used to assert coverage >= 0.93 (strict xfail). The
    chosen policy does not change the interval, so it now asserts what was decided:
    the under-coverage is still there (documented), and every report of such data
    carries the boundary WARNING.
    """
    reps = 3000
    rng = np.random.default_rng([MASTER_SEED, 2])
    theta, icc, n, c = 0.9, 0.6, 30, 4.0  # one attempt per task
    s = 1.0 / icc - 1.0
    hits = 0
    warned = 0
    for rep in range(reps):
        p = rng.beta(theta * s, (1 - theta) * s, n)
        x = rng.beta(np.clip(p * c, 1e-3, None), np.clip((1 - p) * c, 1e-3, None))[:, None]
        est = stats.condition_mean(x)
        assert not est.binary  # so the report would use the t interval
        hits += est.lo <= theta <= est.hi
        if rep < 200:  # the report path is slower; 200 replications show the warning
            report = stats.evaluation_report(_records({"A": x}))
            flagged = any("fractional rewards" in w and "'A'" in w for w in report.warnings)
            # The documented rule: mean within BOUNDARY_MARGIN of 0 or 1 below
            # BOUNDARY_SMALL_N tasks, or a t interval reaching outside [0, 1].
            due = (min(est.mean, 1 - est.mean) < 0.2 and n < 50) or est.lo < 0 or est.hi > 1
            assert flagged == due, (est.mean, est.lo, est.hi)
            warned += flagged
    # Observed about 0.89 (5,000 replications in the full study: 0.894): still below nominal.
    assert hits / reps < 0.93
    assert warned >= 190  # nearly every such data set is warned about (194 of 200 here)
