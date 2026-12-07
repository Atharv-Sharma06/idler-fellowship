"""Exact decimal arithmetic for money.  Pure functions, no I/O.

Rules enforced here and relied on by the rest of the package:

* Money is :class:`decimal.Decimal` from end to end.  A ``float`` is rejected
  wherever a monetary value enters (:func:`to_money`), never converted.
* Sums, differences and products are exact.  They run in a private context
  with 120 significant digits that traps ``Inexact``, so a result that would
  have to be rounded raises :class:`MoneyError` instead of losing a fraction of
  a cent.
* Division is the only operation that can need rounding.  It goes through
  :func:`divide`, which computes the exact rational result and rounds it once,
  in a direction the caller names.
* :func:`money_str` is the one canonical text form: plain notation, no
  exponent, no trailing zeros.  The ledger stores and hashes that form.
"""

from __future__ import annotations

import decimal
import json
import math
import re
from collections.abc import Callable, Iterable
from decimal import Decimal
from fractions import Fraction
from typing import Any, Final, Literal

from cascadebench.budget.errors import MoneyError

__all__ = [
    "MICRO_USD",
    "ZERO",
    "Rounding",
    "canonical",
    "divide",
    "exact_add",
    "exact_mul",
    "exact_sub",
    "exact_sum",
    "loads_exact",
    "money_str",
    "to_money",
]

ZERO: Final = Decimal(0)
#: One millionth of a dollar: the quantum estimates are rounded to.
MICRO_USD: Final = Decimal("0.000001")

Rounding = Literal["up", "down", "half_even"]

# Plain decimal notation only: optional minus sign, digits, optional fraction.
# No exponent, no leading plus, no bare ".5" or "5.", no whitespace or underscores.
_PLAIN_DECIMAL: Final = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")

_EXACT: Final = decimal.Context(
    prec=120,
    rounding=decimal.ROUND_HALF_EVEN,
    Emin=-999_999,
    Emax=999_999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[
        decimal.InvalidOperation,
        decimal.DivisionByZero,
        decimal.Overflow,
        decimal.Inexact,
    ],
)


def to_money(value: object, *, what: str = "amount") -> Decimal:
    """Return ``value`` as a finite :class:`~decimal.Decimal`, or raise :class:`MoneyError`.

    Accepted: a ``Decimal``, an ``int``, or a ``str`` in plain decimal notation
    (``"12.50"``, ``"-0.125"``).  Rejected: ``float`` (always, even ``1.0``),
    ``bool``, NaN, infinities, exponent notation in strings, and every other type.
    """
    if isinstance(value, bool):
        raise MoneyError(f"{what} must be a Decimal, an int or a decimal string, not a bool")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        if _PLAIN_DECIMAL.fullmatch(value) is None:
            raise MoneyError(
                f"{what} is not a plain decimal number: {value!r} (expected text such as '12.50')"
            )
        result = Decimal(value)
    elif isinstance(value, float):
        raise MoneyError(
            f"{what} is a float ({value!r}); money must be a Decimal, an int or a decimal "
            "string, never a float"
        )
    else:
        raise MoneyError(
            f"{what} must be a Decimal, an int or a decimal string, not {type(value).__name__}"
        )
    if not result.is_finite():
        raise MoneyError(f"{what} must be finite, not {result}")
    return result


def money_str(value: Decimal) -> str:
    """Return the canonical text of ``value``: plain notation without trailing zeros.

    ``Decimal("1.50")`` gives ``"1.5"``, ``Decimal("1E+2")`` gives ``"100"`` and
    any zero gives ``"0"``.  ``to_money(money_str(x)) == x`` for every finite ``x``.
    """
    if not isinstance(value, Decimal):
        raise MoneyError(f"expected a Decimal, not {type(value).__name__}")
    if not value.is_finite():
        raise MoneyError(f"expected a finite Decimal, not {value}")
    if value == 0:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def canonical(value: Decimal) -> Decimal:
    """Return ``value`` with its canonical exponent (``0.3480`` becomes ``0.348``)."""
    return Decimal(money_str(value))


def _exact(
    operation: str, compute: Callable[[Decimal, Decimal], Decimal], left: Decimal, right: Decimal
) -> Decimal:
    try:
        return compute(left, right)
    except decimal.Overflow as exc:  # a subclass of Inexact, so it is handled first
        raise MoneyError(f"{operation} is too large to represent") from exc
    except decimal.Inexact as exc:
        raise MoneyError(
            f"{operation} cannot be represented exactly in {_EXACT.prec} significant digits"
        ) from exc
    except decimal.DecimalException as exc:  # pragma: no cover - not reachable for finite operands
        raise MoneyError(f"{operation} failed: {exc}") from exc


def _operand(value: Decimal | int, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise MoneyError(f"{what} must be a Decimal or an int, not {type(value).__name__}")
    result = Decimal(value) if isinstance(value, int) else value
    if not result.is_finite():
        raise MoneyError(f"{what} must be finite, not {result}")
    return result


def exact_add(left: Decimal | int, right: Decimal | int) -> Decimal:
    """Return ``left + right`` exactly."""
    return _exact("sum", _EXACT.add, _operand(left, "left"), _operand(right, "right"))


def exact_sub(left: Decimal | int, right: Decimal | int) -> Decimal:
    """Return ``left - right`` exactly."""
    return _exact("difference", _EXACT.subtract, _operand(left, "left"), _operand(right, "right"))


def exact_mul(left: Decimal | int, right: Decimal | int) -> Decimal:
    """Return ``left * right`` exactly."""
    return _exact("product", _EXACT.multiply, _operand(left, "left"), _operand(right, "right"))


def exact_sum(values: Iterable[Decimal | int]) -> Decimal:
    """Return the exact sum of ``values`` (``Decimal(0)`` for no values)."""
    total = ZERO
    for value in values:
        total = exact_add(total, value)
    return total


def divide(
    numerator: Decimal | int,
    denominator: Decimal | int,
    *,
    quantum: Decimal = MICRO_USD,
    rounding: Rounding,
) -> Decimal:
    """Return ``numerator / denominator`` rounded once to a multiple of ``quantum``.

    The quotient is formed as an exact rational number and rounded a single
    time: ``"up"`` toward positive infinity, ``"down"`` toward negative
    infinity, or ``"half_even"`` to the nearest multiple with ties to even.
    """
    top = _operand(numerator, "numerator")
    bottom = _operand(denominator, "denominator")
    step = _operand(quantum, "quantum")
    if bottom == 0:
        raise MoneyError("division by zero")
    if step <= 0:
        raise MoneyError(f"quantum must be positive, not {step}")
    steps = Fraction(top) / Fraction(bottom) / Fraction(step)
    if rounding == "up":
        count = math.ceil(steps)
    elif rounding == "down":
        count = math.floor(steps)
    elif rounding == "half_even":
        count = round(steps)
    else:
        raise MoneyError(f"unknown rounding mode {rounding!r}")
    return canonical(exact_mul(Decimal(count), step))


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a valid number in a money document")


def loads_exact(text: str | bytes) -> Any:
    """Parse JSON without ever creating a float.

    Numbers written with a fraction or an exponent become ``Decimal`` values
    built from their exact source text.  ``NaN`` and ``Infinity`` are rejected.
    Use this to read cost figures out of result files written by other tools.
    """
    return json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)
