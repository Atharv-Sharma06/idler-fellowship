"""run_job against a fake ``harbor`` executable: real subprocess, real signals, no Docker.

The fake records its argv, environment, session, stdin and every signal it
receives into ``record.json``; ``mode.json`` next to it says how to behave
(how long to run, whether to ignore SIGINT, which exit code to return).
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
from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.budget import Ledger, SpendPermit, record_authorization, require_authorization
from cascadebench.harbor import (
    EnvFileError,
    JobLockedError,
    JobSpec,
    PaidJobRefusedError,
    job_is_locked,
    job_lock_path,
    run_job,
)

REPO = Path(__file__).resolve().parents[2]
SMOKE_TASK = REPO / "tasks" / "smoke" / "hello-smoke"

FAKE_HARBOR = textwrap.dedent(
    """\
    #!{python}
    import json, os, signal, sys, time
    from pathlib import Path

    here = Path(__file__).resolve().parent
    mode = json.loads((here / "mode.json").read_text())
    record = {{
        "argv": sys.argv,
        "env": dict(os.environ),
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "pgid": os.getpgid(0),
        "sid": os.getsid(0),
        "stdin_devnull": os.path.samestat(os.fstat(0), os.stat(os.devnull)),
        "signals": [],
    }}

    def save():
        tmp = here / "record.json.tmp"
        tmp.write_text(json.dumps(record))
        tmp.replace(here / "record.json")

    def on_signal(signum, frame):
        record["signals"].append(signum)
        save()
        if mode.get("ignore_sigint"):
            return
        time.sleep(mode.get("teardown_s", 0.2))
        sys.exit(130)

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    save()
    jobs_dir = Path(sys.argv[sys.argv.index("-o") + 1])
    job = sys.argv[sys.argv.index("--job-name") + 1]
    (jobs_dir / job).mkdir(parents=True, exist_ok=True)
    (jobs_dir / job / "config.json").write_text("{{}}")
    if mode.get("trial"):
        (jobs_dir / job / "hello-smoke__AbCdEf1").mkdir(exist_ok=True)
        (jobs_dir / job / "hello-smoke__AbCdEf1" / "trial.log").write_text("started")
    deadline = time.time() + mode.get("run_s", 0)
    while time.time() < deadline:
        time.sleep(0.05)
    sys.exit(mode.get("exit", 0))
    """
)

FAKE_DOCKER = textwrap.dedent(
    """\
    #!/bin/sh
    echo "$@" >> "$(dirname "$0")/docker-calls.log"
    exit 0
    """
)


class Fake:
    """Paths and helpers of one fake Harbor installation."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir(parents=True)
        self.harbor = self.bin / "harbor"
        self.harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
        self.harbor.chmod(0o755)
        self.docker = self.bin / "docker"
        self.docker.write_text(FAKE_DOCKER)
        self.docker.chmod(0o755)
        self.jobs = root / "jobs"
        self.tmp = root / "tmp"

    def mode(self, **mode: object) -> None:
        (self.bin / "mode.json").write_text(json.dumps(mode))

    def record(self) -> dict:
        path = self.bin / "record.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def spec(self, name: str = "rt-fake", **extra: object) -> JobSpec:
        return JobSpec(
            task_paths=(SMOKE_TASK,),
            agent="oracle",
            job_name=name,
            jobs_dir=self.jobs,
            n_concurrent=2,
            **extra,  # type: ignore[arg-type]
        )

    def run(self, spec: JobSpec | None = None, **kwargs: object):  # type: ignore[no-untyped-def]
        params = {
            "tmp_dir": self.tmp,
            "harbor_bin": self.harbor,
            "docker": str(self.docker),
            "parent_env": {
                **DIRTY,
                "PATH": os.environ["PATH"],
                "HOME": os.environ.get("HOME", "/"),
            },
            "poll_s": 0.05,
        }
        params.update(kwargs)
        return run_job(spec or self.spec(), **params)  # type: ignore[arg-type]


DIRTY = {
    "ANTHROPIC_API_KEY": "sk-ant-developer-key",
    "CLAUDE_CODE_OAUTH_TOKEN": "developer-oauth",
    "ANTHROPIC_BASE_URL": "https://proxy.example.invalid",
    "OPENAI_BASE_URL": "https://openai.example.invalid",
    "HARBOR_API_KEY": "hub",
    "PYTHONPATH": "/nowhere",
}


@pytest.fixture
def fake(tmp_path: Path) -> Fake:
    return Fake(tmp_path)


def test_child_gets_a_clean_environment_and_the_mandatory_flags(fake: Fake) -> None:
    fake.mode(run_s=0)
    outcome = fake.run()
    record = fake.record()
    env = record["env"]
    for name in DIRTY:
        assert name not in env, name
    assert env["TMPDIR"] == str(fake.tmp)
    assert env["HARBOR_TELEMETRY"] == "0"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    assert record["stdin_devnull"] is True
    assert record["sid"] == record["pid"] == record["pgid"]  # own session and process group
    assert record["cwd"] == str(fake.tmp / "harbor-cwd")
    argv = record["argv"]
    for flag in ("-c", "--job-name", "-o", "-n", "-k", "-y", "--quiet"):
        assert flag in argv
    assert argv[argv.index("--job-name") + 1] == "rt-fake"
    assert argv[argv.index("-n") + 1] == "2"
    config = json.loads(Path(argv[argv.index("-c") + 1]).read_text())
    assert config["agents"] == [{"name": "oracle", "kwargs": {}}]
    assert config["tasks"] == [{"path": str(SMOKE_TASK)}]
    assert outcome.exit_code == 0
    assert not outcome.stopped and not outcome.killed
    assert outcome.started
    # The config, log and lock live next to the job directory, never inside it.
    assert sorted(p.name for p in outcome.job_dir.iterdir()) == ["config.json"]
    assert outcome.config_path.parent == fake.jobs
    assert not job_is_locked(fake.jobs, "rt-fake")


def test_stop_event_sends_exactly_one_sigint_and_waits(fake: Fake) -> None:
    fake.mode(run_s=60, teardown_s=0.5)
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    start = time.monotonic()
    outcome = fake.run(stop_event=stop, stop_grace_s=20)
    assert time.monotonic() - start < 15
    assert fake.record()["signals"] == [signal.SIGINT]
    assert outcome.stopped and not outcome.killed and not outcome.timed_out
    assert outcome.exit_code == 130


def test_sigkill_only_as_a_last_resort(fake: Fake) -> None:
    fake.mode(run_s=60, ignore_sigint=True)
    stop = threading.Event()
    stop.set()
    # Set before launch: nothing is started at all.
    outcome = fake.run(stop_event=stop)
    assert outcome.exit_code is None and outcome.stopped and fake.record() == {}
    stop.clear()
    threading.Timer(0.5, stop.set).start()
    outcome = fake.run(stop_event=stop, stop_grace_s=1.0)
    assert fake.record()["signals"] == [signal.SIGINT]  # one SIGINT, then SIGKILL (uncatchable)
    assert outcome.killed and outcome.stopped
    assert outcome.exit_code == -signal.SIGKILL


def test_timeout_stops_the_job(fake: Fake) -> None:
    fake.mode(run_s=60)
    outcome = fake.run(timeout_s=0.5, stop_grace_s=10)
    assert outcome.timed_out and outcome.stopped
    assert fake.record()["signals"] == [signal.SIGINT]


def test_exit_code_is_recorded_not_trusted(fake: Fake) -> None:
    fake.mode(run_s=0, exit=1)
    outcome = fake.run()
    assert outcome.exit_code == 1
    assert outcome.trials == ()


def test_job_lock_is_exclusive_and_held_while_harbor_runs(fake: Fake) -> None:
    fake.mode(run_s=2)
    result: dict[str, object] = {}
    worker = threading.Thread(target=lambda: result.setdefault("outcome", fake.run()))
    worker.start()
    deadline = time.monotonic() + 10
    while not fake.record() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert job_is_locked(fake.jobs, "rt-fake")
    with pytest.raises(JobLockedError):
        fake.run()
    worker.join(30)
    assert not job_is_locked(fake.jobs, "rt-fake")
    assert job_lock_path(fake.jobs, "rt-fake").exists()


def test_lock_survives_the_runner_while_harbor_lives(fake: Fake, tmp_path: Path) -> None:
    """The lock fd is inherited, so a Harbor process left alone keeps the job locked."""
    fake.mode(run_s=3, ignore_sigint=True)
    script = tmp_path / "driver.py"
    script.write_text(
        textwrap.dedent(
            f"""
            from pathlib import Path
            from cascadebench.harbor import JobSpec, run_job
            spec = JobSpec(task_paths=(Path({str(SMOKE_TASK)!r}),), agent="oracle",
                           job_name="rt-fake", jobs_dir=Path({str(fake.jobs)!r}), n_concurrent=1)
            run_job(spec, tmp_dir=Path({str(fake.tmp)!r}), harbor_bin={str(fake.harbor)!r},
                    docker={str(fake.docker)!r}, poll_s=0.05)
            """
        )
    )
    driver = subprocess.Popen([sys.executable, str(script)])
    deadline = time.monotonic() + 15
    while not fake.record() and time.monotonic() < deadline:
        time.sleep(0.05)
    driver.kill()  # SIGKILL the runner; the fake harbor ignores the parent-death SIGINT
    driver.wait(10)
    assert job_is_locked(fake.jobs, "rt-fake")  # still held by the orphaned "harbor"
    deadline = time.monotonic() + 15
    while job_is_locked(fake.jobs, "rt-fake") and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not job_is_locked(fake.jobs, "rt-fake")
    assert fake.record()["signals"] == [signal.SIGINT]  # the parent-death signal arrived


def test_harbor_gets_sigint_when_the_runner_dies(fake: Fake, tmp_path: Path) -> None:
    fake.mode(run_s=60, teardown_s=0.2)
    script = tmp_path / "driver.py"
    script.write_text(
        textwrap.dedent(
            f"""
            from pathlib import Path
            from cascadebench.harbor import JobSpec, run_job
            spec = JobSpec(task_paths=(Path({str(SMOKE_TASK)!r}),), agent="oracle",
                           job_name="rt-fake", jobs_dir=Path({str(fake.jobs)!r}), n_concurrent=1)
            run_job(spec, tmp_dir=Path({str(fake.tmp)!r}), harbor_bin={str(fake.harbor)!r},
                    docker={str(fake.docker)!r}, poll_s=0.05)
            """
        )
    )
    driver = subprocess.Popen([sys.executable, str(script)])
    deadline = time.monotonic() + 15
    while not fake.record() and time.monotonic() < deadline:
        time.sleep(0.05)
    driver.kill()
    driver.wait(10)
    deadline = time.monotonic() + 10
    while not fake.record().get("signals") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert fake.record()["signals"] == [signal.SIGINT]
    deadline = time.monotonic() + 10
    while job_is_locked(fake.jobs, "rt-fake") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not job_is_locked(fake.jobs, "rt-fake")


def test_orphan_sweep_runs_after_every_job_that_has_trials(fake: Fake) -> None:
    fake.mode(run_s=0, trial=True)
    outcome = fake.run()
    calls = (fake.bin / "docker-calls.log").read_text()
    assert "ps -a" in calls and "label=com.docker.compose.project" in calls
    assert [t.status.value for t in outcome.trials] == ["KILLED"]  # a trial without result.json


def test_paid_job_refused_without_allow_paid(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    secrets = fake.root / ".env.experiment"
    secrets.write_text("CB_KEY=sk-test\n")
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="claude-code",
        job_name="rt-paid",
        jobs_dir=fake.jobs,
        n_concurrent=1,
        model="anthropic/claude-opus-5-5",
        api_key_name="CB_KEY",
        env_file=secrets,
    )

    def no_spawn(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a paid job must not start a process")

    monkeypatch.setattr(subprocess, "Popen", no_spawn)
    with pytest.raises(PaidJobRefusedError):
        fake.run(spec)
    assert not fake.jobs.exists()


def test_missing_task_directory_is_refused_before_launch(fake: Fake, tmp_path: Path) -> None:
    fake.mode(run_s=0)
    spec = JobSpec(
        task_paths=(tmp_path / "no-task",),
        agent="oracle",
        job_name="rt-x",
        jobs_dir=fake.jobs,
        n_concurrent=1,
    )
    with pytest.raises(FileNotFoundError):
        fake.run(spec)
    assert fake.record() == {}


# --------------------------------------------------------------------------- paid jobs (fix3, R5)


def _paid_spec(fake: Fake, name: str = "rt-paid", **extra: object) -> JobSpec:
    secrets = fake.root / ".env.experiment"
    secrets.write_text("CB_KEY=sk-test-launcher\nCB_EXTRA=extra-value\nCB_UNUSED=unused-value\n")
    params: dict[str, object] = {
        "task_paths": (SMOKE_TASK,),
        "agent": "claude-code",
        "job_name": name,
        "jobs_dir": fake.jobs,
        "n_concurrent": 1,
        "model": "anthropic/claude-opus-5-5",
        "api_key_name": "CB_KEY",
        "env_file": secrets,
    }
    params.update(extra)
    return JobSpec(**params)  # type: ignore[arg-type]


def _budget(
    fake: Fake, *, units: tuple[str, ...] = ("u1",), job: str = "rt-paid"
) -> tuple[Ledger, SpendPermit]:
    # A temporary ledger owned by this test; the authorization is a fixture, not an approval.
    ledger = Ledger(fake.root / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("10"), source="test grant", ref="t")
    record_authorization(
        ledger, experiment="e", limit=Decimal("5"), approved_by="pytest", instruction="fixture"
    )
    permit = require_authorization(
        ledger,
        experiment="e",
        estimates=dict.fromkeys(units, Decimal("1")),
        basis="test",
        note=f"cascadebench runner: run /x batch {job}",
    )
    return ledger, permit


def test_allow_paid_alone_launches_nothing(fake: Fake) -> None:
    fake.mode(run_s=0)
    with pytest.raises(PaidJobRefusedError, match="not enough"):
        fake.run(_paid_spec(fake), allow_paid=True)
    assert fake.record() == {} and not fake.jobs.exists()


def test_paid_job_with_its_reservation_launches_with_only_allowed_variables(fake: Fake) -> None:
    fake.mode(run_s=0)
    ledger, permit = _budget(fake)
    spec = _paid_spec(fake, env_allow=("CB_EXTRA",))
    fake.run(spec, allow_paid=True, permit=permit, ledger=ledger)
    env = fake.record()["env"]
    assert env["CB_KEY"] == "sk-test-launcher" and env["CB_EXTRA"] == "extra-value"
    assert "CB_UNUSED" not in env  # not allow-listed: ignored
    assert ledger.state().outstanding("e", "u1") == Decimal("1")  # settling is the caller's job


@pytest.mark.parametrize(
    ("units", "job", "match"),
    [
        (("u1", "u2"), "rt-paid", "paid trial"),  # one reservation per paid trial
        (("u1",), "rt-other", "does not name the job"),
    ],
)
def test_paid_job_refused_unless_the_permit_is_exactly_for_it(
    fake: Fake, units: tuple[str, ...], job: str, match: str
) -> None:
    fake.mode(run_s=0)
    ledger, permit = _budget(fake, units=units, job=job)
    with pytest.raises(PaidJobRefusedError, match=match):
        fake.run(_paid_spec(fake), allow_paid=True, permit=permit, ledger=ledger)
    assert fake.record() == {}


def test_paid_job_refused_once_its_reservation_is_settled_or_released(fake: Fake) -> None:
    fake.mode(run_s=0)
    ledger, permit = _budget(fake)
    ledger.release(experiment="e", units=["u1"], reason="test")
    with pytest.raises(PaidJobRefusedError, match="no longer hold"):
        fake.run(_paid_spec(fake), allow_paid=True, permit=permit, ledger=ledger)
    assert fake.record() == {}


def test_paid_job_refused_when_an_allowed_name_is_missing(fake: Fake) -> None:
    ledger, permit = _budget(fake)
    with pytest.raises(EnvFileError, match="env_allow"):
        fake.run(
            _paid_spec(fake, env_allow=("CB_MISSING",)),
            allow_paid=True,
            permit=permit,
            ledger=ledger,
        )


def test_paid_job_refused_on_a_task_that_reads_harbors_environment(
    fake: Fake, tmp_path: Path
) -> None:
    fake.mode(run_s=0)
    task = tmp_path / "leaky"
    (task / "environment").mkdir(parents=True)
    (task / "task.toml").write_text(SMOKE_TASK.joinpath("task.toml").read_text())
    (task / "environment" / "docker-compose.yaml").write_text(
        "services:\n  main:\n    environment:\n      - LEAK=${CB_KEY}\n"
    )
    ledger, permit = _budget(fake)
    with pytest.raises(PaidJobRefusedError, match="CB_KEY"):
        fake.run(
            _paid_spec(fake, task_paths=(task,)), allow_paid=True, permit=permit, ledger=ledger
        )
    assert fake.record() == {}
    # a free job on the same task is launched exactly as before
    free = JobSpec(
        task_paths=(task,), agent="oracle", job_name="rt-free", jobs_dir=fake.jobs, n_concurrent=1
    )
    fake.run(free)
    assert fake.record()["argv"]
