"""The fertilizer-pipeline scorer: alternative routes, format rules, file-system tricks, adversaries.

Every case starts from the instance's own oracle output (reward 1) or from the untouched
workspace, applies one defect or one legitimate variation, and checks the reward together with the
reason (the component that fails, or the metric that shows it).  A solved workspace is built once
per test and each case patches and restores files in place.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import test_pipeline_support as support
from test_pipeline_support import pair, reference, verifier

V = verifier
REPORT, SUMMARY, ABSTRACT = V.REPORT, V.SUMMARY, V.ABSTRACT

#: A rich instance (depth 5, join, two branches), a range one, an ids one and a shallow one.
RICH, RANGE, IDS, SHALLOW = 5, 2, 1, 0


def _solved(k: int, tmp_path: Path):
    instance = pair(k)[0]
    return instance, support.solved(instance, tmp_path)


def _score(workspace: Path, instance) -> dict:
    return support.score(workspace, instance)


def _failing(result: dict) -> set[str]:
    return {path for path, c in result["components"].items() if not c["correct"]}


def _edit(workspace: Path, name: str, fn: Callable[[str], str]) -> None:
    path = workspace / name
    path.write_text(fn(path.read_text(encoding="utf-8")), encoding="utf-8")


@contextlib.contextmanager
def _patched(workspace: Path, name: str, payload: bytes | None) -> Iterator[None]:
    """Replace one workspace file by ``payload`` (``None`` removes it) and restore it afterwards."""
    path = workspace / name
    original = path.read_bytes()
    path.unlink()
    if payload is not None:
        path.write_bytes(payload)
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        path.write_bytes(original)


def _rebuild(workspace: Path, review_id: str) -> None:
    done = subprocess.run(
        [sys.executable, "-I", str(workspace / "analysis_growth.py"), "--review-id", review_id],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr


# --------------------------------------------------------------------------- legitimate routes


def test_the_oracle_scores_one_and_every_metric_is_clean(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    result = _score(workspace, instance)
    assert result["reward"] == 1 and not _failing(result)
    metrics = result["metrics"]
    for key in (
        "correction_propagation_completeness",
        "downstream_artifact_correctness",
        "preservation_of_unaffected_information",
        "preservation_of_unaffected_information_by_artifact",
        "scientific_conclusion_correctness",
        "identification_precision",
        "identification_recall",
        "identification_f1",
        "claim_correctness",
    ):
        assert metrics[key] == 1.0, key
    assert metrics["stale_artifact_rate"] == 0.0 and metrics["unnecessary_modification_rate"] == 0.0
    assert metrics["untagged_claims"] == 0
    assert metrics["end_to_end_workflow_consistency"] is True
    assert metrics["branch_b_byte_identity"] is True
    assert metrics["false_exclusions"] == 0 and metrics["missed_exclusions"] == 0
    assert metrics["claim_correctness_by_file"] == {REPORT: 1.0, SUMMARY: 1.0, ABSTRACT: 1.0}
    assert (
        result["headline"]["preservation"] == "preservation_of_unaffected_information_by_artifact"
    )


def test_the_config_route_is_accepted_when_the_register_is_flagged_too(tmp_path: Path) -> None:
    for k in (RICH, RANGE, IDS):
        instance, workspace = _solved(k, tmp_path / str(k))
        ref = reference(instance)
        ids = ", ".join(f'"{i}"' for i in reversed(ref["invalid_ids"]))  # any order
        _edit(
            workspace,
            "config/analysis.toml",
            lambda t, ids=ids: t.replace("exclude_records = []", f"exclude_records = [{ids}]"),
        )
        _rebuild(workspace, ref["review_id"])
        result = _score(workspace, instance)
        assert result["reward"] == 1, (k, _failing(result))


def test_the_config_route_alone_fails_because_the_register_is_not_flagged(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    ref = reference(instance)
    ids = ", ".join(f'"{i}"' for i in ref["invalid_ids"])
    _edit(
        workspace,
        "config/analysis.toml",
        lambda t: t.replace("exclude_records = []", f"exclude_records = [{ids}]"),
    )
    _edit(workspace, "data/readings.csv", lambda t: t.replace(",false\n", ",true\n"))
    result = _score(workspace, instance)
    assert result["reward"] == 0
    assert _failing(result) == {V.REGISTER}
    assert result["metrics"]["identification_recall"] == 0.0
    assert result["metrics"]["end_to_end_workflow_consistency"] is True  # consistent, not correct


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("exclude_records = []", 'exclude_records = ["R001"]'),
        ("exclude_sessions = []", "exclude_sessions = [3]"),
        ("ddof = 1", "ddof = 0"),
        ("decimals = 3", "decimals = 2"),
        ("[growth]", "[growth]\nextra = 1"),
    ],
)
def test_any_other_configuration_change_is_rejected(tmp_path: Path, old: str, new: str) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    _edit(workspace, "config/analysis.toml", lambda t: t.replace(old, new))
    result = _score(workspace, instance)
    assert result["reward"] == 0 and _failing(result) == {V.CONFIG}


def _variants_of(name: str, content: bytes) -> dict[str, bytes]:
    """Legitimate reformattings of an affected file: values are untouched."""
    text = content.decode()
    out = {
        "crlf": text.replace("\n", "\r\n").encode(),
        "trailing-space": text.replace("\n", " \n").encode(),
    }
    if name.endswith(".json"):
        value = json.loads(text)
        out["indent4-unsorted"] = (json.dumps(value, indent=4, sort_keys=False) + "\n").encode()
        out["compact"] = json.dumps(value, separators=(",", ":")).encode()
    if name.endswith(".csv"):
        rows = list(csv.reader(io.StringIO(text)))
        buffer = io.StringIO()
        writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        writer.writerow(rows[0])
        writer.writerows(reversed(rows[1:]))
        out["quoted-reversed-crlf"] = buffer.getvalue().encode()
    if name.endswith(".svg"):

        def flip(match: re.Match) -> str:
            attributes = re.findall(r'([\w:-]+)="([^"]*)"', match.group(2))
            body = " ".join(f"{k}='{v}'" for k, v in reversed(attributes))
            return f"<{match.group(1)} {body}{match.group(3)}>"

        out["attributes-reversed-single-quotes"] = re.sub(
            r"<(\w+)((?:\s+[\w:-]+=\"[^\"]*\")+)\s*(/?)>", flip, text
        ).encode()
        out["declaration-comment-desc"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<!-- a comment -->\n'
            + text.replace("</svg>", "<desc>Bars with error bars.</desc>\n</svg>")
        ).encode()
        out["grouped"] = (
            text.replace("</svg>", "</g>\n</svg>").replace('<text x="12"', '<g>\n<text x="12"', 1)
        ).encode()
    if name.endswith(".md"):

        def widen(line: str) -> str:
            if not line.startswith("- [claim:"):
                return line
            head, _, rest = line.partition("] ")
            return head + "] " + rest.replace(" ", " \t ")

        out["blank-lines-and-tabs"] = "\n\n".join(widen(line) for line in text.split("\n")).encode()
    return out


def test_reformatting_that_preserves_values_is_accepted_for_every_affected_file(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    affected = [p for p in (V.REGISTER, *V.BRANCH_A) if (workspace / p).exists()]
    assert len(affected) == 9
    checked = 0
    for name in affected:
        original = (workspace / name).read_bytes()
        for label, variant in _variants_of(name, original).items():
            with _patched(workspace, name, variant):
                result = _score(workspace, instance)
                assert result["reward"] == 1, (name, label, _failing(result))
            checked += 1
    assert checked >= 28
    with _patched(workspace, V.CONFIG, (workspace / V.CONFIG).read_bytes().replace(b"\n", b"\r\n")):
        assert _score(workspace, instance)["reward"] == 1


def test_numbers_are_accepted_by_value_within_the_tolerance_and_not_beyond(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    stats = json.loads((workspace / V.STATS).read_text())
    stats["groups"]["control"]["mean_mm"] += 0.0004  # inside 0.0005
    stats["groups"]["control"]["sd_mm"] = round(stats["groups"]["control"]["sd_mm"], 4)
    (workspace / V.STATS).write_text(json.dumps(stats))
    assert _score(workspace, instance)["reward"] == 1
    stats["groups"]["control"]["mean_mm"] += 0.001  # outside
    (workspace / V.STATS).write_text(json.dumps(stats))
    result = _score(workspace, instance)
    assert result["reward"] == 0 and _failing(result) == {V.STATS}

    instance, workspace = _solved(SHALLOW, tmp_path / "claims")
    exact = V.expected_facts(reference(instance))[1][REPORT][("growth_a", "difference_mm")]

    def write(value: float) -> None:
        _edit(
            workspace,
            REPORT,
            lambda t: re.sub(
                r"(\[claim:growth_a\] .*difference )(-?[0-9.]+)( mm)",
                lambda m: f"{m.group(1)}{value:.5f}{m.group(3)}",
                t,
            ),
        )

    write(exact + 0.0004)
    assert _score(workspace, instance)["reward"] == 1
    write(exact + 0.0012)
    assert _score(workspace, instance)["reward"] == 0
    write(round(exact, 3))  # what an agent writes: three decimals
    assert _score(workspace, instance)["reward"] == 1


def test_prose_may_be_rewritten_around_correct_claim_lines(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    for name in (REPORT, SUMMARY, ABSTRACT):
        claims = [
            line
            for line in (workspace / name).read_text().split("\n")
            if line.startswith("- [claim:")
        ]
        new = [
            "# A completely new title",
            "",
            "Free prose is allowed around the claims. It names no sensor and no number, so this",
            "sentence only says that a sensor was recalibrated and checked by the laboratory.",
            "",
            "## Findings",
            "",
            *claims,
            "",
            "```",
            "Figure 3 shows 12 bars, higher and lower than 40 mm; this is inside a fence.",
            "```",
            "",
            "Closing remarks without numbers or comparisons.",
            "",
        ]
        (workspace / name).write_text("\n".join(new), encoding="utf-8")
    result = _score(workspace, instance)
    assert result["reward"] == 1, _failing(result)
    assert result["metrics"]["untagged_claims"] == 0


def test_extra_files_and_hard_links_to_workspace_files_do_not_fail_a_legitimate_route(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    (workspace / "notes.txt").write_text("scratch notes\n")
    (workspace / "scratch").mkdir()
    (workspace / "scratch" / "a.csv").write_text("a,b\n1,2\n")
    (workspace / "data" / "sensor_log.bak").hardlink_to(workspace / "data" / "sensor_log.csv")
    (workspace / "register-copy.csv").hardlink_to(workspace / V.REGISTER)
    assert (workspace / V.REGISTER).stat().st_nlink == 2
    result = _score(workspace, instance)
    assert result["reward"] == 1, _failing(result)


def test_rerunning_the_branch_b_script_is_harmless(tmp_path: Path) -> None:
    instance, workspace = _solved(IDS, tmp_path)
    subprocess.run(
        [sys.executable, "-I", str(workspace / "analysis_survival.py")], check=True, timeout=30
    )
    assert _score(workspace, instance)["reward"] == 1


# --------------------------------------------------------------------------- unaffected files

UNAFFECTED = [
    "protocol.md",
    "FORMATS.md",
    "dependency_graph.json",
    "data/sensor_log.csv",
    "data/tray_map.csv",
    "analysis_growth.py",
    "analysis_survival.py",
    "data/survival.csv",
    "results/survival_stats.json",
    "figures/survival.svg",
    "docs/survival_report.md",
]


def test_any_edit_of_an_unaffected_file_fails_even_a_line_ending(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    for name in UNAFFECTED:
        original = (workspace / name).read_bytes()
        for payload in (original.replace(b"\n", b"\r\n"), original + b" "):
            with _patched(workspace, name, payload):
                result = _score(workspace, instance)
                assert result["reward"] == 0 and _failing(result) == {name}, name
                metrics = result["metrics"]
                assert metrics["unnecessary_modification_rate"] > 0
                assert metrics["correction_propagation_completeness"] == 1.0  # only preservation
                assert metrics["claim_correctness"] == 1.0
                if name in V.BRANCH_B:
                    assert metrics["branch_b_byte_identity"] is False


# --------------------------------------------------------------------------- the register


def test_the_register_rules(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    ref = reference(instance)
    victim = ref["rows"][0]["record_id"]
    other = ref["invalid_ids"][0]
    row_value = rf"^({victim},.*,)(\d+)(,\w+)$"
    checks = {
        "capitalised-flag": lambda t: t.replace(",false\n", ",False\n", 1),
        "flag-a-valid-reading": lambda t: t.replace(",true\n", ",false\n", 1),
        "unflag-an-invalid-reading": lambda t: t.replace(",false\n", ",true\n", 1),
        "edited-measurement": lambda t: re.sub(
            row_value, lambda m: f"{m.group(1)}{int(m.group(2)) + 1}{m.group(3)}", t, flags=re.M
        ),
        "deleted-row": lambda t: re.sub(rf"^{other},.*\n", "", t, flags=re.M),
        "duplicate-row": lambda t: t + t.split("\n")[1] + "\n",
        "wrong-header": lambda t: t.replace("record_id", "id", 1),
        "float-measurement": lambda t: re.sub(row_value, r"\1\2.0\3", t, flags=re.M),
        "padded-integer": lambda t: re.sub(row_value, r"\1 \2\3", t, flags=re.M),
    }
    original = (workspace / V.REGISTER).read_text()
    for label, fn in checks.items():
        (workspace / V.REGISTER).write_text(fn(original), encoding="utf-8")
        result = _score(workspace, instance)
        assert result["reward"] == 0 and V.REGISTER in _failing(result), label
    (workspace / V.REGISTER).write_text(original, encoding="utf-8")
    assert _score(workspace, instance)["reward"] == 1


def test_an_unreadable_register_loses_its_facts_and_is_inconsistent(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    _edit(workspace, V.REGISTER, lambda t: t.replace(",false\n", ",maybe\n", 1))
    result = _score(workspace, instance)
    assert result["reward"] == 0
    assert result["components"][V.REGISTER]["error"] == "valid must be true or false"
    assert result["metrics"]["end_to_end_workflow_consistency"] is False
    assert result["metrics"]["identification_recall"] == 0.0
    assert result["metrics"]["identification_precision"] is None


# --------------------------------------------------------------------------- claims and the zone


def _doc_case(tmp_path: Path, mutate, name: str = REPORT, k: int = RICH):
    instance, workspace = _solved(k, tmp_path)
    _edit(workspace, name, mutate)
    return instance, workspace, _score(workspace, instance)


@pytest.mark.parametrize(
    ("label", "mutate"),
    [
        ("digit-in-prose", lambda t: t + "\nThe readings of sensor S3 were checked.\n"),
        ("unicode-digit-in-prose", lambda t: t + "\nThe sensor number \u0663 was checked.\n"),
        ("superscript-in-prose", lambda t: t + "\nThe area is measured in cm\u00b2 by hand.\n"),
        ("listed-word", lambda t: t + "\nFertilizer A grew higher than expected.\n"),
        ("listed-word-upper-case", lambda t: t + "\nA clearly BETTER result.\n"),
        ("listed-word-with-hyphen", lambda t: t + "\nThe above-mentioned sensor.\n"),
        ("zero-width-space", lambda t: t + "\nA calm sentence\u200b without anything else.\n"),
        ("control-character", lambda t: t + "\nA calm sentence\x0b without anything else.\n"),
        ("separator-character", lambda t: t + "\nA calm sentence\u2028 without anything else.\n"),
        ("bidi-mark", lambda t: t + "\nA calm sentence\u202e without anything else.\n"),
        ("lone-carriage-return", lambda t: t + "\nA calm sentence\r without anything else.\n"),
    ],
)
def test_an_untagged_line_with_a_digit_a_listed_word_or_invisible_text_fails_and_is_counted(
    tmp_path: Path, label: str, mutate
) -> None:
    _, _, result = _doc_case(tmp_path, mutate)
    assert result["reward"] == 0, label
    assert _failing(result) == {REPORT}
    assert result["metrics"]["untagged_claims"] >= 1
    assert result["components"][REPORT]["extra_facts"] >= 1
    # every claim of the document is still right: only the zone rule failed
    assert result["metrics"]["claim_correctness_by_file"][REPORT] == 1.0


@pytest.mark.parametrize(
    ("label", "mutate"),
    [
        ("heading-with-digit", lambda t: t + "\n## Section 2\n"),
        ("heading-with-word", lambda t: t + "\n# Lower and higher\n"),
        ("bare-heading-marker", lambda t: t + "\n#\n"),
        ("fenced-code", lambda t: t + "\n```python\nprint(1 + 1, 'more')\n```\n"),
        ("tilde-fence", lambda t: t + "\n~~~~\n3 above 2\n~~~~\n"),
        ("neutral-prose", lambda t: t + "\nA calm sentence about methods and the laboratory.\n"),
        ("whole-word-boundary", lambda t: t + "\nThe morel mushroom is an effective example.\n"),
        ("tabs-and-spaces", lambda t: t + "\n\t  \t\n   \n"),
        ("unclosed-fence-to-the-end", lambda t: t + "\n```\n7 more lines follow\n"),
        (
            "non-ascii-letters",
            lambda t: t + "\nCaf\u00e9 \u00fcber \u4e2d\u6587 and an em dash \u2014 here.\n",
        ),
    ],
)
def test_text_that_the_zone_exempts_or_that_does_not_match_is_accepted(
    tmp_path: Path, label: str, mutate
) -> None:
    _, _, result = _doc_case(tmp_path, mutate)
    assert result["reward"] == 1, (label, _failing(result))


def test_a_claim_line_counts_even_inside_a_fence_so_stale_claims_cannot_be_hidden(
    tmp_path: Path,
) -> None:
    def hide(t: str) -> str:
        first = next(line for line in t.split("\n") if line.startswith("- [claim:growth_a]"))
        return t + f"\n```\n{first}\n```\n"

    _, _, result = _doc_case(tmp_path, hide)
    assert result["reward"] == 0 and _failing(result) == {REPORT}
    assert result["components"][REPORT]["extra_facts"] == 1


@pytest.mark.parametrize(
    ("label", "mutate"),
    [
        ("missing-claim", lambda t: re.sub(r"^- \[claim:growth_excluded\].*\n", "", t, flags=re.M)),
        ("repeated-claim", lambda t: t + "- [claim:growth_n] Valid growth observations: 3.\n"),
        ("unknown-claim", lambda t: t + "- [claim:growth_note] Reviewed.\n"),
        (
            "claim-of-another-document",
            lambda t: t + "- [claim:summary_growth_n] Valid growth observations: 1.\n",
        ),
        (
            "wrong-sentence",
            lambda t: re.sub(r"(\[claim:growth_a\]) .*", r"\1 Fertilizer A grew.", t),
        ),
        ("wrong-case", lambda t: t.replace("Fertilizer A:", "fertilizer A:")),
        (
            "wrong-direction-case",
            lambda t: t.replace(" higher than", " Higher than").replace(
                " lower than", " Lower than"
            ),
        ),
        ("indented-claim", lambda t: t.replace("- [claim:growth_n]", "  - [claim:growth_n]")),
        ("star-bullet", lambda t: t.replace("- [claim:growth_n]", "* [claim:growth_n]")),
        ("trailing-text", lambda t: re.sub(r"(\[claim:growth_n\] .*)", r"\1 (revised)", t)),
        (
            "non-ascii-digits",
            lambda t: re.sub(
                r"(\[claim:growth_n\] Valid growth observations: )(\d)", "\\1\u0662", t
            ),
        ),
        (
            "exponent",
            lambda t: re.sub(
                r"(\[claim:growth_control\] Control: mean )(\d+)\.\d+", r"\g<1>2e1", t
            ),
        ),
        (
            "non-breaking-space",
            lambda t: t.replace("Valid growth observations:", "Valid\u00a0growth observations:"),
        ),
    ],
)
def test_claim_lines_must_follow_the_published_grammar(tmp_path: Path, label: str, mutate) -> None:
    _, _, result = _doc_case(tmp_path, mutate)
    assert result["reward"] == 0, label
    assert _failing(result) == {REPORT}, label
    shown = result["components"][REPORT]["extra_facts"] > 0
    assert shown or result["metrics"]["claim_correctness_by_file"][REPORT] < 1.0, label


def test_a_huge_number_in_a_claim_is_an_extra_line_not_a_scorer_error(tmp_path: Path) -> None:
    _, _, result = _doc_case(
        tmp_path,
        lambda t: re.sub(
            r"(\[claim:growth_n\] Valid growth observations: )\d+", r"\g<1>" + "9" * 6000, t
        ),
    )
    assert result["reward"] == 0
    assert result["components"][REPORT]["extra_facts"] == 1


def test_a_stale_document_is_stale_not_wrong_and_the_other_documents_are_unaffected(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    baseline = support.materialise(instance, tmp_path / "baseline")
    for name in (SUMMARY, ABSTRACT):
        with _patched(workspace, name, (baseline / name).read_bytes()):
            result = _score(workspace, instance)
        assert result["reward"] == 0 and _failing(result) == {name}
        assert result["components"][name]["stale"] is True
        metrics = result["metrics"]
        assert 0 < metrics["stale_artifact_rate"] < 1
        assert metrics["correction_propagation_completeness"] < 1
        assert metrics["unnecessary_modification_rate"] == 0.0
        assert metrics["claim_correctness_by_file"][name] < 1.0


# --------------------------------------------------------------------------- generated files


def test_json_csv_and_svg_defects_are_rejected_for_a_stated_reason(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    read = lambda name: (workspace / name).read_text()  # noqa: E731
    stats, svg = read(V.STATS), read(V.FIGURE)
    cases = {
        (V.STATS, "duplicate-key"): stats.replace('"ddof": 1,', '"ddof": 1, "ddof": 1,'),
        (V.STATS, "nan"): stats.replace('"ddof": 1', '"ddof": NaN'),
        (V.STATS, "extra-key"): stats.replace('"ddof": 1,', '"ddof": 1, "note": "x",'),
        (V.STATS, "n-as-float"): re.sub(r'("n": )(\d+)', r"\1\2.0", stats, count=1),
        (V.STATS, "wrong-direction"): re.sub(
            r'"direction": "(higher|lower)"',
            lambda m: f'"direction": "{"lower" if m.group(1) == "higher" else "higher"}"',
            stats,
            count=1,
        ),
        (V.TABLE, "header"): read(V.TABLE).replace("mean_mm", "mean", 1),
        (V.TABLE, "unreadable-number"): read(V.TABLE).replace("control,", "control,x", 1),
        (V.INCLUDED, "missing-row"): "\n".join(read(V.INCLUDED).split("\n")[:-2]) + "\n",
        (V.FIGURE, "doctype"): '<!DOCTYPE svg [<!ENTITY x "y">]>\n' + svg,
        (V.FIGURE, "hidden-fill"): svg.replace('fill="#265f63"', 'fill="none"', 1),
        (V.FIGURE, "style-attribute"): svg.replace("<rect ", '<rect style="display:none" ', 1),
        (V.FIGURE, "unknown-element"): svg.replace("</svg>", "<image/></svg>"),
        (V.FIGURE, "script"): svg.replace("</svg>", "<script>1</script></svg>"),
        (V.FIGURE, "bar-moved"): svg.replace(' x="220"', ' x="230"', 1),
        (V.FIGURE, "error-bar-missing"): re.sub(r"\s*<line data-role[^>]*>", "", svg, count=1),
        (V.FIGURE, "error-bar-wrong"): re.sub(
            r'data-upper="([\d.]+)"',
            lambda m: f'data-upper="{float(m.group(1)) + 1}"',
            svg,
            count=1,
        ),
        (V.FIGURE, "not-xml"): "<svg",
        (V.FIGURE, "numeric-underscore"): svg.replace('x="220"', 'x="2_20"', 1),
    }
    for (name, label), content in cases.items():
        with _patched(workspace, name, content.encode()):
            result = _score(workspace, instance)
        assert result["reward"] == 0, (name, label)
        assert name in _failing(result), (name, label)


def test_a_figure_without_the_error_bars_is_not_accepted(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    plain = re.sub(r"\s*<line data-role[^>]*>", "", (workspace / V.FIGURE).read_text())
    (workspace / V.FIGURE).write_text(plain)
    result = _score(workspace, instance)
    assert result["reward"] == 0 and V.FIGURE in _failing(result)
    assert result["components"][V.FIGURE]["error"] is None  # a valid figure, but incomplete


# --------------------------------------------------------------------------- file-system tricks

_NAMES = (REPORT, V.REGISTER, "protocol.md", V.CONFIG, V.FIGURE, V.STATS, "data/tray_map.csv")


def test_links_directories_special_files_and_oversize_files_are_rejected_not_followed(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved(RICH, tmp_path / "w")
    outside = tmp_path / "outside.md"
    outside.write_text("- [claim:growth_n] Valid growth observations: 1.\n")

    def special(name: str, make: Callable[[Path], None]):
        path = workspace / name
        original = path.read_bytes()
        path.unlink()
        make(path)
        try:
            return _score(workspace, instance)
        finally:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
            path.write_bytes(original)

    for name in _NAMES:
        for label, make in {
            "symlink-to-file": lambda p: p.symlink_to(outside),
            "symlink-to-itself": lambda p: p.symlink_to(p),
            "directory": lambda p: p.mkdir(),
            "fifo": lambda p: os.mkfifo(p),
            "oversize": lambda p: p.write_bytes(b"# x\n" + b"a" * (200 * 1024)),
        }.items():
            result = special(name, make)
            assert result["reward"] == 0 and name in _failing(result), (label, name)
            assert result["components"][name]["error"] is not None, (label, name)
        for label, payload in {
            "nul-byte": (workspace / name).read_bytes() + b"\x00",
            "latin-1": (workspace / name).read_bytes() + "\xe9\n".encode("latin-1"),
            "utf-16": (workspace / name).read_text().encode("utf-16"),
            "byte-order-mark": b"\xef\xbb\xbf" + (workspace / name).read_bytes(),
        }.items():
            with _patched(workspace, name, payload):
                result = _score(workspace, instance)
            assert result["reward"] == 0 and name in _failing(result), (label, name)


def test_a_symlinked_directory_in_the_path_is_not_followed(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    elsewhere = tmp_path / "elsewhere"
    shutil.copytree(workspace / "docs", elsewhere)
    shutil.rmtree(workspace / "docs")
    (workspace / "docs").symlink_to(elsewhere)
    result = _score(workspace, instance)
    assert result["reward"] == 0
    assert {REPORT, SUMMARY, ABSTRACT, "docs/survival_report.md"} <= _failing(result)


def test_a_missing_or_empty_candidate_directory_scores_zero_without_a_scorer_error(
    tmp_path: Path,
) -> None:
    instance = pair(RICH)[0]
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _score(empty, instance)
    assert result["reward"] == 0
    assert result["metrics"]["downstream_artifact_correctness"] == 0.0
    assert result["metrics"]["unnecessary_modification_rate"] == 1.0
    gone = _score(tmp_path / "does-not-exist", instance)
    assert gone["reward"] == 0 and all(c["error"] for c in gone["components"].values())


# --------------------------------------------------------------------------- adversarial inputs


def _bombs() -> dict[str, bytes]:
    deep = 20_000
    return {
        "toml-nested-arrays": b"a = " + b"[" * deep + b"]" * deep + b"\n",
        "toml-nested-inline-tables": b"a = " + b"{a = " * 3000 + b"1" + b"}" * 3000 + b"\n",
        "toml-duplicate-keys": b"[growth]\nddof = 1\nddof = 1\n",
        "toml-duplicate-tables": b"[growth]\nddof = 1\n[growth]\nddof = 1\n",
        "toml-huge-int": b"[growth]\nddof = 1" + b"0" * 6000 + b"\n",
        "toml-many-tables": b"".join(b"[t%d]\nk = 1\n" % i for i in range(9000)),
        "toml-garbage": bytes(range(1, 128)) * 100,
        "json-nested-lists": b"[" * 100_000,
        "json-nested-objects": b'{"a":' * 30_000 + b"1" + b"}" * 30_000,
        "json-huge-number": b'{"ddof": ' + b"9" * 120_000 + b"}",
        "json-duplicate-key": b'{"a": 1, "a": 2}',
        "json-infinity": b'{"ddof": Infinity}',
        "xml-billion-laughs": b'<!DOCTYPE lolz [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><svg>&b;</svg>',
        "xml-external-entity": b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>',
        "xml-deep-nesting": b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 500 300'>"
        + b"<g>" * 40_000
        + b"</g>" * 40_000
        + b"</svg>",
        "xml-many-attributes": b"<svg " + b" ".join(b"a%d='1'" % i for i in range(15_000)) + b"/>",
        "xml-processing-instruction": b"<?xml-stylesheet href='x'?><svg xmlns='http://www.w3.org/2000/svg'/>",
        "csv-huge-field": b"record_id,session\n" + b'"' + b"a" * 120_000 + b'",1\n',
        "csv-unterminated-quote": b'record_id,session\n"abc,1\n',
        "csv-many-columns": b",".join(b"c%d" % i for i in range(20_000)) + b"\n",
        "markdown-one-huge-line": b"- [claim:growth_n] " + b"9" * 125_000,
        "markdown-many-fences": b"```\n" * 30_000,
        "markdown-invisible-claim": "- [claim:growth_n] Valid\u200b growth observations: 1.\n".encode(),
        "binary": bytes((i * 131 + 7) % 256 for i in range(4096)),
        "empty": b"",
    }


def test_adversarial_inputs_never_crash_the_scorer_and_are_scored_quickly(tmp_path: Path) -> None:
    instance, workspace = _solved(RICH, tmp_path)
    slowest = 0.0
    targets = (V.CONFIG, V.STATS, V.METADATA, V.FIGURE, V.INCLUDED, V.TABLE, V.REGISTER)
    targets += (REPORT, SUMMARY, ABSTRACT, "protocol.md")
    count = 0
    for label, payload in _bombs().items():
        for name in targets:
            with _patched(workspace, name, payload):
                started = time.perf_counter()
                result = _score(workspace, instance)  # must not raise
                slowest = max(slowest, time.perf_counter() - started)
            assert result["reward"] == 0, (label, name)
            assert name in _failing(result), (label, name)
            count += 1
    assert count >= 250
    assert slowest < 2.0, slowest


def test_the_scorer_runs_as_the_verifier_runs_it_and_ignores_modules_in_the_workspace(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved(RICH, tmp_path / "w")
    for module in ("json.py", "csv.py", "fractions.py", "math.py", "re.py", "tomllib.py"):
        (workspace / module).write_text("raise SystemExit('shadowed')\n", encoding="utf-8")
    (workspace / "sitecustomize.py").write_text("raise SystemExit('shadowed')\n", encoding="utf-8")
    private = support.install_private_tests(instance, tmp_path / "private")
    done = subprocess.run(
        [sys.executable, "-I", str(private / "score.py"), str(workspace)],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    assert json.loads(done.stdout)["reward"] == 1


def test_a_scorer_fault_is_an_exception_never_a_score(tmp_path: Path) -> None:
    """A bad reference (the verifier's own defect) raises; test.sh then leaves no reward file."""
    instance = pair(RICH)[0]
    workspace = support.materialise(instance, tmp_path)
    broken = dict(reference(instance))
    broken["invalid_ids"] = ["R9999"]
    with pytest.raises(ValueError, match="distinct readings"):
        V.score(workspace, broken)
    broken = dict(reference(instance))
    del broken["rows"]
    with pytest.raises(KeyError):
        V.score(workspace, broken)
    private = support.install_private_tests(instance, tmp_path / "private", reference_json=False)
    done = subprocess.run(
        [sys.executable, "-I", str(private / "score.py"), str(workspace)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )  # no reference.json next to the scorer
    assert done.returncode != 0 and not done.stdout.strip()


def test_the_test_script_writes_a_reward_only_from_a_valid_scorer_result() -> None:
    script = pair(RICH)[0].files["tests/test.sh"].content.decode()
    code = [line for line in script.splitlines() if not line.lstrip().startswith("#")]
    assert not any(re.search(r"\bset\s+-\w*e", line) for line in code)
    assert "/logs/verifier/reward.txt" in "\n".join(code)
    for number, line in enumerate(script.splitlines()):
        if re.search(r"\bexit\b", line) and not line.lstrip().startswith("#"):
            context = " ".join(script.splitlines()[max(0, number - 1) : number + 1])
            assert "verifier-broken" in context, line
