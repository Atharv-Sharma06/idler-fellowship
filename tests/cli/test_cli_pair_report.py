"""``cb analyze`` with matched pairs and ``--prereg``: the text, the JSON and what must not change."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import REPO, SMOKE, result_row, write_results
from pairs_helpers import (
    AFFECTED,
    all_pass,
    components,
    control_task,
    correction_task,
    pair_rows,
    plan_units,
    row,
)

import cascadebench.runner as runner
from cascadebench.checkpoint import RunJournal, WorkUnit
from cascadebench.cli.pairreport import SECTIONS
from cascadebench.cli.runs import journal_stops, plan_unit_list, render_analysis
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

TEMPLATE = REPO / "configs" / "prereg" / "pilot-v1.toml"
OLD_KEYS = {
    "format",
    "generated_at",
    "experiment",
    "run_dir",
    "spec_hash",
    "complete",
    "results_file",
    "results_sha256",
    "n_records",
    "attempts_planned",
    "pairs",
    "model_kinds",
    "rng",
    "harbor_version",
    "invalid_policy",
    "report",
    "groups",
    "infrastructure",
    "science",
}


def spec(attempts: int = 3, *, models: bool = True) -> ExperimentSpec:
    """oracle and nop, plus (``models``) a local and a gateway condition."""
    baselines = (
        ConditionSpec(id="oracle", agent="oracle"),
        ConditionSpec(id="nop", agent="nop"),
    )
    if not models:
        return ExperimentSpec(
            name="cli-pairs", tasks=(SMOKE,), attempts=attempts, conditions=baselines
        )
    return ExperimentSpec(
        name="cli-pairs",
        tasks=(SMOKE,),
        attempts=attempts,
        routes={"gateway_config": "/nonexistent/gateway.toml"},
        conditions=(
            *baselines,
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
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    *,
    attempts: int = 3,
    plan: list[dict[str, Any]] | None = None,
    models: bool = True,
) -> Path:
    exp = spec(attempts, models=models)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "spec.json").write_text(json.dumps(exp.model_dump(mode="json")))
    write_results(run_dir, rows)
    if plan is not None:
        (run_dir / "plan.json").write_text(json.dumps({"units": plan}))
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


def pair_run_rows(pairs: int = 6) -> list[dict[str, Any]]:
    """oracle and nop as the ladder, one local model that is right everywhere."""
    nop = {k: ([0.0] * 3, [1.0] * 3) for k in range(pairs)}
    rows = pair_rows("oracle", all_pass(pairs)) + pair_rows("local-qwen", all_pass(pairs))
    nop_rows = []
    for k, (correction, control) in nop.items():
        for a, reward in enumerate(correction):
            nop_rows.append(
                row(
                    "nop",
                    correction_task(k),
                    a,
                    reward,
                    pair=k,
                    arm="correction",
                    comps=components(
                        "correction", **{n: {"correct": False, "stale": True} for n in AFFECTED}
                    ),
                    metrics={"raw_data_integrity": True, "stale_artifact_rate": 1.0},
                )
            )
        for a, reward in enumerate(control):
            nop_rows.append(row("nop", control_task(k), a, reward, pair=k, arm="control"))
    return rows + nop_rows


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def run(cli, run_dir: Path, tmp_path: Path, *args: str) -> tuple[Any, dict[str, Any]]:
    out = tmp_path / "analysis-out.json"
    result = cli("analyze", str(run_dir), "--out", str(out), *args)
    return result, read(out) if out.exists() else {}


def test_a_run_with_matched_pairs_gets_the_pair_report_in_the_text_and_the_json(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, document = run(cli, run_dir, tmp_path)
    assert result.exit_code == 0, result.output
    text = result.output
    assert "PAIR-LEVEL REPORT" in text
    assert "preregistration: NONE (exploratory analysis; claim checks are not evaluated)" in text
    assert "NOT preregistered" in text
    # every old key is still there with the same format tag; two keys are new
    assert set(document) >= OLD_KEYS and document["format"] == "cascadebench.cli.analyze/1"
    assert set(document) - OLD_KEYS == {"preregistration", "pair_report"}
    assert document["preregistration"]["status"] == "exploratory"
    report = document["pair_report"]
    assert report["format"] == "cascadebench.cli.pair-report/1"
    assert tuple(report["sections"]) == SECTIONS
    # both policies are always there, for every condition
    for condition in ("oracle", "nop", "local-qwen"):
        assert set(report["arms"][condition]) == {"exclude", "count_as_zero"}
        assert set(report["profile"][condition]) == {"exclude", "count_as_zero"}
    local = report["arms"]["local-qwen"]["exclude"]["correction"]
    assert (local["pairs"], local["valid_trials"], local["successes"]) == (6, 18, 18)
    headings = [m.group(0) for m in re.finditer(r"^\[\d+\] \w[^(\n]*", text, flags=re.MULTILINE)]
    assert [int(re.match(r"\[(\d+)\]", h).group(1)) for h in headings] == list(range(1, 14))
    # the ladder rows and the failure classes of the do-nothing agent are there
    assert "nop [nop]: correction 0.000 over 6 pair(s) (expected 0)" in text
    assert "no_change 18" in text
    assert (
        report["failure_classes"]["by_condition"]["nop"]["correction"]["counts"]["no_change"] == 18
    )
    # a perfect pilot is reported as 'no failure seen', never as a claim
    assert "claim checks" in text and "not evaluated: the analysis is not preregistered" in text


def test_the_existing_output_is_unchanged_except_for_one_header_line_and_the_appended_report(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    _, document = run(cli, run_dir, tmp_path)
    old = {k: v for k, v in document.items() if k not in ("pair_report", "preregistration")}
    before = render_analysis(old, show_infrastructure=True)
    after = render_analysis(document, show_infrastructure=True)
    lines = after.split("\n")
    header = [i for i, line in enumerate(lines) if line.startswith("preregistration: ")]
    assert len(header) == 1 and header[0] == 2  # right after the experiment and seed lines
    start = lines.index(
        "PAIR-LEVEL REPORT (docs/METRICS.md section 11): a correction task and its"
        " matched control form a pair; the arms are never pooled"
    )
    remaining = lines[: header[0]] + lines[header[0] + 1 : start - 1]  # one blank line before it
    assert "\n".join(remaining) == before


def test_a_run_without_matched_pairs_keeps_exactly_its_old_output(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [
        result_row(f"task-{t}", c, a, float(c == "oracle"))
        for t in range(3)
        for a in range(3)
        for c in ("oracle", "nop")
    ]
    run_dir = make_run(tmp_path, monkeypatch, rows, models=False)
    result, document = run(cli, run_dir, tmp_path, "--pair", "oracle:nop")
    assert result.exit_code == 0, result.output
    assert set(document) == OLD_KEYS
    assert "PAIR-LEVEL" not in result.output and "preregistration" not in result.output
    assert "oracle - nop: diff 1.000" in result.output


def test_a_preregistration_prints_its_hash_and_evaluates_the_claims(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, document = run(
        cli, run_dir, tmp_path, "--prereg", str(TEMPLATE), "--pair", "local-qwen:oracle"
    )
    assert result.exit_code == 0, result.output
    sha = document["preregistration"]["sha256"]
    import hashlib

    assert sha == hashlib.sha256(TEMPLATE.read_bytes()).hexdigest()
    assert f"preregistration: {TEMPLATE} sha256 {sha}" in result.output
    assert document["preregistration"]["status"] == "preregistered"
    assert document["preregistration"]["values"]["support_min_pairs"] == 6
    assert document["preregistration"]["deviations"] == []
    text = result.output
    assert "(a) the model applied the correction in this environment: SUPPORTED" in text
    assert "(b) the model left the workflow unchanged in this environment: SUPPORTED" in text
    assert "(c) the first environment does not discriminate between local-qwen and oracle" in text
    assert (
        "(d) a failure mode exists: HUMAN STEP" in text
        and "(e) a difference between models: NOT CLAIMABLE" in text
    )
    assert "INTERPRETABLE" in text
    claims = document["pair_report"]["claims"]
    assert (
        claims["by_condition"]["local-qwen"]["arms"]["correction"]["support"]["verdict"]
        == "SUPPORTED"
    )
    assert set(claims["by_condition"]) == {"local-qwen"}


def test_the_preregistrations_numbers_replace_the_defaults_everywhere(
    cli, tmp_path: Path, monkeypatch
) -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    text = re.sub(r"^confidence = .*$", "confidence = 0.9", text, flags=re.MULTILINE)
    text = re.sub(r"^min_valid_attempts = .*$", "min_valid_attempts = 3", text, flags=re.MULTILINE)
    prereg = tmp_path / "other.toml"
    prereg.write_text(text, encoding="utf-8")
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, document = run(cli, run_dir, tmp_path, "--prereg", str(prereg))
    assert result.exit_code == 0, result.output
    config = document["pair_report"]["configuration"]
    assert config["confidence"] == 0.9 and config["confidence_source"] == "preregistration"
    assert (
        config["min_valid_attempts"] == 3
        and config["min_valid_attempts_source"] == "preregistration"
    )
    assert document["report"]["confidence"] == 0.9  # the existing analysis uses it too
    assert document["science"]["confidence"] == 0.9
    assert document["invalid_policy"] == "exclude"
    local = document["pair_report"]["arms"]["local-qwen"]["exclude"]["correction"]
    assert local["confidence"] == 0.9


@pytest.mark.parametrize(
    "flag",
    [
        ("--confidence", "0.9"),
        ("--invalid-policy", "count_as_zero"),
        ("--min-valid-attempts", "3"),
    ],
)
def test_a_flag_that_contradicts_the_preregistration_is_refused(
    cli, tmp_path: Path, monkeypatch, flag: tuple[str, str]
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, document = run(cli, run_dir, tmp_path, "--prereg", str(TEMPLATE), *flag)
    assert result.exit_code == 2, result.output
    assert "contradicts the preregistration" in result.output and flag[0] in result.output
    assert not document


def test_flags_that_agree_with_the_preregistration_are_accepted(
    cli, tmp_path: Path, monkeypatch
) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, _ = run(
        cli,
        run_dir,
        tmp_path,
        "--prereg",
        str(TEMPLATE),
        "--confidence",
        "0.95",
        "--invalid-policy",
        "exclude",
        "--min-valid-attempts",
        "2",
    )
    assert result.exit_code == 0, result.output


def test_a_bad_preregistration_file_is_refused_with_every_problem(
    cli, tmp_path: Path, monkeypatch
) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text(TEMPLATE.read_text().replace("support_min_pairs = 6", "support_min_pair = 6"))
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    result, document = run(cli, run_dir, tmp_path, "--prereg", str(bad))
    assert result.exit_code == 2 and not document
    assert "unknown key" in result.output and "support_min_pair" in result.output
    assert "missing key" in result.output and "support_min_pairs" in result.output
    missing, _ = run(cli, run_dir, tmp_path, "--prereg", str(tmp_path / "nope.toml"))
    assert missing.exit_code == 1 and "no such file" in missing.output


def test_a_preregistration_on_a_run_without_pairs_is_not_evaluable_not_an_error(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = [
        result_row(f"task-{t}", c, a, float(c == "oracle"))
        for t in range(3)
        for a in range(3)
        for c in ("oracle", "nop")
    ]
    run_dir = make_run(tmp_path, monkeypatch, rows, models=False)
    result, document = run(cli, run_dir, tmp_path, "--prereg", str(TEMPLATE))
    assert result.exit_code == 0, result.output
    assert document["pair_report"]["claims"]["evaluated"] is False
    assert "NOT EVALUABLE: no well-formed matched pair in this run" in result.output
    assert "sha256" in result.output


def test_min_valid_attempts_flag_and_the_default_for_single_attempt_cells(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = pair_rows("local-qwen", all_pass(4, attempts=1))
    run_dir = make_run(tmp_path, monkeypatch, rows, attempts=1)
    _, document = run(cli, run_dir, tmp_path)
    config = document["pair_report"]["configuration"]
    assert config["min_valid_attempts"] == 1 and "lowered" in config["min_valid_attempts_source"]
    assert document["pair_report"]["arms"]["local-qwen"]["exclude"]["correction"]["pairs"] == 4
    # an explicit flag is taken at face value, even if no cell can meet it
    run_dir2 = tmp_path / "second"
    run_dir2.mkdir()
    (run_dir2 / "spec.json").write_text((run_dir / "spec.json").read_text())
    write_results(run_dir2, rows)
    out = tmp_path / "second.json"
    result = cli("analyze", str(run_dir2), "--min-valid-attempts", "2", "--out", str(out))
    assert result.exit_code == 0, result.output
    config = read(out)["pair_report"]["configuration"]
    assert (
        config["min_valid_attempts"] == 2
        and config["min_valid_attempts_source"] == "--min-valid-attempts"
    )
    assert any("no cell can be analysable" in n for n in config["notes"])
    assert read(out)["pair_report"]["arms"]["local-qwen"]["exclude"]["correction"]["pairs"] == 0


def test_local_and_api_conditions_are_listed_apart_and_never_compared(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("opus-gw", all_pass(6))
    run_dir = make_run(tmp_path, monkeypatch, rows)
    refused = cli(
        "analyze", str(run_dir), "--pair", "local-qwen:opus-gw", "--prereg", str(TEMPLATE)
    )
    assert refused.exit_code == 3 and "different experimental conditions" in refused.output
    result, document = run(
        cli,
        run_dir,
        tmp_path,
        "--prereg",
        str(TEMPLATE),
        "--pair",
        "local-qwen:opus-gw",
        "--allow-mixed-model-kinds",
    )
    assert result.exit_code == 0, result.output
    claims = document["pair_report"]["claims"]
    assert {c["verdict"] for c in claims["discrimination"]} == {"NOT EVALUABLE"}
    assert "local and API conditions are listed separately and never compared" in result.output
    assert {
        n: i["model_kind"]
        for n, i in document["pair_report"]["configuration"]["conditions"].items()
    } == {
        "local-qwen": "local",
        "opus-gw": "api",
    }


def test_the_plan_gives_exact_planned_attempts_and_the_missing_journal_makes_stops_unknown(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = pair_rows("local-qwen", all_pass(6))
    rows = [r for r in rows if not (r["task_id"] == control_task(5) and r["attempt"] == 2)]
    gone = {
        "unit_id": "u-gone",
        "task_id": control_task(5),
        "condition": "local-qwen",
        "attempt": 2,
    }
    run_dir = make_run(tmp_path, monkeypatch, rows, plan=plan_units(rows, extra=[gone]))
    # the missing attempt is an unusable trial for the existing analysis: a policy is required
    result, document = run(cli, run_dir, tmp_path, "--invalid-policy", "exclude")
    assert result.exit_code == 0, result.output
    accounting = document["pair_report"]["trial_accounting"]["local-qwen"]["control"]["units"]
    assert accounting["planned"] == 18 and accounting["valid"] == 17 and accounting["absent"] == 1
    assert accounting["budget_stopped"] is None and accounting["human_stopped"] is None
    assert document["pair_report"]["configuration"]["plan_source"] == "plan.json"
    assert any(
        "journal.jsonl could not be read" in n
        for n in document["pair_report"]["configuration"]["notes"]
    )
    assert "n/a" in result.output


def test_plan_and_journal_readers(tmp_path: Path) -> None:
    assert plan_unit_list(tmp_path) is None and journal_stops(tmp_path) is None
    (tmp_path / "plan.json").write_text('{"units": [{"unit_id": "a"}, 3, {"unit_id": "b"}]}')
    assert plan_unit_list(tmp_path) == [{"unit_id": "a"}, {"unit_id": "b"}]
    (tmp_path / "plan.json").write_text("not json")
    assert plan_unit_list(tmp_path) is None
    journal = RunJournal(tmp_path / "journal.jsonl", "session-1", fsync=False)
    units = [WorkUnit({"i": i}) for i in range(4)]
    journal.register(units, "plan-hash")
    for unit, error in zip(
        units[:3], ("BUDGET: ceiling_exhausted", "HUMAN: unclassified", "RETRY: infra"), strict=True
    ):
        journal.claim(unit.unit_id)
        journal.fail(unit.unit_id, error, retryable=True)
    stops = journal_stops(tmp_path)
    assert stops == {units[0].unit_id: "BUDGET", units[1].unit_id: "HUMAN"}


def test_the_analysis_is_reproducible(cli, tmp_path: Path, monkeypatch) -> None:
    run_dir = make_run(tmp_path, monkeypatch, pair_run_rows())
    outs = []
    for name in ("a", "b"):
        target = tmp_path / f"{name}.json"
        assert (
            cli("analyze", str(run_dir), "--prereg", str(TEMPLATE), "--out", str(target)).exit_code
            == 0
        )
        document = read(target)
        document.pop("generated_at")
        outs.append(document)
    assert outs[0] == outs[1]


def test_help_lists_the_new_options(cli) -> None:
    result = cli("analyze", "--help")
    assert "--prereg" in result.output and "--min-valid-attempts" in result.output
