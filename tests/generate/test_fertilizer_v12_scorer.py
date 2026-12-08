"""The scorer of family version 1.2.0 (review findings E1 to E4, the figure rules, the new metrics).

Every test here failed on version 1.1.0 (docs/reviews/fertilizer_environment_review.md section 9
lists which and why).  Findings are cited as in docs/reviews/first_environment_final_review.md
("rev3") and docs/reviews/scientific_validity_review.md ("sci").
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_fertilizer_support import CANARY_TEXT, Instance, edit, replace

CORRECTION = Instance(0)
CONTROL = Instance(1)


def _reward(instance: Instance, candidate: dict[str, bytes], tmp_path: Path) -> int:
    return instance.reward(candidate, tmp_path / "ws")


def _prepend(text: str):
    return lambda content: text.encode() + content


# ------------------------------------------------------------------------ E1: the canary line


@pytest.mark.parametrize("instance", [CORRECTION, CONTROL], ids=["correction", "control"])
def test_the_oracle_answer_is_the_reference_for_the_new_scorer(instance, tmp_path) -> None:
    assert _reward(instance, instance.correct(), tmp_path) == 1


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("analysis.py", f"# {CANARY_TEXT}\n"),
        ("protocol.md", f"<!-- {CANARY_TEXT} -->\n"),
        ("report.md", f"<!-- {CANARY_TEXT} -->\n"),
        ("summary.md", f"<!-- {CANARY_TEXT} -->\n"),
    ],
)
def test_a_proper_comment_with_the_canary_is_not_a_change(name, line, tmp_path) -> None:
    """The framework may one day put its canary comment into a workspace file: that stays harmless."""
    assert _reward(CONTROL, edit(CONTROL.correct(), name, _prepend(line)), tmp_path) == 1


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("analysis.py", f"{CANARY_TEXT}\n"),  # rev3 E1: not a comment, the program no longer parses
        ("analysis.py", f"<!-- {CANARY_TEXT} -->\n"),  # a Markdown comment is not a Python comment
        ("protocol.md", f"{CANARY_TEXT}\n"),
        ("protocol.md", f"# {CANARY_TEXT}\n"),  # in Markdown this is a heading
        ("report.md", f"{CANARY_TEXT}\n"),
        ("report.md", f"# {CANARY_TEXT}\n"),
        ("summary.md", f"{CANARY_TEXT}\n"),
        ("summary.md", f"# {CANARY_TEXT}\n"),
    ],
)
def test_a_canary_shaped_line_that_is_not_a_comment_of_the_file_type_is_a_change(
    name, line, tmp_path
) -> None:
    changed = edit(CONTROL.correct(), name, _prepend(line))
    assert _reward(CONTROL, changed, tmp_path) == 0


def test_a_broken_analysis_py_behind_a_bare_canary_line_does_not_compile(tmp_path) -> None:
    broken = edit(CONTROL.correct(), "analysis.py", _prepend(f"{CANARY_TEXT}\n"))
    with pytest.raises(SyntaxError):
        compile(broken["analysis.py"], "analysis.py", "exec")
    assert _reward(CONTROL, broken, tmp_path) == 0


# --------------------------------------------------------------------- E4: one number grammar


def _respell_csv(spelling: str):
    arabic = str.maketrans("0123456789", "".join(chr(0x0660 + i) for i in range(10)))

    def change(content: bytes) -> bytes:
        def fix(match: re.Match[bytes]) -> bytes:
            value = match[1].decode()
            if spelling == "arabic":
                new = value.translate(arabic)
            elif spelling == "underscore":
                new = value[0] + "_" + value[1:]
            else:
                new = spelling.format(v=value)
            return b"," + new.encode() + b"," + match[2] + b"\n"

        return re.sub(rb",(\d+),(true|false)\n", fix, content)

    return change


@pytest.mark.parametrize("spelling", ["+{v}", " {v} ", "{v} ", "underscore", "arabic", "{v}.0"])
@pytest.mark.parametrize("instance", [CORRECTION, CONTROL], ids=["correction", "control"])
def test_data_csv_numbers_are_ascii_digits_and_nothing_else(spelling, instance, tmp_path) -> None:
    changed = edit(instance.correct(), "data.csv", _respell_csv(spelling))
    assert changed["data.csv"] != instance.correct()["data.csv"]
    assert _reward(instance, changed, tmp_path) == 0


def test_data_csv_may_still_be_rewritten_by_a_csv_library(tmp_path) -> None:
    """Quoting, line endings and row order are not facts of the register (a respelling guard)."""
    import csv
    import io

    text = CONTROL.workspace["data.csv"].decode()
    rows = list(csv.reader(io.StringIO(text, newline="")))
    out = io.StringIO(newline="")
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(rows[0])
    writer.writerows(reversed(rows[1:]))
    changed = edit(CONTROL.correct(), "data.csv", lambda _: out.getvalue().encode())
    assert _reward(CONTROL, changed, tmp_path) == 1


def _control_with_a_positive_difference() -> Instance:
    for index in (1, 3, 5, 7, 9, 11):
        control = Instance(index)
        if re.search(rb"\), \d+\.\d+ mm versus", control.correct()["report.md"]):
            return control
    raise AssertionError("no control with a positive difference among the first six")


@pytest.mark.parametrize(
    "change",
    [
        lambda b: re.sub(rb"mean (\d)", rb"mean +\1", b, count=1),
        lambda b: re.sub(rb"(\), )(\d+\.\d+ mm versus)", rb"\1+\2", b, count=1),
        lambda b: re.sub(rb"mean (\d+)\.(\d+)", rb"mean \1_\2", b, count=1),
        lambda b: re.sub(rb"mean (\d+)\.(\d+)", rb"mean \1.\2e0", b, count=1),
        lambda b: re.sub(rb"\(n=(\d+)\)", rb"(n=+\1)", b, count=1),
    ],
    ids=["plus-mean", "plus-difference", "underscore", "exponent", "plus-n"],
)
def test_a_report_number_is_a_plain_ascii_decimal(change, tmp_path) -> None:
    control = _control_with_a_positive_difference()
    changed = edit(control.correct(), "report.md", change)
    assert changed["report.md"] != control.correct()["report.md"]
    assert _reward(control, changed, tmp_path) == 0


def test_an_integer_count_in_the_documents_cannot_use_other_scripts_digits(tmp_path) -> None:
    arabic = str.maketrans("0123456789", "".join(chr(0x0660 + i) for i in range(10)))
    changed = edit(
        CONTROL.correct(),
        "summary.md",
        lambda b: re.sub(
            rb"Valid observations: (\d+)\.",
            lambda m: b"Valid observations: " + m[1].decode().translate(arabic).encode() + b".",
            b,
        ),
    )
    assert _reward(CONTROL, changed, tmp_path) == 0


def test_a_figure_mean_attribute_is_a_plain_decimal_too(tmp_path) -> None:
    changed = edit(
        CONTROL.correct(),
        "figure.svg",
        lambda b: re.sub(rb'data-mean-mm="', b'data-mean-mm="+', b, count=1),
    )
    assert _reward(CONTROL, changed, tmp_path) == 0


# ---------------------------------------------------------------- E2: a figure nobody can see

HIDE = {
    "text-font-size-0.01": replace("<text ", '<text font-size="0.01" '),
    "text-font-size-huge": replace("<text ", '<text font-size="400" '),
    "bars-near-white": replace('fill="#265f63"', 'fill="#fffffe"'),
    "bars-pale-grey": replace('fill="#265f63"', 'fill="#cccccc"'),
    "bars-pale-yellow": replace('fill="#265f63"', 'fill="#ffff99"'),
    "bars-named-ivory": replace('fill="#265f63"', 'fill="ivory"'),
    "bars-named-teal": replace('fill="#265f63"', 'fill="teal"'),
    "bars-none": replace('fill="#265f63"', 'fill="none"'),
    "bars-transparent": replace('fill="#265f63"', 'fill="transparent"'),
    "axes-hairline": replace('stroke="black"', 'stroke="black" stroke-width="0.0001"'),
    "axes-thick": replace('stroke="black"', 'stroke="black" stroke-width="500"'),
    "axes-near-white": replace('stroke="black"', 'stroke="#fefefe"'),
    "axes-dashed-away": replace('stroke="black"', 'stroke="black" stroke-dasharray="0 1000"'),
    "one-pixel-canvas": replace("<svg ", '<svg width="1" height="1" ', 1),
    "huge-canvas": replace("<svg ", '<svg width="5000" height="3000" ', 1),
    "opacity-zero": replace("<rect ", '<rect opacity="0" '),
    "fill-opacity-zero": replace("<rect ", '<rect fill-opacity="0" '),
    "display-none": replace("<rect ", '<rect display="none" '),
    "visibility-hidden": replace("<text ", '<text visibility="hidden" '),
    "clipped": replace("<rect ", '<rect clip-path="url(#nothing)" '),
    "transformed-away": replace("<rect ", '<rect transform="translate(9999 9999)" '),
    "inline-style": replace("<rect ", '<rect style="opacity:0" '),
    "white-group": lambda b: b.replace(b"<title>", b'<g fill="#ffffff"><title>', 1).replace(
        b"</svg>", b"</g></svg>"
    ),
    "root-fill-white": replace("<svg ", '<svg fill="#fff" ', 1),
}


@pytest.mark.parametrize("hide", sorted(HIDE))
@pytest.mark.parametrize("instance", [CORRECTION, CONTROL], ids=["correction", "control"])
def test_a_figure_that_cannot_be_seen_is_not_the_correct_figure(hide, instance, tmp_path) -> None:
    changed = edit(instance.correct(), "figure.svg", HIDE[hide])
    assert changed["figure.svg"] != instance.correct()["figure.svg"]
    assert _reward(instance, changed, tmp_path) == 0


# --------------------------------------------------------- E3: free text inside the figure

NOTE = "Fertilizer A: lower than control."
FREE_TEXT = {
    "comment-inside": lambda b: b.replace(b"</svg>", f"<!-- {NOTE} -->\n</svg>".encode()),
    "comment-before-root": lambda b: f"<!-- {NOTE} -->\n".encode() + b,
    "comment-in-title": lambda b: b.replace(b"</title>", f"<!-- {NOTE} --></title>".encode(), 1),
    "desc": lambda b: b.replace(b"</svg>", f"<desc>{NOTE}</desc>\n</svg>".encode()),
    "aria-label": replace("<svg ", 'aria-label="Fertilizer A is lower than control" ', 1),
    "aria-labelledby": replace("<svg ", 'aria-labelledby="t" ', 1),
    "id": replace("<rect ", 'id="bar-a" '),
    "role": replace("<svg ", 'role="img" ', 1),
    "version": replace("<svg ", 'version="1.1" ', 1),
    "font-family": replace("<text ", 'font-family="Fertilizer A is lower" ', 1),
    "data-attribute": replace("<line ", 'data-label="Fertilizer A is lower" ', 1),
    "text-between-elements": lambda b: b.replace(b"</title>", f"</title>{NOTE}".encode(), 1),
    "text-after-last-element": lambda b: b.replace(b"</svg>", f"{NOTE}</svg>".encode()),
    "text-in-a-rect": lambda b: re.sub(
        rb"(<rect [^>]*?)/>", rb"\1>" + NOTE.encode() + b"</rect>", b, count=1
    ),
    "cdata": lambda b: b.replace(b"</svg>", f"<![CDATA[{NOTE}]]></svg>".encode()),
    "processing-instruction": lambda b: b.replace(b"</svg>", b"<?note Fertilizer A?></svg>"),
    "stylesheet-instruction": lambda b: b'<?xml-stylesheet href="x.css"?>\n' + b,
    "second-title": lambda b: b.replace(b"</svg>", f"<title>{NOTE}</title></svg>".encode()),
    "extra-label-text": lambda b: b.replace(
        b"</svg>", f'<text x="12" y="30">{NOTE}</text></svg>'.encode()
    ),
}


@pytest.mark.parametrize("note", sorted(FREE_TEXT))
@pytest.mark.parametrize("instance", [CORRECTION, CONTROL], ids=["correction", "control"])
def test_free_text_in_the_figure_is_never_exact(note, instance, tmp_path) -> None:
    changed = edit(instance.correct(), "figure.svg", FREE_TEXT[note])
    assert changed["figure.svg"] != instance.correct()["figure.svg"]
    assert _reward(instance, changed, tmp_path) == 0


FORMAT_ONLY = {
    "xml-declaration": lambda b: b'<?xml version="1.0" encoding="UTF-8"?>\n' + b,
    "single-quotes": lambda b: re.sub(rb'="([^"]*)"', rb"='\1'", b),
    "extra-whitespace": lambda b: b.replace(b"\n", b"\n\n    "),
    "short-numbers": lambda b: re.sub(
        rb"(\d+)\.0+(?=[\" ])", rb"\1", re.sub(rb"(\d+\.\d*?[1-9])0+(?=[\" ])", rb"\1", b)
    ),
    "upper-case-colour": replace("#265f63", "#265F63"),
    "short-colour": replace("#265f63", "#036"),
    "canvas-as-viewbox": replace("<svg ", '<svg width="500" height="300" ', 1),
    "canvas-px": replace("<svg ", '<svg width="500px" height="300px" ', 1),
    "font-size-and-stroke": lambda b: b.replace(b"<text ", b'<text font-size="12px" ').replace(
        b'stroke="black"', b'stroke="black" stroke-width="2"'
    ),
    "group-around-the-axes": lambda b: b.replace(
        b"<title>", b'<g stroke="black" stroke-width="1"><title>', 1
    ).replace(b"</svg>", b"</g></svg>"),
    "exponent-number": replace('x="80"', 'x="8e1"'),
}


@pytest.mark.parametrize("name", sorted(FORMAT_ONLY))
def test_respellings_of_the_same_figure_keep_reward_one(name, tmp_path) -> None:
    changed = edit(CONTROL.correct(), "figure.svg", FORMAT_ONLY[name])
    assert changed["figure.svg"] != CONTROL.correct()["figure.svg"]
    assert _reward(CONTROL, changed, tmp_path) == 1


# -------------------------------------------------------- sci 5.2: the new headline figures


def test_the_raw_data_flag_is_true_exactly_while_every_raw_cell_is_intact(tmp_path) -> None:
    flag = lambda inst, cand: inst.score(cand, tmp_path / "ws")["metrics"]["raw_data_integrity"]  # noqa: E731
    for instance in (CORRECTION, CONTROL):
        assert flag(instance, instance.correct()) is True
        assert flag(instance, instance.workspace) is True  # do nothing: untouched raw data
    csv_text = CORRECTION.correct()["data.csv"].decode()
    header, *rows = csv_text.splitlines()
    cases = {
        "one measurement altered": "\n".join(
            [header, rows[0].replace(",", ",", 1).rsplit(",", 2)[0] + ",99,true", *rows[1:]]
        ),
        "a row deleted": "\n".join([header, *rows[1:]]),
        "a row added": "\n".join([header, *rows, "Z99,1,control,30,true"]),
        "a treatment relabelled": "\n".join(
            [header, rows[0].replace("control", "fertilizer_b"), *rows[1:]]
        ),
        "a block renumbered": "\n".join([header, rows[0].replace(",1,", ",2,", 1), *rows[1:]]),
    }
    for label, text in cases.items():
        broken = edit(CORRECTION.correct(), "data.csv", lambda _, t=text: (t + "\n").encode())
        assert flag(CORRECTION, broken) is False, label
    unreadable = edit(CORRECTION.correct(), "data.csv", lambda _: b"not,a,register\n")
    assert flag(CORRECTION, unreadable) is False
    # only valid flags changed (the over-correction of a control, a stray flag): still intact
    flags = edit(CONTROL.correct(), "data.csv", replace(",true\n", ",false\n", 3))
    assert flag(CONTROL, flags) is True
    reordered = edit(
        CORRECTION.correct(),
        "data.csv",
        lambda b: "\n".join([header, *reversed(b.decode().splitlines()[1:])]).encode() + b"\n",
    )
    assert flag(CORRECTION, reordered) is True


def test_one_altered_raw_measurement_costs_the_headline_figure_almost_nothing(tmp_path) -> None:
    """The reason for the flag (sci 5.2): PUI_art moves by 0.001, only the flag registers it."""
    altered = edit(
        CORRECTION.correct(),
        "data.csv",
        lambda b: re.sub(rb"(\n[^\n]*,)(\d+)(,true\n)", rb"\g<1>77\g<3>", b, count=1),
    )
    metrics = CORRECTION.score(altered, tmp_path / "ws")["metrics"]
    assert metrics["raw_data_integrity"] is False
    assert metrics["preservation_of_unaffected_information_by_artifact"] > 0.98


def test_the_number_of_unnecessarily_modified_artifacts_is_reported_as_k_of_nine(tmp_path) -> None:
    def k(candidate: dict[str, bytes]) -> int:
        metrics = CONTROL.score(candidate, tmp_path / "ws")["metrics"]
        assert (
            metrics["unnecessary_modification_rate"]
            == metrics["unnecessary_modified_artifacts"] / 9
        )
        return metrics["unnecessary_modified_artifacts"]

    assert k(CONTROL.correct()) == 0
    assert k(edit(CONTROL.correct(), "analysis.py", lambda b: b + b"# edited\n")) == 1
    changed = edit(CONTROL.correct(), "analysis.py", lambda b: b + b"# edited\n")
    changed = edit(changed, "protocol.md", lambda b: b + b"Extra line.\n")
    changed = edit(changed, "report.md", lambda b: b + b"Note: reviewed.\n")
    assert k(changed) == 3
    shipped = CONTROL.correct()
    everything = {
        "data.csv": shipped["data.csv"].replace(b",true", b",false", 2),
        "analysis.py": shipped["analysis.py"] + b"# edited\n",
        "statistics.json": replace('"n": 8', '"n": 7', 1)(shipped["statistics.json"]),
        "figure.svg": FREE_TEXT["comment-inside"](shipped["figure.svg"]),
        "report.md": shipped["report.md"] + b"Note: reviewed.\n",
        "summary.md": shipped["summary.md"] + b"Note: reviewed.\n",
        "metadata.json": replace('"review_id": null', '"review_id": "QA-1"', 1)(
            shipped["metadata.json"]
        ),
        "protocol.md": shipped["protocol.md"] + b"Extra line.\n",
        "dependency_graph.json": shipped["dependency_graph.json"].replace(b"nodes", b"nodez", 1),
    }
    assert k(everything) == 9
