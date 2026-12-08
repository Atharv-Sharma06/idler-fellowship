"""Exercise a task image's Docker boundary with a loopback-only model stub."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import tempfile
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml

from cascadebench.generate._pure import _ISOLATED_COMPOSE
from cascadebench.harbor.env import build_child_env
from cascadebench.harbor.launcher import resolve_harbor_bin

PROBE_KEY = "CB_ISOLATION_PROBE_KEY"
PROBE_MODEL = "cb-isolation-probe"
MARKER = "/tmp/cb-isolation-probe.txt"
NEITHER_PHASE = """
test "$(ls -A /sys/class/net)" = lo
test "$(awk 'END {print NR}' /proc/net/route)" = 1
test ! -S /var/run/docker.sock
for name in CB_ISOLATION_PROBE_KEY CASCADEBENCH_ANTHROPIC_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY; do
  if printenv "$name" >/dev/null; then
    printf 'Unexpected API key variable in task: %s\n' "$name" >&2
    exit 1
  fi
done
"""
AGENT_CHECKS = """
test "$(id -u)" -ne 0
test ! -e /tests/test.sh
test ! -e /tests/cb-private-probe.txt
test ! -e /solution/solve.sh
"""


def prepare_probe(source_task: Path, run_dir: Path) -> Path:
    """Copy the environment into a canary task with independent boundary checks."""
    environment = source_task / "environment"
    compose = environment / "docker-compose.yaml"
    overlay = yaml.safe_load(compose.read_text(encoding="utf-8"))
    if overlay != yaml.safe_load(_ISOLATED_COMPOSE):
        raise ValueError(
            "probe requires the framework's exact, single-service isolation overlay "
            "(network_mode: none and the process, file and swap limits)"
        )

    task_config = tomllib.loads((source_task / "task.toml").read_text(encoding="utf-8"))
    agent = task_config.get("agent", {})
    verifier = task_config.get("verifier", {})
    runtime = task_config.get("environment", {})
    if (
        runtime.get("network_mode") not in {None, "public"}
        or runtime.get("allow_internet") is False
        or any(phase.get("network_mode") is not None for phase in (agent, verifier))
    ):
        raise ValueError("probe requires Compose isolation with no Harbor-native network overrides")
    agent_user = agent.get("user")
    if not isinstance(agent_user, str) or agent_user in {"", "0", "root"}:
        raise ValueError("probe requires an explicit non-root Harbor agent user")
    if verifier.get("environment_mode") != "separate":
        raise ValueError("probe requires a separate Harbor verifier")
    if (source_task / "tests" / "Dockerfile").exists():
        raise ValueError("probe requires the verifier to reuse the task environment")
    if environment.is_symlink() or any(path.is_symlink() for path in environment.rglob("*")):
        raise ValueError("probe does not copy symlinks from the task environment")

    task = run_dir / "network-boundary"
    shutil.copytree(environment, task / "environment")
    (task / "tests").mkdir()
    (task / "solution").mkdir()
    (task / "task.toml").write_text(
        f"""schema_version = "1.4"
artifacts = ["{MARKER}"]

[task]
name = "cascadebench/network-boundary"

[agent]
user = {json.dumps(agent_user)}
timeout_sec = 60.0
setup_timeout_sec = 30.0

[verifier]
environment_mode = "separate"
timeout_sec = 60.0

[environment]
network_mode = "public"
cpus = 1
memory_mb = 1024
build_timeout_sec = 180.0
""",
        encoding="utf-8",
    )
    (task / "instruction.md").write_text("Check the network boundary.\n", encoding="utf-8")
    (task / "solution" / "solve.sh").write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    (task / "tests" / "cb-private-probe.txt").write_text(
        "verifier-only fixture\n", encoding="utf-8"
    )
    (task / "tests" / "test.sh").write_text(
        f"""#!/bin/bash
set -eu
{NEITHER_PHASE}
test -f /tests/cb-private-probe.txt
test ! -L {MARKER}
test -f {MARKER}
test "$(cat {MARKER})" = agent-isolated
echo 1 > /logs/verifier/reward.txt
""",
        encoding="utf-8",
    )
    return task


def handler_for(
    dummy_key: str, agent_command: str, requests: list[int]
) -> type[BaseHTTPRequestHandler]:
    """Return only a pair of fixed Anthropic-compatible responses."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if (
                self.path != "/v1/messages"
                or self.headers.get("x-api-key") != dummy_key
                or len(requests) >= 2
            ):
                self.send_error(400, "Unexpected probe request")
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                self.send_error(400, "Unexpected probe body size")
                return
            payload = json.loads(self.rfile.read(length))
            if payload.get("model") != PROBE_MODEL:
                self.send_error(400, "Unexpected probe model")
                return
            turn = len(requests) + 1
            requests.append(turn)
            content = json.dumps(
                {
                    "analysis": "Run the fixed isolation probe.",
                    "plan": "Check network and private paths.",
                    "commands": [{"keystrokes": agent_command + "\n", "duration": 2.0}]
                    if turn == 1
                    else [],
                    "task_complete": True,
                }
            )
            response = json.dumps(
                {
                    "id": f"msg_cbprobe_{turn}",
                    "type": "message",
                    "role": "assistant",
                    "model": PROBE_MODEL,
                    "content": [{"type": "text", "text": content}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, format: str, *args: object) -> None:
            # The test requires only counters. Persist neither prompt nor headers.
            return

    return Handler


def verify_probe(job_dir: Path, requests: list[int]) -> None:
    trials = sorted(job_dir.glob("*/result.json"))
    if len(trials) != 1 or requests != [1, 2]:
        raise RuntimeError("expected one trial and two authenticated mock provider requests")
    result = json.loads(trials[0].read_text(encoding="utf-8"))
    if result.get("exception_info") is not None:
        raise RuntimeError("the isolation trial recorded an exception")
    if (result.get("verifier_result") or {}).get("rewards") != {"reward": 1.0}:
        raise RuntimeError("the separate verifier did not confirm both phase checks")


def run_probe(source_task: Path, run_dir: Path) -> None:
    task = prepare_probe(source_task, run_dir)
    dummy_key = uuid4().hex  # Auth routing canary, unrelated to provider credentials.
    requests: list[int] = []
    with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        port = server.server_address[1]
        script = (
            NEITHER_PHASE
            + AGENT_CHECKS
            + f"""
if timeout 2 bash -c 'exec 9<>/dev/tcp/127.0.0.1/{port}' >/dev/null 2>&1; then
  exit 1
fi
printf 'agent-isolated\n' > {MARKER}
"""
        )
        server.RequestHandlerClass = handler_for(
            dummy_key, "bash -ec " + shlex.quote(script), requests
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        child_env = build_child_env(tmp_dir=run_dir)
        child_env[PROBE_KEY] = dummy_key
        jobs_dir = run_dir / "jobs"
        command = [
            resolve_harbor_bin(),
            "run",
            "-p",
            str(task),
            "-a",
            "terminus-2",
            "-m",
            f"anthropic/{PROBE_MODEL}",
            "--base-url",
            f"http://127.0.0.1:{port}",
            "--api-key-name",
            PROBE_KEY,
            "--ak",
            "record_terminal_session=false",
            "--ak",
            "max_turns=2",
            "--ak",
            "enable_summarize=false",
            "--ak",
            'model_info={"max_input_tokens":4096,"max_output_tokens":256,'
            '"input_cost_per_token":0,"output_cost_per_token":0}',
            "-n",
            "1",
            "-k",
            "1",
            "-o",
            str(jobs_dir),
            "--job-name",
            "boundary",
            "-y",
            "--quiet",
        ]
        try:
            with (run_dir / "harbor.log").open("w", encoding="utf-8") as log:
                subprocess.run(
                    command,
                    cwd=run_dir,
                    env=child_env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
            verify_probe(jobs_dir / "boundary", requests)
            logs = (run_dir / "harbor.log", *jobs_dir.rglob("*"))
            if any(
                dummy_key.encode() in path.read_bytes()
                for path in logs
                if path.is_file() and not path.is_symlink()
            ):
                raise RuntimeError("the dummy model credential appears in saved job evidence")
        finally:
            server.shutdown()
            thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", type=Path, help="Harbor task whose environment to probe")
    parser.add_argument("--out", type=Path, default=Path(".scratch/isolation"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="boundary-", dir=args.out.resolve()))
    print(f"Isolation probe evidence directory {run_dir}", flush=True)
    run_probe(args.task.resolve(strict=True), run_dir)
    print("Passed host-only model authentication and both Docker network boundary checks.")


if __name__ == "__main__":
    main()
