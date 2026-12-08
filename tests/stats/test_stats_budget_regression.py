"""optimal_design never returns a design that costs more than the budget.

Found by a Hypothesis counterexample (cost 50.00000000008 against a budget of 50.0): the
additive 1e-9 in the affordable-task count, meant to forgive float error in the quotient, also
bought a task that the budget could not pay for.
"""

from __future__ import annotations

import pytest

from cascadebench import stats as cs

BUDGET_RTOL = 1e-12


def test_a_task_the_budget_cannot_pay_for_is_not_bought() -> None:
    budget = 50.0
    per_task = budget / (3.0 - 2e-11)  # three tasks would cost 50 * (1 + 6.7e-12)
    design = cs.optimal_design(
        budget, 0.05, 0.1, 0.1, 0.0, per_task / 2, per_task / 2, min_tasks=2, max_k=1
    )
    assert design.cost <= budget * (1.0 + BUDGET_RTOL)
    assert design.n_tasks == 2


def test_float_error_in_the_quotient_is_still_forgiven() -> None:
    # 0.3 / 0.1 is 2.9999999999999996 in floating point; three tasks do fit exactly.
    design = cs.optimal_design(0.3, 0.05, 0.1, 0.1, 0.0, 0.05, 0.05, min_tasks=2, max_k=1)
    assert design.n_tasks == 3
    assert design.cost <= 0.3 * (1.0 + BUDGET_RTOL)


@pytest.mark.parametrize("budget", [17.0, 200.0, 0.7, 123.456])
def test_the_budget_is_respected_on_a_grid_of_costs(budget: float) -> None:
    for cost in (0.01, 0.03, 0.07, 0.1, 0.33, 0.5, 1.0 / 3.0):
        try:
            design = cs.optimal_design(
                budget, 0.04, 0.1, 0.1, cost / 10.0, cost, cost, min_tasks=2, max_k=4
            )
        except ValueError:
            continue
        assert design.cost <= budget * (1.0 + BUDGET_RTOL), (budget, cost, design)
