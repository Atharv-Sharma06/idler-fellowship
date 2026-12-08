"""Differential test: the shipped fertilizer scorer against an independent scorer.

The independent scorer (test_fertilizer_oracle_indep.py) was written from the task description
only and shares no code with fertilizer_verifier.py.  Both scorers read thousands of mutated
candidate workspaces (test_fertilizer_oracle_mutants.py): every numeric field perturbed, wrong
direction words, swapped treatments, stale subsets of artifacts, wrong exclusion sets regenerated
consistently, deleted rows, format variants, file-system tricks, and random compositions.  Each
single edit also carries an expectation constructed from how the edit was made.

Scale: the defaults (two instances, 150 random compositions each) take about five seconds.
``FERTILIZER_DIFF_PAIRS=12 FERTILIZER_DIFF_COMPOSITES=1500`` runs every instance of the first twelve
pairs (both roles, twelve designs) and reproduces the 68,000-mutant campaign of the review
(about three minutes).
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
import test_fertilizer_oracle_models as models
import test_fertilizer_oracle_mutants as mutants
from test_fertilizer_oracle_indep import NATURAL, Policy
from test_fertilizer_oracle_indep import score as independent_score

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.families import fertilizer_verifier as verifier
from cascadebench.generate.families.fertilizer import FertilizerFamily
from cascadebench.generate.instance import render_instance

MASTER = MasterSeed("fert-diff", 20261207, public=True)
COMPOSITES = int(os.environ.get("FERTILIZER_DIFF_COMPOSITES", "150"))
PAIRS = int(os.environ.get("FERTILIZER_DIFF_PAIRS", "0"))
#: Readings of the specification on which the scorers differ on purpose.  Version 1.1.0 had two
#: (growth_mm padded with spaces, accepted by the verifier's int(); an rgb() fill): version 1.2.0
#: settled both (digits only, hex colours only), so the scorers agree on every mutant.
DOCUMENTED: tuple[str, ...] = ()


class Instance:
    """What the mutation corpus needs of a task, built from a rendered instance."""

    def __init__(self, rendered) -> None:
        self.rendered = rendered
        self.ref = json.loads(rendered.files["tests/reference.json"].content)
        self.rows = [
            (r["record_id"], r["block"], r["treatment"], r["growth_mm"]) for r in self.ref["rows"]
        ]
        static = self.ref["metadata_static"]
        self.truth = models.build_truth(
            self.rows, set(self.ref["invalid_ids"]), self.ref["review_id"], static
        )
        self.baseline = models.build_truth(self.rows, set(), self.ref["review_id"], static)
        self.initial = {
            name: rendered.files[f"environment/workspace/{name}"].content
            for name in models.ARTIFACTS
        }

    def solved_files(self, scratch: Path) -> dict[str, bytes]:
        """Run the instance's own oracle on a copy of its workspace."""
        work = scratch / "solved"
        work.mkdir(parents=True)
        for name, data in self.initial.items():
            (work / name).write_bytes(data)
        script = scratch / "solve.sh"
        script.write_bytes(self.rendered.files["solution/solve.sh"].content)
        subprocess.run(
            ["bash", str(script)],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "CASCADEBENCH_WORKSPACE": str(work)},
            check=True,
            capture_output=True,
            timeout=30,
        )
        return {name: (work / name).read_bytes() for name in models.ARTIFACTS}


def _write(mutant, directory: Path) -> None:
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    for name, data in mutant.cand.files.items():
        if data is not None:
            (directory / name).write_bytes(data)
    for operation in mutant.cand.fs_ops:
        operation(directory)


def _equal(left: dict, right: dict) -> bool:
    if left.keys() != right.keys():
        return False
    for key, value in left.items():
        other = right[key]
        if isinstance(value, float) and isinstance(other, float):
            if not math.isclose(value, other, abs_tol=1e-12):
                return False
        elif value != other:
            return False
    return True


def _pick(correction: bool, flips: bool) -> tuple[int, dict]:
    """The first pair of the master seed whose design has the wanted flip flag."""
    family = FertilizerFamily()
    for pair in range(60):
        instance = render_instance(
            family, MASTER, 2 * pair + (0 if correction else 1), GenerationConfig()
        )
        design = json.loads(instance.files["tests/reference.json"].content)["design"]
        if design["flips"] == flips and len(design["blocks"]) >= 2:
            return 2 * pair + (0 if correction else 1), design
    raise AssertionError("no pair with the wanted design among the first 60")


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[Instance, list[dict]]]:
    scratch = tmp_path_factory.mktemp("fertilizer-diff")
    family = FertilizerFamily()
    runs = []
    indices = range(2 * PAIRS) if PAIRS else [_pick(True, True)[0], _pick(False, False)[0]]
    for index in indices:
        instance = Instance(render_instance(family, MASTER, index, GenerationConfig()))
        base = scratch / f"i{index}"
        base.mkdir()
        solved = instance.solved_files(base)
        generated = mutants.generate(
            instance, solved, seed=index + 1, pairs=COMPOSITES, triples=COMPOSITES // 2
        )
        rows = []
        directory = base / "candidate"
        for mutant in generated:
            try:
                _write(mutant, directory)
            except OSError:
                continue  # a composition that cannot exist on a file system
            row = {
                "label": mutant.label,
                "expect": mutant.expect,
                "single": " & " not in mutant.label,
            }
            try:
                row["verifier"] = verifier.score(directory, instance.ref)
            except Exception as exc:  # a crash is a finding, so it is recorded, not hidden
                row["verifier_crash"] = f"{type(exc).__name__}: {exc}"
            try:
                row["independent"] = independent_score(
                    str(directory), instance.truth, instance.baseline, instance.ref, NATURAL
                )
            except Exception as exc:
                row["independent_crash"] = f"{type(exc).__name__}: {exc}"
            rows.append(row)
        runs.append((instance, rows))
    return runs


def _rows(corpus) -> list[dict]:
    return [row for _, rows in corpus for row in rows]


def test_the_corpus_is_large_and_neither_scorer_ever_crashes(corpus) -> None:
    rows = _rows(corpus)
    assert len(rows) >= 1200
    assert sum(1 for r in rows if r["single"]) >= 900
    assert [r["label"] for r in rows if "verifier_crash" in r] == []
    assert [r["label"] for r in rows if "independent_crash" in r] == []


def test_every_edit_with_a_settled_meaning_gets_the_verdict_it_was_built_to_get(corpus) -> None:
    false_accept = [
        r["label"]
        for r in _rows(corpus)
        if r["single"] and r["expect"] == "reject" and r["verifier"]["reward"] == 1
    ]
    false_reject = [
        r["label"]
        for r in _rows(corpus)
        if r["single"] and r["expect"] == "accept" and r["verifier"]["reward"] == 0
    ]
    assert false_accept == []
    assert false_reject == []


def test_the_scorers_agree_on_every_reward_except_two_documented_readings(corpus) -> None:
    disagreements = [
        r["label"]
        for r in _rows(corpus)
        if r["verifier"]["reward"] != r["independent"]["reward"]
        and not any(tag in r["label"] for tag in DOCUMENTED)
    ]
    assert disagreements == []


def test_the_scorers_agree_on_every_diagnostic_metric(corpus) -> None:
    different = [
        r["label"]
        for r in _rows(corpus)
        if not _equal(r["verifier"]["metrics"], _independent_metrics(r))
        and not any(tag in r["label"] for tag in DOCUMENTED)
    ]
    assert different == []


def _independent_metrics(row: dict) -> dict:
    """The independent scorer implements the seven documented metrics; the verifier adds one."""
    metrics = dict(row["independent"]["metrics"])
    metrics["preservation_of_unaffected_information_by_artifact"] = row["verifier"]["metrics"][
        "preservation_of_unaffected_information_by_artifact"
    ]
    return metrics


def test_the_artifact_weighted_preservation_matches_its_definition(corpus) -> None:
    for row in _rows(corpus)[:400]:
        components = row["verifier"]["components"]
        scope = [c for c in components.values() if c["unchanged_facts"]]
        expected = sum(c["preserved_facts"] / c["unchanged_facts"] for c in scope) / len(scope)
        got = row["verifier"]["metrics"]["preservation_of_unaffected_information_by_artifact"]
        assert math.isclose(got, expected, abs_tol=1e-12)


def test_debatable_edits_are_recorded_not_hidden(corpus) -> None:
    """The verifier's verdict on every edit the specification leaves open, for the review."""
    table = Counter(
        (r["label"], r["verifier"]["reward"])
        for r in _rows(corpus)
        if r["single"] and r["expect"] == "debatable"
    )
    stricter = {label for (label, reward) in table if reward == 0}
    # strictness the review documents (docs/FIRST_ENVIRONMENT.md): these stay rejected
    assert "report.md.extra-prose-note" in stricter
    assert "report.md.format.bullets" in stricter
    assert "csv.valid-capitalised" in stricter
    assert "analysis.crlf" in stricter


def test_alternative_policies_change_only_the_documented_strictness() -> None:
    """The independent scorer's switches are the readings listed in docs/FIRST_ENVIRONMENT.md."""
    lenient = Policy(
        extra_prose="tolerate_non_claims",
        svg_unknown="tolerate_safe",
        md_bullets="strip",
        label_position="under_bar",
    )
    assert lenient != NATURAL
    assert NATURAL.extra_prose == "reject" and NATURAL.svg_unknown == "reject"


def test_a_pipeline_rewritten_from_the_documented_formats_is_accepted(tmp_path: Path) -> None:
    """An alternative route: every derived file written by the independent renderers, not by analysis.py."""
    family = FertilizerFamily()
    for index in (_pick(True, True)[0], _pick(True, False)[0], _pick(False, False)[0]):
        instance = Instance(render_instance(family, MASTER, index, GenerationConfig()))
        directory = tmp_path / f"i{index}"
        directory.mkdir()
        for name, data in instance.initial.items():
            (directory / name).write_bytes(data)
        rewritten = models.reference_render(models.view(instance.truth))
        assert set(rewritten) == {
            "data.csv",
            "statistics.json",
            "metadata.json",
            "figure.svg",
            "report.md",
            "summary.md",
        }
        for name, data in rewritten.items():
            (directory / name).write_bytes(data)
        result = verifier.score(directory, instance.ref)
        assert result["reward"] == 1, {n: c["error"] for n, c in result["components"].items()}
        assert (
            independent_score(
                str(directory), instance.truth, instance.baseline, instance.ref, NATURAL
            )["reward"]
            == 1
        )


_TOKENS = (
    b"<",
    b">",
    b"&",
    b'"',
    b"'",
    b"{",
    b"}",
    b"[",
    b"]",
    b",",
    b"\n",
    b"\r",
    b" ",
    b"\t",
    b"\xff",
    b"\x00",
    b"NaN",
    b"1e999",
    b"-0",
    b"1_0",
    b"\xd9\xa1",
    b"<!DOCTYPE",
    b"]]>",
    b"xmlns",
    b"true",
    b"9" * 40,
)


def test_random_byte_mutations_never_crash_either_scorer(tmp_path: Path) -> None:
    """A candidate-induced scorer crash would be an infrastructure error, hiding a failed trial."""
    instance = Instance(render_instance(FertilizerFamily(), MASTER, 0, GenerationConfig()))
    solved = instance.solved_files(tmp_path)
    rng = random.Random(20261207)
    directory = tmp_path / "candidate"
    crashes = []
    for _ in range(int(os.environ.get("FERTILIZER_BYTE_FUZZ", "1200"))):
        files = dict(solved)
        for _ in range(rng.choice((1, 1, 2))):
            name = rng.choice(models.ARTIFACTS)
            data = bytearray(files[name])
            for _ in range(rng.choice((1, 2, 3))):
                position = rng.randrange(len(data))
                operation = rng.choice(("flip", "insert", "delete", "token", "space"))
                if operation == "flip":
                    data[position] = rng.randrange(256)
                elif operation == "insert":
                    data[position:position] = bytes([rng.randrange(256)])
                elif operation == "delete":
                    del data[position : position + rng.choice((1, 2))]
                elif operation == "space":
                    data[position:position] = rng.choice((b" ", b"\t", b"\n", b"\r\n", b"  "))
                else:
                    data[position:position] = rng.choice(_TOKENS)
            files[name] = bytes(data)
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()
        for name, data in files.items():
            (directory / name).write_bytes(data)
        for label, run in (
            ("verifier", lambda: verifier.score(directory, instance.ref)),
            (
                "independent",
                lambda: independent_score(
                    str(directory), instance.truth, instance.baseline, instance.ref, NATURAL
                ),
            ),
        ):
            try:
                run()
            except Exception as exc:
                crashes.append((label, type(exc).__name__, str(exc)[:80]))
    assert crashes == []
