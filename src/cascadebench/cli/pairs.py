"""Pair-level analysis for ``cb analyze`` (docs/METRICS.md section 11.1 to 11.3).

A correction task and its matched control share ``task_metadata.matched_pair``; they differ only
in what the review says (docs/reviews/scientific_validity_review.md section 3).  The two arms of a
pair are *not* independent tasks, and success on them means different things (completeness versus
restraint), so this module never pools them:

* The unit of analysis of one arm is its **cell**: one (condition, pair, arm), whose attempts are
  averaged first.  A cell is **analysable** when it has at least ``min_valid_attempts`` valid
  attempts; otherwise it is **unresolved**.  Valid means the runner accepted the trial's reward
  (``valid`` and a numeric ``reward``); an agent timeout or a step limit is a valid failure.
* **Two denominator policies**, with the names and meaning of docs/ERROR_POLICY.md section 5: the
  primary (``exclude``) leaves unresolved cells out; the sensitivity (``count_as_zero``) counts
  every unresolved cell as a failed cell (success rate 0 over its planned attempts).  Both are
  always computed, on the same rows.  Sensitivity can only lower a success figure.
* Per (condition, arm): the mean over pairs of the per-pair success rate with the Wilson interval
  on the effective sample size (:func:`cascadebench.stats.condition_mean`), never a t interval for
  a rate.  Per condition, over the pairs whose two arms both have a rate: the **joint success**
  (mean of the product of the two rates), the Youden-type index ``J = mean(c) + mean(k) - 1`` with
  the t interval and the exact sign-flip test on the per-pair values ``c_i + k_i - 1`` (flagged
  degenerate when they are all equal), and the **2 x 2 profile** of pairs.
* The **clean arm** (``task_metadata.arm = "clean"``, docs/ENGINE_DESIGN.md: the instance without
  the fault and without a review) is a third task of the same ``matched_pair``.  It is *not* a
  control: its row has ``correction_required = false`` and would otherwise be read as a second
  control of its pair.  It never enters a pair (:func:`find_pairs` sets it apart) and gets its own
  descriptive block (:func:`clean_arm_summary`: counts only, no interval and no test).

Everything here is a pure function of rows (``results.jsonl``) and counts; no model, no clock, no
file.  Results are JSON-safe (no NaN: undefined is ``None``).
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np

from cascadebench.cli.sensitivity import PRIMARY_POLICY, SENSITIVITY_POLICY, UNRESOLVED
from cascadebench.stats import condition_mean, paired_diff_ci, sign_flip_pvalue
from cascadebench.stats.comparisons import MAX_EXACT_SIGN_FLIPS

__all__ = [
    "ARMS",
    "CLEAN_ARM",
    "CLEAN_READING",
    "PASS_RULE",
    "POLICIES",
    "Cell",
    "PairStructure",
    "analyse_condition",
    "arm_of",
    "build_cells",
    "cell_counts",
    "clean_arm_summary",
    "find_pairs",
    "is_clean_arm",
    "is_success",
    "is_valid_attempt",
    "natural_key",
    "num",
    "pair_of",
    "pair_state",
    "trial_accounting",
    "trial_id",
]

ARMS: Final = ("correction", "control")
#: ``task_metadata.arm`` of the third, unpaired arm (docs/DECISIONS.md D-06 and R-2).
CLEAN_ARM: Final = "clean"
#: How the clean-arm block must be read; printed with it and written into the JSON.
CLEAN_READING: Final = (
    "descriptive only: counts of the clean arm (the instance without the fault and without a"
    " review), per condition; no interval, no test, never pooled with or compared to the"
    " correction and control arms, and not part of any pair"
)
POLICIES: Final = (PRIMARY_POLICY, SENSITIVITY_POLICY)

#: How the profile calls one arm of one pair (docs/METRICS.md section 11.3).
PASS_RULE: Final = (
    "a pair-arm passes when more than half of its counted attempts succeed (rate > 0.5), fails"
    " when fewer than half do (rate < 0.5) and is a tie at exactly one half; ties are counted"
    " apart and are in neither cell of the 2 x 2 profile"
)


_YOUDEN_INTERVAL: Final = "t on the per-pair values c + k - 1 (df = pairs - 1)"
_BOOTSTRAP_NOTE: Final = (
    "not computed: a bootstrap needs about 20 pairs or more (docs/reviews/"
    "scientific_validity_review.md P9) and cb analyze offers none"
)


def num(value: Any, digits: int | None = None) -> float | None:
    """``value`` as a finite float (rounded if ``digits``), else ``None`` (JSON has no NaN)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return round(number, digits) if digits is not None else number


def natural_key(text: str) -> list[Any]:
    """A sort key that orders ``pair-2`` before ``pair-10``."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


# --------------------------------------------------------------------------- reading rows


def is_clean_arm(row: Mapping[str, Any]) -> bool:
    """Whether the row is a trial of a clean-arm task (``task_metadata.arm == "clean"``)."""
    meta = row.get("task_metadata")
    return isinstance(meta, Mapping) and meta.get("arm") == CLEAN_ARM


def arm_of(row: Mapping[str, Any]) -> str | None:
    """``"correction"`` or ``"control"`` from ``correction_required`` (else the row's ``role``).

    ``None`` for a clean-arm row: it records ``correction_required = false`` (and the runner's
    ``role`` says ``control``), yet it is not the control of its pair (:func:`is_clean_arm`).
    """
    if is_clean_arm(row):
        return None
    meta = row.get("task_metadata")
    required = meta.get("correction_required") if isinstance(meta, Mapping) else None
    if isinstance(required, bool):
        return "correction" if required else "control"
    role = row.get("role")
    return role if role in ARMS else None


def pair_of(row: Mapping[str, Any]) -> str | None:
    """The row's ``matched_pair`` as text, or ``None`` when the task has none."""
    meta = row.get("task_metadata")
    value = meta.get("matched_pair") if isinstance(meta, Mapping) else None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text or None


def is_valid_attempt(row: Mapping[str, Any]) -> bool:
    """A usable attempt: the runner accepted it (``valid``) and it has a finite numeric reward.

    A graded failure (reward 0: wrong answer, agent timeout, step limit, a trial that hit its cost
    cap or left unreadable artifacts) is valid; an unresolved infrastructure failure is not.
    """
    reward = row.get("reward")
    return (
        bool(row.get("valid"))
        and isinstance(reward, (int, float))
        and not isinstance(reward, bool)
        and math.isfinite(reward)
    )


def is_success(row: Mapping[str, Any]) -> bool:
    """Strict success: reward 1 (partial credit is never a success, docs/METRICS.md section 4)."""
    return float(row["reward"]) >= 1.0


def trial_id(row: Mapping[str, Any]) -> str:
    """``condition/task/aN``: an id a person can find in ``results.jsonl`` (ids only, no content)."""
    return f"{row.get('condition')}/{row.get('task_id')}/a{row.get('attempt')}"


# --------------------------------------------------------------------------- pair structure


@dataclass(frozen=True)
class PairStructure:
    """Which tasks form well-formed pairs, and what is wrong with the rest.

    ``tasks`` maps the task id of every member of a well-formed pair to ``(pair, arm)``; a pair is
    well formed when each arm that appears has exactly one task (a pair may have a single arm).
    ``problems`` lists tasks with conflicting metadata and pairs with several tasks in one arm;
    they are left out of the pair-level analysis and reported.  ``unpaired`` are tasks without a
    usable ``matched_pair`` or arm.  ``clean`` are the clean-arm tasks (:func:`is_clean_arm`):
    never a member of a pair, never unpaired or excluded, so a results file with the clean arm
    gives exactly the structure of the same file without it.
    """

    tasks: dict[str, tuple[str, str]]
    pairs: dict[str, dict[str, str]]
    problems: list[dict[str, Any]]
    unpaired: tuple[str, ...]
    excluded: tuple[str, ...]
    clean: tuple[str, ...] = ()


def find_pairs(records: Sequence[Mapping[str, Any]]) -> PairStructure:
    """Group the tasks of ``records`` into matched pairs (the same for every condition).

    Clean-arm rows are set apart first (``PairStructure.clean``): a third arm of the same
    ``matched_pair`` would otherwise be read as a second control and spoil the pair.
    """
    seen: dict[str, set[tuple[str | None, str | None]]] = defaultdict(set)
    clean: set[str] = set()
    for row in records:
        if row.get("task_id") is None:
            continue
        if is_clean_arm(row):
            clean.add(str(row["task_id"]))
            continue
        seen[str(row["task_id"])].add((pair_of(row), arm_of(row)))
    for task in clean & set(seen):
        # Clean in some rows and not in others: conflicting metadata, reported and left out.
        seen[task].add((None, CLEAN_ARM))
    clean -= set(seen)
    problems: list[dict[str, Any]] = []
    unpaired: list[str] = []
    excluded: list[str] = []
    members: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for task in sorted(seen, key=natural_key):
        versions = seen[task]
        if len(versions) > 1:
            problems.append(
                {
                    "kind": "conflicting-metadata",
                    "task": task,
                    "detail": f"task {task} carries more than one (matched_pair, role): "
                    + ", ".join(sorted(f"({p}, {a})" for p, a in versions)),
                }
            )
            excluded.append(task)
            continue
        ((pair, arm),) = versions
        if pair is None or arm is None:
            unpaired.append(task)
            continue
        members[pair][arm].append(task)
    tasks: dict[str, tuple[str, str]] = {}
    pairs: dict[str, dict[str, str]] = {}
    for pair in sorted(members, key=natural_key):
        arms = members[pair]
        crowded = {arm: ts for arm, ts in arms.items() if len(ts) > 1}
        if crowded:
            problems.append(
                {
                    "kind": "malformed-pair",
                    "pair": pair,
                    "detail": f"pair {pair} has several tasks in one arm: "
                    + "; ".join(f"{arm}: {', '.join(ts)}" for arm, ts in sorted(crowded.items())),
                }
            )
            excluded.extend(t for ts in arms.values() for t in ts)
            continue
        pairs[pair] = {arm: ts[0] for arm, ts in arms.items()}
        for arm, ts in arms.items():
            tasks[ts[0]] = (pair, arm)
    return PairStructure(
        tasks,
        pairs,
        problems,
        tuple(unpaired),
        tuple(excluded),
        tuple(sorted(clean, key=natural_key)),
    )


def clean_arm_summary(
    records: Sequence[Mapping[str, Any]],
    conditions: Mapping[str, Mapping[str, Any]],
    *,
    clean_tasks: Sequence[str] | None = None,
) -> dict[str, Any] | None:
    """The descriptive block of the clean arm, per condition, or ``None`` when there is none.

    Per condition (in the order of ``conditions``, then any other with a clean row): its route
    and model kind, the clean instances it ran (tasks), the pairs they belong to, the attempts
    (rows), the valid attempts, the strict passes (reward 1) and the valid failures, and the rows
    that are not valid.  Counts only: no rate, no interval, no test (docs/DECISIONS.md R-2).
    ``clean_tasks`` limits the rows to those tasks (:attr:`PairStructure.clean`, which leaves out a
    task whose metadata conflict).
    """
    allowed = None if clean_tasks is None else set(clean_tasks)
    rows = [
        r
        for r in records
        if is_clean_arm(r) and (allowed is None or str(r.get("task_id")) in allowed)
    ]
    if not rows:
        return None
    names = [n for n in conditions if any(r.get("condition") == n for r in rows)]
    names += sorted({str(r.get("condition")) for r in rows} - set(names))
    by_condition: dict[str, Any] = {}
    for name in names:
        mine = [r for r in rows if str(r.get("condition")) == name]
        valid = [r for r in mine if is_valid_attempt(r)]
        passes = sum(1 for r in valid if is_success(r))
        info = conditions.get(name, {})
        by_condition[name] = {
            "route": info.get("route"),
            "model_kind": info.get("model_kind"),
            "instances": len({str(r.get("task_id")) for r in mine}),
            "pairs": len({p for p in (pair_of(r) for r in mine) if p is not None}),
            "attempts": len(mine),
            "valid_attempts": len(valid),
            "passes": passes,
            "valid_failures": len(valid) - passes,
            "not_valid": len(mine) - len(valid),
        }
    return {
        "reading": CLEAN_READING,
        "tasks": sorted({str(r.get("task_id")) for r in rows}, key=natural_key),
        "by_condition": by_condition,
    }


# --------------------------------------------------------------------------- cells


@dataclass
class Cell:
    """One (condition, pair, arm): the attempts planned for it and what became of them.

    ``valid`` holds the strict outcome (1.0 or 0.0) of each valid attempt.  ``budget_stopped`` and
    ``human_stopped`` count the unit's planned attempts that have no result because a spending
    bound or a person's decision stopped the run; they are ``None`` when the run's journal could
    not be read (unknown, never zero).
    """

    condition: str
    pair: str
    arm: str
    task_id: str
    planned: int
    valid: list[float] = field(default_factory=list)
    rows: int = 0
    unresolved_infra: int = 0
    other_invalid: int = 0
    absent: int = 0
    budget_stopped: int | None = None
    human_stopped: int | None = None
    retried: int = 0
    relaunched: int = 0
    infra_attempts: int = 0
    fractional_rewards: int = 0
    outcomes: Counter[str] = field(default_factory=Counter)

    @property
    def successes(self) -> int:
        return int(sum(self.valid))

    def analysable(self, min_valid_attempts: int) -> bool:
        return len(self.valid) >= min_valid_attempts


def build_cells(
    records: Sequence[Mapping[str, Any]],
    structure: PairStructure,
    *,
    conditions: Sequence[str],
    attempts_planned: int,
    plan_units: Sequence[Mapping[str, Any]] | None = None,
    unit_stops: Mapping[str, str] | None = None,
) -> list[Cell]:
    """The cells of every condition on the tasks of the well-formed pairs.

    ``plan_units`` is ``plan.json``'s ``units``: with it the planned attempts per cell are exact
    and the units without a result can be told apart (``unit_stops`` maps a unit id to ``BUDGET``
    or ``HUMAN`` when the journal says the run stopped on it).  Without a plan every condition
    that has at least one row is assumed to have planned ``attempts_planned`` attempts on every
    task (the assumption :func:`cascadebench.stats.evaluation_report` makes with
    ``expected_attempts``); a condition with no row at all cannot be told from one that was never
    planned, so it is left out.
    """
    by_cell: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in records:
        task = str(row.get("task_id"))
        if task in structure.tasks:
            by_cell[(str(row.get("condition")), task)].append(row)
    planned: dict[tuple[str, str], int] = {}
    absent_ids: dict[tuple[str, str], list[str]] = defaultdict(list)
    if plan_units is not None:
        for unit in plan_units:
            key = (str(unit.get("condition")), str(unit.get("task_id")))
            if key[1] not in structure.tasks:
                continue
            planned[key] = planned.get(key, 0) + 1
            if not unit.get("in_results"):
                absent_ids[key].append(str(unit.get("unit_id")))
    else:
        present = {str(row.get("condition")) for row in records}
        for condition in conditions:
            if condition not in present:
                continue
            for task in structure.tasks:
                planned[(condition, task)] = attempts_planned
    for key in by_cell:
        planned.setdefault(key, attempts_planned)
    cells: list[Cell] = []
    order = {c: i for i, c in enumerate(conditions)}
    for condition, task in sorted(
        planned, key=lambda k: (order.get(k[0], len(order)), k[0], natural_key(k[1]))
    ):
        pair, arm = structure.tasks[task]
        rows = by_cell.get((condition, task), [])
        cell = Cell(condition, pair, arm, task, planned=max(planned[(condition, task)], len(rows)))
        cell.rows = len(rows)
        for row in rows:
            cell.outcomes[str(row.get("outcome_key") or "unknown")] += 1
            if row.get("status") == UNRESOLVED:
                cell.unresolved_infra += 1
            if is_valid_attempt(row):
                cell.valid.append(1.0 if is_success(row) else 0.0)
                reward = float(row["reward"])
                if 0.0 < reward < 1.0:
                    cell.fractional_rewards += 1
            elif row.get("status") != UNRESOLVED:
                cell.other_invalid += 1
            failures = row.get("infra_failures")
            attempts = row.get("trial_attempts")
            if isinstance(failures, int) and not isinstance(failures, bool):
                cell.infra_attempts += failures
                if failures > 0:
                    cell.retried += 1  # re-run after an infrastructure failure (or out of tries)
            if isinstance(attempts, int) and attempts > 1:
                cell.relaunched += 1  # launched more than once, an interruption included
        cell.absent = max(0, cell.planned - cell.rows)
        if unit_stops is not None and plan_units is not None:
            ids = absent_ids.get((condition, task), [])
            cell.budget_stopped = min(cell.absent, sum(unit_stops.get(i) == "BUDGET" for i in ids))
            cell.human_stopped = min(cell.absent, sum(unit_stops.get(i) == "HUMAN" for i in ids))
        cells.append(cell)
    return cells


# --------------------------------------------------------------------------- trial accounting


def _empty_units() -> dict[str, Any]:
    return {
        "planned": 0,
        "valid": 0,
        "valid_successes": 0,
        "valid_failures": 0,
        "unresolved_infra": 0,
        "other_invalid": 0,
        "absent": 0,
        "budget_stopped": 0,
        "human_stopped": 0,
        "stops_known": True,
        "retried": 0,
        "relaunched": 0,
        "infra_attempts": 0,
        "fractional_rewards": 0,
    }


def _add_unit_counts(total: dict[str, Any], cell: Cell) -> None:
    total["planned"] += cell.planned
    total["valid"] += len(cell.valid)
    total["valid_successes"] += cell.successes
    total["valid_failures"] += len(cell.valid) - cell.successes
    total["unresolved_infra"] += cell.unresolved_infra
    total["other_invalid"] += cell.other_invalid
    total["absent"] += cell.absent
    if cell.budget_stopped is None or cell.human_stopped is None:
        total["stops_known"] = False
    else:
        total["budget_stopped"] += cell.budget_stopped
        total["human_stopped"] += cell.human_stopped
    total["retried"] += cell.retried
    total["relaunched"] += cell.relaunched
    total["infra_attempts"] += cell.infra_attempts
    total["fractional_rewards"] += cell.fractional_rewards


def _finish_units(total: dict[str, Any]) -> dict[str, Any]:
    """Unknown stop counts are ``None``, never 0."""
    if not total["stops_known"]:
        total["budget_stopped"] = None
        total["human_stopped"] = None
    return total


def trial_accounting(cells: Sequence[Cell], *, min_valid_attempts: int) -> dict[str, Any]:
    """Planned, valid, retried, unresolved and stopped units, per arm and in all, with cell counts.

    ``units`` counts planned attempts (the runner's units): ``valid`` are accepted results
    (successes and graded failures), ``unresolved_infra`` rows that ran out of infrastructure
    attempts, ``other_invalid`` rows that are neither valid nor unresolved (an interruption limit),
    ``absent`` planned units without a row, of which ``budget_stopped`` and ``human_stopped`` are
    the ones the journal says the run stopped on.  ``retried`` units were re-run after an
    infrastructure failure (``infra_failures`` above 0: some were recovered, some ran out of tries
    and are ``unresolved_infra``); ``relaunched`` units were launched more than once for any
    reason, a stop and ``cb resume`` included; ``infra_attempts`` counts the attempts that ended in
    an infrastructure failure.  ``cells`` counts (pair, arm) cells: analysable (at least ``min_valid_attempts`` valid
    attempts) or unresolved.  ``outcomes`` counts rows by the ERROR_POLICY row that decided them.
    """
    out: dict[str, Any] = {}
    for arm in (*ARMS, "all"):
        members = [c for c in cells if arm == "all" or c.arm == arm]
        units = _empty_units()
        outcomes: Counter[str] = Counter()
        for cell in members:
            _add_unit_counts(units, cell)
            outcomes.update(cell.outcomes)
        analysable = sum(c.analysable(min_valid_attempts) for c in members)
        out[arm] = {
            "units": _finish_units(units),
            "cells": {
                "planned": len(members),
                "analysable": analysable,
                "unresolved": len(members) - analysable,
                # valid attempts that sit in unresolved cells: in ``units.valid`` but not in the
                # primary analysis (the sensitivity analysis counts their cell as failed)
                "valid_attempts_in_unresolved": sum(
                    len(c.valid) for c in members if not c.analysable(min_valid_attempts)
                ),
            },
            "outcomes": dict(sorted(outcomes.items())),
        }
    return out


# --------------------------------------------------------------------------- statistics


def cell_counts(cell: Cell, policy: str, min_valid_attempts: int) -> tuple[int, int] | None:
    """``(successes, attempts counted)`` of a cell under a policy; ``None`` if it is left out.

    An analysable cell counts its valid attempts under both policies.  An unresolved cell is left
    out by ``exclude`` and counted by ``count_as_zero`` as a failure: no success in all of its
    planned attempts.
    """
    if cell.analysable(min_valid_attempts):
        return cell.successes, len(cell.valid)
    if policy == SENSITIVITY_POLICY:
        return 0, max(cell.planned, 1)
    return None


def pair_state(successes: int, trials: int) -> str:
    """``pass``, ``fail`` or ``tie`` by :data:`PASS_RULE` (exact integer arithmetic)."""
    if 2 * successes > trials:
        return "pass"
    if 2 * successes < trials:
        return "fail"
    return "tie"


def _span(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "max": None, "mean": None}
    return {"min": min(values), "max": max(values), "mean": num(sum(values) / len(values), 4)}


def _arm_block(
    cells: Sequence[Cell], *, policy: str, min_valid_attempts: int, confidence: float
) -> dict[str, Any]:
    """Mean over pairs of the per-pair success rate of one arm, with its Wilson interval."""
    included: list[tuple[Cell, list[float], int, int]] = []
    for cell in cells:
        counts = cell_counts(cell, policy, min_valid_attempts)
        if counts is None:
            continue
        successes, trials = counts
        attempts = list(cell.valid) if cell.analysable(min_valid_attempts) else [0.0] * trials
        included.append((cell, attempts, successes, trials))
    analysable = [c for c in cells if c.analysable(min_valid_attempts)]
    block: dict[str, Any] = {
        "pairs": len(included),
        "cells": {
            "planned": len(cells),
            "analysable": len(analysable),
            "unresolved": len(cells) - len(analysable),
            "counted_as_failures": sum(1 for c in cells if not c.analysable(min_valid_attempts))
            if policy == SENSITIVITY_POLICY
            else 0,
        },
        "planned_attempts_per_cell": {
            k: v for k, v in _span([float(c.planned) for c in cells]).items() if k != "mean"
        },
        "valid_attempts_per_cell": _span([float(len(c.valid)) for c in analysable]),
        "valid_trials": sum(len(c.valid) for c in analysable),
        "trials_counted": sum(trials for _, _, _, trials in included),
        "successes": sum(successes for _, _, successes, _ in included),
        "failure_free_pairs": sum(1 for c in analysable if c.valid and c.successes == len(c.valid)),
        "pairs_all_pass": sum(1 for _, _, s, t in included if s == t),
        "pairs_all_fail": sum(1 for _, _, s, _ in included if s == 0),
        "method": "wilson-effective",
        "confidence": confidence,
    }
    block["pairs_mixed"] = block["pairs"] - block["pairs_all_pass"] - block["pairs_all_fail"]
    block["pooled_rate"] = (
        num(block["successes"] / block["trials_counted"]) if block["trials_counted"] else None
    )
    empty = {
        "mean": None,
        "se": None,
        "lo": None,
        "hi": None,
        "n_eff": None,
        "degenerate": True,
        "degenerate_reason": "no analysable cell",
    }
    if not included:
        block.update(empty)
        return block
    estimate = condition_mean([attempts for _, attempts, _, _ in included], confidence=confidence)
    reason = None
    if estimate.n_tasks < 2:
        reason = "fewer than 2 pairs: no standard error and no interval"
    elif estimate.degenerate:
        reason = (
            "every pair has the same rate: the interval uses n_eff = number of pairs, it is not an"
            " estimate of between-pair variation"
        )
    block.update(
        mean=num(estimate.mean),
        se=num(estimate.se),
        lo=num(estimate.wilson_lo),
        hi=num(estimate.wilson_hi),
        n_eff=num(estimate.n_eff),
        degenerate=bool(estimate.degenerate),
        degenerate_reason=reason,
    )
    return block


def _youden(
    rates: Sequence[tuple[float, float]],
    *,
    confidence: float,
    rng: np.random.Generator,
) -> dict[str, Any]:
    """J = mean(c) + mean(k) - 1, with the t interval and the exact sign-flip test on c + k - 1."""
    if not rates:
        return {
            "pairs": 0,
            "mean_correction": None,
            "mean_control": None,
            "j": None,
            "se": None,
            "lo": None,
            "hi": None,
            "interval_method": _YOUDEN_INTERVAL,
            "t_p": None,
            "sign_flip_p": None,
            "sign_flip_exact": True,
            "sign_flip_nonzero": 0,
            "degenerate": True,
            "degenerate_reason": "no pair has a rate in both arms",
            "bootstrap": None,
            "bootstrap_note": _BOOTSTRAP_NOTE,
        }
    values = np.array([c + k - 1.0 for c, k in rates])
    fit = paired_diff_ci(values, confidence=confidence)
    flip = sign_flip_pvalue(values, rng, max_exact_n=MAX_EXACT_SIGN_FLIPS)
    reason = None
    if fit.n < 2:
        reason = "fewer than 2 pairs: no standard error, interval or test"
    elif fit.degenerate:
        reason = "all per-pair values are equal: no interval (it would have zero width)"
    return {
        "pairs": int(fit.n),
        "mean_correction": num(sum(c for c, _ in rates) / len(rates)),
        "mean_control": num(sum(k for _, k in rates) / len(rates)),
        "j": num(fit.diff),
        "se": None if fit.degenerate else num(fit.se),
        "lo": None if fit.degenerate else num(fit.lo),
        "hi": None if fit.degenerate else num(fit.hi),
        "interval_method": _YOUDEN_INTERVAL,
        "t_p": None if fit.degenerate else num(fit.p),
        "sign_flip_p": num(flip.p) if fit.n >= 2 else None,
        "sign_flip_exact": bool(flip.exact),
        "sign_flip_nonzero": int(flip.n_nonzero),
        "degenerate": bool(fit.degenerate),
        "degenerate_reason": reason,
        "bootstrap": None,
        "bootstrap_note": _BOOTSTRAP_NOTE,
    }


def _joint(rates: Sequence[tuple[float, float]]) -> dict[str, Any]:
    products = [c * k for c, k in rates]
    return {
        "pairs": len(rates),
        "mean": num(sum(products) / len(products)) if products else None,
        "pairs_both_always_pass": sum(1 for c, k in rates if c == 1.0 and k == 1.0),
        "definition": (
            "mean over pairs of (correction rate x control rate): the chance that independent"
            " attempts are right in both arms, not an observable per attempt"
        ),
    }


_PROFILE_MEANINGS: Final = {
    ("pass", "pass"): "conditions on the review (or follows a template)",
    ("pass", "fail"): "over-acts",
    ("fail", "pass"): "under-acts (the do-nothing agent lives here)",
    ("fail", "fail"): "noisy, broken or format-limited",
}


def _profile(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The 2 x 2 profile of the pairs that have a state in both arms, with ties apart."""
    table: Counter[tuple[str, str]] = Counter()
    for row in rows:
        table[(row["correction"]["outcome"], row["control"]["outcome"])] += 1
    decided = {
        f"correction_{c}": {f"control_{k}": table[(c, k)] for k in ("pass", "fail")}
        for c in ("pass", "fail")
    }
    tied = sum(n for (c, k), n in table.items() if "tie" in (c, k))
    return {
        "pairs": len(rows),
        "two_by_two": decided,
        "meaning": {f"correction_{c}/control_{k}": m for (c, k), m in _PROFILE_MEANINGS.items()},
        "pairs_with_a_tied_arm": tied,
        "ties": {
            "correction": sum(n for (c, _), n in table.items() if c == "tie"),
            "control": sum(n for (_, k), n in table.items() if k == "tie"),
        },
        "pass_rule": PASS_RULE,
    }


def analyse_condition(
    cells: Sequence[Cell],
    *,
    min_valid_attempts: int,
    confidence: float,
    seed: int,
) -> dict[str, Any]:
    """Everything pair-level for one condition, under both policies.

    Returns ``{policy: {"arms", "joint", "youden", "profile", "per_pair"}}`` for ``exclude`` and
    ``count_as_zero``.  ``seed`` seeds the sign-flip test's Monte Carlo path (used only with more
    than 40 non-zero pair values); the same cells and seed always give the same result.
    """
    by_pair: dict[str, dict[str, Cell]] = defaultdict(dict)
    for cell in cells:
        by_pair[cell.pair][cell.arm] = cell
    out: dict[str, Any] = {}
    for policy in POLICIES:
        arms = {
            arm: _arm_block(
                [c for c in cells if c.arm == arm],
                policy=policy,
                min_valid_attempts=min_valid_attempts,
                confidence=confidence,
            )
            for arm in ARMS
        }
        per_pair: list[dict[str, Any]] = []
        both: list[dict[str, Any]] = []
        one_arm = 0
        for pair in sorted(by_pair, key=natural_key):
            entry: dict[str, Any] = {"pair": pair}
            for arm in ARMS:
                cell = by_pair[pair].get(arm)
                counts = None if cell is None else cell_counts(cell, policy, min_valid_attempts)
                if cell is None:
                    entry[arm] = None
                    continue
                entry[arm] = {
                    "task": cell.task_id,
                    "planned": cell.planned,
                    "valid": len(cell.valid),
                    "analysable": cell.analysable(min_valid_attempts),
                    "counted": None if counts is None else counts[1],
                    "successes": None if counts is None else counts[0],
                    "rate": None if counts is None else num(counts[0] / counts[1]),
                    "outcome": None if counts is None else pair_state(*counts),
                }
            if entry["correction"] is None or entry["control"] is None:
                one_arm += 1
            elif entry["correction"]["rate"] is not None and entry["control"]["rate"] is not None:
                both.append(entry)
            per_pair.append(entry)
        rates = [(row["correction"]["rate"], row["control"]["rate"]) for row in both]
        out[policy] = {
            "arms": arms,
            "pairs_in_both_arms": len(both),
            "pairs_with_one_arm_only": one_arm,
            "pairs_not_analysable_for_joint": len(per_pair) - one_arm - len(both),
            "joint": _joint(rates),
            "youden": _youden(rates, confidence=confidence, rng=np.random.default_rng(seed)),
            "profile": _profile(both),
            "per_pair": per_pair,
        }
    return out
