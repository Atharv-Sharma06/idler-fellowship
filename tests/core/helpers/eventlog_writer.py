"""Child process for the event-log concurrency tests.

Modes::

    write LOG RUN_ID WRITER WRITERS COUNT GO_FILE
        One of WRITERS concurrent writers.  Creates ``GO_FILE.ready-WRITER`` and waits until
        GO_FILE exists.  Then it emits its first event, creates ``GO_FILE.first-WRITER`` and
        waits until every writer has done the same, and only then emits the remaining
        COUNT - 1 events.  The rendezvous guarantees that the writers' events are mixed in
        the file however the processes happen to be scheduled.

        Event ``i`` carries a payload of one repeated letter whose length varies from nothing
        to tens of kilobytes, so any interleaving of two writers' bytes would be visible.

    fork LOG
        Emit two events, fork, emit one event in the child and one more in the parent.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from cascadebench.eventlog import EventLog

SIZES = (0, 1, 17, 255, 4095, 4096, 4097, 70_000)


def payload(writer: int, index: int) -> str:
    """Return the payload that writer ``writer`` attaches to its event number ``index``."""
    return chr(ord("a") + writer % 26) * SIZES[(writer + index) % len(SIZES)]


def wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + 120
    while not condition():
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out waiting for {what}")
        time.sleep(0.001)


def write(log_path: str, run_id: str, writer: int, writers: int, count: int, go_file: str) -> None:
    log = EventLog(log_path, run_id=run_id)
    Path(f"{go_file}.ready-{writer}").write_bytes(b"")
    wait_until(Path(go_file).exists, "the start signal")
    for index in range(count):
        log.emit("stress", writer=writer, index=index, payload=payload(writer, index))
        if index == 0:
            Path(f"{go_file}.first-{writer}").write_bytes(b"")
            wait_until(
                lambda: all(Path(f"{go_file}.first-{peer}").exists() for peer in range(writers)),
                "the other writers",
            )


def fork(log_path: str) -> None:
    log = EventLog(log_path, run_id="fork")
    log.emit("before", who="parent")
    log.emit("before", who="parent")
    child = os.fork()
    if child == 0:
        status = 1
        try:
            log.emit("after", who="child")
            status = 0
        finally:
            os._exit(status)
    _, wait_status = os.waitpid(child, 0)
    log.emit("after", who="parent", child=child, child_ok=wait_status == 0)


if __name__ == "__main__":
    if sys.argv[1] == "write":
        write(
            sys.argv[2],
            sys.argv[3],
            int(sys.argv[4]),
            int(sys.argv[5]),
            int(sys.argv[6]),
            sys.argv[7],
        )
    elif sys.argv[1] == "fork":
        fork(sys.argv[2])
    else:
        raise SystemExit(f"unknown mode {sys.argv[1]!r}")
