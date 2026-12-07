"""One-call analysis of trial records: what a paper reports for a few conditions.

``evaluation_report`` runs the default analysis plan on raw trial records:

1. ``aggregate_trials`` groups the records by condition and task and applies
   the chosen policy to unusable trials (flagged invalid, without a reward, or
   planned but absent); the counts are kept.
2. For every condition: the mean of task means, its task-clustered standard
   error, the Student-t interval and the Wilson interval with an effective
   sample size, and the variance components.
3. For every requested pair (first, second) of conditions run on the same
   tasks: the paired t procedure on per-task differences of task means, the
   sign-flip test, the McNemar mid-p test and Agresti-Min interval when every
   task has one binary attempt, the variance components of the difference, and
   p-values adjusted over the family of requested pairs.

The result is a frozen ``EvaluationReport`` that serialises to JSON
(``to_dict``, ``to_json``).  Intervals are *not* adjusted for multiplicity;
p-values are, over exactly the pairs passed (declare that family before seeing
the data).
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np

from cascadebench.stats._validation import check_choice, check_confidence
from cascadebench.stats.comparisons import paired_comparison
from cascadebench.stats.data import (
    UNPAIRED_POLICIES,
    ConditionCounts,
    InvalidPolicy,
    UnpairedPolicy,
    aggregate_trials,
)
from cascadebench.stats.means import condition_mean
from cascadebench.stats.multiplicity import benjamini_hochberg, holm
from cascadebench.stats.variance import paired_variance_components, variance_components

__all__ = [
    "ConditionEstimate",
    "EvaluationReport",
    "PairComparison",
    "evaluation_report",
]

Adjustment = Literal["holm", "bh", "by"]

_ADJUSTMENTS: Final = ("holm", "bh", "by")
_MIN_VALIDATED_TASKS: Final = 20

#: Prefix of the notes that qualify a headline number (also listed in ``EvaluationReport.warnings``).
WARNING_PREFIX: Final = "WARNING: "
#: Fractional rewards: a condition mean closer than this to 0 or 1 ...
BOUNDARY_MARGIN: Final = 0.2
#: ... with fewer tasks than this gets a warning that its t interval is approximate
#: (simulated coverage 0.89 to 0.94 at N = 30 to 100 there; eval_statistics.md 5.5 and
#: docs/reviews/stats_validation_review.md, finding S2).  An interval reaching outside
#: [0, 1] is warned about at any N.
BOUNDARY_SMALL_N: Final = 50

ESTIMAND: Final = (
    "E1/E2 of docs/research/eval_statistics.md: for each condition the population mean reward "
    "(mean over the task population of a task's expected reward; each task weighted 1/N, "
    "attempts averaged within the task first); for each pair the population paired difference "
    "first minus second over the paired tasks. Tasks are the independent units."
)


@dataclass(frozen=True)
class ConditionEstimate:
    """Mean reward of one condition, with task-level uncertainty and trial counts.

    ``lo``/``hi`` is the primary interval named by ``interval_method``: the
    Wilson interval with effective sample size (``"wilson-effective"``) for
    binary rewards, the Student-t interval (``"t"``) otherwise.  Both intervals
    are also given.  Variance components are NaN when not estimable (one task,
    or no task with two attempts).
    """

    condition: Hashable
    counts: ConditionCounts
    n_tasks: int
    n_attempts: int
    min_attempts: int
    max_attempts: int
    binary: bool
    mean: float
    se: float
    df: int
    interval_method: str
    lo: float
    hi: float
    t_lo: float
    t_hi: float
    wilson_lo: float
    wilson_hi: float
    n_eff: float
    degenerate: bool
    var_between_raw: float
    var_within: float
    icc: float


@dataclass(frozen=True)
class PairComparison:
    """Paired comparison of two conditions on the same tasks (first minus second).

    ``diff``, ``se``, ``lo``, ``hi``, ``df``, ``t`` and ``p`` are the paired t
    procedure on per-task differences of task means (the primary analysis);
    ``p_adjusted`` is ``p`` adjusted over the report's family of pairs (NaN
    when ``p`` is undefined).  ``sign_flip_p`` is the randomization test
    (``sign_flip_exact`` tells whether it was enumerated).  The McNemar mid-p
    value is given only when every paired task has one binary attempt under
    both conditions; so is the Agresti-Min interval, which is also given for a
    degenerate comparison of binary rewards with more attempts, computed from
    each task's first analysed attempt (``agresti_min_source`` says which).
    ``dropped_tasks`` lists tasks left out because they were not paired.

    ``degenerate`` with ``degenerate_reason``: fewer than two paired tasks (no
    interval and no p-value of any test), or every per-task difference equal
    (the t interval has zero width: the Agresti-Min fallback above for binary
    rewards; ``lo``/``hi`` NaN for fractional rewards, for which
    eval_statistics.md specifies no fallback).
    """

    first: Hashable
    second: Hashable
    n_tasks: int
    dropped_tasks: tuple[Hashable, ...]
    mean_first: float
    mean_second: float
    diff: float
    se: float
    lo: float
    hi: float
    df: int
    t: float
    p: float
    p_adjusted: float
    degenerate: bool
    sign_flip_p: float
    sign_flip_exact: bool
    corr_task_means: float
    omega2_raw: float
    var_within_first: float
    var_within_second: float
    single_attempt_binary: bool
    mcnemar_midp_p: float | None
    agresti_min_lo: float | None
    agresti_min_hi: float | None
    agresti_min_source: str | None
    degenerate_reason: str | None


def _label(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, np.generic):
        return _jsonable(value.item())
    return str(value)


def _jsonable(value: Any) -> Any:
    """Convert a result to JSON-compatible data: NaN and infinities become None."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out = {
            item.name: _jsonable(getattr(value, item.name)) for item in dataclasses.fields(value)
        }
        if isinstance(value, ConditionCounts):
            out["n_unusable"] = value.n_unusable
        return out
    if isinstance(value, Mapping):
        return {str(_label(key)): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(item) for item in value.tolist()]
    return _label(value)


@dataclass(frozen=True)
class EvaluationReport:
    """Everything ``evaluation_report`` computed, in a form that serialises to JSON.

    Attributes
    ----------
    estimand:
        The estimands, in words.
    confidence:
        Confidence level of every interval (intervals are unadjusted).
    invalid_policy, unpaired_policy:
        The policies applied to unusable trials and to unpaired tasks.
    adjustment:
        Multiplicity adjustment of the pair p-values: ``"holm"`` (family-wise
        error rate), ``"bh"`` (false discovery rate, Benjamini-Hochberg) or
        ``"by"`` (false discovery rate under arbitrary dependence).
    family_size:
        Number of pairs in the adjusted family.
    conditions, comparisons:
        One entry per condition and per requested pair.
    notes:
        Warnings a reader of the numbers needs (small N, degenerate results,
        dropped tasks, unusable trials, Monte Carlo p-values).  The ones that
        qualify a headline number start with ``WARNING:`` and come first; they
        are also listed as ``warnings`` (a property, and a key of ``to_dict``):
        conditions that cover different task sets without a plan, and
        fractional-reward intervals near the boundary at small N.
    """

    estimand: str
    confidence: float
    invalid_policy: str | None
    unpaired_policy: str
    adjustment: str
    family_size: int
    conditions: tuple[ConditionEstimate, ...]
    comparisons: tuple[PairComparison, ...]
    notes: tuple[str, ...]

    def condition(self, name: Hashable) -> ConditionEstimate:
        """The estimate for one condition."""
        for item in self.conditions:
            if item.condition == name:
                return item
        raise KeyError(name)

    def comparison(self, first: Hashable, second: Hashable) -> PairComparison:
        """The comparison of ``first`` with ``second`` (in that order)."""
        for item in self.comparisons:
            if item.first == first and item.second == second:
                return item
        raise KeyError((first, second))

    @property
    def warnings(self) -> tuple[str, ...]:
        """The notes that qualify a headline number (those starting with ``WARNING:``)."""
        return tuple(note for note in self.notes if note.startswith(WARNING_PREFIX))

    def to_dict(self) -> dict[str, Any]:
        """Plain data: labels that are not str, int or bool become strings, NaN becomes None.

        Besides the fields, ``warnings`` repeats the ``WARNING:`` notes.
        """
        out: dict[str, Any] = _jsonable(self)
        out["warnings"] = list(self.warnings)
        return out

    def to_json(self, *, indent: int | None = 2) -> str:
        """The report as strict JSON (no NaN tokens)."""
        return json.dumps(self.to_dict(), indent=indent, allow_nan=False)


def _check_pairs(pairs: Any, conditions: Sequence[Hashable]) -> list[tuple[Hashable, Hashable]]:
    if isinstance(pairs, (str, bytes)) or not isinstance(pairs, Sequence):
        raise TypeError("pairs must be a sequence of (first, second) condition pairs")
    checked: list[tuple[Hashable, Hashable]] = []
    for position, pair in enumerate(pairs):
        if isinstance(pair, (str, bytes)) or not isinstance(pair, Sequence) or len(pair) != 2:
            raise ValueError(f"pairs[{position}] must be a (first, second) pair, got {pair!r}")
        first, second = pair[0], pair[1]
        for name in (first, second):
            if name not in conditions:
                raise ValueError(
                    f"pairs[{position}] names condition {name!r}, which has no trial records; "
                    f"the records have {list(conditions)!r}"
                )
        if first == second:
            raise ValueError(f"pairs[{position}] compares {first!r} with itself")
        key = (first, second)
        if key in checked or (second, first) in checked:
            raise ValueError(f"pairs[{position}] repeats the comparison {first!r} vs {second!r}")
        checked.append(key)
    return checked


def _adjust(pvalues: list[float], adjustment: str) -> list[float]:
    if not pvalues:
        return []
    # An undefined p-value (degenerate comparison) enters the family as 1, which is
    # conservative for the other members; its own adjusted value stays undefined.
    filled = [1.0 if math.isnan(p) else p for p in pvalues]
    if adjustment == "holm":
        adjusted = holm(filled)
    elif adjustment == "bh":
        adjusted = benjamini_hochberg(filled)
    else:
        adjusted = benjamini_hochberg(filled, dependence="arbitrary")
    return [math.nan if math.isnan(p) else float(a) for p, a in zip(pvalues, adjusted, strict=True)]


def evaluation_report(
    records: Any,
    pairs: Sequence[tuple[Hashable, Hashable]] = (),
    *,
    rng: np.random.Generator | None = None,
    invalid_policy: InvalidPolicy | None = None,
    unpaired: UnpairedPolicy = "error",
    expected_attempts: int | Mapping[Hashable, int] | None = None,
    planned_tasks: Sequence[Hashable] | Mapping[Hashable, Sequence[Hashable]] | None = None,
    confidence: float = 0.95,
    adjustment: Adjustment = "holm",
    n_resamples: int = 9999,
    max_exact_n: int = 20,
) -> EvaluationReport:
    """Per-condition estimates and multiplicity-adjusted paired comparisons from trial records.

    Estimands: for each condition the population mean reward ``theta_c =
    E_i[mu_ic]`` (tasks weighted equally, attempts averaged within a task
    first); for each pair the population paired difference ``E_i[mu_i,first -
    mu_i,second]`` over the tasks run under both conditions.

    Parameters
    ----------
    records:
        Trial records as accepted by ``aggregate_trials`` (fields
        ``task_id``, ``condition``, ``attempt``, ``reward`` and optionally
        ``valid``).
    pairs:
        The comparisons, as ``(first, second)`` condition pairs; differences
        are first minus second.  They form the family over which p-values are
        adjusted, so pass exactly the pre-registered family.
    rng:
        A ``numpy.random.Generator``; needed only when a sign-flip test has
        more than ``max_exact_n`` non-zero differences and must use Monte
        Carlo.  Without it such a report raises ``TypeError``.
    invalid_policy:
        ``"exclude"`` or ``"count_as_zero"`` for unusable trials; required when
        there are any (see ``aggregate_trials``).
    unpaired:
        ``"error"`` (default) refuses a pair whose conditions have rewards for
        different tasks; ``"drop"`` analyses the paired tasks and lists the
        others in ``PairComparison.dropped_tasks``.
    expected_attempts:
        Planned attempts per task (int or per-condition mapping), to detect
        attempts that never produced a record.  Every planned ``(task,
        condition, attempt)`` without a record counts as absent, including
        all attempts of a planned task that has no record under a condition;
        the planned tasks are ``planned_tasks``, or every task with a record
        under any condition (see ``aggregate_trials``).
    planned_tasks:
        The planned task set (one sequence, or per condition); needs
        ``expected_attempts``.  Without any plan, conditions that cover
        different task sets get a ``WARNING:`` note: their means are over
        different tasks.
    confidence:
        Confidence level of every interval.
    adjustment:
        ``"holm"`` (default; confirmatory family) , ``"bh"`` or ``"by"``
        (exploratory families).
    n_resamples, max_exact_n:
        Passed to ``sign_flip_pvalue``.

    Assumptions: tasks are independent draws from a task population; attempts
    on a task are exchangeable given the task and condition, and independent
    across conditions; whether a trial is unusable is unrelated to the reward
    it would have earned (under ``"exclude"``).  Per-condition estimates use
    every task of that condition; a comparison uses the paired tasks only.

    Raises
    ------
    InvalidTrialsError, UnpairedTasksError
        When a policy is needed and was not given.
    ValueError, TypeError
        For invalid records or arguments.
    """
    level = check_confidence(confidence)
    check_choice("adjustment", adjustment, _ADJUSTMENTS)
    check_choice("unpaired", unpaired, UNPAIRED_POLICIES)
    table = aggregate_trials(
        records,
        invalid_policy=invalid_policy,
        expected_attempts=expected_attempts,
        planned_tasks=planned_tasks,
    )
    checked_pairs = _check_pairs(pairs, table.conditions)
    notes: list[str] = []
    planned_conditions = [
        name
        for plan in (expected_attempts, planned_tasks)
        if isinstance(plan, Mapping)
        for name in plan
    ]
    unrecorded_conditions = list(
        dict.fromkeys(name for name in planned_conditions if name not in table.conditions)
    )
    if unrecorded_conditions:
        notes.append(
            f"{WARNING_PREFIX}planned condition(s) {unrecorded_conditions!r} have no trial "
            "record and are not in this report"
        )

    estimates: list[ConditionEstimate] = []
    for name in table.conditions:
        counts = table.counts(name)
        scores = table.scores(name)
        summary = condition_mean(scores, confidence=level)
        if scores.n_tasks >= 2:
            components = variance_components(scores)
            var_between_raw, var_within, icc = (
                components.var_between_raw,
                components.var_within,
                components.icc,
            )
        else:
            var_between_raw = var_within = icc = math.nan
        binary = summary.binary
        estimates.append(
            ConditionEstimate(
                condition=name,
                counts=counts,
                n_tasks=summary.n_tasks,
                n_attempts=summary.n_attempts,
                min_attempts=summary.min_attempts,
                max_attempts=summary.max_attempts,
                binary=binary,
                mean=summary.mean,
                se=summary.se,
                df=summary.df,
                interval_method="wilson-effective" if binary else "t",
                lo=summary.wilson_lo if binary else summary.lo,
                hi=summary.wilson_hi if binary else summary.hi,
                t_lo=summary.lo,
                t_hi=summary.hi,
                wilson_lo=summary.wilson_lo,
                wilson_hi=summary.wilson_hi,
                n_eff=summary.n_eff,
                degenerate=summary.degenerate,
                var_between_raw=var_between_raw,
                var_within=var_within,
                icc=icc,
            )
        )
        if counts.n_unusable:
            treatment = "excluded" if table.invalid_policy == "exclude" else "scored as reward 0"
            total = counts.n_records + counts.n_absent
            notes.append(
                f"condition {name!r}: {counts.n_unusable} of {total} trials were unusable "
                f"({counts.n_flagged_invalid} flagged invalid, {counts.n_missing_reward} without "
                f"a reward, {counts.n_absent} absent) and were {treatment}"
            )
        if counts.tasks_without_reward:
            notes.append(
                f"condition {name!r}: {len(counts.tasks_without_reward)} task(s) had every trial "
                "excluded and are left out of its analysis"
            )
        if table.planned_tasks is None:
            recorded = table.attempt_counts(name)
            unrecorded = [task for task in table.task_ids if task not in recorded]
            if unrecorded:
                notes.append(
                    f"{WARNING_PREFIX}conditions cover different task sets: condition {name!r}: "
                    f"{len(unrecorded)} of {len(table.task_ids)} tasks have no trial record under "
                    f"this condition (e.g. {unrecorded[:5]!r}); its estimate covers "
                    f"{summary.n_tasks} tasks, so it is not comparable with the other conditions' "
                    "means. Without a plan these tasks are not counted as absent; pass "
                    "expected_attempts (and planned_tasks for an unpaired design) to count them"
                )
        elif counts.tasks_without_record:
            missing_tasks = counts.tasks_without_record
            treatment = "excluded" if table.invalid_policy == "exclude" else "scored as reward 0"
            notes.append(
                f"condition {name!r}: {len(missing_tasks)} planned task(s) have no trial record "
                f"under this condition (e.g. {list(missing_tasks[:5])!r}); their planned attempts "
                f"are counted as absent and were {treatment}"
            )
        if not binary and summary.n_tasks >= 2 and not summary.degenerate:
            outside = summary.lo < 0.0 or summary.hi > 1.0
            near = min(summary.mean, 1.0 - summary.mean) < BOUNDARY_MARGIN
            if outside or (near and summary.n_tasks < BOUNDARY_SMALL_N):
                reason = (
                    "its t interval reaches outside [0, 1]"
                    if outside
                    else f"its mean is within {BOUNDARY_MARGIN} of a boundary with "
                    f"{summary.n_tasks} < {BOUNDARY_SMALL_N} tasks"
                )
                notes.append(
                    f"{WARNING_PREFIX}condition {name!r}: fractional rewards and {reason}; the "
                    f"primary t interval [{summary.lo:.4f}, {summary.hi:.4f}] is approximate "
                    "here (simulated coverage 0.89 to 0.94 for means near 0.1 or 0.9 at N = 30 "
                    "to 100, eval_statistics.md 5.5) and may under-cover; report the "
                    f"Wilson-effective interval [{summary.wilson_lo:.4f}, {summary.wilson_hi:.4f}] "
                    "alongside, and more tasks if the boundary matters"
                )
        if summary.n_tasks < _MIN_VALIDATED_TASKS:
            notes.append(
                f"condition {name!r} has {summary.n_tasks} tasks; the interval methods were "
                f"validated by simulation only from {_MIN_VALIDATED_TASKS} tasks"
            )
        if summary.degenerate:
            notes.append(
                f"condition {name!r}: the task means do not vary (or there is one task); its "
                "standard error carries no information about between-task variation"
            )
        if summary.min_attempts != summary.max_attempts:
            notes.append(
                f"condition {name!r}: tasks have {summary.min_attempts} to {summary.max_attempts} "
                "analysed attempts; each task still has weight 1/N"
            )

    raw: list[dict[str, Any]] = []
    for first, second in checked_pairs:
        paired = table.paired(first, second, unpaired=unpaired)
        result = paired_comparison(
            paired,
            rng=rng,
            confidence=level,
            n_resamples=n_resamples,
            max_exact_n=max_exact_n,
        )
        if paired.n_tasks >= 2:
            components = paired_variance_components(paired)
            omega2_raw = components.omega2_raw
            within_first = components.var_within_first
            within_second = components.var_within_second
        else:
            omega2_raw = within_first = within_second = math.nan
        difference = result.difference
        interval = result.binary_difference
        source = "single attempt per task" if interval is not None else None
        if interval is None and result.first_attempt_difference is not None:
            interval = result.first_attempt_difference
            source = "first analysed attempt of each task (degenerate fallback, section 2.4)"
        lo, hi = difference.lo, difference.hi
        sign_flip_p = result.sign_flip.p
        midp = None if result.mcnemar_midp is None else result.mcnemar_midp.p
        reason: str | None = None
        if paired.n_tasks < 2:
            # S3: nothing can be inferred from one task; report no interval or p-value at all.
            reason = (
                f"{paired.n_tasks} paired task: no interval or test is defined (needs at least 2)"
            )
            sign_flip_p, midp, interval, source = math.nan, None, None, None
        elif difference.degenerate:
            reason = "every per-task difference is the same, so the t interval has zero width"
            if interval is not None:
                reason += f"; use the Agresti-Min interval ({source})"
            else:
                # S4: fractional rewards; eval_statistics.md 2.4 specifies no fallback.
                reason += (
                    "; rewards are fractional and no fallback interval is defined, so none is given"
                )
                lo = hi = math.nan
        raw.append(
            {
                "first": first,
                "second": second,
                "n_tasks": paired.n_tasks,
                "dropped_tasks": paired.dropped_tasks,
                "mean_first": result.mean_first,
                "mean_second": result.mean_second,
                "diff": difference.diff,
                "se": difference.se,
                "lo": lo,
                "hi": hi,
                "df": difference.df,
                "t": difference.t,
                "p": difference.p,
                "degenerate": difference.degenerate,
                "sign_flip_p": sign_flip_p,
                "sign_flip_exact": result.sign_flip.exact,
                "corr_task_means": result.corr_task_means,
                "omega2_raw": omega2_raw,
                "var_within_first": within_first,
                "var_within_second": within_second,
                "single_attempt_binary": result.binary_table is not None,
                "mcnemar_midp_p": midp,
                "agresti_min_lo": None if interval is None else interval.lo,
                "agresti_min_hi": None if interval is None else interval.hi,
                "agresti_min_source": source,
                "degenerate_reason": reason,
            }
        )
        label = f"{first!r} vs {second!r}"
        if paired.dropped_tasks:
            notes.append(
                f"{label}: {len(paired.dropped_tasks)} task(s) were not paired and were dropped; "
                f"the comparison uses {paired.n_tasks} tasks"
            )
        if paired.n_tasks < _MIN_VALIDATED_TASKS:
            notes.append(
                f"{label}: {paired.n_tasks} paired tasks; the paired t procedure was validated by "
                f"simulation only from {_MIN_VALIDATED_TASKS} tasks"
            )
        if paired.n_tasks < 2:
            notes.append(f"{label}: degenerate: {reason}")
        elif difference.degenerate:
            notes.append(
                f"{label}: every per-task difference is the same; the t interval has zero width "
                "and is not informative (see the sign-flip test)"
                + (
                    f"; cite the Agresti-Min interval [{interval.lo:.4f}, {interval.hi:.4f}] "
                    f"(from the {source}) instead"
                    if interval is not None
                    else "; rewards are fractional and no interval is reported (lo, hi: null)"
                )
            )
        if not result.sign_flip.exact:
            notes.append(
                f"{label}: the sign-flip p-value is a Monte Carlo estimate from "
                f"{result.sign_flip.n_resamples} random sign vectors"
            )
        rate_first = table.counts(first)
        rate_second = table.counts(second)
        share_first = rate_first.n_unusable / (rate_first.n_records + rate_first.n_absent)
        share_second = rate_second.n_unusable / (rate_second.n_records + rate_second.n_absent)
        if share_first != share_second:
            notes.append(
                f"{label}: unusable-trial rates differ ({share_first:.1%} vs {share_second:.1%}); "
                "a difference in failure rates is itself a finding and a threat to the comparison"
            )

    adjusted = _adjust([item["p"] for item in raw], adjustment)
    comparisons = tuple(
        PairComparison(p_adjusted=value, **item) for item, value in zip(raw, adjusted, strict=True)
    )
    if comparisons:
        notes.append(
            f"p_adjusted uses {adjustment!r} over the {len(comparisons)} requested pair(s); "
            "intervals are not adjusted for multiplicity"
        )
    # Warnings first, so that a reader of the notes cannot miss them.
    notes = [n for n in notes if n.startswith(WARNING_PREFIX)] + [
        n for n in notes if not n.startswith(WARNING_PREFIX)
    ]
    return EvaluationReport(
        estimand=ESTIMAND,
        confidence=level,
        invalid_policy=table.invalid_policy,
        unpaired_policy=unpaired,
        adjustment=adjustment,
        family_size=len(comparisons),
        conditions=tuple(estimates),
        comparisons=comparisons,
        notes=tuple(notes),
    )
