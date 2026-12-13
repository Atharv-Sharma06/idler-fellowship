"""Statistics of the exchangeability test of decision D-20 (test support, never shipped).

``plans`` is a list of plans, each the features of its three windows (``exchange.plan_features``);
``fault`` says which of the three the review names (index 0 for the real fault: it is the first of
the list).  Two questions are asked, each as a test of the null hypothesis that the fault is a
window drawn at random from the three:

* **Features.**  For every feature that a reader of the three CSV files can compute, the fault's
  values are distributed like the look-alikes' (two-sample tests: a chi-square test of homogeneity
  for a feature with few values, the smaller of the Kolmogorov-Smirnov and the Mann-Whitney p
  times two otherwise), with the Holm correction over all of them.
* **Position.**  Under every ordering of the three windows by a feature, the position of the fault
  (smallest, middle, largest) is uniform: the statistic is the largest chi-square over the
  orderings, and its null distribution comes from relabelling the fault at random in each plan
  (a permutation test, which allows for the many orderings at once).

``analyse`` returns what it found; the tests and ``scripts/engine_exchange.py`` read it.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy import stats

from cascadebench.generate.engine import exchange

FEW_VALUES = 6


def feature_names(plans: list[list[dict[str, Any]]]) -> list[str]:
    return [
        k
        for k, v in plans[0][0].items()
        if not k.startswith("_") and k != "role" and isinstance(v, (int, float))
    ]


def split(
    plans: list[list[dict[str, Any]]], fault: list[int]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    chosen = [p[f] for p, f in zip(plans, fault, strict=True)]
    others = [w for p, f in zip(plans, fault, strict=True) for j, w in enumerate(p) if j != f]
    return chosen, others


def two_sample_p(name: str, chosen: list[dict[str, Any]], others: list[dict[str, Any]]) -> float:
    a = np.array([r[name] for r in chosen], dtype=float)
    b = np.array([r[name] for r in others], dtype=float)
    values = np.unique(np.concatenate([a, b]))
    if len(values) == 1:
        return 1.0
    if name in exchange.CATEGORICAL or len(values) <= FEW_VALUES:
        table = np.array([[np.sum(a == v), np.sum(b == v)] for v in values])
        return float(stats.chi2_contingency(table)[1])
    ks = stats.ks_2samp(a, b).pvalue
    mw = stats.mannwhitneyu(a, b).pvalue
    return float(min(1.0, 2 * min(ks, mw)))


def holm(pvalues: dict[str, float], alpha: float) -> list[str]:
    """The names rejected by the Holm step-down procedure at family-wise level ``alpha``."""
    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])
    rejected = []
    for rank, (name, p) in enumerate(ordered):
        if p > alpha / (len(ordered) - rank):
            break
        rejected.append(name)
    return rejected


def positions(plans: list[list[dict[str, Any]]]) -> tuple[np.ndarray, list[str]]:
    """Array ``(plans, 3, orderings)`` of the position of each window under each ordering."""
    names = list(exchange.RANKED)
    out = np.zeros((len(plans), 3, len(names)), dtype=np.int8)
    for i, plan in enumerate(plans):
        for k, name in enumerate(names):
            for j, window in enumerate(plan):
                out[i, j, k] = window["_positions"][name]
    return out, names


def _chi_square(selected: np.ndarray) -> np.ndarray:
    """Chi-square of the counts of positions 0, 1, 2 against uniform, per ordering."""
    n = selected.shape[0]
    counts = np.stack([(selected == v).sum(axis=0) for v in range(3)], axis=1)  # (orderings, 3)
    return ((counts - n / 3) ** 2 / (n / 3)).sum(axis=1)


def analyse(
    plans: list[list[dict[str, Any]]],
    fault: list[int] | None = None,
    *,
    alpha: float = 0.01,
    permutations: int = 2000,
    seed: int = 1,
) -> dict[str, Any]:
    fault = fault if fault is not None else [0] * len(plans)
    chosen, others = split(plans, fault)
    names = feature_names(plans)
    pvalues = {name: two_sample_p(name, chosen, others) for name in names}
    arr, orderings = positions(plans)
    n = len(plans)
    rows = np.arange(n)
    observed = _chi_square(arr[rows, np.array(fault)])
    rng = np.random.default_rng(seed)
    null_max = np.empty(permutations)
    for b in range(permutations):
        null_max[b] = _chi_square(arr[rows, rng.integers(0, 3, size=n)]).max()
    # a plain chi-square p-value per ordering, for the report (the test uses the permutation p)
    ordering_p = {
        name: float(stats.chi2.sf(x, 2)) for name, x in zip(orderings, observed, strict=True)
    }
    worst = int(observed.argmax())
    strongest = orderings.index("strength")
    counts = [int(((arr[rows, np.array(fault)][:, strongest]) == v).sum()) for v in range(3)]
    return {
        "plans": n,
        "features": len(names),
        "feature_p": pvalues,
        "smallest_feature_p": min(pvalues.values()),
        "holm_rejected": holm(pvalues, alpha),
        "orderings": len(orderings),
        "position_statistic": float(observed.max()),
        "position_worst_ordering": orderings[worst],
        "position_p": float((1 + np.sum(null_max >= observed.max())) / (permutations + 1)),
        "position_holm_rejected": holm(ordering_p, alpha),
        "fault_position_by_strength": counts,
        "fault_strongest_share": counts[2] / n,
    }
