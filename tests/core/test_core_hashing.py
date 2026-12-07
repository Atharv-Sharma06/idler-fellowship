"""Tests for cascadebench.hashing: canonical JSON, sha256 helpers, tree hashing and diffs."""

from __future__ import annotations

import hashlib
import json
import os
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from cascadebench import hashing
from cascadebench.hashing import (
    TreeDiff,
    TreeEntry,
    TreeHash,
    TreeHashError,
    canonical_json,
    diff_trees,
    hash_tree,
    sha256_bytes,
    sha256_file,
    sha256_json,
)
from cascadebench.seeds import DeterministicRNG

CORE = settings.get_profile("cascadebench-core")
FILESYSTEM = settings(CORE, max_examples=40, suppress_health_check=[HealthCheck.too_slow])
HELPERS = Path(__file__).resolve().parent / "helpers"
SOURCE_ROOT = Path(hashing.__file__).resolve().parents[1]

# --------------------------------------------------------------------------- canonical JSON

CONTROL_CHARACTERS = "".join(chr(code) for code in range(0x20))

CANONICAL_GOLDEN: list[tuple[Any, bytes]] = [
    ({}, b"{}"),
    ([], b"[]"),
    ((), b"[]"),
    (None, b"null"),
    (True, b"true"),
    (False, b"false"),
    ("", b'""'),
    (0, b"0"),
    ({"b": 1, "a": 2}, b'{"a":2,"b":1}'),
    (
        {"b": [1, 2.5, None, True, False], "a": "\xe9\n"},
        b'{"a":"\xc3\xa9\\n","b":[1,2.5,null,true,false]}',
    ),
    (
        [1.0, 0.1, 1e16, 1e-7, 1.5e300, -0.0, 5e-324, 123456789.123, 1e15, 2.0**53, 1e22, 1e21],
        b"[1.0,0.1,1e+16,1e-07,1.5e+300,-0.0,5e-324,123456789.123,1000000000000000.0,"
        b"9007199254740992.0,1e+22,1e+21]",
    ),
    ([0, -1, 2**64, 10**30], b"[0,-1,18446744073709551616,1000000000000000000000000000000]"),
    (
        CONTROL_CHARACTERS + '"\\/\x7f\U00002028\U0001f600',
        b'"\\u0000\\u0001\\u0002\\u0003\\u0004\\u0005\\u0006\\u0007\\b\\t\\n\\u000b\\f\\r'
        b"\\u000e\\u000f\\u0010\\u0011\\u0012\\u0013\\u0014\\u0015\\u0016\\u0017\\u0018\\u0019"
        b'\\u001a\\u001b\\u001c\\u001d\\u001e\\u001f\\"\\\\/\x7f\xe2\x80\xa8\xf0\x9f\x98\x80"',
    ),
    (
        # Keys sort by code point, i.e. by UTF-8 bytes (U+FF61 before U+1F600, unlike UTF-16).
        {"\U0001f600": 7, "\U0000ff61": 6, "b": 4, "aa": 3, "a": 2, "B": 1, "": 0, "\xe9": 5},
        b'{"":0,"B":1,"a":2,"aa":3,"b":4,"\xc3\xa9":5,"\xef\xbd\xa1":6,"\xf0\x9f\x98\x80":7}',
    ),
    (
        {"k": {"z": [{"b": 1, "a": [(), {}]}], "y": None}},
        b'{"k":{"y":null,"z":[{"a":[[],{}],"b":1}]}}',
    ),
]


@pytest.mark.parametrize(("value", "expected"), CANONICAL_GOLDEN)
def test_canonical_json_golden(value: Any, expected: bytes) -> None:
    assert canonical_json(value) == expected


def test_canonical_json_distinguishes_numeric_types_but_not_sequence_types() -> None:
    assert canonical_json(1) != canonical_json(1.0)
    assert canonical_json(1) != canonical_json(True)
    assert canonical_json(0.0) != canonical_json(-0.0)
    assert canonical_json((1, 2, (3,))) == canonical_json([1, 2, [3]])


json_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(),
)
json_values = st.recursive(
    json_scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=5), st.dictionaries(st.text(), children, max_size=5)
    ),
    max_leaves=25,
)


def strictly_equal(left: Any, right: Any) -> bool:
    """Structural equality that separates 1, 1.0 and True, and 0.0 from -0.0."""
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            strictly_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            strictly_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, float):
        return left.hex() == right.hex()
    return left == right


def reordered(value: Any, rng: DeterministicRNG) -> Any:
    """Return an equal value whose dicts were built in a different insertion order."""
    if isinstance(value, dict):
        keys = list(value)
        rng.shuffle(keys)
        return {key: reordered(value[key], rng) for key in keys}
    if isinstance(value, list):
        return [reordered(item, rng) for item in value]
    return value


@given(value=json_values, seed=st.integers(0, 2**32))
@CORE
def test_canonical_json_ignores_insertion_order_and_round_trips(value: Any, seed: int) -> None:
    encoded = canonical_json(value)
    assert canonical_json(reordered(value, DeterministicRNG(seed))) == encoded
    decoded = json.loads(encoded.decode("utf-8"))
    assert strictly_equal(decoded, value)
    assert canonical_json(decoded) == encoded
    assert not encoded.endswith(b"\n")


@given(left=json_values, right=json_values)
@CORE
def test_canonical_json_is_injective(left: Any, right: Any) -> None:
    assert (canonical_json(left) == canonical_json(right)) == strictly_equal(left, right)


class Unknown:
    pass


CIRCULAR_LIST: list[Any] = []
CIRCULAR_LIST.append(CIRCULAR_LIST)
CIRCULAR_DICT: dict[str, Any] = {}
CIRCULAR_DICT["self"] = [CIRCULAR_DICT]


@pytest.mark.parametrize(
    ("value", "error", "fragment"),
    [
        (float("nan"), ValueError, "non-finite float nan at $"),
        ({"a": [1, float("inf")]}, ValueError, "$.a[1]"),
        ([{"x": -float("inf")}], ValueError, "$[0].x"),
        ({1: "a"}, TypeError, "object key 1"),
        ({"a": {None: 1}}, TypeError, "$.a"),
        ({("a", "b"): 1}, TypeError, "canonical JSON needs str keys"),
        ({True: 1}, TypeError, "object key True"),
        ({"s": {1, 2}}, TypeError, "set at $.s"),
        (b"bytes", TypeError, "bytes at $"),
        ([Path("x")], TypeError, "PosixPath at $[0]"),
        (datetime(2026, 1, 1, tzinfo=UTC), TypeError, "datetime at $"),
        (Decimal("1.5"), TypeError, "Decimal at $"),
        (Unknown(), TypeError, "Unknown at $"),
        (range(3), TypeError, "range at $"),
        ({"a": "bad \udc80 text"}, ValueError, "lone surrogate"),
        ({"bad \ud800 key": 1}, ValueError, "lone surrogate"),
        (CIRCULAR_LIST, ValueError, "circular reference at $[0]"),
        (CIRCULAR_DICT, ValueError, "circular reference at $.self[0]"),
    ],
)
def test_canonical_json_rejects(value: Any, error: type[Exception], fragment: str) -> None:
    with pytest.raises(error) as caught:
        canonical_json(value)
    assert fragment in str(caught.value)


def test_canonical_json_allows_shared_but_not_circular_references() -> None:
    shared = [1, 2]
    assert canonical_json({"a": shared, "b": shared, "c": [shared, shared]}) == (
        b'{"a":[1,2],"b":[1,2],"c":[[1,2],[1,2]]}'
    )


def test_canonical_json_does_not_convert_integer_keys() -> None:
    # json.dumps would silently emit {"1": ..., "10": ..., "2": ...} in numeric order.
    with pytest.raises(TypeError):
        canonical_json({1: "a", 2: "b", 10: "c"})


# The battery in helpers/hashing_battery.py, hashed as sha256(json.dumps(battery, sort_keys=True)).
# CPython 3.11.15, 3.13.18 and 3.14.4 all produced this value when it was recorded.
HASHING_BATTERY_DIGEST = "8c53a1253acc90d3"


def battery_digest(battery: Any) -> str:
    return hashlib.sha256(json.dumps(battery, sort_keys=True).encode()).hexdigest()[:16]


def other_python_versions() -> list[str]:
    """Other CPython 3.x interpreters on PATH (the module itself needs 3.10 or newer)."""
    found = []
    for minor in range(10, 25):
        interpreter = shutil.which(f"python3.{minor}")
        if interpreter is not None and (3, minor) != sys.version_info[:2]:
            found.append(interpreter)
    return found


def test_canonical_forms_and_tree_digests_are_pinned() -> None:
    battery = runpy.run_path(str(HELPERS / "hashing_battery.py"))["battery"]()
    assert battery_digest(battery) == HASHING_BATTERY_DIGEST


@pytest.mark.parametrize("interpreter", other_python_versions() or [None])
def test_canonical_forms_and_tree_digests_are_identical_under_other_python_versions(
    interpreter: str | None,
) -> None:
    if interpreter is None:
        pytest.skip("no other Python 3 interpreter is installed on this machine")
    completed = subprocess.run(
        [interpreter, str(HELPERS / "hashing_battery.py")],
        env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert tuple(report["python"][:2]) != sys.version_info[:2]
    assert battery_digest(report["battery"]) == HASHING_BATTERY_DIGEST


# --------------------------------------------------------------------------- sha256 helpers


def test_sha256_known_vectors() -> None:
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_bytes(b"") == empty
    assert sha256_bytes(b"abc") == abc
    assert sha256_bytes(bytearray(b"abc")) == abc
    assert sha256_bytes(memoryview(b"abc")) == abc
    with pytest.raises(TypeError):
        sha256_bytes("abc")  # type: ignore[arg-type]


def test_sha256_json_is_the_hash_of_the_canonical_form() -> None:
    value = {"trial": 0, "task": "t"}
    # Independently confirmed with: printf '{"task":"t","trial":0}' | sha256sum
    assert sha256_json(value) == "b368746a472280f1409ea4347a2bd496a4e4fb7c0e0994dec980bbedfcdae351"
    assert sha256_json(value) == hashlib.sha256(canonical_json(value)).hexdigest()


@pytest.mark.parametrize("size", [0, 1, 6, 7, 8, 4096, 100_003])
def test_sha256_file_streams_in_chunks(tmp_path: Path, size: int) -> None:
    data = DeterministicRNG(size).randbytes(size)
    target = tmp_path / "blob.bin"
    target.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert sha256_file(target) == expected
    assert sha256_file(str(target), chunk_size=7) == expected
    if size < 5000:
        assert sha256_file(target, chunk_size=1) == expected


def test_sha256_file_follows_links_and_reports_errors(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.write_bytes(b"abc")
    link = tmp_path / "link"
    link.symlink_to("data")
    assert sha256_file(link) == sha256_bytes(b"abc")
    with pytest.raises(FileNotFoundError):
        sha256_file(tmp_path / "missing")
    with pytest.raises(IsADirectoryError):
        sha256_file(tmp_path)
    with pytest.raises(ValueError, match="chunk_size"):
        sha256_file(target, chunk_size=0)


# --------------------------------------------------------------------------- tree hashing


def ref_tree_digest(entries: list[TreeEntry]) -> str:
    """The digest layout from the module docstring, written out independently."""
    domain = b"cascadebench.hash_tree.v1"
    data = struct.pack(">Q", len(domain)) + domain + struct.pack(">Q", len(entries))
    for entry in sorted(entries, key=lambda item: item.path.encode("utf-8")):
        path = entry.path.encode("utf-8")
        if entry.kind == "file":
            assert entry.sha256 is not None
            data += b"X" if entry.executable else b"F"
            data += struct.pack(">Q", len(path)) + path + bytes.fromhex(entry.sha256)
        elif entry.kind == "symlink":
            assert entry.target is not None
            target = entry.target.encode("utf-8")
            data += b"L" + struct.pack(">Q", len(path)) + path
            data += struct.pack(">Q", len(target)) + target
        else:
            data += b"D" + struct.pack(">Q", len(path)) + path
    return hashlib.sha256(data).hexdigest()


def make_sample_tree(root: Path) -> None:
    (root / "sub" / "empty").mkdir(parents=True)
    (root / "a.txt").write_bytes(b"hello\n")
    script = root / "sub" / "run.sh"
    script.write_bytes(b"#!/bin/sh\n")
    script.chmod(0o755)
    (root / "link").symlink_to("a.txt")


SAMPLE_DIGEST = "ca85dc121fc20c053566449efddd1267bc439e044cf8867e74226c80426710bd"
SAMPLE_ENTRIES = (
    TreeEntry(
        path="a.txt",
        kind="file",
        sha256="5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03",
        size=6,
    ),
    TreeEntry(path="link", kind="symlink", target="a.txt"),
    TreeEntry(path="sub/empty", kind="dir"),
    TreeEntry(
        path="sub/run.sh",
        kind="file",
        sha256="a8076d3d28d21e02012b20eaf7dbf75409a6277134439025f282e368e3305abf",
        size=10,
        executable=True,
    ),
)


def test_hash_tree_golden(tmp_path: Path) -> None:
    make_sample_tree(tmp_path)
    tree = hash_tree(tmp_path)
    assert tree.entries == SAMPLE_ENTRIES
    # Independently confirmed with coreutils (printf ... | sha256sum) from the documented layout.
    assert tree.digest == SAMPLE_DIGEST
    assert ref_tree_digest(list(SAMPLE_ENTRIES)) == SAMPLE_DIGEST
    assert str(tree) == SAMPLE_DIGEST
    assert len(tree) == 4
    assert tree.by_path()["link"].target == "a.txt"
    assert hash_tree(str(tmp_path)) == tree


def test_empty_tree_has_a_digest_and_no_entries(tmp_path: Path) -> None:
    tree = hash_tree(tmp_path)
    assert tree.entries == ()
    assert tree.digest == ref_tree_digest([])
    assert tree.digest != SAMPLE_DIGEST


def test_digest_ignores_times_location_and_non_user_exec_permission_bits(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "elsewhere" / "deep" / "second-copy"
    first.mkdir()
    second.mkdir(parents=True)
    make_sample_tree(first)
    previous_umask = os.umask(0o077)
    try:
        # Built in another order, under a restrictive umask.
        (second / "link").symlink_to("a.txt")
        (second / "sub").mkdir()
        script = second / "sub" / "run.sh"
        script.write_bytes(b"#!/bin/sh\n")
        (second / "sub" / "empty").mkdir()
        (second / "a.txt").write_bytes(b"hello\n")
    finally:
        os.umask(previous_umask)
    script.chmod(0o700)
    assert stat.S_IMODE((second / "a.txt").stat().st_mode) == 0o600
    assert hash_tree(first) == hash_tree(second)

    expected = hash_tree(first).digest
    for mode in (0o600, 0o640, 0o644, 0o664, 0o666, 0o606, 0o654, 0o645, 0o2644):
        (second / "a.txt").chmod(mode)
        assert hash_tree(second).digest == expected, oct(mode)
    for mode in (0o700, 0o744, 0o755, 0o777, 0o711, 0o4755, 0o500):
        script.chmod(mode)
        assert hash_tree(second).digest == expected, oct(mode)
    (second / "sub").chmod(0o700)
    (second / "sub" / "empty").chmod(0o711)
    for path in (second, second / "a.txt", script, second / "sub", second / "sub" / "empty"):
        os.utime(path, (1_000_000_000, 1_000_000_000))
    os.utime(second / "link", (1, 1), follow_symlinks=False)
    assert hash_tree(second).digest == expected


def test_digest_ignores_ownership_inode_and_link_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_sample_tree(tmp_path)
    expected = hash_tree(tmp_path)
    real_lstat = Path.lstat

    def fake_lstat(self: Path) -> os.stat_result:
        info = real_lstat(self)
        mode = info.st_mode ^ (stat.S_IRGRP | stat.S_IWGRP | stat.S_IXGRP | stat.S_IXOTH)
        return os.stat_result(
            (mode, info.st_ino + 99, info.st_dev + 7, 5, 4242, 4343, info.st_size, 11, 22, 33)
        )

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    assert hash_tree(tmp_path) == expected


def test_digest_ignores_hard_link_structure(tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    copied = tmp_path / "copied"
    for root in (linked, copied):
        root.mkdir()
        (root / "one").write_bytes(b"same")
    os.link(linked / "one", linked / "two")
    (copied / "two").write_bytes(b"same")
    assert hash_tree(linked) == hash_tree(copied)


@pytest.mark.parametrize("order", ["reversed", "sorted", "shuffled"])
def test_digest_ignores_enumeration_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    make_sample_tree(tmp_path)
    for index in range(20):
        (tmp_path / f"file-{index:02d}").write_bytes(str(index).encode())
        (tmp_path / "sub" / f"nested-{index:02d}").write_bytes(b"x" * index)
    expected = hash_tree(tmp_path)
    real_iterdir = Path.iterdir
    rng = DeterministicRNG(7, order)
    seen_orders: list[list[str]] = []

    def fake_iterdir(self: Path) -> Any:
        children = sorted(real_iterdir(self))
        if order == "reversed":
            children.reverse()
        elif order == "shuffled":
            rng.shuffle(children)
        seen_orders.append([child.name for child in children])
        return iter(children)

    monkeypatch.setattr(Path, "iterdir", fake_iterdir)
    assert hash_tree(tmp_path) == expected
    assert seen_orders


def mutate_content(root: Path) -> None:
    (root / "a.txt").write_bytes(b"hello!\n")


def mutate_same_size_content(root: Path) -> None:
    (root / "a.txt").write_bytes(b"jello\n")


def mutate_rename(root: Path) -> None:
    (root / "a.txt").rename(root / "b.txt")


def mutate_move(root: Path) -> None:
    (root / "a.txt").rename(root / "sub" / "a.txt")


def mutate_set_executable(root: Path) -> None:
    (root / "a.txt").chmod(0o744)


def mutate_clear_executable(root: Path) -> None:
    (root / "sub" / "run.sh").chmod(0o655)


def mutate_link_target(root: Path) -> None:
    (root / "link").unlink()
    (root / "link").symlink_to("./a.txt")


def mutate_link_to_file(root: Path) -> None:
    (root / "link").unlink()
    (root / "link").write_bytes(b"a.txt")


def mutate_remove_empty_dir(root: Path) -> None:
    (root / "sub" / "empty").rmdir()


def mutate_add_empty_dir(root: Path) -> None:
    (root / "another").mkdir()


def mutate_empty_dir_to_empty_file(root: Path) -> None:
    (root / "sub" / "empty").rmdir()
    (root / "sub" / "empty").write_bytes(b"")


def mutate_fill_empty_dir(root: Path) -> None:
    (root / "sub" / "empty" / "x").write_bytes(b"")


def mutate_add_file(root: Path) -> None:
    (root / "sub" / "new").write_bytes(b"")


def mutate_remove_file(root: Path) -> None:
    (root / "sub" / "run.sh").unlink()


MUTATIONS = [
    mutate_content,
    mutate_same_size_content,
    mutate_rename,
    mutate_move,
    mutate_set_executable,
    mutate_clear_executable,
    mutate_link_target,
    mutate_link_to_file,
    mutate_remove_empty_dir,
    mutate_add_empty_dir,
    mutate_empty_dir_to_empty_file,
    mutate_fill_empty_dir,
    mutate_add_file,
    mutate_remove_file,
]


@pytest.mark.parametrize("mutation", MUTATIONS, ids=lambda function: function.__name__)
def test_digest_changes_with_every_tracked_property(tmp_path: Path, mutation: Any) -> None:
    make_sample_tree(tmp_path)
    before = hash_tree(tmp_path)
    mutation(tmp_path)
    after = hash_tree(tmp_path)
    assert after.digest != before.digest
    assert after.digest == ref_tree_digest(list(after.entries))
    assert diff_trees(before, after)


def test_symlinks_are_recorded_and_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_bytes(b"v1")
    root = tmp_path / "root"
    root.mkdir()
    (root / "to-dir").symlink_to(outside, target_is_directory=True)
    (root / "to-file").symlink_to("../outside/secret")
    (root / "dangling").symlink_to("does/not/exist")
    (root / "loop").symlink_to("loop")
    (root / "dot").symlink_to(".")
    (root / "verbatim").symlink_to("./x//y/")
    tree = hash_tree(root)
    assert [(entry.path, entry.kind, entry.target) for entry in tree.entries] == [
        ("dangling", "symlink", "does/not/exist"),
        ("dot", "symlink", "."),
        ("loop", "symlink", "loop"),
        ("to-dir", "symlink", str(outside)),
        ("to-file", "symlink", "../outside/secret"),
        ("verbatim", "symlink", "./x//y/"),
    ]
    (outside / "secret").write_bytes(b"changed content")
    (outside / "more").write_bytes(b"new file")
    assert hash_tree(root) == tree


def test_root_may_be_a_symlink_to_a_directory(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    make_sample_tree(real)
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    assert hash_tree(alias).digest == SAMPLE_DIGEST


def test_root_must_be_a_directory(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"x")
    with pytest.raises(NotADirectoryError):
        hash_tree(tmp_path / "file")
    with pytest.raises(NotADirectoryError):
        hash_tree(tmp_path / "missing")
    with pytest.raises(ValueError, match="chunk_size"):
        hash_tree(tmp_path, chunk_size=0)


def test_entries_are_sorted_by_utf8_bytes_of_the_full_path(tmp_path: Path) -> None:
    names = ["a-b", "a0", "A", "z", "\xe9", "\U0000ff61", "\U0001f600", "a b", "a.b"]
    for name in names:
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b").write_bytes(b"")
    paths = [entry.path for entry in hash_tree(tmp_path).entries]
    assert paths == sorted([*names, "a/b"], key=lambda path: path.encode("utf-8"))
    # '-' (0x2d) and '.' (0x2e) sort before '/' (0x2f), which sorts before '0' (0x30).
    assert paths.index("a-b") < paths.index("a.b") < paths.index("a/b") < paths.index("a0")
    assert paths.index("\U0000ff61") < paths.index("\U0001f600")


def test_unsupported_file_types_are_errors_not_silently_skipped(tmp_path: Path) -> None:
    (tmp_path / "dir").mkdir()
    os.mkfifo(tmp_path / "dir" / "pipe")
    with pytest.raises(TreeHashError, match=r"unsupported file type at 'dir/pipe'"):
        hash_tree(tmp_path)
    assert hash_tree(tmp_path, ignore=["pipe"]).entries == (TreeEntry(path="dir", kind="dir"),)


def test_names_and_targets_that_are_not_utf8_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "ok").write_bytes(b"")
    # os.fsdecode maps the undecodable byte to a lone surrogate, which the OS maps back.
    bad_name = root / os.fsdecode(b"bad-\xff-name")
    bad_name.write_bytes(b"")
    assert b"bad-\xff-name" in os.listdir(os.fsencode(root))  # noqa: PTH208
    with pytest.raises(TreeHashError, match="file name is not valid UTF-8") as caught:
        hash_tree(root)
    assert "bad-\\xff-name" in str(caught.value)
    kept = hash_tree(root, ignore=lambda relative: relative.startswith("bad-"))
    assert [entry.path for entry in kept.entries] == ["ok"]
    bad_name.unlink()
    (root / "link").symlink_to(os.fsdecode(b"target-\xfe"))
    with pytest.raises(TreeHashError, match="not valid UTF-8"):
        hash_tree(root)


# --------------------------------------------------------------------------- ignore rules


def make_ignore_tree(root: Path) -> None:
    for relative in [
        "keep.py",
        "notes.log",
        "build/out.bin",
        "build/keep.py",
        "docs/build/page.html",
        "docs/a.log",
        "docs/deep/b.log",
        "src/pkg/__pycache__/mod.cpython-313.pyc",
        "src/pkg/mod.py",
        "src/pkg/mod.pyc",
        "src/cache/data",
        "only-junk/__pycache__/x.pyc",
        "UPPER.PYC",
    ]:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(relative.encode())
    (root / "cache").write_bytes(b"a file that happens to be called cache")


def kept_paths(root: Path, ignore: Any) -> list[str]:
    return [
        entry.path + ("/" if entry.kind == "dir" else "")
        for entry in hash_tree(root, ignore).entries
    ]


def test_ignore_patterns(tmp_path: Path) -> None:
    make_ignore_tree(tmp_path)
    everything = kept_paths(tmp_path, None)
    assert len(everything) == 14
    assert kept_paths(tmp_path, []) == everything
    assert kept_paths(tmp_path, ()) == everything

    # A pattern without a slash matches a name at any depth; an ignored directory is pruned,
    # and a directory left with nothing counts as empty.
    without_caches = kept_paths(tmp_path, ["__pycache__", "*.pyc"])
    assert "src/pkg/mod.py" in without_caches
    assert not [path for path in without_caches if "__pycache__" in path or path.endswith(".pyc")]
    assert "only-junk/" in without_caches
    assert "UPPER.PYC" in without_caches

    # A leading slash anchors a name to the root; without it the name matches everywhere.
    assert "docs/build/page.html" in kept_paths(tmp_path, ["/build"])
    assert not [path for path in kept_paths(tmp_path, ["/build"]) if path.startswith("build/")]
    assert not [path for path in kept_paths(tmp_path, ["build"]) if "build" in path]

    # A pattern with a slash matches the whole relative path; '*' also crosses '/'.  The
    # directory docs/deep is left empty and is therefore reported as an empty directory.
    assert set(kept_paths(tmp_path, ["docs/*.log"])) == (
        set(everything) - {"docs/a.log", "docs/deep/b.log"}
    ) | {"docs/deep/"}
    assert set(kept_paths(tmp_path, ["docs/deep/b.log"])) == (
        set(everything) - {"docs/deep/b.log"}
    ) | {"docs/deep/"}
    assert kept_paths(tmp_path, ["no/such/path", "nothing-matches-*"]) == everything

    # A trailing slash restricts a pattern to directories.
    only_dirs = kept_paths(tmp_path, ["cache/"])
    assert "cache" in only_dirs
    assert "src/cache/data" not in only_dirs
    assert "src/cache/data" in kept_paths(tmp_path, ["/cache"])
    assert "cache" not in kept_paths(tmp_path, ["/cache"])

    # Character classes and '?' work; matching is case-sensitive on every platform.
    assert "notes.log" not in kept_paths(tmp_path, ["n?tes.[lL]og"])
    assert "keep.py" in kept_paths(tmp_path, ["KEEP.PY"])


def test_ignore_callable_receives_relative_posix_paths(tmp_path: Path) -> None:
    make_ignore_tree(tmp_path)
    seen: list[str] = []

    def predicate(relative: str) -> bool:
        seen.append(relative)
        return relative == "docs" or relative.endswith(".pyc")

    kept = kept_paths(tmp_path, predicate)
    assert not [path for path in kept if path.startswith("docs") or path.endswith(".pyc")]
    assert "docs" in seen
    assert not [path for path in seen if path.startswith("docs/")], "ignored directories are pruned"
    assert all(not path.startswith("/") and "\\" not in path for path in seen)
    assert "src/pkg/mod.pyc" in seen


def test_ignored_tree_hashes_like_a_tree_without_the_ignored_entries(tmp_path: Path) -> None:
    full = tmp_path / "full"
    clean = tmp_path / "clean"
    full.mkdir()
    clean.mkdir()
    make_ignore_tree(full)
    for relative in ["keep.py", "notes.log", "build/out.bin", "build/keep.py", "docs/a.log"]:
        target = clean / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(relative.encode())
    (clean / "only-junk").mkdir()
    (clean / "docs" / "deep").mkdir()
    (clean / "cache").write_bytes(b"a file that happens to be called cache")
    rules = ["__pycache__", "*.[pP][yY][cC]", "src", "docs/build", "docs/deep/*"]
    assert hash_tree(full, rules) == hash_tree(clean)
    assert hash_tree(full, rules).digest != hash_tree(full).digest


@pytest.mark.parametrize(
    ("ignore", "error"),
    [
        ("*.pyc", TypeError),
        (b"*.pyc", TypeError),
        ([b"*.pyc"], TypeError),
        ([1], TypeError),
        ([""], ValueError),
        (["/"], ValueError),
        (["//"], ValueError),
        (["a\x00b"], ValueError),
        (["!keep.py"], ValueError),
    ],
)
def test_invalid_ignore_specifications(tmp_path: Path, ignore: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        hash_tree(tmp_path, ignore)


def test_names_starting_with_an_exclamation_mark_can_still_be_ignored(tmp_path: Path) -> None:
    (tmp_path / "!important").write_bytes(b"")
    (tmp_path / "other").write_bytes(b"")
    assert kept_paths(tmp_path, None) == ["!important", "other"]
    assert kept_paths(tmp_path, ["?important"]) == ["other"]
    assert kept_paths(tmp_path, lambda relative: relative.startswith("!")) == ["other"]


# --------------------------------------------------------------------------- manifests


def test_manifest_round_trip_and_tamper_detection(tmp_path: Path) -> None:
    make_sample_tree(tmp_path)
    tree = hash_tree(tmp_path)
    manifest = json.loads(canonical_json(tree.to_dict()))
    assert manifest["version"] == 1
    assert manifest["digest"] == SAMPLE_DIGEST
    assert TreeHash.from_dict(manifest) == tree
    assert TreeHash.from_entries(reversed(tree.entries)) == tree

    tampered = json.loads(canonical_json(tree.to_dict()))
    tampered["entries"][0]["executable"] = True
    with pytest.raises(TreeHashError, match="does not match its entries"):
        TreeHash.from_dict(tampered)
    for broken in (
        {**manifest, "version": 2},
        {**manifest, "entries": "nope"},
        {**manifest, "entries": [*manifest["entries"], manifest["entries"][0]]},
        {**manifest, "entries": [{"path": "x", "kind": "file", "extra": 1}]},
        {**manifest, "entries": [{"kind": "dir"}]},
        {**manifest, "entries": ["not an object"]},
        [],
    ):
        with pytest.raises(TreeHashError):
            TreeHash.from_dict(broken)  # type: ignore[arg-type]


GOOD_SHA = "0" * 64


@pytest.mark.parametrize(
    "fields",
    [
        {"path": "", "kind": "dir"},
        {"path": "/abs", "kind": "dir"},
        {"path": "a//b", "kind": "dir"},
        {"path": "a/../b", "kind": "dir"},
        {"path": ".", "kind": "dir"},
        {"path": "a/", "kind": "dir"},
        {"path": 5, "kind": "dir"},
        {"path": "bad\udcff", "kind": "dir"},
        {"path": "f", "kind": "file"},
        {"path": "f", "kind": "file", "sha256": "abc", "size": 1},
        {"path": "f", "kind": "file", "sha256": GOOD_SHA.upper().replace("0", "A"), "size": 1},
        {"path": "f", "kind": "file", "sha256": GOOD_SHA, "size": -1},
        {"path": "f", "kind": "file", "sha256": GOOD_SHA, "size": True},
        {"path": "f", "kind": "file", "sha256": GOOD_SHA, "size": 1, "target": "x"},
        {"path": "f", "kind": "file", "sha256": GOOD_SHA, "size": 1, "executable": 1},
        {"path": "l", "kind": "symlink"},
        {"path": "l", "kind": "symlink", "target": "t", "size": 3},
        {"path": "l", "kind": "symlink", "target": "t", "executable": True},
        {"path": "l", "kind": "symlink", "target": "bad\udcff"},
        {"path": "d", "kind": "dir", "sha256": GOOD_SHA},
        {"path": "d", "kind": "dir", "executable": True},
        {"path": "x", "kind": "fifo"},
    ],
)
def test_tree_entry_validation(fields: dict[str, Any]) -> None:
    with pytest.raises(TreeHashError):
        TreeEntry(**fields)


# --------------------------------------------------------------------------- diffs


def test_diff_of_identical_trees_is_empty(tmp_path: Path) -> None:
    make_sample_tree(tmp_path)
    diff = diff_trees(hash_tree(tmp_path), hash_tree(tmp_path))
    assert isinstance(diff, TreeDiff)
    assert not diff
    assert diff.identical
    assert diff.lines() == []
    assert str(diff) == "trees are identical"


def test_diff_explains_every_kind_of_difference(tmp_path: Path) -> None:
    old_root = tmp_path / "old"
    new_root = tmp_path / "new"
    for root in (old_root, new_root):
        root.mkdir()
        make_sample_tree(root)
        (root / "gone-empty").mkdir()
        (root / "gone-empty" / "last").write_bytes(b"last")
        (root / "kind").write_bytes(b"file for now")
        (root / "tool").write_bytes(b"tool")
    (old_root / "removed.txt").write_bytes(b"12345")
    (old_root / "old-empty").mkdir()

    (new_root / "a.txt").write_bytes(b"hello, world\n")
    (new_root / "sub" / "run.sh").chmod(0o644)
    (new_root / "link").unlink()
    (new_root / "link").symlink_to("sub/run.sh")
    (new_root / "sub" / "empty" / "now-has-content").write_bytes(b"")
    (new_root / "gone-empty" / "last").unlink()
    (new_root / "kind").unlink()
    (new_root / "kind").symlink_to("a.txt")
    (new_root / "tool").write_bytes(b"TOOL!")
    (new_root / "tool").chmod(0o755)
    (new_root / "added.bin").write_bytes(b"\x00" * 9)
    (new_root / "new-empty").mkdir()

    def short(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()[:12]

    diff = diff_trees(hash_tree(old_root), hash_tree(new_root))
    assert diff
    assert not diff.identical
    assert str(diff).splitlines() == [
        "trees differ: 4 added, 4 removed, 5 changed",
        f"~ a.txt  (content changed: sha256 {short(b'hello\n')} -> {short(b'hello, world\n')},"
        " 6 -> 13 bytes)",
        f"+ added.bin  (added: file, 9 bytes, sha256 {short(bytes(9))})",
        "~ gone-empty/  (directory became empty)",
        f"- gone-empty/last  (removed: file, 4 bytes, sha256 {short(b'last')})",
        f"~ kind  (was file, 12 bytes, sha256 {short(b'file for now')}; now symlink -> a.txt)",
        "~ link  (target changed: a.txt -> sub/run.sh)",
        "+ new-empty/  (added: empty directory)",
        "- old-empty/  (removed: empty directory)",
        f"- removed.txt  (removed: file, 5 bytes, sha256 {short(b'12345')})",
        "~ sub/empty/  (directory is no longer empty)",
        f"+ sub/empty/now-has-content  (added: file, 0 bytes, sha256 {short(b'')})",
        "~ sub/run.sh  (executable bit cleared)",
        f"~ tool  (content changed: sha256 {short(b'tool')} -> {short(b'TOOL!')}, 4 -> 5 bytes;"
        " executable bit set)",
    ]
    assert [entry.path for entry in diff.added] == [
        "added.bin",
        "gone-empty",
        "new-empty",
        "sub/empty/now-has-content",
    ]
    assert [entry.path for entry in diff.removed] == [
        "gone-empty/last",
        "old-empty",
        "removed.txt",
        "sub/empty",
    ]
    assert [new.path for _, new in diff.changed] == ["a.txt", "kind", "link", "sub/run.sh", "tool"]
    assert diff.became_empty == frozenset({"gone-empty"})
    assert diff.became_nonempty == frozenset({"sub/empty"})
    assert diff.summary() == "trees differ: 4 added, 4 removed, 5 changed"


def test_diff_shows_unprintable_paths_safely(tmp_path: Path) -> None:
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "line\nbreak").write_bytes(b"")
    diff = diff_trees(hash_tree(tmp_path / "old"), hash_tree(tmp_path / "new"))
    assert diff.lines() == ["+ 'line\\nbreak'  (added: file, 0 bytes, sha256 e3b0c44298fc)"]


def test_diff_requires_tree_hashes(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        diff_trees(tmp_path, tmp_path)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- property tests

names = st.text(alphabet="ab.-_ \xe9\U0001f600", min_size=1, max_size=3).filter(
    lambda name: name not in (".", "..")
)
leaves = st.one_of(
    st.tuples(st.just("file"), st.binary(max_size=40), st.booleans()),
    st.tuples(st.just("symlink"), st.text(alphabet="ab./\xe9", min_size=1, max_size=8)),
)
tree_specs = st.recursive(
    st.dictionaries(names, leaves, max_size=3),
    lambda children: st.dictionaries(names, st.one_of(leaves, children), max_size=4),
    max_leaves=12,
)


def expected_entries(spec: dict[str, Any], prefix: str = "") -> list[TreeEntry]:
    """What hash_tree must report for a tree built from ``spec``, computed without the disk."""
    entries: list[TreeEntry] = []
    for name, node in spec.items():
        path = prefix + name
        if isinstance(node, dict):
            below = expected_entries(node, path + "/")
            entries.extend(below or [TreeEntry(path=path, kind="dir")])
        elif node[0] == "file":
            entries.append(
                TreeEntry(
                    path=path,
                    kind="file",
                    sha256=hashlib.sha256(node[1]).hexdigest(),
                    size=len(node[1]),
                    executable=node[2],
                )
            )
        else:
            entries.append(TreeEntry(path=path, kind="symlink", target=node[1]))
    return entries


def build_tree(root: Path, spec: dict[str, Any], rng: DeterministicRNG) -> None:
    """Create ``spec`` under ``root`` in an arbitrary order, with arbitrary modes and times."""
    items = sorted(spec.items())
    rng.shuffle(items)
    for name, node in items:
        target = root / name
        if isinstance(node, dict):
            target.mkdir()
            build_tree(target, node, rng)
            target.chmod(rng.choice([0o755, 0o700, 0o775, 0o711]))
        elif node[0] == "file":
            target.write_bytes(node[1])
            if node[2]:
                target.chmod(rng.choice([0o700, 0o755, 0o744, 0o777, 0o500]))
            else:
                target.chmod(rng.choice([0o600, 0o644, 0o664, 0o666, 0o400, 0o654]))
            stamp = rng.randint(0, 2_000_000_000)
            os.utime(target, (stamp, stamp))
        else:
            target.symlink_to(node[1])


@given(spec=tree_specs, seed=st.integers(0, 2**32))
@FILESYSTEM
def test_hash_tree_matches_an_independent_model(spec: dict[str, Any], seed: int) -> None:
    expected = sorted(expected_entries(spec), key=lambda entry: entry.path.encode("utf-8"))
    with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
        build_tree(Path(first), spec, DeterministicRNG(seed, "first"))
        build_tree(Path(second), spec, DeterministicRNG(seed, "second"))
        one = hash_tree(first)
        two = hash_tree(second)
    assert list(one.entries) == expected
    assert one.digest == ref_tree_digest(expected)
    assert one == two
    assert not diff_trees(one, two)
    assert TreeHash.from_dict(json.loads(canonical_json(one.to_dict()))) == one


@given(left=tree_specs, right=tree_specs)
@FILESYSTEM
def test_diff_is_empty_exactly_when_digests_are_equal(
    left: dict[str, Any], right: dict[str, Any]
) -> None:
    one = TreeHash.from_entries(expected_entries(left))
    two = TreeHash.from_entries(expected_entries(right))
    diff = diff_trees(one, two)
    assert (one.digest == two.digest) == diff.identical == (one.entries == two.entries)
    changed_paths = {new.path for _, new in diff.changed}
    assert {entry.path for entry in diff.added} == set(two.by_path()) - set(one.by_path())
    assert {entry.path for entry in diff.removed} == set(one.by_path()) - set(two.by_path())
    assert changed_paths == {
        path for path, entry in one.by_path().items() if two.by_path().get(path, entry) != entry
    }
    assert len(diff.lines()) == len(diff.added) + len(diff.removed) + len(diff.changed)
    reverse = diff_trees(two, one)
    assert {entry.path for entry in reverse.added} == {entry.path for entry in diff.removed}
    assert reverse.became_empty == diff.became_nonempty


@given(spec=tree_specs, data=st.data())
@FILESYSTEM
def test_any_single_change_changes_the_digest(spec: dict[str, Any], data: st.DataObject) -> None:
    entries = expected_entries(spec)
    assume(entries)
    original = TreeHash.from_entries(entries)
    index = data.draw(st.integers(0, len(entries) - 1))
    victim = entries[index]
    if victim.kind == "file":
        change = data.draw(st.sampled_from(["content", "executable", "path"]))
    elif victim.kind == "symlink":
        change = data.draw(st.sampled_from(["target", "path"]))
    else:
        change = "path"
    if change == "content":
        altered = TreeEntry(
            path=victim.path,
            kind="file",
            sha256=hashlib.sha256(b"different" + bytes.fromhex(victim.sha256 or "")).hexdigest(),
            size=victim.size,
            executable=victim.executable,
        )
    elif change == "executable":
        altered = TreeEntry(
            path=victim.path,
            kind="file",
            sha256=victim.sha256,
            size=victim.size,
            executable=not victim.executable,
        )
    elif change == "target":
        altered = TreeEntry(path=victim.path, kind="symlink", target=(victim.target or "") + "x")
    else:
        fresh = victim.path + "~renamed"
        assume(fresh not in original.by_path())
        altered = TreeEntry(
            path=fresh,
            kind=victim.kind,
            sha256=victim.sha256,
            size=victim.size,
            executable=victim.executable,
            target=victim.target,
        )
    mutated = TreeHash.from_entries([*entries[:index], altered, *entries[index + 1 :]])
    assert mutated.digest != original.digest
    report = "\n".join(diff_trees(original, mutated).lines())
    assert victim.path in report or repr(victim.path) in report
