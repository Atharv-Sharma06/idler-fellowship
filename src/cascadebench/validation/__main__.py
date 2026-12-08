"""Command line: ``python -m cascadebench.validation {task,benchmark,results,catalogue} ...``.

Exit status (review finding V15; constants in :mod:`cascadebench.validation.report`):

* 0: every gate this framework can evaluate ran and passed (verdict ``pass-auto0``,
  or ``accepted``) for every report the command produced; with
  ``--require-accepted``, only ``accepted`` (nothing outstanding) gives 0.  A zero status is
  not acceptance: ``pass-auto0`` leaves PAID, HUMAN and not-implemented gates not run, which
  the one-line summary printed under each verdict says ("automatic gates passed; N gates not
  run (paid, human or not implemented)");
* 1: a gate failed (some verdict is ``fail``);
* 2: incomplete: nothing failed, but a gate that should have run did not run or
  was not evaluated (Docker gates not requested, blocked, no evidence, or a
  ``--gate`` selection); also ``pass-auto0`` under ``--require-accepted``;
* 64: invalid command line, gate id or settings (nothing was validated).

``benchmark --with-task-gates`` combines the task reports' verdicts with the
benchmark report's.  ``catalogue`` exits 0.

Defaults taken from the project settings (``cascadebench.config.load_settings``:
configs/default.toml, configs/local.toml, ``CASCADEBENCH__SECTION__KEY``):
the result cache is ``<paths.cache>/validation`` and ``n_concurrent`` is
``concurrency.trials``.  ``--cache-dir``/``--no-cache`` and ``--n-concurrent``
(or ``n_concurrent`` in ``--set``/``--settings-file``) override them.  Invalid
project settings are a usage error (64).
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from pydantic import ValidationError

from cascadebench.config import ConfigError, Settings, find_repo_root, load_settings
from cascadebench.validation import (
    REGISTRY,
    Level,
    ValidationSettings,
    Validator,
    catalogue_markdown,
)
from cascadebench.validation.report import EXIT_USAGE, Report, exit_status


class UsageError(Exception):
    """Invalid arguments or settings: the command exits with EXIT_USAGE."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _settings(args: argparse.Namespace, project: Settings | None = None) -> ValidationSettings:
    """Validation settings, lowest to highest precedence: the project's
    ``concurrency.trials`` (as ``n_concurrent``), ``--settings-file``, ``--set``,
    then ``--n-concurrent`` and ``--job-prefix``."""
    data: dict[str, Any] = {}
    if project is not None:
        data["n_concurrent"] = project.concurrency.trials
    if args.settings_file:
        try:
            data.update(tomllib.loads(Path(args.settings_file).read_text(encoding="utf-8")))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise UsageError(f"cannot read --settings-file {args.settings_file}: {exc}") from None
    for assignment in args.set or []:
        key, sep, value = assignment.partition("=")
        if not sep:
            raise UsageError(f"--set expects KEY=VALUE, got {assignment!r}")
        data[key.strip()] = _parse_value(value)
    if args.n_concurrent is not None:
        data["n_concurrent"] = args.n_concurrent
    if args.job_prefix is not None:
        data["job_prefix"] = args.job_prefix
    try:
        return ValidationSettings.model_validate(data)
    except ValidationError as exc:
        raise UsageError(f"invalid validation settings: {exc}") from None


def _check_gates(gate_ids: Sequence[str] | None, level: Level) -> None:
    for gate_id in gate_ids or []:
        if gate_id not in REGISTRY:
            raise UsageError(f"unknown gate id {gate_id!r}")
        gate = REGISTRY.get(gate_id)
        if gate.level is not level:
            raise UsageError(
                f"--gate {gate_id} is a {gate.level.value} gate, not a {level.value} gate"
            )


def _root() -> Path:
    try:
        return find_repo_root()
    except ConfigError as exc:
        raise UsageError(str(exc)) from None


def _project(root: Path) -> Settings:
    """The project settings (``cascadebench.config``): configs/*.toml and CASCADEBENCH__* variables."""
    try:
        return load_settings(root=root)
    except ConfigError as exc:
        raise UsageError(f"invalid project settings: {exc}") from None


def _validator(args: argparse.Namespace, root: Path) -> Validator:
    project = _project(root)
    # Defaults from the project settings (paths.cache, concurrency.trials); explicit
    # flags win. With the shipped configs/default.toml these are <root>/.cache/validation
    # and 4, the values this entry point used to hard-code.
    if args.no_cache:
        cache_dir = None
    elif args.cache_dir:
        cache_dir = Path(args.cache_dir)
    else:
        cache_dir = project.paths.cache / "validation"
    return Validator(
        _settings(args, project),
        root=root,
        work_dir=Path(args.work_dir or root / ".scratch" / "validation"),
        cache_dir=cache_dir,
        controls_dir=Path(args.controls_dir or root / "controls"),
        docker=getattr(args, "docker", False),
        log=lambda message: print(message, file=sys.stderr),
        card=Path(args.card) if getattr(args, "card", None) else None,
        secrets=Path(args.secrets) if getattr(args, "secrets", None) else None,
    )


def _print(report: Report) -> str:
    verdict = report.verdict()
    print(f"== {report.kind}: {report.subject.get('title')}  verdict: {verdict['verdict']}")
    print(f"   {verdict['summary']}")
    for outcome in report.outcomes:
        cached = " (cached)" if outcome.cached else ""
        print(
            f"  {outcome.gate.id:5} {outcome.result.status.value:15} "
            f"{outcome.gate.title[:44]:44} {outcome.result.message[:110]}{cached}"
        )
    return str(verdict["verdict"])


def _write(
    report: Report, args: argparse.Namespace, default_stem: str, *, own_stem: bool = False
) -> None:
    """Write the report under ``--report-dir``; ``own_stem`` ignores ``--report-stem``."""
    if args.note:
        report.note = args.note
    if args.report_dir:
        stem = default_stem if own_stem else args.report_stem or default_stem
        json_path, md_path = report.write(Path(args.report_dir), stem)
        print(f"  wrote {md_path} and {json_path}")


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--gate", action="append", dest="gates", help="gate id (repeatable)")
    parser.add_argument("--report-dir", help="write <stem>.json and <stem>.md here")
    parser.add_argument("--report-stem", help="file name stem of the report")
    parser.add_argument("--note", help="one sentence printed at the top of each written report")
    parser.add_argument(
        "--cache-dir",
        help="default: <paths.cache of the project settings>/validation (<repo>/.cache/validation)",
    )
    parser.add_argument("--no-cache", action="store_true", help="neither read nor write the cache")
    parser.add_argument(
        "--work-dir", help="Harbor jobs, snapshots, TMPDIR; default <repo>/.scratch/validation"
    )
    parser.add_argument("--controls-dir", help="negative controls root; default <repo>/controls")
    parser.add_argument("--settings-file", help="TOML file of validation settings")
    parser.add_argument("--set", action="append", help="KEY=VALUE validation setting (JSON value)")
    parser.add_argument(
        "--n-concurrent",
        type=int,
        help="Docker trials at once (operational); default: concurrency.trials of the project "
        "settings (4), unless --set or --settings-file give n_concurrent",
    )
    parser.add_argument("--job-prefix", help="prefix of Harbor job names (operational)")
    parser.add_argument(
        "--require-accepted",
        action="store_true",
        help="exit 0 only for the verdict 'accepted'; 'pass-auto0' (PAID/HUMAN gates "
        "outstanding) then exits 2 like 'incomplete'",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(
        prog="python -m cascadebench.validation",
        epilog="exit status: 0 every evaluable gate passed (pass-auto0 or accepted), 1 a gate "
        "failed, 2 incomplete (a gate did not run or was not evaluated), 64 usage error. "
        "Status 0 is not acceptance: pass-auto0 leaves paid, human and not-implemented gates "
        "not run; add --require-accepted (exit 0 only for the verdict accepted) for any claim "
        "of acceptance",
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    task = sub.add_parser("task", help="validate task directories")
    task.add_argument("paths", nargs="+")
    task.add_argument(
        "--docker", action="store_true", help="run the Docker gates (oracle/nop only)"
    )
    _common(task)
    bench = sub.add_parser("benchmark", help="validate a set of task directories")
    bench.add_argument("paths", nargs="+")
    bench.add_argument("--with-task-gates", action="store_true", help="validate each task first")
    bench.add_argument("--docker", action="store_true", help="with --with-task-gates: Docker gates")
    bench.add_argument(
        "--card",
        help="the benchmark card B06 to B09 compare with the repository "
        "(default: <repo>/configs/benchmark/cascadebench.toml)",
    )
    bench.add_argument(
        "--secrets",
        help="the generation framework's secret store (a *.key file): B06 then recomputes the "
        "held-out commitment and searches for the secret master seed; never recorded in a report",
    )
    _common(bench)
    results = sub.add_parser("results", help="validate trial records of Harbor job directories")
    results.add_argument("job_dirs", nargs="+")
    results.add_argument("--planned", type=int, help="number of trials that were planned")
    _common(results)
    catalogue = sub.add_parser("catalogue", help="print the gate catalogue")
    catalogue.add_argument("--json", action="store_true")
    catalogue.add_argument("--detailed", action="store_true", help="add what, how and sources")
    catalogue.add_argument("--level", choices=["task", "benchmark", "result"])
    args = parser.parse_args(argv)

    if args.command == "catalogue":
        gates = REGISTRY.select(Level(args.level)) if args.level else list(REGISTRY)
        if args.json:
            print(json.dumps([g.describe() for g in gates], indent=2))
        else:
            print(catalogue_markdown(gates, detailed=args.detailed), end="")
        return 0

    try:
        level = {"task": Level.TASK, "benchmark": Level.BENCHMARK}.get(args.command, Level.RESULT)
        _check_gates(args.gates, level)
        root = _root()
        validator = _validator(args, root)
    except UsageError as exc:
        print(f"{parser.prog}: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    verdicts: list[str] = []
    if args.command == "task":
        for path in args.paths:
            report = validator.validate_task(Path(path), args.gates)
            verdicts.append(_print(report))
            _write(report, args, Path(path).resolve().name)
    elif args.command == "benchmark":
        task_reports = []
        if args.with_task_gates:
            for path in args.paths:
                task_report = validator.validate_task(Path(path))
                verdicts.append(_print(task_report))
                task_reports.append(task_report)
                # The reports the set's verdict rests on are kept next to it, one per task.
                _write(task_report, args, Path(path).resolve().name, own_stem=True)
        report = validator.validate_benchmark(
            [Path(p) for p in args.paths], args.gates, task_reports
        )
        verdicts.append(_print(report))
        _write(report, args, "benchmark")
    else:
        report = validator.validate_results(
            [Path(p) for p in args.job_dirs], planned=args.planned, gate_ids=args.gates
        )
        verdicts.append(_print(report))
        _write(report, args, "results")
    return exit_status(verdicts, require_accepted=args.require_accepted)


if __name__ == "__main__":
    sys.exit(main())
