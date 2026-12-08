"""The per-session (per-trial) cost cap: one trial cannot use the whole ceiling.

A client session is what Harbor's ``session_id_headers`` puts in ``X-Session-ID`` (a trial).  The
cap applies to ``spent + reserved`` of the session's requests.  A request that would pass it is
refused with the final refusal ``session_cap_exceeded`` -- distinct from ``ceiling_exhausted``,
which means the whole run is out of money -- and the session is recorded as stopped by its cap.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import EXPERIMENT, Harness, TickingClock
from mock_upstream import Reply, usage

from cascadebench.budget import Ledger, group_totals
from cascadebench.gateway import ConfigError, GatewayConfig, load_config
from cascadebench.gateway.admission import BudgetController, unit_session_key
from cascadebench.gateway.status import collect_status

D = Decimal
Factory = Callable[..., Harness]

#: Worst case of ``Harness.body()`` with the mock's count of 321 tokens (test_fail_closed.py).
WORST = D("0.0296208")
#: The mock's default answer (100 in, 50 out) costs this much at Opus 5.5 prices.
ACTUAL = D("0.0014")


def trial(h: Harness, name: str, **fields: object):  # type: ignore[no-untyped-def]
    return h.post(headers={"x-session-id": name}, **fields)


def refusal_code(response) -> str | None:  # type: ignore[no-untyped-def]
    return response.headers.get("x-cascadebench-refusal")


def session_totals(h: Harness, key: str) -> tuple[Decimal, Decimal]:
    totals = group_totals(h.ledger.state(), EXPERIMENT, lambda u: unit_session_key(u) == key)
    return totals.spent, totals.reserved


# --------------------------------------------------------------------------------- the cap


def test_a_trial_is_stopped_by_its_own_cap_and_the_message_says_so(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    first = trial(h, "trial-a")
    assert first.status_code == 200
    spent_before = h.spent()
    refused = trial(h, "trial-a")  # 0.0014 spent + 0.0296 worst case > cap
    assert refused.status_code == 401
    assert refusal_code(refused) == "session_cap_exceeded"
    message = refused.json()["error"]["message"]
    assert "[session_cap_exceeded]" in message and "cascadebench-gateway refused" in message
    assert "ceiling" not in refused.json()["error"]["message"].split("The run's ceiling")[0]
    assert h.mock.total_requests == 1, "a refused request must forward nothing"
    assert h.spent() == spent_before and h.reserved() == 0
    # the log line carries the code, the trial and the numbers
    line = h.log()[-1]
    assert line["outcome"] == "refused" and line["refusal"] == "session_cap_exceeded"
    assert line["client_session"] == "trial-a" and line["session_key"] == "trial-a"
    # and the gateway did not stop: another trial goes on
    assert trial(h, "trial-b").status_code == 200
    assert h.status()["halted"] is None


def test_the_cap_is_inclusive_to_the_last_microdollar(start_gateway: Factory) -> None:
    # cap = what is spent after the first request + one more worst case, exactly
    h = start_gateway(per_session_cap_usd=WORST + ACTUAL)
    assert trial(h, "t").status_code == 200
    assert trial(h, "t").status_code == 200  # ACTUAL + WORST == cap: admitted
    spent, reserved = session_totals(h, "t")
    assert spent == 2 * ACTUAL and reserved == 0
    assert refusal_code(trial(h, "t")) == "session_cap_exceeded"  # 2 x ACTUAL + WORST > cap


def test_a_cap_one_ten_millionth_short_refuses_the_first_request(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST - D("0.0000001"))
    refused = trial(h, "t")
    assert refusal_code(refused) == "session_cap_exceeded"
    assert h.mock.total_requests == 0


def test_without_a_cap_one_trial_can_use_what_the_ceiling_allows(start_gateway: Factory) -> None:
    h = start_gateway()
    assert all(trial(h, "t").status_code == 200 for _ in range(10))
    assert h.status()["per_session_cap_usd"] is None


def test_sessions_do_not_share_a_cap(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    assert trial(h, "a").status_code == 200
    assert trial(h, "b").status_code == 200
    assert refusal_code(trial(h, "a")) == "session_cap_exceeded"
    assert refusal_code(trial(h, "b")) == "session_cap_exceeded"
    assert trial(h, "c").status_code == 200


def test_the_ids_that_terminus_2_derives_belong_to_the_same_trial(start_gateway: Factory) -> None:
    """``<id>-cont-<n>`` and ``<id>-summarization-<n>-<kind>`` are one trial, so one cap."""
    h = start_gateway(per_session_cap_usd=WORST + 2 * ACTUAL)
    assert trial(h, "0b8f2f9e-5c1d").status_code == 200
    assert trial(h, "0b8f2f9e-5c1d-cont-1").status_code == 200
    assert (
        h.post(
            h.body(session_id="0b8f2f9e-5c1d-summarization-1-summary"),
            headers={"x-session-id": "0b8f2f9e-5c1d-summarization-1-summary"},
        ).status_code
        == 200
    )
    assert refusal_code(trial(h, "0b8f2f9e-5c1d-cont-2")) == "session_cap_exceeded"
    assert refusal_code(trial(h, "0b8f2f9e-5c1d")) == "session_cap_exceeded"
    assert trial(h, "another-trial").status_code == 200
    keys = {line["session_key"] for line in h.log()}
    assert keys == {"0b8f2f9e-5c1d", "another-trial"}


def test_requests_without_a_session_id_share_one_default_session(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    assert h.post().status_code == 200  # no session id at all
    assert refusal_code(h.post(headers={"x-session-id": "not valid!"})) == "session_cap_exceeded"
    assert refusal_code(h.post()) == "session_cap_exceeded"
    assert trial(h, "named").status_code == 200  # a named trial is not in the default session
    assert {line["session_key"] for line in h.log()} == {"(no-session)", "named"}


def test_no_client_can_choose_the_default_session(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    assert h.post().status_code == 200
    # "(no-session)" is not a valid client id (parentheses): it is treated as no id at all
    assert refusal_code(trial(h, "(no-session)")) == "session_cap_exceeded"


def test_a_session_id_with_a_slash_is_one_session(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    assert trial(h, "job/1/trial").status_code == 200
    assert refusal_code(trial(h, "job/1/trial")) == "session_cap_exceeded"
    assert trial(h, "job/1").status_code == 200  # a prefix is another session
    assert {unit_session_key(u) for (_, u) in h.ledger.state().units} == {"job/1/trial", "job/1"}


def test_the_ceiling_wins_when_both_the_ceiling_and_the_cap_are_passed(
    start_gateway: Factory,
) -> None:
    """ "This trial is over" must never hide "the whole run is out of money"."""

    def earlier(ledger: Ledger) -> None:
        ledger.record_spend(
            experiment=EXPERIMENT,
            unit="earlier-run",
            amount=D("0.99"),
            model="claude-opus-5-5",
            source="price_table",
            source_ref="earlier",
        )

    h = start_gateway(
        ceiling_usd=D("1"),
        per_request_cap_usd=WORST,
        per_session_cap_usd=WORST / 2,
        prepare_ledger=earlier,
    )
    refused = trial(h, "t")
    assert refusal_code(refused) == "ceiling_exhausted"
    assert not h.status().get("sessions_refused_for_cap")


def test_contention_inside_a_session_is_transient_and_not_a_cap_refusal(
    start_gateway: Factory,
) -> None:
    """A trial's own second request, while the first is in flight, may simply have to wait."""
    h = start_gateway(per_session_cap_usd=WORST + ACTUAL)
    h.mock.script(Reply(delay=3.0, usage=usage(100, 50)))
    results: list[object] = []
    worker = threading.Thread(target=lambda: results.append(trial(h, "t")), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10
    while h.reserved() == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    waiting = trial(h, "t")  # 0.0296 reserved + 0.0296 > cap, but fits once the first settles
    assert waiting.status_code == 429 and refusal_code(waiting) == "budget_busy"
    assert "retry-after" in waiting.headers
    worker.join(timeout=30)
    assert trial(h, "t").status_code == 200  # the first settled at 0.0014: room again
    assert not h.status()["sessions_refused_for_cap"]


def test_a_dead_sessions_reservation_still_counts_against_the_trial(
    start_gateway: Factory,
) -> None:
    """A request in flight when a gateway died is booked as spent, in the trial it belonged to."""
    h = start_gateway(per_session_cap_usd=WORST + ACTUAL)
    controller = BudgetController(
        config=h.config,
        ledger=Ledger(h.config.ledger, clock=TickingClock()),
        prices=h.server.app.prices,
        session="dead0000",
    )
    controller.reserve(
        request_id=controller.new_request_id(),
        model="claude-opus-5-5",
        amount=WORST,
        input_bound=1,
        max_tokens=1,
        basis="t",
        session_key="victim",
    )
    # (the gateway under test is running, so recovery is done directly, as `recover` would)
    h.server.app.controller.recover_dead_sessions()
    spent, reserved = session_totals(h, "victim")
    assert spent == WORST and reserved == 0
    assert refusal_code(trial(h, "victim")) == "session_cap_exceeded"
    assert trial(h, "somebody-else").status_code == 200


def test_concurrent_requests_of_one_trial_never_pass_its_cap(start_gateway: Factory) -> None:
    cap = WORST * 5 + D("0.001")  # room for five reservations at once
    h = start_gateway(per_session_cap_usd=cap)
    h.mock.default_reply = Reply(delay=0.05, usage=usage(866, 1000))  # 0.02348 each
    statuses: list[int] = []
    over: list[Decimal] = []
    lock = threading.Lock()
    stop = threading.Event()

    def sampler() -> None:
        while not stop.is_set():
            spent, reserved = session_totals(h, "t")
            if spent + reserved > cap:
                over.append(spent + reserved)
            time.sleep(0.01)

    def worker() -> None:
        for _ in range(6):
            code = trial(h, "t").status_code
            with lock:
                statuses.append(code)

    watcher = threading.Thread(target=sampler, daemon=True)
    watcher.start()
    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    stop.set()
    watcher.join(timeout=5)
    spent, reserved = session_totals(h, "t")
    assert not over, f"the trial's committed money passed its cap: {over[:3]}"
    assert spent + reserved <= cap and reserved == 0
    assert 200 in statuses and 401 in statuses
    assert h.mock.total_requests == statuses.count(200)


# --------------------------------------------------------------------------- the status record


def test_the_stopped_trial_is_recorded_for_the_runner(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    trial(h, "good")
    trial(h, "greedy")
    trial(h, "greedy")
    trial(h, "greedy")
    live = h.status()
    assert live["per_session_cap_usd"] == str(WORST)
    assert live["sessions_refused_for_cap"] == ["greedy"]
    record = json.loads((h.config.run_dir / "sessions.json").read_text())
    entry = record["refused_for_cap"]["greedy"]
    assert entry["refusals"] == 2
    assert D(entry["cap_usd"]) == WORST and D(entry["spent_usd"]) == ACTUAL
    assert D(entry["requested_usd"]) == WORST
    assert entry["client_session"] == "greedy"
    assert "good" not in record["refused_for_cap"]

    status = collect_status(h.config)
    assert status["sessions_refused_for_cap"] == ["greedy"]
    greedy, good = status["sessions"]["greedy"], status["sessions"]["good"]
    assert greedy["refused_for_cap"] and greedy["cap_refusals"] == 2
    assert greedy["spent_usd"] == str(ACTUAL) and greedy["reserved_usd"] == "0"
    assert greedy["committed_usd"] == str(ACTUAL) and greedy["requests"] == 1
    assert greedy["cap_remaining_usd"] == str(WORST - ACTUAL)
    assert not good["refused_for_cap"] and good["cap_refusals"] == 0


def test_the_record_survives_a_restart_of_the_gateway(
    start_gateway: Factory, tmp_path: Path
) -> None:
    h = start_gateway(per_session_cap_usd=WORST)
    trial(h, "greedy")
    trial(h, "greedy")
    state_dir = h.config.state_dir
    h.server.stop()
    again = start_gateway(ledger=h.ledger, per_session_cap_usd=WORST, state_dir=state_dir)
    assert again.status()["sessions_refused_for_cap"] == ["greedy"]
    assert collect_status(again.config)["sessions"]["greedy"]["refused_for_cap"]


# ----------------------------------------------------------------------------- configuration


def toml(extra: str) -> str:
    return (
        "[gateway]\nexperiment = 'p'\nledger = 'l.jsonl'\nceiling_usd = '17'\n"
        "per_request_cap_usd = '2'\nmodels = ['claude-opus-5-5']\napi_key_env = 'K'\n" + extra
    )


def test_a_bare_toml_number_is_read_as_an_exact_decimal(tmp_path: Path) -> None:
    config = GatewayConfig.from_toml(toml("per_session_cap_usd = 3.5\n"), base_dir=tmp_path)
    assert config.per_session_cap_usd == D("3.5")
    assert isinstance(config.per_session_cap_usd, Decimal)


def test_the_cap_is_read_from_the_configuration(tmp_path: Path) -> None:
    config = GatewayConfig.from_toml(toml("per_session_cap_usd = '3.5'\n"), base_dir=tmp_path)
    assert config.per_session_cap_usd == D("3.5")
    assert config.public_summary()["per_session_cap_usd"] == "3.5"
    assert GatewayConfig.from_toml(toml(""), base_dir=tmp_path).per_session_cap_usd is None


@pytest.mark.parametrize("value", ["'0'", "'-1'", "'18'", "'x'", "true", "'1e1'", "0"])
def test_a_bad_cap_is_a_configuration_error(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError):
        GatewayConfig.from_toml(toml(f"per_session_cap_usd = {value}\n"), base_dir=tmp_path)


def test_the_shipped_example_sets_a_cap() -> None:
    example = Path(__file__).resolve().parents[2] / "src/cascadebench/gateway/examples"
    config = load_config(example / "gateway.example.toml")
    assert config.per_session_cap_usd is not None
    assert config.per_session_cap_usd <= config.ceiling_usd


def test_verify_says_when_there_is_no_cap(start_gateway: Factory, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    from test_cli import write_config  # the helper of the CLI tests

    from cascadebench.gateway.cli import main

    h = start_gateway()
    h.server.stop()
    path = write_config(tmp_path, h.config)
    main(["verify", "--config", str(path)])
    assert "no per_session_cap_usd" in capsys.readouterr().out
    capped = write_config(tmp_path, h.config, per_session_cap_usd=f'"{WORST}"')
    main(["verify", "--config", str(capped)])
    assert "per-session (per-trial) cost cap" in capsys.readouterr().out


def test_the_longest_session_key_makes_a_valid_ledger_unit(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=D("5"))
    key = "/".join(["ab"] * 43)  # 128 characters, the most a session id may have
    assert len(key) == 128
    assert trial(h, key).status_code == 200
    (unit,) = {u for (_, u) in h.ledger.state().units}
    assert len(unit) <= 200 and unit_session_key(unit) == key
    assert refusal_code(trial(h, key + "x")) is None  # a longer id is no id: the default session
    assert h.log()[-1]["session_key"] == "(no-session)"
