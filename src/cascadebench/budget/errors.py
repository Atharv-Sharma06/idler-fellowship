"""Exceptions raised by :mod:`cascadebench.budget`.

Every error raised on purpose by this package derives from :class:`BudgetError`,
so a caller can stop all spending with a single ``except BudgetError``.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

__all__ = [
    "BudgetError",
    "EstimateError",
    "LedgerAnchorError",
    "LedgerCorruptError",
    "LedgerEntryError",
    "LedgerError",
    "LedgerInvariantError",
    "LedgerLockTimeout",
    "MissingEstimateError",
    "MoneyError",
    "PriceTableError",
    "SchedulerError",
    "SpendNotAuthorized",
    "StalePriceTableError",
    "TierAmbiguityError",
    "UnknownModelError",
]


class BudgetError(Exception):
    """Base class for every error raised by the budget package."""


class MoneyError(BudgetError, ValueError):
    """A monetary value is not an exact, finite decimal (for example it is a float)."""


class PriceTableError(BudgetError, ValueError):
    """The pricing file lacks a field, has an unknown field, or holds an invalid value."""


class StalePriceTableError(BudgetError):
    """The price table is older than the caller allows."""


class UnknownModelError(BudgetError, LookupError):
    """The price table has no entry for a model.

    An unknown model is always an error.  It is never priced at zero.
    """

    def __init__(self, model: str, known: Sequence[str]) -> None:
        self.model = model
        self.known = tuple(known)
        listing = ", ".join(self.known) if self.known else "(the table is empty)"
        super().__init__(
            f"no price for model {model!r}; it is not priced at zero. Known model ids: {listing}"
        )


class TierAmbiguityError(BudgetError, ValueError):
    """Summed usage cannot be priced exactly on a model with a prompt-length tier.

    The tier applies per request, and a sum over several requests no longer
    says how long each prompt was.  ``lower`` and ``upper`` bound the true cost.
    """

    def __init__(self, model: str, lower: Decimal, upper: Decimal) -> None:
        self.model = model
        self.lower = lower
        self.upper = upper
        super().__init__(
            f"usage summed over several requests cannot be priced exactly for {model!r}: its "
            f"prices depend on the prompt length of each request. The cost lies between {lower} "
            f"and {upper} USD. Price each request on its own, or ask for a bound explicitly."
        )


class LedgerError(BudgetError):
    """Base class for ledger problems."""


class LedgerCorruptError(LedgerError):
    """The ledger file fails verification: bad format, broken hash chain, or truncation."""

    def __init__(self, message: str, problems: Sequence[str] = ()) -> None:
        self.problems = tuple(problems) if problems else (message,)
        super().__init__(message)


class LedgerAnchorError(LedgerError):
    """The head anchor cannot be written, so it lags behind the ledger.

    The ledger itself is sound: every entry that was appended is committed.  What lags is the
    record that would reveal a ledger cut back to an earlier state, so the last entries are not yet
    protected against that.  A writer that takes on new spending should wait until the anchor can
    be written (:meth:`~cascadebench.budget.Ledger.sync_anchor`).  ``why`` says what failed.
    """

    def __init__(self, message: str, why: str = "") -> None:
        self.why = why or message
        super().__init__(message)


class LedgerInvariantError(LedgerError, ValueError):
    """An entry breaks an accounting rule (for example it releases more than is reserved)."""


class LedgerEntryError(LedgerError, ValueError):
    """An entry has a missing, mistyped or out-of-range field."""


class LedgerLockTimeout(LedgerError, TimeoutError):
    """The ledger lock could not be acquired in time."""


class SpendNotAuthorized(BudgetError):
    """The gate refused a paid action.

    Raised when the ledger holds no authorization for the experiment, when the
    authorization has too little headroom, or when the available balance does
    not cover the estimate.  ``reasons`` lists every failed condition.
    """

    def __init__(self, experiment: str, requested: Decimal, reasons: Sequence[str]) -> None:
        self.experiment = experiment
        self.requested = requested
        self.reasons = tuple(reasons)
        detail = "; ".join(self.reasons) if self.reasons else "no reason recorded"
        super().__init__(
            f"spend of {requested} USD is not authorized for experiment {experiment!r}: {detail}"
        )


class EstimateError(BudgetError, ValueError):
    """A cost estimate was requested with invalid or inconsistent inputs."""


class MissingEstimateError(BudgetError, LookupError):
    """The cost model has no estimate for a group.  Never treated as a zero cost."""

    def __init__(self, group: str, known: Sequence[str]) -> None:
        self.group = group
        self.known = tuple(known)
        listing = ", ".join(self.known) if self.known else "(none)"
        super().__init__(
            f"no cost estimate for group {group!r}; it is not costed at zero. "
            f"Groups with an estimate: {listing}"
        )


class SchedulerError(BudgetError, ValueError):
    """Work units or blocks are malformed, or a scheduler parameter is out of range."""
