"""The clean environment of a Harbor process: nothing of the developer's leaks in."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from cascadebench.harbor import (
    FORBIDDEN_ENV_FILE_NAMES,
    HARBOR_COMPOSE_NAMES,
    EnvFileError,
    build_child_env,
    parse_env_file,
    select_env_values,
)

REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / "scripts" / "with_experiment_env.sh"

#: A developer shell full of things that must never reach Harbor.
DIRTY_PARENT = {
    "HOME": "/home/dev",
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "en_US.UTF-8",
    "TERM": "xterm-256color",
    "ANTHROPIC_API_KEY": "sk-ant-developer-key",
    "ANTHROPIC_AUTH_TOKEN": "developer-auth-token",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-developer-subscription",
    "ANTHROPIC_BASE_URL": "https://proxy.example.invalid",
    "OPENAI_BASE_URL": "https://openai-proxy.example.invalid",
    "OPENAI_API_KEY": "sk-openai-developer",
    "HARBOR_API_KEY": "harbor-hub-key",
    "CLAUDE_CODE_EFFORT_LEVEL": "low",
    "CLAUDE_CODE_MAX_TURNS": "7",
    "PYTHONPATH": "/tmp/evil",
    "LD_PRELOAD": "/tmp/evil.so",
    "HARBOR_TELEMETRY": "1",
    "LITELLM_LOCAL_MODEL_COST_MAP": "False",
    "TMPDIR": "/tmp",
    "DOCKER_HOST": "unix:///var/run/docker.sock",
    "DOCKER_CONFIG": "/home/dev/.docker",
    "SSH_AUTH_SOCK": "/tmp/ssh-agent",
    "VIRTUAL_ENV": "/home/dev/.venv",
}
LEAKS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
    "HARBOR_API_KEY",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "CLAUDE_CODE_MAX_TURNS",
    "PYTHONPATH",
    "LD_PRELOAD",
    "SSH_AUTH_SOCK",
    "VIRTUAL_ENV",
)


def test_only_the_base_variables_reach_the_child(tmp_path: Path) -> None:
    env = build_child_env(tmp_dir=tmp_path, parent_env=DIRTY_PARENT)
    assert set(env) == {
        "HOME",
        "PATH",
        "LANG",
        "TERM",
        "DOCKER_HOST",
        "DOCKER_CONFIG",
        "TMPDIR",
        "HARBOR_TELEMETRY",
        "LITELLM_LOCAL_MODEL_COST_MAP",
    }
    for name in LEAKS:
        assert name not in env
    assert env["TMPDIR"] == str(tmp_path) and env["TMPDIR"] != "/tmp"
    assert env["HARBOR_TELEMETRY"] == "0"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    assert env["HOME"] == "/home/dev"
    assert env["DOCKER_HOST"] == "unix:///var/run/docker.sock"
    for value in env.values():
        assert "developer" not in value


def test_defaults_for_missing_lang_and_term(tmp_path: Path) -> None:
    env = build_child_env(tmp_dir=tmp_path, parent_env={"HOME": "/h", "PATH": "/bin"})
    assert env["LANG"] == "C.UTF-8"
    assert env["TERM"] == "dumb"


def test_extra_path_is_prepended_once(tmp_path: Path) -> None:
    env = build_child_env(tmp_dir=tmp_path, parent_env=DIRTY_PARENT, extra_path="/opt/venv/bin")
    assert env["PATH"].split(os.pathsep)[0] == "/opt/venv/bin"
    again = build_child_env(
        tmp_dir=tmp_path,
        parent_env={**DIRTY_PARENT, "PATH": env["PATH"]},
        extra_path="/opt/venv/bin",
    )
    assert again["PATH"].split(os.pathsep).count("/opt/venv/bin") == 1


def test_env_file_variables_are_added_and_nothing_else(tmp_path: Path) -> None:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(
        "# experiment key\n"
        "export CASCADEBENCH_ANTHROPIC_API_KEY=sk-ant-experiment-123\n"
        "\n"
        "CB_NOTE='a literal $value with spaces'\n"
        'CB_OTHER="plain words"\n'
    )
    env = build_child_env(
        tmp_dir=tmp_path,
        env_file=secrets,
        parent_env=DIRTY_PARENT,
        env_allow=("CASCADEBENCH_ANTHROPIC_API_KEY", "CB_NOTE", "CB_OTHER"),
    )
    assert env["CASCADEBENCH_ANTHROPIC_API_KEY"] == "sk-ant-experiment-123"
    assert env["CB_NOTE"] == "a literal $value with spaces"
    assert env["CB_OTHER"] == "plain words"
    for name in LEAKS:
        assert name not in env


def test_env_file_is_an_allow_list(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Only allow-listed names pass; the others are named (never shown) in a warning."""
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(
        "CASCADEBENCH_ANTHROPIC_API_KEY=sk-ant-experiment-123\nCB_OTHER_KEY=other-secret-456\n"
    )
    with caplog.at_level("WARNING", logger="cascadebench.harbor.env"):
        env = build_child_env(
            tmp_dir=tmp_path,
            env_file=secrets,
            parent_env=DIRTY_PARENT,
            env_allow=("CASCADEBENCH_ANTHROPIC_API_KEY",),
        )
    assert env["CASCADEBENCH_ANTHROPIC_API_KEY"] == "sk-ant-experiment-123"
    assert "CB_OTHER_KEY" not in env
    assert "CB_OTHER_KEY" in caplog.text and "other-secret-456" not in caplog.text
    # default: nothing from the file passes
    bare = build_child_env(tmp_dir=tmp_path, env_file=secrets, parent_env=DIRTY_PARENT)
    assert "CASCADEBENCH_ANTHROPIC_API_KEY" not in bare and "CB_OTHER_KEY" not in bare
    assert select_env_values({"A": "1", "B": "2"}, ["B"]) == ({"B": "2"}, ("A",))


@pytest.mark.parametrize("name", sorted(HARBOR_COMPOSE_NAMES))
def test_env_file_may_not_define_harbor_compose_names(tmp_path: Path, name: str) -> None:
    """Task compose files may interpolate these; they must never carry env-file values."""
    assert name in FORBIDDEN_ENV_FILE_NAMES
    secrets = tmp_path / "env"
    secrets.write_text(f"{name}=x\n")
    with pytest.raises(EnvFileError, match=name):
        parse_env_file(secrets)


@pytest.mark.parametrize("name", [*sorted(FORBIDDEN_ENV_FILE_NAMES), "DOCKER_HOST"])
def test_env_file_may_not_define_implicit_names(tmp_path: Path, name: str) -> None:
    secrets = tmp_path / "env"
    secrets.write_text(f"{name}=x\n")
    with pytest.raises(EnvFileError, match=name):
        parse_env_file(secrets)


@pytest.mark.parametrize(
    "line",
    [
        "NOT A LINE",
        "1BAD=x",
        "KEY=$HOME",
        "KEY=`id`",
        "KEY=a b",
        'KEY="a$b"',
        'KEY="unterminated',
        "KEY='unterminated",
        "KEY=a;rm -rf /",
        "KEY=x\nKEY=y",
    ],
)
def test_env_file_rejects_anything_a_shell_would_expand(tmp_path: Path, line: str) -> None:
    secrets = tmp_path / "env"
    secrets.write_text(line + "\n")
    with pytest.raises(EnvFileError):
        parse_env_file(secrets)


def test_missing_env_file(tmp_path: Path) -> None:
    with pytest.raises(EnvFileError):
        parse_env_file(tmp_path / "absent")


# --------------------------------------------------------------------------- the shell launcher


def _launch(
    tmp_path: Path, *args: str, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    parent = {**DIRTY_PARENT, "PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/")}
    parent.update(extra_env or {})
    return subprocess.run(
        ["bash", str(LAUNCHER), *args],
        env=parent,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _env_lines(output: str) -> dict[str, str]:
    pairs = {}
    for line in output.splitlines():
        name, _, value = line.partition("=")
        pairs[name] = value
    return pairs


@pytest.mark.parametrize(
    "allow", [("CASCADEBENCH_ANTHROPIC_API_KEY", "CB_Q"), ("CASCADEBENCH_ANTHROPIC_API_KEY",), ()]
)
def test_launcher_script_builds_the_same_environment(
    tmp_path: Path, allow: tuple[str, ...]
) -> None:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-ant-experiment-123\nCB_Q='x y'\n")
    flags = [arg for name in allow for arg in ("--allow", name)]
    done = _launch(
        tmp_path, "--tmpdir", str(tmp_path / "t"), "--env-file", str(secrets), *flags, "env"
    )
    assert done.returncode == 0, done.stderr
    env = _env_lines(done.stdout)
    expected_python = build_child_env(
        tmp_dir=tmp_path / "t",
        env_file=secrets,
        parent_env={
            **DIRTY_PARENT,
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/"),
        },
        env_allow=allow,
    )
    # `env` itself adds nothing; bash may add PWD/SHLVL/_ only if a shell is in between.
    assert {k: v for k, v in env.items() if k not in ("PWD", "SHLVL", "_")} == expected_python
    for name in LEAKS:
        assert name not in env
    ignored = sorted({"CASCADEBENCH_ANTHROPIC_API_KEY", "CB_Q"} - set(allow))
    if ignored:
        assert "not allow-listed" in done.stderr and all(name in done.stderr for name in ignored)
        assert "sk-ant-experiment-123" not in done.stderr
    else:
        assert "not allow-listed" not in done.stderr


def test_launcher_script_refuses_an_allowed_name_the_file_lacks(tmp_path: Path) -> None:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk\n")
    args = ("--tmpdir", str(tmp_path / "t"), "--env-file", str(secrets))
    assert _launch(tmp_path, *args, "--allow", "CB_TYPO", "env").returncode == 2
    assert _launch(tmp_path, *args, "--allow", "1BAD", "env").returncode == 2
    no_file = ("--tmpdir", str(tmp_path / "t"), "--no-secrets", "--allow", "CB_X", "env")
    assert _launch(tmp_path, *no_file).returncode == 2


def test_launcher_script_without_secrets(tmp_path: Path) -> None:
    done = _launch(tmp_path, "--tmpdir", str(tmp_path / "t"), "--no-secrets", "env")
    assert done.returncode == 0, done.stderr
    env = _env_lines(done.stdout)
    assert env["TMPDIR"] == str(tmp_path / "t")
    for name in LEAKS:
        assert name not in env


@pytest.mark.parametrize(
    "content",
    [
        "ANTHROPIC_API_KEY=sk\n",
        "CLAUDE_CODE_OAUTH_TOKEN=x\n",
        "DOCKER_HOST=x\n",
        "K=$HOME\n",
        "K=1\nK=2\n",
    ],
)
def test_launcher_script_refuses_bad_env_files(tmp_path: Path, content: str) -> None:
    secrets = tmp_path / "env"
    secrets.write_text(content)
    done = _launch(tmp_path, "--tmpdir", str(tmp_path / "t"), "--env-file", str(secrets), "env")
    assert done.returncode == 2
    assert "sk" not in done.stdout


def test_launcher_script_requires_tmpdir_and_a_secrets_choice(tmp_path: Path) -> None:
    assert _launch(tmp_path, "--no-secrets", "env").returncode == 2
    assert _launch(tmp_path, "--tmpdir", str(tmp_path / "t"), "env").returncode == 2


def test_launcher_forbidden_list_matches_python() -> None:
    text = LAUNCHER.read_text()
    block = text.split('forbidden="', 1)[1].split('"', 1)[0]
    names = set(block.replace("\\\n", " ").split())
    assert names == set(FORBIDDEN_ENV_FILE_NAMES)
