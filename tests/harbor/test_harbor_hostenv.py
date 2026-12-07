"""find_host_interpolation: where a task would read the environment of the harbor process."""

from __future__ import annotations

from pathlib import Path

import pytest

from cascadebench.harbor import HARBOR_COMPOSE_NAMES, find_host_interpolation

TOML = 'schema_version = "1.4"\n[task]\nname = "t/x"\n[agent]\ntimeout_sec = 60.0\n'


def _task(root: Path, toml: str = TOML, compose: str | None = None, where: str = "environment"):  # type: ignore[no-untyped-def]
    (root / "environment").mkdir(parents=True)
    (root / "task.toml").write_text(toml)
    if compose is not None:
        (root / where).mkdir(parents=True, exist_ok=True)
        (root / where / "docker-compose.yaml").write_text(compose)
    return root


def test_clean_task_has_no_references(tmp_path: Path) -> None:
    assert find_host_interpolation(_task(tmp_path / "t")) == ()


@pytest.mark.parametrize(
    "line",
    [
        "      - LEAK=${CASCADEBENCH_ANTHROPIC_API_KEY}",
        "      - LEAK=$CASCADEBENCH_ANTHROPIC_API_KEY",
        "      - LEAK=${CASCADEBENCH_ANTHROPIC_API_KEY:-x}",
        "    image: ${CASCADEBENCH_ANTHROPIC_API_KEY}  # inline comment does not hide it",
    ],
)
def test_compose_interpolation_is_found(tmp_path: Path, line: str) -> None:
    task = _task(tmp_path / "t", compose=f"services:\n  main:\n    environment:\n{line}\n")
    (ref,) = find_host_interpolation(task)
    assert ref.name == "CASCADEBENCH_ANTHROPIC_API_KEY" and ref.kind == "compose" and ref.line
    assert "CASCADEBENCH_ANTHROPIC_API_KEY" in ref.describe()


def test_compose_files_anywhere_in_the_task_are_scanned(tmp_path: Path) -> None:
    task = _task(tmp_path / "t", compose="x: ${SECRET_THING}\n", where="steps/one/tests")
    assert [r.name for r in find_host_interpolation(task)] == ["SECRET_THING"]


def test_harbor_names_task_env_keys_comments_and_escapes_are_not_references(
    tmp_path: Path,
) -> None:
    toml = TOML + '[environment.env]\nGREETING = "hello"\n'
    compose = (
        "# ${COMMENTED_OUT}\n"
        "services:\n  main:\n    build:\n      context: ${CONTEXT_DIR}\n"
        "    image: ${MAIN_IMAGE_NAME}\n    cpus: ${CPUS}\n"
        "    command: echo $$NOT_INTERPOLATED ${GREETING}\n"
    )
    assert find_host_interpolation(_task(tmp_path / "t", toml=toml, compose=compose)) == ()
    assert {"MAIN_IMAGE_NAME", "CONTEXT_DIR", "CPUS", "MEMORY"} <= HARBOR_COMPOSE_NAMES


def test_task_toml_templates_are_found(tmp_path: Path) -> None:
    toml = TOML + '[verifier.env]\nTOKEN_COPY = "${CASCADEBENCH_ANTHROPIC_API_KEY}"\n'
    (ref,) = find_host_interpolation(_task(tmp_path / "t", toml=toml))
    assert ref.kind == "task.toml" and ref.name == "CASCADEBENCH_ANTHROPIC_API_KEY"


def test_unreadable_task_toml_is_reported_not_trusted(tmp_path: Path) -> None:
    refs = find_host_interpolation(_task(tmp_path / "t", toml="not = [toml"))
    assert len(refs) == 1 and "unreadable" in refs[0].name


def test_overlay_is_scanned_with_harbor_names_only(tmp_path: Path) -> None:
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text("services:\n  main:\n    image: ${MAIN_IMAGE_NAME}\n    x: ${GREETING}\n")
    refs = find_host_interpolation(None, extra_compose=overlay)
    assert [(r.name, r.kind) for r in refs] == [("GREETING", "overlay")]
