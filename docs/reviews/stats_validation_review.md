# Review: statistics and validation (rev2)

Independent adversarial review of the scientific core, 2026-12-05: `src/cascadebench/stats/`
(against `docs/research/eval_statistics.md` and `docs/STATISTICS.md`) and
`src/cascadebench/validation/` (against `docs/VALIDATION.md`, `docs/research/benchmark_rigor.md`
Part 2 and `docs/harbor/tasks.md` section 12). Every finding is demonstrated by a test under
`tests/review/`. A finding marked **fixed** has a test that failed before the fix and passes
after it. A finding marked **reported** has a `pytest.mark.xfail(strict=True)` test (or, where
noted, a passing test that documents the behaviour) and needs a decision; the options are
listed. No paid API was called; Harbor ran only with the oracle agent (see Part B).

Severity: **critical** = a wrong published number or a false acceptance; **major** = can
mislead or hide a defect but needs an unusual input or is visible elsewhere; **minor** = a gap
with no wrong decision in the observed cases.

## Summary

| Id | Severity | Location | Status | One line |
|---|---|---|---|---|
| V1 | critical | `validation/report.py:151` | fixed | A `--gate` selection could read as `accepted` |
| V2 | critical | `validation/gates_dynamic.py:377` | reported | T06b passes (and is cached) when no tamper trial produced a reward |
| S1 | major | `stats/data.py:775`, `stats/report.py:342,404` | notes fixed; counting reported | A task with no record under a condition is invisible to that condition |
| V3 | major | `validation/gates_static.py:276-370` | fixed | T01c never read the Dockerfile of a compose `build:` service |
| S2 | minor | `stats/report.py:376` | reported | Fractional rewards near 0/1: primary t interval under-covers at N = 30, no note |
| S3 | minor | `stats/comparisons.py:294` | reported | One paired task: p undefined but `degenerate = False` |
| S4 | minor | `stats/comparisons.py:790`, `stats/report.py:468` | reported | Degenerate comparison with K > 1 has only a zero-width interval |
| V4 | minor | `validation/taskfiles.py:39,72` | fixed | Dockerfile `# escape=` directive ignored by the parser |
| V5 | minor | `validation/_harbor.py:227,291,341` | fixed | CLI-backend loader accepted NaN rewards and non-boolean `reward_valid` |
| V6 | minor | `validation/runner.py:197` | fixed | Cache key blind to content behind symlinks |
| V7 | minor | `validation/session.py:239` | fixed | T02a skipped the lock.json check when Harbor's digest was unavailable |
| V8 | minor | `validation/gates_static.py:1072` | fixed | T16a accepted a digest that appeared only in a Dockerfile comment |
| V9 | minor | `validation/gates_benchmark.py:121` | reported | B02c/B04/B05a accept missing, partial or stale task reports (API path) |
| V10 | minor | `validation/runner.py:158` | reported | Fails caused by infrastructure errors are cached |
| V11 | minor | `validation/runner.py:121` | reported | Cache key covers gate version numbers, not gate code |
| V12 | minor | `validation/gates_static.py:829` | reported | T11a misses some errexit spellings and early exits |
| V13 | minor | `validation/gates_static.py:52` | reported | T01e misses `pipx install`, `pip3.12 install`, `/dev/tcp` |
| V14 | minor | `validation/session.py:108` | reported | T08c overlay leaves task-declared networks with internet access |
| V15 | minor (policy) | `validation/__main__.py:164` | reported | CLI exits 0 for an `incomplete` verdict |

Line numbers refer to the code after the fixes.

## Part A: `src/cascadebench/stats/`

### Findings

#### S1. A task with no record under a condition is invisible to that condition (major; partly fixed)

- **Location:** `src/cascadebench/stats/data.py:775` (the planned-attempt loop in
  `aggregate_trials` runs only over tasks that have a record under the condition);
  `src/cascadebench/stats/report.py:404` and `:342` (notes added by this review).
- **Demonstrated by:** `tests/review/test_review_stats_report.py::test_s1_report_notes_tasks_missing_from_a_condition`
  (failed before the fix, passes after), `::test_s1_planned_condition_without_any_record_is_noted`
  (same), `::test_s1_planned_but_unrecorded_task_counts_as_absent` (strict xfail, documents the
  unfixed part), `::test_s1_paired_comparison_still_refuses_the_unbalanced_pair` (passes).
- **Status:** the silent part is fixed (the report now notes it); the counting part is reported.
- **Explanation.** 25 tasks, 2 planned attempts each, condition B has no record at all for 3
  tasks (the runner never wrote one). With `expected_attempts=2` and
  `invalid_policy="count_as_zero"` the report gave B a mean over 22 tasks next to A's mean over
  25, with `n_absent = 0`, `n_counted_as_zero = 0` and no note. So the "conservative" sensitivity
  analysis did not score those trials 0, the trial counts a paper reports claimed no unusable
  trial in B, and the two condition means covered different task sets without a word. A
  condition named in `expected_attempts` with no records at all was likewise dropped from the
  report silently. Paired comparisons were already safe (`unpaired="error"` raises,
  `"drop"` lists the tasks). The fix adds two notes and changes no number.
- **Decision needed** (what `expected_attempts` means for a task that has no record under a
  condition):
  1. Treat every task seen under any condition as planned for every condition when
     `expected_attempts` is given (count its attempts as absent; `count_as_zero` scores them 0).
     Matches the paired design; wrong for deliberately unpaired designs.
  2. Add an explicit `planned_tasks` (per condition) argument and count against it; keep the
     current behaviour without it.
  3. Keep the current counting and rely on the new notes.

#### S2. Fractional rewards near 0 or 1: the report's primary t interval under-covers at N = 30, with no note (minor; reported)

- **Location:** `src/cascadebench/stats/report.py:376` (primary interval is the t interval
  whenever any reward is fractional) and `:57` (the only sample-size note fires below 20 tasks).
- **Demonstrated by:** `tests/review/test_review_stats_coverage.py::test_s2_fractional_rewards_primary_interval_near_the_boundary`
  (strict xfail: 0.896 coverage in 3,000 replications at N = 30, theta = 0.9, ICC = 0.6, K = 1).
- **Status:** reported. The research note (section 5.5) already says fractional intervals near
  the boundary are approximate below N = 50; the report does not tell the reader.
- **Explanation.** In the simulation below, the primary interval for fractional rewards covered
  0.894 to 0.943 when the mean was near 0.1 or 0.9 (12 cells, N = 30 to 100), while the
  Wilson interval with effective sample size, which the report also computes, covered 0.916 to
  0.949 in the same cells and 0.945 to 0.955 at theta = 0.5.
- **Options:** (1) add a note when rewards are fractional, the mean is within 0.2 of 0 or 1
  and N < 50; (2) make the Wilson-effective interval primary for fractional rewards as well
  (better coverage here, but the research note calls it a heuristic for fractional rewards);
  (3) keep as is and state the limit in the paper.

#### S3. A comparison with one paired task has an undefined test but `degenerate = False` (minor; reported)

- **Location:** `src/cascadebench/stats/comparisons.py:294`.
- **Demonstrated by:** `tests/review/test_review_stats_report.py::test_s3_single_paired_task_has_undefined_test_and_no_degenerate_flag` (passes; documents behaviour).
- **Status:** reported. No wrong number: p, lo and hi are NaN (null in JSON). But the condition
  estimate flags one task as degenerate and the pair does not, and the only note is the
  generic "fewer than 20 tasks" one. Option: set `degenerate=True` (or add a note) when n < 2.

#### S4. A degenerate comparison with K > 1 gets only a zero-width interval (minor; reported)

- **Location:** `src/cascadebench/stats/comparisons.py:790` and `src/cascadebench/stats/report.py:468`
  (Agresti-Min only when every task has one binary attempt).
- **Demonstrated by:** `tests/review/test_review_stats_report.py::test_s4_degenerate_comparison_with_repeated_attempts_has_a_fallback_interval` (strict xfail).
- **Status:** reported. Two conditions that solve exactly the same tasks on every one of 3
  attempts (plausible for near-deterministic agents) give `diff = 0`, `lo = hi = 0`, `p = 1`,
  flagged `degenerate` with a note. The plan template (eval_statistics.md 2.4, a [judgment])
  asks for an Agresti-Min interval from the first attempt of each task as the fallback; the
  report does not implement it. Options: implement the fallback as specified (needs a rule for
  "first attempt" when attempt 0 was excluded), report NaN instead of the zero-width bounds, or
  amend the plan.

### Checked and found sound

Every item below was recomputed by an independent route on inputs the builders' known answers do
not cover; the regression tests are in `tests/review/test_review_stats_estimators.py` (all pass).

- `condition_mean`: mean of task means, `s/sqrt(N)`, t interval and Wilson `n_eff` (including the
  cap at the number of attempts for binary rewards and the fallback to N) on 40 random ragged
  data sets, binary and fractional, 1 to 6 attempts per task.
- `clustered_mean_se`: `weights="unit"` equals statsmodels `OLS(y, 1)` cluster-robust SE (CR1 and,
  with `use_correction=False`, CR0) on unbalanced clusters; `weights="cluster"` equals
  statsmodels `WLS` with weights `1/n_g`. The CR1 factor `G/(G-1)` is Cameron and Miller's
  `G/(G-1)·(N-1)/(N-K)` with K = 1 regressor, so the definition is met exactly.
- `paired_diff_ci`: equals `scipy.stats.ttest_rel` (p and interval) on 200 random pairs.
- `sign_flip_pvalue`: exact path equals brute-force enumeration of all `2^m` sign vectors (60 cases
  with ties, zeros and thirds whose sums tie only in exact arithmetic); invariant to a global sign
  flip and to added zeros; two-sided; Monte Carlo path within 5 SE of enumeration at m = 26; the
  `(1 + count)/(B + 1)` correction gives 1/1000, never 0, for 30 identical differences.
- `mcnemar`: exact equals `scipy.stats.binomtest`; mid-p equals direct summation over outcomes
  at least as extreme (half weight for equally likely ones); exact equals the sign-flip test on
  ±1 differences; the floating-point path above 10,000 discordant pairs agrees with binomtest to
  1e-8.
- `holm`, `benjamini_hochberg` (both dependence options): equal statsmodels `multipletests` to
  1e-15 on 300 random families with heavy ties, 0 and 1; capped at 1; monotone in the raw
  p-value; input order restored; BH <= Holm.
- `variance_components`: `method="anova"` equals the textbook unbalanced one-way ANOVA
  (MSB, MSW, `n0`); the default unweighted estimator equals `s2_task_means - mean(noise_i)`; a
  negative between-task estimate is reported raw and truncated to 0 with ICC 0.
- `cluster_bootstrap_ci`: percentile and BCa intervals and SE equal `scipy.stats.bootstrap` with
  the same generator to 1e-12 once the package's floating-point tie tolerance is set to 0. With
  the default tolerance, resample means that equal the estimate in exact arithmetic count as
  ties; that is the only difference and it is the textbook definition. Resampling is invariant
  to the chunk size; the two-stage option inflates the variance by the documented amount
  (within 3% at 40,000 resamples).
- `power_from_se`: equals numerical integration of the normal tail over the chi-square density
  to 1e-7 for df 1 to 499 and noncentrality 0 to 60, including the region where scipy's
  noncentral t returns NaN for the far tail (nc about 8 and up); `mde_from_se` round-trips through
  it to 1e-9 for df 1 to 1e6 and power 0.5 to 0.999; `required_tasks` equals a brute-force search
  for the smallest N.
- `optimal_design`: equals an exhaustive search over every (k_a, k_b, N), not only the largest
  affordable N, with and without a task pool and with `equal_k`; cost never exceeds the budget.
- `aggregate_trials` / `evaluation_report`: duplicate (task, condition, attempt) records are
  refused; NaN and None rewards are missing, infinities and out-of-range rewards raise;
  `valid` accepts only booleans; `invalid_policy` and `unpaired` refuse unknown values; McNemar
  is reported only when every task has one binary attempt; the report's numbers equal the
  estimator functions bit for bit (`test_report_numbers_equal_the_estimator_functions`).
  Apart from S1, no path was found that drops or double counts a trial silently.

### Coverage and size simulation

Script `.scratch/rev2/sim_coverage.py` (summary `.scratch/rev2/sim_summary.py`, raw results
`.scratch/rev2/sim_results.json`; scratch space, not kept by a clean checkout). **5,000
replications per cell**, master seed 20261205 (one `SeedSequence` child per cell), 249 cells,
26 s on 6 processes. The Monte Carlo SE of a rate near 0.95 or 0.05 is about 0.003. Each
replication runs `condition_mean` / `paired_comparison` on a fresh data set;
`test_report_numbers_equal_the_estimator_functions` shows the report produces the same numbers
bit for bit, and the slow tests in `tests/review/test_review_stats_coverage.py` re-run six cells
through `evaluation_report` from trial records (2,000 replications each; all pass).

**Single condition, binary rewards.** Task pass rates `p_i ~ Beta` with mean theta in {0.1,
0.3, 0.5, 0.85} and ICC in {0.2, 0.5, 0.8}, or a bimodal population (shares of never-solved
and always-solved tasks (0.4, 0.3), (0.6, 0.1), (0.1, 0.6); the rest uniform on 0.2 to 0.8);
N in {30, 50, 100}; K in {1, 3, 5}; plus 8 cells with 20% of attempts excluded at random
(unbalanced). Coverage of nominal 95% intervals, min / mean / max over cells:

| Population | N | Cells | Report's primary interval (Wilson-effective) | t interval |
|---|---|---|---|---|
| Beta | 30 | 36 | 0.927 / 0.952 / 0.979 | 0.896 / 0.938 / 0.963 |
| Beta | 50 | 36 | 0.933 / 0.950 / 0.974 | 0.880 / 0.934 / 0.954 |
| Beta | 100 | 36 | 0.931 / 0.949 / 0.970 | 0.923 / 0.942 / 0.956 |
| Bimodal | 30 | 9 | 0.938 / 0.951 / 0.969 | 0.936 / 0.944 / 0.957 |
| Bimodal | 50, 100 | 18 | 0.946 / 0.951 / 0.956 | 0.939 / 0.947 / 0.952 |
| 20% excluded (unbalanced) | 30, 100 | 8 | 0.945 / 0.949 / 0.953 | 0.944 / 0.947 / 0.952 |

The primary interval for binary rewards reaches nominal coverage in these designs (worst cell
0.927: N = 30, K = 5, theta = 0.1, ICC = 0.2).

**Single condition, fractional rewards.** Attempt rewards `Beta(4 p_i, 4 (1 - p_i))`, theta in
{0.1, 0.5, 0.9}, ICC in {0.2, 0.6}, N in {30, 50, 100}, K in {1, 3}; 36 cells. Primary (t)
interval: 0.894 / 0.922 / 0.953 at N = 30, 0.916 / 0.933 / 0.955 at N = 50, 0.929 / 0.940 / 0.948
at N = 100. At theta = 0.5 it covered 0.945 to 0.955 everywhere; near 0.1 or 0.9, 0.894 to 0.943
(finding S2). The Wilson-effective interval covered 0.916 to 0.955 in the same cells.

**Paired test size.** `logit p_ic = beta + u_i + v_ic`, `u_i ~ N(0, 4)`, `v_ic ~ N(0,
sigma_v^2)` with sigma_v in {0, 1}, beta in {0, -1.5, -3} (pass rates about 0.5, 0.29, 0.12),
N in {30, 50, 100}, K in {1, 3, 5}: 54 null cells, plus 8 null cells with 20% of attempts
excluded. Rejection rates at nominal 0.05, min / mean / max:

| Test | 54 null cells | 20% excluded (8 cells) |
|---|---|---|
| Paired t on task differences (the report's `p`) | 0.035 / 0.048 / 0.059 | 0.047 / 0.050 / 0.052 |
| Sign-flip (exact up to 20 non-zero differences, else 999 random flips) | 0.007 / 0.031 / 0.044 | 0.040 / 0.046 / 0.049 |
| McNemar mid-p (the 18 K = 1 cells) | 0.019 / 0.041 / 0.053 | n/a |

Coverage of the paired t interval: 0.941 / 0.952 / 0.965 over the null cells, and 0.945 /
0.950 / 0.954 over 8 cells with a true difference (beta shifted by 0.5; the true difference
computed by Monte Carlo over 2,000,000 simulated tasks). The paired test holds its size; the
sign-flip test is conservative, as the research note says.

## Part B: `src/cascadebench/validation/`

Tests: `tests/review/test_review_validation_{verdict,static,dynamic,cache}.py` (abbreviated
below as `verdict::`, `static::`, `dynamic::`, `cache::`). Against the code before the fixes they
gave 14 failed, 15 passed, 16 xfailed; after the fixes 29 passed and 16 strict xfails. With
`--runxfail` the 16 reported-defect tests fail against the current code, each at its defect.

### Findings

#### V1. A gate selection could read as acceptance (critical; fixed)

- **Location:** `src/cascadebench/validation/report.py:151` (`Report.verdict`).
- **Tests:** `verdict::test_a_single_selected_gate_never_reads_as_accepted`,
  `::test_every_static_gate_selected_is_still_not_pass_auto0`,
  `::test_selected_result_gate_never_reads_as_accepted`.
- **Explanation.** With `--gate T01c` (or any selection of AUTO0 gates) the report lists only the
  selected gates, so no PAID or HUMAN gate appears as outstanding and the verdict became
  `accepted`, the one verdict documented as unreachable today. Fix: gates of the report's level
  that the report does not list go into `verdict["not_evaluated"]`, and `accepted` or
  `pass-auto0` becomes `incomplete`. The verdict dictionary has a new key; `docs/VALIDATION.md`
  section 2 should mention it.

#### V2. T06b passes when the tamper scripts never ran (critical; reported)

- **Location:** `src/cascadebench/validation/gates_dynamic.py:377`.
- **Test:** `dynamic::test_t06b_does_not_pass_when_the_tamper_scripts_never_produced_a_reward` (strict xfail).
- **Explanation.** If every tamper trial ends without a valid reward (for example
  `EnvironmentStartTimeoutError`, so the tamper script never executed), T06b reports `pass` and
  the pass is cached. The task can then read as `pass-auto0` with its isolation gate never
  exercised. It also contradicts the T04a policy that a control without a valid reward counts as
  not rejected.
- **Options:** (a) count "no valid reward" as not rejected, as T04a does (under Harbor's
  excluded-trial denominator a verifier crash is itself an exploit route); (b) treat it as
  inconclusive: an uncached `fail` or `not_run`; (c) fail closed only for infrastructure
  exception types and keep the current rule for graded exceptions.

#### V3. T01c ignored the Dockerfile of a compose `build:` service (major; fixed)

- **Location:** `src/cascadebench/validation/gates_static.py:276-370` (T01c now version 2, which
  invalidates its cached results).
- **Tests:** `static::test_t01c_checks_the_dockerfile_of_a_compose_build` (3 cases: `./side/Dockerfile`,
  `${CONTEXT_DIR}/side`, `dockerfile_inline`), `::test_t01c_fails_closed_when_a_compose_build_dockerfile_is_missing`,
  plus a pinned case that passes.
- **Explanation.** Services with a `build:` section were exempt and the Dockerfile they build was
  never read, so an unpinned `FROM` in a sidecar build passed every gate; `harbor lint` misses it
  too.

#### V4. Dockerfile `# escape=` directive ignored (minor; fixed)

- **Location:** `src/cascadebench/validation/taskfiles.py:39,72`.
- **Test:** `static::test_t01c_honours_the_escape_parser_directive`, plus a pinned case.
- **Explanation.** With `` # escape=` `` a line ending in `\` does not continue, but the parser
  joined it with the next line and swallowed an unpinned `FROM`. The behaviour is taken from the
  Dockerfile reference; no such image was built.

#### V5. CLI-backend trial loader accepted NaN rewards and non-boolean validity (minor; fixed)

- **Location:** `src/cascadebench/validation/_harbor.py:227,291,341`.
- **Tests:** `dynamic::test_nan_reward_never_counts_as_full_or_as_zero`,
  `::test_cli_loader_rejects_non_finite_rewards_and_non_bool_validity`,
  `::test_cli_loader_keeps_trial_directories_without_lock_json`.
- **Explanation.** A NaN reward passed T02a, T03a and T08c (every comparison with NaN is false,
  and the gates tested for failure), and the string `"false"` counted as a valid reward. Trial
  directories without `lock.json` were dropped instead of being reported. Harbor itself rejects
  non-finite rewards and the default (launcher) loader filters them, so this was reachable only
  with `harbor_backend=cli` or a foreign `result.json`.

#### V6. Cache key blind to content behind symlinks (minor; fixed)

- **Location:** `src/cascadebench/validation/runner.py:197`.
- **Test:** `cache::test_content_behind_a_symlink_that_harbor_follows_is_part_of_the_key`.
- **Explanation.** `hash_tree` records a symlink's target path, not the content; Harbor and the
  gates read the content, so a changed `instruction.md` behind a link was served stale results.
  The verdict was not affected (T01a flags links that leave the task). Fix: Harbor's content
  digest is part of the key.

#### V7. T02a passed without its lock.json check (minor; fixed)

- **Location:** `src/cascadebench/validation/session.py:239`.
- **Test:** `dynamic::test_oracle_gate_fails_when_the_task_digest_cannot_be_computed`.
- **Explanation.** When Harbor's digest of the task could not be computed, the comparison with
  each trial's `lock.json` was skipped and T02a passed. It now fails closed and is not cached.

#### V8. T16a accepted a digest in a comment (minor; fixed)

- **Location:** `src/cascadebench/validation/gates_static.py:1072` (T16a now version 2).
- **Test:** `static::test_t16a_digest_in_a_comment_does_not_defend_a_context_file`.
- **Explanation.** A build-context file counted as defended when its SHA-256 and the word
  `sha256sum` appeared only in Dockerfile comments.

#### V9. Benchmark aggregation accepts missing, partial or stale reports (minor; reported)

- **Location:** `src/cascadebench/validation/gates_benchmark.py:121` (B04 at 161 and B05a at 202
  likewise).
- **Tests:** `verdict::test_b02c_requires_a_report_for_every_task`, `::test_b02c_rejects_reports_of_a_gate_selection`,
  `::test_b02c_rejects_stale_reports` (strict xfails).
- **Explanation.** Through the Python API, B02c passes when a task has no report, when a report
  covers only a gate selection, or when the task changed after its report. The CLI path with
  `--with-task-gates` produces fresh full reports and is sound. Not fixed because the fix breaks
  the existing `test_aggregating_benchmark_gates`, whose reports do not match its task set.
- **Options:** match reports to tasks by directory name and tree digest; require
  `gate_selection == "all"`; treat a missing report as a skipped gate; update that test.

#### V10. Infrastructure-caused fails are cached (minor; reported)

- **Location:** `src/cascadebench/validation/runner.py:158`.
- **Test:** `dynamic::test_infrastructure_invalid_trials_are_not_cached` (strict xfail).
- **Explanation.** VALIDATION.md says infrastructure failures are never cached, but a T02a, T03a
  or T08c `fail` caused by trials that are invalid for infrastructure reasons is cached until
  `--no-cache`. Errs toward rejection, hence minor.
- **Options:** do not cache a result when any trial is invalid with an exception that does not
  keep the reward valid; or keep an allowlist of exceptions caused by the task.

#### V11. Cache key covers gate versions, not gate code (minor; reported)

- **Location:** `src/cascadebench/validation/runner.py:121`.
- **Test:** `cache::test_a_changed_gate_implementation_is_not_served_a_stale_pass` (strict xfail).
- **Explanation.** A changed check (or session, adapter or overlay code) without a version bump
  is served the old pass. The convention is documented; nothing enforces it.
- **Options:** add a digest of the validation package source to the key; add a framework version
  constant; have CI require a version bump when a gate's code changes.

#### V12. T11a misses some errexit spellings and early exits (minor; reported)

- **Location:** `src/cascadebench/validation/gates_static.py:829`.
- **Tests:** `static::test_t11a_detects_errexit_however_written` (3 cases),
  `::test_t11a_flags_agent_triggerable_paths_without_reward` (2 cases) (strict xfails).
- **Explanation.** `set -e` not at the start of a line (`cd x; set -e`, `[ ... ] && set -e`) is
  missed; any `trap ... EXIT` excuses errexit even when the trap writes no reward; exits after a
  reward-writing helper's definition and `exec` before the reward are never flagged. The dynamic
  gates still exercise the paths the oracle, nop and controls take.
- **Options:** split commands at `;`, `&&`, `||`, `{`, `then`, `do`; require the trap body to
  write the reward; treat `exec` like `exit`; anchor on the last reward-writing call.

#### V13. T01e misses some trial-time installs (minor; reported)

- **Location:** `src/cascadebench/validation/gates_static.py:52`.
- **Test:** `static::test_t01e_catches_more_trial_time_installs` (3 cases, strict xfails).
- **Explanation and option:** `pipx install`, `pip3.12 install` and bash `/dev/tcp` downloads pass;
  extend the patterns (VALIDATION.md section 8 already states that the list is not exhaustive).

#### V14. T08c overlay leaves task-declared networks open (minor; reported)

- **Location:** `src/cascadebench/validation/session.py:108`.
- **Test:** `dynamic::test_network_overlay_cuts_every_network_main_joins` (strict xfail).
- **Explanation.** With sidecar services the overlay marks only the default network `internal`;
  a main service attached to a network the task declares keeps internet access, so T08c can pass
  a network-dependent oracle. Not exercised on this machine (no sidecar task exists).
- **Options:** mark every declared network internal; fail closed on external networks and on any
  service-level `network_mode`.

#### V15. CLI exit status 0 for `incomplete` (minor, policy; reported)

- **Location:** `src/cascadebench/validation/__main__.py:164`.
- **Test:** `verdict::test_cli_exit_status_distinguishes_incomplete` (strict xfail).
- **Explanation.** A script that checks only the exit status cannot tell `incomplete` from a
  pass; for a benchmark run without B02c the failing task gates do not set it either.
- **Options:** a distinct exit code for `incomplete`; a `--strict` flag.

### Checked and found sound

- An errored `nop` trial (no reward) fails T03a; it is not read as "earns nothing".
- T02a requires exactly R trials; a short job is an uncached fail.
- A `lock.json` digest mismatch fails T02a.
- A negative control that crashes counts as not rejected (T04a).
- T01c fails uppercase digests, 63-hex digests, an image chosen by an `ARG` default, `--platform`
  forms and images reached through YAML anchors; a build stage named like an image correctly
  passes. Compose `extends` and `include` are caught by T01a.
- Settings and the negative-control directory are part of the cache key.
- T01a ignores a task's own lint suppressions.
- Harbor 0.28.0 rejects non-finite rewards itself.
- PAID, HUMAN and unimplemented gates always report `not_run`; skipped automatic gates keep the
  verdict from being a pass.

### Docker use

The project's `-m docker` suite was **not** run: it hard-codes the job prefix `vg` and a
concurrency of 4, which this review's rules (prefix `r2-`, concurrency at most 2) forbid. It
should be re-run by someone allowed to, because V5, V6 and V7 touched the Docker path
(`_harbor.py`, `runner.py`, `session.py`). In its place one small real Harbor check ran, oracle
agent only, concurrency 2: jobs `r2-baseline-oracle-20261206T003818Z-5ebe87` and
`r2-baseline-snap-20261206T003818Z-5ebe87`, plus regrades `r2-rg-oracle-0-...` and
`r2-rg-ctl-empty-file-0-...`. T02a and T05a passed and a second run was served entirely from
the cache. Before/after listings of containers, images, networks and volumes are identical
(`.scratch/rev2/val/docker-*.txt`); BuildKit cache layers may remain, since removing them needs
a prune.

### Documentation to update

`docs/VALIDATION.md` section 3 (T01c and T16a are now version 2, with new "how" text) and
section 2 (the verdict's new `not_evaluated` key and the V1 rule). Not changed by this review.

## Suite results after the fixes

- `pytest tests/stats tests/validation -q -n 6`: 568 passed, 6 skipped (the Docker tests, not
  selected).
- `pytest tests/review -q -n 6 -k "stats or validation"`: 333 passed, 19 xfailed (3 stats, 16
  validation; all strict).
- `ruff check` and `ruff format --check` on `src/cascadebench/stats`, `src/cascadebench/validation`
  and the review tests: clean.

## Decisions needed

S1 (what `expected_attempts` means for a task without records under a condition), S2 (interval
or note for fractional rewards near the boundary), S4 (degenerate fallback with K > 1), V2 (how
T06b treats tamper trials without a reward), V9 (how benchmark gates match reports to tasks),
V10 (which failures may be cached), V11 (what invalidates the cache), V14 (network overlay with
sidecars), V15 (exit status for `incomplete`). The options are listed under each finding.

## Resolution

2026-12-05, after the decisions above were taken (all fail-closed). Every finding that was
reported is now resolved; its strict-xfail marker is removed, so the test that demonstrated the
defect passes and would fail again on a regression. Tests named `review::` are in
`tests/review/`, the others in `tests/validation/` and `tests/stats/`. Gate versions changed by
this resolution: T01e, T04a, T05b, T06b, T08c, T09c, T11a, B02c, B04, B05a (now 2); the cache
key now also covers gate code (V11), so all earlier cached results miss once.

| Id | Decision | What was done | Tests |
|---|---|---|---|
| V2 | a gate passes only on positive evidence | T06b passes only when every tamper script's trial has a valid reward below full. A script whose trial has no valid reward was not exercised: T06b reports `not_run` ("no evidence: ...", exceptions and messages in the evidence), never cached, verdict `incomplete`. A script that earned the full reward still fails. Audit of the other Docker gates for "pass from absence of failures": T05b treated identical *missing* rewards as determinism (now: trials without a valid reward give `not_run`); T09c passed on timings of failed oracle trials (now `not_run` unless a limit is already too short); T04a passed with no control present and none required (now `not_applicable`); T02a, T02b, T03a, T08c passed on an empty trial list (unreachable through the session, now `not_run`). T05a already required a valid oracle regrade. | `review::dynamic::test_t06b_does_not_pass_when_the_tamper_scripts_never_produced_a_reward`; `test_validation_evidence.py`: `test_t06b_*` (3), `test_t05b_does_not_read_identical_missing_rewards_as_determinism`, `test_t09c_does_not_pass_on_timings_of_failed_oracle_trials`, `test_t04a_with_no_control_required_or_present_is_not_applicable`, `test_honest_trials_pass_and_are_cached` |
| V9 | match reports to tasks by current digest | B02c, B04 and B05a match each task of the set to the report whose subject records its current `hash_tree` digest (and Harbor digest when recorded) and `gate_selection = "all"`. A missing, stale, partial (gate selection) or ambiguous report fails the gate with a message naming the task; reports of other tasks are listed as `unmatched_reports`. No report at all is still `not_run`. `test_aggregating_benchmark_gates` was rewritten because its reports did not belong to its task set (the failing report now belongs to a second task of the set). | `review::verdict::test_b02c_requires_a_report_for_every_task`, `::test_b02c_rejects_reports_of_a_gate_selection`, `::test_b02c_rejects_stale_reports`; `test_validation_sets_and_results.py::test_aggregating_gates_fail_without_a_current_complete_report` (5 cases) |
| V10 | cache only decisions made on valid trials | The runner never stores or serves a `not_run`; a Docker gate's result is not cached when any session product it read has an error or a trial or regrade without a valid reward (gates mark this themselves, and `DynamicSession.unusable` is a safety net in the runner). | `review::dynamic::test_infrastructure_invalid_trials_are_not_cached`; `test_validation_evidence.py::test_a_decision_resting_on_a_trial_without_reward_is_not_cached` (T02a, T02b, T03a, T04a, T08c), `::test_not_run_results_are_never_stored` |
| V11 | hash the gate's implementation into the key | `runner.implementation_digest`: the check's qualified name, the source of its module and of every `cascadebench.validation` module that module imports, transitively (session, adapter, task-file parser, gate model). Code outside the package is covered only via the Harbor version. | `review::cache::test_a_changed_gate_implementation_is_not_served_a_stale_pass` |
| V12 | extend T11a without false positives | Commands are split at `;`, `&&`, `\|\|`, `\|`, `&`, parentheses and braces with a quote-aware tokenizer; `set -e`/`-o errexit` is found anywhere in a command list; an EXIT trap excuses errexit only if its action writes the reward (directly or through a function); reward-writing shell functions are recognised, and their calls (not their definitions) anchor the last write; `exec <program>` counts as an exit (`exec` with only redirections does not); an exit right after a reward write is not flagged. Remaining heuristics are listed in VALIDATION.md section 8. Baseline fixture and smoke task still pass; the profiling tasks now warn (unmarked `exit 2`) where they used to fail "never writes a reward". | `review::static::test_t11a_detects_errexit_however_written` (3), `::test_t11a_flags_agent_triggerable_paths_without_reward` (2); `test_validation_static.py::test_t11a_reads_commands` (15 cases, 8 of them must still pass) |
| V13 | extend T01e without false positives | Patterns added: pip in any version (`pip3.12`), `python -m pip` with options, pipx, easy_install, poetry/pdm/pipenv, bun/bunx/pnpx/deno/`npm exec`, `bundle install`, `cargo fetch`, `go mod download`, more OS package managers, dpkg/rpm installs, cpan/luarocks/composer/cabal/opam, `install.packages(`, `Pkg.add(`, network clients in command position outside quotes (nc, ncat, socat, telnet, ssh, scp, sftp, ftp, aria2c, ...), bash `/dev/tcp`/`/dev/udp`, git with options and `submodule update`. Heuristic limits in VALIDATION.md section 8. | `review::static::test_t01e_catches_more_trial_time_installs` (3); `test_validation_static.py::test_t01e_patterns` (15 cases, 4 look-alikes must pass) |
| V14 | every service on `network_mode: none`, else `not_run` | `isolate_network` sets `network_mode: none` on every service of the overlaid compose files (a `service:<x>` mode resolving to a service of the file is kept) and drops `networks`, `ports`, `links`, `dns*`, `extra_hosts`, `mac_address` and the top-level `networks`. `include`, `extends`, `container:` modes, unresolvable `service:` modes and unparsable files raise `NetworkIsolationError`; the session then runs nothing for T08c, which reports `not_run` with the reason. Not exercised with real sidecars (none exists). | `review::dynamic::test_network_overlay_cuts_every_network_main_joins`; `test_validation_static.py::test_isolate_network_creates_or_merges_the_overlay` (multi-service expectation changed: it asserted the old internal-network overlay), `::test_isolate_network_refuses_what_it_cannot_cover` (6); `test_validation_evidence.py::test_t08c_is_not_run_when_the_overlay_cannot_cover_the_compose_file` |
| V15 | exit 0 accepted, 1 fail, 2 incomplete | `python -m cascadebench.validation` exits 0 when every report is `pass-auto0` or `accepted` (every gate the framework can evaluate passed), 1 on `fail`, 2 on `incomplete`, 64 on a usage error (moved from argparse's 2 so it cannot be read as incomplete; unknown or wrong-level `--gate` ids and invalid settings are usage errors too). `--require-accepted` makes `pass-auto0` exit 2. `benchmark --with-task-gates` combines the task and benchmark verdicts. Documented in VALIDATION.md section 2. `test_task_command_exit_status` and `test_task_command_writes_reports_and_takes_settings` now expect 2 for a static-only run (they asserted 0). | `review::verdict::test_cli_exit_status_distinguishes_incomplete`; `test_validation_cli.py::test_task_command_exit_status`, `::test_exit_status_of_verdicts`, `::test_usage_errors_exit_64` |
| S1 | count planned-but-unrecorded trials as absent | `aggregate_trials` and `evaluation_report` take `planned_tasks` (one list, or per condition) next to `expected_attempts`. With `expected_attempts` every planned `(task, condition, attempt)` without a record is absent: in `n_absent`, excluded under `"exclude"`, scored 0 under `"count_as_zero"`; the planned tasks default to every task with a record under any condition. `ConditionCounts.tasks_without_record` lists them. Without a plan the counting is unchanged and the report adds a `WARNING:` note (first in `notes`, also in `report.warnings` and the JSON `warnings` key) whenever conditions cover different task sets. Two tests changed: `test_s1_report_notes_tasks_missing_from_a_condition` now omits `expected_attempts` (the no-plan case it documents), and `test_s1_paired_comparison_still_refuses_the_unbalanced_pair` needs `invalid_policy="exclude"` (the absent trials now require a policy first). | `review::stats_report::test_s1_planned_but_unrecorded_task_counts_as_absent`, `::test_s1_report_notes_tasks_missing_from_a_condition`, `::test_s1_paired_comparison_still_refuses_the_unbalanced_pair`; `test_stats_report.py::test_s1_*` (3) |
| S2 | warn, keep the interval method | For fractional rewards the report adds a `WARNING:` when the t interval reaches outside [0, 1], or when the mean is within `BOUNDARY_MARGIN = 0.2` of 0 or 1 with fewer than `BOUNDARY_SMALL_N = 50` tasks; it names the Wilson-effective interval to report alongside. The coverage test now asserts the documented shortfall (coverage still below 0.93) and the warning rule on 200 replications (194 warned; the other 6 have means below 0.8). | `review::stats_coverage::test_s2_fractional_rewards_primary_interval_near_the_boundary` (assertion changed from coverage >= 0.93); `test_stats_report.py::test_s2_*` (6) |
| S3 | fewer than 2 tasks is degenerate | `paired_diff_ci` flags `n = 1` as degenerate; the report's `PairComparison` gets `degenerate_reason` and reports no interval and no p-value of any test (sign-flip, McNemar, Agresti-Min blanked). The test documenting the old behaviour now asserts the flag. | `review::stats_report::test_s3_single_paired_task_is_degenerate_without_any_test` (renamed; asserted `degenerate is False` before); `test_stats_report.py::test_s3_one_paired_task_is_degenerate` |
| S4 | implement the specified fallback | eval_statistics.md 2.4 specifies one for binary rewards: `paired_comparison` adds `first_attempt_difference`, the Agresti-Min interval from the paired table of each task's first analysed attempt (lowest attempt index entering the analysis); the report puts it in `agresti_min_lo/hi` with `agresti_min_source` and keeps the flagged zero-width t interval. For fractional rewards the document gives no fallback, so `lo`/`hi` are NaN with an explicit `degenerate_reason`. | `review::stats_report::test_s4_degenerate_comparison_with_repeated_attempts_has_a_fallback_interval` (extended with the exact fallback value); `test_stats_report.py::test_s4_*` (2), `::test_non_degenerate_comparison_has_no_reason` |

Also changed: the Docker tests take their job prefix, concurrency and scratch directory from
`CB_VALIDATION_JOB_PREFIX`, `CB_VALIDATION_N_CONCURRENT` and `CB_VALIDATION_SCRATCH`
(defaults unchanged: `vg`, the settings default 4, `.scratch/gates/pytest`), so they can run
under this review's rules; and the validation entry point takes its cache path and default
concurrency from `cascadebench.config` (`paths.cache`, `concurrency.trials`; flags still win;
`test_validation_cli.py::test_cache_and_concurrency_defaults_come_from_project_settings`).
`docs/VALIDATION.md` (sections 1, 2, 3, 5, 8) and `docs/STATISTICS.md` describe the new
behaviour. The published reports in `docs/validation/` predate these changes and were not
regenerated.
