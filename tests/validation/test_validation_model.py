"""The gate model, the registry, the settings and the verdict."""

from __future__ import annotations

import re

import pytest
from pydantic import ValidationError

from cascadebench.validation import (
    REGISTRY,
    CostClass,
    Gate,
    GateResult,
    Level,
    Status,
    ValidationSettings,
)
from cascadebench.validation.model import (
    REQUIRES_APPROVAL,
    REQUIRES_HUMAN_REVIEW,
    GateRegistry,
    deferred_gate,
)
from cascadebench.validation.report import verdict_of
from cascadebench.validation.settings import validation_fingerprint
from cascadebench.validation.sources import RIGOR_SOURCES

RIGOR_GATES = (
    [f"T{i}" for i in range(1, 18)]
    + [f"B{i}" for i in range(1, 13)]
    + [f"R{i}" for i in range(1, 12)]
)


def test_catalogue_covers_all_forty_candidate_gates() -> None:
    assert len(RIGOR_GATES) == 40
    assert set(RIGOR_SOURCES) == set(RIGOR_GATES)
    covered = {g.rigor for g in REGISTRY}
    assert covered == set(RIGOR_GATES)


def test_gate_ids_are_stable_and_match_their_rigor_gate() -> None:
    for gate in REGISTRY:
        assert re.fullmatch(r"[TBR]\d{2}[a-z]?", gate.id)
        number = int(gate.id[1:3])
        assert gate.rigor == f"{gate.id[0]}{number}", gate.id
        assert gate.sources, gate.id
        assert set(gate.sources[: len(RIGOR_SOURCES[gate.rigor])]) == set(RIGOR_SOURCES[gate.rigor])


@pytest.mark.parametrize("gate", [g for g in REGISTRY if g.cost is not CostClass.AUTO0],
                         ids=lambda g: g.id)  # fmt: skip
def test_paid_and_human_gates_never_pass(gate: Gate) -> None:
    result = gate.evaluate(None)
    assert result.status is Status.NOT_RUN
    assert result.deferred
    expected = REQUIRES_APPROVAL if gate.cost is CostClass.PAID else REQUIRES_HUMAN_REVIEW
    assert result.message.startswith(expected)


def test_unimplemented_gates_report_outstanding() -> None:
    pending = [g for g in REGISTRY if g.cost is CostClass.AUTO0 and not g.implemented]
    assert pending
    for gate in pending:
        result = gate.evaluate(None)
        assert result.status is Status.NOT_RUN and result.deferred
        assert result.message.startswith("not implemented yet")


def test_gate_definition_is_validated() -> None:
    common = dict(title="t", rigor="T1", sources=("X",), what="w", how="h")
    with pytest.raises(ValueError):
        Gate(id="T1", level=Level.TASK, cost=CostClass.AUTO0, version=1, **common)
    with pytest.raises(ValueError):
        Gate(id="B01", level=Level.TASK, cost=CostClass.AUTO0, version=1, **common)
    with pytest.raises(ValueError):
        Gate(id="T01z", level=Level.TASK, cost=CostClass.PAID, version=1,
             check=lambda _ctx: GateResult.passed("no"), **common)  # fmt: skip


def test_registry_rejects_duplicates_and_unknown_ids() -> None:
    registry = GateRegistry()
    kwargs = dict(level=Level.TASK, cost=CostClass.HUMAN, rigor="T14", sources=("X",),
                  what="w", how="h", reason="r", registry=registry)  # fmt: skip
    deferred_gate("T14", "a", **kwargs)
    with pytest.raises(ValueError):
        deferred_gate("T14", "b", **kwargs)
    with pytest.raises(KeyError):
        registry.select(ids=["T99"])


def test_gate_result_round_trip() -> None:
    result = GateResult.warned("careful", detail=[1, 2])
    assert GateResult.from_dict(result.to_dict()) == result


def test_settings_are_strict_and_fingerprint_ignores_operational_keys() -> None:
    base = ValidationSettings()
    with pytest.raises(ValidationError):
        ValidationSettings(repeat=3)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ValidationSettings(repeats="3")  # type: ignore[arg-type]
    assert validation_fingerprint(base) == validation_fingerprint(
        ValidationSettings(n_concurrent=2, job_prefix="other", job_timeout_sec=60.0)
    )
    assert validation_fingerprint(base) != validation_fingerprint(ValidationSettings(repeats=5))
    assert ValidationSettings.model_validate({"lint_ignore": ["root-agent"]}).lint_ignore == (
        "root-agent",
    )


def _row(gate_id: str, status: str, cost: str = "AUTO0", deferred: bool = False) -> dict:
    return {"id": gate_id, "status": status, "cost": cost, "deferred": deferred}


def test_verdict_logic() -> None:
    assert verdict_of([_row("T01a", "pass"), _row("T02a", "fail")])["verdict"] == "fail"
    assert verdict_of([_row("T01a", "pass"), _row("T02a", "not_run")])["verdict"] == "incomplete"
    outstanding = verdict_of(
        [
            _row("T01a", "warn"),
            _row("T12", "not_run", "PAID", True),
            _row("T14", "not_run", "HUMAN", True),
        ]
    )
    assert outstanding["verdict"] == "pass-auto0"
    assert outstanding["outstanding"] == {"not_implemented": [], "paid": ["T12"], "human": ["T14"]}
    assert (
        verdict_of([_row("T01a", "pass"), _row("T10a", "not_applicable")])["verdict"] == "accepted"
    )
