"""The policy ladder gate (docs/ENGINE_DESIGN.md E.5) for ``cascade-c1d1`` at tier T1.

P0 (nop) and P1 (rerun the scripts) fail every correction and pass every control and clean
instance.  P2 (a regex policy over the instruction and FORMATS.md) passes everything: it is the
documented ceiling rung of T1.  P3 (a policy that follows a side signal of the data, the sensor log
or an outlier rule, instead of the review) passes at most half of the correction instances and
fails the controls, so its pair-level success is about zero.  One test computes the whole table
(it is serial by design: 36 pairs are scored once) and the assertions read it.
"""

from __future__ import annotations

import json

import engine_support as support

from cascadebench.generate.engine import ladder

PAIRS = range(36)


def _run(policy_name: str, instance) -> int:
    policy = ladder.POLICIES[policy_name]
    instruction = support.text(instance, "instruction.md")
    with support.scratch() as root:
        workspace = support.materialise(instance, root)
        policy(workspace, instruction)
        return support.score(workspace, instance)["reward"]


def _table() -> dict[str, dict[str, list[int]]]:
    table: dict[str, dict[str, list[int]]] = {}
    for name in ladder.POLICIES:
        rungs = PAIRS if name in ("P2-regex", "P3-log", "P3-outlier") else range(18)
        table[name] = {arm: [] for arm in support.ARMS}
        for pair in rungs:
            for arm, instance in zip(support.ARMS, support.trio(pair), strict=True):
                table[name][arm].append(_run(name, instance))
    return table


def test_the_ladder_rungs_have_the_required_results() -> None:
    table = _table()
    for name in ("P0-nop", "P1-rerun"):
        assert sum(table[name]["correction"]) == 0, name
        assert all(table[name]["control"]) and all(table[name]["clean"]), name
    p2 = table["P2-regex"]  # the documented ceiling rung: it passes every instance of every arm
    assert all(p2["correction"]) and all(p2["control"]) and all(p2["clean"])
    assert len(p2["correction"]) >= 36
    for name in ("P3-log", "P3-outlier"):
        rows = table[name]
        correction_rate = sum(rows["correction"]) / len(rows["correction"])
        assert correction_rate <= 0.5, (name, correction_rate)
        pair_success = sum(
            a and b for a, b in zip(rows["correction"], rows["control"], strict=True)
        )
        assert pair_success == 0, name  # following the data fails the control of every pair
    # the clean instance has no anomaly: a log reader finds nothing and is inert there, an outlier
    # rule is tempted by the tails of the noise; the rates are recorded for docs/ENGINE.md
    out = support.SCRATCH_DIR.parent / "ladder-table.json"
    out.write_text(json.dumps({k: {a: sum(v) for a, v in r.items()} for k, r in table.items()}))
