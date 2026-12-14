"""The generic scorer of every engine cell (copied into each task's ``tests/`` directory as ``score.py``).

Standard library only.  It knows no scenario and no correction: it asks two plug-in modules, the
scenario's verifier side (``scenario_verify``: the artifact specs, the exact expected facts of a
World, the figure parser, the tolerances) and the correction's (``correction_verify``: the targets,
what the candidate chose, the tables it edited), and it reads the hidden ``reference.json``, which
holds both Worlds as data.  It never loads, imports or executes anything from the candidate.

Per artifact three fact sets are compared: the baseline (the workspace the agent received), the
expected corrected facts (derived from the truth World by the scenario) and the candidate's.  An
artifact that the scenario derives facts for is compared by value (``kind`` decides the parser);
every other artifact is compared by the SHA-256 of its bytes.  The strict reward is 1 only if every
artifact is exact.  Diagnostics follow docs/METRICS.md sections 2, 3 and 10.

A scorer fault must raise (the verifier then leaves no reward file); candidate content must never
do so: every defect of a candidate is an ``InvalidArtifact`` or a fact that does not match.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__ and __package__.startswith("cascadebench"):
    from cascadebench.generate.engine import layers, model
    from cascadebench.generate.families import pipeline_kit_ext as kit_ext
    from cascadebench.generate.families import pipeline_kit_io as kit_io
    from cascadebench.generate.families import pipeline_kit_parse as kit_parse
    from cascadebench.generate.families import pipeline_kit_score as kit_score
else:  # copied next to the other modules in a task's tests/ directory
    # Only the modules shipped next to this file may be used.  An installed ``cascadebench`` (an
    # editable install of another revision, say) must never answer an import of the bundle, so
    # the package is made unimportable: every sibling then falls back to its sibling modules.
    for loaded in [n for n in sys.modules if n == "cascadebench" or n.startswith("cascadebench.")]:
        sys.modules.pop(loaded)  # a revision that is already imported is foreign too
    sys.modules["cascadebench"] = None  # type: ignore[assignment]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import engine_layers as layers
    import engine_model as model
    import pipeline_kit_ext as kit_ext
    import pipeline_kit_io as kit_io
    import pipeline_kit_parse as kit_parse
    import pipeline_kit_score as kit_score

InvalidArtifact = kit_io.InvalidArtifact
Parsed = kit_parse.Parsed
Facts = kit_parse.Facts
SCORER_ERRORS = (InvalidArtifact, KeyError, ValueError, ZeroDivisionError, TypeError)


def load_hooks(reference: dict[str, Any]) -> tuple[Any, Any]:
    """The scenario's and the correction's verifier modules (package or next to this file)."""
    if __package__ and __package__.startswith("cascadebench"):
        import importlib

        cell = reference["cell"]
        return (
            importlib.import_module(f"cascadebench.generate.scenarios.{cell['scenario']}_verify"),
            importlib.import_module(
                f"cascadebench.generate.corrections.{cell['correction']}_verify"
            ),
        )
    import correction_verify
    import scenario_verify

    return scenario_verify, correction_verify


# ----------------------------------------------------------------------------- generic parsers


def _typed(kind: str, text: str) -> Any:
    if kind == "int":
        return kit_parse.ascii_integer(text)
    if kind == "decimal":
        return kit_parse.ascii_decimal(text)
    if kind == "bool":
        if text not in ("true", "false"):
            raise InvalidArtifact("a flag must be true or false")
        return text == "true"
    return text


def parse_table(text: str, art: model.ArtifactSpec) -> Parsed:
    """A CSV table under its exact header; facts ``(*key, column)``, data ``{key: {column: value}}``."""
    facts: Facts = {}
    data: dict[Any, dict[str, Any]] = {}
    for cells in kit_parse.csv_table(text, art.header):
        row = {name: _typed(kind, cells[name]) for name, kind in art.columns}
        key = tuple(row[column] for column in art.key)
        index = key[0] if len(key) == 1 else key
        if index in data:
            raise InvalidArtifact("duplicate key in a table")
        data[index] = {k: v for k, v in row.items() if k not in art.key}
        facts.update({(*key, column): value for column, value in data[index].items()})
    if art.ordered:  # the rows keep their order: a fact of the artifact (FORMATS.md R13)
        facts[("order",)] = ",".join(str(index) for index in data)
    return Parsed(facts, data)


def _generic_parse(
    path: str, text: str, art: model.ArtifactSpec, scn: Any, zone: Any, grammar: dict[str, Any]
) -> Parsed:
    if art.kind in ("register", "csv", "claims", "keyvalue") and re.search("\r(?!\n)", text):
        # R1: a line ends with LF or CRLF; a lone carriage return, at the end of the file too, is no
        # line ending (M4b-06: the README block and the claim documents; M4c-05: a CSV table too)
        raise InvalidArtifact("a carriage return must be followed by a line feed")
    if art.kind in ("register", "csv"):
        return parse_table(text, art)
    if art.kind == "json":
        value = kit_parse.json_load(text)
        if not isinstance(value, dict):
            raise InvalidArtifact("expected a JSON object")
        return Parsed(kit_parse.flatten_facts(value))
    if art.kind == "toml":
        value = kit_parse.toml_load(text)
        return Parsed(kit_parse.flatten_facts(value), value)
    if art.kind == "claims":
        if re.search(r"^- \[claim:[a-z0-9_]+\](?! [^ \t])", text, re.M):
            raise InvalidArtifact("exactly one space follows the claim id")
        facts = kit_parse.parse_claim_lines(text, path, grammar, zone)
        if art.exact_prose:  # a hidden dependent: every sentence stays as it is
            facts[("prose",)] = kit_ext.claim_skeleton_digest(_layout(scn, text))
        return Parsed(facts)
    if art.kind == "keyvalue":
        kinds = scn.key_value_kinds(path)
        facts = kit_ext.parse_key_values(text, kinds)
        facts[("prose",)] = kit_ext.prose_digest(_layout(scn, text), kinds)
        return Parsed(facts)
    raise InvalidArtifact(f"no generic parser for {art.kind}")


def _layout(scn: Any, text: str) -> str:
    """The text whose lines the layout digest of a hidden dependent holds: the scenario's reading of
    its published rules (``prose_layout``: what R1 frees, such as trailing blanks and the final
    line ending), or the text as it is when the scenario has none."""
    layout = getattr(scn, "prose_layout", None)
    return text if layout is None else layout(text)


# ----------------------------------------------------------------------------- the score


def _kit_grammar(scn: Any) -> dict[str, Any]:
    return {
        claim.id: kit_parse.ClaimSpec(claim.document, claim.pattern(), claim.slot_kinds_for_kit())
        for claim in scn.claim_specs().values()
    }


def score(candidate_dir: Path, reference: dict[str, Any], scn: Any, cor: Any) -> dict[str, Any]:
    """Return the strict reward and the diagnostic metrics under the public scoring schema."""
    factors = model.Factors.from_params(reference["factors"])
    # the files of the ``cache`` layer are scratch space: never read, never scored (FORMATS.md R12)
    specs = {art.path: art for art in scn.artifact_specs(factors) if art.layer != "cache"}
    paths = sorted(reference["paths"])
    if sorted(specs) != paths:
        raise ValueError("reference paths and artifact specs differ")
    world_truth, world_obs = reference["world_truth"], reference["world_obs"]
    expected_values = scn.derive_expected(world_truth, factors)
    baseline_values = scn.derive_expected(world_obs, factors)
    if expected_values.keys() != baseline_values.keys() or not set(expected_values) <= set(paths):
        raise ValueError("derived artifacts of the two Worlds differ")
    digest = reference["sha256"]
    baseline = {p: baseline_values.get(p, {("sha256",): digest[p]}) for p in paths}
    expected = {p: expected_values.get(p, {("sha256",): digest[p]}) for p in paths}

    def same(path: str, key: tuple, left: Any, right: Any) -> bool:
        return kit_score.same_value(left, right, scn.tolerance(path, key))

    zone = kit_parse.ZoneRules(tuple(scn.UNTAGGED_WORDS))
    grammar = _kit_grammar(scn)
    raw: dict[str, str] = {}  # the SHA-256 of the bytes of every file that was read

    def parse(path: str, content: bytes) -> Parsed:
        raw[path] = kit_io.sha256_hex(content)
        if path not in expected_values:
            return Parsed({("sha256",): kit_io.sha256_hex(content)})
        text = kit_io.decode_text(content)
        special = scn.parse_special(path, text, specs[path], reference)
        return (
            special
            if special is not None
            else _generic_parse(path, text, specs[path], scn, zone, grammar)
        )

    parsed, errors = kit_ext.read_candidate(
        candidate_dir, paths, parse, {p: specs[p].max_bytes for p in paths}
    )
    components = {
        path: kit_score.analyze_component(
            path,
            baseline[path],
            expected[path],
            parsed[path].facts if path in parsed else {},
            same,
            errors.get(path),
        )
        for path in paths
    }
    if reference["arm"] != "correction":
        # The review selects nothing: no file changes (FORMATS.md R1).  A file that exists keeps its
        # exact bytes; the value facts above stay as diagnostics of what a change did.
        for path in paths:
            identical = raw.get(path) == digest[path]
            components[path]["correct"] = components[path]["correct"] and identical
            components[path]["unnecessary"] = components[path]["unnecessary"] or not identical
    edges = scn.edges(factors)
    editable = sorted(reference["editable"])
    downstream = [p for p in paths if specs[p].layer in ("generated", "manual")]
    affected = [p for p in downstream if components[p]["affected"]]

    def right(path: str, key: tuple) -> bool:
        actual = (
            parsed[path].facts.get(key, kit_score.MISSING) if path in parsed else kit_score.MISSING
        )
        return same(path, key, actual, expected[path][key])

    conclusions = scn.conclusions(factors)
    correct_conclusions = sum(right(path, key) for path, key in conclusions)
    documents = [p for p in paths if specs[p].kind == "claims"]
    # the layout fact of a hidden dependent is no claim: damage to prose is not a wrong claim
    reports = {
        p: kit_score.claim_report(
            p,
            {k: v for k, v in expected[p].items() if k != ("prose",)},
            parsed[p].facts if p in parsed else {},
            same,
        )
        for p in documents
    }
    claim_total = sum(total for total, _ in reports.values())
    untagged = sum(
        1 for p in documents if p in parsed for key in parsed[p].facts if key[0] == "untagged"
    )
    chosen = cor.chosen(parsed, reference)
    truth = cor.targets(reference)
    ident = kit_score.identification_metrics(chosen, truth)
    branch = [p for p in scn.branch_paths(factors) if p in paths]
    inputs_intact = _inputs_intact(cor, parsed, baseline, editable)
    return {
        "reward": int(all(result["correct"] for result in components.values())),
        "headline": {"preservation": "preservation_of_unaffected_information_by_artifact"},
        "metrics": {
            **kit_score.summary_metrics(components, affected, downstream),
            "scientific_conclusion_correctness": kit_score.fraction(
                correct_conclusions, len(conclusions)
            ),
            "end_to_end_workflow_consistency": _consistent(
                scn, cor, parsed, reference, components, specs, edges, editable, factors, same
            ),
            **ident,
            "false_targets": ident["false_exclusions"],
            "missed_targets": ident["missed_exclusions"],
            "claim_correctness": kit_score.fraction(
                sum(r for _, r in reports.values()), claim_total
            ),
            "claim_correctness_by_file": {
                p: kit_score.fraction(r, total) for p, (total, r) in reports.items()
            },
            "untagged_claims": untagged,
            "branch_b_byte_identity": (
                all(components[p]["correct"] for p in branch) if branch else None
            ),
            "inputs_intact": inputs_intact,
            "raw_data_integrity": inputs_intact,
            "unnecessary_modified_artifacts": sum(
                c["unnecessary"] for c in components.values() if c["unchanged_facts"]
            ),
        },
        "components": components,
    }


def _inputs_intact(
    cor: Any, parsed: dict[str, Parsed], baseline: dict[str, Facts], editable: list[str]
) -> bool:
    """No input cell outside ``editable_cell`` changed and no row was added or removed."""
    for path in editable:
        if path not in parsed:
            return False
        actual = parsed[path].facts
        if actual.keys() != baseline[path].keys():
            return False
        if any(
            actual[key] != value
            for key, value in baseline[path].items()
            if not cor.editable_cell(path, key)
        ):
            return False
    return True


def _consistent(
    scn: Any,
    cor: Any,
    parsed: dict[str, Parsed],
    reference: dict[str, Any],
    components: dict[str, dict[str, Any]],
    specs: dict[str, model.ArtifactSpec],
    edges: list[tuple[str, str, str]],
    editable: list[str],
    factors: model.Factors,
    same: Any,
) -> bool:
    """Whether the candidate's derived files follow from its own inputs (consistent, not correct)."""
    reached = layers.reachable(edges, editable)
    # the inputs, configuration and code that the *generated* files below the edit are built from
    # (the documents also quote an independent branch; its files are checked as unaffected files)
    built = {p for p in reached if specs[p].layer == "generated"}
    trusted = {
        p
        for p in layers.ancestors(edges, built)
        if specs[p].layer in ("input", "config", "code") and p not in editable
    }
    if not all(components[p]["correct"] for p in trusted):
        return False
    tables = cor.e2e_tables(parsed, reference)
    if tables is None:
        return False
    try:
        world = scn.candidate_world(reference["world_obs"], tables, parsed, reference)
        if world is None:
            return False
        derived = scn.derive_downstream(world, factors)
    except SCORER_ERRORS:
        return False
    return all(
        p in parsed and p in derived and kit_score.matches(p, parsed[p].facts, derived[p], same)
        for p in sorted(reached)
        if p in derived
    )


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: score.py CANDIDATE_DIR")
    with Path(__file__).with_name("reference.json").open(encoding="utf-8") as stream:
        reference = json.load(stream)
    scn, cor = load_hooks(reference)
    print(
        json.dumps(score(Path(sys.argv[1]), reference, scn, cor), allow_nan=False, sort_keys=True)
    )


def score_instance(candidate_dir: Path, reference: dict[str, Any]) -> dict[str, Any]:
    """In-repository entry point: load the plug-in modules named by the reference and score."""
    scn, cor = load_hooks(reference)
    return score(candidate_dir, reference, scn, cor)


if __name__ == "__main__":
    main()
