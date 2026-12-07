"""Child process that takes a file lock, announces it, and holds it until it is killed.

Usage: ``lock_holder.py LOCK_FILE READY_FILE``
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from cascadebench.eventlog import file_lock

if __name__ == "__main__":
    with file_lock(sys.argv[1], timeout=30):
        Path(sys.argv[2]).write_text("locked", encoding="ascii")
        while True:
            time.sleep(1)
