"""The environment fingerprint: a committed record of the environment, and a drift check.

``python -m cascadebench.validation.fingerprint --write docs/validation/environment-fingerprint.json``
records two kinds of fact:

``static``
    Facts of the repository that no machine changes: the SHA-256 of ``uv.lock``, the versions of
    Harbor and LiteLLM the lock pins, the exact Harbor pin of ``pyproject.toml``, the digest of
    every base image and every pinned package of the Dockerfiles that the card's frozen families
    generate, and the SHA-256 of the framework's isolation overlay.  ``--check`` recomputes them
    from the files.  A difference is a **static problem**: the record is stale, or the lock or a
    Dockerfile changed without the record being written again.  Gate B08 fails on it.

``live``
    Facts of the machine that ran ``--write``: the versions of Python, Harbor, LiteLLM, Docker (client
    and server), Docker Compose, git and uv, and the kernel release.  ``--check`` probes the same
    tools again.  A difference is **drift**: the environment is not the one the record describes.
    Drift is reported one difference at a time and never silently; gate B08 reports it as a warning,
    because Docker Desktop updates itself and a changed patch version is not a defect of the tasks.

Nothing personal is recorded: no user name, host name, absolute path or environment variable.  The
fingerprint says what was installed, not who installed it or where.

Exit status of the command line: 0 the record agrees and nothing drifted, 1 a static problem,
2 drift only, 64 a usage error.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Final

from cascadebench.hashing import sha256_bytes
from cascadebench.validation.card import DEFAULT_CARD_PATH, BenchmarkCard, CardError, read_card
from cascadebench.validation.packages import installs_in, pinned_apt_packages

__all__ = [
    "FINGERPRINT_SCHEMA",
    "LIVE_KEYS",
    "FingerprintReport",
    "Runner",
    "build_fingerprint",
    "check_fingerprint",
    "collect_live",
    "collect_static",
    "harbor_pin",
    "live_environment",
    "locked_versions",
    "main",
    "run_command",
]

FINGERPRINT_SCHEMA: Final = "cascadebench.environment-fingerprint/1"
#: The live facts, in the order the record lists them.
LIVE_KEYS: Final = (
    "python",
    "harbor",
    "litellm",
    "docker_client",
    "docker_server",
    "docker_compose",
    "git",
    "uv",
    "kernel",
    "machine",
)

#: ``(argv)`` and a time limit in seconds to ``(exit code, stdout, stderr)``.
Runner = Callable[[Sequence[str], float], tuple[int, str, str]]

_VERSION_WORD: Final = re.compile(r"v?\d+(?:\.\d+)+[0-9A-Za-z.+~_-]*")
_IMAGE: Final = re.compile(r"^(?P<name>[^@\s]+)@(?P<digest>sha256:[0-9a-f]{64})$")
_HARBOR_PIN: Final = re.compile(r"^harbor\s*==\s*(\d+\.\d+\.\d+)\s*$")
_PROBE_SECONDS: Final = 15.0


def run_command(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
    """Run ``argv`` (no shell, no stdin); ``(127, "", reason)`` when it cannot be run at all."""
    try:
        done = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", f"{type(exc).__name__}"
    return done.returncode, done.stdout, done.stderr


def _version_of(text: str) -> str | None:
    """The first version-looking word of ``text`` (never a path, a host or a user name)."""
    found = _VERSION_WORD.search(text)
    return found.group(0) if found else None


def _tool(runner: Runner, argv: Sequence[str]) -> str | None:
    code, out, _err = runner(argv, _PROBE_SECONDS)
    return _version_of(out) if code == 0 else None


def _package(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def collect_live(runner: Runner = run_command) -> dict[str, str | None]:
    """The live facts; ``None`` for a tool that is missing or does not answer."""
    return {
        "python": platform.python_version(),
        "harbor": _package("harbor"),
        "litellm": _package("litellm"),
        "docker_client": _tool(runner, ["docker", "version", "--format", "{{.Client.Version}}"]),
        "docker_server": _tool(runner, ["docker", "info", "--format", "{{.ServerVersion}}"]),
        "docker_compose": _tool(runner, ["docker", "compose", "version", "--short"]),
        "git": _tool(runner, ["git", "--version"]),
        "uv": _tool(runner, ["uv", "--version"]),
        "kernel": platform.release() or None,
        "machine": platform.machine() or None,
    }


@cache
def _default_live() -> tuple[tuple[str, str | None], ...]:
    return tuple(collect_live().items())


def live_environment() -> dict[str, str | None]:
    """The live facts of this process's machine, probed once per process."""
    return dict(_default_live())


# ----------------------------------------------------------------------------------- static facts


def locked_versions(lock_text: str) -> tuple[dict[str, str], str | None]:
    """``({package: version}, requires-python)`` of the packages the record tracks in a uv.lock."""
    data = tomllib.loads(lock_text)
    wanted = {"harbor", "litellm"}
    versions = {
        str(item["name"]): str(item["version"])
        for item in data.get("package", [])
        if item.get("name") in wanted and "version" in item
    }
    requires = data.get("requires-python")
    return versions, requires if isinstance(requires, str) else None


def harbor_pin(pyproject_text: str) -> str | None:
    """The exact version ``pyproject.toml`` pins Harbor to (``harbor==X``), or None."""
    data = tomllib.loads(pyproject_text)
    for item in data.get("project", {}).get("dependencies", []):
        found = _HARBOR_PIN.match(str(item))
        if found:
            return found.group(1)
    return None


def _split_image(image: str) -> tuple[str, str] | None:
    found = _IMAGE.match(image)
    return (found.group("name"), found.group("digest")) if found else None


def render_dockerfiles(family_name: str) -> list[str]:
    """The Dockerfile text of every arm (first group of indices) of a registered family."""
    from cascadebench.generate import GenerationConfig, MasterSeed, get_family, render_instance
    from cascadebench.generate.family import seed_group_of

    family = get_family(family_name)
    seed = MasterSeed("fingerprint", 1, public=True)
    texts = []
    for index in range(seed_group_of(family)):
        rendered = render_instance(family, seed, index, GenerationConfig())
        spec = rendered.files.get("environment/Dockerfile")
        if spec is not None:
            texts.append(bytes(spec.content).decode("utf-8"))
    return texts


def family_environment(dockerfiles: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """Base images, pinned packages and problems of the Dockerfiles ``{family: [text, ...]}``."""
    from cascadebench.validation.gates_static import _dockerfile_image_refs

    images: dict[tuple[str, str], set[str]] = {}
    packages: dict[str, str] = {}
    problems: list[str] = []
    for family, texts in sorted(dockerfiles.items()):
        for text in texts:
            for _line, kind, image in _dockerfile_image_refs(text):
                split = _split_image(image)
                if split is None:
                    problems.append(f"{family}: {kind} {image} is not pinned by digest")
                else:
                    images.setdefault(split, set()).add(family)
            for install in installs_in(text):
                problems += [f"{family}: {reason}" for reason in install.unpinned]
            packages.update(pinned_apt_packages(text))
    return {
        "base_images": [
            {"image": name, "digest": digest, "used_by": sorted(users)}
            for (name, digest), users in sorted(images.items())
        ],
        "apt_packages": dict(sorted(packages.items())),
        "problems": sorted(set(problems)),
    }


def collect_static(
    root: Path,
    card: BenchmarkCard,
    *,
    dockerfiles: Mapping[str, Sequence[str]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """``(static facts, problems found while reading them)`` of the repository at ``root``.

    Dockerfiles are those the card's calibration and frozen families generate (a draft family's
    environment is not part of the record until it is frozen), unless ``dockerfiles`` is given.
    """
    problems: list[str] = []
    lock_bytes = (root / card.environment.lockfile).read_bytes()
    locked, requires = locked_versions(lock_bytes.decode("utf-8"))
    pin = harbor_pin((root / card.environment.pyproject).read_text(encoding="utf-8"))
    if dockerfiles is None:
        dockerfiles = {}
        for family in card.families:
            if family.status == "draft":
                continue
            try:
                dockerfiles = {**dockerfiles, family.name: render_dockerfiles(family.name)}
            except (
                Exception
            ) as exc:  # a family that cannot be rendered has no environment to record
                problems.append(f"{family.name}: its Dockerfile cannot be rendered: {exc}")
    environment = family_environment(dockerfiles)
    problems += environment.pop("problems")
    static = {
        "uv_lock_sha256": sha256_bytes(lock_bytes),
        "requires_python": requires,
        "locked": dict(sorted(locked.items())),
        "pyproject_harbor_pin": pin,
        **environment,
        "isolation_overlay_sha256": _overlay_digest(),
    }
    return static, problems


def _overlay_digest() -> str | None:
    try:
        from cascadebench.generate._pure import _ISOLATED_COMPOSE
    except ImportError:
        return None
    return sha256_bytes(bytes(_ISOLATED_COMPOSE))


def build_fingerprint(
    root: Path,
    card: BenchmarkCard,
    *,
    live: Mapping[str, str | None] | None = None,
    dockerfiles: Mapping[str, Sequence[str]] | None = None,
    today: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """``(the fingerprint document, problems of the static facts)`` of the repository now."""
    static, problems = collect_static(root, card, dockerfiles=dockerfiles)
    facts = collect_live() if live is None else dict(live)
    document = {
        "schema": FINGERPRINT_SCHEMA,
        "recorded_on": today or datetime.now(UTC).strftime("%Y-%m-%d"),
        "static": static,
        "live": {key: facts.get(key) for key in LIVE_KEYS},
    }
    return document, problems


# ------------------------------------------------------------------------------------- the check


@dataclass
class FingerprintReport:
    """What a comparison of the record with the repository and the machine found.

    Attributes:
        static_problems: The record disagrees with the repository (or the repository has a problem
            the record cannot describe): gate B08 fails on any.
        live_drift: One entry per live fact that differs, ``{"key", "recorded", "live", "kind"}``
            with kind ``changed`` or ``unavailable`` (the tool did not answer): gate B08 warns.
        recorded_on: The date the record was written, when readable.
    """

    static_problems: list[str] = field(default_factory=list)
    live_drift: list[dict[str, Any]] = field(default_factory=list)
    recorded_on: str | None = None

    @property
    def ok(self) -> bool:
        return not self.static_problems

    def lines(self) -> list[str]:
        out = [f"static problem: {text}" for text in self.static_problems]
        for item in self.live_drift:
            what = "not available now" if item["kind"] == "unavailable" else "changed"
            out.append(
                f"drift: {item['key']} {what}: recorded {item['recorded']!r}, now {item['live']!r}"
            )
        return out


def _short(value: Any) -> str:
    text = json.dumps(value, sort_keys=True) if not isinstance(value, str) else value
    return text if len(text) <= 24 else text[:12] + "..."


def _compare_static(recorded: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    problems = []
    for key in sorted(set(recorded) | set(now)):
        if key not in recorded:
            problems.append(f"static.{key} is missing from the record: write the record again")
        elif key not in now:
            problems.append(f"static.{key} is in the record but no longer collected")
        elif recorded[key] != now[key]:
            problems.append(
                f"static.{key}: recorded {_short(recorded[key])}, the repository has "
                f"{_short(now[key])}: the record is stale, write it again after a reviewed change"
            )
    return problems


def check_fingerprint(
    recorded: Any,
    root: Path,
    card: BenchmarkCard,
    *,
    live: Mapping[str, str | None] | None = None,
    dockerfiles: Mapping[str, Sequence[str]] | None = None,
) -> FingerprintReport:
    """Compare a recorded fingerprint document with the repository and with the machine."""
    report = FingerprintReport()
    if (
        not isinstance(recorded, Mapping)
        or recorded.get("schema") != FINGERPRINT_SCHEMA
        or not isinstance(recorded.get("static"), Mapping)
        or not isinstance(recorded.get("live"), Mapping)
    ):
        report.static_problems.append(
            f"the record is not a {FINGERPRINT_SCHEMA} document (schema, static and live tables)"
        )
        return report
    if isinstance(recorded.get("recorded_on"), str):
        report.recorded_on = recorded["recorded_on"]
    static, problems = collect_static(root, card, dockerfiles=dockerfiles)
    report.static_problems += problems
    report.static_problems += _compare_static(recorded["static"], static)
    now = collect_live() if live is None else dict(live)
    before = recorded["live"]
    for key in LIVE_KEYS:
        had = before.get(key)
        has = now.get(key)
        if had is None or had == has:
            continue
        kind = "unavailable" if has is None else "changed"
        report.live_drift.append({"key": key, "recorded": had, "live": has, "kind": kind})
    return report


# ------------------------------------------------------------------------------------------ CLI


def _root(given: str | None) -> Path:
    if given:
        return Path(given).resolve()
    from cascadebench.config import find_repo_root

    return find_repo_root()


def _document(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"unreadable": str(exc)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m cascadebench.validation.fingerprint",
        description="Write or check the environment fingerprint (docs/VALIDATION.md, gate B08).",
        epilog="exit status: 0 the record agrees and nothing drifted, 1 a static problem (the "
        "record disagrees with uv.lock or the Dockerfiles), 2 drift only (the machine differs), "
        "64 usage error",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", metavar="PATH", help="write the fingerprint of now to PATH")
    action.add_argument("--check", metavar="PATH", help="compare the record at PATH with now")
    action.add_argument("--print", action="store_true", dest="show", help="print the fingerprint")
    parser.add_argument(
        "--root", help="repository root (default: found from the current directory)"
    )
    parser.add_argument(
        "--card", help=f"the benchmark card (default: {DEFAULT_CARD_PATH} below the root)"
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 64 if exc.code else 0
    root = _root(args.root)
    try:
        card = read_card(Path(args.card) if args.card else root / DEFAULT_CARD_PATH)
    except CardError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 64
    if args.write or args.show:
        document, problems = build_fingerprint(root, card)
        text = json.dumps(document, indent=2, sort_keys=True) + "\n"
        for problem in problems:
            print(f"warning: {problem}", file=sys.stderr)
        for key, value in document["live"].items():
            if value is None:
                print(
                    f"warning: live fact {key} is not available; recorded as null", file=sys.stderr
                )
        if args.show:
            print(text, end="")
        else:
            Path(args.write).write_text(text, encoding="utf-8")
            print(f"wrote {args.write}")
        return 1 if problems else 0
    report = check_fingerprint(_document(Path(args.check)), root, card)
    for line in report.lines():
        print(line)
    if report.static_problems:
        return 1
    if report.live_drift:
        return 2
    print("the record agrees with the repository and the machine has not drifted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
