"""Review: no credential leaks into or out of an experiment.

* the Harbor child environment holds none of the parent's credentials, only the
  experiment env file's variables (Python launcher and the shell launcher);
* the env file cannot switch Claude Code to another billing route;
* the experiment key never appears on a command line or in a file the runner
  writes (run directory: spec, manifests, journal, events, results, Harbor
  config, pid file, Harbor log).

Fake ``harbor`` / ``env`` executables only; nothing is paid, no Docker.
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path

import pytest

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.harbor import EnvFileError, JobSpec, build_child_env, parse_env_file, run_job
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    HarborJobAbortedError,
    run,
)

REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / "scripts" / "with_experiment_env.sh"
SECRET = "sk-ant-r1REVIEW-0123456789abcdefXYZ"

DOCKER_CREDENTIALS = {
    "DOCKER_TOKEN": "dckr_pat_r1-should-not-leak",
    "DOCKER_PASSWORD": "hunter2-r1",
    "DOCKER_HUB_API_KEY": "r1-hub-key",
}


# --------------------------------------------------------------------------- parent environment


def test_parent_credentials_never_reach_the_child(tmp_path: Path) -> None:
    parent = {
        "HOME": "/home/dev",
        "PATH": "/usr/bin",
        "ANTHROPIC_API_KEY": "dev-key",
        "ANTHROPIC_AUTH_TOKEN": "dev-token",
        "ANTHROPIC_BASE_URL": "http://evil",
        "ANTHROPIC_CUSTOM_HEADERS": "x: y",
        "CLAUDE_CODE_OAUTH_TOKEN": "oauth",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "AWS_BEARER_TOKEN_BEDROCK": "bedrock",
        "AWS_SECRET_ACCESS_KEY": "aws",
        "OPENAI_API_KEY": "openai",
        "OPENAI_BASE_URL": "http://evil",
        "HARBOR_API_KEY": "harbor",
        "GITHUB_TOKEN": "gh",
        "HF_TOKEN": "hf",
        "CASCADEBENCH_ANTHROPIC_API_KEY": "selected-only-from-the-env-file",
        "DOCKER_HOST": "unix:///var/run/docker.sock",
        **DOCKER_CREDENTIALS,
    }
    env = build_child_env(tmp_dir=tmp_path, parent_env=parent)
    leaked = sorted(
        name
        for name in env
        if name
        not in (
            "HOME",
            "PATH",
            "LANG",
            "TERM",
            "TMPDIR",
            "HARBOR_TELEMETRY",
            "LITELLM_LOCAL_MODEL_COST_MAP",
            "DOCKER_HOST",
        )
    )
    assert leaked == [], f"parent variables reached Harbor: {leaked}"


def _launch(
    tmp_path: Path, *args: str, extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    parent = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), **(extra or {})}
    return subprocess.run(
        ["bash", str(LAUNCHER), *args],
        env=parent,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_launcher_script_does_not_copy_docker_credentials(tmp_path: Path) -> None:
    done = _launch(
        tmp_path,
        "--tmpdir",
        str(tmp_path / "t"),
        "--no-secrets",
        "env",
        extra={"DOCKER_HOST": "unix:///var/run/docker.sock", **DOCKER_CREDENTIALS},
    )
    assert done.returncode == 0, done.stderr
    names = {line.partition("=")[0] for line in done.stdout.splitlines()}
    assert "DOCKER_HOST" in names
    assert not names & set(DOCKER_CREDENTIALS), sorted(names & set(DOCKER_CREDENTIALS))


# --------------------------------------------------------------------------- the env file


@pytest.mark.parametrize("name", ["CLAUDE_CODE_USE_BEDROCK", "AWS_BEARER_TOKEN_BEDROCK"])
def test_env_file_cannot_select_the_bedrock_route(tmp_path: Path, name: str) -> None:
    """Harbor's claude-code switches to Bedrock when either name is set in its own
    environment (agents/installed/claude_code.py:274-280): billing then goes to an
    AWS account the ledger knows nothing about, with the experiment key unused."""
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(f"CASCADEBENCH_ANTHROPIC_API_KEY={SECRET}\n{name}=1\n")
    with pytest.raises(EnvFileError):
        parse_env_file(secrets)
    done = _launch(tmp_path, "--tmpdir", str(tmp_path / "t"), "--env-file", str(secrets), "env")
    assert done.returncode == 2, done.stdout


@pytest.mark.parametrize(
    "line",
    [
        "K=a b",
        "K='a'b'",
        'K="$HOME"',
        "K=`id`",
        "K=$(id)",
        "K=a;id",
        "K=a\\",
        "export\tK=x",
        "K =x",
        " =x",
        "1K=x",
        "K='x' # comment",
    ],
)
def test_env_file_refuses_what_a_shell_would_interpret(tmp_path: Path, line: str) -> None:
    secrets = tmp_path / "env"
    secrets.write_text(line + "\n")
    with pytest.raises(EnvFileError):
        parse_env_file(secrets)
    done = _launch(tmp_path, "--tmpdir", str(tmp_path / "t"), "--env-file", str(secrets), "env")
    assert done.returncode == 2


def test_env_file_accepts_quoting_export_comments_crlf(tmp_path: Path) -> None:
    secrets = tmp_path / "env"
    secrets.write_text(
        "# comment\r\n\r\nexport CB_A=plain\r\nCB_B='with space'\r\nCB_C=\"dq\"\r\nCB_D=a=b\r\n"
    )
    assert parse_env_file(secrets) == {
        "CB_A": "plain",
        "CB_B": "with space",
        "CB_C": "dq",
        "CB_D": "a=b",
    }


# --------------------------------------------------------------------------- command lines and files

FAKE_ENV = textwrap.dedent(
    """\
    #!/bin/sh
    printf '%s\\n' "$@" > "$(dirname "$0")/env-argv.txt"
    exec /usr/bin/env "$@"
    """
)


def test_launcher_script_keeps_the_key_off_command_lines(tmp_path: Path) -> None:
    """The key must not be an argument of any process (``/proc/<pid>/cmdline`` is
    world-readable, and execve arguments are what audit logs record)."""
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "env").write_text(FAKE_ENV)
    (shim / "env").chmod(0o755)
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(f"CASCADEBENCH_ANTHROPIC_API_KEY={SECRET}\n")
    parent = {"PATH": f"{shim}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/")}
    done = subprocess.run(
        [
            "bash",
            str(LAUNCHER),
            "--tmpdir",
            str(tmp_path / "t"),
            "--env-file",
            str(secrets),
            "--allow",  # the env file is an allow-list (fix3): pass the key, so it is exported
            "CASCADEBENCH_ANTHROPIC_API_KEY",
            "true",
        ],
        env=parent,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    argv = (shim / "env-argv.txt").read_text() if (shim / "env-argv.txt").exists() else ""
    assert SECRET not in argv, "the experiment key was passed on env's command line"


FAKE_HARBOR = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    (here / "harbor-env.json").write_text(json.dumps(dict(os.environ)))
    (here / "harbor-argv.json").write_text(json.dumps(sys.argv))
    jobs_dir = Path(sys.argv[sys.argv.index("-o") + 1])
    job = sys.argv[sys.argv.index("--job-name") + 1]
    (jobs_dir / job).mkdir(parents=True, exist_ok=True)
    (jobs_dir / job / "config.json").write_text("{{}}")
    print("fake harbor ran")
    """
)


def test_paid_run_passes_only_the_selected_key_and_writes_it_nowhere(
    tmp_path: Path, tasks: list[Path], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "ANTHROPIC_API_KEY": "developer-key-r1",
        "CLAUDE_CODE_OAUTH_TOKEN": "developer-oauth-r1",
        "ANTHROPIC_BASE_URL": "http://developer-proxy",
        "HARBOR_API_KEY": "developer-harbor-r1",
    }.items():
        monkeypatch.setenv(name, value)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    harbor = bin_dir / "harbor"
    harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
    harbor.chmod(0o755)
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)

    secrets = tmp_path / "secrets" / ".env.experiment"
    secrets.parent.mkdir()
    secrets.write_text(f"CASCADEBENCH_ANTHROPIC_API_KEY={SECRET}\n")
    spec = ExperimentSpec(
        name="r1-nokey",
        tasks=tuple(tasks[:1]),
        conditions=(
            ConditionSpec(
                id="opus",
                agent="claude-code",
                model="anthropic/claude-opus-5-5",
                agent_version="2.1.100",
                api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
                cost=CostAssumption(expected_usd="0.4", upper_usd="1.25", assumption="fixture"),
            ),
        ),
        attempts=1,
        secrets_env_file=secrets,
    )
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("10"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-nokey",
        limit=Decimal("5"),
        approved_by="pytest",
        instruction="fixture",
    )
    run_dir = tmp_path / "run"
    launcher = functools.partial(run_job, harbor_bin=harbor, docker=str(docker), poll_s=0.05)
    with pytest.raises(HarborJobAbortedError):  # the fake runs no trial
        run(spec, run_dir=run_dir, settings=settings, ledger=ledger, launcher=launcher)

    harbor_env = json.loads((bin_dir / "harbor-env.json").read_text())
    assert harbor_env["CASCADEBENCH_ANTHROPIC_API_KEY"] == SECRET
    for name in (
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "HARBOR_API_KEY",
    ):
        assert name not in harbor_env
    assert SECRET not in (bin_dir / "harbor-argv.json").read_text()

    fragments = (SECRET, SECRET[-20:], SECRET[-12:], SECRET[-8:])
    hits = []
    for path in run_dir.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            hits += [f"{path.relative_to(run_dir)}" for frag in fragments if frag.encode() in data]
    assert hits == [], f"key material written to {sorted(set(hits))}"
    for path in ledger.path.parent.iterdir():
        assert SECRET[-8:].encode() not in path.read_bytes()
    # The ledger's reservation was released: the trial never started.
    assert ledger.experiment_balance("r1-nokey").reserved == 0


@pytest.mark.parametrize("name", ["HOME", "PATH", "DOCKER_HOST", "CB_TYPO_KEY"])
def test_selected_key_must_come_from_the_env_file(tmp_path: Path, name: str) -> None:
    """api_key_name = HOME would make Harbor send the home path as the API key (and
    scrub it from every trial file); a name the env file lacks must stop the launch."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    harbor = bin_dir / "harbor"
    harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
    harbor.chmod(0o755)
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(f"CASCADEBENCH_ANTHROPIC_API_KEY={SECRET}\n")
    spec = JobSpec(
        task_paths=(REPO / "tasks" / "smoke" / "hello-smoke",),
        agent="claude-code",
        model="anthropic/claude-opus-5-5",
        api_key_name=name,
        job_name="r1-keyname",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
        env_file=secrets,
    )
    parent = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "DOCKER_HOST": "unix:///x"}
    with pytest.raises(EnvFileError, match="api_key_name"):
        run_job(
            spec,
            tmp_dir=tmp_path / "tmp",
            harbor_bin=harbor,
            docker=str(docker),
            allow_paid=True,
            parent_env=parent,
            poll_s=0.05,
        )
    assert not (bin_dir / "harbor-env.json").exists()


def test_launcher_script_passes_no_exported_shell_functions(tmp_path: Path) -> None:
    """The parent may export bash functions (BASH_FUNC_name%%); none may reach Harbor."""
    done = _launch(
        tmp_path,
        "--tmpdir",
        str(tmp_path / "t"),
        "--no-secrets",
        "env",
        extra={"BASH_FUNC_probe%%": "() {  echo leaked\n}"},
    )
    assert done.returncode == 0, done.stderr
    assert "BASH_FUNC" not in done.stdout
    names = {line.partition("=")[0] for line in done.stdout.splitlines() if "=" in line}
    assert names == {
        "HOME",
        "PATH",
        "LANG",
        "TERM",
        "TMPDIR",
        "HARBOR_TELEMETRY",
        "LITELLM_LOCAL_MODEL_COST_MAP",
    }
