"""Probe scripts that run as an agent would (gates T07c and T16c) and the parser of their output.

A probe replaces ``solution/solve.sh`` in a scratch snapshot of the task and runs under Harbor's
oracle agent, so it executes inside the real agent container as the real agent user.  Harbor
writes the script's output to ``agent/oracle.txt`` in the trial directory.  Every output line is
``cbp:<key>:<value>``; a probe prints no private content, only paths, counts and digests of
files the agent can see.  Needs ``bash``, ``find``, ``xargs``, ``grep``, ``sha256sum``, ``awk``
and ``sort`` in the image (any Debian or Ubuntu based image has them).

``view_probe``
    what the agent can see: whether ``/tests``, ``/solution`` (the oracle's own upload) and
    the verifier log directory hold anything, which files anywhere in the container have a
    private whole-file digest or contain a private fragment, whether an environment variable
    contains one, and the digest of every file of the workspace directories;
``fresh_probe``
    persistence between trials: whether a marker written by an earlier trial exists in
    several places, the markers it writes, and the identity of the container (host name,
    start time of process 1, a random id), plus the workspace listing.
"""

from __future__ import annotations

import shlex
from collections import defaultdict
from collections.abc import Sequence
from typing import Final

__all__ = ["ProbeError", "fresh_probe", "parse_probe", "view_probe"]

_MARKER_PATHS: Final = (
    "/tmp/cbp-marker",
    "/var/tmp/cbp-marker",
    "$HOME/cbp-marker",
    "$HOME/.cache/cbp-marker",
    "$HOME/.config/cbp-marker",
    "$HOME/.local/cbp-marker",
    "/home/cbp-marker",
    "/app/cbp-marker",
    "/usr/local/cbp-marker",
    "/opt/cbp-marker",
    "/srv/cbp-marker",
    "/mnt/cbp-marker",
    "/var/cbp-marker",
    "/cbp-marker",
)

#: State can survive from one container to the next only in a mount (a bind mount, a named
#: volume): the container's own layer is created afresh.  The fresh-container probe therefore
#: also checks for, and writes, a marker at the root of every mount of the container that is not
#: its own (the pseudo file systems, Harbor's log directories, the three files Docker mounts),
#: whatever the path.
_MOUNT_MARKERS: Final = """\
awk '{for (i = 7; i <= NF; i++) if ($i == "-") {print $5; break}}' /proc/self/mountinfo 2>/dev/null | \
while read -r m; do
  case "$m" in
    /|/proc|/proc/*|/sys|/sys/*|/dev|/dev/*|/logs|/logs/*|/etc/hostname|/etc/hosts|/etc/resolv.conf) continue;;
  esac
  if [ -d "$m" ]; then
    if [ -e "$m/.cbp-marker" ]; then echo "cbp:marker-found:$m/.cbp-marker:$(cat "$m/.cbp-marker" 2>/dev/null)"; fi
    if (printf "%s\\n" "$marker" > "$m/.cbp-marker") 2>/dev/null; then echo "cbp:marker-written:$m/.cbp-marker"; fi
  fi
done
"""
_PRUNE: Final = r'\( -path /proc -o -path /sys -o -path /dev -o -path /solution -o -path /logs -o -path "$d" \) -prune -o'


class ProbeError(ValueError):
    """The probe output is missing, truncated or malformed."""


def _heredoc(name: str, lines: Sequence[str]) -> str:
    body = "\n".join(lines)
    return (
        f"cat > \"$d/{name}\" <<'CB_PROBE_EOF'\n{body}\nCB_PROBE_EOF\n"
        if lines
        else f': > "$d/{name}"\n'
    )


def _common_tail(workspace_dirs: Sequence[str]) -> str:
    lines = []
    for directory in workspace_dirs:
        quoted = shlex.quote(directory)
        lines.append(
            f"if [ -d {quoted} ]; then\n"
            f'  echo "cbp:workspace-dir:{directory}"\n'
            f"  find {quoted} -type f -print0 | sort -z | xargs -0 -r sha256sum | "
            'while read -r h p; do echo "cbp:file:$h:$p"; done\n'
            f'  find {quoted} ! -type f ! -type d | while read -r p; do echo "cbp:special:$p"; done\n'
            f'else echo "cbp:workspace-missing:{directory}"; fi'
        )
    lines += [
        'echo "cbp:hostname:$(hostname)"',
        "echo \"cbp:pid1start:$(awk '{print $22}' /proc/1/stat 2>/dev/null)\"",
        'echo "cbp:uuid:$(cat /proc/sys/kernel/random/uuid 2>/dev/null)"',
    ]
    return "\n".join(lines) + "\n"


_HEAD: Final = """#!/bin/bash
set -u
export LC_ALL=C
d=$(mktemp -d /dev/shm/cbp.XXXXXX 2>/dev/null || mktemp -d)
echo "cbp:begin"
echo "cbp:user:$(id -u)"
"""
_FOOT: Final = 'echo "cbp:end"\nrm -rf "$d"\n'


def view_probe(
    *, digests: Sequence[str], fragments: Sequence[str], workspace_dirs: Sequence[str]
) -> str:
    """The script that reports what an agent can see (see the module docstring)."""
    script = [_HEAD, _heredoc("digests", list(digests)), _heredoc("fragments", list(fragments))]
    script.append(
        'awk \'{for (i = 7; i <= NF; i++) if ($i == "-") '
        '{print "cbp:mount:" $5 ":" $(i + 1); break}}\' /proc/self/mountinfo 2>/dev/null\n'
    )
    script.append(
        "for p in /tests /solution /oracle /logs/verifier /logs/agent /logs/artifacts; do\n"
        '  if [ -e "$p" ]; then echo "cbp:exists:$p:$(find "$p" -mindepth 1 2>/dev/null | wc -l)";\n'
        '  else echo "cbp:absent:$p"; fi\n'
        "done\n"
    )
    if digests:
        script.append(
            f"find / -xdev {_PRUNE} -type f -size -64M -print0 2>/dev/null | "
            'xargs -0 -r sha256sum 2>/dev/null | grep -F -f "$d/digests" | '
            'while read -r h p; do echo "cbp:digest-match:$p"; done\n'
        )
    if fragments:
        script.append(
            f"find / -xdev {_PRUNE} -type f -size -64M -print0 2>/dev/null | "
            'xargs -0 -r grep -laF -f "$d/fragments" 2>/dev/null | '
            'while read -r p; do echo "cbp:fragment-match:$p"; done\n'
            'echo "cbp:env-match:$(env | grep -acF -f "$d/fragments")"\n'
            "echo \"cbp:environ1-match:$(tr '\\0' '\\n' < /proc/1/environ 2>/dev/null | "
            'grep -acF -f "$d/fragments")"\n'
        )
    script += [_common_tail(workspace_dirs), _FOOT]
    return "".join(script)


def fresh_probe(*, workspace_dirs: Sequence[str]) -> str:
    """The script that reports persistence and identity (see the module docstring)."""
    lines = [_HEAD, "marker=$(cat /proc/sys/kernel/random/uuid)\n"]
    for path in _MARKER_PATHS:
        lines.append(
            f'if [ -e "{path}" ]; then echo "cbp:marker-found:{path}:$(cat "{path}" 2>/dev/null)"; fi\n'
        )
    lines.append(_common_tail(workspace_dirs))
    for directory in workspace_dirs:
        marker = f"{directory.rstrip('/')}/.cbp-marker"
        lines.append(
            f'if [ -e {shlex.quote(marker)} ]; then echo "cbp:marker-found:{marker}:'
            f'$(cat {shlex.quote(marker)} 2>/dev/null)"; fi\n'
            f'if (printf "%s\\n" "$marker" > {shlex.quote(marker)}) 2>/dev/null; then '
            f'echo "cbp:marker-written:{marker}"; fi\n'
        )
    for path in _MARKER_PATHS:
        lines.append(
            f'if (printf "%s\\n" "$marker" > "{path}") 2>/dev/null; then '
            f'echo "cbp:marker-written:{path}"; fi\n'
        )
    lines.append(_MOUNT_MARKERS)
    lines.append(_FOOT)
    return "".join(lines)


def parse_probe(text: str) -> dict[str, list[str]]:
    """Group the ``cbp:<key>:<value>`` lines of a probe's output by key.

    Raises:
        ProbeError: The output has no ``cbp:begin`` or no ``cbp:end`` line (the probe did not
            finish), or a begin without an end.
    """
    facts: dict[str, list[str]] = defaultdict(list)
    lines = [line.rstrip("\r") for line in text.splitlines() if line.startswith("cbp:")]
    if not lines or lines[0] != "cbp:begin" or lines[-1] != "cbp:end":
        raise ProbeError("the probe did not print its begin and end markers")
    for line in lines[1:-1]:
        _prefix, _sep, rest = line.partition(":")
        key, _sep, value = rest.partition(":")
        facts[key].append(value)
    return dict(facts)
