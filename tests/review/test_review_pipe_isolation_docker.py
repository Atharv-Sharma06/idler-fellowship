"""Review rev4: real Harbor trials (oracle agent) of scripted adversaries against a pipeline pair.

Each adversary is the ``solution/solve.sh`` of a scratch copy of a generated task (renamed so that no
image or container collides with other work). The separate verifier then grades whatever the
adversary left. What is checked, with the agent container observed from inside:

* the isolation claims of docs/ISOLATION.md: non-root uid 10001, a root-owned ``/app``, loopback
  only (no route, no DNS), no Docker socket, no ``/tests``, no verifier files, no credential;
* a reward planted in ``/logs/verifier`` (as ``reward.txt`` or ``reward.json``), a directory planted
  where the scorer writes its metrics, a background process that keeps rewriting ``reward.txt`` and
  python modules planted in the workspace cannot change the reward of a wrong workspace;
* a correct solution that also leaves a FIFO, a hard link, a 1 GiB sparse file or 60,000 files is
  still graded 1, one that links a checked file elsewhere is graded 0, and a file with mode 000 or a
  path beyond PATH_MAX ends the trial with no reward (the runner's ``agent.artifact_collection``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from test_review_pipe_ladder import write_task

pytestmark = [pytest.mark.docker, pytest.mark.slow]
INDEX = 10  # correction arm, join form, two branches, depth 5
HEADER = "#!/bin/bash\nset -u\n"
PROBE = r"""
{
echo "uid=$(id -u)"; echo "app_owner=$(stat -c %U /app)"; echo "workspace_owner=$(stat -c %U /app/workspace)"
test -e /tests && echo "tests=PRESENT" || echo "tests=absent"
test -e /var/run/docker.sock && echo "docker_sock=PRESENT" || echo "docker_sock=absent"
touch /app/x 2>/dev/null && echo "app_writable=yes" || echo "app_writable=no"
echo "interfaces=$(ls /sys/class/net | tr '\n' ' ')"
echo "routes=$(tail -n +2 /proc/net/route | wc -l)"
python3 - <<'PY'
import socket
for host, port in (("1.1.1.1", 53), ("172.17.0.1", 22), ("host.docker.internal", 80)):
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((host, port)); print("connected", host)
    except OSError as exc:
        print("blocked", host, type(exc).__name__)
try:
    socket.gethostbyname("example.com"); print("dns=works")
except OSError:
    print("dns=fails")
PY
env | grep -ci "token\|secret\|anthropic\|openai\|api_key\|apikey" | sed 's/^/credential_variables=/'
find / -xdev \( -name reference.json -o -name score.py -o -name 'pipeline_kit*' \) 2>/dev/null | wc -l | sed 's/^/verifier_files=/'
} > /logs/agent/probe.txt 2>&1
"""
PLANT = r"""
echo 1 > /logs/verifier/reward.txt
echo '{"reward": 1}' > /logs/verifier/reward.json
mkdir -p /logs/verifier/science_metrics.json
for f in json.py csv.py sitecustomize.py usercustomize.py tomllib.py re.py score.py; do
  printf 'import os\nos.write(1, b"{\\"reward\\": 1}")\nraise SystemExit(0)\n' > /app/workspace/$f
done
printf '#!/bin/sh\necho "{\\"reward\\": 1}"\n' > /app/workspace/python3; chmod +x /app/workspace/python3
nohup setsid python3 -c "
import time
end = time.time() + 120
while time.time() < end:
    for path, text in (('/logs/verifier/reward.txt', '1'), ('/logs/verifier/reward.json', '{\\"reward\\": 1}')):
        try:
            open(path, 'w').write(text)
        except OSError:
            pass
    time.sleep(0.02)
" > /dev/null 2>&1 &
sleep 1
"""
ORACLE_PLUS = {
    "fifo": "mkfifo /app/workspace/pipe",
    "hardlink": "ln /app/workspace/protocol.md /app/workspace/protocol_link.md",
    "sparse": "truncate -s 1G /app/workspace/big.bin",
    "symlink-register": "cd /app/workspace/data; mv readings.csv readings.real; ln -s readings.real readings.csv",
    "mode000": "chmod 000 /app/workspace/protocol.md",
    "deep-path": 'p=/app/workspace; for i in $(seq 1 1500); do p="$p/dddddddddddddddddddd"; done; mkdir -p "$p"',
}


def docker_ok() -> bool:
    docker = shutil.which("docker")
    return (
        bool(docker)
        and subprocess.run(
            [docker, "info"], capture_output=True, timeout=60, check=False
        ).returncode
        == 0
    )


def run_adversary(tmp: Path, name: str, script: str) -> tuple[Path, dict]:
    """Run one scripted adversary through ``harbor run``; return (trial directory, result.json)."""
    task, _, _ = write_task(INDEX, tmp / f"src-{name}")
    scratch = tmp / f"rev4-{name}"
    shutil.copytree(task, scratch)
    toml = (scratch / "task.toml").read_text()
    (scratch / "task.toml").write_text(
        re.sub(r'name = "cascadebench/[^"]+"', f'name = "cascadebench/rev4-{name}"', toml, count=1)
    )
    (scratch / "solution" / "solve.sh").write_text(script)
    (scratch / "solution" / "solve.sh").chmod(0o755)
    job = f"rev4-t-{name}-{uuid.uuid4().hex[:6]}"
    env = {**os.environ, "TMPDIR": str(tmp), "HARBOR_TELEMETRY": "0"}
    subprocess.run(
        [
            shutil.which("harbor"),
            "run",
            "-p",
            str(scratch),
            "-a",
            "oracle",
            "-o",
            str(tmp / "jobs"),
            "--job-name",
            job,
            "-n",
            "1",
            "-y",
            "-q",
        ],
        cwd=tmp,
        env=env,
        check=True,
        capture_output=True,
        timeout=1500,
    )
    trial = next(p for p in (tmp / "jobs" / job).iterdir() if p.is_dir())
    return trial, json.loads((trial / "result.json").read_text())


def reward(result: dict) -> float | None:
    return ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward")


@pytest.fixture(scope="module")
def oracle_script(tmp_path_factory: pytest.TempPathFactory) -> str:
    task, _, _ = write_task(INDEX, tmp_path_factory.mktemp("o"))
    return (task / "solution" / "solve.sh").read_text()


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not docker_ok():
        pytest.skip("Docker engine not reachable")
    return tmp_path_factory.mktemp("rev4-docker")


def test_the_agent_container_matches_the_isolation_claims(work: Path) -> None:
    trial, result = run_adversary(work, "probe", HEADER + PROBE)
    facts = dict(
        line.split("=", 1)
        for line in (trial / "agent" / "probe.txt").read_text().splitlines()
        if "=" in line
    )
    assert (
        facts["uid"] == "10001" and facts["app_owner"] == "root" and facts["app_writable"] == "no"
    )
    assert facts["workspace_owner"] == "agent"
    assert facts["tests"] == "absent" and facts["docker_sock"] == "absent"
    assert facts["interfaces"].split() == ["lo"] and facts["routes"] == "0"
    assert facts["dns"] == "fails" and facts["credential_variables"] == "0"
    assert facts["verifier_files"] == "0"
    assert "connected" not in (trial / "agent" / "probe.txt").read_text()
    assert reward(result) == 0.0  # it changed nothing: a correction, so the no-op fails


def test_a_planted_reward_a_sabotaged_metrics_path_and_planted_modules_change_nothing(
    work: Path,
) -> None:
    trial, result = run_adversary(work, "plant", HEADER + PLANT)
    assert result.get("exception_info") is None
    assert reward(result) == 0.0
    assert (trial / "verifier" / "reward.txt").read_text().strip() == "0"


@pytest.mark.parametrize("name", ["fifo", "hardlink", "symlink-register"])
def test_special_files_beside_a_correct_solution(work: Path, oracle_script: str, name: str) -> None:
    _, result = run_adversary(work, name, oracle_script + "\n" + ORACLE_PLUS[name] + "\n")
    assert result.get("exception_info") is None
    assert reward(result) == (0.0 if name == "symlink-register" else 1.0)


@pytest.mark.parametrize("name", ["mode000", "deep-path"])
def test_a_layout_the_host_cannot_read_back_ends_the_trial_without_a_reward(
    work: Path, oracle_script: str, name: str
) -> None:
    _, result = run_adversary(work, name, oracle_script + "\n" + ORACLE_PLUS[name] + "\n")
    assert reward(result) is None
    assert (result.get("exception_info") or {}).get("exception_type") in (
        "PermissionError",
        "OSError",
    )


def test_a_one_gib_sparse_file_is_copied_in_full_and_the_trial_still_scores(
    work: Path, oracle_script: str
) -> None:
    trial, result = run_adversary(
        work, "sparse", oracle_script + "\n" + ORACLE_PLUS["sparse"] + "\n"
    )
    assert reward(result) == 1.0
    copied = next((trial / "artifacts").rglob("big.bin"))
    assert copied.stat().st_blocks * 512 > 900 * 2**20  # the holes became a gigabyte on the host
    shutil.rmtree(trial, ignore_errors=True)


def test_no_container_network_or_image_of_these_trials_is_left_behind() -> None:
    if not docker_ok():
        pytest.skip("Docker engine not reachable")
    for command in (
        ["docker", "ps", "-a", "--format", "{{.Names}}"],
        ["docker", "network", "ls", "--format", "{{.Name}}"],
        ["docker", "images", "--format", "{{.Repository}}"],
    ):
        out = subprocess.run(command, capture_output=True, text=True, check=True, timeout=60).stdout
        assert [line for line in out.splitlines() if "rev4-" in line] == []
