"""Scorer-side behavioural check: run the candidate on hidden probes, compare output facts.

Standard library only; copy it next to ``pipeline_sandbox.py`` (``tests/``).  A *probe* is one
hidden scenario: staged inputs, command-line arguments, the output files to collect, and the
facts those files must contain, computed by the scorer independently of the candidate (from the
hidden reference, never by running anything the agent wrote).  ``score_behaviour`` runs every
probe through the sandbox and returns a metric of exactly 1 or 0 with a machine-readable reason.

What is and is not a score (docs/SANDBOX.md section 6):

* a candidate that crashes, times out, is killed, writes too much, writes nothing, writes
  something unparseable or writes the wrong facts scores 0 and says why;
* a sandbox fault (``SandboxError``: not root, ``/tests`` readable, no working directory, a failing
  *control run*...) is raised, never scored.  The caller must let it propagate so that no reward
  file is written and Harbor reports a verifier error.

The candidate's files are untrusted data: this module parses them with a strict JSON reader
(UTF-8, no duplicate keys, no NaN or Infinity, bounded depth and size) or with the parser the
family supplies, and compares typed facts.  It never evaluates, imports or executes them.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

try:
    from . import pipeline_sandbox as sandbox
except ImportError:  # copied next to the scorer: import as a top-level module
    import pipeline_sandbox as sandbox  # type: ignore[no-redef]

Fact = None | bool | int | float | str
Facts = Mapping[str, Fact]

#: Default absolute tolerance for floating-point facts (the families' three-decimal rule).
DEFAULT_ABS_TOL: Final = 0.0005
MAX_DEPTH: Final = 8
MAX_LEAVES: Final = 5000
MAX_MISMATCHES: Final = 10


class OutputProblem(Exception):
    """A candidate output file is not acceptable data; ``code`` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ----------------------------------------------------------------------------- parsing


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in items:
        if key in found:
            raise OutputProblem("duplicate_key")
        found[key] = value
    return found


def _constant(_name: str) -> Any:
    raise OutputProblem("non_finite_number")


def _float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise OutputProblem("non_finite_number")
    return value


def strict_json_loads(data: bytes) -> Any:
    """Parse untrusted JSON bytes strictly, or raise ``OutputProblem``."""
    if not isinstance(data, bytes | bytearray):
        raise OutputProblem("not_bytes")
    if bytes(data[:3]) == b"\xef\xbb\xbf":
        raise OutputProblem("byte_order_mark")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OutputProblem("not_utf8") from exc
    try:
        return json.loads(
            text, object_pairs_hook=_pairs, parse_constant=_constant, parse_float=_float
        )
    except OutputProblem:
        raise
    except (ValueError, RecursionError) as exc:
        raise OutputProblem("invalid_json") from exc


def _escape(key: str) -> str:
    # "#" too: ``path#object`` / ``path#array`` are the count facts, a member called "a#object" must not collide with them
    return key.replace("~", "~0").replace("/", "~1").replace("#", "~2")


def flatten_facts(
    value: Any, *, max_depth: int = MAX_DEPTH, max_leaves: int = MAX_LEAVES
) -> dict[str, Fact]:
    """Flatten a JSON-like value into ``{path: scalar}``, with a count fact for every container.

    The families compute their expected answer as a plain Python value and flatten it with this
    function, so that expected and observed facts are built the same way.  ``path#object`` and
    ``path#array`` hold the number of children, which makes a missing, extra or retyped
    container a difference even when it is empty.
    """
    facts: dict[str, Fact] = {}

    def walk(node: Any, path: str, depth: int) -> None:
        if depth > max_depth:
            raise OutputProblem("too_deep")
        if len(facts) > max_leaves:
            raise OutputProblem("too_many_values")
        if isinstance(node, dict):
            facts[f"{path}#object"] = len(node)
            for key, child in node.items():
                if not isinstance(key, str):
                    raise OutputProblem("non_string_key")
                walk(child, f"{path}/{_escape(key)}", depth + 1)
        elif isinstance(node, list | tuple):
            facts[f"{path}#array"] = len(node)
            for index, child in enumerate(node):
                walk(child, f"{path}/{index}", depth + 1)
        elif node is None or isinstance(node, bool | int | float | str):
            if isinstance(node, float) and not math.isfinite(node):
                raise OutputProblem("non_finite_number")
            facts[path or "/"] = node
        else:
            raise OutputProblem("unsupported_value")

    walk(value, "", 0)
    return facts


def parse_json_facts(data: bytes) -> dict[str, Fact]:
    """The default parser: strict JSON, flattened to facts."""
    return flatten_facts(strict_json_loads(data))


# ----------------------------------------------------------------------------- comparing


@dataclass(frozen=True)
class Mismatch:
    kind: str  # missing | extra | type | value
    key: str
    expected: Fact
    observed: Fact

    def to_record(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "key": sandbox.safe_text(self.key, limit=120),
            "expected": _safe_fact(self.expected),
            "observed": _safe_fact(self.observed),
        }


def _safe_fact(value: Fact) -> Any:
    if isinstance(value, str):
        return sandbox.safe_text(value, limit=120)
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 128:
        return f"<integer of {value.bit_length()} bits>"  # a record must stay small whatever the candidate wrote
    return value


def _number(value: Fact) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _as_float(value: int | float) -> float:
    """``float(value)``; an integer too large for a float is infinite (never an ``OverflowError``).

    A candidate chooses the digits of the numbers it writes: ``float(10**400)`` raises, and an
    exception here would crash the scorer, that is a verifier error instead of a metric of 0.
    """
    try:
        return float(value)
    except OverflowError:
        return math.inf


def compare_facts(
    expected: Facts,
    observed: Facts,
    *,
    abs_tol: float = DEFAULT_ABS_TOL,
    tolerances: Mapping[str, float] | None = None,
) -> list[Mismatch]:
    """Every difference between the expected and the observed facts (empty means equal).

    Integers must be integers and equal; floats may differ by ``abs_tol`` (or the per-key value
    in ``tolerances``) and may be given as integers; strings, booleans and ``None`` must be equal
    and of the same type.  Missing and extra keys are differences.
    """
    tolerances = tolerances or {}
    found: list[Mismatch] = []
    for key in sorted(expected):
        want = expected[key]
        if key not in observed:
            found.append(Mismatch("missing", key, want, None))
            continue
        got = observed[key]
        if isinstance(want, bool) or want is None or isinstance(want, str):
            same = type(got) is type(want) and got == want
            if not same:
                kind = "value" if type(got) is type(want) else "type"
                found.append(Mismatch(kind, key, want, got))
        elif isinstance(want, int):
            if not _number(got) or isinstance(got, float):
                found.append(Mismatch("type", key, want, got))
            elif got != want:
                found.append(Mismatch("value", key, want, got))
        elif not _number(got):
            found.append(Mismatch("type", key, want, got))
        elif (
            not math.isfinite(_as_float(got))
            or abs(_as_float(got) - want) > tolerances.get(key, abs_tol) + 1e-12
        ):
            found.append(Mismatch("value", key, want, got))
    for key in sorted(set(observed) - set(expected)):
        found.append(Mismatch("extra", key, None, observed[key]))
    # Leaf differences first, then the container counts they cause: the first one is the useful one.
    found.sort(key=lambda m: ("#" in m.key, m.key, m.kind))
    return found


# ----------------------------------------------------------------------------- probes and scoring


@dataclass(frozen=True)
class Probe:
    """One hidden scenario.

    ``expected`` maps each output path to the facts that file must hold.  ``parsers`` may map a
    path to a family parser ``bytes -> facts`` (it should raise ``OutputProblem`` on bad data; any
    other exception it raises on candidate bytes is also scored as an unparseable output, never
    propagated: the control run is what shows that a parser rejects correct output);
    the default is the strict JSON reader.
    """

    name: str
    inputs: Mapping[str, bytes]
    args: Sequence[str]
    expected: Mapping[str, Facts]
    parsers: Mapping[str, Callable[[bytes], Facts]] = field(default_factory=dict)
    abs_tol: float = DEFAULT_ABS_TOL
    tolerances: Mapping[str, float] = field(default_factory=dict)
    timeout_s: float = sandbox.DEFAULT_TIMEOUT_S


@dataclass(frozen=True)
class BehaviourScore:
    """The metric (exactly 1 or 0), why, and a bounded record of every probe that ran."""

    metric: int
    reason: str
    probes: tuple[dict[str, Any], ...]

    def to_record(self) -> dict[str, Any]:
        return {"metric": self.metric, "reason": self.reason, "probes": list(self.probes)}


def judge(probe: Probe, result: sandbox.CandidateResult) -> tuple[str, list[Mismatch]]:
    """``("ok", [])`` or (machine-readable reason, mismatches) for one finished probe."""
    name = probe.name
    if result.outcome != sandbox.COMPLETED:
        return f"{name}/{result.outcome}/{result.reason}", []
    for path in probe.expected:
        problem = result.output_problems.get(path)
        if problem is not None or path not in result.outputs:
            code = "output_missing" if problem in (None, "missing") else f"output_{problem}"
            return f"{name}/{code}/{path}", []
        parser = probe.parsers.get(path, parse_json_facts)
        try:
            observed = parser(result.outputs[path])
            differences = compare_facts(
                probe.expected[path], observed, abs_tol=probe.abs_tol, tolerances=probe.tolerances
            )
        except OutputProblem as exc:
            return f"{name}/output_unparseable/{path}/{exc.code}", []
        except Exception as exc:
            # Candidate bytes must never become a scorer exception: that is a verifier error
            # (retried, then excluded) instead of a failed attempt.  A parser that wrongly rejects
            # correct output shows up in the control run, which is a verifier error by design.
            return f"{name}/output_unparseable/{path}/internal_{type(exc).__name__}", []
        if differences:
            first = differences[0]
            key = sandbox.safe_text(first.key, limit=80)
            return f"{name}/fact_mismatch/{path}/{first.kind}:{key}", differences
    return "ok", []


def _record(
    probe: Probe, result: sandbox.CandidateResult, reason: str, mismatches: list[Mismatch]
) -> dict[str, Any]:
    return {
        "probe": probe.name,
        "reason": reason,
        "candidate": result.to_record(),
        "mismatches": [m.to_record() for m in mismatches[:MAX_MISMATCHES]],
    }


def run_probe(
    box: sandbox.Sandbox,
    script_path: str,
    probe: Probe,
    *,
    script_root: str | None = None,
    **limits: Any,
) -> tuple[str, dict[str, Any]]:
    """Run one probe through the sandbox; returns (reason, record)."""
    result = box.run(
        script_path,
        list(probe.args),
        dict(probe.inputs),
        list(probe.expected),
        timeout_s=probe.timeout_s,
        script_root=script_root,
        **limits,
    )
    reason, mismatches = judge(probe, result)
    return reason, _record(probe, result, reason, mismatches)


def score_behaviour(
    script_path: str,
    probes: Sequence[Probe],
    *,
    box: sandbox.Sandbox | None = None,
    control_script: str | None = None,
    script_root: str | None = None,
    **limits: Any,
) -> BehaviourScore:
    """Run the candidate on every probe; metric 1 only if every probe passes.

    ``control_script`` (hidden, trusted: the oracle's own analysis script, kept in ``tests/``)
    is run first on the first probe.  If it does not pass, the sandbox or the probe is broken
    and ``SandboxFault("control_failed")`` is raised: a verifier error, so that a broken
    environment can never be recorded as the candidate's failure.  Probes run in order and the
    first failure ends the check.
    """
    if not probes:
        raise ValueError("score_behaviour needs at least one probe")
    box = box or sandbox.Sandbox()
    if control_script is not None:
        reason, record = run_probe(box, control_script, probes[0], **limits)
        if reason != "ok":
            raise sandbox.SandboxFault(
                "control_failed",
                f"the trusted control script failed in the sandbox: {reason}: "
                f"{record['candidate']['stderr'][:200]}",
            )
    records: list[dict[str, Any]] = []
    for probe in probes:
        reason, record = run_probe(box, script_path, probe, script_root=script_root, **limits)
        records.append(record)
        if reason != "ok":
            return BehaviourScore(0, reason, tuple(records))
    return BehaviourScore(1, "ok", tuple(records))


__all__ = [
    "DEFAULT_ABS_TOL",
    "BehaviourScore",
    "Fact",
    "Facts",
    "Mismatch",
    "OutputProblem",
    "Probe",
    "compare_facts",
    "flatten_facts",
    "judge",
    "parse_json_facts",
    "run_probe",
    "score_behaviour",
    "strict_json_loads",
]
