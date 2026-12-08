"""Review of the gateway, area 4: the provider key, the per-run token, and request validation.

Properties: the key and the token appear nowhere but in their own files and (the key) in the one
upstream header; authentication has no odd accepting path; whatever bytes a client sends, the
gateway answers with a refusal or forwards a body that it validated, and never crashes.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import ast
import contextlib
import inspect
import json
import stat
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_review_gateway_support import *

from cascadebench.budget import load_price_table
from cascadebench.gateway import GatewayConfig, Refusal
from cascadebench.gateway import app as gateway_app
from cascadebench.gateway.request import ALLOWED_FIELDS, COUNT_FIELDS, analyze_request

# ----------------------------------------------------------------------------- authentication


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"x-api-key": ""},
        {"authorization": "Bearer"},
        {"authorization": "Basic Zm9vOmJhcg=="},
        {"authorization": "bearer"},
        {"x-api-key": "x"},
        {"x-api-key": "cbgw-" + "A" * 43},
        {"x-api-key": "wrong", "authorization": "Bearer RIGHT"},  # a wrong x-api-key wins
    ],
    ids=lambda h: ",".join(h) or "none",
)
def test_odd_credentials_are_never_accepted(gateway: Harness, headers: dict[str, str]) -> None:
    headers = {k: v.replace("RIGHT", gateway.token) for k, v in headers.items()}
    response = gateway.post(token=None, headers=headers)
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "bad_token"
    assert gateway.mock.total_requests == 0 and gateway.mock.counts == []


def test_the_token_is_accepted_only_as_a_whole(gateway: Harness) -> None:
    token = gateway.token
    for presented in (token[:-1], token + "x", token.upper(), token[1:], token.replace("-", "_")):
        r = gateway.client.post(
            "/v1/messages",
            content=json.dumps(gateway.body()),
            headers={"x-api-key": presented, "content-type": "application/json"},
        )
        assert r.status_code == 401, repr(presented)
    assert gateway.mock.total_requests == 0


def test_two_x_api_key_headers_cannot_smuggle_the_token_in_behind_a_wrong_one(
    gateway: Harness,
) -> None:
    request = gateway.client.build_request(
        "POST",
        "/v1/messages",
        content=json.dumps(gateway.body()),
        headers=[
            ("x-api-key", "wrong"),
            ("x-api-key", gateway.token),
            ("content-type", "application/json"),
        ],
    )
    assert gateway.client.send(request).status_code == 401
    assert gateway.mock.total_requests == 0


def test_the_token_comparison_is_constant_time_and_the_only_comparison() -> None:
    source = inspect.getsource(gateway_app.GatewayApp._authenticate)
    tree = ast.parse(source.lstrip())
    calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert "hmac.compare_digest" in calls
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and any(
            isinstance(o, (ast.Eq, ast.NotEq)) for o in node.ops
        ):
            text = ast.unparse(node)
            assert "presented" not in text and "_token" not in text, (
                f"non-constant-time compare: {text}"
            )


def test_status_and_health_expose_no_secret_and_status_needs_the_token(gateway: Harness) -> None:
    assert gateway.client.get("/_cb/status").status_code == 401
    health = gateway.client.get("/_cb/health")
    assert health.json() == {"ok": True, "halted": False}
    text = json.dumps(gateway.status()) + health.text
    assert FAKE_KEY not in text and gateway.token not in text


# ------------------------------------------------------------------------------ the files


def test_files_that_hold_or_describe_a_secret_are_private(gateway: Harness) -> None:
    gateway.post()
    config = gateway.config

    def mode(path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode)

    assert mode(config.token_path) == 0o600
    assert mode(config.request_log_path) == 0o600
    assert mode(config.run_dir) & 0o002 == 0, "the run directory is world-writable"
    for path in (config.status_path, config.lock_path, gateway.ledger.path):
        assert path.exists()
        assert mode(path) & 0o022 == 0
        assert FAKE_KEY not in path.read_text(errors="replace")
        assert gateway.token not in path.read_text(errors="replace")


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644, 0o666, 0o700 | 0o010])
def test_a_key_file_readable_by_others_is_refused(
    start_gateway: Factory, key_file: Path, mode: int
) -> None:
    key_file.chmod(mode)
    with pytest.raises(Exception, match="accessible to other users"):
        start_gateway()


def test_a_key_file_that_is_a_symlink_to_a_loose_file_is_refused(
    start_gateway: Factory, key_file: Path, tmp_path: Path
) -> None:
    loose = tmp_path / "loose.key"
    loose.write_text(FAKE_KEY + "\n")
    loose.chmod(0o644)
    link = tmp_path / "link.key"
    link.symlink_to(loose)
    with pytest.raises(Exception, match="accessible to other users"):
        start_gateway(api_key_file=link)


def test_the_key_is_not_in_the_environment_or_arguments_of_the_serving_process(
    tmp_path: Path, mock: MockUpstream, key_file: Path
) -> None:
    from test_review_gateway_crash import CONFIG, wait_for

    ledger_path = tmp_path / "ledger" / "ledger.jsonl"
    make_ledger(ledger_path)
    config_path = tmp_path / "gateway.toml"
    config_path.write_text(
        CONFIG.format(
            ledger=ledger_path, key=key_file, upstream=mock.base_url, state=tmp_path / "run"
        )
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "cascadebench.gateway", "serve", "--config", str(config_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        run = tmp_path / "run"
        wait_for(lambda: (run / "gateway.json").exists(), what="the gateway to start")
        pid = process.pid
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        environ = Path(f"/proc/{pid}/environ").read_bytes()
        assert FAKE_KEY.encode() not in cmdline and FAKE_KEY.encode() not in environ
        assert stat.S_IMODE(Path(f"/proc/{pid}/environ").stat().st_mode) & 0o077 == 0
        info = json.loads((run / "gateway.json").read_text())
        token = (run / "token").read_text().strip()
        assert token.encode() not in cmdline
        # a hostile provider echoes the key everywhere it can
        mock.default_reply = Reply(
            headers={"request-id": FAKE_KEY, "retry-after": FAKE_KEY},
            body={
                "id": "msg_x",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": f"the key is {FAKE_KEY}"}],
                "usage": usage(10, 5),
            },
        )
        with httpx.Client(timeout=30, trust_env=False) as client:
            r = client.post(
                f"http://127.0.0.1:{info['port']}/v1/messages",
                content=json.dumps(
                    {
                        "model": "claude-opus-5-5",
                        "max_tokens": 100,
                        "messages": [{"role": "user", "content": FAKE_KEY}],
                    }
                ),
                headers={"x-api-key": token, "content-type": "application/json"},
            )
            assert r.status_code == 200
            blob = r.text + json.dumps(dict(r.headers))
            assert FAKE_KEY not in blob
            assert token not in blob
    finally:
        process.terminate()
        output = process.communicate(timeout=60)[0].decode(errors="replace")
    assert FAKE_KEY not in output and token not in output
    for path in tmp_path.rglob("*"):
        if path.is_file() and path != key_file and path.name != "token":
            data = path.read_bytes()
            assert FAKE_KEY.encode() not in data, f"the key leaked into {path}"
            assert token.encode() not in data, f"the token leaked into {path}"


# ------------------------------------------------------------ request validation, fuzzed

_CONFIG = GatewayConfig(
    experiment="pilot",
    ledger=Path("/nonexistent/ledger.jsonl"),
    ceiling_usd=D("17"),
    per_request_cap_usd=D("3"),
    models=MODELS,
    api_key_env="SOME_KEY",
)
_PRICES = load_price_table(PRICING_PATH)

_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**30), max_value=10**30),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=40),
)
_json = st.recursive(
    _scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(max_size=12), children, max_size=5),
    ),
    max_leaves=25,
)
_keys = st.sampled_from([*sorted(ALLOWED_FIELDS), "speed", "service_tier", "mcp_servers", "x"])
_bodies = st.fixed_dictionaries(
    {
        "model": st.sampled_from(
            ["claude-opus-5-5", "anthropic/claude-sonnet-5-5", "claude-haiku-5-5", "nope", 7, None]
        ),
        "max_tokens": st.one_of(st.integers(-5, 20_000), st.just(None), st.text(max_size=4)),
        "messages": st.one_of(
            st.lists(
                st.fixed_dictionaries(
                    {"role": st.sampled_from(["user", "assistant", 3]), "content": _json}
                ),
                max_size=3,
            ),
            _json,
        ),
    },
    optional={key: _json for key in sorted(ALLOWED_FIELDS - {"model", "messages", "max_tokens"})},
).flatmap(
    lambda base: st.dictionaries(_keys, _json, max_size=3).map(lambda extra: {**extra, **base})
)


def _check_accepted(analyzed, raw: bytes) -> None:  # type: ignore[no-untyped-def]
    assert analyzed.model in MODELS
    assert 1 <= analyzed.max_tokens <= _CONFIG.max_output_tokens
    forwarded = json.loads(analyzed.forward_body)
    assert set(forwarded) <= ALLOWED_FIELDS - {"session_id"}
    assert forwarded["model"] == analyzed.model and forwarded["max_tokens"] == analyzed.max_tokens
    counted = json.loads(analyzed.count_body)
    assert set(counted) <= set(COUNT_FIELDS)
    assert analyzed.byte_bound_tokens == len(raw) + _CONFIG.fallback_overhead_tokens
    for refused in ("speed", "service_tier", "inference_geo", "mcp_servers", "container", "betas"):
        assert refused not in forwarded


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(body=_bodies)
def test_arbitrary_json_is_either_refused_cleanly_or_forwarded_as_validated(body: dict) -> None:
    raw = json.dumps(body).encode()
    try:
        analyzed = analyze_request(raw, {}, config=_CONFIG, prices=_PRICES)
    except Refusal as refusal:
        assert refusal.code and not refusal.halt
        assert FAKE_KEY not in str(refusal)
        return
    _check_accepted(analyzed, raw)


@settings(max_examples=300, deadline=None)
@given(raw=st.binary(max_size=300))
def test_arbitrary_bytes_never_crash_the_validator(raw: bytes) -> None:
    with contextlib.suppress(Refusal):
        analyze_request(raw, {}, config=_CONFIG, prices=_PRICES)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":' * 5000 + b"1" + b"}" * 5000,  # deep nesting
        b"[" * 100_000,
        b'{"model":"claude-opus-5-5","model":"claude-haiku-5-5","max_tokens":1,"messages":[{"role":"user","content":"x"}]}',
        b'{"model":"claude-opus-5-5","max_tokens":NaN,"messages":[{"role":"user","content":"x"}]}',
        b'{"model":"claude-opus-5-5","max_tokens":Infinity,"messages":[{"role":"user","content":"x"}]}',
        b'\xef\xbb\xbf{"model":"claude-opus-5-5"}',
        b'{"model":"claude-opus-5-5","max_tokens":100,"messages":[{"role":"user","content":"\\ud800"}]}',
        b'{"model":"claude-opus-5-5","max_tokens":1e2,"messages":[{"role":"user","content":"x"}]}',
        b'{"model":"claude-opus-5-5","max_tokens":100.0,"messages":[{"role":"user","content":"x"}]}',
    ],
    ids=[
        "deep",
        "unclosed",
        "duplicate-key",
        "nan",
        "infinity",
        "bom",
        "lone-surrogate",
        "1e2",
        "100.0",
    ],
)
def test_hostile_bodies_end_in_a_refusal_or_a_validated_body(raw: bytes) -> None:
    try:
        analyzed = analyze_request(raw, {}, config=_CONFIG, prices=_PRICES)
    except Refusal:
        return
    _check_accepted(analyzed, raw)


def test_a_lone_surrogate_does_not_crash_the_gateway(gateway: Harness) -> None:
    raw = b'{"model":"claude-opus-5-5","max_tokens":100,"messages":[{"role":"user","content":"\\ud800 x"}]}'
    response = gateway.post(raw)
    assert response.status_code in (200, 401)
    assert gateway.reserved() == 0
    if response.status_code == 200:
        json.loads(gateway.mock.messages[0].body)  # what was forwarded is valid JSON


def test_the_session_id_field_never_reaches_the_provider_and_is_validated(gateway: Harness) -> None:
    assert gateway.post(gateway.body(session_id="trial-1")).status_code == 200
    assert "session_id" not in gateway.mock.messages[0].json()
    for bad in ("x" * 200, "a b", "a\nb", 5, ["x"], "", "é"):
        assert gateway.post(gateway.body(session_id=bad)).status_code == 401, repr(bad)
    assert gateway.mock.total_requests == 1
