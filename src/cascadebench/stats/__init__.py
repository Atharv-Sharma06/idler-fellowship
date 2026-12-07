"""Statistics for agentic benchmark evaluations with repeated attempts per task.

The task is the unit of analysis: attempts on a task are averaged within the
task first, and all inference is across tasks.  Derivations, sources and
known-answer values are in ``docs/research/eval_statistics.md``; the user
guide is ``docs/STATISTICS.md``.

Entry points
------------
``evaluation_report``
    Trial records in, per-condition estimates and multiplicity-adjusted paired
    comparisons out, with the trial counts a paper must report.
``aggregate_trials``
    Trial records to per-task tables (``TrialTable.scores``,
    ``TrialTable.paired``), with explicit policies for invalid trials and
    unpaired tasks.
``condition_mean``, ``paired_comparison``
    The primary analyses from attempt-level scores of one condition, or of two
    conditions on the same tasks.

Everything is a pure function.  Functions that use random numbers take an
explicit ``numpy.random.Generator``.  Importing this package imports numpy and
scipy only.
"""

from cascadebench.stats.bootstrap import (
    BootstrapCI,
    bootstrap_mean_ci,
    cluster_bootstrap_ci,
    paired_cluster_bootstrap_ci,
)
from cascadebench.stats.comparisons import (
    McNemarResult,
    PairedBinaryDifference,
    PairedBinaryTable,
    PairedComparison,
    PairedDifference,
    SignFlipResult,
    WelchDifference,
    mcnemar,
    paired_binary_diff_ci,
    paired_binary_table,
    paired_comparison,
    paired_diff_ci,
    sign_flip_pvalue,
    welch_diff_ci,
)
from cascadebench.stats.data import (
    ConditionCounts,
    InvalidTrialsError,
    PairedScores,
    TaskScores,
    Trial,
    TrialTable,
    UnpairedTasksError,
    aggregate_trials,
)
from cascadebench.stats.design import (
    PairedDesign,
    RequiredTasks,
    SingleDesign,
    TypeSM,
    VarianceSplit,
    binary_variances,
    design_effect,
    effective_sample_size,
    mde_from_se,
    optimal_design,
    optimal_design_single,
    optimal_k_continuous,
    paired_design,
    power_from_se,
    required_tasks,
    se_diff_paired,
    se_diff_unpaired,
    se_mean,
    type_s_m,
    var_delta,
)
from cascadebench.stats.means import (
    ClusteredMean,
    ConditionMean,
    MeanEstimate,
    StratifiedMean,
    TaskMeans,
    clustered_mean_se,
    condition_mean,
    conditional_se,
    mean_ci,
    stratified_mean_se,
    task_means,
)
from cascadebench.stats.multiplicity import benjamini_hochberg, holm
from cascadebench.stats.proportions import (
    BinomialInterval,
    EffectiveWilsonInterval,
    binomial_interval,
    wilson_effective_interval,
)
from cascadebench.stats.reliability import pass_at_k, pass_hat_k, task_pass_at_k, task_pass_hat_k
from cascadebench.stats.report import (
    ConditionEstimate,
    EvaluationReport,
    PairComparison,
    evaluation_report,
)
from cascadebench.stats.sequential import (
    GroupSequentialBounds,
    crossing_probability,
    group_sequential_bounds,
    repeated_looks_alpha,
)
from cascadebench.stats.variance import (
    PairedVarianceComponents,
    VarianceComponents,
    paired_variance_components,
    variance_components,
)

__all__ = [
    "BinomialInterval",
    "BootstrapCI",
    "ClusteredMean",
    "ConditionCounts",
    "ConditionEstimate",
    "ConditionMean",
    "EffectiveWilsonInterval",
    "EvaluationReport",
    "GroupSequentialBounds",
    "InvalidTrialsError",
    "McNemarResult",
    "MeanEstimate",
    "PairComparison",
    "PairedBinaryDifference",
    "PairedBinaryTable",
    "PairedComparison",
    "PairedDesign",
    "PairedDifference",
    "PairedScores",
    "PairedVarianceComponents",
    "RequiredTasks",
    "SignFlipResult",
    "SingleDesign",
    "StratifiedMean",
    "TaskMeans",
    "TaskScores",
    "Trial",
    "TrialTable",
    "TypeSM",
    "UnpairedTasksError",
    "VarianceComponents",
    "VarianceSplit",
    "WelchDifference",
    "aggregate_trials",
    "benjamini_hochberg",
    "binary_variances",
    "binomial_interval",
    "bootstrap_mean_ci",
    "cluster_bootstrap_ci",
    "clustered_mean_se",
    "condition_mean",
    "conditional_se",
    "crossing_probability",
    "design_effect",
    "effective_sample_size",
    "evaluation_report",
    "group_sequential_bounds",
    "holm",
    "mcnemar",
    "mde_from_se",
    "mean_ci",
    "optimal_design",
    "optimal_design_single",
    "optimal_k_continuous",
    "paired_binary_diff_ci",
    "paired_binary_table",
    "paired_cluster_bootstrap_ci",
    "paired_comparison",
    "paired_design",
    "paired_diff_ci",
    "paired_variance_components",
    "pass_at_k",
    "pass_hat_k",
    "power_from_se",
    "repeated_looks_alpha",
    "required_tasks",
    "se_diff_paired",
    "se_diff_unpaired",
    "se_mean",
    "sign_flip_pvalue",
    "stratified_mean_se",
    "task_means",
    "task_pass_at_k",
    "task_pass_hat_k",
    "type_s_m",
    "var_delta",
    "variance_components",
    "welch_diff_ci",
    "wilson_effective_interval",
]
