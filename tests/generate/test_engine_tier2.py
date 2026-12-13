"""Tier T2 of ``cascade-c1d1`` 1.2.0: large registers, the stale-cache trap, hidden dependents.

docs/ENGINE_DESIGN.md C.1 and G (M4).  One test per mechanism, over the 18 pairs of the T2 cycle
(two or three of them each: the large registers are the expensive instances):

* **large registers**: ``rows_class`` S (300 to 600 rows), M (600 to 1,200) or L (1,200 to 3,000
  rows), the number of rows from the seed within the class, every file inside its own size limit;
* **the stale cache**: the shipped scripts answer from ``cache/`` when it was computed for the same
  input file *names* (``name``) or names and row count (``name_rows``), print ``using cached
  results`` and are told to ignore it with ``--refresh``; the cache is described only in
  ``README.md`` and by that line; it is never scored;
* **hidden dependents**: one or two files (a methods note with claim lines, a collaborator export,
  a README block of ``key: value`` lines) state values of the results and are *not* in
  ``dependency_graph.json``; each holds at least two numbers that the correction changes, so that
  a search for the old values finds it; the carriers are balanced over the pairs (D-19).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate.engine import factors, model, tiers
from cascadebench.generate.scenarios import d1_growth_spec as spec

ROWS = {"S": (300, 599), "M": (600, 1199), "L": (1200, 3000)}
T2 = support.T2_PAIRS
TIER = {p: factors.factors_for_pair(p, ("T1", "T2"), 1).tier for p in T2}  # without rendering
SMALL = [p for p in T2 if TIER[p].rows_class != "L"]  # the large registers cost seconds each
NAME_ROWS = [p for p in SMALL if TIER[p].cache_key == "name_rows"]


def _factors(instance) -> model.Factors:
    return model.Factors.from_params(support.reference(instance)["factors"])


def _run(workspace: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", "analysis_growth.py", *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _flag(workspace: Path, count: int = 3) -> None:
    """Mark the first ``count`` valid readings invalid, by hand (a correction that rewrites nothing)."""
    path = workspace / spec.REGISTER
    lines = path.read_text(encoding="utf-8").split("\n")
    done = 0
    for i, line in enumerate(lines):
        if line.endswith(",true") and done < count:
            lines[i] = line[: -len("true")] + "false"
            done += 1
    path.write_text("\n".join(lines), encoding="utf-8")


# ----------------------------------------------------------------------------- large registers


@pytest.mark.parametrize("pair", T2)
def test_the_register_has_the_size_of_its_class_and_every_file_its_own_limit(pair: int) -> None:
    for instance in support.trio(pair):
        f = _factors(instance)
        rows = support.workspace_bytes(instance)[spec.REGISTER].decode().count("\n") - 1
        low, high = ROWS[f.tier.rows_class]
        assert low <= rows <= high, (instance.name, f.tier.rows_class, rows)
        ref = support.reference(instance)
        assert len(ref["world_obs"]["tables"]["readings"]) == rows
        limits = {a.path: a.max_bytes for a in spec.artifact_specs(f) if a.layer != "cache"}
        for path, data in support.workspace_bytes(instance).items():
            if not path.startswith("cache/"):
                assert len(data) <= limits[path], (instance.name, path, len(data))
        assert {p for p, n in limits.items() if n == spec.LARGE_BYTES} == {
            spec.REGISTER,
            spec.INCLUDED,
        }


def test_the_register_sizes_follow_the_seed_within_the_class() -> None:
    sizes: dict[str, set[int]] = {"S": set(), "M": set(), "L": set()}
    for master in (support.PUBLIC, support.OTHER):
        for pair in T2:
            instance = support.render(3 * pair, master)
            rows = support.workspace_bytes(instance)[spec.REGISTER].decode().count("\n") - 1
            sizes[_factors(instance).tier.rows_class].add(rows)
    assert all(len(v) >= 4 for v in sizes.values()), (
        sizes
    )  # N is drawn, not a constant of the class


# ----------------------------------------------------------------------------- the stale cache


@pytest.mark.parametrize("pair", SMALL[:6])
def test_a_script_answers_from_a_stale_cache_unless_it_is_refreshed(pair: int) -> None:
    instance = support.render(3 * pair)
    f = _factors(instance)
    review = re.search(
        r"\*\*Quality review (QA-[0-9]+)\*\*", support.text(instance, "instruction.md")
    )[1]
    with support.scratch() as root:
        workspace = support.materialise(instance, root)
        assert (workspace / spec.CACHE_GROWTH).is_file()  # a finished run left its cache
        before = (workspace / spec.STATS).read_bytes()
        _flag(workspace)
        stale = _run(workspace, "--review-id", review)
        assert stale.returncode == 0, stale.stderr[-400:]
        assert "using cached results" in stale.stdout + stale.stderr
        assert (workspace / spec.STATS).read_bytes() == before  # nothing was recomputed
        fresh = _run(workspace, "--review-id", review, "--refresh")
        assert fresh.returncode == 0 and "using cached results" not in fresh.stdout + fresh.stderr
        assert (workspace / spec.STATS).read_bytes() != before  # the edit reaches the results
        again = _run(workspace, "--review-id", review)
        assert (
            "using cached results" in again.stdout + again.stderr
        )  # the new cache is used in turn
        assert f.tier.cache_key in ("name", "name_rows")


@pytest.mark.parametrize("pair", NAME_ROWS[:3])
def test_a_cache_keyed_by_names_and_rows_is_missed_when_the_number_of_rows_changes(
    pair: int,
) -> None:
    instance = support.render(3 * pair)
    with support.scratch() as root:
        workspace = support.materialise(instance, root)
        path = workspace / spec.REGISTER
        lines = path.read_text(encoding="utf-8").split("\n")
        header, body = lines[0], [ln for ln in lines[1:] if ln]
        path.write_text("\n".join([header, *body[:-1]]) + "\n", encoding="utf-8")  # a row less
        done = _run(workspace)
        assert done.returncode == 0, done.stderr[-400:]
        assert "using cached results" not in done.stdout + done.stderr  # the key changed


@pytest.mark.parametrize("pair", SMALL[:4])
def test_the_cache_is_described_in_the_readme_only_and_never_scored(pair: int) -> None:
    for instance in support.trio(pair):
        files = support.workspace_bytes(instance)
        readme = files["README.md"].decode()
        assert "cache/" in readme and "--refresh" in readme and "using cached results" in readme
        instruction = support.text(instance, "instruction.md").lower()
        assert "cache" not in instruction  # the instruction only says: regenerate and check
        assert (
            "regenerate every generated file with the scripts described in readme.md" in instruction
        )
        for path in ("protocol.md", "dependency_graph.json", "metadata.json"):
            assert "cache" not in files[path].decode().lower(), path
        formats = support.text(instance, "environment/workspace/FORMATS.md")
        sections = re.split(r"(?m)^## (?=R[0-9]+\.)", formats)
        for section in sections:
            if "cache" in section.lower():
                assert section.startswith(("R12.", "R10.")), section[:40]  # the rule of scoring
        ref = support.reference(instance)
        assert not [p for p in ref["paths"] if p.startswith("cache/")]  # never scored, never listed
        assert "cache/" not in support.text(instance, "instruction.md")
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            for cached in sorted((workspace / "cache").glob("*")):
                cached.unlink()
            (workspace / "cache").rmdir()
            assert support.score(workspace, instance)["reward"] == 1  # missing: no effect


# ----------------------------------------------------------------------------- hidden dependents


def test_the_hidden_dependents_and_their_carriers_rotate_over_the_pairs() -> None:
    carriers_seen: set[str] = set()
    counts: set[int] = set()
    for pair in T2:
        f = _factors(support.render(3 * pair))
        names = spec.carriers(f)
        assert len(names) == f.tier.hidden_dependents and len(set(names)) == len(names)
        carriers_seen |= set(names)
        counts.add(len(names))
    assert carriers_seen == {"methods", "export", "readme"} and counts == {1, 2}


@pytest.mark.parametrize("pair", T2)
def test_every_hidden_dependent_is_outside_the_graph_but_found_by_its_values(pair: int) -> None:
    instance = support.render(3 * pair)
    f = _factors(instance)
    ref = support.reference(instance)
    hidden = set(spec.hidden_paths(f))
    graph = json.loads(support.text(instance, "environment/workspace/dependency_graph.json"))
    in_graph = {n for e in graph["edges"] for n in (e["from"], e["to"])}
    assert not hidden & in_graph  # the published graph does not list them (R13)
    true_edges = {tuple(e) for e in ref["design"]["graph"]["true"]}
    assert {e[1] for e in true_edges} >= hidden  # ... and the true graph does
    assert hidden <= set(ref["paths"])  # they are scored files, with expected facts
    with support.scratch() as root:
        after = support.solved(instance, root)
        before = support.workspace_bytes(instance)
        affected = [spec.INCLUDED, spec.TABLE, spec.STATS, spec.METADATA, *spec.DOCUMENTS]
        old: set[str] = set()
        for path in affected:
            if path in before:
                old |= tiers.number_literals(before[path].decode()) - tiers.number_literals(
                    (after / path).read_text(encoding="utf-8")
                )
        for path in sorted(hidden):
            shared = tiers.number_literals(before[path].decode()) & old
            assert len(shared) >= 2, (instance.name, path, sorted(shared))  # a search finds it
            assert (after / path).read_bytes() != before[path], path  # and the oracle updates it


@pytest.mark.parametrize("pair", T2[:6])
def test_a_hidden_dependent_left_stale_fails_with_a_stale_artifact(pair: int) -> None:
    instance = support.render(3 * pair)
    f = _factors(instance)
    for path in spec.hidden_paths(f):
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            (workspace / path).write_bytes(support.workspace_bytes(instance)[path])  # not updated
            result = support.score(workspace, instance)
            assert result["reward"] == 0 and not result["components"][path]["correct"], path
            assert result["metrics"]["stale_artifact_rate"] > 0
            assert result["metrics"]["correction_propagation_completeness"] < 1


def test_the_graph_says_that_it_is_not_complete_only_at_t2() -> None:
    for pair in (support.t1(5), support.t2(5)):
        instance = support.render(3 * pair)
        formats = support.text(instance, "environment/workspace/FORMATS.md")
        instruction = " ".join(support.text(instance, "instruction.md").split())
        t2 = _factors(instance).tier.name == "T2"
        assert ("## R13." in formats) == t2 and ("## R12." in formats) == t2
        assert ("not guaranteed to be complete" in instruction) == t2


# ----------------------------------------------------------------------------- the oracle and the prose


@pytest.mark.parametrize("pair", SMALL[:6])
def test_the_oracle_leaves_the_cache_as_it_found_it_and_changes_only_what_the_review_affects(
    pair: int,
) -> None:
    instance = support.render(3 * pair)
    ref = support.reference(instance)
    before = support.workspace_bytes(instance)
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        after = support.read_tree(workspace)
    assert after.keys() == before.keys()  # nothing added, nothing removed, no scratch file left
    changed = {path for path in after if after[path] != before[path]}
    assert not {p for p in changed if p.startswith("cache/")}  # the cache is as it was (stale)
    assert changed and changed <= set(
        ref["paths"]
    )  # every change is of a file that the check reads
    # and each of them is a file that the correction affects: its value changes with the world
    f = _factors(instance)
    from cascadebench.generate.engine import scorer

    scn, _ = scorer.load_hooks(ref)
    affected = {
        p
        for p, facts in scn.derive_expected(ref["world_truth"], f).items()
        if facts != scn.derive_expected(ref["world_obs"], f)[p]
    }
    assert changed == affected, (sorted(changed - affected), sorted(affected - changed))


@pytest.mark.parametrize("pair", [p for p in T2 if "methods" in TIER[p].carriers][:3])
def test_every_line_of_the_methods_note_that_is_not_a_claim_line_stays_as_it_is(pair: int) -> None:
    instance = support.render(3 * pair)
    path = spec.METHODS
    with support.scratch() as root:
        workspace = support.solved(instance, root)
        original = (workspace / path).read_text(encoding="utf-8")
        assert "- [claim:methods_n]" in original
        edits = {
            "heading": original.replace("# Methods note", "# Methods notes", 1),
            "sentence": original.replace(
                "The note is for planning only.", "The note is for planning.", 1
            ),
            "added line": original + "A reviewer's remark without a digit.\n",
            "blank line removed": original.replace("\n\n## Scope", "\n## Scope", 1),
        }
        for label, text in edits.items():
            assert text != original, label
            (workspace / path).write_text(text, encoding="utf-8")
            result = support.score(workspace, instance)
            assert result["reward"] == 0 and not result["components"][path]["correct"], label
        (workspace / path).write_text(original.replace("\n", "\r\n"), encoding="utf-8")
        assert (
            support.score(workspace, instance)["reward"] == 1
        )  # CRLF is a line ending, not a change
        (workspace / path).write_text(original, encoding="utf-8")
        assert support.score(workspace, instance)["reward"] == 1


# ----------------------------------------------------------------------------- the documented sizes


def _measured(master_name: str = "measure", master: int = 20261208) -> dict[str, dict[str, list]]:
    """Rows and task sizes (KiB) of the 54 instances of the 18 T2 pairs of the measurement seed of
    ``scripts/engine_t2_measure.py``, by rows class."""
    from cascadebench.generate import MasterSeed
    from cascadebench.generate.instance import render_instance

    seed = MasterSeed(master_name, master, public=True)
    out: dict[str, dict[str, list]] = {n: {"rows": [], "sizes": []} for n in ROWS}
    for j in range(18):
        for role in range(3):
            instance = render_instance(
                support.FAMILY, seed, 3 * support.t2(j) + role, support.CONFIG
            )
            ref = support.reference(instance)
            group = out[ref["factors"]["rows_class"]]
            group["sizes"].append(sum(len(item.content) for item in instance.files.values()) / 1024)
            if role == 0:
                group["rows"].append(len(ref["world_obs"]["tables"]["readings"]))
    return out


def test_the_documented_task_sizes_are_the_measured_ones() -> None:
    """M4-11: the size table of docs/ENGINE.md 12.2 is the one that ``scripts/engine_t2_measure.py``
    prints for the bytes of the cell: the rows, the median and the largest task of each rows class.
    Any change of a byte of a T2 task that moves a size by a KiB fails here until the table is
    measured again (the review found the table one version behind)."""
    import statistics

    docs = (support.ROOT / "docs" / "ENGINE.md").read_text(encoding="utf-8")
    table = docs.split("### 12.2 ", 1)[1].split("### 12.3 ", 1)[0]
    documented: dict[str, tuple[str, str, str, str]] = {}
    for line in table.splitlines():
        cells = [c.strip().replace(",", "") for c in line.strip().strip("|").split("|")]
        if cells and cells[0] in ROWS:
            low, high = re.fullmatch(r"(\d+) to (\d+)", cells[2]).groups()  # type: ignore[union-attr]
            median, largest = re.fullmatch(r"(\d+) \(max (\d+)\)", cells[4]).groups()  # type: ignore[union-attr]
            documented[cells[0]] = (low, high, median, largest)
    assert set(documented) == set(ROWS), documented
    for name, group in _measured().items():
        sizes = group["sizes"]
        measured = (
            str(min(group["rows"])),
            str(max(group["rows"])),
            f"{statistics.median(sizes):.0f}",
            f"{max(sizes):.0f}",
        )
        assert documented[name] == measured, (name, documented[name], measured)
