"""Make the kernel cut a write short, the way a full disk does.

Usage::

    disk_full.py journal PATH LIMIT COUNT    register COUNT units in a new journal
    disk_full.py eventlog PATH LIMIT COUNT   emit COUNT events to a new log

The process limits the size of the files it may write to LIMIT bytes
(``RLIMIT_FSIZE``).  The write that crosses the limit is accepted only up to the limit, and
the retry fails with ``EFBIG``.  Exit status 3 means exactly that happened; 0 means everything
fitted.
"""

from __future__ import annotations

import errno
import resource
import signal
import sys

from cascadebench.checkpoint import RunJournal, WorkUnit
from cascadebench.eventlog import EventLog

if __name__ == "__main__":
    mode, path, limit, count = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    # Without this the kernel would kill the process with SIGXFSZ instead of returning EFBIG.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    try:
        if mode == "journal":
            journal = RunJournal(path, "limited-session", fsync=False)
            journal.register([WorkUnit({"unit": index}) for index in range(count)], "plan")
        else:
            log = EventLog(path, run_id="limited")
            for index in range(count):
                log.emit("fill", index=index, pad="x" * 100)
    except OSError as error:
        if error.errno != errno.EFBIG:
            raise
        sys.exit(3)
