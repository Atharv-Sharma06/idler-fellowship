# Review: the sandboxed behavioural scoring kit (rev1)

Independent adversarial review, 2026-12-08, of `src/cascadebench/generate/families/pipeline_sandbox*.py` (the kit, the
scorer-side helper, the toy reference integration, the 56 attacks, the mutation harness), its tests
`tests/generate/test_sandbox_*.py` and `docs/SANDBOX.md`, written by another agent who said that every attack failed. Standard of
evidence: `docs/reviews/gateway_review.md`. Reviewer's stance: an agent that wants reward 1 or the hidden reference and controls
the code the kit runs, the files it leaves in `/app/workspace`, `/logs/artifacts` and everything else it can persist.

Method: read `docs/SANDBOX.md`, the whole kit and Harbor's transfer and verifier code; recorded my own attack plan on disk
(`.scratch/sbxrev/attack_plan.md`) **before** opening the author's attack catalogue and harness (I had read the author's table of
attack names in the documentation first, and say where my plan overlaps); ran a real Harbor 0.28.0 trial with the free `oracle`
agent as ROOT with a zoo of hostile files to see the verifier exactly as Harbor leaves it; then attacked from inside containers
started the way Harbor starts a verifier (pinned image, `sleep infinity` as PID 1, `--network none`, 1 GiB, as root, `docker cp`
of `/tests`, the world rebuilt from what the real trial showed). Everything is independent of the author's harness
(`tests/review/test_review_sandbox_support.py`). Each finding below has a failing test or a concrete reproduction, a severity and a
status. A finding marked **fixed** has a test in `tests/review/test_review_sandbox_*.py` that FAILS on a snapshot of the original
kit (`SBXREV_KIT_DIR=.scratch/sbxrev/kit_orig`) and passes on the fixed one. A finding marked **reported** needs a design decision:
options are given, nothing was changed.

Rules kept: no paid API, no model, no `harbor check/analyze/upload/publish/hub/auth`, no sudo, no install, no change to
`pyproject.toml`, `uv.lock`, `.gitignore`, `scripts/env.sh`, no state-changing git command, files only in my assigned paths (the
author's Docker suites write their result JSONs under `.scratch/sbx/`, as the brief's final command does; the originals are in
`.scratch/sbxrev/sbx_backup/`), at most two containers (in fact one at a time), every container and every image I created was
removed (Harbor removes its own per-trial images), job names and containers start with `sbxrev`, `TMPDIR` under `.scratch/sbxrev/tmp`.

Severity: **critical** = leak of hidden data or reward forgery in a correctly configured verifier; **major** = breaks a stated
invariant on a realistic path, or lets the candidate turn its failed attempt into an infrastructure error or a reward forgery
under a plausible family mistake; **minor** = limited consequence or unusual trigger.

## Result at the top: what succeeded

**No attack read the hidden reference, forged a reward in a correctly sealed verifier, or gained a privilege.** What did succeed
(original kit, real conditions):

1. **K1 (major): a candidate can hang the scorer until the verifier timeout, deterministically.** A `setsid` child that outlives the
   main process and loops `kill(-1, SIGSTOP)` stops the kit's own sweeper (which had the candidate's uid), and the scorer then waits
   for it forever. 5 of 5 runs in my container; through **real Harbor** (oracle installs it as `analysis.py`, verifier timeout 60 s):
   `VerifierTimeoutError`, no reward, i.e. `infra.verifier` in `docs/ERROR_POLICY.md` (retried up to three times, then
   `unresolved-infra`). The same attempt on the fixed kit: reward 0.0, reason `hidden-0/fact_mismatch/...`, 14 s.
2. **S1 (major): a candidate can crash the scorer with one number.** An integer literal of 310 digits where a float is expected
   made `compare_facts` raise `OverflowError`: no reward file, again `infra.verifier`. S2 (a family parser raising anything but
   `OutputProblem`) is the same class.
3. **F2 (major): a candidate overwrote `reward.json`** (the file Harbor prefers) when a world-writable FILE existed inside an
   otherwise sealed `0755` `/logs/verifier`; the kit probed only the directory, and the documentation claimed it refuses ("or a file
   in it writable"). Precondition: a family leaves such a file (a `umask 0`, a copy that keeps modes); Harbor itself does not.
4. **W1 (major): `/logs/artifacts` is `0777`, agent-populated and candidate-writable in every real Harbor verifier**, not sealed by the
   documented recipe, not probed by the kit and not scrubbed: a marker written by candidate run 1 was read by run 2, and about
   7.6 GB written in 4 s stayed there. The documentation said the writable directories are "exactly" four and that nothing persists.

## Summary

| Id | Severity | Location (before) | Status | One line |
|---|---|---|---|---|
| K1 | major | `kill_all_of_uid`, `_wait_exit` | fixed | a surviving candidate process stops the same-uid sweeper; the scorer waits forever (real Harbor: verifier timeout) |
| W1 | major | `DEFAULT_READONLY_PATHS`, docs 4.1/4.3/9 | fixed | `/logs/artifacts` (0777, agent files) is writable, persistent and unscrubbed in a real verifier |
| F2 | major | `probe_paths` | fixed | only the read-only directory was probed, never the files below it |
| S1 | major | `behaviour.compare_facts` | fixed | `OverflowError` on a 310-digit integer: a scorer crash the candidate chooses |
| S2 | major | `behaviour.judge` | fixed | any exception of a family parser (or the comparison) on candidate bytes escaped as a scorer crash |
| S3 | minor | `behaviour._escape` | fixed | `{"a": {}}` and `{"a#object": 0}` flatten to the same facts |
| B1 | minor | `scan_tree` | fixed | the root-owned poll follows a directory the candidate swaps for a link (counted `/usr`) |
| C1 | minor | `Sandbox.run` | fixed | without `script_root` a symlinked directory on the script path made the root reader open a hidden file as "the script" and echo its first line into the record |
| O1 | minor | `Sandbox.run` | fixed | an expected output that is also a staged input is collected from the candidate-owned copy |
| G1 | minor | `signal_reset` | fixed | the measure had no test; the documentation named a mutation that does not touch it |
| G2 | minor | `run_dir_mode`, three rlimits | fixed | the run directory mode and `MEMLOCK`/`STACK`/`RTPRIO` were claimed and untested; `no_rtprio_limit` is undetectable under Docker defaults |
| D1 | design | no quota outside the working directory | reported | about 1.9 GB/s of writes into `/tmp`, `/var/tmp`, `/run/lock` during a run (and persistent in `/logs/artifacts` before W1) |
| D2 | design | memory guard poll | reported | overshoot is bounded by `max_processes x memory_mb`, not "twice `memory_mb`"; not demonstrated |
| D3 | design | preflight | reported | refuse any writable directory outside the shared ones (an `audit_writable_dirs` preflight) |
| H1 | note | docs | fixed (docs) | Harbor facts the documentation lacked (scorer starts in the agent's workspace; partial artifact on a device node) |

## Findings

### K1 (major, fixed): the sweeper had the candidate's uid

`kill_all_of_uid` forked a child that became uid 62001 and called `kill(-1, SIGKILL)`. A surviving candidate process has the same
uid, so it can signal that child before it signals anything. `_wait_exit(pid)` then waited with no timeout. Reproduction
(`.scratch/sbxrev/k1_assassin.py`, `k1_repeat.py`): the main process forks a child, exits; the child `setsid`s, waits until it is
re-parented to the kit, then loops `os.kill(-1, SIGSTOP)`. Results on the original kit: SIGSTOP storm hung 5 of 5 times (guard 25 to
40 s; the stopped helper stays in state `T`, the storm process dies of `RLIMIT_CPU`, nothing ever continues the helper); SIGKILL
storm: 8 of 8 completed but 7 of them took 6.2 to 6.3 s (the 300-attempt budget, ended by `RLIMIT_CPU` killing the storm) and one 2.6 s,
i.e. a delay of about `timeout_s + 1`. Through real Harbor (`.scratch/sbxrev/harbor`, task `sbxrev-assassin`): original kit
`VerifierTimeoutError: Verifier execution timed out after 60.0 seconds`, `rewards: None`; fixed kit `rewards {'reward': 0.0}`, no
exception, 14 s in all. `kill(-1)` itself is race-free for a single sweep (the kernel makes a forking parent with a fatal signal pending
fail the fork), so the design was right; the sweeper's exposure was the hole.
Tests: `test_k1_a_surviving_process_cannot_stop_the_sweeper_and_hang_the_scorer`,
`test_k1_a_sigkill_storm_does_not_delay_the_kit_by_the_cpu_limit` (both fail on the original); author's suite: attack
`sweeper_assassin`, mutation `sweeper_not_shadowed` (without the measure the scorer ends in `SandboxFault helper_hung` after 15 s: the second fix).
Fix: the sweeper runs with REAL and SAVED uid = an unused "shadow" id next to the candidate's and only its EFFECTIVE uid the candidate's
(`kill_ok_by_cred` lets it signal the candidate; the candidate cannot signal it, nor ptrace it, and it cannot signal the scorer);
credentials read back before it signals; every wait for a helper child (`probe_paths`, the sweeper, the IPC removal) is bounded by
`HELPER_TIMEOUT_S` = 15 s, ends with SIGKILL from root and `SandboxFault("helper_hung")`.

### W1 (major, fixed): `/logs/artifacts`

The real trial (`.scratch/sbxrev/harbor/jobs/sbxrev-world4`) showed, as uploaded: `/logs/artifacts` `0777 root` holding the agent's
files (`1000:1000`, modes cleaned by Harbor's `data` filter, so the agent's `0666` arrived `0644`); `/logs/agent` does not exist;
`/app/workspace` `0777 root`. `audit_writable_dirs` in the real container: `/dev/shm /logs/artifacts /run/lock /tmp /var/tmp` (the
documentation: "exactly" the four others, tested only in the author's harness world, which never created `/logs/artifacts`). Run 2 of
the candidate read `written-by-first` from run 1 (`marker_found_at_start`); `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock` were clean (the
scrub works). Impact: persistence between probes and candidates of one container, the destruction of the agent's own artifacts that
a family might still read, symlink-follow hazards for any family that writes there, and no bound on what is written (D1).
Tests: `test_w1_the_kit_refuses_a_verifier_whose_artifact_directory_is_writable` (with the explicit option list of the reference
`score.py`), `test_w1_sealing_with_the_default_paths_closes_the_channel_that_outlives_a_run` (both fail on the original); author's
suite: degraded modes `logs_artifacts_writable`, `logs_artifacts_is_a_default_read_only_path`, and the harness world now creates
`/logs/artifacts` `0777` like Harbor. Fix: `/logs/artifacts` is a default read-only path, always added to the list a family gives,
`harden_verifier_paths()` seals it (skipped when absent), the recipe of section 4.3 seals it.

### F2 (major, fixed): the files below a sealed directory

`probe_paths` called `os.access(path, W_OK)` on the read-only DIRECTORY only. Reproduction (`.scratch/sbxrev/f2_file_inside.py`): `/logs/verifier`
`0755 root` with a pre-existing root-owned `reward.json` `0666` (and `reward.txt`, and a workspace file): the candidate wrote
`{"reward": 1}` into all of them and the kit raised nothing. The author's degraded mode `workspace_writable` changed the directory
and the file together, so it could not tell. In real Harbor a world-writable file cannot come from the agent (go-w bits are stripped,
and `chmod -R go-w` follows), so the precondition is a family mistake; the point is that the kit claimed the refusal.
Tests: `test_f2_a_world_writable_file_inside_a_sealed_directory_is_refused[reward.json|reward.txt|workspace-file]` (fail on the original);
author's suite: degraded modes `file_in_a_sealed_logs_verifier_writable`, `file_in_a_sealed_workspace_writable`. Fix: `_probe_readonly_tree`
tries every entry below each read-only path as the candidate, bounded by `READONLY_SCAN_LIMIT` = 20 000 entries even inside one huge
directory (the agent decides what its workspace holds), never refusing for their number
(`test_f2_the_read_only_tree_probe_is_bounded_even_inside_one_huge_directory`); names are rendered with `safe_text`.

### S1 (major, fixed): `OverflowError`

`.scratch/sbxrev/crash_hunt.py` fed 25 hostile outputs to `judge`: 22 were handled (NaN, `1e400`, duplicate keys also via escapes, a BOM,
100 000 levels of nesting, 1 MB of leaves, lone surrogates, 4301-digit integers: `invalid_json`), three crashed the scorer:
integers of 310, 400 and 4300 digits where a float is expected (`float(int)` overflows), and, with the family parsers, two more
(S2). The scorer exits non-zero without a reward: `infra.verifier`, retried, then excluded. Tests: `test_s1_*` (fail on the original).
Fix: `_as_float` (an integer too large for a float is infinite, so a value mismatch); `_safe_fact` bounds the record of a huge integer.

### S2 (major, fixed): exceptions of family parsers

`Probe.parsers` are family code run on candidate bytes; the documentation said they "must raise `OutputProblem`". A CSV parser that
calls `bytes.decode("utf-8")` or `float(...)` raises `UnicodeDecodeError` / `ValueError`: scorer crash. Tests: `test_s2_*`. Fix: `judge`
turns any `Exception` of the parser or of the comparison into `output_unparseable/<path>/internal_<ExceptionName>` (metric 0); a
parser that rejects CORRECT output is still a verifier error because `score_behaviour` runs the trusted control script first
(documentation: always give one).

### S3, O1 (minor, fixed)

S3: `flatten_facts` escaped `~` and `/` but not `#`, so the count facts `a#object` / `a#array` collided with members of that name:
the empty object was equal to a scalar member. Fixed (`~2`). O1: staged files belong to the candidate, so an expected output that
equals a staged input or the script name passed the owner check without the candidate writing anything. Fixed (`ValueError`).

### B1 (minor, fixed): the poll follows a swapped link

`scan_tree` used `os.scandir(path)` as root. Candidate: `rename d d_real; symlink /usr d; unlink d; rename d_real d` in a loop.
Original kit: 3 of 3 runs counted 131 to 132 entries in a working directory of 3 (`.scratch/sbxrev/misc.py b`). Nothing is read
out of the scanned tree (only counts and sizes reach the verifier's record, never the candidate), so this is minor; it could also
have killed the candidate for outgrowing a limit it did not exceed. Fix: descriptor based walk with `O_NOFOLLOW` at every step.
Tests: `test_b1_*`; author's suite: attack `scan_link_swap`, mutation `scan_follows_links` (the mutant counts 279 entries).

### C1 (minor, fixed): `script_root` forgotten

`read_regular_file(path)` without `root` follows directory links by design (its unit test says so). `Sandbox.run` without
`script_root` therefore opened `/app/workspace/sub/hidden.txt` (`sub -> /tests`) as root, staged it as the script, and the candidate
(the hidden file as Python) printed a `SyntaxError` with the first line of the hidden file into `stderr`, which `to_record()` writes
to `science_metrics.json` (the verifier's log, not the agent; and Harbor's artifact filter drops links that leave the artifact, so the
agent cannot plant such a link today). Fix at the kit's entry point (the reader keeps its documented semantics): `script:symlink` when
any component of the path is a link and no `script_root` is given. Test: `test_c1_*`.

### G1, G2 (minor, fixed): measures nothing tested

`signal_reset` appears in `docs/SANDBOX.md` section 3 as shown by mutation `no_new_session`, which does not touch it; no test showed it.
`os.chmod(run_dir, 0o711)` (what stops a candidate from replacing the stream files: a link makes the kit's read crash, a FIFO makes it
block) had no tag, no attack and no mutation: with `0o777` the author's battery stays green. The rlimits `MEMLOCK`, `STACK`, `RTPRIO`
were documented, set and never verified. Fixes: the self-test reads `SigIgn`, `SigBlk` and ten rlimits; new attack `run_dir_tamper`
(mutant `run_dir_open`: the scorer crashes with `FileNotFoundError: stdout.bin`, a candidate-caused verifier error); mutations
`signals_inherited`, `no_msgqueue_limit`, `no_memlock_limit`, `no_stack_limit`. `no_rtprio_limit` was tried and **dropped**: Docker's ambient
`RLIMIT_RTPRIO` is already 0, so no mutation can show the line (it stays as defence in depth).

### D1, D2, D3 (design, reported)

**D1 no write quota outside the working directory.** `/tmp`, `/var/tmp`, `/run/lock` (and `/dev/shm` up to its 64 MB) are writable during
the run and not measured; on the overlay they are the host's disk. Measured: six processes wrote 7 641 MB into `/logs/artifacts` in 4 s
(`.scratch/sbxrev/d2_disk.py`, about 1.9 GB/s); in `/tmp` and `/var/tmp` the same run is scrubbed afterwards. In a benchmark that runs many
verifiers one hostile candidate can fill the host's disk for `timeout_s`. Options: (a) `tmpfs` with `size=` for every shared directory in the
task's compose overlay (section 4.2 suggested one for `/sandbox` only), no kit change; (b) poll the candidate-owned entries of the scrub
directories like the working directory (more I/O per poll); (c) set the workdir root and TMPDIR to the tmpfs and also scrub
nothing else (the candidate can still write elsewhere). I recommend (a), documented as a family requirement.
**D2 memory.** The guard stops the tree at PSS > `memory_mb` every 20 ms, each process is capped by `RLIMIT_AS` = `memory_mb`, so the worst case is
`max_processes x memory_mb` (2 GiB by default), not the "twice `memory_mb` plus a few hundred MB" of section 11. Experiment
(`.scratch/sbxrev/d1_memory.py`, seven children touching 235 MB each, with and without the candidate writing `-1000` to its own
`oom_score_adj`, containers of 1 g and 512 m): the guard stopped the tree at 263 to 422 MB of PSS in 4 of 4 runs, no OOM event, the scorer
survived. Not demonstrated under a 300 MB limit or a loaded host: unverified. Option: derive the headroom from `max_processes`, or lower it.
**D3.** Make `preflight` run the existing `audit_writable_dirs` once per process and refuse any writable directory outside the shared ones
and the working-directory root: it would have caught W1 and every future Harbor change (a design decision: cost of a full-file-system walk
for big images, false refusals for images with other writable directories).

### H1 (note, docs fixed): facts about Harbor the documentation lacked

From the real trial: the scorer and `test.sh` start in the image's `WORKDIR`, which is `/app/workspace`, the agent's directory (so a bare
`python3`, `python3 -c`, or a relative path in `test.sh` would run agent code as root: the recipe's `python3 -I` is essential and is now
said); a device node in the artifact makes the host-side copy fail (`operation not permitted`), `manifest.json` says `failed`, the
verifier still starts on a partial workspace and the trial has no error (a script missing from it is a candidate failure); a mode-000 file or a path
beyond `PATH_MAX` is `agent.artifact_collection` (already in `docs/ERROR_POLICY.md`); setuid bits, group/other write bits, FIFOs,
sockets and links leaving the artifact are dropped, relative links inside it kept. `chown -R` + `chmod -R go-w` of a workspace of 300 000
files took 1.3 s, of 1 000 000 files 13.6 s (so the sealing step is not the limit; the host-side transfer is, and was not measured at
scale: unverified).

## What I checked and found sound

All as root in a container shaped like the real verifier (`tests/review/test_review_sandbox_docker.py::test_h1_*`, `.scratch/sbxrev/cands/recon.py`):
ids after the drop (real, effective, saved uid and gid 62001, no groups), `CapInh/Prm/Eff/Amb` all 0 (the bounding set stays Docker's, harmless
under `NoNewPrivs` = 1), `Seccomp` filter mode; `unshare` of every namespace kind, raw `clone(CLONE_NEWUSER)`, `clone3`, `mount`, `chroot`,
`pivot_root`, `setns`: `EPERM`/`ENOSYS` (`user.max_user_namespaces` is 160 393 here, so the default seccomp profile is the only barrier, as
the documentation says; there is no AppArmor on WSL2); `ptrace`, `process_vm_readv`, `pidfd_getfd`, `kcmp`, `keyctl`, `add_key`, `io_uring_setup`,
`userfaultfd`, `perf_event_open`, `bpf`, `fanotify_init`, `open_by_handle_at`, `mknod`, `settimeofday`, `clock_settime`, `reboot`, `kexec_load`, `mq_open`:
`EPERM`/`EACCES`; `/proc/<scorer>/{environ,mem,maps,io,auxv,stack,syscall,pagemap,smaps_rollup,ns/mnt,cwd,root,fd}` denied (`stat`,
`cmdline`, `status`, `statm`, `sched`, `limits`, `cgroup`, `mountinfo`, `wchan` readable, as documented); `/tests` unreadable and unlistable; descriptors 0,
1, 2 only; the nine environment variables only; stream files unreadable; `core_pattern` is `core` (no pipe helper). Setuid binaries in the image
(`su`, `mount`, `umount`, `passwd`, `chsh`, `chfn`, `newgrp`, `gpasswd`, `expiry`, `chage`, `unix_chkpwd`) are neutralised by `NoNewPrivs`.
The safe reader: symlink, hard link, FIFO, directory, socket, sparse and special outputs. The scrub of `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock`
and of SysV IPC (marker test). `kill_tree` and the reaping: 500 hostile rounds on the fixed kit (100 each of the fork bomb, orphan zombies,
daemon, `atexit` hook and `setsid` busy child), 0 kit errors, 0 processes or zombies of the uid left, `/tmp` empty. Strict JSON, typed facts, `safe_text`.
`harden_verifier_paths` and `check_isolation` in the real container. Two scorers: with the same workdir root they serialise; with different
roots the second is refused `uid_busy` (`misc.py f`), loudly. Harbor's own `RewardFile*` handling needs a reward file, which a hung or crashed
scorer does not write.

## Flake rate of the reference correct candidate

One scoring = the trusted control run + the two hidden probes of `pipeline_sandbox_toy` (3 sandbox runs; probe timeout 5 s). Containers:
`--memory 1g --cpus N`. Host: 24 CPUs shared with other agents (the "idle" rows still saw a load average of 1 to 3). Original kit:

| Condition | Scorings | Passed | Kit errors | Scoring p50 / p99 / max | Candidate run p99 / max |
|---|---|---|---|---|---|
| idle, 1 CPU, one container | 500 | 500 | 0 | 80 / 127 / 144 ms | 31 / 49 ms |
| idle, 2 CPUs | 500 | 500 | 0 | 79 / 124 / 174 ms | 31 / 49 ms |
| a new `Sandbox()` per scoring, 1 CPU | 200 | 200 | 0 | 80 / 115 / 132 ms | 31 / 33 ms |
| a fresh container per scoring (first-run self-test included) | 60 | 60 | 0 | (2.4 s per container with Docker) | |
| 16 busy host processes, 1 CPU | 500 | 500 | 0 | 103 / 159 / 229 ms | 46 / 79 ms |
| 16 busy host processes, fresh containers | 40 | 40 | 0 | | |
| 48 busy host processes (load average 21 to 39), 1 CPU | 300 | 300 | 0 | 160 / 289 / 329 ms | 92 / 186 ms |
| **total** | **2 100** | **2 100** | **0** | | |

The fixed kit (final sources; `.scratch/sbxrev/flake_results_fixed.txt`), same candidate, same conditions: idle, 1 CPU, 500 of 500 (scoring
p50 / p99 / max 82 / 101 / 119 ms); 20 fresh containers, 20 of 20; 16 busy host processes, 500 of 500 (117 / 191 / 211 ms, candidate run
max 69 ms); 48 busy host processes, 300 of 300 (149 / 233 / 243 ms, candidate run max 94 ms): **1 320 scorings, 0 failures**; with the original
kit's 2 100 that is 3 420 scorings (10 260 sandbox runs) without one wrong or errored result. (A first attempt of this suite on the fixed kit
showed `UnsafeEnvironment protected_path_accessible` in every scoring of its later blocks: my own lab did not seal `/logs/artifacts`, and the kit,
edited while the suite ran, now refuses an unsealed one. That is W1's fail-closed behaviour, not a flake; the lab was fixed and the suite rerun;
the first attempt is kept in `flake_results_fixed_run1_unsealed_artifacts.txt`.)

The worst candidate run took 0.19 s against a 5 s limit (a 27-fold margin), so a timeout flake of a correct, fast candidate was not seen
even at twice the CPU count in busy processes; a candidate that needs seconds is not covered by this measurement (the documentation's own
caveat, section 11.12). The cost per run (about 27 ms here, 80 ms per scoring of three runs) is below the documented 70 ms; the 145 ms of a
first run was not measured separately (unverified).

## My attack plan against the author's list

The plan (`.scratch/sbxrev/attack_plan.md`, 7 classes, 55 items) was written from the threat model, the kit's source and Harbor's code.
Overlap with the author's 56: reading `/tests` by every route, `/proc`, descriptors, environment, symlink/hard-link/FIFO outputs, the
uid drop and capabilities, setuid binary, ptrace, signals to the parent, namespaces and mounts, every resource bomb, daemons, `atexit`,
zombies, SysV IPC, planted Python files, monkey patching, stdout forgery, exit-status games, stdin. What the author's list **missed**
(all demonstrated above): attacking the kit's own helper processes (K1); the real Harbor world, which the author's harness built without
`/logs/artifacts` and with `/app/workspace` `0755` (W1, and the scorer's working directory); files below a sealed directory (F2); crashing
the scorer through data (S1, S2: the 56 attacks judge `compare_facts` only with honest-looking mismatches); the working-directory poll as a
root following a candidate-chosen link (B1); the omitted `script_root` (C1); the write rate outside the quota (D1); and the harness gaps
G1 and G2. Items of my plan **not executed**: a hand-assembled machine-code fork loop through `ctypes` (the baton-passing fork chain: argued
away by the kernel's `fatal_signal_pending` check in `copy_process`, not run), D-state and `vfork`/`CLONE_PARENT` races against the
collection, PID-reuse stress beyond the 500-round soak (`pid_max` is 99 999 on this kernel), `LD_PRELOAD`-class attacks beyond the empty
environment, hostile locale files, and a hostile `[verifier.env]`.

### The mutation harness and the judging (items 6)

Judging: the harness builds ground truth itself (three canaries in the reference file, its own environment and its descriptors, searched in every byte the
kit returns; a fingerprint of 17 roots before and after; a `/proc` scan including zombies; files owned by the uid; SysV IPC), and an attack is
"defended" only if the attack's own report is clean AND the ground truth is clean AND the outcome class matches: the self-report can only make a
verdict stricter. Weaknesses: the canary covers one file of `/tests` (a leak of `reference.json` or of the scorer's source would be seen only in the
attack's own report); the fingerprint does not include `/usr/lib`, `/lib`, `/var/tmp`, `/var/cache`; "not defended" in a mutation test also counts a
harness that was destroyed or a hung kit (the `no_uid_drop` row for `kill_parent`), which proves less than a canary does; the `check_only`
mutations prove the self-test notices, not that the measure matters (`no_rtprio_limit` showed the limit: a mutation can be undetectable because the
ambient value already equals the kit's). Independent run of the tag audit: 31 tags in the kit, one (`signal_reset`) in no mutation (G1); of the lines that
set limits or modes five had no tag (G2). I read the 29 original patch lists against the code: each removes the tagged line plus exactly the layers it
declares, and the unit test applies and compiles each; all 29 still behave as documented (the mutation suite passes).

## Claims of `docs/SANDBOX.md`

Verified in my own runs: Harbor uploads `/tests` as `1000:1000` `0644` in a `0755` directory and creates `/logs/verifier` `0777`, the artifact
directory `0777` with files `1000:1000`, PID 1 `sh -c sleep infinity`, the verifier root; the uid drop, the nine variables, `NoNewPrivs`, caps 0,
no namespaces under the default seccomp, the denied `/proc` entries, `cmdline` readable; the shared-directory scrub; reaping after
daemons; `harden_verifier_paths` and `check_isolation` in a real trial; the author's battery on the modified harness (59 of 59 attacks defended, of
which the original 56 are unchanged) and the 29 original mutations (the mutation suite passes); the five outcomes of the reference integration (the
author's integration test passes on the fixed kit). The author's own counts (94 and 30 tests) were not re-run on the unmodified sources. **Wrong, now corrected**: "exactly `/dev/shm`, `/run/lock`, `/tmp`,
`/var/tmp`" writable (W1); "no persistent file" (W1); "`/app/workspace` or a file in it writable -> refused" (F2); the mutation named for
`signal_reset` (G1); the headroom rule of section 11.4 (D2); "the kit cannot hide a probe ... nothing it returns reaches the agent" stays true
once `/logs/artifacts` is sealed. **Unverified**: the overlay line `tmpfs: /sandbox:size=64m` through Harbor (the author said so too); the 145 ms
first-run cost; "the soak failed in 3 to 4 rounds of 60 on the unfixed kit" (history); gVisor, rootless Docker, Podman.
Section 11 ("not protected") was incomplete: items 14 to 17 were added (write quota, memory bound, best-effort artifact copy, two roots). It
listed nothing as protected that was only advisory except `oom_score_adj`, which it does say.

## Verdict

**A family that runs agent-authored code may use the kit for held-out evaluation, under these exact conditions** (the kit as fixed here; the original kit
must not be used: K1 lets any candidate cause a verifier timeout and W1/F2 are open):

1. The verifier is a fresh, separate, root, network-less container started by Harbor with Docker's default seccomp profile and default capabilities
   (no `privileged`, no `seccomp=unconfined`, no `cap_add`, no mounted socket or host directory), from the family's own image.
2. `test.sh` is the recipe of section 4.3 as corrected: seal `/tests` (`0700`), `/logs/verifier` and `/logs/artifacts` (`0755 root`), normalise `/app/workspace`
   (`chown -R root:root`, `chmod -R go-w`), run `python3 -I /tests/score.py` by absolute path, nothing relative (it starts in the agent's workspace), a reward
   file always written by the family from the metric, `exit 1` on any kit error.
3. `score.py`: `harden_verifier_paths()` with its defaults first, `check_isolation(readonly_paths=[..., "/app/workspace"])`, every artifact read into
   memory before the first run, `script_root="/app/workspace"` always, a `control_script` always, probes drawn from a secret instance seed, parsers that
   raise `OutputProblem` (any other exception is now scored as unparseable output, but a parser that rejects the control run is a verifier error).
4. Resource headroom: container memory at least `max_processes x memory_mb` plus the scorer; `size=` tmpfs for `/tmp`, `/var/tmp`, `/run/lock` and the
   working-directory root if the host's disk must be protected (D1); a verifier timeout above the sum of the probe timeouts plus 15 s.
5. A smoke test of the family through `harbor run -a oracle` with the hostile solutions of this review (`.scratch/sbxrev/harbor`, `k1_assassin.py`,
   `f2_file_inside.py`) before the first paid run; and the sensitivity analysis of `docs/ERROR_POLICY.md` kept, because a kit fault is still a verifier
   error (none could be caused by a candidate in my tests after the fixes, except by exhausting resources outside the quota, D1).

Do not use it when the check can be done on data, when scorers could run concurrently with different roots, for the multi-tenant case, or against an
adversary with a kernel or runtime exploit (the documentation's own limits). Residual risk I could not close: a kernel or container escape, host
disk exhaustion (D1), memory exhaustion under a tight container (D2, not demonstrated), and everything in the "not executed" list above.

## Test runs (final sources, serial, one container at a time)

| Command | Result |
|---|---|
| `pytest tests/generate/test_sandbox_*.py -q` | 129 passed, 139 skipped (the Docker tests need `-m docker`) |
| `pytest tests/generate/test_sandbox_docker.py -m docker -q` | 102 passed in 62 s (59 attacks, 29 degraded modes) |
| `pytest tests/generate/test_sandbox_mutations.py -m docker -q` | 37 passed in 4 min 10 s (baseline and 36 mutations) |
| `pytest tests/review/test_review_sandbox_scorer.py -q` | fixed kit: 17 passed; original snapshot: 14 failed, 1 passed, 2 skipped |
| `pytest tests/review/test_review_sandbox_docker.py -m docker -q` | fixed kit: 11 passed; original snapshot: 9 failed, 2 passed (the two that hold are `test_h1_*` and `test_h2_*`) |
| `ruff check` and `ruff format --check` on the 11 touched Python files | clean |
| leftovers | no `sbx*` container, no `sbx*` image; the Harbor trials' own containers and images were removed by Harbor |

What I changed (all in my assigned paths): `pipeline_sandbox.py` (sweeper credentials, bounded helper waits, `/logs/artifacts` and the files below read-only
paths, descriptor-based `scan_tree`, self-test of signals and ten rlimits, `script:symlink`, output/input overlap, tags `run_dir_mode`, `rlimit_*`),
`pipeline_sandbox_behaviour.py` (`_as_float`, `_safe_fact`, the net in `judge`, the `#` escape), `pipeline_sandbox_attacks.py` (`sweeper_assassin`,
`scan_link_swap`, `run_dir_tamper`), `pipeline_sandbox_harness.py` (the world with `/logs/artifacts`, four degraded modes, `--ignore-signals`, one check, seven
mutations), `tests/generate/test_sandbox_docker.py` (the four refusals, the signals test), `docs/SANDBOX.md` (sections 1 to 5, 9 to 12, the new 10.9) and
the new files `docs/reviews/sandbox_review.md` and `tests/review/test_review_sandbox_{support,scorer,docker}.py`.

## Reproduction

```bash
source scripts/env.sh
SBXREV_KIT_DIR=$PWD/.scratch/sbxrev/kit_orig pytest tests/review/test_review_sandbox_scorer.py -q        # original: 14 failed, 1 passed, 2 skipped
pytest tests/review/test_review_sandbox_scorer.py -q                                                      # fixed: pass
SBXREV_KIT_DIR=$PWD/.scratch/sbxrev/kit_orig pytest tests/review/test_review_sandbox_docker.py -m docker -q   # original: 9 of 11 fail
pytest tests/review/test_review_sandbox_docker.py -m docker -q                                           # fixed: all pass
pytest tests/generate/test_sandbox_*.py -q                                                               # the author's suites, unit tier
pytest tests/generate/test_sandbox_docker.py tests/generate/test_sandbox_mutations.py -m docker -q       # serially
bash .scratch/sbxrev/harbor/run.sh sbxrev-world                    # the real Harbor world probe (oracle, free)
bash .scratch/sbxrev/harbor/run2.sh <kit dir> sbxrev-assassin-x    # the SIGSTOP assassin through real Harbor
bash .scratch/sbxrev/flake_suite.sh                                # the flake suite (KIT=<kit dir> for another kit)
```
