"""``tests/scratch.json`` (cell 1.1.1): the never-scored ``cache/`` files, declared for the gates.

The host gates of ``cascadebench.validation`` treat every workspace file as an artifact whose change
must lower the reward; the files of the ``cache`` layer are scratch space that the scorer never reads
(FORMATS.md R12), so the cell declares them in a hidden file that the gates verify
(``validation/scratch.py``).  These tests pin the generator's side: the declaration is the set that
the scorer and ``reference.json`` leave out, taken from the same spec objects (one source); it is
canonical and readable by the validator; no declared path is an artifact (``reference.json``), named
in the instruction or in ``FORMATS.md``; T1 declares two empty lists; the frozen families ship no
declaration; and the agent sees none of it.
"""

from __future__ import annotations

import json
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate import GenerationConfig, MasterSeed, get_family
from cascadebench.generate.engine import model, reference
from cascadebench.generate.instance import render_instance
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.validation import scratch as validation_scratch

FILE = "tests/scratch.json"
#: The first six pairs of each tier's cycle: both branch counts, both cache keys, every arm.
PAIRS = [support.t1(j) for j in range(6)] + [support.t2(j) for j in range(6)]


def _declared(instance) -> dict:
    return json.loads(support.text(instance, FILE))


@pytest.mark.parametrize("pair", PAIRS)
def test_the_declaration_is_the_cache_layer_of_the_artifact_specs(pair: int) -> None:
    for instance in support.trio(pair):
        ref = support.reference(instance)
        f = model.Factors.from_params(ref["factors"])
        cache = sorted(s.path for s in spec.artifact_specs(f) if s.layer == "cache")
        declared = _declared(instance)
        assert declared == {
            "directories": ["cache"] if cache else [],
            "format": reference.SCRATCH_FORMAT,
            "paths": cache,
        }
        assert bool(cache) == (f.tier.name == "T2")
        # the scorer's artifacts and the scratch paths partition the workspace
        workspace = set(support.workspace_bytes(instance))
        assert set(cache).isdisjoint(ref["paths"])
        assert set(cache) | set(ref["paths"]) == workspace
        # never named where the agent reads what is checked
        instruction = support.text(instance, "instruction.md")
        formats = support.workspace_bytes(instance)[spec.FORMATS].decode()
        for path in cache:
            assert path not in instruction
            assert path not in formats


def test_the_declaration_is_canonical_and_the_validator_reads_it(tmp_path: Path) -> None:
    for pair in (support.t1(0), support.t2(3)):
        instance = support.render(3 * pair)
        text = support.text(instance, FILE)
        declared = json.loads(text)
        assert text == validation_scratch.declaration_text(
            declared["directories"], declared["paths"]
        )
        assert reference.SCRATCH_FORMAT == validation_scratch.FORMAT
        root = tmp_path / str(pair)
        (root / "tests").mkdir(parents=True)
        (root / FILE).write_text(text)
        loaded, problem = validation_scratch.load(root)
        assert problem is None
        assert loaded == validation_scratch.Declaration(
            tuple(declared["directories"]), tuple(declared["paths"])
        )
        assert set(loaded.directories) <= validation_scratch.SCRATCH_DIRECTORIES


def test_t1_declares_nothing_and_every_t1_declaration_is_the_same() -> None:
    texts = {
        support.text(support.render(3 * p + role), FILE)
        for p in (support.t1(j) for j in range(6))
        for role in range(3)
    }
    assert texts == {reference.scratch_text([])}
    assert json.loads(texts.pop()) == {
        "directories": [],
        "format": reference.SCRATCH_FORMAT,
        "paths": [],
    }


def test_a_scratch_file_outside_a_directory_is_refused() -> None:
    with pytest.raises(ValueError, match="scratch directory"):
        reference.scratch_text(["growth.json"])


def test_the_agent_never_sees_the_declaration() -> None:
    instance = support.render(support.RICH_T2)
    assert FILE in instance.files
    visible = [p for p in instance.files if p.startswith("environment/") or p == "instruction.md"]
    assert not any("scratch.json" in p for p in visible)
    for path in visible:
        assert b"task-scratch" not in instance.files[path].content


@pytest.mark.parametrize("family", ["fertilizer-measurements", "fertilizer-pipeline"])
def test_the_frozen_families_ship_no_declaration(family: str) -> None:
    instance = render_instance(
        get_family(family), MasterSeed("scratch-frozen", 20261214, public=True), 0,
        GenerationConfig(),
    )  # fmt: skip
    assert FILE not in instance.files
