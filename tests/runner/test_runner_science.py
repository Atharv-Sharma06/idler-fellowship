"""Collecting the verifier's ``science_metrics.json`` into ``results.jsonl`` (docs/METRICS.md).

``null`` stays ``null`` (a metric undefined by construction is never turned into 0), a missing or
unusable file is a recorded problem on the row, and only the whitelisted difficulty factors of the
task's metadata are copied.  Synthetic files; the real ones come from the verifiers of the tasks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, free_spec, no_sweep

from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.runner import RetryPolicy, run
from cascadebench.runner.science import (
    SCIENCE_FILE,
    read_science,
    science_fields,
    task_declares_science,
    task_metadata,
    task_role,
)

METRICS = {
    "correction_propagation_completeness": 1.0,
    "downstream_artifact_correctness": 1.0,
    "stale_artifact_rate": 0.0,
    "unnecessary_modification_rate": 0.0,
    "preservation_of_unaffected_information": 1.0,
    "scientific_conclusion_correctness": 1.0,
    "end_to_end_workflow_consistency": True,
}
COMPONENT = {
    "affected": True,
    "correct": True,
    "error": None,
    "preserved_facts": 8,
    "stale": False,
    "stale_facts": 0,
    "unchanged_facts": 8,
    "unnecessary": False,
}


def document(**metrics: Any) -> dict[str, Any]:
    return {"reward": 1, "metrics": {**METRICS, **metrics}, "components": {"report.md": COMPONENT}}


def trial_with(tmp_path: Path, content: str | dict[str, Any] | None) -> Path:
    trial = tmp_path / "trial"
    (trial / "verifier").mkdir(parents=True)
    if content is not None:
        text = content if isinstance(content, str) else json.dumps(content)
        (trial / "verifier" / SCIENCE_FILE).write_text(text)
    return trial


def test_a_good_file_is_read_whole_and_null_stays_null(tmp_path: Path) -> None:
    trial = trial_with(
        tmp_path, document(correction_propagation_completeness=None, stale_artifact_rate=None)
    )
    record = read_science(trial, declared=True, harbor_reward=1.0)
    assert record.status == "ok" and record.problem is None and record.reward == 1.0
    assert record.metrics is not None
    assert record.metrics["correction_propagation_completeness"] is None  # never 0
    assert record.metrics["stale_artifact_rate"] is None
    assert record.metrics["end_to_end_workflow_consistency"] is True
    assert record.components == {"report.md": COMPONENT}
    fields = science_fields(record)
    assert (
        fields["science_file"] == "ok"
        and fields["science_metrics"]["scientific_conclusion_correctness"] == 1.0
    )
    assert json.loads(json.dumps(fields))["science_metrics"]["stale_artifact_rate"] is None


@pytest.mark.parametrize(
    ("content", "declared", "status", "match"),
    [
        (None, True, "missing", "is missing"),
        (None, False, "not-applicable", None),
        ("{not json", True, "unparsable", "not valid JSON"),
        ('{"metrics": {"x": NaN}}', True, "unparsable", "non-finite"),
        ("[1, 2]", True, "invalid", "no metrics object"),
        ({"reward": 1}, True, "invalid", "no metrics object"),
        ({"metrics": {"cpc": "high"}}, True, "invalid", "not numbers, booleans or null"),
        ({"metrics": {"cpc": [1]}}, True, "invalid", "not numbers"),
        # one level of {name: scalar} is allowed (see the next test); anything else under a name is not
        ({"metrics": {"by_file": {"report.md": "high"}}}, True, "invalid", "by_file"),
        ({"metrics": {"by_file": {"report.md": {"deeper": 1.0}}}}, True, "invalid", "by_file"),
        ({"metrics": {"by_file": {"report.md": [1.0]}}}, True, "invalid", "by_file"),
    ],
)
def test_a_missing_or_unusable_file_is_a_recorded_problem(
    tmp_path: Path, content: Any, declared: bool, status: str, match: str | None
) -> None:
    record = read_science(trial_with(tmp_path, content), declared=declared, harbor_reward=1.0)
    assert record.status == status and record.metrics is None
    assert (record.problem is None) if match is None else (match in (record.problem or ""))


def test_a_per_file_metric_is_kept_whole_with_null_still_null(tmp_path: Path) -> None:
    """The pipeline verifier writes ``claim_correctness_by_file`` as a mapping of file to rate.

    It used to make the whole file ``invalid``: every pipeline trial then lost its components and
    the failure taxonomy filed it as having no scientific record (found 2026-12-08).
    """
    per_file = {"docs/report.md": 1.0, "docs/summary.md": 0.5, "docs/methods.md": None}
    trial = trial_with(tmp_path, document(claim_correctness_by_file=per_file))
    record = read_science(trial, declared=True, harbor_reward=1.0)
    assert record.status == "ok" and record.problem is None
    assert record.metrics is not None
    assert record.metrics["claim_correctness_by_file"] == per_file
    assert record.metrics["claim_correctness_by_file"]["docs/methods.md"] is None  # never 0
    assert record.components == {"report.md": COMPONENT}
    row = json.loads(json.dumps(science_fields(record)))
    assert row["science_metrics"]["claim_correctness_by_file"] == per_file


def test_a_reward_that_disagrees_with_reward_txt_is_reported_not_resolved(tmp_path: Path) -> None:
    record = read_science(trial_with(tmp_path, document()), declared=True, harbor_reward=0.0)
    assert record.status == "ok" and "differs from reward.txt" in (record.problem or "")
    assert record.metrics is not None  # kept: nothing is chosen silently
    odd = {**document(), "components": [1]}
    assert "components is not an object" in (
        read_science(trial_with(tmp_path / "x", odd), declared=True, harbor_reward=1.0).problem
        or ""
    )


def test_the_task_declares_science_metrics_when_its_tests_name_the_file(tmp_path: Path) -> None:
    task = tmp_path / "t"
    (task / "tests").mkdir(parents=True)
    (task / "tests" / "test.sh").write_text(
        "python3 score.py > /logs/verifier/science_metrics.json\n"
    )
    other = tmp_path / "u"
    (other / "tests").mkdir(parents=True)
    (other / "tests" / "test.sh").write_text("echo 1 > /logs/verifier/reward.txt\n")
    assert task_declares_science(str(task)) and not task_declares_science(str(other))
    assert not task_declares_science(str(tmp_path / "none"))


def test_only_the_whitelisted_factors_of_the_metadata_are_copied(tmp_path: Path) -> None:
    (tmp_path / "task.toml").write_text(
        '[task]\nname = "x/y"\n[metadata]\ncorrection_required = true\ndependency_depth = 3\n'
        'correction_form = "units"\nbranches = 2\nconclusion_changes = false\n'
        'invalid_records = "r1,r2"\nsecret_note = "answer"\ndifficulty = "easy"\n'
        'hint_level = "none"\ntier = "T2"\ndomain = "assay"\nartifact_count = 21\narm = "clean"\n'
        'register_rows = 912\nrows_class = "M"\nhidden_dependents = 2\ncache_key = "name_rows"\n'
        'hidden_carriers = "methods+export"\nsecret_key = "name"\n'
        '[metadata.generator]\ninstance_seed = "123"\n'
    )
    metadata = task_metadata(tmp_path)
    assert metadata == {
        "correction_required": True,
        "dependency_depth": 3,
        "correction_form": "units",
        "branches": 2,
        "conclusion_changes": False,
        "invalid_records": "r1,r2",
        "artifact_count": 21,
        "hint_level": "none",
        "tier": "T2",
        "domain": "assay",
        "arm": "clean",
        "difficulty": "easy",
        "register_rows": 912,
        "rows_class": "M",
        "hidden_dependents": 2,
        "hidden_carriers": "methods+export",
        "cache_key": "name_rows",
    }
    assert "secret_note" not in metadata and "secret_key" not in metadata
    assert "generator" not in metadata
    # arm = "clean" names the role whatever correction_required says (review M4-10), as in the
    # pair-level analysis (cli.pairs.is_clean_arm)
    assert task_role(metadata) == "clean"
    assert (
        task_role({"correction_required": True}) == "correction"
        and task_role({"correction_required": False}) == "control"
    )
    assert task_role({}) is None and task_metadata(tmp_path / "missing") == {}


# --------------------------------------------------------------------------- in the control loop


def science_task(task: Path, *, correction: bool, **factors: Any) -> None:
    (task / "tests" / "test.sh").write_text("score > /logs/verifier/science_metrics.json\n")
    lines = [f"correction_required = {str(correction).lower()}"]
    lines += [f"{k} = {json.dumps(v)}" for k, v in factors.items()]
    with (task / "task.toml").open("a") as handle:
        handle.write("\n[metadata]\n" + "\n".join(lines) + "\n")


def rows_of(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]


def test_the_rows_carry_the_metrics_the_components_and_the_task_factors(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    alpha, beta = tasks
    science_task(alpha, correction=True, dependency_depth=3, conclusion_changes=True)
    science_task(beta, correction=False, dependency_depth=3)

    def decide(_c: int, _s: Any, task: Path, agent: Any) -> Any:
        if agent.name == "oracle":
            return "VALID"
        if task.name == "alpha":
            return ("VALID", {"science": document(), "reward": 1.0})
        return (
            "VALID",
            {
                "science": document(
                    correction_propagation_completeness=None, stale_artifact_rate=None
                ),
                "reward": 1.0,
            },
        )

    fake = FakeHarbor(decide)
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=1))
    run(spec, run_dir=tmp_path / "run", settings=settings, launcher=fake, sweeper=no_sweep)
    rows = {(r["task_id"], r["condition"]): r for r in rows_of(tmp_path / "run")}
    correction = rows[("alpha", "nop")]
    assert correction["science_file"] == "ok" and correction["role"] == "correction"
    assert correction["task_metadata"] == {
        "correction_required": True,
        "dependency_depth": 3,
        "conclusion_changes": True,
    }
    assert correction["science_metrics"]["correction_propagation_completeness"] == 1.0
    assert correction["science_components"]["report.md"]["correct"] is True
    assert correction["science_problem"] is None  # the file and reward.txt agree
    control = rows[("beta", "nop")]
    assert control["role"] == "control"
    assert control["science_metrics"]["correction_propagation_completeness"] is None  # never 0
    assert control["science_metrics"]["stale_artifact_rate"] is None
    assert control["science_metrics"]["downstream_artifact_correctness"] == 1.0


def test_problems_are_recorded_on_the_row_and_in_the_events_never_silent(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    alpha, beta = tasks
    science_task(alpha, correction=True)
    science_task(beta, correction=True)

    def decide(_c: int, _s: Any, task: Path, agent: Any) -> Any:
        if agent.name == "nop":
            return "VALID"
        return (
            ("VALID", {"science": "garbage"}) if task.name == "alpha" else "VALID"
        )  # beta: no file

    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=1))
    run(
        spec,
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=FakeHarbor(decide),
        sweeper=no_sweep,
    )
    rows = {(r["task_id"], r["condition"]): r for r in rows_of(tmp_path / "run")}
    assert rows[("alpha", "oracle")]["science_file"] == "unparsable"
    assert rows[("alpha", "oracle")]["science_metrics"] is None
    assert "not valid JSON" in rows[("alpha", "oracle")]["science_problem"]
    assert rows[("beta", "oracle")]["science_file"] == "missing"
    assert "is missing" in rows[("beta", "oracle")]["science_problem"]
    problems = [
        e
        for e in read_events(tmp_path / "run" / "events.jsonl")
        if e["event"] == "reconcile.science_problem"
    ]
    assert (
        len(problems) == 4
    )  # the 2 rows above and the 2 nop rows (no file at all): all in the events


def test_a_scorer_that_reports_an_unreadable_artifact_gives_the_agent_a_failed_trial(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """The verifier ran and wrote reward 0 with an ``error`` component: an agent outcome, valid,
    counted in the denominator (not infrastructure, not excluded), the error kept on the row."""
    alpha, _ = tasks
    science_task(alpha, correction=True)
    unreadable = document(
        correction_propagation_completeness=0.0,
        downstream_artifact_correctness=0.0,
        end_to_end_workflow_consistency=False,
    )
    unreadable["reward"] = 0
    unreadable["components"] = {
        "report.md": {**COMPONENT, "correct": False, "error": "unreadable: not valid UTF-8"}
    }

    def decide(_c: int, _s: Any, task: Path, agent: Any) -> Any:
        if agent.name == "oracle" or task.name != "alpha":
            return "VALID"
        return ("VALID", {"science": unreadable, "reward": 0.0})

    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=3))
    fake = FakeHarbor(decide)
    run(spec, run_dir=tmp_path / "run", settings=settings, launcher=fake, sweeper=no_sweep)
    row = {(r["task_id"], r["condition"]): r for r in rows_of(tmp_path / "run")}[("alpha", "nop")]
    assert row["status"] == "VALID" and row["outcome_key"] == "agent.verified"
    assert row["outcome_class"] == "agent" and row["valid"] is True and row["reward"] == 0.0
    assert row["infra_failures"] == 0 and row["final_failure"] is False  # never retried
    assert row["science_file"] == "ok" and row["science_problem"] is None
    assert row["science_components"]["report.md"]["error"] == "unreadable: not valid UTF-8"
    assert row["science_metrics"]["end_to_end_workflow_consistency"] is False
    assert len(fake.calls) == 1


def test_a_task_without_science_metrics_is_not_applicable_and_a_failed_unit_is_not_read(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(lambda _c, _s, _t, agent: "INFRA_ERROR" if agent.name == "nop" else "VALID")
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=1))
    run(spec, run_dir=tmp_path / "run", settings=settings, launcher=fake, sweeper=no_sweep)
    for row in rows_of(tmp_path / "run"):
        assert row["science_problem"] is None and row["science_metrics"] is None
        assert row["science_file"] == (
            "not-applicable" if row["condition"] == "oracle" else "not-read"
        )
        assert row["task_metadata"] == {} and row["role"] is None
