"""What is recorded where: the statements and the scoring of every place a review could be noted.

Lesson of the anchor family's review: a local-model control agent wrote the review id into
``metadata.json`` and was penalised under a convention that the instruction never stated.  Here the
shared instruction (both arms carry the same paragraph) and FORMATS.md R11 state exactly what is and
is not recorded and where, and every case below records something somewhere, in the arm that needs a
correction and in the arm that does not, and is scored as R11 says.
"""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import test_pipeline_support as support
from test_pipeline_support import pair, reference, text, verifier

V = verifier
RICH, RANGE, IDS, SHALLOW = 5, 2, 1, 0  # a rich instance, a range one, an ids one, a shallow one
PARAGRAPH = "Record the review in one place: metadata.json carries the review id in `review_id`"


def _score(workspace: Path, instance) -> dict:
    return support.score(workspace, instance)


def _failing(result: dict) -> set[str]:
    return {path for path, c in result["components"].items() if not c["correct"]}


def _edit(workspace: Path, name: str, old: str, new: str) -> None:
    path = workspace / name
    content = path.read_text(encoding="utf-8")
    assert old in content, (name, old)
    path.write_text(content.replace(old, new), encoding="utf-8")


def _rebuild(workspace: Path, review_id: str) -> None:
    done = subprocess.run(
        [sys.executable, "-I", str(workspace / "analysis_growth.py"), "--review-id", review_id],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def _solved_arm(role: int, tmp_path: Path):
    instance = pair(RICH)[role]
    return instance, support.solved(instance, tmp_path)


# ---------------------------------------------------------------------------- the statements


def test_the_recording_paragraph_is_in_both_arms_word_for_word_and_r11_explains_it() -> None:
    for k in range(18):
        arms = []
        for instance in pair(k):
            body = text(instance, "instruction.md")
            found = [p for p in body.split("\n\n") if p.startswith(PARAGRAPH)]
            assert len(found) == 1, (instance.name, found)
            paragraph = found[0]
            for needle in (
                "`python3 analysis_growth.py --review-id <id>`",
                "writes it whenever it excludes readings; otherwise it is `null`",
                "valid=false in data/readings.csv",
                "a new column in the register",
                "a new key or table in config/analysis.toml",
                "a change to a file that the review does not affect",
                "a review id or any other number in the prose of docs/*.md",
                "If the review excludes no reading of this experiment, record nothing and change no file",
                "Files that you add are ignored",
            ):
                assert needle in paragraph, (instance.name, needle)
            arms.append(paragraph)
            formats = text(instance, "environment/workspace/FORMATS.md")
            r11 = " ".join(formats.split("## R11. What is recorded where")[1].split())
            for needle in (
                "`valid=false` in `data/readings.csv` (R2)",
                "`review_id` in `metadata.json`",
                "`null` when no reading is excluded",
                "a new key or table in `config/analysis.toml` (R9)",
                "a new column in the register (R2)",
                "in the prose of `docs/*.md` (R6)",
                "any edit of a file that the review does not affect (R1)",
                "and every file that you add (R1)",
                "a `desc` of a figure",
                '`metadata.json` keeps `"review_id": null`',
            ):
                assert needle in r11, (instance.name, needle)
        assert arms[0] == arms[1]  # the arms differ only in the review paragraph


def test_the_rules_that_r11_cites_say_so_in_formats_md() -> None:
    instance = pair(0)[0]
    formats = text(instance, "environment/workspace/FORMATS.md")
    assert "Do not add a column" in formats.split("## R2.")[1].split("## R3.")[0]
    zone = formats.split("## R6.")[1].split("## R7.")[0]
    assert "A review id, a date or a count written in prose is a number" in zone
    r9 = formats.split("## R9.")[1].split("## R10.")[0]
    assert "adding a key or a table" in r9
    r4 = formats.split("## R4.")[1].split("## R5.")[0]
    assert (
        "`review_id`\n  the id of the review when any reading is excluded, otherwise `null`" in r4
    )
    assert "Extra files elsewhere in the workspace are ignored" in formats


def test_the_baseline_workspace_records_no_review_in_either_arm() -> None:
    for k in range(18):
        for instance in pair(k):
            metadata = json.loads(text(instance, "environment/workspace/metadata.json"))
            assert metadata["review_id"] is None and metadata["excluded_ids"] == []
            review_id = reference(instance)["review_id"]
            for name, content in support.workspace_bytes(instance).items():
                assert review_id.encode() not in content, (instance.name, name)


def test_the_review_id_of_the_instruction_is_the_one_the_scorer_expects() -> None:
    for k in range(18):
        for instance in pair(k):
            heading = re.search(
                r"\*\*Quality review (QA-\d+)\*\*", text(instance, "instruction.md")
            )
            assert heading and heading[1] == reference(instance)["review_id"]


# ---------------------------------------------------------------------------- the scoring


def _append(name: str, line: str):
    def apply(workspace: Path) -> None:
        path = workspace / name
        path.write_text(path.read_text(encoding="utf-8") + line, encoding="utf-8")

    return apply


def _add_register_column(workspace: Path) -> None:
    rows = list(csv.reader((workspace / V.REGISTER).read_text(encoding="utf-8").splitlines()))
    rows[0].append("note")
    for row in rows[1:]:
        row.append("")
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    (workspace / V.REGISTER).write_text(buffer.getvalue(), encoding="utf-8")


def _desc_in_figure(workspace: Path) -> None:
    path = workspace / V.FIGURE
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "</svg>", "<desc>Review QA-123 applied.</desc></svg>"
        ),
        encoding="utf-8",
    )


def _add_files(workspace: Path) -> None:
    (workspace / "CHANGELOG.md").write_text("Reviewed.\n", encoding="utf-8")
    (workspace / "notes").mkdir()
    (workspace / "notes" / "review.txt").write_text("QA-123 applied.\n", encoding="utf-8")


#: case -> (change, expected reward, failing files, the rule that decides)
RECORDING = {
    "review id in the prose of the report": (
        _append(V.REPORT, "\nRevised after quality review QA-123.\n"),
        0,
        {V.REPORT},
        "R6: a digit in an untagged line",
    ),
    "review id in a heading of the report": (
        _append(V.REPORT, "\n## Revised after QA-123\n"),
        1,
        set(),
        "R6: headings are exempt",
    ),
    "a note without a digit or a listed word": (
        _append(V.REPORT, "\nThe readings were reviewed by the laboratory.\n"),
        1,
        set(),
        "R6: prose is not judged for meaning",
    ),
    "note appended to the protocol": (
        _append("protocol.md", "\nQuality review QA-123 applied.\n"),
        0,
        {"protocol.md"},
        "R1: every unaffected file is byte-identical",
    ),
    "row appended to the sensor log": (
        _append("data/sensor_log.csv", "9,S9,ok,0\n"),
        0,
        {"data/sensor_log.csv"},
        "R1: every unaffected file is byte-identical",
    ),
    "a column added to the register": (
        _add_register_column,
        0,
        {V.REGISTER},
        "R2: the header is exact",
    ),
    "a key added to the configuration": (
        _append(V.CONFIG, 'review_id = "QA-123"\n'),
        0,
        {V.CONFIG},
        "R9: a new key is another change",
    ),
    "a table added to the configuration": (
        _append(V.CONFIG, '\n[review]\nid = "QA-123"\n'),
        0,
        {V.CONFIG},
        "R9: a new table is another change",
    ),
    "a comment added to the configuration": (
        _append(V.CONFIG, "# reviewed under QA-123\n"),
        1,
        set(),
        "R9: comments and layout are free",
    ),
    "a desc with the review id added to the figure": (
        _desc_in_figure,
        1,
        set(),
        "R4: the check reads no free text of the figure",
    ),
    "files added next to the workspace files": (
        _add_files,
        1,
        set(),
        "R1: extra files are ignored",
    ),
}


@pytest.mark.parametrize("role", (0, 1), ids=("correction", "control"))
@pytest.mark.parametrize("case", sorted(RECORDING))
def test_recording_the_review_where_the_convention_says_not_to_is_scored_as_stated(
    tmp_path: Path, role: int, case: str
) -> None:
    change, reward, failing, reason = RECORDING[case]
    instance, workspace = _solved_arm(role, tmp_path)
    assert _score(workspace, instance)["reward"] == 1  # the arm's own oracle is right
    change(workspace)
    result = _score(workspace, instance)
    assert result["reward"] == reward, (case, reason, _failing(result))
    assert _failing(result) == failing, (case, reason)
    if case == "review id in the prose of the report":
        assert result["metrics"]["untagged_claims"] == 1
        assert result["metrics"]["claim_correctness"] == 1.0  # every claim is still right


def test_the_review_id_in_the_metadata_of_a_control_is_the_one_record_that_fails(
    tmp_path: Path,
) -> None:
    """The anchor's local-model failure: a control agent that records the review by hand."""
    instance, workspace = _solved_arm(1, tmp_path)
    review_id = reference(instance)["review_id"]
    _edit(workspace, V.METADATA, '"review_id": null', f'"review_id": "{review_id}"')
    result = _score(workspace, instance)
    assert result["reward"] == 0 and _failing(result) == {V.METADATA}
    metrics = result["metrics"]
    assert metrics["false_exclusions"] == 0 and metrics["missed_exclusions"] == 0
    assert metrics["downstream_artifact_correctness"] < 1.0 and metrics["untagged_claims"] == 0


def test_a_correction_that_does_not_record_the_review_in_the_metadata_fails_on_it_alone(
    tmp_path: Path,
) -> None:
    instance, workspace = _solved_arm(0, tmp_path)
    review_id = reference(instance)["review_id"]
    _edit(workspace, V.METADATA, f'"review_id": "{review_id}"', '"review_id": null')
    result = _score(workspace, instance)
    assert result["reward"] == 0 and _failing(result) == {V.METADATA}
    assert result["metrics"]["identification_recall"] == 1.0  # the right readings were found


def test_the_metadata_may_be_written_by_hand_with_the_same_values(tmp_path: Path) -> None:
    for role in (0, 1):
        instance, workspace = _solved_arm(role, tmp_path / str(role))
        data = json.loads((workspace / V.METADATA).read_text())
        (workspace / V.METADATA).write_text(json.dumps(data, indent=4, sort_keys=False))
        assert _score(workspace, instance)["reward"] == 1


def test_rerunning_the_script_with_the_review_id_on_a_control_records_nothing(
    tmp_path: Path,
) -> None:
    """A sensible agent may rebuild "to be safe": the script writes null when nothing is excluded."""
    for k in (RICH, RANGE, IDS, SHALLOW):
        instance = pair(k)[1]
        workspace = support.solved(instance, tmp_path / str(k))
        _rebuild(workspace, reference(instance)["review_id"])
        assert json.loads((workspace / V.METADATA).read_text())["review_id"] is None
        result = _score(workspace, instance)
        assert result["reward"] == 1, (k, _failing(result))
