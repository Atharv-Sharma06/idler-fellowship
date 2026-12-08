"""Correction 1, verifier side: what the candidate chose, and the tables it edited.

Standard library only; copied into every task's private ``tests/`` directory as
``correction_verify.py``.  It reads the candidate's *parsed* artifacts and the hidden reference; it
imports nothing from the generator side (``c1_invalid``) and nothing from the scenario.  The
expected answer itself is the scenario's exact derivation from the World that the reference holds;
this module only answers the three questions that are particular to category 1:

* ``targets``: the readings the review invalidates (empty for a control and a clean instance);
* ``chosen``: the readings the candidate's register marks ``valid=false`` (empty if the register
  could not be read);
* ``e2e_tables``: the candidate's own readings, so that the end-to-end check can ask whether its
  derived files follow from them.

``editable_cell`` says which input cells a candidate may change: only ``valid`` of the register.
"""

from __future__ import annotations

from typing import Any


def targets(reference: dict[str, Any]) -> set[str]:
    """The ground-truth identification set."""
    return set(reference["plan"]["targets"])


def _register(parsed: dict[str, Any], reference: dict[str, Any]) -> Any:
    path = reference["editable"][0]
    entry = parsed.get(path)
    return entry if entry is not None and entry.data is not None else None


def chosen(parsed: dict[str, Any], reference: dict[str, Any]) -> set[str]:
    """The ids that the candidate's register marks ``valid=false``."""
    register = _register(parsed, reference)
    if register is None:
        return set()
    return {rid for rid, row in register.data.items() if not row["valid"]}


def e2e_tables(
    parsed: dict[str, Any], reference: dict[str, Any]
) -> dict[str, list[dict[str, Any]]] | None:
    """The candidate's own readings (``None`` if its register could not be read)."""
    register = _register(parsed, reference)
    if register is None:
        return None
    rows = []
    for rid, row in register.data.items():
        rows.append({"record_id": rid, **{k: v for k, v in row.items() if k != "sensor_id"}})
    return {"readings": rows}


def editable_paths(reference: dict[str, Any]) -> list[str]:
    return list(reference["editable"])


def editable_cell(path: str, key: tuple) -> bool:
    """Whether a candidate may change this input fact: the ``valid`` flag of a reading."""
    return key[-1:] == ("valid",)
