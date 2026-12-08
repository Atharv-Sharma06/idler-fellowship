# Network isolation and model access

The Harbor process runs Terminus-2 on the WSL host. Terminus-2 sends inference
requests from that process and operates the task shell through Docker exec.
The task container needs a shell and tmux. It needs no model credential or
network route. The separate verifier receives only the files declared in the
task's `artifacts` and the hidden verifier bundle uploaded by Harbor.

## Docker on this workstation

Harbor's native restrictive Docker policies depend on a Linux kernel feature
that the workstation's WSL2 kernel lacks. Leave the Harbor environment's
`network_mode` at its `public` provider setting. Docker Compose removes network
interfaces from the containers using this task overlay. Since framework version 1.1.0
(2026-12-08) the same overlay also bounds a runaway process; it is one constant of the
generation framework (`_ISOLATED_COMPOSE`), written byte for byte into every task and the only
Compose text a family may ship.

```yaml
# environment/docker-compose.yaml
services:
  main:
    network_mode: none
    pids_limit: 1024
    ulimits:
      nofile:
        soft: 65536
        hard: 65536
      fsize:
        soft: 268435456
        hard: 268435456
    memswap_limit: 1g
```

The limits, measured on Docker Desktop 29.9.2 with WSL2 and cgroup v2 (the evidence is
`docs/reviews/fertilizer_environment_review.md` section 11.3 and `tests/generate/test_fertilizer_docker_limits.py`):
at most 1024 processes (a fork loop stops at 1,023 children), 65,536 open files, no file above
256 MiB (a 1 GiB sparse file and a dense 300 MiB write stop with exit 153), and no swap
(`memswap_limit` equals the task's `memory_mb`, which the framework therefore requires to be
1024 for a task that uses the overlay). A legitimate oracle run is unaffected. **What it does not
bound: disk.** Many files of up to 256 MiB can still fill the disk until the agent timeout,
because this engine does not enforce `storage_opt` and the container's root file system must stay
writable. The runner bounds the damage instead (`docs/RUNNER.md` 5.6, `docs/DECISIONS.md` R-1):
before every batch it reads the free space of the run directory's file system and of the Windows
drive at `/mnt/c` (the WSL virtual disks, Docker Desktop's included, grow there) and starts nothing
below `[limits] min_free_disk_gib` (default 20 GiB, a proposal); while a batch runs a watch reads
both every 5 s and, below the floor, stops the run the way `cb stop` does (in-flight trials
cancelled, finished results kept, `cb resume` later; `cb run` exits 5). This is a floor, not a
quota: a single trial can still write until the next reading, the space already written is not
given back (a virtual disk does not shrink by itself), and a Docker disk image on another Windows
drive is not watched. `cb doctor` still checks free space before a session
(`--min-free-repo-gib`, `--min-free-tmp-gib`).

Harbor applies this overlay to both phases when the separate verifier reuses
the task environment. A verifier with its own Dockerfile needs its own network
overlay and independent validation. Install tmux at image build time. Set
`record_terminal_session=false` for Terminus-2 to avoid requiring asciinema at
runtime. Harbor still saves the agent trajectory and terminal interaction log.
Package downloads at image build time have a different network boundary from
agent and verifier execution. See [Harbor's Docker task notes](harbor/tasks.md#45-network-and-internet-access).

## Repeatable boundary check

Run the probe from the repository in WSL. Supply a generated task with the
Compose overlay, a non-root agent, and a separate verifier that reuses its
environment.

```bash
source scripts/env.sh
.venv/bin/python -m cascadebench.isolation <task-directory>
```

The probe copies the task's Docker build context and overlay to an evidence
directory under `.scratch/isolation`. It creates its own instruction and
verification fixture there. A temporary mock Anthropic endpoint listens only
on the WSL loopback interface and accepts two requests authenticated by a
random dummy key. The host process selects the key by name. The task does
not receive it in its environment.

The mock's first response directs Terminus-2 to run a fixed boundary check.
The agent process must run as non-root, have only the loopback interface and
no IPv4 routes, and be unable to reach the host endpoint. It must lack the
hidden fixture, verifier entry point, oracle entry point, Docker socket,
and the checked model-key variables. Its marker crosses the phase boundary
as a declared artifact. The separate verifier checks its own interface and
routes, Docker socket and environment, presence of its private fixture, and
the agent's marker.

The command passes only when there is one exception-free trial, two successful
authenticated mock requests, a verifier reward of 1, and the dummy key is
absent from retained job evidence. The output records the evidence path. The
probe sends no requests to a model provider. It uses a mock transport and gives
no evidence about a model's scientific performance.

### Workstation evidence

On 2026-12-07, the probe ran with Harbor 0.28.0, a pinned Ubuntu 24.04 image
and tmux installed at build time. Both Docker phases passed the boundary
checks. The host stub authenticated two requests. The agent created its
marker under the network and file-visibility constraints, and the verifier
reported reward 1. A negative control put a dummy verifier entry point in
the task image. The agent withheld the marker and the probe failed, with
no reward recorded. Use the command above to record evidence for each
benchmark image before a model experiment.

The probe verifies the task image and its specified local Docker overlay.
Its temporary task uses a known instruction and test fixture. It does not
certify independent containers, unreviewed job overrides, a different
Docker engine, or a deployment with mounted host directories. In particular,
build contexts should contain only files the agent may see. No provider
endpoint, remote registry, or real credential is needed during the check
once the Docker image dependencies are cached.

## Model experiments

For the zero-cost pilot, bind the Ollama relay to WSL loopback and point
Terminus-2 at that endpoint on the host. Use the installed model and a dummy
authentication variable selected with `--api-key-name`. The task remains on
the same Docker Compose network policy. See [the local model setup](LOCAL_MODELS.md#local-inference-smoke-check-and-harbor-dry-run).

For a paid run, keep the experiment key in the host-side credential path
and keep it out of command arguments, container environment, Docker build
contexts, and artifacts. The launcher already checks task configurations
for host variable interpolation. The mock probe exercises the same
Terminus-2 provider transport and tests that the selected credential is
absent from the container and retained logs.

Terminus-2 has no `max_budget_usd` option. The existing runner option with
that name applies to Claude Code, which runs in the task container and
cannot reach a provider over the isolated path. Paid Terminus-2 runs require
a separate enforceable spending bound. A host gateway can reserve each
request's worst-case cost atomically against the aggregate allowance before
forwarding it. The bound must cover pricing, input and output limits,
concurrent requests and retries, including requests whose billing remains
uncertain. A gateway missing that verified bound leaves the paid pilot
blocked under the hard spending ceiling.
