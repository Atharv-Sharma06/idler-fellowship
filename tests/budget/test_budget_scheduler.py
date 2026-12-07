"""Budget-aware admission of whole blocks, and the halting rule."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.budget import (
    AdmissionPlan,
    AdmissionPolicy,
    AgentLoopAssumption,
    Block,
    BlockOutcome,
    CostModel,
    EstimateBasis,
    GroupEstimate,
    HaltingRule,
    Ledger,
    MissingEstimateError,
    PriceTable,
    SchedulerError,
    SpendNotAuthorized,
    WorkUnit,
    admit_blocks,
    check_plan_spend,
    estimate_from_assumptions,
    group_into_blocks,
    record_authorization,
    require_authorization,
)

D = Decimal
PROPERTY = settings(database=None, deadline=None, max_examples=300)


def pilot(group: str, expected: str, upper: str) -> GroupEstimate:
    return GroupEstimate(
        group=group,
        basis=EstimateBasis.PILOT,
        label="pilot: test fixture",
        expected=D(expected),
        upper=D(upper),
        upper_quantile=D("0.9"),
        n_observations=10,
    )


def cost_model(**groups: tuple[str, str]) -> CostModel:
    return CostModel(
        {name: pilot(name, expected, upper) for name, (expected, upper) in groups.items()}
    )


def unit(task: str, attempt: int, condition: str, group: str | None = None) -> WorkUnit:
    return WorkUnit(
        unit_id=f"{task}/a{attempt}/{condition}",
        task=task,
        attempt=attempt,
        condition=condition,
        group=group if group is not None else condition,
    )


def design(
    tasks: int, attempts: int, conditions: tuple[str, ...] = ("haiku", "opus")
) -> list[WorkUnit]:
    """A full paired design, listed task by task (not in priority order)."""
    return [
        unit(f"t{task}", attempt, condition)
        for task in range(1, tasks + 1)
        for attempt in range(attempts)
        for condition in conditions
    ]


# expected and upper cost per trial; a block of both conditions reserves 4.50 and expects 2.20
MODEL = cost_model(haiku=("0.20", "0.50"), opus=("2.00", "4.00"))


# ----------------------------------------------------------------------------------- blocks


def test_units_are_grouped_into_blocks_in_attempt_then_task_order() -> None:
    blocks = group_into_blocks(design(tasks=3, attempts=2))
    assert [block.key for block in blocks] == [
        ("t1", 0),
        ("t2", 0),
        ("t3", 0),
        ("t1", 1),
        ("t2", 1),
        ("t3", 1),
    ]
    first = blocks[0]
    assert first.unit_ids == ("t1/a0/haiku", "t1/a0/opus")
    assert first.conditions == frozenset({"haiku", "opus"})
    assert all(len(block.units) == 2 for block in blocks)
    assert group_into_blocks([]) == ()


def test_task_order_follows_first_appearance() -> None:
    units = [
        unit("zeta", 0, "c"),
        unit("alpha", 0, "c"),
        unit("zeta", 1, "c"),
        unit("alpha", 1, "c"),
    ]
    assert [block.key for block in group_into_blocks(units)] == [
        ("zeta", 0),
        ("alpha", 0),
        ("zeta", 1),
        ("alpha", 1),
    ]


def test_a_block_missing_a_condition_is_an_error_by_default() -> None:
    units = [*design(tasks=2, attempts=1), unit("t3", 0, "haiku")]  # t3 lacks its opus trial
    with pytest.raises(SchedulerError, match="every block must hold every condition"):
        group_into_blocks(units)
    ragged = group_into_blocks(units, require_same_conditions=False)
    assert [len(block.units) for block in ragged] == [2, 2, 1]


def test_malformed_units_and_blocks_are_rejected() -> None:
    with pytest.raises(SchedulerError, match="more than once"):
        group_into_blocks([unit("t1", 0, "haiku"), unit("t1", 0, "haiku")])
    with pytest.raises(SchedulerError, match="expected a WorkUnit"):
        group_into_blocks(["t1/a0/haiku"])  # type: ignore[list-item]
    with pytest.raises(SchedulerError, match="repeats a condition"):
        Block(
            "t1",
            0,
            (WorkUnit("a", "t1", 0, "haiku", "haiku"), WorkUnit("b", "t1", 0, "haiku", "haiku")),
        )
    with pytest.raises(SchedulerError, match="repeats a unit id"):
        Block(
            "t1",
            0,
            (WorkUnit("a", "t1", 0, "haiku", "haiku"), WorkUnit("a", "t1", 0, "opus", "opus")),
        )
    with pytest.raises(SchedulerError, match="belongs to"):
        Block("t1", 0, (unit("t2", 0, "haiku"),))
    with pytest.raises(SchedulerError, match="belongs to"):
        Block("t1", 0, (unit("t1", 1, "haiku"),))
    with pytest.raises(SchedulerError, match="has no units"):
        Block("t1", 0, ())
    for bad in (
        lambda: WorkUnit("", "t", 0, "c", "g"),
        lambda: WorkUnit("u", "", 0, "c", "g"),
        lambda: WorkUnit("u", "t", -1, "c", "g"),
        lambda: WorkUnit("u", "t", 0.0, "c", "g"),  # type: ignore[arg-type]
        lambda: WorkUnit("u", "t", True, "c", "g"),
        lambda: WorkUnit("u", "t", 0, " ", "g"),
        lambda: WorkUnit("u", "t", 0, "c", None),  # type: ignore[arg-type]
    ):
        with pytest.raises(SchedulerError):
            bad()


# -------------------------------------------------------------------------------- admission


def test_whole_blocks_are_admitted_in_priority_order_until_the_cap() -> None:
    blocks = group_into_blocks(design(tasks=3, attempts=2))
    plan = admit_blocks(blocks, MODEL, cap=D("10"), safety_margin=D("0"))
    # 4.50 + 4.50 = 9.00 fits under 10; a third block would make 13.50.
    assert [block.key for block in plan.admitted] == [("t1", 0), ("t2", 0)]
    assert [block.key for block in plan.deferred] == [("t3", 0), ("t1", 1), ("t2", 1), ("t3", 1)]
    assert plan.reserved_total == D("9")
    assert plan.expected_total == D("4.4")
    assert plan.usable_cap == D("10")
    assert plan.unused == D("1")
    assert dict(plan.reservations) == {
        "t1/a0/haiku": D("0.5"),
        "t1/a0/opus": D("4"),
        "t2/a0/haiku": D("0.5"),
        "t2/a0/opus": D("4"),
    }
    assert dict(plan.expected_by_unit) == {
        "t1/a0/haiku": D("0.2"),
        "t1/a0/opus": D("2"),
        "t2/a0/haiku": D("0.2"),
        "t2/a0/opus": D("2"),
    }
    assert [decision.outcome for decision in plan.decisions] == [
        BlockOutcome.ADMITTED,
        BlockOutcome.ADMITTED,
        BlockOutcome.OVER_CAP,
        BlockOutcome.AFTER_STOP,
        BlockOutcome.AFTER_STOP,
        BlockOutcome.AFTER_STOP,
    ]
    assert all(decision.reserve == D("4.5") for decision in plan.decisions)
    assert all(decision.expected == D("2.2") for decision in plan.decisions)
    assert plan.policy is AdmissionPolicy.PREFIX
    assert not plan.contains_assumptions
    assert plan.basis == "pilot data; upper per-trial cost reserved per unit"
    assert all(isinstance(amount, Decimal) for amount in plan.reservations.values())


def test_the_safety_margin_holds_back_part_of_the_cap() -> None:
    blocks = group_into_blocks(design(tasks=3, attempts=2))
    plan = admit_blocks(blocks, MODEL, cap=D("10"), safety_margin=D("0.15"))
    assert plan.usable_cap == D("8.5")
    assert [block.key for block in plan.admitted] == [("t1", 0)]  # 9.00 no longer fits
    assert plan.reserved_total == D("4.5")
    assert plan.unused == D("4")
    # 200 USD with the research document's 15 percent reserve leaves 170 usable: 37 blocks.
    many = group_into_blocks(design(tasks=50, attempts=1))
    big = admit_blocks(many, MODEL, cap=D("200"), safety_margin=D("0.15"))
    assert big.usable_cap == D("170")
    assert len(big.admitted) == 37
    assert big.reserved_total == D("166.5")


def test_a_block_that_fits_exactly_is_admitted() -> None:
    blocks = group_into_blocks(design(tasks=2, attempts=1))
    exact = admit_blocks(blocks, MODEL, cap=D("9"), safety_margin=D("0"))
    assert len(exact.admitted) == 2
    assert exact.unused == 0
    short = admit_blocks(blocks, MODEL, cap=D("8.99"), safety_margin=D("0"))
    assert len(short.admitted) == 1


def test_a_block_is_never_split_even_when_part_of_it_would_fit() -> None:
    blocks = group_into_blocks(design(tasks=2, attempts=1))
    # 4.50 for the first block, then 0.60 left: enough for the second block's haiku trial
    # (0.50) but not for the block (4.50).
    plan = admit_blocks(blocks, MODEL, cap=D("5.10"), safety_margin=D("0"))
    assert [block.key for block in plan.admitted] == [("t1", 0)]
    assert set(plan.reservations) == {"t1/a0/haiku", "t1/a0/opus"}
    assert "t2/a0/haiku" not in plan.reservations
    assert plan.unused == D("0.6")


def test_nothing_is_admitted_without_budget() -> None:
    blocks = group_into_blocks(design(tasks=2, attempts=1))
    for cap in (D("0"), D("4.49"), D("-5")):
        plan = admit_blocks(blocks, MODEL, cap=cap, safety_margin=D("0"))
        assert plan.admitted == ()
        assert plan.reserved_total == 0
        assert dict(plan.reservations) == {}
    assert admit_blocks((), MODEL, cap=D("100"), safety_margin=D("0")).decisions == ()


def test_prefix_stops_at_the_first_block_that_does_not_fit_and_first_fit_skips_it() -> None:
    model = cost_model(cheap=("1", "1"), dear=("10", "10"))
    blocks = [
        Block("t1", 0, (unit("t1", 0, "cheap"),)),
        Block("t2", 0, (unit("t2", 0, "dear"),)),
        Block("t3", 0, (unit("t3", 0, "cheap"),)),
        Block("t4", 0, (unit("t4", 0, "cheap"),)),
    ]
    prefix = admit_blocks(blocks, model, cap=D("5"), safety_margin=D("0"))
    assert [block.task for block in prefix.admitted] == ["t1"]
    assert [decision.outcome for decision in prefix.decisions] == [
        BlockOutcome.ADMITTED,
        BlockOutcome.OVER_CAP,
        BlockOutcome.AFTER_STOP,
        BlockOutcome.AFTER_STOP,
    ]
    first_fit = admit_blocks(
        blocks, model, cap=D("5"), safety_margin=D("0"), policy=AdmissionPolicy.FIRST_FIT
    )
    assert [block.task for block in first_fit.admitted] == ["t1", "t3", "t4"]
    assert [block.task for block in first_fit.deferred] == ["t2"]
    assert first_fit.reserved_total == D("3")
    by_name = admit_blocks(blocks, model, cap=D("5"), safety_margin=D("0"), policy="first_fit")  # type: ignore[arg-type]
    assert by_name.policy is AdmissionPolicy.FIRST_FIT


def test_every_unit_needs_an_estimate_even_in_blocks_that_will_not_be_admitted() -> None:
    blocks = [
        Block("t1", 0, (unit("t1", 0, "haiku"),)),
        Block("t2", 0, (unit("t2", 0, "mystery"),)),
    ]
    with pytest.raises(MissingEstimateError) as caught:
        admit_blocks(blocks, MODEL, cap=D("0.50"), safety_margin=D("0"))
    assert caught.value.group == "mystery"


def test_costs_are_looked_up_by_group_not_by_condition() -> None:
    # Two conditions that run the same model share its estimate.
    units = [
        unit("t1", 0, "opus-plain", group="opus"),
        unit("t1", 0, "opus-with-hints", group="opus"),
    ]
    plan = admit_blocks(group_into_blocks(units), MODEL, cap=D("8"), safety_margin=D("0"))
    assert plan.reserved_total == D("8")
    assert len(plan.admitted) == 1


@pytest.mark.parametrize(
    ("cap", "margin"),
    [
        (D("10"), D("1")),
        (D("10"), D("-0.01")),
        (D("10"), D("1.5")),
        (10.0, D("0")),
        (D("10"), 0.15),
        (D("NaN"), D("0")),
        ("ten", D("0")),
        (None, D("0")),
    ],
)
def test_cap_and_margin_are_validated(cap: object, margin: object) -> None:
    blocks = group_into_blocks(design(tasks=1, attempts=1))
    with pytest.raises(SchedulerError):
        admit_blocks(blocks, MODEL, cap=cap, safety_margin=margin)  # type: ignore[arg-type]


def test_duplicate_blocks_and_units_are_rejected() -> None:
    block = Block("t1", 0, (unit("t1", 0, "haiku"),))
    with pytest.raises(SchedulerError, match="appears more than once"):
        admit_blocks([block, block], MODEL, cap=D("10"), safety_margin=D("0"))
    twin = Block("t2", 0, (WorkUnit("t1/a0/haiku", "t2", 0, "haiku", "haiku"),))
    with pytest.raises(SchedulerError, match="more than one block"):
        admit_blocks([block, twin], MODEL, cap=D("10"), safety_margin=D("0"))
    with pytest.raises(SchedulerError, match="expected a Block"):
        admit_blocks([unit("t1", 0, "haiku")], MODEL, cap=D("10"), safety_margin=D("0"))  # type: ignore[list-item]
    with pytest.raises(SchedulerError, match="unknown admission policy"):
        admit_blocks([block], MODEL, cap=D("10"), safety_margin=D("0"), policy="greedy")  # type: ignore[arg-type]


def test_a_plan_built_on_assumptions_says_so(price_table: PriceTable) -> None:
    medium = AgentLoopAssumption(
        requests=50,
        prefix_tokens=20_000,
        tool_result_tokens=1_500,
        output_tokens=500,
        uncached_input_tokens=50,
        cache_write_ttl="5m",
    )
    long = AgentLoopAssumption(
        requests=150,
        prefix_tokens=20_000,
        tool_result_tokens=1_400,
        output_tokens=600,
        uncached_input_tokens=50,
        cache_write_ttl="5m",
    )
    assumed = estimate_from_assumptions(
        price_table, group="opus", model="claude-opus-5-5", typical=medium, pessimistic=long
    )
    model = cost_model(haiku=("0.20", "0.50")).with_estimates(assumed)
    plan = admit_blocks(
        group_into_blocks(design(tasks=3, attempts=1)), model, cap=D("20"), safety_margin=D("0")
    )
    # Each block reserves 0.50 + 8.4264 (the pessimistic assumption): two fit under 20.
    assert len(plan.admitted) == 2
    assert plan.reserved_total == D("17.8528")
    assert plan.expected_total == D("3.9328")
    assert plan.contains_assumptions
    assert plan.assumption_groups == ("opus",)
    assert plan.basis.startswith("ASSUMPTION (not measured) for group(s) opus")
    # A plan that admits no assumed unit is not tainted by the model merely containing one.
    haiku_only = [unit("t1", 0, "haiku"), unit("t2", 0, "haiku")]
    clean = admit_blocks(group_into_blocks(haiku_only), model, cap=D("20"), safety_margin=D("0"))
    assert not clean.contains_assumptions


# ----------------------------------------------------------- properties of admission

GROUPS = ("g0", "g1", "g2", "g3")
cents = st.integers(min_value=0, max_value=2_000).map(lambda value: D(value) / 100)


@st.composite
def cost_models(draw: st.DrawFn) -> CostModel:
    estimates = {}
    for group in GROUPS:
        expected = draw(cents)
        extra = draw(cents)
        estimates[group] = GroupEstimate(
            group=group,
            basis=EstimateBasis.PILOT,
            label="pilot: generated",
            expected=expected,
            upper=expected + extra,
            n_observations=5,
        )
    return CostModel(estimates)


@st.composite
def block_lists(draw: st.DrawFn) -> list[Block]:
    count = draw(st.integers(min_value=0, max_value=12))
    blocks = []
    for index in range(count):
        size = draw(st.integers(min_value=1, max_value=4))
        groups = draw(st.lists(st.sampled_from(GROUPS), min_size=size, max_size=size))
        attempt = index % 3
        task = f"task{index}"
        blocks.append(
            Block(
                task,
                attempt,
                tuple(
                    WorkUnit(f"{task}/a{attempt}/c{slot}", task, attempt, f"c{slot}", group)
                    for slot, group in enumerate(groups)
                ),
            )
        )
    return blocks


caps = st.integers(min_value=-500, max_value=20_000).map(lambda value: D(value) / 100)
margins = st.sampled_from([D("0"), D("0.05"), D("0.15"), D("0.5"), D("0.999")])
policies = st.sampled_from(list(AdmissionPolicy))


def reserve_of(block: Block, model: CostModel) -> Decimal:
    return sum((model.upper(item.group) for item in block.units), D(0))


@PROPERTY
@given(block_lists(), cost_models(), caps, margins, policies)
def test_admission_never_exceeds_the_cap_and_never_splits_a_block(
    blocks: list[Block], model: CostModel, cap: Decimal, margin: Decimal, policy: AdmissionPolicy
) -> None:
    plan = admit_blocks(blocks, model, cap=cap, safety_margin=margin, policy=policy)

    # --- the cap
    assert plan.usable_cap == cap * (1 - margin)
    assert plan.reserved_total == sum(plan.reservations.values(), D(0))
    assert plan.reserved_total <= max(plan.usable_cap, D(0))
    if plan.admitted:
        assert plan.reserved_total <= plan.usable_cap <= plan.cap
    if plan.usable_cap < 0:
        assert plan.admitted == ()

    # --- whole blocks only
    assert len(plan.decisions) == len(blocks)
    assert [decision.block for decision in plan.decisions] == blocks
    # Units that need money hold a reservation; units that cost nothing are listed as free.
    paid_ids, free_ids = set(plan.reservations), set(plan.free_unit_ids)
    assert paid_ids.isdisjoint(free_ids)
    assert len(plan.free_unit_ids) == len(free_ids)
    assert all(amount > 0 for amount in plan.reservations.values())
    admitted_ids = paid_ids | free_ids
    for decision in plan.decisions:
        ids = set(decision.block.unit_ids)
        if decision.admitted:
            assert ids <= admitted_ids  # every unit of the block
        else:
            assert ids.isdisjoint(admitted_ids)  # none of them
    assert admitted_ids == {uid for block in plan.admitted for uid in block.unit_ids}
    assert plan.unit_ids == tuple(uid for block in plan.admitted for uid in block.unit_ids)
    assert set(plan.expected_by_unit) == admitted_ids
    assert plan.needs_authorization == bool(paid_ids)
    assert list(plan.admitted) + list(plan.deferred) == sorted(
        blocks, key=lambda block: (block not in plan.admitted, blocks.index(block))
    )

    # --- amounts come from the cost model
    for block in plan.admitted:
        for item in block.units:
            upper = model.upper(item.group)
            if upper > 0:
                assert plan.reservations[item.unit_id] == upper
            else:
                assert item.unit_id in free_ids
            assert plan.expected_by_unit[item.unit_id] == model.expected(item.group)
    assert plan.expected_total == sum(plan.expected_by_unit.values(), D(0))
    assert plan.expected_total <= plan.reserved_total

    # --- the policy, replayed independently
    running = D(0)
    stopped = False
    for decision in plan.decisions:
        need = reserve_of(decision.block, model)
        assert decision.reserve == need
        if stopped:
            assert decision.outcome is BlockOutcome.AFTER_STOP
        elif running + need <= plan.usable_cap:
            assert decision.outcome is BlockOutcome.ADMITTED
            running += need
        else:
            assert decision.outcome is BlockOutcome.OVER_CAP
            stopped = policy is AdmissionPolicy.PREFIX
    assert running == plan.reserved_total
    if policy is AdmissionPolicy.PREFIX:
        # The admitted blocks are exactly a prefix of the priority order.
        assert list(plan.admitted) == blocks[: len(plan.admitted)]


@PROPERTY
@given(block_lists(), cost_models(), caps, caps, margins, policies)
def test_admission_is_deterministic_and_a_larger_cap_extends_the_prefix(
    blocks: list[Block],
    model: CostModel,
    cap_a: Decimal,
    cap_b: Decimal,
    margin: Decimal,
    policy: AdmissionPolicy,
) -> None:
    low, high = sorted((cap_a, cap_b))
    smaller = admit_blocks(blocks, model, cap=low, safety_margin=margin, policy=policy)
    again = admit_blocks(list(blocks), model, cap=low, safety_margin=margin, policy=policy)
    assert smaller == again
    larger = admit_blocks(blocks, model, cap=high, safety_margin=margin, policy=policy)
    if policy is AdmissionPolicy.PREFIX:
        # More budget only ever extends the admitted prefix.  (First-fit has no such
        # guarantee: a dear early block that now fits can crowd out several cheap ones.)
        assert larger.admitted[: len(smaller.admitted)] == smaller.admitted
        assert len(larger.admitted) >= len(smaller.admitted)


def test_first_fit_with_more_budget_can_admit_fewer_blocks() -> None:
    model = cost_model(cheap=("1", "1"), dear=("10", "10"))
    blocks = [
        Block("t0", 0, (unit("t0", 0, "dear"),)),
        Block("t1", 0, (unit("t1", 0, "cheap"),)),
        Block("t2", 0, (unit("t2", 0, "cheap"),)),
        Block("t3", 0, (unit("t3", 0, "cheap"),)),
    ]
    tight = admit_blocks(
        blocks, model, cap=D("3"), safety_margin=D("0"), policy=AdmissionPolicy.FIRST_FIT
    )
    roomy = admit_blocks(
        blocks, model, cap=D("10"), safety_margin=D("0"), policy=AdmissionPolicy.FIRST_FIT
    )
    assert [block.task for block in tight.admitted] == ["t1", "t2", "t3"]
    assert [block.task for block in roomy.admitted] == ["t0"]


# -------------------------------------------------------------------- plan meets the gate


def test_free_conditions_ride_along_with_their_block_without_a_reservation(ledger: Ledger) -> None:
    # A block of three conditions, one of which (a scripted baseline) calls no paid model.
    model = cost_model(baseline=("0", "0"), haiku=("0.20", "0.50"), opus=("2.00", "4.00"))
    blocks = group_into_blocks(
        design(tasks=3, attempts=1, conditions=("baseline", "haiku", "opus"))
    )
    plan = admit_blocks(blocks, model, cap=D("9"), safety_margin=D("0"))
    assert [block.key for block in plan.admitted] == [("t1", 0), ("t2", 0)]
    assert plan.unit_ids == (
        "t1/a0/baseline",
        "t1/a0/haiku",
        "t1/a0/opus",
        "t2/a0/baseline",
        "t2/a0/haiku",
        "t2/a0/opus",
    )
    assert plan.free_unit_ids == ("t1/a0/baseline", "t2/a0/baseline")
    assert set(plan.reservations) == {"t1/a0/haiku", "t1/a0/opus", "t2/a0/haiku", "t2/a0/opus"}
    assert plan.reserved_total == D("9")
    assert plan.expected_by_unit["t1/a0/baseline"] == 0
    assert plan.needs_authorization

    # The reservations are exactly what the gate accepts (it rejects a zero estimate).
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    record_authorization(
        ledger, experiment="main", limit=D("9"), approved_by="tester", instruction="unit test"
    )
    permit = require_authorization(
        ledger, experiment="main", estimates=plan.reservations, basis=plan.basis
    )
    assert permit.total == D("9")
    assert not permit.covers("t1/a0/baseline")  # free units need, and get, no permit

    # A plan of free units only needs no authorization at all.
    free_only = admit_blocks(
        group_into_blocks([unit("t1", 0, "baseline"), unit("t2", 0, "baseline")]),
        model,
        cap=D("0"),
        safety_margin=D("0"),
    )
    assert len(free_only.admitted) == 2
    assert not free_only.needs_authorization
    assert dict(free_only.reservations) == {}
    assert free_only.free_unit_ids == ("t1/a0/baseline", "t2/a0/baseline")
    # If such a "free" unit does spend, the halting rule fires at once.
    spent = check_plan_spend(free_only, {"t1/a0/baseline": D("0.01")}, HaltingRule(factor=D("5")))
    assert spent.halt


def test_a_plan_sized_from_the_ledger_passes_the_gate_and_no_more(ledger: Ledger) -> None:
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    record_authorization(
        ledger, experiment="main", limit=D("30"), approved_by="tester", instruction="unit test"
    )
    blocks = group_into_blocks(design(tasks=10, attempts=1))
    available = ledger.experiment_balance("main").available
    assert available == D("30")
    plan = admit_blocks(blocks, MODEL, cap=available, safety_margin=D("0.1"))
    assert plan.usable_cap == D("27")
    assert len(plan.admitted) == 6  # 6 x 4.50 = 27.00

    permit = require_authorization(
        ledger, experiment="main", estimates=plan.reservations, basis=plan.basis
    )
    assert permit.total == plan.reserved_total == D("27")
    balance = ledger.experiment_balance("main")
    assert (balance.reserved, balance.headroom) == (D("27"), D("3"))
    # The blocks that were deferred cannot sneak in afterwards.
    rest = admit_blocks(plan.deferred, MODEL, cap=D("1000"), safety_margin=D("0"))
    with pytest.raises(SpendNotAuthorized):
        require_authorization(
            ledger, experiment="main", estimates=rest.reservations, basis=rest.basis
        )
    # Re-planning against the ledger admits nothing more: 3.00 is less than one block.
    replanned = admit_blocks(
        plan.deferred, MODEL, cap=ledger.experiment_balance("main").available, safety_margin=D("0")
    )
    assert replanned.admitted == ()


# ---------------------------------------------------------------------------- halting rule


def test_the_halting_rule_fires_when_spend_runs_ahead_of_the_estimate() -> None:
    rule = HaltingRule(factor=D("1.5"))
    calm = rule.evaluate(actual=D("14.99"), expected=D("10"), completed_units=5)
    assert not calm.halt
    edge = rule.evaluate(actual=D("15"), expected=D("10"), completed_units=5)
    assert not edge.halt  # exactly at the threshold is still within it
    assert edge.threshold == D("15")
    hot = rule.evaluate(actual=D("15.01"), expected=D("10"), completed_units=5)
    assert hot.halt
    assert (hot.actual, hot.expected, hot.threshold, hot.completed_units) == (
        D("15.01"),
        D("10"),
        D("15"),
        5,
    )
    assert "exceeds 1.5 x the expected 10 USD" in hot.reason


def test_the_halting_rule_can_wait_for_a_minimum_number_of_units() -> None:
    rule = HaltingRule(factor=D("2"), min_completed_units=3)
    early = rule.evaluate(actual=D("50"), expected=D("1"), completed_units=2)
    assert not early.halt
    assert "waits for 3" in early.reason
    assert rule.evaluate(actual=D("50"), expected=D("1"), completed_units=3).halt
    assert HaltingRule(factor=D("2")).min_completed_units == 1


def test_any_spend_against_a_zero_estimate_halts() -> None:
    rule = HaltingRule(factor=D("3"))
    assert rule.evaluate(actual=D("0.01"), expected=D("0"), completed_units=1).halt
    assert not rule.evaluate(actual=D("0"), expected=D("0"), completed_units=1).halt
    assert not rule.evaluate(actual=D("0"), expected=D("0"), completed_units=0).halt


@pytest.mark.parametrize(
    "make",
    [
        lambda: HaltingRule(factor=D("0.99")),
        lambda: HaltingRule(factor=D("0")),
        lambda: HaltingRule(factor=1.5),  # type: ignore[arg-type]
        lambda: HaltingRule(factor=D("NaN")),
        lambda: HaltingRule(factor=D("2"), min_completed_units=0),
        lambda: HaltingRule(factor=D("2"), min_completed_units=1.0),  # type: ignore[arg-type]
        lambda: HaltingRule(factor=D("2")).evaluate(
            actual=D("-1"), expected=D("1"), completed_units=1
        ),
        lambda: HaltingRule(factor=D("2")).evaluate(
            actual=D("1"), expected=D("-1"), completed_units=1
        ),
        lambda: HaltingRule(factor=D("2")).evaluate(actual=1.0, expected=D("1"), completed_units=1),  # type: ignore[arg-type]
        lambda: HaltingRule(factor=D("2")).evaluate(
            actual=D("1"), expected=D("1"), completed_units=-1
        ),
    ],
)
def test_halting_rule_inputs_are_validated(make: object) -> None:
    with pytest.raises(SchedulerError):
        make()  # type: ignore[operator]


def test_factor_one_halts_on_any_excess() -> None:
    rule = HaltingRule(factor=D("1"))
    assert not rule.evaluate(actual=D("10"), expected=D("10"), completed_units=4).halt
    assert rule.evaluate(actual=D("10.000001"), expected=D("10"), completed_units=4).halt


def plan_for(tasks: int) -> AdmissionPlan:
    return admit_blocks(
        group_into_blocks(design(tasks=tasks, attempts=1)),
        MODEL,
        cap=D("1000"),
        safety_margin=D("0"),
    )


def test_spend_is_compared_with_the_estimate_of_the_same_finished_units() -> None:
    plan = plan_for(4)
    rule = HaltingRule(factor=D("1.5"), min_completed_units=2)
    nothing = check_plan_spend(plan, {}, rule)
    assert not nothing.halt
    assert (nothing.actual, nothing.expected, nothing.completed_units) == (0, 0, 0)
    # Two opus trials finished: expected 2.00 each, so the threshold is 6.00.
    fine = check_plan_spend(plan, {"t1/a0/opus": D("3.50"), "t2/a0/opus": D("2.50")}, rule)
    assert not fine.halt
    assert (fine.actual, fine.expected, fine.threshold) == (D("6"), D("4"), D("6"))
    ahead = check_plan_spend(plan, {"t1/a0/opus": D("3.50"), "t2/a0/opus": D("2.51")}, rule)
    assert ahead.halt
    # A cheap condition finishing does not hide an expensive one: expected grows only by 0.20.
    mixed = check_plan_spend(
        plan,
        {"t1/a0/opus": D("3.50"), "t2/a0/opus": D("2.51"), "t1/a0/haiku": D("0.20")},
        rule,
    )
    assert mixed.expected == D("4.2")
    assert mixed.threshold == D("6.3")
    assert not mixed.halt  # 6.21 is within 6.30
    with pytest.raises(SchedulerError, match="not an admitted unit"):
        check_plan_spend(plan, {"t9/a0/opus": D("1")}, rule)
    with pytest.raises(SchedulerError, match="negative"):
        check_plan_spend(plan, {"t1/a0/opus": D("-1")}, rule)
    with pytest.raises(SchedulerError):
        check_plan_spend(plan, {"t1/a0/opus": 1.5}, rule)  # type: ignore[dict-item]


@PROPERTY
@given(
    st.integers(min_value=0, max_value=10**7).map(lambda value: D(value) / 1000),
    st.integers(min_value=0, max_value=10**7).map(lambda value: D(value) / 1000),
    st.sampled_from([D("1"), D("1.1"), D("1.5"), D("2"), D("10")]),
    st.integers(min_value=0, max_value=50),
    st.integers(min_value=1, max_value=10),
)
def test_the_halting_rule_is_exactly_its_definition(
    actual: Decimal, expected: Decimal, factor: Decimal, completed: int, minimum: int
) -> None:
    decision = HaltingRule(factor=factor, min_completed_units=minimum).evaluate(
        actual=actual, expected=expected, completed_units=completed
    )
    assert decision.halt == (completed >= minimum and actual > factor * expected)
    assert decision.threshold == factor * expected
