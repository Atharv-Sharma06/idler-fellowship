"""Property tests: whatever the sequence, spend plus reservations never pass the ceiling.

Two properties, each with a clear statement of what it assumes:

* ``worst_case_cost`` is never below the exact cost of any usage that fits the bound it was given
  (every model of the price table, every split of the prompt between uncached, cached and
  cache-write tokens, Haiku's 100,000-token tier included).
* For any sequence of admitted, failed, uncertain and crashed requests, recorded spend plus open
  reservations never exceeds the ceiling, the ledger's open reservations are exactly the requests
  in flight, spend equals the sum of what the model booked, and every refusal is classified
  correctly.  This assumes the provider never bills more than a request's worst case; when it
  does, the gateway books the overrun and halts (``test_uncertain_billing``), which is outside
  the property by design.
"""

from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import EXPERIMENT, TickingClock, make_ledger
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from cascadebench.budget import Ledger, PriceTable, Usage, load_price_table
from cascadebench.gateway import BudgetController, GatewayConfig, Refusal
from cascadebench.gateway.admission import Ticket
from cascadebench.gateway.bounds import dearest_cost, worst_case_cost

D = Decimal
PRICING = Path(__file__).resolve().parents[2] / "configs" / "pricing.toml"
PRICES: PriceTable = load_price_table(PRICING)


def slow(examples: int) -> settings:
    return settings(
        max_examples=examples,
        deadline=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )


# --------------------------------------------------------------------- the worst-case formula


@st.composite
def usages(draw: st.DrawFn) -> tuple[str, int, int, Usage]:
    model = draw(st.sampled_from(PRICES.model_ids))
    bound = draw(
        st.one_of(
            st.integers(0, 2_000_000),
            st.integers(99_000, 101_000),  # around Haiku's 100,000-token tier
            st.sampled_from([0, 1, 99_999, 100_000, 100_001]),
        )
    )
    max_tokens = draw(st.integers(1, 128_000))
    cuts = sorted(draw(st.lists(st.integers(0, bound), min_size=4, max_size=4)))
    fields = [cuts[0], cuts[1] - cuts[0], cuts[2] - cuts[1], cuts[3] - cuts[2]]
    usage = Usage(
        uncached_input_tokens=fields[0],
        cache_read_tokens=fields[1],
        cache_write_5m_tokens=fields[2],
        cache_write_1h_tokens=fields[3],
        output_tokens=draw(st.integers(0, max_tokens)),
    )
    assert usage.prompt_tokens <= bound
    return model, bound, max_tokens, usage


@slow(400)
@given(usages())
def test_the_worst_case_is_never_below_the_exact_cost(
    case: tuple[str, int, int, Usage],
) -> None:
    model, bound, max_tokens, usage = case
    exact = PRICES.request_cost(model, usage)
    worst = dearest_cost(PRICES, model, input_tokens=bound, max_tokens=max_tokens)
    assert exact <= worst
    # The 10 percent margin also covers US-only inference, which multiplies the cost by 1.1, and
    # it is the smallest margin a reservation can carry (the default and the floor are one).
    padded = worst_case_cost(PRICES, model, input_tokens=bound, max_tokens=max_tokens)
    assert exact * D("1.1") <= padded == worst * D("1.1")


@slow(200)
@given(
    st.sampled_from(PRICES.model_ids),
    st.integers(0, 500_000),
    st.integers(0, 500_000),
    st.integers(1, 128_000),
    st.integers(1, 128_000),
)
def test_the_worst_case_never_decreases_with_a_larger_bound(
    model: str, n1: int, n2: int, m1: int, m2: int
) -> None:
    low_n, high_n = sorted((n1, n2))
    low_m, high_m = sorted((m1, m2))
    low = worst_case_cost(PRICES, model, input_tokens=low_n, max_tokens=low_m)
    high = worst_case_cost(PRICES, model, input_tokens=high_n, max_tokens=high_m)
    assert low <= high


def test_the_worst_case_matches_hand_arithmetic() -> None:
    # Opus 5.5: dearest input-side rate is the 1-hour cache write, 8 USD/MTok; output 20 USD/MTok.
    worst = dearest_cost(PRICES, "claude-opus-5-5", input_tokens=10_000, max_tokens=4_000)
    assert worst == (D(10_000) * 8 + D(4_000) * 20) / 1_000_000 == D("0.16")
    # What is reserved is that, times the margin that covers US-only inference (the floor).
    assert worst_case_cost(PRICES, "claude-opus-5-5", input_tokens=10_000, max_tokens=4_000) == D(
        "0.176"
    )
    # Fable 5.2: 16 and 40.
    assert (
        dearest_cost(PRICES, "claude-fable-5-2", input_tokens=1_000, max_tokens=1_000)
        == (D(1_000) * 16 + D(1_000) * 40) / 1_000_000
    )
    # Haiku 5.5 at exactly 100,000 prompt tokens pays the base rates (1-hour write 0.20) ...
    at_threshold = dearest_cost(PRICES, "claude-haiku-5-5", input_tokens=100_000, max_tokens=1_000)
    assert at_threshold == (D(100_000) * D("0.20") + D(1_000) * D("0.50")) / 1_000_000
    # ... one token more can bring the long-prompt tier (1-hour write 1.00, output 2.50) into play.
    above = dearest_cost(PRICES, "claude-haiku-5-5", input_tokens=100_001, max_tokens=1_000)
    assert above == (D(100_001) * D("1.00") + D(1_000) * D("2.50")) / 1_000_000


# ------------------------------------------------------------------ the ledger state machine


class GatewayLedgerMachine(RuleBasedStateMachine):
    """Requests are reserved, settled in every possible way, and sometimes the gateway crashes."""

    def __init__(self) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="gwprop-"))
        self.ceiling = D("2")
        self.ledger = make_ledger(self.dir / "ledger.jsonl", limit="17")
        self.ledger = Ledger(self.dir / "ledger.jsonl", lock_timeout_s=60, clock=TickingClock())
        self.config = GatewayConfig(
            experiment=EXPERIMENT,
            ledger=self.dir / "ledger.jsonl",
            ceiling_usd=self.ceiling,
            per_request_cap_usd=D("1"),
            models=("claude-opus-5-5",),
            api_key_file=self.dir / "unused.key",
            state_dir=self.dir / "run",
        )
        self.session = 0
        self.controller = self.new_controller()
        self.inflight: list[Ticket] = []
        self.spent = D(0)  # the model's own record of what was booked as spent

    def new_controller(self) -> BudgetController:
        self.session += 1
        return BudgetController(
            config=self.config,
            ledger=self.ledger,
            prices=PRICES,
            session=f"s{self.session:07d}",
            sleep=lambda _: None,
        )

    @property
    def reserved(self) -> Decimal:
        return sum((t.reserved for t in self.inflight), D(0))

    @rule(worst=st.decimals(min_value="0.000001", max_value="0.9", places=6))
    def start(self, worst: Decimal) -> None:
        request_id = self.controller.new_request_id()
        try:
            ticket = self.controller.reserve(
                request_id=request_id,
                model="claude-opus-5-5",
                amount=worst,
                input_bound=1000,
                max_tokens=100,
                basis="property test",
            )
        except Refusal as refusal:
            assert refusal.code in ("ceiling_exhausted", "budget_busy"), refusal
            assert self.spent + self.reserved + worst > self.ceiling
            # Final if even an empty gateway would be over the ceiling; contention otherwise.
            assert (refusal.code == "ceiling_exhausted") == (self.spent + worst > self.ceiling)
            assert refusal.retryable == (refusal.code == "budget_busy")
            return
        assert self.spent + self.reserved + worst <= self.ceiling
        self.inflight.append(ticket)

    @precondition(lambda self: bool(self.inflight))
    @rule(
        data=st.data(),
        kind=st.sampled_from(["exact", "exact", "uncertain", "unbilled"]),
        fraction=st.fractions(min_value=0, max_value=1, max_denominator=1000),
    )
    def finish(self, data: st.DataObject, kind: str, fraction: object) -> None:
        index = data.draw(st.integers(0, len(self.inflight) - 1))
        ticket = self.inflight.pop(index)
        if kind == "exact":
            cost = (ticket.reserved * D(fraction.numerator) / D(fraction.denominator)).quantize(  # type: ignore[attr-defined]
                D("0.000001")
            )
            cost = min(cost, ticket.reserved)
            self.controller.settle_exact(ticket, amount=cost, usage=Usage(uncached_input_tokens=1))
            self.spent += cost
        elif kind == "uncertain":
            self.controller.settle_assumed(ticket, reason="property test")
            self.spent += ticket.reserved
        else:
            self.controller.release_unbilled(ticket, reason="property test")

    @rule()
    def crash_and_restart(self) -> None:
        self.controller = self.new_controller()
        recovered = self.controller.recover_dead_sessions()
        assert sum((unit.amount for unit in recovered), D(0)) == self.reserved
        self.spent += self.reserved
        self.inflight.clear()

    @invariant()
    def the_ceiling_holds_and_the_books_match(self) -> None:
        state = self.ledger.state()
        assert state.total.spent + state.total.reserved <= self.ceiling
        assert state.total.spent == self.spent
        assert state.total.reserved == self.reserved
        assert state.experiment(EXPERIMENT).overrun == 0

    def teardown(self) -> None:
        assert self.ledger.verify().ok
        shutil.rmtree(self.dir, ignore_errors=True)


GatewayLedgerMachine.TestCase.settings = settings(
    max_examples=40,
    stateful_step_count=30,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
TestGatewayLedger = GatewayLedgerMachine.TestCase


@pytest.mark.parametrize("worst", ["0.5", "1.0", "1.999999", "2"])
def test_boundary_reservations_against_a_ceiling_of_two(tmp_path: Path, worst: str) -> None:
    ledger = make_ledger(tmp_path / "l.jsonl")
    config = GatewayConfig(
        experiment=EXPERIMENT,
        ledger=tmp_path / "l.jsonl",
        ceiling_usd=D("2"),
        per_request_cap_usd=D("2"),
        models=("claude-opus-5-5",),
        api_key_file=tmp_path / "k",
        state_dir=tmp_path / "run",
    )
    controller = BudgetController(config=config, ledger=ledger, prices=PRICES, session="boundary")
    ticket = controller.reserve(
        request_id=controller.new_request_id(),
        model="claude-opus-5-5",
        amount=D(worst),
        input_bound=1,
        max_tokens=1,
        basis="boundary",
    )
    assert ticket.reserved == D(worst) <= D(2)
