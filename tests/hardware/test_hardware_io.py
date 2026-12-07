"""The optional I/O test of cascadebench.hardware, run here on tiny files only."""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cascadebench import hardware as hw

MIB = 1 << 20


def leftovers(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def test_the_real_test_size_is_one_gibibyte_and_is_off_by_default():
    assert hw.IO_TEST_BYTES == 1 << 30
    assert hw.build_parser().parse_args([]).io_test is False
    assert hw.build_parser().parse_args(["--io-test"]).io_test is True


def test_io_test_writes_reads_and_deletes(tmp_path):
    result = hw.run_io_test(tmp_path, size_bytes=MIB, chunk_bytes=256 * 1024)
    assert result.available
    assert result.unavailable == {} or set(result.unavailable) <= {
        "write_mb_per_s",
        "read_mb_per_s",
    }
    assert result.directory == str(tmp_path)
    assert result.size_bytes == MIB
    assert result.write_seconds is not None and result.write_seconds >= 0
    assert result.read_seconds is not None and result.read_seconds >= 0
    assert result.page_cache_dropped in (True, False)
    assert leftovers(tmp_path) == [], "the temporary file is deleted"


def test_io_test_speed_is_megabytes_per_second(tmp_path):
    ticks = iter([10.0, 12.0, 20.0, 20.5])
    result = hw.run_io_test(
        tmp_path, size_bytes=4 * MIB, chunk_bytes=MIB, clock=lambda: next(ticks)
    )
    assert (result.write_seconds, result.read_seconds) == (2.0, 0.5)
    assert result.write_mb_per_s == pytest.approx(4 * MIB / 1e6 / 2.0, abs=0.05)
    assert result.read_mb_per_s == pytest.approx(4 * MIB / 1e6 / 0.5, abs=0.05)
    assert result.write_mb_per_s == 2.1
    assert result.read_mb_per_s == 8.4


def test_io_test_handles_a_size_that_is_not_a_multiple_of_the_chunk(tmp_path, monkeypatch):
    sizes: list[int] = []
    real_fsync = os.fsync

    def recording_fsync(descriptor: int) -> None:
        real_fsync(descriptor)
        sizes.append(os.fstat(descriptor).st_size)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    result = hw.run_io_test(tmp_path, size_bytes=MIB + 123, chunk_bytes=300_000)
    assert result.available
    assert sizes == [MIB + 123], "exactly the requested number of bytes was on disk"
    assert leftovers(tmp_path) == []


def test_io_test_creates_the_directory(tmp_path):
    target = tmp_path / ".scratch"
    result = hw.run_io_test(target, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert result.available
    assert target.is_dir()
    assert leftovers(target) == []


def test_io_test_creates_no_directory_but_its_own(tmp_path):
    """Regression: a mistyped repository root was created, parents and all, and written to."""
    target = tmp_path / "no" / "such" / "checkout" / ".scratch"
    result = hw.run_io_test(target, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert not result.available
    assert result.reason == (
        f"I/O test failed: {target.parent} does not exist, and the test creates no directory "
        "but its own"
    )
    assert leftovers(tmp_path) == [], "nothing was created"


def test_io_test_file_has_no_name_once_it_holds_data(tmp_path, monkeypatch):
    """The data lives behind an open descriptor only, so nothing can be left on disk."""
    seen: list[tuple[list[str], int, int]] = []
    real_fsync = os.fsync

    def recording_fsync(descriptor: int) -> None:
        real_fsync(descriptor)
        status = os.fstat(descriptor)
        seen.append((leftovers(tmp_path), status.st_nlink, status.st_size))

    monkeypatch.setattr(os, "fsync", recording_fsync)
    result = hw.run_io_test(tmp_path, size_bytes=256 * 1024, chunk_bytes=64 * 1024)
    assert result.available
    assert seen == [([], 0, 256 * 1024)], "all the data was written, and no name pointed at it"
    assert result.read_seconds is not None, "the nameless file was still read back in full"


KILLED_IO_TEST = """
import os, sys, time
from pathlib import Path
from cascadebench import hardware as hw

scratch, ready = Path(sys.argv[1]), Path(sys.argv[2])
real_fsync = os.fsync

def stall(descriptor):
    real_fsync(descriptor)
    ready.write_text(str(os.fstat(descriptor).st_size))
    time.sleep(120)

os.fsync = stall
hw.run_io_test(scratch, size_bytes=256 * 1024, chunk_bytes=64 * 1024)
"""


@pytest.mark.parametrize("signal_name", ["SIGKILL", "SIGTERM", "SIGHUP"])
def test_io_test_leaves_nothing_when_the_process_is_killed(tmp_path, signal_name):
    """Regression: killed in the middle of the test, the process left its file behind.

    ``finally`` does not run for a signal that ends the process, so a 1 GiB file
    stayed in the repository's scratch directory after a timeout, a closed
    terminal or a WSL shutdown.
    """
    scratch, ready = tmp_path / ".scratch", tmp_path / "ready"

    def bytes_on_disk() -> str:
        return ready.read_text() if ready.exists() else ""

    process = subprocess.Popen([sys.executable, "-c", KILLED_IO_TEST, str(scratch), str(ready)])
    try:
        deadline = time.monotonic() + 60
        while not bytes_on_disk() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert bytes_on_disk() == str(256 * 1024), "the child has all its data on disk"
        process.send_signal(getattr(signal, signal_name))
        assert process.wait(timeout=60) == -getattr(signal, signal_name)
    finally:
        process.kill()
        process.wait()
    assert leftovers(scratch) == []


def test_io_test_removes_the_file_where_an_open_file_cannot_be_unlinked(tmp_path, monkeypatch):
    """Some filesystems refuse to unlink an open file; the file is then removed at the end."""
    attempts: list[bool] = []
    real_unlink = Path.unlink

    def unlink_only_closed_files(self, *args, **kwargs):
        still_open = not attempts
        attempts.append(still_open)
        if still_open:
            raise PermissionError(13, "Permission denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink_only_closed_files)
    result = hw.run_io_test(tmp_path, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert result.available
    assert attempts == [True, False]
    assert leftovers(tmp_path) == []


def test_io_test_measures_the_fsync(tmp_path, monkeypatch):
    synced: list[int] = []
    real_fsync = os.fsync

    def recording_fsync(descriptor: int) -> None:
        synced.append(descriptor)
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    hw.run_io_test(tmp_path, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert len(synced) == 1


def test_io_test_reports_when_the_page_cache_cannot_be_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(hw, "_drop_page_cache", lambda descriptor: False)
    result = hw.run_io_test(tmp_path, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert result.page_cache_dropped is False


def test_drop_page_cache_copes_with_refusal_and_absence(tmp_path, monkeypatch):
    path = tmp_path / "file"
    path.write_bytes(b"x")
    with path.open("rb") as handle:
        if hasattr(os, "posix_fadvise"):
            # Whether the kernel accepts the request depends on the filesystem under tmp_path.
            assert hw._drop_page_cache(handle.fileno()) in (True, False)

            def refuse(*args):
                raise OSError("not supported")

            monkeypatch.setattr(os, "posix_fadvise", refuse)
            assert hw._drop_page_cache(handle.fileno()) is False
        monkeypatch.delattr(os, "posix_fadvise", raising=False)
        assert hw._drop_page_cache(handle.fileno()) is False


def test_io_test_refuses_when_space_is_short(tmp_path, monkeypatch):
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage._replace(free=MIB))
    result = hw.run_io_test(tmp_path, size_bytes=MIB, chunk_bytes=MIB)
    assert not result.available
    assert result.reason == (
        "I/O test failed: only 1.00 MiB free; the test wants twice its 1.00 MiB file"
    )
    assert leftovers(tmp_path) == [], "nothing was written"


def test_io_test_cleans_up_when_the_write_fails(tmp_path, monkeypatch):
    def failing_fsync(descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", failing_fsync)
    result = hw.run_io_test(tmp_path, size_bytes=64 * 1024, chunk_bytes=16 * 1024)
    assert not result.available
    assert result.reason == "I/O test failed: No space left on device"
    assert result.write_mb_per_s is None
    assert result.directory == str(tmp_path)
    assert leftovers(tmp_path) == [], "the partial file is removed"


def test_io_test_unusable_directory_is_reported_not_raised(tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a directory")
    result = hw.run_io_test(blocker / "inside", size_bytes=1024, chunk_bytes=1024)
    assert not result.available
    assert result.reason is not None
    assert result.reason.startswith("I/O test failed: ")
    assert blocker.read_text() == "not a directory"


@pytest.mark.parametrize(("size", "chunk"), [(0, 1024), (-5, 1024), (1024, 0)])
def test_io_test_rejects_nonsense_sizes(tmp_path, size, chunk):
    result = hw.run_io_test(tmp_path, size_bytes=size, chunk_bytes=chunk)
    assert not result.available
    assert result.reason == "I/O test failed: the file size and the chunk size must be positive"
    assert leftovers(tmp_path) == []


def test_io_test_too_fast_to_measure_gives_no_speed(tmp_path):
    result = hw.run_io_test(tmp_path, size_bytes=1024, chunk_bytes=1024, clock=lambda: 5.0)
    assert result.available
    assert result.write_mb_per_s is None
    assert result.read_mb_per_s is None
    assert result.unavailable == {
        "write_mb_per_s": "the elapsed time was too short to measure",
        "read_mb_per_s": "the elapsed time was too short to measure",
    }
