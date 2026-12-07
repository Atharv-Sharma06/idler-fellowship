"""Child process for the run-journal crash and concurrency tests.

Usage::

    journal_worker.py JOURNAL SESSION UNITS EFFECTS [options]

The worker registers ``UNITS`` work units (payload ``{"unit": i}``), then claims and
completes units until none is runnable.  Every side effect of "running" a unit is appended to
the ``EFFECTS`` file, one line per effect::

    start <unit index> <attempt> <pid>
    done <unit index> <attempt> <pid>

Options:

``--hang-after N``   After claiming its (N+1)-th unit, write ``<EFFECTS>.hung`` and block for
                     ever, so that the parent can kill the process in the middle of a unit.
``--go FILE``        Wait for ``FILE`` to exist before claiming (a starting line for races).
``--ready FILE``     Create ``FILE`` once registration is done.
``--mode MODE``      ``next`` (default) uses ``claim_next``; ``race`` uses ``runnable()`` and
                     ``claim()`` and treats losing a race as normal.
``--work-ms MS``     Sleep this long while "running" each unit.
``--no-fsync``       Open the journal with ``fsync=False``.
``--no-register``    Do not register; the units must already be in the journal.
``--race-to-create`` Wait for the ``--go`` file before opening the journal at all (instead of
                     after registering), so that several workers race to create and register.
``--rendezvous P``   With ``--peers N``: after claiming its first unit, create
                     ``P.claimed-<pid>`` and wait until N such files exist before going on,
                     so that all N workers are certain to hold a unit at the same time.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from cascadebench.checkpoint import InvalidTransitionError, RunJournal, WorkUnit

PLAN_HASH = "plan-for-tests"
MAX_ATTEMPTS = 5


def make_units(count: int) -> list[WorkUnit]:
    """Return the work units every worker of a test agrees on."""
    return [WorkUnit({"unit": index}) for index in range(count)]


def result_for(index: int) -> dict[str, int]:
    """Return the deterministic result of unit ``index``."""
    return {"square": index * index}


def record(effects: str, text: str) -> None:
    fd = os.open(effects, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (text + "\n").encode("ascii"))
    finally:
        os.close(fd)


def wait_for_file(path: str) -> None:
    deadline = time.monotonic() + 60
    while not Path(path).exists():
        if time.monotonic() > deadline:
            raise SystemExit(f"timed out waiting for {path}")
        time.sleep(0.001)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("journal")
    parser.add_argument("session")
    parser.add_argument("units", type=int)
    parser.add_argument("effects")
    parser.add_argument("--hang-after", type=int, default=None)
    parser.add_argument("--go", default=None)
    parser.add_argument("--ready", default=None)
    parser.add_argument("--mode", choices=["next", "race"], default="next")
    parser.add_argument("--work-ms", type=float, default=0.0)
    parser.add_argument("--no-fsync", action="store_true")
    parser.add_argument("--no-register", action="store_true")
    parser.add_argument("--race-to-create", action="store_true")
    parser.add_argument("--rendezvous", default=None)
    parser.add_argument("--peers", type=int, default=1)
    options = parser.parse_args()

    if options.race_to_create:
        # Line up before the journal even exists, so that the workers race to create it.
        if options.ready:
            Path(options.ready).write_bytes(b"")
        wait_for_file(options.go)
    journal = RunJournal(options.journal, options.session, fsync=not options.no_fsync)
    if not options.no_register:
        journal.register(make_units(options.units), PLAN_HASH)
    if not options.race_to_create:
        if options.ready:
            Path(options.ready).write_bytes(b"")
        if options.go:
            wait_for_file(options.go)

    pid = os.getpid()
    claimed = 0

    def run(unit: WorkUnit, attempt: int) -> None:
        nonlocal claimed
        index = unit.payload["unit"]
        record(options.effects, f"start {index} {attempt} {pid}")
        claimed += 1
        if options.hang_after is not None and claimed > options.hang_after:
            Path(options.effects + ".hung").write_bytes(b"")
            while True:
                time.sleep(1)
        if options.rendezvous and claimed == 1:
            # Hold the first unit until every peer holds one too, so that each worker is
            # certain to take part however the processes happen to be scheduled.
            meeting = Path(options.rendezvous)
            Path(f"{meeting}.claimed-{pid}").write_bytes(b"")
            deadline = time.monotonic() + 120
            while len(list(meeting.parent.glob(f"{meeting.name}.claimed-*"))) < options.peers:
                if time.monotonic() > deadline:
                    raise SystemExit("timed out waiting for the other workers")
                time.sleep(0.001)
        if options.work_ms:
            time.sleep(options.work_ms / 1000)
        journal.complete(unit.unit_id, result_for(index))
        record(options.effects, f"done {index} {attempt} {pid}")

    if options.mode == "next":
        while (claim := journal.claim_next(MAX_ATTEMPTS)) is not None:
            run(claim.unit, claim.attempt)
    else:
        while candidates := journal.runnable(MAX_ATTEMPTS):
            for unit in candidates:
                try:
                    claim = journal.claim(unit.unit_id)
                except InvalidTransitionError:
                    continue  # another worker won the race for this unit
                run(claim.unit, claim.attempt)


if __name__ == "__main__":
    main()
