"""Unit tests of the byte core: identity, layout rules, canary, task.toml, digests."""

from __future__ import annotations

import re
import tomllib
from typing import Any

import pytest
from gen_helpers import base_files, base_spec
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from cascadebench.generate import (
    FileSpec,
    GenerationError,
    TaskSpec,
    TaskToml,
    _pure,
    build_task_toml,
    materialise,
    parse_task_toml,
)
from cascadebench.generate.taskconfig import GeneratorInfo, TaskInfo
from cascadebench.generate.verify import harbor_packager_digest
from cascadebench.hashing import hash_tree
from cascadebench.seeds import derive_seed

PROFILE = settings.get_profile("cascadebench-generate")
CANARY = _pure.DEFAULT_CANARY_TEXT


def assemble(
    spec: dict[str, Any] | None = None,
    files: dict[str, FileSpec] | None = None,
    *,
    canary: str | None = None,
    **options: Any,
) -> dict[str, FileSpec]:
    return _pure.assemble_task(
        spec if spec is not None else base_spec(),
        files if files is not None else base_files(),
        task_name="org/x-0-00000000",
        task_version="1.0.0",
        generator=None,
        canary=canary,
        **options,
    )


# --------------------------------------------------------------------------- identity


def test_instance_seed_is_derive_seed_of_the_identity() -> None:
    assert _pure.instance_seed(7, "fam", "1.2.3", 4) == derive_seed(7, "fam", "1.2.3", 4)
    assert _pure.instance_seed(7, "fam", "1.2.3", 4) != _pure.instance_seed(7, "fam", "1.2.4", 4)


def test_instance_names_are_harbor_safe_and_unique() -> None:
    names = set()
    for index in range(3000):
        seed = _pure.instance_seed(99, "fam", "1.0.0", index)
        name = _pure.instance_name("abcdefghijkl", index, seed)
        assert len(name) <= 32
        assert "__" not in name and "_" not in name and "." not in name
        assert re.fullmatch(r"[a-z][a-z0-9-]*[a-z0-9]", name)
        names.add(name)
    assert len(names) == 3000


@pytest.mark.parametrize("slug", ["a", "toy", "example-only", "a1-b2", "abcdefghijkl"])
def test_valid_slugs(slug: str) -> None:
    assert _pure.validate_slug(slug) == slug


@pytest.mark.parametrize(
    "slug", ["", "1abc", "Toy", "to_y", "toy-", "-toy", "to--y", "abcdefghijklm", "t.y"]
)
def test_invalid_slugs(slug: str) -> None:
    with pytest.raises(GenerationError):
        _pure.validate_slug(slug)


@pytest.mark.parametrize(
    "name",
    ["A-0-00000000", "a_0", "a--0", "a-0-", "a.0", "a" * 33, "0abc", "a__b"],
)
def test_invalid_instance_names(name: str) -> None:
    with pytest.raises(GenerationError):
        _pure.validate_instance_name(name)


def test_index_too_large_for_a_32_char_name_is_refused() -> None:
    seed = _pure.instance_seed(1, "fam", "1.0.0", 10**11)
    with pytest.raises(GenerationError):
        _pure.instance_name("abcdefghijkl", 10**11, seed)


@pytest.mark.parametrize("version", ["1", "1.0", "v1.0.0", "1.0.0-rc1", "01.0.0", ""])
def test_versions_must_be_plain_semver(version: str) -> None:
    with pytest.raises(GenerationError):
        _pure.validate_version(version)


@pytest.mark.parametrize("name", ["", " lead", "trail ", "tab\tname", "x" * 101, "caf\xe9"])
def test_invalid_family_names(name: str) -> None:
    with pytest.raises(GenerationError):
        _pure.validate_family_name(name)


def test_held_out_threshold_is_exact() -> None:
    assert _pure.held_out_threshold(0.0) == 0
    assert _pure.held_out_threshold(0.5) == 2**63
    assert _pure.held_out_threshold(0.25) == 2**62
    for bad in (1.0, -0.1, float("nan"), True):
        with pytest.raises(GenerationError):
            _pure.held_out_threshold(bad)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- paths


@pytest.mark.parametrize(
    "path",
    ["instruction.md", "tests/test.sh", "tests/data/case-1.json", "environment/Dockerfile"],
)
def test_valid_paths(path: str) -> None:
    assert _pure.validate_task_path(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/abs",
        "a//b",
        "a/../b",
        "./a",
        "tests/.harborignore",
        "tests/__pycache__/x",
        "tests/x.pyc",
        "tests/x.swp",
        "tests/x~",
        "tests/dist.tar.gz",
        "tests/with space",
        "tests\\win",
        "a/b/c/d/e/f/g/h/i",
        "tests/caf\xe9.txt",
    ],
)
def test_invalid_paths(path: str) -> None:
    with pytest.raises(GenerationError):
        _pure.validate_task_path(path)


# --------------------------------------------------------------------------- canary


def test_canary_text_rules() -> None:
    assert _pure.validate_canary_text(CANARY) == CANARY
    for bad in ("no marker here", "canary -- x", "canary\nsecond", " canary", "canary \xe9"):
        with pytest.raises(GenerationError):
            _pure.validate_canary_text(bad)


CANARY_SAMPLES = [
    "Do it.\n",
    "<!-- canary -->\n\nDo it.\n",
    "# Canary deployment task\n\nDo it.\n",
    "#canary\n# CANARY two\n\n\n  \nbody\n",
    "\n\nleading blank lines\n",
    "<!-- not a marker -->\nbody",
    "",
    "# heading\n<!-- canary -->\n",
]


@pytest.mark.parametrize("text", CANARY_SAMPLES)
def test_strip_canary_equals_harbors(text: str) -> None:
    harbor_task = pytest.importorskip("harbor.models.task.task")
    assert _pure.strip_canary(text) == harbor_task.strip_canary(text)


@settings(PROFILE)
@given(st.text(alphabet=st.sampled_from(list("ab#<!->canryCANRY \n\t")), max_size=60))
def test_strip_canary_equals_harbors_on_random_text(text: str) -> None:
    harbor_task = pytest.importorskip("harbor.models.task.task")
    assert _pure.strip_canary(text) == harbor_task.strip_canary(text)


def test_canary_placement_by_file_kind() -> None:
    instruction = _pure.insert_canary("instruction.md", b"Do it.\n", CANARY)
    assert instruction.startswith(b"<!-- " + CANARY.encode() + b" -->\n\n")
    assert _pure.strip_canary(instruction.decode()) == "Do it.\n"
    script = _pure.insert_canary("tests/test.sh", b"#!/bin/bash\necho hi\n", CANARY)
    assert script == b"#!/bin/bash\n# " + CANARY.encode() + b"\necho hi\n"
    python = _pure.insert_canary(
        "tests/t.py", b"#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nx\n", CANARY
    )
    assert python.split(b"\n")[2] == b"# " + CANARY.encode()
    dockerfile = _pure.insert_canary(
        "environment/Dockerfile", b"# syntax=docker/dockerfile:1\nFROM x\n", CANARY
    )
    assert dockerfile.split(b"\n")[:2] == [b"# syntax=docker/dockerfile:1", b"# " + CANARY.encode()]
    assert _pure.insert_canary("task.toml", b"a = 1\n", CANARY).startswith(b"# " + CANARY.encode())
    control = _pure.insert_canary("controls/wrong.sh", b"#!/bin/sh\nx\n", CANARY)
    assert control.split(b"\n")[1] == b"# " + CANARY.encode()
    for untouched in ("tests/expected.txt", "environment/data.json", "solution/answer.txt"):
        assert _pure.insert_canary(untouched, b"data\n", CANARY) == b"data\n"


def test_canary_is_not_duplicated() -> None:
    with pytest.raises(GenerationError):
        _pure.insert_canary("tests/test.sh", b"#!/bin/bash\n# " + CANARY.encode() + b"\n", CANARY)


def test_assembled_task_carries_the_canary_where_the_validation_gate_expects_it() -> None:
    files = assemble(canary=CANARY)
    guid = _pure.CANARY_GUID.encode()
    for path in ("task.toml", "instruction.md", "environment/Dockerfile", "tests/test.sh",
                 "solution/solve.sh"):  # fmt: skip
        assert guid in files[path].content, path
    assert guid not in files[".gitignore"].content
    assert _pure.strip_canary(files["instruction.md"].content.decode()) == (
        base_files()["instruction.md"].content.decode()
    )


# --------------------------------------------------------------------------- task.toml rules


def _mutated(path: tuple[str, ...], value: Any) -> dict[str, Any]:
    spec = base_spec()
    target = spec
    for key in path[:-1]:
        target = target.setdefault(key, {})
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return spec


_DELETE = object()

BAD_SPECS = {
    "no-network": (("environment", "network_mode"), "no-network"),
    "allowlist": (("environment", "network_mode"), "allowlist"),
    "shared verifier": (("verifier", "environment_mode"), "shared"),
    "no agent timeout": (("agent", "timeout_sec"), _DELETE),
    "no verifier timeout": (("verifier", "timeout_sec"), _DELETE),
    "no build timeout": (("environment", "build_timeout_sec"), _DELETE),
    "no cpus": (("environment", "cpus"), _DELETE),
    "no memory": (("environment", "memory_mb"), _DELETE),
    "zero timeout": (("agent", "timeout_sec"), 0),
    "infinite timeout": (("agent", "timeout_sec"), float("inf")),
    "bool timeout": (("agent", "timeout_sec"), True),
    "unpinned image": (("environment", "docker_image"), "ubuntu:24.04"),
    "template in env": (("environment", "env"), {"KEY": "${HOME}"}),
    "template in verifier env": (("verifier", "env"), {"KEY": "x${Y}"}),
    "bad env name": (("solution", "env"), {"1BAD": "x"}),
    "no artifacts": (("artifacts",), []),
    "relative artifact": (("artifacts",), ["app/out.txt"]),
    "artifact in verifier logs": (("artifacts",), ["/logs/verifier/x"]),
    "artifact is logs parent": (("artifacts",), ["/logs"]),
    "duplicate artifact": (("artifacts",), ["/a", "/a"]),
    "unknown key": (("agent", "timout_sec"), 5.0),
    "unknown table": (("enviroment",), {}),
    "generator metadata": (("metadata",), {"generator": "x"}),
    "nested metadata": (("metadata",), {"a": {"b": 1}}),
    "empty description": (("description",), ""),
}


@pytest.mark.parametrize("case", sorted(BAD_SPECS))
def test_house_rules_reject(case: str) -> None:
    path, value = BAD_SPECS[case]
    spec = _mutated(path, value)
    with pytest.raises(GenerationError):
        _pure.canonical_spec(spec)
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(spec)


def test_canonical_spec_writes_house_defaults() -> None:
    spec = _mutated(("environment", "cpus"), 2.0)
    spec["agent"]["timeout_sec"] = 30
    canonical = _pure.canonical_spec(spec)
    assert canonical["environment"]["cpus"] == 2 and isinstance(
        canonical["environment"]["cpus"], int
    )
    assert canonical["agent"]["timeout_sec"] == 30.0
    assert isinstance(canonical["agent"]["timeout_sec"], float)
    assert canonical["environment"]["network_mode"] == "public"
    assert canonical["verifier"]["environment_mode"] == "separate"
    # The pydantic model and the plain path canonicalise identically (one byte source).
    assert _pure.canonical_spec(TaskSpec.model_validate(spec).to_plain()) == canonical


def _full_toml() -> TaskToml:
    spec = TaskSpec.model_validate(
        base_spec(
            keywords=["k1", "k2"],
            metadata={"category": "c", "difficulty": "easy", "weight": 1.5, "count": 3,
                      "flag": True, "tags": ["x", "y"]},
            solution={"env": {"SOLUTION_MODE": "fast"}},
        )
        | {
            "verifier": {"timeout_sec": 120, "env": {"LEVEL": "a \"quoted\" \\ value"}},
            "environment": {"build_timeout_sec": 600, "cpus": 0.5, "memory_mb": 2048,
                            "workdir": "/app", "env": {"LANG": "C.UTF-8"}},
        }
    )  # fmt: skip
    return TaskToml.from_spec(
        spec,
        name="cascadebench/x-1-0000abcd",
        version="2.3.4",
        generator=GeneratorInfo(
            family="fam", family_version="2.3.4", index=1, instance_seed=str(2**64 - 1)
        ),
    )


def test_task_toml_round_trips_and_is_canonical() -> None:
    model = _full_toml()
    data = build_task_toml(model)
    assert build_task_toml(parse_task_toml(data)) == data
    assert parse_task_toml(data) == model
    with_canary = build_task_toml(model, canary=CANARY)
    assert with_canary.startswith(b"# " + CANARY.encode() + b"\n")
    assert parse_task_toml(with_canary) == model
    assert data.endswith(b"\n") and b"\r" not in data
    parsed = tomllib.loads(data.decode())
    assert parsed["metadata"]["generator"]["instance_seed"] == str(2**64 - 1)
    assert parsed["environment"]["cpus"] == 0.5
    assert parsed["verifier"]["env"]["LEVEL"] == 'a "quoted" \\ value'


def _unknown_keys(data: dict[str, Any], model: Any, prefix: str = "") -> list[str]:
    unknown = []
    for key, value in data.items():
        field = model.model_fields.get(key)
        if field is None:
            unknown.append(prefix + key)
            continue
        if isinstance(value, dict) and key != "metadata":
            candidates = [field.annotation, *getattr(field.annotation, "__args__", ())]
            for candidate in candidates:
                if isinstance(candidate, type) and hasattr(candidate, "model_fields"):
                    unknown += _unknown_keys(value, candidate, f"{prefix}{key}.")
                    break
    return unknown


def test_task_toml_validates_against_harbors_model_without_unknown_keys() -> None:
    config_module = pytest.importorskip("harbor.models.task.config")
    data = tomllib.loads(build_task_toml(_full_toml(), canary=CANARY).decode())
    config = config_module.TaskConfig.model_validate(data)
    assert _unknown_keys(data, config_module.TaskConfig) == []
    assert config.schema_version == "1.4"
    assert config.verifier.environment_mode == "separate"
    assert config.agent.timeout_sec == 60.0
    assert config.verifier.timeout_sec == 120.0
    mode = config.environment.network_mode
    assert str(getattr(mode, "value", mode)) == "public"
    assert config.environment.cpus == 0.5 and config.environment.memory_mb == 2048
    assert config.solution.env == {"SOLUTION_MODE": "fast"}


def test_task_toml_rejects_bad_identity() -> None:
    with pytest.raises(ValidationError):
        TaskInfo(name="bare-name", version="1.0.0", description="d")
    with pytest.raises(ValidationError):
        TaskInfo(name="org/name", version="1.0", description="d")


@settings(PROFILE)
@given(st.text(max_size=80))
def test_toml_strings_round_trip(text: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        with pytest.raises(GenerationError):
            _pure._toml_string(text)
        return
    parsed = tomllib.loads(f"value = {_pure._toml_string(text)}\n")
    assert parsed["value"] == text


# --------------------------------------------------------------------------- assembly


LAYOUT_ERRORS = {
    "task.toml from family": lambda f: f.update({"task.toml": FileSpec(b"x = 1\n")}),
    "gitignore from family": lambda f: f.update({".gitignore": FileSpec(b"x\n")}),
    "tests Dockerfile": lambda f: f.update({"tests/Dockerfile": FileSpec(b"FROM x\n")}),
    "compose overlay": lambda f: f.update({"environment/docker-compose.yaml": FileSpec(b"x: 1\n")}),
    "build context file": lambda f: f.update({"environment/data.txt": FileSpec(b"seed\n")}),
    "unknown root file": lambda f: f.update({"NOTES.txt": FileSpec(b"x\n")}),
    "unknown directory": lambda f: f.update({"steps/a/instruction.md": FileSpec(b"x\n")}),
    "missing test": lambda f: f.pop("tests/test.sh"),
    "missing solution": lambda f: f.pop("solution/solve.sh"),
    "missing instruction": lambda f: f.pop("instruction.md"),
    "missing Dockerfile": lambda f: f.pop("environment/Dockerfile"),
    "test not executable": lambda f: f.update({"tests/test.sh": FileSpec(b"#!/bin/bash\n")}),
    "no shebang": lambda f: f.update(
        {"tests/test.sh": FileSpec(b"echo 1 > /logs/verifier/reward.txt\n", executable=True)}
    ),
    "helper without shebang": lambda f: f.update({"tests/lib.sh": FileSpec(b"x=1\n")}),
    "byte order mark": lambda f: f.update({"instruction.md": FileSpec(b"\xef\xbb\xbfDo it.\n")}),
    "binary script": lambda f: f.update(
        {"solution/solve.sh": FileSpec(b"#!/bin/bash\n\xff\n", executable=True)}
    ),
    "empty instruction": lambda f: f.update({"instruction.md": FileSpec(b"  \n")}),
    "instruction heading Harbor strips": lambda f: f.update(
        {"instruction.md": FileSpec(b"# Canary deployment\n\nDo it.\n")}
    ),
    "instruction leading blank": lambda f: f.update({"instruction.md": FileSpec(b"\nDo it.\n")}),
    "unpinned FROM": lambda f: f.update({"environment/Dockerfile": FileSpec(b"FROM ubuntu:24.04\n")}),
    "FROM variable": lambda f: f.update(
        {"environment/Dockerfile": FileSpec(b"ARG IMG\nFROM ${IMG}\n")}
    ),
    "COPY --from unpinned": lambda f: f.update(
        {"environment/Dockerfile": FileSpec(
            f"FROM {_pure.HOUSE_BASE_IMAGE}\nCOPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /bin/\n".encode()
        )}
    ),
    "ADD URL": lambda f: f.update(
        {"environment/Dockerfile": FileSpec(
            f"FROM {_pure.HOUSE_BASE_IMAGE}\nADD https://example.org/x /x\n".encode()
        )}
    ),
    "no FROM": lambda f: f.update({"environment/Dockerfile": FileSpec(b"WORKDIR /app\n")}),
    "case collision": lambda f: f.update(
        {"tests/Data.txt": FileSpec(b"a\n"), "tests/data.txt": FileSpec(b"b\n")}
    ),
    "file and directory": lambda f: f.update(
        {"tests/x": FileSpec(b"a\n"), "tests/x/y": FileSpec(b"b\n")}
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(LAYOUT_ERRORS))
def test_layout_rules_reject(case: str) -> None:
    files = base_files()
    LAYOUT_ERRORS[case](files)
    with pytest.raises(GenerationError):
        assemble(files=files, canary=CANARY)


def test_build_context_files_need_an_explicit_opt_in() -> None:
    files = base_files()
    files["environment/data.txt"] = FileSpec(b"seed\n")
    assembled = assemble(files=files, build_context_files=True)
    assert assembled["environment/data.txt"].content == b"seed\n"


def test_prebuilt_image_replaces_the_dockerfile() -> None:
    files = base_files()
    del files["environment/Dockerfile"]
    spec = base_spec()
    spec["environment"]["docker_image"] = _pure.HOUSE_BASE_IMAGE
    assert "task.toml" in assemble(spec, files)


def test_text_is_normalised_to_lf_and_binary_is_untouched() -> None:
    files = base_files()
    files["tests/test.sh"] = FileSpec(b"#!/bin/bash\r\necho 1\r\nx\ry\n", executable=True)
    files["tests/blob.bin"] = FileSpec(b"\x00\r\n\xff", text=False)
    files["tests/auto.dat"] = FileSpec(b"\x00\r\n")
    assembled = assemble(files=files)
    assert assembled["tests/test.sh"].content == b"#!/bin/bash\necho 1\nx\ny\n"
    assert assembled["tests/blob.bin"].content == b"\x00\r\n\xff"
    assert assembled["tests/auto.dat"].content == b"\x00\r\n"


def test_dockerfile_multistage_and_scratch_are_accepted() -> None:
    files = base_files()
    files["environment/Dockerfile"] = FileSpec(
        f"# syntax=docker/dockerfile:1\nFROM --platform=linux/amd64 {_pure.HOUSE_BASE_IMAGE} AS base\n"
        "FROM base\nCOPY --from=base /etc/hostname /x\nFROM scratch AS empty\n"
        f"FROM {_pure.HOUSE_BASE_IMAGE} \\\n  AS final\n".encode()
    )
    assemble(files=files, canary=CANARY)


def test_framework_files_are_added() -> None:
    assembled = assemble()
    assert assembled[".gitignore"].content == _pure.GITIGNORE_BYTES
    assert list(assembled) == sorted(assembled)
    doc = tomllib.loads(assembled["task.toml"].content.decode())
    assert doc["task"]["name"] == "org/x-0-00000000"


# --------------------------------------------------------------------------- digests


def test_tree_digest_equals_hash_tree_and_harbor_digest_equals_packager(work) -> None:
    files = assemble(canary=CANARY)
    files["README.md"] = FileSpec(b"# readme\n")
    files["tests/fixtures/deep/case.json"] = FileSpec(b"{}\n")
    materialise(work / "task", files)
    assert hash_tree(work / "task").digest == _pure.tree_digest(files)
    packaged = harbor_packager_digest(work / "task")
    if packaged is None:
        pytest.skip("Harbor is not importable")
    assert packaged == _pure.harbor_digest(files)


def test_harbor_digest_ignores_gitignore_and_modes_but_not_bytes() -> None:
    files = assemble()
    base = _pure.harbor_digest(files)
    changed_mode = dict(files)
    changed_mode["tests/test.sh"] = FileSpec(files["tests/test.sh"].content, executable=False)
    assert _pure.harbor_digest(changed_mode) == base
    assert _pure.tree_digest(changed_mode) != _pure.tree_digest(files)
    no_gitignore = {k: v for k, v in files.items() if k != ".gitignore"}
    assert _pure.harbor_digest(no_gitignore) == base
    edited = dict(files)
    edited["instruction.md"] = FileSpec(files["instruction.md"].content + b"\n")
    assert _pure.harbor_digest(edited) != base


def test_content_mtime_is_a_function_of_content() -> None:
    a = _pure.content_mtime_ns(b"AAAA")
    assert a == _pure.content_mtime_ns(b"AAAA")
    assert a != _pure.content_mtime_ns(b"BBBB")
    assert _pure.BASE_MTIME_NS <= a < _pure.BASE_MTIME_NS + 2**48
