"""Recommendation rule, static capacity and rate-limit bound, with hand-computed answers."""

from __future__ import annotations

import math

import pytest

from cascadebench.profiling.recommend import (
    GIB,
    MIB,
    LevelEvidence,
    RecommendationCriteria,
    combine_bounds,
    evaluate_level,
    rate_limit_concurrency,
    recommend_concurrency,
    static_capacity,
)

CRITERIA = RecommendationCriteria(
    vm_memory_bytes=32 * GIB
)  # ceiling 24 GiB, tolerance 10 %, baseline 4


def level(
    n: int, mean: float, low: float | None = None, high: float | None = None, **kwargs
) -> LevelEvidence:
    defaults = {
        "peak_memory_bytes": 10 * GIB,
        "swap_growth_bytes": 0,
        "cpu_p95_percent": 50.0,
        "n_repeats": 3,
    }
    defaults.update(kwargs)
    return LevelEvidence(
        level=n, throughput_mean=mean, throughput_ci_low=low, throughput_ci_high=high, **defaults
    )


SCALING = [
    level(1, 5.0, 4.8, 5.2),
    level(2, 9.5, 9.2, 9.8),
    level(4, 17.0, 16.5, 17.5),
    level(6, 22.0, 21.0, 23.0),
    level(8, 26.0, 25.0, 27.0),
    level(12, 27.0, 26.0, 28.0),
]


def test_raises_to_smallest_level_within_tolerance_of_best() -> None:
    # best 12 at 27.0; floor 0.9 * 27 = 24.3; within: 8 (26.0) and 12; 8's CI [25, 27] > 4's 17.5
    rec = recommend_concurrency(SCALING, CRITERIA)
    assert (rec.level, rec.rule, rec.best_level, rec.candidate_level) == (8, "raised", 12, 8)
    assert rec.best_throughput == 27.0
    assert not rec.needs_attention
    within = {v.level for v in rec.verdicts if v.within_tolerance}
    assert within == {8, 12}
    assert all(v.eligible for v in rec.verdicts)


def test_stays_at_baseline_when_higher_levels_gain_little() -> None:
    flat = [
        level(2, 9.5, 9.2, 9.8),
        level(4, 17.0, 16.0, 18.0),
        level(6, 17.5, 16.5, 18.5),
        level(8, 17.8, 17.0, 18.6),
        level(12, 16.0, 15.0, 17.0),
    ]
    # best 8 at 17.8; floor 16.02; within: 4, 6, 8; smallest 4 = baseline
    rec = recommend_concurrency(flat, CRITERIA)
    assert (rec.level, rec.rule, rec.candidate_level) == (4, "baseline", 4)


def test_baseline_kept_even_if_a_smaller_level_is_within_tolerance() -> None:
    saturated = [level(2, 10.0, 9.8, 10.2), level(4, 10.2, 10.0, 10.4), level(8, 10.1, 9.9, 10.3)]
    rec = recommend_concurrency(saturated, CRITERIA)
    assert (rec.level, rec.rule, rec.candidate_level) == (4, "baseline", 2)


def test_gates_exclude_unreliable_or_memory_hungry_levels() -> None:
    evidence = [
        level(1, 5.0, 4.8, 5.2),
        level(2, 9.5, 9.2, 9.8),
        level(4, 17.0, 16.5, 17.5),
        level(6, 22.0, 21.0, 23.0, swap_growth_bytes=100 * MIB),
        level(8, 26.0, 25.0, 27.0, infra_errors=1),
        level(12, 27.0, 26.0, 28.0, peak_memory_bytes=25 * GIB),
    ]
    rec = recommend_concurrency(evidence, CRITERIA)
    assert (rec.level, rec.rule, rec.best_level) == (4, "baseline", 4)
    reasons = {v.level: v.reasons for v in rec.verdicts}
    assert reasons[6] == ("swap use grew by 100.0 MiB (allowed 64.0 MiB)",)
    assert reasons[8] == ("1 infrastructure error(s) (allowed 0)",)
    assert reasons[12] == ("peak memory 25.00 GiB exceeds 24.00 GiB (VM memory minus headroom)",)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("timeouts", 2, "2 timeout(s) (allowed 0)"),
        ("wrong_rewards", 1, "1 wrong reward(s) (allowed 0)"),
        ("peak_memory_bytes", None, "peak memory was not measured"),
        ("swap_growth_bytes", None, "swap growth was not measured"),
    ],
)
def test_each_gate(field: str, value: object, reason: str) -> None:
    verdict = evaluate_level(level(4, 17.0, **{field: value}), CRITERIA)
    assert not verdict.eligible
    assert verdict.reasons == (reason,)


def test_memory_exactly_at_ceiling_passes() -> None:
    assert evaluate_level(level(4, 17.0, peak_memory_bytes=24 * GIB), CRITERIA).eligible
    assert not evaluate_level(level(4, 17.0, peak_memory_bytes=24 * GIB + 1), CRITERIA).eligible


def test_optional_cpu_gate() -> None:
    criteria = RecommendationCriteria(vm_memory_bytes=32 * GIB, max_cpu_p95_percent=80.0)
    assert evaluate_level(level(4, 17.0, cpu_p95_percent=80.0), criteria).eligible
    verdict = evaluate_level(level(4, 17.0, cpu_p95_percent=80.5), criteria)
    assert verdict.reasons == ("p95 CPU 80.5% exceeds 80.0%",)
    # without the cap, CPU does not matter
    assert evaluate_level(level(4, 17.0, cpu_p95_percent=100.0), CRITERIA).eligible


def test_tolerance_boundary_is_inclusive() -> None:
    criteria = RecommendationCriteria(
        vm_memory_bytes=32 * GIB, throughput_tolerance=0.25, baseline_level=2
    )
    # best 20; floor 0.75 * 20 = 15.0 exactly; level 4 at 15.0 is within, level 2 at 14.99 is not
    evidence = [level(2, 14.99, 14.0, 15.0), level(4, 15.0, 14.9, 15.1), level(8, 20.0, 19.0, 21.0)]
    rec = recommend_concurrency(evidence, criteria)
    assert rec.candidate_level == 4
    # 4's interval [14.9, 15.1] overlaps 2's [14.0, 15.0]; 8's [19, 21] does not
    assert (rec.level, rec.rule) == (8, "raised")


def test_walks_up_to_first_significant_level() -> None:
    evidence = [
        level(4, 17.0, 16.5, 17.5),
        level(6, 19.5, 17.0, 22.0),  # best, but its interval overlaps the baseline's
        level(8, 19.0, 18.0, 20.0),  # within 10 % (floor 17.55) and clearly above the baseline
    ]
    rec = recommend_concurrency(evidence, CRITERIA)
    assert (rec.level, rec.rule, rec.candidate_level) == (8, "raised", 6)


def test_no_significant_gain_keeps_baseline() -> None:
    evidence = [level(4, 17.0, 16.5, 17.5), level(6, 19.5, 17.0, 22.0), level(8, 19.0, 17.4, 20.6)]
    rec = recommend_concurrency(evidence, CRITERIA)
    assert (rec.level, rec.rule) == (4, "baseline-no-significant-gain")
    relaxed = RecommendationCriteria(vm_memory_bytes=32 * GIB, require_significant_gain=False)
    assert recommend_concurrency(evidence, relaxed).level == 6


def test_single_repeat_cannot_justify_a_raise() -> None:
    evidence = [level(4, 17.0, n_repeats=1), level(8, 26.0, n_repeats=1)]
    rec = recommend_concurrency(evidence, CRITERIA)
    assert (rec.level, rec.rule, rec.needs_attention) == (4, "baseline-insufficient-evidence", True)


def test_ineligible_baseline_falls_back_below_it() -> None:
    evidence = [level(1, 5.0), level(2, 9.5), level(4, 17.0, wrong_rewards=1), level(8, 26.0)]
    rec = recommend_concurrency(evidence, CRITERIA)
    assert (rec.level, rec.rule, rec.needs_attention) == (2, "below-baseline", True)


def test_ineligible_baseline_without_lower_level() -> None:
    rec = recommend_concurrency([level(4, 17.0, infra_errors=3), level(8, 26.0)], CRITERIA)
    assert (rec.level, rec.rule) == (None, "baseline-ineligible")


def test_unmeasured_baseline_uses_candidate() -> None:
    rec = recommend_concurrency([level(1, 5.0), level(2, 9.5), level(8, 26.0)], CRITERIA)
    assert (rec.level, rec.rule) == (8, "no-baseline")


def test_nothing_eligible() -> None:
    rec = recommend_concurrency([level(4, 17.0, infra_errors=1)], CRITERIA)
    assert (rec.level, rec.rule, rec.best_level, rec.needs_attention) == (
        None,
        "none-eligible",
        None,
        True,
    )


def test_duplicate_levels_rejected() -> None:
    with pytest.raises(ValueError, match="only once"):
        recommend_concurrency([level(4, 1.0), level(4, 2.0)], CRITERIA)


def test_recommendation_serialises() -> None:
    data = recommend_concurrency(SCALING, CRITERIA).to_dict()
    assert data["level"] == 8
    assert data["criteria"]["memory_headroom_bytes"] == 8 * GIB
    assert len(data["verdicts"]) == 6


@pytest.mark.parametrize(
    "kwargs",
    [
        {"vm_memory_bytes": 0},
        {"vm_memory_bytes": GIB, "throughput_tolerance": 1.0},
        {"vm_memory_bytes": GIB, "max_infra_errors": -1},
        {"vm_memory_bytes": GIB, "baseline_level": 0},
        {"vm_memory_bytes": GIB, "memory_headroom_bytes": -1},
    ],
)
def test_criteria_validation(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        RecommendationCriteria(**kwargs)


# --------------------------------------------------------------------------- static capacity


def test_static_capacity_matches_hardware_report() -> None:
    # docs/HARDWARE.md: floor((31.07 GiB - 8 GiB) / 4 GiB) = 5; CPUs 24 / 2 = 12
    capacity = static_capacity(
        memory_mb_per_trial=4096, vm_memory_bytes=33_363_726_336, cpus_per_trial=2.0, vm_cpus=24
    )
    assert (capacity.by_memory, capacity.by_cpu, capacity.level) == (5, 12, 5)


def test_static_capacity_without_cpu_and_with_too_little_memory() -> None:
    assert static_capacity(memory_mb_per_trial=1024, vm_memory_bytes=10 * GIB).level == 2
    assert static_capacity(memory_mb_per_trial=1024, vm_memory_bytes=4 * GIB).by_memory == 0


def test_combine_bounds() -> None:
    assert combine_bounds(8, None, 5, 41) == 5
    assert combine_bounds(None, None) is None


# --------------------------------------------------------------------------- rate limits


def test_rate_limit_fable_start_central_case() -> None:
    # docs/research/api_costs.md 2.2 and 2.4: 4,000 RPM, 500,000 ITPM, 100,000 OTPM;
    # per trial 4 requests, 4 * 2,050 = 8,200 input and 4 * 600 = 2,400 output tokens per minute.
    bound = rate_limit_concurrency(
        rpm=4000,
        itpm=500_000,
        otpm=100_000,
        requests_per_min_per_trial=4,
        uncached_input_tokens_per_min_per_trial=8200,
        output_tokens_per_min_per_trial=2400,
    )
    # allowances: 4000 / 4 = 1000; 500000 / 8200 = 60.98; 100000 / 2400 = 41.67
    assert bound.per_limit["rpm"] == 1000.0
    assert bound.per_limit["itpm"] == pytest.approx(60.9756, abs=1e-4)
    assert bound.per_limit["otpm"] == pytest.approx(41.6667, abs=1e-4)
    assert (bound.max_concurrency, bound.binding) == (41, "otpm")


def test_rate_limit_with_utilization() -> None:
    bound = rate_limit_concurrency(
        rpm=4000,
        itpm=500_000,
        otpm=100_000,
        requests_per_min_per_trial=4,
        uncached_input_tokens_per_min_per_trial=8200,
        output_tokens_per_min_per_trial=2400,
        utilization=0.8,
    )
    # 0.8 * 100000 / 2400 = 33.33
    assert (bound.max_concurrency, bound.binding, bound.utilization) == (33, "otpm", 0.8)


def test_rate_limit_opus_start_heavy_case() -> None:
    # 6 requests of 4,050 input and 1,000 output tokens per minute: 24,300 in, 6,000 out
    bound = rate_limit_concurrency(
        rpm=4000,
        itpm=2_000_000,
        otpm=400_000,
        requests_per_min_per_trial=6,
        uncached_input_tokens_per_min_per_trial=24_300,
        output_tokens_per_min_per_trial=6000,
    )
    # 666.67, 82.30, 66.67 -> 66 by OTPM
    assert (bound.max_concurrency, bound.binding) == (66, "otpm")


def test_rate_limit_itpm_binding() -> None:
    bound = rate_limit_concurrency(
        rpm=50,
        itpm=30_000,
        otpm=8000,
        requests_per_min_per_trial=2,
        uncached_input_tokens_per_min_per_trial=10_000,
        output_tokens_per_min_per_trial=1000,
    )
    # 25, 3, 8 -> 3 by ITPM
    assert (bound.max_concurrency, bound.binding) == (3, "itpm")


def test_rate_limit_rpm_binding_and_zero_rate() -> None:
    bound = rate_limit_concurrency(
        rpm=50,
        itpm=1_000_000,
        otpm=1_000_000,
        requests_per_min_per_trial=10,
        uncached_input_tokens_per_min_per_trial=100,
        output_tokens_per_min_per_trial=0,
    )
    # 5, 10000, unbounded -> 5 by RPM
    assert (bound.max_concurrency, bound.binding) == (5, "rpm")
    assert math.isinf(bound.per_limit["otpm"])


def test_rate_limit_floor_is_robust_to_rounding() -> None:
    # 0.7 * 300 / 7 is 30 in exact arithmetic but not in binary floating point
    bound = rate_limit_concurrency(
        rpm=300,
        itpm=1e9,
        otpm=1e9,
        requests_per_min_per_trial=7,
        uncached_input_tokens_per_min_per_trial=1,
        output_tokens_per_min_per_trial=1,
        utilization=0.7,
    )
    assert bound.max_concurrency == 30


def test_rate_limit_below_one_trial() -> None:
    bound = rate_limit_concurrency(
        rpm=1000,
        itpm=10_000,
        otpm=1_000_000,
        requests_per_min_per_trial=1,
        uncached_input_tokens_per_min_per_trial=20_000,
        output_tokens_per_min_per_trial=1,
    )
    assert (bound.max_concurrency, bound.binding) == (0, "itpm")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rpm": 0},
        {"itpm": -1},
        {"otpm": float("inf")},
        {"requests_per_min_per_trial": -1},
        {"utilization": 0.0},
        {"utilization": 1.5},
        {
            "requests_per_min_per_trial": 0,
            "uncached_input_tokens_per_min_per_trial": 0,
            "output_tokens_per_min_per_trial": 0,
        },
    ],
)
def test_rate_limit_validation(kwargs: dict) -> None:
    arguments = {
        "rpm": 4000,
        "itpm": 500_000,
        "otpm": 100_000,
        "requests_per_min_per_trial": 4,
        "uncached_input_tokens_per_min_per_trial": 8200,
        "output_tokens_per_min_per_trial": 2400,
    }
    arguments.update(kwargs)
    with pytest.raises(ValueError):
        rate_limit_concurrency(**arguments)
