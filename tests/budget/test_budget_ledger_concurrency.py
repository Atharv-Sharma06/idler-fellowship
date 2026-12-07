"""Concurrent writers.

Several processes (and threads) append to one ledger at the same time.  Nothing
may be lost or interleaved, the hash chain must hold, and the spend gate must
never let two processes reserve the same money.

Worker functions live at module level so that ``multiprocessing`` can start them
in fresh interpreters (the ``spawn`` start method: no state is inherited from
the test process).
"""

from __future__ import annotations

import itertools
import multiprocessing
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

from cascadebench.budget import (
    BudgetError,
    CostSource,
    Entry,
    Head,
    Ledger,
    Reservation,
    Spend,
    SpendNotAuthorized,
    record_authorization,
)

D = Decimal
WORKERS = 8
PER_WORKER = 25
JOIN_TIMEOUT_S = 180


def _prepare(path: Path, *, grant: str, experiment: str, limit: str) -> Ledger:
    ledger = Ledger(path, lock_timeout_s=120)
    ledger.grant(amount=D(grant), source="concurrency test credit", ref="grant-1")
    record_authorization(
        ledger,
        experiment=experiment,
        limit=D(limit),
        approved_by="tester",
        instruction="unit test on a ledger in a temporary directory",
    )
    return ledger


def _spend_worker(path: str, worker: int, count: int, start: Any) -> None:
    ledger = Ledger(path, lock_timeout_s=120)
    start.wait(60)
    for index in range(count):
        ledger.record_spend(
            experiment="load",
            unit=f"w{worker}-u{index}",
            # A different amount per worker, so a lost or duplicated entry changes the total.
            amount=D("0.01") * (worker + 1),
            model="claude-haiku-5-5",
            source=CostSource.PRICE_TABLE,
            source_ref=f"worker-{worker}/{index}",
        )


def _reserve_worker(path: str, worker: int, attempts: int, start: Any, results: Any) -> None:
    ledger = Ledger(path, lock_timeout_s=120)
    start.wait(60)
    won = refused = 0
    problem = ""
    try:
        for index in range(attempts):
            try:
                ledger.reserve(
                    experiment="race", units={f"w{worker}-u{index}": D("3")}, basis="race test"
                )
            except SpendNotAuthorized:
                refused += 1
            else:
                won += 1
    except BudgetError as exc:
        problem = f"{type(exc).__name__}: {exc}"
    finally:
        # Always report, so that a failure shows up at once instead of as a timeout.
        results.put((worker, won, refused, problem))


def _reader_worker(path: str, stop: Any, results: Any) -> None:
    ledger = Ledger(path, lock_timeout_s=120)
    reads = 0
    last_seq = 0
    problem = ""
    while not stop.is_set():
        try:
            state = ledger.state()
        except BudgetError as exc:
            problem = f"{type(exc).__name__}: {exc}"
            break
        total = state.total
        if total.available != total.granted - total.spent - total.reserved:
            problem = f"inconsistent balance at seq {state.head.seq}: {total}"
            break
        if state.head.seq < last_seq:
            problem = f"ledger went backwards from {last_seq} to {state.head.seq}"
            break
        last_seq = state.head.seq
        reads += 1
    results.put((reads, last_seq, problem))


def _check_chain(entries: tuple[Entry, ...]) -> None:
    assert [entry.seq for entry in entries] == list(range(1, len(entries) + 1))
    for before, after in itertools.pairwise(entries):
        assert after.prev == before.hash


def test_processes_appending_at_once_lose_nothing(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = _prepare(path, grant="1000", experiment="load", limit="1000")
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    processes = [
        context.Process(target=_spend_worker, args=(str(path), worker, PER_WORKER, start))
        for worker in range(WORKERS)
    ]
    for process in processes:
        process.start()
    start.set()  # release all workers together
    for process in processes:
        process.join(JOIN_TIMEOUT_S)
    assert [process.exitcode for process in processes] == [0] * WORKERS

    report = ledger.verify()
    assert report.ok, report.problems
    assert report.torn_tail_bytes == 0
    assert report.anchored
    entries = ledger.entries()
    assert len(entries) == 2 + WORKERS * PER_WORKER
    _check_chain(entries)
    assert report.head == Head(entries[-1].seq, entries[-1].hash)

    # Every line of the file is one whole entry: no interleaved or partial writes.
    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    assert raw.split(b"\n")[:-1] == [entry.to_line() for entry in entries]

    spends = [entry.body for entry in entries if isinstance(entry.body, Spend)]
    for worker in range(WORKERS):
        mine = [
            body.source_ref for body in spends if body.source_ref.startswith(f"worker-{worker}/")
        ]
        # Each worker's entries are all there, once, in the order it wrote them.
        assert mine == [f"worker-{worker}/{index}" for index in range(PER_WORKER)]
    expected_spent = sum((D("0.01") * (worker + 1) * PER_WORKER for worker in range(WORKERS)), D(0))
    assert expected_spent == D("9")  # 0.01 x 25 x (1 + 2 + ... + 8)
    balance = ledger.balance()
    assert balance.spent == expected_spent
    assert balance.available == D("1000") - expected_spent
    assert not ledger.torn_path.exists()


def test_the_gate_never_lets_two_processes_reserve_the_same_money(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    # Plenty of credit, but the user authorized only 50 USD for this experiment.
    ledger = _prepare(path, grant="1000", experiment="race", limit="50")
    attempts = 10
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    results = context.Queue()
    processes = [
        context.Process(target=_reserve_worker, args=(str(path), worker, attempts, start, results))
        for worker in range(WORKERS)
    ]
    for process in processes:
        process.start()
    start.set()
    outcomes = [results.get(timeout=JOIN_TIMEOUT_S) for _ in processes]
    for process in processes:
        process.join(JOIN_TIMEOUT_S)
    assert [process.exitcode for process in processes] == [0] * WORKERS
    assert [outcome[3] for outcome in outcomes] == [""] * WORKERS  # no worker hit an error

    won = sum(outcome[1] for outcome in outcomes)
    refused = sum(outcome[2] for outcome in outcomes)
    # 16 reservations of 3 USD fit under 50; the 17th would make 51.
    assert won == 16
    assert refused == WORKERS * attempts - 16
    state = ledger.state()
    experiment = state.experiment("race")
    assert experiment.reserved == D("48")
    assert experiment.headroom == D("2")
    assert experiment.reserved <= experiment.authorized_limit  # type: ignore[operator]
    reservations = [entry for entry in ledger.entries() if isinstance(entry.body, Reservation)]
    assert len(reservations) == 16
    assert ledger.verify().ok


def test_readers_always_see_a_consistent_ledger_while_writers_append(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = _prepare(path, grant="1000", experiment="load", limit="1000")
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    stop = context.Event()
    results = context.Queue()
    writers = [
        context.Process(target=_spend_worker, args=(str(path), worker, 15, start))
        for worker in range(4)
    ]
    readers = [
        context.Process(target=_reader_worker, args=(str(path), stop, results)) for _ in range(3)
    ]
    for process in (*readers, *writers):
        process.start()
    start.set()
    for process in writers:
        process.join(JOIN_TIMEOUT_S)
    stop.set()
    outcomes = [results.get(timeout=JOIN_TIMEOUT_S) for _ in readers]
    for process in readers:
        process.join(JOIN_TIMEOUT_S)
    assert [process.exitcode for process in (*writers, *readers)] == [0] * 7

    assert [problem for _, _, problem in outcomes] == ["", "", ""]
    assert all(reads > 0 for reads, _, _ in outcomes)
    assert len(ledger.entries()) == 2 + 4 * 15
    assert ledger.verify().ok


def test_threads_appending_at_once_lose_nothing(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    shared = _prepare(path, grant="1000", experiment="load", limit="1000")
    start = threading.Event()
    errors: list[BaseException] = []

    def work(worker: int, ledger: Ledger) -> None:
        try:
            _spend_worker_with(ledger, worker, 12, start)
        except BaseException as exc:
            errors.append(exc)

    # Half of the threads share one Ledger object, the others each have their own.
    threads = [
        threading.Thread(
            target=work,
            args=(worker, shared if worker % 2 == 0 else Ledger(path, lock_timeout_s=120)),
        )
        for worker in range(6)
    ]
    for thread in threads:
        thread.start()
    start.set()
    for thread in threads:
        thread.join(JOIN_TIMEOUT_S)
    assert errors == []
    assert not any(thread.is_alive() for thread in threads)

    entries = shared.entries()
    assert len(entries) == 2 + 6 * 12
    _check_chain(entries)
    assert shared.verify().ok
    assert shared.balance().spent == sum(
        (D("0.01") * (worker + 1) * 12 for worker in range(6)), D(0)
    )


def _spend_worker_with(ledger: Ledger, worker: int, count: int, start: threading.Event) -> None:
    start.wait(60)
    for index in range(count):
        ledger.record_spend(
            experiment="load",
            unit=f"t{worker}-u{index}",
            amount=D("0.01") * (worker + 1),
            model="claude-haiku-5-5",
            source=CostSource.PRICE_TABLE,
            source_ref=f"thread-{worker}/{index}",
        )
