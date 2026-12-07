"""Tests for cascadebench.checkpoint: the state machine, the file format, crashes and races."""

from __future__ import annotations

import copy
import dataclasses
import errno
import hashlib
import json
import os
import pickle
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from filelock import lock_descriptor
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from cascadebench import checkpoint
from cascadebench.checkpoint import (
    FORMAT_VERSION,
    Claim,
    InvalidTransitionError,
    JournalCorruptError,
    JournalError,
    JournalState,
    PlanMismatchError,
    ResultConflictError,
    RunJournal,
    SessionSupersededError,
    StaleClaimError,
    UnitRecord,
    UnitState,
    UnknownUnitError,
    WorkUnit,
    new_session_id,
    read_journal,
    replay_journal,
)
from cascadebench.eventlog import LockTimeoutError, file_lock, utc_timestamp
from cascadebench.hashing import canonical_json
from cascadebench.seeds import DeterministicRNG

CORE = settings.get_profile("cascadebench-core")
WORKER = Path(__file__).resolve().parent / "helpers" / "journal_worker.py"
WORKER_PLAN = "plan-for-tests"

PENDING, RUNNING, DONE, FAILED = (
    UnitState.PENDING,
    UnitState.RUNNING,
    UnitState.DONE,
    UnitState.FAILED,
)


def make_units(count: int, tag: str = "t") -> list[WorkUnit]:
    return [WorkUnit({"task": tag, "trial": index}) for index in range(count)]


def open_journal(path: Path, session: str = "s1") -> RunJournal:
    """A journal without fsync, for tests that are not about durability."""
    return RunJournal(path, session, fsync=False)


def records_of(path: Path) -> list[dict[str, Any]]:
    return list(read_journal(path, strict=True))


def wait_for(condition: Callable[[], bool], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for a condition")
        time.sleep(0.002)


def same_state(left: JournalState, right: JournalState) -> bool:
    return (
        left.plan_hash == right.plan_hash
        and left.sessions == right.sessions
        and left.records == right.records
        and list(left.units) == list(right.units)
        and dict(left.units) == dict(right.units)
    )


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "run" / "journal.jsonl"


# --------------------------------------------------------------------------- work units


def test_unit_id_is_the_sha256_of_the_canonical_payload() -> None:
    unit = WorkUnit({"trial": 0, "task": "t"})
    # Independently confirmed with: printf '{"task":"t","trial":0}' | sha256sum
    assert unit.unit_id == "b368746a472280f1409ea4347a2bd496a4e4fb7c0e0994dec980bbedfcdae351"
    for payload in ({"a": [1, 2.5, None, True], "b": {"c": "\xe9"}}, [1, 2], "text", 7, None):
        expected = hashlib.sha256(canonical_json(payload)).hexdigest()
        assert WorkUnit(payload).unit_id == expected


def test_units_with_equal_payloads_are_the_same_unit() -> None:
    first = WorkUnit({"task": "t", "seeds": (1, 2), "nested": {"y": 1, "x": 2}})
    second = WorkUnit({"nested": {"x": 2, "y": 1}, "seeds": [1, 2], "task": "t"})
    other = WorkUnit({"task": "t", "seeds": [1, 2.0], "nested": {"y": 1, "x": 2}})
    assert first == second
    assert hash(first) == hash(second)
    assert first.unit_id == second.unit_id
    assert first != other
    assert first != first.unit_id
    assert len({first, second, other}) == 2


def test_unit_keeps_its_own_normalised_copy_of_the_payload() -> None:
    source = {"seeds": (1, 2), "options": {"deep": [1]}}
    unit = WorkUnit(source)
    unit_id = unit.unit_id
    source["options"]["deep"].append(2)
    source["new"] = True
    assert unit.payload == {"options": {"deep": [1]}, "seeds": [1, 2]}
    assert unit.unit_id == unit_id == WorkUnit(unit.payload).unit_id
    with pytest.raises(dataclasses.FrozenInstanceError):
        unit.payload = {}  # type: ignore[misc]
    clone = pickle.loads(pickle.dumps(unit))
    assert clone == unit
    assert clone.payload == unit.payload


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"x": float("nan")}, ValueError),
        ({"x": float("inf")}, ValueError),
        ({"x": {1, 2}}, TypeError),
        ({1: "x"}, TypeError),
        ({"x": b"bytes"}, TypeError),
        ({"x": Path("p")}, TypeError),
        (object(), TypeError),
    ],
)
def test_unit_payload_must_be_canonical_json(payload: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        WorkUnit(payload)


def test_unit_states() -> None:
    assert [state.value for state in UnitState] == ["pending", "running", "done", "failed"]
    assert UnitState("done") is DONE
    assert json.dumps(RUNNING) == '"running"'


# --------------------------------------------------------------------------- registration


def test_register_writes_header_plan_and_units(path: Path) -> None:
    journal = open_journal(path)
    assert not path.exists()
    assert journal.state() == JournalState(plan_hash=None, units={}, sessions=(), records=0)
    units = make_units(3)
    assert journal.register(units, "plan-1") == 3
    records = records_of(path)
    assert [record["type"] for record in records] == ["journal", "plan", "unit", "unit", "unit"]
    assert [record["seq"] for record in records] == [0, 1, 2, 3, 4]
    assert records[0]["format"] == FORMAT_VERSION == 1
    assert records[1]["plan_hash"] == "plan-1"
    assert [record["unit_id"] for record in records[2:]] == [unit.unit_id for unit in units]
    assert [record["payload"] for record in records[2:]] == [unit.payload for unit in units]
    state = journal.state()
    assert state.plan_hash == "plan-1"
    assert list(state.units) == [unit.unit_id for unit in units]
    assert all(
        record == UnitRecord(unit=unit, state=PENDING, attempts=0, session=None)
        for unit, record in zip(units, state.units.values(), strict=True)
    )
    assert state.sessions == ()
    assert state.active_session is None
    assert state.records == 5
    assert sorted(child.name for child in path.parent.iterdir()) == [
        "journal.jsonl",
        "journal.jsonl.lock",
    ]


def test_register_is_idempotent(path: Path) -> None:
    units = make_units(4)
    journal = open_journal(path)
    journal.register(units, "plan-1")
    before = path.read_bytes()
    assert journal.register(units, "plan-1") == 0
    assert journal.register(iter(reversed(units)), "plan-1") == 0
    assert journal.register([], "plan-1") == 0
    assert open_journal(path, "another-session").register(units, "plan-1") == 0
    assert path.read_bytes() == before


def test_register_with_the_same_plan_adds_only_missing_units(path: Path) -> None:
    units = make_units(5)
    journal = open_journal(path)
    assert journal.register(units[:2], "plan-1") == 2
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id, "kept")
    assert journal.register(units, "plan-1") == 3
    state = journal.state()
    assert list(state.units) == [unit.unit_id for unit in units]
    assert state.units[units[0].unit_id].state is DONE
    assert state.units[units[0].unit_id].result == "kept"
    assert [record["type"] for record in records_of(path)].count("plan") == 1


def test_register_refuses_a_different_plan_unless_extending(path: Path) -> None:
    units = make_units(3)
    journal = open_journal(path)
    journal.register(units[:2], "plan-1")
    journal.claim(units[0].unit_id)
    before = path.read_bytes()

    with pytest.raises(PlanMismatchError) as caught:
        journal.register(units, "plan-2")
    assert (caught.value.existing, caught.value.requested) == ("plan-1", "plan-2")
    assert "extend=True" in str(caught.value)
    assert isinstance(caught.value, JournalError)
    assert path.read_bytes() == before, "a refused registration writes nothing"

    assert journal.register(units, "plan-2", extend=True) == 1
    state = journal.state()
    assert state.plan_hash == "plan-2"
    assert list(state.units) == [unit.unit_id for unit in units]
    assert state.units[units[0].unit_id].state is RUNNING, "existing units keep their state"
    with pytest.raises(PlanMismatchError):
        journal.register(units, "plan-1")
    assert journal.register(units, "plan-2") == 0
    assert journal.register(units, "plan-2", extend=True) == 0
    plans = [record["plan_hash"] for record in records_of(path) if record["type"] == "plan"]
    assert plans == ["plan-1", "plan-2"]


def test_register_rejects_bad_arguments_before_writing(path: Path) -> None:
    journal = open_journal(path)
    unit = WorkUnit({"task": "t"})
    with pytest.raises(ValueError, match="same unit appears twice"):
        journal.register([unit, WorkUnit({"task": "t"})], "plan")
    with pytest.raises(TypeError, match="WorkUnit"):
        journal.register([{"task": "t"}], "plan")  # type: ignore[list-item]
    with pytest.raises(TypeError, match="plan_hash"):
        journal.register([unit], 5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="plan_hash"):
        journal.register([unit], "")
    assert not path.exists()
    assert journal.register([], "empty-plan") == 0
    assert [record["type"] for record in records_of(path)] == ["journal", "plan"]


@pytest.mark.parametrize("session_id", [None, 5, b"s"])
def test_session_id_must_be_non_empty_text(path: Path, session_id: Any) -> None:
    with pytest.raises(TypeError):
        RunJournal(path, session_id)
    with pytest.raises(ValueError, match="must not be empty"):
        RunJournal(path, "")


# --------------------------------------------------------------------------- transitions


def test_claim_complete_and_fail_follow_the_state_machine(path: Path) -> None:
    journal = open_journal(path)
    first, second, third = units = make_units(3)
    journal.register(units, "plan")

    pid = os.getpid()
    claim = journal.claim(first.unit_id)
    assert claim == Claim(unit=first, attempt=1)
    assert (claim.unit_id, claim.payload) == (first.unit_id, first.payload)
    assert journal.get(first.unit_id) == UnitRecord(
        unit=first, state=RUNNING, attempts=1, session="s1", pid=pid
    )
    assert journal.state().sessions == ("s1",)

    journal.complete(first.unit_id, {"reward": 0.5})
    assert journal.get(first.unit_id) == UnitRecord(
        unit=first, state=DONE, attempts=1, session="s1", result={"reward": 0.5}, pid=pid
    )

    journal.claim(second.unit_id)
    journal.fail(second.unit_id, "docker daemon vanished", retryable=True)
    assert journal.get(second.unit_id) == UnitRecord(
        unit=second,
        state=FAILED,
        attempts=1,
        session="s1",
        error="docker daemon vanished",
        retryable=True,
        pid=pid,
    )
    assert journal.claim(second.unit_id).attempt == 2
    assert journal.get(second.unit_id) == UnitRecord(
        unit=second, state=RUNNING, attempts=2, session="s1", pid=pid
    ), "a new attempt clears the old error"
    assert journal.get(third.unit_id).pid is None
    journal.fail(second.unit_id, "agent refused", False)
    assert journal.get(second.unit_id).retryable is False

    state = journal.state()
    assert state.counts() == {PENDING: 1, RUNNING: 0, DONE: 1, FAILED: 1}
    assert not state.all_done
    assert journal.get(third.unit_id).unit_id == third.unit_id
    assert [record["type"] for record in records_of(path)][5:] == [
        "session",
        "claim",
        "done",
        "claim",
        "fail",
        "claim",
        "fail",
    ]


def test_illegal_transitions_are_refused_and_write_nothing(path: Path) -> None:
    journal = open_journal(path)
    pending, running, done, dead, retry = units = make_units(5)
    journal.register(units, "plan")
    journal.claim(running.unit_id)
    journal.claim(done.unit_id)
    journal.complete(done.unit_id, 1)
    journal.claim(dead.unit_id)
    journal.fail(dead.unit_id, "permanent", False)
    journal.claim(retry.unit_id)
    journal.fail(retry.unit_id, "transient", True)
    before = path.read_bytes()

    illegal: list[tuple[Callable[[], Any], UnitState, str]] = [
        (lambda: journal.claim(running.unit_id), RUNNING, "already claimed by this session"),
        (lambda: journal.claim(done.unit_id), DONE, "already complete"),
        (lambda: journal.claim(dead.unit_id), FAILED, "not retryable"),
        (lambda: journal.complete(pending.unit_id, 1), PENDING, "claim it first"),
        (lambda: journal.complete(dead.unit_id, 1), FAILED, "claim it first"),
        (lambda: journal.complete(retry.unit_id, 1), FAILED, "claim it first"),
        (lambda: journal.fail(pending.unit_id, "x", True), PENDING, "claim it first"),
        (lambda: journal.fail(done.unit_id, "x", True), DONE, "not running"),
        (lambda: journal.fail(dead.unit_id, "x", True), FAILED, "not running"),
    ]
    for call, state, fragment in illegal:
        with pytest.raises(InvalidTransitionError) as caught:
            call()
        assert caught.value.state is state
        assert fragment in str(caught.value)
        assert not isinstance(caught.value, StaleClaimError)

    unknown = "f" * 64
    for call in (
        lambda: journal.claim(unknown),
        lambda: journal.complete(unknown, 1),
        lambda: journal.fail(unknown, "x", True),
        lambda: journal.get(unknown),
    ):
        with pytest.raises(UnknownUnitError):
            call()
    assert issubclass(UnknownUnitError, LookupError)
    with pytest.raises(TypeError):
        journal.claim(pending)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="error must be a str"):
        journal.fail(running.unit_id, RuntimeError("boom"), True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="retryable must be a bool"):
        journal.fail(running.unit_id, "boom", 1)  # type: ignore[arg-type]
    assert path.read_bytes() == before
    assert journal.get(running.unit_id).state is RUNNING


def test_completing_a_done_unit_again(path: Path) -> None:
    journal = open_journal(path)
    (unit,) = make_units(1)
    journal.register([unit], "plan")
    journal.claim(unit.unit_id)
    journal.complete(unit.unit_id, {"reward": 1, "files": ["a", "b"], "nested": {"x": None}})
    before = path.read_bytes()

    # Identical results are a no-op: dict order and tuple-vs-list do not matter.
    journal.complete(unit.unit_id, {"nested": {"x": None}, "files": ("a", "b"), "reward": 1})
    open_journal(path, "someone-else").complete(
        unit.unit_id, {"reward": 1, "files": ["a", "b"], "nested": {"x": None}}
    )
    assert path.read_bytes() == before

    for different in (
        {"reward": 1.0, "files": ["a", "b"], "nested": {"x": None}},
        {"reward": True, "files": ["a", "b"], "nested": {"x": None}},
        {"reward": 1, "files": ["b", "a"], "nested": {"x": None}},
        {"reward": 1, "files": ["a", "b"], "nested": {}},
        {"reward": 1, "files": ["a", "b"]},
        None,
    ):
        with pytest.raises(ResultConflictError, match="different result"):
            journal.complete(unit.unit_id, different)
    assert path.read_bytes() == before
    assert [record["type"] for record in records_of(path)].count("done") == 1


def test_results_are_stored_in_their_json_form(path: Path) -> None:
    journal = open_journal(path)
    first, second, third = units = make_units(3)
    journal.register(units, "plan")
    for unit in units:
        journal.claim(unit.unit_id)

    journal.complete(first.unit_id)
    assert journal.get(first.unit_id).result is None

    rich = {"out": Path("/data/out"), "tags": {"b", "a"}, "score": float("nan"), "pair": (1, 2)}
    journal.complete(second.unit_id, rich)
    stored = {"out": "/data/out", "pair": [1, 2], "score": {"__float__": "nan"}, "tags": ["a", "b"]}
    assert journal.get(second.unit_id).result == stored
    assert replay_journal(path).units[second.unit_id].result == stored
    journal.complete(second.unit_id, rich)  # the same value again is a no-op, even with NaN

    with pytest.raises(TypeError, match="cannot serialise object"):
        journal.complete(third.unit_id, {"handle": object()})
    assert journal.get(third.unit_id).state is RUNNING, "a rejected result changes nothing"
    journal.complete(third.unit_id, "lone \ud800 surrogate \xe9 \U0001f600")
    assert journal.get(third.unit_id).result == "lone \ud800 surrogate \xe9 \U0001f600"
    assert path.read_bytes().isascii()
    assert replay_journal(path, strict=True).all_done


def test_snapshots_do_not_alias_journal_state(path: Path) -> None:
    journal = open_journal(path)
    (unit,) = make_units(1)
    journal.register([unit], "plan")
    journal.claim(unit.unit_id)
    journal.complete(unit.unit_id, {"list": [1, 2]})
    snapshot = journal.state()
    snapshot.units[unit.unit_id].result["list"].append(3)
    journal.get(unit.unit_id).result["list"].append(4)
    assert journal.get(unit.unit_id).result == {"list": [1, 2]}
    with pytest.raises(TypeError):
        snapshot.units["new"] = None  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.plan_hash = "x"  # type: ignore[misc]


# --------------------------------------------------------------------------- runnable


def test_runnable_lists_pending_then_retries_in_registration_order(path: Path) -> None:
    journal = open_journal(path)
    failed_early, fresh_a, done, dead, fresh_b, failed_twice, running = units = make_units(7)
    journal.register(units, "plan")
    journal.claim(failed_early.unit_id)
    journal.fail(failed_early.unit_id, "transient", True)
    journal.claim(done.unit_id)
    journal.complete(done.unit_id)
    journal.claim(dead.unit_id)
    journal.fail(dead.unit_id, "permanent", False)
    for _ in range(2):
        journal.claim(failed_twice.unit_id)
        journal.fail(failed_twice.unit_id, "transient", True)
    journal.claim(running.unit_id)

    assert journal.runnable(1) == [fresh_a, fresh_b]
    assert journal.runnable(2) == [fresh_a, fresh_b, failed_early]
    assert journal.runnable(3) == [fresh_a, fresh_b, failed_early, failed_twice]
    assert journal.runnable(99) == [fresh_a, fresh_b, failed_early, failed_twice]
    assert journal.state().runnable(3, "s1") == journal.runnable(3)
    assert journal.state().runnable(3) == journal.runnable(3), "s1 is the active session"

    for bad in (0, -1):
        with pytest.raises(ValueError, match="max_attempts"):
            journal.runnable(bad)
        with pytest.raises(ValueError, match="max_attempts"):
            journal.claim_next(bad)
    for bad in (True, 1.5, "3", None):
        with pytest.raises(TypeError, match="max_attempts"):
            journal.runnable(bad)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="max_attempts"):
            journal.claim_next(bad)  # type: ignore[arg-type]


def test_claim_next_takes_the_first_runnable_unit_until_none_is_left(path: Path) -> None:
    journal = open_journal(path)
    units = make_units(4)
    journal.register(units, "plan")
    assert journal.claim_next(1) == Claim(unit=units[0], attempt=1)
    journal.fail(units[0].unit_id, "flaky", True)
    order: list[tuple[int, int]] = []
    while (claim := journal.claim_next(3)) is not None:
        assert claim.unit == journal.get(claim.unit_id).unit
        order.append((claim.payload["trial"], claim.attempt))
        journal.complete(claim.unit_id, claim.payload["trial"])
    # Fresh units first, the retry of unit 0 last.
    assert order == [(1, 1), (2, 1), (3, 1), (0, 2)]
    assert journal.state().all_done
    assert journal.claim_next(3) is None
    assert journal.runnable(3) == []


def test_two_journal_objects_see_each_others_transitions(path: Path) -> None:
    left = open_journal(path, "shared")
    right = open_journal(path, "shared")
    units = make_units(3)
    left.register(units, "plan")
    assert right.runnable(1) == units
    assert right.claim(units[0].unit_id).attempt == 1
    with pytest.raises(InvalidTransitionError, match="already claimed by this session"):
        left.claim(units[0].unit_id)
    assert left.runnable(1) == units[1:]
    # Any process of the session may record the outcome of a unit the session holds.
    left.complete(units[0].unit_id, "done by the other object")
    assert right.get(units[0].unit_id).state is DONE
    assert same_state(left.state(), right.state())
    assert same_state(left.state(), replay_journal(path, strict=True))


# --------------------------------------------------------------------------- sessions


def test_units_running_under_another_session_are_interrupted(path: Path) -> None:
    old = open_journal(path, "s1")
    done, interrupted, failed, fresh = units = make_units(4)
    old.register(units, "plan")
    old.claim(done.unit_id)
    old.complete(done.unit_id, "ok")
    old.claim(interrupted.unit_id)
    old.claim(failed.unit_id)
    old.fail(failed.unit_id, "transient", True)
    before = path.read_bytes()

    new = open_journal(path, "s2")
    assert new.register(units, "plan") == 0
    state = new.state()
    assert state.sessions == ("s1",), "a session takes over with its first claim, not before"
    assert path.read_bytes() == before
    assert state.is_interrupted(interrupted.unit_id, "s2")
    assert not state.is_interrupted(interrupted.unit_id, "s1")
    assert not state.is_interrupted(interrupted.unit_id), "an observer sides with the active one"
    assert not state.is_interrupted(done.unit_id, "s2")
    assert state.interrupted("s2") == [interrupted]
    assert state.interrupted() == []
    assert old.runnable(3) == [fresh, failed]
    assert new.runnable(3) == [fresh, interrupted, failed]
    # Interrupted units are runnable whatever the attempt limit; failed ones are not.
    assert new.runnable(1) == [fresh, interrupted]
    assert state.runnable(1, "s2") == [fresh, interrupted]

    claim = new.claim(interrupted.unit_id)
    assert claim.attempt == 2, "the interrupted attempt counts"
    record = new.get(interrupted.unit_id)
    assert (record.state, record.attempts, record.session) == (RUNNING, 2, "s2")
    assert new.state().sessions == ("s1", "s2")
    assert new.state().active_session == "s2"
    new.complete(interrupted.unit_id, "second time lucky")
    assert [r["type"] for r in records_of(path) if r.get("unit_id") == interrupted.unit_id] == [
        "unit",
        "claim",
        "claim",
        "done",
    ]


def test_a_superseded_session_cannot_claim_but_can_finish_what_it_holds(path: Path) -> None:
    old = open_journal(path, "s1")
    held, stolen, later, extra, last = units = make_units(5)
    old.register(units, "plan")
    old.claim(held.unit_id)
    old.claim(stolen.unit_id)

    new = open_journal(path, "s2")
    assert old.claim(later.unit_id).attempt == 1, "s2 has not claimed yet, so s1 still owns the run"
    assert new.claim(extra.unit_id).attempt == 1

    for call in (
        lambda: old.claim(last.unit_id),
        lambda: old.claim_next(3),
        lambda: old.runnable(3),
        lambda: old.register(make_units(1, "more"), "plan"),
    ):
        with pytest.raises(SessionSupersededError, match="superseded by session 's2'"):
            call()
    assert old.state().active_session == "s2", "reading the state is always allowed"

    old.complete(held.unit_id, "finished by the old session")
    assert new.get(held.unit_id).state is DONE

    assert new.claim(stolen.unit_id).attempt == 2
    for call in (
        lambda: old.complete(stolen.unit_id, "too late"),
        lambda: old.fail(stolen.unit_id, "too late", True),
    ):
        with pytest.raises(StaleClaimError, match="claimed by session 's2'") as caught:
            call()
        assert isinstance(caught.value, InvalidTransitionError)
        assert caught.value.state is RUNNING
    # ... and the new session cannot finish a unit it has not claimed.
    with pytest.raises(StaleClaimError, match="claimed by session 's1'"):
        new.complete(later.unit_id, "not mine")
    old.fail(later.unit_id, "old session gives up", True)
    new.complete(stolen.unit_id, "finished by the new session")

    done = [record for record in records_of(path) if record["type"] == "done"]
    assert [(record["unit_id"], record["session"]) for record in done] == [
        (held.unit_id, "s1"),
        (stolen.unit_id, "s2"),
    ]
    # A session id can never come back once superseded.
    revenant = open_journal(path, "s1")
    with pytest.raises(SessionSupersededError):
        revenant.claim_next(3)
    assert same_state(revenant.state(), replay_journal(path, strict=True))


def test_new_session_ids_are_unique_and_sortable() -> None:
    ids = [new_session_id() for _ in range(200)]
    assert len(set(ids)) == 200
    assert all(re.fullmatch(rf"\d{{8}}T\d{{6}}Z-{os.getpid()}-[0-9a-f]{{8}}", item) for item in ids)
    # The id starts with its UTC creation time (YYYYMMDDTHHMMSS), so ids sort by start time.
    now = utc_timestamp().replace("-", "").replace(":", "")
    assert ids[0][:15] <= ids[-1][:15] <= now[:15]


# --------------------------------------------------------------------------- file format


def test_every_line_is_checksummed_sequenced_ascii_json(path: Path) -> None:
    journal = open_journal(path)
    units = make_units(2)
    journal.register(units, "plan")
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id, {"text": "caf\xe9"})
    journal.claim(units[1].unit_id)
    journal.fail(units[1].unit_id, "boom", True)
    raw = path.read_bytes()
    assert raw.isascii()
    assert raw.endswith(b"\n")
    lines = raw.split(b"\n")[:-1]
    assert len(lines) == 9
    for number, line in enumerate(lines):
        record = json.loads(line)
        assert list(record)[:3] == ["seq", "ts", "type"]
        assert list(record)[-1] == "sum"
        assert record["seq"] == number
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", record["ts"])
        # The documented checksum: SHA-256 of the line without its ,"sum":"..." member.
        body, separator, trailer = line.rpartition(b',"sum":"')
        assert separator
        assert trailer == record["sum"].encode() + b'"}'
        assert record["sum"] == hashlib.sha256(body + b"}").hexdigest()[:16]
    assert [json.loads(line)["type"] for line in lines] == [
        "journal",
        "plan",
        "unit",
        "unit",
        "session",
        "claim",
        "done",
        "claim",
        "fail",
    ]
    parsed = records_of(path)
    assert all("sum" not in record for record in parsed)
    assert parsed[4] == {
        "seq": 4,
        "ts": parsed[4]["ts"],
        "type": "session",
        "session": "s1",
        "pid": os.getpid(),
    }
    assert parsed[5] == {
        "seq": 5,
        "ts": parsed[5]["ts"],
        "type": "claim",
        "unit_id": units[0].unit_id,
        "session": "s1",
        "attempt": 1,
        "pid": os.getpid(),
    }


def test_every_transition_is_one_write_followed_by_fsync(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = RunJournal(path, "s1")
    units = make_units(30)
    writes: list[bytes] = []
    syncs: list[int] = []
    opens: list[int] = []
    order: list[str] = []
    real_write, real_fsync, real_open = os.write, os.fsync, os.open

    def spy_write(fd: int, data: Any) -> int:
        writes.append(bytes(data))
        order.append("write")
        return real_write(fd, data)

    def spy_fsync(fd: int) -> None:
        syncs.append(fd)
        order.append("fsync")
        real_fsync(fd)

    def spy_open(name: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if os.fspath(name) == str(path) and flags & os.O_ACCMODE != os.O_RDONLY:
            opens.append(flags)
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "fsync", spy_fsync)
    monkeypatch.setattr(os, "open", spy_open)

    def measure(action: Callable[[], Any]) -> tuple[int, int, list[str]]:
        writes.clear()
        syncs.clear()
        order.clear()
        action()
        return len(writes), len(syncs), list(order)

    assert measure(lambda: journal.register(units, "plan")) == (
        1,
        2,
        ["write", "fsync", "fsync"],
    ), "one write for the whole registration; the new file's directory entry is synced too"
    assert writes[0].count(b"\n") == 32
    assert measure(lambda: journal.register(units, "plan")) == (0, 0, [])
    assert measure(lambda: journal.claim(units[0].unit_id)) == (1, 1, ["write", "fsync"])
    assert writes[0].count(b"\n") == 2, "the session record and the claim travel together"
    assert measure(lambda: journal.complete(units[0].unit_id, 1)) == (1, 1, ["write", "fsync"])
    assert measure(lambda: journal.complete(units[0].unit_id, 1)) == (0, 0, [])
    assert measure(lambda: journal.claim_next(2)) == (1, 1, ["write", "fsync"])
    assert measure(lambda: journal.fail(units[1].unit_id, "x", True)) == (1, 1, ["write", "fsync"])
    assert measure(lambda: journal.runnable(2)) == (0, 0, [])
    assert measure(journal.state) == (0, 0, [])
    monkeypatch.undo()
    assert opens
    assert all(flags & os.O_APPEND for flags in opens)
    assert replay_journal(path, strict=True).records == 37


def test_fsync_can_be_turned_off(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    syncs: list[int] = []
    monkeypatch.setattr(os, "fsync", syncs.append)
    journal = RunJournal(path, "s1", fsync=False)
    units = make_units(2)
    journal.register(units, "plan")
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id)
    assert syncs == []


def test_transitions_hold_the_file_lock_and_reads_do_not_need_it(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = RunJournal(path, "s1", fsync=False, lock_timeout=0.1)
    units = make_units(3)
    lock_path = path.with_name("journal.jsonl.lock")
    observed: list[bool] = []
    real_write_all = checkpoint.write_all

    def checking_write_all(fd: int, data: bytes) -> None:
        probe = os.open(lock_path, os.O_RDWR)
        try:
            observed.append(not lock_descriptor(probe, blocking=False))
        finally:
            os.close(probe)
        real_write_all(fd, data)

    monkeypatch.setattr(checkpoint, "write_all", checking_write_all)
    journal.register(units, "plan")
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id)
    journal.claim(units[1].unit_id)
    journal.fail(units[1].unit_id, "x", True)
    assert observed == [True] * 5
    monkeypatch.undo()

    before = path.read_bytes()
    with file_lock(lock_path):
        # Readers never block on the writers' lock ...
        assert journal.state().counts()[DONE] == 1
        assert journal.runnable(2) == [units[2], units[1]]
        assert journal.get(units[0].unit_id).state is DONE
        assert replay_journal(path, strict=True).records == 10
        # ... and writers give up cleanly when it stays busy.
        for call in (
            lambda: journal.claim(units[2].unit_id),
            lambda: journal.claim_next(2),
            lambda: journal.register(make_units(1, "new"), "plan"),
        ):
            with pytest.raises(LockTimeoutError):
                call()
    assert path.read_bytes() == before
    assert journal.claim(units[2].unit_id).attempt == 1


# --------------------------------------------------------------------------- torn final line


def build_sample(path: Path) -> list[bytes]:
    """A ten-line journal: header, plan, three units, session, claim, done, claim, fail."""
    journal = open_journal(path, "s1")
    units = make_units(3)
    journal.register(units, "plan-1")
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id, {"ok": True})
    journal.claim(units[1].unit_id)
    journal.fail(units[1].unit_id, "boom", True)
    lines = path.read_bytes().splitlines(keepends=True)
    assert len(lines) == 10
    return lines


def encoded(seq: int, **body: Any) -> bytes:
    """A correctly checksummed journal line with arbitrary content."""
    return checkpoint._encode_line({"seq": seq, "ts": utc_timestamp(), **body})


TORN_TAILS = {
    "cut-record": lambda units: encoded(10, type="claim", unit_id=units[2].unit_id)[:40],
    "one-byte": lambda units: b"{",
    "valid-line-without-newline": lambda units: encoded(
        10, type="claim", unit_id=units[2].unit_id, session="s1", attempt=1, pid=1
    )[:-1],
    "binary": lambda units: b"\x00\x00\xff\xfe",
    "long": lambda units: b"z" * 70_000,
}


@pytest.mark.parametrize("kind", TORN_TAILS)
def test_one_torn_final_line_is_tolerated_and_repaired_by_the_next_writer(
    path: Path, kind: str
) -> None:
    lines = build_sample(path)
    units = make_units(3)
    intact = b"".join(lines)
    expected = replay_journal(path, strict=True)
    torn = TORN_TAILS[kind](units)
    assert b"\n" not in torn
    path.write_bytes(intact + torn)

    # Replay ignores the torn line; strict replay reports it.
    assert same_state(replay_journal(path), expected)
    assert len(list(read_journal(path))) == 10
    with pytest.raises(JournalCorruptError, match="torn write") as caught:
        replay_journal(path, strict=True)
    assert caught.value.line == 11
    with pytest.raises(JournalCorruptError, match="torn write"):
        list(read_journal(path, strict=True))

    # A resuming session opens the journal, and reading it changes nothing.
    journal = open_journal(path, "s2")
    assert same_state(journal.state(), expected)
    assert journal.runnable(3) == [units[2], units[1]]
    assert path.read_bytes() == intact + torn

    # The first write removes the fragment and says so; committed lines are untouched.
    assert journal.claim(units[2].unit_id).attempt == 1
    repaired = path.read_bytes()
    assert repaired.startswith(intact)
    assert repaired.endswith(b"\n")
    tail = records_of(path)[10:]
    assert [record["type"] for record in tail] == ["repair", "session", "claim"]
    assert tail[0]["dropped_bytes"] == len(torn)
    assert tail[0]["dropped_preview"] == torn[:256].decode("ascii", "backslashreplace")
    assert [record["seq"] for record in tail] == [10, 11, 12]
    final = replay_journal(path, strict=True)
    assert same_state(journal.state(), final)
    assert final.units[units[2].unit_id].state is RUNNING
    assert final.units[units[0].unit_id] == expected.units[units[0].unit_id]


def test_a_journal_that_is_only_a_torn_header_starts_cleanly(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"seq":0,"ts":"2026-12-05T00:00:0')
    assert replay_journal(path).records == 0
    journal = open_journal(path)
    assert journal.state().records == 0
    journal.register(make_units(1), "plan")
    assert [record["type"] for record in records_of(path)] == ["journal", "repair", "plan", "unit"]
    assert records_of(path)[1]["dropped_bytes"] == 33


def test_a_failed_write_is_not_applied_and_the_next_transition_repairs_it(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = open_journal(path)
    units = make_units(3)
    journal.register(units, "plan")
    before = path.read_bytes()
    real_write = os.write
    calls: list[int] = []

    def failing_write(fd: int, data: Any) -> int:
        calls.append(len(data))
        if len(calls) == 1:
            # The disk fills up after the session record and part of the claim record.
            chunk = bytes(data)
            return real_write(fd, chunk[: chunk.index(b"\n") + 20])
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "write", failing_write)
    with pytest.raises(OSError, match="No space left on device"):
        journal.claim(units[0].unit_id)
    monkeypatch.undo()

    on_disk = path.read_bytes()
    assert on_disk.startswith(before)
    assert not on_disk.endswith(b"\n")
    # The session record is committed, the claim is not: the unit is still pending.
    replayed = replay_journal(path)
    assert replayed.sessions == ("s1",)
    assert replayed.units[units[0].unit_id].state is PENDING
    assert same_state(journal.state(), replayed)
    assert journal.runnable(1) == units

    assert journal.claim(units[0].unit_id).attempt == 1
    assert [record["type"] for record in records_of(path)][5:] == ["session", "repair", "claim"]
    assert same_state(journal.state(), replay_journal(path, strict=True))


def test_a_repair_is_recorded_even_if_the_operation_is_then_refused(path: Path) -> None:
    build_sample(path)
    units = make_units(3)
    with path.open("ab") as handle:
        handle.write(b"torn")
    journal = open_journal(path, "s1")
    with pytest.raises(InvalidTransitionError):
        journal.claim(units[0].unit_id)
    assert [record["type"] for record in records_of(path)][-1] == "repair"
    assert replay_journal(path, strict=True).records == 11


def test_a_registration_cut_short_by_the_kernel_is_completed_on_resume(tmp_path: Path) -> None:
    # A real partial write: the child's file-size limit makes the kernel accept only the
    # first part of the single write that carries the whole registration.
    helper = WORKER.with_name("disk_full.py")
    units = [WorkUnit({"unit": index}) for index in range(100)]
    torn_tails = 0
    for limit in (5000, 5001):
        journal_path = tmp_path / f"limit-{limit}" / "journal.jsonl"
        completed = subprocess.run(
            [sys.executable, str(helper), "journal", str(journal_path), str(limit), "100"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert completed.returncode == 3, completed.stderr
        raw = journal_path.read_bytes()
        assert len(raw) == limit
        torn = not raw.endswith(b"\n")
        torn_tails += torn

        partial = replay_journal(journal_path)
        assert partial.plan_hash == "plan"
        registered = len(partial.units)
        assert 0 < registered < 100
        assert list(partial.units) == [unit.unit_id for unit in units[:registered]]
        if torn:
            with pytest.raises(JournalCorruptError, match="torn write"):
                replay_journal(journal_path, strict=True)

        resumed = RunJournal(journal_path, "resumed-session")
        assert resumed.register(units, "plan") == 100 - registered
        final = replay_journal(journal_path, strict=True)
        assert list(final.units) == [unit.unit_id for unit in units]
        kinds = Counter(record["type"] for record in records_of(journal_path))
        assert kinds == {"journal": 1, "plan": 1, "unit": 100, "repair": int(torn)}
        assert journal_path.read_bytes().startswith(raw[: raw.rindex(b"\n") + 1])
    assert torn_tails >= 1, "at most one of two adjacent limits can fall on a line boundary"


# --------------------------------------------------------------------------- corruption


def assert_corrupt(path: Path, line: int, fragment: str = "") -> None:
    """Every way of reading the journal must report the damaged line, not skip it."""
    readers: list[Callable[[], Any]] = [
        lambda: replay_journal(path),
        lambda: replay_journal(path, strict=True),
        lambda: list(read_journal(path)),
        lambda: open_journal(path, "inspector"),
    ]
    for reader in readers:
        with pytest.raises(JournalCorruptError) as caught:
            reader()
        assert caught.value.line == line, str(caught.value)
        assert caught.value.path == path
        assert f"{path}: line {line}: " in str(caught.value)
        assert fragment in caught.value.reason
    survivors = []
    with pytest.raises(JournalCorruptError):
        for record in read_journal(path):
            survivors.append(record["seq"])
    assert survivors == list(range(line - 1)), "records before the damage are still delivered"


def damage_garbage(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[3] = b"this is not a journal line\n"
    return lines, 4, "does not end with a checksum"


def damage_flipped_byte(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    assert b'"attempt":1' in lines[6]
    lines[6] = lines[6].replace(b'"attempt":1', b'"attempt":2')
    json.loads(lines[6])  # still perfectly valid JSON
    return lines, 7, "checksum mismatch"


def damage_edited_result(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    assert b'"ok":true' in lines[7]
    lines[7] = lines[7].replace(b'"ok":true', b'"ok":null')
    return lines, 8, "checksum mismatch"


def damage_deleted_line(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    del lines[4]
    return lines, 5, "expected seq 4, found 5"


def damage_duplicated_line(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines.insert(8, lines[7])
    return lines, 9, "expected seq 8, found 7"


def damage_swapped_lines(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[2], lines[3] = lines[3], lines[2]
    return lines, 3, "expected seq 2, found 3"


def damage_blank_line(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines.insert(5, b"\n")
    return lines, 6, "does not end with a checksum"


def damage_cut_line(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[8] = lines[8][: len(lines[8]) // 2] + b"\n"
    return lines, 9, "does not end with a checksum"


def damage_last_line_terminated(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[9] = lines[9][:25] + b"\n"
    return lines, 10, "does not end with a checksum"


def damage_first_line(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[0] = b"{}\n"
    return lines, 1, "does not end with a checksum"


def damage_nul_bytes(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    lines[5] = b"\x00" * len(lines[5][:-1]) + b"\n"
    return lines, 6, "does not end with a checksum"


def damage_removed_header(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    del lines[0]
    return lines, 1, "expected seq 0, found 1"


def damage_checksum_only(lines: list[bytes]) -> tuple[list[bytes], int, str]:
    stored = json.loads(lines[4])["sum"].encode()
    lines[4] = lines[4].replace(stored, b"0123456789abcdef")
    return lines, 5, "checksum mismatch"


DAMAGE = [
    damage_garbage,
    damage_flipped_byte,
    damage_edited_result,
    damage_deleted_line,
    damage_duplicated_line,
    damage_swapped_lines,
    damage_blank_line,
    damage_cut_line,
    damage_last_line_terminated,
    damage_first_line,
    damage_nul_bytes,
    damage_removed_header,
    damage_checksum_only,
]


@pytest.mark.parametrize("damage", DAMAGE, ids=lambda function: function.__name__)
def test_a_damaged_line_is_reported_never_skipped(path: Path, damage: Any) -> None:
    lines, line, fragment = damage(build_sample(path))
    path.write_bytes(b"".join(lines))
    assert_corrupt(path, line, fragment)


def impossible_records(units: list[WorkUnit]) -> dict[str, tuple[list[dict[str, Any]], str]]:
    """Well-formed, correctly checksummed records that cannot follow the sample journal."""
    first, second, third = (unit.unit_id for unit in units)
    claim_third = {"type": "claim", "unit_id": third, "session": "s1", "attempt": 1, "pid": 1}
    return {
        "done-without-claim": (
            [{"type": "done", "unit_id": third, "session": "s1", "attempt": 1, "result": 1}],
            "the unit is pending",
        ),
        "fail-without-claim": (
            [
                {
                    "type": "fail",
                    "unit_id": third,
                    "session": "s1",
                    "attempt": 1,
                    "error": "x",
                    "retryable": True,
                }
            ],
            "the unit is pending",
        ),
        "claim-wrong-attempt": (
            [{**claim_third, "attempt": 5}],
            "claim has attempt 5, expected 1",
        ),
        "claim-by-unknown-session": (
            [{**claim_third, "session": "ghost"}],
            "not the active session",
        ),
        "claim-of-done-unit": (
            [{"type": "claim", "unit_id": first, "session": "s1", "attempt": 2, "pid": 1}],
            "claim of a unit that is done",
        ),
        "double-claim": (
            [claim_third, {**claim_third, "attempt": 2}],
            "claim of a unit that is running",
        ),
        "claim-after-permanent-failure": (
            [
                {"type": "claim", "unit_id": second, "session": "s1", "attempt": 2, "pid": 1},
                {
                    "type": "fail",
                    "unit_id": second,
                    "session": "s1",
                    "attempt": 2,
                    "error": "x",
                    "retryable": False,
                },
                {"type": "claim", "unit_id": second, "session": "s1", "attempt": 3, "pid": 1},
            ],
            "claim of a unit that is failed",
        ),
        "done-by-another-session": (
            [
                claim_third,
                {"type": "done", "unit_id": third, "session": "s2", "attempt": 1, "result": 1},
            ],
            "by session 's2'",
        ),
        "done-with-wrong-attempt": (
            [
                claim_third,
                {"type": "done", "unit_id": third, "session": "s1", "attempt": 2, "result": 1},
            ],
            "for attempt 2",
        ),
        "done-twice": (
            [{"type": "done", "unit_id": first, "session": "s1", "attempt": 1, "result": 1}],
            "the unit is done",
        ),
        "fail-of-done-unit": (
            [
                {
                    "type": "fail",
                    "unit_id": first,
                    "session": "s1",
                    "attempt": 1,
                    "error": "x",
                    "retryable": True,
                }
            ],
            "the unit is done",
        ),
        "unit-registered-twice": (
            [{"type": "unit", "unit_id": first, "payload": units[0].payload}],
            "registered twice",
        ),
        "unit-id-mismatch": (
            [{"type": "unit", "unit_id": "0" * 64, "payload": {"x": 1}}],
            "does not match its payload",
        ),
        "unit-without-payload": ([{"type": "unit", "unit_id": "0" * 64}], "has no payload"),
        "unknown-unit": (
            [{"type": "claim", "unit_id": "f" * 64, "session": "s1", "attempt": 1, "pid": 1}],
            "unknown unit",
        ),
        "unknown-type": ([{"type": "mystery"}], "unknown record type 'mystery'"),
        "missing-type": ([{"note": "no type"}], "unknown record type None"),
        "second-header": ([{"type": "journal", "format": 1}], "second journal header"),
        "session-twice": ([{"type": "session", "session": "s1", "pid": 1}], "starts twice"),
        "claim-without-attempt": (
            [{"type": "claim", "unit_id": third, "session": "s1", "pid": 1}],
            "needs a int field 'attempt'",
        ),
        "attempt-as-text": ([{**claim_third, "attempt": "1"}], "needs a int field 'attempt'"),
        "attempt-as-bool": ([{**claim_third, "attempt": True}], "needs a int field 'attempt'"),
        "retryable-as-text": (
            [
                claim_third,
                {
                    "type": "fail",
                    "unit_id": third,
                    "session": "s1",
                    "attempt": 1,
                    "error": "x",
                    "retryable": "yes",
                },
            ],
            "needs a bool field 'retryable'",
        ),
        "error-not-text": (
            [
                claim_third,
                {
                    "type": "fail",
                    "unit_id": third,
                    "session": "s1",
                    "attempt": 1,
                    "error": 5,
                    "retryable": True,
                },
            ],
            "needs a str field 'error'",
        ),
        "done-without-result": (
            [claim_third, {"type": "done", "unit_id": third, "session": "s1", "attempt": 1}],
            "has no result",
        ),
        "plan-without-hash": ([{"type": "plan"}], "needs a str field 'plan_hash'"),
    }


@pytest.mark.parametrize("case", sorted(impossible_records(make_units(3))))
def test_an_impossible_record_is_corruption_even_with_a_valid_checksum(
    path: Path, case: str
) -> None:
    lines = build_sample(path)
    bodies, fragment = impossible_records(make_units(3))[case]
    for offset, body in enumerate(bodies):
        lines.append(encoded(10 + offset, **body))
    path.write_bytes(b"".join(lines))
    assert_corrupt(path, len(lines), fragment)
    # Without the final record the journal is fine, so it really is that record.
    path.write_bytes(b"".join(lines[:-1]))
    assert replay_journal(path, strict=True).records == len(lines) - 1


def test_a_valid_checksum_does_not_excuse_bad_json_or_a_non_canonical_payload(path: Path) -> None:
    lines = build_sample(path)

    def sealed(body: bytes) -> bytes:
        checksum = hashlib.sha256(body).hexdigest()[:16].encode()
        return body[:-1] + b',"sum":"' + checksum + b'"}\n'

    path.write_bytes(b"".join(lines) + sealed(b'{"seq":10,"type":"repair",oops}'))
    assert_corrupt(path, 11, "not valid JSON")
    # Python's JSON parser accepts the NaN token, canonical JSON does not.
    unit = b'{"seq":10,"ts":"t","type":"unit","unit_id":"' + b"0" * 64 + b'","payload":NaN}'
    path.write_bytes(b"".join(lines) + sealed(unit))
    assert_corrupt(path, 11, "not canonical JSON")
    path.write_bytes(b"".join(lines) + sealed(b'{"seq":10,"ts":"t","type":"repair"}'))
    assert replay_journal(path, strict=True).records == 11


def test_wrong_sequence_number_with_a_valid_checksum_is_corruption(path: Path) -> None:
    lines = build_sample(path)
    path.write_bytes(b"".join(lines) + encoded(99, type="repair", dropped_bytes=0))
    assert_corrupt(path, 11, "expected seq 10, found 99")
    path.write_bytes(b"".join(lines) + encoded(True, type="repair"))  # type: ignore[arg-type]
    assert_corrupt(path, 11, "expected seq 10")


def test_header_must_be_first_and_of_a_known_format(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_bytes(encoded(0, type="journal", format=2))
    assert_corrupt(path, 1, "unsupported journal format 2")
    path.write_bytes(encoded(0, type="plan", plan_hash="p", session="s"))
    assert_corrupt(path, 1, "first record is not a journal header")
    path.write_bytes(encoded(0, type="journal", format=1))
    assert replay_journal(path, strict=True).records == 1


def test_a_live_journal_notices_damage_that_happens_later(path: Path) -> None:
    lines = build_sample(path)
    units = make_units(3)

    # Garbage appended by something else: line 11.
    journal = open_journal(path, "s1")
    with path.open("ab") as handle:
        handle.write(b"garbage that is newline-terminated\n")
    for call in (
        journal.state,
        lambda: journal.runnable(2),
        lambda: journal.claim(units[2].unit_id),
    ):
        with pytest.raises(JournalCorruptError) as caught:
            call()
        assert caught.value.line == 11

    # The file shrinks below what was already replayed.
    path.write_bytes(b"".join(lines))
    journal = open_journal(path, "s1")
    with path.open("r+b") as handle:
        handle.truncate(len(b"".join(lines[:6])))
    for call in (journal.state, lambda: journal.claim(units[2].unit_id)):
        with pytest.raises(JournalCorruptError, match="shrank") as caught:
            call()
        assert caught.value.line == 0

    # The file is replaced by a different journal (longer, so it has not "shrunk").
    path.write_bytes(b"".join(lines))
    journal = open_journal(path, "s1")
    other_path = path.with_name("other.jsonl")
    other = open_journal(other_path, "s1")
    other.register(make_units(12, "other"), "other-plan")
    assert other_path.stat().st_size > path.stat().st_size
    other_path.replace(path)
    for call in (journal.state, lambda: journal.claim(units[2].unit_id)):
        with pytest.raises(JournalCorruptError, match="replaced or rewritten") as caught:
            call()
        assert caught.value.line == 0

    # A record that was already replayed is edited in place.
    path.write_bytes(b"".join(lines))
    journal = open_journal(path, "s1")
    path.write_bytes(b"".join(lines).replace(b'"error":"boom"', b'"error":"bang"'))
    for call in (journal.state, lambda: journal.claim(units[2].unit_id)):
        with pytest.raises(JournalCorruptError, match="replaced or rewritten"):
            call()

    # The file disappears; a writer that recreates it finds it empty.
    path.write_bytes(b"".join(lines))
    journal = open_journal(path, "s1")
    path.unlink()
    with pytest.raises(JournalCorruptError, match="disappeared"):
        journal.state()
    with pytest.raises(JournalCorruptError, match="shrank"):
        journal.claim(units[2].unit_id)


def test_a_byte_identical_copy_of_the_journal_is_the_same_journal(path: Path) -> None:
    # Restoring a backup or moving the file aside and back must not confuse a live object:
    # what identifies the journal is its content, not its inode.
    lines = build_sample(path)
    units = make_units(3)
    journal = open_journal(path, "s1")
    copy_path = path.with_name("copy.jsonl")
    copy_path.write_bytes(b"".join(lines))
    copy_path.replace(path)
    assert journal.state().records == 10
    assert journal.claim(units[2].unit_id).attempt == 1
    assert same_state(journal.state(), replay_journal(path, strict=True))
    assert replay_journal(path).records == 11


def test_a_write_in_progress_is_never_reported_as_damage(path: Path) -> None:
    build_sample(path)
    units = make_units(3)
    expected = replay_journal(path, strict=True)
    journal = open_journal(path, "s1")
    lock_path = path.with_name("journal.jsonl.lock")
    line = encoded(10, type="claim", unit_id=units[2].unit_id, session="s1", attempt=1, pid=7)
    half_written = threading.Event()
    finish = threading.Event()

    def slow_writer() -> None:
        with file_lock(lock_path), path.open("ab") as handle:
            handle.write(line[:30])
            handle.flush()
            half_written.set()
            assert finish.wait(timeout=60)
            handle.write(line[30:])

    writer = threading.Thread(target=slow_writer)
    writer.start()
    try:
        assert half_written.wait(timeout=60)
        # Tolerant readers take no lock and see the journal as it was before the write.
        assert same_state(replay_journal(path), expected)
        assert same_state(journal.state(), expected)
        assert writer.is_alive()
        # A strict reader waits for the writers' lock before it would call the line torn.
        threading.Timer(0.1, finish.set).start()
        after = replay_journal(path, strict=True)
    finally:
        finish.set()
        writer.join()
    assert after.records == 11
    assert after.units[units[2].unit_id].state is RUNNING
    assert same_state(journal.state(), after)


def test_damage_seen_without_the_lock_is_confirmed_with_it(path: Path) -> None:
    lines = build_sample(path)
    healthy = b"".join(lines)
    expected = replay_journal(path, strict=True)
    journal = open_journal(path, "s1")
    lock_path = path.with_name("journal.jsonl.lock")
    visible = threading.Event()
    finish = threading.Event()

    def repairing_writer() -> None:
        # Someone holding the writers' lock passes through a state that looks damaged, and
        # leaves behind nothing worse than an unfinished line.
        with file_lock(lock_path):
            with path.open("ab") as handle:
                handle.write(b"this would be corruption if it stayed\n")
            visible.set()
            assert finish.wait(timeout=60)
            with path.open("r+b") as handle:
                handle.truncate(len(healthy))
                handle.seek(0, os.SEEK_END)
                handle.write(b'{"seq":10,"ts":"unfinished')

    for reader in (journal.state, lambda: replay_journal(path), lambda: list(read_journal(path))):
        visible.clear()
        finish.clear()
        writer = threading.Thread(target=repairing_writer)
        writer.start()
        try:
            assert visible.wait(timeout=60)
            threading.Timer(0.1, finish.set).start()
            result = reader()
        finally:
            finish.set()
            writer.join()
        if isinstance(result, JournalState):
            assert same_state(result, expected)
        else:
            assert len(result) == 10

    # If the damage is still there once the lock is free, it is real.
    with path.open("ab") as handle:
        handle.write(b"this is corruption because it stays\n")
    with pytest.raises(JournalCorruptError):
        journal.state()
    # If the lock never becomes free, the reader says so instead of guessing.
    with file_lock(lock_path), pytest.raises(LockTimeoutError):
        replay_journal(path, lock_timeout=0.1)
    # If no lock file can be created, the reader reports what it saw.
    frozen = path.parent / "frozen"
    frozen.mkdir()
    (frozen / "journal.jsonl").write_bytes(path.read_bytes())
    frozen.chmod(0o555)
    try:
        with pytest.raises(JournalCorruptError) as caught:
            replay_journal(frozen / "journal.jsonl")
        assert caught.value.line == 11
    finally:
        frozen.chmod(0o755)


def test_reading_a_missing_journal(path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        replay_journal(path)
    with pytest.raises(FileNotFoundError):
        next(read_journal(path))
    journal = open_journal(path)
    assert journal.state().records == 0
    assert journal.runnable(1) == []
    assert journal.claim_next(1) is None
    assert path.read_bytes() == b"", (
        "a claim attempt on an empty journal creates only an empty file"
    )
    assert replay_journal(path, strict=True).records == 0
    assert (journal.path, journal.session_id) == (path, "s1")
    assert "journal.jsonl" in repr(journal)


# --------------------------------------------------------------------------- pickling


def test_journal_and_errors_can_be_pickled(path: Path) -> None:
    journal = open_journal(path, "shared")
    units = make_units(2)
    journal.register(units, "plan")
    journal.claim(units[0].unit_id)
    for clone in (pickle.loads(pickle.dumps(journal)), copy.copy(journal), copy.deepcopy(journal)):
        assert (clone.path, clone.session_id) == (path, "shared")
        assert same_state(clone.state(), journal.state())
    clone = pickle.loads(pickle.dumps(journal))
    clone.complete(units[0].unit_id, "by the clone")
    assert journal.get(units[0].unit_id).result == "by the clone"

    errors = [
        JournalCorruptError(path, 3, "bad"),
        PlanMismatchError("a", "b"),
        InvalidTransitionError("u" * 64, RUNNING, "nope"),
        StaleClaimError("u" * 64, RUNNING, "stale"),
        ResultConflictError("conflict"),
        SessionSupersededError("superseded"),
        UnknownUnitError("unknown"),
    ]
    for error in errors:
        revived = pickle.loads(pickle.dumps(error))
        assert type(revived) is type(error)
        assert str(revived) == str(error)
        assert isinstance(revived, JournalError)
    assert pickle.loads(pickle.dumps(errors[0])).line == 3
    assert pickle.loads(pickle.dumps(errors[2])).state is RUNNING


def test_snapshots_claims_and_records_can_be_copied_and_pickled(path: Path) -> None:
    journal = open_journal(path)
    units = make_units(3)
    journal.register(units, "plan")
    claim = journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id, {"nested": [1, {"deep": None}]})
    journal.claim(units[1].unit_id)
    journal.fail(units[1].unit_id, "boom", True)
    state = journal.state()
    for clone in (pickle.loads(pickle.dumps(state)), copy.copy(state), copy.deepcopy(state)):
        assert clone == state
        assert same_state(clone, state)
        assert clone.runnable(2) == state.runnable(2) == [units[2], units[1]]
        with pytest.raises(TypeError):
            clone.units["x"] = None  # type: ignore[index]
    assert pickle.loads(pickle.dumps(claim)) == claim
    record = state.units[units[0].unit_id]
    assert pickle.loads(pickle.dumps(record)) == record
    # A snapshot built by hand is detached from the mapping it was given.
    source = dict(state.units)
    manual = JournalState(plan_hash="p", units=source, sessions=["s1"], records=1)  # type: ignore[arg-type]
    source.clear()
    assert len(manual.units) == 3
    assert manual.sessions == ("s1",)
    assert manual.active_session == "s1"


# --------------------------------------------------------------------------- fork


def test_a_changed_process_id_keeps_the_journal_usable(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a fork() looks like to the object; the real thing is tested with a child process below.
    journal = open_journal(path)
    units = make_units(2)
    journal.register(units, "plan")
    journal.claim(units[0].unit_id)
    inherited_mutex = journal._mutex
    monkeypatch.setattr(os, "getpid", lambda: 4_000_000)
    assert journal.runnable(1) == [units[1]]
    assert journal._mutex is not inherited_mutex, "a lock copied by fork() may be stuck"
    assert journal.claim(units[1].unit_id).attempt == 1
    claims = [record for record in records_of(path) if record["type"] == "claim"]
    assert [record["pid"] for record in claims][1] == 4_000_000


def test_a_journal_object_works_on_both_sides_of_a_fork(path: Path) -> None:
    helper = WORKER.with_name("journal_fork.py")
    completed = subprocess.run(
        [sys.executable, str(helper), str(path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["child_ok"] is True
    final = replay_journal(path, strict=True)
    by_index = {record.unit.payload["unit"]: record for record in final.units.values()}
    assert [by_index[index].state for index in range(4)] == [DONE, DONE, DONE, PENDING]
    assert [by_index[index].result["by"] for index in range(3)] == ["parent", "child", "parent"]
    assert final.sessions == ("forked-session",)
    claim_pids = {
        final.units[record["unit_id"]].unit.payload["unit"]: record["pid"]
        for record in records_of(path)
        if record["type"] == "claim"
    }
    assert claim_pids == {0: report["parent"], 1: report["child"], 2: report["parent"]}


# --------------------------------------------------------------------------- threads


def test_threads_sharing_one_journal_never_claim_a_unit_twice(path: Path) -> None:
    journal = open_journal(path)
    units = make_units(200)
    journal.register(units, "plan")
    claimed: list[list[str]] = [[] for _ in range(8)]

    def worker(mine: list[str]) -> None:
        while (claim := journal.claim_next(1)) is not None:
            mine.append(claim.unit_id)
            journal.complete(claim.unit_id, claim.payload["trial"])

    threads = [threading.Thread(target=worker, args=(mine,)) for mine in claimed]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    everything = [unit_id for mine in claimed for unit_id in mine]
    assert sorted(everything) == sorted(unit.unit_id for unit in units)
    final = replay_journal(path, strict=True)
    assert final.all_done
    assert all(record.attempts == 1 for record in final.units.values())


def test_exactly_one_of_two_simultaneous_claims_wins(path: Path) -> None:
    units = make_units(60)
    open_journal(path, "shared").register(units, "plan")
    contenders = [open_journal(path, "shared") for _ in range(3)]
    outcomes: dict[str, list[str]] = {unit.unit_id: [] for unit in units}
    barrier = threading.Barrier(len(contenders))

    def worker(journal: RunJournal, name: str) -> None:
        for unit in units:
            barrier.wait(timeout=60)
            try:
                journal.claim(unit.unit_id)
            except InvalidTransitionError as error:
                assert error.state is RUNNING
            else:
                outcomes[unit.unit_id].append(name)

    threads = [
        threading.Thread(target=worker, args=(journal, f"contender-{index}"))
        for index, journal in enumerate(contenders)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(len(winners) == 1 for winners in outcomes.values())
    claims = Counter(r["unit_id"] for r in records_of(path) if r["type"] == "claim")
    assert set(claims.values()) == {1}
    assert len(claims) == len(units)


# --------------------------------------------------------------------------- processes


def spawn_worker(journal: Path, session: str, units: int, effects: Path, *options: str) -> Any:
    command = [sys.executable, str(WORKER), str(journal), session, str(units), str(effects)]
    return subprocess.Popen([*command, *options], stderr=subprocess.PIPE, text=True)


def reap(process: Any) -> None:
    if process.poll() is None:
        process.kill()
    process.communicate(timeout=60)


def read_effects(*files: Path) -> list[tuple[str, int, int, int]]:
    effects = []
    for file in files:
        if file.exists():
            for line in file.read_text(encoding="ascii").splitlines():
                kind, index, attempt, pid = line.split()
                effects.append((kind, int(index), int(attempt), int(pid)))
    return effects


def test_resume_after_sigkill_completes_every_unit_exactly_once(tmp_path: Path) -> None:
    journal_path = tmp_path / "run" / "journal.jsonl"
    effects = tmp_path / "effects.log"
    total = 8

    victim = spawn_worker(journal_path, "session-1", total, effects, "--hang-after", "3")
    try:
        wait_for(Path(f"{effects}.hung").exists)
        victim.send_signal(signal.SIGKILL)
        assert victim.wait(timeout=60) == -signal.SIGKILL
    finally:
        reap(victim)

    crashed = replay_journal(journal_path, strict=True)
    assert crashed.counts() == {PENDING: 4, RUNNING: 1, DONE: 3, FAILED: 0}
    assert crashed.sessions == ("session-1",)
    (interrupted,) = crashed.interrupted("session-2")
    assert crashed.units[interrupted.unit_id].attempts == 1
    # The record names the process that held the unit, and that process is gone.
    assert crashed.units[interrupted.unit_id].pid == victim.pid
    with pytest.raises(ProcessLookupError):
        os.kill(victim.pid, 0)
    assert crashed.runnable(1, "session-2")[-1] == interrupted

    resumed = spawn_worker(journal_path, "session-2", total, effects)
    try:
        _, stderr = resumed.communicate(timeout=120)
        assert resumed.returncode == 0, stderr
    finally:
        reap(resumed)

    final = replay_journal(journal_path, strict=True)
    assert final.all_done
    assert len(final.units) == total
    assert final.sessions == ("session-1", "session-2")
    records = records_of(journal_path)
    completions = Counter(record["unit_id"] for record in records if record["type"] == "done")
    assert len(completions) == total
    assert set(completions.values()) == {1}, "every unit is completed exactly once"
    for unit_id, record in final.units.items():
        was_interrupted = unit_id == interrupted.unit_id
        assert record.attempts == (2 if was_interrupted else 1)
        assert record.result == {"square": record.unit.payload["unit"] ** 2}
    assert final.units[interrupted.unit_id].session == "session-2"

    # The side effects agree: finished work was not repeated, only the unit in flight re-ran.
    log = read_effects(effects)
    starts = Counter(index for kind, index, _, _ in log if kind == "start")
    finishes = Counter(index for kind, index, _, _ in log if kind == "done")
    hung = interrupted.payload["unit"]
    assert starts == Counter({index: (2 if index == hung else 1) for index in range(total)})
    assert finishes == Counter(dict.fromkeys(range(total), 1))
    first_run = {index for kind, index, _, pid in log if kind == "done" and pid == victim.pid}
    second_run = {index for kind, index, _, pid in log if kind == "done" and pid == resumed.pid}
    assert len(first_run) == 3
    assert first_run.isdisjoint(second_run)
    assert hung in second_run


def test_kills_at_arbitrary_moments_never_lose_or_duplicate_a_completion(tmp_path: Path) -> None:
    journal_path = tmp_path / "journal.jsonl"
    effects = tmp_path / "effects.log"
    ready = tmp_path / "ready"
    total = 120
    delays = DeterministicRNG(2026, "kill-moments")
    kills = 0

    for round_number in range(8):
        # One millisecond of "work" per unit keeps a full run longer than the longest delay
        # below, so the first rounds are certain to be killed in flight.
        worker = spawn_worker(
            journal_path,
            f"session-{round_number}",
            total,
            effects,
            "--ready",
            str(ready),
            "--work-ms",
            "1",
        )
        try:
            wait_for(lambda worker=worker: ready.exists() or worker.poll() is not None)
            time.sleep(delays.uniform(0.004, 0.09))
            if worker.poll() is None:
                worker.send_signal(signal.SIGKILL)
                kills += 1
            worker.wait(timeout=60)
        finally:
            reap(worker)
        ready.unlink(missing_ok=True)
        # After every crash the journal still replays, and nothing is completed twice.
        state = replay_journal(journal_path)
        done = Counter(r["unit_id"] for r in read_journal(journal_path) if r["type"] == "done")
        assert set(done.values()) <= {1}
        assert len(done) == state.counts()[DONE]
        # Each killed worker was sequential, so it leaves at most one unit running behind it.
        # (Fresh units are claimed before interrupted ones, so these can accumulate.)
        holders = Counter(
            record.session for record in state.units.values() if record.state is RUNNING
        )
        assert set(holders.values()) <= {1}
        assert len(holders) <= kills
        if state.all_done and len(state.units) == total:
            break

    finisher = spawn_worker(journal_path, "session-final", total, effects)
    try:
        _, stderr = finisher.communicate(timeout=120)
        assert finisher.returncode == 0, stderr
    finally:
        reap(finisher)
    assert kills >= 1, "the test never managed to kill a worker in flight"

    final = replay_journal(journal_path, strict=True)
    assert final.all_done
    assert len(final.units) == total
    records = records_of(journal_path)
    done = Counter(record["unit_id"] for record in records if record["type"] == "done")
    claims = Counter(record["unit_id"] for record in records if record["type"] == "claim")
    assert set(done.values()) == {1}
    assert len(done) == total
    for unit_id, record in final.units.items():
        assert record.attempts == claims[unit_id]
        assert record.result == {"square": record.unit.payload["unit"] ** 2}
    assert sum(claims.values()) <= total + kills, "each kill interrupts at most one unit"

    # Work is never started again after it was recorded as done, and no unit's work finished twice.
    log = read_effects(effects)
    finished: set[int] = set()
    for kind, index, _, _ in log:
        if kind == "start":
            assert index not in finished, f"unit {index} was run again after it had finished"
        else:
            finished.add(index)
    assert set(Counter(index for kind, index, _, _ in log if kind == "done").values()) <= {1}


@pytest.mark.parametrize("mode", ["next", "race"])
def test_concurrent_processes_never_claim_the_same_unit(tmp_path: Path, mode: str) -> None:
    journal_path = tmp_path / "journal.jsonl"
    go_file = tmp_path / "go"
    total, workers_count = 120, 6
    journal = RunJournal(journal_path, "shared-session")
    journal.register([WorkUnit({"unit": index}) for index in range(total)], WORKER_PLAN)

    effects = [tmp_path / f"effects-{index}.log" for index in range(workers_count)]
    ready = [tmp_path / f"ready-{index}" for index in range(workers_count)]
    options = ["--mode", mode, "--go", str(go_file), "--no-register", "--work-ms", "0.3"]
    # Every worker holds its first unit until all of them hold one, so all take part.
    options += ["--rendezvous", str(tmp_path / "meeting"), "--peers", str(workers_count)]
    if mode == "race":
        options.append("--no-fsync")
    workers = [
        spawn_worker(
            journal_path,
            "shared-session",
            total,
            effects[index],
            *options,
            "--ready",
            str(ready[index]),
        )
        for index in range(workers_count)
    ]
    try:
        wait_for(lambda: all(file.exists() for file in ready))
        go_file.write_bytes(b"")
        for worker in workers:
            _, stderr = worker.communicate(timeout=180)
            assert worker.returncode == 0, stderr
    finally:
        for worker in workers:
            reap(worker)

    records = records_of(journal_path)
    claims = [record for record in records if record["type"] == "claim"]
    per_unit = Counter(record["unit_id"] for record in claims)
    assert len(per_unit) == total
    assert set(per_unit.values()) == {1}, "no unit was claimed twice"
    final = replay_journal(journal_path, strict=True)
    assert final.all_done
    assert final.sessions == ("shared-session",)
    assert all(record.attempts == 1 for record in final.units.values())
    assert same_state(journal.state(), final)

    # Each worker's own account of what it ran matches the journal, and nobody overlaps.
    claimed_by = {record["unit_id"]: record["pid"] for record in claims}
    ran: dict[int, int] = {}
    for kind, index, attempt, pid in read_effects(*effects):
        if kind == "start":
            assert index not in ran, f"unit {index} was run by two workers"
            assert attempt == 1
            ran[index] = pid
    assert sorted(ran) == list(range(total))
    for unit_id, record in final.units.items():
        assert claimed_by[unit_id] == ran[record.unit.payload["unit"]]
    assert set(ran.values()) == {worker.pid for worker in workers}, "every worker took part"


def test_processes_racing_to_create_one_journal_register_everything_once(tmp_path: Path) -> None:
    journal_path = tmp_path / "fresh" / "journal.jsonl"
    go_file = tmp_path / "go"
    total, workers_count = 40, 5
    effects = [tmp_path / f"effects-{index}.log" for index in range(workers_count)]
    ready = [tmp_path / f"ready-{index}" for index in range(workers_count)]
    workers = [
        spawn_worker(
            journal_path,
            "shared-session",
            total,
            effects[index],
            "--race-to-create",
            "--go",
            str(go_file),
            "--ready",
            str(ready[index]),
        )
        for index in range(workers_count)
    ]
    try:
        wait_for(lambda: all(file.exists() for file in ready))
        assert not journal_path.exists()
        go_file.write_bytes(b"")
        for worker in workers:
            _, stderr = worker.communicate(timeout=180)
            assert worker.returncode == 0, stderr
    finally:
        for worker in workers:
            reap(worker)

    kinds = Counter(record["type"] for record in records_of(journal_path))
    assert kinds == {
        "journal": 1,
        "plan": 1,
        "unit": total,
        "session": 1,
        "claim": total,
        "done": total,
    }
    final = replay_journal(journal_path, strict=True)
    assert final.all_done
    assert [record.unit.payload["unit"] for record in final.units.values()] == list(range(total))
    starts = Counter(index for kind, index, _, _ in read_effects(*effects) if kind == "start")
    assert starts == Counter(dict.fromkeys(range(total), 1))


@pytest.mark.slow
def test_readers_never_see_damage_while_writers_crash_and_recover(tmp_path: Path) -> None:
    # Workers keep writing, saboteurs keep leaving the fragment a killed writer leaves, and
    # readers keep replaying without the lock.  See helpers/journal_churn.py for the roles.
    helper = WORKER.with_name("journal_churn.py")
    journal_path = tmp_path / "journal.jsonl"
    stop = tmp_path / "stop"
    seed_units = [WorkUnit({"worker": 0, "batch": -1, "unit": index}) for index in range(50)]
    RunJournal(journal_path, "churn", fsync=False).register(seed_units, "churn-plan")
    roles = ["worker", "worker", "saboteur", "reader", "reader"]
    participants = [
        subprocess.Popen(
            [sys.executable, str(helper), role, str(journal_path), str(stop)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for role in roles
    ]
    try:
        # Long enough for thousands of transitions and many crash-and-repair cycles; every
        # participant does at least one round even if the machine is slow to start it.
        time.sleep(1.0)
        stop.write_bytes(b"")
        reports = []
        for participant in participants:
            out, err = participant.communicate(timeout=180)
            assert participant.returncode == 0, err
            reports.append(json.loads(out))
    finally:
        for participant in participants:
            reap(participant)

    problems = [problem for report in reports for problem in report.get("problems", [])]
    assert problems == [], "a reader mistook a fragment, a write or a repair for corruption"
    assert sum(report.get("problem_count", 0) for report in reports) == 0
    completed = sum(report.get("done", 0) for report in reports)
    fragments = sum(report.get("fragments", 0) for report in reports)
    assert completed > 0
    assert fragments > 0
    assert all(report["reads"] > 0 for report in reports if report["role"] == "reader")

    # One more writer removes whatever fragment is left; then everything replays strictly.
    RunJournal(journal_path, "churn", fsync=False).register(seed_units, "churn-plan")
    final = replay_journal(journal_path, strict=True)
    records = records_of(journal_path)
    done = Counter(record["unit_id"] for record in records if record["type"] == "done")
    claims = Counter(record["unit_id"] for record in records if record["type"] == "claim")
    repairs = [record for record in records if record["type"] == "repair"]
    assert set(done.values()) == {1}
    assert set(claims.values()) == {1}
    assert len(done) == final.counts()[DONE] == completed
    assert len(repairs) == fragments, "every fragment was removed, and recorded, by a writer"
    for record in final.units.values():
        if record.state is DONE:
            assert record.result == {"square": record.unit.payload["unit"] ** 2}


# --------------------------------------------------------------------------- model-based test


class JournalMachine(RuleBasedStateMachine):
    """Drive several sessions against one journal and compare with a simple in-memory model.

    After every step, every journal object and a fresh replay of the file must agree with each
    other and with the model.
    """

    RESULTS = (None, 1, 1.0, "r", {"a": [1, 2]})

    def __init__(self) -> None:
        super().__init__()
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "journal.jsonl"
        self.units: list[WorkUnit] = []
        self.expected: dict[str, dict[str, Any]] = {}
        self.plan: str | None = None
        self.sessions: list[str] = []
        self.names: list[str] = []
        self.journals: dict[str, RunJournal] = {}
        self.torn = False
        self.open_session()

    def teardown(self) -> None:
        self.directory.cleanup()

    # ---- the model

    def superseded(self, name: str) -> bool:
        return name in self.sessions and self.sessions[-1] != name

    def model_runnable(self, name: str, max_attempts: int) -> list[WorkUnit]:
        picked = []
        for position, unit in enumerate(self.units):
            entry = self.expected[unit.unit_id]
            if (
                entry["state"] is PENDING
                or (
                    entry["state"] is FAILED
                    and entry["retryable"]
                    and entry["attempts"] < max_attempts
                )
                or (entry["state"] is RUNNING and entry["session"] != name)
            ):
                picked.append((entry["attempts"], position, unit))
        return [unit for _, _, unit in sorted(picked, key=lambda item: item[:2])]

    def model_claim(self, name: str, unit: WorkUnit) -> None:
        entry = self.expected[unit.unit_id]
        if name not in self.sessions:
            self.sessions.append(name)
        entry.update(
            state=RUNNING, attempts=entry["attempts"] + 1, session=name, error=None, retryable=None
        )

    def pick(self, session: int, unit: int) -> tuple[str, RunJournal, WorkUnit]:
        name = self.names[session % len(self.names)]
        return name, self.journals[name], self.units[unit % len(self.units)]

    # ---- rules

    @rule()
    def open_session(self) -> None:
        name = f"s{len(self.names)}"
        self.names.append(name)
        self.journals[name] = RunJournal(self.path, name, fsync=False)

    @rule(session=st.integers(0, 20))
    def reopen(self, session: int) -> None:
        name = self.names[session % len(self.names)]
        self.journals[name] = RunJournal(self.path, name, fsync=False)

    @rule(
        session=st.integers(0, 20),
        count=st.integers(0, 3),
        new_plan=st.booleans(),
        extend=st.booleans(),
    )
    def register(self, session: int, count: int, new_plan: bool, extend: bool) -> None:
        name = self.names[session % len(self.names)]
        journal = self.journals[name]
        fresh = [WorkUnit({"n": len(self.units) + offset}) for offset in range(count)]
        plan = f"plan-{len(self.units)}-{name}" if new_plan or self.plan is None else self.plan
        self.torn = False
        if self.superseded(name):
            with pytest.raises(SessionSupersededError):
                journal.register([*self.units, *fresh], plan, extend=extend)
        elif self.plan is not None and plan != self.plan and not extend:
            with pytest.raises(PlanMismatchError):
                journal.register([*self.units, *fresh], plan, extend=extend)
        else:
            assert journal.register([*self.units, *fresh], plan, extend=extend) == count
            self.plan = plan
            for unit in fresh:
                self.units.append(unit)
                self.expected[unit.unit_id] = {
                    "state": PENDING,
                    "attempts": 0,
                    "session": None,
                    "result": None,
                    "error": None,
                    "retryable": None,
                }

    @precondition(lambda self: self.units)
    @rule(session=st.integers(0, 20), unit=st.integers(0, 50))
    def claim(self, session: int, unit: int) -> None:
        name, journal, target = self.pick(session, unit)
        entry = self.expected[target.unit_id]
        self.torn = False
        if self.superseded(name):
            with pytest.raises(SessionSupersededError):
                journal.claim(target.unit_id)
        elif (
            entry["state"] is DONE
            or (entry["state"] is RUNNING and entry["session"] == name)
            or (entry["state"] is FAILED and not entry["retryable"])
        ):
            with pytest.raises(InvalidTransitionError):
                journal.claim(target.unit_id)
        else:
            claim = journal.claim(target.unit_id)
            self.model_claim(name, target)
            assert claim == Claim(unit=target, attempt=entry["attempts"])

    @rule(session=st.integers(0, 20), max_attempts=st.integers(1, 4))
    def claim_next(self, session: int, max_attempts: int) -> None:
        name = self.names[session % len(self.names)]
        journal = self.journals[name]
        self.torn = False
        if self.superseded(name):
            with pytest.raises(SessionSupersededError):
                journal.claim_next(max_attempts)
            return
        candidates = self.model_runnable(name, max_attempts)
        claim = journal.claim_next(max_attempts)
        if not candidates:
            assert claim is None
        else:
            assert claim is not None
            assert claim.unit == candidates[0]
            self.model_claim(name, candidates[0])
            assert claim.attempt == self.expected[candidates[0].unit_id]["attempts"]

    @precondition(lambda self: self.units)
    @rule(session=st.integers(0, 20), unit=st.integers(0, 50), result=st.sampled_from(RESULTS))
    def complete(self, session: int, unit: int, result: Any) -> None:
        name, journal, target = self.pick(session, unit)
        entry = self.expected[target.unit_id]
        self.torn = False
        if entry["state"] is DONE:
            if json.dumps(entry["result"]) == json.dumps(result):
                journal.complete(target.unit_id, result)
            else:
                with pytest.raises(ResultConflictError):
                    journal.complete(target.unit_id, result)
        elif entry["state"] is RUNNING and entry["session"] == name:
            journal.complete(target.unit_id, result)
            entry.update(state=DONE, result=result)
        elif entry["state"] is RUNNING:
            with pytest.raises(StaleClaimError):
                journal.complete(target.unit_id, result)
        else:
            with pytest.raises(InvalidTransitionError):
                journal.complete(target.unit_id, result)

    @precondition(lambda self: self.units)
    @rule(session=st.integers(0, 20), unit=st.integers(0, 50), retryable=st.booleans())
    def fail(self, session: int, unit: int, retryable: bool) -> None:
        name, journal, target = self.pick(session, unit)
        entry = self.expected[target.unit_id]
        self.torn = False
        if entry["state"] is RUNNING and entry["session"] == name:
            journal.fail(target.unit_id, f"error-{entry['attempts']}", retryable)
            entry.update(state=FAILED, error=f"error-{entry['attempts']}", retryable=retryable)
        elif entry["state"] is RUNNING:
            with pytest.raises(StaleClaimError):
                journal.fail(target.unit_id, "x", retryable)
        else:
            with pytest.raises(InvalidTransitionError):
                journal.fail(target.unit_id, "x", retryable)

    @rule(session=st.integers(0, 20), max_attempts=st.integers(1, 4))
    def runnable(self, session: int, max_attempts: int) -> None:
        name = self.names[session % len(self.names)]
        if self.superseded(name):
            with pytest.raises(SessionSupersededError):
                self.journals[name].runnable(max_attempts)
        else:
            assert self.journals[name].runnable(max_attempts) == self.model_runnable(
                name, max_attempts
            )

    @rule(garbage=st.binary(min_size=1, max_size=40).filter(lambda data: b"\n" not in data))
    def crash_in_the_middle_of_a_write(self, garbage: bytes) -> None:
        with self.path.open("ab") as handle:
            handle.write(garbage)
        self.torn = True

    # ---- invariants

    @invariant()
    def file_journals_and_model_agree(self) -> None:
        if not self.path.exists():
            assert not self.units
            return
        replayed = replay_journal(self.path)
        if self.torn:
            with pytest.raises(JournalCorruptError, match="torn write"):
                replay_journal(self.path, strict=True)
        else:
            assert same_state(replay_journal(self.path, strict=True), replayed)
        for journal in self.journals.values():
            assert same_state(journal.state(), replayed)
        assert replayed.plan_hash == self.plan
        assert replayed.sessions == tuple(self.sessions)
        assert list(replayed.units) == [unit.unit_id for unit in self.units]
        for unit in self.units:
            entry = self.expected[unit.unit_id]
            record = replayed.units[unit.unit_id]
            assert record.unit == unit
            assert record.state is entry["state"]
            assert record.attempts == entry["attempts"]
            assert record.session == entry["session"]
            assert record.error == entry["error"]
            assert record.retryable == entry["retryable"]
            assert json.dumps(record.result) == json.dumps(entry["result"])
        done = Counter(r["unit_id"] for r in read_journal(self.path) if r["type"] == "done")
        assert set(done.values()) <= {1}
        assert len(done) == replayed.counts()[DONE]


JournalMachine.TestCase.settings = settings(CORE, max_examples=60, stateful_step_count=40)
TestJournalStateMachine = JournalMachine.TestCase
