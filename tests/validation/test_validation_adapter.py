"""The Harbor adapter: what it refuses to run, and the environment it runs Harbor in."""

from __future__ import annotations

from pathlib import Path

import pytest

from cascadebench.validation import _harbor


@pytest.mark.parametrize("agent", ["claude-code", "terminus-2", "codex", "aider", ""])
def test_only_free_local_agents_can_be_run(agent: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="refused"):
        _harbor.JobRequest(task_paths=(tmp_path,), agent=agent, job_name="vg-x", jobs_dir=tmp_path,
                           n_concurrent=1)  # fmt: skip


def test_oracle_and_nop_are_accepted(tmp_path: Path) -> None:
    for agent in ("oracle", "nop"):
        _harbor.JobRequest(task_paths=(tmp_path,), agent=agent, job_name="vg-x", jobs_dir=tmp_path,
                           n_concurrent=1)  # fmt: skip


def test_clean_env_drops_credentials_and_sets_tmpdir(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("CB_FIXTURE_GREETING", "from-host")
    env = _harbor._clean_env(tmp_path)
    assert "ANTHROPIC_API_KEY" not in env and "OPENAI_API_KEY" not in env
    assert "CB_FIXTURE_GREETING" not in env
    assert env["TMPDIR"] == str(tmp_path)
    assert env["HARBOR_TELEMETRY"] == "0"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    assert env["PATH"].split(":")[0].endswith("bin")


def test_dry_run_output_is_parsed() -> None:
    dash = chr(0x2014)
    text = f"Keys and model availability were not verified.\nDry run OK {dash} 3 trial(s); nothing was run.\n"
    match = _harbor._DRY_RUN_RE.search(text)
    assert match is not None and match.group(1) == "3"


def test_harbor_digest_matches_the_lock_format(repo_root: Path) -> None:
    digest = _harbor.harbor_digest(repo_root / "tasks/smoke/hello-smoke")
    assert digest is not None and digest.startswith("sha256:") and len(digest) == 71


def test_lint_rules_are_the_eighteen_documented() -> None:
    assert len(_harbor.lint_rules()) == 18


def test_backend_selection() -> None:
    assert _harbor.backend_name("cli") == "harbor-cli"
    expected = "cascadebench.harbor" if _harbor.module_backend() is not None else "harbor-cli"
    assert _harbor.backend_name("auto") == expected


def test_cli_backend_runs_several_tasks_only_as_a_whole_directory(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    request = _harbor.JobRequest(task_paths=(tmp_path / "a", tmp_path / "b", tmp_path / "c"),
                                 agent="oracle", job_name="vg-x", jobs_dir=tmp_path,
                                 n_concurrent=1)  # fmt: skip
    assert _harbor._cli_path(request) == tmp_path.resolve()
    partial = _harbor.JobRequest(task_paths=(tmp_path / "a", tmp_path / "b"), agent="nop",
                                 job_name="vg-x", jobs_dir=tmp_path, n_concurrent=1)  # fmt: skip
    with pytest.raises(ValueError):
        _harbor._cli_path(partial)
