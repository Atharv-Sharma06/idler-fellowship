"""Interim looks: the cost of peeking, and group-sequential boundaries.

A fixed design (N and K set in advance, one analysis at the end) is the
default.  Testing after every batch at the nominal level and stopping at the
first significant result inflates the type I error: ``repeated_looks_alpha``
gives the actual rate.  If interim looks are wanted, pre-register a boundary
from ``group_sequential_bounds`` and compare each look's z statistic with it.

Model.  A z statistic is observed at information fractions
``0 < t_1 < ... < t_L = 1`` (the share of tasks completed under all conditions
at each look).  Under the null hypothesis the partial sums ``S_j = Z_j sqrt(t_j)``
have independent normal increments, so ``Corr(Z_i, Z_j) = sqrt(t_i / t_j)`` for
``i < j``.  The probability of crossing two-sided boundaries ``b_j`` at some
look is computed by recursive numerical integration of the sub-density of
``S_j`` over the continuation region ``|S_j| < b_j sqrt(t_j)`` (Simpson's rule
on a grid whose spacing is at most one twelfth of the smallest standard
deviation involved).  The result is deterministic.

The boundaries are for z statistics.  With t statistics on few tasks, compare
the paired t-test's p-value with each boundary's nominal p-value
``2 (1 - Phi(b_j))`` (``GroupSequentialBounds.nominal_p``); that use was not
validated by simulation.  An effect estimate reported after stopping early for
significance is biased away from zero.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
from scipy import optimize, special

from cascadebench.stats._validation import (
    FloatArray,
    as_vector,
    check_choice,
    check_int,
    check_open_unit,
    normal_quantile,
)

__all__ = [
    "GroupSequentialBounds",
    "crossing_probability",
    "group_sequential_bounds",
    "repeated_looks_alpha",
]

#: Grid spacing as a fraction of the smallest standard deviation in the recursion.
_STEPS_PER_SD: Final = 12
_MIN_POINTS: Final = 201
_MAX_POINTS: Final = 20_001
_ROW_BLOCK: Final = 1024
_INFO_ATOL: Final = 1e-12


@dataclass(frozen=True)
class GroupSequentialBounds:
    """Two-sided z boundaries for a group-sequential test.

    ``bounds[j]`` is the critical value at look ``j`` (stop and reject when
    ``|Z_j| >= bounds[j]``); ``nominal_p[j] = 2 (1 - Phi(bounds[j]))`` is the
    equivalent per-look p-value threshold; ``info`` are the information
    fractions; ``alpha`` is the overall two-sided type I error.
    """

    bounds: tuple[float, ...]
    nominal_p: tuple[float, ...]
    info: tuple[float, ...]
    alpha: float
    kind: str


def _check_info(info: Any, n_looks: int) -> FloatArray:
    if info is None:
        return np.arange(1, n_looks + 1, dtype=np.float64) / n_looks
    fractions = as_vector("info", info)
    if fractions.size != n_looks:
        raise ValueError(f"info has {fractions.size} fractions for {n_looks} looks")
    if np.any(fractions <= 0.0) or np.any(fractions > 1.0 + _INFO_ATOL):
        raise ValueError("information fractions must lie in (0, 1]")
    if np.any(np.diff(fractions) <= 0.0):
        raise ValueError("information fractions must be strictly increasing")
    if abs(float(fractions[-1]) - 1.0) > _INFO_ATOL:
        raise ValueError(f"the last information fraction must be 1, got {float(fractions[-1])!r}")
    fractions[-1] = 1.0
    return fractions


def _simpson_grid(limit: float, step: float) -> tuple[FloatArray, FloatArray]:
    """Odd-sized grid on ``[-limit, limit]`` with spacing at most ``step``, and Simpson weights."""
    intervals = max(_MIN_POINTS - 1, math.ceil(2.0 * limit / step))
    intervals += intervals % 2
    if intervals + 1 > _MAX_POINTS:
        raise ValueError(
            "the information fractions are too close together for the numerical integration; "
            "space the looks further apart"
        )
    points = np.linspace(-limit, limit, intervals + 1)
    h = 2.0 * limit / intervals
    weights = np.full(intervals + 1, 2.0)
    weights[1::2] = 4.0
    weights[0] = weights[-1] = 1.0
    return points, weights * (h / 3.0)


def _normal_density(x: FloatArray, sd: float) -> FloatArray:
    out: FloatArray = np.exp(-0.5 * (x / sd) ** 2) / (sd * math.sqrt(2.0 * math.pi))
    return out


def _crossing(bounds: FloatArray, info: FloatArray) -> float:
    limits = bounds * np.sqrt(info)
    sds = np.sqrt(np.diff(np.concatenate(([0.0], info))))
    step = float(sds.min()) / _STEPS_PER_SD
    points, weights = _simpson_grid(float(limits[0]), step)
    density = _normal_density(points, float(sds[0]))
    for look in range(1, info.size):
        new_points, new_weights = _simpson_grid(float(limits[look]), step)
        weighted = weights * density
        new_density = np.empty(new_points.size)
        for start in range(0, new_points.size, _ROW_BLOCK):
            block = new_points[start : start + _ROW_BLOCK]
            kernel = _normal_density(block[:, None] - points[None, :], float(sds[look]))
            new_density[start : start + block.size] = kernel @ weighted
        points, weights, density = new_points, new_weights, new_density
    continuing = float(np.sum(weights * density))
    return min(1.0, max(0.0, 1.0 - continuing))


def crossing_probability(bounds: Any, info: Any = None) -> float:
    """Probability under the null hypothesis that ``|Z_j| >= bounds[j]`` at some look.

    Estimand: the overall two-sided type I error of a group-sequential test
    with the given boundaries, for a z statistic with independent normal
    increments observed at information fractions ``info`` (default: equally
    spaced, ``j / L``).

    Assumptions: the statistic is exactly normal with known variance at every
    look (see the module docstring for the t-statistic caveat).

    Raises
    ------
    ValueError
        If a boundary is not positive or ``info`` is not strictly increasing in
        (0, 1] and ending at 1.
    """
    limits = as_vector("bounds", bounds)
    if np.any(limits <= 0.0):
        raise ValueError("bounds must be positive")
    fractions = _check_info(info, int(limits.size))
    return _crossing(limits, fractions)


def group_sequential_bounds(
    n_looks: Any,
    *,
    alpha: float = 0.05,
    kind: Literal["pocock", "obrien-fleming"] = "pocock",
    info: Any = None,
) -> GroupSequentialBounds:
    """Two-sided z boundaries with overall type I error ``alpha``.

    Estimand: the constant ``c`` for which crossing the boundaries at some look
    has probability ``alpha`` under the null hypothesis, with
    ``b_j = c`` (``kind="pocock"``: the same nominal level at every look) or
    ``b_j = c / sqrt(t_j)`` (``kind="obrien-fleming"``: very strict early
    looks, final look close to the fixed-design value).  ``c`` is found by
    root finding on ``crossing_probability``, bracketed between the
    fixed-design and the Bonferroni critical values.

    Assumptions: as for ``crossing_probability``; the number of looks and their
    information fractions are fixed before the experiment.

    With one look the bound is ``z_{1 - alpha/2}``.

    Raises
    ------
    ValueError
        If ``n_looks < 1``, ``alpha`` is not strictly between 0 and 1, ``kind``
        is unknown, or ``info`` is invalid.
    """
    looks = check_int("n_looks", n_looks, minimum=1)
    level = check_open_unit("alpha", alpha)
    check_choice("kind", kind, ("pocock", "obrien-fleming"))
    fractions = _check_info(info, looks)
    shape = np.ones(looks) if kind == "pocock" else 1.0 / np.sqrt(fractions)
    if looks == 1:
        constant = normal_quantile(1.0 - level / 2.0)
    else:

        def excess(c: float) -> float:
            return _crossing(c * shape, fractions) - level

        lower = normal_quantile(1.0 - level / 2.0) - 0.01
        upper = normal_quantile(1.0 - level / (2.0 * looks)) + 0.01
        constant = float(optimize.brentq(excess, lower, upper, xtol=1e-10, rtol=1e-12))
    bounds = constant * shape
    nominal = 2.0 * special.ndtr(-bounds)
    return GroupSequentialBounds(
        bounds=tuple(float(b) for b in bounds),
        nominal_p=tuple(float(p) for p in nominal),
        info=tuple(float(t) for t in fractions),
        alpha=level,
        kind=kind,
    )


def repeated_looks_alpha(n_looks: Any, *, alpha: float = 0.05) -> float:
    """Actual type I error of testing at nominal ``alpha`` at each of ``n_looks`` looks.

    Estimand: the probability under the null hypothesis that a two-sided
    z-test at level ``alpha`` rejects at one or more of ``n_looks`` equally
    spaced looks, i.e. the false-positive rate of "test after every batch and
    stop when significant".  For ``alpha = 0.05``: 0.083 with 2 looks, 0.142
    with 5, 0.193 with 10.

    Assumptions: as for ``crossing_probability``.

    Raises
    ------
    ValueError
        If ``n_looks < 1`` or ``alpha`` is not strictly between 0 and 1.
    """
    looks = check_int("n_looks", n_looks, minimum=1)
    level = check_open_unit("alpha", alpha)
    z = normal_quantile(1.0 - level / 2.0)
    if looks == 1:
        return level
    return _crossing(np.full(looks, z), _check_info(None, looks))
