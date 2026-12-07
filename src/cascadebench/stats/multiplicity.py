"""Adjusted p-values for families of tests.

``holm``
    Holm's step-down procedure.  Controls the family-wise error rate (the
    probability of at least one false rejection) under any dependence between
    the tests.  Use it for the pre-registered confirmatory family.
``benjamini_hochberg``
    The Benjamini-Hochberg step-up procedure, which controls the false
    discovery rate (the expected share of false rejections among the
    rejections), and the Benjamini-Yekutieli variant for arbitrary dependence.
    Use it for exploratory families.

Both return *adjusted p-values* in the order of the input: hypothesis i is
rejected at level ``alpha`` exactly when its adjusted p-value is at most
``alpha``.  The family of tests must be fixed before the data are seen; an
adjustment over a family chosen afterwards controls nothing.
"""

from __future__ import annotations

from typing import Any, Literal

import numpy as np

from cascadebench.stats._validation import FloatArray, as_vector, check_choice

__all__ = ["benjamini_hochberg", "holm"]


def _p_values(pvalues: Any) -> FloatArray:
    values = as_vector("pvalues", pvalues, min_size=0)
    if values.size and (values.min() < 0.0 or values.max() > 1.0):
        raise ValueError("pvalues must lie in [0, 1]")
    return values


def holm(pvalues: Any) -> FloatArray:
    """Holm-Bonferroni adjusted p-values, in the order of the input.

    Estimand: none is estimated; the adjusted p-value of a hypothesis is the
    smallest family-wise error level at which Holm's procedure rejects it.

    Guarantee: rejecting every hypothesis whose adjusted p-value is at most
    ``alpha`` keeps the family-wise error rate at or below ``alpha``, whatever
    the dependence between the tests.  It is never less powerful than the
    Bonferroni correction.

    With the p-values sorted ``p_(1) <= ... <= p_(m)``::

        adjusted_(i) = max over j <= i of  min(1, (m - j + 1) * p_(j))

    Assumptions: each p-value is valid for its own null hypothesis (uniform or
    stochastically larger under the null); nothing is assumed about how the
    tests depend on each other.

    Tied p-values receive equal adjusted values.  An empty input gives an empty
    result.

    Raises
    ------
    ValueError
        If a p-value is NaN or outside [0, 1].
    """
    p = _p_values(pvalues)
    m = p.size
    order = np.argsort(p, kind="stable")
    stepped = np.minimum(1.0, (m - np.arange(m)) * p[order])
    adjusted = np.empty(m)
    adjusted[order] = np.maximum.accumulate(stepped)
    return adjusted


def benjamini_hochberg(
    pvalues: Any,
    *,
    dependence: Literal["independent-or-positive", "arbitrary"] = "independent-or-positive",
) -> FloatArray:
    """Benjamini-Hochberg adjusted p-values, in the order of the input.

    Estimand: none is estimated; the adjusted p-value (the q-value of the
    step-up procedure) of a hypothesis is the smallest false discovery rate
    level at which the procedure rejects it.

    Guarantee: rejecting every hypothesis whose adjusted p-value is at most
    ``q`` keeps the false discovery rate at or below ``q`` (more precisely at
    ``q * m0 / m`` with ``m0`` true null hypotheses).

    With the p-values sorted ``p_(1) <= ... <= p_(m)``::

        adjusted_(i) = min over j >= i of  min(1, c * m * p_(j) / j)

    where ``c = 1`` for ``dependence="independent-or-positive"`` and
    ``c = sum_{j=1..m} 1/j`` for ``dependence="arbitrary"`` (the
    Benjamini-Yekutieli procedure).

    Assumptions: each p-value is valid for its own null hypothesis.  With
    ``c = 1`` the guarantee is proven for independent test statistics and
    extends to positively dependent ones; comparisons that share a control
    condition and the same tasks are dependent, so choose ``"arbitrary"`` when
    a guarantee without conditions is wanted, at a cost in power.  The false
    discovery rate is a weaker criterion than the family-wise error rate: use
    ``holm`` for confirmatory claims.

    An empty input gives an empty result.

    Raises
    ------
    ValueError
        If a p-value is NaN or outside [0, 1], or ``dependence`` is unknown.
    """
    p = _p_values(pvalues)
    check_choice("dependence", dependence, ("independent-or-positive", "arbitrary"))
    m = p.size
    ranks = np.arange(1, m + 1)
    factor = m / ranks
    if dependence == "arbitrary":
        factor = factor * float(np.sum(1.0 / ranks))
    order = np.argsort(p, kind="stable")
    stepped = np.minimum(1.0, factor * p[order])
    adjusted = np.empty(m)
    adjusted[order] = np.minimum.accumulate(stepped[::-1])[::-1]
    return adjusted
