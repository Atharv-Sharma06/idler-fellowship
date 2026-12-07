"""The gate model: statuses, cost classes, results, gates and the registry.

A *gate* is one acceptance check with a stable identifier.  Identifiers follow
the candidate gates of ``docs/research/benchmark_rigor.md`` Part 2: rigor gate
``T1`` becomes ``T01``, and the separate checks that implement it are ``T01a``,
``T01b``, ...  The same scheme is used for benchmark (``B``) and result (``R``)
gates.  An identifier, once published, is never reused for a different check;
a change to what a gate checks or how increments its ``version``.

Statuses
--------
``pass``, ``fail``, ``warn``, ``not_run`` and ``not_applicable``.  A gate that
needs a paid model call or a human never passes: it reports ``not_run`` with
the reason "requires approval" or "requires human review".  A gate that raised
an exception reports ``fail`` (it fails closed) and its result is not cached.

A gate passes only on positive evidence: a Docker gate whose runs produced no
usable evidence (for example no trial with a valid reward) reports ``not_run``
with the reason "no evidence", never ``pass``.  ``not_run`` results and results
that rest on a trial without a valid reward are never cached.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

__all__ = [
    "GATE_ID_PATTERN",
    "REGISTRY",
    "REQUIRES_APPROVAL",
    "REQUIRES_HUMAN_REVIEW",
    "CostClass",
    "Gate",
    "GateRegistry",
    "GateResult",
    "Level",
    "Status",
    "deferred_gate",
    "gate",
]

#: Gate identifiers: level letter, two digits (the rigor gate number), optional sub-letter.
GATE_ID_PATTERN: Final = re.compile(r"^[TBR]\d{2}[a-z]?$")

#: Reason given by every PAID gate.
REQUIRES_APPROVAL: Final = "requires approval"
#: Reason given by every HUMAN gate.
REQUIRES_HUMAN_REVIEW: Final = "requires human review"
#: Reason prefix of AUTO0 gates that are catalogued but not implemented yet.
NOT_IMPLEMENTED: Final = "not implemented yet"


class Status(enum.StrEnum):
    """Outcome of one gate."""

    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    NOT_RUN = "not_run"
    NOT_APPLICABLE = "not_applicable"


class Level(enum.StrEnum):
    """What a gate judges."""

    TASK = "task"
    BENCHMARK = "benchmark"
    RESULT = "result"


class CostClass(enum.StrEnum):
    """What evaluating a gate costs (benchmark_rigor.md Part 2 legend)."""

    AUTO0 = "AUTO0"
    PAID = "PAID"
    HUMAN = "HUMAN"


@dataclass(frozen=True, slots=True)
class GateResult:
    """The result of evaluating one gate.

    Attributes:
        status: The outcome.
        message: One sentence a reader can act on.
        evidence: JSON-serialisable facts the outcome rests on.
        deferred: True when the gate exists in the catalogue but cannot be
            evaluated by this framework (PAID, HUMAN, or not implemented yet).
            Such a ``not_run`` is "outstanding", not "skipped".
        cacheable: False for results produced by an error or an
            infrastructure failure; those are never served from the cache.
    """

    status: Status
    message: str
    evidence: Mapping[str, Any] = field(default_factory=dict)
    deferred: bool = False
    cacheable: bool = True

    @classmethod
    def passed(cls, message: str, **evidence: Any) -> GateResult:
        return cls(Status.PASS, message, evidence)

    @classmethod
    def failed(cls, message: str, **evidence: Any) -> GateResult:
        return cls(Status.FAIL, message, evidence)

    @classmethod
    def warned(cls, message: str, **evidence: Any) -> GateResult:
        return cls(Status.WARN, message, evidence)

    @classmethod
    def skipped(cls, message: str, **evidence: Any) -> GateResult:
        """``not_run`` for an operational reason (not requested, blocked); never cached."""
        return cls(Status.NOT_RUN, message, evidence, cacheable=False)

    @classmethod
    def not_applicable(cls, message: str, **evidence: Any) -> GateResult:
        return cls(Status.NOT_APPLICABLE, message, evidence)

    @classmethod
    def outstanding(cls, message: str, **evidence: Any) -> GateResult:
        """``not_run`` for a gate this framework cannot evaluate (PAID, HUMAN, unimplemented)."""
        return cls(Status.NOT_RUN, message, evidence, deferred=True)

    def uncached(self) -> GateResult:
        """The same result, marked never to be served from the cache."""
        return replace(self, cacheable=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "message": self.message,
            "evidence": dict(self.evidence),
            "deferred": self.deferred,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GateResult:
        return cls(
            status=Status(data["status"]),
            message=str(data["message"]),
            evidence=dict(data.get("evidence") or {}),
            deferred=bool(data.get("deferred", False)),
        )


CheckFn = Callable[[Any], GateResult]
KeyFn = Callable[[Any], Any]


@dataclass(frozen=True, slots=True)
class Gate:
    """One acceptance gate.

    Attributes:
        id: Stable identifier, for example ``T01a``.
        title: Short name.
        level: Task, benchmark or result.
        cost: AUTO0 (zero API cost), PAID or HUMAN.
        rigor: The candidate gate of benchmark_rigor.md Part 2 it implements.
        sources: Source keys from benchmark_rigor.md that motivate it.
        version: Incremented whenever what is checked or how changes; part of
            the cache key.
        what: What is checked.
        how: How it is checked.
        check: The check, called with a context object; ``None`` for gates
            that only report themselves as outstanding.
        implemented: False for catalogue entries that are not evaluated yet.
        needs_docker: True if the check starts containers.
        needs: Products of the dynamic session the check reads (``oracle``,
            ``nop``, ``controls``, ``tamper``, ``network``, ``regrade``).
        settings_keys: Names of the validation settings the outcome depends on;
            their values are part of the cache key.
        extra_key: Optional function returning further cache-key material
            (for example the digest of the negative controls).
        prerequisites: Gate ids that must not have failed for this gate to run.
        deferred_reason: Why a gate without a check is not run.
    """

    id: str
    title: str
    level: Level
    cost: CostClass
    rigor: str
    sources: tuple[str, ...]
    version: int
    what: str
    how: str
    check: CheckFn | None = None
    implemented: bool = True
    needs_docker: bool = False
    needs: frozenset[str] = frozenset()
    settings_keys: tuple[str, ...] = ()
    extra_key: KeyFn | None = None
    prerequisites: tuple[str, ...] = ()
    deferred_reason: str = ""

    def __post_init__(self) -> None:
        if not GATE_ID_PATTERN.match(self.id):
            raise ValueError(f"invalid gate id {self.id!r}")
        if self.id[0] != self.level.value[0].upper():
            raise ValueError(f"gate {self.id}: id letter does not match level {self.level}")
        if self.version < 1:
            raise ValueError(f"gate {self.id}: version must be >= 1")
        if self.cost is not CostClass.AUTO0 and self.check is not None:
            raise ValueError(f"gate {self.id}: PAID and HUMAN gates must not have a check")

    def evaluate(self, context: Any) -> GateResult:
        """Run the check, or report the gate as outstanding."""
        if self.cost is CostClass.PAID:
            return GateResult.outstanding(
                f"{REQUIRES_APPROVAL}: {self.deferred_reason}".rstrip(": "), cost=self.cost.value
            )
        if self.cost is CostClass.HUMAN:
            return GateResult.outstanding(
                f"{REQUIRES_HUMAN_REVIEW}: {self.deferred_reason}".rstrip(": "),
                cost=self.cost.value,
            )
        if self.check is None:
            return GateResult.outstanding(f"{NOT_IMPLEMENTED}: {self.deferred_reason}")
        return self.check(context)

    def describe(self) -> dict[str, Any]:
        """Catalogue entry (no check code)."""
        return {
            "id": self.id,
            "title": self.title,
            "level": self.level.value,
            "cost": self.cost.value,
            "rigor": self.rigor,
            "sources": list(self.sources),
            "version": self.version,
            "what": self.what,
            "how": self.how,
            "implemented": self.implemented and self.cost is CostClass.AUTO0,
            "needs_docker": self.needs_docker,
            "settings_keys": list(self.settings_keys),
            "deferred_reason": self.deferred_reason,
        }


_LEVEL_ORDER: Final = {Level.TASK: 0, Level.BENCHMARK: 1, Level.RESULT: 2}


class GateRegistry:
    """All known gates, keyed by id."""

    def __init__(self) -> None:
        self._gates: dict[str, Gate] = {}

    def register(self, new: Gate) -> Gate:
        if new.id in self._gates:
            raise ValueError(f"duplicate gate id {new.id}")
        self._gates[new.id] = new
        return new

    def get(self, gate_id: str) -> Gate:
        try:
            return self._gates[gate_id]
        except KeyError:
            raise KeyError(f"unknown gate id {gate_id!r}") from None

    def __contains__(self, gate_id: object) -> bool:
        return gate_id in self._gates

    def __iter__(self) -> Iterator[Gate]:
        return iter(sorted(self._gates.values(), key=lambda g: (_LEVEL_ORDER[g.level], g.id)))

    def __len__(self) -> int:
        return len(self._gates)

    def select(self, level: Level | None = None, ids: Iterable[str] | None = None) -> list[Gate]:
        """Gates of ``level`` (all levels if None), restricted to ``ids`` if given."""
        wanted = None if ids is None else set(ids)
        if wanted is not None:
            unknown = sorted(wanted - set(self._gates))
            if unknown:
                raise KeyError(f"unknown gate ids: {', '.join(unknown)}")
        return [
            g
            for g in self
            if (level is None or g.level is level) and (wanted is None or g.id in wanted)
        ]


#: The process-wide registry; gate modules register into it on import.
REGISTRY: Final = GateRegistry()


def gate(
    id: str,
    title: str,
    *,
    level: Level,
    rigor: str,
    sources: tuple[str, ...],
    version: int = 1,
    what: str,
    how: str,
    needs_docker: bool = False,
    needs: Iterable[str] = (),
    settings_keys: tuple[str, ...] = (),
    extra_key: KeyFn | None = None,
    prerequisites: tuple[str, ...] = (),
    registry: GateRegistry = REGISTRY,
) -> Callable[[CheckFn], CheckFn]:
    """Decorator registering an AUTO0 gate whose check is the decorated function."""

    def decorate(fn: CheckFn) -> CheckFn:
        registry.register(
            Gate(
                id=id,
                title=title,
                level=level,
                cost=CostClass.AUTO0,
                rigor=rigor,
                sources=sources,
                version=version,
                what=what,
                how=how,
                check=fn,
                needs_docker=needs_docker,
                needs=frozenset(needs),
                settings_keys=settings_keys,
                extra_key=extra_key,
                prerequisites=prerequisites,
            )
        )
        return fn

    return decorate


def deferred_gate(
    id: str,
    title: str,
    *,
    level: Level,
    cost: CostClass,
    rigor: str,
    sources: tuple[str, ...],
    what: str,
    how: str,
    reason: str,
    version: int = 1,
    registry: GateRegistry = REGISTRY,
) -> Gate:
    """Register a gate that always reports ``not_run`` (PAID, HUMAN or not implemented)."""
    return registry.register(
        Gate(
            id=id,
            title=title,
            level=level,
            cost=cost,
            rigor=rigor,
            sources=sources,
            version=version,
            what=what,
            how=how,
            check=None,
            implemented=False,
            deferred_reason=reason,
        )
    )
