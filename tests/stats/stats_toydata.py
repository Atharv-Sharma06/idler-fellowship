"""Toy data of docs/research/eval_statistics.md section 4.2, and a printed-value check.

The values in the specification are printed roundings of the reference results.
``close_to_printed`` accepts a computed value when it rounds to the printed one
(with 20% slack on the half unit in the last printed place, which absorbs
floating-point differences between two correct implementations).
"""

from __future__ import annotations

import math

T1 = [[1, 1, 1], [1, 1, 0], [0, 0, 0], [1, 0, 0], [1, 1, 1], [0, 0, 1]]
T2A = [
    [1, 1, 1, 0],
    [1, 0, 1, 1],
    [0, 0, 1, 0],
    [1, 1, 1, 1],
    [0, 1, 0, 0],
    [1, 1, 0, 1],
    [0, 0, 0, 0],
    [1, 0, 1, 1],
]
T2B = [
    [1, 0, 1, 0],
    [0, 0, 1, 1],
    [0, 0, 0, 0],
    [1, 1, 0, 1],
    [0, 0, 0, 0],
    [1, 0, 0, 1],
    [0, 0, 0, 1],
    [1, 0, 0, 0],
]
T3B = [
    [1, 1, 1, 1],
    [0, 0, 0, 0],
    [0, 0, 0, 0],
    [1, 1, 1, 1],
    [1, 1, 0, 1],
    [0, 0, 0, 1],
    [0, 0, 0, 0],
    [1, 0, 0, 0],
]
RAGGED = [[1, 1, 1], [1, 0], [0, 0, 0, 0], [1], [0, 1, 1]]
V8 = [0.2, 0.4, 0.4, 0.6, 1.0, 0.0, 0.8, 0.6]
W6 = [0.0, 0.2, 0.6, 0.2, 0.4, 0.0]
V5 = [0.0, 0.2, 0.4, 0.4, 1.0]
D10 = [0.4, -0.2, 0.6, 0.0, 0.2, 0.8, -0.4, 0.2, 0.6, 0.2]
D18 = [0.2, 0.6, 0.6, 0.2, 0.2, 0.2, 0.4, 0.2, 0.4, -0.6, 0.8, 0.2, 0.4, 0.2, 0.2, 0.4, 0.4, 0.2]
U18 = [1, 1, 0, 1, 0, 0, 0, 1, 1, 1, 1, 0, 0, 0, 1, 1, 0, 1]
C18 = [0, 0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 3, 3, 3, 4, 5, 5, 5]
P15 = [
    0.0001,
    0.0004,
    0.0019,
    0.0095,
    0.0201,
    0.0278,
    0.0298,
    0.0344,
    0.0459,
    0.3240,
    0.4262,
    0.5719,
    0.6528,
    0.7590,
    1.000,
]
P6 = [0.04, 0.001, 0.04, 0.03, 0.5, 0.012]

#: means(T2A) - means(T3B), section 4.2.
D8 = [-0.25, 0.75, 0.25, 0.0, -0.5, 0.5, 0.0, 0.5]
FAMILIES8 = [0, 0, 1, 1, 2, 2, 3, 3]


def row_means(rows: list[list[float]]) -> list[float]:
    """Plain per-row means, computed without the package under test."""
    return [math.fsum(row) / len(row) for row in rows]


def close_to_printed(actual: float, printed: str) -> bool:
    """True when ``actual`` rounds to the printed decimal value (20% slack)."""
    value = float(printed)
    decimals = len(printed.split(".")[1]) if "." in printed else 0
    mantissa = printed.lower().split("e")
    if len(mantissa) == 2:
        digits = mantissa[0].split(".")
        places = len(digits[1]) if len(digits) == 2 else 0
        tolerance = 0.6 * 10.0 ** (int(mantissa[1]) - places)
    else:
        tolerance = 0.6 * 10.0 ** (-decimals)
    return math.isfinite(actual) and abs(actual - value) <= tolerance


def assert_printed(actual: float, printed: str, what: str = "") -> None:
    """Assert ``close_to_printed`` with a readable message."""
    assert close_to_printed(actual, printed), (
        f"{what}: computed {actual!r}, document prints {printed}"
    )
