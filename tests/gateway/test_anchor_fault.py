"""While the ledger's head anchor cannot be written the gateway takes on no new spending.

The anchor (``<ledger>.head``) is what reveals a ledger that was cut back to an earlier state, which
would make the gateway forget what it had spent.  An append commits its entries first and writes the
anchor last (``test_budget_anchor_fault``); when that fails the newest entries are unprotected.  The
gateway's rule (docs/GATEWAY.md 5.3, independent review finding I02), tested here with a synthetic
disk error and the fake provider:

* **before** reserving, a known lag is repaired, or the request is refused with the transient code
  ``ledger_anchor_unwritable`` without writing anything;
* **after** reserving, a reservation whose own anchor write failed is released unspent and the
  request refused the same way: nothing is forwarded;
* a request that was already sent is always settled: what was spent is booked, anchor or not;
* the gateway admits again by itself, with no restart, once the anchor can be written;
* the status document says so while it lasts; and a gateway that cannot write the anchor when it
  starts does not start.
"""

from __future__ import annotations

import errno
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import EXPERIMENT, Harness
from mock_upstream import Reply

from cascadebench.budget import Head, Ledger
from cascadebench.gateway import StartupError
from cascadebench.gateway.admission import ANCHOR_REFUSAL_CODE
from cascadebench.gateway.status import collect_status

D = Decimal
CODE = "ledger_anchor_unwritable"


def full_disk(self: Ledger, head: Head) -> None:
    raise OSError(errno.ENOSPC, "No space left on device", f"{self.head_path}.tmp")


def anchored_seq(h: Harness) -> int:
    return int(json.loads(h.ledger.head_path.read_text())["seq"])


def kinds(h: Harness) -> list[str]:
    return [type(entry.body).__name__ for entry in h.ledger.entries()]


def test_the_refusal_code_is_the_one_the_documentation_names() -> None:
    assert ANCHOR_REFUSAL_CODE == CODE


def test_new_requests_are_refused_while_the_anchor_cannot_be_written_and_resume_when_it_can(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = start_gateway(grant="17")
    base = len(h.ledger.entries())
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)

    # The first request reserves, finds that the anchor behind its reservation was not written,
    # gives the reservation back and is refused: nothing reaches the provider, nothing is spent.
    first = h.post()
    assert first.status_code == 429 and first.headers["x-cascadebench-refusal"] == CODE
    assert int(first.headers["retry-after"]) > 0 and "x-should-retry" not in first.headers
    assert CODE in first.text and "head anchor" in first.text and "try again shortly" in first.text
    assert not h.mock.messages
    assert kinds(h)[base:] == ["Reservation", "Release"]
    assert (h.spent(), h.reserved()) == (0, 0) and h.ledger.verify().ok

    # The status document says why, and the gateway is not halted: it will admit again by itself.
    anchor = h.status()["ledger_anchor"]
    assert anchor["ok"] is False and anchor["refusal"] == CODE
    assert anchor["error"] == "OSError: No space left on device" and anchor["head_seq"] == base + 2
    assert anchor["since"].endswith("Z") and "tmp" not in json.dumps(anchor)
    assert h.status()["halted"] is None
    assert anchored_seq(h) == base  # the anchor really lags

    # Every later request is refused BEFORE anything is written: the ledger does not move.
    head = h.ledger.head()
    for _ in range(3):
        again = h.post()
        assert again.headers["x-cascadebench-refusal"] == CODE and again.status_code == 429
    assert h.ledger.head() == head and not h.mock.messages

    # The log says what happened, and counts it as a refusal that sent nothing.
    refused = [line for line in h.log() if line.get("refusal") == CODE]
    assert len(refused) == 4 and all(line["billing"] == "none" for line in refused)

    # The disk works again: the next request repairs the anchor, is admitted and answered.
    monkeypatch.undo()
    resumed = h.post()
    assert resumed.status_code == 200 and len(h.mock.messages) == 1
    assert h.status()["ledger_anchor"] == {"ok": True}
    assert anchored_seq(h) == h.ledger.head().seq and h.ledger.verify().anchored
    assert h.log()[-1]["outcome"] == "ok"


def test_a_repair_that_works_is_not_enough_if_the_reservations_own_anchor_then_fails(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk lets exactly one anchor write through (the repair), then fails again: still refused."""
    h = start_gateway(grant="17")
    base = len(h.ledger.entries())
    real = Ledger._write_anchor
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    assert h.post().headers["x-cascadebench-refusal"] == CODE  # the fault begins
    writes: list[int] = []

    def one_write_then_full(self: Ledger, head: Head) -> None:
        writes.append(head.seq)
        if len(writes) > 1:
            full_disk(self, head)
        real(self, head)

    monkeypatch.setattr(Ledger, "_write_anchor", one_write_then_full)
    second = h.post()
    assert second.status_code == 429 and second.headers["x-cascadebench-refusal"] == CODE
    # the repair wrote the anchor (to the head it found); the reservation's own write then failed,
    # and so did the one of the release that gave the reservation back
    assert writes == [base + 2, base + 3, base + 4]
    assert not h.mock.messages and (h.spent(), h.reserved()) == (0, 0)
    assert kinds(h)[base:] == ["Reservation", "Release"] * 2
    assert h.status()["ledger_anchor"]["ok"] is False
    monkeypatch.undo()
    assert h.post().status_code == 200 and len(h.mock.messages) == 1
    assert h.status()["ledger_anchor"]["ok"] is True


def test_a_request_already_sent_is_settled_even_though_the_anchor_cannot_be_written(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = start_gateway(grant="17")
    h.mock.script(Reply(delay=1.0))
    with ThreadPoolExecutor(max_workers=1) as pool:
        in_flight = pool.submit(h.post)
        deadline = time.monotonic() + 10
        while not h.mock.messages and time.monotonic() < deadline:
            time.sleep(0.01)
        assert h.mock.messages, "the request never reached the provider"
        monkeypatch.setattr(Ledger, "_write_anchor", full_disk)  # the disk fills up now
        answered = in_flight.result(timeout=20)
    # The answer was passed on and booked: money that was spent is never left off the ledger.
    assert answered.status_code == 200
    assert h.spent() == D("0.0014") and h.reserved() == 0 and h.ledger.verify().ok
    assert h.log()[-1]["outcome"] == "ok"
    # ... and the next request is refused, because the anchor behind that booking is missing.
    assert h.status()["ledger_anchor"]["ok"] is False
    later = h.post()
    assert later.headers["x-cascadebench-refusal"] == CODE and len(h.mock.messages) == 1


def test_a_stream_is_refused_the_same_way_before_a_byte_is_sent(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = start_gateway(grant="17")
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    response = h.post(stream=True)
    assert response.status_code == 429 and response.headers["x-cascadebench-refusal"] == CODE
    assert not h.mock.messages and (h.spent(), h.reserved()) == (0, 0)


def test_a_release_that_cannot_be_written_either_halts_the_gateway(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """If even giving the reservation back fails, the reservation stays open and the gateway stops."""
    import cascadebench.budget.ledger as ledger_module

    h = start_gateway(grant="17")
    real = ledger_module._append_durably
    appended = threading.Event()

    def first_append_only(*args: object, **kwargs: object) -> None:
        if appended.is_set():
            raise OSError(errno.ENOSPC, "No space left on device")
        appended.set()
        real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ledger_module, "_append_durably", first_append_only)
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    response = h.post()
    assert response.headers["x-cascadebench-refusal"] == "ledger_unavailable"
    assert h.status()["halted"] and not h.mock.messages
    assert h.reserved() > 0  # still held: the next start books it as spent


# -------------------------------------------------------------------------------------- startup


def lag_the_anchor(ledger: Ledger) -> None:
    """As after a crash between the commit of an entry and the write of its anchor."""
    old = ledger.head_path.read_bytes()
    ledger.record_spend(
        experiment=EXPERIMENT,
        unit="prior",
        amount=D("1"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="test fixture",
    )
    ledger.head_path.write_bytes(old)


def test_a_gateway_makes_a_lagging_anchor_current_when_it_starts(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(grant="17", prepare_ledger=lag_the_anchor)
    assert anchored_seq(h) == h.ledger.head().seq  # before any request
    assert h.status()["ledger_anchor"] == {"ok": True}
    assert h.post().status_code == 200


def test_a_gateway_that_cannot_write_the_anchor_does_not_start(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def lag_then_fill_the_disk(ledger: Ledger) -> None:
        lag_the_anchor(ledger)
        monkeypatch.setattr(Ledger, "_write_anchor", full_disk)

    with pytest.raises(StartupError, match="head anchor cannot be written") as raised:
        start_gateway(grant="17", prepare_ledger=lag_then_fill_the_disk)
    assert "No space left on device" in str(raised.value)
    assert not (tmp_path / "run" / "gateway.json").exists()  # nothing was left behind


# ----------------------------------------------------------------------- the durable document


def test_the_status_document_reports_a_lagging_anchor(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = start_gateway(grant="17")
    healthy = collect_status(h.config)
    assert healthy["ledger"]["anchor_lag"] == 0
    assert not any("anchor" in text for text in healthy["warnings"])
    monkeypatch.setattr(Ledger, "_write_anchor", full_disk)
    h.post()
    lagging = collect_status(h.config)
    assert lagging["ledger"]["anchor_lag"] == 2 and lagging["ledger"]["ok"] is True
    # the reservation and its release are the two entries that the anchor does not cover
    assert any("anchor lags the ledger by 2 entries" in text for text in lagging["warnings"])
    monkeypatch.undo()
    assert h.post().status_code == 200  # the gateway repairs it by itself, with its next request
    assert collect_status(h.config)["ledger"]["anchor_lag"] == 0
