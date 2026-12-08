# Review of the acceptance-gate work left uncommitted (gates2, 2026-12-07)

Scope: the uncommitted work of the previous agent in `src/cascadebench/validation/` (T07b, T11b,
T16b, T17 in `gates_image.py` and `gates_acceptance.py`; the edits to `gates_benchmark.py`,
`gates_deferred.py`, `gates_dynamic.py`, `contexts.py`, `session.py`, `runner.py`, `__init__.py`)
and its tests. Method: read every line, state what each gate must not pass, build the broken
input, and run the gates for real (Harbor and Docker, oracle and nop agents only, job prefix
`gates2`, at most two concurrent trials). Every finding below has a test that failed or would
fail on the defect; where a finding was only visible in a real run, that is said. Nothing here
is evidence about the scientific validity of the benchmark.

Severity as in `docs/reviews/stats_validation_review.md`: **critical** = a false acceptance or a
gate that cannot work on this machine; **major** = an infrastructure error read as a verdict, a
pass without evidence, or a check that can be defeated by an obvious input; **minor** = a gap.

## The failing test

`tests/validation/test_acceptance_gates.py::test_fuzz_gate_requires_oracle_valid_and_corruptions_unsuccessful[None]`
failed with "1 of 12 malformed submissions failed the scorer check: value.json:truncated".
**The gate was wrong, not the test's scorer.** The oracle writes `7\n` (two bytes); the gate's
"truncated" submission was `original[: len(original) // 2]` = `7`, the same JSON integer. A correct
scorer rightly gave it full credit, and the gate demanded less. A gate must only demand rejection
of a payload that is a real corruption; the new corpus guarantees that (a truncation cuts the
*stripped* content in half; any rejected payload equal to the original apart from whitespace is
skipped and listed, never demanded). Test: `test_gates_scorer.py::test_no_required_rejection_equals_the_original_apart_from_whitespace`
(four artifact sets, including the two-byte one). The test's scorer then had to become genuinely
robust, because the broader corpus found two hazards in it that the old corpus could not: it hung
on a named pipe (`read_text` without `O_NONBLOCK`) and crashed with `RecursionError` on deeply
nested JSON.

## Findings

| Id | Sev. | Gate | Finding | Fixed by |
| --- | --- | --- | --- | --- |
| G1 | critical | T07b | The archive is bound to the image by `sha256(config) == image id`. With the **containerd image store** of this machine (Docker 29.9.2) the id is the digest of the manifest or index, so the check raised on every real image: the gate could never pass here. The tests had built classic archives by hand. Seen by exporting `python:3.13-slim-bookworm` and reading it. | binding by configuration digest or by a verified manifest/index blob; tests build both layouts; a real run scans 8 layers and 5,107 files in about 5 s |
| G2 | major | T07b | Signatures were whole-file digests and lines of 72 to 240 bytes. Short answers, JSON references (all lines under 72), a gzip, zip, tar, base64 or hex copy, a secret split in two, a renamed `.git`, a pack file and the expected answers themselves were all missed; `digests` were never searched in the configuration; the audit looked for `/tests` only at the root. | new signatures and audit (section 5 of VALIDATION.md); 22 leak routes x 2 image layouts in `test_gates_image.py` |
| G3 | major | T07b | A failing `docker build`, `inspect` or `save` (disk full, base image absent with `--pull=false`) raised, which the runner turns into a failing gate: an infrastructure error read as a defect of the task. | `not_run` with "no evidence" and the Docker error |
| G4 | minor | T07b | The temporary image tag could be left behind (a failing `rm` was swallowed unless the archive existed). | always removed; a failure is a warning naming the tag |
| G5 | major | T11b | The corpus was trivially malformed input: no special files (pipe, hard link, unreadable), no hostile structure (nesting, huge integers, entity expansion), no payload that reveals evaluation or execution of candidate data, no swapped artifact, no coverage floor (a scorer that ignored an artifact entirely passed). | `corruptions.py`: 207 cases for nine artifacts, a sentinel file that proves execution, a required coverage per artifact |
| G6 | major | T11b | A reference solution that failed on the host was a **fail** (infrastructure read as defect), and one that could not be redirected would write to `/app/workspace` on the host. | `not_run` for a solution that crashes or hangs; a contract failure for one that does not name `CASCADEBENCH_WORKSPACE` |
| G7 | minor | T11b | `_work_dir` fell back to `ctx.root.parent`, the directory of the suite's tasks, so a temporary directory could appear next to the tasks (and be counted by B02b or run by Harbor). Only the grandchild process was not killed on timeout; no resource limits. | the validator's work directory or the system temporary directory; process groups and limits |
| G8 | minor | T11b | Nothing required `tests/test.sh` to run `tests/score.py`: the scorer fuzzed could be dead code. | contract check, in every host-level gate |
| G9 | major | T16b | The reversed run used a constant concurrency of 2 and nothing checked that the two runs differed: a launcher that serialised trials, or ignored the order, passed. | trial start and end times (peak overlap 1 vs at least 2); otherwise `not_run` |
| G10 | major | T16b | The "rewards changed" failure was cacheable although it depends on sibling tasks, so a stale failure could outlive a change to a sibling. Every task of an N-task suite ran the whole suite twice (O(N^2) trials). Unreadable or absent peers and an unusable launcher raised or failed. | never cached; `suite_order_max_tasks` (default 4) with wrap-around; absent peers and the launcher are `not_run` |
| G11 | major | T17 | The regeneration process got no `PYTHONPATH` and its errors, timeouts and missing report were read as "regeneration failed"; the evidence was the first stdout line; "separate interpreters" were never compared although python3.11 and python3.14 are installed. | `_regenerate.py` prints a JSON report with pid, version, hash seed and what was compared; the cross-interpreter check is compared with the manifest; a missing report is `not_run`; a warning if no other interpreter exists |
| G12 | minor | T17 | Harbor's digest of the task on disk was not compared with the manifest, only the tree digest. | compared |
| G13 | minor | T03a, T06b, B04, B05a (earlier edit) | Correct in logic (a control is judged against the opposite baseline; the generic tamper scripts, which change nothing, do not apply to it; invalid rewards are missing evidence, not zero). Not covered by tests. | `test_gates_controls.py`, `test_gates_benchmark.py` (the verifier of a control is the same file as its correction task's: B04b) |
| G14 | minor | tests | `test_every_static_gate_is_proven_by_a_defect` exempted T11b and T17 by name. | the exemption is now a shared tuple and a test checks that the dedicated test modules name every exempt gate; the Docker cache test excludes the five uncached gates by tuple |
| G15 | found by a real run | T16d | `read_journal` returns a generator; the gate read it twice and never saw an interruption. A fake that returned a list had hidden it. | the gate reads it once; the fake now returns an iterator |
| G16 | found by a real run | T07b | The first real image flagged the public baseline workspace as a leak: halves of the answer's lines are public text. | halves that are public are ignored (regression test) |

## What was not changed, and why

* The semantics of `T03a`, `T06b`, `B04`, `B05a` stay as the previous agent made them; they are
  sound. `T06b` being `not_applicable` on a control is justified only because B04b requires the
  control's verifier files to equal its correction task's; without B04b it would be a hole.
* `T11a` (static reading of `test.sh`) is unchanged. On the *development* instances, generated by
  an older version of the family, it fails ("never writes /logs/verifier/reward.txt"): the old
  `test.sh` wrote the reward from a Python heredoc, which a shell reader cannot see. That is a
  heuristic limit already listed in VALIDATION.md section 8.

## Changed after this review

* **T15a, version 2** (decision 13, option a, chosen by the orchestrating agent). Every instance
  of a family with a build context holds the generation framework's isolation overlay,
  `environment/docker-compose.yaml`, which has no benchmark content and no canary, so the canary
  rule failed every generated task. T15a now exempts that file when its raw bytes equal the
  framework's constant (`cascadebench.generate._pure._ISOLATED_COMPOSE`, imported at gate time,
  never copied; the constant is part of the cache key). Anything else, even one byte more or
  less, another path, or a constant that cannot be imported, is judged by the ordinary rule.
  Tests in both directions: `tests/validation/test_gates_canary.py` and two on the generated
  fertilizer pair in `test_gates_family.py`.
* **`Validator.validate_benchmark`** wrote `docker_gates: not requested` into the set report even
  when the task reports it aggregates came from Docker runs; it now records what was requested of
  the validator (`tests/validation/test_validation_sets_and_results.py`).
* **B02b** recorded the absolute path of the tasks' parent directory in its evidence, so a set
  report published from a checkout carried the path of that checkout. Evidence paths below the
  repository root are now relative to it (`BenchmarkContext.shown`; a unit test and a dry-run
  test in the same file).
