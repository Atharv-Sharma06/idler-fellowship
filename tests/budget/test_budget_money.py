"""Exact decimal arithmetic: no float gets in, no fraction of a cent gets lost."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.budget import MoneyError, loads_exact, money_str, to_money
from cascadebench.budget.money import (
    MICRO_USD,
    canonical,
    divide,
    exact_add,
    exact_mul,
    exact_sub,
    exact_sum,
)

D = Decimal
FAST = settings(database=None, deadline=None, max_examples=200)

finite_decimals = st.decimals(
    min_value=D("-1e12"), max_value=D("1e12"), allow_nan=False, allow_infinity=False, places=9
)


# ------------------------------------------------------------------------------- to_money


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (D("12.50"), D("12.50")),
        (7, D(7)),
        (0, D(0)),
        ("12.50", D("12.50")),
        ("-0.125", D("-0.125")),
        ("200", D(200)),
        ("0.000001", D("0.000001")),
    ],
)
def test_to_money_accepts_decimal_int_and_plain_strings(value: object, expected: Decimal) -> None:
    result = to_money(value)
    assert isinstance(result, Decimal)
    assert result == expected


@pytest.mark.parametrize(
    "value",
    [
        1.0,
        0.1,
        12.5,
        True,
        False,
        None,
        b"1.5",
        [1],
        "1e3",
        "1E+2",
        " 1.5",
        "1.5 ",
        "1_000",
        "+1",
        ".5",
        "5.",
        "",
        "abc",
        "NaN",
        "Infinity",
        "1,5",
        D("NaN"),
        D("Infinity"),
        D("-Infinity"),
    ],
)
def test_to_money_rejects_everything_else(value: object) -> None:
    with pytest.raises(MoneyError):
        to_money(value)


def test_a_float_is_rejected_even_when_it_is_a_whole_number() -> None:
    with pytest.raises(MoneyError, match="float"):
        to_money(200.0, what="grant amount")


def test_money_error_is_a_value_error() -> None:
    assert issubclass(MoneyError, ValueError)


# ------------------------------------------------------------------------------ money_str


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (D("1.50"), "1.5"),
        (D("1.5"), "1.5"),
        (D("200"), "200"),
        (D("2E+2"), "200"),
        (D("1E+30"), "1000000000000000000000000000000"),
        (D("0.3480"), "0.348"),
        (D("0.000001"), "0.000001"),
        (D("1E-8"), "0.00000001"),
        (D("0"), "0"),
        (D("0.00"), "0"),
        (D("-0"), "0"),
        (D("-0.50"), "-0.5"),
        (D("100.0"), "100"),
        (D("1000"), "1000"),
    ],
)
def test_money_str_is_plain_and_has_no_trailing_zeros(value: Decimal, text: str) -> None:
    assert money_str(value) == text


@pytest.mark.parametrize("value", [1.5, 1, "1.5", D("NaN"), D("Infinity"), None])
def test_money_str_needs_a_finite_decimal(value: object) -> None:
    with pytest.raises(MoneyError):
        money_str(value)  # type: ignore[arg-type]


@FAST
@given(finite_decimals)
def test_money_str_round_trips_exactly(value: Decimal) -> None:
    text = money_str(value)
    assert to_money(text) == value
    assert "E" not in text.upper()
    if "." in text:
        assert not text.endswith("0")
    # The canonical text of the canonical value is itself.
    assert money_str(canonical(value)) == text


# ----------------------------------------------------------------------- exact arithmetic


def test_sum_of_tenths_is_exactly_one() -> None:
    assert exact_sum([D("0.1")] * 10) == D(1)
    assert exact_sum([]) == D(0)


def test_sums_keep_digits_that_the_default_context_would_drop() -> None:
    big, tiny = D("1E+30"), D("1E-30")
    # The default 28-digit context rounds the tiny part away...
    assert big + tiny == big
    # ...the money context does not.
    total = exact_add(big, tiny)
    assert total != big
    assert exact_sub(total, big) == tiny


def test_products_are_exact() -> None:
    assert exact_mul(D("0.125"), 3_332_000) == D("416500")
    assert exact_mul(D("0.01"), 1) == D("0.01")
    assert exact_mul(3, 4) == D(12)


def test_a_result_that_cannot_be_exact_raises_instead_of_rounding() -> None:
    with pytest.raises(MoneyError, match="exactly"):
        exact_add(D("1E+200"), D("1E-200"))


@pytest.mark.parametrize("bad", [0.5, "0.5", None, True])
def test_arithmetic_rejects_non_decimal_operands(bad: object) -> None:
    with pytest.raises(MoneyError):
        exact_add(D(1), bad)  # type: ignore[arg-type]
    with pytest.raises(MoneyError):
        exact_mul(bad, D(1))  # type: ignore[arg-type]


@FAST
@given(st.lists(finite_decimals, max_size=20))
def test_exact_sum_matches_rational_arithmetic(values: list[Decimal]) -> None:
    assert Fraction(exact_sum(values)) == sum((Fraction(v) for v in values), Fraction(0))


# --------------------------------------------------------------------------------- divide


def test_divide_rounds_once_in_the_named_direction() -> None:
    assert divide(1, 3, rounding="up") == D("0.333334")
    assert divide(1, 3, rounding="down") == D("0.333333")
    assert divide(1, 3, rounding="half_even") == D("0.333333")
    assert divide(2, 3, rounding="half_even") == D("0.666667")
    assert divide(D("4.5"), 3, rounding="up") == D("1.5")  # exact quotients are untouched
    assert divide(-1, 3, rounding="up") == D("-0.333333")
    assert divide(-1, 3, rounding="down") == D("-0.333334")


def test_divide_breaks_ties_to_even() -> None:
    assert divide(D("0.0000005"), 1, rounding="half_even") == D("0")
    assert divide(D("0.0000015"), 1, rounding="half_even") == D("0.000002")
    assert divide(D("0.0000025"), 1, rounding="half_even") == D("0.000002")


def test_divide_uses_the_given_quantum() -> None:
    assert divide(1, 3, quantum=D("0.01"), rounding="up") == D("0.34")
    assert divide(729, 1000, quantum=D("0.0001"), rounding="down") == D("0.729")
    assert str(MICRO_USD) == "0.000001"


def test_divide_rejects_bad_input() -> None:
    with pytest.raises(MoneyError, match="zero"):
        divide(1, 0, rounding="up")
    with pytest.raises(MoneyError):
        divide(1, 3, quantum=D(0), rounding="up")
    with pytest.raises(MoneyError):
        divide(1, 3, rounding="sideways")  # type: ignore[arg-type]
    with pytest.raises(MoneyError):
        divide(1.0, 3, rounding="up")  # type: ignore[arg-type]


@FAST
@given(
    st.integers(min_value=0, max_value=10**12),
    st.integers(min_value=1, max_value=10**6),
)
def test_divide_brackets_the_true_quotient(numerator: int, denominator: int) -> None:
    exact = Fraction(numerator, denominator)
    low = divide(numerator, denominator, rounding="down")
    high = divide(numerator, denominator, rounding="up")
    assert Fraction(low) <= exact <= Fraction(high)
    assert high - low in (D(0), MICRO_USD)


# ---------------------------------------------------------------------------- loads_exact


def test_loads_exact_never_makes_a_float() -> None:
    parsed = loads_exact('{"cost_usd": 0.1, "n": 3, "nested": [1.25, 2e-3], "s": "0.5"}')
    assert parsed["cost_usd"] == D("0.1")
    assert isinstance(parsed["cost_usd"], Decimal)
    assert parsed["n"] == 3
    assert isinstance(parsed["n"], int)
    assert parsed["nested"] == [D("1.25"), D("0.002")]
    assert parsed["s"] == "0.5"
    # The classic float artefact does not appear.
    assert loads_exact("0.1") + loads_exact("0.2") == D("0.3")


@pytest.mark.parametrize("text", ["NaN", "[Infinity]", '{"x": -Infinity}'])
def test_loads_exact_rejects_non_finite_numbers(text: str) -> None:
    with pytest.raises(ValueError, match="not a valid number"):
        loads_exact(text)
