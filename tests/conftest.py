"""Fixtures shared by every test directory.

The runner refuses to start a batch, and stops a running one, when free disk space is below
``limits.min_free_disk_gib`` (docs/RUNNER.md 5.6).  A test must not depend on how full the
machine's disks are (``/tmp`` is a 20 GiB tmpfs on the development workstation, below the default
floor), so every test reads a fake, ample free space unless it passes its own
:class:`cascadebench.runner.DiskSpace` reader (the disk-watch tests do).  A test that runs the
runner in a subprocess passes such a reader itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

#: What the fake reader reports: 1 PiB, far above any floor.
AMPLE_FREE_BYTES = 1024**5


def _ample(_path: Path) -> int:
    return AMPLE_FREE_BYTES


@pytest.fixture(autouse=True)
def _ample_disk_space() -> Iterator[None]:
    # Set and restored by hand, not through ``monkeypatch``: some tests call
    # ``monkeypatch.undo()`` in the middle and must keep the fake.
    from cascadebench.runner import diskwatch

    saved = diskwatch.real_free_bytes
    diskwatch.real_free_bytes = _ample
    try:
        yield
    finally:
        diskwatch.real_free_bytes = saved
