"""The two additive kit extensions (``pipeline_kit_ext``) and the freeze of the three kit modules.

* the frozen modules keep their pinned bytes (the digests that ``test_pipeline_golden`` pins);
* ``read_candidate`` with ``limits`` is a superset of the frozen ``read_candidate``: without limits it
  gives the same answer on random directories (differential), and a limit moves exactly the
  boundary it states;
* ``parse_key_values`` agrees with an independent line-by-line reader on random documents, never
  raises on hostile ones and never takes quadratic time.
"""

from __future__ import annotations

import os
import random
import time
from pathlib import Path

import pytest
import test_pipeline_golden as golden

from cascadebench.generate.families import pipeline_kit_ext as ext
from cascadebench.generate.families import pipeline_kit_io as kit_io
from cascadebench.generate.families import pipeline_kit_parse as kit_parse
from cascadebench.generate.families import pipeline_kit_score as kit_score

FAMILIES = Path(kit_io.__file__).resolve().parent


def test_the_three_frozen_kit_modules_keep_the_bytes_that_the_golden_test_pins() -> None:
    """The kit files shipped by fertilizer-pipeline 1.0.0 are exactly the pinned ones."""
    golden.test_the_shipped_programs_are_pinned()


def test_the_v100_corpus_still_passes_unchanged() -> None:
    """The 1.0.0 shipped scorer and the independent one still agree on its mutant corpus.

    The campaign of ``test_pipeline_differential`` is the regression oracle of the kit; here one
    instance is run with the kit as it is next to the extension (nothing of the extension is
    imported by the 1.0.0 scorer), so a kit change that moved a verdict would show up in both suites.
    """
    import test_pipeline_differential as differential
    import test_pipeline_support as pipeline

    report = differential.run_instance(
        10, pipeline.PUBLIC, sample=0.06, composites=12, byte_count=30, seed=4242, keep=5
    )
    assert report["crashes"] == []
    assert report["reward_disagreements"] == [] and report["metric_disagreements"] == []
    assert report["false_accepts"] == [] and report["false_rejects"] == []
    assert report["structured"] >= 100 and report["rewards"]["1"] >= 1


def _text(content: bytes) -> str:
    return content.decode("utf-8")


def _tree(root: Path, rng: random.Random) -> list[str]:
    """A random candidate directory: regular files of assorted sizes and some hostile entries."""
    paths = []
    for index in range(rng.randint(3, 9)):
        name = rng.choice(("a", "b/c", "d/e/f", "g")) + f"{index}.txt"
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        kind = rng.choice(
            ("small", "small", "edge", "large", "nul", "empty", "fifo", "link", "dir")
        )
        if kind == "small":
            target.write_bytes(bytes(rng.randrange(32, 127) for _ in range(rng.randint(1, 50))))
        elif kind == "edge":
            target.write_bytes(b"x" * rng.choice((1024, 1025, 2047, 2048, 2049)))
        elif kind == "large":
            target.write_bytes(b"y" * rng.randint(3000, 6000))
        elif kind == "nul":
            target.write_bytes(b"ab\x00cd")
        elif kind == "empty":
            target.write_bytes(b"")
        elif kind == "fifo":
            os.mkfifo(target)
        elif kind == "link":
            target.symlink_to(root / "elsewhere")
        else:
            target.mkdir()
        paths.append(name)
    paths.append("never/written.txt")
    return paths


def test_without_limits_read_candidate_answers_like_the_frozen_function(tmp_path: Path) -> None:
    rng = random.Random(20261208)
    for case in range(60):
        root = tmp_path / f"case{case}"
        root.mkdir()
        paths = _tree(root, rng)
        old = kit_score.read_candidate(
            root, paths, lambda _p, c: kit_parse.Parsed({("n",): len(c)})
        )
        new = ext.read_candidate(root, paths, lambda _p, c: kit_parse.Parsed({("n",): len(c)}))
        assert (old[0].keys(), old[1]) == (new[0].keys(), new[1]), case
        assert {p: v.facts for p, v in old[0].items()} == {p: v.facts for p, v in new[0].items()}


def test_a_limit_moves_exactly_the_boundary_it_states(tmp_path: Path) -> None:
    for size in (1, 99, 100, 101, 1000):
        (tmp_path / f"f{size}.txt").write_bytes(b"z" * size)
    paths = [f"f{s}.txt" for s in (1, 99, 100, 101, 1000)]
    parsed, errors = ext.read_candidate(
        tmp_path, paths, lambda _p, c: len(c), limits={path: 100 for path in paths}
    )
    assert sorted(parsed) == ["f1.txt", "f100.txt", "f99.txt"]
    assert sorted(errors) == ["f1000.txt", "f101.txt"]
    # a larger limit than the default reads what the default refuses; the default is unchanged
    big = tmp_path / "big.txt"
    big.write_bytes(b"q" * (200 * 1024))
    parsed, errors = ext.read_candidate(tmp_path, ["big.txt"], lambda _p, c: len(c))
    assert errors == {"big.txt": "artifact exceeds verifier size limit"} and not parsed
    parsed, errors = ext.read_candidate(
        tmp_path, ["big.txt"], lambda _p, c: len(c), limits={"big.txt": 512 * 1024}
    )
    assert parsed == {"big.txt": 200 * 1024} and not errors


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "9", ext.HARD_LIMIT + 1])
def test_a_malformed_limit_is_a_spec_fault_and_raises(tmp_path: Path, bad: object) -> None:
    with pytest.raises(ValueError):
        ext.read_candidate(tmp_path, ["a"], lambda _p, c: c, limits={"a": bad})  # type: ignore[dict-item]


def test_an_unavailable_directory_marks_every_path(tmp_path: Path) -> None:
    parsed, errors = ext.read_candidate(
        tmp_path / "missing", ["a", "b"], lambda _p, c: c, limits={"a": 5}
    )
    assert parsed == {} and errors == dict.fromkeys(["a", "b"], "unavailable artifact directory")


# ----------------------------------------------------------------------------- key: value


def _reference_key_values(text: str, keys: dict[str, str]) -> dict:
    """An independent reader: split each line, validate by hand, no regular expression."""
    out: dict = {}
    extra = 0
    for line in text.split("\n"):
        line = line.removesuffix("\r")
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        if key not in keys or not key or not (key[0].isascii() and key[0].islower()):
            continue
        if any(not (c.isascii() and (c.islower() or c.isdigit() or c == "_")) for c in key):
            continue
        if not rest or rest[0] not in " \t" or not rest.strip(" \t"):
            continue
        value = rest.strip(" \t")
        kind = keys[key]

        def digits(part: str) -> bool:
            return part.isascii() and part.isdigit()

        try:
            body = value[1:] if value[:1] in ("+", "-") else value
            if kind == "int":
                if not digits(body):
                    raise ValueError
                parsed: object = int(value)
            elif kind == "decimal":
                left, point, right = body.partition(".")
                if point:
                    if not digits(right) or (left and not digits(left)) or "." in right:
                        raise ValueError
                elif not digits(body):
                    raise ValueError
                parsed = float(value)
                if parsed in (float("inf"), float("-inf")):
                    raise ValueError
            else:
                parsed = value
        except ValueError:
            out[("extra", extra)] = line
            extra += 1
            continue
        if (key,) in out:
            out[("extra", extra)] = line
            extra += 1
        else:
            out[(key,)] = parsed
    return out


KEYS = {"n": "int", "mean_a": "decimal", "leader": "word", "sd_control": "decimal"}


def test_a_block_round_trips_and_prose_is_ignored() -> None:
    text = "\n".join(
        [
            "# Collaborator note",
            "Free prose with 12 digits, the words higher and lower: and a colon.",
            "```",
            "n: 40",
            "mean_a: 31.250",
            "leader: B",
            "```",
            "unknown_key: 7",
            "sd_control:\t4.100  ",
            "N: 5",
            " n: 99",
        ]
    )
    assert ext.parse_key_values(text, KEYS) == {
        ("n",): 40,
        ("mean_a",): 31.25,
        ("leader",): "B",
        ("sd_control",): 4.1,
    }


def test_a_repeated_or_malformed_declared_key_is_an_extra_fact_and_a_missing_one_is_missing() -> (
    None
):
    facts = ext.parse_key_values("n: 4\nn: 5\nmean_a: 1e5\nleader:  \nsd_control: -.5", KEYS)
    assert facts == {
        ("n",): 4,
        ("sd_control",): -0.5,
        ("extra", 0): "n: 5",
        ("extra", 1): "mean_a: 1e5",
    }
    assert ("leader",) not in facts and ("mean_a",) not in facts


def _random_document(rng: random.Random) -> str:
    atoms = [
        "n: 3",
        "n: +3",
        "n: -03",
        "n: 3.0",
        "n: " + chr(0x663),
        "n: 1_0",
        "n: ++1",
        "mean_a: 1.5",
        "mean_a: .5",
        "mean_a: 5.",
        "mean_a: 1,5",
        "mean_a: 1e3",
        "mean_a: " + chr(0x661) + "." + chr(0x665),
        "leader: A",
        "leader: ",
        "leader:B",
        "leader:\tB B",
        "sd_control: 0.0",
        "sd_control: nan",
        "sd_control: 9" * 1,
        "n: " + "9" * 5000,
        "mean_a: " + "9" * 400,
        "N: 1",
        "n :1",
        "plain prose",
        "",
        "```",
        "   n: 2",
        "x" * 300,
    ]
    lines = [rng.choice(atoms) for _ in range(rng.randint(1, 12))]
    glue = rng.choice(("\n", "\r\n", "\n\n"))
    text = glue.join(lines)
    return text + rng.choice(("", "\n", "\r"))


def test_the_parser_agrees_with_an_independent_reader_on_random_documents() -> None:
    rng = random.Random(7)
    for _ in range(2000):
        document = _random_document(rng)
        assert ext.parse_key_values(document, KEYS) == _reference_key_values(document, KEYS), (
            document
        )


def test_hostile_documents_never_raise_and_are_fast() -> None:
    hostile = [
        "n: " + "9" * 125_000,
        "n: x" + " " * 120_000 + "y",
        "mean_a: " + "1" * 60_000 + "." + "9" * 60_000,
        "\x00n: 4\n" * 5000,
        "n:\t" * 40_000,
        ("leader: A\n" * 20_000),
        "n: 3\r" * 10_000,
        "\ufeffn: 3",
        "n: 3\u2028n: 4",
    ]
    start = time.perf_counter()
    for text in hostile:
        facts = ext.parse_key_values(text, KEYS)
        assert all(isinstance(key, tuple) for key in facts)
    assert time.perf_counter() - start < 3.0
    with pytest.raises(ValueError):
        ext.parse_key_values("n: 1", {"n": "float"})


def test_the_kit_extension_is_importable_from_a_tests_directory(tmp_path: Path) -> None:
    """The module imports its kit through a fallback, so it works next to ``score.py``."""
    import subprocess
    import sys

    for name in ("pipeline_kit_io", "pipeline_kit_parse", "pipeline_kit_score", "pipeline_kit_ext"):
        (tmp_path / f"{name}.py").write_bytes((FAMILIES / f"{name}.py").read_bytes())
    (tmp_path / "probe.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))\n"
        "import pipeline_kit_ext as ext\n"
        "print(sorted(ext.parse_key_values('n: 4', {'n': 'int'})))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", str(tmp_path / "probe.py")],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[('n',)]"
