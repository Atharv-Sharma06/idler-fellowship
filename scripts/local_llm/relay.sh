#!/usr/bin/env bash
# Start, stop or check the loopback relay to the Windows-side Ollama server.
#
#   scripts/local_llm/relay.sh start     # publishes 127.0.0.1:11435 in WSL
#   scripts/local_llm/relay.sh status
#   scripts/local_llm/relay.sh stop
#
# Why: Harbor runs Terminus-2 in WSL and must reach a model server that only
# listens on the Windows loopback (docs/LOCAL_MODELS.md, docs/ISOLATION.md).
# No Windows, WSL or Docker setting is changed. The container uses an image
# that is already on disk (the base image of the benchmark tasks); --pull=never
# makes the start fail instead of downloading anything.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
name="${CB_RELAY_NAME:-cb-local-llm-relay}"
image="${CB_RELAY_IMAGE:-ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391}"
port="${CB_RELAY_PORT:-11435}"
target_port="${CB_RELAY_TARGET_PORT:-11434}"

case "${1:-}" in
  start)
    if docker ps --format '{{.Names}}' | grep -qx "${name}"; then
      echo "relay already running: ${name}"
    else
      docker image inspect "${image}" >/dev/null 2>&1 || { echo "relay image not on disk: ${image}" >&2; exit 1; }
      docker run -d --rm --pull=never --name "${name}" \
        -p "127.0.0.1:${port}:${port}" \
        -e "LISTEN_PORT=${port}" -e "TARGET_HOST=host.docker.internal" -e "TARGET_PORT=${target_port}" \
        -v "${root}/scripts/local_llm/relay.pl:/relay.pl:ro" \
        "${image}" perl /relay.pl >/dev/null
      echo "relay started: ${name} on 127.0.0.1:${port}"
    fi
    for _ in $(seq 1 20); do
      if curl -fsS -m 3 "http://127.0.0.1:${port}/api/version" 2>/dev/null; then echo; exit 0; fi
      sleep 0.5
    done
    echo "relay is up but the model server did not answer on 127.0.0.1:${port}" >&2
    exit 1
    ;;
  status)
    docker ps --filter "name=^${name}$" --format '{{.Names}}  {{.Status}}  {{.Ports}}'
    curl -fsS -m 3 "http://127.0.0.1:${port}/api/version" && echo || echo "no answer on 127.0.0.1:${port}"
    ;;
  stop)
    docker stop "${name}" >/dev/null 2>&1 && echo "relay stopped: ${name}" || echo "relay was not running"
    ;;
  *)
    echo "usage: $0 start|status|stop" >&2
    exit 2
    ;;
esac
