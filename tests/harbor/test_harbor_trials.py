"""load_trials: classification of real Harbor result files, and robustness against damage."""

from __future__ import annotations

import json
from datetime import UTC
from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.harbor import TrialStatus, classify_result, load_trial, load_trials

EXPECTED = {
    "hello-smoke__LL9cjrP": (TrialStatus.VALID, 1.0, None),
    "hello-smoke__c6A8EFA": (TrialStatus.VALID, 0.0, None),
    "h2-fail-solve__qAnw9vx": (TrialStatus.GRADED_ERROR, 0.0, "NonZeroAgentExitCodeError"),
    "h2-timeout__KyjBqin": (TrialStatus.GRADED_ERROR, 0.0, "AgentTimeoutError"),
    "h2-fail-noreward__RZACCPs": (TrialStatus.INFRA_ERROR, None, "RewardFileNotFoundError"),
    "h2-reward-json__Bi5oBmD": (TrialStatus.VALID, None, None),
    "h2-broken-build__6NiFRk7": (TrialStatus.INFRA_ERROR, None, "RuntimeError"),
    "h2-sleep-00__EpeavCh": (TrialStatus.CANCELLED, None, "CancelledError"),
    "h2-fast-01__QBRE8Vk": (TrialStatus.DAMAGED, None, None),
    "hello-smoke__7aXq6Cp": (TrialStatus.KILLED, None, None),
}


def _by_name(job_dir: Path) -> dict[str, object]:
    return {trial.trial_name: trial for trial in load_trials(job_dir)}


def test_every_sample_is_classified(sample_job: Path) -> None:
    trials = load_trials(sample_job)
    assert [t.trial_name for t in trials] == sorted(EXPECTED)
    for trial in trials:
        status, reward, exception = EXPECTED[trial.trial_name]
        assert trial.status is status, trial.trial_name
        assert trial.reward == reward, trial.trial_name
        assert trial.exception_type == exception, trial.trial_name
        assert trial.job_name == "sample-job"
        assert trial.reward_valid is (status in (TrialStatus.VALID, TrialStatus.GRADED_ERROR))
        assert trial.status.accepted is trial.reward_valid


def test_identity_comes_from_lock_and_result(sample_job: Path) -> None:
    oracle = _by_name(sample_job)["hello-smoke__LL9cjrP"]
    assert oracle.task_digest == (
        "sha256:a4773e580555ffe348fac9de9c60daa68a153136a3748360d8366d413d91b0d8"
    )
    assert oracle.task_dir_name == "hello-smoke"
    assert oracle.task_name == "cascadebench/hello-smoke"  # [task].name, not the directory
    assert oracle.task_path == "tasks/smoke/hello-smoke"
    assert oracle.agent == "oracle"
    assert oracle.model is None
    assert dict(oracle.agent_kwargs) == {}
    assert oracle.agent_version == "1.0.0"
    assert _by_name(sample_job)["hello-smoke__c6A8EFA"].agent == "nop"


def test_killed_trial_keeps_its_identity(sample_job: Path) -> None:
    killed = _by_name(sample_job)["hello-smoke__7aXq6Cp"]
    assert killed.status is TrialStatus.KILLED
    assert killed.task_digest is not None and killed.task_digest.startswith("sha256:")
    assert killed.agent == "oracle"
    assert killed.task_name is None
    assert not killed.raw_path.exists()


def test_damaged_trial_is_reported_not_raised(sample_job: Path) -> None:
    damaged = _by_name(sample_job)["h2-fast-01__QBRE8Vk"]
    assert damaged.status is TrialStatus.DAMAGED
    assert damaged.problem is not None and "not valid JSON" in damaged.problem
    assert damaged.task_digest is not None  # identity still read from lock.json
    assert damaged.reward is None and not damaged.reward_valid


def test_timestamps_are_utc_and_phases_measured(sample_job: Path) -> None:
    oracle = _by_name(sample_job)["hello-smoke__LL9cjrP"]
    assert oracle.started_at is not None and oracle.started_at.tzinfo is not None
    assert oracle.started_at.utcoffset() == UTC.utcoffset(None)
    assert oracle.duration_s == pytest.approx(13.426099, abs=1e-6)
    for phase in ("environment_setup_s", "agent_setup_s", "agent_execution_s", "verifier_s"):
        assert getattr(oracle, phase) is not None and getattr(oracle, phase) >= 0
    cancelled = _by_name(sample_job)["h2-sleep-00__EpeavCh"]
    assert cancelled.verifier_s is None  # a phase that never ran


def test_multi_key_reward(sample_job: Path) -> None:
    trial = _by_name(sample_job)["h2-reward-json__Bi5oBmD"]
    assert dict(trial.rewards) == {"correctness": 1.0, "style": 0.5}
    assert trial.reward is None  # no "reward" key and more than one key


def test_loose_files_and_foreign_directories_are_ignored(sample_job: Path) -> None:
    (sample_job / "notes.txt").write_text("x")
    (sample_job / "my-analysis").mkdir()
    (sample_job / "my-analysis" / "plot.png").write_bytes(b"\x89PNG")
    assert len(load_trials(sample_job)) == len(EXPECTED)


def test_missing_job_directory_gives_empty_list(tmp_path: Path) -> None:
    assert load_trials(tmp_path / "nope") == []


GARBAGE = [
    b"",
    b"[]",
    b"null",
    b"{}",
    b'{"trial_name": 5}',
    b"\xff\xfe\x00garbage",
    b'{"trial_name": "x", "reward_valid": true, "verifier_result": {"rewards": {"r": NaN}}}',
    b"[" * 50000,
]


@pytest.mark.parametrize("content", GARBAGE, ids=range(len(GARBAGE)))
def test_garbage_result_never_crashes(sample_job: Path, content: bytes) -> None:
    trial_dir = sample_job / "hello-smoke__LL9cjrP"
    (trial_dir / "result.json").write_bytes(content)
    (trial_dir / "lock.json").write_bytes(b"{not json")
    record = load_trial(trial_dir)
    assert record.status is TrialStatus.DAMAGED
    assert record.problem


def test_result_json_that_is_a_directory(sample_job: Path) -> None:
    trial_dir = sample_job / "hello-smoke__LL9cjrP"
    (trial_dir / "result.json").unlink()
    (trial_dir / "result.json").mkdir()
    assert load_trial(trial_dir).status is TrialStatus.DAMAGED


def test_non_numeric_reward_is_not_valid(sample_job: Path) -> None:
    path = sample_job / "hello-smoke__LL9cjrP" / "result.json"
    data = json.loads(path.read_text())
    data["verifier_result"] = {"rewards": {"reward": "high"}}
    path.write_text(json.dumps(data))
    record = load_trial(path.parent)
    assert record.status is TrialStatus.INFRA_ERROR
    assert not record.reward_valid


def test_stored_reward_valid_flag_is_used(sample_job: Path) -> None:
    # Harbor's own models recompute reward_valid on load (jobs.md P23); the raw flag is what
    # was decided when the trial ran, and that is what counts here.
    path = sample_job / "hello-smoke__LL9cjrP" / "result.json"
    data = json.loads(path.read_text())
    data["reward_valid"] = False
    path.write_text(json.dumps(data))
    assert load_trial(path.parent).status is TrialStatus.INFRA_ERROR


def test_cost_is_an_exact_decimal(sample_job: Path) -> None:
    path = sample_job / "hello-smoke__LL9cjrP" / "result.json"
    data = json.loads(path.read_text())
    data["agent_result"].update(
        n_input_tokens=4750,
        n_cache_tokens=2100,
        n_output_tokens=340,
        cost_usd="__COST__",
        metadata={"cost_source": "claude_code_estimate"},
    )
    exact = "0.10000000000000000555111512312578270211815834045"
    path.write_text(json.dumps(data).replace('"__COST__"', exact))
    record = load_trial(path.parent)
    assert record.cost_usd == Decimal(exact)
    assert str(record.cost_usd) == exact
    assert record.cost_source == "claude_code_estimate"
    assert (record.n_input_tokens, record.n_cache_tokens, record.n_output_tokens) == (
        4750,
        2100,
        340,
    )
    assert record.to_dict()["cost_usd"] == exact


def test_integer_cost_and_missing_cost(sample_job: Path) -> None:
    path = sample_job / "hello-smoke__LL9cjrP" / "result.json"
    data = json.loads(path.read_text())
    data["agent_result"]["cost_usd"] = 0
    path.write_text(json.dumps(data))
    assert load_trial(path.parent).cost_usd == Decimal(0)
    assert _by_name(sample_job)["hello-smoke__c6A8EFA"].cost_usd is None


@pytest.mark.parametrize(
    "text",
    [
        "API Error: 429 {'type':'rate_limit_error'}",
        "API Error: Repeated 529 Overloaded errors",
        "Too Many Requests",
        "the service is overloaded",
    ],
)
def test_suspect_rate_limit_from_agent_logs(sample_job: Path, text: str) -> None:
    trial_dir = sample_job / "h2-timeout__KyjBqin"
    assert not load_trial(trial_dir).suspect_rate_limit
    (trial_dir / "agent").mkdir(exist_ok=True)
    (trial_dir / "agent" / "claude-code.txt").write_text(f"line one\n{text}\nline three\n")
    assert load_trial(trial_dir).suspect_rate_limit


def test_rate_limit_text_does_not_taint_a_valid_trial(sample_job: Path) -> None:
    trial_dir = sample_job / "hello-smoke__LL9cjrP"
    (trial_dir / "agent").mkdir(exist_ok=True)
    (trial_dir / "agent" / "claude-code.txt").write_text("429 rate limit\n")
    assert not load_trial(trial_dir).suspect_rate_limit


def test_rate_limit_exception_types_are_suspect(sample_job: Path) -> None:
    path = sample_job / "h2-broken-build__6NiFRk7" / "result.json"
    data = json.loads(path.read_text())
    data["exception_info"]["exception_type"] = "ApiRateLimitError"
    path.write_text(json.dumps(data))
    record = load_trial(path.parent)
    assert record.status is TrialStatus.INFRA_ERROR
    assert record.suspect_rate_limit


def test_to_dict_is_json_serialisable(sample_job: Path) -> None:
    for trial in load_trials(sample_job):
        json.dumps(trial.to_dict())


def test_classify_result_rejects_non_results() -> None:
    with pytest.raises(ValueError):
        classify_result({"no": "trial"})


def test_legacy_result_without_stored_flag_uses_policy(sample_job: Path) -> None:
    path = sample_job / "h2-timeout__KyjBqin" / "result.json"
    data = json.loads(path.read_text())
    del data["reward_valid"]
    status, valid, _ = classify_result(data)
    assert status is TrialStatus.GRADED_ERROR and valid


def test_real_fixture_is_untouched_by_reads() -> None:
    pristine = Path(__file__).resolve().parent / "fixtures" / "sample-job"
    before = {p: p.read_bytes() for p in pristine.rglob("*") if p.is_file()}
    load_trials(pristine)
    after = {p: p.read_bytes() for p in pristine.rglob("*") if p.is_file()}
    assert before == after
