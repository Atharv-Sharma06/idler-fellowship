"""Static task gates: read the task's files, start no container.

Each gate implements part of a candidate gate of docs/research/benchmark_rigor.md
(``rigor``) and, mostly, a rule of docs/harbor/tasks.md section 12.
"""

from __future__ import annotations

import hashlib
import math
import posixpath
import re
import stat
import tomllib
import unicodedata
from collections.abc import Mapping
from types import UnionType
from typing import Annotated, Any, Final, Union, get_args, get_origin

from pydantic import AliasChoices, BaseModel

from cascadebench.validation import _harbor
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.model import GateResult, Level, gate
from cascadebench.validation.sources import HARBOR_TASKS, sources
from cascadebench.validation.taskfiles import COMPOSE_NAMES, dockerfile_instructions, get_path

TASK = Level.TASK

_PINNED: Final = re.compile(r"@sha256:[0-9a-f]{64}$")
_TASK_NAME: Final = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$")
_SEMVER: Final = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?$")
_HOST_TEMPLATE: Final = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*(?::?-[^}]*)?\}$")
_COMPOSE_BRACED: Final = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)")
_COMPOSE_BARE: Final = re.compile(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)")
_REWARD_PATH: Final = re.compile(r"/logs/verifier/reward\.(?:txt|json)")

#: Variables Harbor itself exports to every Compose call (tasks.md 4.2).
HARBOR_COMPOSE_VARS: Final = frozenset(
    {"CONTEXT_DIR", "MAIN_IMAGE_NAME", "PREBUILT_IMAGE_NAME", "CPUS", "MEMORY"}
)
#: Harbor's built-in digest exclusions; a task's .gitignore must cover them (tasks.md 8.3).
GITIGNORE_REQUIRED: Final = ("__pycache__/", "*.pyc", ".DS_Store", "*.swp", "*.swo", "*~")
#: Marker that declares an early ``exit`` in test.sh to be a verifier-broken path.
VERIFIER_BROKEN_MARKER: Final = "verifier-broken"
#: Files of a test or solution directory that are infrastructure, not answers.
_NOT_ANSWERS: Final = frozenset({"Dockerfile", ".harborignore", ".gitignore", *COMPOSE_NAMES})
#: Shortest content (after stripping whitespace) that T07a looks for in the environment.
_MIN_ANSWER_BYTES: Final = 8

#: A word in command position: start of line, after ; & | ( or a backtick, inside $( ), or
#: after a keyword or wrapper that runs the next word as a command.
_COMMAND_POSITION: Final = (
    r"(?:^\s*|[;&|(`]\s*|\$\(\s*|\b(?:then|do|else|exec|sudo|env|command|time|nohup)\s+)"
)

#: Trial-time installs and downloads (tasks.md s12 r2); matched on non-comment lines.
#: Heuristic and not exhaustive (docs/VALIDATION.md section 8): code embedded in another
#: language (python -c, heredocs read by an interpreter) and build tools that fetch
#: dependencies as a side effect (cargo build, mvn, gradle) are not recognised.
INSTALL_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (label, re.compile(pattern))
    for label, pattern in (
        ("apt", r"\bapt(?:-get|itude)?\s+(?:-\S+\s+)*(?:install|update|upgrade|dist-upgrade)\b"),
        (
            "apk/yum/dnf/zypper",
            r"\b(?:apk|yum|dnf|microdnf|zypper)\s+(?:-\S+\s+)*(?:add|install)\b",
        ),
        (
            "other package managers",
            r"\b(?:snap|brew|port|choco|pkg)\s+(?:-\S+\s+)*install\b|\bpacman\s+-S"
            r"|\bnix-env\s+(?:-\S+\s+)*-i\b|\bnix\s+profile\s+install\b",
        ),
        (
            "dpkg/rpm",
            r"\bdpkg\s+(?:-\S+\s+)*(?:-i|--install)\b|\brpm\s+(?:-\S+\s+)*(?:-i|-U|--install|--upgrade)\b",
        ),
        ("pip", r"\bpip[0-9.]*\s+(?:-\S+\s+)*(?:install|download|wheel)\b"),
        (
            "python -m pip",
            r"\bpython[0-9.]*\s+(?:-\S+\s+)*-m\s+pip\s+(?:-\S+\s+)*(?:install|download|wheel)\b",
        ),
        ("pipx", r"\bpipx\s+(?:-\S+\s+)*(?:install|run|inject|upgrade|reinstall)\b"),
        ("easy_install", r"\beasy_install\b"),
        (
            "poetry/pdm/pipenv",
            r"\b(?:poetry|pdm|pipenv)\s+(?:-\S+\s+)*(?:add|install|sync|update)\b",
        ),
        ("uv", r"\buv\s+(?:pip\s+install|add|sync|tool\s+install|run\s+--with)\b"),
        ("uvx", r"\buvx\b"),
        ("npm/yarn/pnpm/bun", r"\b(?:npm|pnpm|yarn|bun)\s+(?:install|add|i|ci|exec|dlx|x)\b"),
        ("npx/bunx/pnpx", r"\b(?:npx|bunx|pnpx)\b"),
        ("deno", r"\bdeno\s+(?:install|add|cache)\b"),
        (
            "gem/cargo/go",
            r"\b(?:gem\s+install|bundle\s+install|cargo\s+(?:install|fetch)"
            r"|go\s+(?:install|get|mod\s+download))\b",
        ),
        ("conda/mamba", r"\b(?:conda|mamba|micromamba)\s+(?:install|create|env\s+create|update)\b"),
        (
            "other language installers",
            r"\b(?:cpanm|luarocks\s+install|composer\s+(?:install|require)|cabal\s+install"
            r"|opam\s+install|stack\s+install)\b|\bcpan\s+(?:-\S+\s+)*\w|\binstall\.packages\("
            r"|\bPkg\.add\(",
        ),
        ("curl", r"\bcurl\b"),
        ("wget", r"\bwget\b"),
        (
            "network client",
            _COMMAND_POSITION
            + r"(?:nc|ncat|netcat|socat|telnet|ssh|scp|sftp|ftp|lftp|aria2c|axel|httpie|http)"
            r"(?=\s|$|;|\))",
        ),
        ("bash /dev/tcp", r"/dev/(?:tcp|udp)/"),
        (
            "git network",
            r"\bgit\s+(?:-\S+(?:\s+[^-\s]\S*)?\s+)*"
            r"(?:clone|fetch|pull|ls-remote|submodule\s+update|remote\s+update)\b",
        ),
    )
)


#: Patterns of INSTALL_PATTERNS that rely on command position: matched on the line with
#: its quoted text blanked, so that a word inside an echo'd string is not a command.
_OUTSIDE_QUOTES_LABELS: Final = frozenset({"network client"})


def _outside_quotes(line: str) -> str:
    """``line`` with quoted text blanked, keeping ``$( )`` inside double quotes (it runs)."""
    out: list[str] = []
    quote = ""
    depth = 0
    i = 0
    while i < len(line):
        c = line[i]
        if quote == "'":
            quote = "" if c == "'" else quote
            out.append(" ")
        elif quote == '"':
            if c == "\\" and i + 1 < len(line):
                out.append("  " if not depth else line[i : i + 2])
                i += 1
            elif line.startswith("$(", i):
                depth += 1
                out.append("$(")
                i += 1
            elif depth and c == ")":
                depth -= 1
                out.append(")")
            elif c == '"' and not depth:
                quote = ""
                out.append(" ")
            else:
                out.append(c if depth else " ")
        elif c == "\\" and i + 1 < len(line):
            out.append(line[i : i + 2])
            i += 1
        elif c in "'\"":
            quote = c
            out.append(" ")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _rel(ctx: TaskContext, path: str) -> str:
    """A lint finding path relative to the task root."""
    root = str(ctx.root)
    return path[len(root) + 1 :] if path.startswith(root + "/") else path


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# =============================================================================== T01 static lint


@gate(
    "T01a",
    "harbor lint, every rule",
    level=TASK,
    rigor="T1",
    sources=sources("T1", f"{HARBOR_TASKS} s7.2, s12 r17"),
    what="Harbor's own static checks report nothing, with all 18 rules selected.",
    how="harbor.lint.runner.lint_task with every rule minus the documented ignore list "
    "(settings.lint_ignore); the task's own [metadata.harbor.lint] suppressions are not "
    "applied and produce a warning.",
    settings_keys=("lint_ignore",),
)
def harbor_lint(ctx: TaskContext) -> GateResult:
    ignore = ctx.settings.lint_ignore
    try:
        findings = _harbor.lint(ctx.root, ignore=ignore)
    except ValueError as exc:
        return GateResult.failed(f"lint configuration error: {exc}")
    shown = [
        {
            "rule": f["rule"],
            "path": _rel(ctx, f["path"]),
            "line": f.get("line"),
            "message": f["message"],
        }
        for f in findings
    ]
    own = get_path(ctx.files.raw, "metadata", "harbor", "lint")
    evidence = {"selected": "ALL", "ignored": list(ignore), "findings": shown}
    if shown:
        rules = sorted({f["rule"] for f in shown})
        return GateResult.failed(f"{len(shown)} lint finding(s): {', '.join(rules)}", **evidence)
    if own:
        return GateResult.warned(
            "lint is clean, but task.toml carries its own [metadata.harbor.lint] settings that "
            "a plain `harbor lint` would apply",
            task_lint_settings=own,
            **evidence,
        )
    return GateResult.passed("no findings with every rule selected", **evidence)


def _model_fields(model: type[BaseModel]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for name, info in model.model_fields.items():
        fields[name] = info.annotation
        if info.alias:
            fields[info.alias] = info.annotation
        alias = info.validation_alias
        if isinstance(alias, str):
            fields[alias] = info.annotation
        elif isinstance(alias, AliasChoices):
            for choice in alias.choices:
                if isinstance(choice, str):
                    fields[choice] = info.annotation
    # Legacy spellings that Harbor's validators accept and rename (tasks.md 2.8).
    if model.__name__ == "TaskConfig":
        fields["version"] = str
    if model.__name__ == "EnvironmentConfig":
        fields.update(memory=str, storage=str)
    return fields


def unknown_keys(value: Any, annotation: Any, prefix: str = "") -> list[str]:
    """Dotted paths of keys in ``value`` that the model ``annotation`` does not define."""
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return unknown_keys(value, args[0], prefix)
    if origin in (Union, UnionType):
        if isinstance(value, dict):
            branches = [
                a
                for a in args
                if get_origin(a) is dict or (isinstance(a, type) and issubclass(a, BaseModel))
            ]
        elif isinstance(value, list):
            branches = [a for a in args if get_origin(a) is list]
        else:
            return []
        results = [unknown_keys(value, branch, prefix) for branch in branches]
        return min(results, key=len) if results else []
    if origin is list and isinstance(value, list):
        return [
            key
            for i, item in enumerate(value)
            for key in unknown_keys(item, args[0], f"{prefix}[{i}]")
        ]
    if origin is dict and isinstance(value, dict):
        return [
            key
            for name, item in value.items()
            for key in unknown_keys(item, args[1] if len(args) > 1 else Any, f"{prefix}.{name}")
        ]
    if not (isinstance(annotation, type) and issubclass(annotation, BaseModel)):
        return []
    if not isinstance(value, dict):
        return []
    fields = _model_fields(annotation)
    found: list[str] = []
    for name, item in value.items():
        location = f"{prefix}.{name}" if prefix else name
        if name in fields:
            found += unknown_keys(item, fields[name], location)
        else:
            found.append(location)
    return found


_DEPRECATED: Final = (
    (("version",), "top-level 'version' (use schema_version)"),
    (("environment", "memory"), "environment.memory (use memory_mb)"),
    (("environment", "storage"), "environment.storage (use storage_mb)"),
    (("environment", "allow_internet"), "environment.allow_internet (use network_mode)"),
)


@gate(
    "T01b",
    "task.toml parses, validates, no unknown keys",
    level=TASK,
    rigor="T1",
    sources=sources("T1", f"{HARBOR_TASKS} s2.9"),
    what="task.toml is valid TOML, validates against Harbor's TaskConfig model, and has no "
    "key the model does not define (Harbor ignores unknown keys silently at run time).",
    how="tomllib, then TaskConfig.model_validate, then a walk of the parsed table against "
    "the model's fields; deprecated spellings produce a warning.",
)
def task_config_valid(ctx: TaskContext) -> GateResult:
    files = ctx.files
    if files.raw is None:
        return GateResult.failed(files.toml_error or "task.toml cannot be read")
    if files.config is None:
        error = (files.config_error or "").strip()
        return GateResult.failed(
            "task.toml does not validate against Harbor's TaskConfig", error=error[:2000]
        )
    unknown = unknown_keys(files.raw, _harbor.task_config_model())
    if unknown:
        return GateResult.failed(
            f"unknown key(s) in task.toml, silently ignored by Harbor: {', '.join(unknown)}",
            unknown_keys=unknown,
        )
    deprecated = [label for keys, label in _DEPRECATED if get_path(files.raw, *keys) is not None]
    if deprecated:
        return GateResult.warned(
            f"deprecated key(s): {'; '.join(deprecated)}", deprecated=deprecated
        )
    return GateResult.passed("task.toml validates against Harbor's model with no unknown keys")


def _image_problem(image: str) -> str | None:
    if "$" in image:
        return "uses a variable, so the pin cannot be checked"
    if not _PINNED.search(image):
        return "not pinned by @sha256 digest"
    return None


def _dockerfile_image_refs(text: str) -> list[tuple[int, str, str]]:
    """``(line, kind, image)`` for every external image a Dockerfile pulls."""
    refs: list[tuple[int, str, str]] = []
    stages: set[str] = set()
    for index, item in enumerate(dockerfile_instructions(text)):
        tokens = item.args.split()
        if item.keyword == "FROM":
            words = [t for t in tokens if not t.startswith("--")]
            if not words:
                continue
            image = words[0]
            if image.lower() not in stages and image.lower() != "scratch":
                refs.append((item.line, "FROM", image))
            if len(words) >= 3 and words[1].upper() == "AS":
                stages.add(words[2].lower())
            stages.add(str(index))
        elif item.keyword in ("COPY", "ADD"):
            for token in tokens:
                if token.startswith("--from="):
                    source = token.split("=", 1)[1]
                    if source.lower() not in stages and not source.isdigit():
                        refs.append((item.line, f"{item.keyword} --from", source))
        elif item.keyword == "RUN":
            for match in re.finditer(r"--mount=\S*?\bfrom=([^,\s]+)", item.args):
                source = match.group(1)
                if source.lower() not in stages and not source.isdigit():
                    refs.append((item.line, "RUN --mount from", source))
    return refs


def _compose_build_dockerfile(
    files: Any, compose: str, build: Any
) -> tuple[str | None, str | None, str | None]:
    """``(task-relative Dockerfile path, inline Dockerfile text, problem)`` of a compose build.

    Relative paths resolve against the compose file's directory (Harbor passes
    ``--project-directory`` = that directory and ``CONTEXT_DIR`` = it as well).
    """
    if isinstance(build, str):
        context, dockerfile, inline = build, "Dockerfile", None
    elif isinstance(build, Mapping):
        context = build.get("context", ".")
        dockerfile = build.get("dockerfile", "Dockerfile")
        inline = build.get("dockerfile_inline")
    else:
        return None, None, "build section is neither a path nor a mapping"
    if isinstance(inline, str):
        return None, inline, None
    if not isinstance(context, str) or not isinstance(dockerfile, str):
        return None, None, "build context or dockerfile is not a string"
    for variable in ("${CONTEXT_DIR}", "$CONTEXT_DIR"):
        if context.startswith(variable):
            context = "." + context[len(variable) :]
    if "$" in context or "$" in dockerfile or "://" in context or context.startswith("git@"):
        return (
            None,
            None,
            f"build context {context!r} / dockerfile {dockerfile!r} cannot be resolved here",
        )
    base = posixpath.dirname(compose)
    relative = posixpath.normpath(posixpath.join(base, context, dockerfile))
    if posixpath.isabs(dockerfile) or posixpath.isabs(context) or relative.startswith("../"):
        return None, None, f"build Dockerfile {relative!r} lies outside the task"
    if not (files.root / relative).is_file():
        return None, None, f"build Dockerfile {relative} not found, so its images cannot be checked"
    return relative, None, None


@gate(
    "T01c",
    "every image pinned by digest",
    level=TASK,
    rigor="T1",
    sources=sources("T1", "also rigor B8", f"{HARBOR_TASKS} s12 r1"),
    version=2,
    what="Every Dockerfile FROM, COPY --from and RUN --mount from=, every docker_image in "
    "task.toml and every compose image is pinned with @sha256:<64 hex>.",
    how="Dockerfiles parsed into logical instructions (build stages exempt; the escape parser "
    "directive honoured); compose files parsed as YAML, and for services with a build section "
    "the Dockerfile they build is parsed the same way; docker_image fields read from "
    "task.toml. Covers COPY --from, which harbor lint's unpinned-image rule misses.",
)
def images_pinned(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems: list[dict[str, Any]] = []
    pinned: list[str] = []

    def check_dockerfile(label: str, text: str) -> None:
        for line, kind, image in _dockerfile_image_refs(text):
            problem = _image_problem(image)
            entry = {"file": label, "line": line, "kind": kind, "image": image}
            if problem:
                problems.append({**entry, "problem": problem})
            else:
                pinned.append(image)

    checked = set(files.dockerfiles())
    for dockerfile in files.dockerfiles():
        check_dockerfile(dockerfile, files.read_text(dockerfile) or "")
    for compose in files.compose_files():
        data, error = files.compose_data(compose)
        if error:
            problems.append({"file": compose, "problem": error})
            continue
        services = data.get("services") if isinstance(data, Mapping) else None
        for name, service in (services or {}).items():
            if isinstance(service, Mapping) and "build" in service:
                path, inline, problem = _compose_build_dockerfile(files, compose, service["build"])
                if problem:
                    problems.append({"file": compose, "service": name, "problem": problem})
                elif inline is not None:
                    check_dockerfile(f"{compose} (services.{name}.build.dockerfile_inline)", inline)
                elif path is not None and path not in checked:
                    checked.add(path)
                    check_dockerfile(path, files.read_text(path) or "")
            if not isinstance(service, Mapping) or "image" not in service or "build" in service:
                continue
            image = str(service["image"])
            problem = _image_problem(image)
            if problem:
                problems.append(
                    {"file": compose, "service": name, "image": image, "problem": problem}
                )
            else:
                pinned.append(image)
    raw = files.raw or {}
    image_fields = [("environment",), ("verifier", "environment")]
    image_fields += [("steps", i, "verifier", "environment") for i in range(len(files.step_names))]
    for keys in image_fields:
        image = get_path(raw, *keys, "docker_image")
        if isinstance(image, str):
            problem = _image_problem(image)
            field_name = ".".join(str(k) for k in keys) + ".docker_image"
            if problem:
                problems.append(
                    {"file": "task.toml", "field": field_name, "image": image, "problem": problem}
                )
            else:
                pinned.append(image)
    if problems:
        return GateResult.failed(
            f"{len(problems)} image reference(s) not pinned by digest", problems=problems
        )
    if not pinned:
        return GateResult.warned("no image reference found to check")
    return GateResult.passed(f"{len(pinned)} image reference(s), all pinned", images=pinned)


@gate(
    "T01d",
    "scripts: present, shebang, LF, executable",
    level=TASK,
    rigor="T1",
    sources=sources("T1", f"{HARBOR_TASKS} s5, s6.5, s12 r15"),
    what="tests/test.sh and solution/solve.sh exist (per step for multi-step tasks), and every "
    "*.sh under tests/, solution/ and steps/ starts with a shebang, has LF line endings, is "
    "UTF-8 without a BOM and has the user-executable bit.",
    how="Byte-level reads and stat of each script.",
)
def scripts_well_formed(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems: list[dict[str, str]] = []
    bundled = bool(get_path(files.raw, "verifier", "environment", "docker_image"))
    for test_dir in files.test_dirs() or ["tests"]:
        has_image = (files.root / test_dir / "Dockerfile").is_file() or any(
            (files.root / test_dir / n).is_file() for n in COMPOSE_NAMES
        )
        if not (files.root / test_dir / "test.sh").is_file() and not (has_image or bundled):
            problems.append({"file": f"{test_dir}/test.sh", "problem": "missing"})
    if not files.solve_scripts():
        problems.append({"file": "solution/solve.sh", "problem": "missing (the oracle needs it)"})
    checked = files.shell_scripts()
    for script in checked:
        data = files.read_bytes(script) or b""
        path = files.root / script
        if data.startswith(b"\xef\xbb\xbf"):
            problems.append({"file": script, "problem": "starts with a UTF-8 byte order mark"})
        elif not data.startswith(b"#!"):
            problems.append({"file": script, "problem": "no shebang on line 1"})
        if b"\r" in data:
            problems.append({"file": script, "problem": "CR or CRLF line endings"})
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append({"file": script, "problem": "not valid UTF-8"})
        if not path.stat().st_mode & stat.S_IXUSR:
            problems.append({"file": script, "problem": "not executable (chmod u+x)"})
    if problems:
        return GateResult.failed(
            f"{len(problems)} script problem(s): "
            + "; ".join(f"{p['file']}: {p['problem']}" for p in problems),
            problems=problems,
            scripts=checked,
        )
    return GateResult.passed(f"{len(checked)} script(s) well formed", scripts=checked)


@gate(
    "T01e",
    "no installs or downloads at trial time",
    level=TASK,
    rigor="T1",
    sources=sources("T1", "also rigor T8", f"{HARBOR_TASKS} s7.2, s12 r2"),
    version=2,
    what="No *.sh under tests/, solution/ or steps/ installs packages or fetches anything "
    "(apt, pip and pipx, uv, npm, curl, wget, git clone, nc/ssh/scp, bash /dev/tcp, ...). "
    "Everything a phase needs is in the image.",
    how="Regular expressions over the non-comment lines of each script "
    "(gates_static.INSTALL_PATTERNS). Heuristic: code in other languages (python -c, "
    "heredocs) and build tools that fetch dependencies as a side effect are not recognised. "
    "harbor lint covers only some of these, and only for separate verifiers.",
)
def no_trial_time_installs(ctx: TaskContext) -> GateResult:
    files = ctx.files
    hits: list[dict[str, Any]] = []
    for script in files.shell_scripts():
        for number, line in files.code_lines(script):
            unquoted = _outside_quotes(line)
            for label, pattern in INSTALL_PATTERNS:
                text = unquoted if label in _OUTSIDE_QUOTES_LABELS else line
                if pattern.search(text):
                    hits.append(
                        {"file": script, "line": number, "kind": label, "text": line.strip()[:200]}
                    )
    if hits:
        return GateResult.failed(f"{len(hits)} trial-time install or download line(s)", hits=hits)
    return GateResult.passed("no trial-time installs or downloads in the scripts")


@gate(
    "T01f",
    "instruction present",
    level=TASK,
    rigor="T1",
    sources=sources("T1", f"{HARBOR_TASKS} s3"),
    what="instruction.md (or each step's) exists and is not empty after Harbor strips the "
    "leading canary lines.",
    how="Harbor's strip_canary applied to each instruction file.",
)
def instruction_present(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems = []
    lengths = {}
    for name in files.instruction_files():
        text = files.read_text(name)
        if text is None:
            problems.append(f"{name} is missing")
            continue
        shown = _harbor.strip_canary(text).strip()
        lengths[name] = len(shown)
        if not shown:
            problems.append(f"{name} is empty after canary stripping")
    if problems:
        return GateResult.failed("; ".join(problems), lengths=lengths)
    return GateResult.passed("instruction present", lengths=lengths)


# =============================================================================== T06 isolation


@gate(
    "T06a",
    "separate verifier with declared artifacts",
    level=TASK,
    rigor="T6",
    sources=sources("T6", f"{HARBOR_TASKS} s6.2, s6.3, s12 r6"),
    what='The verifier runs in its own container (environment_mode = "separate" written '
    "explicitly, or a [verifier.environment] table), and the agent's outputs reach it "
    "through declared artifacts that the tests read.",
    how="Verifier mode resolved as Harbor does (explicit mode, else separate if "
    "[verifier.environment], else shared), for the task and every step; artifacts read from "
    "task.toml; each artifact path searched for in the test files (warning if unused).",
)
def separate_verifier(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems = []
    modes = {}
    root_mode = None
    for label, table in files.verifier_tables():
        mode = table.get("environment_mode") if isinstance(table, Mapping) else None
        has_env = isinstance(table, Mapping) and "environment" in table
        if label == "verifier":
            effective = mode or ("separate" if has_env else "shared")
            root_mode = effective
        else:
            effective = mode or ("separate" if has_env else root_mode)
        modes[label] = effective
        if effective != "separate":
            problems.append(f"{label}: verifier is {effective!r}, not 'separate'")
    artifacts = files.artifact_sources()
    if not artifacts:
        problems.append(
            "no artifacts declared: a separate verifier sees nothing of the agent's work"
        )
    if problems:
        return GateResult.failed("; ".join(problems), modes=modes, artifacts=artifacts)
    test_text = "\n".join(
        files.read_text(path) or ""
        for test_dir in files.test_dirs()
        for path in files.files_under(test_dir)
    )
    unused = [a for a in artifacts if a not in test_text]
    if unused:
        return GateResult.warned(
            f"artifact(s) never mentioned by the tests: {', '.join(unused)}",
            modes=modes,
            artifacts=artifacts,
        )
    return GateResult.passed("separate verifier; artifacts declared and read by the tests",
                             modes=modes, artifacts=artifacts)  # fmt: skip


# =============================================================================== T07 leakage


@gate(
    "T07a",
    "no answer content in the agent's build inputs",
    level=TASK,
    rigor="T7",
    sources=sources("T7", f"{HARBOR_TASKS} s6.4"),
    what="No file of solution/ or tests/ (expected outputs, reference solution, test code) "
    "appears inside any file of environment/, which is what the agent's image is built from.",
    how="Byte search of each solution/tests file's whitespace-stripped content (at least 8 "
    "bytes; Dockerfiles and compose files excluded) in every environment/ file, Dockerfile "
    "included. The built image's layers are not inspected (that is T07b).",
)
def no_answer_in_environment(ctx: TaskContext) -> GateResult:
    files = ctx.files
    env_files = files.files_under("environment")
    candidates = []
    for base in [*files.solution_dirs(), *files.test_dirs()]:
        for path in files.files_under(base):
            if path.rsplit("/", 1)[-1] in _NOT_ANSWERS:
                continue
            content = (files.read_bytes(path) or b"").strip()
            if len(content) >= _MIN_ANSWER_BYTES:
                candidates.append((path, content))
    leaks = []
    for env_path in env_files:
        data = files.read_bytes(env_path) or b""
        for path, content in candidates:
            if content in data:
                leaks.append({"answer_file": path, "found_in": env_path})
    if leaks:
        return GateResult.failed(
            f"{len(leaks)} solution/test file(s) found in environment/ content", leaks=leaks
        )
    return GateResult.passed(
        f"none of {len(candidates)} solution/test file(s) appears in {len(env_files)} "
        "environment file(s)"
    )


# =============================================================================== T08 network, host


def _network_locations(files: Any) -> list[tuple[str, tuple[str | int, ...]]]:
    locations: list[tuple[str, tuple[str | int, ...]]] = [
        ("environment", ("environment",)),
        ("agent", ("agent",)),
        ("verifier", ("verifier",)),
        ("verifier.environment", ("verifier", "environment")),
    ]
    for i in range(len(files.step_names)):
        locations += [
            (f"steps[{i}].agent", ("steps", i, "agent")),
            (f"steps[{i}].verifier", ("steps", i, "verifier")),
            (f"steps[{i}].verifier.environment", ("steps", i, "verifier", "environment")),
        ]
    return locations


@gate(
    "T08a",
    "network policy declared and enforceable here",
    level=TASK,
    rigor="T8",
    sources=sources("T8", f"{HARBOR_TASKS} s4.5, s12 r12"),
    what="[environment].network_mode is written explicitly; no table declares a mode this "
    "host cannot enforce, a phase-level override, allowed_hosts, or allow_internet = false "
    "(each aborts the whole Harbor job on this machine); no compose service uses host "
    "networking.",
    how="task.toml tables read directly; compose files parsed. The enforceable modes are "
    "settings.enforceable_network_modes (default: public only, because the WSL2 kernel lacks "
    "CONFIG_NFT_FIB_INET).",
    settings_keys=("enforceable_network_modes",),
)
def network_enforceable(ctx: TaskContext) -> GateResult:
    files = ctx.files
    raw = files.raw or {}
    allowed = set(ctx.settings.enforceable_network_modes)
    problems = []
    if get_path(raw, "environment", "network_mode") is None:
        problems.append("environment.network_mode is not declared (write it explicitly)")
    for label, keys in _network_locations(files):
        table = get_path(raw, *keys)
        if not isinstance(table, Mapping):
            continue
        mode = table.get("network_mode")
        if mode is not None:
            if label in ("agent", "verifier") or label.endswith(("].agent", "].verifier")):
                problems.append(f"{label}.network_mode = {mode!r}: phase-level overrides need "
                                "egress control, which this host lacks")  # fmt: skip
            elif mode not in allowed:
                problems.append(f"{label}.network_mode = {mode!r} is not enforceable here")
        if table.get("allowed_hosts") is not None:
            problems.append(f"{label}.allowed_hosts is set (needs an allowlist policy)")
        if table.get("allow_internet") is False:
            problems.append(f"{label}.allow_internet = false maps to 'no-network'")
    for compose in files.compose_files():
        data, _error = files.compose_data(compose)
        services = data.get("services") if isinstance(data, Mapping) else None
        for name, service in (services or {}).items():
            if isinstance(service, Mapping) and str(service.get("network_mode", "")) == "host":
                problems.append(f"{compose}: service {name} uses host networking")
    if problems:
        return GateResult.failed("; ".join(problems), allowed_modes=sorted(allowed))
    return GateResult.passed(
        f"network_mode {get_path(raw, 'environment', 'network_mode')!r}, enforceable here"
    )


def _env_tables(files: Any) -> list[tuple[str, Any]]:
    raw = files.raw or {}
    tables = [
        ("environment.env", get_path(raw, "environment", "env")),
        ("verifier.env", get_path(raw, "verifier", "env")),
        ("verifier.environment.env", get_path(raw, "verifier", "environment", "env")),
        ("solution.env", get_path(raw, "solution", "env")),
    ]
    for i in range(len(files.step_names)):
        tables += [
            (f"steps[{i}].verifier.env", get_path(raw, "steps", i, "verifier", "env")),
            (
                f"steps[{i}].verifier.environment.env",
                get_path(raw, "steps", i, "verifier", "environment", "env"),
            ),
        ]
    return tables


@gate(
    "T08b",
    "no host-environment templates",
    level=TASK,
    rigor="T8",
    sources=sources("T8", "also rigor T16", f"{HARBOR_TASKS} s4.2, s4.6, s12 r13"),
    what="No env value in task.toml is a ${VAR} or ${VAR:-default} host template, and no "
    "compose file interpolates a variable Harbor does not itself provide. Otherwise results "
    "depend on the launching shell and unattended runs stop at a prompt.",
    how="Harbor's template rule (whole value is ${...}) applied to every env table; compose "
    "text scanned for $VAR and ${VAR} outside comments, allowing Harbor's CONTEXT_DIR, "
    "MAIN_IMAGE_NAME, PREBUILT_IMAGE_NAME, CPUS, MEMORY and the task's own [environment.env] "
    "keys.",
)
def no_host_env_templates(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems = []
    for label, table in _env_tables(files):
        if not isinstance(table, Mapping):
            continue
        for key, value in table.items():
            if isinstance(value, str) and _HOST_TEMPLATE.match(value.strip()):
                problems.append({"where": f"{label}.{key}", "value": value})
    env_keys = get_path(files.raw, "environment", "env") or {}
    allowed = set(HARBOR_COMPOSE_VARS) | set(env_keys if isinstance(env_keys, Mapping) else {})
    for compose in files.compose_files():
        text = files.read_text(compose) or ""
        for number, line in enumerate(text.splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            names = _COMPOSE_BRACED.findall(line) + _COMPOSE_BARE.findall(line)
            for name in names:
                if name not in allowed:
                    problems.append({"where": f"{compose}:{number}", "value": f"${name}"})
    if problems:
        return GateResult.failed(
            f"{len(problems)} host-environment reference(s): "
            + ", ".join(p["where"] for p in problems),
            references=problems,
        )
    return GateResult.passed("the task reads nothing from the host environment")


# =============================================================================== T09 budgets


@gate(
    "T09a",
    "timeouts declared",
    level=TASK,
    rigor="T9",
    sources=sources("T9", f"{HARBOR_TASKS} s2.3, s6.6, s6.8, s12 r9-10"),
    what="[agent].timeout_sec (no default: unbounded otherwise), [verifier].timeout_sec and "
    "[environment].build_timeout_sec are written explicitly as positive finite numbers; every "
    "step of a multi-step task repeats the verifier timeout (steps do not inherit it).",
    how="task.toml read directly (defaults filled in by the model do not count).",
)
def timeouts_declared(ctx: TaskContext) -> GateResult:
    raw = ctx.files.raw or {}
    required: list[tuple[str | int, ...]] = [
        ("agent", "timeout_sec"),
        ("verifier", "timeout_sec"),
        ("environment", "build_timeout_sec"),
    ]
    required += [("steps", i, "verifier", "timeout_sec") for i in range(len(ctx.files.step_names))]
    problems = []
    values = {}
    for keys in required:
        label = ".".join(str(k) for k in keys)
        value = get_path(raw, *keys)
        values[label] = value
        if value is None:
            problems.append(f"{label} is not set")
        elif not _is_number(value) or value <= 0:
            problems.append(f"{label} = {value!r} is not a positive number")
    if problems:
        return GateResult.failed("; ".join(problems), values=values)
    return GateResult.passed("all timeouts declared", values=values)


@gate(
    "T09b",
    "cpus and memory declared",
    level=TASK,
    rigor="T9",
    sources=sources("T9", f"{HARBOR_TASKS} s4.4, s12 r14"),
    what="[environment].cpus and memory_mb are declared positive numbers (hard limits on local "
    "Docker; without them behaviour depends on what else runs), and likewise for a "
    "[verifier.environment] table if present.",
    how="task.toml read directly.",
)
def resources_declared(ctx: TaskContext) -> GateResult:
    raw = ctx.files.raw or {}
    tables = [("environment",)]
    if isinstance(get_path(raw, "verifier", "environment"), Mapping):
        tables.append(("verifier", "environment"))
    problems = []
    values = {}
    for keys in tables:
        for name in ("cpus", "memory_mb"):
            label = ".".join(keys) + f".{name}"
            value = get_path(raw, *keys, name)
            values[label] = value
            if value is None:
                problems.append(f"{label} is not set")
            elif not _is_number(value) or value <= 0:
                problems.append(f"{label} = {value!r} is not a positive number")
    if problems:
        return GateResult.failed("; ".join(problems), values=values)
    return GateResult.passed("cpus and memory_mb declared", values=values)


# =============================================================================== T10 instruction


@gate(
    "T10a",
    "every artifact is named in the instruction",
    level=TASK,
    rigor="T10",
    sources=sources("T10", f"{HARBOR_TASKS} s6.3"),
    what="Each declared artifact path (what the verifier reads) appears verbatim in the "
    "instruction the agent receives. The zero-cost part of T10; judging whether instruction "
    "and tests agree is T10b.",
    how="Substring search of each artifact source path in the canary-stripped instruction text.",
)
def artifacts_in_instruction(ctx: TaskContext) -> GateResult:
    files = ctx.files
    artifacts = files.artifact_sources()
    if not artifacts:
        return GateResult.not_applicable("no artifacts declared (see T06a)")
    text = "\n".join(
        _harbor.strip_canary(files.read_text(name) or "") for name in files.instruction_files()
    )
    missing = [a for a in artifacts if a not in text]
    if missing:
        return GateResult.failed(
            f"artifact path(s) not named in the instruction: {', '.join(missing)}",
            artifacts=artifacts,
            missing=missing,
        )
    return GateResult.passed("every artifact path is named in the instruction", artifacts=artifacts)


# =============================================================================== T11 scoring


#: Operators that end one simple command and start the next.
_SHELL_OPERATORS: Final = frozenset({";", "&&", "||", "|", "|&", "&", ";;", "(", ")"})
#: Reserved words after which the next word is again in command position.
_SHELL_PREFIXES: Final = frozenset(
    {"then", "do", "else", "elif", "if", "while", "until", "!", "time", "{", "}", "fi", "done"}
)
_FUNCTION_DEF: Final = re.compile(
    r"^\s*(?:function\s+([A-Za-z_][\w.:-]*)\s*(?:\(\s*\))?|([A-Za-z_][\w.:-]*)\s*\(\s*\))\s*(\{)?"
)
_ASSIGNMENT: Final = re.compile(r"^[A-Za-z_]\w*(?:\[[^]]*\])?\+?=")
_REDIRECT_OPERATOR: Final = r"(?:\d*(?:<<<|<<-?|>>|<>|>&|<&|>\||[<>])|&>>?)"
_REDIRECT_ONLY: Final = re.compile(rf"^{_REDIRECT_OPERATOR}$")
_REDIRECT_WITH_TARGET: Final = re.compile(rf"^{_REDIRECT_OPERATOR}\S")


def _shell_tokens(line: str) -> list[str]:
    """Words and control operators of one shell line (quotes and ``$( )`` kept in words).

    A small, conservative tokenizer: enough to find command words for T11a,
    not a shell parser.  An unquoted ``#`` that starts a word ends the line.
    """
    tokens: list[str] = []
    word: list[str] = []
    quote = ""
    depth = 0
    i = 0
    n = len(line)

    def flush() -> None:
        if word:
            tokens.append("".join(word))
            word.clear()

    while i < n:
        c = line[i]
        if quote:
            word.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                word.append(line[i + 1])
                i += 1
            elif c == quote:
                quote = ""
            i += 1
            continue
        if c in "'\"":
            quote = c
            word.append(c)
        elif c == "\\" and i + 1 < n:
            word += [c, line[i + 1]]
            i += 1
        elif c == "(" and word and word[-1] == "$":
            depth += 1
            word.append(c)
        elif depth and c == ")":
            depth -= 1
            word.append(c)
        elif depth:
            word.append(c)
        elif c.isspace():
            flush()
        elif c == "#" and not word:
            break
        elif line[i : i + 2] in ("&&", "||", ";;", "|&") and not (
            line[i] == "&" and word and word[-1] in "<>"
        ):
            flush()
            tokens.append(line[i : i + 2])
            i += 1
        elif c in ";|()" or (
            c == "&" and not (word and word[-1] in "<>") and line[i + 1 : i + 2] != ">"
        ):
            flush()
            tokens.append(c)
        else:
            word.append(c)
        i += 1
    flush()
    return tokens


def _shell_commands(line: str) -> list[list[str]]:
    """The simple commands of one line, each as its words (leading assignments dropped)."""
    commands: list[list[str]] = []
    current: list[str] | None = None
    for token in _shell_tokens(line):
        if token in _SHELL_OPERATORS:
            current = None
            continue
        if current is None:
            if token in _SHELL_PREFIXES or _ASSIGNMENT.match(token):
                continue
            current = []
            commands.append(current)
        current.append(token)
    return commands


def _unquote(word: str) -> str:
    return word.replace('"', "").replace("'", "")


def _sets_errexit(words: list[str]) -> bool:
    if not words or words[0] != "set":
        return False
    args = [_unquote(w) for w in words[1:]]
    for i, arg in enumerate(args):
        if arg.startswith("-") and not arg.startswith("--") and "e" in arg[1:]:
            return True
        if arg == "errexit" and i > 0 and args[i - 1] in ("-o",):
            return True
    return False


def _ends_script(words: list[str]) -> bool:
    """``exit`` (any status), or ``exec`` replacing the shell with another program."""
    if not words:
        return False
    if words[0] == "exit":
        return True
    if words[0] == "exec":
        # ``exec >log 2>&1`` only redirects; ``exec prog`` replaces the shell.
        skip = False
        for word in words[1:]:
            if skip:
                skip = False
            elif _REDIRECT_ONLY.match(word):
                skip = True
            elif not _REDIRECT_WITH_TARGET.match(word):
                return True
    return False


def _functions(code: list[tuple[int, str]]) -> dict[str, list[tuple[int, str]]]:
    """Shell functions of a script: name -> the code lines of its definition (body included)."""
    found: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    depth = 0
    opened = False
    for number, line in code:
        if current is None:
            match = _FUNCTION_DEF.match(line)
            if not match:
                continue
            current = match.group(1) or match.group(2)
            found[current] = []
            depth = 0
            opened = False
        found[current].append((number, line))
        for token in _shell_tokens(line):
            if token == "{":
                depth += 1
                opened = True
            elif token == "}" or token.endswith(";}"):
                depth -= 1
        if opened and depth <= 0:
            current = None
    return found


class _RewardReading:
    """How one test.sh writes its reward, read statically (gate T11a)."""

    def __init__(self, code: list[tuple[int, str]]) -> None:
        self.code = code
        self.variables: set[str] = set()
        for _number, line in code:
            match = re.match(
                r"\s*(?:local\s+|readonly\s+|export\s+|declare\s+(?:-\w+\s+)*)?(\w+)=\S*"
                + _REWARD_PATH.pattern,
                line,
            )
            if match:
                self.variables.add(match.group(1))
        self.functions = _functions(code)
        self.in_function = {n for body in self.functions.values() for n, _line in body}
        # Functions that write the reward, directly or through another such function.
        self.writers: set[str] = set()
        changed = True
        while changed:
            changed = False
            for name, body in self.functions.items():
                if name not in self.writers and any(self.writes(line) for _n, line in body):
                    self.writers.add(name)
                    changed = True

    def _direct(self, line: str) -> bool:
        if ">" not in line and not re.search(r"\btee\b", line):
            return False
        return bool(_REWARD_PATH.search(line)) or any(
            re.search(r"\$\{?" + re.escape(name) + r"\b", line) for name in self.variables
        )

    def writes(self, line: str) -> bool:
        """The line writes the reward, or calls a function that does."""
        return self._direct(line) or any(
            words[0] in self.writers for words in _shell_commands(line) if words
        )

    def write_lines(self) -> list[int]:
        """Lines that write the reward when executed (a function's definition does not)."""
        return [n for n, line in self.code if n not in self.in_function and self.writes(line)]

    def reward_traps(self) -> list[int]:
        """Lines setting a trap on EXIT whose action writes the reward."""
        found = []
        for number, line in self.code:
            for words in _shell_commands(line):
                args = [w for w in words[1:] if w != "--"]
                if words[0] != "trap" or len(args) < 2:
                    continue
                signals = {_unquote(s).upper() for s in args[1:]}
                if signals & {"EXIT", "0", "SIGEXIT"} and self.writes(_unquote(args[0])):
                    found.append(number)
        return found

    def early_exits(self, last_write: int) -> list[tuple[int, str]]:
        """``exit`` or ``exec <program>`` before ``last_write``, not right after a reward write.

        Lines inside a reward-writing function are skipped (such a function
        ends the script after writing).
        """
        skip = {n for name in self.writers for n, _line in self.functions[name]}
        found = []
        previous = ""
        for number, line in self.code:
            if (
                number < last_write
                and number not in skip
                and any(_ends_script(words) for words in _shell_commands(line))
                and not (self.writes(line) or self.writes(previous))
            ):
                found.append((number, line))
            previous = line
        return found


def _errexit_lines(files: Any, script: str) -> list[int]:
    found = []
    text = files.read_text(script) or ""
    first = text.splitlines()[0] if text else ""
    if first.startswith("#!") and re.search(r"\s-\w*e", first):
        found.append(1)
    for number, line in files.code_lines(script):
        if any(_sets_errexit(words) for words in _shell_commands(line)):
            found.append(number)
    return sorted(set(found))


@gate(
    "T11a",
    "test.sh always writes a reward",
    level=TASK,
    rigor="T11",
    sources=sources("T11", f"{HARBOR_TASKS} s6.5, s12 r7"),
    version=2,
    what="Each test.sh writes /logs/verifier/reward.txt or reward.json; does not use errexit "
    "(set -e makes a failing comparison abort before the reward is written, turning a wrong "
    "answer into an infrastructure error) unless an EXIT trap writes the reward; and every "
    "exit before the final reward write is marked as a verifier-broken path.",
    how="Static reading of test.sh, split into simple commands at ;, &&, ||, |, & and "
    "parentheses (quotes respected): the reward path (directly, through a variable, or "
    "through a shell function that writes it), set -e / -o errexit anywhere in a command "
    "list (also in the shebang), trap ... EXIT whose action writes the reward, and exit or "
    "exec <program> before the last reward-writing command outside a function definition "
    f"lacking a '{VERIFIER_BROKEN_MARKER}' marker on the same or preceding line (warning). "
    "Heuristic: eval, source, aliases and indirect calls are not followed. The dynamic gates "
    "exercise the paths the oracle, nop and controls take.",
)
def reward_always_written(ctx: TaskContext) -> GateResult:
    files = ctx.files
    scripts = files.test_scripts()
    if not scripts:
        return GateResult.not_applicable("no test.sh on disk (verifier image bundles its tests)")
    failures: list[str] = []
    warnings: list[dict[str, Any]] = []
    for script in scripts:
        reading = _RewardReading(list(files.code_lines(script)))
        write_lines = reading.write_lines()
        if not write_lines:
            failures.append(f"{script}: never writes /logs/verifier/reward.txt or reward.json")
            continue
        errexit = _errexit_lines(files, script)
        if errexit and not reading.reward_traps():
            failures.append(
                f"{script}: errexit (set -e) on line(s) {errexit} without a trap on EXIT that "
                "writes the reward"
            )
        all_lines = (files.read_text(script) or "").splitlines()
        for number, line in reading.early_exits(max(write_lines)):
            context = " ".join(all_lines[max(0, number - 2) : number])
            if VERIFIER_BROKEN_MARKER not in context:
                warnings.append({"file": script, "line": number, "text": line.strip()})
    if failures:
        return GateResult.failed("; ".join(failures), early_exits=warnings)
    if warnings:
        return GateResult.warned(
            f"{len(warnings)} exit(s) before the reward write without a "
            f"'{VERIFIER_BROKEN_MARKER}' marker",
            early_exits=warnings,
        )
    return GateResult.passed("every test script writes a reward on its non-broken paths",
                             scripts=scripts)  # fmt: skip


# =============================================================================== T15 provenance


def _canary_required_files(files: Any) -> list[str]:
    required = ["task.toml", *files.instruction_files()]
    if files.exists("README.md"):
        required.append("README.md")
    required += files.dockerfiles() + files.compose_files()
    required += files.test_scripts() + files.solve_scripts()
    return sorted(set(required))


def _isolation_overlay() -> tuple[str, bytes] | None:
    """The generation framework's network-isolation overlay as ``(path, exact bytes)``.

    Imported from ``cascadebench.generate._pure`` and never copied here: a copy could drift from
    what the framework writes and would then exempt the wrong bytes.  ``None`` when the
    constants cannot be imported, in which case nothing is exempt.
    """
    try:
        from cascadebench.generate._pure import _ISOLATED_COMPOSE, _ISOLATED_COMPOSE_PATH
    except ImportError:
        return None
    if not (
        isinstance(_ISOLATED_COMPOSE_PATH, str)
        and isinstance(_ISOLATED_COMPOSE, bytes)
        and _ISOLATED_COMPOSE
    ):
        return None
    return _ISOLATED_COMPOSE_PATH, _ISOLATED_COMPOSE


def _overlay_key(_ctx: TaskContext) -> list[str] | None:
    """Cache-key part: the exempt overlay, so a change of the framework's constant is a new key."""
    overlay = _isolation_overlay()
    return None if overlay is None else [overlay[0], overlay[1].hex()]


def _canary_view(text: str) -> str:
    """``text`` as a reader (or a corpus filter) would see it: compatibility characters folded
    (full-width letters and digits), invisible and format characters (zero-width spaces and
    joiners, the soft hyphen, a byte order mark) removed, case folded."""
    folded = unicodedata.normalize("NFKC", text)
    visible = "".join(
        char for char in folded if unicodedata.category(char) not in ("Cf", "Cc") or char in "\n\t"
    )
    return visible.casefold()


def shows_canary(guid: str, text: str) -> bool:
    """Whether ``text`` shows the canary GUID to an agent that reads it, however it is spelt.

    The exact text counts, and so does the GUID in another letter case, with invisible
    characters inside, in full-width forms, or without its hyphens: all of them identify the
    dataset to whoever reads the file, so none may be visible to the agent.
    """
    seen = _canary_view(text)
    wanted = _canary_view(guid)
    return wanted in seen or wanted.replace("-", "") in seen.replace("-", "")


def _exempt_overlay(files: Any, required: list[str]) -> list[str]:
    """Required files that are the framework's isolation overlay, byte for byte.

    The overlay is fixed infrastructure (``services: main: network_mode: none``) with no
    benchmark content, so it carries no canary.  The comparison is on raw bytes at the
    framework's own path: any other path, and any difference at all, even one byte, ends the
    exemption and the file must carry the canary like every other compose file.
    """
    overlay = _isolation_overlay()
    if overlay is None:
        return []
    path, content = overlay
    if path in required and files.read_bytes(path) == content:
        return [path]
    return []


@gate(
    "T15a",
    "canary policy",
    level=TASK,
    rigor="T15",
    sources=sources("T15", "also rigor B6", f"{HARBOR_TASKS} s3, s7.1"),
    version=3,
    what="The project canary GUID is in every authored source file (task.toml, instruction, "
    "README, Dockerfiles, compose files, test.sh, solve.sh) and nowhere the agent can see it: "
    "not in the instruction after Harbor strips its leading canary lines, and not in "
    "environment/ files other than Dockerfiles and compose files, in any spelling (upper case, "
    "invisible characters inside, full-width letters, without hyphens). The one exception is the "
    "generation framework's fixed network-isolation overlay, environment/docker-compose.yaml "
    "with exactly the framework's bytes: it has no benchmark content and carries no canary.",
    how="Exact substring search for settings.canary_guid in the source files (what a corpus "
    "filter looks for); in what the agent sees (Harbor's strip_canary applied to the instruction, "
    "the environment/ files) the search is on the NFKC-folded, case-folded text with format and "
    "control characters removed, with and without hyphens (shows_canary). The overlay exemption compares raw bytes with the constants of "
    "cascadebench.generate._pure (imported, not copied): any difference, even one byte, or a "
    "different path ends the exemption, and nothing is exempt when the constants cannot be "
    "imported. Data fixtures compared byte for byte are exempt.",
    settings_keys=("canary_guid", "canary_required"),
    extra_key=_overlay_key,
)
def canary_policy(ctx: TaskContext) -> GateResult:
    if not ctx.settings.canary_required:
        return GateResult.not_applicable("canary policy disabled by settings.canary_required")
    files = ctx.files
    guid = ctx.settings.canary_guid
    required = _canary_required_files(files)
    exempt = _exempt_overlay(files, required)
    missing = [
        name
        for name in required
        if name not in exempt and guid not in (files.read_text(name) or "")
    ]
    visible = []
    for name in files.instruction_files():
        if shows_canary(guid, _harbor.strip_canary(files.read_text(name) or "")):
            visible.append(f"{name} (still present after canary stripping)")
    for name in files.files_under("environment"):
        base = name.rsplit("/", 1)[-1]
        if (
            base != "Dockerfile"
            and base not in COMPOSE_NAMES
            and shows_canary(guid, files.read_text(name) or "")
        ):
            visible.append(f"{name} (agent-visible environment file)")
    if missing or visible:
        parts = []
        if missing:
            parts.append(f"canary missing from {', '.join(missing)}")
        if visible:
            parts.append(f"canary visible to the agent in {', '.join(visible)}")
        return GateResult.failed(
            "; ".join(parts), missing=missing, visible=visible, exempt=exempt, guid=guid
        )
    carrying = [name for name in required if name not in exempt]
    note = (
        f", {', '.join(exempt)} exempt (the framework's isolation overlay, byte for byte)"
        if exempt
        else ""
    )
    return GateResult.passed(
        f"canary present in {len(carrying)} source file(s){note}, hidden from the agent",
        files=carrying,
        exempt=exempt,
        guid=guid,
    )


def _sibling_names(ctx: TaskContext) -> list[list[str]]:
    parent = ctx.root.parent
    names = []
    for sibling in sorted(parent.iterdir()) if parent.is_dir() else []:
        if sibling == ctx.root or not (sibling / "task.toml").is_file():
            continue
        try:
            data = tomllib.loads((sibling / "task.toml").read_text(encoding="utf-8"))
            name = get_path(data, "task", "name")
        except (OSError, ValueError):
            name = None
        names.append([sibling.name, name if isinstance(name, str) else ""])
    return names


@gate(
    "T15b",
    "name, version and directory name",
    level=TASK,
    rigor="T15",
    sources=sources("T15", f"{HARBOR_TASKS} s2.2, s8.1, s12 r19", "docs/harbor/jobs.md P15, P24"),
    what="[task] has a valid org/name and a semantic version; the name is unique among the "
    "task directories next to this one (Harbor merges same-named tasks); the directory name "
    "has no '__' (Harbor's trial-name separator) and fits Harbor's 32-character trial prefix.",
    how="task.toml read directly; sibling directories' task.toml files read.",
    extra_key=lambda ctx: _sibling_names(ctx),
)
def name_and_version(ctx: TaskContext) -> GateResult:
    files = ctx.files
    problems = []
    warnings = []
    name = get_path(files.raw, "task", "name")
    version = get_path(files.raw, "task", "version")
    if not isinstance(name, str):
        problems.append("[task].name is missing")
    elif not _TASK_NAME.match(name) or ".." in name:
        problems.append(f"[task].name {name!r} is not of the form org/name")
    if not isinstance(version, str):
        problems.append("[task].version is missing")
    elif not _SEMVER.match(version):
        problems.append(f"[task].version {version!r} is not a semantic version (MAJOR.MINOR.PATCH)")
    if "__" in files.dir_name:
        problems.append(f"directory name {files.dir_name!r} contains '__'")
    if len(files.dir_name) > 32:
        warnings.append(f"directory name longer than 32 characters ({len(files.dir_name)})")
    duplicates = [d for d, n in _sibling_names(ctx) if isinstance(name, str) and n == name]
    if duplicates:
        problems.append(f"[task].name {name!r} also used by sibling(s): {', '.join(duplicates)}")
    evidence = {"name": name, "version": version, "dir_name": files.dir_name}
    if problems:
        return GateResult.failed("; ".join(problems + warnings), **evidence)
    if warnings:
        return GateResult.warned("; ".join(warnings), **evidence)
    return GateResult.passed(f"{name} {version}", **evidence)


@gate(
    "T15c",
    ".gitignore covers Harbor's digest exclusions",
    level=TASK,
    rigor="T15",
    sources=sources("T15", f"{HARBOR_TASKS} s8.3, s12 r19"),
    what="The task has a .gitignore listing __pycache__/, *.pyc, .DS_Store, *.swp, *.swo and *~ "
    "(a task .gitignore replaces Harbor's built-in exclusions, so a weak one lets junk into "
    "the task digest).",
    how="Line-by-line comparison of the task's .gitignore.",
)
def gitignore_present(ctx: TaskContext) -> GateResult:
    text = ctx.files.read_text(".gitignore")
    if text is None:
        return GateResult.failed(".gitignore is missing")
    lines = {line.strip() for line in text.splitlines()}
    missing = [
        pattern
        for pattern in GITIGNORE_REQUIRED
        if pattern not in lines and pattern.rstrip("/") not in lines
    ]
    if missing:
        return GateResult.failed(f".gitignore does not list {', '.join(missing)}", missing=missing)
    return GateResult.passed(".gitignore covers Harbor's built-in exclusions")


# =============================================================================== T16 independence


@gate(
    "T16a",
    "build contexts hold no undefended task files",
    level=TASK,
    rigor="T16",
    sources=sources("T16", "also rigor T7", f"{HARBOR_TASKS} s4.3, s12 r5"),
    what="Docker build contexts (environment/ when Harbor builds the agent image; a tests "
    "directory with its own Dockerfile or compose file) contain nothing but the Dockerfile "
    "and compose files, unless each other file's SHA-256 is pinned in that Dockerfile with a "
    "sha256sum check. Otherwise BuildKit can silently bake another task's same-named, "
    "same-sized file into the image (tasks.md 4.3).",
    how="Every file of each build context hashed; the Dockerfile's instructions (comments "
    "excluded) searched for the digest and for sha256sum.",
    version=2,
)
def build_context_hygiene(ctx: TaskContext) -> GateResult:
    files = ctx.files
    undefended = []
    defended = []
    for context in files.build_contexts():
        # Only instructions defend a file: a digest or "sha256sum" in a comment checks nothing.
        dockerfile = "\n".join(
            f"{item.keyword} {item.args}"
            for item in dockerfile_instructions(files.read_text(f"{context}/Dockerfile") or "")
        )
        for path in files.files_under(context):
            base = path.rsplit("/", 1)[-1]
            if base in ("Dockerfile", ".dockerignore", *COMPOSE_NAMES):
                continue
            digest = hashlib.sha256(files.read_bytes(path) or b"").hexdigest()
            if digest in dockerfile and "sha256sum" in dockerfile:
                defended.append(path)
            else:
                undefended.append({"file": path, "sha256": digest})
    evidence = {"contexts": files.build_contexts(), "defended": defended}
    if undefended:
        return GateResult.failed(
            f"{len(undefended)} undefended file(s) in Docker build contexts: "
            + ", ".join(u["file"] for u in undefended),
            undefended=undefended,
            **evidence,
        )
    if defended:
        return GateResult.passed(f"{len(defended)} build-context file(s), each digest-pinned",
                                 **evidence)  # fmt: skip
    return GateResult.passed("build contexts hold only Dockerfiles and compose files", **evidence)
