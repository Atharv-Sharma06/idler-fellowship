"""Helpers for the review tests of the fertilizer environment (not a test module).

Everything here works on generated instances held in memory: an instance is rendered with the
framework, its workspace (the nine files the agent sees) and its trusted reference are taken from
the rendered files, and candidates are plain ``{filename: bytes}`` dictionaries written into a
temporary directory before they are scored with the real scorer.
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

from cascadebench.generate import GenerationConfig, MasterSeed, get_family
from cascadebench.generate.families import fertilizer_analysis as analysis
from cascadebench.generate.families import fertilizer_verifier as verifier
from cascadebench.generate.instance import render_instance

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED = 20261209
ARTIFACTS = verifier.ARTIFACTS
DOWNSTREAM = verifier.DOWNSTREAM
WS_PREFIX = "environment/workspace/"


@cache
def _family() -> Any:
    return get_family("fertilizer-measurements")


@cache
def _rendered(index: int, seed: int) -> Any:
    return render_instance(
        _family(), MasterSeed("rev3", seed, public=True), index, GenerationConfig()
    )


class Instance:
    """One generated instance: its workspace, reference, oracle answer and scoring."""

    def __init__(self, index: int, seed: int = SEED) -> None:
        self.index = index
        self.seed = seed
        rendered = _rendered(index, seed)
        self.rendered = rendered
        self.files = {name: spec.content for name, spec in rendered.files.items()}
        self.controls = {name: spec.content for name, spec in rendered.controls.items()}
        self.reference: dict[str, Any] = json.loads(self.files["tests/reference.json"])
        self.workspace: dict[str, bytes] = {
            name[len(WS_PREFIX) :]: content
            for name, content in self.files.items()
            if name.startswith(WS_PREFIX)
        }
        self.is_correction = index % 2 == 0

    # -- candidates -----------------------------------------------------------------------

    def oracle(self) -> dict[str, bytes]:
        """The oracle's answer, produced by the same rebuild entry point the real oracle uses."""
        rows = list(csv.DictReader(io.StringIO(self.workspace["data.csv"].decode(), newline="")))
        invalid = set(self.reference["invalid_ids"])
        for row in rows:
            if row["record_id"] in invalid:
                row["valid"] = "false"
        out = io.StringIO(newline="")
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        metadata = json.loads(self.workspace["metadata.json"].decode())
        derived = analysis.derive_artifacts(rows, metadata, self.reference["review_id"])
        answer = dict(self.workspace)
        answer["data.csv"] = out.getvalue().encode()
        answer.update({name: text.encode() for name, text in derived.items()})
        return answer

    def correct(self) -> dict[str, bytes]:
        """The reward-1 workspace for this instance (oracle for a correction, as-is for a control)."""
        return self.oracle() if self.is_correction else dict(self.workspace)

    # -- scoring --------------------------------------------------------------------------

    def score(self, candidate: dict[str, bytes], directory: Path) -> dict[str, Any]:
        """Write ``candidate`` into ``directory`` (emptied first) and score it."""
        write_workspace(directory, candidate)
        return verifier.score(directory, self.reference)


def write_workspace(directory: Path, candidate: dict[str, bytes]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for child in directory.iterdir():
        if child.is_dir() and not child.is_symlink():
            for sub in child.rglob("*"):
                if sub.is_file() or sub.is_symlink():
                    sub.unlink()
            for sub in sorted(child.rglob("*"), reverse=True):
                sub.rmdir()
            child.rmdir()
        else:
            child.unlink()
    for name, content in candidate.items():
        (directory / name).write_bytes(content)


def run_script(
    script: bytes, workspace: Path, name: str = "solve.sh"
) -> subprocess.CompletedProcess:
    """Run a generated solve.sh or negative control against ``workspace`` (a real directory)."""
    path = workspace.parent / name
    path.write_bytes(script)
    path.chmod(0o755)
    env = {**os.environ, "CASCADEBENCH_WORKSPACE": str(workspace)}
    return subprocess.run(
        ["bash", str(path)], env=env, capture_output=True, text=True, timeout=120, check=False
    )


def read_workspace(directory: Path) -> dict[str, bytes]:
    return {
        name: (directory / name).read_bytes() for name in ARTIFACTS if (directory / name).exists()
    }


def text(candidate: dict[str, bytes], name: str) -> str:
    return candidate[name].decode()


def with_file(candidate: dict[str, bytes], name: str, content: bytes | str) -> dict[str, bytes]:
    changed = dict(candidate)
    changed[name] = content.encode() if isinstance(content, str) else content
    return changed
