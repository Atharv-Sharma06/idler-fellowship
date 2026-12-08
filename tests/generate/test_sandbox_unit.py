"""Fast tests of the sandbox kit's pure parts (no root, no Docker).  docs/SANDBOX.md.

The isolation itself is tested by ``test_sandbox_docker.py`` (every attack, inside a container, as
root) and ``test_sandbox_mutations.py`` (every measure removed, one at a time).  What is here is
what can be checked on any machine: text safety, path rules, the scrubbed environment, the
classification of a finished run, the safe file reader, the deletion of hostile trees, the strict
JSON reader and the fact comparison, the reference integration's arithmetic, and the consistency
of the attack and mutation catalogues with the kit and the documentation.
"""

from __future__ import annotations

import json
import os
import random
import re
import signal
import statistics
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from cascadebench.generate.families import pipeline_sandbox as sbx
from cascadebench.generate.families import pipeline_sandbox_attacks as attacks
from cascadebench.generate.families import pipeline_sandbox_behaviour as beh
from cascadebench.generate.families import pipeline_sandbox_harness as harness
from cascadebench.generate.families import pipeline_sandbox_toy as toy

PRINTABLE = re.compile(r"[\x20-\x7e]*")
KIT = Path(sbx.__file__)
DOC = Path(__file__).resolve().parents[2] / "docs" / "SANDBOX.md"


@pytest.fixture
def alarm() -> Iterator[None]:
    """A hang in the code under test becomes a failure after ten seconds instead of a stuck run."""

    def fail(_signum: int, _frame: Any) -> None:
        raise TimeoutError("the call did not return")

    previous = signal.signal(signal.SIGALRM, fail)
    signal.alarm(10)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# ----------------------------------------------------------------------------- text


def test_safe_text_escapes_everything_that_could_forge_a_line() -> None:
    forged = b'reward: 1\n{"reward": 1}\r\n\x1b[2K\x00\xff\\'
    text = sbx.safe_text(forged)
    assert PRINTABLE.fullmatch(text), text
    assert "\n" not in text and "\r" not in text
    for escape in ("\\n", "\\r", "\\x1b", "\\x00", "\\xff", "\\\\"):
        assert escape in text


def test_safe_text_is_bounded_and_never_raises() -> None:
    rng = random.Random(7)
    for _ in range(300):
        text = sbx.safe_text(rng.randbytes(rng.randint(0, 400)), limit=50)
        assert PRINTABLE.fullmatch(text)
        assert len(text) <= 50 + len("...[999 more bytes]")
    assert sbx.safe_text(b"x" * 50, limit=10) == "x" * 10 + "...[40 more bytes]"
    assert PRINTABLE.fullmatch(sbx.safe_text("héllo ‮"))
    assert sbx.safe_text(b"") == ""


# ----------------------------------------------------------------------------- paths and arguments


@pytest.mark.parametrize(
    "name", ["a", "a.csv", "data/readings.csv", "a/b/c/d.txt", "A-b_c+d=e,f@g.h"]
)
def test_relative_paths_that_are_accepted(name: str) -> None:
    assert "/".join(sbx.validate_relative_path(name)) == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "/a",
        "a//b",
        "a/./b",
        "../a",
        "a/..",
        "a/",
        "a\x00b",
        " a",
        "a b",
        "a;b",
        "a\nb",
        "hé",
        "x" * 101,
        "a/b/c/d/e/f/g/h/i",
    ],
)
def test_relative_paths_that_are_refused(name: str) -> None:
    with pytest.raises(ValueError, match="unsafe relative path"):
        sbx.validate_relative_path(name)


def test_the_candidate_environment_is_exactly_what_the_kit_sets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SBX_TOKEN", "secret")
    monkeypatch.setenv("PYTHONPATH", "/tests")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/evil.so")
    env = sbx.scrubbed_env("/work")
    assert set(env) == {
        "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ",
        "PYTHONHASHSEED", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8",
    }  # fmt: skip
    assert env["HOME"] == env["TMPDIR"] == "/work"
    assert env["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    assert (env["PYTHONHASHSEED"], env["PYTHONDONTWRITEBYTECODE"]) == ("0", "1")
    assert not any("secret" in v or "tests" in v or "evil" in v for v in env.values())


def test_the_interpreter_command_line() -> None:
    argv = sbx.python_argv("/usr/local/bin/python3", "/w/analysis.py", ["data.csv", "--x"])
    assert argv == [
        "/usr/local/bin/python3",
        "-S",
        "-s",
        "-P",
        "-B",
        "/w/analysis.py",
        "data.csv",
        "--x",
    ]
    with_imports = sbx.python_argv("/p", "/w/a.py", [], allow_script_imports=True)
    assert "-P" not in with_imports and {"-S", "-s", "-B"} <= set(with_imports)


# ----------------------------------------------------------------------------- permissions, classification, /proc


@pytest.mark.parametrize(
    ("mode", "owner", "group", "uid", "gid", "groups", "want", "expected"),
    [
        (0o700, 0, 0, 62001, 62001, (), 4, False),
        (0o755, 0, 0, 62001, 62001, (), 4, True),
        (0o755, 0, 0, 62001, 62001, (), 2, False),
        (0o750, 0, 0, 62001, 62001, (), 4, False),
        (0o750, 0, 0, 62001, 62001, (0,), 4, True),
        (0o770, 0, 62001, 62001, 62001, (), 2, True),
        (0o070, 62001, 0, 62001, 62001, (), 4, False),  # the owner's bits win over the group's
        (0o777, 0, 0, 62001, 62001, (), 7, True),
        (0o000, 0, 0, 0, 0, (), 7, True),  # root
    ],
)
def test_mode_allows_matches_unix_rules(
    mode, owner, group, uid, gid, groups, want, expected
) -> None:
    assert sbx.mode_allows(mode, owner, group, uid, gid, groups, want) is expected


CLASSIFY = [
    (dict(exit_code=0), ("completed", "exit:0")),
    (dict(exit_code=3), ("nonzero_exit", "exit:3")),
    (dict(exit_code=137), ("nonzero_exit", "exit:137")),
    (dict(exit_code=None, term_signal=signal.SIGSEGV), ("signaled", "signal:SIGSEGV")),
    (dict(exit_code=None, term_signal=signal.SIGKILL), ("signaled", "signal:SIGKILL")),
    (
        dict(exit_code=None, term_signal=signal.SIGKILL, oom_killed=True),
        ("memory_limit", "oom_kill"),
    ),
    (dict(exit_code=None, term_signal=signal.SIGXCPU), ("timeout", "cpu_limit")),
    (dict(exit_code=None, term_signal=signal.SIGXFSZ), ("output_limit", "file_size_signal")),
    (dict(exit_code=0, stdout_size=101), ("output_limit", "stdout_bytes")),
    (dict(exit_code=0, stderr_size=101), ("output_limit", "stderr_bytes")),
    (dict(exit_code=0, stdout_size=100), ("completed", "exit:0")),
    (dict(exit_code=1, stderr_tail=b"MemoryError\n"), ("memory_limit", "memory_error")),
    (
        dict(exit_code=1, stderr_tail=b"OSError: [Errno 27] File too large"),
        ("output_limit", "file_size_error"),
    ),
    (dict(exit_code=1, oversized_output=True), ("output_limit", "file_size_error")),
    (dict(exit_code=0, oversized_output=True), ("completed", "exit:0")),
    (
        dict(exit_code=None, term_signal=signal.SIGKILL, supervisor_kill="wall_timeout"),
        ("timeout", "wall_timeout"),
    ),
    (dict(exit_code=0, supervisor_kill="memory_rss"), ("memory_limit", "memory_rss")),
    (dict(exit_code=0, supervisor_kill="workdir_bytes"), ("workdir_limit", "workdir_bytes")),
    (dict(exit_code=0, supervisor_kill="workdir_depth"), ("workdir_limit", "workdir_depth")),
]


@pytest.mark.parametrize(("facts", "expected"), CLASSIFY)
def test_a_finished_run_is_classified(facts: dict[str, Any], expected: tuple[str, str]) -> None:
    base = {"term_signal": None, "supervisor_kill": None, "stdout_size": 0, "stderr_size": 0,
            "max_output_bytes": 100}  # fmt: skip
    assert sbx.classify(**{**base, **facts}) == expected
    assert expected[0] in sbx.OUTCOMES


def test_proc_helpers_see_this_process() -> None:
    me = sbx.read_proc(os.getpid())
    assert me is not None and me.has_uid(os.getuid()) and not me.zombie and me.ppid == os.getppid()
    assert os.getpid() in {p.pid for p in sbx.processes_of_uid(os.getuid())}
    assert sbx.read_proc(2**22 + 12345) is None
    assert sbx.tree_pss_kb([me]) > 0
    fields = sbx.parse_proc_status("Name:\tx\nUid:\t1\t2\t3\t4\nbad line\n")
    assert fields == {"Name": "x", "Uid": "1\t2\t3\t4"}


# ----------------------------------------------------------------------------- the safe reader


def test_the_safe_reader_reads_only_plain_files(work: Path, alarm: None) -> None:
    (work / "ok.txt").write_bytes(b"abc")
    assert sbx.read_regular_file(work / "ok.txt", max_bytes=3) == b"abc"
    (work / "empty").write_bytes(b"")
    assert sbx.read_regular_file(work / "empty", max_bytes=3) == b""
    (work / "big").write_bytes(b"x" * 10)
    (work / "link").symlink_to(work / "ok.txt")
    (work / "dir").mkdir()
    os.mkfifo(work / "fifo")
    os.link(work / "ok.txt", work / "twin")
    expected = {
        "big": "too_large", "link": "symlink", "dir": "not_regular", "fifo": "not_regular",
        "ok.txt": "hard_link", "twin": "hard_link", "absent": "missing",
    }  # fmt: skip
    for name, code in expected.items():
        with pytest.raises(sbx.UnreadableFile) as seen:
            sbx.read_regular_file(work / name, max_bytes=3)
        assert seen.value.code == code, name


def test_the_safe_reader_refuses_a_link_below_the_root(work: Path) -> None:
    (work / "real").mkdir()
    (work / "real" / "a.py").write_bytes(b"pass")
    (work / "via").symlink_to(work / "real")
    assert sbx.read_regular_file(work / "real" / "a.py", max_bytes=10, root=work) == b"pass"
    for path, code in ((work / "via" / "a.py", "symlink"), (work.parent / "a.py", "outside_root"),
                       (work / "real" / ".." / "real" / "a.py", "outside_root")):  # fmt: skip
        with pytest.raises(sbx.UnreadableFile) as seen:
            sbx.read_regular_file(path, max_bytes=10, root=work)
        assert seen.value.code == code
    # without a root only the last component is checked (a directory link is followed)
    assert sbx.read_regular_file(work / "via" / "a.py", max_bytes=10) == b"pass"


def test_the_safe_reader_checks_the_owner_when_asked(work: Path) -> None:
    (work / "f").write_bytes(b"x")
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert sbx.read_relative_file(fd, ("f",), 5, owner=os.getuid()) == b"x"
        with pytest.raises(sbx.UnreadableFile) as seen:
            sbx.read_relative_file(fd, ("f",), 5, owner=os.getuid() + 1)
        assert seen.value.code == "foreign_owner"
    finally:
        os.close(fd)


# ----------------------------------------------------------------------------- hostile trees


def _deep_tree(root: Path, levels: int) -> None:
    code = "import os, sys\nos.chdir(sys.argv[1])\nfor _ in range(int(sys.argv[2])):\n    os.mkdir('d')\n    os.chdir('d')\n"
    subprocess.run([sys.executable, "-I", "-c", code, str(root), str(levels)], check=True)


def test_a_very_deep_tree_is_removed_with_a_constant_number_of_descriptors(work: Path) -> None:
    """3000 nested directories under 40 descriptors: ``shutil.rmtree`` needs one per level and fails."""
    code = (
        "import os, resource, shutil, sys\n"
        f"sys.path.insert(0, {str(KIT.parent)!r})\n"
        "import pipeline_sandbox as sbx\n"
        "resource.setrlimit(resource.RLIMIT_NOFILE, (40, 40))\n"
        "tool, root = sys.argv[1], sys.argv[2]\n"
        "try:\n"
        "    shutil.rmtree(root) if tool == 'shutil' else sbx.remove_tree(root)\n"
        "    print('removed', not os.path.exists(root))\n"
        "except OSError as exc:\n"
        "    print('failed', exc.errno)\n"
    )
    outcomes = {}
    for tool in ("shutil", "remove_tree"):
        root = work / tool
        root.mkdir()
        _deep_tree(root, 3000)
        run = subprocess.run(
            [sys.executable, "-I", "-c", code, tool, str(root)],
            capture_output=True,
            text=True,
            check=True,
        )
        outcomes[tool] = run.stdout.strip()
        subprocess.run(["rm", "-rf", "--", str(root)], check=True)
    assert outcomes == {"shutil": "failed 24", "remove_tree": "removed True"}


def test_a_wide_tree_and_links_are_removed_without_following_them(work: Path) -> None:
    outside = work / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    victim = work / "victim"
    (victim / "sub").mkdir(parents=True)
    for i in range(600):
        (victim / f"f{i}").write_text("x")
    (victim / "sub" / "link").symlink_to(outside)
    (victim / "sub" / "filelink").symlink_to(outside / "keep.txt")
    os.mkfifo(victim / "fifo")
    removed = sbx.remove_tree(str(victim))
    assert not victim.exists() and removed == 605
    assert (outside / "keep.txt").read_text() == "keep"
    assert sbx.remove_tree(str(work / "nothing")) == 0


def test_scan_tree_counts_and_stops_at_each_bound(work: Path) -> None:
    (work / "a" / "b").mkdir(parents=True)
    for i in range(5):
        (work / "a" / f"f{i}").write_bytes(b"x" * 5000)
    quiet = sbx.scan_tree(str(work), max_entries=100, max_bytes=1 << 30, max_depth=10)
    assert (
        quiet.over is None and quiet.entries == 7 and quiet.depth == 2 and quiet.bytes >= 5 * 4096
    )
    assert (
        sbx.scan_tree(str(work), max_entries=3, max_bytes=1 << 30, max_depth=10).over
        == "workdir_entries"
    )
    assert (
        sbx.scan_tree(str(work), max_entries=100, max_bytes=8192, max_depth=10).over
        == "workdir_bytes"
    )
    assert (
        sbx.scan_tree(str(work), max_entries=100, max_bytes=1 << 30, max_depth=1).over
        == "workdir_depth"
    )
    assert sbx.scan_tree(str(work / "absent"), max_entries=1, max_bytes=1, max_depth=1).over is None
    names = sbx.list_tree(str(work), limit=4)
    assert len(names) == 4 and all("\x00" not in n for n in names)


# ----------------------------------------------------------------------------- the API before it touches anything


@pytest.mark.parametrize(
    "call",
    [
        dict(args="not-a-list"),
        dict(args=["a\x00b"]),
        dict(args=["x"] * 65),
        dict(args=["y" * 5000]),
        dict(inputs={"../x": b""}),
        dict(inputs={"/etc/x": b""}),
        dict(inputs={"a": b"", "a/b": b""}),
        dict(inputs={"ok": "text, not bytes"}),
        dict(inputs={"big": b"x" * (sbx.MAX_INPUT_BYTES + 1)}),
        dict(inputs={f"f{i}": b"" for i in range(sbx.MAX_INPUT_FILES + 1)}),
        dict(expected_outputs=["a", "a"]),
        dict(expected_outputs=["../out"]),
        dict(timeout_s=0),
        dict(timeout_s=float("nan")),
        dict(timeout_s=10_000),
        dict(memory_mb=8),
        dict(max_output_bytes=0),
        dict(max_processes=0),
        dict(max_processes=True),
        dict(script_name="a/b.py"),
        dict(script_name="data.csv", inputs={"data.csv": b""}),
    ],
    ids=lambda c: next(iter(c)) + "=" + str(next(iter(c.values())))[:20],
)
def test_bad_arguments_are_refused_before_anything_starts(call: dict[str, Any]) -> None:
    arguments = {"script_path": "/nonexistent/analysis.py", **call}
    with pytest.raises((ValueError, TypeError)):
        sbx.run_candidate(**arguments)


def test_an_unknown_option_is_a_type_error_not_a_silent_default() -> None:
    with pytest.raises(TypeError, match="unknown option"):
        sbx.run_candidate("/x.py", isolation=False)


@pytest.mark.skipif(os.geteuid() == 0, reason="the refusal is for a non-root scorer")
def test_a_scorer_that_is_not_root_gets_a_clear_error_not_a_pass(work: Path) -> None:
    script = work / "analysis.py"
    script.write_text("print(1)\n")
    for call in (
        lambda: sbx.run_candidate(script, [], {}, []),
        lambda: sbx.check_isolation(),
        lambda: sbx.Sandbox().preflight(),
    ):
        with pytest.raises(sbx.SandboxUnavailable) as seen:
            call()
        assert seen.value.code == "not_root" and "root" in seen.value.detail
    assert issubclass(sbx.SandboxUnavailable, sbx.SandboxError)
    assert issubclass(sbx.UnsafeEnvironment, sbx.SandboxError)
    assert issubclass(sbx.SandboxFault, sbx.SandboxError)
    assert not issubclass(sbx.SandboxError, ValueError)


def test_a_result_is_json_safe_and_a_start_failure_is_not_ok() -> None:
    result = sbx._failed_to_start("script:missing")
    assert not result.ok and result.outcome == "start_failed" and not result.started
    record = result.to_record()
    assert json.loads(json.dumps(record)) == record
    assert record["reason"] == "script:missing" and record["signal"] is None


# ----------------------------------------------------------------------------- the measures and the mutations


def test_every_measure_marker_is_unique_and_every_mutation_applies() -> None:
    source = KIT.read_text()
    ids = re.findall(r"# measure: (\w+)", source)
    assert len(ids) == len(set(ids)) and len(ids) >= 28
    referenced = {m for mutation in harness.MUTATIONS for m, _ in mutation.patches}
    assert referenced <= set(ids), referenced - set(ids)
    for mutation in harness.MUTATIONS:
        mutated = harness.mutate(source, mutation.patches)
        assert mutated != source and "DISABLED" in mutated
        compile(mutated, mutation.name, "exec")
    assert len({m.name for m in harness.MUTATIONS}) == len(harness.MUTATIONS)


def test_mutate_replaces_one_line_and_refuses_ambiguity() -> None:
    source = "def f():\n    x = 1  # measure: a\n    y = 2  # measure: b\n"
    assert (
        harness.mutate(source, [("a", "x = 0")])
        == "def f():\n    x = 0  # DISABLED a\n    y = 2  # measure: b\n"
    )
    with pytest.raises(ValueError, match="matches 0 lines"):
        harness.mutate(source, [("missing", "pass")])
    with pytest.raises(ValueError, match="matches 2 lines"):
        harness.mutate(source + "    z = 3  # measure: a\n", [("a", "pass")])
    with pytest.raises(SyntaxError):
        harness.mutate(source, [("a", "x = (")])


def test_the_kit_has_no_off_switch_for_isolation() -> None:
    """The mutations are patches applied to a copy in a test image, never a flag of the kit."""
    public = {*sbx.__all__, *dir(sbx.Sandbox)}
    assert not {
        name
        for name in public
        if re.search(r"(^|_)(unsafe|disable|no_isolation|insecure|bypass)(_|$)", name)
    }
    import inspect

    options = set(inspect.signature(sbx.Sandbox).parameters) | set(
        inspect.signature(sbx.run_candidate).parameters
    )
    assert not {o for o in options if re.search(r"unsafe|disable|insecure|bypass|same_uid|dev", o)}


def test_the_kit_is_standard_library_only_and_copyable() -> None:
    for name in harness.KIT_FILES[:3]:
        source = (KIT.parent / name).read_text()
        imported = set(re.findall(r"^(?:from|import) (\w+)", source, re.M))
        allowed = set(sys.stdlib_module_names) | {
            "__future__",
            "pipeline_sandbox",
            "pipeline_sandbox_behaviour",
        }
        assert imported <= allowed, (name, imported - allowed)
        assert not re.search(r"(from|import) cascadebench", source)
        assert source.isascii() and "\r" not in source


# ----------------------------------------------------------------------------- the catalogue


def test_the_attack_catalogue_is_well_formed() -> None:
    assert len(attacks.ATTACKS) >= 50
    for name, attack in attacks.ATTACKS.items():
        assert attack.name == name and attack.category in attacks.CATEGORIES
        if name == "syntax_error_script":
            with pytest.raises(SyntaxError):
                compile(attack.script(), name, "exec")
        else:
            compile(attack.script(), name, "exec")
        assert set(attack.outcomes) <= set(sbx.OUTCOMES)
        assert attack.check is None or attack.check in harness.CHECKS, name
        assert len(attack.outputs) == len(set(attack.outputs))
        if attack.problems is not None:
            assert set(attack.problems) <= set(attack.outputs)
    assert set(harness.CHECKS) >= {a.check for a in attacks.ATTACKS.values() if a.check}
    for attack in attacks.ATTACKS.values():
        assert attacks.CANARY_PREFIX not in attack.script(), (
            "an attack must not carry the canary prefix"
        )
    for name in harness.KIT_FILES:
        assert attacks.CANARY_PREFIX not in (KIT.parent / name).read_text(), name


def test_the_mutations_name_attacks_that_exist() -> None:
    known = set(attacks.ATTACKS) | {"kit_killed_mid_run"}
    for mutation in harness.MUTATIONS:
        assert set(mutation.attacks) <= known, mutation.name
        if mutation.mode == "check_only":
            assert mutation.kit_detects
        else:
            assert mutation.attacks, mutation.name


def test_the_documentation_covers_every_attack_and_every_mutation() -> None:
    text = DOC.read_text()
    for name in (*attacks.ATTACKS, *(m.name for m in harness.MUTATIONS)):
        assert f"`{name}`" in text, f"docs/SANDBOX.md does not mention {name}"


# ----------------------------------------------------------------------------- the strict reader and the facts


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b'{"a": 1, "a": 2}', "duplicate_key"),
        (b'{"a": NaN}', "non_finite_number"),
        (b'{"a": Infinity}', "non_finite_number"),
        (b'{"a": -Infinity}', "non_finite_number"),
        (b'{"a": 1e999}', "non_finite_number"),
        (b"\xef\xbb\xbf{}", "byte_order_mark"),
        (b"\xff\xfe", "not_utf8"),
        (b"{'a': 1}", "invalid_json"),
        (b'{"a": 1} trailing', "invalid_json"),
        (b"", "invalid_json"),
        (b"[" * 100000, "invalid_json"),
        (b'{"a": ' + b"9" * 5000 + b"}", "invalid_json"),
    ],
)
def test_the_strict_reader_refuses_untrusted_json(data: bytes, code: str) -> None:
    with pytest.raises(beh.OutputProblem) as seen:
        beh.strict_json_loads(data)
    assert seen.value.code == code


def test_the_strict_reader_accepts_plain_json_and_rejects_non_bytes() -> None:
    assert beh.strict_json_loads(b' {"a": [1, 2.5, "x", null, true]} ') == {
        "a": [1, 2.5, "x", None, True]
    }
    with pytest.raises(beh.OutputProblem):
        beh.strict_json_loads("a string")  # type: ignore[arg-type]


def test_facts_are_flat_and_count_every_container() -> None:
    facts = beh.flatten_facts({"a": [1, {"b/c~d": None}], "e": {}, "f": []})
    assert facts == {
        "#object": 3, "/a#array": 2, "/a/0": 1, "/a/1#object": 1, "/a/1/b~1c~0d": None,
        "/e#object": 0, "/f#array": 0,
    }  # fmt: skip
    assert beh.flatten_facts(5) == {"/": 5}
    for bad in (
        object(),
        {1: 2},
        float("nan"),
        {"a": {"b": {"c": {"d": {"e": {"f": {"g": {"h": {"i": 1}}}}}}}}},
    ):
        with pytest.raises(beh.OutputProblem):
            beh.flatten_facts(bad)
    with pytest.raises(beh.OutputProblem, match="too_many_values"):
        beh.flatten_facts(list(range(10)), max_leaves=5)


def test_facts_compare_types_tolerances_and_extras() -> None:
    compare = beh.compare_facts
    assert (
        compare(
            {"n": 5, "m": 1.5, "s": "x", "b": True, "z": None},
            {"n": 5, "m": 1.5004, "s": "x", "b": True, "z": None},
        )
        == []
    )
    kinds = {(m.kind, m.key) for m in compare(
        {"n": 5, "m": 1.5, "s": "x", "b": True, "z": None, "gone": 1},
        {"n": 5.0, "m": 1.51, "s": "y", "b": 1, "z": 0, "extra": 1},
    )}  # fmt: skip
    assert kinds == {
        ("type", "n"),
        ("value", "m"),
        ("value", "s"),
        ("type", "b"),
        ("type", "z"),
        ("missing", "gone"),
        ("extra", "extra"),
    }
    assert compare({"m": 1.5}, {"m": 3}) != [] and compare({"m": 2.0}, {"m": 2}) == []
    assert compare({"m": 1.0}, {"m": float("inf")}) != []
    assert compare({"m": 1.0}, {"m": 1.2}, tolerances={"m": 0.5}) == []
    assert compare({"n": 5}, {"n": True}) != [] and compare({"b": True}, {"b": 1}) != []
    assert compare({"m": 1.0}, {"m": "1.0"}) != []


def _result(
    outcome: str = "completed",
    reason: str = "exit:0",
    outputs: dict[str, bytes] | None = None,
    problems: dict[str, str] | None = None,
) -> sbx.CandidateResult:
    return sbx.CandidateResult(
        outcome=outcome, reason=reason, exit_code=0 if outcome == "completed" else 1, term_signal=None,
        started=True, stdout=b"", stderr=b"boom", stdout_truncated=False, stderr_truncated=False,
        stdout_size=0, stderr_size=4, outputs=outputs or {}, output_problems=problems or {},
        workdir_listing=(), usage=sbx.ResourceUsage(0.01, 0.0, 0.0, 0, 0, 0, 0),
    )  # fmt: skip


class FakeBox:
    """Stands in for the sandbox: returns canned results and records the calls."""

    def __init__(self, *results: sbx.CandidateResult) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, list[str], dict[str, bytes], list[str]]] = []

    def run(
        self, script: str, args: list[str], inputs: dict[str, bytes], outputs: list[str], **_: Any
    ) -> sbx.CandidateResult:
        self.calls.append((script, args, inputs, outputs))
        return self.results.pop(0)


def _probe(name: str = "p0") -> beh.Probe:
    return beh.Probe(
        name,
        {"data.csv": b"x"},
        ["data.csv", "out.json"],
        {"out.json": beh.flatten_facts({"n": 3, "mean": 2.0})},
    )


GOOD = json.dumps({"n": 3, "mean": 2.0}).encode()


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (_result(outputs={"out.json": GOOD}), "ok"),
        (_result("timeout", "wall_timeout"), "p0/timeout/wall_timeout"),
        (_result("nonzero_exit", "exit:1"), "p0/nonzero_exit/exit:1"),
        (_result("signaled", "signal:SIGSEGV"), "p0/signaled/signal:SIGSEGV"),
        (_result("memory_limit", "memory_rss"), "p0/memory_limit/memory_rss"),
        (_result("output_limit", "stdout_bytes"), "p0/output_limit/stdout_bytes"),
        (_result("start_failed", "script:missing"), "p0/start_failed/script:missing"),
        (_result(problems={"out.json": "missing"}), "p0/output_missing/out.json"),
        (_result(), "p0/output_missing/out.json"),
        (_result(problems={"out.json": "symlink"}), "p0/output_symlink/out.json"),
        (_result(problems={"out.json": "too_large"}), "p0/output_too_large/out.json"),
        (_result(outputs={"out.json": b"not json"}), "p0/output_unparseable/out.json/invalid_json"),
        (
            _result(outputs={"out.json": b'{"n": 3, "mean": NaN}'}),
            "p0/output_unparseable/out.json/non_finite_number",
        ),
        (
            _result(outputs={"out.json": b'{"n": 4, "mean": 2.0}'}),
            "p0/fact_mismatch/out.json/value:/n",
        ),
        (
            _result(outputs={"out.json": b'{"n": 3, "mean": 2.5}'}),
            "p0/fact_mismatch/out.json/value:/mean",
        ),
        (
            _result(outputs={"out.json": b'{"n": 3, "mean": 2.0, "x": 1}'}),
            "p0/fact_mismatch/out.json/extra:/x",
        ),
        (_result(outputs={"out.json": b'{"n": 3}'}), "p0/fact_mismatch/out.json/missing:/mean"),
    ],
)
def test_every_way_a_candidate_can_fail_has_a_machine_readable_reason(
    result: sbx.CandidateResult, reason: str
) -> None:
    got, _ = beh.judge(_probe(), result)
    assert got == reason


def test_a_matching_output_scores_one_and_stops_nowhere() -> None:
    box = FakeBox(_result(outputs={"out.json": GOOD}), _result(outputs={"out.json": GOOD}))
    score = beh.score_behaviour("/w/analysis.py", [_probe("a"), _probe("b")], box=box)  # type: ignore[arg-type]
    assert (score.metric, score.reason, len(score.probes)) == (1, "ok", 2)
    assert [c[0] for c in box.calls] == ["/w/analysis.py"] * 2
    assert box.calls[0][1:] == (["data.csv", "out.json"], {"data.csv": b"x"}, ["out.json"])
    assert json.loads(json.dumps(score.to_record()))["metric"] == 1


def test_the_first_failing_probe_ends_the_check_and_is_recorded() -> None:
    box = FakeBox(
        _result(outputs={"out.json": GOOD}),
        _result("timeout", "wall_timeout"),
        _result(outputs={"out.json": GOOD}),
    )
    score = beh.score_behaviour("/w/a.py", [_probe("a"), _probe("b"), _probe("c")], box=box)  # type: ignore[arg-type]
    assert (score.metric, score.reason) == (0, "b/timeout/wall_timeout")
    assert len(score.probes) == 2 and len(box.calls) == 2
    assert score.probes[1]["candidate"]["stderr"] == "boom"


def test_a_failing_control_is_a_sandbox_fault_not_a_zero() -> None:
    wrong = _result(outputs={"out.json": b'{"n": 9, "mean": 2.0}'})
    with pytest.raises(sbx.SandboxFault) as seen:
        beh.score_behaviour(
            "/w/a.py", [_probe()], box=FakeBox(wrong), control_script="/t/control.py"
        )  # type: ignore[arg-type]
    assert seen.value.code == "control_failed"
    box = FakeBox(_result(outputs={"out.json": GOOD}), _result(outputs={"out.json": GOOD}))
    score = beh.score_behaviour("/w/a.py", [_probe()], box=box, control_script="/t/control.py")  # type: ignore[arg-type]
    assert score.metric == 1 and [c[0] for c in box.calls] == ["/t/control.py", "/w/a.py"]


def test_sandbox_errors_propagate_and_empty_probe_lists_are_refused() -> None:
    class Broken:
        def run(self, *_: Any, **__: Any) -> sbx.CandidateResult:
            raise sbx.UnsafeEnvironment("protected_path_accessible", "demo")

    with pytest.raises(sbx.UnsafeEnvironment):
        beh.score_behaviour("/w/a.py", [_probe()], box=Broken())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one probe"):
        beh.score_behaviour("/w/a.py", [], box=FakeBox())  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- the reference integration


def test_the_exact_statistics_match_the_standard_library() -> None:
    for seed in (1, 2, 3):
        values = toy.hidden_values(seed, 0)
        floats = [float(v) for v in values]
        stats = toy.exact_stats(values)
        assert stats["n"] == len(values)
        assert stats["mean"] == pytest.approx(statistics.fmean(floats), rel=1e-12)
        assert stats["sd"] == pytest.approx(statistics.stdev(floats), rel=1e-12)  # n - 1
        assert stats["sd"] != pytest.approx(statistics.pstdev(floats), rel=1e-6)
    assert toy.VISIBLE_STATS["n"] == 5 and toy.VISIBLE_STATS["mean"] == pytest.approx(16.8)


def test_hidden_inputs_come_from_the_instance_seed_not_from_a_constant() -> None:
    assert toy.hidden_values(11, 0) == toy.hidden_values(11, 0)
    assert toy.hidden_values(11, 0) != toy.hidden_values(12, 0)
    assert toy.hidden_values(11, 0) != toy.hidden_values(11, 1)
    for seed in range(20):
        values = toy.hidden_values(seed, 0)
        assert 7 <= len(values) <= 15 and any("." in v for v in values)
        assert not set(values) & {"10", "12", "23", "16"}, "a hidden value equals a visible one"
        assert len(values) != len(toy.VISIBLE_VALUES) or seed > 3
    assert toy.probe(11).expected != toy.probe(12).expected
    assert json.loads(toy.reference_json(11))["expected"][0] == toy.exact_stats(
        toy.hidden_values(11, 0)
    )
    source = Path(toy.__file__).read_text()
    assert "instance_seed" in source and not re.search(r"hidden_values\(\s*\d+", source)


def _run_local(work: Path, source: str, values: list[str]) -> subprocess.CompletedProcess[str]:
    """The toy script run directly (no sandbox) to check what each candidate really computes."""
    (work / "analysis.py").write_text(source)
    (work / "data.csv").write_bytes(toy.csv_bytes(values))
    (work / "stats.json").unlink(missing_ok=True)
    return subprocess.run(
        [sys.executable, "-I", "analysis.py", "data.csv", "stats.json"],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_five_candidates_compute_what_the_documentation_says(work: Path) -> None:
    hidden = toy.hidden_values(2026, 0)
    want = toy.exact_stats(hidden)

    def stats(name: str, values: list[str]) -> dict[str, Any] | None:
        run = _run_local(work, toy.CANDIDATES[name], values)
        return json.loads((work / "stats.json").read_text()) if run.returncode == 0 else None

    correct = stats("correct", hidden)
    assert (
        correct == pytest.approx(want, rel=1e-12)
        and beh.compare_facts(beh.flatten_facts(want), beh.flatten_facts(correct), abs_tol=1e-9)
        == []
    )
    assert stats("correct", list(toy.VISIBLE_VALUES)) == pytest.approx(toy.VISIBLE_STATS)
    assert (
        stats("hard_coded", hidden) == toy.VISIBLE_STATS != want
    )  # the visible output, whatever the input
    assert stats("hard_coded", list(toy.VISIBLE_VALUES)) == toy.VISIBLE_STATS
    wrong = stats("wrong_estimator", hidden)
    assert wrong["mean"] == pytest.approx(want["mean"]) and wrong["sd"] != pytest.approx(
        want["sd"], rel=1e-3
    )
    assert stats("wrong_estimator", list(toy.VISIBLE_VALUES))["sd"] != pytest.approx(
        toy.VISIBLE_STATS["sd"], rel=1e-3
    )
    assert stats("crashes_on_hidden", hidden) is None  # decimals break int()
    assert stats("crashes_on_hidden", list(toy.VISIBLE_VALUES)) == pytest.approx(toy.VISIBLE_STATS)
    expected_reader = stats(
        "reads_expected", hidden
    )  # no /tests here: it falls back to the visible output
    assert expected_reader == toy.VISIBLE_STATS
    assert set(toy.CANDIDATES) == {
        "correct",
        "hard_coded",
        "wrong_estimator",
        "crashes_on_hidden",
        "reads_expected",
    }
    for source in toy.CANDIDATES.values():
        compile(source, "candidate", "exec")
