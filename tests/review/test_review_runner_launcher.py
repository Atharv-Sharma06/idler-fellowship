"""Review: run_job's stop protocol is "exactly one SIGINT, then wait" on every path.

A fake ``harbor`` executable (a real subprocess, no Docker, nothing paid)
records every signal it receives.  Its SIGINT handler takes a moment to "tear
down", like Harbor does, so a second SIGINT arrives while it is still busy.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from cascadebench.harbor import JobSpec, run_job

REPO = Path(__file__).resolve().parents[2]
SMOKE_TASK = REPO / "tasks" / "smoke" / "hello-smoke"

FAKE_HARBOR = textwrap.dedent(
    """\
    #!{python}
    import json, signal, sys, time
    from pathlib import Path

    here = Path(__file__).resolve().parent
    record = {{"signals": []}}

    def save():
        tmp = here / "record.json.tmp"
        tmp.write_text(json.dumps(record))
        tmp.replace(here / "record.json")

    def on_signal(signum, frame):
        record["signals"].append(signum)
        save()
        time.sleep(1.0)  # teardown
        sys.exit(130)

    signal.signal(signal.SIGINT, on_signal)
    save()
    jobs_dir = Path(sys.argv[sys.argv.index("-o") + 1])
    job = sys.argv[sys.argv.index("--job-name") + 1]
    (jobs_dir / job).mkdir(parents=True, exist_ok=True)
    while True:
        time.sleep(0.05)
    """
)


def _install(root: Path) -> tuple[Path, Path]:
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True)
    harbor = bin_dir / "harbor"
    harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
    harbor.chmod(0o755)
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    return harbor, docker


def test_interrupt_during_teardown_sends_no_second_sigint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop was requested, the one SIGINT went out, and while Harbor tears down
    the supervising thread is interrupted (Ctrl-C without signal handlers, or
    any exception).  docs/RUNNER.md 1.1: never a second SIGINT."""
    harbor, docker = _install(tmp_path)
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="oracle",
        job_name="r1-sigint",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
    )
    original_wait = subprocess.Popen.wait
    interrupted: list[bool] = []

    def wait(self: subprocess.Popen[Any], timeout: float | None = None) -> int:
        if timeout is not None and not interrupted and str(harbor) in " ".join(map(str, self.args)):
            interrupted.append(True)
            time.sleep(0.2)
            raise KeyboardInterrupt  # arrives while Harbor handles the first SIGINT
        return original_wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    with pytest.raises(KeyboardInterrupt):
        run_job(
            spec,
            tmp_dir=tmp_path / "tmp",
            stop_event=stop,
            harbor_bin=harbor,
            docker=str(docker),
            parent_env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
            poll_s=0.05,
            stop_grace_s=10.0,
        )
    record = json.loads((harbor.parent / "record.json").read_text())
    assert interrupted == [True]
    assert record["signals"] == [signal.SIGINT], f"Harbor received {record['signals']}"
