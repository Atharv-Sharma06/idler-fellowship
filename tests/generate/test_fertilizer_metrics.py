"""docs/METRICS.md: every worked example is recomputed from the documented formulas.

The recomputation uses the independent parsers of test_fertilizer_oracle_indep.py and takes the
expected answer from what the instance's own oracle writes, so it shares nothing with the scorer's
fact comparison.  The numbers printed in docs/METRICS.md must equal the live scorer output.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path

import pytest
from test_fertilizer_oracle_indep import (
    NATURAL,
    PARSERS,
    Reject,
    facts_match,
    read_artifact,
    same,
)

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.families import fertilizer_analysis as analysis
from cascadebench.generate.families import fertilizer_verifier as verifier
from cascadebench.generate.families.fertilizer import FertilizerFamily
from cascadebench.generate.instance import render_instance

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "METRICS.md"
MASTER = MasterSeed("docs", 20261207, public=True)
ARTIFACTS = tuple(PARSERS)
DOWNSTREAM = ("statistics.json", "figure.svg", "report.md", "summary.md", "metadata.json")
CORRECTION, CONTROL = 4, 5  # one matched pair of the master seed above
METRIC_KEYS = (
    "correction_propagation_completeness",
    "downstream_artifact_correctness",
    "stale_artifact_rate",
    "unnecessary_modification_rate",
    "unnecessary_modified_artifacts",
    "preservation_of_unaffected_information",
    "preservation_of_unaffected_information_by_artifact",
    "raw_data_integrity",
    "scientific_conclusion_correctness",
    "end_to_end_workflow_consistency",
)


def _run(script: bytes, workspace: Path, scratch: Path) -> None:
    path = scratch / "script.sh"
    path.write_bytes(script)
    subprocess.run(
        ["bash", str(path)],
        env={
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C.UTF-8",
            "CASCADEBENCH_WORKSPACE": str(workspace),
        },
        check=True,
        capture_output=True,
        timeout=30,
    )


def _workspace(instance, root: Path) -> Path:
    root.mkdir(parents=True)
    for path, spec in instance.files.items():
        if path.startswith("environment/workspace/"):
            (root / path.rsplit("/", 1)[1]).write_bytes(spec.content)
    return root


def _parse(directory: Path, name: str) -> dict | None:
    try:
        return PARSERS[name](read_artifact(directory, name), NATURAL)
    except (Reject, OSError):
        return None


def _raw_data_intact(parsed: dict) -> bool:
    """Every cell of the register but ``valid`` is as shipped, and no row came or went."""
    if parsed["candidate"] is None:
        return False
    cells = lambda facts: {k: v for k, v in facts.items() if k[1] != "valid"}  # noqa: E731
    return cells(parsed["candidate"]) == cells(parsed["initial"])


def recompute(candidate: Path, initial: Path, oracle: Path, reference: dict) -> dict:
    """The diagnostic metrics from the definitions in docs/METRICS.md, section 3."""
    facts = {
        name: {
            label: _parse(directory, name)
            for label, directory in (
                ("candidate", candidate),
                ("initial", initial),
                ("oracle", oracle),
            )
        }
        for name in ARTIFACTS
    }
    exact, affected, stale, unnecessary, preserved, unchanged = {}, {}, {}, {}, {}, {}
    for name, parsed in facts.items():
        cand, before, want = parsed["candidate"], parsed["initial"], parsed["oracle"]
        exact[name] = cand is not None and facts_match(name, cand, want, NATURAL)
        keys = before.keys() | want.keys()
        same_keys = {
            k
            for k in keys
            if k in before and k in want and same(name, k, before[k], want[k], NATURAL)
        }
        changed = keys - same_keys
        affected[name] = bool(changed)
        got = cand or {}
        stale[name] = any(
            k in before
            and k in got
            and same(name, k, got[k], before[k], NATURAL)
            and not (k in want and same(name, k, got[k], want[k], NATURAL))
            for k in changed
        )
        kept = [k for k in same_keys if k in got and same(name, k, got[k], want[k], NATURAL)]
        unchanged[name], preserved[name] = len(same_keys), len(kept)
        unnecessary[name] = len(kept) < len(same_keys) or bool(got.keys() - keys)

    def ratio(numerator: int, denominator: int):
        return numerator / denominator if denominator else None

    hit = [n for n in DOWNSTREAM if affected[n]]
    scope = [n for n in ARTIFACTS if unchanged[n]]
    conclusions = [
        ("report.md", ("claims", t, "direction")) for t in ("fertilizer_a", "fertilizer_b")
    ]
    conclusions += [("summary.md", ("claims", t)) for t in ("fertilizer_a", "fertilizer_b")]
    right = sum(
        1
        for name, key in conclusions
        if facts[name]["candidate"]
        and key in facts[name]["candidate"]
        and facts[name]["candidate"][key] == facts[name]["oracle"][key]
    )
    # end-to-end consistency: the candidate's downstream files are what the documented analysis
    # derives from the candidate's own data.csv (and analysis.py is the trusted one)
    consistent = False
    if exact["analysis.py"]:
        try:
            with (candidate / "data.csv").open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            rebuilt = analysis.derive_artifacts(
                rows, reference["metadata_static"], reference["review_id"]
            )
            scratch = candidate.parent / f"{candidate.name}-rebuilt"
            scratch.mkdir(exist_ok=True)
            for name, text in rebuilt.items():
                (scratch / name).write_text(text, encoding="utf-8")
            consistent = all(
                (got := _parse(candidate, name)) is not None
                and facts_match(name, got, _parse(scratch, name), NATURAL)
                for name in DOWNSTREAM
            )
        except (ValueError, KeyError, ZeroDivisionError, OSError):
            consistent = False
    return {
        "reward": int(all(exact.values())),
        "metrics": {
            "correction_propagation_completeness": ratio(sum(exact[n] for n in hit), len(hit)),
            "downstream_artifact_correctness": ratio(sum(exact[n] for n in DOWNSTREAM), 5),
            "stale_artifact_rate": ratio(sum(stale[n] for n in hit), len(hit)),
            "unnecessary_modification_rate": ratio(sum(unnecessary[n] for n in scope), len(scope)),
            "unnecessary_modified_artifacts": sum(unnecessary[n] for n in scope),
            "preservation_of_unaffected_information": ratio(
                sum(preserved[n] for n in scope), sum(unchanged[n] for n in scope)
            ),
            "preservation_of_unaffected_information_by_artifact": (
                sum(preserved[n] / unchanged[n] for n in scope) / len(scope) if scope else None
            ),
            "raw_data_integrity": _raw_data_intact(facts["data.csv"]),
            "scientific_conclusion_correctness": ratio(right, 4),
            "end_to_end_workflow_consistency": consistent,
        },
    }


def worked_example(root: Path) -> dict:
    """Every scenario of docs/METRICS.md: label -> reward and metrics from the live scorer."""
    family = FertilizerFamily()
    out: dict[str, dict] = {}
    for index, role in ((CORRECTION, "correction"), (CONTROL, "control")):
        instance = render_instance(family, MASTER, index, GenerationConfig())
        reference = json.loads(instance.files["tests/reference.json"].content)
        base = root / role
        base.mkdir()
        initial = _workspace(instance, base / "initial")
        oracle = _workspace(instance, base / "oracle")
        _run(instance.files["solution/solve.sh"].content, oracle, base)
        scripts = {"nop": None, "oracle": instance.files["solution/solve.sh"].content}
        scripts.update(
            {
                path.removesuffix(".sh"): spec.content
                for path, spec in sorted(instance.controls.items())
            }
        )
        for label, script in scripts.items():
            candidate = _workspace(instance, base / f"c-{label}")
            if script is not None:
                _run(script, candidate, base)
            result = verifier.score(candidate, reference)
            again = recompute(candidate, initial, oracle, reference)
            assert again["reward"] == result["reward"], (role, label)
            out[f"{role}/{label}"] = {
                "reward": result["reward"],
                "metrics": {k: result["metrics"][k] for k in METRIC_KEYS},
                "recomputed": again["metrics"],
            }
    return out


def _round(value):
    return round(value, 4) if isinstance(value, float) else value


@pytest.fixture(scope="module")
def example(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return worked_example(tmp_path_factory.mktemp("fertilizer-metrics"))


def test_every_metric_equals_its_documented_formula_on_every_scenario(example: dict) -> None:
    assert len(example) == 23
    for label, row in example.items():
        for key in METRIC_KEYS:
            got, want = row["metrics"][key], row["recomputed"][key]
            if isinstance(got, float) and isinstance(want, float):
                assert got == pytest.approx(want, abs=1e-12), (label, key)
            else:
                assert got == want, (label, key, got, want)


def test_the_documented_scenarios_have_the_documented_meaning(example: dict) -> None:
    assert example["correction/oracle"]["reward"] == 1
    assert example["correction/nop"]["reward"] == 0
    assert example["control/nop"]["reward"] == 1
    assert example["control/over-correction"]["reward"] == 0
    nop = example["correction/nop"]["metrics"]
    assert nop["correction_propagation_completeness"] == 0.0 and nop["stale_artifact_rate"] == 1.0
    assert nop["end_to_end_workflow_consistency"] is True  # stale, but consistent with itself
    for label, row in example.items():
        if label.startswith("control/"):  # no artifact is affected: undefined, never 0
            assert row["metrics"]["correction_propagation_completeness"] is None
            assert row["metrics"]["stale_artifact_rate"] is None
        else:
            assert row["metrics"]["correction_propagation_completeness"] is not None


def _documented() -> dict:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(
        r"<!-- worked-example:begin -->\s*```json\n(.*?)\n```\s*<!-- worked-example:end -->",
        text,
        re.DOTALL,
    )
    assert match, "docs/METRICS.md has no worked-example block"
    return json.loads(match.group(1))


def test_docs_metrics_md_prints_the_live_scorer_output(example: dict) -> None:
    documented = _documented()
    live = {
        label: {
            "reward": row["reward"],
            "metrics": {k: _round(v) for k, v in row["metrics"].items()},
        }
        for label, row in example.items()
    }
    assert documented == live
