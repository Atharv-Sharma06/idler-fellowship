"""The design of family version 1.2.0: hint levels, the shared rules, SD calibration, controls.

Every test here failed (or could not run) on version 1.1.0 (docs/reviews/fertilizer_environment_review.md
section 9).  Findings are cited as in docs/reviews/first_environment_final_review.md ("rev3") and
docs/reviews/scientific_validity_review.md ("sci").
"""

from __future__ import annotations

import inspect
import json
import re
import subprocess
from pathlib import Path

import pytest
from test_fertilizer_support import (
    SEED,
    Instance,
    _rendered,
    design_statistics,
    edit,
    replace,
    write_workspace,
)

from cascadebench.generate.families import fertilizer_core as core

PAIRS = range(12)


def _pair(pair: int, seed: int = SEED) -> tuple[Instance, Instance]:
    return Instance(2 * pair, seed), Instance(2 * pair + 1, seed)


def _review_paragraph(instruction: str) -> str:
    return instruction.split("**Quality review")[1].split("Apply the existing")[0]


# ----------------------------------------------------------------------------- hint levels (8)


def test_the_hint_level_is_a_fixed_balanced_function_of_the_pair_number() -> None:
    assert core.HINT_LEVELS == ("procedure", "none")
    assert [core.hint_level_for_pair(p) for p in range(6)] == ["procedure", "none"] * 3
    assert list(inspect.signature(core.hint_level_for_pair).parameters) == ["pair"]
    for pair in PAIRS:
        for seed in (SEED, 8675309):
            for instance in _pair(pair, seed):
                assert instance.task["metadata"]["hint_level"] == core.hint_level_for_pair(pair)
    levels = [Instance(2 * p).task["metadata"]["hint_level"] for p in range(40)]
    assert levels.count("procedure") == levels.count("none") == 20


def test_both_arms_of_a_pair_share_the_hint_level_and_everything_but_the_review() -> None:
    for pair in PAIRS:
        correction, control = _pair(pair)
        assert correction.task["metadata"]["hint_level"] == control.task["metadata"]["hint_level"]
        head = lambda text: text.split("**Quality review")[0]  # noqa: E731
        tail = lambda text: text.split("Apply the existing protocol")[1]  # noqa: E731
        assert head(correction.instruction) == head(control.instruction)
        assert tail(correction.instruction) == tail(control.instruction)
        assert correction.workspace == control.workspace


def test_the_instruction_of_every_instance_is_the_one_the_family_documents() -> None:
    for pair in PAIRS:
        for instance in _pair(pair):
            ids = instance.reference["invalid_ids"]
            level = core.hint_level_for_pair(pair)
            expected = core._instruction(ids, instance.reference["review_id"], level)
            assert instance.instruction.endswith(expected)


def test_the_two_levels_differ_in_exactly_the_procedure_paragraph() -> None:
    ids = ["A02", "A05"]
    procedure = core._instruction(ids, "QA-007", "procedure")
    none = core._instruction(ids, "QA-007", "none")
    paragraph = "\n".join(core.PROCEDURE_PARAGRAPH) + "\n\n"
    assert paragraph in procedure and paragraph not in none
    assert procedure.replace(paragraph, "") == none
    with pytest.raises(ValueError):
        core._instruction(ids, "QA-007", "hint")


def test_without_the_procedure_level_nothing_says_how_to_regenerate() -> None:
    ids = ["B03"]
    none = core._instruction(ids, "QA-001", "none")
    procedure = core._instruction(ids, "QA-001", "procedure")
    for word in ("--review-id", "entry point", "rebuild", "regenerat", "script", "python", "flag"):
        assert not re.search(rf"\b{re.escape(word)}", none), word
    assert "--review-id" in procedure and "rebuild derived outputs" in procedure
    # analysis.py is one of the nine files and is named as such: in the list, and in the rules
    # that say it stays as it is; no sentence says what it does.
    lines = [line for line in none.splitlines() if "analysis.py" in line]
    assert len(lines) == 3
    assert any("match byte for byte" in line for line in lines)
    assert any(line.startswith("- analysis.py, protocol.md") for line in lines)
    assert any(line.endswith("/analysis.py") for line in lines)


# ------------------------------------------------- the rules the scorer enforces are stated (1, 6)

RULE_PHRASES = (
    "compares what each file says (values, labels, wording), not its bytes",
    "except\nthat analysis.py must match byte for byte",
    "These rules hold for every review, including\none that changes nothing",
    "add no fields, lines, notes, comments or descriptions to any of the nine\n  files",
    "stays in data.csv with `valid` set to\n  `false` (lowercase). Delete no row and change no other cell of data.csv",
    "set `review_id` in metadata.json to the review's\n  identifier",
    "list the excluded record IDs in ascending order in `excluded_ids`",
    "it excludes none, `review_id` stays null: no identifier is recorded anywhere, and the\n  review changes no file",
    "plain ASCII decimals: digits, an optional minus sign and a decimal\n  point. No plus sign, exponent, thousands separator or underscore",
    "at least three\n  decimal places, as report.md does",
    "analysis.py, protocol.md and dependency_graph.json are not affected by any review",
    "Each of the nine files must be a regular file. Symbolic links, hard links and other\n  special files are rejected",
)


@pytest.mark.parametrize("pair", [0, 1, 2, 3])
def test_every_rule_is_stated_in_both_arms_and_at_both_levels(pair) -> None:
    for instance in _pair(pair):
        for phrase in RULE_PHRASES:
            assert phrase in instance.instruction, (instance.index, phrase)
        # facts, not bytes: the sentence the review objected to (rev3 E5) is gone
        assert "byte-for-byte" not in instance.instruction


def test_the_control_convention_is_in_the_shared_wording_of_both_arms() -> None:
    """sci 1.2: the review identifier is recorded only when observations are excluded."""
    convention = RULE_PHRASES[7]
    for pair in PAIRS:
        correction, control = _pair(pair)
        assert convention in correction.instruction and convention in control.instruction
        # the identifier is named once, in the heading: the rules do not repeat it
        for instance in (correction, control):
            assert instance.instruction.count(instance.reference["review_id"]) == 1


def test_recording_the_review_id_in_a_control_is_scored_as_the_instruction_states(tmp_path) -> None:
    for pair in PAIRS:
        correction, control = _pair(pair)
        review_id = control.reference["review_id"]
        recorded = edit(
            control.correct(),
            "metadata.json",
            replace('"review_id": null', f'"review_id": "{review_id}"'),
        )
        result = control.score(recorded, tmp_path / "ws")
        assert result["reward"] == 0
        assert result["components"]["metadata.json"]["correct"] is False
        assert result["metrics"]["unnecessary_modified_artifacts"] == 1
        assert result["metrics"]["raw_data_integrity"] is True
        # and in a correction the same convention demands the id
        forgotten = edit(
            correction.correct(),
            "metadata.json",
            replace(f'"review_id": "{review_id}"', '"review_id": null'),
        )
        result = correction.score(forgotten, tmp_path / "ws")
        assert result["reward"] == 0
        assert result["components"]["metadata.json"]["correct"] is False
        assert result["components"]["data.csv"]["correct"] is True
        assert correction.reward(correction.correct(), tmp_path / "ws") == 1


# ----------------------------------------------- what is compared is what the instruction says (6)


def test_unaffected_files_are_compared_by_what_they_say_except_analysis_py(tmp_path) -> None:
    control = Instance(1)
    reflowed = edit(control.correct(), "protocol.md", lambda b: b" ".join(b.split()) + b"\n")
    reindented = edit(
        reflowed,
        "dependency_graph.json",
        lambda b: (json.dumps(json.loads(b), indent=4, sort_keys=True) + "\n").encode(),
    )
    assert control.reward(reindented, tmp_path / "ws") == 1  # facts, as the instruction says
    assert (
        control.reward(edit(reindented, "analysis.py", lambda b: b + b"\n"), tmp_path / "ws") == 0
    )
    crlf = edit(reindented, "analysis.py", lambda b: b.replace(b"\n", b"\r\n"))
    assert control.reward(crlf, tmp_path / "ws") == 0  # bytes, as the instruction says


def test_links_of_every_kind_are_rejected_as_the_instruction_says(tmp_path) -> None:
    control = Instance(1)
    directory = tmp_path / "ws"
    write_workspace(directory, control.correct())
    (directory / "report.copy").hardlink_to(directory / "report.md")
    assert control.score(dict_of(directory), tmp_path / "ws2")["reward"] == 1  # copies lose links
    from cascadebench.generate.families import fertilizer_verifier as verifier

    result = verifier.score(directory, control.reference)
    assert result["reward"] == 0
    assert result["components"]["report.md"]["error"] == "expected a regular, unlinked file"
    other = tmp_path / "ws3"
    write_workspace(other, control.correct())
    (other / "summary.md").unlink()
    (other / "summary.md").symlink_to(other / "report.md")
    result = verifier.score(other, control.reference)
    assert result["reward"] == 0 and result["components"]["summary.md"]["error"]


def dict_of(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


# ----------------------------------------------------------------- the negative controls (1, 3, 5)


def _run(script: bytes, workspace: Path, scratch: Path) -> None:
    path = scratch / "control.sh"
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


@pytest.mark.parametrize(
    ("control", "component", "reason"),
    [
        ("note-added-to-figure", "figure.svg", "outside the plot schema"),
        ("hard-linked-backup", "report.md", "regular, unlinked"),
    ],
)
def test_the_new_negative_controls_fail_for_the_reason_they_were_written(
    control, component, reason, tmp_path
) -> None:
    for index in (0, 1):
        instance = Instance(index)
        workspace = tmp_path / f"ws{index}"
        write_workspace(workspace, instance.workspace)
        _run(instance.controls[f"{control}.sh"], workspace, tmp_path)
        from cascadebench.generate.families import fertilizer_verifier as verifier

        result = verifier.score(workspace, instance.reference)
        assert result["reward"] == 0
        assert reason in result["components"][component]["error"], (index, control)


def test_the_review_id_controls_exist_in_the_arm_where_the_convention_bites(tmp_path) -> None:
    correction, control = Instance(0), Instance(1)
    assert "review-id-not-recorded.sh" in correction.controls
    assert "review-id-not-recorded.sh" not in control.controls
    assert "review-id-recorded-without-exclusion.sh" in control.controls
    assert "review-id-recorded-without-exclusion.sh" not in correction.controls
    from cascadebench.generate.families import fertilizer_verifier as verifier

    for instance, name in (
        (correction, "review-id-not-recorded.sh"),
        (control, "review-id-recorded-without-exclusion.sh"),
    ):
        workspace = tmp_path / name
        write_workspace(workspace, instance.workspace)
        _run(instance.controls[name], workspace, tmp_path)
        result = verifier.score(workspace, instance.reference)
        assert result["reward"] == 0
        assert [n for n, c in result["components"].items() if not c["correct"]] == ["metadata.json"]


# ---------------------------------------------------------------- the data in SD units (2)

STATS = design_statistics(300)


def test_the_design_statistics_cover_at_least_three_hundred_generated_pairs() -> None:
    assert STATS["pairs"] >= 300
    assert sum(STATS["faulty_records"].values()) == STATS["pairs"]


def test_within_treatment_noise_is_three_to_five_millimetres() -> None:
    low, p05, median, p95, high = STATS["within_treatment_sd_mm"]
    assert low > 2.0 and high < 7.0
    assert p05 >= 2.8 and p95 <= 5.8
    assert 3.6 <= median <= 4.8


def test_faults_are_two_and_a_half_to_five_valid_sds_per_pair() -> None:
    low, p05, median, p95, high = STATS["fault_offset_in_valid_sds"]
    assert low >= 2.2 and high <= 5.4  # the offset is rounded to whole millimetres
    assert 3.3 <= median <= 4.6
    assert p05 >= 2.4 and p95 <= 5.1


def test_every_faulty_reading_is_suspicious_and_never_absurd() -> None:
    low, _, median, _, high = STATS["faulty_reading_in_valid_sds"]
    assert core.FAULT_Z_BAND[0] <= low and high <= core.FAULT_Z_BAND[1]
    assert 3.0 <= median <= 5.0
    # the version 1.1.0 data had a median of 11 valid SDs (sci 3.4)
    assert median < 6


def test_corrected_contrasts_are_never_trivial_and_the_flip_designs_are_possible() -> None:
    low, _, median, _, _ = STATS["corrected_contrast_in_sds"]
    assert low >= core.MIN_CONTRAST_SD - 1e-9
    assert median >= 1.0
    assert STATS["shipped_contrast_in_sds"][0] > 0.2
    assert STATS["smallest_valid_count_per_treatment"] >= 5  # at least 3 are required
    assert 0.4 <= STATS["flipping_pairs"] / STATS["pairs"] <= 0.6
    assert STATS["flipping_pairs_with_one_record"] == 0  # one record cannot move a mean that far


def test_the_designs_keep_their_variety_after_calibration() -> None:
    for count, number in STATS["faulty_records"].items():
        assert number >= 0.15 * STATS["pairs"], count
    assert 0.4 <= STATS["positive_faults"] / STATS["pairs"] <= 0.6
    assert 0.4 <= STATS["faulty_fertilizer_a"] / STATS["pairs"] <= 0.6
    assert set(STATS["size_classes"]) == {"low", "mid", "high"}
    assert min(STATS["size_classes"].values()) >= 0.15 * STATS["pairs"]


DOC = Path(__file__).resolve().parents[2] / "docs" / "FIRST_ENVIRONMENT.md"


def _documented(name: str) -> dict:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(
        rf"<!-- {name}:begin -->\s*```json\n(.*?)\n```\s*<!-- {name}:end -->", text, re.DOTALL
    )
    assert match, f"docs/FIRST_ENVIRONMENT.md has no {name} block"
    return json.loads(match.group(1))


def test_the_documented_distribution_in_sd_units_is_the_live_one() -> None:
    """docs/FIRST_ENVIRONMENT.md section 6 prints the block that design_statistics computes."""
    assert _documented("design-distribution") == STATS
    text = DOC.read_text(encoding="utf-8")
    seen = round(100 * STATS["registers_with_a_leave_one_out_3sd_reading"] / STATS["pairs"])
    exact = round(
        100 * STATS["registers_where_that_rule_flags_exactly_the_faulty_records"] / STATS["pairs"]
    )
    assert f"in\n{seen}% of the registers" in text or f"in {seen}% of the registers" in text
    assert f"exactly the faulty records in {exact}%" in text.replace("\n", " ")


def test_the_noise_widths_give_the_documented_standard_deviations() -> None:
    sds = sorted(round(core.nominal_sd(w), 2) for w in core.NOISE_WIDTHS)
    assert sds == [3.46, 4.0, 4.55]
    assert all(3.0 <= sd <= 5.0 for sd in sds)


def test_a_design_never_fails_and_the_register_is_a_pure_function_of_the_stream() -> None:
    from cascadebench.seeds import DeterministicRNG, derive_seed

    for index in range(60):
        seed = derive_seed(SEED, "pure", index)
        first = core.draw_register(DeterministicRNG(seed, "render"))
        second = core.draw_register(DeterministicRNG(seed, "render"))
        assert first == second
        assert first[1]["design_try"] < core.DESIGN_TRIES


def test_no_instance_depends_on_the_hint_level_but_the_instruction_and_the_metadata() -> None:
    """The register of a pair does not depend on the level, so levels can be compared fairly."""
    for pair in range(4):
        correction = _rendered(2 * pair, SEED)
        other = _rendered(2 * pair, 8675309)
        assert (
            json.loads(correction.files["tests/reference.json"].content)["rows"]
            != json.loads(other.files["tests/reference.json"].content)["rows"]
        )
    pattern = re.compile(r"hint_level")
    assert not pattern.search(inspect.getsource(core.draw_register))
    assert not pattern.search(inspect.getsource(core._try_register))
