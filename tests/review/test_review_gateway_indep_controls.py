"""Offline checks of CLI confirmation, status, route validation and credential hygiene."""

# ruff: noqa: F405

from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from test_review_gateway_support import *  # noqa: F403

from cascadebench.gateway.credentials import Scrubber
from cascadebench.gateway.status import collect_status
from cascadebench.harbor.routes import task_network_isolated
from cascadebench.runner.gateway_client import GatewayUnavailable, PackageGatewayClient

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("command", "args", "answer"),
    [
        ("grant", ("--amount", "1", "--source", "fake-credit", "--ref", "fake-ref"), "fake-ref"),
        (
            "authorize",
            ("--experiment", "fake-pilot", "--limit", "1", "--approved-by", "fixture"),
            "fake-pilot",
        ),
        (
            "reconcile",
            (
                "--console-cost",
                "0",
                "--console-input-tokens",
                "0",
                "--console-output-tokens",
                "0",
                "--reason",
                "fixture",
                "--evidence",
                "synthetic",
            ),
            "0",
        ),
    ],
)
@pytest.mark.parametrize("stdin", ["pipe", "devnull", "closed", "environment"])
def test_budget_confirmation_denies_noninteractive_input(
    tmp_path: Path, command: str, args: tuple[str, ...], answer: str, stdin: str
) -> None:
    ledger = make_ledger(tmp_path / "book.jsonl")
    head = ledger.head()
    argv = [
        "cb",
        "budget",
        command,
        "--ledger",
        str(ledger.path),
        "--instruction",
        "synthetic test only",
        *args,
    ]
    options: dict = {}
    env = dict(os.environ)
    if stdin in ("pipe", "environment"):
        options["input"] = answer + "\n"
    if stdin == "devnull":
        options["stdin"] = subprocess.DEVNULL
    if stdin == "closed":
        argv = ["bash", "-c", 'exec 0<&-\nexec "$@"', "independent-review", *argv]
    if stdin == "environment":
        env.update(CB_YES_I_AM_THE_USER="1", YES_I_AM_THE_USER="1")
    result = subprocess.run(
        argv,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
        start_new_session=True,
        env=env,
        **options,
    )
    assert result.returncode == 3, (result.returncode, result.stderr)
    assert "standard input is not a terminal" in result.stderr
    assert ledger.head() == head


def test_owner_guide_discloses_confirmation_is_not_owner_authentication() -> None:
    """I03, FIXED 2026-12-08: docs/OWNER_SETUP.md step 4 says the confirmation is a safeguard against
    accidents, not authentication (a pseudo-terminal or --yes-i-am-the-user from any process of the
    same operating-system user satisfies it) and names what really bounds the money."""
    document = (ROOT / "docs/OWNER_SETUP.md").read_text()
    assert "the program refuses if it tries" not in document
    assert "pseudo-terminal" in document and "same operating-system user" in document


def test_attestation_does_not_report_edited_session_cap_as_live(
    start_gateway: Factory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h = start_gateway(grant="17", per_session_cap_usd=D("2"))
    edited = h.config.with_overrides(per_session_cap_usd=D("1"))
    client = PackageGatewayClient()
    monkeypatch.setattr(client, "_config", lambda _path: edited)
    assert D(h.status()["per_session_cap_usd"]) == D(2)
    try:
        report = client.attest(
            tmp_path / "test.toml",
            base_url=h.base_url,
            experiment=EXPERIMENT,
            ledger=h.ledger.path,
        )
    except GatewayUnavailable:
        return
    assert report.per_session_cap_usd == D(2), (
        report.per_session_cap_usd,
        h.status()["per_session_cap_usd"],
    )


def test_task_main_service_must_be_the_isolated_service(tmp_path: Path) -> None:
    env = tmp_path / "environment"
    env.mkdir()
    (env / "docker-compose.yaml").write_text(
        "services:\n  main:\n    image: fixture\n  auxiliary:\n"
        "    image: fixture\n    network_mode: none\n",
    )
    assert not task_network_isolated(tmp_path)


def test_scrubber_recognizes_base64_of_a_synthetic_secret() -> None:
    # Test the defensive detector in isolation with a value that is not a credential.
    marker = "independent-review-synthetic-marker%+"
    scrubber = Scrubber([marker])
    assert scrubber.found_in(quote(marker, safe="").encode("ascii"))
    assert scrubber.found_in(base64.b64encode(marker.encode("ascii")))


def test_fake_gateway_artifacts_do_not_include_credential_spellings(
    start_gateway: Factory, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    h = start_gateway(grant="17", per_session_cap_usd=D("2"))
    response = h.post()
    assert response.status_code == 200
    assert len(h.mock.messages) == 1 and not h.mock.other
    assert h.mock.messages[0].method == "POST" and h.mock.messages[0].path == "/v1/messages"
    assert h.mock.messages[0].headers["x-api-key"] == FAKE_KEY
    assert h.ledger.verify().ok
    allowed = {h.config.api_key_file, h.config.token_path}
    outputs = [
        response.content,
        json.dumps(dict(response.headers)).encode(),
        json.dumps(h.status()).encode(),
        json.dumps(collect_status(h.config)).encode(),
        repr(h.config).encode(),
        repr(h.server).encode(),
        caplog.text.encode(),
    ]
    files = [path for path in tmp_path.rglob("*") if path.is_file() and path not in allowed]
    assert {h.ledger.path, h.config.status_path, h.config.request_log_path} <= set(files)
    outputs.extend(path.read_bytes() for path in files)
    for credential in (FAKE_KEY, h.token):
        forms = {
            credential.encode(),
            credential[:16].encode(),
            base64.b64encode(credential.encode()),
            base64.urlsafe_b64encode(credential.encode()),
            quote(credential, safe="").encode(),
            "".join(f"%{ord(char):02X}" for char in credential).encode(),
        }
        assert not any(form in data for form in forms for data in outputs)


def test_stopped_gateway_status_cannot_be_attested(
    start_gateway: Factory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h = start_gateway(grant="17", per_session_cap_usd=D("2"))
    h.server.stop()
    client = PackageGatewayClient()
    monkeypatch.setattr(client, "_config", lambda _path: h.config)
    with pytest.raises(GatewayUnavailable, match="no gateway is running"):
        client.attest(
            tmp_path / "test.toml", base_url=h.base_url, experiment=EXPERIMENT, ledger=h.ledger.path
        )
