"""``cb analyze``: model kinds, the infrastructure table, the sensitivity report, the diagnostics.

Synthetic run directories (``spec.json`` and ``results.jsonl``; ``runner.status`` is replaced like
in ``test_cli_analyze_status.py``).  The expected numbers are computed by hand in the comments.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import SMOKE

import cascadebench.runner as runner
from cascadebench.cli.metrics import aggregate_science
from cascadebench.cli.sensitivity import (
    ModelKindError,
    group_by_model_kind,
    infrastructure_summary,
)
from cascadebench.harbor.routes import DEFAULT_LOCAL_ALIAS
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    ModelInfoSpec,
    RunStatus,
    SamplingSpec,
    spec_hash,
)


def spec(attempts: int = 2) -> ExperimentSpec:
    return ExperimentSpec(
        name="cli-kinds",
        tasks=(SMOKE,),
        attempts=attempts,
        routes={"gateway_config": "/nonexistent/gateway.toml"},
        conditions=(
            ConditionSpec(id="oracle", agent="oracle"),
            ConditionSpec(
                id="local-qwen",
                agent="terminus-2",
                route="local",
                model=f"openai/{DEFAULT_LOCAL_ALIAS}",
                base_url="http://127.0.0.1:11435/v1",
                api_key_name="CB_LOCAL_DUMMY",
                api_key_value="dummy",
                sampling=SamplingSpec(temperature=1.0, max_tokens=8192, seed="unseeded"),
                model_info=ModelInfoSpec(max_input_tokens=57344, max_output_tokens=8192),
            ),
            ConditionSpec(
                id="opus-gw",
                agent="terminus-2",
                route="gateway",
                model="anthropic/claude-opus-5-5",
                base_url="http://127.0.0.1:18435",
                api_key_name="CB_GATEWAY_TOKEN",
                sampling=SamplingSpec(
                    temperature="provider-default", max_tokens=4096, seed="unseeded"
                ),
                cost=CostAssumption(expected_usd="0.4", upper_usd="1.2", assumption="test"),
            ),
        ),
    )


def make_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], attempts: int = 2
) -> Path:
    exp = spec(attempts)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "spec.json").write_text(json.dumps(exp.model_dump(mode="json")))
    (run_dir / "results.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    )
    fake = RunStatus(
        experiment=exp.name,
        run_dir=run_dir,
        spec_hash=spec_hash(exp),
        n_units=len(rows),
        states={"done": len(rows)},
        statuses={},
        by_condition={},
        open_batches=(),
        closed_batches=(),
        damaged_trials=(),
        complete=True,
    )
    monkeypatch.setattr(runner, "status", lambda _path: fake)
    return run_dir


def row(
    task: str, condition: str, attempt: int, reward: float | None, **extra: Any
) -> dict[str, Any]:
    kinds = {"oracle": None, "local-qwen": "local", "opus-gw": "api"}
    routes = {"oracle": "free", "local-qwen": "local", "opus-gw": "gateway"}
    base: dict[str, Any] = {
        "task_id": task,
        "condition": condition,
        "attempt": attempt,
        "reward": reward,
        "valid": reward is not None,
        "status": "VALID" if reward is not None else "unresolved-infra",
        "final_failure": reward is None,
        "route": routes[condition],
        "model_kind": kinds[condition],
        "infra_failures": 0,
        "trial_attempts": 1,
        "outcome_class": "agent" if reward is not None else "infra",
    }
    base.update(extra)
    return base


def read(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "analysis.json").read_text())


# --------------------------------------------------------------------------- model kinds


def test_local_and_api_conditions_are_never_compared_unless_asked(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [
        row(f"t{t}", c, a, 1.0 if c != "oracle" or t else 0.0)
        for t in range(3)
        for a in range(2)
        for c in ("oracle", "local-qwen", "opus-gw")
    ]
    run_dir = make_run(tmp_path, monkeypatch, rows)
    refused = cli("analyze", str(run_dir), "--pair", "local-qwen:opus-gw")
    assert refused.exit_code == 3, refused.output
    assert "different experimental conditions" in refused.output
    assert (
        "--allow-mixed-model-kinds" in refused.output and not (run_dir / "analysis.json").exists()
    )
    allowed = cli(
        "analyze", str(run_dir), "--pair", "local-qwen:opus-gw", "--allow-mixed-model-kinds"
    )
    assert allowed.exit_code == 0, allowed.output
    assert [g["model_kind"] for g in read(run_dir)["groups"]] == ["api", "local", "mixed"]
    assert "== model kind: mixed ==" in allowed.output


def test_each_kind_is_analysed_on_its_own_with_the_baselines_in_both(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [
        row(f"t{t}", c, a, 1.0 if c == "oracle" else 0.0)
        for t in range(3)
        for a in range(2)
        for c in ("oracle", "local-qwen", "opus-gw")
    ]
    run_dir = make_run(tmp_path, monkeypatch, rows)
    result = cli("analyze", str(run_dir), "--pair", "local-qwen:oracle", "--pair", "opus-gw:oracle")
    assert result.exit_code == 0, result.output
    document = read(run_dir)
    groups = {g["model_kind"]: g for g in document["groups"]}
    assert set(groups) == {"local", "api"}
    assert groups["local"]["conditions"] == ["local-qwen", "oracle"] and groups["local"][
        "pairs"
    ] == [["local-qwen", "oracle"]]
    assert groups["api"]["conditions"] == ["opus-gw", "oracle"]
    for group in groups.values():  # each group's p-values are adjusted over its own pairs
        assert group["report"]["family_size"] == 1
    assert document["model_kinds"] == {"oracle": None, "local-qwen": "local", "opus-gw": "api"}
    assert "== model kind: local ==" in result.output and "== model kind: api ==" in result.output


def test_a_run_with_only_baseline_rows_is_a_clear_error_not_a_traceback(
    cli, tmp_path: Path, monkeypatch
) -> None:
    """The spec has model conditions but no row of any of them exists yet (found by the pair-level
    analysis builder: ``group_documents[0]`` raised IndexError)."""
    rows = [row(f"t{t}", "oracle", a, 1.0) for t in range(3) for a in range(2)]
    run_dir = make_run(tmp_path, monkeypatch, rows)
    result = cli("analyze", str(run_dir))
    assert result.exit_code != 0 and "Traceback" not in result.output, result.output
    assert "no model condition has a result yet" in result.output
    assert not (run_dir / "analysis.json").exists()


def test_group_by_model_kind_directly() -> None:
    kinds = {"o": None, "l": "local", "a": "api"}
    with pytest.raises(ModelKindError, match="compare a local condition with an API condition"):
        group_by_model_kind(kinds, [("l", "a")], allow_mixed=False)
    one = group_by_model_kind({"o": None, "l": "local"}, [("l", "o")], allow_mixed=False)
    assert len(one) == 1 and one[0]["model_kind"] == "local"
    free = group_by_model_kind({"o": None, "n": None}, [("o", "n")], allow_mixed=False)
    assert free[0]["model_kind"] is None


# --------------------------------------------------------------------------- infrastructure and sensitivity


def infra_rows() -> list[dict[str, Any]]:
    """Condition ``local-qwen``: t0 = [1, unresolved], t1 = [1, 0], t2 = [0, 0]; oracle all 1."""
    rewards = {
        ("t0", 0): 1.0,
        ("t0", 1): None,
        ("t1", 0): 1.0,
        ("t1", 1): 0.0,
        ("t2", 0): 0.0,
        ("t2", 1): 0.0,
    }
    rows = []
    for (task, attempt), reward in rewards.items():
        extra = (
            {"infra_failures": 3, "trial_attempts": 3, "outcome_key": "infra.unexpected"}
            if reward is None
            else {}
        )
        rows.append(row(task, "local-qwen", attempt, reward, **extra))
        rows.append(row(task, "oracle", attempt, 1.0))
    return rows


def test_unresolved_infrastructure_failures_get_a_table_and_a_sensitivity_analysis(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, infra_rows())
    result = cli("analyze", str(run_dir), "--pair", "local-qwen:oracle")
    assert result.exit_code == 0, result.output  # no policy given: exclude is the stated primary
    document = read(run_dir)
    assert document["invalid_policy"] == "exclude"
    infra = document["infrastructure"]["local-qwen"]
    assert infra["unresolved_infra"] == 1 and infra["reasons"] == {"infra.unexpected": 1}
    assert infra["unresolved_rate"] == pytest.approx(1 / 6)
    assert (infra["infra_attempts"], infra["trial_attempts"]) == (
        3,
        8,
    )  # 3 of the 8 attempts failed
    assert infra["attempt_failure_rate"] == pytest.approx(3 / 8)
    sens = document["groups"][0]["sensitivity"]
    pri, sec = (
        sens["conditions"]["local-qwen"]["primary"],
        sens["conditions"]["local-qwen"]["sensitivity"],
    )
    # excluded: task means 1.0, 0.5, 0.0 -> 0.5 ; counted as failures: 0.5, 0.5, 0.0 -> 1/3
    assert pri["mean"] == pytest.approx(0.5) and sec["mean"] == pytest.approx(1 / 3)
    assert sens["conditions"]["local-qwen"]["delta_mean"] == pytest.approx(1 / 3 - 0.5)
    assert (pri["n_trials_analysed"], pri["n_excluded"]) == (5, 1)  # the sample size effect, stated
    assert (sec["n_trials_analysed"], sec["n_counted_as_zero"]) == (6, 1)
    assert sens["conditions"]["oracle"]["delta_mean"] == pytest.approx(0)
    assert sens["pairs"][0]["pair"] == ["local-qwen", "oracle"]
    assert sens["pairs"][0]["delta_diff"] == pytest.approx((1 / 3 - 1) - (0.5 - 1))
    for text in (
        "sensitivity: primary = exclude",
        "infrastructure failures",
        "unresolved",
        "infra.unexpected 1",
        "counted as failures",
    ):
        assert text in result.output
    unusable = cli("analyze", str(run_dir), "--no-sensitivity", "--out", str(tmp_path / "x.json"))
    assert unusable.exit_code != 0 and "unusable" in unusable.output.lower()  # no silent default
    explicit = cli(
        "analyze",
        str(run_dir),
        "--no-sensitivity",
        "--invalid-policy",
        "count_as_zero",
        "--out",
        str(tmp_path / "y.json"),
    )
    assert explicit.exit_code == 0 and "sensitivity: primary" not in explicit.output


def test_a_clean_run_has_no_sensitivity_block_unless_asked(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [
        row(f"t{t}", c, a, 1.0)
        for t in range(3)
        for a in range(2)
        for c in ("oracle", "local-qwen")
    ]
    run_dir = make_run(tmp_path, monkeypatch, rows)
    plain = cli("analyze", str(run_dir), "--pair", "local-qwen:oracle")
    assert plain.exit_code == 0 and "sensitivity: primary" not in plain.output
    asked = cli("analyze", str(run_dir), "--pair", "local-qwen:oracle", "--sensitivity")
    assert (
        asked.exit_code == 0
        and "No unit ended as an unresolved infrastructure failure" in asked.output
    )
    summary = infrastructure_summary(rows)
    assert summary["oracle"]["unresolved_infra"] == 0 and summary["oracle"]["unresolved_rate"] == 0


# --------------------------------------------------------------------------- diagnostics, cost, time


def sci(**metrics: Any) -> dict[str, Any]:
    base = {
        "correction_propagation_completeness": 1.0,
        "downstream_artifact_correctness": 1.0,
        "stale_artifact_rate": 0.0,
        "unnecessary_modification_rate": 0.0,
        "preservation_of_unaffected_information": 1.0,
        "scientific_conclusion_correctness": 1.0,
        "end_to_end_workflow_consistency": True,
    }
    return {"science_file": "ok", "science_metrics": {**base, **metrics}, "science_problem": None}


def science_rows() -> list[dict[str, Any]]:
    """Condition local-qwen on two correction tasks (c1 depth 2, c2 depth 3) and two controls."""
    meta = {
        "c1": {"correction_required": True, "dependency_depth": 2, "conclusion_changes": True},
        "c2": {"correction_required": True, "dependency_depth": 3, "conclusion_changes": False},
        "k1": {"correction_required": False, "dependency_depth": 2},
        "k2": {"correction_required": False, "dependency_depth": 3},
    }
    cpc = {("c1", 0): 1.0, ("c1", 1): 0.5, ("c2", 0): 0.0, ("c2", 1): 0.0}
    rows = []
    for task, tm in meta.items():
        for attempt in range(2):
            correction = tm["correction_required"]
            metrics = sci(
                correction_propagation_completeness=cpc[(task, attempt)] if correction else None,
                stale_artifact_rate=0.0 if correction else None,
                downstream_artifact_correctness=0.5 if attempt else 1.0,
            )
            rows.append(
                row(
                    task,
                    "local-qwen",
                    attempt,
                    1.0 if cpc.get((task, attempt)) == 1.0 or not correction else 0.0,
                    task_metadata=tm,
                    role="correction" if correction else "control",
                    agent_execution_s=20.0 + 10 * attempt,
                    duration_s=35.0,
                    cost_usd=None,
                    **metrics,
                )
            )
    return rows


def test_diagnostics_are_aggregated_per_condition_role_and_factor_without_zero_filling() -> None:
    rows = science_rows()
    rows.append(
        row(
            "k2",
            "local-qwen",
            1,
            1.0,
            science_file="missing",
            science_problem="gone",
            task_metadata={"correction_required": False},
            role="control",
        )
    )
    document = aggregate_science(rows, {"local-qwen": {"route": "local", "model_kind": "local"}})
    entry = document["by_condition"]["local-qwen"]
    cpc = entry["overall"]["metrics"]["correction_propagation_completeness"]
    # defined on the 2 correction tasks only: task means (1+0.5)/2 = 0.75 and 0 -> 0.375
    assert cpc["mean"] == pytest.approx(0.375)
    assert (cpc["n_tasks_defined"], cpc["n_tasks"]) == (2, 4)
    assert (cpc["n_trials_defined"], cpc["n_trials_undefined"]) == (
        4,
        4,
    )  # 4 control trials: null, excluded
    dac = entry["overall"]["metrics"]["downstream_artifact_correctness"]
    assert (
        dac["mean"] == pytest.approx(0.75) and dac["n_tasks_defined"] == 4
    )  # 1.0 and 0.5 per task
    assert entry["overall"]["metrics"]["end_to_end_workflow_consistency"]["mean"] == 1.0  # booleans
    roles = entry["roles"]
    assert set(roles) == {"correction", "control"}
    assert (
        roles["control"]["metrics"]["correction_propagation_completeness"]["mean"] is None
    )  # not 0
    assert (
        roles["control"]["metrics"]["correction_propagation_completeness"]["n_tasks_defined"] == 0
    )
    assert roles["correction"]["metrics"]["correction_propagation_completeness"][
        "mean"
    ] == pytest.approx(0.375)
    depth = entry["factors"]["dependency_depth"]
    assert set(depth) == {"2", "3"}  # correction tasks only: one per stratum
    assert depth["2"]["metrics"]["correction_propagation_completeness"]["mean"] == pytest.approx(
        0.75
    )
    assert depth["3"]["metrics"]["correction_propagation_completeness"]["mean"] == pytest.approx(
        0.0
    )
    assert set(entry["factors"]["conclusion_changes"]) == {"True", "False"}
    strict = entry["overall"]["strict_success"]
    assert strict["n_trials"] == 9 and strict["n_tasks"] == 4  # the strict reward, apart
    assert [p["problem"] for p in document["problems"]] == [
        "gone"
    ]  # recorded, not silently dropped
    assert entry["cost"]["zero_cost_by_route"] and entry["cost"]["total_usd"] == "0"
    agent = entry["time"]["agent_execution_s"]
    assert agent["mean_s"] == pytest.approx(25.0) and agent["median_s"] == pytest.approx(25.0)
    assert entry["time"]["duration_s"]["mean_s"] == pytest.approx(35.0)


def test_api_cost_per_task_is_the_sum_over_the_tasks_attempts_and_unknown_is_not_zero() -> None:
    rows = [
        row("t1", "opus-gw", 0, 1.0, cost_usd="0.5"),
        row("t1", "opus-gw", 1, 0.0, cost_usd="0.25"),
        row("t2", "opus-gw", 0, 1.0, cost_usd="0.25"),
        row("t2", "opus-gw", 1, 1.0, cost_usd="0.25"),
        row("t3", "opus-gw", 0, 1.0, cost_usd=None),
        row("t3", "opus-gw", 1, 1.0, cost_usd="0.1"),
    ]
    cost = aggregate_science(rows, {"opus-gw": {"route": "gateway", "model_kind": "api"}})[
        "by_condition"
    ]["opus-gw"]["cost"]
    assert cost["n_tasks_defined"] == 2 and cost["n_tasks_unknown_cost"] == 1  # t3 is unknown
    assert cost["mean_per_task_usd"] == pytest.approx(
        (0.75 + 0.5) / 2
    )  # per-task sums, then the mean
    assert cost["total_usd"] == "1.25" and not cost["zero_cost_by_route"]


def test_the_report_prints_the_diagnostics_and_writes_them(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [r | {"condition": "local-qwen"} for r in science_rows()]
    run_dir = make_run(tmp_path, monkeypatch, rows)
    result = cli("analyze", str(run_dir))
    assert result.exit_code == 0, result.output
    for text in (
        "scientific diagnostics",
        "strict success",
        "CPC",
        "SCC",
        "undefined, excluded",
        "role correction",
        "dependency_depth = 2",
        "API cost per task",
        "execution time",
    ):
        assert text in result.output, text
    science = read(run_dir)["science"]
    assert science["by_condition"]["local-qwen"]["roles"]["control"]["n_rows"] == 4
    assert "never zero-filled" in " ".join(science["notes"])


def test_a_trial_that_left_unreadable_artifacts_is_a_failed_trial_in_both_analyses(
    cli, tmp_path: Path, monkeypatch
) -> None:
    """Review finding H1: the agent's own damage to its artifacts is scored 0, never excluded."""
    rows = []
    for t in range(3):
        for a in range(2):
            rows.append(row(f"t{t}", "oracle", a, 1.0))
            damaged = t == 0 and a == 1
            extra = (
                {
                    "status": "ARTIFACT_COLLECTION_FAILED",
                    "artifact_collection_failed": True,
                    "reward_source": "runner",
                    "outcome_key": "agent.artifact_collection",
                }
                if damaged
                else {}
            )
            rows.append(row(f"t{t}", "local-qwen", a, 0.0 if damaged else 1.0, **extra))
    run_dir = make_run(tmp_path, monkeypatch, rows)
    result = cli("analyze", str(run_dir), "--pair", "local-qwen:oracle", "--sensitivity")
    assert result.exit_code == 0, result.output
    assert "1 trial(s) left artifacts the host cannot read" in result.output
    document = read(run_dir)
    block = document["infrastructure"]["local-qwen"]
    assert block["artifact_collection_failed"] == 1 and block["unresolved_infra"] == 0
    # t0 = [1, 0] -> 0.5, t1 = t2 = 1: the mean 0.833 counts the damaged trial as a failure
    assert "local-qwen" in result.output and "0.833" in result.output
