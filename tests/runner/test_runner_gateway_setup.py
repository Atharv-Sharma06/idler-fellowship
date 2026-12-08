"""The gateway's own files against the experiment (docs/GATEWAY.md 5.8, 9, 13), read-only.

Everything here uses the real gateway package on real files in a temporary directory: its
configuration loader, its price table and its ``estimate`` (so the verdicts and flags are the
gateway's, not copies).  Nothing starts a gateway, contacts a provider or records a grant on a real
ledger.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from route_fakes import (
    GATEWAY_URL,
    FakeGateway,
    gateway_condition,
    gateway_files,
)
from runner_fakes import FakeHarbor, no_sweep

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.harbor.routes import RoutePolicy
from cascadebench.runner import (
    ConditionSpec,
    ExperimentSpec,
    GatewaySetupError,
    RouteChecks,
    SpecError,
    load_spec,
    plan,
    run,
    spec_hash,
)
from cascadebench.runner.gateway_setup import config_problems, flag_name, gateway_setup
from cascadebench.runner.gateway_setup import session_id_problems as session_problems

SPEC_TOML = f"""
name = "rt-gw"
tasks = ["tasks/a"]
attempts = 1
[routes]
gateway_config = "gateway.toml"
gateway_plan = "plan.toml"
[[conditions]]
id = "opus-gw"
agent = "terminus-2"
route = "gateway"
model = "anthropic/claude-opus-5-5"
base_url = "{GATEWAY_URL}"
api_key_name = "CB_GATEWAY_TOKEN"
kwargs = {{ enable_summarize = "false", max_turns = "20" }}
[conditions.sampling]
temperature = "provider-default"
max_tokens = 4096
seed = "unseeded"
[conditions.cost]
expected_usd = "0.40"
upper_usd = "1.25"
assumption = "stated for the test"
"""


def spec_at(
    tmp_path: Path,
    files_kwargs: dict[str, Any] | None = None,
    *,
    tasks: list[Path] | None = None,
    **routes: Any,
) -> Any:
    files = gateway_files(tmp_path, **(files_kwargs or {}))
    return ExperimentSpec(
        name="rt-gw",
        tasks=tuple(tasks[:1]) if tasks else (tmp_path / "tasks" / "a",),
        conditions=(ConditionSpec(id="oracle", agent="oracle"), gateway_condition()),
        attempts=1,
        routes={**files.routes, **routes},
    )


# --------------------------------------------------------------------------- when a spec is loaded


def load(tmp_path: Path, text: str = SPEC_TOML) -> ExperimentSpec:
    path = tmp_path / "configs" / "exp.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_spec(path)


def test_a_spec_with_a_sound_gateway_configuration_loads_and_paths_are_resolved(
    tmp_path: Path,
) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gw")
    spec = load(tmp_path)
    assert spec.routes.gateway_config == str(tmp_path / "configs" / "gateway.toml")
    assert spec.routes.gateway_plan == str(tmp_path / "configs" / "plan.toml")
    problems, warnings, config = config_problems(spec)
    assert problems == [] and warnings == [] and config.per_session_cap_usd == Decimal("4")


@pytest.mark.parametrize(
    ("files", "match"),
    [
        ({"cap": None}, "per_session_cap_usd"),
        ({"halt_on_account_error": False}, "halt_on_account_error"),
        ({"models": ("claude-sonnet-5-5",)}, "allow-list"),
        ({"max_output_tokens": 2048}, "max_output_tokens 2048"),
    ],
)
def test_a_gateway_condition_is_refused_when_the_configuration_does_not_fit(
    tmp_path: Path, files: dict[str, Any], match: str
) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gw", **files)
    with pytest.raises(SpecError, match=match):
        load(tmp_path)


def test_a_gateway_configuration_that_cannot_be_read_refuses_the_spec(tmp_path: Path) -> None:
    with pytest.raises(SpecError, match="cannot be used"):
        load(tmp_path)  # no gateway.toml at all
    (tmp_path / "configs" / "gateway.toml").write_text("[gateway]\nexperiment = 'x'\n")
    with pytest.raises(SpecError, match="cannot be used"):
        load(tmp_path)  # not a complete configuration (the gateway's own loader says why)
    (tmp_path / "configs" / "gateway.toml").write_text("this is not toml = = =")
    with pytest.raises(SpecError, match="cannot be used"):
        load(tmp_path)


def test_a_missing_optional_knob_is_a_warning_not_a_refusal(tmp_path: Path) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gw", uncertain=None)
    spec = load(tmp_path)
    problems, warnings, _ = config_problems(spec)
    assert problems == [] and any("max_uncertain_spend_usd" in w for w in warnings)


def test_a_spec_without_a_gateway_condition_never_reads_a_gateway_file(tmp_path: Path) -> None:
    spec = load(
        tmp_path,
        'name = "rt"\ntasks = ["tasks/a"]\n[[conditions]]\nid = "oracle"\nagent = "oracle"\n',
    )
    assert not spec.gateway_conditions
    assert gateway_setup(spec) == gateway_setup(spec)  # nothing to read, nothing to say
    assert gateway_setup(spec).lines == ()


# ------------------------------------------------------------------------ the estimate, in the plan


def test_the_plan_of_a_gateway_spec_shows_the_estimates_verdict(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = spec_at(tmp_path, tasks=tasks)
    planned = plan(spec, settings=settings, run_dir=tmp_path / "run")
    text = planned.render()
    assert "gateway:" in text and "per-trial cap 4 USD" in text
    assert "VERDICT: OK" in text and not any("WOULD REFUSE" in line for line in planned.gateway)
    assert "worst-case reservation per request" in text


@pytest.mark.parametrize(
    ("cap", "verdict", "flags"),
    [
        ("1", "OK", []),
        ("0.7", "AT_RISK", ["TRIAL_CAP_BELOW_UPPER"]),
        ("0.6", "AT_RISK", ["TRIAL_CAP_BELOW_UPPER", "TRIAL_CAP_TOO_TIGHT"]),
        (
            "0.05",
            "NOT_FEASIBLE",
            ["TRIAL_CAP_BELOW_EXPECTED", "TRIAL_CAP_BELOW_RESERVATION", "TRIAL_CAP_BELOW_UPPER"],
        ),
        ("0.2", "NOT_FEASIBLE", ["TRIAL_CAP_BELOW_RESERVATION"]),
    ],
)
def test_every_trial_cap_flag_of_the_estimate_is_visible_in_the_dry_run(
    tmp_path: Path, tasks: list[Path], settings: Settings, cap: str, verdict: str, flags: list[str]
) -> None:
    spec = spec_at(tmp_path, {"cap": cap}, tasks=tasks)
    setup = gateway_setup(spec, trials={"opus-gw": 4})
    assert setup.verdict == verdict
    assert set(flags) <= set(setup.flag_names)
    planned = plan(spec, settings=settings, run_dir=tmp_path / "run")
    text = planned.render()
    assert f"VERDICT: {verdict}" in text
    for flag in flags:
        assert f"FLAG {flag}" in text
    if verdict == "OK":
        assert not setup.problems
    else:
        assert any("WOULD REFUSE" in line for line in planned.gateway)


def test_at_risk_is_refused_until_the_owner_accepts_its_flags_in_the_spec(tmp_path: Path) -> None:
    refused = gateway_setup(spec_at(tmp_path, {"cap": "0.6"}), trials={"opus-gw": 4})
    assert any("AT_RISK" in p and "TRIAL_CAP_TOO_TIGHT" in p for p in refused.problems)
    partly = gateway_setup(
        spec_at(tmp_path, {"cap": "0.6"}, accepted_estimate_flags=("TRIAL_CAP_BELOW_UPPER",)),
        trials={"opus-gw": 4},
    )
    assert partly.problems and "TRIAL_CAP_TOO_TIGHT" in partly.problems[0]
    accepted = gateway_setup(
        spec_at(
            tmp_path,
            {"cap": "0.6"},
            accepted_estimate_flags=("TRIAL_CAP_TOO_TIGHT", "TRIAL_CAP_BELOW_UPPER"),
        ),
        trials={"opus-gw": 4},
    )
    assert accepted.problems == () and any("accepted in the spec" in w for w in accepted.warnings)
    assert accepted.verdict == "AT_RISK"


def test_not_feasible_is_never_accepted(tmp_path: Path) -> None:
    spec = spec_at(
        tmp_path,
        {"cap": "0.05"},
        accepted_estimate_flags=(
            "TRIAL_CAP_BELOW_RESERVATION",
            "TRIAL_CAP_BELOW_EXPECTED",
            "TRIAL_CAP_BELOW_UPPER",
        ),
    )
    setup = gateway_setup(spec, trials={"opus-gw": 4})
    assert setup.verdict == "NOT_FEASIBLE"
    assert any("NOT_FEASIBLE" in p and "never accepted" in p for p in setup.problems)


def test_the_estimate_is_run_on_the_trials_still_to_run_and_the_ledgers_spent_money(
    tmp_path: Path,
) -> None:
    spec = spec_at(tmp_path)
    few = gateway_setup(spec, trials={"opus-gw": 1})
    many = gateway_setup(spec, trials={"opus-gw": 40})
    assert few.estimate is not None and many.estimate is not None
    assert few.estimate["conditions"][0]["trials"] == 1
    assert many.estimate["conditions"][0]["trials"] == 40
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    record_authorization(
        ledger,
        experiment="rt-gw",
        limit=Decimal("17"),
        approved_by="pytest",
        instruction="test fixture on a temporary ledger",
    )
    with_ledger = gateway_setup(spec, trials={"opus-gw": 4}, ledger=ledger)
    assert with_ledger.estimate is not None
    assert Decimal(with_ledger.estimate["already_committed_usd"]) == 0


def test_the_cap_the_estimate_uses_is_the_gateways_not_the_plans(tmp_path: Path) -> None:
    files = gateway_files(tmp_path, cap="0.7")
    text = files.plan.read_text().replace("[plan]", '[plan]\nper_session_cap_usd = "4"', 1)
    files.plan.write_text(text)
    setup = gateway_setup(
        ExperimentSpec(
            name="rt-gw",
            tasks=(tmp_path / "tasks" / "a",),
            conditions=(gateway_condition(),),
            routes=files.routes,
        ),
        trials={"opus-gw": 4},
    )
    assert setup.per_session_cap_usd == Decimal("0.7")
    assert "TRIAL_CAP_BELOW_UPPER" in setup.flag_names  # the plan's own 4 USD would have said OK


def reservation_of(tmp_path: Path, directory: str, *, config: str | None, plan: str | None) -> Any:
    """The worst-case reservation per request that the estimate shows, for given margins."""
    extra = None if config is None else {"worst_case_multiplier": f'"{config}"'}
    files = gateway_files(tmp_path, directory=directory, extra=extra)
    if plan is not None:
        files.plan.write_text(
            files.plan.read_text().replace("[plan]", f'[plan]\nworst_case_multiplier = "{plan}"', 1)
        )
    spec = ExperimentSpec(
        name="rt-gw",
        tasks=(tmp_path / "tasks" / "a",),
        conditions=(gateway_condition(),),
        routes=files.routes,
    )
    setup = gateway_setup(spec, trials={"opus-gw": 4})
    assert setup.estimate is not None, setup.problems
    return Decimal(setup.estimate["worst_case_reservation_usd"])


def test_the_reservation_the_estimate_makes_is_never_below_the_gateways_own(
    tmp_path: Path,
) -> None:
    """``cb budget estimate``, ``cb run --dry-run`` and the preflight reserve what the gateway will.

    The draft plan may say what it likes (or nothing: the floor); the gateway configuration that
    will run decides when it is the larger.  Both are never below the floor of 1.1.
    """
    floor = reservation_of(tmp_path, "floor", config=None, plan=None)
    assert reservation_of(tmp_path, "same", config="1.10", plan="1.10") == floor
    wide_config = reservation_of(tmp_path, "config", config="2", plan=None)
    assert wide_config * Decimal("1.1") == floor * Decimal(2)
    wide_plan = reservation_of(tmp_path, "plan", config=None, plan="3")
    assert wide_plan * Decimal("1.1") == floor * Decimal(3)
    both = reservation_of(tmp_path, "both", config="2", plan="1.5")
    assert both == wide_config  # the larger of the two, the gateway's here


def test_a_plan_below_the_floor_makes_the_experiment_unusable_not_optimistic(
    tmp_path: Path,
) -> None:
    files = gateway_files(tmp_path)
    files.plan.write_text(
        files.plan.read_text().replace("[plan]", '[plan]\nworst_case_multiplier = "1"', 1)
    )
    spec = ExperimentSpec(
        name="rt-gw",
        tasks=(tmp_path / "tasks" / "a",),
        conditions=(gateway_condition(),),
        routes=files.routes,
    )
    setup = gateway_setup(spec, trials={"opus-gw": 4})
    assert any("worst_case_multiplier must be at least 1.1" in p for p in setup.problems)
    assert setup.verdict is None and setup.estimate is None


def test_a_plan_that_does_not_describe_the_experiment_is_refused(tmp_path: Path) -> None:
    for files_kwargs, match in (
        ({"plan_condition": "other-id"}, "has no condition 'opus-gw'"),
        ({"plan_model": "claude-sonnet-5-5"}, "prices model"),
        ({"plan_max_tokens": 2048}, "assumes max_tokens 2048"),
    ):
        setup = gateway_setup(spec_at(tmp_path, files_kwargs), trials={"opus-gw": 4})
        assert any(match in p for p in setup.problems), (match, setup.problems)
        assert setup.verdict is None  # nothing was evaluated on a plan that is about something else


def test_without_a_plan_a_real_run_is_refused_and_the_dry_run_says_so(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = spec_at(tmp_path, {"plan": False}, tasks=tasks)
    setup = gateway_setup(spec)
    assert any("no [routes] gateway_plan" in p for p in setup.problems)
    assert any(line.startswith("WOULD REFUSE: no [routes] gateway_plan") for line in setup.lines)
    optional = gateway_setup(spec, plan_required=False)
    assert optional.problems == () and any(
        "no [routes] gateway_plan" in w for w in optional.warnings
    )
    assert (
        "WOULD REFUSE: no [routes] gateway_plan"
        in plan(spec, settings=settings, run_dir=tmp_path / "run").render()
    )


def test_a_plan_that_cannot_be_read_is_a_problem_not_a_crash(tmp_path: Path) -> None:
    spec = spec_at(tmp_path)
    Path(spec.routes.gateway_plan).write_text("not a plan")
    setup = gateway_setup(spec, trials={"opus-gw": 4})
    assert any("cannot be used" in p for p in setup.problems)


def test_flag_names_are_read_from_the_estimates_sentences() -> None:
    assert flag_name("TRIAL_CAP_TOO_TIGHT: condition 'x' expects 1 USD") == "TRIAL_CAP_TOO_TIGHT"
    assert flag_name("TAIL_STARVATION") == "TAIL_STARVATION"


# ------------------------------------------------------------------------------- session ids


def test_tasks_whose_names_the_gateway_would_misread_as_continuations_are_refused() -> None:
    assert session_problems(["fertilizer-0-d66a8cec", "hello-smoke", "a" * 40]) == []
    problems = session_problems(["task-cont-2", "ok", "x-summarization-1-y"])
    assert len(problems) == 2 and all("merge them with other trials" in p for p in problems)


def test_a_task_name_that_collides_with_a_session_suffix_stops_a_run_before_it_starts(
    tmp_path: Path,
) -> None:
    setup = gateway_setup(spec_at(tmp_path), trials={"opus-gw": 4}, task_names=["bad-cont-1"])
    assert any("bad-cont-1" in p for p in setup.problems)


def test_a_fixed_session_id_is_refused_at_load_time(tmp_path: Path) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gw")
    text = SPEC_TOML.replace(
        'kwargs = { enable_summarize = "false", max_turns = "20" }',
        'kwargs = { enable_summarize = "false", session_id = "one-for-all" }',
    )
    with pytest.raises(SpecError, match="session_id must not be set"):
        load(tmp_path, text)


# --------------------------------------------------------------------- the spec's identity


def test_the_new_route_fields_leave_the_spec_hash_of_older_specs_alone(tmp_path: Path) -> None:
    files = gateway_files(tmp_path)
    base = {
        "name": "rt-gw",
        "tasks": (tmp_path / "tasks" / "a",),
        "conditions": (gateway_condition(),),
    }
    older = ExperimentSpec(**base, routes={"gateway_config": str(files.config)})
    again = ExperimentSpec(**base, routes={"gateway_config": str(files.config)})
    assert spec_hash(older) == spec_hash(again)
    planned = ExperimentSpec(**base, routes=files.routes)
    accepted = ExperimentSpec(
        **base, routes={**files.routes, "accepted_estimate_flags": ["TAIL_STARVATION"]}
    )
    assert len({spec_hash(older), spec_hash(planned), spec_hash(accepted)}) == 3
    # a hash is stable for the same inputs, whatever the order the flags were given in
    shuffled = ExperimentSpec(
        **base,
        routes={**files.routes, "accepted_estimate_flags": ["TAIL_STARVATION", "ALPHA_FLAG"]},
    )
    ordered = ExperimentSpec(
        **base,
        routes={**files.routes, "accepted_estimate_flags": ["ALPHA_FLAG", "TAIL_STARVATION"]},
    )
    assert spec_hash(shuffled) == spec_hash(ordered)
    # the defaults are left out of the canonical form, so an older spec.json keeps its hash
    dump = json.loads(older.model_dump_json())["routes"]
    assert dump["gateway_plan"] is None and dump["accepted_estimate_flags"] == []


def test_accepted_flags_must_look_like_flags() -> None:
    with pytest.raises(ValueError, match="not an estimate flag name"):
        RoutePolicy(accepted_estimate_flags=("lower case",))


# ---------------------------------------------------------------- before anything is written


def gw_ledger(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    record_authorization(
        ledger,
        experiment="rt-gw",
        limit=Decimal("17"),
        approved_by="pytest",
        instruction="test fixture on a temporary ledger",
    )
    return ledger


@pytest.mark.parametrize(
    ("files", "match"),
    [
        ({"cap": "0.05"}, "NOT_FEASIBLE"),
        ({"cap": "0.6"}, "AT_RISK"),
        ({"plan": False}, "no \\[routes\\] gateway_plan"),
        ({"plan_max_tokens": 2048}, "assumes max_tokens 2048"),
    ],
)
def test_a_run_whose_estimate_or_plan_does_not_allow_it_launches_and_writes_nothing(
    tmp_path: Path,
    tasks: list[Path],
    settings: Settings,
    files: dict[str, Any],
    match: str,
) -> None:
    spec = spec_at(tmp_path, files, tasks=tasks)
    fake = FakeHarbor()
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    with pytest.raises(GatewaySetupError, match=match):
        run(
            spec,
            run_dir=tmp_path / "run",
            settings=settings,
            launcher=fake,
            sweeper=no_sweep,
            ledger=gw_ledger(tmp_path),
            route_checks=RouteChecks(gateway=gateway),
        )
    assert fake.calls == [] and gateway.attested == 0
    # nothing was written, reserved or launched: no spec, journal, manifest or batch
    written = (
        {p.name for p in (tmp_path / "run").iterdir()} if (tmp_path / "run").exists() else set()
    )
    assert not written & {"spec.json", "journal.jsonl", "manifest.json", "batches", "tasks"}


def test_a_run_with_a_sound_setup_goes_through_and_records_the_gateway_status(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = spec_at(tmp_path, tasks=tasks)
    fake = FakeHarbor()
    report = run(
        spec,
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        ledger=gw_ledger(tmp_path),
        route_checks=RouteChecks(gateway=FakeGateway(tmp_path, experiment="rt-gw")),
    )
    assert report.complete
    batch = json.loads((tmp_path / "run" / "batches" / "rt-gw-b0001.json").read_text())
    assert batch["gateway"]["per_session_cap_usd"] == "4"
    assert batch["gateway"]["status"]["schema_version"] == 1
