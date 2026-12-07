"""Writer: atomic materialisation, immutability, used instances, crashes, mtimes, modes."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from gen_helpers import REPO_ROOT, ChangedMiniFamily, MiniFamily

from cascadebench.generate import (
    GenerationConfig,
    InstanceConflictError,
    InstanceUsedError,
    MasterSeed,
    OutputRoot,
    _pure,
    content_mtime_ns,
    generate,
    mark_used,
    normalise_mtimes,
    render_instance,
    write_instance,
    writer,
)
from cascadebench.generate.writer import check_mtimes
from cascadebench.hashing import hash_tree

SEED = MasterSeed("writer", 424242, public=True)


def _rendered(index: int = 0, family: MiniFamily | None = None):
    return render_instance(family or MiniFamily(), SEED, index, GenerationConfig())


def test_write_creates_exactly_the_rendered_files(work: Path) -> None:
    rendered = _rendered()
    outcome = write_instance(work, rendered)
    assert outcome.task == "created" and outcome.controls == "created"
    task = OutputRoot(work).task_dir(rendered.name)
    assert outcome.task_dir == task
    assert hash_tree(task).digest == rendered.tree_digest
    for path, spec in rendered.files.items():
        assert (task / path).read_bytes() == spec.content
    assert hash_tree(outcome.controls_dir).digest == rendered.controls_digest
    assert sorted(p.name for p in (work / "tasks").iterdir()) == [rendered.name]
    assert list((work / ".staging").iterdir()) == []


def test_modes_do_not_depend_on_the_umask(work: Path) -> None:
    rendered = _rendered()
    previous = os.umask(0o077)
    try:
        write_instance(work, rendered)
    finally:
        os.umask(previous)
    task = OutputRoot(work).task_dir(rendered.name)
    for path in task.rglob("*"):
        mode = stat.S_IMODE(path.stat().st_mode)
        executable = path.is_dir() or rendered.files[path.relative_to(task).as_posix()].executable
        assert mode == (0o755 if executable else 0o644), path


def test_mtimes_are_content_derived(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    task = OutputRoot(work).task_dir(rendered.name)
    for path, spec in rendered.files.items():
        assert (task / path).stat().st_mtime_ns == content_mtime_ns(spec.content)
    for directory in [task, *(p for p in task.rglob("*") if p.is_dir())]:
        assert directory.stat().st_mtime_ns == _pure.BASE_MTIME_NS
    assert check_mtimes(task) == []


def test_same_size_files_of_different_tasks_get_different_mtimes(work: Path) -> None:
    # The stale-build-context hazard: same name, same size, same mtime, different bytes.
    a, b = _rendered(0), _rendered(1)
    write_instance(work, a)
    write_instance(work, b)
    root = OutputRoot(work)
    instruction_a = root.task_dir(a.name) / "instruction.md"
    instruction_b = root.task_dir(b.name) / "instruction.md"
    assert instruction_a.read_bytes() != instruction_b.read_bytes()
    assert instruction_a.stat().st_mtime_ns != instruction_b.stat().st_mtime_ns


def test_normalise_mtimes_repairs_touched_files(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    task = OutputRoot(work).task_dir(rendered.name)
    os.utime(task / "instruction.md", ns=(1, 1))
    assert check_mtimes(task) == ["instruction.md"]
    assert normalise_mtimes(task) == len(rendered.files)
    assert check_mtimes(task) == []


def test_identical_rewrite_does_nothing(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    task = OutputRoot(work).task_dir(rendered.name)
    before = {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in task.rglob("*")}
    outcome = write_instance(work, _rendered())
    assert outcome.task == "unchanged" and outcome.controls == "unchanged"
    assert {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in task.rglob("*")} == before


def test_differing_instance_is_refused_without_regenerate(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    task = OutputRoot(work).task_dir(rendered.name)
    (task / "instruction.md").write_bytes(b"tampered\n")
    tampered = hash_tree(task).digest
    with pytest.raises(InstanceConflictError, match=r"instruction\.md"):
        write_instance(work, rendered)
    assert hash_tree(task).digest == tampered  # untouched
    outcome = write_instance(work, rendered, regenerate=True)
    assert outcome.task == "replaced"
    assert hash_tree(task).digest == rendered.tree_digest
    assert list((work / ".staging").iterdir()) == []


def test_used_marker_protects_even_against_regenerate(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    marker = mark_used(work, rendered.name, note="pilot run")
    assert marker.is_file()
    task = OutputRoot(work).task_dir(rendered.name)
    (task / "instruction.md").write_bytes(b"tampered\n")
    with pytest.raises(InstanceUsedError):
        write_instance(work, rendered, regenerate=True)
    assert (task / "instruction.md").read_bytes() == b"tampered\n"


def test_missing_used_instance_is_only_restored_byte_identical(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    mark_used(work, rendered.name)
    task = OutputRoot(work).task_dir(rendered.name)
    shutil.rmtree(task)
    assert write_instance(work, rendered).task == "restored"
    assert hash_tree(task).digest == rendered.tree_digest
    shutil.rmtree(task)
    other = _rendered(family=ChangedMiniFamily())
    assert other.name == rendered.name and other.tree_digest != rendered.tree_digest
    with pytest.raises(InstanceUsedError):
        write_instance(work, other, regenerate=True)
    assert not task.exists()


def test_manifest_used_flag_protects(work: Path) -> None:
    result = generate(MiniFamily(), SEED, [0], work)
    name = result.outcomes[0].name
    mark_used(work, name)
    (work / "used" / f"{name}.json").unlink()  # the manifest alone must still protect it
    task = OutputRoot(work).task_dir(name)
    (task / "instruction.md").write_bytes(b"x\n")
    with pytest.raises(InstanceUsedError):
        generate(MiniFamily(), SEED, [0], work, regenerate=True)


def test_exception_mid_write_leaves_no_partial_instance(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rendered = _rendered()
    calls = {"n": 0}
    original = writer._write_file

    def failing(path: Path, content: bytes, mode: int) -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError(28, "No space left on device (simulated)")
        original(path, content, mode)

    monkeypatch.setattr(writer, "_write_file", failing)
    with pytest.raises(OSError, match="simulated"):
        write_instance(work, rendered)
    root = OutputRoot(work)
    assert not root.task_dir(rendered.name).exists()
    assert list(root.staging.iterdir()) == []
    monkeypatch.setattr(writer, "_write_file", original)
    assert write_instance(work, rendered).task in ("created",)


_CRASH_SCRIPT = textwrap.dedent(
    """
    import os, sys
    sys.path.insert(0, sys.argv[2])
    from gen_helpers import MiniFamily
    from cascadebench.generate import GenerationConfig, MasterSeed, render_instance, write_instance
    from cascadebench.generate import writer

    rendered = render_instance(MiniFamily(), MasterSeed("writer", 424242, public=True), 0,
                               GenerationConfig())
    original = writer._write_file
    count = [0]
    def dying(path, content, mode):
        count[0] += 1
        if count[0] == int(sys.argv[3]):
            os._exit(9)  # the process dies here, no cleanup of any kind
        original(path, content, mode)
    writer._write_file = dying
    write_instance(sys.argv[1], rendered)
    """
)


@pytest.mark.parametrize("die_at", [1, 2, 7])  # 1 control file, then 6 task files
def test_process_death_mid_write_leaves_no_partial_instance(work: Path, die_at: int) -> None:
    script = work / "crash.py"
    script.write_text(_CRASH_SCRIPT)
    completed = subprocess.run(
        [sys.executable, str(script), str(work / "root"), str(Path(__file__).parent), str(die_at)],
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 9, completed.stderr
    rendered = _rendered()
    root = OutputRoot(work / "root")
    assert not root.task_dir(rendered.name).exists()
    leftovers = list(root.staging.iterdir())
    assert leftovers, "the dead writer should have left its staging directory"
    outcome = write_instance(root.root, rendered)
    assert outcome.task == "created"
    assert hash_tree(root.task_dir(rendered.name)).digest == rendered.tree_digest
    assert list(root.staging.iterdir()) == []


def test_controls_live_outside_the_task(work: Path) -> None:
    rendered = _rendered()
    write_instance(work, rendered)
    root = OutputRoot(work)
    control = root.controls_dir(rendered.name) / "wrong.sh"
    assert control.is_file() and os.access(control, os.X_OK)
    assert not any("wrong" in p.name for p in root.task_dir(rendered.name).rglob("*"))
    assert root.controls_dir(rendered.name).parent != root.tasks
