#!/usr/bin/env bash
# =============================================================================
# scripts/pilot_preflight.sh - the mechanical checks of docs/PILOT_RUNBOOK.md, phase 0
# =============================================================================
#
# Runs every precondition of the paid pilot that a machine can check and prints one line per check:
#
#   PASS    the check ran and the condition holds
#   FAIL    the check ran and the condition does not hold, or the evidence it needs is missing
#   MANUAL  a person must look (the script cannot know); it never counts as a pass of anything
#
# and exits 1 if there is any FAIL, 0 otherwise (MANUAL lines do not change the exit status: read
# them). It spends nothing and contacts no provider: the only commands it runs are the project's
# own read-only commands (cb doctor, cb gateway verify and estimate, cb budget verify, cb run
# --dry-run, git, the test suites that use fake providers) and, unless --skip-docker, the
# gateway's Docker test and the isolation probe (one Harbor trial at a time, nothing left behind).
#
# It NEVER prints a secret: it does not read the provider key (only `cb gateway verify` does, and
# that command does not show it), it prints only paths, names, hashes of non-secret files and
# numbers, and every excerpt of a command's output goes through a filter that blanks anything shaped
# like a key or a gateway token. It needs no key and no ledger: without them it reports the FAILs.
#
# Usage:  source scripts/env.sh && scripts/pilot_preflight.sh [options]
#
#   --stage design|canary|launch   how much of the list to run (default launch):
#                                    design  no money, no key: tests, estimate, dry run, freeze, rehearsal
#                                    canary  design + Console record, key file, ledger, gateway verify (canary)
#                                    launch  everything, with the pilot's gateway and the canary record
#   --experiment NAME              the pilot's experiment name (default pilot-1)
#   --spec PATH                    default configs/experiments/NAME.toml
#   --gateway-config PATH          default configs/gateway/NAME.toml
#   --canary-experiment NAME       default NAME-canary
#   --canary-gateway-config PATH   default configs/gateway/NAME-canary.toml
#   --ledger PATH                  default ledger/ledger.jsonl (the one real ledger)
#   --ceiling USD                  the approved aggregate ceiling (default 17: RESEARCH_SPECIFICATION.md 10)
#   --canary-ceiling USD           the canary gateway's ceiling (default 2)
#   --prereg PATH                  the preregistration, default configs/prereg/pilot-v1.toml (the strict
#                                  TOML that  cb analyze --prereg  reads)
#   --extra ROLE=PATH              (repeatable, with --make-freeze-message) one more document to freeze,
#                                  for example  --extra design=docs/PREREGISTRATION.md
#   --freeze-tag TAG               default prereg-NAME
#   --signoff PATH                 the owner's answers A..K, default docs/HUMAN_REVIEW_SIGNOFF.md
#   --rehearsal-dir DIR            run directory of the local dress rehearsal (no default)
#   --console-record PATH          default ledger/console-record.txt
#   --canary-record PATH           default ledger/canary-record.txt
#   --concurrency N                the trials-at-once you will launch with (default: the plan's)
#   --expected-head SEQ:HASH       a ledger head recorded earlier (cb budget verify --expected-head)
#   --job-prefix P                 prefix of the Docker test's Harbor jobs (default pilotpf-)
#   --tmpdir DIR                   scratch and logs (default .scratch/pilot); never /tmp
#   --skip-tests                   do not run the pytest suites (their lines become MANUAL)
#   --skip-docker                  do not run Docker checks (their lines become MANUAL)
#   --allow-fake-upstream          SIMULATION ONLY: accept a loopback upstream; the table is then not a go
#   --scan-key KEYFILE [PATH...]   a different mode: look for fragments of the key in the files under
#                                  PATH (default: the repository) and print only file names; add
#                                  --history to search every commit too. Exit 1 on any hit.
#   --image-recipes TASK...        a different mode: print the image recipe of each task directory (the
#                                  condition of the isolation probe, chk_isolation: the Dockerfile
#                                  without the per-file SHA-256 pins of an engine cell, and
#                                  docker-compose.yaml) and whether they are all the same. Exit 1 if not.
#   --make-freeze-message          a different mode: print the text of the annotated tag that freezes the
#                                  preregistration (docs/PILOT_RUNBOOK.md 0.11): the hashes of the files,
#                                  the tasks, the scorers, the family files (--family NAME or slug, default
#                                  cascade-c1d1, the pilot cell) and the spec. Use it with  git tag -a TAG -F FILE.
#   -h, --help
#
# Exit status: 0 no FAIL; 1 at least one FAIL; 2 a usage error.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2
# shellcheck disable=SC1091
command -v cb >/dev/null 2>&1 || { [ -f scripts/env.sh ] && source scripts/env.sh; }

STAGE=launch
EXP=pilot-1
SPEC=""
GWCFG=""
CEXP=""
CGWCFG=""
LEDGER="ledger/ledger.jsonl"
CEILING=17
CCEILING=2
PREREG="configs/prereg/pilot-v1.toml"
FTAG=""
SIGNOFF="docs/HUMAN_REVIEW_SIGNOFF.md"
REHEARSAL=""
CONSOLE_RECORD="ledger/console-record.txt"
CANARY_RECORD="ledger/canary-record.txt"
CONCURRENCY=""
EXPECTED_HEAD=""
JOB_PREFIX="pilotpf-"
TMPROOT=".scratch/pilot"
SKIP_TESTS=0
SKIP_DOCKER=0
FAKE_UPSTREAM=0
SCAN_MODE=0
SCAN_KEY=""
SCAN_HISTORY=0
MAKE_FREEZE=0
RECIPE_MODE=0
declare -a RECIPE_TASKS=()
declare -a SCAN_PATHS=()
declare -a FAMILIES=()
declare -a EXTRAS=()

usage() { sed -n '2,/^set -uo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --stage) STAGE="${2:-}"; shift 2 ;;
    --experiment) EXP="${2:-}"; shift 2 ;;
    --spec) SPEC="${2:-}"; shift 2 ;;
    --gateway-config) GWCFG="${2:-}"; shift 2 ;;
    --canary-experiment) CEXP="${2:-}"; shift 2 ;;
    --canary-gateway-config) CGWCFG="${2:-}"; shift 2 ;;
    --ledger) LEDGER="${2:-}"; shift 2 ;;
    --ceiling) CEILING="${2:-}"; shift 2 ;;
    --canary-ceiling) CCEILING="${2:-}"; shift 2 ;;
    --prereg) PREREG="${2:-}"; shift 2 ;;
    --freeze-tag) FTAG="${2:-}"; shift 2 ;;
    --signoff) SIGNOFF="${2:-}"; shift 2 ;;
    --rehearsal-dir) REHEARSAL="${2:-}"; shift 2 ;;
    --console-record) CONSOLE_RECORD="${2:-}"; shift 2 ;;
    --canary-record) CANARY_RECORD="${2:-}"; shift 2 ;;
    --concurrency) CONCURRENCY="${2:-}"; shift 2 ;;
    --expected-head) EXPECTED_HEAD="${2:-}"; shift 2 ;;
    --job-prefix) JOB_PREFIX="${2:-}"; shift 2 ;;
    --tmpdir) TMPROOT="${2:-}"; shift 2 ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    --skip-docker) SKIP_DOCKER=1; shift ;;
    --allow-fake-upstream) FAKE_UPSTREAM=1; shift ;;
    --history) SCAN_HISTORY=1; shift ;;
    --make-freeze-message) MAKE_FREEZE=1; shift ;;
    --family) FAMILIES+=("${2:-}"); shift 2 ;;
    --extra) EXTRAS+=("${2:-}"); shift 2 ;;
    --scan-key)
      SCAN_MODE=1; SCAN_KEY="${2:-}"; shift 2
      while [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; do SCAN_PATHS+=("$1"); shift; done ;;
    --image-recipes)
      RECIPE_MODE=1; shift
      while [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; do RECIPE_TASKS+=("$1"); shift; done ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

# ------------------------------------------------------------------------- the image recipe
# The isolation probe runs one Harbor trial of the first task; its verdict holds for every task whose
# image is built from the same recipe. A task's recipe is its Dockerfile and its docker-compose.yaml,
# with one thing left out: the per-file SHA-256 pins (one line per workspace file,
# `'<64 hex>  <path>' \`, checked at build time). Every instance has its own workspace and so its own
# pins, by design (a cascade-c1d1 pool and a fertilizer-pipeline pool alike); the base image, the
# installs, the user, the COPY, the ownership, the WORKDIR and the overlay are the image's isolation
# and must be the same. cascade-c1d1 and fertilizer-pipeline share one recipe; fertilizer-measurements
# has its own (its last RUN differs), so a pool that mixes it with another family has two.
image_recipe() {
  { sed -E "/^[[:space:]]*'[0-9a-f]{64}  [^']+' \\\\\$/d" "$1/environment/Dockerfile"
    cat "$1/environment/docker-compose.yaml"; } 2>/dev/null | sha256sum | cut -c1-16
}

if [ "$RECIPE_MODE" -eq 1 ]; then
  [ "${#RECIPE_TASKS[@]}" -gt 0 ] || { echo "--image-recipes needs at least one task directory" >&2; exit 2; }
  for t in "${RECIPE_TASKS[@]}"; do
    [ -f "$t/environment/Dockerfile" ] || { echo "no Dockerfile in $t" >&2; exit 2; }
    printf '%s  %s\n' "$(image_recipe "$t")" "$t"
  done
  distinct="$(for t in "${RECIPE_TASKS[@]}"; do image_recipe "$t"; done | sort -u | wc -l | tr -d ' ')"
  if [ "$distinct" -eq 1 ]; then echo "same=1 recipes=1 tasks=${#RECIPE_TASKS[@]}"; exit 0; fi
  echo "same=0 recipes=$distinct tasks=${#RECIPE_TASKS[@]}"; exit 1
fi

# ------------------------------------------------------------------------------ key scan mode
if [ "$SCAN_MODE" -eq 1 ]; then
  [ -n "$SCAN_KEY" ] && [ -f "$SCAN_KEY" ] || { echo "scan: no such key file: ${SCAN_KEY:-<none>}" >&2; exit 2; }
  mkdir -p "$TMPROOT" && chmod 700 "$TMPROOT"
  PATTERNS="$(mktemp "$TMPROOT/scan.XXXXXX")"
  trap 'rm -f "$PATTERNS"' EXIT
  chmod 600 "$PATTERNS"
  [ "${#SCAN_PATHS[@]}" -gt 0 ] || SCAN_PATHS=("$ROOT")
  # The fragments go to a 0600 file and to this Python process's memory: never to a command line.
  python -I - "$SCAN_KEY" "$PATTERNS" "${SCAN_PATHS[@]}" <<'PY'
import os
import sys

key_path, pattern_path, *roots = sys.argv[1:]
key = open(key_path, "rb").read().strip()
if len(key) < 8:
    print("scan: the key file does not hold a plausible key", file=sys.stderr)
    sys.exit(2)
fragments = {key}
for n in (8, 12, 20):
    if len(key) >= n:
        fragments.add(key[-n:])
if len(key) >= 40:
    mid = len(key) // 2
    fragments.add(key[mid - 8 : mid + 8])
fragments = {f for f in fragments if len(f) >= 8}
with open(pattern_path, "wb") as handle:
    handle.write(b"\n".join(sorted(fragments)) + b"\n")
longest = max(len(f) for f in fragments)
skip_dirs = {".git", ".venv", ".cache", "__pycache__", ".hypothesis", ".pytest_cache", ".ruff_cache", "node_modules"}
skip_files = {os.path.realpath(key_path)}
hits = 0
scanned = 0
for root in roots:
    root = os.path.expanduser(root)
    if os.path.isfile(root):
        walk = [(os.path.dirname(root), [], [os.path.basename(root)])]
    else:
        walk = os.walk(root, followlinks=False)
    for here, dirs, files in walk:
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        if os.path.realpath(here) == os.path.realpath(os.path.join(os.path.dirname(key_path))) and False:
            continue
        for name in files:
            path = os.path.join(here, name)
            if os.path.realpath(path) in skip_files or os.path.islink(path):
                continue
            try:
                if os.path.getsize(path) > 512 * 1024 * 1024:
                    continue
                tail = b""
                found = set()
                with open(path, "rb") as handle:
                    while True:
                        chunk = handle.read(8 * 1024 * 1024)
                        if not chunk:
                            break
                        window = tail + chunk
                        for fragment in fragments:
                            if fragment in window:
                                found.add(len(fragment))
                        tail = window[-(longest - 1) :]
                scanned += 1
                if found:
                    hits += 1
                    print(f"HIT {path} ({len(found)} fragment size(s))")
            except OSError:
                continue
print(f"scan: {scanned} file(s) scanned under {len(roots)} path(s), {hits} hit(s)")
sys.exit(1 if hits else 0)
PY
  rc=$?
  if [ "$SCAN_HISTORY" -eq 1 ] && [ -d .git ]; then
    # Every commit, every file: git reads the patterns from the 0600 file, so nothing is on a command line.
    hist="$(git grep -I -l -F -f "$PATTERNS" $(git rev-list --all) -- 2>/dev/null | sed 's/^\([0-9a-f]\{8\}\)[0-9a-f]*:/commit \1: /' | head -20)"
    if [ -n "$hist" ]; then
      echo "HIT in git history (file names only):"; echo "$hist"; rc=1
    else
      echo "scan: git history: no hit in $(git rev-list --all | wc -l | tr -d ' ') commit(s)"
    fi
  fi
  exit "$rc"
fi

# --------------------------------------------------------------------------------- set up
case "$STAGE" in design|canary|launch) ;; *) echo "--stage must be design, canary or launch" >&2; exit 2 ;; esac
[ -n "$SPEC" ] || SPEC="configs/experiments/$EXP.toml"
[ -n "$GWCFG" ] || GWCFG="configs/gateway/$EXP.toml"
[ -n "$CEXP" ] || CEXP="$EXP-canary"
[ -n "$CGWCFG" ] || CGWCFG="configs/gateway/$CEXP.toml"
[ -n "$FTAG" ] || FTAG="prereg-$EXP"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$TMPROOT/preflight/$STAMP" "$TMPROOT/tmp" || { echo "cannot create $TMPROOT" >&2; exit 2; }
LOGDIR="$TMPROOT/preflight/$STAMP"
export TMPDIR="$ROOT/$TMPROOT/tmp"
case "$TMPROOT" in /*) export TMPDIR="$TMPROOT/tmp" ;; esac

declare -a RS=() RI=() RD=()
redact() { sed -E 's/sk-ant-[A-Za-z0-9_-]{6,}/[redacted-key]/g; s/cbgw-[A-Za-z0-9_-]{10,}/[redacted-token]/g'; }
oneline() { tr '\n\r' '  ' | tr -s ' ' | redact | cut -c1-"${1:-260}"; }
add() { RS+=("$1"); RI+=("$2"); RD+=("$(printf '%s' "$3" | oneline 300)"); }
pass() { add PASS "$1" "$2"; }
fail() { add FAIL "$1" "$2"; }
manual() { add MANUAL "$1" "$2"; }
want() { case " $1 " in *" $STAGE "*) return 0 ;; esac; return 1; }
run() { local name=$1; shift; "$@" >"$LOGDIR/$name.log" 2>&1; RC=$?; }
last() { tail -n "${2:-2}" "$LOGDIR/$1.log" 2>/dev/null | oneline; }
abspath() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$ROOT/$1" ;; esac; }
have_py() { python -I -c 'import cascadebench' >/dev/null 2>&1; }

# TOML and ledger readers (Python, read-only, no secret is read)
py_info() { # kind path [extra]
  python -I - "$@" <<'PY'
import json, sys, tomllib
from pathlib import Path

kind, path = sys.argv[1], Path(sys.argv[2])
extra = sys.argv[3:]
out = {}
try:
    if kind == "spec":
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        routes = data.get("routes", {})
        base = path.resolve().parent
        def rel(p):
            return str((base / p).resolve()) if p else ""
        out = {
            "name": data.get("name", ""),
            "gateway_config": rel(routes.get("gateway_config")),
            "gateway_plan": rel(routes.get("gateway_plan")),
            "gateway_port": routes.get("gateway_port", 18435),
            "accepted_flags": ",".join(routes.get("accepted_estimate_flags", [])),
            "tasks": "|".join(rel(t) for t in data.get("tasks", [])),
            "n_tasks": len(data.get("tasks", [])),
            "attempts": data.get("attempts", ""),
            "gateway_conditions": ",".join(c["id"] for c in data.get("conditions", []) if c.get("route") == "gateway"),
            "gateway_max_tokens": ",".join(str(c.get("sampling", {}).get("max_tokens", "")) for c in data.get("conditions", []) if c.get("route") == "gateway"),
            "placeholders": sum(1 for line in path.read_text(encoding="utf-8").splitlines() if "<<FILL" in line),
        }
    elif kind == "plan":
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        out = {"concurrency": data.get("plan", {}).get("concurrency", ""), "name": data.get("plan", {}).get("name", "")}
    elif kind == "gateway":
        from cascadebench.gateway.config import (
            DEFAULT_ALLOWED_BETAS, DEFAULT_CONTENT_TYPES, DEFAULT_UNBILLED_STATUSES, load_config)
        c = load_config(path)
        nondefault = []
        if set(c.allowed_content_types) != set(DEFAULT_CONTENT_TYPES):
            nondefault.append("allowed_content_types")
        if set(c.unbilled_error_statuses) != set(DEFAULT_UNBILLED_STATUSES):
            nondefault.append("unbilled_error_statuses")
        if set(c.allowed_betas) != set(DEFAULT_ALLOWED_BETAS):
            nondefault.append("allowed_betas")
        out = {
            "nondefault": ",".join(nondefault),
            "experiment": c.experiment, "ledger": str(c.ledger), "ceiling": str(c.ceiling_usd),
            "per_request_cap": str(c.per_request_cap_usd),
            "per_session_cap": "" if c.per_session_cap_usd is None else str(c.per_session_cap_usd),
            "max_uncertain": "" if c.max_uncertain_spend_usd is None else str(c.max_uncertain_spend_usd),
            "upstream": c.upstream_base_url, "key_file": "" if c.api_key_file is None else str(c.api_key_file),
            "key_env": c.api_key_env or "", "halt_on_anomaly": str(c.halt_on_anomaly).lower(),
            "halt_on_account_error": str(c.halt_on_account_error).lower(),
            "allow_stale_prices": str(c.allow_stale_prices).lower(), "max_price_age_days": c.max_price_age_days,
            "models": ",".join(c.models), "max_concurrent": c.max_concurrent,
            "max_output_tokens": c.max_output_tokens, "port": c.port, "host": c.host,
            "count_tokens": c.count_tokens, "run_dir": str(c.run_dir),
            "pricing": str(c.pricing_path) if c.pricing_path else "configs/pricing.toml",
            "halt_note": "",
        }
    elif kind == "ledger":
        from decimal import Decimal
        from cascadebench.budget import Ledger
        exp = extra[0] if extra else ""
        view = Ledger(path).read()
        total = view.state.total
        out = {"entries": len(view.entries), "head": f"{view.state.head.seq}:{view.state.head.hash}",
               "granted": str(total.granted), "spent": str(total.spent), "reserved": str(total.reserved),
               "available": str(total.available), "anchored": str(view.anchored).lower()}
        if exp:
            b = view.state.experiment(exp)
            out.update({"auth": "" if b.authorized_limit is None else str(b.authorized_limit),
                        "exp_spent": str(b.spent), "exp_reserved": str(b.reserved),
                        "exp_headroom": "" if b.headroom is None else str(b.headroom)})
    elif kind == "prices":
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        models = extra[0].split(",") if extra and extra[0] else []
        not_live = []
        for name, entry in data.get("models", {}).items():
            if models and name not in models:
                continue
            for field, value in entry.items():
                if isinstance(value, dict) and value.get("verified_live") is False:
                    not_live.append(f"{name}.{field}")
        out = {"as_of": str(data.get("as_of", "")), "not_live": ",".join(not_live)}
    elif kind == "spec_hash":
        from cascadebench.runner import load_spec
        from cascadebench.runner.spec import spec_hash
        out = {"spec_hash": spec_hash(load_spec(path))}
except Exception as exc:  # report, never raise: the caller turns it into a FAIL line
    out = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
for key, value in out.items():
    print(f"{key}={value}")
PY
}
kv() { printf '%s\n' "$1" | sed -n "s/^$2=//p" | head -1; }
rel() { python -I -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$1" "$ROOT"; }

# ---------------------------------------------------------------- freeze message mode
if [ "$MAKE_FREEZE" -eq 1 ]; then
  [ "${#FAMILIES[@]}" -gt 0 ] || FAMILIES=(cascade-c1d1)
  [ -f "$SPEC" ] || { echo "freeze: no spec $SPEC (--spec)" >&2; exit 2; }
  have_py || { echo "freeze: cascadebench is not importable (source scripts/env.sh)" >&2; exit 2; }
  finfo="$(py_info spec "$SPEC")"
  [ -z "$(kv "$finfo" error)" ] || { echo "freeze: $SPEC: $(kv "$finfo" error)" >&2; exit 2; }
  fplan="$(kv "$finfo" gateway_plan)"; ftasks="$(kv "$finfo" tasks | tr '|' ' ')"
  fgw="$(py_info gateway "$GWCFG")"; fpricing="$(kv "$fgw" pricing)"; [ -n "$fpricing" ] || fpricing=configs/pricing.toml
  bad=0
  # nothing unfinished may be frozen: an estimate still to be written or a template placeholder
  for f in "$PREREG" "$SPEC" ${EXTRAS[@]+"${EXTRAS[@]#*=}"}; do
    if [ -f "$f" ] && grep -qE 'TBD-ESTIMATE|<<FILL' "$f"; then
      echo "freeze: $f still holds TBD-ESTIMATE or <<FILL: fill it before the freeze" >&2; exit 2
    fi
  done
  fileline() { # role path
    if [ -f "$2" ]; then printf 'file %s %s sha256:%s\n' "$1" "$(rel "$2")" "$(sha256sum "$2" | cut -d' ' -f1)"
    else echo "freeze: missing file $2 (role $1)" >&2; bad=1; fi
  }
  {
    echo "CASCADEBENCH-FREEZE 1"
    echo "experiment: $EXP"
    echo "frozen: $(date -u +%FT%TZ)"
    fileline preregistration "$PREREG"
    fileline spec "$SPEC"
    fileline gateway-config "$GWCFG"
    fileline plan "$fplan"
    fileline pricing "$(abspath "$fpricing")"
    fileline signoff "$SIGNOFF"
    for extra in ${EXTRAS[@]+"${EXTRAS[@]}"}; do
      case "$extra" in
        *=*) fileline "${extra%%=*}" "${extra#*=}" ;;
        *) echo "freeze: --extra wants ROLE=PATH, got '$extra'" >&2; bad=1 ;;
      esac
    done
    for fam in "${FAMILIES[@]}"; do
      # the family's own list of source files (the one its manifest hashes): for an engine cell such
      # as cascade-c1d1 that is the cell, the engine, the scenario and the correction modules
      famfiles="$(python -I -c 'import sys
from cascadebench.generate.family import get_family
family = get_family(sys.argv[1])
print("version", family.name, family.version)
for path in family.source_files():
    print("file", path)' "$fam" 2>/dev/null)"
      if [ -z "$famfiles" ]; then echo "freeze: no family '$fam' (cb generate families lists them)" >&2; bad=1; continue; fi
      while read -r kind a b; do
        case "$kind" in
          file) fileline family "$a" ;;
          version) echo "value family $a $b" ;;
        esac
      done <<<"$famfiles"
    done
    for t in $ftasks; do
      [ -d "$t" ] || { echo "freeze: task directory $t does not exist" >&2; bad=1; continue; }
      [ -f "$t/tests/score.py" ] && fileline scorer "$t/tests/score.py"
      digest="$(python -I -c 'import sys; from cascadebench.hashing import hash_tree; print(hash_tree(sys.argv[1]).digest)' "$t" 2>/dev/null)"
      [ -n "$digest" ] && printf 'tree task %s digest:%s\n' "$(rel "$t")" "$digest" || { echo "freeze: cannot hash $t" >&2; bad=1; }
    done
    echo "value spec_hash $(python -I -c 'import sys; from cascadebench.runner import load_spec; from cascadebench.runner.spec import spec_hash; print(spec_hash(load_spec(sys.argv[1])))' "$SPEC")"
    echo "value commit $(git rev-parse HEAD)"
  }
  exit "$bad"
fi

# ------------------------------------------------------------------------------------ checks
chk_env() {
  want "design canary launch" || return
  if ! command -v cb >/dev/null 2>&1; then
    fail env.doctor "cb is not on PATH: run  source scripts/env.sh  first"; return
  fi
  run doctor cb doctor
  if [ "$RC" -eq 0 ]; then
    pass env.doctor "cb doctor: $(tail -n 1 "$LOGDIR/doctor.log" | oneline)"
  else
    fail env.doctor "cb doctor failed: $(grep -E '^(FAIL|WARN)' "$LOGDIR/doctor.log" | head -3 | oneline)"
  fi

  local harbor litellm py docker doc
  harbor="$(harbor --version 2>/dev/null | head -1)"
  litellm="$(python -I -c 'import importlib.metadata as m; print(m.version("litellm"))' 2>/dev/null)"
  py="$(python -c 'import platform; print(platform.python_version())' 2>/dev/null)"
  docker="$(docker version --format '{{.Server.Version}}' 2>/dev/null)"
  doc="$(grep -m1 -A3 'Verified with Harbor' docs/GATEWAY.md 2>/dev/null | tr '\n' ' ')"
  if [[ "$doc" == *"Harbor $harbor"* && "$doc" == *"LiteLLM $litellm"* && "$doc" == *"Python $py"* && "$doc" == *"engine $docker"* ]]; then
    pass env.versions "Harbor $harbor, LiteLLM $litellm, Python $py, Docker engine $docker: the versions GATEWAY.md was verified with"
  else
    manual env.versions "Harbor ${harbor:-?}, LiteLLM ${litellm:-?}, Python ${py:-?}, Docker ${docker:-?} differ from GATEWAY.md's header: the tests below are the proof; record the versions in the report"
  fi

  local names="" v
  for v in ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_OAUTH_TOKEN OPENAI_API_KEY OPENAI_BASE_URL HARBOR_API_KEY AWS_ACCESS_KEY_ID GOOGLE_APPLICATION_CREDENTIALS; do
    [ -n "${!v:-}" ] && names="$names $v"
  done
  if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
    fail env.credentials "ANTHROPIC_API_KEY is set in this shell (names only shown):$names. Unset it: a provider key must reach only the gateway"
  elif [ -n "$names" ]; then
    manual env.credentials "credential-like variables are set in this shell (names only):$names. Harbor is started with a clean environment, but do not run the pilot from a shell that holds them"
  else
    pass env.credentials "no provider or gateway credential variable is set in this shell"
  fi
}

chk_tests() {
  want "design canary launch" || return
  if [ "$SKIP_TESTS" -eq 1 ]; then
    manual tests.gateway "skipped (--skip-tests): run the gateway, budget, review and runner-gateway suites before the launch"
  else
    echo "[preflight] running the gateway, budget, review and runner-gateway suites (1 to 2 minutes)..." >&2
    # shellcheck disable=SC2046
    run pytest_gateway pytest tests/gateway tests/budget $(ls tests/review/test_review_gateway_*.py 2>/dev/null) \
      $(ls tests/runner/test_runner_gateway_*.py 2>/dev/null) tests/runner/test_runner_routes.py \
      tests/runner/test_runner_infra_policy.py tests/harbor/test_harbor_outcomes.py \
      tests/harbor/test_harbor_routes.py tests/cli/test_cli_gateway_run.py -q -n 4 -m "not docker" -p no:cacheprovider
    local summary
    summary="$(grep -E '[0-9]+ (passed|failed|error)' "$LOGDIR/pytest_gateway.log" | tail -1 | oneline)"
    if [ "$RC" -eq 0 ]; then pass tests.gateway "tests/gateway, tests/budget, the gateway review tests, the runner's gateway tests: $summary"
    else fail tests.gateway "exit $RC: ${summary:-no summary}; see $LOGDIR/pytest_gateway.log"; fi
  fi
  if [ "$SKIP_DOCKER" -eq 1 ]; then
    manual tests.docker "skipped (--skip-docker): pytest tests/gateway -m docker must pass before the launch (GATEWAY.md 13.1)"
  elif ! docker info >/dev/null 2>&1; then
    fail tests.docker "Docker does not answer: start Docker Desktop, then re-run"
  else
    echo "[preflight] running the gateway's Docker test (one Harbor trial, about 1 minute)..." >&2
    mkdir -p "$TMPROOT/gwit"
    CASCADEBENCH_TEST_JOB_PREFIX="$JOB_PREFIX" CASCADEBENCH_TEST_SCRATCH="$ROOT/$TMPROOT/gwit" \
      run pytest_docker pytest tests/gateway -m docker -q -p no:cacheprovider
    local left summary
    summary="$(grep -E '[0-9]+ (passed|failed|error)' "$LOGDIR/pytest_docker.log" | tail -1 | oneline)"
    left="$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -c "^$JOB_PREFIX")"
    if [ "$RC" -eq 0 ] && [ "${left:-0}" -eq 0 ]; then pass tests.docker "pytest tests/gateway -m docker: $summary; no $JOB_PREFIX container left"
    else fail tests.docker "exit $RC: ${summary:-no summary}; containers left with prefix $JOB_PREFIX: ${left:-?}; see $LOGDIR/pytest_docker.log"; fi
  fi
}

chk_repo() {
  want "design canary launch" || return
  local head dirty
  head="$(git rev-parse --short HEAD 2>/dev/null)"
  dirty="$(git status --porcelain --untracked-files=no 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${dirty:-1}" -eq 0 ]; then
    pass repo.clean "HEAD $head, no modified tracked file: results can be tied to this commit"
  else
    fail repo.clean "HEAD $head has $dirty modified tracked path(s): commit or stash them; every result row records the commit and a dirty tree cannot be reproduced"
  fi
  local missing="" p
  for p in ledger/gateway/x ledger/gateway/pilot-1/token ledger/gateway/pilot-1/requests.jsonl some.key .env.experiment a.token jobs/x .scratch/x; do
    git check-ignore -q "$p" 2>/dev/null || missing="$missing $p"
  done
  if [ -z "$missing" ]; then pass repo.ignores "git ignores the gateway run directory, *.key, *.token, .env.*, jobs/ and .scratch/"
  else fail repo.ignores "git does NOT ignore:$missing (fix .gitignore before any real key or token exists)"; fi
  if git check-ignore -q ledger/ledger.jsonl 2>/dev/null; then
    pass repo.ledger_policy "ledger/ledger.jsonl is git-ignored: commit it with git add -f, after the run, with the owner's approval"
  else
    manual repo.ledger_policy "ledger/ledger.jsonl is NOT git-ignored (only ledger/gateway/ is): never run git add -A or git add ledger while a real ledger exists. The repo is public and the ledger holds the owner's name and words."
  fi
  local hits
  hits="$(git grep -I -l -E 'sk-ant-[A-Za-z0-9]+-[A-Za-z0-9_-]{60,}' -- . ':(exclude)tests' 2>/dev/null | head -5 | tr '\n' ' ')"
  if [ -z "$hits" ]; then pass repo.no_key_shape "no tracked file outside tests/ holds a string shaped like a full provider key"
  else fail repo.no_key_shape "key-shaped string in: $hits"; fi
}

chk_prices() {
  want "design canary launch" || return
  local gw="" cfg="$GWCFG" models="" tbl="configs/pricing.toml" info
  [ "$STAGE" = canary ] && cfg="$CGWCFG"
  if [ -f "$cfg" ] && have_py; then
    gw="$(py_info gateway "$cfg")"
    [ -z "$(kv "$gw" error)" ] && { models="$(kv "$gw" models)"; local p; p="$(kv "$gw" pricing)"; [ -n "$p" ] && tbl="$p"; }
  fi
  info="$(py_info prices "$(abspath "$tbl")" "$models")"
  if [ -n "$(kv "$info" error)" ]; then fail prices.table "cannot read $tbl: $(kv "$info" error)"; return; fi
  local as_of today age
  as_of="$(kv "$info" as_of)"; today="$(date -u +%F)"
  age="$(( ( $(date -u -d "$today" +%s) - $(date -u -d "$as_of" +%s) ) / 86400 ))" 2>/dev/null || age=999
  if [ -n "$(kv "$info" not_live)" ]; then
    fail prices.live "rates that are not verified_live: $(kv "$info" not_live)"
  else
    pass prices.live "every rate of ${models:-every model in the table} is verified_live"
  fi
  if [ "$age" -gt 30 ]; then
    fail prices.fresh "the price table is dated $as_of ($age days old): the gateway refuses every request after 30 days"
  elif [ "$as_of" != "$today" ]; then
    if [ "$STAGE" = design ]; then
      manual prices.fresh "the price table is dated $as_of ($age days old); GATEWAY.md 13.7 wants it re-read on the live pricing page on the day of the run: do that, set as_of, re-run"
    else
      fail prices.fresh "the price table is dated $as_of, today is $today: re-read the live pricing page today (GATEWAY.md 13.7), update configs/pricing.toml, re-run"
    fi
  else
    pass prices.fresh "the price table is dated today ($as_of)"
  fi
  local dom lastday left
  dom="$(date -u +%-d)"; lastday="$(date -u -d "$(date -u +%Y-%m-01) +1 month -1 day" +%-d)"
  left=$((lastday - dom))
  if [ "$left" -lt 2 ]; then
    fail calendar.month "only $left day(s) left in this month: the Console spend limit resets on the 1st, so the pilot must not span it"
  else
    pass calendar.month "$left day(s) left in this month: the pilot must finish before the Console limit resets on the 1st"
  fi
}

# the spec, its plan, the estimate and the dry run
chk_spec() {
  want "design canary launch" || return
  if [ ! -f "$SPEC" ]; then
    fail spec.file "the experiment spec $SPEC does not exist (a filled copy of configs/experiments/gateway-pilot-template.toml)"
    fail spec.estimate "no spec, so no gateway plan to estimate"
    fail spec.dry_run "no spec to dry-run"
    return
  fi
  local info ph plan cfg
  info="$(py_info spec "$SPEC")"
  if [ -n "$(kv "$info" error)" ]; then fail spec.file "cannot read $SPEC: $(kv "$info" error)"; return; fi
  ph="$(kv "$info" placeholders)"
  if [ "${ph:-0}" -gt 0 ]; then fail spec.file "$SPEC still has $ph <<FILL: ...>> placeholder line(s)"; return; fi
  pass spec.file "$SPEC: experiment $(kv "$info" name), $(kv "$info" n_tasks) task(s), attempts $(kv "$info" attempts), gateway condition(s) $(kv "$info" gateway_conditions)"
  [ "$(kv "$info" name)" = "$EXP" ] || fail spec.name "the spec's name is '$(kv "$info" name)', the experiment is '$EXP': the ledger authorization and the gateway must use the same name"
  plan="$(kv "$info" gateway_plan)"; cfg="$(kv "$info" gateway_config)"
  if [ -n "$cfg" ] && [ "$(cd "$ROOT" && realpath -m "$cfg")" != "$(realpath -m "$GWCFG")" ]; then
    fail spec.gateway_config "the spec points at $cfg, this check expects $GWCFG"
  fi
  # the estimate
  if [ -z "$plan" ] || [ ! -f "$plan" ]; then
    fail spec.estimate "the gateway plan ${plan:-<not named in [routes] gateway_plan>} does not exist"
  else
    local led=()
    [ -f "$LEDGER" ] && led=(--ledger "$LEDGER")
    run estimate cb gateway estimate --plan "$plan" "${led[@]}" --json
    local verdict flags safe conc
    verdict="$(python -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["verdict"]+"|"+";".join(d["flags"])+"|"+str(d["max_safe_concurrency"])+"|"+str(d["concurrency"]))' "$LOGDIR/estimate.log" 2>/dev/null)"
    flags="$(printf '%s' "$verdict" | cut -d'|' -f2)"; safe="$(printf '%s' "$verdict" | cut -d'|' -f3)"; conc="$(printf '%s' "$verdict" | cut -d'|' -f4)"
    case "$verdict" in
      OK\|*) pass spec.estimate "cb gateway estimate on $plan: OK (largest safe concurrency $safe, plan concurrency $conc)" ;;
      AT_RISK\|*)
        local accepted unaccepted="" f
        accepted="$(kv "$info" accepted_flags)"
        for f in $(printf '%s' "$flags" | tr ';' '\n' | sed 's/:.*//' | tr -d ' '); do
          case ",$accepted," in *",$f,"*) ;; *) unaccepted="$unaccepted $f" ;; esac
        done
        if [ -z "$unaccepted" ]; then manual spec.estimate "AT_RISK, every flag accepted in the spec by the owner ($accepted): read the flags"
        else fail spec.estimate "AT_RISK with flags the spec has not accepted:$unaccepted (GATEWAY.md 13.8)"; fi ;;
      *) fail spec.estimate "cb gateway estimate: ${verdict:-no verdict}; $(last estimate 3)" ;;
    esac
    # concurrency: plan vs launch vs gateway slots vs largest safe
    local launch="${CONCURRENCY:-$conc}" gwinfo slots=""
    if [ -f "$GWCFG" ] && have_py; then gwinfo="$(py_info gateway "$GWCFG")"; slots="$(kv "$gwinfo" max_concurrent)"; fi
    if [ -z "$CONCURRENCY" ]; then
      manual spec.concurrency "no --concurrency given: pass the number of trials at once you will launch with (the plan assumes ${conc:-?}, the gateway has ${slots:-?} slots, the largest safe is ${safe:-?})"
    elif [ -z "$conc" ]; then :
    elif [ -n "$safe" ] && [ "$safe" -ne 0 ] 2>/dev/null && [ "$launch" -gt "$safe" ] 2>/dev/null; then
      fail spec.concurrency "launch concurrency $launch is above the estimate's largest safe concurrency $safe"
    elif [ -n "$slots" ] && [ "$launch" -gt "$slots" ] 2>/dev/null; then
      fail spec.concurrency "launch concurrency $launch is above the gateway's max_concurrent $slots (the extra trials would wait for a slot)"
    elif [ "$launch" != "$conc" ]; then
      fail spec.concurrency "launch concurrency $launch differs from the plan's $conc: the estimate was made for $conc; change the plan or the launch"
    else
      pass spec.concurrency "launch concurrency $launch = the plan's, within the gateway's max_concurrent ${slots:-?} and the largest safe $safe"
    fi
  fi
  # the dry run (writes nothing)
  local led=() want_gate="would pass"
  if [ -f "$LEDGER" ]; then led=(--ledger "$LEDGER"); fi
  run dryrun cb run "$SPEC" --dry-run "${led[@]}" ${CONCURRENCY:+--concurrency "$CONCURRENCY"} --run-dir "$TMPROOT/dryrun-$STAMP"
  if [ "$RC" -ne 0 ]; then
    fail spec.dry_run "cb run --dry-run exit $RC: $(last dryrun 2)"
  else
    local hash gate gw
    hash="$(grep -m1 -oE '\(spec [0-9a-f]{12}\)' "$LOGDIR/dryrun.log" | tr -d '()')"
    gate="$(grep -m1 'budget gate:' "$LOGDIR/dryrun.log" | sed 's/^ *//')"
    gw="$(grep -c 'PAID through the gateway' "$LOGDIR/dryrun.log")"
    # At the canary stage the pilot's own authorization is not yet on record (it is recorded at 4.2,
    # after the canary), so the dry run of the pilot spec refuses for exactly that reason: expected.
    local noauth others
    noauth="WOULD REFUSE: no authorization is on record for experiment '$EXP' (recording one requires the user's explicit instruction)"
    # The gate's refusal is printed as '  budget gate: WOULD REFUSE: <reasons joined by "; ">'; the gateway
    # setup's own refusals as 'WOULD REFUSE: <one reason>'. Only the lone missing-authorization gate line is accepted.
    others="$(grep 'WOULD REFUSE' "$LOGDIR/dryrun.log" | sed -e 's/^ *//' -e 's/^budget gate: //' | grep -vxF "$noauth")"
    if [ "$gw" -lt 1 ]; then
      fail spec.dry_run "the dry run shows no gateway-route condition: this is not a gateway pilot"
    elif [ "$STAGE" = canary ] && grep -q 'WOULD REFUSE' "$LOGDIR/dryrun.log" && [ -z "$others" ]; then
      manual spec.dry_run "cb run --dry-run: $hash, $gw gateway condition(s); the only refusal is the missing authorization of '$EXP', expected before 4.2 (recorded after the canary)"
    elif grep -q 'WOULD REFUSE' "$LOGDIR/dryrun.log" && [ "$STAGE" != design ]; then
      fail spec.dry_run "the dry run says: $(grep -m2 'WOULD REFUSE' "$LOGDIR/dryrun.log" | sed 's/^ *//' | oneline 200)"
    elif grep -q 'WOULD REFUSE' "$LOGDIR/dryrun.log" && ! grep -q 'WOULD REFUSE: no ledger given' "$LOGDIR/dryrun.log"; then
      fail spec.dry_run "the dry run would refuse for a reason other than the missing ledger: $(grep -m2 'WOULD REFUSE' "$LOGDIR/dryrun.log" | oneline 200)"
    else
      pass spec.dry_run "cb run --dry-run: $hash, $gw gateway condition(s), $gate"
    fi
    [ -d "$TMPROOT/dryrun-$STAMP" ] && fail spec.dry_run_writes "the dry run created $TMPROOT/dryrun-$STAMP: it must write nothing"
  fi
}

# the frozen preregistration
chk_freeze() {
  want "design canary launch" || return
  if [ ! -f "$PREREG" ]; then
    fail prereg.schema "no preregistration file $PREREG to validate"
  else
    local schema
    schema="$(python -I - "$PREREG" "$SPEC" <<'PY'
import sys, tomllib
from pathlib import Path

path, spec = sys.argv[1], sys.argv[2]
try:
    from cascadebench.cli.prereg import PreregError, load_prereg
    p = load_prereg(path)
except ImportError as exc:
    print(f"FAIL cascadebench.cli.prereg cannot be imported ({exc})")
    sys.exit(0)
except PreregError as exc:
    print("FAIL " + "; ".join(exc.problems)[:300])
    sys.exit(0)
text = Path(path).read_text(encoding="utf-8")
problems = []
try:
    planned = tomllib.loads(Path(spec).read_text(encoding="utf-8")).get("attempts")
    if planned is not None and planned != p.attempts_per_cell:
        problems.append(f"attempts_per_cell is {p.attempts_per_cell} but the spec plans attempts = {planned}")
except OSError:
    pass
if problems:
    print("FAIL " + "; ".join(problems))
    sys.exit(0)
line = (f"strict schema ok; sha256 {p.sha256[:16]}...; K {p.attempts_per_cell}, min valid {p.min_valid_attempts}, "
        f"support lower bound {p.support_lower_bound} on {p.support_min_valid_trials} trials over {p.support_min_pairs} pairs, "
        f"max unresolved {p.max_unresolved_infra_fraction}")
if "THIS IS A TEMPLATE" in text:
    print("MANUAL " + line + "; the file still carries its 'THIS IS A TEMPLATE' header: the OWNER confirms that every [owner] number was decided (checklist G) and the header is removed in the frozen commit")
else:
    print("PASS " + line)
PY
)"
    case "$schema" in
      PASS*) pass prereg.schema "$PREREG: ${schema#PASS }" ;;
      MANUAL*) manual prereg.schema "$PREREG: ${schema#MANUAL }" ;;
      *) fail prereg.schema "$PREREG: ${schema#FAIL }" ;;
    esac
  fi
  if [ ! -f "$PREREG" ]; then
    fail prereg.file "the preregistration $PREREG does not exist (it is written by the design owner; docs/PILOT_RUNBOOK.md step 0.11 freezes it)"
  elif ! git ls-files --error-unmatch "$PREREG" >/dev/null 2>&1; then
    fail prereg.file "$PREREG is not tracked by git: commit it, then freeze it"
  elif ! git diff --quiet HEAD -- "$PREREG" 2>/dev/null; then
    fail prereg.file "$PREREG has uncommitted changes: a frozen document does not change"
  else
    pass prereg.file "$PREREG is committed and unchanged; sha256 $(sha256sum "$PREREG" | cut -c1-16)..."
  fi
  if ! git rev-parse -q --verify "refs/tags/$FTAG" >/dev/null 2>&1; then
    fail prereg.freeze "no tag $FTAG: the freeze record (docs/PILOT_RUNBOOK.md 0.11) has not been made"
    fail prereg.hashes "no freeze record to verify the family, scorer, spec and plan hashes against"
    return
  fi
  if [ "$(git cat-file -t "refs/tags/$FTAG" 2>/dev/null)" != tag ]; then
    fail prereg.freeze "$FTAG is a lightweight tag: use an annotated tag (git tag -a) so the hashes are part of it"; return
  fi
  git for-each-ref "refs/tags/$FTAG" --format='%(contents)' >"$LOGDIR/freeze.msg" 2>/dev/null
  local commit
  commit="$(git rev-parse "$FTAG^{commit}" 2>/dev/null)"
  if git merge-base --is-ancestor "$commit" HEAD 2>/dev/null; then
    pass prereg.freeze "tag $FTAG on commit ${commit:0:10}, an ancestor of HEAD"
  else
    fail prereg.freeze "tag $FTAG (${commit:0:10}) is not an ancestor of HEAD: the pilot would run code that is not the frozen one"
  fi
  local verdict
  verdict="$(python -I - "$LOGDIR/freeze.msg" "$SPEC" "$ROOT" <<'PY'
import hashlib, sys
from pathlib import Path

msg, spec, root = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
problems, seen_roles, trees, checked = [], set(), 0, 0
for line in msg.read_text(encoding="utf-8").splitlines():
    parts = line.split()
    if len(parts) >= 4 and parts[0] == "file" and parts[3].startswith("sha256:"):
        role, path, digest = parts[1], root / parts[2], parts[3][7:]
        seen_roles.add(role)
        checked += 1
        if not path.is_file():
            problems.append(f"{parts[2]} is missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{parts[2]} changed since the freeze")
    elif len(parts) >= 4 and parts[0] == "tree" and parts[3].startswith("digest:"):
        from cascadebench.hashing import hash_tree
        role, path, digest = parts[1], root / parts[2], parts[3][7:]
        seen_roles.add("tree:" + role)
        trees += 1
        checked += 1
        try:
            if str(getattr(hash_tree(path), "digest", "")) != digest:
                problems.append(f"{parts[2]} (task tree) changed since the freeze")
        except Exception as exc:
            problems.append(f"{parts[2]} cannot be hashed ({type(exc).__name__})")
    elif len(parts) >= 3 and parts[0] == "value" and parts[1] == "spec_hash":
        seen_roles.add("spec_hash")
        checked += 1
        try:
            from cascadebench.runner import load_spec
            from cascadebench.runner.spec import spec_hash
            if spec_hash(load_spec(spec)) != parts[2]:
                problems.append("the spec's hash differs from the frozen spec_hash")
        except Exception as exc:
            problems.append(f"the spec hash cannot be computed ({type(exc).__name__})")
required = {"preregistration", "spec", "gateway-config", "plan", "pricing", "signoff", "family", "scorer", "tree:task", "spec_hash"}
missing = sorted(required - seen_roles)
if missing:
    problems.append("the freeze record lacks: " + ", ".join(missing))
print(("FAIL " + "; ".join(problems)) if problems else f"PASS {checked} recorded hash(es) match the working tree and the spec hash")
PY
)"
  case "$verdict" in
    PASS*) pass prereg.hashes "${verdict#PASS }" ;;
    *) fail prereg.hashes "${verdict#FAIL }" ;;
  esac
}

# the local dress rehearsal and its health rows
chk_rehearsal() {
  want "design canary launch" || return
  if [ -z "$REHEARSAL" ]; then
    fail rehearsal.complete "no --rehearsal-dir: the local dress rehearsal (docs/PILOT_RUNBOOK.md 0.6) has not been named"
    fail rehearsal.health "no rehearsal run directory: the oracle and nop rows cannot be read"
    fail rehearsal.profile "no rehearsal: the plan's token profile cannot be traced to it"
    return
  fi
  local verdict
  verdict="$(python -I - "$REHEARSAL" "$SPEC" <<'PY'
import json, sys
from pathlib import Path

run, spec = Path(sys.argv[1]), Path(sys.argv[2])
out = {}
try:
    plan = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in (run / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
except Exception as exc:
    print(f"ERROR {type(exc).__name__}: {str(exc)[:150]}")
    sys.exit(0)
complete = bool(plan.get("complete")) and plan.get("n_results") == plan.get("n_units")
local = [r for r in rows if r.get("route") == "local"]
unresolved = [r for r in rows if r.get("status") == "unresolved-infra"]
bad = []
for r in rows:
    if r.get("condition") == "oracle" and not (r.get("valid") and r.get("reward") == 1.0):
        bad.append(f"oracle {r.get('task_id')} a{r.get('attempt')} reward {r.get('reward')}")
    if r.get("condition") == "nop":
        want = 0.0 if r.get("role") == "correction" else 1.0
        if not (r.get("valid") and r.get("reward") == want):
            bad.append(f"nop {r.get('task_id')} ({r.get('role')}) reward {r.get('reward')} (want {want})")
n_oracle = sum(1 for r in rows if r.get("condition") == "oracle")
n_nop = sum(1 for r in rows if r.get("condition") == "nop")
# the same tasks as the pilot spec?
same = None
try:
    import tomllib
    data = tomllib.loads(spec.read_text(encoding="utf-8"))
    base = spec.resolve().parent
    from cascadebench.hashing import hash_tree
    pilot = {hash_tree((base / t).resolve()).digest for t in data.get("tasks", [])}
    ran = {t.get("digest") for t in manifest.get("tasks", [])}
    same = pilot == ran
except Exception:
    same = None
print(json.dumps({"complete": complete, "units": plan.get("n_units"), "results": plan.get("n_results"), "local_rows": len(local),
                  "local_valid": sum(1 for r in local if r.get("valid")), "unresolved": len(unresolved), "oracle": n_oracle,
                  "nop": n_nop, "bad": bad[:4], "same_tasks": same}))
PY
)"
  case "$verdict" in
    ERROR*) fail rehearsal.complete "cannot read $REHEARSAL: ${verdict#ERROR }"; fail rehearsal.health "no readable rehearsal"; fail rehearsal.profile "no readable rehearsal"; return ;;
  esac
  local pj; pj() { python -I -c 'import json,sys; print(json.loads(sys.argv[1]).get(sys.argv[2]))' "$verdict" "$1"; }
  if [ "$(pj complete)" = True ] && [ "$(pj local_valid)" -ge 1 ] 2>/dev/null; then
    if [ "$(pj same_tasks)" = False ]; then
      fail rehearsal.complete "the rehearsal ran on other tasks than the pilot spec's: its token profile does not describe this pilot"
    else
      pass rehearsal.complete "$REHEARSAL: $(pj results) of $(pj units) units done, $(pj local_valid) valid local-model row(s), $(pj unresolved) unresolved, same tasks as the spec: $(pj same_tasks)"
    fi
  else
    fail rehearsal.complete "$REHEARSAL: complete=$(pj complete), units $(pj results)/$(pj units), valid local rows $(pj local_valid)"
  fi
  if [ "$(pj bad)" = "[]" ] && [ "$(pj oracle)" -ge 1 ] 2>/dev/null && [ "$(pj nop)" -ge 1 ] 2>/dev/null; then
    pass rehearsal.health "oracle: $(pj oracle) row(s) all reward 1; nop: $(pj nop) row(s) all 0 on corrections and 1 on controls"
  else
    fail rehearsal.health "oracle rows $(pj oracle), nop rows $(pj nop); deviations: $(pj bad)"
  fi
  # the token profile in the plan must come from this rehearsal's results.jsonl
  local plan_path="" info line want have
  if [ -f "$SPEC" ]; then info="$(py_info spec "$SPEC")"; plan_path="$(kv "$info" gateway_plan)"; fi
  if [ -n "$plan_path" ] && [ -f "$plan_path" ]; then
    line="$(grep -m1 -E '^# profile-source: ' "$plan_path")"
    want="$(printf '%s' "$line" | sed -n 's/.*sha256:\([0-9a-f]\{64\}\).*/\1/p')"
    have="$(sha256sum "$REHEARSAL/results.jsonl" 2>/dev/null | cut -d' ' -f1)"
    if [ -n "$want" ] && [ "$want" = "$have" ]; then pass rehearsal.profile "$plan_path carries the profile of this rehearsal's results.jsonl (sha256 ${have:0:16}...)"
    else fail rehearsal.profile "$plan_path has no '# profile-source: ... sha256:<results.jsonl hash>' line matching $REHEARSAL/results.jsonl"; fi
  else
    fail rehearsal.profile "the gateway plan is missing, so its token profile cannot be traced"
  fi
}

# the owner's answers to docs/HUMAN_REVIEW_CHECKLIST.md
chk_signoff() {
  want "design canary launch" || return
  if [ ! -f "$SIGNOFF" ]; then
    fail owner.checklist "no $SIGNOFF: the owner's answers A to K of docs/HUMAN_REVIEW_CHECKLIST.md are not recorded (docs/PILOT_RUNBOOK.md 0.10)"
    return
  fi
  local verdict
  verdict="$(python -I - "$SIGNOFF" <<'PY'
import re, sys
from pathlib import Path

answers = {}
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    m = re.match(r"^\s*([A-K])\s*[:.]\s*(yes|no)\b(.*)$", line, re.IGNORECASE)
    if m:
        answers[m.group(1).upper()] = (m.group(2).lower(), m.group(3).strip(" -:()"))
missing = [c for c in "ABCDEFGHIJK" if c not in answers]
no = [c for c, (a, _) in answers.items() if a == "no"]
if missing:
    print("FAIL missing answer(s): " + ",".join(missing))
elif answers["G"][0] != "yes":
    print("FAIL G (the thresholds are frozen) is not yes: nothing is paid until they are")
elif answers["K"][0] != "yes" or len(answers["K"][1]) < 4:
    print("FAIL K (the sign-off) is not yes with initials and a date")
elif no:
    print("MANUAL answered no: " + ",".join(sorted(no)) + " (confirm the rework they ask for was done)")
else:
    print("PASS all eleven answered yes; sign-off: " + answers["K"][1])
PY
)"
  case "$verdict" in
    PASS*) pass owner.checklist "$SIGNOFF: ${verdict#PASS }" ;;
    MANUAL*) manual owner.checklist "$SIGNOFF: ${verdict#MANUAL }" ;;
    *) fail owner.checklist "$SIGNOFF: ${verdict#FAIL }" ;;
  esac
}

# the Console record (the owner's attestation of docs/GATEWAY.md section 12)
chk_console() {
  want "canary launch" || return
  if [ ! -f "$CONSOLE_RECORD" ]; then
    fail console.record "no $CONSOLE_RECORD: the owner's Console setup (docs/OWNER_SETUP.md) is not recorded"
    return
  fi
  local verdict
  verdict="$(python -I - "$CONSOLE_RECORD" "$CEILING" "$EXP" <<'PY'
import datetime, sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

rec = {}
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if ":" in line and not line.lstrip().startswith("#"):
        key, _, value = line.partition(":")
        rec[key.strip().lower()] = value.strip()
problems = []
try:
    age = (datetime.date.today() - datetime.date.fromisoformat(rec.get("date", ""))).days
    if age < 0 or age > 14:
        problems.append(f"the record is {age} days old (14 at most)")
except ValueError:
    problems.append("no valid date: line")
try:
    if Decimal(rec.get("workspace_spend_limit_usd", "x")) != Decimal(sys.argv[2]):
        problems.append(f"workspace_spend_limit_usd is {rec.get('workspace_spend_limit_usd')}, not {sys.argv[2]}")
except InvalidOperation:
    problems.append("workspace_spend_limit_usd missing")
if rec.get("auto_reload", "").lower() != "off":
    problems.append("auto_reload is not off")
if rec.get("inference_geo_default", "").lower() != "global":
    problems.append("inference_geo_default is not global")
if rec.get("key_used_by", "").lower() not in ("this pilot only", sys.argv[3].lower()):
    problems.append("key_used_by must say 'this pilot only'")
if not rec.get("read_by"):
    problems.append("read_by: (the owner's initials) is missing")
print(("FAIL " + "; ".join(problems)) if problems else "PASS owner attests: limit " + rec["workspace_spend_limit_usd"] + " USD, auto-reload off, geography global, dedicated key, read on " + rec["date"])
PY
)"
  case "$verdict" in PASS*) pass console.record "${verdict#PASS }" ;; *) fail console.record "${verdict#FAIL }" ;; esac
}

# the key file: stat only, never its content
chk_key() {
  want "canary launch" || return
  local cfg="$GWCFG"; [ "$STAGE" = canary ] && cfg="$CGWCFG"
  if [ ! -f "$cfg" ]; then
    fail key.file "no gateway configuration $cfg, so the key file it names is unknown"; return
  fi
  local gw kf
  gw="$(py_info gateway "$cfg")"
  if [ -n "$(kv "$gw" error)" ]; then fail key.file "$cfg is not a valid gateway configuration: $(kv "$gw" error)"; return; fi
  kf="$(kv "$gw" key_file)"
  if [ -z "$kf" ]; then
    fail key.file "$cfg reads the key from an environment variable ($(kv "$gw" key_env)): the runbook requires a mode-0600 file (a variable is visible in /proc/<pid>/environ)"; return
  fi
  if [ ! -f "$kf" ]; then fail key.file "the key file $kf does not exist (the owner has not handed the key over yet)"; return; fi
  local mode owner size fs
  mode="$(stat -c '%a' "$kf")"; owner="$(stat -c '%U' "$kf")"; size="$(stat -c '%s' "$kf")"
  fs="$(stat -f -c '%T' "$kf" 2>/dev/null)"
  local problems=""
  [ "$mode" = 600 ] || problems="$problems mode is $mode (must be 600);"
  [ "$owner" = "$(id -un)" ] || problems="$problems owner is $owner;"
  [ "$size" -ge 8 ] 2>/dev/null || problems="$problems file is empty;"
  case "$kf" in /mnt/*) problems="$problems it is on a Windows drive (modes mean nothing there);" ;; esac
  case "$fs" in 9p|drvfs|v9fs|cifs|nfs|fuseblk) problems="$problems filesystem $fs is not a local Linux one;" ;; esac
  case "$kf" in "$ROOT"/*) git check-ignore -q "$kf" 2>/dev/null || problems="$problems it is inside the repository and NOT git-ignored;" ;; esac
  if [ -z "$problems" ]; then pass key.file "$kf: mode 600, owner $owner, $size bytes, filesystem ${fs:-?}$(case "$kf" in "$ROOT"/*) printf ', inside the repo but git-ignored';; *) printf ', outside the repository';; esac) (content not read)"
  else fail key.file "$kf:$problems"; fi
}

# the gateway configuration and `gateway verify`
chk_gateway() {
  want "canary launch" || return
  local cfg="$GWCFG" exp="$EXP" ceil="$CEILING" label=pilot
  if [ "$STAGE" = canary ]; then cfg="$CGWCFG"; exp="$CEXP"; ceil="$CCEILING"; label=canary; fi
  if [ ! -f "$cfg" ]; then
    fail gateway.config "the $label gateway configuration $cfg does not exist (copy src/cascadebench/gateway/examples/gateway.example.toml)"
    fail gateway.verify "no configuration to verify"
    return
  fi
  local gw problems="" v
  gw="$(py_info gateway "$cfg")"
  if [ -n "$(kv "$gw" error)" ]; then fail gateway.config "$cfg: $(kv "$gw" error)"; fail gateway.verify "invalid configuration"; return; fi
  [ "$(kv "$gw" experiment)" = "$exp" ] || problems="$problems experiment is '$(kv "$gw" experiment)' not '$exp';"
  [ "$(kv "$gw" ceiling)" = "$ceil" ] || problems="$problems ceiling_usd is $(kv "$gw" ceiling), the approved value is $ceil;"
  [ "$(realpath -m "$(kv "$gw" ledger)")" = "$(realpath -m "$LEDGER")" ] || problems="$problems ledger is $(kv "$gw" ledger), not $LEDGER (two ledgers = two ceilings: GATEWAY.md 13.15);"
  [ -n "$(kv "$gw" per_session_cap)" ] || problems="$problems per_session_cap_usd is not set;"
  [ -n "$(kv "$gw" max_uncertain)" ] || problems="$problems max_uncertain_spend_usd is not set (owner decision, GATEWAY.md 14.13);"
  [ "$(kv "$gw" halt_on_anomaly)" = true ] || problems="$problems halt_on_anomaly is not true;"
  [ "$(kv "$gw" halt_on_account_error)" = true ] || problems="$problems halt_on_account_error is not true;"
  [ "$(kv "$gw" allow_stale_prices)" = false ] || problems="$problems allow_stale_prices is not false;"
  [ "$(kv "$gw" count_tokens)" = auto ] || problems="$problems count_tokens is not auto;"
  [ "$(kv "$gw" host)" = 127.0.0.1 ] || problems="$problems host is not 127.0.0.1;"
  [ -z "$(kv "$gw" nondefault)" ] || problems="$problems $(kv "$gw" nondefault) differ from the defaults (GATEWAY.md 13.12: only the owner may decide that);"
  case "$(kv "$gw" upstream)" in
    https://api.anthropic.com) ;;
    http://127.0.0.1:*|http://localhost:*) [ "$FAKE_UPSTREAM" -eq 1 ] || problems="$problems upstream is a loopback fake ($(kv "$gw" upstream)): only for a simulation (--allow-fake-upstream);" ;;
    *) problems="$problems upstream is $(kv "$gw" upstream);" ;;
  esac
  if [ "$STAGE" = launch ] && [ -f "$SPEC" ]; then
    local si port; si="$(py_info spec "$SPEC")"; port="$(kv "$si" gateway_port)"
    [ "$(kv "$gw" port)" = "$port" ] || problems="$problems gateway port is $(kv "$gw" port), the spec's [routes] gateway_port is $port;"
    local mt; for mt in $(printf '%s' "$(kv "$si" gateway_max_tokens)" | tr ',' ' '); do
      [ "$mt" -le "$(kv "$gw" max_output_tokens)" ] 2>/dev/null || problems="$problems a condition sends max_tokens $mt above max_output_tokens $(kv "$gw" max_output_tokens);"
    done
  fi
  v="$(kv "$gw" models)"
  if [ -z "$problems" ]; then pass gateway.config "$label gateway $cfg: ceiling $ceil, per-trial cap $(kv "$gw" per_session_cap), uncertain-spend bound $(kv "$gw" max_uncertain), models $v, upstream $(kv "$gw" upstream)"
  else fail gateway.config "$cfg:$problems"; fi
  run verify cb gateway verify --config "$cfg"
  if [ "$RC" -eq 0 ] && tail -n 1 "$LOGDIR/verify.log" | grep -qx READY; then
    pass gateway.verify "cb gateway verify --config $cfg: READY"
  else
    fail gateway.verify "cb gateway verify --config $cfg: $(grep -E '^\[FAIL\]|NOT READY' "$LOGDIR/verify.log" | head -3 | oneline)"
  fi
}

# the ledger: grant exactly the ceiling, the authorization, the chain
chk_ledger() {
  want "canary launch" || return
  if [ ! -f "$LEDGER" ]; then
    fail ledger.verify "no ledger at $LEDGER (the owner records the grant and the authorization: docs/PILOT_RUNBOOK.md phase 2)"
    fail ledger.grant "no ledger"; fail ledger.authorization "no ledger"
    return
  fi
  local exp="$EXP" auth_max="$CEILING" lfs
  [ "$STAGE" = canary ] && { exp="$CEXP"; auth_max="$CCEILING"; }
  lfs="$(stat -f -c '%T' "$(dirname "$LEDGER")" 2>/dev/null)"
  case "$lfs" in
    9p|drvfs|v9fs|cifs|nfs|fuseblk) fail ledger.filesystem "the ledger directory is on a $lfs filesystem: file locks and fsync are not trustworthy there (GATEWAY.md 13.10); use the Linux filesystem" ;;
    *) case "$(realpath -m "$LEDGER")" in /mnt/*) fail ledger.filesystem "the ledger is under /mnt (a Windows drive)" ;; *) pass ledger.filesystem "the ledger directory is on the Linux filesystem (${lfs:-?})" ;; esac ;;
  esac
  local extra=(); [ -n "$EXPECTED_HEAD" ] && extra=(--expected-head "$EXPECTED_HEAD")
  run ledger_verify cb budget verify --ledger "$LEDGER" "${extra[@]}"
  if [ "$RC" -eq 0 ]; then pass ledger.verify "cb budget verify: $(grep -m1 entries "$LOGDIR/ledger_verify.log" | sed 's/^ledger [^:]*: //' | oneline 150)"
  else fail ledger.verify "cb budget verify exit $RC: $(last ledger_verify 3)"; fi
  if [ -z "$EXPECTED_HEAD" ]; then manual ledger.head "no --expected-head given: record the head ($(py_info ledger "$LEDGER" | sed -n 's/^head=//p' | cut -c1-24)...) in the report and pass it next time"
  elif [ "$RC" -eq 0 ]; then pass ledger.head "the ledger still contains the recorded head $EXPECTED_HEAD"; fi
  local info; info="$(py_info ledger "$LEDGER" "$exp")"
  if [ -n "$(kv "$info" error)" ]; then fail ledger.grant "cannot read the ledger: $(kv "$info" error)"; return; fi
  if [ "$(kv "$info" granted)" = "$CEILING" ]; then pass ledger.grant "granted $(kv "$info" granted) USD = the ceiling; spent $(kv "$info" spent), reserved $(kv "$info" reserved), available $(kv "$info" available)"
  else fail ledger.grant "granted $(kv "$info" granted) USD, the grant must be exactly the ceiling $CEILING"; fi
  local auth; auth="$(kv "$info" auth)"
  if [ -z "$auth" ]; then fail ledger.authorization "no authorization is recorded for experiment $exp"
  elif python -I -c 'import sys; from decimal import Decimal as D; sys.exit(0 if 0 < D(sys.argv[1]) <= D(sys.argv[2]) else 1)' "$auth" "$auth_max"; then
    pass ledger.authorization "experiment $exp is authorized up to $auth USD (at most $auth_max); spent $(kv "$info" exp_spent), headroom $(kv "$info" exp_headroom)"
  else fail ledger.authorization "experiment $exp is authorized for $auth USD, which is not within 0 and $auth_max"; fi
}

# the canary and the isolation probe
chk_canary() {
  want "launch" || return
  if [ ! -f "$CANARY_RECORD" ]; then
    fail canary.record "no $CANARY_RECORD: the supervised canary (docs/PILOT_RUNBOOK.md phase 3) is not recorded as done and compared with the Console (GATEWAY.md 13.14)"
    return
  fi
  local models="" verdict
  if [ -f "$GWCFG" ] && have_py; then models="$(kv "$(py_info gateway "$GWCFG")" models)"; fi
  verdict="$(python -I - "$CANARY_RECORD" "$models" <<'PY'
import datetime, sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

rec = {}
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if ":" in line and not line.lstrip().startswith("#"):
        key, _, value = line.partition(":")
        rec[key.strip().lower()] = value.strip()
problems = []
if rec.get("canary_check", "").upper() != "PASS":
    problems.append("canary_check is not PASS")
if rec.get("console_compared", "").lower() != "yes":
    problems.append("console_compared is not yes (4 to 24 hours after the canary)")
try:
    if abs(Decimal(rec.get("console_delta_usd", "x"))) > Decimal("0.02"):
        problems.append(f"console_delta_usd {rec.get('console_delta_usd')} is more than 0.02 USD")
except InvalidOperation:
    problems.append("console_delta_usd missing")
have = {m.strip() for m in rec.get("models_checked", "").split(",") if m.strip()}
need = {m for m in sys.argv[2].split(",") if m}
if need - have:
    problems.append("models not canaried: " + ",".join(sorted(need - have)))
try:
    age = (datetime.date.today() - datetime.date.fromisoformat(rec.get("canary_date", ""))).days
    if age < 1:
        problems.append("the canary is less than a day old: the Console comparison needs 4 to 24 hours")
    elif age > 10:
        problems.append(f"the canary is {age} days old")
except ValueError:
    problems.append("canary_date missing")
print(("FAIL " + "; ".join(problems)) if problems else "PASS canary " + rec["canary_date"] + " passed, Console delta " + rec["console_delta_usd"] + " USD, models " + rec["models_checked"])
PY
)"
  case "$verdict" in PASS*) pass canary.record "${verdict#PASS }" ;; *) fail canary.record "${verdict#FAIL }" ;; esac
}

chk_isolation() {
  want "canary launch" || return
  [ -f "$SPEC" ] || { fail isolation.probe "no spec, so no task image to probe"; return; }
  if [ "$SKIP_DOCKER" -eq 1 ]; then
    manual isolation.probe "skipped (--skip-docker): python -m cascadebench.isolation TASK must pass for the pilot's task image (GATEWAY.md 13.6)"; return
  fi
  local first rest info
  info="$(py_info spec "$SPEC")"; first="$(printf '%s' "$(kv "$info" tasks)" | cut -d'|' -f1)"; rest="$(printf '%s' "$(kv "$info" tasks)" | cut -d'|' -f2- | tr '|' '\n')"
  if [ -z "$first" ] || [ ! -d "$first" ]; then fail isolation.probe "the first task directory ${first:-<none>} does not exist"; return; fi
  local t same=1 ref
  ref="$(image_recipe "$first")"
  for t in $rest; do
    [ "$(image_recipe "$t")" = "$ref" ] || same=0
  done
  echo "[preflight] running the isolation probe on $(basename "$first") (about 1 minute)..." >&2
  run isolation python -m cascadebench.isolation "$first" --out "$TMPROOT/isolation-$STAMP"
  if [ "$RC" -eq 0 ] && [ "$same" -eq 1 ]; then pass isolation.probe "the isolation probe passed on $(basename "$first"); every task has the same image recipe: the Dockerfile without its per-file pins, and docker-compose.yaml (recipe $ref)"
  elif [ "$RC" -eq 0 ]; then fail isolation.probe "the probe passed on the first task, but the other tasks have a different image recipe (the Dockerfile without its per-file pins, or docker-compose.yaml): probe each distinct image"
  else fail isolation.probe "the probe failed (exit $RC): $(last isolation 3)"; fi
}

chk_manual() {
  want "design canary launch" || return
  manual manual.prices_live "a person reads the provider's live pricing page today and confirms configs/pricing.toml (as_of, every rate) matches it"
  manual manual.prereg_read "the owner has read the frozen preregistration (thresholds, models, K, stopping rule) and agrees: it is the document the report will be judged against"
  want "canary launch" && manual manual.key_never_in_chat "the key never appeared in a chat message, a command line, a ticket or a screenshot; if it did, revoke it now and make a new one (docs/PILOT_RUNBOOK.md phase 8)"
  want "launch" && manual manual.owner_present "the owner is at the terminal for the launch and for the first hour, with the Console open (revoking the key is the emergency stop)"
}

# ----------------------------------------------------------------------------------- run
chk_env
chk_tests
chk_repo
chk_prices
chk_spec
chk_freeze
chk_rehearsal
chk_signoff
chk_console
chk_key
chk_gateway
chk_ledger
chk_isolation
chk_canary
chk_manual

# ------------------------------------------------------------------------------- the table
nfail=0; npass=0; nman=0
for s in "${RS[@]}"; do case "$s" in PASS) npass=$((npass+1));; FAIL) nfail=$((nfail+1));; *) nman=$((nman+1));; esac; done
echo
echo "CascadeBench paid-pilot preflight   stage: $STAGE   experiment: $EXP   $(date -u +%FT%TZ)"
echo "repository $ROOT   HEAD $(git rev-parse --short HEAD 2>/dev/null) $(git status --porcelain --untracked-files=no 2>/dev/null | grep -q . && echo '(modified)' || echo '(clean)')   logs $LOGDIR"
if [ "$FAKE_UPSTREAM" -eq 1 ]; then
  echo "*** SIMULATION: --allow-fake-upstream is on. This table proves the script works, NOT that the pilot may run. ***"
fi
echo
printf '%-7s %-24s %s\n' STATUS ID DETAIL
printf '%-7s %-24s %s\n' ------ -- ------
for i in "${!RS[@]}"; do printf '%-7s %-24s %s\n' "${RS[$i]}" "${RI[$i]}" "${RD[$i]}"; done
echo
if [ "$nfail" -gt 0 ]; then
  echo "RESULT: NOT READY: $nfail FAIL, $nman MANUAL, $npass PASS. The paid pilot must not start (docs/PILOT_RUNBOOK.md, abort table)."
  exit 1
fi
if [ "$FAKE_UPSTREAM" -eq 1 ]; then
  echo "RESULT (SIMULATION): no FAIL; $nman MANUAL, $npass PASS. This is a rehearsal against a fake provider: not a go."
else
  echo "RESULT: no FAIL; $nman MANUAL item(s) need a person, $npass PASS. Read every MANUAL line; stage $STAGE is open only when they are done."
fi
exit 0
