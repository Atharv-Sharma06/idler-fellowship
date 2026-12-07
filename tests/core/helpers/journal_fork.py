"""Use one RunJournal object on both sides of a fork().

Usage: ``journal_fork.py JOURNAL``

The parent registers four units and claims the first.  The forked child then claims and
completes the second unit through the journal object it inherited, and the parent carries on
afterwards.  A JSON summary is printed for the test to check against the journal.
"""

from __future__ import annotations

import json
import os
import sys

from cascadebench.checkpoint import RunJournal, WorkUnit

if __name__ == "__main__":
    journal = RunJournal(sys.argv[1], "forked-session", fsync=False)
    journal.register([WorkUnit({"unit": index}) for index in range(4)], "plan")
    mine = journal.claim_next(1)
    assert mine is not None
    sys.stdout.flush()

    child = os.fork()
    if child == 0:
        status = 1
        try:
            claim = journal.claim_next(1)
            assert claim is not None
            journal.complete(claim.unit_id, {"by": "child", "unit": claim.payload["unit"]})
            status = 0
        finally:
            os._exit(status)

    _, wait_status = os.waitpid(child, 0)
    journal.complete(mine.unit_id, {"by": "parent", "unit": mine.payload["unit"]})
    third = journal.claim_next(1)
    assert third is not None
    journal.complete(third.unit_id, {"by": "parent", "unit": third.payload["unit"]})
    json.dump({"parent": os.getpid(), "child": child, "child_ok": wait_status == 0}, sys.stdout)
