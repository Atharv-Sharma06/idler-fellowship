"""A paid or preregistered run marks its instances used before it spends (docs/DECISIONS.md R-7).

The instances are real generated instances of a tiny test family (``tests/generate/gen_helpers``)
in an output root under ``tmp_path``; Harbor is the fake one.  Nothing here is paid: the paid
cases use a temporary ledger and a launcher that writes trial directories.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from runner_fakes import FakeHarbor, free_spec, make_task, no_sweep

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.generate import (
    GenerationConfig,
    InstanceUsedError,
    MasterSeed,
    generate,
    is_used,
)
from cascadebench.hashing import hash_tree
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    InstanceMarkError,
    RunLimits,
    run,
    spec_hash,
)
from cascadebench.runner.marking import mark_reason

SEED = MasterSeed("runner-marking", 77, public=True)
PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="marking fixture"),
)
NAME = "rt-mark"


def _gen_helpers() -> ModuleType:
    """``tests/generate/gen_helpers.py`` (its tiny family), loaded without touching sys.path.

    It is registered in ``sys.modules`` because the generator reads a family's source code.
    """
    name = "_marking_gen_helpers"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).parents[1] / "generate" / "gen_helpers.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


HELPERS = _gen_helpers()


@pytest.fixture
def out_root(tmp_path: Path) -> Path:
    """An output root with two generated instances and their manifest."""
    root = tmp_path / "generated"
    generate(HELPERS.MiniFamily(), SEED, [0, 1], root, GenerationConfig())
    return root


def _instances(root: Path) -> list[Path]:
    return sorted(p for p in (root / "tasks").iterdir() if p.is_dir())


def _events(run_dir: Path, kind: str) -> list[dict[str, Any]]:
    """The fields of every event ``kind`` of the run."""
    return [e["fields"] for e in read_events(run_dir / "events.jsonl") if e["event"] == kind]


def _paid_spec(tasks: list[Path], tmp_path: Path, **extra: Any) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    if not secrets.exists():
        secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    params: dict[str, Any] = {
        "name": NAME,
        "tasks": tuple(tasks),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), PAID),
        "attempts": 1,
        "secrets_env_file": secrets,
        "limits": RunLimits(halt_factor="100"),
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="marking test grant", ref="marking")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment=NAME,
        limit=Decimal("40"),
        approved_by="pytest",
        instruction="marking fixture on a temporary ledger",
    )
    return ledger


def _paid_launcher() -> FakeHarbor:
    def decide(_call: int, _spec: Any, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("VALID", {"cost": "0.10", "cost_source": "claude_code_estimate"})
        return "VALID"

    return FakeHarbor(decide)


# --------------------------------------------------------------------------- when


def test_which_runs_mark() -> None:
    tasks = [Path("/nonexistent/tasks/x")]
    assert mark_reason(free_spec(tasks)) is None
    assert mark_reason(free_spec(tasks, preregistered=True)) == "preregistered"
    secrets = Path("/nonexistent/.env")
    paid = ExperimentSpec(
        name=NAME, tasks=tuple(tasks), conditions=(PAID,), secrets_env_file=secrets
    )
    assert mark_reason(paid) == "paid"
    both = paid.model_copy(update={"preregistered": True})
    assert mark_reason(both) == "paid and preregistered"


def test_preregistered_is_part_of_the_identity_only_when_true(tmp_path: Path) -> None:
    tasks = [tmp_path / "t"]
    plain = free_spec(tasks)
    assert spec_hash(plain) == spec_hash(free_spec(tasks, preregistered=False))
    assert spec_hash(plain) != spec_hash(free_spec(tasks, preregistered=True))


# --------------------------------------------------------------------------- free runs


def test_a_free_run_that_is_not_preregistered_marks_nothing(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    report = run(
        free_spec(_instances(out_root)),
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
    )
    assert report.complete
    assert not (out_root / "used").exists()
    assert not any(is_used(out_root, p.name) for p in _instances(out_root))
    assert _events(tmp_path / "run", "instances.marked_used") == []


def test_a_dry_run_marks_nothing_even_when_preregistered(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    lines: list[str] = []
    run(
        free_spec(_instances(out_root), preregistered=True),
        run_dir=tmp_path / "run",
        settings=settings,
        dry_run=True,
        echo=lines.append,
    )
    assert not (out_root / "used").exists()


def test_a_preregistered_run_marks_every_instance_before_its_first_batch(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    instances = _instances(out_root)
    seen_at_launch: list[bool] = []

    class Checking(FakeHarbor):
        def __call__(self, spec: Any, **kwargs: Any) -> Any:
            seen_at_launch.append(all(is_used(out_root, p.name) for p in instances))
            return super().__call__(spec, **kwargs)

    run_dir = tmp_path / "run"
    report = run(
        free_spec(instances, preregistered=True, batch_size=1),
        run_dir=run_dir,
        settings=settings,
        launcher=Checking(),
        sweeper=no_sweep,
    )
    assert report.complete and seen_at_launch and all(seen_at_launch)
    manifest = json.loads((out_root / "manifest.json").read_text())
    assert all(record["used"] for record in manifest["instances"])
    for task in instances:
        marker = json.loads((out_root / "used" / f"{task.name}.json").read_text())
        assert marker["tree_digest"] == hash_tree(task).digest
        assert "rt-unit" in marker["note"] and "preregistered" in marker["note"]
        assert str(tmp_path) not in marker["note"]  # the marker may be published: no path
    # once per invocation, before the first of several batches
    (event,) = _events(run_dir, "instances.marked_used")
    assert event["reason"] == "preregistered"
    assert sorted(m["task"] for m in event["marked"]) == sorted(p.name for p in instances)
    launches = [e for e in read_events(run_dir / "events.jsonl") if e["event"] == "batch.launch"]
    assert len(launches) > 1
    order = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert order.index("instances.marked_used") < order.index("batch.launch")


def test_resuming_marks_again_harmlessly(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    spec = free_spec(_instances(out_root), preregistered=True, batch_size=1)
    run_dir = tmp_path / "run"
    run(
        spec,
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        max_batches=1,
    )
    markers = {p.name: p.read_bytes() for p in (out_root / "used").iterdir()}
    report = run(spec, run_dir=run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert report.complete
    assert {p.name: p.read_bytes() for p in (out_root / "used").iterdir()} == markers
    assert len(_events(run_dir, "instances.marked_used")) == 2


def test_hand_written_tasks_are_listed_not_marked(tmp_path: Path, settings: Settings) -> None:
    task = make_task(tmp_path / "hand", "alpha")
    run_dir = tmp_path / "run"
    report = run(
        free_spec([task], preregistered=True),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
    )
    assert report.complete
    (event,) = _events(run_dir, "instances.marked_used")
    assert event["marked"] == [] and event["not_generated"] == ["alpha"]


# --------------------------------------------------------------------------- fail closed


def _refused_launch(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("nothing may be launched when the instances cannot be marked")


def test_an_instance_outside_an_output_root_stops_the_run_before_any_launch(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    loose = tmp_path / "loose" / _instances(out_root)[0].name
    shutil.copytree(_instances(out_root)[0], loose)
    run_dir = tmp_path / "run"
    with pytest.raises(InstanceMarkError, match="outside an output root"):
        run(
            free_spec([loose], preregistered=True),
            run_dir=run_dir,
            settings=settings,
            launcher=_refused_launch,
            sweeper=no_sweep,
        )
    (manifest,) = [json.loads(p.read_text()) for p in (run_dir / "batches").iterdir()]
    assert manifest["state"] == "refused"
    assert _events(run_dir, "instances.mark_failed")
    assert not list((run_dir / "jobs").iterdir()) if (run_dir / "jobs").exists() else True


def test_an_instance_changed_after_the_snapshot_is_not_marked(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    instances = _instances(out_root)
    spec = free_spec(instances, preregistered=True)
    run_dir = tmp_path / "run"
    run(
        spec,
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        max_batches=0,
    )  # snapshots taken, nothing launched or marked
    assert not (out_root / "used").exists()
    (instances[0] / "instruction.md").write_text("changed after the run started\n")
    with pytest.raises(InstanceMarkError, match="differs from the snapshot"):
        run(spec, run_dir=run_dir, settings=settings, launcher=_refused_launch, sweeper=no_sweep)
    assert not is_used(out_root, instances[0].name)


def test_a_paid_run_marks_after_the_gate_and_before_any_spend(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    instances = _instances(out_root)
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    report = run(
        _paid_spec(instances, tmp_path),
        run_dir=run_dir,
        settings=settings,
        ledger=ledger,
        launcher=_paid_launcher(),
        sweeper=no_sweep,
    )
    assert report.complete
    assert all(is_used(out_root, p.name) for p in instances)
    order = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert order.index("budget.reserved") < order.index("instances.marked_used")
    assert order.index("instances.marked_used") < order.index("batch.launch")
    (event,) = _events(run_dir, "instances.marked_used")
    assert event["reason"] == "paid"


def test_a_paid_run_that_cannot_mark_hands_its_reservation_back(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    loose = tmp_path / "loose" / _instances(out_root)[0].name
    shutil.copytree(_instances(out_root)[0], loose)
    ledger = _ledger(tmp_path)
    with pytest.raises(InstanceMarkError):
        run(
            _paid_spec([loose], tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_refused_launch,
            sweeper=no_sweep,
        )
    balance = ledger.experiment_balance(NAME)
    assert balance.reserved == 0 and balance.spent == 0


def test_a_used_instance_is_never_regenerated_with_other_bytes(
    tmp_path: Path, out_root: Path, settings: Settings
) -> None:
    instances = _instances(out_root)
    before = {p.name: hash_tree(p).digest for p in instances}
    run(
        free_spec(instances, preregistered=True),
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
    )
    with pytest.raises(InstanceUsedError):
        generate(
            HELPERS.ChangedMiniFamily(),
            SEED,
            [0, 1],
            out_root,
            GenerationConfig(),
            regenerate=True,
        )
    assert {p.name: hash_tree(p).digest for p in instances} == before
