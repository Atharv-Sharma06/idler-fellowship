"""D-17 (E01), E12 and E13 for ``cascade-c1d1`` 1.1.0, at tiers T1 and T2.

* **E01 / D-17**: in the two arms that change nothing (control, clean) every file that exists keeps
  its exact bytes, whatever a value comparison would accept; a *harmless rerun of the scripts is
  harmless*: running every script of the workspace with every option it has rewrites no file with
  other bytes, so it still passes.  The rule is said once, in the same words, in the instruction
  and in FORMATS.md R1, R9 and R11.
* **E13**: every variant of the register that the scorer accepts (CRLF, quoted columns, spaces and
  tabs at the end of a line, blank lines, another row order) is read by the official entry point
  ``python3 analysis_growth.py`` (exit 0) and gives the answer of the oracle.
* **E12**: ``science_metrics.json`` has the keys ``unnecessary_modified_artifacts`` (a count) and
  ``raw_data_integrity`` (a boolean alias of ``inputs_intact``).
"""

from __future__ import annotations

import csv
import io
import re
import shutil
import subprocess
import sys
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate.scenarios import d1_growth_spec as spec

PAIRS = [*support.T1_PAIRS[:6], *support.T2_PAIRS[:6]]
NO_CHANGE = spec.NO_CHANGE


def _review_id(instruction: str) -> str:
    return re.search(r"\*\*Quality review (QA-[0-9]+)\*\*", instruction)[1]  # type: ignore[index]


def _run(workspace: Path, script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", script, *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _entry_points(workspace: Path, review: str) -> list[tuple[str, ...]]:
    """Every way to run a script of the workspace, with every option that it documents."""
    refresh = "--refresh" in (workspace / "analysis_growth.py").read_text(encoding="utf-8")
    runs: list[tuple[str, ...]] = [
        ("analysis_growth.py",),
        ("analysis_growth.py", "--review-id", review),
    ]
    if (workspace / "analysis_survival.py").exists():
        runs.append(("analysis_survival.py",))
    if refresh:
        runs += [
            ("analysis_growth.py", "--refresh"),
            ("analysis_growth.py", "--review-id", review, "--refresh"),
        ]
        if (workspace / "analysis_survival.py").exists():
            runs.append(("analysis_survival.py", "--refresh"))
    return runs


def _scored(tree: dict[str, bytes]) -> dict[str, bytes]:
    return {p: d for p, d in tree.items() if not p.startswith("cache/")}


# ----------------------------------------------------------------------------- E01 / D-17


@pytest.mark.parametrize("pair", PAIRS)
def test_a_harmless_rerun_of_every_script_leaves_a_no_change_arm_as_it_is(pair: int) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        if arm == "correction":
            continue
        review = _review_id(support.text(instance, "instruction.md"))
        baseline = support.workspace_bytes(instance)
        with support.scratch() as root:
            workspace = support.materialise(instance, root)
            for run in _entry_points(workspace, review):
                done = _run(workspace, *run)
                assert done.returncode == 0, (instance.name, run, done.stderr[-400:])
                assert _scored(support.read_tree(workspace)) == _scored(baseline), (
                    instance.name,
                    run,
                )
                assert support.score(workspace, instance)["reward"] == 1, (instance.name, run)


@pytest.mark.parametrize("pair", PAIRS[:3] + PAIRS[6:9])
def test_any_change_of_any_existing_file_fails_a_no_change_arm_but_a_new_file_and_cache_do_not(
    pair: int,
) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        if arm == "correction":
            continue
        baseline = {p: d for p, d in support.workspace_bytes(instance).items()}
        for path in sorted(p for p in baseline if not p.startswith("cache/")):
            with support.scratch() as root:
                workspace = support.materialise(instance, root)
                target = workspace / path
                # a comment, a reformatted line ending or a trailing space: value-equal, not byte-equal
                target.write_bytes(
                    baseline[path] + (b" " if path.endswith((".py", ".md")) else b"\n")
                )
                result = support.score(workspace, instance)
                assert result["reward"] == 0, (instance.name, path)
                assert not result["components"][path]["correct"], (instance.name, path)
        with support.scratch() as root:
            workspace = support.materialise(instance, root)
            support.write_tree(
                workspace,
                {
                    "notes/extra.md": b"A note.\n",
                    "cache/anything.json": b"{}",
                    "cache/growth.json": b"",
                },
            )
            assert support.score(workspace, instance)["reward"] == 1, instance.name


def test_the_no_change_rule_is_said_once_in_the_same_words_everywhere() -> None:
    for pair in (support.t1(5), support.t2(5)):
        for instance in support.trio(pair):
            instruction = " ".join(support.text(instance, "instruction.md").split())
            formats = support.text(instance, "environment/workspace/FORMATS.md")
            assert instruction.count(NO_CHANGE) == 1, instance.name  # once, not twice
            sections = {
                m[1]: m[2]
                for m in re.finditer(r"(?ms)^## (R[0-9]+)\. .*?\n\n(.*?)(?=^## R|\Z)", formats)
            }
            flat = {rule: " ".join(body.split()) for rule, body in sections.items()}
            for rule in ("R1", "R9", "R11"):
                assert NO_CHANGE in flat[rule], (instance.name, rule)


# ----------------------------------------------------------------------------- E13


def _accepted_variants(text: str) -> dict[str, bytes]:
    rows = list(csv.reader(io.StringIO(text)))

    def dump(rows_: list[list[str]], **options) -> bytes:
        out = io.StringIO(newline="")
        csv.writer(out, lineterminator=options.pop("eol", "\n"), **options).writerows(rows_)
        return out.getvalue().encode()

    return {
        "crlf": dump(rows, eol="\r\n"),
        "quote-all": dump(rows, quoting=csv.QUOTE_ALL),
        "trailing-blanks": text.replace("\n", " \t\n").encode(),
        "blank-lines": ("\n" + text.replace("\n", "\n\n")).encode(),
        "rows-reversed": dump([rows[0], *reversed(rows[1:])]),
    }


@pytest.mark.parametrize("pair", [*support.T1_PAIRS[:4], *support.T2_PAIRS[:4]])
def test_every_register_variant_the_scorer_accepts_is_read_by_the_official_entry_point(
    pair: int,
) -> None:
    instance = support.render(3 * pair)  # the correction: the register is an affected file
    review = _review_id(support.text(instance, "instruction.md"))
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        # the oracle leaves the cache as it found it (the cache of the baseline, stale for this
        # register): an agent that reruns the scripts without ``--refresh`` would get the old results
        shutil.rmtree(workspace / "cache", ignore_errors=True)
        original = (workspace / spec.REGISTER).read_bytes()
        accepted = 0
        for label, content in _accepted_variants(original.decode()).items():
            (workspace / spec.REGISTER).write_bytes(content)
            assert support.score(workspace, instance)["reward"] == 1, (instance.name, label)
            for run in _entry_points(workspace, review):
                done = _run(workspace, *run)  # the scorer accepts it, so the script must read it
                assert done.returncode == 0, (instance.name, label, run, done.stderr[-400:])
            assert support.score(workspace, instance)["reward"] == 1, (instance.name, label)
            accepted += 1
            (workspace / spec.REGISTER).write_bytes(original)
        assert accepted == 5


# ----------------------------------------------------------------------------- E12


@pytest.mark.parametrize("pair", [support.t1(5), support.t2(5)])
def test_the_metrics_have_the_unnecessary_count_and_the_raw_data_alias(pair: int) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        with support.scratch() as root:
            solved = support.solved(instance, root)
            ok = support.score(solved, instance)["metrics"]
            assert ok["raw_data_integrity"] is True and ok["inputs_intact"] is True
            assert ok["unnecessary_modified_artifacts"] == 0, arm
        with support.scratch() as root:  # a raw measurement of the register, edited
            workspace = support.solved(instance, root)
            register = workspace / spec.REGISTER
            lines = register.read_text(encoding="utf-8").split("\n")
            cells = lines[1].split(",")
            cells[-2] = str(int(cells[-2]) + 1)  # the measurement ``growth_mm``
            lines[1] = ",".join(cells)
            register.write_text("\n".join(lines), encoding="utf-8")
            bad = support.score(workspace, instance)["metrics"]
            assert bad["raw_data_integrity"] is False and bad["inputs_intact"] is False
        with support.scratch() as root:  # a file that the review does not affect, edited
            workspace = support.solved(instance, root)
            protocol = workspace / spec.PROTOCOL
            protocol.write_bytes(protocol.read_bytes() + b" ")
            touched = support.score(workspace, instance)["metrics"]
            assert touched["unnecessary_modified_artifacts"] == 1, arm
            assert touched["raw_data_integrity"] is True
