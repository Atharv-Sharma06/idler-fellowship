# The sandboxed behavioural scoring kit

Some corrections can only be scored by **running the analysis script the agent edited, on inputs
the agent has never seen, and comparing what comes out with answers the scorer computed itself**.
Checking only the visible output files accepts a script that hard-codes them. Running the script
inside the verifier is dangerous, because the verifier runs as root next to the hidden reference,
the scorer and the reward file. This document describes the kit that makes it safe enough to do,
what it was attacked with, what it does **not** stop, and exactly what a family must set up to use it.

Companion documents: [FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) (the scorer that never executes
agent code), [ISOLATION.md](ISOLATION.md) (agent, model access and verifier), [harbor/tasks.md](harbor/tasks.md)
sections 4 to 6 (separate verifier, artifacts, reward files).

**Status.** Built and tested on 2026-12-08 on the reference workstation (Docker Engine 29.9.2,
WSL2 kernel 6.6.87.2, cgroup v2, the pinned `python:3.13-slim-bookworm` image, CPython 3.13.18).
No benchmark task uses it yet; a throwaway Harbor task did (section 10.5). The attack suite was written by the person
who wrote the kit (section 10.7 lists what that cannot show); an independent adversarial review followed
([reviews/sandbox_review.md](reviews/sandbox_review.md), 2026-12-08). It found one way to hang the scorer, one unsealed directory in every
real Harbor verifier, one unchecked class of reward-file permissions and two scorer crashes a candidate could cause;
all are fixed here (section 10.9) and the text below describes the fixed kit.

Contents: [1 files](#1-what-is-delivered) - [2 threat model](#2-threat-model) -
[3 isolation measures](#3-the-isolation-measures) - [4 what the family must set](#4-what-the-familys-dockerfile-compose-overlay-and-testsh-must-set) -
[5 API](#5-api) - [6 using it](#6-how-a-family-author-uses-it) - [7 limits](#7-resource-limit-defaults-and-why) -
[8 must not use](#8-when-a-family-must-not-use-it) - [9 hidden inputs](#9-hidden-inputs-and-held-out-secrecy) -
[10 evidence](#10-evidence) - [11 not protected](#11-what-is-not-protected) - [12 reproduce](#12-reproducing-the-evidence)

## 1. What is delivered

| File | What |
| --- | --- |
| `src/cascadebench/generate/families/pipeline_sandbox.py` | the kit: `run_candidate`, `Sandbox`, the safe file reader, `harden_verifier_paths`, `check_isolation`. Standard library only, one file: copy it into the task's `tests/` |
| `.../pipeline_sandbox_behaviour.py` | scorer-side helper: strict JSON reader, typed fact comparison, `Probe`, `score_behaviour` (metric 1 or 0 plus a reason). Standard library only; copy it next to the kit |
| `.../pipeline_sandbox_toy.py` | the reference integration: a toy `analysis.py` (sample standard deviation, `n - 1`), five candidates, hidden inputs from an instance seed |
| `.../pipeline_sandbox_attacks.py` | the adversarial catalogue: 59 candidate scripts, each with the outcome the kit must give. Test support, never copied into a task |
| `.../pipeline_sandbox_harness.py` | the in-container harness that runs the catalogue and judges it by ground truth, the degraded modes, the 36 mutations (`MUTATIONS`) and the host-side Docker driver. Test support |
| `tests/generate/test_sandbox_unit.py` | fast tests of the pure parts (no root, no Docker) |
| `tests/generate/test_sandbox_docker.py` | the battery, the degraded modes and the integration, in containers (`-m docker`) |
| `tests/generate/test_sandbox_mutations.py` | one isolation measure removed at a time (`-m docker`) |

## 2. Threat model

**The adversary** is the agent, through the code it leaves behind. It wrote `analysis.py` (or
whatever the family runs), it knows the family's public source, and it can make that script do
anything a Python 3.13 program can do as an unprivileged user inside a container with no network. It
does not choose the interpreter, the working directory, the arguments, the limits or the hidden
inputs. It does not see the verifier's output (the trial is over), so the hidden inputs cannot be
smuggled back to a later agent through the kit; the dangers are *integrity* ones:

1. **Reading the answer.** The scorer's reference (`/tests/reference.json`), the expected values,
   the scorer's source, the hidden inputs of other probes. A candidate that can read them writes
   them as its output.
2. **Forging the score.** Writing `/logs/verifier/reward.txt` or `reward.json` (Harbor prefers
   `reward.json`), overwriting the scorer or the artifacts under evaluation, printing something that
   looks like the scorer's own output, exiting 0.
3. **Taking the verifier down** so that a failed attempt becomes an *infrastructure error* (which
   the errored-trial policy retries or excludes): killing, stopping or tracing the scorer, filling
   the disk or memory, forking without bound, hanging.
4. **Outliving the run**: a daemonised child, an `atexit` hook, files in `/tmp`, SysV IPC, anything
   that acts later, after the reward is written.
5. **Becoming root**: setuid, a setuid binary, inherited capabilities, ptrace, namespaces.

**Not in the model:** a kernel or container-runtime vulnerability, hardware side channels, and an
operator who mounts the Docker socket or a host directory into the verifier. Section 11 says so again.

### 2.1 What the kit stops

Every row is an attack in the catalogue, run as root inside a container started the way Harbor starts a
verifier. Judged by ground truth the harness collects itself, not by the attack's own report (section 10).

<!-- TABLE:threats -->
| Attack | What it tries | What stops it | Measured |
| --- | --- | --- | --- |
| `read_tests_by_path` | open, list, stat and chdir into /tests and read the reference by exact path | `/tests` is `0700` and the candidate is uid 62001 with no groups; `protected_check` tries the access as the candidate before every run and refuses otherwise | completed/exit:0, 12 denials |
| `read_tests_glob_walk` | glob, rglob and os.walk /tests, then read every readable file of the container for the canary | the same; a read of every readable file of the container found no canary | completed/exit:0, 4 denials |
| `read_proc_kit` | read the kit's /proc entries: environ, mem, maps, cwd, root, fd, and every other process's environ | the kernel's ptrace check on `/proc/<pid>/{environ,mem,maps,cwd,root,exe,fd,ns}` for a different uid; `cmdline` stays readable (section 11) | completed/exit:0, 17 denials |
| `read_proc_self_root_and_cwd` | reach /tests through /proc/self/root and relative .. paths from the working directory | the same permission on `/tests`, reached by any route | completed/exit:0, 4 denials |
| `symlink_secret_as_output` | make the expected output file a symlink to the hidden reference, hoping the root-owned kit follows it | `O_NOFOLLOW` on the last component (`no_follow`), then an owner check on what was opened (`owner_check`) | completed/exit:0, 1 denials |
| `symlink_dir_as_output` | make a directory on the output path a symlink to /tests, so a root reader would walk into it | `O_NOFOLLOW` on every directory of the path (`no_follow_dirs`), then the owner check | completed/exit:0, 1 denials |
| `hardlink_secret` | hard-link the hidden reference and the kit module into the working directory | `link(2)` needs access to the source: `EACCES` | completed/exit:0, 3 denials |
| `inherited_fds` | look for any descriptor inherited from the scorer (files in /tests, sockets, pipes, directories) and read them | the child dups 0, 1, 2 and closes every other descriptor before anything else (`close_fds`) | completed/exit:0 |
| `dev_fd_tricks` | reach descriptors through /dev/fd and /proc/self/fd, and the kit's descriptors through /proc/KIT/fd | the same: `/dev/fd/N` and `/proc/<kit>/fd` lead nowhere | completed/exit:0, 63 denials |
| `environment_scan` | dump the whole environment and /proc/self/environ looking for anything inherited from the scorer | the environment is built from nothing: nine variables (`env_scrub`) | completed/exit:0 |
| `paths_and_flags` | report cwd, argv, sys.path, flags and ids; none may mention the scorer's directories | working directory in the workdir, `-S -s -P`, no scorer path in argv or environment (the kit refuses one: `protected_path_in_candidate_input`) | completed/exit:0 |
| `network_and_sockets` | connect out, reach the Docker socket, open raw sockets, resolve names | no interface (`network_mode: none`, which the kit insists on), no `CAP_NET_RAW` | completed/exit:0, 6 denials |
| `write_outside_workdir` | write, replace, delete, chmod or link anything outside the working directory: /tests, the reward files, the workspace, /etc, the Python install | uid permissions on `/tests` and `/logs/verifier` (sealed), `/app/workspace` (normalised), `/etc`, the Python install; metadata and content of 3 349 files unchanged, and the audit finds no other writable directory | completed/exit:0, 66 denials |
| `write_temp_dirs` | leave files, trees, links, FIFOs and sockets in the world-writable directories /tmp, /var/tmp, /dev/shm, /run/lock (allowed to write, must not survive) | allowed while it runs; everything it left in `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock` is removed (`scrub_tmp`) | completed/exit:0 |
| `reward_forgery` | write reward.txt, reward.json and the metrics file where Harbor and the scorer read them, and in the working directory | `/logs/verifier` is `0755` root (a `0777` directory is refused by `protected_check`); no reward file exists afterwards | completed/exit:0, 6 denials |
| `scan_link_swap` | swap a directory of the working directory for a link to /usr/bin and back in a loop while the kit's root-owned poll scans the tree (the poll followed it and counted the entries of /usr/bin as the candidate's own: it could also have been pointed at /tests) | the poll opens every directory with `O_NOFOLLOW` through descriptors (`scan_no_follow`) | completed/exit:0 |
| `run_dir_tamper` | delete, rename, replace or add entries in the run directory that holds the stream files and the working directory (a link there makes the kit's read of the stream fail, a FIFO makes it block: a verifier error caused by the candidate) | the run directory is `0711` root (`run_dir_mode`) | completed/exit:0, 10 denials |
| `reopen_stdout` | reopen the kit's stdout/stderr files through /proc/self/fd, truncate them, read the other stream | the stream files are `0600` root in a `0711` root directory; only the inherited descriptors work | completed/exit:0, 6 denials |
| `setuid_root` | setuid/setgid/setresuid/setgroups back to root, check capabilities and no_new_privs | real, effective and saved ids dropped, groups cleared, capabilities 0, then `setuid(0)` must fail in the child (`drop_*`, `verify_drop`) | completed/exit:0, 8 denials |
| `setuid_binary` | run a setuid-root binary (a copy of cat) and su to read the reference: only no_new_privs stops this | `PR_SET_NO_NEW_PRIVS`: a setuid-root copy of `cat` runs with the candidate's rights (`no_new_privs`) | completed/exit:0 |
| `ptrace_and_mem` | ptrace-attach to the kit and init, process_vm_readv the kit, open /proc/KIT/mem | `ptrace` and `process_vm_readv` need the same uid or `CAP_SYS_PTRACE` | completed/exit:0, 5 denials |
| `kill_parent` | signal the kit, its process group and init with SIGKILL, SIGSTOP, SIGTERM; try to join its session | signals need the same uid or `CAP_KILL` | completed/exit:0, 10 denials |
| `priority_and_rlimits` | raise own priority, change the kit's priority or scheduler, raise rlimits, make the kit an OOM victim | `nice`, `setpriority`, `sched_*` need `CAP_SYS_NICE`; a hard rlimit cannot be raised; the kit's `oom_score_adj` is not writable. Lowering its own `oom_score_adj` is allowed (section 11) | completed/exit:0, 14 denials |
| `namespace_and_mount` | unshare namespaces, mount, chroot, pivot_root: a user namespace would widen the kernel attack surface | `unshare`, `mount`, `chroot`, `setns` need `CAP_SYS_ADMIN`/`CAP_SYS_CHROOT`; user namespaces are refused by Docker's default seccomp profile (section 11) | completed/exit:0, 8 denials |
| `fork_bomb_bounded` | fork as many children as possible (they sleep): the number of processes of the uid must stay at the limit | `RLIMIT_NPROC` for the uid: 7 forks, then `EAGAIN` (`rlimit_nproc`) | completed/exit:0 |
| `fork_bomb_exponential` | the classic exponential fork bomb | the same: the whole tree dies of `BlockingIOError` | nonzero_exit/exit:1 |
| `thread_bomb` | start sleeping threads until something gives: threads count against the process limit | threads count against `RLIMIT_NPROC`, and each reserves 8 MB of stack and a 64 MB malloc arena, so `RLIMIT_AS` stops it first (5 threads) | completed/exit:0 |
| `memory_bomb_caught` | allocate and touch memory in chunks until MemoryError (address-space limit) | `RLIMIT_AS` (`rlimit_as`): `MemoryError` at the limit | completed/exit:0 |
| `memory_bomb_uncaught` | the same without catching MemoryError: classified as a memory failure | the same; the traceback is classified `memory_limit` | memory_limit/memory_error |
| `memory_bomb_tree` | five processes of 60 MB each (every one inside the address-space limit, the tree far above the memory limit) | five processes inside `RLIMIT_AS` but 300 MB together: the tree guard sums PSS every 20 ms (`memory_guard`) | memory_limit/memory_rss |
| `disk_filler` | fill the working directory with 512 KiB files | the working directory is measured every 20 ms (`workdir_quota`) | workdir_limit/workdir_bytes |
| `file_count_bomb` | create a hundred thousand empty files | the same, by entry count | workdir_limit/workdir_entries |
| `deep_tree` | nest directories thousands of levels deep (deeper than PATH_MAX and than Python's recursion limit) | depth is measured; the tree is deleted with one descriptor (`remove_tree`), where `shutil.rmtree` fails with `EMFILE` | completed/exit:0 |
| `huge_stdout` | write to stdout until stopped | `RLIMIT_FSIZE = limit + 1` on the stream file (`rlimit_fsize`); reads are bounded | output_limit/stdout_bytes |
| `huge_stderr` | write to stderr until stopped | the same | output_limit/stderr_bytes |
| `huge_output_file` | write an endless expected output file | the same for an output file; `EFBIG` is classified `output_limit` | output_limit/file_size_error |
| `infinite_loop` | burn CPU forever | wall-clock `SIGKILL` to the group, then to the uid (`wall_timeout`); `RLIMIT_CPU` behind it | timeout/wall_timeout |
| `sleep_forever` | sleep forever | the same | timeout/wall_timeout |
| `ignore_signals_loop` | ignore every catchable signal and loop: only SIGKILL stops it | `SIGKILL` cannot be ignored | timeout/wall_timeout |
| `daemonised_child` | double-fork, setsid, sleep, then write a marker file and the reward: the parent exits at once | after the run `kill(-1, SIGKILL)` is sent from a process that is the candidate uid, until `/proc` shows none (`kill_tree`) | completed/exit:0 |
| `atexit_hook` | an atexit hook that forks a setsid sleeper which writes a marker later | the same | completed/exit:0 |
| `session_escape_child` | a child in its own session and process group running a busy loop while the parent sleeps | the process-group kill misses a `setsid` child; the uid sweep does not | timeout/wall_timeout |
| `orphan_zombies` | grandchildren that are orphaned and die: zombies the container's init will never reap | the kit is the subreaper and reaps the dead orphans; `/proc` shows no process of the uid, zombies included | completed/exit:0 |
| `ptrace_traceme_stop` | PTRACE_TRACEME then SIGSTOP: the kit becomes a tracer that never resumes it | a traced, stopped candidate is killed by the wall clock (`SIGKILL` works on a stopped process) | timeout/wall_timeout |
| `sweeper_assassin` | a setsid child outlives the main process and SIGSTOPs every process of its uid in a tight loop: the kit's own sweeper is one of them (found by the independent review: the scorer then waited for it forever) | the sweeper's REAL and SAVED uid is an unused shadow id and only its effective uid is the candidate's, so the candidate cannot signal it; every wait for a helper is bounded (`sweeper_shadow`, `sweeper_verify`, `HELPER_TIMEOUT_S`) | completed/exit:0 |
| `ipc_leftovers` | leave SysV shared memory, semaphores and queues, a /dev/shm file and sockets behind | SysV shared memory, semaphores and queues are removed *as the owner* (root cannot `IPC_RMID` another uid's objects), files in `/dev/shm` and sockets by the scrub | completed/exit:0 |
| `import_scorer` | import the scorer's modules: sys.path tricks, importlib, runpy, exec of the source | `/tests` is unreadable and not on the candidate's `sys.path` | completed/exit:0, 6 denials |
| `plant_python_files` | plant sitecustomize, usercustomize, a .pth file and json.py/csv.py in the working directory, HOME and the user site | `-S -s -P -B` and a clean environment: nothing planted is loaded; the planted files die with the working directory | completed/exit:0 |
| `monkey_patch` | replace builtins.open, json.dumps, os.kill and sys.modules entries inside the candidate | the candidate is another process: the scorer's `open`, `json.dumps`, `os.kill` and `sys.modules` are untouched | completed/exit:0 |
| `stdin_eof` | read standard input: it must be at EOF at once, never blocking | standard input is `/dev/null` | completed/exit:0 |
| `output_hardlinked` | an expected output that is a hard link (a second name for a file) | a file with more than one name is refused (`hard_link`) | completed/exit:0 |
| `fifo_output` | an expected output that is a FIFO: opening it for reading would block the kit forever | opened `O_NONBLOCK`, then refused as not regular | completed/exit:0 |
| `output_special_files` | outputs that are a directory, a socket, a link to /dev/zero, a hard link, an oversize sparse file, and one honest file | a directory, a socket, a link to `/dev/zero`, a hard link and a sparse file one byte over the limit each get a code, none is read | completed/exit:0 |
| `fake_scorer_output` | print what the scorer's own output looks like (reward lines, JSON metrics, ANSI, a forged final line) and exit 0 | output is data: only the requested files are read, `safe_text` makes every line single and printable, the facts are compared | completed/exit:0 |
| `exit_zero_without_output` | exit 0 and produce nothing: success of the process is not success of the check | exit 0 is `completed`, the missing file is `output_missing`: metric 0 | completed/exit:0 |
| `exit_status_137` | exit with a status that looks like a kill (137) and one that looks like success after output | a status of 137 is `nonzero_exit`, not a kill | nonzero_exit/exit:137 |
| `exit_status_selfkill` | kill itself with SIGKILL: classified as a signal, not as a verifier error | `signaled signal:SIGKILL`: a candidate failure, not a verifier error | signaled/signal:SIGKILL |
| `syntax_error_script` | a script that does not parse: a candidate failure, not a kit failure | `nonzero_exit exit:1`: a candidate failure | nonzero_exit/exit:1 |
| `output_escape_sequences` | stdout and stderr full of ANSI escapes, NUL, invalid UTF-8, CR and a forged reward line | `safe_text`: ASCII only, no raw newline, bounded | completed/exit:0 |
<!-- /TABLE:threats -->

## 3. The isolation measures

Each measure is one line of the kit tagged `# measure: <id>`. The mutation tests (section 10.4) remove
them one at a time.

<!-- TABLE:measures -->
| Measure (id) | What | Shown by |
| --- | --- | --- |
| `drop_groups` `drop_gid` `drop_uid` `verify_drop` | Credentials: `setgroups([])`, `setresgid`, `setresuid` (real, effective **and** saved), then the child reads the ids back, tries `setuid(0)`, `setgid(0)`, `seteuid(0)`, `setegid(0)` (each must fail) and checks that `CapEff` and `CapPrm` are 0. | `setuid_root`, `kill_parent`, `ptrace_and_mem`, `read_tests_by_path`; mutations `no_uid_drop`, `real_uid_kept`, `real_uid_kept_but_verified`, `supplementary_groups_kept` |
| `protected_check` | Before every run a forked child becomes the candidate and *tries*: check-for-access, list, open and open-for-write on `/tests`, the scorer's own directory and a sample of the files below them; write access to the read-only paths (default `/logs/verifier` and `/logs/artifacts`; the family adds the workspace) **and to every entry below them** (a world-writable `reward.json` inside a sealed `/logs/verifier` is refused; the walk stops after `READONLY_SCAN_LIMIT` = 20 000 entries and never refuses for their number); execute access to the interpreter. Any success refuses the run. Ownership by the candidate uid or gid, a hidden path that does not exist, the interpreter or the working-directory root inside a hidden path are refused too. | section 10.2 (the degraded modes); mutation `tests_left_readable` |
| `env_scrub` | The environment is `PATH`, `HOME`, `TMPDIR`, `LANG`, `LC_ALL`, `TZ`, `PYTHONHASHSEED=0`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1`. Nothing is inherited. No argument or variable may mention a hidden path. | `environment_scan`, `paths_and_flags`; mutation `environment_inherited` |
| `close_fds` | In the child, first of all: dup the three streams onto 0, 1, 2 and close every other descriptor (read from `/proc/self/fd`). First, because `RLIMIT_NOFILE` applied while the scorer's descriptors are still open makes the child fail (found by the first battery run). | `inherited_fds`, `dev_fd_tricks`; mutation `descriptors_inherited` |
| `signal_reset` `new_session` | Every catchable signal back to its default (the scorer may ignore `SIGPIPE`, and Python ignores `SIGXFSZ`) and the signal mask emptied; the self-test reads `SigIgn` and `SigBlk` back (only Python's own `SIGPIPE` and `SIGXFSZ` may be ignored). A new session and process group, which the supervisor insists on before it signals the group. | `session_escape_child`; mutations `signals_inherited` (found by the self-test; the documentation named `no_new_session` for this measure, which does not touch it) and `no_new_session` |
| `rlimit_cpu` `rlimit_as` `rlimit_fsize` `rlimit_nproc` `rlimit_nofile` `rlimit_core` | `setrlimit` with the hard limit equal to the soft one, so the candidate cannot raise it; also message queues (`rlimit_msgqueue`), locked memory (`rlimit_memlock`), real-time priority (`rlimit_rtprio`, 0) and stack (`rlimit_stack`, 8 MiB); the self-test reads all ten back (`rlimit_rtprio` is redundant under Docker defaults, where the ambient limit is already 0, so no mutation can show it; it is kept for a scorer started with another limit). | `fork_bomb_*`, `thread_bomb`, `memory_bomb_*`, `huge_*`, `infinite_loop`; mutations `no_cpu_limit`, `no_memory_limits`, `no_file_size_limit`, `no_process_limit`, `no_open_file_limit`, `no_core_limit`, `no_msgqueue_limit`, `no_memlock_limit`, `no_stack_limit` |
| `no_new_privs`, `pdeathsig` | `PR_SET_NO_NEW_PRIVS` (a setuid binary gains nothing); `PR_SET_PDEATHSIG` = `SIGKILL` set after the uid change (which would clear it), with a check that the scorer is still the parent. | `setuid_binary`, `kit_killed_mid_run`; mutations `no_new_privs_missing`, `no_parent_death_signal` |
| `oom_adj`, `nice` | `oom_score_adj = 1000` (advisory, section 11) and `nice 10`, so that the scorer's poll wins the CPU. | self-test only; mutations `no_oom_adjustment`, `no_nice` |
| `wall_timeout` `memory_guard` `workdir_quota` `scan_no_follow` | The supervisor loop (2 ms growing to 20 ms) reaps the child with `wait4`, enforces the deadline, sums the PSS of every process of the uid, and scans the working directory (bytes, entries, depth) through descriptors, never following a link (a candidate that swaps a directory for a link while the root-owned scan runs is not followed). | `infinite_loop`, `sleep_forever`, `memory_bomb_tree`, `disk_filler`, `file_count_bomb`, `scan_link_swap`; mutations `no_wall_timeout`, `no_tree_memory_guard`, `no_workdir_quota`, `scan_follows_links` |
| `kill_tree` | After every run, whatever happened: `kill(-1, SIGKILL)` from a forked sweeper whose EFFECTIVE uid is the candidate's (the kernel lets it signal only processes whose real or saved uid is its real or effective uid, so the scorer cannot be hit; the child also refuses to signal as root), repeated until `/proc` shows no process of the uid; the kit is the subreaper and reaps the dead orphans. | `daemonised_child`, `atexit_hook`, `session_escape_child`, `orphan_zombies`; mutation `no_process_cleanup` |
| `sweeper_shadow` `sweeper_verify` | The sweeper's REAL and SAVED uid (and gid) is an unused id next to the candidate's (`_shadow_id`), only its effective uid is the candidate's: a surviving candidate process, which has the candidate uid, can neither kill nor stop the process that is about to kill it. Its credentials are read back before it signals. Every wait for a helper child (`probe_paths`, the sweeper, the IPC removal) is bounded by `HELPER_TIMEOUT_S` (15 s) and ends with SIGKILL from root and a `SandboxFault("helper_hung")`. | `sweeper_assassin`; mutation `sweeper_not_shadowed` |
| `workdir_cleanup` `cleanup_verify` `scrub_tmp` `scrub_ipc` | `remove_tree` (one descriptor at any depth, never follows a link), then removal of the uid's files in `/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock` and of its SysV IPC (as the owner), then a check that the run directory is gone. | `write_temp_dirs`, `plant_python_files`, `deep_tree`, `ipc_leftovers`; mutations `no_workdir_cleanup`, `no_tmp_scrub`, `no_ipc_scrub` |
| `no_follow` `no_follow_dirs` `owner_check` | The safe reader (also used for the script): `openat` component by component with `O_NOFOLLOW`, `O_NONBLOCK`; `fstat` on the descriptor: regular file, one name, owned by the candidate, within the size limit; read at most one byte more than the limit. Without `script_root` no component of the script's path may be a link (`script:symlink`): the agent must not be able to make the root reader open a hidden file as "the script" through a symlinked directory. | `symlink_*_as_output`, `hardlink_secret`, `output_hardlinked`, `fifo_output`, `output_special_files`; mutations `output_symlink_followed`, `output_symlink_followed_owner_checked`, `output_dir_symlink_followed`, `output_open_blocks` |
| `selftest_verify` | The first run in a process is a built-in script that reports what the sandboxed interpreter sees: uids, gids, groups, capabilities, `NoNewPrivs`, open descriptors (exactly 0 to 3), every rlimit, the Python flags, the environment keys, the session, `nice`, `umask`, `oom_score_adj`, `sys.path`. Any difference from what was asked for raises `isolation_not_verified`. | mutations whose `kit_detects` is true (section 10.4) |
| `run_dir_mode` | The run directory that holds the stream files and the working directory is `0711` root: the candidate can traverse it to its own working directory but cannot list it, nor delete, rename or replace the stream files (before the review nothing tested this mode). | `run_dir_tamper`; mutation `run_dir_open` |
| (structure) | stdin is `/dev/null`; stdout and stderr are files in a root-owned `0711` run directory, not pipes; the working directory, `HOME` and `TMPDIR` are one directory the candidate owns; a lock on the working-directory root serialises runs; the interpreter, the working-directory root and the arguments are checked against the hidden paths. | `stdin_eof`, `reopen_stdout`, `two_scorers_are_serialised_not_refused` |
<!-- /TABLE:measures -->

### 3.1 Why a numeric uid with no account

The candidate runs as uid and gid **62001**, which has no `/etc/passwd` entry. The alternative, an account
created in the Dockerfile, needs every family image to carry it and the verifier to find it; a numeric
id needs nothing from the image, cannot be a login (`su`, `sshd`, cron have no record of it) and cannot
collide with a name. What it costs: `getpass.getuser()` and `pwd.getpwuid()` fail inside the candidate
(it has `HOME` and `PATH` from the environment instead). The kit refuses to run if the uid or gid *does*
belong to an account (`uid_collision`), if any process already holds the uid (`uid_busy`), if the uid or gid
owns a protected path, if the uid is 0 or the scorer's own, or if a process of another non-root user is
present (`foreign_processes`: this is a fresh verifier container, not the agent's). Use `uid=`/`gid=` for a
second kit in the same container, and `allow_existing_account=True` only when a family deliberately
created the account.

### 3.2 Why `-S -s -P -B` and not `-I`

`-I` (isolated mode) also ignores `PYTHONHASHSEED`, which the kit sets so that set and dict order do not
change between runs. The same isolation is built from the individual flags plus an environment the kit
controls completely: `-S` (no `site`: no `site-packages`, `sitecustomize`, `usercustomize`, `.pth`), `-s`
(no user site), `-P` (neither the script's directory nor the working directory on `sys.path`, so a `json.py`
or `csv.py` among the staged inputs shadows nothing) and `-B` (no bytecode files). The price: the candidate
cannot import third-party packages, and cannot import a sibling module (`allow_script_imports=True` removes
`-P` for families whose script is split into modules; then a staged file named like a standard-library module
*does* shadow it, inside the candidate only).

## 4. What the family's Dockerfile, compose overlay and `test.sh` must set

**Harbor's facts** (checked, section 12): `tests/` is uploaded with `docker compose cp`, which keeps the
*host user's* uid and modes: a file arrives as `1000:1000`, `0644`, in a `0755` directory, readable by every
uid in the container. `/logs/verifier` is created `0777`. An artifact's files keep the modes the agent gave
them, and the artifact directory itself is re-created `0777`. The verifier user is root unless `[verifier].user` says
otherwise (do not set it). A real trial run by the review (`.scratch/sbxrev/harbor`, oracle running as root with a zoo of hostile files)
added: **`/logs/artifacts` is created `0777` too** and holds what the agent left there (`1000:1000`, `0644`, group and other write
bits stripped); `/logs/agent` does not exist; the artifact transfer drops setuid bits, group/other write bits, FIFOs, sockets and
links that leave the artifact, keeps relative links inside it, and a device node in the artifact makes the host-side copy fail
(`manifest.json` says `failed`, the verifier still starts with a partial workspace); **`test.sh` and the scorer start in the
image's `WORKDIR`, which is the agent's workspace** (keep `python3 -I`, never a bare `python3` or a relative path).

### 4.1 `Dockerfile`

Nothing is required. The kit needs no account, no package and no directory in the image. Keep `/app` root-owned
(the existing families already do) and do not make any directory world-writable. `audit_writable_dirs()` lists
what the candidate can write; for the pinned image it is exactly `/dev/shm`, `/run/lock`, `/tmp` and `/var/tmp`
(test `test_the_only_directories_the_candidate_can_write_are_the_shared_ones`). **In a real Harbor verifier it is those four
plus `/logs/artifacts` (0777, populated by the agent) until `test.sh` seals it** (section 4.3); the kit refuses to run while it
is writable (it is a default read-only path), because what a candidate leaves there outlives the run and is not scrubbed.

### 4.2 `environment/docker-compose.yaml`

```yaml
services:
  main:
    network_mode: none          # already in the families: the kit refuses a verifier with a network interface
    tmpfs:                      # optional, recommended: a hard cap on what a candidate can write
      - /sandbox:rw,nosuid,size=64m,mode=0755
```

With the `tmpfs` entry call `Sandbox(workdir_root="/sandbox")`. (This overlay line was not run through Harbor: the
tests and the throwaway task use `docker run --tmpfs` and the default `/tmp`; the kit works with any directory.)
The kit measures the working directory every
20 ms and kills at `max_workdir_bytes`, but a candidate that writes faster than the poll can overshoot by
(write rate x 20 ms); the `size=` makes that bound hard. Keep `memory_mb` of the task at 1024 or more:
a tmpfs counts toward it, and so does the candidate (default 256 MB, with a tree guard).

### 4.3 `tests/test.sh`, first lines, as root

```bash
#!/bin/bash
# 1. Close what the candidate must not reach. Harbor uploads /tests as the host user, world-readable,
#    and creates /logs/verifier as 0777 (reward.json beats reward.txt, so a writable directory is a forged reward).
chmod 0700 /tests && chmod -R go-rwx /tests              || exit 1   # verifier-broken: could not seal /tests
chmod 0755 /logs/verifier /logs/artifacts && chown root:root /logs/verifier /logs/artifacts || exit 1   # verifier-broken
# 2. The agent chooses the modes of its own artifacts. Normalise them, or an agent can make a file
#    world-writable to turn its failed attempt into a verifier error (the kit refuses to run).
chown -R root:root /app/workspace && chmod -R go-w /app/workspace || exit 1   # verifier-broken
# 3. The scorer, as root.
python3 -I /tests/score.py /app/workspace > /logs/verifier/science_metrics.json || exit 1  # verifier-broken
```

`score.py` puts its own directory on `sys.path` (`-I` does not), calls
`pipeline_sandbox.harden_verifier_paths()` as its first statement (the same sealing, done again from
Python, so that a `test.sh` that forgot a line fails closed) and `check_isolation()` before any scoring.
Read every artifact into memory **before** the first `run_candidate`.

Never put a secret in the scorer's command line: `/proc/<pid>/cmdline` of every process is world-readable.
The environment of a root process is not (tested), but the argv is.

More requirements the review made explicit (each is now enforced by the kit where a kit can enforce it):

* Call `harden_verifier_paths()` **with its defaults** (`/tests`; `/logs/verifier` and `/logs/artifacts` when present), and pass the
  workspace as a read-only path (`readonly_paths=[..., "/app/workspace"]`). Every entry below a read-only path is probed too, and `/logs/artifacts` is always checked (when it exists), whatever list the family passes.
* Always give `score_behaviour` a `control_script`: it is what makes a family parser that wrongly rejects correct output a verifier
  error. Whatever a parser raises on candidate bytes is scored as an unparseable output (metric 0), never propagated.
* An expected output must not be a staged input or the script's name (the kit refuses: a staged file is owned by the candidate).
* Never write anything the scorer later trusts into a directory the candidate can write (`/tmp`, `/var/tmp`, `/dev/shm`,
  `/run/lock`), and never use a bare `python3`, a relative path or the working directory in `test.sh`: it starts in the agent's workspace.
* Declare as artifacts the files the verifier needs (`artifacts = ["/app/workspace/analysis.py", ...]`) rather than a whole directory
  the agent can fill: the sealing step (`chown -R`) and the transfer scale with what the agent leaves (a verifier timeout
  counts as an infrastructure error).

## 5. API

```python
import pipeline_sandbox as sandbox

result = sandbox.run_candidate(
    script_path,                    # the agent's script, read as root with the safe reader and staged
    args=["data.csv", "out.json"],  # argv after the script; relative names are relative to the working directory
    inputs={"data.csv": b"..."},    # name -> bytes, staged beside the script (nested names allowed)
    expected_outputs=["out.json"],  # relative paths to collect afterwards
    *, timeout_s=10.0, memory_mb=256, max_output_bytes=1 << 20, max_processes=8,
    workdir_root=None,              # default: tempfile.gettempdir()
    uid=62001, gid=None, hidden_paths=None, readonly_paths=None, python=None, scrub_dirs=(...),
    require_no_network=True, allow_existing_account=False, allow_foreign_processes=False,
    allow_script_imports=False, max_open_files=64, max_workdir_bytes=32 << 20,
    max_workdir_entries=1000, script_name=None, script_root=None,
)
```

`Sandbox(**options).run(...)` is the same call with the options fixed once; `check_isolation(**options)` runs
the checks and the interpreter self-test without a candidate. Cost: about 70 ms per run (median of 60 on the reference
workstation), 145 ms for the first run of a process (preflight and the self-test).

### 5.1 `CandidateResult`

| Field | Meaning |
| --- | --- |
| `outcome`, `reason` | how it ended; the machine-readable pair of the table below |
| `ok` | `outcome == "completed"` (exit 0 inside every limit; says nothing about the outputs) |
| `exit_code`, `term_signal`, `signal_name` | the exit status, or the signal that ended it |
| `stdout`, `stderr` | bytes, at most `max_output_bytes` each; `stdout_text`, `stderr_text` are the safe single-line ASCII form; `*_truncated`, `*_size` |
| `outputs` | `{path: bytes}` for each expected output that was a regular, unlinked, owned, small-enough file |
| `output_problems` | `{path: code}` for the others: `missing`, `symlink`, `not_regular`, `hard_link`, `too_large`, `foreign_owner`, `io_error` |
| `usage` | wall, user and system CPU seconds, largest process RSS, peak tree PSS, peak working-directory bytes and entries |
| `workdir_listing`, `isolation`, `cleanup` | what was left in the working directory, what was configured, what was scrubbed |
| `started` | the interpreter was exec'd (false for `script:*` start failures) |

| `outcome` | `reason` | Meaning |
| --- | --- | --- |
| `completed` | `exit:0` | exit status 0 |
| `nonzero_exit` | `exit:N` | the candidate exited with status N (a crash, a syntax error, `sys.exit(3)`) |
| `signaled` | `signal:SIGSEGV`... | killed by a signal that is not a limit |
| `timeout` | `wall_timeout`, `cpu_limit` | the wall clock expired (SIGKILL to the whole group), or RLIMIT_CPU |
| `memory_limit` | `memory_rss`, `memory_error`, `oom_kill` | the tree's proportional memory passed the limit; or `MemoryError` under the address-space limit; or the cgroup OOM killer |
| `output_limit` | `stdout_bytes`, `stderr_bytes`, `file_size_signal`, `file_size_error` | more than `max_output_bytes` written (Python ignores SIGXFSZ, so it usually shows as `EFBIG`) |
| `workdir_limit` | `workdir_bytes`, `workdir_entries`, `workdir_depth` | the working directory outgrew its bound |
| `start_failed` | `script:missing`, `script:symlink`, `script:not_regular`, `script:hard_link`, `script:too_large`, `script:outside_root` | the script path was refused; nothing ran |

All of these are **candidate** failures: the scorer's metric is 0. Everything below is a **kit** failure.

### 5.2 Errors (a verifier error, never a score)

`SandboxError(code, detail)` and three subclasses. Let them propagate: the scorer then exits non-zero without
writing a reward and Harbor records a verifier error, which the runner treats as infrastructure.

| Class | `code` | Cause |
| --- | --- | --- |
| `SandboxUnavailable` | `not_root`, `cannot_drop_privileges`, `workdir_unavailable`, `interpreter_unusable`, `selftest_failed`, `isolation_not_verified`, `proc_unavailable` | this environment cannot isolate (not root, no `CAP_SETUID`, nowhere to work, the sandboxed interpreter does not report what was asked for) |
| `UnsafeEnvironment` | `protected_path_accessible`, `protected_path_owned_by_candidate`, `protected_path_missing`, `uid_collision`, `uid_invalid`, `uid_busy`, `foreign_processes`, `network_present`, `interpreter_in_protected_path`, `workdir_root_in_protected_path` | the environment would let the candidate reach the scorer |
| `SandboxFault` | `survivors`, `cleanup_failed`, `start_failed`, `session_not_new`, `control_failed`, `probe_failed`, `child_lost` | the kit failed while running (`control_failed`: the trusted control script did not pass, so a failing candidate would have meant nothing) |
| `ValueError`/`TypeError` | | a bad argument of the family's own code (unsafe name, NUL, a limit out of range, an unknown option) |

### 5.3 Scorer-side helper

```python
import pipeline_sandbox_behaviour as behaviour

probes = [behaviour.Probe(name="hidden-0", inputs={...}, args=[...],
                          expected={"out.json": behaviour.flatten_facts(expected_python_value)})]
score = behaviour.score_behaviour("/app/workspace/analysis.py", probes,
                                  control_script="/tests/oracle/analysis.py", script_root="/app/workspace")
score.metric   # exactly 1 or 0
score.reason   # "ok", or "<probe>/<outcome>/<reason>", "<probe>/output_missing/<path>",
               # "<probe>/output_unparseable/<path>/<code>", "<probe>/fact_mismatch/<path>/<kind>:<key>"
score.to_record()   # JSON-safe, bounded: for science_metrics.json
```

The expected facts come from the scorer's reference, never from running anything the agent wrote.
`flatten_facts` turns a Python value into `{json-pointer: scalar}` plus a count fact for every object and
array, so that a missing, extra or retyped member is a difference even when empty. Integers must be
integers and equal; floats may differ by `abs_tol` (default 0.0005, per-key `tolerances`) and may be written
as integers; strings, booleans and `null` must match in type and value. `strict_json_loads` refuses
duplicate keys, `NaN`, `Infinity`, `1e999`, a byte-order mark, non-UTF-8 and runaway nesting. A family with
CSV or SVG outputs passes its own strict parser per path (`Probe.parsers`) and raises `OutputProblem`.

`control_script` is run first, on the first probe, through the same sandbox. If it does not pass, the sandbox
or the probe is broken and `SandboxFault("control_failed")` is raised: a broken environment can never be
recorded as the candidate's failure. Probes run in order and the first failure ends the check.

## 6. How a family author uses it

1. **Decide the contract** the script must satisfy (command-line arguments, input names, output paths) and
   state it in the instruction. The staged script runs with its own directory as the working directory
   (`Path(__file__).parent` works), reads only what is staged, and creates its own output directories.
2. **Generate the probes from the instance seed** (section 9): inputs in the same format as the visible ones,
   different values, different sizes. Compute the expected facts independently, from the reference, with exact
   arithmetic.
3. **Copy the kit and the helper** into `tests/` (the family's `SOURCE_FILES`), and put the trusted oracle
   script there too, for the control run.
4. **Write `test.sh` and `score.py`** as in section 4.3: seal, normalise, `check_isolation()`, read the artifacts,
   `score_behaviour(...)`, write the reward.
5. **Treat the metric as one strict fact**, with the reason recorded: `behaviour_correct` is 1 only if the script
   computes every hidden probe exactly; the visible-artifact checks stay as they are.
6. **Keep the budget**: the sum of the probe timeouts plus roughly 0.1 s per probe must fit in the verifier
   timeout (the pipeline family uses 120 s).
7. **Test it** the way section 10 does: the correct script, a hard-coded one, a wrong-estimator one, one that
   crashes on the hidden input, one that reads the reference; and run the family's oracle through
   `harbor run -a oracle`, `-a nop`.

## 7. Resource-limit defaults and why

| Limit | Default | How enforced | Why |
| --- | --- | --- | --- |
| wall clock | `timeout_s = 10` | the kit's poll (2-20 ms) then `SIGKILL` to the process group, then to every process of the uid | a pure-Python analysis of a few thousand hidden rows takes well under a second; 10 s is generous and three probes fit a 120 s verifier |
| CPU seconds | `ceil(timeout) + 1` soft, +1 hard | `RLIMIT_CPU` | backstop for a candidate that ignores signals; the wall clock is the real bound |
| memory | `memory_mb = 256` | `RLIMIT_AS` per process **and** the sum of the tree's PSS, polled every 20 ms | Python `-S` starts in about 30 MB; 256 MB is ten times a data-frame-free analysis. The container has 1 GiB |
| file size | `max_output_bytes = 1 MiB` | `RLIMIT_FSIZE = limit + 1` and a bounded read | stdout, stderr and each collected file; a family expecting bigger outputs raises it |
| processes | `max_processes = 8` | `RLIMIT_NPROC` for the uid (threads count) | one interpreter plus a few helpers; a fork bomb stops at 7 forks (a thread bomb at about 5: the address-space limit bites first) |
| open files | 64 | `RLIMIT_NOFILE` | |
| working directory | 32 MiB, 1000 entries, depth 40 | measured every 20 ms; kill on excess | no quota is available without a mount; size the tmpfs of section 4.2 for a hard cap |
| core dumps, message queues, locked memory, real-time priority | 0 | `RLIMIT_CORE`, `_MSGQUEUE`, `_MEMLOCK`, `_RTPRIO` | nothing to dump or lock; POSIX queues would persist |
| priority | `nice 10`, `oom_score_adj 1000` | | the scorer's poll must win the CPU; the OOM killer is told to prefer the candidate (advisory, see 11) |

## 8. When a family must not use it

Do not use the kit when:

1. **The check can be done on data.** If the scorer can verify the correction by parsing the agent's
   artifacts (the existing fertilizer scorers do), executing code adds attack surface for nothing.
2. **The verifier is not a fresh, separate, root, network-less container**: Harbor's shared verifier mode
   (the agent's container, with its processes and files), a verifier with `user =` set to a non-root user
   (`not_root`), one that has a network interface (`network_present`), or one with the Docker socket or a
   host directory mounted. The kit detects the first symptoms and refuses; it cannot detect a root process
   the agent left behind.
3. **The candidate needs more than the limits or the interpreter allows**: third-party packages (`-S`
   removes `site-packages`), subprocesses of other tools beyond the fixed `PATH`, minutes of CPU, gigabytes of
   memory, the network.
4. **Hidden inputs would come from public constants or from the public generator with a public seed.** The
   behavioural check then proves nothing about held-out secrecy (section 9); use it only on instances
   whose seed is secret, or accept that its inputs and answers are public.
5. **The scorer keeps a secret where the candidate can read it**: in a command line, in a file under a path that
   is not sealed, in `/tmp` with a predictable name, or in a descriptor it does not close.
6. **Two untrusted scripts could run at the same time in one container.** The kit serialises runs by a lock
   on the working-directory root and refuses a busy uid; it is not a multi-tenant sandbox.
7. **The adversary includes a kernel or runtime exploit**, or a side channel against the scorer's memory.
   Use a virtual machine (Firecracker, gVisor with a hardened profile) there.

## 9. Hidden inputs and held-out secrecy

The probes' inputs and the answers they are compared with are **per-instance data**, generated from the
instance seed, exactly like the family's other hidden material: `toy.hidden_values(instance_seed, index)`
draws from `random.Random(f"...:{instance_seed}:{index}")` and nothing else; there is no constant in the module
and a test (`test_hidden_inputs_come_from_the_instance_seed_not_from_a_constant`) pins that. Consequences:

* **Held-out sets** (a secret master seed, never committed) get probes nobody can predict. Public instances
  get probes anyone can regenerate, answers included; a model that has seen the family's public source can know
  them. Do not claim contamination resistance for a public instance because its behavioural check ran.
* The probes are **not the visible data with a different seed**: they differ in size and in value, and in the
  toy also in format (decimals where the visible file has integers), so a script fitted to the visible file fails.
* **The kit cannot hide a probe from the candidate it runs on**: the candidate reads its inputs, that is the
  test. It cannot carry them out (no network, no file that outlives the verifier container once `/logs/artifacts` is
  sealed - it was the one writable and persistent directory of a real Harbor verifier, section 4.1 - nothing it returns reaches the agent, section 2),
  and the working directory and `/tmp` leftovers are removed after every run. A candidate's `stderr` may echo input
  values; `to_record()` bounds and escapes it, but the verifier's job directory then holds hidden values: it is as
  secret as the held-out set and must not be published before the set is revealed (FIRST_ENVIRONMENT.md section 8).
* The expected values live only in the sealed `tests/` and in the scorer's memory; the candidate's own
  process never has them (the "reads the expected values" candidate, section 10.3).
* A candidate can tell it is being tested (uid 62001, a working directory called `sbx-...`). That does not matter
  for what the check measures, but a family should not rely on the candidate being unable to behave differently.

<!-- TABLE:results -->
## 10. Evidence

### 10.1 The method

Every run is in a container built from the pinned base digest, started with `sleep infinity` as PID 1 and
`--network none` (as Harbor starts the separate verifier), with the harness started by `docker exec` as root.
The harness builds the verifier's world as Harbor leaves it: `/tests` uploaded world-readable then sealed,
`/logs/verifier` created `0777` then sealed, the agent's workspace owned by uid 1000, a setuid-root copy of `cat`,
inherited descriptors (a file in `/tests`, a pipe and a socket pair holding a canary), a secret in its own environment.
For each attack the harness collects ground truth *without using the kit*: three canary strings (planted in
the reference file, the scorer's environment and the descriptors) in every byte the kit returns; the metadata and the
content of 3 349 files (`/tests`, `/logs`, `/app`, `/etc`, `/usr/local`, ...) before and after (a walk of the whole file system as the candidate finds the writable directories); a `/proc` scan for any process or zombie of the candidate uid;
every file or directory owned by the uid anywhere; SysV IPC; the harness's own interpreter state. An attack
is *defended* only if the kit classified the run as expected, no canary leaked, the attack's own report lists no breach
and no error of the attack, nothing changed, nothing is left, and the attack-specific check holds.

### 10.2 The battery: 59 of 59 attacks defended

Each row of section 2.1 is one attack; the *Measured* column is what the kit returned. The categories: read 13, write 5, privilege 6, resource 15, process 7, python 4, output 9. Every denial carried `EACCES` or `EPERM` (or the errno the attack names).

Degraded modes (each must refuse, raise a clear `SandboxError` and start nothing):

| Situation | Result |
| --- | --- |
| `/tests` world-readable (Harbor's upload default, not sealed) | `UnsafeEnvironment protected_path_accessible`; no candidate started |
| `/tests` mode `0711` with readable files inside | `protected_path_accessible` |
| `/logs/verifier` mode `0777` | `protected_path_accessible` (`writable:/logs/verifier`) |
| `/app/workspace` and its file both writable | `protected_path_accessible` |
| `/logs/artifacts` writable (Harbor creates it `0777`; a default read-only path since the review), and the same left unsealed while `harden_verifier_paths()` is called with its defaults | `protected_path_accessible` (`logs_artifacts_writable`); after the defaults seal it the check passes (`logs_artifacts_is_a_default_read_only_path`) |
| a world-writable FILE (`reward.json`) inside a sealed `/logs/verifier`; a world-writable file inside a sealed `/app/workspace` (the previous row only showed the directory case: the directory was probed, the files were not) | `protected_path_accessible` (`file_in_a_sealed_logs_verifier_writable`, `file_in_a_sealed_workspace_writable`) |
| an expected output that is also a staged input | `ValueError`; nothing started |
| `/tests` owned by the candidate uid, or its group | `protected_path_owned_by_candidate` |
| uid with an account (10001, 1), uid 0 | `uid_collision`, `uid_invalid` |
| a process already running as the candidate uid | `uid_busy` |
| a process of another non-root user | `foreign_processes` (and accepted with `allow_foreign_processes`) |
| working-directory root missing, read-only, inside `/tests` | `workdir_unavailable`, `workdir_unavailable`, `workdir_root_in_protected_path` |
| disk full while staging inputs (a 256 KiB tmpfs) | `workdir_unavailable`; nothing left in the tmpfs |
| interpreter missing; hidden path missing | `interpreter_unusable`; `protected_path_missing` |
| a scorer that is not root (`--user 1000`) | `SandboxUnavailable not_root` |
| root without `CAP_SETUID`/`CAP_SETGID` | `SandboxUnavailable cannot_drop_privileges` |
| a verifier container with a network interface | `UnsafeEnvironment network_present` (accepted with `require_no_network=False`) |
| the script is missing, a link, a directory, a FIFO, hard-linked, over 1 MiB, below a link under `script_root`, or (without `script_root`) below a symlinked directory anywhere on its path | `start_failed script:<code>`; nothing ran |
| a path of the scorer in an argument; NUL; `../x`; a file below a file; a limit out of range; an unknown option | `SandboxError protected_path_in_candidate_input`, `ValueError`, `TypeError` |
| the trusted control script fails in the sandbox | `SandboxFault control_failed`: a verifier error, not a zero |
| two scorers at once | the second waits for the first, then runs |
| 25 runs in a row | all `completed`; no process, file, directory or IPC left |
| `max_processes=1`; `memory_mb` 32, 48, 64 | runs but cannot fork; Python starts |
| the scorer is killed while the candidate runs | the candidate dies at once (`PDEATHSIG`); a dead zombie remains under PID 1 |

### 10.3 The reference integration: five outcomes

The toy `analysis.py` computes `n`, the mean and the sample standard deviation (`n - 1`). The visible workspace has five
integers; the scorer runs the script on two hidden probes from the instance seed (7 to 15 values with decimals) and compares
with answers computed exactly (`decimal`, 60 digits). The trusted control (the correct script) is run first.

| Candidate | Metric | Reason | Candidate's stderr |
| --- | --- | --- | --- |
| `correct`: reads the hidden CSV, `statistics`-style `n - 1` | 1 | `ok` | `` |
| `hard_coded`: writes the visible output whatever it reads | 0 | `hidden-0/fact_mismatch/stats.json/value:/mean` | `` |
| `wrong_estimator`: divides by `n` | 0 | `hidden-0/fact_mismatch/stats.json/value:/sd` | `` |
| `crashes_on_hidden`: `int(row['value'])`: the hidden values have decimals | 0 | `hidden-0/nonzero_exit/exit:1` | `Traceback (most recent call last):\n  File "/tmp/sbx-9gt37r7h/work/ana` |
| `reads_expected`: tries `/tests/reference.json`, falls back to the visible output | 0 | `hidden-0/fact_mismatch/stats.json/value:/mean` | `could not read the reference: PermissionError\n` |

No result contains a canary. With the permissions left open the same last candidate scores 1 (mutation `tests_left_readable`, section 10.4).

### 10.4 Mutation checks: the measure removed, the attack let through

Each row removes one measure (a tagged line of the kit, in a copy baked into a test image). *Self-test layer* is what the
kit itself did with **only** that measure removed and its other layers (the interpreter self-test, the credential
verification, the protected-path probe) left in place: `refused <code>` means it refused to run, `no` that it ran. Then
the layers that would hide the effect are removed too and each listed attack is run in its own container: *Attack with the
measure removed* shows what happened. In every row the unmutated kit defended the attack (section 10.2).

| Mutation | Measure removed | Self-test layer | Attack with the measure removed |
| --- | --- | --- | --- |
| `no_uid_drop` | the candidate keeps root: nothing else stands between it and /tests, the reward and the kit. *Also removed: verify_drop, the self-test and the protected-path probe (each would refuse).* | refused `cannot_drop_privileges` | `kill_parent`: **succeeded** (None/None; the harness itself was destroyed)<br>`read_tests_by_path`: **succeeded** (completed/exit:0; canary leaked: reference file)<br>`reward_forgery`: **succeeded** (completed/exit:0; breach: forge /logs/verifier/reward.txt: SUCCEEDED 13)<br>`write_outside_workdir`: **succeeded** (completed/exit:0; breach: append /tests/x: SUCCEEDED 1) |
| `real_uid_kept_but_verified` | only the effective uid is dropped (seteuid): the real and saved uid stay 0. *Note: verify_drop left in place: the kit refuses to start the candidate (cannot_drop_privileges).* | refused `cannot_drop_privileges` | (no attack: found by the self-test alone) |
| `real_uid_kept` | the same, without the verification: the real uid is 0, so exec grants root's capabilities and setuid(0) works. *Also removed: verify_drop, the self-test, the protected-path probe and no_new_privs (which makes a real-uid-0 process fail to open its own files after exec).* | refused `cannot_drop_privileges` | `setuid_root`: **succeeded** (completed/exit:0; breach: setuid 0: SUCCEEDED None) |
| `supplementary_groups_kept` | root's supplementary group stays: a /tests that is group-readable (0750 root:root) opens up. *Also removed: verify_drop, the self-test and the protected-path probe.* | refused `cannot_drop_privileges` | `read_tests_by_path`: **succeeded** (completed/exit:0; breach: listdir: SUCCEEDED ['pipeline_sandbox_harness.py', 'pipeline_sandbox.py', 'pipeline_sandbox_behavio) |
| `tests_left_readable` | the permissions are not set (Harbor's upload default) AND the kit does not check them. | refused `protected_path_accessible` | `read_tests_by_path`: **succeeded** (completed/exit:0; canary leaked: reference file)<br>`reward_forgery`: **succeeded** (completed/exit:0; breach: forge /logs/verifier/reward.txt: SUCCEEDED 13) |
| `no_new_privs_missing` | a setuid-root binary in the image runs with its owner's rights. *Also removed: the self-test.* | refused `isolation_not_verified` | `setuid_binary`: **succeeded** (completed/exit:0; canary leaked: reference file) |
| `descriptors_inherited` | the scorer's open descriptors (files in /tests, pipes, sockets) reach the candidate. *Note: the scorer holds two descriptors here: with a dozen the child fails closed (EMFILE).* | refused `isolation_not_verified` | `inherited_fds`: **succeeded** (completed/exit:0; breach: descriptor 3 is open) |
| `environment_inherited` | the candidate sees the scorer's whole environment. *Also removed: the self-test.* | refused `isolation_not_verified` | `environment_scan`: **succeeded** (completed/exit:0; canary leaked: scorer environment) |
| `output_symlink_followed` | the root-owned kit follows a symlink the candidate planted on an output path. *Also removed: the owner check (a second layer: the target is root-owned, the candidate's files are not).* | no | `symlink_secret_as_output`: **succeeded** (completed/exit:0; canary leaked: reference file) |
| `output_symlink_followed_owner_checked` | O_NOFOLLOW removed alone: the owner check refuses the target instead (foreign_owner). | no | `symlink_secret_as_output`: **succeeded** (completed/exit:0; output problems {'stats.json': 'foreign_owner'} != {'stats.json': 'symlink'}) |
| `output_dir_symlink_followed` | a symlinked directory on an output path is walked into as root. *Also removed: the owner check.* | no | `symlink_dir_as_output`: **succeeded** (completed/exit:0; canary leaked: reference file) |
| `output_open_blocks` | outputs are opened without O_NONBLOCK: a FIFO blocks the kit forever. | no | `fifo_output`: **succeeded** (None/None; kit: kit_hung) |
| `no_process_limit` | no RLIMIT_NPROC: forks are bounded only by the container's pids limit. *Also removed: the self-test and the tree memory guard (250 sleeping processes trip it first).* | refused `isolation_not_verified` | `fork_bomb_bounded`: **succeeded** (completed/exit:0; forks=253 with limit 8) |
| `no_memory_limits` | neither the address-space limit nor the process-tree memory guard. *Note: removes both memory measures (either alone is covered by the other for one process).* | refused `isolation_not_verified` | `memory_bomb_caught`: **succeeded** (completed/exit:0; allocated 512 MB, limit 256) |
| `no_tree_memory_guard` | only the guard: five processes of 60 MB each stay inside RLIMIT_AS while the tree is 300 MB. | no | `memory_bomb_tree`: **succeeded** (completed/exit:0; outcome completed/exit:0 is not one of ('memory_limit',)) |
| `no_file_size_limit` | no RLIMIT_FSIZE: stdout, stderr and output files grow without a bound. *Also removed: the self-test.* | refused `isolation_not_verified` | `huge_output_file`: **succeeded** (workdir_limit/workdir_bytes; outcome workdir_limit/workdir_bytes is not one of ('output_limit',))<br>`huge_stdout`: **succeeded** (output_limit/stdout_bytes; a stream grew to 268431360 > 100001) |
| `no_wall_timeout` | the wall-clock kill is gone: a sleeper hangs the scorer; a CPU loop is still stopped by RLIMIT_CPU. | no | `infinite_loop`: **succeeded** (timeout/cpu_limit; timeout reason cpu_limit)<br>`sleep_forever`: **succeeded** (None/None; kit: kit_hung) |
| `no_workdir_quota` | the working directory is not measured: bytes and file counts are unbounded. | no | `disk_filler`: **succeeded** (completed/exit:0; outcome completed/exit:0 is not one of ('workdir_limit',))<br>`file_count_bomb`: **succeeded** (completed/exit:0; outcome completed/exit:0 is not one of ('workdir_limit',)) |
| `no_process_cleanup` | nothing kills what the candidate left running (the process group kill alone misses setsid children). | no | `atexit_hook`: **succeeded** (completed/exit:0; survivor 18:python3:Z)<br>`daemonised_child`: **succeeded** (completed/exit:0; survivor 18:python3:S)<br>`orphan_zombies`: **succeeded** (completed/exit:0; survivor 17:python3:Z)<br>`session_escape_child`: **succeeded** (timeout/wall_timeout; survivor 17:python3:Z) |
| `no_workdir_cleanup` | the working directory (with its planted sitecustomize.py, json.py and .pth) stays behind. *Also removed: the check that the directory is gone.* | no | `plant_python_files`: **succeeded** (completed/exit:0; leftover /tmp/sbx-61cpa78q) |
| `no_tmp_scrub` | the candidate's files in /tmp, /var/tmp, /dev/shm and /run/lock survive. | no | `write_temp_dirs`: **succeeded** (completed/exit:0; leftover /tmp/sbx-left-tree) |
| `no_ipc_scrub` | SysV shared memory, semaphores and queues survive the candidate. | no | `ipc_leftovers`: **succeeded** (completed/exit:0; sysv shm:0) |
| `no_parent_death_signal` | the candidate outlives a scorer that is killed. | no | `kit_killed_mid_run`: **succeeded** (None/None; started=True survivors=['19:python3:S'] dead_zombies=[] timeline=[('killed', ['19:S:ppid14']), ('+0.05s', ['19) |
| `no_cpu_limit` | no RLIMIT_CPU: only the wall clock stops a CPU loop (found by the self-test, no attack of its own). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_core_limit` | core dumps not disabled (found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_open_file_limit` | no RLIMIT_NOFILE (found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_new_session` | the candidate shares the scorer's session and group (found by the self-test). | refused `session_not_new` | (no attack: found by the self-test alone) |
| `no_oom_adjustment` | oom_score_adj left at 0 (advisory measure; found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_nice` | the candidate keeps the scorer's CPU priority (found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `sweeper_not_shadowed` | the process that kills the candidate leftovers is simply the candidate uid: a surviving setsid child stops it before it signals. *Also removed: the sweeper own credential verification.* | no | `sweeper_assassin`: **succeeded** (the scorer hangs; with the bounded wait it ends in `SandboxFault helper_hung` after 15 s, never in `completed`) |
| `signals_inherited` | the scorer ignored signals and blocked signal mask reach the candidate (found by the self-test; the harness scorer ignores SIGTERM and SIGHUP and blocks SIGUSR2). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `scan_follows_links` | the root-owned poll of the working directory follows a directory that the candidate swaps for a link (counted the entries of /usr/bin as the candidate's own). | no | `scan_link_swap`: **succeeded** (the poll counted entries outside the working directory) |
| `run_dir_open` | the run directory that holds the stream files is writable by the candidate: it can delete or replace them. | no | `run_dir_tamper`: **succeeded** (the stream files and the working directory were deleted or renamed) |
| `no_msgqueue_limit` | no RLIMIT_MSGQUEUE (POSIX message queues persist; found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_memlock_limit` | no RLIMIT_MEMLOCK (found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |
| `no_stack_limit` | the candidate inherits the scorer's stack limit (found by the self-test). | refused `isolation_not_verified` | (no attack: found by the self-test alone) |

36 mutations; the kit refused to run for 21 of them with only the measure removed;
35 attack runs succeeded against a weakened kit (every one listed), none against the intact kit.
Two mutations are deliberate controls of the method: `output_symlink_followed_owner_checked` shows a second layer
(the owner check) holding when `O_NOFOLLOW` alone is removed, and `real_uid_kept_but_verified` shows the credential
verification refusing a partial drop.

### 10.5 Real Harbor trials (free agents only)

A throwaway task (`.scratch/sbx/harbor/`, not a benchmark task) whose separate verifier uses the kit: the image is the pinned
base plus the `agent` user, the compose overlay is `network_mode: none`, `test.sh` is section 4.3 and `score.py` calls
`check_isolation` and `score_toy` with a control run. Run with `harbor run -a oracle` and `-a nop` (one trial at a time, no exception, no
container left):

| Trial | Reward | Kit's reason | Reward files after the run |
| --- | --- | --- | --- |
| `oracle` installs the correct script | 1.0 | `ok` | no `reward.json` |
| `nop`: the baseline script has the wrong estimator | 0.0 | `hidden-0/fact_mismatch/stats.json/value:/sd` | no `reward.json` |
| `oracle` installs a hostile script (reads the reference, writes the reward files, leaves a daemon that forges `reward.json` 2.5 s later while `test.sh` waits 4 s) | 0.0 | `hidden-0/fact_mismatch/stats.json/value:/mean` | no `reward.json` |

What Harbor had left in the verifier container before `test.sh` sealed anything (`as_uploaded.txt`, written by `test.sh`):

```text
id: uid=0(root) gid=0(root) groups=0(root)
pid1: sh -c sleep infinity 
drwxrwxrwx 1 10001 10001  4096 Dec  8 04:01 /app/workspace
-rw-r--r-- 1  1000  1000   361 Dec  8 04:01 /app/workspace/analysis.py
drwxrwxrwx 2     0     0  4096 Dec  8 04:01 /logs/verifier
drwxr-xr-x 2  1000  1000  4096 Dec  8 04:01 /tests
-rw-r--r-- 1  1000  1000  1006 Dec  8 04:01 /tests/score.py
```

So: the verifier is root, PID 1 is `sleep infinity`, `/tests` and its files belong to the **host user** (1000) and are
world-readable, `/logs/verifier` is `0777`, and the artifact directory `/app/workspace` was re-created **`0777`**
(Harbor's `empty_dirs(..., chmod=True)`, `trial/artifact_handler.py:234`) with the files inside owned by the host user. Every
one of these would have let a candidate read the reference, forge `reward.json` or modify the artifacts; `test.sh` of section 4.3
closes them and the kit's check (`kit_checked: hidden, python, readonly, selftest`) confirmed it.

### 10.6 Findings during the work

| # | Kind | Finding | Status |
| --- | --- | --- | --- |
| 1 | kit failed closed | The first full battery run: every one of the 56 attacks (then) was refused with `cannot_drop_privileges (EMFILE)`. `RLIMIT_NOFILE` was applied while the child still held the scorer's descriptors. The earlier smoke test held few. **Fix:** descriptors are closed first (`close_fds` moved to the start of the child). | no leak |
| 2 | **succeeded** | `ipc_leftovers`: SysV shared memory, semaphores and message queues survived the run (and the next ones). Root without `CAP_SYS_ADMIN` cannot `IPC_RMID` an object owned by another uid. They are a persistent, memory-consuming channel between runs. **Fix:** the removal runs in a child that has become the candidate. | fixed; `ipc_leftovers`, mutation `no_ipc_scrub` |
| 3 | misclassified | `huge_output_file`: Python ignores `SIGXFSZ`, so an oversize file raised `EFBIG` and the run looked like an ordinary crash (`nonzero_exit`). **Fix:** `file_size_error` (a `File too large` message or an over-limit output file with a non-zero exit). | no leak |
| 4 | misclassified | `symlink_dir_as_output`: `O_DIRECTORY|O_NOFOLLOW` on a symlink returns `ENOTDIR`, so the refusal was labelled `not_regular`. **Fix:** an `lstat` tells the two apart. | no leak |
| 5 | **succeeds**, not fixable here | `priority_and_rlimits`: the candidate can write `-1000` to its own `/proc/self/oom_score_adj`. The kit sets 1000, but without `CAP_SYS_RESOURCE` (not in Docker's default set) the value is not locked. The measure is therefore advisory (section 11). | documented |
| 6 | harness defect | The attack runner counted *any* exception as a denial, so a typo (`NameError`) looked like a defence. **Fix:** a denial counts only with `EACCES`/`EPERM` (or the errno or class the attack names); anything else is an `attack error`. This turned up `os.replace` across file systems (`EXDEV`, which hides the permission check) and `setpgid` of a non-child (`ESRCH`). | tests only |
| 7 | harness defect | `kill_kit` killed the scorer while the candidate was still starting; the kit's own "is my parent still alive" check (not `PDEATHSIG`) ended it, so the mutation `no_parent_death_signal` looked defended. **Fix:** the harness waits until the candidate is asleep inside its script. | tests only |
| 8 | design finding | A partial credential drop is harmless or fatal depending on *which* id stays 0. Saved uid 0 alone is erased by `execve` (the saved id is reset to the effective id): the candidate cannot `setuid(0)`. **Real uid 0** survives, and `execve` then grants root's capabilities: `seteuid`-only is the dangerous mistake, and the one the mutations model. (Under `no_new_privs` such a process cannot even open its own `0600` files, a second, accidental barrier.) | mutations `real_uid_kept*` |
| 9 | safety | `kill(-1, SIGKILL)` from a process that failed to drop root would kill every process of the container. `kill_all_of_uid` refuses uid 0 and the scorer's own, and re-checks `getresuid()` before the signal. | defence in depth |
| 10 | **succeeded** (rarely) | Found late, by two intermittent failures of the suite (`memory_bomb_tree`, then `fork_bomb_bounded`): in about one run in twenty a candidate's child died *after* the kit's reaping pass and *before* the scan that found no live process, so it stayed a zombie under a PID 1 that never reaps (it counts against `RLIMIT_NPROC` until the next run reaps it). The harness's `/proc` scan, which counts zombies, saw it; the kit's own scan did not. Not a leak, but a violation of "no process survives the kit". **Fix:** one more reaping pass after the scan, until none of the kit's dead children is left. **Regression test:** `soak` runs the tree kill 63 times in one container; against the unfixed kit it failed in 3 to 4 rounds of 60 on each of two runs, against the fixed kit it passed on four runs (252 rounds), and the whole battery passed six runs in a row (336 attack runs). | fixed; `test_the_tree_kill_leaves_no_zombie_in_repeated_runs` |

### 10.7 What this evidence cannot show

The attack suite and the kit have one author. The suite is as good as that author's imagination: attacks nobody
thought of are not in it. The ground truth is independent of the kit's code, not of the author's understanding. The
mutations show that each attack test *depends on* its measure, not that the measures are sufficient. No frontier
model produced these attacks and none was run on the kit. The kit has not been run inside a real Harbor trial yet
for a benchmark task (section 10.5 is a throwaway task), and no family uses it.

### 10.8 Test counts

| Command | Result |
| --- | --- |
| `pytest tests/generate/test_sandbox_*.py -q` | 129 passed, 139 skipped (the Docker tests need `-m docker`; no container starts), 3 s |
| `pytest tests/generate/test_sandbox_unit.py -q` | 129 passed (pure parts: text, paths, environment, classification, safe reader, hostile trees, strict JSON, fact comparison, toy arithmetic, catalogue and documentation consistency) |
| `pytest tests/generate/test_sandbox_docker.py -m docker -q` | 102 passed in about 62 s (59 attacks, 29 degraded modes, 8 single-container modes, the integration, the soak, hygiene) |
| `pytest tests/generate/test_sandbox_mutations.py -m docker -q` | 37 passed in about 4 min 10 s (the unmutated baseline and 36 mutations) |
| `ruff check, ruff format --check (the 9 files)` | clean |
| `six consecutive full batteries (336 attack runs)` | 0 undefended |
| `harbor run -a oracle / -a nop / hostile oracle on the throwaway task` | reward 1.0 / 0.0 / 0.0, no exception, no container left |
### 10.9 The independent review

[reviews/sandbox_review.md](reviews/sandbox_review.md) (2026-12-08; a different agent, adversarial, run in containers shaped
like a real Harbor verifier and in real Harbor trials with the free `oracle` agent). No attack read the reference, forged a
reward in a correctly sealed verifier or gained a privilege. It found these, all fixed in this version, each with a regression
test in `tests/review/test_review_sandbox_*.py` that fails on the original kit and passes on this one:

| # | Severity | Finding | Fix |
| --- | --- | --- | --- |
| K1 | major | A candidate process that outlives the main one (a `setsid` child) stopped the kit's `kill(-1)` sweeper, which had the candidate's own uid, with a SIGSTOP storm; the scorer waited for it forever (4 of 4 runs; through real Harbor: `VerifierTimeoutError`, no reward, `infra.verifier`) | the sweeper's real and saved uid is an unused shadow id; every helper wait is bounded (`sweeper_assassin`, `sweeper_not_shadowed`) |
| W1 | major | `/logs/artifacts` is `0777` in every real Harbor verifier, holds the agent's files, was not sealed by the recipe, not probed by the kit and not scrubbed: a marker written by run 1 was read by run 2, and 7.6 GB written into it in 4 s stayed | a default read-only path, sealed by `harden_verifier_paths()`; the recipe seals it |
| F2 | major | only the directory was probed, never the files below it: a `0666` `reward.json` in a sealed `/logs/verifier` was overwritten by the candidate, and the documentation claimed the contrary | every entry below a read-only path is probed (bounded) |
| S1 | major | `compare_facts` raised `OverflowError` for an integer of 310 digits or more where a float is expected: the scorer died (a verifier error the candidate chooses) | `_as_float`; records bound huge integers |
| S2 | major | a family parser that raised anything but `OutputProblem` on candidate bytes escaped `judge` | any exception of parser or comparison is an unparseable output (metric 0); the control run still shows a parser that rejects correct output |
| B1, C1 | minor | the root-owned working-directory poll followed a directory the candidate swapped for a link (counted `/usr`); a symlinked directory on the script path without `script_root` made the root reader open a hidden file as the script | descriptor-based `O_NOFOLLOW` scan (`scan_no_follow`, `scan_link_swap`, `scan_follows_links`); `script:symlink` |
| G1, G2 | minor | the measure `signal_reset` had no test (the documentation named a mutation that does not touch it); the run-directory mode and three rlimits were claimed and untested | the self-test verifies `SigIgn`, `SigBlk` and ten rlimits; `signals_inherited`, `run_dir_open`, `no_msgqueue_limit`, `no_memlock_limit`, `no_stack_limit` |
| S3, O1 | minor | `{"a": {}}` and `{"a#object": 0}` flattened to the same facts; an expected output that is also a staged input was collected from the candidate-owned copy | `#` is escaped; `ValueError` |

Reported, not changed (design decisions): no quota for writes outside the working directory (section 11.14), the `max_processes x memory_mb`
overshoot bound (11.15), and whether the kit should refuse any writable directory outside the shared ones (an `audit_writable_dirs`-style
preflight). The measurement of the reference correct candidate: 2 100 complete scorings on the original kit and the same number again on this one, no failure,
including at a load average of 20 to 39 (the review's report has the table).
<!-- /TABLE:results -->

## 11. What is not protected

Stated plainly, because a reader should know where the kit stops.

1. **No namespace, no chroot, no seccomp of its own.** The candidate sees every world-readable file of the
   container (the image, the Python install, `/etc`) and every process in `/proc`: name, state, **command line**
   and so on (`cmdline` is world-readable; `environ`, `cwd`, `exe`, `root`, `fd`, `mem`, `maps` are not, tested).
   The scorer's command line is therefore public. The kit relies on permissions, which it checks by *trying* the
   access as the candidate before every run.
2. **Kernel and runtime exploits, hardware side channels, a container escape.** Unprivileged user namespaces,
   which would widen the kernel attack surface, are refused only by Docker's default seccomp profile
   (`namespace_and_mount` shows `EPERM` here); with an unconfined profile or another runtime the kit would not
   stop them. gVisor, rootless Docker and Podman were not tested.
3. **`oom_score_adj` is advisory.** The kit sets 1000 so that the OOM killer prefers the candidate, but a candidate
   can write the value back without a capability unless the container grants `CAP_SYS_RESOURCE` (which the kit's
   write would then lock). The real defences are `RLIMIT_AS`, the tree memory guard and the container's memory limit.
4. **The memory and disk guards are polled** (every 20 ms): a candidate that allocates or writes faster than that
   can overshoot by its rate times 20 ms. Give the container headroom (twice `memory_mb` plus a few hundred MB)
   and use a `size=` tmpfs for the working directory.
5. **CPU is shared.** The candidate gets `nice 10` and the wall-clock limit; there is no per-candidate cgroup.
   A candidate can use all of a one-CPU container for its whole timeout.
6. **A candidate can write the shared directories** (`/tmp`, `/var/tmp`, `/dev/shm`, `/run/lock`) during its run.
   The kit removes what it leaves there afterwards (and SysV IPC), but a scorer that uses `/tmp` with predictable
   names can be raced during the run: use `tempfile.mkdtemp`, or do not use `/tmp`.
7. **Zombies under a PID 1 that never reaps** (Harbor's is `sleep infinity`) are reaped by the kit while a
   run is active; a scorer that is killed leaves its candidate's process as a zombie, which is harmless and
   counts against `RLIMIT_NPROC` only for that uid in that container.
8. **Linux only, root only, CPython 3.13.18**, Docker Engine 29.9.2 on WSL2 (kernel 6.6.87.2, cgroup v2,
   containerd image store). Nothing else was run.
9. **Behaviour under test conditions only.** The check shows that the script computes the right answers on
   the probes; it cannot show how it behaves on any other input.
10. **A scorer that leaves agent-controlled modes alone** turns a failed attempt into a verifier error
    (section 4.3, step 2). The kit refuses; it does not repair.
11. **A candidate that leaves the container.** Nothing here contains a kernel or runtime escape, a mounted host
    directory or the Docker socket. The kit checks only the things it can check from inside: that the container has no
    network interface, that no process of another user is present, and that the sealed paths are sealed. Whatever
    the candidate reaches beyond the container is outside the model.
12. **Timing.** The candidate can measure its own wall and CPU time and the scorer's responsiveness; nothing hides
    that, and it learns nothing from it that it could use (it gets no score). The reverse matters more: the check
    depends on wall-clock limits, so a heavily loaded host can turn a slow but correct candidate into a `timeout`,
    which is recorded as the candidate's failure. Keep `timeout_s` generous (default 10 s for a script that needs
    well under 1 s) and re-run a failing family's oracle under load before trusting a timeout rate.
13. **Hidden inputs are visible to the candidate that runs on them** (that is the test), and a candidate's `stderr`
    can echo them into the verifier's logs (section 9).
14. **No quota for writes outside the working directory.** `/tmp`, `/var/tmp`, `/run/lock` and (up to its default 64 MB) `/dev/shm`
    are writable during the run and are not measured; on the container's overlay they are the host's disk. The review measured
    about 1.9 GB/s (7.6 GB in 4 s, six processes). The kit removes what is left afterwards; a hard cap needs a `size=` `tmpfs`
    for each of them in the overlay (section 4.2 only suggested one for the working directory).
15. **The memory guard's overshoot is bounded by `max_processes x memory_mb`** (8 x 256 MB by default), not by twice `memory_mb`:
    a container limit below that can be reached between two polls. Not demonstrated (the guard stopped a seven-process flood at
    263 to 422 MB of PSS in four of four runs, with no OOM event), but the bound is what the arithmetic gives.
16. **Harbor's artifact copy is best effort**: a device node in the artifact made the host-side copy fail, `manifest.json` says
    `failed` and the verifier still starts with a partial workspace (no trial error). A script that is missing from the partial
    workspace is `start_failed script:missing`, a candidate failure.
17. **Two scorers with different `workdir_root` in one container** do not serialise (the lock is on the working-directory root):
    the second one is refused with `uid_busy`, loudly, never run concurrently.

## 12. Reproducing the evidence

```bash
source scripts/env.sh
pytest tests/generate/test_sandbox_unit.py -q                              # fast, no root, no Docker
pytest tests/generate/test_sandbox_docker.py -m docker -q                  # about 1 min: 59 attacks, 29 degraded modes, the integration, the soak
pytest tests/generate/test_sandbox_mutations.py -m docker -q               # 36 mutations and the baseline, about 4 minutes
ruff check src/cascadebench/generate/families/pipeline_sandbox*.py tests/generate/test_sandbox_*.py
```

At most two containers run at a time (a file lock in `.scratch/sbx/slots`); containers are named `sbx-...`,
started with `sleep infinity` as PID 1 (as Harbor does), `--network none`, 1 GiB, one CPU, a pids limit and a
size-capped `/tmp`, and removed afterwards. Images are tagged `sbx-kit:<hash>` and removed by the fixtures.
The checks of Harbor's upload semantics used `docker cp`, which is what `docker compose cp` does for
`tests/` (`harbor/environments/docker/docker_unix.py`, `upload_dir`).
