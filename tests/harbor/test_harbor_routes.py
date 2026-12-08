"""Routes: every refusal path of the free, direct, local and gateway rules, and the launcher.

``check_route`` is the one function behind both the experiment spec (when it is loaded) and the
job builder (when a job is built and launched); these tests call it directly, then check that the
launcher enforces the same rules again and starts a local job without any budget machinery.
Nothing here contacts a model server, a provider or a gateway.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_harbor_launcher import DIRTY, Fake

from cascadebench.harbor import (
    DEFAULT_ROUTE_POLICY,
    AgentSpec,
    EnvFileError,
    GatewayAttestation,
    JobSpec,
    JobSpecError,
    PaidJobRefusedError,
    RouteError,
    RoutePolicy,
    RouteRequest,
    build_child_env,
    check_route,
    default_route,
    harbor_config,
    model_kind,
    route_is_paid,
    task_network_isolated,
)
from cascadebench.harbor.routes import (
    DEFAULT_LOCAL_ALIAS,
    check_dummy_key,
    check_harbor_config,
    looks_like_credential,
    parse_loopback_url,
)

LOCAL_URL = "http://127.0.0.1:11435/v1"
GATEWAY_URL = "http://127.0.0.1:18435"
MODEL_INFO = {
    "max_input_tokens": 57344,
    "max_output_tokens": 8192,
    "input_cost_per_token": 0,
    "output_cost_per_token": 0,
}
LOCAL_KWARGS: dict[str, Any] = {
    "temperature": 1.0,
    "llm_call_kwargs": {"max_tokens": 8192},
    "model_info": MODEL_INFO,
    "record_terminal_session": False,
}
#: A gateway condition that sends no temperature ("provider-default": the key is left out), as
#: every condition of the paid route does for a model that rejects one (Opus 5.5 rejects any).
GATEWAY_KWARGS: dict[str, Any] = {
    "llm_call_kwargs": {"max_tokens": 4096},
    "record_terminal_session": False,
    "session_id_headers": ["X-Session-ID"],
}


def local(**changes: Any) -> RouteRequest:
    kwargs = {**LOCAL_KWARGS, **changes.pop("kwargs", {})}
    params: dict[str, Any] = {
        "agent": "terminus-2",
        "route": "local",
        "model": f"openai/{DEFAULT_LOCAL_ALIAS}",
        "base_url": LOCAL_URL,
        "api_key_name": "CB_LOCAL_DUMMY",
        "api_key_value": "dummy",
        "kwargs": kwargs,
    }
    params.update(changes)
    return RouteRequest(**params)


def gateway(**changes: Any) -> RouteRequest:
    kwargs = {**GATEWAY_KWARGS, **changes.pop("kwargs", {})}
    params: dict[str, Any] = {
        "agent": "terminus-2",
        "route": "gateway",
        "model": "anthropic/claude-opus-5-5",
        "base_url": GATEWAY_URL,
        "api_key_name": "CB_GATEWAY_TOKEN",
        "kwargs": kwargs,
    }
    params.update(changes)
    return RouteRequest(**params)


def refused(request: RouteRequest, match: str, policy: RoutePolicy = DEFAULT_ROUTE_POLICY) -> None:
    with pytest.raises(RouteError, match=match):
        check_route(request, policy)


# --------------------------------------------------------------------------- the accepted shapes


def test_the_documented_shapes_pass() -> None:
    check_route(RouteRequest(agent="oracle", route="free"))
    check_route(RouteRequest(agent="nop", route="free"))
    check_route(RouteRequest(agent="claude-code", route="direct", model="anthropic/x"))
    check_route(local())
    check_route(gateway())
    check_route(local(base_url="http://localhost:11435/v1"))
    check_route(local(base_url="http://[::1]:11435/v1"))
    check_route(local(base_url="http://127.0.0.1:11435/v1/"))


def test_helpers() -> None:
    assert default_route("oracle") == "free" and default_route("claude-code") == "direct"
    assert default_route("terminus-2") == "direct"  # then refused: it is host-side
    assert [route_is_paid(r) for r in ("free", "direct", "local", "gateway")] == [
        False,
        True,
        False,
        True,
    ]
    assert [model_kind(r) for r in ("free", "direct", "local", "gateway")] == [
        None,
        "api",
        "local",
        "api",
    ]


# --------------------------------------------------------------------------- local: the endpoint


@pytest.mark.parametrize(
    "url",
    [
        "http://api.openai.com:11435/v1",
        "http://127.0.0.2:11435/v1",
        "http://127.1:11435/v1",
        "http://0.0.0.0:11435/v1",
        "http://LOCALHOST:11435/v1",
        "http://localhost.:11435/v1",
        "http://localhost.evil.example:11435/v1",
        "http://[::2]:11435/v1",
        "http://192.168.1.5:11435/v1",
        "http://host.docker.internal:11435/v1",
    ],
)
def test_local_refuses_a_host_that_is_not_loopback(url: str) -> None:
    refused(local(base_url=url), "exactly 127.0.0.1, localhost or \\[::1\\]")


@pytest.mark.parametrize(
    ("url", "match"),
    [
        ("https://127.0.0.1:11435/v1", "must start with http://"),
        ("ftp://127.0.0.1:11435/v1", "must start with http://"),
        ("127.0.0.1:11435/v1", "must start with http://"),
        ("http://user:pw@127.0.0.1:11435/v1", "user information"),
        ("http://127.0.0.1/v1", "explicit numeric port"),
        ("http://127.0.0.1:abc/v1", "explicit numeric port"),
        ("http://127.0.0.1:0/v1", "not a TCP port"),
        ("http://127.0.0.1:11435/v2", "path of the base_url"),
        ("http://127.0.0.1:11435", "path of the base_url"),
        ("http://127.0.0.1:11435/v1?key=1", "query"),
        ("http://127.0.0.1:11435/v1#x", "query"),
        ("http://127.0.0.1:11435/v1 ", "spaces or control"),
        ("", "base_url is required"),
    ],
)
def test_local_refuses_a_malformed_endpoint(url: str, match: str) -> None:
    refused(local(base_url=url), match)


def test_local_requires_a_base_url() -> None:
    refused(local(base_url=None), "base_url is required")


@pytest.mark.parametrize("port", [11434, 18435, 8080, 80])
def test_local_refuses_a_port_that_is_not_allow_listed(port: int) -> None:
    refused(local(base_url=f"http://127.0.0.1:{port}/v1"), "allow-list of local ports")


def test_the_gateway_port_can_never_be_a_local_port() -> None:
    with pytest.raises(ValueError, match="could then reach the paid gateway"):
        RoutePolicy(local_ports=(11435, 18435))
    with pytest.raises(ValueError, match="could then reach the paid gateway"):
        RoutePolicy(gateway_port=11435)


# --------------------------------------------------------------------------- local: model and key


def test_local_refuses_an_alias_that_is_not_allowed_and_a_wrong_model_form() -> None:
    refused(local(model="openai/gpt-4o"), "not in the allow-list of local aliases")
    refused(local(model="anthropic/claude-opus-5-5"), "openai/<alias>")
    refused(local(model="cb-qwen"), "openai/<alias>")
    refused(local(model=None), "openai/<alias>")


def test_a_configured_alias_is_accepted_and_its_context_is_the_limit() -> None:
    policy = RoutePolicy(local_aliases={"my-small-model": 8192})
    small = {"max_input_tokens": 4096, "max_output_tokens": 2048, **MODEL_INFO | {}}
    small = {**MODEL_INFO, "max_input_tokens": 4096, "max_output_tokens": 2048}
    check_route(
        local(
            model="openai/my-small-model",
            kwargs={"model_info": small, "llm_call_kwargs": {"max_tokens": 2048}},
        ),
        policy,
    )
    refused(
        local(model="openai/my-small-model"),  # 57344 + 8192 > 8192
        "must not exceed the model's configured context",
        policy,
    )
    refused(local(), "not in the allow-list", policy)  # the default alias is not in this policy


def test_local_refuses_claude_code_and_other_agents() -> None:
    refused(local(agent="claude-code"), "cannot run on this route.*claude-code runs inside")
    refused(local(agent="oracle"), "cannot run on this route")
    refused(local(agent="mini-swe-agent"), "cannot run on this route")


@pytest.mark.parametrize(
    "value",
    [
        "sk-ant-api03-abcdefghijklmnopqrstuvwx",
        "sk-abcdefgh",
        "AKIAABCDEFGHIJKLMNOP",
        "x" * 40,
        "Dummy",
        "key",
        "token-1",
        "ghp_abcdefghijklmnopqrstu",
        "",
        "has space",
        "a-b-c-d",
    ],
)
def test_local_refuses_a_key_that_looks_like_a_credential(value: str) -> None:
    with pytest.raises(RouteError):
        check_route(local(api_key_value=value))


@pytest.mark.parametrize("value", ["dummy", "not-a-key", "local-dummy", "ollama", "none"])
def test_local_accepts_a_plain_dummy(value: str) -> None:
    check_route(local(api_key_value=value))
    check_dummy_key("CB_LOCAL_DUMMY", value, what="t")


@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CB_DUMMY", "cb_local_x"])
def test_local_refuses_a_key_name_that_is_not_a_local_dummy(name: str) -> None:
    refused(local(api_key_name=name), "CB_LOCAL_")


def test_local_refuses_a_credential_anywhere_in_the_kwargs_or_the_model() -> None:
    refused(local(kwargs={"extra": "sk-ant-api03-abcdefghijklmnop"}), "looks like a credential")
    refused(local(model="openai/sk-ant-api03-abcdefghijklmnop"), "looks like a credential")
    assert looks_like_credential("Bearer abcdefghijklmnopqrstuvwxyz")
    assert not looks_like_credential("/home/user/projects/CascadeBench/configs/some/long/path")


# --------------------------------------------------------------------------- local: the settings


def test_local_requires_model_info_with_zero_costs_and_a_context_margin() -> None:
    refused(local(kwargs={"model_info": None}), "model_info .* is required")
    bad = {**MODEL_INFO, "input_cost_per_token": 0.001}
    refused(local(kwargs={"model_info": bad}), "must be 0 on a zero-cost route")
    big = {**MODEL_INFO, "max_input_tokens": 65536}
    refused(local(kwargs={"model_info": big}), "must not exceed the model's configured context")
    refused(local(kwargs={"model_info": {**MODEL_INFO, "extra": 1}}), "unknown keys")
    refused(
        local(kwargs={"model_info": {**MODEL_INFO, "max_output_tokens": 0}}), "positive integer"
    )
    refused(
        local(kwargs={"llm_call_kwargs": {"max_tokens": 9000}}),
        "exceeds model_info.max_output_tokens",
    )


def test_local_requires_explicit_sampling() -> None:
    refused(local(kwargs={"temperature": None}), "explicit sampling temperature")
    refused(local(kwargs={"temperature": 3}), "explicit sampling temperature")
    refused(local(kwargs={"llm_call_kwargs": None}), "llm_call_kwargs .* are required")
    refused(local(kwargs={"llm_call_kwargs": {}}), "max_tokens must be a positive integer")
    refused(
        local(kwargs={"llm_call_kwargs": {"max_tokens": 10, "top_p": 1}}),
        "only max_tokens and seed",
    )
    check_route(local(kwargs={"llm_call_kwargs": {"max_tokens": 10, "seed": 7}}))
    refused(local(kwargs={"llm_call_kwargs": {"max_tokens": 10, "seed": -1}}), "non-negative")


def test_terminal_recording_must_be_off_on_host_side_routes() -> None:
    refused(
        local(kwargs={"record_terminal_session": True}), "record_terminal_session must be false"
    )
    refused(
        local(kwargs={"record_terminal_session": None}), "record_terminal_session must be false"
    )
    refused(gateway(kwargs={"record_terminal_session": True}), "record_terminal_session")


@pytest.mark.parametrize("name", ["api_base", "base_url", "llm_kwargs", "api_version"])
def test_no_agent_option_can_move_an_endpoint(name: str) -> None:
    for request in (local(kwargs={name: "x"}), gateway(kwargs={name: "x"})):
        refused(request, "would set an endpoint or key")
    refused(
        RouteRequest(agent="claude-code", route="direct", kwargs={name: "x"}),
        "would set an endpoint or key",
    )


# --------------------------------------------------------------------------- direct and free


@pytest.mark.parametrize(
    "url", [LOCAL_URL, "http://127.0.0.1:18435", "https://api.anthropic.com", "http://evil.test/v1"]
)
def test_a_direct_condition_may_not_set_any_base_url(url: str) -> None:
    refused(
        RouteRequest(agent="claude-code", route="direct", model="anthropic/x", base_url=url),
        "base_url is not allowed",
    )


def test_a_free_condition_may_not_set_a_base_url_or_a_dummy_key() -> None:
    refused(
        RouteRequest(agent="oracle", route="free", base_url=LOCAL_URL), "base_url is not allowed"
    )
    refused(
        RouteRequest(agent="claude-code", route="direct", api_key_value="dummy"),
        "api_key_value is only for route local",
    )


def test_a_host_side_agent_cannot_use_the_direct_route() -> None:
    refused(
        RouteRequest(agent="terminus-2", route="direct", model="anthropic/x"),
        "no per-trial spend cap",
    )


def test_free_is_for_oracle_and_nop_only_and_unknown_routes_fail() -> None:
    refused(RouteRequest(agent="claude-code", route="free"), "only oracle and nop are free")
    refused(RouteRequest(agent="oracle", route="direct"), "call no model")
    refused(RouteRequest(agent="oracle", route="elsewhere"), "unknown route")


# --------------------------------------------------------------------------- gateway


def test_gateway_refuses_a_wrong_port_a_remote_host_and_a_local_port() -> None:
    refused(gateway(base_url="http://127.0.0.1:11435"), "not the configured gateway port")
    refused(gateway(base_url="http://127.0.0.1:18436"), "not the configured gateway port")
    refused(gateway(base_url="http://api.anthropic.com:18435"), "exactly 127.0.0.1")
    refused(gateway(base_url="https://127.0.0.1:18435"), "must start with http://")
    refused(gateway(base_url=f"{GATEWAY_URL}/v1"), "path of the base_url")
    check_route(gateway(base_url="http://127.0.0.1:9000"), RoutePolicy(gateway_port=9000))


def test_gateway_needs_its_own_model_form_key_and_headers() -> None:
    refused(gateway(model="openai/gpt-4o"), "anthropic/<model>")
    refused(gateway(api_key_name=None), "api_key_name")
    refused(gateway(api_key_name="CB_LOCAL_DUMMY"), "must not be a local dummy key")
    refused(gateway(api_key_value="dummy"), "only for route local")
    refused(gateway(kwargs={"session_id_headers": None}), "session_id_headers")
    refused(gateway(kwargs={"session_id_headers": ["X-Other"]}), "session_id_headers")
    # one fixed session id would make every trial of the condition one session (one shared cap)
    refused(gateway(kwargs={"session_id": "one-for-all"}), "session_id must not be set")
    refused(gateway(kwargs={"llm_call_kwargs": {"max_tokens": 10, "seed": 1}}), "no seed")
    refused(gateway(kwargs={"llm_call_kwargs": {"max_tokens": 0}}), "positive integer")
    refused(gateway(kwargs={"llm_call_kwargs": None}), "llm_call_kwargs")
    refused(gateway(agent="claude-code"), "cannot run on this route")


# --------------------------------------------------------------------------- loopback urls


def test_parse_loopback_url() -> None:
    parsed = parse_loopback_url(LOCAL_URL, what="t", paths=("/v1",))
    assert (parsed.host, parsed.port, parsed.path, parsed.origin) == (
        "127.0.0.1",
        11435,
        "/v1",
        "http://127.0.0.1:11435",
    )
    assert parse_loopback_url("http://[::1]:9/v1", what="t", paths=("/v1",)).host == "[::1]"


# --------------------------------------------------------------------------- enforced again at launch


def agent_spec(request: RouteRequest, **extra: Any) -> AgentSpec:
    strings = {k: v for k, v in request.kwargs.items() if isinstance(v, str)}
    structured = {k: v for k, v in request.kwargs.items() if not isinstance(v, str)}
    params: dict[str, Any] = {
        "name": request.agent,
        "model": request.model,
        "kwargs": strings,
        "json_kwargs": structured,
        "api_key_name": request.api_key_name,
        "route": request.route,
        "base_url": request.base_url,
        "api_key_value": request.api_key_value,
    }
    params.update(extra)
    return AgentSpec(**params)


def test_an_agent_spec_applies_the_same_rules() -> None:
    agent = agent_spec(local())
    assert agent.route == "local" and not agent.paid and not agent.needs_reservation
    assert agent.harbor_entry()["base_url"] == LOCAL_URL
    assert "env" not in agent.harbor_entry()  # nothing forced: a local agent has no paid env
    for bad in (
        {"base_url": "http://api.openai.com/v1"},
        {"base_url": "http://127.0.0.1:11434/v1"},
        {"model": "openai/gpt-4o"},
        {"api_key_value": "sk-ant-api03-abcdefghijklmnop"},
    ):
        with pytest.raises(JobSpecError):
            agent_spec(local(**bad))
    with pytest.raises(JobSpecError, match="cannot run on this route"):
        agent_spec(local(agent="claude-code"))
    with pytest.raises(JobSpecError, match="base_url is not allowed"):
        AgentSpec(name="claude-code", model="m", api_key_name="K", base_url=LOCAL_URL)


def job(tmp_path: Path, agents: list[AgentSpec], **extra: Any) -> JobSpec:
    first, *rest = agents
    return JobSpec(
        task_paths=(Path(__file__).resolve().parents[2] / "tasks" / "smoke" / "hello-smoke",),
        agent=first.name,
        job_name="rt-routes",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=2,
        model=first.model,
        agent_kwargs=first.kwargs,
        api_key_name=first.api_key_name,
        primary_agent=first,
        extra_agents=tuple(rest),
        **extra,
    )


def test_the_job_document_is_checked_against_the_declared_routes(tmp_path: Path) -> None:
    spec = job(tmp_path, [agent_spec(local())])
    config = harbor_config(spec)
    entry = config["agents"][0]
    assert entry["base_url"] == LOCAL_URL and entry["model_api_key_name"] == "CB_LOCAL_DUMMY"
    assert entry["kwargs"]["model_info"]["input_cost_per_token"] == 0
    assert entry["kwargs"]["record_terminal_session"] is False
    check_harbor_config(config, ["local"], DEFAULT_ROUTE_POLICY, declared_urls=[LOCAL_URL])
    tampered = json.loads(json.dumps(config))
    tampered["agents"][0]["base_url"] = "http://127.0.0.1:18435/v1"  # the gateway's port
    with pytest.raises(RouteError, match="not an allowed local port"):
        check_harbor_config(tampered, ["local"], DEFAULT_ROUTE_POLICY)
    tampered["agents"][0]["base_url"] = "https://api.openai.com/v1"
    with pytest.raises(RouteError, match="must start with http"):
        check_harbor_config(tampered, ["local"], DEFAULT_ROUTE_POLICY)
    direct = {"agents": [{"name": "claude-code", "kwargs": {}, "base_url": LOCAL_URL}]}
    with pytest.raises(RouteError, match="carries a base_url"):
        check_harbor_config(direct, ["direct"], DEFAULT_ROUTE_POLICY)
    hidden = {"agents": [{"name": "claude-code", "kwargs": {"api_base": "http://x"}}]}
    with pytest.raises(RouteError, match="would set an endpoint"):
        check_harbor_config(hidden, ["direct"], DEFAULT_ROUTE_POLICY)


def test_a_local_job_needs_no_budget_machinery_and_gets_only_its_dummy_key(
    tmp_path: Path,
) -> None:
    fake = Fake(tmp_path)
    fake.mode(run_s=0)
    spec = job(tmp_path, [agent_spec(local())])
    assert not spec.paid and spec.n_paid_trials == 0 and spec.env_file is None
    outcome = fake.run(spec)  # no allow_paid, no permit, no ledger, no env file
    assert outcome.exit_code == 0
    env = fake.record()["env"]
    assert env["CB_LOCAL_DUMMY"] == "dummy"
    for name in DIRTY:
        assert name not in env, name
    assert not any("sk-" in value for value in env.values())
    sent = json.loads((fake.jobs / "rt-routes.harbor-config.json").read_text())
    assert sent["agents"][0]["base_url"] == LOCAL_URL


def test_build_child_env_extra_env_cannot_inject_a_provider_key_or_an_endpoint(
    tmp_path: Path,
) -> None:
    assert (
        build_child_env(tmp_dir=tmp_path, extra_env={"CB_LOCAL_DUMMY": "dummy"})["CB_LOCAL_DUMMY"]
        == "dummy"
    )
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL",
        "PYTHONPATH",
        "HOME",
        "DOCKER_HOST",
        "TMPDIR",
    ):
        with pytest.raises(EnvFileError, match="may not be added"):
            build_child_env(tmp_dir=tmp_path, extra_env={name: "x"})
    with pytest.raises(EnvFileError, match="one-line string"):
        build_child_env(tmp_dir=tmp_path, extra_env={"CB_LOCAL_X": "a\nb"})


# --------------------------------------------------------------------------- the gateway launch path


def gateway_agent() -> AgentSpec:
    return agent_spec(gateway())


def attestation(tmp_path: Path, **changes: Any) -> GatewayAttestation:
    token = tmp_path / "token"
    token.write_text("per-run-token\n")
    token.chmod(0o600)
    params: dict[str, Any] = {
        "base_url": GATEWAY_URL,
        "experiment": "rt",
        "ledger": str(tmp_path / "ledger.jsonl"),
        "session": "s1",
        "token_file": token,
        "checked_at": datetime.now(UTC),
        "available_under_ceiling_usd": "10",
    }
    params.update(changes)
    return GatewayAttestation(**params)


def test_a_gateway_job_is_refused_without_a_fresh_matching_attestation(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.mode(run_s=0)
    spec = job(tmp_path, [gateway_agent()])
    assert spec.paid and spec.gateway_agents and not spec.reserved_agents and spec.env_file is None
    with pytest.raises(PaidJobRefusedError, match="run it through the experiment runner"):
        fake.run(spec)
    with pytest.raises(PaidJobRefusedError, match="GatewayAttestation"):
        fake.run(spec, allow_paid=True)
    old = attestation(tmp_path, checked_at=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(PaidJobRefusedError, match="older than"):
        fake.run(spec, allow_paid=True, gateway=old)
    other = attestation(tmp_path, base_url="http://127.0.0.1:18999")
    with pytest.raises(PaidJobRefusedError, match="attested gateway"):
        fake.run(spec, allow_paid=True, gateway=other)
    assert not fake.record()  # nothing was ever launched


def test_the_token_file_must_be_private(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    spec = job(tmp_path, [gateway_agent()])
    attested = attestation(tmp_path)
    attested.token_file.chmod(0o644)
    with pytest.raises(PaidJobRefusedError, match="readable by others"):
        fake.run(spec, allow_paid=True, gateway=attested)


def test_an_attested_gateway_job_gets_the_token_and_nothing_else_secret(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.mode(run_s=0)
    spec = job(tmp_path, [gateway_agent()])
    fake.run(spec, allow_paid=True, gateway=attestation(tmp_path))
    env = fake.record()["env"]
    assert env["CB_GATEWAY_TOKEN"] == "per-run-token"
    for name in DIRTY:
        assert name not in env, name
    sent = json.loads((fake.jobs / "rt-routes.harbor-config.json").read_text())["agents"][0]
    assert sent["base_url"] == GATEWAY_URL
    assert sent["kwargs"]["session_id_headers"] == ["X-Session-ID"]
    assert sent["kwargs"]["llm_call_kwargs"] == {"max_tokens": 4096}
    assert sent["model_api_key_name"] == "CB_GATEWAY_TOKEN"
    assert "max_budget_usd" not in sent["kwargs"]


def test_a_provider_key_never_shares_a_job_with_a_host_side_agent(tmp_path: Path) -> None:
    direct = AgentSpec(
        name="claude-code", model="anthropic/claude-opus-5-5", api_key_name="CB_TEST_PROVIDER_KEY"
    )
    env_file = tmp_path / "experiment.env"
    assert job(tmp_path, [direct], env_file=env_file).reserved_agents == (direct,)  # alone: fine
    for host_side in (agent_spec(local()), gateway_agent()):
        for agents in ([direct, host_side], [host_side, direct]):
            with pytest.raises(JobSpecError, match="must not share a process"):
                job(tmp_path, agents, env_file=env_file)
    # the two host-side routes carry no provider key, so they may share a job
    both = job(tmp_path, [agent_spec(local()), gateway_agent()])
    assert both.env_file is None and not both.reserved_agents


# --------------------------------------------------------------------------- task isolation


def test_task_network_isolation_is_read_from_the_compose_overlay(tmp_path: Path) -> None:
    isolated = tmp_path / "a"
    (isolated / "environment").mkdir(parents=True)
    (isolated / "environment" / "docker-compose.yaml").write_text(
        "services:\n  main:\n    network_mode: none\n"
    )
    open_task = tmp_path / "b"
    (open_task / "environment").mkdir(parents=True)
    (open_task / "environment" / "docker-compose.yaml").write_text("services:\n  main: {}\n")
    broken = tmp_path / "c"
    (broken / "environment").mkdir(parents=True)
    (broken / "environment" / "docker-compose.yaml").write_text("services: [unclosed")
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text("services:\n  main:\n    network_mode: none\n")
    assert task_network_isolated(isolated)
    assert not task_network_isolated(open_task)
    assert not task_network_isolated(broken)  # never assumed
    assert not task_network_isolated(tmp_path / "missing")
    assert task_network_isolated(open_task, overlay)
