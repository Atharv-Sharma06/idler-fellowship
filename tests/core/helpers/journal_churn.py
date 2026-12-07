"""One participant in a journal that is written, damaged and read at the same time.

Usage: ``journal_churn.py ROLE JOURNAL STOP_FILE``

Every participant works in a loop until ``STOP_FILE`` exists (doing at least one round) and
then prints one JSON report.

``worker``    Claims and completes units through a shared session, registering a fresh batch
              whenever it runs out, so the journal keeps growing.
``saboteur``  Does what a writer killed in mid-write does: takes the writers' lock, appends an
              unterminated fragment, and lets go.  The next writer has to clean up.
``reader``    Replays the journal over and over without the lock, both from scratch and
              through a long-lived ``RunJournal``.  It must never see corruption: a fragment
              is not damage, and neither is a write or a repair that is in progress.  Only a
              strict replay may complain, and only about a torn final line.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from cascadebench.checkpoint import (
    JournalCorruptError,
    RunJournal,
    WorkUnit,
    read_journal,
    replay_journal,
)
from cascadebench.eventlog import file_lock

SESSION = "churn"
PLAN = "churn-plan"
BATCH = 200


def worker(path: str, stop: Path) -> dict[str, object]:
    journal = RunJournal(path, SESSION, fsync=False)
    pid = os.getpid()
    done = 0
    batches = 0
    while True:
        claim = journal.claim_next(3)
        if claim is None:
            batch = [WorkUnit({"worker": pid, "batch": batches, "unit": n}) for n in range(BATCH)]
            journal.register(batch, PLAN)
            batches += 1
        else:
            journal.complete(claim.unit_id, {"square": claim.payload["unit"] ** 2})
            done += 1
        if stop.exists():
            return {"done": done}


def saboteur(path: str, stop: Path) -> dict[str, object]:
    fragments = 0
    while True:
        with file_lock(path + ".lock", 30), Path(path).open("r+b") as handle:
            size = handle.seek(0, os.SEEK_END)
            ends_cleanly = True
            if size:
                handle.seek(size - 1)
                ends_cleanly = handle.read(1) == b"\n"
            if ends_cleanly:
                handle.seek(0, os.SEEK_END)
                handle.write(b'{"seq":424242,"ts":"cut short","type":"cl' * (1 + fragments % 150))
                fragments += 1
        if stop.exists():
            return {"fragments": fragments}
        time.sleep(0.002)


def reader(path: str, stop: Path) -> dict[str, object]:
    journal = RunJournal(path, "observer", fsync=False)
    reads = 0
    newest = 0
    problems: list[str] = []
    while True:
        try:
            state = replay_journal(path)
            if state.records < newest:
                problems.append(f"the journal went backwards: {newest} -> {state.records}")
            newest = state.records
            journal.state()
            sum(1 for _ in read_journal(path))
        except JournalCorruptError as error:
            problems.append(f"tolerant read: {error}")
        try:
            replay_journal(path, strict=True)
        except JournalCorruptError as error:
            if "torn write" not in str(error):
                problems.append(f"strict read: {error}")
        reads += 1
        if stop.exists():
            return {"reads": reads, "problems": problems[:5], "problem_count": len(problems)}


if __name__ == "__main__":
    role = {"worker": worker, "saboteur": saboteur, "reader": reader}[sys.argv[1]]
    report = role(sys.argv[2], Path(sys.argv[3]))
    json.dump({"role": sys.argv[1], **report}, sys.stdout)
