"""The real key never leaves the gateway's upstream request, and the client token never leaves its file.

After a run that includes every kind of outcome (and a hostile provider that echoes the key back
in an error, in a message and in a stream), every byte the gateway produced is searched: the
responses the client received, the request log, the ledger with its anchor and lock, the run
directory.  The key must appear in no file but its own key file, and the token in no file but its
own token file.
"""

from __future__ import annotations

import copy
import json
import pickle
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from gwsupport import Harness
from mock_upstream import FAKE_KEY, Hang, Reply, Reset, Stream

from cascadebench.gateway import ConfigError, GatewayConfig, Scrubber, Secret, load_api_key
from cascadebench.gateway.credentials import generate_token, read_token_file, write_token_file

Factory = Callable[..., Harness]


def pieces(secret: str) -> list[str]:
    """The whole secret and fragments of it that a careless log line might contain."""
    return [secret, secret[-8:], secret[-12:], secret[-20:], secret[:20]]


def files_under(*roots: Path) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        found.extend(path for path in root.rglob("*") if path.is_file())
    return found


def test_the_key_and_the_token_never_appear_anywhere_they_should_not(
    start_gateway: Factory, tmp_path: Path, key_file: Path
) -> None:
    h = start_gateway(request_timeout_s=1.0)
    seen_by_client: list[str] = []

    def keep(response: httpx.Response) -> httpx.Response:
        seen_by_client.append(response.text + json.dumps(dict(response.headers)))
        return response

    mock = h.mock
    echo = f"the provider echoes your key {FAKE_KEY} back"
    error_body = {"type": "error", "error": {"type": "invalid_request_error", "message": echo}}

    keep(h.post())  # success
    keep(h.post(token="not-the-token"))  # bad token
    keep(h.post(h.body(model="gpt-4o")))  # validation refusal
    keep(h.post(h.body(max_tokens=None)))
    mock.script(Reply(status=400, body=error_body, headers={"x-echo": FAKE_KEY}))
    keep(h.post())  # hostile error body and header
    mock.script(Reply(text=echo))
    keep(h.post())  # hostile model output
    mock.script(Reset())
    keep(h.post())
    mock.script(Hang(seconds=5))
    keep(h.post())  # timeout
    mock.script(Stream(text=echo))
    with h.client.stream(
        "POST",
        "/v1/messages",
        content=json.dumps(h.body(stream=True)),
        headers={"x-api-key": h.token, "content-type": "application/json"},
    ) as stream:
        seen_by_client.append("".join(stream.iter_text()))
    keep(h.client.get("/_cb/status", headers={"x-api-key": h.token}))

    for text in seen_by_client:
        for fragment in pieces(FAKE_KEY):
            assert fragment not in text
    assert any("[REDACTED]" in text for text in seen_by_client)  # the echoes were scrubbed

    # Every file the gateway and the ledger wrote.
    allowed_for_key = {key_file}
    allowed_for_token = {h.config.token_path}
    scanned = 0
    for path in files_under(tmp_path):
        data = path.read_bytes()
        scanned += 1
        for fragment in pieces(FAKE_KEY):
            if path not in allowed_for_key:
                assert fragment.encode() not in data, f"the key is in {path}"
        for fragment in pieces(h.token):
            if path not in allowed_for_token:
                assert fragment.encode() not in data, f"the token is in {path}"
    assert scanned >= 6  # ledger, anchor, lock, log, token, status, key
    assert h.config.token_path.read_text("ascii").strip() == h.token

    # The provider saw the real key and never the client's token.
    assert mock.messages and all(r.headers["x-api-key"] == FAKE_KEY for r in mock.messages)
    for recorded in (*mock.messages, *mock.counts):
        assert h.token not in json.dumps(recorded.headers) + recorded.body.decode()


def test_objects_and_errors_never_show_the_key(start_gateway: Factory, key_file: Path) -> None:
    h = start_gateway()
    config: GatewayConfig = h.config
    renderings = [
        repr(h.server),
        str(h.server),
        repr(h.server.app.scrubber),
        repr(config),
        str(config.public_summary()),
        repr(h.server.app._upstream),
        repr(Secret(FAKE_KEY)),
        f"{Secret(FAKE_KEY)}",
        f"{Secret(FAKE_KEY)!s} {Secret(FAKE_KEY)!r}",
    ]
    for text in renderings:
        for fragment in pieces(FAKE_KEY):
            assert fragment not in text
        assert h.token not in text


def test_a_secret_cannot_be_pickled_copied_hashed_or_compared_to_text() -> None:
    secret = Secret(FAKE_KEY)
    with pytest.raises(TypeError):
        pickle.dumps(secret)
    with pytest.raises(TypeError):
        copy.deepcopy(secret)
    with pytest.raises(TypeError):
        hash(secret)
    assert (secret == FAKE_KEY) is False  # comparison with text is not defined
    assert secret == Secret(FAKE_KEY) and secret != Secret(FAKE_KEY + "x")
    with pytest.raises(AttributeError):
        secret._value = "other"  # type: ignore[misc]
    with pytest.raises(ConfigError):
        Secret("short")
    with pytest.raises(ConfigError):
        Secret("has a space inside it")


def test_key_loading_refuses_unsafe_sources_without_echoing_them(tmp_path: Path) -> None:
    loose = tmp_path / "loose.key"
    loose.write_text(FAKE_KEY, encoding="ascii")
    loose.chmod(0o644)
    with pytest.raises(ConfigError, match="accessible to other users") as raised:
        load_api_key(file=loose)
    assert FAKE_KEY not in str(raised.value)

    loose.chmod(0o600)
    assert load_api_key(file=loose).reveal() == FAKE_KEY
    empty = tmp_path / "empty.key"
    empty.write_text("\n", encoding="ascii")
    empty.chmod(0o600)
    with pytest.raises(ConfigError):
        load_api_key(file=empty)
    binary = tmp_path / "binary.key"
    binary.write_bytes(b"\xff\xfe\x00\x01" * 10)
    binary.chmod(0o600)
    with pytest.raises(ConfigError):
        load_api_key(file=binary)
    with pytest.raises(ConfigError, match="not set"):
        load_api_key(env="CB_TEST_KEY_NOT_SET", environ={})
    assert load_api_key(env="CB_KEY", environ={"CB_KEY": f" {FAKE_KEY}\n"}).reveal() == FAKE_KEY
    with pytest.raises(ConfigError, match="exactly one"):
        load_api_key(file=loose, env="CB_KEY")
    with pytest.raises(ConfigError, match="exactly one"):
        load_api_key()
    with pytest.raises(ConfigError, match="does not exist"):
        load_api_key(file=tmp_path / "missing.key")


def test_token_files_are_private_and_checked(tmp_path: Path) -> None:
    path = tmp_path / "t" / "token"
    token = generate_token()
    assert token.startswith("cbgw-") and not token.startswith("sk-ant-oat")
    write_token_file(path, token)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert read_token_file(path) == token
    path.chmod(0o640)
    with pytest.raises(ConfigError, match="other users"):
        read_token_file(path)
    assert generate_token() != generate_token()


def test_the_scrubber_removes_every_spelling_of_a_secret() -> None:
    from urllib.parse import quote

    secret = 'ab/cd+ef=gh"ij-0123456789'
    scrubber = Scrubber([secret])
    for spelling in (secret, json.dumps(secret)[1:-1], quote(secret, safe="")):
        assert spelling not in scrubber.text(f"x {spelling} y")
        assert spelling.encode() not in scrubber.data(f"x {spelling} y".encode())
    assert scrubber.found_in(secret.encode()) and not scrubber.found_in(b"nothing here")
    assert Scrubber(["short"]).text("short") == "short"  # too short to be a credential
    assert "secret" not in repr(scrubber).lower() or secret not in repr(scrubber)
