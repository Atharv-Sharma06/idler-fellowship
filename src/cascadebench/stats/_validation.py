"""Argument checks and distribution quantiles shared by the statistics modules.

Private: nothing here is part of the public API.  A wrong type raises
``TypeError`` and a wrong value raises ``ValueError``; the message always names
the offending argument.  No function repairs an argument silently, with one
documented exception: a reward within ``REWARD_ATOL`` of the interval [0, 1] is
clipped onto it.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Hashable, Iterable, Sequence
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from scipy import special

FloatArray = NDArray[np.float64]
IndexArray = NDArray[np.intp]

#: A sample whose range is at most this fraction of ``max(1, max|v|)`` is treated
#: as constant: its standard error is reported as exactly 0.  Rewards are
#: averages of a few numbers in [0, 1], so a spread this small is rounding noise.
CONSTANT_RTOL: Final = 1e-12

#: Slack allowed when checking that a reward lies in [0, 1].
REWARD_ATOL: Final = 1e-9


def is_real(value: Any) -> bool:
    """True for ints and floats (Python or numpy), False for bool and everything else."""
    return isinstance(value, numbers.Real) and not isinstance(value, (bool, np.bool_))


def check_real(name: str, value: Any) -> float:
    """Return ``value`` as a finite float."""
    if not is_real(value):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {out!r}")
    return out


def check_positive(name: str, value: Any) -> float:
    """Return ``value`` as a finite float greater than zero."""
    out = check_real(name, value)
    if out <= 0.0:
        raise ValueError(f"{name} must be greater than 0, got {out!r}")
    return out


def check_nonnegative(name: str, value: Any) -> float:
    """Return ``value`` as a finite float that is zero or greater."""
    out = check_real(name, value)
    if out < 0.0:
        raise ValueError(f"{name} must not be negative, got {out!r}")
    return out


def check_unit_interval(name: str, value: Any) -> float:
    """Return ``value`` as a float in the closed interval [0, 1]."""
    out = check_real(name, value)
    if not 0.0 <= out <= 1.0:
        raise ValueError(f"{name} must lie in [0, 1], got {out!r}")
    return out


def check_open_unit(name: str, value: Any) -> float:
    """Return ``value`` as a float strictly between 0 and 1."""
    out = check_real(name, value)
    if not 0.0 < out < 1.0:
        raise ValueError(f"{name} must lie strictly between 0 and 1, got {out!r}")
    return out


def check_confidence(confidence: Any) -> float:
    """Return a confidence level strictly between 0 and 1."""
    return check_open_unit("confidence", confidence)


def check_int(name: str, value: Any, *, minimum: int | None = None) -> int:
    """Return ``value`` as an int.

    Accepts Python and numpy integers and floats with an integral value
    (``7.0``); rejects bool, fractional floats and everything else.
    """
    if isinstance(value, (bool, np.bool_)):
        raise TypeError(f"{name} must be an integer, got bool")
    if isinstance(value, numbers.Integral):
        out = int(value)
    elif isinstance(value, numbers.Real):
        as_float = float(value)
        if not math.isfinite(as_float) or as_float != math.floor(as_float):
            raise ValueError(f"{name} must be a whole number, got {as_float!r}")
        out = int(as_float)
    else:
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if minimum is not None and out < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {out}")
    return out


def check_choice(name: str, value: Any, choices: Sequence[str]) -> str:
    """Return ``value`` if it is one of ``choices``."""
    if not isinstance(value, str) or value not in choices:
        allowed = ", ".join(repr(choice) for choice in choices)
        raise ValueError(f"{name} must be one of {allowed}; got {value!r}")
    return value


def check_generator(rng: Any, *, needed_for: str) -> np.random.Generator:
    """Return ``rng`` if it is a ``numpy.random.Generator``.

    The package never creates a generator of its own: a hidden default seed
    would make two analyses share random numbers without anyone having decided
    that, and an unseeded generator would make a result irreproducible.
    """
    if not isinstance(rng, np.random.Generator):
        raise TypeError(
            f"{needed_for} needs an explicit numpy.random.Generator, got {type(rng).__name__}; "
            "pass rng=numpy.random.default_rng(seed) with a seed recorded in the analysis plan"
        )
    return rng


def as_vector(name: str, values: Any, *, min_size: int = 1) -> FloatArray:
    """Return ``values`` as a new one-dimensional float array of finite numbers."""
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{name} must be a sequence of numbers, got {type(values).__name__}")
    if not isinstance(values, (np.ndarray, Sequence)):
        if not isinstance(values, Iterable):
            raise TypeError(f"{name} must be a sequence of numbers, got {type(values).__name__}")
        values = list(values)
    raw = np.asarray(values)
    if raw.dtype.kind in "biuf":
        out = raw.astype(np.float64)
    elif raw.dtype.kind == "O":
        try:
            out = raw.astype(np.float64)
        except (TypeError, ValueError):
            raise TypeError(f"{name} must contain only numbers") from None
    else:
        raise TypeError(f"{name} must contain only numbers, got dtype {raw.dtype}")
    if out.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional, got shape {out.shape}")
    if out.size < min_size:
        raise ValueError(f"{name} needs at least {min_size} value(s), got {out.size}")
    if not np.all(np.isfinite(out)):
        raise ValueError(f"{name} must contain only finite numbers (no NaN or infinity)")
    return out


def factorize(name: str, labels: Any, expected_size: int) -> tuple[IndexArray, list[Hashable]]:
    """Map labels to ``0..G-1`` in order of first appearance.

    Returns the index of each label and the list of distinct labels.  Works for
    any hashable labels, including mixed types; ``None`` and NaN are rejected
    because a missing label has no cluster.
    """
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Iterable):
        raise TypeError(f"{name} must be a sequence of labels, got {type(labels).__name__}")
    items = labels.tolist() if isinstance(labels, np.ndarray) else list(labels)
    if len(items) != expected_size:
        raise ValueError(f"{name} has {len(items)} labels for {expected_size} values")
    positions: dict[Hashable, int] = {}
    index = np.empty(len(items), dtype=np.intp)
    for position, label in enumerate(items):
        if label is None or (isinstance(label, float) and math.isnan(label)):
            raise ValueError(f"{name} has a missing label at position {position}")
        try:
            index[position] = positions.setdefault(label, len(positions))
        except TypeError:
            raise TypeError(
                f"{name} must contain hashable labels; position {position} holds "
                f"{type(label).__name__}"
            ) from None
    return index, list(positions)


def normal_quantile(probability: float) -> float:
    """Quantile function of the standard normal distribution."""
    return float(special.ndtri(probability))


def student_quantile(probability: float, df: float) -> float:
    """Quantile function of Student's t distribution with ``df`` degrees of freedom."""
    return float(special.stdtrit(df, probability))


def student_two_sided_p(t: float, df: float) -> float:
    """``P(|T| >= |t|)`` for Student's t with ``df`` degrees of freedom."""
    return float(min(1.0, 2.0 * special.stdtr(df, -abs(t))))


def critical_value(confidence: float, df: float | None) -> float:
    """Two-sided critical value: Student's t with ``df``, or normal when ``df`` is None."""
    upper = 1.0 - (1.0 - confidence) / 2.0
    return normal_quantile(upper) if df is None else student_quantile(upper, df)


def is_constant(values: FloatArray) -> bool:
    """True when the values are equal up to rounding noise (see ``CONSTANT_RTOL``)."""
    spread = float(values.max() - values.min())
    scale = max(1.0, float(np.max(np.abs(values))))
    return spread <= CONSTANT_RTOL * scale


def mean_and_se(values: FloatArray) -> tuple[float, float, bool]:
    """Sample mean, standard error ``s / sqrt(n)`` (``n - 1`` variance) and a constant flag.

    The standard error is NaN for a single value (flag False: undefined, not
    zero) and exactly 0.0 for two or more constant values (flag True), so that
    a t statistic is never formed from rounding noise.
    """
    n = values.size
    mean = float(values.mean())
    if n < 2:
        return mean, math.nan, False
    if is_constant(values):
        return mean, 0.0, True
    return mean, float(values.std(ddof=1) / math.sqrt(n)), False
