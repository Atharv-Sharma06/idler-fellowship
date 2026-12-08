"""seed_group: matched instances (a task and its control) share one seed, one split, one dataset."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

import pytest
from gen_helpers import SCRATCH, MiniFamily

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    _pure,
    check_cross_interpreter,
    generate,
    load_manifest,
    verify_manifest,
)
from cascadebench.generate import family as family_module
from cascadebench.generate.families.example_toy import ExampleToyFamily
from cascadebench.generate.family import FamilyError, seed_group_of, validate_family
from cascadebench.generate.instance import identify, render_instance
from cascadebench.seeds import derive_seed

SEED = MasterSeed("grp", 424242, public=True)


class PairedMini(MiniFamily):
    """Indices 2k and 2k + 1 are one matched pair."""

    name: ClassVar[str] = "test-paired"
    slug: ClassVar[str] = "paired"
    seed_group: ClassVar[int] = 2


class PairedToy(ExampleToyFamily):
    """The toy family with matched pairs (a pure core, so it can be cross-checked)."""

    seed_group: ClassVar[int] = 2


@pytest.mark.parametrize("index", [0, 1, 2, 7, 1000])
def test_the_default_group_keeps_the_original_derivation(index: int) -> None:
    expected = derive_seed(20261205, "test-mini", "1.0.0", index)
    assert _pure.instance_seed(20261205, "test-mini", "1.0.0", index) == expected
    assert _pure.instance_seed(20261205, "test-mini", "1.0.0", index, 1) == expected
    assert seed_group_of(MiniFamily()) == 1


def test_a_family_without_the_attribute_counts_as_group_one() -> None:
    class Legacy:
        pass

    assert seed_group_of(Legacy()) == 1


def test_group_members_share_seed_and_split_but_not_name() -> None:
    family = PairedMini()
    config = GenerationConfig(held_out_fraction=0.5)
    splits = set()
    seeds = set()
    for pair in range(30):
        first = identify(family, SEED, 2 * pair, config)
        second = identify(family, SEED, 2 * pair + 1, config)
        expected = _pure.instance_seed(SEED.value, family.name, family.version, 2 * pair, 2)
        assert first.instance_seed == second.instance_seed == expected
        assert first.split == second.split
        assert first.name != second.name
        splits.add(first.split)
        seeds.add(first.instance_seed)
    assert splits == {"public", "held-out"}  # the check saw both outcomes
    assert len(seeds) == 30  # different pairs have different seeds


def test_group_members_get_the_same_random_streams() -> None:
    family = PairedMini()
    config = GenerationConfig()
    first = render_instance(family, SEED, 4, config)
    second = render_instance(family, SEED, 5, config)
    other = render_instance(family, SEED, 6, config)
    assert first.params == second.params  # same seed -> same parameters
    assert first.params != other.params  # the next group is different
    assert first.name != second.name  # names carry the index


@pytest.mark.parametrize("bad", [0, -1, 2.0, True, "2"])
def test_an_invalid_seed_group_is_refused(bad: object) -> None:
    class Bad(MiniFamily):
        seed_group = bad  # type: ignore[assignment]

    with pytest.raises(FamilyError):
        validate_family(Bad())
    with pytest.raises(_pure.GenerationError):
        _pure.instance_seed(1, "test-mini", "1.0.0", 0, bad)  # type: ignore[arg-type]


def test_the_cross_interpreter_check_carries_the_group() -> None:
    report = check_cross_interpreter(
        PairedToy(),
        SEED,
        range(6),
        GenerationConfig(held_out_fraction=0.5),
        interpreters=(sys.executable,),
        work_dir=SCRATCH / "tmp",
    )
    assert report.skipped is None
    assert report.ok, report.runs
    assert {run["status"] for run in report.runs} == {"match"}
    expected = {item["index"]: item["instance_seed"] for item in report.expected}
    assert expected[0] == expected[1] != expected[2] == expected[3]


def test_verify_manifest_rederives_grouped_seeds(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(family_module._REGISTERED, PairedMini.name, PairedMini)
    manifest = generate(PairedMini(), SEED, range(4), work).manifest
    report = verify_manifest(
        load_manifest(work / "manifest.json"), out_root=work, scratch_dir=SCRATCH / "tmp"
    )
    assert report.ok, report.summary()
    assert all("seed derivation" in item.checked for item in report.instances)
    assert manifest.instances[0].instance_seed == manifest.instances[1].instance_seed
    assert manifest.instances[0].split == manifest.instances[1].split
