"""Turn profiling evidence into a concurrency level, and bound it by API rate limits.

Everything here is a pure function of its arguments: no I/O, no clock, no
randomness.  The criteria are explicit parameters with documented defaults
(:class:`RecommendationCriteria`) and every decision comes with the reasons
that produced it.

The policy (the project owner's rule)
-------------------------------------
Start at ``baseline_level`` (4) concurrent trials.  Raise to a higher level
only when profiling shows higher throughput without hurting reliability.

:func:`recommend_concurrency` implements it in five steps:

1. **Gates.**  A level is *eligible* only if, summed over all its repeats,
   it had at most ``max_infra_errors`` infrastructure errors (default 0),
   ``max_timeouts`` timeouts (0) and ``max_wrong_rewards`` wrong rewards (0);
   its peak memory use stayed at or below ``vm_memory_bytes -
   memory_headroom_bytes``; swap use grew by at most
   ``max_swap_growth_bytes``; and, if ``max_cpu_p95_percent`` is set, its p95
   CPU stayed at or below it.  A level whose memory or swap was not measured
   is not eligible.
2. **Best.**  Among eligible levels, the best is the one with the highest
   mean throughput (ties go to the smaller level).
3. **Candidate.**  The smallest eligible level whose mean throughput is at
   least ``(1 - throughput_tolerance)`` times the best.
4. **Baseline rule.**  If the baseline was measured and is eligible:
   * candidate at or below the baseline: recommend the baseline;
   * candidate above it: recommend the candidate, but when
     ``require_significant_gain`` is set (default) only if its throughput
     confidence interval lies entirely above the baseline's (lower bound of
     the candidate > upper bound of the baseline).  Otherwise the smallest
     eligible level within tolerance whose interval does lie above the
     baseline's; if none does, stay at the baseline.
5. **Fallbacks.**  Baseline not measured: recommend the candidate.  Baseline
   measured but not eligible: recommend the largest eligible level below the
   baseline and flag it for attention; if there is none, no level is
   recommended.

Rate limits (paid runs)
-----------------------
:func:`rate_limit_concurrency` bounds concurrency by a provider's RPM, ITPM and
OTPM limits given what one running trial consumes per minute.  For the Claude
API (``docs/research/api_costs.md`` section 2.1) ITPM counts uncached input
*including cache writes* but not cache reads; pass the per-trial rate of
``input_tokens + cache_creation_input_tokens``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = [
    "GIB",
    "MIB",
    "LevelEvidence",
    "LevelVerdict",
    "RateLimitBound",
    "Recommendation",
    "RecommendationCriteria",
    "StaticCapacity",
    "combine_bounds",
    "evaluate_level",
    "rate_limit_concurrency",
    "recommend_concurrency",
    "static_capacity",
]

MIB = 1024**2
GIB = 1024**3


@dataclass(frozen=True)
class RecommendationCriteria:
    """Thresholds of the recommendation; see the module docstring for how they are used.

    Attributes:
        vm_memory_bytes: Memory of the Linux VM that runs Docker (``MemTotal``).
        memory_headroom_bytes: Memory that must stay free at the peak (default 8 GiB).
        throughput_tolerance: A level counts as "as good as the best" when its
            mean throughput is at least ``1 - throughput_tolerance`` times the
            best (default 0.10, i.e. within 10 %).
        max_infra_errors, max_timeouts, max_wrong_rewards: Allowed counts per
            level, summed over its repeats (default 0 each).
        max_swap_growth_bytes: Allowed growth of swap use during a run
            (default 64 MiB, to tolerate the kernel's background swapping on a
            machine that is otherwise not under memory pressure).
        max_cpu_p95_percent: Optional cap on p95 VM CPU use (``None``: not applied).
        baseline_level: Where the policy starts (default 4).
        require_significant_gain: Raise above the baseline only when the
            throughput confidence intervals do not overlap (default True).
    """

    vm_memory_bytes: int
    memory_headroom_bytes: int = 8 * GIB
    throughput_tolerance: float = 0.10
    max_infra_errors: int = 0
    max_timeouts: int = 0
    max_wrong_rewards: int = 0
    max_swap_growth_bytes: int = 64 * MIB
    max_cpu_p95_percent: float | None = None
    baseline_level: int = 4
    require_significant_gain: bool = True

    def __post_init__(self) -> None:
        if self.vm_memory_bytes <= 0:
            raise ValueError("vm_memory_bytes must be positive")
        if self.memory_headroom_bytes < 0 or self.max_swap_growth_bytes < 0:
            raise ValueError("memory headroom and swap growth must not be negative")
        if not 0.0 <= self.throughput_tolerance < 1.0:
            raise ValueError("throughput_tolerance must lie in [0, 1)")
        if min(self.max_infra_errors, self.max_timeouts, self.max_wrong_rewards) < 0:
            raise ValueError("error allowances must not be negative")
        if self.baseline_level < 1:
            raise ValueError("baseline_level must be at least 1")

    @property
    def memory_ceiling_bytes(self) -> int:
        """Peak memory use allowed: VM memory minus headroom."""
        return self.vm_memory_bytes - self.memory_headroom_bytes

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LevelEvidence:
    """What profiling measured at one concurrency level (all repeats together).

    ``throughput_*`` are trials per minute; the interval bounds are ``None``
    when there was only one repeat.  Counts are sums over repeats; memory and
    swap figures are the worst repeat.
    """

    level: int
    throughput_mean: float
    throughput_ci_low: float | None = None
    throughput_ci_high: float | None = None
    n_repeats: int = 1
    infra_errors: int = 0
    timeouts: int = 0
    wrong_rewards: int = 0
    peak_memory_bytes: int | None = None
    swap_growth_bytes: int | None = None
    cpu_p95_percent: float | None = None


@dataclass(frozen=True)
class LevelVerdict:
    """Whether one level passed the gates, and why not."""

    level: int
    eligible: bool
    reasons: tuple[str, ...]
    throughput_mean: float
    within_tolerance: bool = False


@dataclass(frozen=True)
class Recommendation:
    """The chosen level (``None`` if no level qualifies) and the reasoning behind it."""

    level: int | None
    rule: str
    explanation: tuple[str, ...]
    best_level: int | None
    best_throughput: float | None
    candidate_level: int | None
    needs_attention: bool
    verdicts: tuple[LevelVerdict, ...]
    criteria: RecommendationCriteria

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["criteria"] = self.criteria.to_dict()
        return data


def evaluate_level(evidence: LevelEvidence, criteria: RecommendationCriteria) -> LevelVerdict:
    """Apply the gates of step 1 to one level."""
    reasons: list[str] = []
    if evidence.infra_errors > criteria.max_infra_errors:
        reasons.append(
            f"{evidence.infra_errors} infrastructure error(s) (allowed {criteria.max_infra_errors})"
        )
    if evidence.timeouts > criteria.max_timeouts:
        reasons.append(f"{evidence.timeouts} timeout(s) (allowed {criteria.max_timeouts})")
    if evidence.wrong_rewards > criteria.max_wrong_rewards:
        reasons.append(
            f"{evidence.wrong_rewards} wrong reward(s) (allowed {criteria.max_wrong_rewards})"
        )
    if evidence.peak_memory_bytes is None:
        reasons.append("peak memory was not measured")
    elif evidence.peak_memory_bytes > criteria.memory_ceiling_bytes:
        reasons.append(
            f"peak memory {evidence.peak_memory_bytes / GIB:.2f} GiB exceeds "
            f"{criteria.memory_ceiling_bytes / GIB:.2f} GiB (VM memory minus headroom)"
        )
    if evidence.swap_growth_bytes is None:
        reasons.append("swap growth was not measured")
    elif evidence.swap_growth_bytes > criteria.max_swap_growth_bytes:
        reasons.append(
            f"swap use grew by {evidence.swap_growth_bytes / MIB:.1f} MiB "
            f"(allowed {criteria.max_swap_growth_bytes / MIB:.1f} MiB)"
        )
    if criteria.max_cpu_p95_percent is not None:
        if evidence.cpu_p95_percent is None:
            reasons.append("p95 CPU was not measured")
        elif evidence.cpu_p95_percent > criteria.max_cpu_p95_percent:
            reasons.append(
                f"p95 CPU {evidence.cpu_p95_percent:.1f}% exceeds {criteria.max_cpu_p95_percent:.1f}%"
            )
    if not math.isfinite(evidence.throughput_mean) or evidence.throughput_mean <= 0:
        reasons.append("no throughput was measured")
    return LevelVerdict(
        level=evidence.level,
        eligible=not reasons,
        reasons=tuple(reasons),
        throughput_mean=evidence.throughput_mean,
    )


def _significantly_above(candidate: LevelEvidence, baseline: LevelEvidence) -> bool:
    if candidate.throughput_ci_low is None or baseline.throughput_ci_high is None:
        return False
    return candidate.throughput_ci_low > baseline.throughput_ci_high


def recommend_concurrency(
    evidence: Iterable[LevelEvidence], criteria: RecommendationCriteria
) -> Recommendation:
    """Choose a concurrency level; see the module docstring for the exact rule."""
    levels = sorted(evidence, key=lambda e: e.level)
    if len({e.level for e in levels}) != len(levels):
        raise ValueError("each level may appear only once")
    by_level = {e.level: e for e in levels}
    verdicts = [evaluate_level(e, criteria) for e in levels]
    eligible = [v for v in verdicts if v.eligible]

    def result(
        level: int | None,
        rule: str,
        explanation: list[str],
        best: LevelVerdict | None,
        candidate: int | None,
        attention: bool,
        within: set[int],
    ) -> Recommendation:
        final = tuple(
            LevelVerdict(v.level, v.eligible, v.reasons, v.throughput_mean, v.level in within)
            for v in verdicts
        )
        return Recommendation(
            level=level,
            rule=rule,
            explanation=tuple(explanation),
            best_level=best.level if best else None,
            best_throughput=best.throughput_mean if best else None,
            candidate_level=candidate,
            needs_attention=attention,
            verdicts=final,
            criteria=criteria,
        )

    if not eligible:
        return result(
            None,
            "none-eligible",
            ["No measured level passed the reliability and resource gates."],
            None,
            None,
            True,
            set(),
        )
    best = max(eligible, key=lambda v: (v.throughput_mean, -v.level))
    floor = (1.0 - criteria.throughput_tolerance) * best.throughput_mean
    within = sorted(v.level for v in eligible if v.throughput_mean >= floor)
    candidate = within[0]
    notes = [
        f"Best eligible level: {best.level} at {best.throughput_mean:.2f} trials/min.",
        f"Levels within {criteria.throughput_tolerance:.0%} of it: {within}; smallest: {candidate}.",
    ]
    baseline = criteria.baseline_level
    base_verdict = next((v for v in verdicts if v.level == baseline), None)

    if base_verdict is None:
        notes.append(f"Baseline level {baseline} was not measured; using the candidate.")
        return result(candidate, "no-baseline", notes, best, candidate, False, set(within))

    if not base_verdict.eligible:
        below = [v.level for v in eligible if v.level < baseline]
        notes.append(
            f"Baseline level {baseline} failed the gates: {'; '.join(base_verdict.reasons)}."
        )
        if below:
            notes.append(f"Falling back to the largest eligible level below it: {max(below)}.")
            return result(max(below), "below-baseline", notes, best, candidate, True, set(within))
        notes.append("No eligible level below the baseline.")
        return result(None, "baseline-ineligible", notes, best, candidate, True, set(within))

    if candidate <= baseline:
        notes.append(
            f"No level above the baseline is needed to come within tolerance of the best; "
            f"staying at the baseline {baseline}."
        )
        return result(baseline, "baseline", notes, best, candidate, False, set(within))

    if not criteria.require_significant_gain:
        notes.append(f"Raising from the baseline {baseline} to {candidate}.")
        return result(candidate, "raised", notes, best, candidate, False, set(within))

    base_evidence = by_level[baseline]
    for level in within:
        if level > baseline and _significantly_above(by_level[level], base_evidence):
            notes.append(
                f"Level {level}'s throughput interval "
                f"[{by_level[level].throughput_ci_low:.2f}, {by_level[level].throughput_ci_high:.2f}] "
                f"lies above the baseline's "
                f"[{base_evidence.throughput_ci_low:.2f}, {base_evidence.throughput_ci_high:.2f}]; raising to {level}."
            )
            return result(level, "raised", notes, best, candidate, False, set(within))
    if base_evidence.throughput_ci_high is None:
        notes.append(
            "The baseline has no confidence interval (fewer than two repeats), so a gain cannot "
            f"be shown; staying at the baseline {baseline}."
        )
        return result(
            baseline, "baseline-insufficient-evidence", notes, best, candidate, True, set(within)
        )
    notes.append(
        f"No level within tolerance has a throughput interval entirely above the baseline's; "
        f"staying at the baseline {baseline}."
    )
    return result(
        baseline, "baseline-no-significant-gain", notes, best, candidate, False, set(within)
    )


# --------------------------------------------------------------------------- static capacity


@dataclass(frozen=True)
class StaticCapacity:
    """Concurrency allowed by declared per-trial limits alone (no profiling)."""

    by_memory: int
    by_cpu: int | None

    @property
    def level(self) -> int:
        return self.by_memory if self.by_cpu is None else min(self.by_memory, self.by_cpu)


def static_capacity(
    *,
    memory_mb_per_trial: int,
    vm_memory_bytes: int,
    memory_headroom_bytes: int = 8 * GIB,
    cpus_per_trial: float | None = None,
    vm_cpus: int | None = None,
) -> StaticCapacity:
    """``floor((VM memory - headroom) / per-trial memory limit)`` and ``floor(VM CPUs / CPUs per trial)``.

    Every trial may use its full declared memory at once (the limits are hard
    caps, not reservations), so the memory bound holds even for tasks the
    profiler has never seen.  The CPU bound is about oversubscription only.
    """
    if memory_mb_per_trial <= 0 or vm_memory_bytes <= 0:
        raise ValueError("memory figures must be positive")
    usable = vm_memory_bytes - memory_headroom_bytes
    by_memory = max(usable // (memory_mb_per_trial * MIB), 0)
    by_cpu = None
    if cpus_per_trial is not None and vm_cpus is not None:
        if cpus_per_trial <= 0:
            raise ValueError("cpus_per_trial must be positive")
        by_cpu = math.floor(vm_cpus / cpus_per_trial + 1e-9)
    return StaticCapacity(by_memory=int(by_memory), by_cpu=by_cpu)


# --------------------------------------------------------------------------- rate limits


@dataclass(frozen=True)
class RateLimitBound:
    """Concurrency allowed by provider rate limits.

    Attributes:
        max_concurrency: ``floor`` of the binding limit's allowance.
        binding: ``"rpm"``, ``"itpm"`` or ``"otpm"``: the limit that allows
            the fewest trials (the first in that order on a tie).
        per_limit: The exact (unrounded) number of trials each limit allows;
            ``inf`` when the per-trial rate is zero.
        utilization: Fraction of each limit that was allowed to be used.
    """

    max_concurrency: int
    binding: str
    per_limit: dict[str, float] = field(default_factory=dict)
    utilization: float = 1.0


def rate_limit_concurrency(
    *,
    rpm: float,
    itpm: float,
    otpm: float,
    requests_per_min_per_trial: float,
    uncached_input_tokens_per_min_per_trial: float,
    output_tokens_per_min_per_trial: float,
    utilization: float = 1.0,
) -> RateLimitBound:
    """The largest number of concurrent trials that stays within RPM, ITPM and OTPM.

    For each limit ``L`` with per-trial rate ``r`` the allowance is
    ``utilization * L / r``; the result is the floor of the smallest
    allowance, and ``binding`` names the limit it came from.

    Example (Fable 5.2 at the Start tier, ``docs/research/api_costs.md`` 2.4
    central case): 4,000 RPM, 500,000 ITPM, 100,000 OTPM; per trial 4
    requests, 8,200 uncached input tokens and 2,400 output tokens per minute.
    Allowances 1000, 60.98 and 41.67, so 41 trials, bound by OTPM.

    Raises:
        ValueError: For a non-positive limit, a negative rate, a utilization
            outside (0, 1], or when every per-trial rate is zero (no bound).
    """
    limits = {"rpm": rpm, "itpm": itpm, "otpm": otpm}
    rates = {
        "rpm": requests_per_min_per_trial,
        "itpm": uncached_input_tokens_per_min_per_trial,
        "otpm": output_tokens_per_min_per_trial,
    }
    for name, value in limits.items():
        if not (isinstance(value, int | float) and math.isfinite(value) and value > 0):
            raise ValueError(f"{name} limit must be a positive number, got {value!r}")
    for name, value in rates.items():
        if not (isinstance(value, int | float) and math.isfinite(value) and value >= 0):
            raise ValueError(f"per-trial {name} rate must be a non-negative number, got {value!r}")
    if not (0.0 < utilization <= 1.0):
        raise ValueError("utilization must lie in (0, 1]")
    if all(rate == 0 for rate in rates.values()):
        raise ValueError("every per-trial rate is zero: rate limits impose no bound")
    allowance = {
        name: (utilization * limits[name] / rates[name]) if rates[name] > 0 else math.inf
        for name in ("rpm", "itpm", "otpm")
    }
    binding = min(allowance, key=lambda name: allowance[name])
    # The epsilon keeps 41.999999999 (floating-point error) from becoming 41.
    bound = math.floor(allowance[binding] + 1e-9)
    return RateLimitBound(
        max_concurrency=int(bound), binding=binding, per_limit=allowance, utilization=utilization
    )


def combine_bounds(*levels: int | None) -> int | None:
    """The smallest of the given bounds, ignoring ``None``; ``None`` if all are ``None``."""
    present: Sequence[int] = [level for level in levels if level is not None]
    return min(present) if present else None
