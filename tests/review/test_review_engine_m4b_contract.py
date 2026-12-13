"""Independent expectations for T2's science and carrier contract."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pytest
from test_review_engine_m4b_exchange import FAMILY, built_pair

from cascadebench.generate import GenerationConfig, MasterSeed, render_instance
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.scenarios import d1_growth as scenario

SEED = MasterSeed("m4b-carriers", 6718099643, public=True)
CARRIER_FILES = {
    "export": "exports/collaborator_growth.csv",
    "methods": "docs/methods_note.md",
    "readme": "README.md",
}


def carrier_counts(tasks):
    counts = defaultdict(Counter)
    denominators = Counter()
    for metadata, carriers in tasks:
        factors = [
            (factor, metadata[factor])
            for factor in (
                "dependency_depth",
                "branches",
                "correction_form",
                "rows_class",
                "cache_key",
                "hidden_dependents",
            )
        ]
        for cell in [("all", "all"), *factors]:
            counts[cell].update(carriers)
            denominators[cell] += 1
    return {
        cell: (denominators[cell], *(counts[cell][name] for name in CARRIER_FILES))
        for cell in counts
    }


def test_carrier_balance_in_a_fresh_cycle():
    tasks = []
    for j in range(18):
        item = render_instance(FAMILY, SEED, 9 * j + 3, GenerationConfig())
        prefix = "environment/workspace/"
        baseline = {
            name.removeprefix(prefix): entry.content
            for name, entry in item.files.items()
            if name.startswith(prefix)
        }
        ref = json.loads(item.files["tests/reference.json"].content)
        graph = json.loads(baseline["dependency_graph.json"])
        linked = {edge["to"] for edge in (graph if isinstance(graph, list) else graph["edges"])}
        carriers = {
            name
            for name, path in CARRIER_FILES.items()
            if path in baseline and (name != "readme" or b"n_valid:" in baseline[path])
        }
        assert carriers
        assert {CARRIER_FILES[name] for name in carriers}.isdisjoint(linked)
        assert all(
            CARRIER_FILES[name] in item.files["instruction.md"].content.decode()
            for name in carriers
        )
        tasks.append((ref["factors"], carriers))
    counts = carrier_counts(tasks)
    assert counts["all", "all"] == (18, 9, 9, 9)
    for (name, _), (_, *carriers) in counts.items():
        assert max(carriers) - min(carriers) <= (1 if name == "correction_form" else 0)


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4b-03 Growth headline leaves the comparator of 'grew most' implicit",
)
def test_headline_clearly_limits_the_leader_comparison_when_control_is_highest():
    examples = []
    for j in range(24):
        pair, f, built = built_pair(6718099679, "T2", j)
        if f.depth < 5:
            continue
        context = {"pair": pair, "review_id": built.plan["review_id"], "arm": "correction"}
        after = scenario.render(built.truth, f, context)
        stats = json.loads(after["results/growth_stats.json"])
        if all(c["direction"] == "lower" for c in stats["contrasts"].values()):
            examples.append(
                next(
                    line
                    for line in after["docs/abstract.md"].splitlines()
                    if line.startswith("- [claim:headline_growth]")
                )
            )
            break
    assert examples
    assert re.search(r"(?:among|of) (?:the |both )?(?:two )?fertilizers", examples[0], re.I), (
        examples
    )


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4b-08 the tracked engine release should have a current status"
)
def test_readme_release_status_describes_committed_cell():
    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text()
    engine = next(line for line in readme.splitlines() if line.startswith("| Engine for 24 cells"))
    assert CELL.version in engine
    assert "uncommitted" not in engine


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4b-09 byte-only changes and value preservation are distinct"
)
def test_metrics_describe_no_change_arm_comment(tmp_path):
    from test_review_engine_m4_contract import generated

    from cascadebench.generate.engine.scorer import score_instance

    candidate, reference = generated(1, tmp_path)
    config = candidate / "config/analysis.toml"
    config.write_bytes(config.read_bytes() + b"\n# A byte-only edit\n")
    scored = score_instance(candidate, reference)
    assert scored["reward"] == 0
    metrics = scored["metrics"]
    assert metrics["unnecessary_modified_artifacts"] == 1
    assert metrics["preservation_of_unaffected_information"] == 1
    assert metrics["preservation_of_unaffected_information_by_artifact"] == 1
    text = (Path(__file__).resolve().parents[2] / "docs/METRICS.md").read_text()
    assert "a changed comment of the configuration shows in the preservation figures" not in text


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4b-10 unpaired Fisher test pools correlated carrier outcomes"
)
def test_calibration_document_does_not_use_unpaired_fisher_for_overlapping_carriers():
    document = (Path(__file__).resolve().parents[2] / "docs/ENGINE.md").read_text()
    comparisons = [
        paragraph
        for paragraph in document.split("\n\n")
        if "README against the two others" in paragraph
    ]
    assert all("Fisher exact" not in paragraph for paragraph in comparisons)
