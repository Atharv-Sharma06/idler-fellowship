"""Source-level mutation runner. The pinned tree is read-only.

When invoked directly, stage each new defect in a fresh copy below the
supplied scratch directory and run all engine test files with fail-fast.
"""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "cascadebench/generate/"
MUTANTS = {
    "M01-window-last-exclusive": (
        "corrections/c1_invalid.py",
        'and plan["first"] <= r["session"] <= plan["last"]',
        'and plan["first"] <= r["session"] < plan["last"]',
    ),
    "M02-control-targets": (
        "corrections/c1_invalid.py",
        '"targets": [],\n            "ids":',
        '"targets": list(plan["targets"]),\n            "ids":',
    ),
    "M03-clean-control-statement": (
        "corrections/c1_invalid.py",
        '    if arm == "clean":\n        return (',
        '    if arm == "clean":\n        return statement(plan, f, arm="control")\n        return (',
    ),
    "M04-clean-observed-fault": (
        "engine/model.py",
        '{"correction": self.obs, "control": self.obs, "clean": self.w0}',
        '{"correction": self.obs, "control": self.obs, "clean": self.obs}',
    ),
    "M05-correction-observed-clean": (
        "engine/model.py",
        '{"correction": self.obs, "control": self.obs, "clean": self.w0}',
        '{"correction": self.w0, "control": self.obs, "clean": self.w0}',
    ),
    "M06-unaffected-byte-digest": (
        "engine/scorer.py",
        'return Parsed({("sha256",): kit_io.sha256_hex(content)})',
        'return Parsed({("sha256",): digest[path]})',
    ),
    "M07-geometry-tolerance-drift": (
        "scenarios/d1_growth_verify.py",
        "float(spec.GEOMETRY_TOLERANCE) +",
        "10 * float(spec.GEOMETRY_TOLERANCE) +",
    ),
    "M08-omit-excluded-claim": (
        "scenarios/d1_growth_verify.py",
        "if claim.document == document and claim_id in claims",
        'if claim.document == document and claim_id in claims and claim_id != "growth_excluded"',
    ),
    "M09-round-mean-before-variance": (
        "scenarios/d1_growth_verify.py",
        "mean = Fraction(sum(values), n)",
        "mean = round(Fraction(sum(values), n))",
    ),
    "M10-ignore-stale-facts": (
        "families/pipeline_kit_score.py",
        '"stale": bool(stale),',
        '"stale": False,',
    ),
    "M11-wrong-affected-denominator": (
        "families/pipeline_kit_score.py",
        'sum(components[p]["correct"] for p in affected), len(affected)',
        'sum(components[p]["correct"] for p in affected), len(downstream)',
    ),
    "M12-wrong-flags-metric": (
        "corrections/c1_invalid_verify.py",
        'if not row["valid"]}',
        'if row["valid"]}',
    ),
    "M13-raw-integrity-always-true": (
        "engine/scorer.py",
        "    inputs_intact = _inputs_intact(cor, parsed, baseline, editable)\n",
        "    inputs_intact = True\n",
    ),
    "M14-omit-review-id-from-exact-facts": (
        "scenarios/d1_growth_verify.py",
        'w["constants"]["metadata.json#review_id"] if ids else None',
        "None",
    ),
    "M15-break-transitive-reachability": (
        "engine/layers.py",
        "                stack.append(child)\n",
        "                pass  # intentionally lose the second hop\n",
    ),
    "M16-misreport-matched-pair": (
        "engine/cell.py",
        """"matched_pair": f"{self.slug}-{params['pair']}",""",
        """"matched_pair": f"{self.slug}-{params['pair']}-{arm}",""",
    ),
    "M17-metadata-cache-placeholder": (
        "engine/cell.py",
        '"cache_key": f.tier.cache_key,',
        '"cache_key": "undisclosed",',
    ),
    "M18-missing-baseline-validation": (
        "engine/cell.py",
        "if self.correction.apply(obs, plan) != truth:",
        "if False:",
    ),
}


def source_defect(copy, mutation):
    relative, before, after = mutation
    target = copy / PREFIX / relative
    contents = target.read_text()
    assert contents.count(before) == 1, (relative, before)
    target.write_text(contents.replace(before, after, 1))


@pytest.mark.parametrize("mutation", MUTANTS.values(), ids=MUTANTS.keys())
def test_mutant_definition_matches_one_source_site(mutation):
    relative, before, after = mutation
    source = (ROOT / "src" / PREFIX / relative).read_text()
    if before not in source:
        pytest.skip("mutation site changed after the reviewed snapshot")
    assert source.count(before) == 1
    compile(source.replace(before, after), relative, "exec")


def run_mutants(scratch, selected):
    def trial(name):
        job = scratch / name
        source = job / "src"
        shutil.copytree(ROOT / "src", source, ignore=shutil.ignore_patterns("__pycache__"))
        source_defect(source, MUTANTS[name])
        first = ROOT / "tests/generate/test_engine_determinism.py"
        tests = [first, *(p for p in sorted(first.parent.glob("test_engine_*.py")) if p != first)]
        env = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
        check = subprocess.run(
            [sys.executable, "-c", "import cascadebench; print(cascadebench.__file__)"],
            cwd=job,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert str(source) in check.stdout
        with (job / "pytest.log").open("w") as log:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-xq",
                    "-p",
                    "no:cacheprovider",
                    "--basetemp",
                    str(job / "pytest"),
                    *map(str, tests),
                ],
                cwd=job,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
            )
        evidence = (job / "pytest.log").read_text()
        outcome = (
            "survived"
            if result.returncode == 0
            else "killed"
            if result.returncode == 1
            else "error"
        )
        reason = next((line for line in evidence.splitlines() if line.startswith("FAILED ")), "")
        return f"{name} {outcome} {reason}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        for evidence in pool.map(trial, selected):
            print(evidence, flush=True)


if __name__ == "__main__":
    run_mutants(Path(sys.argv[1]).resolve(), sys.argv[2:] or MUTANTS)
