# Statistics guide

`cascadebench.stats` turns trial records into the numbers a paper reports: per-condition mean
rewards with intervals, paired comparisons with multiplicity-adjusted p-values, and the trial
counts. It also plans experiments (standard error, minimum detectable effect, tasks needed,
budget split). Derivations, sources, simulation evidence and the known answers the tests check
are in [research/eval_statistics.md](research/eval_statistics.md); section numbers below refer
to it.

One rule runs through everything: **the task is the unit of analysis.** Attempts on a task are
averaged within the task first; all inference is across tasks (section 2.4). Every function
that takes attempt-level scores does this for you.

## Which function for which question

| Question | Function |
|---|---|
| Everything for a set of conditions, from raw trial records | `evaluation_report(records, pairs, ...)` |
| Records to per-task tables, with invalid-trial and unpaired-task policies | `aggregate_trials(...)`, then `.scores(c)`, `.paired(a, b)`, `.counts(c)` |
| Mean reward of one condition, with task-clustered SE, t and Wilson intervals | `condition_mean(scores)` |
| Is B better than A on the same tasks? | `paired_comparison(a, b)` (paired t on per-task differences, sign-flip test, McNemar mid-p and Agresti-Min at K = 1) |
| Mean of one value per unit (task means, differences, family means) | `mean_ci`, `paired_diff_ci` |
| Attempts or tasks clustered by task or family | `clustered_mean_se(values, clusters, weights=...)` |
| Families as fixed strata | `stratified_mean_se` |
| Pass rate from x successes in n independent trials | `binomial_interval` (Wilson, Clopper-Pearson, Agresti-Coull, Jeffreys) |
| Pass rate from several attempts per task | `wilson_effective_interval` (via `condition_mean`) |
| Bootstrap interval (percentile or BCa), resampling tasks | `cluster_bootstrap_ci`, `paired_cluster_bootstrap_ci`, `bootstrap_mean_ci` |
| Conditions run on different task samples | `welch_diff_ci` on task means |
| K = 1 binary outcomes | `paired_binary_table`, `mcnemar`, `paired_binary_diff_ci` |
| Several comparisons | `holm` (confirmatory), `benjamini_hochberg` (exploratory) |
| How much noise is attempt-to-attempt vs task-to-task? | `variance_components`, `paired_variance_components` |
| pass@k, pass^k | `task_pass_at_k`, `task_pass_hat_k`, then `mean_ci` |
| Only the fixed task set matters (estimand E3) | `conditional_se` |
| SE / MDE / power of a planned design | `se_mean`, `se_diff_paired`, `paired_design`, `mde_from_se`, `power_from_se` |
| How many tasks for a target effect? | `required_tasks` |
| How to split a budget between tasks and attempts | `optimal_k_continuous` (K*), `optimal_design`, `optimal_design_single` (integer search with a task pool) |
| Is a small effect worth chasing? | `type_s_m` (power, wrong-sign rate, exaggeration) |
| Interim looks | `repeated_looks_alpha`, `group_sequential_bounds` |

Inputs for attempt-level scores: a `TaskScores` / `PairedScores`, a 2-D array (tasks x
attempts, NaN = missing attempt), or ragged per-task lists. Results are frozen dataclasses.
Functions that use random numbers take an explicit `numpy.random.Generator`.

## Default analysis plan

```python
import numpy as np
from cascadebench import stats

records = [...]  # dicts or objects: task_id, condition, attempt, reward (or None), valid (optional)
report = stats.evaluation_report(
    records,
    pairs=[("treatment", "control")],     # the pre-registered confirmatory family
    invalid_policy="exclude",              # primary; rerun with "count_as_zero" as sensitivity
    expected_attempts=3,                   # the plan: unrecorded planned trials count as absent
    unpaired="error",                      # refuse tasks missing from one condition
    adjustment="holm",                     # "bh" for exploratory families
    rng=np.random.default_rng(20261205),   # seed from the analysis plan
)
print(report.to_json())                    # estimates, intervals, p, p_adjusted, counts, notes
```

Before running, plan with `paired_variance_components` on a pilot (K >= 2) and
`optimal_design` / `required_tasks`; freeze N, K, the family and the policies (section 2.11).

**Pass the plan.** With `expected_attempts=K` every planned `(task, condition, attempt)`
without a record counts as absent: it is in `counts.n_absent`, excluded under
`invalid_policy="exclude"` (counted in `n_excluded`) and scored 0 under `"count_as_zero"`. The
planned tasks are `planned_tasks` if given (one list, or one per condition for an unpaired
design), otherwise every task that has a record under any condition, so a task the runner never
recorded under one condition is counted there instead of silently shrinking that condition's
task set. `counts.tasks_without_record` lists such tasks. Without any plan the old counting
applies and the report warns when conditions cover different task sets (next section).

## Reading the report: warnings and degenerate results

`report.notes` lists everything a reader of the numbers needs. Notes that qualify a headline
number start with `WARNING:`, come first, and are repeated in `report.warnings` (a `warnings`
key in `to_dict()`/`to_json()`):

- **Different task sets** (no plan given): a condition lacks records for some tasks seen under
  another condition. Its mean covers fewer tasks and is not comparable with the others. Pass
  `expected_attempts` (and `planned_tasks` for an unpaired design) to count those trials.
- **Planned conditions without records**: a condition named in `expected_attempts` or
  `planned_tasks` has no record at all and is not in the report.
- **Fractional rewards near a boundary**: the rewards are not all 0/1 (so the primary interval
  is the t interval) and either the t interval reaches outside [0, 1], or the mean is within
  `BOUNDARY_MARGIN = 0.2` of 0 or 1 with fewer than `BOUNDARY_SMALL_N = 50` tasks. There the t
  interval is approximate and can under-cover (0.89 to 0.94 for means near 0.1 or 0.9 at N = 30
  to 100 in the review's simulation; section 5.5). The interval method is not changed; report
  the Wilson-effective interval (`wilson_lo`, `wilson_hi`) alongside and add tasks if the
  boundary matters.

A comparison is `degenerate`, with `degenerate_reason`, when:

- **it has fewer than 2 paired tasks**: no interval and no p-value of any test (`lo`, `hi`,
  `p`, `sign_flip_p` are NaN, null in JSON; no McNemar or Agresti-Min);
- **every per-task difference is the same**: the t interval has zero width. For binary
  rewards cite the Agresti-Min interval (`agresti_min_lo`, `agresti_min_hi`): with one attempt
  per task the usual one, with more the fallback of section 2.4 computed from each task's first
  analysed attempt (lowest attempt index that enters the analysis), as `agresti_min_source`
  says. For fractional rewards section 2.4 gives no fallback, so `lo` and `hi` are NaN. `p` is
  1 when every difference is 0 and NaN otherwise (never 0).

## Pitfalls the API guards against

- **Pooling attempts as independent** (SE too small by `sqrt(1 + (K-1) ICC)`): every
  attempt-level entry point averages within tasks; `binomial_interval` documents that it is for
  independent trials only.
- **Attempt-level McNemar with K > 1** (type I error up to 22%): `paired_comparison` reports
  McNemar only when every task has one binary attempt.
- **Silent handling of failed trials**: `aggregate_trials` raises `InvalidTrialsError` until
  you choose `invalid_policy`; every count (flagged, missing reward, absent) is reported.
- **Unbalanced pairs**: a task with rewards under one condition only raises
  `UnpairedTasksError` unless `unpaired="drop"`; dropped tasks are listed.
- **Tasks missing from a condition**: with a plan (`expected_attempts`, `planned_tasks`) their
  trials count as absent; without one the report warns that the task sets differ.
- **Hierarchical bootstrap inflation** (SE up to `sqrt(2)` too large): bootstraps resample
  tasks; the two-stage version is opt-in (`resample_attempts=True`) and documented as a
  conservative sensitivity analysis.
- **Hidden randomness**: no default seeds; Monte Carlo paths require a `Generator`.
- **Degenerate data** (all task means equal, one task, one paired task, all differences
  equal): flagged `degenerate` (with a reason in the report), NaN where a quantity is
  undefined, never a p-value of 0 or a zero-width interval presented as certainty.
- **Normal critical values at small N**: t with N-1 degrees of freedom throughout.
- **NaN power from scipy's noncentral t** (section 4.5): the far tail is treated as 0.
- **Estimand confusion**: weights in `clustered_mean_se` must be chosen explicitly
  (task-weighted vs attempt-weighted); `conditional_se` states that it is the fixed-benchmark
  estimand only.

## Pair-level analysis (`cb analyze`)

For runs whose tasks carry matched pairs, `cb analyze` adds a pair-level report
(`docs/METRICS.md` section 11, `docs/CLI.md`). The unit of an arm is its **cell**, one
(condition, pair, arm), whose attempts are averaged first; the pair is the unit of every joint
outcome; the arms are never pooled or differenced. A pair is the correction task and its control
only: a clean-arm task of the same pair (`task_metadata.arm = "clean"`) never enters it and is
reported apart as counts, with no interval and no test (`docs/METRICS.md` 11.1). It calls the
functions above and adds no estimator. Which interval is used where:

| Quantity | Interval or test | Function |
|---|---|---|
| mean over pairs of the per-pair success rate, per (condition, arm) | Wilson interval on the effective sample size from the pair-level standard error (never a t interval for a rate) | `condition_mean` (`wilson_effective_interval`) |
| pair-level joint success | none (descriptive) | - |
| clean arm, per condition: instances, attempts, passes | none (counts only, never compared) | - |
| Youden-type index J = mean(c) + mean(k) - 1 | t interval on the per-pair values c + k - 1, exact two-sided sign-flip test (Monte Carlo above 40 non-zero values), flagged degenerate when all values are equal | `paired_diff_ci`, `sign_flip_pvalue` |
| difference between two conditions on their shared pairs (check c: the design's resolution, not a claim of the pilot) | t interval of the per-pair differences, flagged degenerate; compared with the minimum detectable difference of the design | `paired_diff_ci`, `se_diff_paired`, `mde_from_se` |
| any bootstrap | not computed (P9: not below about 20 pairs; none is offered) | - |

Two denominator policies are always computed, **per cell** and with the names of the
invalid-trial policies: `exclude` leaves a cell with fewer than `min_valid_attempts` valid attempts
out, `count_as_zero` counts it as a failed cell; the attempt-level policies of
`evaluation_report` above are unchanged. The number of attempts a pair-level interval may count is
capped at the valid trials (`n_max`), as in `condition_mean`; with every pair at 0 or 1 but not all
equal the effective sample size is the number of pairs minus one. The minimum detectable difference
of the claim checks uses the planning variances of the scientific-validity review (section 6.2),
printed as assumptions beside it: no power is estimated from the run. All of this is validated for
the pilot's size (4 to 12 pairs) only by the review's simulation of intervals (coverage 0.91 to
0.99 for the Wilson interval at those sizes), not by the tests of this package, which check the
formulas against the shipped functions and an independent enumeration.

## Limits

Validated by simulation (section 5) for N >= 20 and K <= 5 with balanced attempts; family
clustering with few families, unbalanced designs beyond the paired-variance check in the tests,
and the t-statistic use of group-sequential boundaries are not validated. With fewer than 20
tasks the report adds a note. For fractional rewards near 0 or 1 the primary t interval
under-covers below about 50 tasks; the report warns but keeps the method (review finding S2).
Statistical care does not repair an invalid grader.
