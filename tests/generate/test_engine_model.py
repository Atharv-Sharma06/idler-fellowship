"""The engine's vocabulary: the World specification, artifact and claim specs, the protocols.

The claim grammar is built from a sentence template, never written twice; the generated regular
expression must accept exactly the sentences of its template, with repeated slots reading the same
text and a ``distinct`` pair differing.
"""

from __future__ import annotations

import re

import pytest

from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import model
from cascadebench.generate.scenarios import d1_growth, d1_growth_spec

C = model.ClaimSpec


def _world() -> model.World:
    return {
        "tables": {"readings": [{"record_id": "R001", "valid": True, "growth_mm": 31}]},
        "constants": {"config/analysis.toml#growth.ddof": 1},
        "impl": {"sd": "sample"},
        "notes": {"memo": ["a line"]},
    }


def test_a_well_formed_world_validates_and_clones_independently() -> None:
    world = _world()
    model.validate_world(world)
    copy = model.clone_world(world)
    copy["tables"]["readings"][0]["valid"] = False
    assert world["tables"]["readings"][0]["valid"] is True
    assert model.world_digest(world) == model.world_digest(_world())
    assert model.world_digest(world) != model.world_digest(copy)
    assert model.is_decimal_string("-12.5") and not model.is_decimal_string("1e3")
    assert not model.is_decimal_string(1.5)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda w: w["tables"]["readings"][0].update(growth_mm=1.5),  # a float
        lambda w: w["tables"]["readings"][0].update(growth_mm=None),
        lambda w: w["tables"]["readings"][0].update(growth_mm=[1]),
        lambda w: w["tables"].update(readings={"a": 1}),
        lambda w: w["constants"].update({"no-hash-here": 1}),
        lambda w: w["constants"].update({"f#k": 1.0}),
        lambda w: w["impl"].update(sd=3),
        lambda w: w["notes"].update(memo="not a list"),
        lambda w: w.update(extra={}),
        lambda w: w.pop("notes"),
    ],
)
def test_a_malformed_world_is_refused(mutate) -> None:
    world = _world()
    mutate(world)
    with pytest.raises(model.WorldError):
        model.validate_world(world)
    with pytest.raises(model.WorldError):
        model.validate_world([])


def test_a_claim_spec_builds_its_grammar_from_its_template() -> None:
    spec = C("c", "docs/a.md", "Mean {mean} mm (n={n}), {dir} than control.",
             (("mean", "decimal"), ("n", "int"), ("dir", "word:higher|lower")))  # fmt: skip
    pattern = re.compile(spec.pattern())
    assert pattern.fullmatch(spec.sentence({"mean": "31.250", "n": "9", "dir": "higher"}))
    assert pattern.fullmatch("Mean .5 mm (n=9), lower than control.")
    for bad in ("Mean 1e3 mm (n=9), higher than control.", "Mean 31. mm (n=9), higher than control.",
                "Mean 31.250 mm (n=9), equal than control.", "Mean 31.250 mm (n=-9), higher than control.",
                "Mean 31.250 mm  (n=9), higher than control."):  # fmt: skip
        assert not pattern.fullmatch(bad), bad
    assert spec.words("dir") == ("higher", "lower")
    assert spec.slot_kinds_for_kit() == (("mean", "decimal"), ("n", "int"), ("dir", "word"))


def test_a_repeated_slot_reads_the_same_text_and_a_distinct_pair_differs() -> None:
    spec = C(
        "h", "d", "{L} beats {O}; {L} wins.", (("L", "word:A|B"), ("O", "word:A|B")), (("L", "O"),)
    )
    pattern = re.compile(spec.pattern())
    assert pattern.fullmatch("A beats B; A wins.") and pattern.fullmatch("B beats A; B wins.")
    assert not pattern.fullmatch("A beats B; B wins.")  # the repeated slot changed
    assert not pattern.fullmatch("A beats A; A wins.")  # the pair is not distinct


def test_a_claim_spec_with_inconsistent_slots_is_refused() -> None:
    with pytest.raises(model.EngineError):
        C("x", "d", "{a} and {b}", (("b", "int"), ("a", "int")))  # slots out of order
    with pytest.raises(model.EngineError):
        C("x", "d", "{a}", (("a", "float"),))
    with pytest.raises(model.EngineError):
        C("x", "d", "{a}", (("a", "int"),), (("a", "zz"),))
    with pytest.raises(model.EngineError):
        C("x", "d", "{a} {a}", (("a", "int"), ("a", "int")))


def test_an_artifact_spec_checks_its_kind_layer_and_limit() -> None:
    art = model.ArtifactSpec(
        "a.csv", "csv", "input", columns=(("x", "int"), ("y", "str")), key=("x",)
    )
    assert art.header == ("x", "y") and art.max_bytes == 128 * 1024 and art.in_graph
    for kwargs in ({"kind": "pdf"}, {"layer": "attic"}, {"max_bytes": 0}, {"max_bytes": 10**9}):
        args = {"path": "a", "kind": "csv", "layer": "input", **kwargs}
        with pytest.raises(model.EngineError):
            model.ArtifactSpec(**args)


def test_the_d1_spec_registers_every_claim_it_documents() -> None:
    claims = d1_growth_spec.claim_specs()
    for depth in (3, 4, 5):
        for branches in (1, 2):
            f = model.Factors(model.Tier("T1"), depth, branches, "ids")
            ids = d1_growth_spec.claim_ids(f)
            assert set(ids) <= set(claims) and len(set(ids)) == len(ids)
            documents = {a.path: a for a in d1_growth_spec.artifact_specs(f) if a.kind == "claims"}
            carried = [i for a in documents.values() for i in a.claims]
            assert sorted(carried) == sorted(ids)
            assert all(claims[i].document in documents for i in ids)


def test_the_modules_implement_the_protocols_the_engine_calls() -> None:
    for name in ("draw", "render", "rebuild_steps", "document_steps",
                 "head_blocks", "tail_blocks", "document_names"):  # fmt: skip
        assert callable(getattr(d1_growth, name)), name
    for name in ("plan", "truth", "inject", "apply", "statement", "targets", "editable", "arm_plan",
                 "misreadings", "forbidden_literals", "steps", "wrong_routes", "format_sections",
                 "instruction_blocks", "selected_by_rule"):  # fmt: skip
        assert callable(getattr(c1_invalid, name)), name
    assert (c1_invalid.CATEGORY, c1_invalid.MODE) == (1, "data")
    assert c1_invalid.CATEGORY_NAME == "invalid-measurements"
