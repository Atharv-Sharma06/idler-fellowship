"""Routes in the runner: spec refusals, the local route end to end, the gateway gate.

The launcher is always ``FakeHarbor``, the model server is ``FakeOllama`` and the gateway client
is ``FakeGateway``: nothing here opens a socket, starts Harbor or Docker, or contacts a provider.
Ledgers are temporary files under ``tmp_path`` (the authorizations recorded on them are test
fixtures, never a user approval).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from route_fakes import (
    GATEWAY_URL,
    LOCAL_URL,
    FakeGateway,
    FakeOllama,
    gateway_condition,
    gateway_files,
    local_checks,
    local_condition,
)
from runner_fakes import FakeHarbor, free_spec, make_task, no_sweep

from cascadebench.budget import Ledger, SpendNotAuthorized, record_authorization
from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.harbor.routes import DEFAULT_LOCAL_ALIAS
from cascadebench.runner import (
    ConditionSpec,
    ExperimentSpec,
    RouteChecks,
    RoutePreflightError,
    SpecError,
    capture_local_record,
    compare_records,
    load_spec,
    plan,
    resume,
    run,
    spec_hash,
    status,
)
from cascadebench.runner.gateway_client import GatewayUnavailable, PackageGatewayClient

LOCAL_TOML = f"""
name = "rt-local"
tasks = ["tasks/a"]
attempts = 2

[[conditions]]
id = "oracle"
agent = "oracle"

[[conditions]]
id = "local-qwen"
agent = "terminus-2"
route = "local"
model = "openai/{DEFAULT_LOCAL_ALIAS}"
base_url = "{LOCAL_URL}"
api_key_name = "CB_LOCAL_DUMMY"
api_key_value = "dummy"
kwargs = {{ max_turns = "30" }}

[conditions.sampling]
temperature = 1.0
max_tokens = 8192
seed = "unseeded"

[conditions.model_info]
max_input_tokens = 57344
max_output_tokens = 8192
"""


def write_spec(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "configs" / "exp.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# --------------------------------------------------------------------------- spec load


def test_a_local_spec_loads_and_is_zero_cost(tmp_path: Path) -> None:
    spec = load_spec(write_spec(tmp_path, LOCAL_TOML))
    local = spec.condition("local-qwen")
    assert local.effective_route == "local" and local.model_kind == "local"
    assert not local.paid and not local.reserved and not spec.paid
    assert not spec.needs_secrets_file and spec.secrets_env_file is None  # no secrets file at all
    assert spec.condition("oracle").effective_route == "free"
    assert spec.condition("oracle").model_kind is None
    assert local.budget_kwarg is None  # no per-trial cap flag on a host-side agent
    kwargs = local.agent_json_kwargs()
    assert kwargs["temperature"] == 1.0 and kwargs["llm_call_kwargs"] == {"max_tokens": 8192}
    assert kwargs["model_info"]["output_cost_per_token"] == 0
    assert kwargs["record_terminal_session"] is False
    assert local.agent_kwargs() == {"max_turns": "30"}
    assert spec_hash(spec) == spec_hash(load_spec(write_spec(tmp_path, LOCAL_TOML)))


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        (LOCAL_URL, "http://api.openai.com:11435/v1", "exactly 127.0.0.1"),
        (LOCAL_URL, "http://127.0.0.1:11436/v1", "allow-list of local ports"),
        (LOCAL_URL, "http://127.0.0.1:18435/v1", "allow-list of local ports"),
        (LOCAL_URL, "https://127.0.0.1:11435/v1", "http://"),
        (f"openai/{DEFAULT_LOCAL_ALIAS}", "openai/gpt-4o", "allow-list of local aliases"),
        (f"openai/{DEFAULT_LOCAL_ALIAS}", f"anthropic/{DEFAULT_LOCAL_ALIAS}", "openai/<alias>"),
        ('agent = "terminus-2"', 'agent = "claude-code"', "cannot run on this route"),
        ('api_key_value = "dummy"', 'api_key_value = "sk-ant-api03-abcdefghijklmnop"', "dummy"),
        ('api_key_name = "CB_LOCAL_DUMMY"', 'api_key_name = "OPENAI_API_KEY"', "CB_LOCAL_"),
        (
            "[conditions.model_info]\nmax_input_tokens = 57344",
            "[conditions.model_info]\nmax_input_tokens = 65000",
            "must not exceed",
        ),
        ("temperature = 1.0", "temperature = 9.0", "less than or equal to 2"),
        ('seed = "unseeded"', "", "Field required"),
        (
            'kwargs = { max_turns = "30" }',
            'kwargs = { max_turns = "30", temperature = "0" }',
            "dedicated field",
        ),
        ('kwargs = { max_turns = "30" }', 'kwargs = { api_base = "http://x" }', "endpoint or key"),
        (
            'route = "local"',
            'route = "local"\nrecord_terminal_session = true',
            "record_terminal_session",
        ),
        ('route = "local"', 'route = "local"\nagent_version = "1"', "no version option"),
    ],
)
def test_every_refusal_path_at_load_time(tmp_path: Path, old: str, new: str, match: str) -> None:
    assert old in LOCAL_TOML
    with pytest.raises(SpecError, match=match):
        load_spec(write_spec(tmp_path, LOCAL_TOML.replace(old, new)))


def test_a_local_condition_needs_its_model_info_sampling_and_costs_nothing(tmp_path: Path) -> None:
    without_info = LOCAL_TOML.split("[conditions.model_info]")[0]
    with pytest.raises(SpecError, match=r"must set .*model_info"):
        load_spec(write_spec(tmp_path, without_info))
    with pytest.raises(SpecError, match="costs nothing"):
        load_spec(
            write_spec(
                tmp_path,
                LOCAL_TOML.replace(
                    'route = "local"',
                    'route = "local"\ncost = {expected_usd="1", upper_usd="2", assumption="x"}',
                ),
            )
        )


def test_a_direct_condition_may_not_set_a_base_url_and_terminus_is_not_direct(
    tmp_path: Path,
) -> None:
    direct = f"""
name = "rt-direct"
tasks = ["tasks/a"]
secrets_env_file = ".env"
[[conditions]]
id = "opus"
agent = "claude-code"
model = "anthropic/claude-opus-5-5"
agent_version = "2.1.100"
api_key_name = "CASCADEBENCH_ANTHROPIC_API_KEY"
base_url = "{LOCAL_URL}"
[conditions.cost]
expected_usd = "0.8"
upper_usd = "2.5"
assumption = "x"
"""
    with pytest.raises(SpecError, match="never sets an endpoint"):
        load_spec(write_spec(tmp_path, direct))
    host_side = direct.replace('agent = "claude-code"', 'agent = "terminus-2"').replace(
        f'base_url = "{LOCAL_URL}"\n', ""
    )
    with pytest.raises(SpecError, match="no per-trial spend cap"):
        load_spec(write_spec(tmp_path, host_side))


GATEWAY_TOML = f"""
name = "rt-gateway"
tasks = ["tasks/a"]
attempts = 1
[routes]
gateway_config = "gateway.toml"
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


def test_a_gateway_spec_is_paid_without_a_secrets_file_and_refuses_what_it_must(
    tmp_path: Path,
) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gateway")
    spec = load_spec(write_spec(tmp_path, GATEWAY_TOML))
    condition = spec.condition("opus-gw")
    assert condition.paid and not condition.reserved and spec.paid and not spec.needs_secrets_file
    assert condition.model_kind == "api"
    assert condition.agent_json_kwargs()["session_id_headers"] == ["X-Session-ID"]
    assert "max_budget_usd" not in condition.all_kwargs()
    assert spec.routes.gateway_config == str(tmp_path / "configs" / "gateway.toml")
    cases = [
        (GATEWAY_URL, "http://127.0.0.1:11435", "not the configured gateway port"),
        (GATEWAY_URL, "http://api.anthropic.com:18435", "exactly 127.0.0.1"),
        ('gateway_config = "gateway.toml"', "", "needs \\[routes\\] gateway_config"),
        ('seed = "unseeded"', "seed = 5", "no seed"),
        ("[conditions.cost]", "[conditions.nothing]", "Extra inputs|must state a per-trial"),
        ("anthropic/claude-opus-5-5", "openai/gpt-4o", "anthropic/<model>"),
    ]
    for old, new, match in cases:
        with pytest.raises(SpecError, match=match):
            load_spec(write_spec(tmp_path, GATEWAY_TOML.replace(old, new)))


DIRECT_CONDITION = """
[[conditions]]
id = "opus"
agent = "claude-code"
model = "anthropic/claude-opus-5-5"
agent_version = "2.1.100"
api_key_name = "CB_TEST_PROVIDER_KEY"
[conditions.cost]
expected_usd = "0.8"
upper_usd = "2.5"
assumption = "stated for the test"
"""


def test_a_provider_key_never_shares_an_experiment_with_a_host_side_condition(
    tmp_path: Path,
) -> None:
    gateway_files(tmp_path, directory="configs", experiment="rt-gateway")
    direct_alone = 'secrets_env_file = ".env"\n' + DIRECT_CONDITION
    with_local = LOCAL_TOML.replace("attempts = 2\n", 'attempts = 2\nsecrets_env_file = ".env"\n')
    with_gateway = GATEWAY_TOML.replace(
        "attempts = 1\n", 'attempts = 1\nsecrets_env_file = ".env"\n'
    )
    spec = load_spec(
        write_spec(tmp_path, 'name = "rt-direct"\ntasks = ["tasks/a"]\n' + direct_alone)
    )
    assert spec.needs_secrets_file and not spec.local_conditions and not spec.gateway_conditions
    for text in (with_local, with_gateway):
        with pytest.raises(SpecError, match="must not share a process"):
            load_spec(write_spec(tmp_path, text + DIRECT_CONDITION))
    # without the direct condition the same specs load: the rule is about the key, not the route
    assert load_spec(write_spec(tmp_path, with_local)).local_conditions
    assert load_spec(write_spec(tmp_path, with_gateway)).gateway_conditions


def test_the_spec_hash_ignores_route_fields_at_their_defaults(
    tmp_path: Path, tasks: list[Path]
) -> None:
    explicit = ExperimentSpec(
        name="rt-x",
        tasks=tuple(tasks),
        conditions=(ConditionSpec(id="o", agent="oracle", route="free"),),
    )
    implied = ExperimentSpec(
        name="rt-x", tasks=tuple(tasks), conditions=(ConditionSpec(id="o", agent="oracle"),)
    )
    assert spec_hash(explicit) == spec_hash(implied)


def test_the_plan_names_every_route_and_contacts_nothing(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = local_spec(tasks)
    text = plan(spec, settings=settings, run_dir=tmp_path / "run").render()
    assert "route free" in text and "route local; model kind local" in text
    assert LOCAL_URL in text and "zero cost" in text and "PAID" not in text


# --------------------------------------------------------------------------- the local route, run


def local_spec(tasks: list[Path], **extra: Any) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "rt-local",
        "tasks": tuple(tasks),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), local_condition()),
        "attempts": 2,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def go(spec: ExperimentSpec, run_dir: Path, settings: Settings, fake: Any, checks: Any, **kw: Any):  # type: ignore[no-untyped-def]
    return run(
        spec,
        run_dir=run_dir,
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        route_checks=checks,
        **kw,
    )


def test_a_local_run_needs_no_ledger_and_records_where_it_ran(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor()
    ollama = FakeOllama()
    run_dir = tmp_path / "run"
    report = go(local_spec(tasks), run_dir, settings, fake, local_checks(ollama))
    assert report.complete and not report.stopped
    for kwargs in fake.kwargs:  # no budget machinery, never a paid launch
        assert kwargs["allow_paid"] is False
        assert "permit" not in kwargs and "ledger" not in kwargs and "gateway" not in kwargs
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]
    local_rows = [r for r in rows if r["condition"] == "local-qwen"]
    assert len(rows) == 8 and len(local_rows) == 4
    for row in local_rows:
        assert row["route"] == "local" and row["model_kind"] == "local"
        assert row["model"] == f"openai/{DEFAULT_LOCAL_ALIAS}"
        record = row["reproducibility"]
        assert record["alias"] == DEFAULT_LOCAL_ALIAS and record["ollama_version"] == "0.40.19"
        assert record["digest"] == ollama.digest and record["quantization"] == "Q4_K_M"
        assert record["parameter_size"] == "36.0B" and record["num_ctx_configured"] == 65536
        assert record["loaded"]["context_length"] == 65536
        assert (
            record["gpu"]["name"] == "NVIDIA GeForce RTX 5090"
            and record["gpu"]["driver"] == "621.24"
        )
        assert record["gpu"]["memory_used_mib"] == 27197
        assert row["cost_usd"] is None  # zero by route, not a recorded cost
    for row in (r for r in rows if r["condition"] == "oracle"):
        assert row["route"] == "free" and row["model_kind"] is None
        assert "reproducibility" not in row
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["routes"]["local-qwen"]["model_kind"] == "local"
    assert manifest["local_models"]["local-qwen"]["digest"] == ollama.digest
    assert manifest["route_policy"]["local_ports"] == [11435]
    batch = json.loads((run_dir / "batches" / "rt-local-b0001.json").read_text())
    assert batch["local_models"]["local-qwen"]["alias"] == DEFAULT_LOCAL_ALIAS
    assert batch["routes"]["oracle"]["route"] == "free"
    sent = fake.calls[0].agents[1]
    assert sent.base_url == LOCAL_URL and sent.route == "local"
    assert sent.json_kwargs["llm_call_kwargs"] == {"max_tokens": 8192}
    assert sent.api_key_value == "dummy"
    assert status(run_dir).by_condition["local-qwen"]["model_kind"] == "local"
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert "local.record" in events


def test_a_local_run_starts_only_if_the_model_server_answers(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ollama = FakeOllama()
    ollama.down = True
    run_dir = tmp_path / "run"
    fake = FakeHarbor()
    with pytest.raises(RoutePreflightError, match="no answer"):
        go(local_spec(tasks), run_dir, settings, fake, local_checks(ollama))
    assert fake.calls == [] and not (run_dir / "spec.json").exists()  # nothing launched or written
    ollama.down = False
    ollama.known = False
    with pytest.raises(RoutePreflightError, match="/api/show"):
        go(local_spec(tasks), run_dir, settings, fake, local_checks(ollama))


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"num_ctx": None}, "no num_ctx configured"),
        ({"num_ctx": 32768}, "below the 65536 tokens its alias is allowed with"),
        ({"loaded_context": 32768}, "loaded with a context of 32768"),
        ({"stays_loaded": False}, "did not stay loaded"),
    ],
)
def test_a_model_without_the_context_it_is_allowed_with_is_refused(
    tmp_path: Path, tasks: list[Path], settings: Settings, change: dict[str, Any], match: str
) -> None:
    ollama = FakeOllama()
    for name, value in change.items():
        setattr(ollama, name, value)
    with pytest.raises(RoutePreflightError, match=match):
        go(local_spec(tasks), tmp_path / "run", settings, FakeHarbor(), local_checks(ollama))


def test_the_server_dying_between_batches_stops_the_run_and_resume_continues(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ollama = FakeOllama()
    run_dir = tmp_path / "run"

    class DiesAfterFirstBatch(FakeHarbor):
        def __call__(self, spec: Any, **kwargs: Any) -> Any:
            outcome = super().__call__(spec, **kwargs)
            ollama.down = True  # the relay container is gone before the next batch
            return outcome

    fake = DiesAfterFirstBatch()
    report = go(local_spec(tasks), run_dir, settings, fake, local_checks(ollama))
    assert report.stopped and "does not answer" in (report.stop_reason or "")
    assert len(fake.calls) == 1  # the second batch was never launched
    state = replay_journal(run_dir / "journal.jsonl")
    assert sum(1 for r in state.units.values() if r.state is UnitState.DONE) == 4
    assert sum(1 for r in state.units.values() if r.state is UnitState.PENDING) == 4  # untouched
    ollama.down = False
    again = FakeHarbor()
    final = resume(
        run_dir,
        settings=settings,
        launcher=again,
        sweeper=no_sweep,
        route_checks=local_checks(ollama),
    )
    assert final.complete and len(again.calls) == 1


def test_a_different_model_on_resume_is_refused_and_a_new_ollama_version_is_noted(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ollama = FakeOllama()
    run_dir = tmp_path / "run"
    first = go(
        local_spec(tasks), run_dir, settings, FakeHarbor(), local_checks(ollama), max_batches=1
    )
    assert not first.complete
    ollama.digest = "f" * 64  # the alias now names another build
    fake = FakeHarbor()
    with pytest.raises(RoutePreflightError, match=r"not the one this run started with.*digest"):
        resume(
            run_dir,
            settings=settings,
            launcher=fake,
            sweeper=no_sweep,
            route_checks=local_checks(ollama),
        )
    assert fake.calls == []
    ollama.digest = "ca6a412929ae5774d89b0f0e7739a42f2150b5537fc542e16f16bcf2f4f8e402"
    ollama.version = "0.40.21"  # the app updated itself: reported, not a reason to stop
    lines: list[str] = []
    final = resume(
        run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        route_checks=local_checks(ollama),
        echo=lines.append,
    )
    assert final.complete
    assert any("Ollama version changed" in line for line in lines)


def test_the_reproducibility_record_and_its_comparison() -> None:
    ollama = FakeOllama()
    record = capture_local_record(
        LOCAL_URL, DEFAULT_LOCAL_ALIAS, allowed_context=65536, http=ollama, gpu=lambda: None
    )
    assert record["weights_sha256"] == ollama.weights and record["native_context"] == 262144
    assert record["gpu"] is None  # nvidia-smi absent: recorded as absent, not invented
    assert ("POST", "/api/generate") in ollama.calls and ("GET", "/api/ps") in ollama.calls
    cold = capture_local_record(
        LOCAL_URL, DEFAULT_LOCAL_ALIAS, allowed_context=65536, http=FakeOllama(), warm_up=False
    )
    assert "loaded" not in cold and "warm_up" not in cold
    same = dict(record)
    assert compare_records(record, same) == ([], [])
    blocking, warnings = compare_records(record, {**record, "digest": "x", "ollama_version": "9"})
    assert len(blocking) == 1 and "digest" in blocking[0] and len(warnings) == 1


# --------------------------------------------------------------------------- the gateway route


def gateway_spec(tmp_path: Path, tasks: list[Path], **extra: Any) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "rt-gw",
        "tasks": tuple(tasks),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), gateway_condition()),
        "attempts": 1,
        "routes": gateway_files(tmp_path).routes,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def gw_ledger(tmp_path: Path, *, authorize: str | None) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    if authorize is not None:
        record_authorization(
            ledger,
            experiment="rt-gw",
            limit=Decimal(authorize),
            approved_by="pytest",
            instruction="test fixture on a temporary ledger",
        )
    return ledger


def gw(
    spec: ExperimentSpec, tmp_path: Path, settings: Settings, fake: Any, gateway: Any, **kw: Any
):  # type: ignore[no-untyped-def]
    return run(
        spec,
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        route_checks=RouteChecks(gateway=gateway),
        **kw,
    )


def test_a_gateway_run_is_refused_without_a_ledger_and_an_authorization(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = gateway_spec(tmp_path, tasks)
    fake = FakeHarbor()
    with pytest.raises(SpendNotAuthorized, match="no budget ledger"):
        gw(spec, tmp_path, settings, fake, FakeGateway(tmp_path, experiment="rt-gw"))
    ledger = gw_ledger(tmp_path, authorize=None)
    with pytest.raises(SpendNotAuthorized):
        gw(spec, tmp_path, settings, fake, FakeGateway(tmp_path, experiment="rt-gw"), ledger=ledger)
    assert fake.calls == []  # the launcher was never called, nothing was reserved
    assert not any(e.kind.value == "reservation" for e in ledger.entries())
    planned = plan(spec, settings=settings, run_dir=tmp_path / "plan", ledger=ledger)
    assert planned.gate.startswith("WOULD REFUSE")
    assert "PAID through the gateway" in planned.render()


def test_a_gateway_run_reserves_nothing_per_trial_and_hands_the_launcher_the_attestation(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = gw_ledger(tmp_path, authorize="17")
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    fake = FakeHarbor()
    spec = gateway_spec(tmp_path, tasks)
    report = gw(spec, tmp_path, settings, fake, gateway, ledger=ledger)
    assert report.complete and gateway.attested == 1  # once per batch, before the batch
    kwargs = fake.kwargs[0]
    assert kwargs["allow_paid"] is True and "permit" not in kwargs
    assert kwargs["gateway"].base_url == GATEWAY_URL
    # the gateway reserves per request itself: the runner made no reservation at all
    assert [e for e in ledger.entries() if e.kind.value == "reservation"] == []
    entry = fake.calls[0].agents[1]
    assert entry.route == "gateway" and entry.json_kwargs["session_id_headers"] == ["X-Session-ID"]
    assert "max_budget_usd" not in entry.kwargs
    batch = json.loads((tmp_path / "run" / "batches" / "rt-gw-b0001.json").read_text())
    assert batch["paid"] is None and batch["gateway"]["session"] == "s1"
    assert "token-for-tests" not in json.dumps(batch)  # the per-run token value is never recorded


def test_an_unavailable_or_unroomy_gateway_launches_nothing(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = gw_ledger(tmp_path, authorize="17")
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.unavailable = "no gateway is running for 'rt-gw'"
    fake = FakeHarbor()
    report = gw(gateway_spec(tmp_path, tasks), tmp_path, settings, fake, gateway, ledger=ledger)
    assert report.stopped and "gateway not available: no gateway is running" in report.stop_reason
    assert fake.calls == []
    gateway.unavailable = None
    gateway.available = Decimal("0.5")  # below the batch's upper estimate of 1.25 USD
    with pytest.raises(SpendNotAuthorized, match="left under its ceiling"):
        gw(gateway_spec(tmp_path, tasks), tmp_path, settings, fake, gateway, ledger=ledger)
    assert fake.calls == []


def test_the_package_client_fails_closed_without_a_gateway(tmp_path: Path) -> None:
    client = PackageGatewayClient()
    with pytest.raises(GatewayUnavailable, match="gateway not available"):
        client.attest(
            tmp_path / "missing.toml",
            base_url=GATEWAY_URL,
            experiment="rt-gw",
            ledger=None,
        )


def test_the_free_spec_still_needs_no_route_checks(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    class Tripwire:
        def __call__(self, *a: Any, **k: Any) -> Any:
            raise AssertionError("a free run contacts nothing")

    fake = FakeHarbor()
    report = run(
        free_spec(tasks),
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        route_checks=RouteChecks(http=Tripwire(), gpu=Tripwire()),  # type: ignore[arg-type]
    )
    assert report.complete
    assert make_task  # (the fixture helper is imported for its side effects on sys.path)
