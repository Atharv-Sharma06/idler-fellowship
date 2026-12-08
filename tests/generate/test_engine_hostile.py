"""Hostile content in every checked artifact never crashes the scorer and is scored quickly.

The payloads are the 25 of ``test_pipeline_verifier`` (TOML bombs, deeply nested JSON and XML, a
120,000-digit number, entities, 15,000 attributes, a 120 KB CSV field, 30,000 fences, a claim with a
zero-width space, binary noise, an empty file), put in each value-compared artifact and in one
byte-compared file of the richest instance (depth 5, join form, two branches).  Every scoring must
return a reward of 0, name the artifact as wrong, raise nothing and finish in under two seconds (T1)
or five (T2: a register of up to 3,000 rows, hidden dependents among the artifacts).
"""

from __future__ import annotations

import time

import engine_support as support
import pytest
import test_pipeline_verifier as v100

from cascadebench.generate.engine import model, scorer

RICHEST = (support.RICH, support.RICH_T2)  # depth 5, join form, two branches: T1 and T2


@pytest.mark.parametrize("index", RICHEST)
def test_hostile_payloads_in_every_checked_artifact_score_zero_quickly(index: int) -> None:
    instance = support.render(index)
    ref = support.reference(instance)
    f = model.Factors.from_params(ref["factors"])
    scn, _ = scorer.load_hooks(ref)
    targets = [*sorted(scn.derive_expected(ref["world_truth"], f)), "protocol.md"]
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        payloads = v100._bombs()
        assert len(payloads) >= 25
        slowest, count = 0.0, 0
        for label, payload in payloads.items():
            for path in targets:
                target = workspace / path
                original = target.read_bytes()
                target.write_bytes(payload)
                try:
                    started = time.perf_counter()
                    result = support.score(workspace, instance)  # must not raise
                    slowest = max(slowest, time.perf_counter() - started)
                finally:
                    target.write_bytes(original)
                assert result["reward"] == 0, (label, path)
                assert not result["components"][path]["correct"], (label, path)
                count += 1
        assert count >= 250 and slowest < (2.0 if index == support.RICH else 5.0), (count, slowest)
        assert support.score(workspace, instance)["reward"] == 1  # the workspace was restored
