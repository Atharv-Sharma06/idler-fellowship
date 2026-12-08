"""Gates B08 and B09: the benchmark card's environment and run-protocol declarations.

B08 checks that the environment is pinned and that its record is current: the Dockerfile of every
task pins its images by digest (T01c, reused) and its packages by version (``packages.py``),
``uv.lock`` and ``pyproject.toml`` pin the Harbor version the card names, and the committed
fingerprint (``fingerprint.py``) agrees with the repository (a stale record fails) and with the
machine (drift is a warning, never silent).

B09 checks that the standard run protocol ships and is real: the experiment-spec template is
recognised as a template by the runner's own loader and has no structure error apart from its
placeholders, the preregistration template loads under its strict schema, the runbook and the
analysis command exist and refer to each other, and every setting the card says is fixed is where
the card says it is, in the template, the preregistration, the settings file or every task.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from cascadebench.validation.card import BenchmarkCard, FixedSetting
from cascadebench.validation.contexts import BenchmarkContext
from cascadebench.validation.gates_card import (
    Findings,
    _no_generated_task,
    _task_context,
    card_key,
    generated_tasks,
    load_card_evidence,
)
from cascadebench.validation.gates_static import _isolation_overlay, images_pinned
from cascadebench.validation.model import GateResult, Level, Status, gate
from cascadebench.validation.packages import installs_in
from cascadebench.validation.sources import HARBOR_JOBS, sources
from cascadebench.validation.taskfiles import TaskFiles, get_path

__all__ = ["resolve_key"]

BENCH = Level.BENCHMARK
_QUOTED: Final = 3


# =========================================================================== B08


_B08_WHAT = (
    "The environment is pinned and its record is current. Every task's Dockerfile pins every "
    "image by digest (T01c) and every package it installs by version; uv.lock exists and "
    "pyproject.toml and uv.lock pin Harbor to the exact version the card names; the card names a "
    "drift record, the record exists, and its static part (the SHA-256 of uv.lock, the locked "
    "Harbor and LiteLLM versions, the digest of every base image and pinned package of the "
    "families' Dockerfiles, the isolation overlay) agrees with the repository. Drift of the live "
    "environment (Python, Harbor, LiteLLM, Docker, Compose, git, uv, kernel) against the record is "
    "a warning that names each difference."
)
_B08_HOW = (
    "T01c's check on every task (reused), a reading of every RUN install (apt, apk, pip, uv pip: "
    "name=version or name==version; a variable, wildcard, requirements file or unknown manager "
    "is not pinned), pyproject.toml and uv.lock read as data, and "
    "cascadebench.validation.fingerprint.check_fingerprint on the committed record: static facts "
    "recomputed from uv.lock and from the Dockerfiles the card's frozen families generate (a "
    "difference fails), live facts probed again (a difference warns). Docker is not needed: an "
    "unreachable Docker is drift ('unavailable'), not a pass. The record and the images are not "
    "re-run: re-running T01-T05 on a schedule and archiving built images are not done here."
)


def _task_rows(ctx: BenchmarkContext, findings: Findings) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for files in ctx.tasks:
        verdict = images_pinned(_task_context(ctx, files))
        installs: list[dict[str, Any]] = []
        for dockerfile in files.dockerfiles():
            for install in installs_in(files.read_text(dockerfile) or ""):
                installs.append(
                    {
                        "file": dockerfile,
                        "line": install.line,
                        "manager": install.manager,
                        "packages": [
                            f"{p.name}={p.version}" if p.version else p.name
                            for p in install.packages
                        ],
                        "unpinned": install.unpinned,
                    }
                )
                findings.check(
                    "packages-pinned",
                    not install.unpinned,
                    f"{files.dir_name}/{dockerfile}:{install.line}: {install.manager} install "
                    f"is not pinned to versions ({'; '.join(install.unpinned)})",
                )
        findings.check(
            "images-pinned",
            verdict.status is not Status.FAIL,
            f"{files.dir_name}: {verdict.message}",
        )
        if verdict.status is Status.WARN:
            findings.check("images-found", False, f"{files.dir_name}: {verdict.message}", warn=True)
        rows.append(
            {
                "task": files.dir_name,
                "images": verdict.status.value,
                "images_pinned": verdict.evidence.get("images", []),
                "installs": installs,
            }
        )
    return rows


def _read_json(path: Path) -> tuple[Any, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


@gate(
    "B08",
    "reproducible environments, drift monitored",
    level=BENCH,
    rigor="B8",
    sources=sources("B8"),
    version=2,
    what=_B08_WHAT,
    how=_B08_HOW,
    extra_key=card_key,
)
def reproducible_environment(ctx: BenchmarkContext) -> GateResult:
    # Imported here, not at the top: the package imports this module, and a module that is also
    # run with ``python -m`` must not be imported by the package (runpy warns and runs it twice).
    from cascadebench.validation.fingerprint import (
        check_fingerprint,
        harbor_pin,
        live_environment,
        locked_versions,
    )

    loaded, early = load_card_evidence(ctx, ("environment",))
    if early is not None or loaded is None:
        return early or GateResult.skipped("no card")
    card, root = loaded.card, loaded.root
    env = card.environment
    findings = Findings()
    tasks = _task_rows(ctx, findings)
    lock = (root / env.lockfile).read_text(encoding="utf-8", errors="replace")
    try:
        locked, _requires = locked_versions(lock)
        pin = harbor_pin((root / env.pyproject).read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        findings.check("lock-readable", False, f"{env.lockfile} or {env.pyproject}: {exc}")
        locked, pin = {}, None
    findings.check(
        "pyproject-pins-harbor",
        pin == env.harbor_version,
        f"{env.pyproject} pins Harbor to {pin!r}, the card names {env.harbor_version}",
    )
    findings.check(
        "lock-pins-harbor",
        locked.get("harbor") == env.harbor_version,
        f"{env.lockfile} locks Harbor {locked.get('harbor')!r}, the card names "
        f"{env.harbor_version}",
    )
    findings.check(
        "drift-command-names-the-record",
        env.fingerprint in env.drift_command
        and "cascadebench.validation.fingerprint --check" in env.drift_command,
        "the card's drift_command does not run `cascadebench.validation.fingerprint --check` "
        f"on {env.fingerprint}",
    )
    recorded, error = _read_json(root / env.fingerprint)
    live = (ctx.environment_probe or live_environment)()
    drift: list[dict[str, Any]] = []
    recorded_on = None
    if error is not None:
        findings.check("fingerprint-readable", False, f"{env.fingerprint}: {error}")
    else:
        report = check_fingerprint(recorded, root, card, live=live)
        recorded_on = report.recorded_on
        drift = report.live_drift
        for text in report.static_problems:
            findings.check("fingerprint-current", False, text)
        for item in drift:
            what = "is not available now" if item["kind"] == "unavailable" else "changed"
            findings.check(
                "no-drift",
                False,
                f"{item['key']} {what}: recorded {item['recorded']!r}, now {item['live']!r}",
                warn=True,
            )
    live_harbor = live.get("harbor")
    findings.check(
        "installed-harbor-is-the-pin",
        live_harbor == env.harbor_version,
        f"the installed Harbor is {live_harbor!r}, the benchmark pins {env.harbor_version}",
        warn=True,
    )
    return findings.result(
        f"{len(tasks)} task(s) pin their images and packages; {env.lockfile} and {env.pyproject} "
        f"pin Harbor {env.harbor_version}; the fingerprint recorded on {recorded_on} agrees with "
        "the repository and the machine has not drifted",
        **loaded.evidence(),
        tasks=tasks,
        lock={
            "harbor": locked.get("harbor"),
            "litellm": locked.get("litellm"),
            "pyproject_harbor_pin": pin,
            "card_harbor_version": env.harbor_version,
        },
        fingerprint={"path": env.fingerprint, "recorded_on": recorded_on, "drift": drift},
    )


# =========================================================================== B09


_B09_WHAT = (
    "The standard run protocol ships and validates. The experiment-spec template the card names is "
    "marked as a template (it has placeholders), is refused as such by the runner's own loader "
    "(`cb run` exit 3) and has no structure error other than its placeholders under the runner's "
    "schema; the preregistration template loads under its strict schema; the runbook exists and "
    "names the template, the preregistration and the analysis command, which is a command of the "
    "`cb` application with a --prereg option; and every setting the card says the protocol fixes "
    "(agent, attempts, concurrency policy, error policy, denominator rule, timeouts, resources, "
    "network, isolation overlay) is found where the card says: a value, a slot or an absence in "
    "the template, the preregistration or the settings file, and in every task of the set."
)
_B09_HOW = (
    "tomllib on the template; cascadebench.cli._common.find_placeholders and load_experiment (the "
    "loader `cb run --dry-run` uses) must refuse it as a template; ExperimentSpec.model_validate "
    "on it with the errors that point at a placeholder removed (a missing key, an unknown key or "
    "any other error remains); cascadebench.cli.prereg.load_prereg on the preregistration; the "
    "typer application of `cb` for the analysis command; each of the card's fixed settings "
    "resolved by dotted key in the named file ('a[].b' in every element), and in every task of "
    "the set for the task rows, where the isolation overlay must be the framework's, byte for "
    "byte. A set with no generated task is not_run. What a filled copy does under the runner's "
    "cross-field rules is not exercised here."
)


def resolve_key(data: Any, key: str) -> list[Any] | None:
    """The values at a dotted TOML key (``a[].b``: in every element of the array ``a``).

    ``None`` when the key is missing anywhere on the way (an empty array has no element to show).
    """
    current: list[Any] = [data]
    for segment in key.split("."):
        each = segment.endswith("[]")
        name = segment.removesuffix("[]")
        following: list[Any] = []
        for item in current:
            if not isinstance(item, Mapping) or name not in item:
                return None
            value = item[name]
            if each:
                if not isinstance(value, list) or not value:
                    return None
                following += value
            else:
                following.append(value)
        current = following
    return current


def _has_placeholder(value: Any) -> bool:
    from cascadebench.cli._common import PLACEHOLDER

    return bool(PLACEHOLDER.search(json.dumps(value, default=str)))


def _read_toml(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _value_at(data: Any, location: Sequence[Any]) -> tuple[Any, bool]:
    """The value at an error location, and whether the whole location resolved."""
    value = data
    for part in location:
        if (isinstance(value, Mapping) and part in value) or (
            isinstance(value, list) and isinstance(part, int) and 0 <= part < len(value)
        ):
            value = value[part]
        else:
            return value, False
    return value, True


def template_structure_problems(data: Mapping[str, Any]) -> list[str]:
    """Errors of the runner's spec schema that no placeholder explains.

    The runner's own model (``ExperimentSpec``, ``extra = forbid``) validates the template.  A
    placeholder is a string where a number or a pattern is wanted, so it is expected to fail; every
    other error (a key that is missing, a key the schema does not know, a wrong type where the
    value is not a placeholder) is a defect of the template.
    """
    from pydantic import ValidationError

    from cascadebench.runner.spec import ExperimentSpec

    try:
        ExperimentSpec.model_validate(dict(data))
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            value, whole = _value_at(data, error["loc"])
            scalar = not isinstance(value, (Mapping, list))
            expected = (
                error["type"] not in {"missing", "extra_forbidden"}
                and (whole or scalar)
                and _has_placeholder(value)
            )
            if not expected:
                where = ".".join(str(part) for part in error["loc"]) or "(spec)"
                problems.append(f"{where}: {error['msg']}")
        return problems
    return []


def _cli_refuses_template(path: Path) -> str | None:
    """None when ``load_experiment`` refuses ``path`` as a template (exit 3); else why not."""
    from cascadebench.cli._common import CliError, Refused, load_experiment

    try:
        load_experiment(path)
    except Refused:
        return None
    except CliError as exc:
        return f"it fails for another reason: {exc.message[:200]}"
    return "it loads: `cb run` would accept it as a finished spec"


def _cb_command(name: str) -> tuple[bool, set[str]]:
    """``(the command exists, its option names)`` in the ``cb`` application."""
    import typer.main

    from cascadebench.cli import app

    group = typer.main.get_command(app)
    command = getattr(group, "commands", {}).get(name)
    if command is None:
        return False, set()
    options = {opt for param in command.params for opt in getattr(param, "opts", [])}
    return True, options


def _fixed_in_file(
    fixed: FixedSetting, data: Mapping[str, Any] | None, findings: Findings
) -> dict[str, Any]:
    row = {"setting": fixed.setting, "source": fixed.source, "key": fixed.key,
           "expect": fixed.expect}  # fmt: skip
    values = None if data is None else resolve_key(data, fixed.key)
    if fixed.expect == "absent":
        ok, detail = (
            values is None,
            f"{fixed.key} is set in the {fixed.source}: the protocol leaves it to the run",
        )
    elif values is None:
        ok, detail = False, f"{fixed.key} is not in the {fixed.source}"
    elif fixed.expect == "value" and any(_has_placeholder(v) for v in values):
        ok, detail = False, f"{fixed.key} is still a placeholder in the {fixed.source}"
    else:
        ok, detail = True, "present"
    findings.check(f"fixed-{fixed.setting}", ok, detail)
    return {**row, "ok": ok}


def _fixed_in_tasks(
    fixed: FixedSetting, tasks: Sequence[TaskFiles], findings: Findings
) -> dict[str, Any]:
    row = {"setting": fixed.setting, "source": "tasks", "key": fixed.key, "expect": fixed.expect}
    overlay = _isolation_overlay()
    failing: list[str] = []
    for files in tasks:
        if fixed.expect == "framework-overlay":
            ok = (
                overlay is not None
                and fixed.key == overlay[0]
                and files.read_bytes(fixed.key) == overlay[1]
            )
        else:
            found = get_path(files.raw, *fixed.key.split("."))
            ok = (found is None) if fixed.expect == "absent" else found is not None
        if not ok:
            failing.append(files.dir_name)
    findings.check(
        f"fixed-{fixed.setting}",
        not failing,
        f"{fixed.key}: {len(failing)} of {len(tasks)} task(s) do not fix it "
        f"({', '.join(failing[:_QUOTED])})",
    )
    return {**row, "ok": not failing, "failing": failing}


def _protocol_files(
    card: BenchmarkCard, root: Path, findings: Findings
) -> tuple[dict[str, Mapping[str, Any] | None], dict[str, Any]]:
    """Read and validate the protocol files; returns ``(parsed data by source, facts)``."""
    from cascadebench.cli.prereg import PREREG_SCHEMA, PreregError, load_prereg

    proto = card.protocol
    parsed: dict[str, Mapping[str, Any] | None] = {}
    facts: dict[str, Any] = {}
    template = root / proto.experiment_template
    data, error = _read_toml(template)
    parsed["experiment_template"] = data
    findings.check(
        "experiment-template-parses", error is None, f"{proto.experiment_template}: {error}"
    )
    if data is not None:
        from cascadebench.cli._common import find_placeholders

        placeholders = find_placeholders(data)
        facts["experiment_placeholders"] = len(placeholders)
        findings.check(
            "experiment-template-is-marked",
            bool(placeholders),
            f"{proto.experiment_template} has no <<FILL: ...>> placeholder: it is not marked as a "
            "template and could run as shipped",
        )
        reason = _cli_refuses_template(template)
        findings.check(
            "experiment-template-refused-by-cb-run",
            reason is None,
            f"`cb run` does not refuse {proto.experiment_template} as a template: {reason}",
        )
        structure = template_structure_problems(data)
        facts["experiment_structure_problems"] = structure
        findings.check(
            "experiment-template-structure",
            not structure,
            f"{proto.experiment_template} has {len(structure)} error(s) the runner's schema "
            f"reports that no placeholder explains: {'; '.join(structure[:_QUOTED])}",
        )
    prereg = root / proto.preregistration_template
    data, error = _read_toml(prereg)
    parsed["preregistration_template"] = data
    try:
        loaded = load_prereg(prereg)
        findings.check("preregistration-loads", True, "")
        facts["preregistration_sha256"] = loaded.sha256
        findings.check(
            "preregistration-schema",
            (data or {}).get("schema") == PREREG_SCHEMA,
            f"{proto.preregistration_template} does not declare schema {PREREG_SCHEMA}",
        )
    except PreregError as exc:
        findings.check(
            "preregistration-loads",
            False,
            f"{proto.preregistration_template} fails its strict schema: {'; '.join(exc.problems[:_QUOTED])}",
        )
    settings, error = _read_toml(root / proto.settings_file)
    parsed["settings"] = settings
    findings.check("settings-file-parses", error is None, f"{proto.settings_file}: {error}")
    return parsed, facts


def _protocol_documents(card: BenchmarkCard, root: Path, findings: Findings) -> dict[str, Any]:
    proto = card.protocol
    runbook = (root / proto.runbook).read_text(encoding="utf-8", errors="replace")
    template_name = Path(proto.experiment_template).name
    for label, needle in (
        ("the experiment template", template_name),
        ("the preregistration", proto.preregistration_template),
        ("the analysis command", proto.analysis_command),
    ):
        findings.check(
            "runbook-names",
            needle in runbook,
            f"{proto.runbook} does not name {label} ({needle})",
        )
    exists, options = _cb_command(proto.analysis_command.split(" ", 1)[1])
    findings.check(
        "analysis-command-exists",
        exists,
        f"`{proto.analysis_command}` is not a command of the cb application",
    )
    findings.check(
        "analysis-reads-the-preregistration",
        not exists or "--prereg" in options,
        f"`{proto.analysis_command}` has no --prereg option: the analysis cannot be tied to the "
        "preregistration",
    )
    findings.check(
        "error-policy-document",
        bool(
            (root / proto.error_policy_document)
            .read_text(encoding="utf-8", errors="replace")
            .strip()
        ),
        f"{proto.error_policy_document} is empty",
    )
    isolation = (root / proto.isolation_document).read_text(encoding="utf-8", errors="replace")
    findings.check(
        "isolation-document-names-the-overlay",
        "docker-compose.yaml" in isolation,
        f"{proto.isolation_document} does not mention the overlay (docker-compose.yaml)",
    )
    return {"analysis_options": sorted(options)}


@gate(
    "B09",
    "standard run protocol shipped",
    level=BENCH,
    rigor="B9",
    sources=sources("B9", HARBOR_JOBS),
    version=2,
    what=_B09_WHAT,
    how=_B09_HOW,
    extra_key=card_key,
)
def standard_run_protocol(ctx: BenchmarkContext) -> GateResult:
    loaded, early = load_card_evidence(ctx, ("protocol",))
    if early is not None or loaded is None:
        return early or GateResult.skipped("no card")
    card, root = loaded.card, loaded.root
    generated, foreign = generated_tasks(ctx)
    findings = Findings()
    parsed, facts = _protocol_files(card, root, findings)
    facts.update(_protocol_documents(card, root, findings))
    rows: list[dict[str, Any]] = []
    tasks = [record.files for record in [*generated, *foreign]]
    for fixed in card.protocol.fixed:
        if fixed.source == "tasks":
            if generated:
                rows.append(_fixed_in_tasks(fixed, tasks, findings))
        else:
            rows.append(_fixed_in_file(fixed, parsed.get(fixed.source), findings))
    if not generated and not findings.problems:
        return _no_generated_task(ctx, foreign)
    return findings.result(
        f"the protocol ships: {card.protocol.experiment_template} is a template the runner "
        f"refuses, {card.protocol.preregistration_template} loads, `{card.protocol.analysis_command}` "
        f"exists, and {len(rows)} fixed setting(s) are where the card says",
        **loaded.evidence(),
        fixed=rows,
        files=facts,
    )
