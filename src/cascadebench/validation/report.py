"""Validation reports: one JSON document and one Markdown page per subject."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from cascadebench.validation.model import REGISTRY, CostClass, Gate, GateResult, Level, Status
from cascadebench.validation.settings import (
    OPERATIONAL_KEYS,
    ValidationSettings,
    validation_fingerprint,
)

__all__ = [
    "EXIT_ACCEPTED",
    "EXIT_FAILED",
    "EXIT_INCOMPLETE",
    "EXIT_USAGE",
    "REPORT_SCHEMA",
    "GateOutcome",
    "Report",
    "catalogue_markdown",
    "exit_status",
    "verdict_of",
    "verdict_summary",
]

REPORT_SCHEMA: Final = "cascadebench.validation.report/1"

#: Exit status of ``python -m cascadebench.validation`` (review finding V15).
#: 0: every gate this framework can evaluate ran and passed (verdict ``pass-auto0``,
#: or ``accepted``); with ``--require-accepted`` only ``accepted`` gives 0.
EXIT_ACCEPTED: Final = 0
#: 1: some gate failed (verdict ``fail``).
EXIT_FAILED: Final = 1
#: 2: nothing failed, but a gate that should have run did not run or was not
#: evaluated (verdict ``incomplete``; also ``pass-auto0`` with ``--require-accepted``).
EXIT_INCOMPLETE: Final = 2
#: 64: the command line or the settings were invalid (nothing was validated).
EXIT_USAGE: Final = 64


def exit_status(verdicts: Iterable[str], *, require_accepted: bool = False) -> int:
    """The exit status for the verdicts of every report a command produced.

    ``fail`` anywhere gives 1; otherwise ``incomplete`` anywhere gives 2;
    otherwise 0, except that with ``require_accepted`` a ``pass-auto0``
    (PAID, HUMAN or unimplemented gates outstanding) also gives 2.
    """
    values = list(verdicts)
    if not values:
        return EXIT_INCOMPLETE
    if "fail" in values:
        return EXIT_FAILED
    if "incomplete" in values:
        return EXIT_INCOMPLETE
    if require_accepted and any(v != "accepted" for v in values):
        return EXIT_INCOMPLETE
    unknown = [v for v in values if v not in ("accepted", "pass-auto0")]
    return EXIT_INCOMPLETE if unknown else EXIT_ACCEPTED


@dataclass
class GateOutcome:
    """A gate together with its result in one report."""

    gate: Gate
    result: GateResult
    cached: bool = False
    duration_s: float = 0.0
    cache_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.gate.id,
            "title": self.gate.title,
            "level": self.gate.level.value,
            "cost": self.gate.cost.value,
            "rigor": self.gate.rigor,
            "version": self.gate.version,
            "sources": list(self.gate.sources),
            **self.result.to_dict(),
            "cached": self.cached,
            "duration_s": round(self.duration_s, 3),
            "cache_key": self.cache_key,
        }


def verdict_of(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Overall verdict from gate rows (``GateOutcome.to_dict`` form).

    * ``fail``: some gate failed;
    * ``incomplete``: no failure, but an automatic gate was skipped (for
      example Docker gates not requested, or blocked by a failed prerequisite);
    * ``pass-auto0``: every gate that ran passed (warnings allowed), but PAID,
      HUMAN or not-yet-implemented gates are outstanding;
    * ``accepted``: every gate passed and nothing is outstanding.

    The key ``summary`` is the one line that says what the verdict means
    (:func:`verdict_summary`): for ``pass-auto0`` "automatic gates passed; N gates not run (paid,
    human or not implemented)", so that a zero exit status is never read as acceptance.

    A gate reporting ``not_run`` because its runs produced no evidence (for
    example T06b when no tamper trial produced a valid reward) is skipped, so
    the verdict is ``incomplete`` at best.  :meth:`Report.verdict` adds the
    keys ``scope`` and ``not_evaluated`` (gates of the level that the report
    does not list); a non-empty ``not_evaluated`` also makes it ``incomplete``.
    """
    rows = list(rows)
    failed = [r["id"] for r in rows if r["status"] == Status.FAIL.value]
    skipped = [r["id"] for r in rows if r["status"] == Status.NOT_RUN.value and not r["deferred"]]
    outstanding_rows = [r for r in rows if r["status"] == Status.NOT_RUN.value and r["deferred"]]
    warnings = [r["id"] for r in rows if r["status"] == Status.WARN.value]
    outstanding = {
        "not_implemented": [
            r["id"] for r in outstanding_rows if r["cost"] == CostClass.AUTO0.value
        ],
        "paid": [r["id"] for r in outstanding_rows if r["cost"] == CostClass.PAID.value],
        "human": [r["id"] for r in outstanding_rows if r["cost"] == CostClass.HUMAN.value],
    }
    if failed:
        verdict = "fail"
    elif skipped:
        verdict = "incomplete"
    elif outstanding_rows:
        verdict = "pass-auto0"
    else:
        verdict = "accepted"
    return {
        "verdict": verdict,
        "failed": failed,
        "skipped": skipped,
        "warnings": warnings,
        "outstanding": outstanding,
        "summary": verdict_summary(
            {"verdict": verdict, "failed": failed, "skipped": skipped, "outstanding": outstanding}
        ),
    }


def _outstanding_count(verdict: dict[str, Any]) -> int:
    return sum(len(ids) for ids in verdict["outstanding"].values())


def verdict_summary(verdict: dict[str, Any]) -> str:
    """The one line that says what a verdict means (plain text, for the console and the report).

    ``pass-auto0`` reads as what it is, never as acceptance: the automatic gates passed and N
    gates were not run because they need money, a person, or are not implemented.  A script that
    needs acceptance must test for the verdict ``accepted`` (``--require-accepted``), not for a
    zero exit status.
    """
    match verdict["verdict"]:
        case "fail":
            return f"fail: {len(verdict['failed'])} gate(s) failed ({', '.join(verdict['failed'])})"
        case "incomplete":
            if verdict.get("skipped"):
                what = ", ".join(verdict["skipped"])
            else:
                what = f"{len(verdict.get('not_evaluated', []))} gate(s) outside the selection"
            return f"incomplete: no gate failed, but automatic gate(s) did not run ({what})"
        case "pass-auto0":
            return (
                f"automatic gates passed; {_outstanding_count(verdict)} gates not run "
                "(paid, human or not implemented); this is not acceptance"
            )
        case _:
            return "accepted: every gate passed and none is outstanding"


def _verdict_sentence(verdict: dict[str, Any]) -> str:
    out = verdict["outstanding"]
    scope = (
        "" if verdict.get("scope", "all") == "all" else " (only the selected gates were evaluated)"
    )
    match verdict["verdict"]:
        case "pass-auto0":
            listed = (
                f"{len(out['not_implemented'])} not implemented, {len(out['paid'])} PAID, "
                f"{len(out['human'])} HUMAN"
            )
            sentence = (
                f"**pass-auto0**: {verdict_summary(verdict)} ({listed}); use `--require-accepted` "
                "for any claim of acceptance"
            )
        case "fail" | "incomplete":
            kind, _sep, rest = verdict_summary(verdict).partition(":")
            sentence = f"**{kind}**:{rest}"
        case _:
            sentence = "**accepted**: every gate passed and none is outstanding"
    return sentence + scope


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


@dataclass
class Report:
    """The outcome of validating one subject (a task, a task set, or a set of trials)."""

    kind: str
    subject: dict[str, Any]
    outcomes: list[GateOutcome]
    settings: ValidationSettings
    meta: dict[str, Any] = field(default_factory=dict)
    #: A sentence for the top of the report (for example "shakedown, family may still change").
    note: str = ""

    def rows(self) -> list[dict[str, Any]]:
        return [o.to_dict() for o in self.outcomes]

    def status_of(self, gate_id: str) -> Status:
        for outcome in self.outcomes:
            if outcome.gate.id == gate_id:
                return outcome.result.status
        raise KeyError(gate_id)

    def outcome(self, gate_id: str) -> GateOutcome:
        for outcome in self.outcomes:
            if outcome.gate.id == gate_id:
                return outcome
        raise KeyError(gate_id)

    def failed_ids(self) -> list[str]:
        return [o.gate.id for o in self.outcomes if o.result.status is Status.FAIL]

    def verdict(self) -> dict[str, Any]:
        verdict = verdict_of(self.rows())
        verdict["scope"] = (
            "all" if self.subject.get("gate_selection", "all") == "all" else "selected"
        )
        # Gates of this level that the report does not even list (a --gate selection)
        # were not evaluated: such a report never reads as acceptance.
        try:
            level: Level | None = Level(self.kind)
        except ValueError:
            level = None
        listed = {o.gate.id for o in self.outcomes}
        missing = [g.id for g in REGISTRY.select(level) if g.id not in listed] if level else []
        verdict["not_evaluated"] = missing
        if missing and verdict["verdict"] in ("accepted", "pass-auto0"):
            verdict["verdict"] = "incomplete"
        verdict["summary"] = verdict_summary(verdict)
        return verdict

    def to_dict(self) -> dict[str, Any]:
        rows = self.rows()
        settings = self.settings.model_dump(mode="json")
        return {
            "schema": REPORT_SCHEMA,
            **({"note": self.note} if self.note else {}),
            "kind": self.kind,
            "subject": self.subject,
            "meta": self.meta,
            "settings": {
                "validation_fingerprint": validation_fingerprint(self.settings),
                "outcome": {k: v for k, v in settings.items() if k not in OPERATIONAL_KEYS},
                "operational": {k: v for k, v in settings.items() if k in OPERATIONAL_KEYS},
            },
            "verdict": self.verdict(),
            "counts": dict(Counter(r["status"] for r in rows)),
            "gates": rows,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=False, default=str) + "\n"

    def to_markdown(self) -> str:
        data = self.to_dict()
        subject = self.subject
        lines = [f"# Validation report: {subject.get('title', self.kind)}", ""]
        if self.note:
            lines += [f"> **{self.note}**", ""]
        lines += [
            "Generated by `python -m cascadebench.validation`; the JSON file next to this page "
            "holds the same data. Gate catalogue and how to read this page: `docs/VALIDATION.md`.",
            "",
            "| Field | Value |",
            "| --- | --- |",
            f"| Kind | {self.kind} |",
        ]
        for key, value in subject.items():
            if key != "title":
                lines.append(f"| {_cell(key)} | `{_cell(value)}` |")
        for key, value in self.meta.items():
            lines.append(f"| {_cell(key)} | `{_cell(value)}` |")
        lines.append(
            f"| validation settings fingerprint | `{data['settings']['validation_fingerprint']}` |"
        )
        lines.append(f"| Verdict | {_verdict_sentence(data['verdict'])} |")
        counts = ", ".join(f"{k}: {v}" for k, v in sorted(data["counts"].items()))
        lines.append(f"| Counts | {counts} |")
        lines += [
            "",
            "## Gates",
            "",
            "| ID | Gate | Cost | Status | Result |",
            "| --- | --- | --- | --- | --- |",
        ]
        for row in data["gates"]:
            status = row["status"] + (" (cached)" if row["cached"] else "")
            lines.append(
                f"| {row['id']} | {_cell(row['title'])} | {row['cost']} | {status} | "
                f"{_cell(row['message'])[:300]} |"
            )
        lines += ["", "## Settings", "", "```json", json.dumps(data["settings"], indent=2), "```"]
        lines += ["", "## Evidence", ""]
        for row in data["gates"]:
            lines.append(f"### {row['id']}: {row['title']} (v{row['version']}, {row['cost']})")
            lines.append("")
            cached = ", cached" if row["cached"] else ""
            lines.append(f"Status: **{row['status']}**{cached}. {row['message']}")
            lines.append("")
            if row["evidence"]:
                text = json.dumps(row["evidence"], indent=2, default=str)
                if len(text) > 6000:
                    text = text[:6000] + "\n... (truncated; see the JSON report)"
                lines += ["```json", text, "```", ""]
            lines.append(f"Rigor gate {row['rigor']}; sources: {', '.join(row['sources'])}.")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def write(self, directory: Path, stem: str) -> tuple[Path, Path]:
        """Write ``<stem>.json`` and ``<stem>.md`` into ``directory``."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        json_path = directory / f"{stem}.json"
        md_path = directory / f"{stem}.md"
        json_path.write_text(self.to_json(), encoding="utf-8")
        md_path.write_text(self.to_markdown(), encoding="utf-8")
        return json_path, md_path


def _evaluated(gate: Gate) -> str:
    if gate.cost is not CostClass.AUTO0:
        return "no: always not_run"
    if not gate.implemented:
        return "no: not implemented"
    if gate.needs_docker:
        return "yes, Docker"
    return "yes, static"


def catalogue_markdown(gates: Iterable[Gate], *, detailed: bool = False) -> str:
    """The catalogue as a Markdown table; ``detailed`` adds what, how and sources."""
    if detailed:
        lines = [
            "| ID | Gate | Cost | Evaluated | What is checked | How | Sources |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for gate in gates:
            how = gate.how if gate.implemented else f"{gate.how} Not run: {gate.deferred_reason}."
            lines.append(
                f"| {gate.id} | {_cell(gate.title)} | {gate.cost.value} | {_evaluated(gate)} | "
                f"{_cell(gate.what)} | {_cell(how)} | rigor {gate.rigor}: "
                f"{_cell(', '.join(gate.sources))} |"
            )
        return "\n".join(lines) + "\n"
    lines = [
        "| ID | Gate | Level | Cost | Evaluated | Rigor | v |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for gate in gates:
        lines.append(
            f"| {gate.id} | {_cell(gate.title)} | {gate.level.value} | {gate.cost.value} | "
            f"{_evaluated(gate)} | {gate.rigor} | {gate.version} |"
        )
    return "\n".join(lines) + "\n"
