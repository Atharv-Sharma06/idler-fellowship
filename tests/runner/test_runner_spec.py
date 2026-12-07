"""The experiment spec: TOML loading, validation, free/paid classification."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.runner import ConditionSpec, ExperimentSpec, SpecError, load_spec, spec_hash

GOOD = """
name = "rt-spec"
tasks = ["tasks/a", "tasks/b"]
attempts = 3
batch_size = 4

[retry]
max_attempts = 2
statuses = ["INFRA_ERROR"]

[[conditions]]
id = "oracle"
agent = "oracle"

[[conditions]]
id = "nop"
agent = "nop"
"""

PAID = """
name = "rt-paid"
tasks = ["tasks/a"]
secrets_env_file = ".env.experiment"

[[conditions]]
id = "opus-high"
agent = "claude-code"
model = "anthropic/claude-opus-5-5"
agent_version = "2.10"
effort = "high"
api_key_name = "CASCADEBENCH_ANTHROPIC_API_KEY"
kwargs = { max_turns = "50", disable_web_search = "true" }

[conditions.cost]
expected_usd = "0.80"
upper_usd = "2.50"
assumption = "stated for the test"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "configs" / "exp.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_load_resolves_paths_against_the_file(tmp_path: Path) -> None:
    spec = load_spec(_write(tmp_path, GOOD))
    assert spec.tasks == (
        tmp_path / "configs" / "tasks" / "a",
        tmp_path / "configs" / "tasks" / "b",
    )
    assert spec.attempts == 3 and spec.batch_size == 4
    assert spec.concurrency is None  # taken from settings at run time, never hardcoded
    assert spec.retry.max_attempts == 2 and spec.retry.statuses == ("INFRA_ERROR",)
    assert not spec.paid
    assert [c.paid for c in spec.conditions] == [False, False]


def test_paid_condition(tmp_path: Path) -> None:
    spec = load_spec(_write(tmp_path, PAID))
    condition = spec.conditions[0]
    assert spec.paid and condition.paid
    assert spec.secrets_env_file == tmp_path / "configs" / ".env.experiment"
    assert condition.agent_kwargs() == {
        "disable_web_search": "true",
        "max_turns": "50",
        "reasoning_effort": "high",
        "version": "2.10",  # a string: "2.10" never becomes 2.1
    }
    assert condition.agent_kwargs(Decimal("2.50"))["max_budget_usd"] == "2.50"
    estimate = condition.cost.group_estimate("opus-high")
    assert estimate.is_assumption and estimate.upper == Decimal("2.5")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("model", None, "model"),
        ("agent_version", None, "agent_version"),
        ("api_key_name", None, "api_key_name"),
    ],
)
def test_paid_condition_requirements(field: str, value: object, message: str) -> None:
    params = {
        "id": "c",
        "agent": "claude-code",
        "model": "anthropic/claude-opus-5-5",
        "agent_version": "2.1.100",
        "api_key_name": "CB_KEY",
    }
    params[field] = value
    with pytest.raises(ValueError, match=message):
        ConditionSpec(**params)


@pytest.mark.parametrize(
    "kwarg", ["api_key", "ANTHROPIC_AUTH", "secret_sauce", "access_token", "password"]
)
def test_kwargs_that_look_like_secrets_are_refused(kwarg: str) -> None:
    with pytest.raises(ValueError, match="credential"):
        ConditionSpec(id="c", agent="oracle", kwargs={kwarg: "x"})


def test_token_counts_are_not_secrets() -> None:
    ConditionSpec(id="c", agent="oracle", kwargs={"max_thinking_tokens": "1000"})


@pytest.mark.parametrize("kwarg", ["version", "reasoning_effort", "max_budget_usd"])
def test_reserved_kwargs(kwarg: str) -> None:
    with pytest.raises(ValueError):
        ConditionSpec(id="c", agent="oracle", kwargs={kwarg: "1"})


def test_paid_without_cap_needs_explicit_consent() -> None:
    base = {
        "id": "c",
        "agent": "terminus-2",
        "model": "m",
        "agent_version": "1",
        "api_key_name": "K",
    }
    with pytest.raises(ValueError, match="cap"):
        ConditionSpec(**base, budget_kwarg=None)
    assert ConditionSpec(**base, budget_kwarg=None, allow_uncapped=True).paid


def test_free_condition_must_not_select_a_key_or_cost() -> None:
    with pytest.raises(ValueError, match="key"):
        ConditionSpec(id="c", agent="nop", api_key_name="K")


def test_spec_level_rules(tmp_path: Path) -> None:
    oracle = ConditionSpec(id="o", agent="oracle")
    with pytest.raises(ValueError, match="unique"):
        ExperimentSpec(name="rt-x", tasks=(tmp_path,), conditions=(oracle, oracle))
    with pytest.raises(ValueError, match="tell"):
        ExperimentSpec(
            name="rt-x",
            tasks=(tmp_path,),
            conditions=(oracle, ConditionSpec(id="o2", agent="oracle")),
        )
    with pytest.raises(ValueError, match="twice"):
        ExperimentSpec(name="rt-x", tasks=(tmp_path, tmp_path), conditions=(oracle,))
    with pytest.raises(ValueError, match="__"):
        ExperimentSpec(name="rt__x", tasks=(tmp_path,), conditions=(oracle,))
    paid = ConditionSpec(
        id="p", agent="claude-code", model="m", agent_version="1", api_key_name="K"
    )
    with pytest.raises(ValueError, match="secrets_env_file"):
        ExperimentSpec(name="rt-x", tasks=(tmp_path,), conditions=(paid,))


def test_unknown_keys_and_wrong_types_are_errors(tmp_path: Path) -> None:
    with pytest.raises(SpecError):
        load_spec(_write(tmp_path, GOOD + "\nattemps = 2\n"))
    with pytest.raises(SpecError):
        load_spec(_write(tmp_path, GOOD.replace("attempts = 3", 'attempts = "3"')))
    with pytest.raises(SpecError):
        load_spec(_write(tmp_path, "not = [toml"))


def test_spec_hash_is_stable_and_sensitive(tmp_path: Path) -> None:
    a = load_spec(_write(tmp_path, GOOD))
    b = load_spec(_write(tmp_path, GOOD))
    assert spec_hash(a) == spec_hash(b)
    c = load_spec(_write(tmp_path, GOOD.replace("attempts = 3", "attempts = 4")))
    assert spec_hash(c) != spec_hash(a)
    roundtrip = ExperimentSpec.model_validate(a.model_dump(mode="json"))
    assert spec_hash(roundtrip) == spec_hash(a)


def test_claude_code_options_accept_the_runner_kwargs() -> None:
    """In-process validation against Harbor's option model (no agent is created or run)."""
    from harbor.agents.installed.claude_code import ClaudeCodeOptions

    condition = ConditionSpec(
        id="c",
        agent="claude-code",
        model="anthropic/claude-opus-5-5",
        agent_version="2.10",
        effort="high",
        api_key_name="K",
        kwargs={"max_turns": "50", "disable_web_search": "true"},
    )
    options = ClaudeCodeOptions.model_validate(condition.agent_kwargs(Decimal("1.25")))
    assert options.version == "2.10"  # stays a string (the CLI's JSON parsing would give 2.1)
    assert options.max_turns == 50
    assert options.max_budget_usd == "1.25"
    assert options.reasoning_effort == "high"
    assert options.disable_web_search is True
    assert "WebSearch" in (options.disallowed_tools or "")
