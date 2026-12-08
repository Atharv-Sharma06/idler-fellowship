"""Review of the gateway, areas 1 and 2: spend beyond the ceiling, and unmodelled cost drivers.

Each test states the property that must hold and fails when the gateway breaks it.  The tests
that document a defect carry the finding id (``G1`` ...) of ``docs/reviews/gateway_review.md``.
Nothing here reaches a real provider.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import json
import threading
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from test_review_gateway_support import *

from cascadebench.budget import Ledger, record_authorization
from cascadebench.gateway import ConfigError, GatewayConfig, GatewayServer, StartupError
from cascadebench.gateway.bounds import worst_case_cost

# ------------------------------------------------------------ G1: single instance per ledger


def test_g1_a_second_gateway_for_the_same_experiment_is_refused_whatever_its_state_dir(
    start_gateway: Factory, tmp_path: Path, make_config
) -> None:  # type: ignore[no-untyped-def]
    """The single-instance lock must belong to the (ledger, experiment), not to a directory.

    Two gateways on one experiment each believe every open ``gw/`` reservation of another
    session is dead: the second one books the first one's in-flight requests as spent, and the
    first one then books them a second time when its answers arrive.
    """
    first = start_gateway()
    other = make_config(ledger=first.config.ledger, state_dir=tmp_path / "somewhere-else")
    second = GatewayServer(other, ledger=Ledger(other.ledger))
    try:
        with pytest.raises(StartupError, match="already"):
            second.prepare()
    finally:
        second.stop()
        second.app.close_unstarted()


def test_g1_the_lock_follows_the_ledger_through_a_symlink(
    start_gateway: Factory, tmp_path: Path, make_config
) -> None:  # type: ignore[no-untyped-def]
    first = start_gateway()
    link = tmp_path / "ledger-link"
    link.symlink_to(first.config.ledger.parent, target_is_directory=True)
    other = make_config(
        ledger=link / first.config.ledger.name,
        state_dir=None,
    )
    second = GatewayServer(other, ledger=Ledger(other.ledger))
    try:
        with pytest.raises(StartupError, match="already"):
            second.prepare()
    finally:
        second.stop()
        second.app.close_unstarted()


def test_g1_a_live_gateways_reservation_is_not_booked_by_a_second_start(
    start_gateway: Factory, tmp_path: Path, make_config
) -> None:  # type: ignore[no-untyped-def]
    """Demonstrates the consequence: with a request in flight, a second start must not touch it."""
    first = start_gateway()
    first.mock.script(Hang(seconds=8.0))  # outlives the second start (it waits 2 s for the lock)
    done = threading.Event()

    def call() -> None:
        first.post()
        done.set()

    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    deadline = 200
    while first.reserved() == 0 and deadline:
        threading.Event().wait(0.05)
        deadline -= 1
    assert first.reserved() > 0
    other = make_config(ledger=first.config.ledger, state_dir=tmp_path / "elsewhere")
    second = GatewayServer(other, ledger=Ledger(other.ledger))
    try:
        second.prepare()
    except StartupError:
        pass
    finally:
        second.stop()
        second.app.close_unstarted()
    # Nothing may have been booked as spent behind the live gateway's back.
    assert first.spent() == 0
    worker.join(timeout=30)


# --------------------------------------------------------------- two experiments on one ledger


def test_two_gateways_for_two_experiments_cannot_pass_the_ceiling_together(
    tmp_path: Path, mock: MockUpstream, key_file: Path, make_config
) -> None:  # type: ignore[no-untyped-def]
    """The ceiling is aggregate: it counts every experiment of the ledger."""
    path = tmp_path / "ledger" / "ledger.jsonl"
    ledger = make_ledger(path, limit="17")
    record_authorization(
        ledger,
        experiment="pilot-b",
        limit=D("17"),
        approved_by="test suite",
        instruction="review test on a temporary ledger",
    )
    cfg_a = make_config(
        ledger=path, state_dir=tmp_path / "run-a", ceiling_usd=D("2"), per_request_cap_usd=D("1")
    )
    cfg_b = make_config(
        ledger=path,
        experiment="pilot-b",
        state_dir=tmp_path / "run-b",
        ceiling_usd=D("2"),
        per_request_cap_usd=D("1"),
    )
    servers = [
        GatewayServer(cfg, ledger=Ledger(path, lock_timeout_s=60), session=sid).start()
        for cfg, sid in ((cfg_a, "aaaaaaaa"), (cfg_b, "bbbbbbbb"))
    ]
    clients = [httpx.Client(base_url=s.base_url, timeout=60, trust_env=False) for s in servers]
    mock.default_reply = Reply(usage=usage(100, 4000))  # about 0.08 USD per answer
    try:
        body = json.dumps(
            {
                "model": "claude-opus-5-5",
                "max_tokens": 4000,
                "messages": [{"role": "user", "content": "x"}],
            }
        )
        statuses: list[int] = []
        lock = threading.Lock()

        def hammer(index: int) -> None:
            for _ in range(15):
                r = clients[index].post(
                    "/v1/messages",
                    content=body,
                    headers={"x-api-key": servers[index].token, "content-type": "application/json"},
                )
                with lock:
                    statuses.append(r.status_code)

        threads = [threading.Thread(target=hammer, args=(i % 2,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        total = Ledger(path).balance()
        assert total.spent + total.reserved <= D("2")
        assert total.reserved == 0
        assert 200 in statuses and 401 in statuses
    finally:
        for client in clients:
            client.close()
        for server in servers:
            server.stop()


# ------------------------------------------------- G2: usage fields the code does not read


def test_g2_an_unknown_usage_field_is_not_silently_ignored(gateway: Harness) -> None:
    """A billable usage category the price table does not know must never be read as zero."""
    gateway.mock.script(
        Reply(usage=usage(100, 50, search_result_tokens=250_000, compaction_tokens=9_000))
    )
    response = gateway.post()
    assert response.status_code == 200
    (line,) = gateway.log()
    assert line["outcome"] == "anomaly", "unknown usage fields were ignored: " + json.dumps(line)
    assert gateway.status()["halted"]
    # booked at least the whole reservation, not the 0.0014 USD of the two known fields
    assert gateway.spent() >= D(line["reserved_usd"])


def test_known_informational_usage_fields_do_not_trip_the_gateway(gateway: Harness) -> None:
    """The documented usage fields (docs/research/api_costs.md 3.4) are not anomalies."""
    gateway.mock.script(
        Reply(
            usage=usage(
                100,
                50,
                output_tokens_details={"thinking_tokens": 20},
                server_tool_use={"web_search_requests": 0, "web_fetch_requests": 0},
                inference_geo="global",
                speed="standard",
            )
        )
    )
    assert gateway.post().status_code == 200
    (line,) = gateway.log()
    assert line["outcome"] == "ok"
    assert gateway.status()["halted"] is None


# ----------------------------------- G3: request fields the byte bound and the count cannot see


def test_g3_structured_output_schema_is_part_of_the_input_bound(gateway: Harness) -> None:
    """``output_config.format`` adds prompt tokens that the count endpoint is never asked about.

    The gateway sends the provider only model, messages, system, tools, tool_choice and thinking
    to ``count_tokens``.  A large JSON schema in ``output_config.format`` is therefore invisible
    to the count, and the reservation would be priced on a prompt that omits it.
    """
    schema = {
        "type": "object",
        "properties": {
            f"field_{i}": {"type": "string", "description": "x" * 60} for i in range(600)
        },
    }
    schema_bytes = len(json.dumps(schema))
    assert schema_bytes > 30_000
    gateway.mock.count_value = lambda body: 20  # what the provider says about the visible part
    body = gateway.body(output_config={"format": {"type": "json_schema", "schema": schema}})
    response = gateway.post(body)
    if response.status_code != 200:
        # refusing such a request is an acceptable (more conservative) answer
        assert gateway.mock.total_requests == 0
        return
    (line,) = gateway.log()
    assert line["input_bound_tokens"] >= schema_bytes, (
        f"the reservation was priced on {line['input_bound_tokens']} prompt tokens although the "
        f"request carries {schema_bytes} bytes of schema"
    )


@pytest.mark.parametrize(
    "block",
    [
        {"type": "document", "source": {"type": "url", "url": "https://example.invalid/a.pdf"}},
        {"type": "image", "source": {"type": "url", "url": "https://example.invalid/a.png"}},
        {"type": "image", "source": {"type": "file", "file_id": "file_011CNha8iCJcU1wXNR6q4V8w"}},
        {
            "type": "document",
            "source": {"type": "file", "file_id": "file_011CNha8iCJcU1wXNR6q4V8w"},
        },
        {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0xLjQK"},
        },
        {"type": "container_upload", "file_id": "file_011CNha8iCJcU1wXNR6q4V8w"},
        {
            "type": "search_result",
            "source": "x",
            "title": "t",
            "content": [{"type": "text", "text": "a"}],
        },
    ],
    ids=[
        "url-pdf",
        "url-image",
        "file-image",
        "file-pdf",
        "base64-pdf",
        "container-upload",
        "search",
    ],
)
def test_g3_content_whose_tokens_are_not_bounded_by_the_request_bytes_is_refused(
    gateway: Harness, block: dict
) -> None:
    """A URL or a stored file is fetched by the provider: its tokens are not in the body bytes.

    A PDF costs tokens per page, and a page can be a few bytes.  The byte bound ("a token stands
    for at least one byte of the body") is only an argument for text; anything else is refused.
    """
    gateway.mock.count_value = None  # counting unavailable: the byte bound alone decides
    body = gateway.body(messages=[{"role": "user", "content": [block]}])
    response = gateway.post(body)
    assert response.status_code == 401, response.text
    assert response.headers["x-cascadebench-refusal"] == "unsupported_option"
    assert gateway.mock.total_requests == 0


def test_text_tool_and_thinking_blocks_are_still_accepted(gateway: Harness) -> None:
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "run it"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "hmm", "signature": "abc"},
                {"type": "tool_use", "id": "toolu_1", "name": "t", "input": {"a": 1}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": [{"type": "text", "text": "done"}],
                }
            ],
        },
    ]
    assert gateway.post(gateway.body(messages=messages)).status_code == 200


# ---------------------------------------------------------------- model names and the table


@pytest.mark.parametrize(
    "name",
    [
        "Claude-Opus-5-5",
        "claude-opus-5-5 ",
        "claude-opus-5-5-20261101",
        "claude-opus-5-5​",
        "anthropic/claude-opus-5-5/../x",
        "claude-opus-5",  # a real, dearer model that is simply not on the allow-list
        "claude-mythos-5-2",
    ],
)
def test_model_names_that_are_not_exactly_priced_and_allowed_are_refused(
    gateway: Harness, name: str
) -> None:
    response = gateway.post(gateway.body(model=name))
    assert response.status_code == 401
    assert gateway.mock.total_requests == 0
    assert gateway.spent() == 0 and gateway.reserved() == 0


def test_an_alias_is_forwarded_under_its_canonical_id(gateway: Harness) -> None:
    assert gateway.post(gateway.body(model="anthropic/claude-opus-5-5")).status_code == 200
    forwarded = gateway.mock.messages[0].json()
    assert forwarded["model"] == "claude-opus-5-5"
    # the count call is made for the same model as the billed call
    assert gateway.mock.counts[0].json()["model"] == "claude-opus-5-5"


def test_the_forwarded_body_has_no_field_the_gateway_did_not_validate(gateway: Harness) -> None:
    body = gateway.body(
        temperature=0.5,
        metadata={"user_id": "u"},
        stop_sequences=["x"],
        thinking={"type": "enabled", "budget_tokens": 2048},
    )
    assert gateway.post(body).status_code == 200
    forwarded = gateway.mock.messages[0].json()
    assert set(forwarded) <= {
        "model",
        "messages",
        "max_tokens",
        "system",
        "stream",
        "temperature",
        "top_p",
        "top_k",
        "stop_sequences",
        "metadata",
        "thinking",
        "output_config",
        "tools",
        "tool_choice",
        "cache_control",
    }
    sent_headers = {k.lower() for k in gateway.mock.messages[0].headers}
    assert "authorization" not in sent_headers
    assert gateway.mock.messages[0].headers["x-api-key"] == FAKE_KEY


# ---------------------------------------------------------------- amounts at the extremes


def test_the_worst_case_never_prices_a_request_at_zero(price_table) -> None:  # type: ignore[no-untyped-def]
    for model in ("claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"):
        assert worst_case_cost(price_table, model, input_tokens=0, max_tokens=1) > 0


def test_a_zero_token_answer_is_settled_not_stuck(gateway: Harness) -> None:
    """An answer whose usage is all zeros must neither halt the gateway nor leave a reservation."""
    gateway.mock.script(Reply(usage=usage(0, 0)))
    assert gateway.post().status_code == 200
    assert gateway.reserved() == 0
    assert gateway.status()["halted"] is None


def test_a_huge_but_valid_max_tokens_is_refused_before_anything_is_priced(
    gateway: Harness,
) -> None:
    for value in (10**30, 2**63, 10**6, 16385, 0, -1, True, 1.0, "1000", None):
        response = gateway.post(gateway.body(max_tokens=value))
        assert response.status_code == 401, value
    assert gateway.mock.total_requests == 0


def test_the_ceiling_is_a_gateway_setting_but_the_authorization_is_the_ledgers(
    start_gateway: Factory,
) -> None:
    """A mistyped ceiling (200 instead of 17) is still bounded by the experiment's authorization."""
    h = start_gateway(ceiling_usd=D("200"), per_request_cap_usd=D("3"), max_output_tokens=16_384)
    h.mock.default_reply = Reply(usage=usage(100, 16_000))  # 0.32 USD per answer
    refused = 0
    for _ in range(70):
        r = h.post(max_tokens=16_384)
        refused += r.status_code == 401
    state = h.ledger.state()
    assert state.experiment("pilot").spent + state.experiment("pilot").reserved <= D("17")
    assert refused > 0


def test_the_ceiling_is_an_exact_positive_amount_or_a_configuration_error(
    tmp_path: Path,
) -> None:
    """A float, zero, a negative number, an exponent or a stray space can never become a ceiling."""

    def toml(ceiling: str) -> str:
        return (
            "[gateway]\nexperiment = 'p'\nledger = 'l.jsonl'\nper_request_cap_usd = '1'\n"
            "models = ['claude-opus-5-5']\napi_key_env = 'K'\n" + f"ceiling_usd = {ceiling}\n"
        )

    for bad in ("0", "-1", "'0'", "'-0.01'", "'1e1'", "'17 '", "'abc'", "true"):
        with pytest.raises(ConfigError):
            GatewayConfig.from_toml(toml(bad), base_dir=tmp_path)
    # a bare TOML number is read as an exact Decimal, never as a float
    exact = GatewayConfig.from_toml(toml("17.5"), base_dir=tmp_path)
    assert exact.ceiling_usd == D("17.5") and isinstance(exact.ceiling_usd, Decimal)
    with pytest.raises(ConfigError):  # the per-request cap may not exceed the ceiling
        GatewayConfig.from_toml(toml("0.5"), base_dir=tmp_path)
