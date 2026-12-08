"""Budget control for paid evaluation runs.

The package exists so that money cannot be spent by accident and so that every
dollar leaves an auditable record.  It never opens a network connection and
never reads an API key or any other credential; it only decides, estimates and
records.

Modules
-------
``pricing``
    :class:`PriceTable` loaded from ``configs/pricing.toml``, :class:`Usage`,
    and exact cost arithmetic.  An unknown model is an error, never zero.
``ledger``
    :class:`Ledger`: an append-only, hash-chained JSON-lines file, safe under
    concurrent writers and crashes.  Entry kinds: grant, authorization,
    reservation, spend, release, adjustment.
``gate``
    :func:`require_authorization`, which every paid code path must call first,
    and :func:`record_authorization`, the only way an approval enters the
    ledger (and only ever on the user's explicit instruction).
``ceiling``
    The rules behind :meth:`Ledger.reserve_under_ceiling`: a reservation that
    also respects an absolute ceiling over the whole ledger and limits on
    groups of units (for example one trial), decided in the ledger's own
    critical section, with refusals that say whether waiting could help.
``estimator``
    Per-trial cost estimates from pilot observations, or from stated token
    assumptions that are labelled as assumptions.
``scheduler``
    :func:`admit_blocks`: whole-block admission under a cap, and
    :class:`HaltingRule`.

Money is :class:`decimal.Decimal` everywhere; floats are rejected.  Pure logic
(``money``, ``pricing`` except its one file reader, ``entries``, ``chain``,
``accounting``, ``estimator``, ``scheduler``) is separate from file I/O
(``ledger`` and :func:`load_price_table`).

Typical flow::

    table = load_price_table(default_pricing_path())
    ledger = Ledger("path/to/ledger.jsonl")

    # Once, and only because the user said so:
    #   ledger.grant(amount=Decimal("200"), source="...", ref="...")
    #   record_authorization(ledger, experiment="pilot-1", limit=Decimal("20"),
    #                        approved_by="...", instruction="...")

    # Costs observed in an earlier pilot, read back from the ledger:
    observations = observations_from_ledger(
        ledger.entries(), experiment="pilot-1", groups=group_of_each_pilot_unit
    )
    model = CostModel(estimate_from_pilot(observations))
    plan = admit_blocks(
        group_into_blocks(units),
        model,
        cap=ledger.experiment_balance("main-1").available,
        safety_margin=Decimal("0.15"),
    )
    if plan.needs_authorization:
        permit = require_authorization(
            ledger,
            experiment="main-1",
            estimates=plan.reservations,
            basis=plan.basis,
            dry_run=dry_run,
        )
    # ... run each admitted unit with permit.cap_for(unit_id) as its cost cap
    # (units in plan.free_unit_ids need no permit), then ledger.settle(...)
    # and check_plan_spend(plan, actual_by_unit, HaltingRule(factor=...)).
"""

from __future__ import annotations

from cascadebench.budget.accounting import (
    Balance,
    ExperimentBalance,
    GateDecision,
    LedgerState,
    UnitBalance,
    VerificationReport,
    verify_ledger,
)
from cascadebench.budget.ceiling import (
    DenialKind,
    GroupDenial,
    GroupLimit,
    GroupTotals,
    ReservationDenied,
    group_totals,
)
from cascadebench.budget.chain import EMPTY_HEAD, Head
from cascadebench.budget.entries import (
    GENESIS_HASH,
    Adjustment,
    Authorization,
    CostSource,
    Entry,
    EntryBody,
    EntryKind,
    Grant,
    Release,
    Reservation,
    Spend,
)
from cascadebench.budget.errors import (
    BudgetError,
    EstimateError,
    LedgerAnchorError,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerError,
    LedgerInvariantError,
    LedgerLockTimeout,
    MissingEstimateError,
    MoneyError,
    PriceTableError,
    SchedulerError,
    SpendNotAuthorized,
    StalePriceTableError,
    TierAmbiguityError,
    UnknownModelError,
)
from cascadebench.budget.estimator import (
    ASSUMPTION_LABEL,
    DEFAULT_QUANTILES,
    DEFAULT_UPPER_QUANTILE,
    AgentLoopAssumption,
    CostModel,
    EstimateBasis,
    GroupEstimate,
    Observation,
    PlanEstimate,
    PlanLine,
    estimate_from_assumptions,
    estimate_from_pilot,
    estimate_from_usages,
    estimate_plan,
    observations_from_ledger,
)
from cascadebench.budget.gate import (
    SpendPermit,
    check_spend,
    record_authorization,
    require_authorization,
    require_job_reservation,
    require_reservation,
    revoke_authorization,
)
from cascadebench.budget.ledger import AnchorFault, Ledger, LedgerView
from cascadebench.budget.money import loads_exact, money_str, to_money
from cascadebench.budget.pricing import (
    CostBounds,
    ModelPrice,
    PriceTable,
    PromptTier,
    Rate,
    RateCard,
    UnmodelledCharge,
    Usage,
    default_pricing_path,
    load_price_table,
)
from cascadebench.budget.scheduler import (
    AdmissionPlan,
    AdmissionPolicy,
    Block,
    BlockDecision,
    BlockOutcome,
    HaltDecision,
    HaltingRule,
    WorkUnit,
    admit_blocks,
    check_plan_spend,
    group_into_blocks,
)

__all__ = [
    "ASSUMPTION_LABEL",
    "DEFAULT_QUANTILES",
    "DEFAULT_UPPER_QUANTILE",
    "EMPTY_HEAD",
    "GENESIS_HASH",
    "Adjustment",
    "AdmissionPlan",
    "AdmissionPolicy",
    "AgentLoopAssumption",
    "AnchorFault",
    "Authorization",
    "Balance",
    "Block",
    "BlockDecision",
    "BlockOutcome",
    "BudgetError",
    "CostBounds",
    "CostModel",
    "CostSource",
    "DenialKind",
    "Entry",
    "EntryBody",
    "EntryKind",
    "EstimateBasis",
    "EstimateError",
    "ExperimentBalance",
    "GateDecision",
    "Grant",
    "GroupDenial",
    "GroupEstimate",
    "GroupLimit",
    "GroupTotals",
    "HaltDecision",
    "HaltingRule",
    "Head",
    "Ledger",
    "LedgerAnchorError",
    "LedgerCorruptError",
    "LedgerEntryError",
    "LedgerError",
    "LedgerInvariantError",
    "LedgerLockTimeout",
    "LedgerState",
    "LedgerView",
    "MissingEstimateError",
    "ModelPrice",
    "MoneyError",
    "Observation",
    "PlanEstimate",
    "PlanLine",
    "PriceTable",
    "PriceTableError",
    "PromptTier",
    "Rate",
    "RateCard",
    "Release",
    "Reservation",
    "ReservationDenied",
    "SchedulerError",
    "Spend",
    "SpendNotAuthorized",
    "SpendPermit",
    "StalePriceTableError",
    "TierAmbiguityError",
    "UnitBalance",
    "UnknownModelError",
    "UnmodelledCharge",
    "Usage",
    "VerificationReport",
    "WorkUnit",
    "admit_blocks",
    "check_plan_spend",
    "check_spend",
    "default_pricing_path",
    "estimate_from_assumptions",
    "estimate_from_pilot",
    "estimate_from_usages",
    "estimate_plan",
    "group_into_blocks",
    "group_totals",
    "load_price_table",
    "loads_exact",
    "money_str",
    "observations_from_ledger",
    "record_authorization",
    "require_authorization",
    "require_job_reservation",
    "require_reservation",
    "revoke_authorization",
    "to_money",
    "verify_ledger",
]
