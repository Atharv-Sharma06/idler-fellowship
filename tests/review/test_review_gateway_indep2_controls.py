"""Second independent review of the gateway: owner confirmation, key hygiene, loopback input, routes.

Offline: a fake provider on 127.0.0.1, temporary ledgers, a fake key.  Nothing here reaches a real
provider or writes under ``ledger/``.  See docs/reviews/gateway_independent_review.md (R2-*).
"""

# ruff: noqa: F405

from __future__ import annotations

import base64
import binascii
import json
import os
import pty
import select
import ssl
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import Ledger
from cascadebench.gateway.status import collect_status
from cascadebench.harbor.hostenv import find_host_interpolation
from cascadebench.harbor.routes import RouteError, RouteRequest, check_route

_CLI = [sys.executable, "-m", "cascadebench.cli", "budget", "authorize"]


def _authorize_args(ledger: Path, experiment: str) -> list[str]:
    return [
        *_CLI,
        "--ledger",
        str(ledger),
        "--experiment",
        experiment,
        "--limit",
        "2",
        "--approved-by",
        "review",
        "--instruction",
        "review fixture on a temporary ledger",
    ]


def _funded(tmp_path: Path) -> Path:
    path = tmp_path / "owner" / "ledger.jsonl"
    make_ledger(path, grant="17", limit=None)
    return path


def _limit(path: Path, experiment: str) -> object:
    return Ledger(path).state().experiment(experiment).authorized_limit


# --------------------------------------------------------------------------- Q4: confirmation


@pytest.mark.parametrize("stdin", ["pipe", "devnull", "closed"])
def test_confirmation_refuses_a_non_terminal_stdin(tmp_path: Path, stdin: str) -> None:
    path = _funded(tmp_path)
    before = path.read_bytes()
    if stdin == "pipe":
        done = subprocess.run(
            _authorize_args(path, "exp"), input=b"exp\n", capture_output=True, timeout=120
        )
    elif stdin == "devnull":
        done = subprocess.run(
            _authorize_args(path, "exp"),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
        )
    else:
        read_end, write_end = os.pipe()
        os.close(write_end)
        try:
            done = subprocess.run(
                _authorize_args(path, "exp"), stdin=read_end, capture_output=True, timeout=120
            )
        finally:
            os.close(read_end)
    assert done.returncode != 0
    assert b"not a terminal" in done.stdout + done.stderr
    assert path.read_bytes() == before
    assert _limit(path, "exp") is None


def test_confirmation_flag_lets_a_pipe_authorize(tmp_path: Path) -> None:
    """``--yes-i-am-the-user`` plus a piped line is accepted: nothing checks who typed it."""
    path = _funded(tmp_path)
    done = subprocess.run(
        [*_authorize_args(path, "exp"), "--yes-i-am-the-user"],
        input=b"exp\n",
        capture_output=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert str(_limit(path, "exp")) == "2"


def test_confirmation_is_satisfied_by_a_pseudo_terminal(tmp_path: Path) -> None:
    """A process of the same user can allocate a pseudo-terminal and type the confirmation.

    The check proves that standard input is *a* terminal, not that the budget owner typed it
    (REVIEW R2-I03: the owner's guide may say only that).
    """
    path = _funded(tmp_path)
    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover - the child process
        os.execvp(sys.executable, _authorize_args(path, "exp"))
    output = b""
    sent = False
    try:
        while True:
            ready, _, _ = select.select([fd], [], [], 60)
            if not ready:
                break
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
            if not sent and b"press Enter" in output:
                os.write(fd, b"exp\n")
                sent = True
    finally:
        _, status = os.waitpid(pid, 0)
        os.close(fd)
    assert os.waitstatus_to_exitcode(status) == 0, output[-400:]
    assert str(_limit(path, "exp")) == "2"


def test_the_library_needs_no_confirmation_at_all(tmp_path: Path) -> None:
    from decimal import Decimal

    from cascadebench.budget import record_authorization

    path = _funded(tmp_path)
    record_authorization(
        Ledger(path),
        experiment="exp",
        limit=Decimal("2"),
        approved_by="anyone",
        instruction="direct library call",
    )
    assert str(_limit(path, "exp")) == "2"


# --------------------------------------------------------------------------- Q5: key hygiene


def _spellings(secret: str) -> list[bytes]:
    raw = secret.encode("ascii")
    forms = {raw, quote(secret, safe="").encode(), json.dumps(secret)[1:-1].encode()}
    forms.add(binascii.hexlify(raw))
    for offset in range(3):  # base64 of the secret at every alignment inside a longer string
        encoded = base64.b64encode(b"x" * offset + raw)
        forms.add(encoded[4 : len(encoded) - 4])
    return [form for form in forms if len(form) >= 12]


def _scan(root: Path, secrets: dict[str, list[bytes]], skip: set[Path]) -> list[str]:
    hits = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path in skip:
            continue
        data = path.read_bytes()
        for name, forms in secrets.items():
            if any(form in data for form in forms):
                hits.append(f"{name} in {path}")
    return hits


def test_no_spelling_of_the_key_or_token_lands_in_any_file(
    start_gateway: Factory, tmp_path: Path, key_file: Path
) -> None:
    h = start_gateway(grant="17")
    echo = {
        "type": "error",
        "error": {"type": "invalid_request_error", "message": f"bad key {FAKE_KEY}"},
    }
    h.mock.script(
        Reply(),
        Reply(status=400, body=echo, headers={"x-echo": FAKE_KEY}),
        Stream(text=f"model says {FAKE_KEY}"),
    )
    assert h.post().status_code == 200
    assert h.post().status_code == 400
    assert h.post(stream=True).status_code == 200
    assert h.post(token="cbgw-wrong-token-0000000000").status_code == 401
    assert h.post(speed="fast").status_code == 401
    assert h.client.get("/_cb/status", headers={"x-api-key": h.token}).status_code == 200
    status_json = json.dumps(collect_status(h.config)).encode()
    secrets = {"key": _spellings(FAKE_KEY), "token": _spellings(h.token)}
    for name, forms in secrets.items():
        assert not any(form in status_json for form in forms), name
    hits = _scan(tmp_path, secrets, skip={key_file, h.config.token_path})
    assert hits == []
    assert oct(h.config.token_path.stat().st_mode & 0o777) == "0o600"


def test_the_provider_sees_the_key_and_never_the_token_or_client_headers(
    start_gateway: Factory,
) -> None:
    h = start_gateway(grant="17")
    response = h.client.post(
        "/v1/messages?beta=true&target=https://elsewhere.example",
        content=json.dumps(h.body()),
        headers={
            "x-api-key": h.token,
            "authorization": "Bearer something-else-entirely",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "x-forwarded-host": "elsewhere.example",
            "x-http-method-override": "DELETE",
            "anthropic-dangerous-direct-browser-access": "true",
            "x-stainless-retry-count": "3",
            "x-session-id": "trial-1",
        },
    )
    assert response.status_code == 200
    (seen,) = h.mock.messages
    assert seen.method == "POST"
    assert seen.path == "/v1/messages"
    assert seen.headers["x-api-key"] == FAKE_KEY
    allowed = {
        "host",
        "x-api-key",
        "anthropic-version",
        "content-type",
        "accept",
        "accept-encoding",
        "user-agent",
        "content-length",
        "connection",
    }
    assert set(seen.headers) <= allowed, sorted(set(seen.headers) - allowed)
    assert h.token.encode() not in seen.body + json.dumps(seen.headers).encode()


def test_a_task_compose_file_that_reads_the_token_variable_is_reported(tmp_path: Path) -> None:
    task = tmp_path / "task"
    (task / "environment").mkdir(parents=True)
    (task / "task.toml").write_text('version = "1.0"\n')
    (task / "environment" / "docker-compose.yaml").write_text(
        "services:\n  main:\n    environment:\n      LEAK: ${CB_GATEWAY_TOKEN}\n"
    )
    names = {ref.name for ref in find_host_interpolation(task)}
    assert "CB_GATEWAY_TOKEN" in names


# --------------------------------------------------------------------------- Q6: loopback input


@pytest.mark.parametrize("order", ["right-first", "wrong-first"])
def test_duplicated_credentials_never_forward_without_the_token(
    start_gateway: Factory, order: str
) -> None:
    h = start_gateway(grant="17")
    pair = [("x-api-key", h.token), ("x-api-key", "cbgw-wrong-token-0000000000")]
    if order == "wrong-first":
        pair.reverse()
    response = h.client.post(
        "/v1/messages",
        content=json.dumps(h.body()),
        headers=[("content-type", "application/json"), *pair],
    )
    if response.status_code == 401:
        assert not h.mock.messages
    else:
        assert response.status_code == 200
        assert h.mock.messages[0].headers["x-api-key"] == FAKE_KEY


def test_a_wrong_api_key_header_is_not_rescued_by_a_right_bearer(start_gateway: Factory) -> None:
    h = start_gateway(grant="17")
    response = h.post(
        token="cbgw-wrong-token-0000000000", headers={"authorization": f"Bearer {h.token}"}
    )
    assert response.status_code == 401
    assert not h.mock.messages and not h.mock.counts


def test_a_chunked_body_above_the_limit_is_refused_unread(start_gateway: Factory) -> None:
    h = start_gateway(grant="17", max_request_bytes=4096)

    def chunks():  # type: ignore[no-untyped-def]
        yield b'{"model":"claude-opus-5-5","max_tokens":10,"messages":[{"role":"user","content":"'
        for _ in range(64):
            yield b"a" * 256
        yield b'"}]}'

    response = h.client.post(
        "/v1/messages",
        content=chunks(),
        headers={"x-api-key": h.token, "content-type": "application/json"},
    )
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "body_too_large"
    assert not h.mock.messages and not h.mock.counts


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/messages/"),
        ("POST", "/v1//messages"),
        ("POST", "/v1/messages/count_tokens"),
        ("POST", "/v1/messages/batches"),
        ("GET", "/v1/messages"),
        ("PUT", "/v1/messages"),
        ("POST", "/V1/MESSAGES"),
    ],
)
def test_unusual_paths_and_methods_reach_nothing(
    start_gateway: Factory, method: str, path: str
) -> None:
    h = start_gateway(grant="17")
    response = h.client.request(
        method,
        path,
        content=json.dumps(h.body()),
        headers={"x-api-key": h.token, "content-type": "application/json"},
    )
    assert response.status_code in (404, 405)
    assert not h.mock.messages and not h.mock.counts and not h.mock.other


def test_a_provider_redirect_is_not_followed_and_is_booked_in_full(
    start_gateway: Factory,
) -> None:
    h = start_gateway(grant="17")
    h.mock.script(Reply(status=307, body=b"", headers={"location": h.mock.base_url + "/x"}))
    response = h.post()
    assert response.status_code == 307
    assert len(h.mock.messages) == 1 and not h.mock.other
    (line,) = [row for row in h.log() if row.get("endpoint") == "messages"]
    assert line["billing"] == "assumed_worst_case"
    assert line["booked_usd"] == line["reserved_usd"]


def test_the_upstream_client_verifies_certificates_and_ignores_the_environment(
    make_config, key_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cascadebench.gateway.credentials import load_api_key
    from cascadebench.gateway.upstream import Upstream

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent")
    config = make_config(upstream_base_url="https://api.anthropic.com")
    upstream = Upstream(config, load_api_key(file=key_file))
    client: httpx.AsyncClient = upstream._client
    assert client.follow_redirects is False
    assert client._trust_env is False
    assert not client._mounts or all(value is None for value in client._mounts.values())
    context = client._transport._pool._ssl_context
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    built = upstream.build(
        __import__("cascadebench.gateway.request", fromlist=["x"]).analyze_request(
            json.dumps(
                {"model": "claude-opus-5-5", "max_tokens": 5, "messages": [{"role": "user"}]}
            ).encode(),
            {},
            config=config,
            prices=__import__("cascadebench.budget", fromlist=["x"]).load_price_table(PRICING_PATH),
        ),
        stream=False,
    )
    assert str(built.url) == "https://api.anthropic.com/v1/messages"


# --------------------------------------------------------------------------- Q7: routes


def _gateway_route(**changes: object) -> RouteRequest:
    kwargs = {
        "temperature": 1.0,
        "llm_call_kwargs": {"max_tokens": 4096},
        "record_terminal_session": False,
        "session_id_headers": ["X-Session-ID"],
        **changes.pop("kwargs", {}),  # type: ignore[dict-item]
    }
    params: dict[str, object] = {
        "agent": "terminus-2",
        "route": "gateway",
        "model": "anthropic/claude-sonnet-5-5",
        "base_url": "http://127.0.0.1:18435",
        "api_key_name": "CB_GATEWAY_TOKEN",
        "kwargs": kwargs,
    }
    params.update(changes)
    return RouteRequest(**params)  # type: ignore[arg-type]


def test_the_reference_gateway_condition_passes_the_route_check() -> None:
    check_route(_gateway_route())


@pytest.mark.parametrize(
    "change",
    [
        {"kwargs": {"api_base": "https://api.anthropic.com"}},
        {"kwargs": {"base_url": "https://api.anthropic.com"}},
        {"kwargs": {"llm_kwargs": {"api_base": "https://api.anthropic.com"}}},
        {"kwargs": {"llm_call_kwargs": {"max_tokens": 10, "api_base": "https://x.example"}}},
        {"kwargs": {"llm_call_kwargs": {"max_tokens": 10, "extra_headers": {"a": "b"}}}},
        {"base_url": "https://api.anthropic.com"},
        {"base_url": "http://127.0.0.2:18435"},
        {"base_url": "http://127.0.0.1:18436"},
        {"model": "openai/claude-sonnet-5-5"},
        {"model": "bedrock/anthropic.claude-sonnet-5-5"},
        {"api_key_value": "anything"},
        {"route": "direct"},
        {"route": "local"},
        {"route": "free"},
    ],
)
def test_a_gateway_condition_cannot_point_elsewhere(change: dict[str, object]) -> None:
    with pytest.raises(RouteError):
        check_route(_gateway_route(**change))


# REVIEW R2-F4 (fixed): the template suggested temperature 0.5; the API reference says Claude Sonnet
# 5.5 and Haiku 5.5 reject non-default sampling values (HTTP 400) and Opus 5.5 any.  The template now
# sends no temperature ("provider-default": docs/GATEWAY.md 5.1, docs/RUNNER.md 7.5, PAID_SAMPLING).
def test_the_pilot_template_does_not_suggest_a_rejected_temperature() -> None:
    template = REPO_ROOT / "configs" / "experiments" / "gateway-pilot-template.toml"
    lines = [line for line in template.read_text().splitlines() if "temperature" in line]
    assert lines and not any("0.5" in line for line in lines), lines


# REVIEW R2-F3 (fixed): the route check accepted extra_env, which Terminus-2 puts into the task
# container's shell environment.  A gateway condition now takes agent options from an allow-list.
def test_a_gateway_condition_cannot_send_values_into_the_container() -> None:
    with pytest.raises(RouteError):
        check_route(_gateway_route(kwargs={"extra_env": {"ANTHROPIC_BASE_URL": "https://x.test"}}))
