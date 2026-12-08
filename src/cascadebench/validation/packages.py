"""Package installs in a Dockerfile, and whether each package is pinned to a version.

``T01c`` already requires every image of a task to be pinned by digest.  An image pinned by digest
still drifts when a ``RUN apt-get install tmux`` takes whatever version the archive offers that day,
so the environment gate (``B08``) also requires every package a Dockerfile installs to name its
version: ``tmux=3.3a-3`` for apt and apk (``name=version``), ``name==version`` for pip.

The reading is heuristic and fails closed: a package named through a variable, a requirements file,
a wildcard or only a release (``tmux/bookworm``) is *not* pinned, and an install command this module
does not know (``npm install``, ``cargo install``) is reported as unknown rather than ignored.  It
covers ``apt`` and ``apt-get``, ``apk add``, ``pip``, ``pip3``, ``python -m pip`` and
``uv pip install``.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from typing import Final

from cascadebench.validation.taskfiles import dockerfile_instructions

__all__ = ["PackageInstall", "Requirement", "installs_in", "pinned_apt_packages"]

#: Options of these commands that take a value in the next word (so it is not a package).
_APT_VALUE_OPTIONS: Final = frozenset({"-o", "-t", "-c", "--target-release"})
_PIP_VALUE_OPTIONS: Final = frozenset({
    "-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
    "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "--root",
    "--platform", "--python-version", "--implementation", "--abi", "--only-binary",
    "--no-binary", "--progress-bar", "--python",
})  # fmt: skip
#: Files that stand for a list of packages that this reader cannot see.
_PIP_FILE_OPTIONS: Final = frozenset({"-r", "--requirement", "-c", "--constraint"})
_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]*$")
_APT_VERSION: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+.~:_-]*$")
_PIP_PIN: Final = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?===?[A-Za-z0-9][A-Za-z0-9.+!_-]*$"
)
_SEPARATORS: Final = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


@dataclass(frozen=True)
class Requirement:
    """One package named by an install command."""

    name: str
    version: str | None
    problem: str | None = None

    @property
    def pinned(self) -> bool:
        return self.problem is None


@dataclass(frozen=True)
class PackageInstall:
    """One install command of a ``RUN`` instruction.

    Attributes:
        manager: ``apt``, ``apk``, ``pip`` or ``unknown`` (a package manager this reader cannot
            judge: never counted as pinned).
        line: Line of the ``RUN`` instruction in the Dockerfile.
        command: The command as written (words joined by a blank).
        packages: What it installs.
        problems: Reasons the command as a whole cannot be judged pinned (for example a
            requirements file).
    """

    manager: str
    line: int
    command: str
    packages: list[Requirement] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def unpinned(self) -> list[str]:
        """Every reason this command is not fully pinned."""
        reasons = [f"{p.name}: {p.problem}" for p in self.packages if p.problem]
        return reasons + list(self.problems)


def _words(command: str) -> list[str] | None:
    try:
        return shlex.split(command, comments=False, posix=True)
    except ValueError:
        return None


def _apt_packages(words: list[str]) -> PackageInstall | None:
    """The packages of ``apt-get install ...`` / ``apk add ...`` (``words`` start at the manager)."""
    manager = words[0]
    verb_index = None
    skip = False
    for index, word in enumerate(words[1:], start=1):
        if skip:
            skip = False
            continue
        if word in _APT_VALUE_OPTIONS:
            skip = True
        elif not word.startswith("-"):
            verb_index = index
            break
    if verb_index is None:
        return None
    verb = words[verb_index]
    kind = "apk" if manager == "apk" else "apt"
    if (kind == "apt" and verb != "install") or (kind == "apk" and verb != "add"):
        return None
    packages: list[Requirement] = []
    skip = False
    for word in words[verb_index + 1 :]:
        if skip:
            skip = False
            continue
        if word in _APT_VALUE_OPTIONS:
            skip = True
            continue
        if word.startswith("-"):
            continue
        packages.append(_apt_requirement(word, kind))
    return PackageInstall(kind, 0, " ".join(words), packages)


def _apt_requirement(word: str, kind: str) -> Requirement:
    if "$" in word or "`" in word or "*" in word or "?" in word:
        return Requirement(word, None, "named through a variable or a wildcard")
    name, equals, version = word.partition("=")
    if not equals:
        problem = "pinned to a release only" if "/" in name else "no version"
        return Requirement(name.split("/")[0], None, problem)
    if kind == "apk" and version.startswith("~"):
        return Requirement(name, None, "a fuzzy (~) version")
    if not _NAME.match(name) or not version or not _APT_VERSION.match(version):
        return Requirement(name, None, "unreadable version")
    return Requirement(name, version)


def _pip_packages(words: list[str]) -> PackageInstall | None:
    """The packages of ``pip install ...`` (``words`` start at the word after ``pip``)."""
    if not words or words[0] != "install":
        return None
    packages: list[Requirement] = []
    problems: list[str] = []
    skip = False
    for word in words[1:]:
        if skip:
            skip = False
            continue
        option = word.split("=", 1)[0]
        if word.startswith("-"):
            if option in _PIP_FILE_OPTIONS:
                problems.append(f"{option}: the packages of a file cannot be checked here")
            if option in _PIP_VALUE_OPTIONS and "=" not in word:
                skip = True
            continue
        if "$" in word or "`" in word:
            packages.append(Requirement(word, None, "named through a variable"))
        elif _PIP_PIN.match(word):
            name, _sep, version = re.split(r"(===?)", word, maxsplit=1)
            packages.append(Requirement(name.split("[")[0], version))
        else:
            packages.append(Requirement(word.split("[")[0], None, "no exact version (==)"))
    if not packages and not problems:
        problems.append("installs nothing this reader can see")
    return PackageInstall("pip", 0, " ".join(words), packages, problems)


def _find_install(words: list[str]) -> PackageInstall | None:
    """The install a simple command is, or None when it installs nothing."""
    head = words[0].rsplit("/", 1)[-1]
    if head in {"apt", "apt-get", "aptitude"}:
        found = _apt_packages([head, *words[1:]])
        return found
    if head == "apk":
        return _apt_packages(["apk", *words[1:]])
    if re.fullmatch(r"pip[0-9.]*", head):
        return _pip_packages(words[1:])
    if re.fullmatch(r"python[0-9.]*", head) and words[1:3] == ["-m", "pip"]:
        return _pip_packages(words[3:])
    if head == "uv" and words[1:3] == ["pip", "install"]:
        return _pip_packages(words[2:])
    if head in {"npm", "yarn", "pnpm", "bun", "gem", "cargo", "go", "conda", "mamba"} and any(
        verb in words[1:3] for verb in ("install", "add", "i", "get")
    ):
        return PackageInstall("unknown", 0, " ".join(words), [], [f"{head}: not judged here"])
    return None


def installs_in(dockerfile: str) -> list[PackageInstall]:
    """Every package install command in the ``RUN`` instructions of a Dockerfile."""
    found: list[PackageInstall] = []
    for item in dockerfile_instructions(dockerfile):
        if item.keyword != "RUN":
            continue
        for command in _SEPARATORS.split(item.args):
            words = _words(command)
            if not words:
                continue
            install = _find_install(words)
            if install is not None:
                found.append(
                    PackageInstall(
                        install.manager, item.line, install.command, install.packages,
                        install.problems,
                    )
                )  # fmt: skip
    return found


def pinned_apt_packages(dockerfile: str) -> dict[str, str]:
    """``{package: version}`` of every apt or apk package a Dockerfile installs with a pin."""
    out: dict[str, str] = {}
    for install in installs_in(dockerfile):
        if install.manager in {"apt", "apk"}:
            out.update({p.name: p.version for p in install.packages if p.version})
    return out
