"""B06 to B09 as catalogue entries, the card option of the command lines, and the repository as it is.

The gates are registered like every other gate (implemented, zero cost, no Docker, a cache key that
holds the card), the report says which card it judged, ``--card`` reaches the validator from both
command lines, the documents list the gates exactly as the registry generates them, and the real
repository (its card, changelog, golden pins and fingerprint) agrees with itself today.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from card_fixtures import REPO, World, card_validator, edit, quiet_probe
from typer.testing import CliRunner

from cascadebench.cli import app
from cascadebench.validation import REGISTRY, CostClass, Level, Status, ValidationSettings
from cascadebench.validation.__main__ import main
from cascadebench.validation.card import DEFAULT_CARD_PATH, card_digest, read_card
from cascadebench.validation.contexts import BenchmarkContext
from cascadebench.validation.gates_card import card_key
from cascadebench.validation.report import catalogue_markdown
from cascadebench.validation.versioning import parse_changelog

CARD_GATES = ("B06", "B07", "B08", "B09")


def test_the_four_card_gates_are_implemented_zero_cost_benchmark_gates() -> None:
    for gate_id in CARD_GATES:
        gate = REGISTRY.get(gate_id)
        assert gate.level is Level.BENCHMARK and gate.cost is CostClass.AUTO0, gate_id
        assert gate.implemented and gate.check is not None and not gate.needs_docker, gate_id
        assert gate.rigor == "B" + str(int(gate_id[1:])) and gate.version >= 2, gate_id
        assert gate.what and gate.how and gate.sources and gate.extra_key is not None, gate_id
        assert gate.describe()["implemented"] is True and gate.deferred_reason == ""
    pending = [
        g.id
        for g in REGISTRY.select(Level.BENCHMARK)
        if g.cost is CostClass.AUTO0 and not g.implemented
    ]
    assert pending == []  # no benchmark gate is left "not implemented"


def test_the_gates_say_what_they_do_not_establish() -> None:
    """The text of each gate names its limit: a consistency check of a declaration with files."""
    assert "does not judge whether the held-out design is adequate" in REGISTRY.get("B06").how
    assert (
        "not done here" in REGISTRY.get("B07").how
        or "is not checked here" in REGISTRY.get("B07").how
    )
    assert "are not done here" in REGISTRY.get("B08").how or "not re-run" in REGISTRY.get("B08").how
    assert "not exercised here" in REGISTRY.get("B09").how


def test_the_cache_key_material_follows_the_card(world: World) -> None:
    def key(path: Path | None) -> dict:
        ctx = BenchmarkContext(tasks=[], settings=ValidationSettings(), work_dir=world.work,
                               root=world.repo, card=path)  # fmt: skip
        return card_key(ctx)

    before = key(world.card)
    assert before == {
        "card": "configs/benchmark/cascadebench.toml",
        "sha256": card_digest(world.card),
    }
    edit(world.card, 'name = "CascadeBench"', 'name = "CascadeBench2"')
    after = key(world.card)
    assert after["sha256"] != before["sha256"] and after["card"] == before["card"]
    other = world.repo / "other.toml"
    other.write_bytes(world.card.read_bytes())
    assert key(other)["card"] == "other.toml"
    assert key(world.repo / "missing.toml") == {"card": None}
    assert key(None)["card"] == "configs/benchmark/cascadebench.toml"  # the default below the root
    for gate_id in CARD_GATES:
        extra = REGISTRY.get(gate_id).extra_key
        ctx = BenchmarkContext(tasks=[], settings=ValidationSettings(), work_dir=world.work,
                               root=world.repo, card=world.card)  # fmt: skip
        assert extra(ctx)["sha256"] == after["sha256"]


def test_the_report_records_which_card_it_judged(world: World) -> None:
    validator = world.validator()
    report = validator.validate_benchmark(world.tasks, ["B09"])
    assert report.subject["benchmark_card"] == "configs/benchmark/cascadebench.toml"
    assert report.subject["benchmark_card_sha256"] == card_digest(world.card)
    assert "benchmark_card_sha256" in report.to_markdown()
    assert json.loads(report.to_json())["subject"]["benchmark_card"].endswith("cascadebench.toml")
    other = world.repo / "other.toml"
    other.write_bytes(world.card.read_bytes())
    named = card_validator(world.repo, world.work, card=other).validate_benchmark(
        world.tasks, ["B09"]
    )
    assert named.subject["benchmark_card"] == "other.toml"
    rootless = card_validator(world.repo, world.work)
    rootless.card = None
    assert rootless.validate_benchmark(world.tasks, ["B09"]).subject["benchmark_card"] is None


def test_a_gate_that_is_given_a_card_it_cannot_read_fails_instead_of_raising(world: World) -> None:
    world.card.unlink()
    world.card.mkdir()  # a directory where the card should be
    for gate_id in CARD_GATES:
        assert world.run(gate_id).status is Status.FAIL


# --------------------------------------------------------------------------- command lines


def test_the_benchmark_command_takes_a_card(
    world: World, make_task, workspace: Path, capsys
) -> None:
    task = make_task(None)
    bad = workspace / "bad-card.toml"
    bad.write_bytes((REPO / DEFAULT_CARD_PATH).read_bytes())
    edit(bad, "[split]", "[split]\nsurprise = 1")
    common = [
        "benchmark",
        str(task),
        "--gate",
        "B09",
        "--no-cache",
        "--work-dir",
        str(workspace / "w"),
    ]
    assert main([*common, "--card", str(bad)]) == 1  # the card is invalid: B09 fails
    assert "B09   fail" in capsys.readouterr().out
    assert main(common) == 2  # the default card: nothing generated to compare, so not run
    assert "B09   not_run" in capsys.readouterr().out
    b06 = [
        "benchmark",
        str(task),
        "--gate",
        "B06",
        "--no-cache",
        "--work-dir",
        str(workspace / "w"),
    ]
    assert main(b06) == 2 and "B06   not_run" in capsys.readouterr().out
    assert main([*b06, "--secrets", str(workspace / "no-such-store.key")]) == 1  # a store to read
    assert "B06   fail" in capsys.readouterr().out


def test_cb_validate_takes_a_card(make_task, workspace: Path) -> None:
    task = make_task(None)
    bad = workspace / "bad-card.toml"
    bad.write_bytes((REPO / DEFAULT_CARD_PATH).read_bytes())
    edit(bad, "[split]", "[split]\nsurprise = 1")
    args = ["validate", "--benchmark", "--static-only", "--no-cache", "--gate", "B09",
            "--work-dir", str(workspace / "w"), "--controls-dir", str(task.parent.parent / "controls"),
            str(task)]  # fmt: skip
    runner = CliRunner()
    invalid = runner.invoke(app, [*args, "--card", str(bad)])
    assert "B09   fail" in invalid.output, invalid.output
    assert invalid.exit_code == 1
    default = runner.invoke(app, args)
    assert default.exit_code == 2 and "no task of the set records a generator" in default.output
    b06 = [("B06" if part == "B09" else part) for part in args]
    assert runner.invoke(app, b06).exit_code == 2
    missing = runner.invoke(app, [*b06, "--secrets", str(workspace / "no-such-store.key")])
    assert missing.exit_code == 1 and "no such file" in missing.output  # refused before any gate
    (workspace / "bad.key").write_text("{}", encoding="utf-8")  # JSON, but not a secret store
    stored = runner.invoke(app, [*b06, "--secrets", str(workspace / "bad.key")])
    assert stored.exit_code == 1 and "B06   fail" in stored.output, stored.output


# --------------------------------------------------------------------------- the documents


def _doc() -> str:
    return (REPO / "docs" / "VALIDATION.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("gate_id", CARD_GATES)
def test_the_document_lists_the_gate_exactly_as_the_registry_generates_it(gate_id: str) -> None:
    gate = [REGISTRY.get(gate_id)]
    doc = _doc()
    for detailed in (False, True):
        row = catalogue_markdown(gate, detailed=detailed).splitlines()[2]
        assert row in doc.splitlines(), (
            f"regenerate the {'detailed' if detailed else 'compact'} row of {gate_id}"
        )


def test_the_document_counts_the_gates_as_the_registry_does() -> None:
    gates = list(REGISTRY)
    implemented = sum(g.cost is CostClass.AUTO0 and g.implemented for g in gates)
    pending = sum(g.cost is CostClass.AUTO0 and not g.implemented for g in gates)
    paid = sum(g.cost is CostClass.PAID for g in gates)
    human = sum(g.cost is CostClass.HUMAN for g in gates)
    sentence = (f"the framework now has {len(gates)} gates ({implemented} automatic gates implemented, "
                f"{pending} automatic gates still not implemented, {paid} PAID and {human} HUMAN")  # fmt: skip
    assert sentence in re.sub(r"\s+", " ", _doc())


# --------------------------------------------------------------------------- the repository now


def test_the_repository_agrees_with_its_card_changelog_golden_pins_and_fingerprint(
    card_pools: dict[str, Path], workspace: Path
) -> None:
    """The real card, changelog, golden pins, fingerprint and protocol files, against real pools.

    No copy and no mutation: this is the repository as it stands.  It fails when a family, the
    framework, uv.lock or a Dockerfile text changes without the card, the changelog, the pin or the
    record being brought along, which is what the gates are for.
    """
    from card_fixtures import run_gate

    validator = card_validator(REPO, workspace, probe=quiet_probe())
    tasks = [
        t for name in ("anchor", "pipeline") for t in sorted((card_pools[name] / "tasks").iterdir())
    ]
    for gate_id in CARD_GATES:
        result = run_gate(validator, tasks, gate_id)
        if gate_id == "B07" and result.status is Status.WARN:
            others = [w for w in result.evidence["warnings"] if "source files changed" not in w]
            assert not others, others  # another agent edited the sources since the pool was made
        else:
            assert result.status is Status.PASS, (
                gate_id,
                result.message,
                result.evidence["problems"],
            )


def test_the_changelog_has_an_entry_for_every_version_the_card_and_the_code_declare() -> None:
    from cascadebench.generate import get_family
    from cascadebench.generate._pure import FRAMEWORK_VERSION

    card = read_card(REPO / DEFAULT_CARD_PATH)
    entries = {
        (e.unit, e.version) for e in parse_changelog((REPO / card.versioning.changelog).read_text())
    }
    assert ("benchmark", card.benchmark.version) in entries
    assert ("framework", FRAMEWORK_VERSION) in entries
    assert card.versioning.framework_version == FRAMEWORK_VERSION
    for family in card.families:
        if family.status != "draft":
            assert get_family(family.name).version == family.version
            assert (family.name, family.version) in entries, family.name
