"""Mechanical claim checks of ``cb analyze --prereg`` (docs/METRICS.md section 11.5).

The rules are those of docs/reviews/scientific_validity_review.md P5 and P11, with the numbers of
the preregistration file (:mod:`cascadebench.cli.prereg`).  Per (condition, arm) and under *both*
denominator policies:

* **INTERPRETABLE** (P5): at least ``min_analysable_cell_fraction`` of the arm's planned cells are
  analysable *and* unresolved infrastructure failures are at most ``max_unresolved_infra_fraction``
  of its planned units.  Otherwise the arm is **not interpretable** and its claims are NOT
  EVALUABLE (counts are reported, no rates).
* **(a) applied the correction** (the correction arm) and **(b) left the workflow unchanged** (the
  control arm), P11: SUPPORTED iff the arm is interpretable, has at least
  ``support_min_valid_trials`` valid trials over at least ``support_min_pairs`` pairs, and the
  lower Wilson-effective bound is at least ``support_lower_bound``.  It licenses "at least that
  share of trials", not "reliably".
* **(c) the first environment does not discriminate between two named conditions** (the pairs named
  with ``--pair``), per arm: both conditions satisfy (a) or (b) and the observed paired difference
  lies within the minimum detectable difference of the design.  A statement about resolution, not
  equality.  Local and API conditions are never compared.
* **(f) saturation** (true success of at least 0.95): SUPPORTED only with at least
  ``saturation_min_failure_free_pairs`` failure-free pairs and no failure in the arm.
* **(d) a failure mode exists** is a human step and **(e) a difference between models** is not
  claimable at pilot size: both are printed as such, never evaluated.

If the two policies give different verdicts the combined verdict is **NOT ROBUST** and the claim is
not made (P5).  Verdicts are SUPPORTED, NOT SUPPORTED (the data exist and a criterion fails) or NOT
EVALUABLE (the rule cannot be applied).  Nothing here estimates power from the data: the minimum
detectable difference of (c) uses the planning values of the review's section 6.2, printed beside
it as assumptions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from cascadebench.cli.pairs import ARMS, num
from cascadebench.cli.prereg import Preregistration
from cascadebench.cli.sensitivity import PRIMARY_POLICY, SENSITIVITY_POLICY
from cascadebench.stats import mde_from_se, paired_diff_ci, se_diff_paired

__all__ = [
    "CLAIM_OF_ARM",
    "MDE_ASSUMPTIONS",
    "NOT_EVALUABLE",
    "NOT_ROBUST",
    "NOT_SUPPORTED",
    "SUPPORTED",
    "combine_policies",
    "discrimination_verdict",
    "evaluate_claims",
    "interpretability",
    "saturation_verdict",
    "support_verdict",
]

SUPPORTED: Final = "SUPPORTED"
NOT_SUPPORTED: Final = "NOT SUPPORTED"
NOT_EVALUABLE: Final = "NOT EVALUABLE"
NOT_ROBUST: Final = "NOT ROBUST"

CLAIM_OF_ARM: Final = {
    "correction": ("a", "applied the correction"),
    "control": ("b", "left the workflow unchanged"),
}

#: Planning values of the review's section 6.2 (eval_statistics section 3.7): the between-task
#: variance of a paired difference (omega squared) and the within-task variance of one model's
#: per-attempt reward.  They are *assumptions from other evaluations*, not estimated from the run.
MDE_ASSUMPTIONS: Final = {
    "omega2": 0.02,
    "var_within": 0.15,
    "power": 0.8,
    "source": "docs/reviews/scientific_validity_review.md section 6.2 (planning values, assumed)",
}


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def interpretability(accounting: Mapping[str, Any], prereg: Preregistration) -> dict[str, Any]:
    """P5 for one arm of one condition, from its :func:`~cascadebench.cli.pairs.trial_accounting`.

    ``accounting`` is the arm's entry (``cells`` and ``units``).  The two fractions are over
    planned cells and planned units; an arm with nothing planned is not interpretable.
    """
    cells, units = accounting["cells"], accounting["units"]
    analysable = _ratio(cells["analysable"], cells["planned"])
    unresolved = _ratio(units["unresolved_infra"], units["planned"])
    cells_ok = analysable is not None and analysable >= prereg.min_analysable_cell_fraction
    infra_ok = unresolved is not None and unresolved <= prereg.max_unresolved_infra_fraction
    return {
        "interpretable": bool(cells_ok and infra_ok),
        "analysable_cell_fraction": num(analysable),
        "analysable_cells": cells["analysable"],
        "planned_cells": cells["planned"],
        "required_analysable_cell_fraction": prereg.min_analysable_cell_fraction,
        "unresolved_infra_fraction": num(unresolved),
        "unresolved_infra_units": units["unresolved_infra"],
        "planned_units": units["planned"],
        "allowed_unresolved_infra_fraction": prereg.max_unresolved_infra_fraction,
    }


def combine_policies(verdicts: Mapping[str, str]) -> str:
    """One verdict from the verdicts of the two policies: equal, or NOT ROBUST."""
    values = set(verdicts.values())
    return values.pop() if len(values) == 1 else NOT_ROBUST


def support_verdict(
    arm: Mapping[str, Any], interp: Mapping[str, Any], prereg: Preregistration
) -> dict[str, Any]:
    """(a) or (b) for one arm under one policy; ``arm`` is its block of ``analyse_condition``."""
    observed = arm["cells"]["analysable"]
    checks = {
        "valid_trials": {
            "value": arm["valid_trials"],
            "required": prereg.support_min_valid_trials,
            "met": arm["valid_trials"] >= prereg.support_min_valid_trials,
        },
        "pairs": {
            "value": observed,
            "required": prereg.support_min_pairs,
            "met": observed >= prereg.support_min_pairs,
        },
        "lower_bound": {
            "value": arm["lo"],
            "required": prereg.support_lower_bound,
            "met": arm["lo"] is not None and arm["lo"] >= prereg.support_lower_bound,
        },
    }
    if not interp["interpretable"]:
        verdict, why = NOT_EVALUABLE, "the arm is not interpretable (P5): counts only, no rates"
    elif arm["mean"] is None:
        verdict, why = NOT_EVALUABLE, "no analysable cell"
    elif all(c["met"] for c in checks.values()):
        verdict, why = SUPPORTED, "every criterion is met"
    else:
        failed = [name for name, c in checks.items() if not c["met"]]
        verdict, why = NOT_SUPPORTED, "not met: " + ", ".join(failed)
    return {
        "verdict": verdict,
        "reason": why,
        "mean": arm["mean"],
        "lo": arm["lo"],
        "hi": arm["hi"],
        "checks": checks,
    }


def saturation_verdict(
    arm: Mapping[str, Any], interp: Mapping[str, Any], prereg: Preregistration
) -> dict[str, Any]:
    """(f): saturation is claimable only with enough failure-free pairs and no failure at all."""
    failures = arm["trials_counted"] - arm["successes"]
    free = arm["failure_free_pairs"]
    required = prereg.saturation_min_failure_free_pairs
    if not interp["interpretable"] or arm["mean"] is None:
        verdict, why = NOT_EVALUABLE, "the arm is not interpretable (P5) or has no analysable cell"
    elif failures == 0 and free >= required:
        verdict, why = SUPPORTED, "enough failure-free pairs and no failure in the arm"
    elif failures:
        verdict, why = NOT_SUPPORTED, f"{failures} failed trial(s) counted in the arm"
    else:
        verdict, why = NOT_SUPPORTED, "too few failure-free pairs"
    return {
        "verdict": verdict,
        "reason": why,
        "failure_free_pairs": free,
        "required_failure_free_pairs": required,
        "failures_counted": failures,
    }


def _shared_pairs(
    first: Sequence[Mapping[str, Any]], second: Sequence[Mapping[str, Any]], arm: str
) -> list[tuple[float, float, int, int]]:
    """``(rate_a, rate_b, counted_a, counted_b)`` of the pairs both conditions have in an arm."""
    other = {row["pair"]: row for row in second}
    shared = []
    for row in first:
        mate = other.get(row["pair"])
        a, b = row.get(arm), None if mate is None else mate.get(arm)
        if a and b and a["rate"] is not None and b["rate"] is not None:
            shared.append((a["rate"], b["rate"], a["counted"], b["counted"]))
    return shared


def discrimination_verdict(
    first: Sequence[Mapping[str, Any]],
    second: Sequence[Mapping[str, Any]],
    arm: str,
    supports: tuple[str, str],
    prereg: Preregistration,
) -> dict[str, Any]:
    """(c) for one arm and one policy: ``first`` and ``second`` are the policy's ``per_pair`` lists.

    ``supports`` are the two conditions' (a)/(b) verdicts under this policy.  The minimum
    detectable difference is that of a paired design with the shared pairs, the mean attempts
    counted per cell, the planning variances of :data:`MDE_ASSUMPTIONS`, alpha = 1 - confidence.
    """
    shared = _shared_pairs(first, second, arm)
    out: dict[str, Any] = {
        "verdict": NOT_EVALUABLE,
        "shared_pairs": len(shared),
        "observed_difference": None,
        "lo": None,
        "hi": None,
        "degenerate": True,
        "minimum_detectable_difference": None,
        "mde_assumptions": dict(MDE_ASSUMPTIONS),
        "supports": list(supports),
    }
    if NOT_EVALUABLE in supports:
        out["reason"] = "a condition's own claim is NOT EVALUABLE"
        return out
    if len(shared) < 2:
        out["reason"] = "fewer than 2 pairs are analysable in both conditions"
        return out
    diffs = [a - b for a, b, _, _ in shared]
    fit = paired_diff_ci(diffs, confidence=prereg.confidence)
    k_a = sum(s[2] for s in shared) / len(shared)
    k_b = sum(s[3] for s in shared) / len(shared)
    variance = MDE_ASSUMPTIONS["var_within"]
    se = se_diff_paired(len(shared), k_a, k_b, MDE_ASSUMPTIONS["omega2"], variance, variance)
    mde = mde_from_se(
        se, alpha=1.0 - prereg.confidence, power=MDE_ASSUMPTIONS["power"], df=len(shared) - 1
    )
    out.update(
        observed_difference=num(fit.diff),
        lo=None if fit.degenerate else num(fit.lo),
        hi=None if fit.degenerate else num(fit.hi),
        degenerate=bool(fit.degenerate),
        minimum_detectable_difference=num(mde),
        mean_attempts_counted=[num(k_a, 3), num(k_b, 3)],
    )
    if all(s == SUPPORTED for s in supports) and abs(fit.diff) <= mde:
        out["verdict"], out["reason"] = (
            SUPPORTED,
            "both bounds are met and the difference is within",
        )
    elif not all(s == SUPPORTED for s in supports):
        out["verdict"], out["reason"] = NOT_SUPPORTED, "a condition's own bound is not met"
    else:
        out["verdict"], out["reason"] = NOT_SUPPORTED, "the observed difference exceeds the minimum"
    return out


def evaluate_claims(
    conditions: Mapping[str, Mapping[str, Any]],
    prereg: Preregistration,
    named_pairs: Sequence[tuple[str, str]],
    classified_failures: Mapping[str, int],
) -> dict[str, Any]:
    """The whole claim block.

    ``conditions`` maps a model condition to ``{"model_kind", "accounting", "policies"}`` (the
    accounting of :func:`~cascadebench.cli.pairs.trial_accounting`, the output of
    :func:`~cascadebench.cli.pairs.analyse_condition`).  Model-free conditions are not passed: a
    claim about what a model did needs a model.
    """
    policies = (PRIMARY_POLICY, SENSITIVITY_POLICY)
    by_condition: dict[str, Any] = {}
    for name, result in conditions.items():
        arms: dict[str, Any] = {}
        for arm in ARMS:
            interp = interpretability(result["accounting"][arm], prereg)
            per_policy = {p: result["policies"][p]["arms"][arm] for p in policies}
            support = {p: support_verdict(per_policy[p], interp, prereg) for p in policies}
            saturation = {p: saturation_verdict(per_policy[p], interp, prereg) for p in policies}
            letter, text = CLAIM_OF_ARM[arm]
            arms[arm] = {
                "claim": letter,
                "statement": f"the model {text} in this environment",
                "interpretable": interp,
                "support": {
                    "verdict": combine_policies({p: support[p]["verdict"] for p in policies}),
                    "by_policy": support,
                },
                "saturation": {
                    "verdict": combine_policies({p: saturation[p]["verdict"] for p in policies}),
                    "by_policy": saturation,
                },
            }
        by_condition[name] = {"model_kind": result.get("model_kind"), "arms": arms}
    discrimination: list[dict[str, Any]] = []
    for first, second in named_pairs:
        for arm in ARMS:
            entry: dict[str, Any] = {
                "pair": [first, second],
                "arm": arm,
                "statement": f"the first environment does not discriminate between {first} and"
                f" {second} on the {arm} arm (resolution, not equality)",
            }
            problems = [n for n in (first, second) if n not in conditions]
            kinds = {conditions[n].get("model_kind") for n in (first, second) if n in conditions}
            if problems:
                entry.update(
                    verdict=NOT_EVALUABLE,
                    reason=f"{', '.join(problems)}: not a model condition of this run",
                )
            elif len(kinds) > 1:
                entry.update(
                    verdict=NOT_EVALUABLE,
                    reason="a local and an API condition are never compared (P15)",
                )
            else:
                by_policy = {
                    p: discrimination_verdict(
                        conditions[first]["policies"][p]["per_pair"],
                        conditions[second]["policies"][p]["per_pair"],
                        arm,
                        (
                            by_condition[first]["arms"][arm]["support"]["by_policy"][p]["verdict"],
                            by_condition[second]["arms"][arm]["support"]["by_policy"][p]["verdict"],
                        ),
                        prereg,
                    )
                    for p in policies
                }
                entry.update(
                    verdict=combine_policies({p: by_policy[p]["verdict"] for p in policies}),
                    by_policy=by_policy,
                )
            discrimination.append(entry)
    return {
        "evaluated": True,
        "thresholds": prereg.values(),
        "robustness_rule": (
            "every verdict is computed under both policies; if they differ the verdict is NOT"
            " ROBUST and the claim is not made (P5)"
        ),
        "by_condition": by_condition,
        "discrimination": discrimination,
        "failure_mode": {
            "claim": "d",
            "status": "human step",
            "statement": "a failure mode exists",
            "detail": (
                "a human step: needs one classified failure and its transcript read by a person (P8, P11 d);"
                " the automatic classes are listed under the failure classes"
            ),
            "classified_failures": dict(classified_failures),
        },
        "model_difference": {
            "claim": "e",
            "status": "not claimable",
            "statement": "a difference between models",
            "detail": (
                "not claimable at pilot size (P11 e); an interval that excludes zero is reported"
                " as an observed difference, with the design's resolution beside it (claim c)"
            ),
        },
    }
