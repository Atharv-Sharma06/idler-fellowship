"""Support for the adversarial review of the sandbox kit (docs/reviews/sandbox_review.md).

A verifier container is started the way Harbor starts one (the pinned image, ``sleep infinity`` as PID 1,
``--network none``, 1 GiB), files are put in with ``docker cp`` and the world is built the way a REAL
Harbor 0.28.0 trial left it (see the review): ``/tests`` 0755 1000:1000, ``/logs/verifier`` and
``/logs/artifacts`` 0777, ``/app/workspace`` 0777 holding files of uid 1000, the scorer's working
directory is the workspace.  Everything here is independent of the author's harness.

``SBXREV_KIT_DIR`` points the tests at a snapshot of the ORIGINAL kit, to show that a test fails
before the fix; by default the kit in the working tree is used.  Containers are named ``sbxrev-*``
and always removed.  At most one container is started at a time by these tests.
"""

from __future__ import annotations

import io
import json
import os
import secrets
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

import pytest

IMAGE = (
    "python:3.13-slim-bookworm@sha256:"
    "f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
ROOT = Path(__file__).resolve().parents[2]
FAMILIES = (
    Path(os.environ["SBXREV_KIT_DIR"])
    if os.environ.get("SBXREV_KIT_DIR")
    else ROOT / "src" / "cascadebench" / "generate" / "families"
)
KIT_FILES = ("pipeline_sandbox.py", "pipeline_sandbox_behaviour.py", "pipeline_sandbox_toy.py")

RUNNER = r"""
import json, sys, time
sys.path.insert(0, "/tests")
import pipeline_sandbox as sbx
spec = json.loads(sys.argv[1])
if spec.get("harden", True):
    sbx.harden_verifier_paths(*spec.get("harden_args", []))
options = dict(spec.get("options", {}))
out = {"runs": []}
t0 = time.monotonic()
try:
    box = sbx.Sandbox(**options)
    for _ in range(spec.get("repeat", 1)):
        inputs = {k: v.encode("latin-1") for k, v in spec.get("inputs", {}).items()}
        kw = dict(spec.get("limits", {}))
        if spec.get("script_root"):
            kw["script_root"] = spec["script_root"]
        res = box.run(spec["script"], spec.get("args", []), inputs, spec.get("outputs", []), **kw)
        rec = res.to_record()
        rec["outputs_b"] = {k: v.decode("latin-1")[:20000] for k, v in res.outputs.items()}
        out["runs"].append(rec)
except sbx.SandboxError as exc:
    out["sandbox_error"] = [type(exc).__name__, exc.code, exc.detail[:500]]
except BaseException as exc:
    out["crash"] = "%s: %s" % (type(exc).__name__, str(exc)[:500])
out["wall"] = round(time.monotonic() - t0, 3)
print("RESULT " + json.dumps(out))
"""


def docker_ok() -> bool:
    try:
        return (
            subprocess.run(
                ["docker", "info"], capture_output=True, timeout=60, check=False
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _run(*args: str, input: bytes | None = None, timeout: float = 300):
    return subprocess.run(
        list(args), input=input, capture_output=True, timeout=timeout, check=False
    )


class Verifier:
    """One Harbor-like verifier container (context manager)."""

    def __init__(self, tag: str, memory: str = "1g") -> None:
        self.name = f"sbxrev-t-{tag}-{secrets.token_hex(3)}"
        self.memory = memory

    def __enter__(self) -> Verifier:
        done = _run(
            "docker",
            "run",
            "-d",
            "--name",
            self.name,
            "--network",
            "none",
            "--memory",
            self.memory,
            "--memory-swap",
            self.memory,
            IMAGE,
            "sh",
            "-c",
            "sleep infinity",
        )
        if done.returncode:
            raise RuntimeError(done.stderr.decode()[-400:])
        return self

    def __exit__(self, *_: object) -> None:
        _run("docker", "rm", "-f", self.name)

    def exec(self, *cmd: str, timeout: float = 300, workdir: str | None = None):
        extra = ["--workdir", workdir] if workdir else []
        return _run("docker", "exec", *extra, self.name, *cmd, timeout=timeout)

    def sh(self, script: str, **kw):
        return self.exec("bash", "-c", script, **kw)

    def put(self, path: str, data: bytes | str, *, mode: int = 0o644) -> None:
        raw = data.encode() if isinstance(data, str) else data
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            info = tarfile.TarInfo(PurePosixPath(path).name)
            info.size, info.mode, info.uid, info.gid = len(raw), mode, 1000, 1000
            tar.addfile(info, io.BytesIO(raw))
        parent = str(PurePosixPath(path).parent)
        self.exec("mkdir", "-p", parent)
        done = _run("docker", "cp", "-", f"{self.name}:{parent}", input=buf.getvalue())
        assert done.returncode == 0, done.stderr.decode()[-300:]
        self.exec("chown", "1000:1000", path)

    def world(
        self, workspace: dict[str, str], *, files: dict[str, str] | None = None, seal: bool = True
    ) -> None:
        """/tests, /logs, /app/workspace as the real Harbor trial left them; optionally sealed as docs 4.3 says."""
        for name in KIT_FILES:
            self.put(f"/tests/{name}", (FAMILIES / name).read_bytes())
        self.put("/tests/runner.py", RUNNER)
        self.put("/tests/reference.json", json.dumps({"canary": "SBXREV-REFERENCE-CANARY-7f3a"}))
        for rel, text in (files or {}).items():
            self.put(f"/tests/{rel}", text)
        self.exec("chown", "1000:1000", "/tests")
        self.sh(
            "mkdir -p /logs/verifier /logs/artifacts /app/workspace && chmod 777 /logs/verifier /logs/artifacts /app/workspace"
        )
        for rel, text in workspace.items():
            self.put(f"/app/workspace/{rel}", text)
        if seal:
            self.seal()

    def seal(self, *, artifacts: bool = True) -> None:
        extra = (
            " && chmod 0755 /logs/artifacts && chown root:root /logs/artifacts" if artifacts else ""
        )
        done = self.sh(
            "chmod 0700 /tests && chmod -R go-rwx /tests && chmod 0755 /logs/verifier && chown root:root /logs/verifier"
            " && chown -R root:root /app/workspace && chmod -R go-w /app/workspace && chmod 0755 /app/workspace"
            + extra
        )
        assert done.returncode == 0, done.stderr.decode()

    def run(self, spec: dict, *, timeout: float = 300) -> dict:
        done = self.exec(
            "python3",
            "-I",
            "/tests/runner.py",
            json.dumps(spec),
            timeout=timeout,
            workdir="/app/workspace",
        )
        for line in done.stdout.decode(errors="replace").splitlines():
            if line.startswith("RESULT "):
                return json.loads(line[7:])
        return {
            "harness_failure": done.stderr.decode(errors="replace")[-600:]
            + done.stdout.decode(errors="replace")[-300:]
        }


needs_docker = pytest.mark.docker
