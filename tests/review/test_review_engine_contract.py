"""Truth selection, build isolation and deterministic pair identity."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest
from rev_engine_scorer import REGISTER
from test_review_engine_formats import install, instance, xfail
from test_review_engine_policies import detectors, observed, rebuild, select

from cascadebench.generate import GenerationConfig, MasterSeed, generate, verify_manifest
from cascadebench.generate._pure import GenerationError
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import factors, model
from cascadebench.generate.engine.scorer import score_instance
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.instance import identify, identity_from_seed, render_identity
from cascadebench.generate.manifest import public_manifest
from cascadebench.generate.splits import SecretStore
from cascadebench.seeds import DeterministicRNG


class InMemoryFixtureStore(SecretStore):
    """Public test values only. The fixture never writes a secrets file."""

    def __init__(self):
        self.values = {}

    def exists(self):
        return True

    def salt(self, *, create=True):
        return "0" * 64

    def master_seed(self, name):
        return self.values.get(name)

    def put_master_seed(self, name, value):
        self.values[name] = value


def contained_environment(task):
    return {
        name: spec.content for name, spec in task.files.items() if name.startswith("environment/")
    }


T1_PAIRS = [3 * j for j in range(12)]  # the pairs of the T1 cycle (T2 has its own tests)


@pytest.mark.parametrize("pair", T1_PAIRS)
def test_matched_files_review_truth_and_context(tmp_path, pair):
    trio = [instance(3 * pair + role) for role in range(3)]
    instructions = [task.files["instruction.md"].content.decode() for task in trio]
    common = [
        re.sub(r"(\*\*Quality review QA-[0-9]+\*\*\s*\n)[^\n]+", r"\1", text)
        for text in instructions
    ]
    assert len(set(common)) == 1
    assert len({task.identity.instance_seed for task in trio}) == 1
    assert contained_environment(trio[0]) == contained_environment(trio[1])
    for arm, task in enumerate(trio):
        workspace = tmp_path / str(arm)
        instruction, reference = install(task, workspace)
        rows, _ = observed(workspace)
        review, ids = select(instruction, rows)
        assert ids == set(reference["plan"]["targets"])
        assert bool(ids) is (arm == 0)
        assert score_instance(workspace, reference)["reward"] == int(arm != 0)
        environment = contained_environment(task)
        pins = dict(
            (name, digest)
            for digest, name in re.findall(
                rb"([0-9a-f]{64})  ([^'\n]+)", environment["environment/Dockerfile"]
            )
        )
        expected = {
            name.removeprefix("environment/workspace/").encode(): hashlib.sha256(content)
            .hexdigest()
            .encode()
            for name, content in environment.items()
            if name.startswith("environment/workspace/")
        }
        assert pins == expected
        docker = environment["environment/Dockerfile"].splitlines()
        assert [line for line in docker if line.startswith((b"COPY ", b"ADD "))] == [
            b"COPY --chown=10001:10001 workspace/ /app/workspace/"
        ]
        assert set(environment) - {
            f"environment/workspace/{name.decode()}" for name in expected
        } == {"environment/Dockerfile", "environment/docker-compose.yaml"}
        config = tomllib.loads(task.files["task.toml"].content.decode())
        assert config["artifacts"] == ["/app/workspace"]
        assert config["verifier"]["environment_mode"] == "separate"
        if ids:
            before = (workspace / REGISTER).read_bytes()
            rebuild(workspace, ids, review)
            assert score_instance(workspace, reference)["reward"] == 1
            assert (workspace / REGISTER).read_bytes().replace(b",false", b",true") == before


@pytest.mark.parametrize("index", [0, 18, 36])  # forms ids, rule, join
def test_competing_readings_reject(tmp_path, index):
    baseline = tmp_path / "baseline"
    instruction, reference = install(instance(index), baseline)
    rows, _ = observed(baseline)
    review, ids = select(instruction, rows)
    alternatives = {frozenset(values) for values in reference["design"]["misreadings"].values()}
    alternatives |= {frozenset(), frozenset(sorted(ids)[:-1])}
    other = next(row["record_id"] for row in rows if row["record_id"] not in ids)
    alternatives.add(frozenset(ids | {other}))
    assert alternatives and frozenset(ids) not in alternatives
    for number, chosen in enumerate(sorted(alternatives, key=lambda value: sorted(value))):
        candidate = shutil.copytree(baseline, tmp_path / str(number))
        rebuild(candidate, chosen, review)
        result = score_instance(candidate, reference)
        assert not result["components"][REGISTER]["correct"]
        assert result["reward"] == 0


def test_data_only_tray_scan_gate(tmp_path):
    hits = 0
    for pair in [3 * j for j in range(30)]:  # thirty T1 pairs
        workspace = tmp_path / str(pair)
        instruction, _ = install(instance(3 * pair), workspace)
        rows, log = observed(workspace)
        _, targets = select(instruction, rows)
        hits += detectors(rows, log)["tray-window scan"] == targets
    assert hits <= 15, hits


def test_renderer_rejects_a_broken_injection_round_trip(monkeypatch):
    monkeypatch.setattr(c1_invalid, "apply", lambda observed, plan: observed)
    pairing = factors.factors_for_pair(0, CELL.tiers, CELL.category)
    with pytest.raises(model.EngineError, match="does not undo"):
        CELL.build(DeterministicRNG(instance_seed(), "render"), pairing, 0)


def instance_seed():
    family = CascadeC1D1Family()
    return identify(
        family, MasterSeed("review", 20261220, public=True), 0, GenerationConfig()
    ).instance_seed


def test_private_fixture_split_manifest_roundtrip(tmp_path):
    family = CascadeC1D1Family()
    config = GenerationConfig(held_out_fraction=0.5)
    # The seed is a public review constant. The private flag exercises redaction only.
    master = MasterSeed("review-fixture", 20261220, public=False)
    secrets = InMemoryFixtureStore()
    generate(family, master, factors.pair_indices(range(18)), tmp_path, config, secrets=secrets)
    from cascadebench.generate import load_manifest

    full = load_manifest(tmp_path / "manifest.json")
    redacted = public_manifest(full)
    counts = Counter(record.split for record in full.instances)
    print(f"split={dict(counts)}")
    assert redacted.held_out.count == counts["held-out"] > 0
    assert redacted.master_seeds[master.name].value is None
    assert {item.split for item in redacted.instances} == {"public"}
    pairs = sorted({record.index // 3 for record in full.instances})
    assert len(pairs) == 12 and all(p % 3 != 2 for p in pairs)
    for pair in pairs:
        records = [record for record in full.instances if record.index // 3 == pair]
        assert len(records) == 3
        assert len({(record.split, record.instance_seed) for record in records}) == 1
    tasks = tmp_path / "tasks"
    by_index = {record.index: tasks / record.name for record in full.instances}

    def visible_stat(path):
        return {
            item.relative_to(path): (item.stat().st_mtime_ns, item.stat().st_mode)
            for item in path.rglob("*")
        }

    for pair in pairs:
        left, right = (by_index[3 * pair + role] / "environment" for role in (0, 1))
        assert visible_stat(left) == visible_stat(right)
    report = verify_manifest(full, secrets=secrets, out_root=tmp_path, scratch_dir=tmp_path)
    print(report.summary())
    assert report.ok


def test_public_seed_cannot_generate_confidential_split(tmp_path):
    """E10, FIXED 2026-12-08: generate() refuses a held-out split under a public master seed."""
    with pytest.raises(GenerationError, match=r"(?i)public|private"):
        generate(
            CascadeC1D1Family(),
            MasterSeed("review-public-fixture", 20261220, public=True),
            range(9),
            tmp_path,
            GenerationConfig(held_out_fraction=0.5),
            secrets=InMemoryFixtureStore(),
        )


@xfail("E11", "Distributable held-out task metadata must omit a usable instance seed")
def test_task_metadata_cannot_reconstruct_a_held_out_answer():
    family = CascadeC1D1Family()
    config = GenerationConfig(held_out_fraction=1)
    original = render_identity(
        family, identify(family, MasterSeed("review", 20261220), 0, config), config
    )
    metadata = tomllib.loads(original.files["task.toml"].content.decode())["metadata"]
    generator = metadata["generator"]
    if "instance_seed" in generator:
        identity = identity_from_seed(
            family, "redacted", generator["index"], int(generator["instance_seed"]), config
        )
        recovered = render_identity(family, identity, config)
        targets = json.loads(original.files["tests/reference.json"].content)["plan"]["targets"]
        restored = json.loads(recovered.files["tests/reference.json"].content)["plan"]["targets"]
        assert targets != restored, f"reconstructed {len(restored)} target ids from metadata"


def test_clean_has_no_large_audit_offset_except_in_the_background_windows(tmp_path):
    """D-18, D-20: every instance carries legitimate look-alikes of the fault, logged as drifts and
    each with one stray session logged high like the fault's own; the clean one has no other large
    offset (no fault, so no logged fault and no stray of a fault)."""
    _, reference = install(instance(2), tmp_path)
    _, log = observed(tmp_path)
    planted = {
        (r["session"], r["sensor_id"]) for r in reference["world_obs"]["tables"]["background"]
    }
    specs = reference["plan"]["background_specs"]
    strays = {(spec["alarm"][0], spec["alarm"][1]) for spec in specs}
    assert planted and len(specs) == len(strays) == 2
    for spec in specs:  # the whole window is logged, a session without a reading of it included
        planted |= {(s, spec["sensor"]) for s in range(spec["first"], spec["last"] + 1)}
    for row in log:
        if abs(int(row["offset_mm"])) > 2:
            cell = (int(row["session"]), row["sensor_id"])
            assert cell in planted or cell in strays, row


def test_as_built_distinguishes_clean_log_decoys(tmp_path):
    install(instance(2), tmp_path)
    _, log = observed(tmp_path)
    assert any(row["calibration_state"] == "drift" for row in log)
    doc = Path(__file__).resolve().parents[2] / "docs" / "ENGINE.md"
    assert "the clean instance has none (it has no fault)" not in doc.read_text()


def test_packaged_scorer_ignores_other_installed_revision(tmp_path):
    task = instance(0)
    candidate = tmp_path / "workspace"
    instruction, _ = install(task, candidate)
    review, ids = select(instruction, observed(candidate)[0])
    rebuild(candidate, ids, review)
    for name, spec in task.files.items():
        if name.startswith("tests/"):
            local = tmp_path / name
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(spec.content)
    roots = tmp_path / "tests/score.py"
    program = (
        "import runpy,sys\n"
        "sys.path.append(sys.argv[1])\n"
        "from cascadebench.generate.scenarios import d1_growth_spec as other\n"
        "other.TICKS = ('unexpected external figure specification',)\n"
        "sys.argv = sys.argv[2:]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    src = Path(__file__).resolve().parents[2] / "src"
    clean = subprocess.run(
        [sys.executable, "-I", "-S", str(roots), str(candidate)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(clean.stdout)["reward"] == 1
    contaminated = subprocess.run(
        [sys.executable, "-I", "-S", "-c", program, str(src), str(roots), str(candidate)],
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(contaminated.stdout)
    print("isolated", 1, "foreign installation", result["reward"])
    assert result["reward"] == 1
