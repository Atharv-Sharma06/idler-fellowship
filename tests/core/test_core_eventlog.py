"""Tests for cascadebench.eventlog: line format, serialisation, locking, torn lines, concurrency."""

from __future__ import annotations

import copy
import errno
import itertools
import json
import os
import pickle
import re
import runpy
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Any

import pytest
from filelock import lock_descriptor
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from cascadebench import eventlog
from cascadebench.eventlog import (
    TORN_TAIL_EVENT,
    EventLog,
    EventLogCorruptError,
    LockTimeoutError,
    file_lock,
    fsync_directory,
    read_events,
    read_tail_locked,
    to_jsonable,
    utc_timestamp,
    write_all,
)

CORE = settings.get_profile("cascadebench-core")
HELPERS = Path(__file__).resolve().parent / "helpers"
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


def strict_loads(text: str | bytes) -> Any:
    """Parse JSON, refusing the non-standard NaN / Infinity tokens."""

    def refuse(token: str) -> Any:
        raise AssertionError(f"non-standard JSON token {token!r}")

    return json.loads(text, parse_constant=refuse)


def wait_for(condition: Callable[[], bool], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for a condition")
        time.sleep(0.002)


# --------------------------------------------------------------------------- line format


def test_emit_writes_exactly_the_documented_line(tmp_path: Path) -> None:
    moments = iter(
        [
            datetime(2026, 12, 5, 10, 11, 12, 123456, tzinfo=UTC),
            datetime(2026, 12, 5, 12, 11, 12, 5, tzinfo=timezone(timedelta(hours=2))),
        ]
    )
    path = tmp_path / "events.jsonl"
    log = EventLog(path, run_id="run-7", clock=lambda: next(moments))
    first = log.emit("trial.start", task="smoke", attempt=1)
    second = log.emit("trial.end", reward=1.0)
    pid = os.getpid()
    assert path.read_bytes() == (
        b'{"ts":"2026-12-05T10:11:12.123456Z","event":"trial.start","run_id":"run-7",'
        b'"pid":%d,"seq":0,"fields":{"attempt":1,"task":"smoke"}}\n'
        b'{"ts":"2026-12-05T10:11:12.000005Z","event":"trial.end","run_id":"run-7",'
        b'"pid":%d,"seq":1,"fields":{"reward":1.0}}\n'
    ) % (pid, pid)
    assert first == {
        "ts": "2026-12-05T10:11:12.123456Z",
        "event": "trial.start",
        "run_id": "run-7",
        "pid": pid,
        "seq": 0,
        "fields": {"attempt": 1, "task": "smoke"},
    }
    assert list(read_events(path, strict=True)) == [first, second]
    assert list(first) == ["ts", "event", "run_id", "pid", "seq", "fields"]


def test_real_timestamps_are_utc_with_microseconds(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    stamps = [log.emit("tick", n=index)["ts"] for index in range(50)]
    assert all(TIMESTAMP.match(stamp) for stamp in stamps)
    parsed = [datetime.fromisoformat(stamp) for stamp in stamps]
    assert all(moment.utcoffset() == timedelta(0) for moment in parsed)
    # The real clock is used (ordering under the lock is tested with a fake clock below, so
    # that no test depends on the machine's clock never being adjusted).
    now = datetime.now(UTC)
    assert all(abs(now - moment) < timedelta(seconds=30) for moment in parsed)


def test_run_id_defaults_to_null_and_must_be_text(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    assert log.run_id is None
    assert log.emit("x")["run_id"] is None
    assert b'"run_id":null' in log.path.read_bytes()
    with pytest.raises(TypeError):
        EventLog(tmp_path / "other.jsonl", run_id=7)  # type: ignore[arg-type]


def test_fields_can_use_any_name_without_touching_the_envelope(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl", run_id="outer")
    record = log.emit(
        "outer-event",
        event="inner",
        ts="not a time",
        pid=-1,
        seq=-1,
        run_id="inner",
        fields={"nested": True},
        self="me",
    )
    assert record["event"] == "outer-event"
    assert record["run_id"] == "outer"
    assert record["pid"] == os.getpid()
    assert record["seq"] == 0
    assert record["fields"] == {
        "event": "inner",
        "fields": {"nested": True},
        "pid": -1,
        "run_id": "inner",
        "self": "me",
        "seq": -1,
        "ts": "not a time",
    }


@pytest.mark.parametrize("name", [None, 5, b"bytes", ["a"]])
def test_event_name_must_be_text(tmp_path: Path, name: Any) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    with pytest.raises(TypeError):
        log.emit(name)
    with pytest.raises(ValueError, match="must not be empty"):
        log.emit("")
    assert not log.path.exists()


def test_parent_directories_and_lock_file_are_created(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "events.jsonl"
    log = EventLog(path)
    assert path.parent.is_dir()
    log.emit("x")
    assert sorted(child.name for child in path.parent.iterdir()) == [
        "events.jsonl",
        "events.jsonl.lock",
    ]
    assert log.path == path
    assert "events.jsonl" in repr(log)


# --------------------------------------------------------------------------- serialisation


class Colour(StrEnum):
    RED = "red"


class Level(IntEnum):
    HIGH = 3


class Plain(Enum):
    A = 1


class Inner(BaseModel):
    where: Path
    tags: frozenset[str]


class Outer(BaseModel):
    name: str
    started: datetime
    cost: Decimal
    blob: bytes
    inner: Inner


class DuckModel:
    def model_dump(self) -> dict[str, Any]:
        return {"kind": "duck", "values": (1, 2), "when": datetime(2026, 1, 2, tzinfo=UTC)}


class BadModel:
    def model_dump(self) -> dict[str, Any]:
        return {"oops": object()}


class SelfModel:
    def model_dump(self) -> Any:
        return self


SERIALISED: list[tuple[Any, Any]] = [
    (None, None),
    (True, True),
    (False, False),
    (0, 0),
    (2**80, 2**80),
    (-1.5, -1.5),
    ("text", "text"),
    (Path("/abs/dir/file.txt"), "/abs/dir/file.txt"),
    (PurePosixPath("rel/x"), "rel/x"),
    (PureWindowsPath("C:/x/y"), "C:\\x\\y"),
    (datetime(2026, 12, 5, 1, 2, 3, 4, tzinfo=UTC), "2026-12-05T01:02:03.000004Z"),
    (
        datetime(2026, 12, 5, 1, 2, 3, tzinfo=timezone(timedelta(hours=-5, minutes=-30))),
        "2026-12-05T06:32:03.000000Z",
    ),
    ({3, 1, 2}, [1, 2, 3]),
    (frozenset({"b", "a", "c"}), ["a", "b", "c"]),
    (
        {None, False, 3, 2.5, "x", (1, 2), frozenset({"q"}), b"\x01"},
        [None, False, 2.5, 3, "x", [1, 2], ["q"], {"__bytes__": "01"}],
    ),
    ({(2, "b"), (1, "z"), (1, "a")}, [[1, "a"], [1, "z"], [2, "b"]]),
    (set(), []),
    ((1, (2, 3), [4]), [1, [2, 3], [4]]),
    (Decimal("1.10"), "1.10"),
    (Decimal("-0E-7"), "-0E-7"),
    (Decimal("NaN"), "NaN"),
    (b"\x00\xff", {"__bytes__": "00ff"}),
    (b"", {"__bytes__": ""}),
    (bytearray(b"ab"), {"__bytes__": "6162"}),
    (float("nan"), {"__float__": "nan"}),
    (float("inf"), {"__float__": "inf"}),
    (float("-inf"), {"__float__": "-inf"}),
    (
        {"b": 1, "a": {"d": 1, "c": [float("inf")]}},
        {"a": {"c": [{"__float__": "inf"}], "d": 1}, "b": 1},
    ),
    (MappingProxyType({"k": (1,)}), {"k": [1]}),
    (Colour.RED, "red"),
    (Level.HIGH, 3),
    (
        Outer(
            name="trial",
            started=datetime(2026, 1, 1, 12, tzinfo=timezone(timedelta(hours=1))),
            cost=Decimal("0.25"),
            blob=b"\xde\xad",
            inner=Inner(where=Path("out/dir"), tags=frozenset({"y", "x"})),
        ),
        {
            "blob": {"__bytes__": "dead"},
            "cost": "0.25",
            "inner": {"tags": ["x", "y"], "where": "out/dir"},
            "name": "trial",
            "started": "2026-01-01T11:00:00.000000Z",
        },
    ),
    (DuckModel(), {"kind": "duck", "values": [1, 2], "when": "2026-01-02T00:00:00.000000Z"}),
]


@pytest.mark.parametrize(("value", "expected"), SERIALISED)
def test_supported_values_are_serialised_as_documented(
    tmp_path: Path, value: Any, expected: Any
) -> None:
    converted = to_jsonable(value)
    assert json.loads(json.dumps(converted)) == expected
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("value", value=value)
    (record,) = [strict_loads(line) for line in log.path.read_bytes().splitlines()]
    assert record["fields"] == {"value": expected}
    assert type(record["fields"]["value"]) is type(expected)


def test_mapping_keys_are_sorted_at_every_level() -> None:
    converted = to_jsonable({"z": {"b": 1, "a": 2}, "a": [{"y": 1, "x": 2}]})
    assert list(converted) == ["a", "z"]
    assert list(converted["z"]) == ["a", "b"]
    assert list(converted["a"][0]) == ["x", "y"]


def test_sets_are_sorted_regardless_of_iteration_order() -> None:
    words = [f"word-{index:03d}" for index in range(200)]
    assert to_jsonable(set(words)) == words
    assert to_jsonable(frozenset(reversed(words))) == words
    assert to_jsonable({"k": {Path("b"), Path("a")}}) == {"k": ["a", "b"]}


def generator() -> Any:
    yield 1


UNSUPPORTED: list[Any] = [
    object(),
    3 + 4j,
    date(2026, 1, 1),
    timedelta(seconds=5),
    datetime(2026, 1, 1, tzinfo=UTC).time(),
    uuid.UUID(int=1),
    Plain.A,
    range(3),
    generator(),
    Outer,
    len,
    memoryview(b"abc"),
    BadModel(),
    {1: "non-string key"},
    {"nested": {None: 1}},
    {"deep": [1, {"x": (2, object())}]},
    {("a", 3 + 4j)},
    frozenset({date(2026, 1, 1)}),
]


@pytest.mark.parametrize("value", UNSUPPORTED, ids=lambda value: type(value).__name__)
def test_unsupported_values_raise_type_error_and_write_nothing(tmp_path: Path, value: Any) -> None:
    with pytest.raises(TypeError):
        to_jsonable(value)
    log = EventLog(tmp_path / "events.jsonl")
    with pytest.raises(TypeError) as caught:
        log.emit("bad", ok=1, value=value)
    assert "fields.value" in str(caught.value)
    assert not log.path.exists()
    # The failed call did not use up a sequence number.
    assert log.emit("good")["seq"] == 0
    assert len(log.path.read_bytes().splitlines()) == 1


def test_error_messages_name_the_offending_location() -> None:
    with pytest.raises(TypeError, match=r"value\.deep\[1\]\.x\[1\]: cannot serialise object"):
        to_jsonable({"deep": [1, {"x": (2, object())}]})
    with pytest.raises(TypeError, match=r"value\.m: mapping key 1 is a int"):
        to_jsonable({"m": {1: 2}})


def test_naive_datetimes_and_cycles_are_value_errors(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    with pytest.raises(ValueError, match="naive datetime"):
        log.emit("bad", when=datetime(2026, 1, 1))  # noqa: DTZ001 - the point of the test
    cycle: list[Any] = [1]
    cycle.append({"back": cycle})
    with pytest.raises(ValueError, match="circular reference"):
        log.emit("bad", cycle=cycle)
    with pytest.raises(ValueError, match="circular reference"):
        to_jsonable(SelfModel())
    with pytest.raises(ValueError, match="cannot be expressed in UTC"):
        to_jsonable(datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5))))
    assert not log.path.exists()
    shared = [1, 2]
    assert to_jsonable({"a": shared, "b": shared}) == {"a": [1, 2], "b": [1, 2]}


def test_lines_are_single_line_ascii_and_round_trip_any_text(tmp_path: Path) -> None:
    awkward = (
        "caf\xe9 \U0001f600 line\nbreak\rreturn\x0b\x0c\x1c\x1d\x1e\x85\U00002028\U00002029"
        ' quote" backslash\\ nul\x00 lone \ud800 surrogate'
    )
    log = EventLog(tmp_path / "events.jsonl", run_id=awkward)
    log.emit(awkward, **{awkward: awkward})
    raw = log.path.read_bytes()
    assert raw.isascii()
    assert raw.count(b"\n") == 1
    assert raw.endswith(b"\n")
    assert len(raw.decode("ascii").splitlines()) == 1
    (record,) = read_events(log.path, strict=True)
    assert record["event"] == awkward
    assert record["run_id"] == awkward
    assert record["fields"] == {awkward: awkward}


# --------------------------------------------------------------------------- how it writes


def test_each_event_is_one_write_on_an_append_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    writes: list[bytes] = []
    opens: list[tuple[str, int]] = []
    real_write, real_open = os.write, os.open

    def spy_write(fd: int, data: Any) -> int:
        writes.append(bytes(data))
        return real_write(fd, data)

    def spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        opens.append((os.fspath(path), flags))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "open", spy_open)
    log.emit("small", n=1)
    log.emit("large", blob="x" * 300_000)
    monkeypatch.undo()

    assert len(writes) == 2
    assert all(data.endswith(b"\n") and data.count(b"\n") == 1 for data in writes)
    assert b"".join(writes) == log.path.read_bytes()
    log_flags = [flags for name, flags in opens if name == str(log.path)]
    assert len(log_flags) == 2
    assert all(flags & os.O_APPEND for flags in log_flags)


def test_the_write_happens_while_the_file_lock_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    lock_path = tmp_path / "events.jsonl.lock"
    observed: list[bool] = []
    real_write_all = eventlog.write_all

    def checking_write_all(fd: int, data: bytes) -> None:
        probe = os.open(lock_path, os.O_RDWR)
        try:
            observed.append(not lock_descriptor(probe, blocking=False))
        finally:
            os.close(probe)
        real_write_all(fd, data)

    monkeypatch.setattr(eventlog, "write_all", checking_write_all)
    log.emit("a")
    log.emit("b")
    assert observed == [True, True]
    # Afterwards the lock is free again.
    with file_lock(lock_path, timeout=0):
        pass


def test_fsync_is_only_done_when_requested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)
    relaxed = EventLog(tmp_path / "relaxed.jsonl")
    relaxed.emit("a")
    relaxed.emit("b")
    assert calls == []
    durable = EventLog(tmp_path / "durable.jsonl", fsync=True)
    durable.emit("a")
    assert len(calls) == 2, "the first event syncs the file and its directory entry"
    durable.emit("b")
    assert len(calls) == 3


def test_write_all_completes_partial_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[bytes] = []

    def stingy_write(fd: int, data: Any) -> int:
        chunk = bytes(data)[:3]
        received.append(chunk)
        return len(chunk)

    monkeypatch.setattr(os, "write", stingy_write)
    write_all(-1, b"0123456789")
    assert received == [b"012", b"345", b"678", b"9"]
    received.clear()
    write_all(-1, b"")
    assert received == []


def test_fsync_directory(tmp_path: Path) -> None:
    fsync_directory(tmp_path)
    fsync_directory(str(tmp_path))
    with pytest.raises(FileNotFoundError):
        fsync_directory(tmp_path / "missing")


def test_read_exactly_stops_at_end_of_file(tmp_path: Path) -> None:
    short = tmp_path / "short"
    short.write_bytes(b"abc")
    fd = os.open(short, os.O_RDONLY)
    try:
        assert eventlog._read_exactly(fd, 2) == b"ab"
        assert eventlog._read_exactly(fd, 10) == b"c"
        assert eventlog._read_exactly(fd, 10) == b""
    finally:
        os.close(fd)


def test_a_failed_write_uses_no_sequence_number_and_is_repaired_by_the_next_emit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("first")
    real_write = os.write
    calls: list[int] = []

    def failing_write(fd: int, data: Any) -> int:
        calls.append(len(data))
        if len(calls) == 1:
            return real_write(fd, bytes(data)[: len(data) // 2])
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "write", failing_write)
    with pytest.raises(OSError, match="No space left on device"):
        log.emit("second", blob="x" * 1000)
    monkeypatch.undo()

    assert len(calls) == 2
    assert not path.read_bytes().endswith(b"\n"), "half of the line reached the file"
    assert [event["event"] for event in read_events(path)] == ["first"]
    log.emit("third")
    events = list(read_events(path, strict=True))
    assert [event["event"] for event in events] == ["first", TORN_TAIL_EVENT, "third"]
    assert [event["seq"] for event in events] == [0, 1, 2]
    assert events[1]["fields"]["dropped_bytes"] == calls[0] // 2


def test_a_changed_process_id_restarts_the_sequence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a fork() looks like to the object; the real thing is tested with a child process below.
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("a")
    log.emit("b")
    monkeypatch.setattr(os, "getpid", lambda: 4_000_000)
    record = log.emit("c")
    assert (record["pid"], record["seq"]) == (4_000_000, 0)
    assert log.emit("d")["seq"] == 1


# --------------------------------------------------------------------------- reading


def test_read_events_is_lazy_and_reports_a_missing_file(tmp_path: Path) -> None:
    events = read_events(tmp_path / "missing.jsonl")
    with pytest.raises(FileNotFoundError):
        next(events)
    (tmp_path / "empty.jsonl").write_bytes(b"")
    assert list(read_events(tmp_path / "empty.jsonl", strict=True)) == []


def test_read_events_tolerates_one_torn_final_line_unless_strict(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    for index in range(3):
        log.emit("ok", n=index)
    complete = path.read_bytes()
    for torn in (b'{"ts":"2026', b"{", b'{"complete": "object but no newline"}', b"\x00\x00\x00"):
        path.write_bytes(complete + torn)
        assert [record["fields"]["n"] for record in read_events(path)] == [0, 1, 2]
        with pytest.raises(EventLogCorruptError, match="torn write") as caught:
            list(read_events(path, strict=True))
        assert caught.value.line == 4
        assert caught.value.path == path
    path.write_bytes(b'{"only": "a fragment"')
    assert list(read_events(path)) == []


@pytest.mark.parametrize(
    "damaged",
    [
        b'{"ts":"2026-12-05T00:00:00.000000Z","event":"ok","run_',
        b"not json at all",
        b"",
        b"   ",
        b"[1, 2, 3]",
        b'"a string"',
        b"42",
        b"null",
        b'{"a": NaN',
        b'{"a": 1} trailing',
        b"\xff\xfe\x00garbage",
    ],
)
@pytest.mark.parametrize("strict", [False, True])
def test_a_damaged_line_in_the_middle_is_an_error_never_skipped(
    tmp_path: Path, damaged: bytes, strict: bool
) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("first")
    log.emit("second")
    log.emit("third")
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0] + damaged + b"\n" + lines[2])
    events = read_events(path, strict=strict)
    assert next(events)["event"] == "first"
    with pytest.raises(EventLogCorruptError) as caught:
        next(events)
    assert caught.value.line == 2
    assert f"{path}: line 2:" in str(caught.value)
    # The same damage at the very end, newline-terminated, is not a torn write either.
    path.write_bytes(lines[0] + lines[1] + damaged + b"\n")
    with pytest.raises(EventLogCorruptError) as caught:
        list(read_events(path, strict=strict))
    assert caught.value.line == 3


def test_a_line_being_written_is_never_reported_as_damage(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("first")
    line = (json.dumps({"ts": "t", "event": "second", "fields": {}}) + "\n").encode("ascii")
    half_written = threading.Event()
    finish = threading.Event()

    def slow_writer() -> None:
        # A writer caught half-way through its line, as a reader without the lock can see it.
        with file_lock(tmp_path / "events.jsonl.lock"), path.open("ab") as handle:
            handle.write(line[:20])
            handle.flush()
            half_written.set()
            assert finish.wait(timeout=60)
            handle.write(line[20:])

    writer = threading.Thread(target=slow_writer)
    writer.start()
    try:
        assert half_written.wait(timeout=60)
        # A tolerant reader takes no lock: it returns while the writer still holds it.
        assert [event["event"] for event in read_events(path)] == ["first"]
        assert writer.is_alive()
        # A strict reader would have to report the unfinished line, so it first waits for the
        # writers' lock, and by then the line is complete.
        threading.Timer(0.1, finish.set).start()
        assert [event["event"] for event in read_events(path, strict=True)] == ["first", "second"]
    finally:
        finish.set()
        writer.join()


def test_damage_seen_without_the_lock_is_confirmed_with_it(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("first")
    log.emit("second")
    healthy = path.read_bytes()
    visible = threading.Event()
    finish = threading.Event()

    def repairing_writer() -> None:
        # A lock holder passes through a state that looks damaged, then leaves a healthy file
        # that ends in a line it has not finished yet.
        with file_lock(tmp_path / "events.jsonl.lock"):
            with path.open("ab") as handle:
                handle.write(b"this would be corruption if it stayed\n")
            visible.set()
            assert finish.wait(timeout=60)
            with path.open("r+b") as handle:
                handle.truncate(len(healthy))
                handle.seek(0, os.SEEK_END)
                handle.write(b'{"ts":"unfinished')

    writer = threading.Thread(target=repairing_writer)
    writer.start()
    try:
        assert visible.wait(timeout=60)
        threading.Timer(0.1, finish.set).start()
        events = [event["event"] for event in read_events(path)]
    finally:
        finish.set()
        writer.join()
    assert events == ["first", "second"]
    # Damage that is still there once the lock is free is real.
    path.write_bytes(healthy + b"this is corruption because it stays\n")
    with pytest.raises(EventLogCorruptError) as caught:
        list(read_events(path))
    assert caught.value.line == 3


def test_bad_news_that_cannot_be_confirmed(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, lock_timeout=0.1)
    log.emit("first")
    with path.open("ab") as handle:
        handle.write(b"damaged line\n")
    # The writers' lock stays busy: the reader says so instead of guessing.
    with file_lock(tmp_path / "events.jsonl.lock"), pytest.raises(LockTimeoutError):
        list(read_events(path, lock_timeout=0.1))
    assert read_tail_locked(path, 0) == path.read_bytes()
    assert read_tail_locked(path, path.stat().st_size - 13) == b"damaged line\n"
    # No lock file can be created (read-only directory): the reader reports what it saw.
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    (frozen / "events.jsonl").write_bytes(path.read_bytes())
    frozen.chmod(0o555)
    try:
        assert read_tail_locked(frozen / "events.jsonl", 0) is None
        with pytest.raises(EventLogCorruptError) as caught:
            list(read_events(frozen / "events.jsonl"))
        assert caught.value.line == 2
        assert not (frozen / "events.jsonl.lock").exists()
    finally:
        frozen.chmod(0o755)
    assert read_tail_locked(tmp_path / "no-such-dir" / "events.jsonl", 0) is None


def test_corrupt_error_survives_pickling(tmp_path: Path) -> None:
    error = EventLogCorruptError(tmp_path / "x.jsonl", 7, "bad")
    clone = pickle.loads(pickle.dumps(error))
    assert (clone.path, clone.line, clone.reason, str(clone)) == (
        error.path,
        7,
        "bad",
        str(error),
    )
    assert isinstance(error, ValueError)


# --------------------------------------------------------------------------- torn tails


@pytest.mark.parametrize(
    "torn",
    [
        b'{"ts":"2026-12-05T00:00:00.000000Z","event":"second","run_id":"r","pid":1,"se',
        b"{",
        b'{"complete": "object but no newline"}',
        b"\x00\xff binary \x80 junk",
        b"x" * 300_000,
    ],
    ids=["cut-record", "one-byte", "complete-object", "binary", "longer-than-a-scan-chunk"],
)
def test_next_writer_removes_a_torn_tail_and_records_that_it_did(
    tmp_path: Path, torn: bytes
) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, run_id="r")
    log.emit("first", n=1)
    intact = path.read_bytes()
    with path.open("ab") as handle:
        handle.write(torn)

    record = log.emit("third", n=3)

    assert record["seq"] == 2
    events = list(read_events(path, strict=True))
    assert [event["event"] for event in events] == ["first", TORN_TAIL_EVENT, "third"]
    assert [event["seq"] for event in events] == [0, 1, 2]
    assert events[1]["fields"] == {
        "dropped_bytes": len(torn),
        "dropped_preview": torn[:256].decode("ascii", "backslashreplace"),
    }
    assert events[1]["run_id"] == "r"
    assert path.read_bytes().startswith(intact), "committed lines are never modified"
    assert path.read_bytes().count(b"\n") == 3
    # A healthy file is left alone: no further repair events.
    log.emit("fourth")
    assert [event["event"] for event in read_events(path, strict=True)][-2:] == ["third", "fourth"]


def test_a_file_that_is_only_a_torn_fragment_is_repaired(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"ts":"2026-12-05T00:00:00.0')
    log = EventLog(path)
    log.emit("first")
    events = list(read_events(path, strict=True))
    assert [event["event"] for event in events] == [TORN_TAIL_EVENT, "first"]
    assert events[0]["fields"]["dropped_bytes"] == 28


def test_an_event_cut_short_by_the_kernel_is_removed_by_the_next_writer(tmp_path: Path) -> None:
    # A real partial write: the child's file-size limit makes the kernel accept only the
    # first part of one event line.
    torn_tails = 0
    for limit in (5000, 5001):
        path = tmp_path / f"limit-{limit}" / "events.jsonl"
        completed = subprocess.run(
            [
                sys.executable,
                str(HELPERS / "disk_full.py"),
                "eventlog",
                str(path),
                str(limit),
                "500",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert completed.returncode == 3, completed.stderr
        raw = path.read_bytes()
        assert len(raw) == limit
        torn = not raw.endswith(b"\n")
        torn_tails += torn
        complete_lines = raw.count(b"\n")
        assert complete_lines > 10
        survivors = list(read_events(path))
        assert [event["fields"]["index"] for event in survivors] == list(range(complete_lines))

        EventLog(path, run_id="next").emit("after")
        events = list(read_events(path, strict=True))
        expected_tail = [TORN_TAIL_EVENT, "after"] if torn else ["after"]
        assert [event["event"] for event in events[complete_lines:]] == expected_tail
        assert events[:complete_lines] == survivors
        if torn:
            assert events[complete_lines]["fields"]["dropped_bytes"] == limit - (
                raw.rindex(b"\n") + 1
            )
    assert torn_tails >= 1, "at most one of two adjacent limits can fall on a line boundary"


# --------------------------------------------------------------------------- locking


def test_file_lock_excludes_threads_of_one_process(tmp_path: Path) -> None:
    lock_path = tmp_path / "x.lock"
    inside = 0
    most = 0
    entries = 0

    def worker() -> None:
        nonlocal inside, most, entries
        for _ in range(60):
            with file_lock(lock_path, timeout=30):
                inside += 1
                most = max(most, inside)
                entries += 1
                time.sleep(0.0002)
                inside -= 1

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (most, entries) == (1, 360)


def test_file_lock_times_out_and_is_released_on_error(tmp_path: Path) -> None:
    lock_path = tmp_path / "x.lock"
    with file_lock(lock_path):
        started = time.monotonic()
        with pytest.raises(LockTimeoutError, match="could not lock"), file_lock(lock_path, 0.15):
            pass
        waited = time.monotonic() - started
        assert 0.15 <= waited < 5
        started = time.monotonic()
        with pytest.raises(LockTimeoutError), file_lock(lock_path, timeout=0):
            pass
        assert time.monotonic() - started < 1
    assert issubclass(LockTimeoutError, TimeoutError)
    with pytest.raises(RuntimeError, match="boom"), file_lock(lock_path, timeout=0):
        raise RuntimeError("boom")
    with file_lock(lock_path, timeout=0):
        pass
    assert lock_path.exists(), "the lock file is never deleted"


def test_file_lock_waits_for_ever_by_default(tmp_path: Path) -> None:
    lock_path = tmp_path / "x.lock"
    holding = threading.Event()
    released: list[float] = []

    def holder() -> None:
        with file_lock(lock_path):
            holding.set()
            time.sleep(0.1)
            released.append(time.monotonic())

    thread = threading.Thread(target=holder)
    thread.start()
    try:
        assert holding.wait(timeout=30)
        with file_lock(lock_path):
            acquired = time.monotonic()
    finally:
        thread.join()
    assert released
    assert acquired >= released[0]


def test_emit_gives_up_when_the_lock_stays_busy(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, lock_timeout=0.1)
    log.emit("before")
    with file_lock(tmp_path / "events.jsonl.lock"), pytest.raises(LockTimeoutError):
        log.emit("blocked")
    record = log.emit("after")
    assert record["seq"] == 1
    assert [event["event"] for event in read_events(path, strict=True)] == ["before", "after"]


def test_the_kernel_releases_the_lock_of_a_killed_process(tmp_path: Path) -> None:
    lock_path = tmp_path / "events.jsonl.lock"
    ready = tmp_path / "ready"
    holder = subprocess.Popen(
        [sys.executable, str(HELPERS / "lock_holder.py"), str(lock_path), str(ready)]
    )
    try:
        wait_for(ready.exists)
        log = EventLog(tmp_path / "events.jsonl", lock_timeout=0.2)
        with pytest.raises(LockTimeoutError):
            log.emit("blocked")
        holder.send_signal(signal.SIGKILL)
        assert holder.wait(timeout=30) == -signal.SIGKILL
        patient = EventLog(tmp_path / "events.jsonl", lock_timeout=30)
        assert patient.emit("free")["seq"] == 0
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=30)


# --------------------------------------------------------------------------- concurrency


def test_threads_sharing_one_log_never_interleave(tmp_path: Path) -> None:
    # A clock that ticks once per reading: if it is read while the lock is held, as promised,
    # the timestamps are in file order without exception.
    ticks = itertools.count()
    epoch = datetime(2026, 1, 1, tzinfo=UTC)
    log = EventLog(
        tmp_path / "events.jsonl",
        run_id="threads",
        clock=lambda: epoch + timedelta(microseconds=next(ticks)),
    )
    threads_count, per_thread = 8, 150

    def worker(number: int) -> None:
        for index in range(per_thread):
            log.emit(
                "t", thread=number, index=index, pad="p" * ((number * 37 + index * 101) % 5000)
            )

    threads = [threading.Thread(target=worker, args=(number,)) for number in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    events = list(read_events(log.path, strict=True))
    assert [event["seq"] for event in events] == list(range(threads_count * per_thread))
    assert [event["ts"] for event in events] == [
        utc_timestamp(epoch + timedelta(microseconds=tick))
        for tick in range(threads_count * per_thread)
    ]
    for number in range(threads_count):
        mine = [event["fields"]["index"] for event in events if event["fields"]["thread"] == number]
        assert mine == list(range(per_thread))


def test_processes_sharing_one_log_never_interleave(tmp_path: Path) -> None:
    payload = runpy.run_path(str(HELPERS / "eventlog_writer.py"))["payload"]
    path = tmp_path / "events.jsonl"
    go_file = tmp_path / "go"
    writers, count = 6, 80
    children = [
        subprocess.Popen(
            [
                sys.executable,
                str(HELPERS / "eventlog_writer.py"),
                "write",
                str(path),
                "shared-run",
                str(writer),
                str(writers),
                str(count),
                str(go_file),
            ]
        )
        for writer in range(writers)
    ]
    try:
        # Release all writers together once every one of them has reached the starting line.
        wait_for(
            lambda: all(Path(f"{go_file}.ready-{writer}").exists() for writer in range(writers))
        )
        go_file.write_bytes(b"")
        assert [child.wait(timeout=120) for child in children] == [0] * writers
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=30)

    raw = path.read_bytes()
    assert raw.isascii()
    events = [strict_loads(line) for line in raw.splitlines()]
    assert events == list(read_events(path, strict=True))
    assert len(events) == writers * count
    assert {event["run_id"] for event in events} == {"shared-run"}
    assert all(TIMESTAMP.match(event["ts"]) for event in events)

    by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_pid[event["pid"]].append(event)
    assert sorted(by_pid) == sorted(child.pid for child in children)
    seen_writers = set()
    for mine in by_pid.values():
        # The per-process sequence is gapless and in file order.
        assert [event["seq"] for event in mine] == list(range(count))
        writer = mine[0]["fields"]["writer"]
        seen_writers.add(writer)
        for index, event in enumerate(mine):
            assert event["fields"]["writer"] == writer
            assert event["fields"]["index"] == index
            assert event["fields"]["payload"] == payload(writer, index)
    assert seen_writers == set(range(writers))
    # The writers were mixed, not run one after another: each waits after its first event
    # until all have written one, so the file starts with one event from every writer.
    order = [event["pid"] for event in events]
    assert len(set(order[:writers])) == writers
    switches = sum(1 for left, right in itertools.pairwise(order) if left != right)
    assert switches >= 2 * writers - 2


def test_a_forked_child_gets_its_own_pid_and_sequence(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    completed = subprocess.run(
        [sys.executable, str(HELPERS / "eventlog_writer.py"), "fork", str(path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    events = list(read_events(path, strict=True))
    assert [(event["event"], event["fields"]["who"], event["seq"]) for event in events] == [
        ("before", "parent", 0),
        ("before", "parent", 1),
        ("after", "child", 0),
        ("after", "parent", 2),
    ]
    parent_pid, child_pid = events[0]["pid"], events[2]["pid"]
    assert parent_pid != child_pid
    assert events[3]["pid"] == parent_pid
    assert events[3]["fields"] == {"child": child_pid, "child_ok": True, "who": "parent"}


def test_copies_and_pickles_carry_the_configuration_only(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl", run_id="r", fsync=True, lock_timeout=5.0)
    log.emit("a")
    log.emit("b")
    for clone in (pickle.loads(pickle.dumps(log)), copy.copy(log), copy.deepcopy(log)):
        assert (clone.path, clone.run_id) == (log.path, "r")
        assert clone.emit("from-clone")["seq"] == 0
    assert log.emit("c")["seq"] == 2
    assert len(list(read_events(log.path, strict=True))) == 6


# --------------------------------------------------------------------------- utc_timestamp


def test_utc_timestamp_format_and_conversion() -> None:
    assert (
        utc_timestamp(datetime(2026, 12, 5, 1, 2, 3, tzinfo=UTC)) == "2026-12-05T01:02:03.000000Z"
    )
    india = timezone(timedelta(hours=5, minutes=30))
    assert utc_timestamp(datetime(2027, 1, 1, 2, 0, 0, 999999, tzinfo=india)) == (
        "2026-12-31T20:30:00.999999Z"
    )
    # Fixed width even for early years, so the strings sort chronologically.
    assert utc_timestamp(datetime(7, 8, 9, tzinfo=UTC)) == "0007-08-09T00:00:00.000000Z"
    moment = datetime(2026, 6, 1, 23, 59, 59, 1, tzinfo=timezone(timedelta(hours=-7)))
    assert datetime.fromisoformat(utc_timestamp(moment)) == moment
    assert TIMESTAMP.match(utc_timestamp())
    assert abs(datetime.fromisoformat(utc_timestamp()) - datetime.now(UTC)) < timedelta(seconds=5)
    with pytest.raises(ValueError, match="naive datetime"):
        utc_timestamp(datetime(2026, 1, 1))  # noqa: DTZ001 - the point of the test


# --------------------------------------------------------------------------- property tests

zones = st.sampled_from(
    [UTC, timezone(timedelta(hours=5, minutes=30)), timezone(timedelta(hours=-8))]
)
hashable_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(),
    st.text(max_size=10),
    st.binary(max_size=6),
    st.decimals(allow_nan=False),
    st.datetimes(min_value=datetime(1000, 1, 1), max_value=datetime(9000, 1, 1), timezones=zones),  # noqa: DTZ001
    st.builds(PurePosixPath, st.text(alphabet="ab/.", max_size=6)),
)
hashables = st.recursive(
    hashable_scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=3).map(tuple), st.frozensets(children, max_size=3)
    ),
    max_leaves=6,
)
supported_values = st.recursive(
    st.one_of(
        hashable_scalars,
        st.sets(hashables, max_size=4),
        st.builds(bytearray, st.binary(max_size=4)),
    ),
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.lists(children, max_size=3).map(tuple),
        st.dictionaries(st.text(max_size=6), children, max_size=4),
    ),
    max_leaves=15,
)


def is_plain_json(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        return value == value and value not in (float("inf"), float("-inf"))
    if isinstance(value, list):
        return all(is_plain_json(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and is_plain_json(item) for key, item in value.items())
    return False


@given(value=supported_values)
@CORE
def test_to_jsonable_yields_plain_json_and_is_idempotent(value: Any) -> None:
    converted = to_jsonable(value)
    assert is_plain_json(converted)
    assert to_jsonable(converted) == converted
    assert strict_loads(json.dumps(converted, allow_nan=False)) == converted


@given(fields=st.dictionaries(st.text(max_size=8), supported_values, max_size=4))
@settings(CORE, max_examples=50)
def test_emit_round_trips_every_supported_value(
    tmp_path_factory: pytest.TempPathFactory, fields: dict[str, Any]
) -> None:
    path = tmp_path_factory.mktemp("roundtrip") / "events.jsonl"
    log = EventLog(path, run_id="prop")
    record = log.emit("event", **fields)
    raw = path.read_bytes()
    assert raw.isascii()
    assert raw.count(b"\n") == 1
    assert raw.endswith(b"\n")
    assert strict_loads(raw) == record
    assert list(read_events(path, strict=True)) == [record]
    assert record["fields"] == to_jsonable(fields)
    assert list(record["fields"]) == sorted(fields)
