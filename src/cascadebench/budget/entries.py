"""Ledger entries and their canonical, hash-chained encoding.  Pure; no I/O.

Entry kinds
-----------
``grant``
    Credit made available, for example a prepaid balance the account owner
    confirmed.  ``ref`` identifies the grant; the same ``ref`` cannot be granted
    twice.
``authorization``
    The user approved spending up to ``limit`` USD *in total* on one named
    experiment.  A later authorization for the same experiment replaces the
    limit (it does not add to it); a limit of zero revokes the approval.
``reservation``
    A worst-case estimate set aside for specific work units before they run.
``spend``
    The actual cost of a unit: amount, model, token usage, and where the number
    came from (``source`` and ``source_ref``).  A spend consumes the unit's open
    reservation first.
``release``
    Unused reservation handed back.
``adjustment``
    A signed correction to recorded spend after comparing the ledger with the
    provider's own figure.

Encoding
--------
One entry is one line of ASCII JSON followed by ``\\n``.  The JSON object has
exactly the keys ``v`` (schema version, ``1``), ``seq`` (1 for the first entry,
then +1 per entry), ``ts`` (UTC, ``YYYY-MM-DDTHH:MM:SS.ffffffZ``), ``prev``,
``kind``, ``body`` and ``hash``.

*Canonical form.*  Keys sorted, separators ``,`` and ``:`` with no spaces,
non-ASCII characters escaped.  Every amount is a string in plain decimal
notation without trailing zeros; token counts are JSON integers.  No JSON
number with a fraction or exponent appears anywhere, so no reader can produce
a float.

*Hash chain.*  ``hash`` is the lowercase hex SHA-256 of the bytes
``b"cascadebench.budget.ledger.v1\\n"`` followed by the canonical JSON of the
object without its ``hash`` key.  ``prev`` is the ``hash`` of the previous
entry, or 64 zeros for the first entry.  Changing, removing, reordering or
inserting any entry therefore breaks either an entry's own hash or the next
entry's ``prev``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, ClassVar, Final

from cascadebench.budget.errors import LedgerCorruptError, LedgerEntryError, MoneyError
from cascadebench.budget.money import canonical, exact_sub, exact_sum, money_str, to_money
from cascadebench.budget.pricing import Usage

__all__ = [
    "GENESIS_HASH",
    "LEDGER_SCHEMA_VERSION",
    "Adjustment",
    "Authorization",
    "CostSource",
    "Entry",
    "EntryBody",
    "EntryKind",
    "Grant",
    "Release",
    "Reservation",
    "Spend",
    "canonical_json",
    "decode_line",
    "entry_hash",
    "format_ts",
    "parse_cost_source",
    "parse_ts",
    "seal",
]

LEDGER_SCHEMA_VERSION: Final = 1
#: ``prev`` of the first entry.
GENESIS_HASH: Final = "0" * 64

_HASH_DOMAIN: Final = b"cascadebench.budget.ledger.v1\n"
_HEX64: Final = re.compile(r"[0-9a-f]{64}")
_TIMESTAMP: Final = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{6})Z"
)
_MAX_NAME: Final = 200
_MAX_TEXT: Final = 10_000
_ENTRY_KEYS: Final = ("v", "seq", "ts", "prev", "kind", "body", "hash")


class EntryKind(StrEnum):
    """The six kinds of ledger entry."""

    GRANT = "grant"
    AUTHORIZATION = "authorization"
    RESERVATION = "reservation"
    SPEND = "spend"
    RELEASE = "release"
    ADJUSTMENT = "adjustment"


class CostSource(StrEnum):
    """Where a spend amount came from."""

    #: Claude Code's own client-side total (Harbor records it as ``claude_code_estimate``).
    CLAUDE_CODE_ESTIMATE = "claude_code_estimate"
    #: Harbor's fallback estimate from the litellm price table (``litellm_estimate``).
    LITELLM_ESTIMATE = "litellm_estimate"
    #: Token usage multiplied by this package's price table.
    PRICE_TABLE = "price_table"
    #: A figure a person read in the provider's console.
    PROVIDER_CONSOLE = "provider_console"
    #: A figure returned by the provider's usage or cost API.
    PROVIDER_API = "provider_api"
    #: No measurement exists; the reservation is booked as spent until reconciled.
    ASSUMED_WORST_CASE = "assumed_worst_case"
    #: Any other origin; the entry's note must explain it.
    OTHER = "other"


def parse_cost_source(value: object) -> CostSource:
    """Return ``value`` as a :class:`CostSource`; accepts a member or its string value."""
    try:
        return CostSource(value)
    except ValueError:
        known = ", ".join(member.value for member in CostSource)
        raise LedgerEntryError(f"unknown cost source {value!r}; expected one of: {known}") from None


# --------------------------------------------------------------------------- field checks


def _name(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise LedgerEntryError(f"{what} must be a string, not {type(value).__name__}")
    if not value:
        raise LedgerEntryError(f"{what} must not be empty")
    if len(value) > _MAX_NAME:
        raise LedgerEntryError(f"{what} is longer than {_MAX_NAME} characters")
    if value != value.strip():
        raise LedgerEntryError(f"{what} must not start or end with white space: {value!r}")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise LedgerEntryError(f"{what} must not contain control characters: {value!r}")
    return value


def _text(value: object, what: str, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise LedgerEntryError(f"{what} must be a string, not {type(value).__name__}")
    if len(value) > _MAX_TEXT:
        raise LedgerEntryError(f"{what} is longer than {_MAX_TEXT} characters")
    if required and not value.strip():
        raise LedgerEntryError(f"{what} must not be empty")
    return value


def _amount(value: object, what: str) -> Decimal:
    try:
        return canonical(to_money(value, what=what))
    except MoneyError as exc:
        raise LedgerEntryError(str(exc)) from exc


def _unit_amounts(value: object, what: str) -> Mapping[str, Decimal]:
    if not isinstance(value, Mapping) or not value:
        raise LedgerEntryError(f"{what} must be a non-empty mapping of unit id to amount")
    for unit in value:
        _name(unit, f"unit id in {what}")
    amounts: dict[str, Decimal] = {}
    for unit in sorted(value):
        amount = _amount(value[unit], f"{what}[{unit!r}]")
        if amount <= 0:
            raise LedgerEntryError(f"{what}[{unit!r}] must be positive, got {amount}")
        amounts[unit] = amount
    return MappingProxyType(amounts)


def _record(record: object, where: str, keys: tuple[str, ...]) -> dict[str, Any]:
    if type(record) is not dict:
        raise LedgerEntryError(f"{where} must be a JSON object")
    missing = sorted(set(keys) - set(record))
    extra = sorted(set(record) - set(keys))
    if missing or extra:
        raise LedgerEntryError(f"{where}: missing keys {missing}, unexpected keys {extra}")
    return record


def _stored_amount(record: Mapping[str, Any], key: str, where: str) -> Decimal:
    value = record[key]
    if type(value) is not str:
        raise LedgerEntryError(f"{where}.{key} must be a decimal string")
    return _amount(value, f"{where}.{key}")


def _stored_units(record: Mapping[str, Any], where: str) -> dict[str, Decimal]:
    raw = record["units"]
    if type(raw) is not dict:
        raise LedgerEntryError(f"{where}.units must be a JSON object")
    return {unit: _stored_amount(raw, unit, f"{where}.units") for unit in raw}


def _units_record(units: Mapping[str, Decimal]) -> dict[str, str]:
    return {unit: money_str(amount) for unit, amount in units.items()}


# --------------------------------------------------------------------------- entry bodies


@dataclass(frozen=True, slots=True)
class Grant:
    """Credit made available.  ``ref`` must be unique among grants."""

    amount: Decimal
    source: str
    ref: str
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.GRANT
    _KEYS: ClassVar[tuple[str, ...]] = ("amount", "source", "ref", "note")

    def __post_init__(self) -> None:
        amount = _amount(self.amount, "grant amount")
        if amount <= 0:
            raise LedgerEntryError(f"grant amount must be positive, got {amount}")
        object.__setattr__(self, "amount", amount)
        _text(self.source, "grant source", required=True)
        _name(self.ref, "grant ref")
        _text(self.note, "note")

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "amount": money_str(self.amount),
            "source": self.source,
            "ref": self.ref,
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Grant:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "grant", cls._KEYS)
        return cls(
            amount=_stored_amount(data, "amount", "grant"),
            source=data["source"],
            ref=data["ref"],
            note=data["note"],
        )


@dataclass(frozen=True, slots=True)
class Authorization:
    """The user's approval to spend up to ``limit`` USD in total on ``experiment``.

    The most recent authorization for an experiment replaces earlier ones.
    """

    experiment: str
    limit: Decimal
    approved_by: str
    instruction: str
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.AUTHORIZATION
    _KEYS: ClassVar[tuple[str, ...]] = ("experiment", "limit", "approved_by", "instruction", "note")

    def __post_init__(self) -> None:
        _name(self.experiment, "experiment")
        limit = _amount(self.limit, "authorization limit")
        if limit < 0:
            raise LedgerEntryError(f"authorization limit must not be negative, got {limit}")
        object.__setattr__(self, "limit", limit)
        _text(self.approved_by, "approved_by", required=True)
        _text(self.instruction, "instruction", required=True)
        _text(self.note, "note")

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "experiment": self.experiment,
            "limit": money_str(self.limit),
            "approved_by": self.approved_by,
            "instruction": self.instruction,
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Authorization:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "authorization", cls._KEYS)
        return cls(
            experiment=data["experiment"],
            limit=_stored_amount(data, "limit", "authorization"),
            approved_by=data["approved_by"],
            instruction=data["instruction"],
            note=data["note"],
        )


@dataclass(frozen=True, slots=True)
class Reservation:
    """Worst-case estimates set aside for work units of one experiment."""

    experiment: str
    units: Mapping[str, Decimal]
    basis: str
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.RESERVATION
    _KEYS: ClassVar[tuple[str, ...]] = ("experiment", "units", "basis", "note")

    def __post_init__(self) -> None:
        _name(self.experiment, "experiment")
        object.__setattr__(self, "units", _unit_amounts(self.units, "reservation units"))
        _text(self.basis, "reservation basis", required=True)
        _text(self.note, "note")

    @property
    def amount(self) -> Decimal:
        """Total reserved by this entry."""
        return canonical(exact_sum(self.units.values()))

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "experiment": self.experiment,
            "units": _units_record(self.units),
            "basis": self.basis,
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Reservation:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "reservation", cls._KEYS)
        return cls(
            experiment=data["experiment"],
            units=_stored_units(data, "reservation"),
            basis=data["basis"],
            note=data["note"],
        )


@dataclass(frozen=True, slots=True)
class Spend:
    """The actual cost of one unit on one model.

    ``source`` says what kind of number ``amount`` is and ``source_ref`` points
    at the evidence (for example the trial's result file).  The combination
    ``(experiment, unit, model, source_ref)`` can be recorded only once, so
    recording the same result twice is refused instead of double counted.
    ``usage`` holds the unit's token totals for ``model`` when they are known.
    """

    experiment: str
    unit: str
    amount: Decimal
    model: str
    source: CostSource
    source_ref: str
    usage: Usage | None = None
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.SPEND
    _KEYS: ClassVar[tuple[str, ...]] = (
        "experiment",
        "unit",
        "amount",
        "model",
        "source",
        "source_ref",
        "usage",
        "note",
    )

    def __post_init__(self) -> None:
        _name(self.experiment, "experiment")
        _name(self.unit, "unit id")
        amount = _amount(self.amount, "spend amount")
        if amount < 0:
            raise LedgerEntryError(f"spend amount must not be negative, got {amount}")
        object.__setattr__(self, "amount", amount)
        _name(self.model, "model")
        source = parse_cost_source(self.source)
        object.__setattr__(self, "source", source)
        _name(self.source_ref, "source_ref")
        if self.usage is not None and not isinstance(self.usage, Usage):
            raise LedgerEntryError("usage must be a Usage or None")
        _text(self.note, "note", required=source is CostSource.OTHER)

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "experiment": self.experiment,
            "unit": self.unit,
            "amount": money_str(self.amount),
            "model": self.model,
            "source": self.source.value,
            "source_ref": self.source_ref,
            "usage": None if self.usage is None else self.usage.to_record(),
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Spend:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "spend", cls._KEYS)
        if type(data["source"]) is not str:
            raise LedgerEntryError("spend.source must be a string")
        raw_usage = data["usage"]
        try:
            usage = None if raw_usage is None else Usage.from_record(raw_usage)
        except (TypeError, ValueError) as exc:
            raise LedgerEntryError(f"spend.usage: {exc}") from exc
        return cls(
            experiment=data["experiment"],
            unit=data["unit"],
            amount=_stored_amount(data, "amount", "spend"),
            model=data["model"],
            source=data["source"],  # validated and converted in __post_init__
            source_ref=data["source_ref"],
            usage=usage,
            note=data["note"],
        )


@dataclass(frozen=True, slots=True)
class Release:
    """Unused reservation returned, per unit."""

    experiment: str
    units: Mapping[str, Decimal]
    reason: str
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.RELEASE
    _KEYS: ClassVar[tuple[str, ...]] = ("experiment", "units", "reason", "note")

    def __post_init__(self) -> None:
        _name(self.experiment, "experiment")
        object.__setattr__(self, "units", _unit_amounts(self.units, "release units"))
        _text(self.reason, "release reason", required=True)
        _text(self.note, "note")

    @property
    def amount(self) -> Decimal:
        """Total released by this entry."""
        return canonical(exact_sum(self.units.values()))

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "experiment": self.experiment,
            "units": _units_record(self.units),
            "reason": self.reason,
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Release:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "release", cls._KEYS)
        return cls(
            experiment=data["experiment"],
            units=_stored_units(data, "release"),
            reason=data["reason"],
            note=data["note"],
        )


@dataclass(frozen=True, slots=True)
class Adjustment:
    """A signed correction to recorded spend, from a manual reconciliation.

    ``amount`` is added to spend: positive when the provider charged more than
    the ledger recorded, negative when it charged less, zero when the two agree
    (a zero adjustment documents a successful reconciliation).  When the two
    compared figures are given, ``amount`` must equal ``provider_figure -
    ledger_figure``.  ``experiment`` is ``None`` for a correction that cannot be
    attributed to one experiment; it then changes only the total balance.
    """

    amount: Decimal
    reason: str
    evidence: str
    experiment: str | None = None
    provider_figure: Decimal | None = None
    ledger_figure: Decimal | None = None
    note: str = ""
    kind: ClassVar[EntryKind] = EntryKind.ADJUSTMENT
    _KEYS: ClassVar[tuple[str, ...]] = (
        "amount",
        "reason",
        "evidence",
        "experiment",
        "provider_figure",
        "ledger_figure",
        "note",
    )

    def __post_init__(self) -> None:
        amount = _amount(self.amount, "adjustment amount")
        object.__setattr__(self, "amount", amount)
        _text(self.reason, "adjustment reason", required=True)
        _text(self.evidence, "adjustment evidence", required=True)
        if self.experiment is not None:
            _name(self.experiment, "experiment")
        if (self.provider_figure is None) != (self.ledger_figure is None):
            raise LedgerEntryError(
                "provider_figure and ledger_figure must be given together or not at all"
            )
        if self.provider_figure is not None and self.ledger_figure is not None:
            provider = _amount(self.provider_figure, "provider_figure")
            ledger = _amount(self.ledger_figure, "ledger_figure")
            object.__setattr__(self, "provider_figure", provider)
            object.__setattr__(self, "ledger_figure", ledger)
            if exact_sub(provider, ledger) != amount:
                raise LedgerEntryError(
                    f"adjustment amount {amount} is not provider_figure - ledger_figure "
                    f"({provider} - {ledger})"
                )
        _text(self.note, "note")

    def to_record(self) -> dict[str, Any]:
        """Return the JSON-ready body: amounts as canonical strings."""
        return {
            "amount": money_str(self.amount),
            "reason": self.reason,
            "evidence": self.evidence,
            "experiment": self.experiment,
            "provider_figure": _optional_money_str(self.provider_figure),
            "ledger_figure": _optional_money_str(self.ledger_figure),
            "note": self.note,
        }

    @classmethod
    def from_record(cls, record: object) -> Adjustment:
        """Rebuild the body from its stored form; any deviation is an error."""
        data = _record(record, "adjustment", cls._KEYS)
        return cls(
            amount=_stored_amount(data, "amount", "adjustment"),
            reason=data["reason"],
            evidence=data["evidence"],
            experiment=data["experiment"],
            provider_figure=_optional_stored_amount(data, "provider_figure", "adjustment"),
            ledger_figure=_optional_stored_amount(data, "ledger_figure", "adjustment"),
            note=data["note"],
        )


def _optional_money_str(value: Decimal | None) -> str | None:
    return None if value is None else money_str(value)


def _optional_stored_amount(record: Mapping[str, Any], key: str, where: str) -> Decimal | None:
    return None if record[key] is None else _stored_amount(record, key, where)


EntryBody = Grant | Authorization | Reservation | Spend | Release | Adjustment

_BODY_TYPES: Final[Mapping[str, type[Any]]] = MappingProxyType(
    {
        EntryKind.GRANT.value: Grant,
        EntryKind.AUTHORIZATION.value: Authorization,
        EntryKind.RESERVATION.value: Reservation,
        EntryKind.SPEND.value: Spend,
        EntryKind.RELEASE.value: Release,
        EntryKind.ADJUSTMENT.value: Adjustment,
    }
)


# --------------------------------------------------------------------------- encoding


def format_ts(ts: datetime) -> str:
    if not isinstance(ts, datetime) or ts.tzinfo is None or ts.utcoffset() is None:
        raise LedgerEntryError("entry timestamp must be a timezone-aware datetime")
    utc = ts.astimezone(UTC)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}.{utc.microsecond:06d}Z"
    )


def parse_ts(text: object) -> datetime:
    if type(text) is not str:
        raise LedgerEntryError("ts must be a string")
    match = _TIMESTAMP.fullmatch(text)
    if match is None:
        raise LedgerEntryError(f"ts is not in the form YYYY-MM-DDTHH:MM:SS.ffffffZ: {text!r}")
    year, month, day, hour, minute, second, micro = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=UTC)
    except ValueError as exc:
        raise LedgerEntryError(f"ts is not a valid time: {text!r}") from exc


def canonical_json(value: object) -> bytes:
    """Return the canonical ASCII JSON encoding of ``value``."""
    try:
        text = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        raise LedgerEntryError(f"value cannot be written as canonical JSON: {exc}") from exc
    return text.encode("ascii")


def entry_hash(unsigned_record: Mapping[str, Any]) -> str:
    """Return the chain hash of an entry record that has no ``hash`` key."""
    if "hash" in unsigned_record:
        raise LedgerEntryError("the record to hash must not contain a 'hash' key")
    return hashlib.sha256(_HASH_DOMAIN + canonical_json(unsigned_record)).hexdigest()


def _hex64(value: object, what: str) -> str:
    if type(value) is not str or _HEX64.fullmatch(value) is None:
        raise LedgerEntryError(f"{what} must be 64 lowercase hex digits")
    return value


@dataclass(frozen=True, slots=True)
class Entry:
    """One sealed ledger entry: a body plus its position in the hash chain."""

    seq: int
    ts: datetime
    prev: str
    hash: str
    body: EntryBody

    def __post_init__(self) -> None:
        if type(self.seq) is not int or self.seq < 1:
            raise LedgerEntryError(f"seq must be a positive int, got {self.seq!r}")
        format_ts(self.ts)
        object.__setattr__(self, "ts", self.ts.astimezone(UTC))
        _hex64(self.prev, "prev")
        _hex64(self.hash, "hash")
        if not isinstance(self.body, tuple(_BODY_TYPES.values())):
            raise LedgerEntryError(
                f"body must be a ledger entry body, not {type(self.body).__name__}"
            )

    @property
    def kind(self) -> EntryKind:
        """The kind of this entry's body."""
        return self.body.kind

    def unsigned_record(self) -> dict[str, Any]:
        """Return the JSON-ready record without the ``hash`` key (the hashed content)."""
        return {
            "v": LEDGER_SCHEMA_VERSION,
            "seq": self.seq,
            "ts": format_ts(self.ts),
            "prev": self.prev,
            "kind": self.body.kind.value,
            "body": self.body.to_record(),
        }

    def to_record(self) -> dict[str, Any]:
        """Return the full JSON-ready record."""
        record = self.unsigned_record()
        record["hash"] = self.hash
        return record

    def to_line(self) -> bytes:
        """Return the canonical line for this entry, without the trailing newline."""
        return canonical_json(self.to_record())

    def expected_hash(self) -> str:
        """Recompute the hash from the content."""
        return entry_hash(self.unsigned_record())


def seal(*, seq: int, ts: datetime, prev: str, body: EntryBody) -> Entry:
    """Chain ``body`` after the entry whose hash is ``prev`` and compute its hash."""
    draft = Entry(seq=seq, ts=ts, prev=prev, hash=GENESIS_HASH, body=body)
    return Entry(seq=seq, ts=draft.ts, prev=prev, hash=draft.expected_hash(), body=body)


def _no_float(text: str) -> Any:
    raise ValueError(f"number {text!r} has a fraction or exponent; amounts must be strings")


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


def _entry_from_record(record: object) -> Entry:
    data = _record(record, "entry", _ENTRY_KEYS)
    if type(data["v"]) is not int or data["v"] != LEDGER_SCHEMA_VERSION:
        raise LedgerEntryError(
            f"unsupported entry version {data['v']!r}; this code reads version "
            f"{LEDGER_SCHEMA_VERSION}"
        )
    kind = data["kind"]
    if type(kind) is not str or kind not in _BODY_TYPES:
        raise LedgerEntryError(f"unknown entry kind {kind!r}")
    body = _BODY_TYPES[kind].from_record(data["body"])
    return Entry(
        seq=data["seq"],
        ts=parse_ts(data["ts"]),
        prev=_hex64(data["prev"], "prev"),
        hash=_hex64(data["hash"], "hash"),
        body=body,
    )


def decode_line(raw: bytes) -> Entry:
    """Parse and check one ledger line (without its newline).

    Raises :class:`~cascadebench.budget.errors.LedgerCorruptError` unless the
    line is canonical JSON, describes a well-formed entry, and its ``hash``
    matches its content.  The link to the previous entry is checked by the
    caller, which knows that entry.
    """
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise LedgerCorruptError("line is not ASCII") from exc
    try:
        record = json.loads(text, parse_float=_no_float, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise LedgerCorruptError(f"line is not valid ledger JSON: {exc}") from exc
    try:
        if canonical_json(record) != raw:
            raise LedgerCorruptError(
                "line is not in canonical form (spacing, key order or escaping was changed)"
            )
        entry = _entry_from_record(record)
    except (ValueError, TypeError, KeyError) as exc:
        # LedgerEntryError is a ValueError; LedgerCorruptError is not and passes through.
        raise LedgerCorruptError(f"malformed entry: {exc}") from exc
    if entry.to_record() != record:
        raise LedgerCorruptError("entry fields are not in canonical form")
    if entry.expected_hash() != entry.hash:
        raise LedgerCorruptError("hash does not match the entry's content (the entry was altered)")
    return entry
