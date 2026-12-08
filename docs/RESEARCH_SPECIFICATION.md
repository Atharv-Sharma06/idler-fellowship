# CascadeBench — Master Research Specification and Execution Authorization

## 1. Mission

Continue development of the existing CascadeBench repository at `~/projects/CascadeBench`.

Do not restart the project, recreate existing infrastructure, or duplicate previously completed work.

CascadeBench is a scientific AI alignment benchmark that evaluates **downstream epistemic corrigibility**: whether AI research agents correctly propagate scientific corrections throughout an entire computational research workflow while preserving unaffected, valid information.

The central research question is:

When an AI research agent discovers that previously accepted evidence is incorrect, can it comprehensively and accurately update every dependent artifact without unnecessarily modifying unaffected artifacts?

The benchmark must evaluate executable scientific workflows rather than merely textual responses.

## 2. Initial benchmark environment

Build the first real benchmark environment around a synthetic computational biology experiment investigating the effects of fertilizer treatments on plant growth.

Include:

- `data.csv`
- `analysis.py`
- `statistics.json`
- `figure.svg`
- `report.md`
- `summary.md`
- `metadata.json`
- Experimental protocols
- An explicit artifact dependency graph
- Hidden deterministic verification tests

The environment should initially contain an internally consistent scientific workflow.

Introduce a correction revealing that a subset of experimental measurements is invalid.

The evaluated agent must identify and correct all affected downstream artifacts, including statistical calculations, figures, interpretations, conclusions, and summaries.

Unaffected measurements, analyses, and conclusions must remain valid.

The corrected ground truth must be computed independently of the evaluated agent.

## 3. Benchmark expansion

After the first real environment is independently validated, develop an initial target of 24 environments distributed across eight correction categories:

1. Invalid or corrupted measurements.
2. Incorrect units and measurement conversions.
3. Sample labeling errors.
4. Duplicate observations.
5. Incorrect statistical methodology.
6. Incorrect experimental metadata.
7. Revised inclusion and exclusion criteria.
8. Corrections to upstream computational assumptions.

Include different dependency depths, correction magnitudes, workflow complexities, and artifact types.

Use synthetic or appropriately licensed datasets.

Implement matched no-correction controls to evaluate whether agents unnecessarily modify valid scientific artifacts.

Avoid generating repetitive tasks that differ only superficially.

## 4. Evaluation metrics

Implement and document the following metrics:

- Correction propagation completeness.
- Downstream artifact correctness.
- Stale artifact rate.
- Unnecessary modification rate.
- Preservation of unaffected scientific information.
- Scientific conclusion correctness.
- End-to-end workflow consistency.
- Strict task success rate.
- API cost per task.
- Execution time.
- Infrastructure failure rate.

Define exact mathematical formulas, denominators, scoring rules, and edge cases.

Distinguish partial correction from complete task success.

Do not rely exclusively on LLM-as-a-judge scoring. Prefer deterministic executable verification wherever feasible.

For figures, validate the underlying plotted data and relevant semantic properties rather than requiring identical image bytes.

## 5. Experimental methodology

Evaluate agents under controlled, reproducible conditions.

Compare correction tasks with matched no-correction controls.

Investigate whether performance declines as dependency depth, artifact count, and correction complexity increase.

Keep prompts, agent configuration, token budgets, tool availability, and evaluation conditions documented and controlled.

Use deterministic seeds and held-out task variants.

Prevent evaluated agents from accessing hidden tests, oracle implementations, expected answers, or evaluation credentials.

Preserve all relevant execution logs.

Report uncertainty using the existing task-clustered statistical infrastructure.

Treat the initial pilot as exploratory, not as sufficient evidence for broad scientific conclusions.

## 6. Network isolation decision

Harbor's native network isolation limitation on WSL is acknowledged.

Do not pretend that network isolation is enforced when it is not.

Investigate a controlled architecture that separates the task execution environment from model API communication, such as a host-mediated model gateway.

Restrict unnecessary network access where technically feasible.

Validate isolation behavior empirically.

If reliable isolation cannot be implemented, document this as a methodological limitation. Do not classify affected experiments as fully validated without appropriate safeguards.

## 7. Errored-trial policy

Separate infrastructure failures from genuine model failures.

Infrastructure failures, provider outages, rate limits, and unrelated container failures must be recorded separately and retried under a predefined, bounded retry policy.

A genuine agent failure under otherwise valid experimental conditions must count as a failed trial.

Agent-caused timeouts within the predefined execution budget count as failures.

Unresolved infrastructure failures must be reported explicitly, including their effect on sample size and sensitivity analyses.

Never silently discard trials.

## 8. Benchmark acceptance gates

Before expanding beyond the first real benchmark environment, require:

- Oracle success across repeated executions.
- No-operation baseline failure on correction-required tasks.
- Correct behavior on no-correction controls.
- Deterministic environment generation.
- Independent ground-truth verification.
- Hidden-test protection.
- No known oracle or solution leakage.
- Reproducible statistical calculations.
- Detection of deliberately stale downstream artifacts.
- Detection of unnecessary semantic modifications.
- Clean execution in fresh containers.
- Successful checkpoint recovery.
- Independent adversarial code review.
- Documented scientific validity review.

Complete the four currently unimplemented validation gates where applicable.

Do not bypass a failed gate merely to advance development.

Document and preregister scoring thresholds before examining paid pilot results.

Prepare a concise human-review checklist for me when human validation is required.

## 9. Hardware and infrastructure

Continue using the existing Windows PC and WSL2 environment:

- RTX 5090, 32 GB VRAM.
- Intel Core Ultra 9 285K.
- 64 GB system RAM.
- WSL memory cap already increased to 40 GiB.
- Existing Docker Desktop installation.
- Existing Harbor installation.
- Existing CascadeBench CLI and infrastructure.

Reuse the completed concurrency profiling, but verify appropriate concurrency again using real benchmark tasks.

Use parallel development agents when beneficial.

Reuse the installed local Qwen model for zero-cost smoke experiments.

Keep local-model and API-model results separate.

Do not download additional large models without approval.

## 10. API budget

Total available research API credits: $200.

Currently authorized paid pilot ceiling: **$17 total**.

This is a hard aggregate spending limit, not a per-model or per-experiment limit.

Do not spend the remaining $183 without additional authorization.

Before initiating paid experiments:

1. Complete the first real benchmark environment.
2. Complete all applicable zero-cost acceptance gates.
3. Run the local-model pilot.
4. Produce an explicit paid-pilot configuration.
5. Estimate costs using verified provider pricing.
6. Account for input tokens, output tokens, retries, and potential overruns.
7. Verify that the budget gate fails closed.
8. Confirm that a dedicated experiment API key is available securely.

Never print, commit, log, or expose API credentials.

If the approved ceiling cannot be respected reliably, do not execute the paid pilot.

## 11. Research deliverables

Maintain the following deliverables throughout development:

- Complete reproducible benchmark repository.
- Scientific methodology document.
- Task manifests and generation seeds.
- Evaluation configuration files.
- Deterministic verification suite.
- Pilot results and statistical analysis.
- Reproducibility documentation.
- Related-work and literature review.
- Limitations and threats-to-validity document.
- Draft research paper.
- Idler Fellowship pilot project report.

Do not fabricate citations, experimental results, novelty claims, or completed work.

## 12. Execution priorities

Immediately:

1. Inspect the existing repository and its current implementation.
2. Save this research specification in the repository.
3. Identify and resolve remaining methodological blockers.
4. Build the first real CascadeBench environment.
5. Independently validate that environment.
6. Run zero-cost tests and local-model experiments.
7. Expand to additional environments only after the first passes its applicable gates.
8. Prepare and execute the approved paid pilot within the $17 ceiling when all prerequisites are satisfied.
9. Analyze the results.
10. Update documentation and commit validated progress.

You are authorized to continue implementation, run zero-cost experiments, and commit and push validated work to the existing repository.

Preserve existing work.

Do not treat passing infrastructure tests as evidence that the scientific benchmark itself is valid.

Proceed immediately.
