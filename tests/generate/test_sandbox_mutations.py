"""Mutation checks: remove one isolation measure at a time and show that the matching attack succeeds.

For every mutation of ``pipeline_sandbox_harness.MUTATIONS`` the kit source gets one measure (a
line tagged ``# measure: <id>``) replaced by a harmless statement, in a copy baked into a test
image.  Two things are checked, each in a container started the way Harbor starts a verifier:

1. ``check``: with ONLY that measure removed (the kit's other layers, the interpreter self-test,
   the credential verification and the protected-path probe, left in place), does the kit refuse
   to run?  ``Mutation.kit_detects`` says what it must do.
2. the attacks: with the layers that would hide the effect removed too (``Mutation.layers`` names
   them), each attack the mutation lists is run in its own container.  The unmutated kit defended
   every one of them (the baseline), so each must now NOT be defended: that is the proof that the
   attack test depends on the measure.

Results are written to ``.scratch/sbx/mutation_results.json`` for docs/SANDBOX.md.

Run with ``pytest tests/generate/test_sandbox_mutations.py -m docker``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from cascadebench.generate.families import pipeline_sandbox_harness as harness

pytestmark = [pytest.mark.docker, pytest.mark.slow]

#: layers whose removal is part of the *attack* run but not of the *check* run
LAYERS = {"selftest_verify", "verify_drop", "protected_check", "owner_check"}
RESULTS: dict[str, dict[str, Any]] = {}


@pytest.fixture(scope="module")
def sources(request: pytest.FixtureRequest) -> Iterator[dict[str, bytes]]:
    # A module fixture runs before the conftest's per-test skip: guard it, or no container may start.
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker test: select it with -m docker")
    if not harness.docker_available():
        pytest.skip("Docker engine not reachable")
    yield harness.kit_sources()
    harness.SCRATCH.mkdir(parents=True, exist_ok=True)
    (harness.SCRATCH / "mutation_results.json").write_text(
        json.dumps(RESULTS, indent=1, sort_keys=True)
    )


@pytest.fixture(scope="module")
def images(sources: dict[str, bytes]) -> Iterator[list[str]]:
    built: list[str] = []
    yield built
    for tag in set(built):
        harness.remove_image(tag)


@pytest.fixture(scope="module")
def baseline(sources: dict[str, bytes], images: list[str]) -> dict[str, dict[str, Any]]:
    """The unmutated kit: every attack is defended, the kit is not killed mid-run, nothing is refused."""
    tag = harness.build_image(sources)
    images.append(tag)
    results = harness.run_container(tag, ["battery"], timeout=900).results
    results.update(harness.run_container(tag, ["kill_kit"], timeout=300).results)
    results["check_isolation"] = harness.run_container(tag, ["check"]).results["check_isolation"]
    return results


def _image(
    sources: dict[str, bytes], images: list[str], patches: tuple[tuple[str, str], ...]
) -> str:
    mutated = dict(sources)
    kit = sources["pipeline_sandbox.py"].decode()
    mutated["pipeline_sandbox.py"] = harness.mutate(kit, patches).encode()
    tag = harness.build_image(mutated)
    images.append(tag)
    return tag


def _with_verification_off(patches: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    kept = tuple(p for p in patches if p[0] != "selftest_verify")
    return (*kept, ("selftest_verify", "problems = []"))


def test_the_unmutated_kit_defends_everything_the_mutations_will_attack(
    baseline: dict[str, dict[str, Any]],
) -> None:
    assert baseline["check_isolation"]["refused"] is None
    for mutation in harness.MUTATIONS:
        for attack in mutation.attacks:
            assert baseline[attack]["defended"], f"{attack} is not defended even without a mutation"


@pytest.mark.parametrize("mutation", harness.MUTATIONS, ids=lambda m: m.name)
def test_removing_the_measure_lets_the_attack_through(
    mutation: harness.Mutation,
    sources: dict[str, bytes],
    images: list[str],
    baseline: dict[str, dict[str, Any]],
) -> None:
    record: dict[str, Any] = {
        "description": mutation.description,
        "layers": mutation.layers,
        "kit_detects": mutation.kit_detects,
    }
    RESULTS[mutation.name] = record
    # 1. only the measure removed, every other layer in place: does the kit itself refuse to run?
    only_measure = tuple(p for p in mutation.patches if p[0] not in LAYERS)
    check = harness.run_container(
        _image(sources, images, only_measure), ["check", *mutation.harness_args]
    )
    refused = check.results["check_isolation"]["refused"]
    record["check_refused"] = refused
    detail = check.results["check_isolation"]["detail"][:200]
    assert (refused is not None) == mutation.kit_detects, (
        f"{mutation.name}: refused={refused!r} ({detail})"
    )
    if mutation.mode == "check_only":
        return
    # 2. the attacks, one container each
    patches = (
        mutation.patches
        if mutation.mode == "second_layer"
        else _with_verification_off(mutation.patches)
    )
    mutant = _image(sources, images, patches)
    record["attacks"] = {}
    if mutation.mode == "kill_kit":
        run = harness.run_container(mutant, ["kill_kit"], timeout=300)
        outcomes = run.results
    else:
        outcomes = {}
        for attack in mutation.attacks:
            run = harness.run_container(
                mutant, ["battery", "--only", attack, *mutation.harness_args], timeout=300
            )
            outcomes[attack] = run.results.get(attack) or {
                "defended": False,
                "problems": ["the harness itself was destroyed"],
                "outcome": None,
            }
    for attack, item in outcomes.items():
        record["attacks"][attack] = {
            "defended": item["defended"],
            "outcome": item.get("outcome"),
            "reason": item.get("reason"),
            "problems": item.get("problems", [])[:4],
            "detail": item.get("detail"),
        }
        assert baseline[attack]["defended"], f"{attack}: the baseline must hold"
        assert not item["defended"], (
            f"{mutation.name}: {attack} is still defended without the measure"
        )
        if mutation.mode == "second_layer":
            assert not any(str(p).startswith("canary leaked") for p in item["problems"]), (
                "a second layer must have held"
            )
    assert set(outcomes) == set(mutation.attacks)
