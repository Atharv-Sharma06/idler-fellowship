# Statistics for small-budget LLM and agent evaluations

Research note and implementable specification. Written 2026-12-05.

**Scope.** How to design and analyse an experiment that compares a few conditions (models,
prompts, harness settings) on N tasks with K attempts per task and condition, with binary or
[0,1] rewards, when the whole experiment has to fit in a few hundred dollars of API credit.

**How claims are labelled.**

| Label | Meaning |
|---|---|
| [read] | Taken from a source that was opened and read for this note. Section 1 says how much of each source was read. |
| [computed] | A number computed for this note in the project virtualenv (Python 3.13.18, numpy 2.5.5, scipy 1.18.1, statsmodels 0.15.0). Section 6 lists the scripts. |
| [simulated] | A result of the Monte Carlo studies summarised in section 5. |
| [derived] | A short derivation given in this note. |
| [judgment] | A recommendation that follows from the above but is not stated by any source. |

Nothing here was run against a paid API and no Harbor trial was run. The simulations use
synthetic data only.

Contents: 0 Bottom line · 1 Annotated sources · 2 Analysis-plan template · 3 Design
calculator · 4 Implementation checklist · 5 Simulation evidence · 6 Reproducing the numbers.

---

## 0. Bottom line

1. **The task is the unit of analysis.** Attempts on the same task are repeated measurements of
   that task. Average them within the task first, then do all inference across tasks (across
   task families if tasks come in families). Pooling N×K attempts as if they were N×K
   independent observations understates the standard error by the factor `sqrt(1 + (K-1)·ICC)`;
   with K = 5 and ICC = 0.5 a nominal 95% interval covers 74% of the time [computed],
   and the simulations reproduce this (section 5.1).
2. **Run every condition on the same tasks and analyse per-task differences.** The paired
   t-test on task-level mean differences with N−1 degrees of freedom had a type I error
   between 0.020 and 0.059 at nominal 0.05 in every simulated cell from N = 20 upward
   (section 5.2 and 5.3). With K = 1 and binary rewards it is algebraically the asymptotic
   McNemar test [derived, section 2.5].
3. **Variance of a paired difference.** `Var = (ω² + σ²_A/K_A + σ²_B/K_B) / N`, where ω² is the
   between-task variance of the true per-task difference and σ²_c is the mean within-task
   (attempt-to-attempt) variance of condition c [read: Miller 2024 eq. 9; derived in 3.1;
   simulated in 5.2, empirical SD / formula between 0.97 and 1.03]. More attempts shrink only
   the second and third terms. More tasks shrink everything.
4. **Split of budget between tasks and attempts.** With a fixed cost c₀ per task and a cost c
   per attempt, the cost-optimal number of attempts for one condition is
   `K* = sqrt((σ²/τ²)·(c₀/c))` (within-task over between-task variance), independent of the
   budget [read: List, Sadoff & Wagner 2010 eq. 10; derived in 3.5]. If a new task costs
   nothing extra (c₀ = 0), K = 1 is optimal for as long as unused tasks remain. Once the
   affordable attempts exceed the task pool, enumerate balanced designs (F32): running fewer
   tasks with one more attempt each can beat running all tasks (section 3.5).
5. **Intervals.** For one condition's pass rate use a Wilson interval with an effective sample
   size taken from the task-level standard error (simulated coverage 0.91 to 0.98, against
   0.86 to 0.96 for the t-interval and 0.61 to 0.96 for the pooled-attempt Wald interval). For
   a difference use the t-interval on task-level differences; for K = 1 binary data with few
   discordant tasks add the Agresti-Min interval and the mid-p McNemar test.
6. **Multiplicity.** Holm for the pre-registered confirmatory family, Benjamini-Hochberg for
   exploratory families. Decide the families before running.
7. **No peeking.** Testing at nominal 5% after each of 5 equal batches gives a 14.2% false
   positive rate [computed]. If interim looks are wanted, pre-register a group-sequential
   boundary (section 3.8).
8. **What a few hundred dollars buys.** Under the planning values of section 3.7 (ω² = 0.02,
   within-task variance 0.15 per condition), $300 at $0.50 per attempt with a pool of 100 tasks
   gives N = 100, K = 3 and a minimum detectable difference of about 10 percentage points at
   80% power [computed]. Differences of 2 to 3 points are out of reach at this budget: a true
   difference of 3 points has 14% power in that design, and an estimate that does reach
   significance overstates it 2.8-fold on average [computed, section 3.7].

---

## 1. Annotated sources

Every source in 1.1 to 1.10 was opened and read for this note. "Read" states how much:
*full* (whole text), *sections* (abstract plus the named sections), *abstract* (abstract or
summary only, usually because the full text is paywalled). Claims from abstract-only sources
are limited to what the abstract says. Sources that could not be opened are in 1.12.

### 1.1 Statistical treatment of LLM and agent evals

- **Miller 2024** — E. Miller, "Adding Error Bars to Evals: A Statistical Approach to Language
  Model Evaluations", arXiv:2411.00640v1 (1 Nov 2024). <https://arxiv.org/abs/2411.00640>.
  *Read: full.* Treats eval questions as draws from a super-population. Gives: SE of the mean
  from the CLT with the n−1 sample variance (eq. 1); clustered SE (eq. 4, appendix A);
  `Var(μ̂) = (Var(x) + E[σ_i²])/n` and the effect of K resamples (`Var(s_i) = σ_i²/K`);
  "computing a pooled standard error across all KN answers will be inconsistent"; paired SE
  (eq. 7) and its clustered version (eq. 8); sample-size formula
  `n = (z_{α/2}+z_β)²(ω² + σ_A²/K_A + σ_B²/K_B)/δ²` (eq. 9) and its inverse for the minimum
  detectable effect (eq. 10); advice not to lower the sampling temperature to reduce variance
  (§3.3). Reports clustered SEs up to 3.05 times the naive SE on real data (table 4).
  *Use here:* the core of sections 2 and 3. **Note [computed]:** the paper's worked example
  says that with `Var = 1/12` per model and correlation 0.5 the paired variance falls "from
  1/6 to 1/9". Its own formula gives `1/6 − 2·(1/24) = 1/12`; 1/9 would need a correlation of
  1/3. The later examples reuse ω² = 1/9. The known-answer tests below reproduce the paper's
  printed numbers with ω² = 1/9 as an input and record the ω² = 1/12 values separately.
- **Anthropic 2024** — "A statistical approach to model evaluations", Anthropic research blog,
  19 Nov 2024. <https://www.anthropic.com/research/statistical-approach-to-model-evals>.
  *Read: full.* Plain-language summary of Miller 2024: use the CLT, cluster standard errors on
  the unit of randomization, reduce within-question variance by resampling, analyse paired
  differences, use power analysis. States that Inspect computes standard errors on
  question-level averages through its epochs parameter.
- **Bowyer 2025** — S. Bowyer, L. Aitchison, D. R. Ivanova, "Position: Don't Use the CLT in LLM
  Evals With Fewer Than a Few Hundred Datapoints", arXiv:2503.01747v3 (ICML 2025 spotlight
  position paper). <https://arxiv.org/abs/2503.01747>. *Read: sections 1 to 5, appendix A.*
  Simulations with N = 3, 10, 30, 100 show CLT (z) and bootstrap intervals under-cover for
  small N in IID, clustered, unpaired and paired settings; the Wald interval collapses to
  zero width at 0 or N successes. Recommends the Wilson interval or a Beta(1+successes,
  1+failures) credible interval for a single proportion, and Bayesian models (beta-binomial
  for clusters, importance sampling for paired data) elsewhere. Appendix A gives the Wilson
  and Clopper-Pearson formulas used in section 4. *Use here:* motivation for Wilson-type
  intervals and for t rather than z critical values; the Bayesian options are listed as
  secondary analyses.
- **Wang 2025** — S. I. Wang, "Measuring all the noises of LLM Evals", arXiv:2512.21326v3
  (first version 24 Dec 2025, v3 13 Oct 2026). <https://arxiv.org/abs/2512.21326>.
  *Read: sections 1 to 4, 6, appendices A to C.* Names the two variance components
  *prediction noise* `E_x[Var_ε[A]]` and *data noise* `Var_x[E_ε[A]]`, measures both for
  paired differences across many evals, and reports that paired prediction noise typically
  exceeds paired data noise, so averaging attempts raises power substantially; on SWE-bench
  Verified checkpoints the data SE is about 1/6 of the prediction SE. Gives a rule of thumb
  `Var[A−B] ≈ p(1−p)` for the total paired variance at one attempt per question, and the
  small-K correction for estimating data variance (subtract the within-question variance
  divided by K, with the K−1 denominator). Appendix C lists caveats of averaging (majority
  voting or a verifier can make a different metric the relevant one). *Use here:* the
  variance-component estimators in section 4 and the planning defaults in 3.6.
- **Milletarì & Kundu 2026** — M. Milletarì, T. Kundu, "A Hierarchical Statistical Framework
  for Evaluating Agent Reliability", arXiv:2611.19614v1 (14 Nov 2026).
  <https://arxiv.org/abs/2611.19614>. *Read: section 3, appendix D.* Scenario → instance →
  sample hierarchy; `Var(p̄) = (τ² + E[ρ_i(1−ρ_i)/N])/M`; a numerical example where the pooled
  SE is 2.93 times too small; unbiased estimators of pass@k and pass^k and the exact variance
  of the pass^k estimator (their eq. 33, reproduced numerically in section 4). States the
  distinction between the fixed-benchmark mean and the task-population mean.
- **Luettgau 2025 (HiBayES)** — L. Luettgau, H. Coppock, M. Dubois, C. Summerfield, C. Ududec,
  "HiBayES: A Hierarchical Bayesian Modeling Framework for AI Evaluation Statistics",
  arXiv:2505.05602v3. <https://arxiv.org/abs/2505.05602>. *Read: abstract, sections 1 to 2,
  table 1.* Multilevel Bayesian GLMs on item-level scores with partial pooling, aimed at
  low-data agentic evaluations; argues against t-tests on pre-averaged data.
- **Luettgau 2026** — same authors, "Why Hierarchical Structure Matters for Uncertainty
  Quantification in Agentic AI Evaluation", poster, ICML 2026 workshop on statistical
  frameworks for uncertainty in agentic systems. <https://icml.cc/virtual/2026/74534>.
  *Read: abstract.* Compares naive intervals, item-level bootstrap, cluster bootstrap and
  hierarchical Bayesian GLMs; reports that methods ignoring hierarchy give biased estimates
  and that cluster-bootstrap point estimates shift across data regimes.
- **Card 2020** — D. Card, P. Henderson, U. Khandelwal, R. Jia, K. Mahowald, D. Jurafsky, "With
  Little Power Comes Great Responsibility", EMNLP 2020, arXiv:2010.06595.
  <https://arxiv.org/abs/2010.06595>. *Read: abstract, sections 2 to 3.* Underpowered NLP
  comparisons are common; power for McNemar's test depends on the accuracy difference and the
  agreement rate between models; recommends simulation-based power analysis before the
  experiment and warns against post-hoc power; significant results from underpowered designs
  exaggerate (Type M) or reverse (Type S) the effect.
- **Madaan 2024** — L. Madaan et al., "Quantifying Variance in Evaluation Benchmarks",
  arXiv:2406.10229. <https://arxiv.org/abs/2406.10229>. *Read: abstract, sections 1 to 3
  (targeted).* Measures seed variance across models and benchmarks; finds item analysis and
  item response theory ineffective for reducing variance.
- **Biderman 2024** — S. Biderman et al., "Lessons from the Trenches on Reproducible Evaluation
  of Language Models", arXiv:2405.14782v3. <https://arxiv.org/abs/2405.14782>. *Read:
  abstract, section on reporting uncertainty.* Single-run point estimates and a confidence
  interval over ten runs can rank models differently; small benchmarks such as HumanEval (164
  items) make this acute.
- **Blackwell 2024** — R. E. Blackwell, J. Barry, A. G. Cohn, "Towards Reproducible LLM
  Evaluation: Quantifying Uncertainty in LLM Benchmark Scores", arXiv:2410.03492v2.
  <https://arxiv.org/abs/2410.03492>. *Read: abstract, method section.* Repeats a benchmark n
  times and reports a prediction interval `x̄ ± t·s·sqrt(1/n + 1/n′)` for a future repeat.
  This quantifies run-to-run noise on fixed questions (the conditional estimand of 2.2).
- **Inspect documentation** — "Scoring metrics", Inspect AI. <https://inspect.aisi.org.uk/metrics.html>.
  *Read: full page, fetched 2026-12-05.* `stderr(cluster=...)` computes clustered standard
  errors; `ci()` is a Student-t interval with n−1 degrees of freedom, or clusters−1 with
  `cluster=`; `ci_wilson()` with `cluster=` "uses an effective sample size derived from the
  clustered standard error". The page does not give the formula for that effective sample
  size; the one in section 4 is this note's choice.

### 1.2 Small-sample binomial intervals

- **Agresti & Coull 1998** — A. Agresti, B. A. Coull, "Approximate is Better than 'Exact' for
  Interval Estimation of Binomial Proportions", The American Statistician 52(2):119-126.
  <https://www.alanagresti.com/articles/agresti_coull_1998.pdf>. *Read: pages 119, 120, 122
  (scanned).* Gives the Wald, Clopper-Pearson and Wilson score formulas, the "add two
  successes and two failures" adjusted Wald interval, and table 1 of mean coverage under a
  uniform prior (for example n = 15: exact 0.980, score 0.953, Wald 0.819). All fifteen
  entries of that table were reproduced here to within 0.0005 [computed].
- **Brown, Cai & DasGupta 2001** — "Interval Estimation for a Binomial Proportion", Statistical
  Science 16(2):101-133, doi:10.1214/ss/1009213286. *Read: abstract (Crossref metadata; the
  publisher page blocked automated access).* The Wald interval's coverage is erratic and
  textbook sample-size rules for it "cannot be trusted"; recommends the Wilson or the
  equal-tailed Jeffreys interval for small n and the Agresti-Coull interval for larger n.
- **Newcombe 1998a, 1998b** — R. G. Newcombe, "Two-sided confidence intervals for the single
  proportion: comparison of seven methods", Statistics in Medicine 17(8):857-872; and
  "Interval estimation for the difference between independent proportions: comparison of
  eleven methods", 17(8):873-890. *Read: abstracts (Europe PMC).* Score-based intervals are
  recommended over simple (Wald) methods; a method combining two Wilson intervals performs
  well for an unpaired difference.

### 1.3 Paired binary comparisons

- **Fagerland 2013** — M. W. Fagerland, S. Lydersen, P. Laake, "The McNemar test for binary
  matched-pairs data: mid-p and asymptotic are better than exact conditional", BMC Medical
  Research Methodology 13:91. <https://pmc.ncbi.nlm.nih.gov/articles/PMC3716987/>. *Read:
  methods, results, discussion.* Defines the asymptotic, continuity-corrected, exact
  conditional and mid-p McNemar tests (equations 1 to 6, used verbatim in section 4). In 9,595
  scenarios the mid-p test never exceeded the nominal level; the asymptotic test exceeded it
  often but by little (maximum 5.37% at nominal 5%) and is the most powerful; the exact
  conditional test and the continuity correction are too conservative and are not
  recommended. Table 6 supplies published p-values used as known answers.
- **Fagerland 2014** — same authors, "Recommended tests and confidence intervals for paired
  binomial proportions", Statistics in Medicine 33(16):2850-2875, doi:10.1002/sim.6148.
  *Read: abstract.* Of 24 methods, recommends the asymptotic and mid-p McNemar tests, and for
  the difference two closed-form intervals and the asymptotic score interval.
- **Agresti & Min 2005** — A. Agresti, Y. Min, "Simple improved confidence intervals for
  comparing matched proportions", Statistics in Medicine, doi:10.1002/sim.1781.
  <https://www.alanagresti.com/articles/agresti_min_2005b.pdf>. *Read: sections 1 to 3 of the
  author-hosted proof; final volume and page numbers not checked.* The Wald interval for a
  paired difference under-covers; adding 0.5 to each cell of the paired 2×2 table before
  applying the Wald formula ("Wald+2") gives coverage close to nominal. Table V supplies a
  published known answer.
- **Dietterich 1998** — T. G. Dietterich, "Approximate Statistical Tests for Comparing
  Supervised Classification Learning Algorithms", Neural Computation 10(7):1895-1923.
  *Read: abstract.* A test for the difference of two proportions has a high probability of
  type I error in certain situations and "should never be used"; for algorithms that can be
  executed only once, McNemar's test is the only test with acceptable type I error.
- **Dror 2018** — R. Dror, G. Baumer, S. Shlomov, R. Reichart, "The Hitchhiker's Guide to
  Testing Statistical Significance in Natural Language Processing", ACL 2018.
  <https://aclanthology.org/P18-1128.pdf>. *Read: section 3.* Catalogue of paired tests used
  in NLP (paired t, sign, McNemar, permutation, paired bootstrap) with a decision tree.
- **Koehn 2004** — P. Koehn, "Statistical Significance Tests for Machine Translation
  Evaluation", EMNLP 2004. <https://aclanthology.org/W04-3250.pdf>. *Read: abstract,
  introduction.* Paired bootstrap resampling of test items.
- **Berg-Kirkpatrick 2012** — T. Berg-Kirkpatrick, D. Burkett, D. Klein, "An Empirical
  Investigation of Statistical Significance in NLP", EMNLP 2012.
  <https://aclanthology.org/D12-1091.pdf>. *Read: abstract, introduction.* More similar
  systems reach significance at smaller gains because their outputs are more correlated; test
  set size matters most.

### 1.4 Repeated attempts, clustering and hierarchical structure

- **Cameron & Miller 2015** — A. C. Cameron, D. L. Miller, "A Practitioner's Guide to
  Cluster-Robust Inference", author-hosted manuscript
  <https://cameron.econ.ucdavis.edu/research/Cameron_Miller_JHR_2015_February.pdf> (the file
  name points to the Journal of Human Resources, 2015; the copy read does not print the
  journal reference). *Read: abstract, sections II and VI (targeted).* Default standard errors can greatly overstate
  precision with clustered data. With few clusters the cluster-robust variance is biased
  downward: "at a minimum" use the small-sample factor `G/(G−1)·(N−1)/(N−K)` or `G/(G−1)` and
  T(G−1) critical values, and expect some over-rejection even then; "few" ranges from under
  20 to under 50 clusters.
- **Abadie 2023** — A. Abadie, S. Athey, G. Imbens, J. Wooldridge, "When Should You Adjust
  Standard Errors for Clustering?", arXiv:1710.02926v4 (cited by Miller 2024 as QJE 138(1)).
  <https://arxiv.org/abs/1710.02926>. *Read: abstract, introduction.* Whether to cluster
  follows from the sampling and assignment design, not from whether clustering changes the
  answer; when the sampled clusters are a large fraction of all clusters, conventional
  cluster SEs can be severely inflated.
- **Killip 2004** — S. Killip, Z. Mahfoud, K. Pearce, "What Is an Intracluster Correlation
  Coefficient? Crucial Concepts for Primary Care Researchers", Annals of Family Medicine
  2(3):204-208. <https://pmc.ncbi.nlm.nih.gov/articles/PMC1466680/>. *Read: full text; the
  equations are images, the formulas are confirmed by the worked example.* ICC = between
  variance / (between + within); design effect `1 + (m−1)ρ`; effective sample size = total /
  design effect. Example: 4 clusters of 32, ρ = 0.017 gives a design effect of 1.527 and an
  effective sample size of 84 (reproduced: 83.82).
- **Snijders 2005** — T. A. B. Snijders, "Power and Sample Size in Multilevel Linear Models",
  Encyclopedia of Statistics in Behavioral Science 3:1570-1573.
  <https://www.stats.ox.ac.uk/~snijders/PowerSampleSizeMultilevel.pdf>. *Read: full.*
  `var(μ̂) = (nτ² + σ²)/(mn)`, design effect `1 + (n−1)ρ`; for a within-cluster variable with
  a random slope `var(γ̂) = (nτ₁²s²_X + σ²)/(mn s²_X)`; "the sample size at the highest level
  is the main limiting characteristic of the design"; `effect/SE ≈ z_{1−α/2} + z_{1−β}`.
- **Saravanan 2020** — V. Saravanan, G. J. Berman, S. J. Sober, "Application of the
  hierarchical bootstrap to multi-level data in neuroscience", Neurons, Behavior, Data
  Analysis and Theory 3(5). <https://pmc.ncbi.nlm.nih.gov/articles/PMC7906290/>. *Read:
  abstract, sections 2 to 3.1.* Pooling lower-level units raised the false-positive rate from
  46% to 96% as trials per unit grew; summarising per subject, the hierarchical bootstrap and
  a mixed model stayed near 5%. For independent data their hierarchical bootstrap gave error
  bars about 1.4 times too wide, which matches the `sqrt(2)` derived in section 2.4.
- **Lazic 2010** — S. E. Lazic, "The problem of pseudoreplication in neuroscientific studies:
  is it affecting your analysis?", BMC Neuroscience 11:5.
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC2817684/>. *Read: abstract.* Pseudoreplication is
  treating non-independent observations as independent; it arises with repeated observations
  on the same subject and nested samples.
- **Agarwal 2021** — R. Agarwal, M. Schwarzer, P. S. Castro, A. Courville, M. G. Bellemare,
  "Deep Reinforcement Learning at the Edge of the Statistical Precipice", NeurIPS 2021,
  arXiv:2108.13264. <https://arxiv.org/abs/2108.13264>. *Read: abstract, sections 1 and 4.1.*
  With 3 to 10 runs per task, report interval estimates from a stratified bootstrap that
  resamples runs within each task. The task set is held fixed there, so that interval
  describes run-to-run noise on a fixed suite.
- **Kwa 2025 (METR)** — T. Kwa et al., "Measuring AI Ability to Complete Long Software Tasks",
  arXiv:2503.14499v4. <https://arxiv.org/abs/2503.14499>. *Read: targeted passages.*
  Confidence intervals from a three-level hierarchical bootstrap over task families, tasks and
  runs; tasks weighted by the inverse square root of family size because performance within a
  family is correlated.
- **Chen 2021 (Codex)** — M. Chen et al., "Evaluating Large Language Models Trained on Code",
  arXiv:2107.03374. <https://arxiv.org/abs/2107.03374>. *Read: section 2.1.* Unbiased pass@k
  estimator `1 − C(n−c, k)/C(n, k)`; the plug-in `1 − (1−p̂)^k` is biased.
- **Yao 2024 (τ-bench)** — S. Yao, N. Shinn, P. Razavi, K. Narasimhan, "τ-bench",
  arXiv:2406.12045. <https://arxiv.org/abs/2406.12045>. *Read: metric definition.* pass^k is
  the probability that all k i.i.d. trials of a task succeed, averaged over tasks.

### 1.5 Multiple comparisons

- **Benjamini & Hochberg 1995** — "Controlling the False Discovery Rate: a Practical and
  Powerful Approach to Multiple Testing", JRSS B 57(1):289-300.
  <http://www.math.tau.ac.il/~ybenja/MyPapers/benjamini_hochberg1995.pdf>. *Read: pages 289,
  292 to 295 (scanned).* Procedure: reject H(1)…H(k) for the largest k with
  `P(k) ≤ (k/m)·q*`; controls the FDR at `(m₀/m)·q*` for independent test statistics. The
  15-p-value example (FDR rejects 4, Bonferroni and Hochberg 3) is a known answer in section 4.
- **Demšar 2006** — J. Demšar, "Statistical Comparisons of Classifiers over Multiple Data
  Sets", JMLR 7:1-30. <https://www.jmlr.org/papers/volume7/demsar06a/demsar06a.pdf>. *Read:
  abstract, section 3.2.2.* Describes Holm's step-down procedure (compare the i-th smallest p
  with α/(m−i+1), stop at the first failure), states that it "makes no additional assumptions
  about the hypotheses tested" and is more powerful than Bonferroni, and advises comparing
  only against a control when that is the question.
- **Dror 2017** — R. Dror, G. Baumer, M. Bogomolov, R. Reichart, "Replicability Analysis for
  Natural Language Processing: Testing Significance with Multiple Datasets", TACL 2017.
  <https://aclanthology.org/Q17-1033.pdf>. *Read: abstract, sections 3 to 4 (targeted).*
  Counting per-dataset significant results without correction is unjustified; proposes
  partial-conjunction testing with Bonferroni (dependent datasets) or Fisher (independent).
- **Gelman, Hill & Yajima 2012** — "Why we (usually) don't have to worry about multiple
  comparisons", arXiv:0907.2478. <https://arxiv.org/abs/0907.2478>. *Read: abstract.*
  Multilevel models address multiplicity by partial pooling of estimates instead of widening
  intervals.
- **Albers 2019** — C. Albers, "The problem with unadjusted multiple and sequential statistical
  testing", Nature Communications 10:1921. <https://pmc.ncbi.nlm.nih.gov/articles/PMC6478696/>.
  *Read: full.* Testing after every added observation and stopping at p < 0.05 gives a
  false-positive rate above 25% by n = 25 in his simulation; an interim analysis with two
  looks at α = 0.029 each keeps the overall rate at 0.05 (reproduced here: 0.0294).

### 1.6 Mixed-effects and item-response approaches

- **Hagmann 2023** — M. Hagmann, P. Meier, S. Riezler, "Towards Inferential Reproducibility of
  Machine Learning Research", arXiv:2302.04054v7. <https://arxiv.org/abs/2302.04054>. *Read:
  abstract, sections 2 to 3.* Linear mixed-effects models on evaluation scores with a random
  effect per test item, generalized likelihood-ratio tests, variance-component analysis and a
  reliability coefficient.
- **Barr 2013** — D. J. Barr, R. Levy, C. Scheepers, H. J. Tily, "Random effects structure for
  confirmatory hypothesis testing: Keep it maximal", Journal of Memory and Language 68(3).
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC3881361/>. *Read: abstract.* Random-intercept-only
  models on within-item designs generalize worse than separate by-subject and by-item tests
  when items vary in their sensitivity to the manipulation; include the random slope.
- **De Boeck 2011** — P. De Boeck et al., "The Estimation of Item Response Models with the lmer
  Function from the lme4 Package in R", Journal of Statistical Software 39(12).
  <https://www.jstatsoft.org/index.php/jss/article/view/v039i12/v39i12.pdf>. *Read:
  abstract.* Item response models as generalized linear mixed models; two- and
  three-parameter models are outside that class.
- **Lalor 2016** — J. P. Lalor, H. Wu, H. Yu, "Building an Evaluation Scale using Item Response
  Theory", EMNLP 2016. <https://aclanthology.org/D16-1062.pdf>. *Read: abstract,
  introduction.* Items differ in difficulty and discrimination; IRT-based test sets.
- **Rodriguez 2021** — P. Rodriguez et al., "Evaluation Examples Are Not Equally Informative:
  How Should That Change NLP Leaderboards?", ACL 2021.
  <https://aclanthology.org/2021.acl-long.346.pdf>. *Read: abstract.* Bayesian IRT leaderboard
  with latent subject skill and item difficulty.
- **Polo 2024 (tinyBenchmarks)** — F. M. Polo et al., arXiv:2402.14992v2.
  <https://arxiv.org/abs/2402.14992>. *Read: abstract, introduction.* IRT fitted on many
  previously evaluated LLMs lets 100 curated examples estimate benchmark accuracy within
  about 2% on average.
- **Vivek 2023 (Anchor points)** — R. Vivek, K. Ethayarajh, D. Yang, D. Kiela,
  arXiv:2309.08638. *Read: abstract.* Small subsets chosen from cross-model correlations rank
  models reliably.

### 1.7 Power, minimum detectable effect and optimal design

- **List, Sadoff & Wagner 2010** — "So you want to run an experiment, now what? Some Simple
  Rules of Thumb for Optimal Experimental Design", NBER Working Paper 15701.
  <https://www.nber.org/system/files/working_papers/w15701/w15701.pdf>. *Read: sections 3.3
  and 4.2.* Optimal cluster size `m* = sqrt((1−ρ)/ρ)·sqrt(c_k/c_m)` for a fixed cost c_k per
  cluster and c_m per subject (eq. 10), independent of the budget: fix the cluster size, then
  buy as many clusters as the budget allows. With unequal costs the optimal sample-size ratio
  is `n₁/n₀ = sqrt(c₀/c₁)·σ₁/σ₀`. Miller 2024 cites this paper for its power derivation.
- **Bloom 2006** — H. S. Bloom, "The Core Analytics of Randomized Experiments for Social
  Research", MDRC working paper. <https://www.mdrc.org/sites/default/files/full_533.pdf>.
  *Read: section on precision.* The minimum detectable effect is a multiple of the standard
  error: `t_{α/2} + t_{1−β}` for a two-tail test, roughly 2.8 (2.5 one-tail) at 5%
  significance and 80% power once degrees of freedom exceed about 20.
- **Hedges & Rhoads 2010** — "Statistical Power Analysis in Education Research", NCSER
  2010-3006. <https://ies.ed.gov/ncser/pubs/20103006/pdf/20103006.pdf>. *Read: section on
  two-level randomized-block designs.* When treatments are assigned within clusters, power
  comes from a one-sample t-test with the number of clusters as sample size and a
  noncentrality built from the treatment-by-cluster variance and the within variance
  (equations 18 to 21, attributed there to Raudenbush & Liu 2000). Algebraically identical to
  the formula of section 3.3 [derived].
- **Gelman & Carlin 2014** — "Beyond Power Calculations: Assessing Type S (Sign) and Type M
  (Magnitude) Errors", Perspectives on Psychological Science, doi:10.1177/1745691614551642.
  <http://www.stat.columbia.edu/~gelman/research/published/retropower_final.pdf>. *Read:
  abstract, examples, appendix code.* `retrodesign(A, s)` returns power, the probability that
  a significant estimate has the wrong sign, and the expected exaggeration of a significant
  estimate. Published examples are known answers in section 4.
- **Colas 2018** — C. Colas, O. Sigaud, P.-Y. Oudeyer, "How Many Random Seeds? Statistical
  Power Analysis in Deep Reinforcement Learning Experiments", arXiv:1806.08295. *Read:
  abstract, sections 1 to 3.* Welch t-test and bootstrap for comparing algorithms over seeds,
  with guidance on the number of seeds.

### 1.8 Budget-constrained and sequential designs

- **Perlitz 2023** — Y. Perlitz et al., "Efficient Benchmarking of Language Models",
  arXiv:2308.11696v5 (NAACL 2024). *Read: abstract, introduction.* Reliability of a benchmark
  under reduced computation (DIoR measure); HELM rankings are nearly unchanged with ten times
  fewer examples per scenario.
- **Angelopoulos 2023 (PPI), Angelopoulos 2023b (PPI++), Boyeau 2024** — "Prediction-Powered
  Inference" arXiv:2301.09633; "PPI++" arXiv:2311.01453; "AutoEval Done Right"
  arXiv:2403.07008. *Read: abstracts.* Valid intervals that combine a small set of expensive
  labels with many cheap predictions; Boyeau reports up to 50% larger effective labelled
  sample size. Relevant if a cheap proxy grader or proxy model is available for all tasks.
- **Hsu & Shekhar 2026** — C.-Y. Hsu, S. Shekhar, "Efficient Sequential Evaluation of Large
  Language Models", arXiv:2607.17409. *Read: abstract, introduction.* A fixed-time confidence
  interval "is not designed for" data-dependent stopping; builds confidence sequences for the
  mean correctness on a fixed question set with active question selection; reports that
  uniform sampling can match adaptive rules.
- **Johari 2015; Howard 2021; Waudby-Smith & Ramdas 2020; Ramdas 2023; Maurer & Pontil 2009**
  — arXiv:1512.04922, 1810.08240 (Annals of Statistics 49(2):1055-1080), 2010.09686,
  2210.01948, 0907.3740. *Read: abstracts.* Always-valid p-values and confidence sequences
  that remain valid under continuous monitoring and optional stopping; betting-based and
  empirical-Bernstein bounds for means of bounded variables.
- **Nie 2018** — X. Nie, X. Tian, J. Taylor, J. Zou, "Why Adaptively Collected Data Have
  Negative Bias and How to Correct for It", AISTATS 2018, arXiv:1708.01977. *Read:
  abstract.* Sample means from adaptively collected data are biased.
- **Dodge 2019** — J. Dodge et al., "Show Your Work: Improved Reporting of Experimental
  Results", arXiv:1909.03004. *Read: abstract, introduction.* Which model looks better can
  depend on the computation budget; report performance as a function of budget.
- **Kapoor 2024** — S. Kapoor, B. Stroebl, Z. S. Siegel, N. Nadgir, A. Narayanan, "AI Agents
  That Matter", arXiv:2407.01502. *Read: abstract, sections 1 to 2.* Agent evaluations must
  be cost-controlled because repeated calls raise accuracy; agent benchmarks need hold-out
  sets against overfitting.
- **Kapoor 2025 (HAL)** — S. Kapoor et al., "Holistic Agent Leaderboard", arXiv:2510.11977.
  *Read: abstract.* 21,730 agent rollouts across 9 models and 9 benchmarks cost about $40,000,
  which gives the order of magnitude of per-rollout cost at scale (about $1.8).

### 1.9 Pitfalls

- **Anthropic 2026** — G. Segato, "Quantifying infrastructure noise in agentic coding evals",
  Anthropic engineering blog, 5 Feb 2026.
  <https://www.anthropic.com/engineering/infrastructure-noise>. *Read: full.* On
  Terminal-Bench 2.0 the most- and least-resourced container configurations differed by 6
  percentage points (p < 0.01); infrastructure error rates fell from 5.8% to 0.5% with
  headroom; on SWE-bench (227 problems × 10 samples) 5× RAM moved scores by 1.54 points; pass
  rates were observed to vary with time of day. Recommends specifying both a guaranteed
  allocation and a kill threshold and treating resource configuration as an experimental
  variable.
- **Henderson 2018** — P. Henderson et al., "Deep Reinforcement Learning that Matters", AAAI
  2018, arXiv:1709.06560. *Read: abstract, sections 1 to 2.* Non-determinism and intrinsic
  variance make results hard to interpret without significance testing.
- **Reimers & Gurevych 2017** — "Reporting Score Distributions Makes a Difference", EMNLP 2017,
  arXiv:1707.09861. *Read: abstract, introduction.* The seed alone produced statistically
  significant differences (p < 10⁻⁴) between runs of the same system.
- **Bouthillier 2021** — X. Bouthillier et al., "Accounting for Variance in Machine Learning
  Benchmarks", arXiv:2103.03098. *Read: abstract.* Data sampling, initialization and
  hyperparameter choice all contribute variance that comparisons must account for.
- **Atil 2024** — B. Atil et al., "Non-Determinism of 'Deterministic' LLM Settings",
  arXiv:2408.04667v5. *Read: abstract.* Accuracy varied by up to 15% across runs configured
  to be deterministic.
- **Song 2024** — Y. Song, G. Wang, S. Li, B. Y. Lin, "The Good, The Bad, and The Greedy",
  arXiv:2407.10457. *Read: abstract.* Greedy decoding and sampling give different results;
  single-output evaluation hides the variability.
- **Hochlehnert 2025** — A. Hochlehnert et al., "A Sober Look at Progress in Language Model
  Reasoning", COLM 2025, arXiv:2504.07086v2. *Read: abstract.* Reasoning benchmarks are
  sensitive to decoding parameters, seeds, prompt format and hardware; many reported gains
  shrink under a standardized protocol.
- **Heineman 2025** — D. Heineman et al., "Signal and Noise", arXiv:2508.13144. *Read:
  abstract.* Benchmarks differ in signal-to-noise ratio; higher ratio gives more reliable
  small-scale decisions.
- **Zhu 2025** — Y. Zhu et al., "Establishing Best Practices for Building Rigorous Agentic
  Benchmarks", arXiv:2507.02825v5. *Read: abstract.* Task-setup and reward-design flaws can
  move measured agent performance by up to 100% in relative terms. Statistical care does not
  repair an invalid grader.
- **Simmons, Nelson & Simonsohn 2011** — "False-Positive Psychology", Psychological Science
  22(11):1359-1366. *Read: abstract.* Undisclosed flexibility in data collection, analysis
  and reporting "dramatically increases actual false-positive rates".
- **Gelman & Loken 2013** — "The garden of forking paths", unpublished manuscript, 14 Nov 2013.
  <http://www.stat.columbia.edu/~gelman/research/unpublished/p_hacking.pdf>. *Read: abstract.*
  Data-contingent analysis choices create a multiple-comparisons problem even when only one
  analysis is run.
- **Nosek 2018** — B. A. Nosek et al., "The preregistration revolution", PNAS
  115(11):2600-2606. <https://pmc.ncbi.nlm.nih.gov/articles/PMC5856500/>. *Read: abstract,
  introduction.* Preregistration separates prediction from postdiction.
- **van Miltenburg 2021** — E. van Miltenburg, C. van der Lee, E. Krahmer, "Preregistering NLP
  Research", NAACL 2021, arXiv:2103.06944. *Read: abstract.* Preregistration questions
  adapted to NLP experiments.

### 1.10 Software read and executed

- **statsmodels 0.15.0** (installed source): `proportion_confint` (methods `normal`, `wilson`,
  `agresti_coull`, `beta`, `jeffreys`), `contingency_tables.mcnemar` (exact binomial or
  chi-square with optional continuity correction; no mid-p), `multitest.multipletests`
  (`holm`, `fdr_bh`, `fdr_by`, …), `power.TTestPower` (noncentral t with df = nobs − 1),
  cluster-robust OLS, GEE, `MixedLM`, `BinomialBayesMixedGLM`.
- **scipy 1.18.1** (installed): `binomtest(...).proportion_ci` (`exact`, `wilson`),
  `permutation_test(permutation_type="samples")`, `bootstrap`, `false_discovery_control`,
  `dunnett`, `special.nctdtr`, `multivariate_normal.cdf(lower_limit=...)`.

### 1.11 What the sources do not settle

- No source read here gives a cost-optimal tasks-versus-attempts rule for LLM evals. The rule
  in 3.5 transfers the cluster-trial result of List, Sadoff & Wagner 2010 to Miller's variance
  model [derived].
- Bowyer 2025 reports that CLT intervals fail for paired comparisons at small N; the
  simulations here find the paired *t* procedure adequate from N = 20 in the tested regimes.
  The two are compatible (they used normal critical values and N down to 3), but the
  agreement was not tested on their data-generating process.
- Which estimand a benchmark supports (2.2) is a design decision, not a statistical result.

### 1.12 Unverified leads

Not opened; cited by the sources above or recalled from general knowledge. Do not treat any
statement about them as verified.

- E. B. Wilson (1927), JASA 22 — score interval. C. J. Clopper & E. S. Pearson (1934),
  Biometrika 26 — exact interval. Q. McNemar (1947), Psychometrika 12.
- S. Holm (1979), Scandinavian Journal of Statistics 6 — step-down procedure (described here
  from Demšar 2006 and the statsmodels source). Y. Hochberg (1988). Y. Benjamini & D.
  Yekutieli (2001) — FDR under dependence (implemented from the statsmodels source). C. W.
  Dunnett (1955) — many-to-one comparisons and square-root allocation to the control.
  Westfall & Young (1993) — resampling-based max-T adjustment.
- R. G. Newcombe (1998) paired-difference interval; T. Tango (1998) score interval; Bonett &
  Price (2012) adjusted Wald; full text of Fagerland 2014 and of Brown, Cai & DasGupta 2001
  (including any sample-size threshold between "small" and "larger" n).
- S. W. Raudenbush (1997), Psychological Methods 2; Raudenbush & Liu (2000); Snijders & Bosker
  (1993); W. G. Cochran, *Sampling Techniques* (1977); L. Kish, *Survey Sampling* (1965) —
  origin of the optimal-allocation and design-effect results.
- P. Armitage, C. K. McPherson, B. C. Rowe (1969) — repeated significance tests; S. J. Pocock
  (1977); P. C. O'Brien & T. R. Fleming (1979); Lan & DeMets (1983); Jennison & Turnbull,
  *Group Sequential Methods* (2000). The boundary constants in 3.8 were computed here and
  agree with the values I recall from these sources, but the sources were not opened.
- Wittes & Brittain (1990) — internal pilot studies and sample-size re-estimation.
- Davison & Hinkley (1997); Field & Welsh (2007); Efron & Tibshirani (1993) — bootstrap for
  clustered data. Liang & Zeger (1986); Bell & McCaffrey (2002) — cluster-robust variance
  and its small-sample corrections.
- H. H. Clark (1973); Judd, Westfall & Kenny (2012); Westfall, Kenny & Judd (2014) — stimuli
  as random effects and optimal design with crossed random factors. R. L. Brennan,
  *Generalizability Theory* (2001).
- Dean & Pagano (2015); Korn & Graubard (1998) — binomial intervals for clustered survey data.
  Eliasziw & Donner (1991); Obuchowski (1998); Durkalski et al. (2003) — McNemar-type tests
  for clustered matched pairs.
- K. Hermann, J. Hu, M. Mozer, "Experimental Design and Analysis for AI Researchers", NeurIPS
  2024 tutorial slides (cited by Bowyer 2025 and Wang 2025).
- "CELEUS: Certifiable and Efficient LLM Evaluation via E-Processes" (NeurIPS 2026 poster) and
  an ICML 2026 paper on anytime-valid online ranking of LLMs — seen in search listings only.
- Full text of Simmons, Nelson & Simonsohn 2011 and of Dietterich 1998.

---

## 2. Analysis-plan template

Copy this section into the pre-registration, make each choice it asks for, and freeze it
before the first paid trial.

### 2.1 Setting and notation

- Conditions `c ∈ {A, B, …}`; A is the control when there is one.
- Tasks `i = 1…N`, optionally grouped into families `f(i)`.
- Attempts `k = 1…K_ic` of task i under condition c, with reward `Y_ick ∈ [0, 1]`
  (binary rewards are the special case {0, 1}).
- `Ȳ_ic` = mean reward of task i under condition c over its attempts.
- `μ_ic = E[Y_ick | i, c]` and `σ²_ic = Var(Y_ick | i, c)`: the task's true mean and its
  attempt-to-attempt variance.
- Variance components (population quantities, over the task population):
  `τ²_c = Var_i(μ_ic)` between-task variance; `σ²_c = E_i[σ²_ic]` mean within-task variance;
  `ICC_c = τ²_c/(τ²_c + σ²_c)`; `ρ = Corr_i(μ_iA, μ_iB)` the pairing correlation;
  `ω² = Var_i(μ_iB − μ_iA) = τ²_A + τ²_B − 2ρ·τ_A·τ_B`. Wang 2025 calls τ² "data noise" and
  σ² "prediction noise". For binary rewards `τ²_c + σ²_c = θ_c(1 − θ_c)`.
- Assumptions used throughout: tasks are independent draws from a task population (or
  families are, see 2.4); given the task and condition, attempts are independent and
  identically distributed; attempts under different conditions are independent given the task.

### 2.2 Estimands (choose, then pre-register)

| Id | Estimand | Definition | When it is the right target |
|---|---|---|---|
| E1 | Population mean reward of condition c | `θ_c = E_i[μ_ic]` | The tasks are a sample from a larger family (generated tasks, a random subset of a benchmark). Default. |
| E2 | Population paired difference | `Δ = θ_B − θ_A = E_i[μ_iB − μ_iA]` | Primary estimand for comparing conditions. |
| E3 | Fixed-benchmark mean and difference | `θ_c^fix = (1/N) Σ_i μ_ic`, `Δ^fix` | The N tasks are the whole object of interest (a frozen public benchmark). Only attempt noise is random. |
| E4 | Reliability metrics | `pass@k = E_i[1 − (1−μ_ic)^k]`, `pass^k = E_i[μ_ic^k]` | Secondary, for binary rewards, when "at least one success" or "all k succeed" is the product question. |

Miller 2024 and Wang 2025 argue for E1/E2: an eval score matters as evidence about an
underlying skill, and a score that would change with a different draw of equally good tasks
has not measured that skill [read]. Milletarì & Kundu 2026 state the consequence: for E3
more attempts make the uncertainty arbitrarily small, for E1 they do not [read]. An interval
for E3 is narrower than one for E1 by construction and must not be presented as an interval
for E1. State the estimand next to every interval.

### 2.3 Estimators

All estimators are means of task-level means.

```
θ̂_c  = (1/N) Σ_i Ȳ_ic                         (each task weighted equally)
D_i   = Ȳ_iB − Ȳ_iA                           (per-task difference)
Δ̂    = (1/N) Σ_i D_i  = θ̂_B − θ̂_A
```

- Tasks with unequal attempt counts still get weight 1/N. The ratio of all successes to all
  attempts weights tasks by their attempt count and estimates a different quantity when
  counts differ.
- pass@k and pass^k: compute the unbiased per-task estimator (section 4, F18 and F19) from the
  task's attempts, then average over tasks. Applying the nonlinear formula to the pooled pass
  rate gives a different, biased quantity [read: Chen 2021; Milletarì & Kundu 2026].
- Variance components (for planning and for reporting how much of the noise is
  attempt-to-attempt): method of moments, section 4, F7 and F8.

### 2.4 Standard errors and intervals

**Primary rule: one number per task (or per family), then a one-sample procedure.**

| Target | Data | Interval | Evidence |
|---|---|---|---|
| θ_c, binary rewards | task means | Wilson with effective sample size `n_eff = θ̂(1−θ̂)/SE²`, `SE = s_Ȳ/√N` (F5) | [simulated] coverage 0.909 to 0.975 over 108 cells, N = 20 to 100, K = 1 to 5, θ = 0.1 to 0.9 |
| θ_c, fractional rewards | task means | t-interval, df = N−1 (F3) | [simulated] 0.94 to 0.96 at θ = 0.5; 0.86 to 0.91 at N = 20 and θ = 0.1 or 0.9, improving to 0.93 to 0.95 at N = 100 |
| Δ, any rewards | per-task differences D_i | t-interval, df = N−1 (F10) | [simulated] coverage 0.939 to 0.961 over 144 cells |
| Δ, K = 1 binary, few discordant tasks | paired 2×2 table | Agresti-Min Wald+2 (F14), reported next to the t-interval | [read: Agresti & Min 2005] |
| E3 (fixed benchmark) | attempts within task | `SE_fix = sqrt(Σ_i s²_i/K_i)/N` (F9), normal interval | [derived]; needs K ≥ 2 for every task |

Supporting facts:

- `SE(θ̂_c) = s_Ȳ/√N` with `s_Ȳ` the sample standard deviation (n−1 denominator) of the N task
  means estimates `sqrt((τ² + σ²/K)/N)` directly; no variance-component estimate is
  needed for the interval [derived: the task means are independent with common mean].
- With balanced data this equals the cluster-robust (CR1) standard error of the mean of all
  attempts clustered by task, and equals what statsmodels reports for
  `OLS(y, 1).fit(cov_type="cluster")` [computed: agreement to 1e-16].
- **Families.** If tasks were generated in families (templates, seeds of one generator
  configuration, variants of one base task) and the claim is about the population of
  families, cluster at the family level: apply F4 to task means or task differences with
  family ids, and use df = G−1 for G families. With fewer than about 20 families the
  cluster-robust interval is unreliable even with these corrections [read: Cameron & Miller
  2015]. If instead the families are a fixed, exhaustive set of strata, estimate within each
  family and combine with fixed weights: `θ̂ = Σ_f W_f·θ̂_f`, `SE² = Σ_f W_f²·SE_f²` [derived].
  Decide which before running. [judgment] With few families report the larger of the
  family-clustered and the task-level standard error.
- **Bootstrap.** If a bootstrap is used, resample tasks (or families) with replacement and
  keep each task's attempts intact. Resampling attempts as well inflates the variance of the
  mean by the factor `1 + ((K−1)/K)·(σ²/K)/(τ² + σ²/K)`, up to 2 when tasks do not
  differ [derived; simulated in 5.4; consistent with the 1.4× wider error bars in Saravanan
  2020]. Resampling only attempts within fixed tasks estimates the E3 noise, with a
  `(K−1)/K` downward bias. At N = 20 the percentile cluster bootstrap under-covered about as
  much as the t-interval [simulated], in line with Bowyer 2025.
- **Degenerate cases.** If every task mean is 0 (or every one is 1) the standard error is 0.
  Report the Wilson interval with `n_eff = N`. If every D_i is equal the t-interval has zero
  width; flag it and report the Agresti-Min interval computed from the first attempt of each
  task and condition (a valid K = 1 experiment) [judgment].

### 2.5 Tests

| Question | Primary test | Sensitivity analysis |
|---|---|---|
| Δ = 0 between two conditions on the same tasks | Paired t-test on D_i, df = N−1, two-sided (F10) | Sign-flip randomization test on D_i (F12); for K = 1 binary also mid-p McNemar (F13) |
| Same, families as clusters | t-test on family means of D_i, df = G−1 | Sign-flip over families |
| Conditions run on different task samples | Welch test on task means (F11) | — |

Facts behind the table:

- For K = 1 binary data `D_i ∈ {−1, 0, 1}` and the paired t statistic satisfies
  `t² = (N−1)·z²/(N − z²)` with `z² = (b−c)²/(b+c)` the asymptotic McNemar statistic, so the
  two tests reject together except for a small difference in critical value [derived;
  simulated: identical rejection rates to three decimals]. Fagerland 2013 found this test the
  most powerful of the McNemar family, with type I error at most 5.37% [read].
- The sign-flip test is exact under the null hypothesis that each D_i is symmetric about 0.
  With ties and coarse data it is conservative: 0.000 to 0.046 in simulation, and for K = 1
  binary data it coincides with the exact conditional McNemar test, which Fagerland 2013 do
  not recommend as a primary test [simulated; read]. It is the right check when N is small
  or the D_i are far from normal.
- Do not run McNemar's test on attempt-level pairs when K > 1. It treats N×K pairs as
  independent; its type I error reached 22% in simulation when tasks differ in how much the
  condition helps (5.2). The predicted rate is `2·Φ(−z_{1−α/2}/sqrt(1 + (K−1)·ρ_D))`, where
  ρ_D is the share of the single-attempt paired variance that is between tasks [derived;
  matches the simulation to within Monte Carlo error].
- One-sided tests only if the direction was pre-registered.

### 2.6 Multiple comparisons

- Define the **confirmatory family** in advance: usually each treatment condition against the
  control on the primary metric (m = number of treatment conditions). Control the family-wise
  error rate with Holm (F16). Holm is valid under any dependence between the tests, which
  matters because all comparisons share the control and the tasks [read: Demšar 2006].
- Everything else (secondary metrics, per-family breakdowns, all-pairs comparisons) is
  **exploratory**: report Benjamini-Hochberg adjusted p-values (F17) and label them
  exploratory. BH is proven for independent test statistics [read: Benjamini & Hochberg
  1995]; use the Benjamini-Yekutieli variant (F17 with `dependence="arbitrary"`) when a
  guarantee under arbitrary dependence is wanted.
- Report unadjusted intervals alongside adjusted p-values, and say that the intervals are
  unadjusted.
- For planning, use `α/m` in the power calculation (3.3); Holm is at least as powerful as
  that.

### 2.7 Failed, missing and excluded trials

Agentic trials fail for reasons unrelated to the agent: container out-of-memory kills, API
errors, timeouts caused by host load [read: Anthropic 2026]. [judgment] Pre-register:

1. A rule that classifies a trial as an *infrastructure error* from harness-level signals
   only (exception type, exit code, missing verifier output), never from the reward.
2. The retry policy: retry infrastructure errors up to R times with a fresh attempt.
3. Primary analysis: unresolved infrastructure errors are missing; `Ȳ_ic` is the mean over
   valid attempts. A task with no valid attempt in some condition is dropped from every
   paired comparison that involves that condition, and the count is reported.
4. Sensitivity analysis: score unresolved errors as reward 0.
5. Report infrastructure error rates per condition. A difference in these rates is a finding
   about the conditions and a threat to the comparison.

No other exclusions. Tasks found to have a broken grader are fixed and re-run for all
conditions, or dropped for all conditions, by a rule written before unblinding.

### 2.8 Running the experiment

- Same tasks, same environment images and same resource limits for every condition; record
  CPU, memory, time limits and concurrency [read: Anthropic 2026].
- Interleave conditions and randomize run order within task, so that time-of-day and host
  load affect conditions equally [judgment, motivated by the same source].
- Seeds: fix a master seed in the pre-registration and derive per-attempt seeds from it.
  Every launched attempt enters the analysis. No best-of-K, no dropping "bad" seeds [read:
  Reimers & Gurevych 2017; Colas 2018 on reporting the best runs].
- Do not change the sampling temperature to reduce noise unless temperature is the condition
  under study [read: Miller 2024 §3.3]. Do not assume temperature 0 is deterministic [read:
  Atil 2024].

### 2.9 Secondary and sensitivity analyses

- Sign-flip test and, for K = 1 binary data, mid-p McNemar and the Agresti-Min interval.
- Variance components (ω², σ²_A, σ²_B, ICC) with their raw, possibly negative, estimates.
- Fixed-benchmark interval (E3) if a claim about the specific task set is also made.
- Model-based: a logistic mixed model with a random intercept per task and a random
  condition slope per task (the random slope is required, see Barr 2013), or a hierarchical
  Bayesian GLM as in HiBayES. In statsmodels 0.15.0 the available tools are GEE
  (population-averaged, cluster-robust) and `BinomialBayesMixedGLM` (variational Bayes); both
  ran on a synthetic 60-task × 4-attempt data set [computed]. In that single run the
  variational fit put the task-by-condition standard deviation at 0.42 against a true 1.0, so
  treat its variance estimates with caution.
- Regression route to the primary estimate, useful when covariates are added:
  `OLS(y ~ condition)` on attempts with cluster-robust standard errors by task gives the same
  point estimate as Δ̂ and a standard error equal to the paired SE times
  `sqrt((n−1)/(n−2))` for n attempts [computed]. A linear mixed model with random intercept
  and slope by task gives the same estimate and SE in the balanced case [computed]. Adding
  task fixed effects with statsmodels' default correction inflated the SE by 7% in the same
  example; avoid that route.
- Item response models: with two to five conditions there are too few "respondents" to
  calibrate item discrimination; the identifiable part is task difficulty as a random effect,
  which is the mixed model above [judgment; De Boeck 2011 for the equivalence]. Published
  successes of IRT for LLM evaluation rely on results from many models [read: Polo 2024], and
  Madaan 2024 and Wang 2025 report that it does not reduce noise when per-item outcomes are
  noisy [read].

### 2.10 Reporting

For every condition: N tasks, K attempts, number of families if clustered, θ̂, SE, 95%
interval and its method. For every comparison: Δ̂, SE, 95% interval, test and p-value
(unadjusted and adjusted), the correlation of task means between the two conditions, ω̂²,
σ̂²_A, σ̂²_B. Miller 2024 recommends exactly this set (mean, SE, question and cluster counts,
pairwise difference, SE, interval and correlation) [read]. Add: estimand, infrastructure
error rates, total cost, and any deviation from the pre-registration.

### 2.11 Pre-registration checklist

1. Research question and the confirmatory hypotheses, with direction if one-sided.
2. Conditions, exact model identifiers and versions, prompts, harness version, sampling
   parameters.
3. Task set: how tasks were generated or selected, the family structure, the freeze hash.
4. Estimand (E1/E2 or E3) and primary metric; reward definition and grader version.
5. Design: N, K per condition, the pairing, the randomization of run order, the master seed.
6. Planning values (ω², σ²_c or p and ICC), their source (pilot, literature, guess), the
   resulting standard error, power for the smallest effect of interest and the minimum
   detectable effect (section 3). Pilot data used for planning are not reused in the
   confirmatory analysis unless that is stated here.
7. Stopping rule: fixed N and K, or the group-sequential boundary and look schedule.
8. Infrastructure-error rule, retry policy, exclusion rules (2.7).
9. Primary analysis: estimator, interval method, test, α, sidedness.
10. Multiplicity: the confirmatory family and method; what is exploratory.
11. Sensitivity and secondary analyses (2.9).
12. What will be reported regardless of outcome (2.10) and where deviations will be logged.

### 2.12 Pitfalls, with their measured size

| Pitfall | Consequence | Guard |
|---|---|---|
| Treating N×K attempts as independent observations of one condition | SE too small by `sqrt(1+(K−1)·ICC)`. Nominal-95% coverage [computed / simulated]: K=3, ICC=0.2 → 0.90 / 0.89; K=5, ICC=0.5 → 0.74 / 0.73; K=5, ICC=0.8 → 0.66 / 0.64; K=10, ICC=0.5 → 0.60 (computed only) | Analyse task means (2.4) |
| Attempt-level paired test (McNemar on N×K pairs) | Type I error 0.08 to 0.22 at nominal 0.05 when the condition effect varies by task and K = 3 or 5 [simulated] | Analyse per-task differences (2.5) |
| Ignoring pairing (two-sample test on task means) | Valid but wasteful: type I error 0.000 to 0.043, power 0.18 where the paired test has 0.86 [simulated] | Paired analysis |
| Pooled unpaired two-proportion test on attempts | Type I error anywhere from 0.011 to 0.122 depending on the variance structure [simulated] | Paired analysis on task means |
| Normal instead of t critical values at small N | Type I error 0.06 to 0.076 at N = 20 [simulated] | df = N−1 |
| Wald interval for a proportion | Mean coverage 0.64 at n = 5, 0.82 at n = 15, 0.92 at n = 100 [read: Agresti & Coull 1998; reproduced] | Wilson (F1, F5) |
| Ignoring task families | Clustered SE up to 3× the naive SE on real evals [read: Miller 2024] | Cluster at the family level |
| Bootstrap that resamples attempts within resampled tasks | SE inflated up to `sqrt(2)` [derived; simulated 1.39 at K = 10 with identical tasks] | Resample tasks only |
| Reporting run-to-run spread on fixed tasks as "the" uncertainty | Omits between-task variance; in simulation a standard error of 0.013 against a true 0.068 (N = 50, K = 5, ICC = 0.8) | State the estimand (2.2) |
| Peeking: testing after each batch and stopping at p < 0.05 | Actual type I error 0.083, 0.107, 0.126, 0.142, 0.193, 0.248 for 2, 3, 4, 5, 10, 20 equally spaced looks [computed] | Fixed design or group-sequential boundary (3.8) |
| Cherry-picked seeds, best-of-K reported as the score | Seed alone can produce "significant" differences [read: Reimers & Gurevych 2017] | Pre-registered seeds; all attempts analysed |
| Underpowered design, significant result reported | True effect 1 SE: power 0.17, significant estimates overstate the effect 2.5-fold on average; 0.65 SE: power 0.10, 3.7-fold, wrong sign 4.5% of the time [computed with F31] | Design for the smallest effect of interest (3.3) |
| Several comparisons, each at 0.05 | Family-wise error grows with the number of tests | Holm on a pre-declared family (2.6) |
| Different resource limits, time of day or infrastructure error rates across conditions | Shifts of several points [read: Anthropic 2026] | 2.7, 2.8 |
| Lowering temperature to "reduce noise" | Can move attempt noise into between-task variance or bias the score [read: Miller 2024] | Keep the deployment setting; add attempts instead |
| Flexible analysis chosen after seeing data | Inflated false-positive rate [read: Simmons 2011 abstract; Gelman & Loken 2013] | 2.11 |

---

## 3. Design calculator specification

The calculator answers three questions before any money is spent: how precise will this
design be, what is the smallest difference it can detect, and how should a budget be split
between tasks and attempts. Section 4 lists the functions; this section gives the formulas
and where each comes from.

### 3.1 Model and variance of the estimators

Notation as in 2.1. Everything follows from the law of total variance applied to a task mean.

```
Var(Ȳ_ic)        = Var_i( E[Ȳ_ic | i] ) + E_i( Var[Ȳ_ic | i] )  = τ²_c + σ²_c / K_c
Var(θ̂_c)         = ( τ²_c + σ²_c / K_c ) / N                                    (1)

D_i = Ȳ_iB − Ȳ_iA
E[D_i | i]       = μ_iB − μ_iA
Var[D_i | i]     = σ²_iA / K_A + σ²_iB / K_B        (attempts independent across conditions)
Var(Δ̂)           = ( ω² + σ²_A / K_A + σ²_B / K_B ) / N                         (2)
   with  ω² = τ²_A + τ²_B − 2·ρ·τ_A·τ_B

Unpaired (different task samples of sizes N_A, N_B):
Var(θ̂_B − θ̂_A)   = ( τ²_A + σ²_A/K_A ) / N_A + ( τ²_B + σ²_B/K_B ) / N_B        (3)
```

- (1) is Miller 2024 §3.1, Snijders 2005 case 1 and Milletarì & Kundu 2026 eq. 18 [read].
  (2) is the quantity inside Miller's eq. 9 and 10 [read]. Both are re-derived above
  [derived] and (2) was checked by simulation: over 144 cells the ratio of the empirical
  standard deviation of Δ̂ to the square root of (2) was between 0.971 and 1.026, mean 0.998
  [simulated].
- Pairing helps through ρ. With τ_A = τ_B = τ: `ω² = 2τ²(1−ρ)`, against `2τ²` unpaired. Miller
  2024 gives the equivalent identity on observed scores,
  `SE_paired² = SE_A² + SE_B² − 2·SE_A·SE_B·Corr(Ȳ_A, Ȳ_B)` [read; exact on toy data,
  computed]. The observed correlation of task means is attenuated by attempt noise:
  `Corr(Ȳ_A, Ȳ_B) = ρ·τ_A·τ_B / sqrt((τ²_A + σ²_A/K_A)(τ²_B + σ²_B/K_B))` [derived].
- Design effect of repeated attempts for one condition: with `ICC = τ²/(τ² + σ²)`,
  `Var(θ̂) = (τ² + σ²)/(N·K) · [1 + (K−1)·ICC]` [read: Killip 2004; Snijders 2005]. The
  bracket is how much larger the true variance is than the "N·K independent attempts" value.
- Unequal attempt counts: replace `1/K_c` by the average of `1/K_ic` over tasks [derived].
- Three levels (G families, m tasks per family, K attempts): with between-family variance
  `τ²_F` and between-task-within-family variance `τ²_T`,
  `Var(θ̂) = τ²_F/G + τ²_T/(G·m) + σ²/(G·m·K)` [derived, same argument applied twice]. The
  number of families limits precision in the same way the number of tasks does in (1).
- Fixed-benchmark estimand (E3): only the attempt term remains,
  `Var(θ̂_c | tasks) = (1/N²) Σ_i σ²_ic / K_ic` [derived].

### 3.2 Standard errors

`SE = sqrt(Var)` from (1), (2), (3). Functions F24 to F26. For binary rewards the inputs can
be given as a pass rate and an ICC: `τ² = ICC·θ(1−θ)`, `σ² = (1−ICC)·θ(1−θ)` (F20).

### 3.3 Power and minimum detectable effect

For a two-sided level-α test of Δ = 0 with the paired t statistic on N tasks (df = N−1; use
G−1 with G family clusters):

```
λ      = |Δ| / SE                                  noncentrality
power  = 1 − F_nct(t_c; df, λ) + F_nct(−t_c; df, λ),   t_c = t_{1−α/2, df}            (4)
       ≈ Φ(λ − z_{1−α/2}) + Φ(−λ − z_{1−α/2})          normal approximation           (5)
MDE    = M · SE                                                                        (6)
   M = z_{1−α/2} + z_{power}                 normal multiplier
   M = t_{1−α/2, df} + t_{power, df}         Bloom's t multiplier
   M = the λ that solves (4) = target        exact
```

- (4) is the one-sample noncentral-t power used by statsmodels `TTestPower` and given for
  blocked designs by Hedges & Rhoads 2010 eq. 19 to 21 [read; computed agreement to 1e-12].
  Their noncentrality, written in their ICC and heterogeneity parameters, reduces to
  `Δ/sqrt((ω² + 2σ²/K)/N)` when both conditions have within variance σ² [derived].
- The normal multiplier is Miller 2024 eq. 10 and Snijders 2005 [read]; (5) is the power
  function of the same normal model. Snijders notes the two-sided approximation
  `Δ/SE ≈ z_{1−α/2} + z_{1−β}` is good only when power is not small (he gives 1−β ≥ 0.3).
- Bloom 2006: the multiplier is about 2.8 two-tail (2.5 one-tail) at α = 0.05 and 80% power
  once df exceeds about 20, and larger below [read].
- Multipliers at α = 0.05, power 0.80, two-sided [computed]:

  | df | ∞ (normal) | 199 | 99 | 49 | 29 | 19 | 9 |
  |---|---|---|---|---|---|---|---|
  | exact (4) | 2.8016 | 2.8152 | 2.8291 | 2.8580 | 2.8987 | 2.9536 | 3.1496 |
  | Bloom | 2.8016 | 2.8154 | 2.8295 | 2.8586 | 2.8994 | 2.9540 | 3.1456 |

  At power 0.90 the normal multiplier is 3.2415. With a Bonferroni-level α of 0.0125 (four
  comparisons) it is 3.3393 (normal), 3.3930 at df = 99 and 3.6430 at df = 19.
- Validation: across 72 simulated cells with a non-zero effect, the empirical power of the
  paired t-test minus formula (4) was between −0.014 and +0.019, mean 0.000 [simulated].
- **Design analysis for small effects** (Gelman & Carlin 2014): for a true effect Δ and
  standard error SE, report besides power the probability that a significant estimate has
  the wrong sign and the expected factor by which a significant estimate overstates Δ (F31).
  Power computed from the observed effect after the experiment is not informative [read:
  Card 2020].

### 3.4 Number of tasks for a target effect

```
N = M² · ( ω² + σ²_A/K_A + σ²_B/K_B ) / Δ²          rounded up                         (7)
```

(7) with the normal multiplier is Miller 2024 eq. 9 [read]. With the t distribution M
depends on N; iterate: start from the normal answer and increase N until (4) reaches the
target (F29). The t correction adds about two tasks in the examples below [computed].

### 3.5 Cost model and the split between tasks and attempts

**Cost model.** `C = N · ( c₀ + Σ_c K_c · c_c )`: c₀ is the fixed cost of having a task in the
experiment at all (generation, validation, environment build, human review; zero if tasks
already exist and cost nothing to include), c_c the cost of one attempt under condition c
(API tokens plus compute).

**Unconstrained optimum [derived].** Minimise (2) subject to the cost model. Write
`V(K) = ω² + Σ_c σ²_c/K_c` and `P(K) = c₀ + Σ_c K_c·c_c`, so that `Var(Δ̂) = V·P/C`. By the
Cauchy-Schwarz inequality applied to the vectors `(ω, σ_A/√K_A, σ_B/√K_B)` and
`(√c₀, √(K_A·c_A), √(K_B·c_B))`:

```
V(K)·P(K) ≥ ( ω·√c₀ + σ_A·√c_A + σ_B·√c_B )²
equality iff   K_c* = (σ_c / ω) · sqrt(c₀ / c_c)       for each condition c            (8)
then           N*   = C / ( c₀ + Σ_c K_c*·c_c )
               Var_min(Δ̂) = ( ω·√c₀ + Σ_c σ_c·√c_c )² / C                              (9)
```

For a single condition the same argument on (1) gives
`K* = sqrt((σ²/τ²)·(c₀/c)) = sqrt(((1−ICC)/ICC)·(c₀/c))`, which is eq. 10 of List, Sadoff &
Wagner 2010 with clusters read as tasks [read]. As they note, K* does not depend on the
budget: choose K, then buy as many tasks as the budget allows. (8) and (9) were checked
against a numerical minimiser on two scenarios [computed: K* agrees to 1e-7, the minimum
variance to 1e-15].

**Consequences.**

1. *K grows with attempt noise and with the fixed cost of a task.* Cheap attempts on
   expensive, noisy tasks call for many attempts; cheap tasks call for K = 1.
2. *No fixed cost and tasks to spare: K = 1.* With c₀ = 0 and A attempts per condition
   affordable, a balanced design has `Var = ω²/N + (σ²_A + σ²_B)/A`, which only improves with
   N [derived]. A second attempt is never better than a new task.
3. *Limited task pool.* With at most N_max tasks and A > N_max affordable attempts per
   condition, K must rise. Because K is an integer, the best balanced design is not always
   "all tasks": for `N_max < A < 2·N_max`, N = A/2 tasks with K = 2 beats N_max tasks with
   K = 1 whenever `A/N_max > 1 + ρ_D`, where `ρ_D = ω²/(ω² + σ²_A + σ²_B)` [derived]. Example
   [computed]:
   ω² = 0.02, σ² = 0.15 per condition, 150 attempts per condition affordable, pool of 100:
   75 tasks × 2 attempts gives SE 0.0476, 100 tasks × 1 attempt gives 0.0566. F32 finds this
   by enumeration.
4. *Diminishing returns in K.* For fixed N the attempt share of the variance is
   `(Σσ²_c/K)/(ω² + Σσ²_c/K)`; once it is small, more attempts are wasted. The floor is
   `SE = ω/√N`.
5. *Unequal conditions.* For a fixed N and a fixed attempt budget per task, the best split
   has `K_A/K_B = (σ_A/σ_B)·sqrt(c_B/c_A)`: more attempts for the noisier and for the cheaper
   condition [derived by the same inequality; the two-sample analogue is in List, Sadoff &
   Wagner 2010 §3.3].
6. *Several treatments against one control.* Minimising the sum of the m comparison variances
   gives the control `sqrt(m)` times the attempts of each treatment when variances and costs
   are equal [derived; the classical allocation rule for many-to-one comparisons, see
   Dunnett in 1.12]. With m = 4 and room for 12 attempts per task, K = 4 for the control and
   2 for each treatment gives attempt variance 0.1125 per comparison against 0.15 for the
   equal split [computed].
7. *A floor on N.* (8) sends N toward its minimum when ω² is small. [judgment] Keep N ≥ 20
   (the smallest size at which the simulations support the t procedures) and prefer N ≥ 50
   when the pass rate is near 0 or 1; ω² is rarely known well enough to justify a very small
   N.

**Integer search (F32).** Enumerate `K_A, K_B ∈ {1…K_max}`; for each take
`N = min(N_max, floor(C / (c₀ + K_A·c_A + K_B·c_B)))`; discard N below the floor; keep the
design with the smallest (2); break ties by lower cost, then smaller K_A + K_B, then smaller
K_A.

### 3.6 Where the planning values come from

In decreasing order of preference:

1. **A pilot on the actual tasks and conditions** with K ≥ 2 (better 3 to 4) on a random
   subset of tasks, analysed with F8. Estimates of ω² from 20 to 30 tasks are noisy and are
   often negative (the toy example T2 in section 4 gives −0.058); report the raw value and
   plan with a range. [judgment] If the pilot tasks are reused in the main experiment, say
   so in the pre-registration and choose N and K from the variance components only, without
   looking at the pilot difference between conditions. No source read here quantifies the
   error-rate effect of such a re-plan (see Wittes & Brittain in 1.12).
2. **Earlier runs of similar conditions on the same tasks**, same analysis.
3. **Structural identities for binary rewards.** `τ² + σ² = θ(1−θ) ≤ 1/4`. Given a guess of
   the pass rate and an ICC, F20 returns the split.
4. **Published regularities.** Wang 2025 reports that the single-attempt paired variance is
   close to `p(1−p)` across many LLM evals and that most of it is attempt noise [read]. As a
   planning default take `V₁ = ω² + σ²_A + σ²_B = p(1−p)` and vary the attempt share
   `f = (σ²_A + σ²_B)/V₁` over 0.5, 0.8, 0.95. These are defaults from other evals, not
   measurements on this project's tasks.

Minimum detectable differences under default 4 with p = 0.5 (V₁ = 0.25), α = 0.05, power
0.80, exact formula (4) [computed]:

| attempt share f | N | K=1 | K=2 | K=3 | K=5 | K=10 |
|---|---|---|---|---|---|---|
| 0.5 | 50 | 0.202 | 0.175 | 0.165 | 0.157 | 0.150 |
| 0.5 | 100 | 0.141 | 0.123 | 0.115 | 0.110 | 0.105 |
| 0.5 | 200 | 0.100 | 0.086 | 0.081 | 0.077 | 0.074 |
| 0.8 | 50 | 0.202 | 0.157 | 0.138 | 0.121 | 0.107 |
| 0.8 | 100 | 0.141 | 0.110 | 0.097 | 0.085 | 0.075 |
| 0.8 | 200 | 0.100 | 0.077 | 0.068 | 0.060 | 0.053 |
| 0.95 | 50 | 0.202 | 0.146 | 0.122 | 0.099 | 0.077 |
| 0.95 | 100 | 0.141 | 0.102 | 0.086 | 0.069 | 0.054 |
| 0.95 | 200 | 0.100 | 0.072 | 0.060 | 0.049 | 0.038 |

The K = 1 column does not depend on f: with one attempt only the total V₁ matters. How much
attempts help depends entirely on f, which is why the pilot must have K ≥ 2.

### 3.7 Worked numbers

All [computed] with the reference implementation; they double as known answers in section 4.

**Miller 2024's examples.** With ω² = 1/9 and no attempt noise, detecting δ = 0.03 at α =
0.05 and 80% power needs `(1.95996 + 0.84162)²·(1/9)/0.03² = 968.997 → 969` tasks (the paper:
"≈ 969"); the exact t version gives 971. With σ²_A = σ²_B = 1/6, ω² = 1/9, n = 198, the MDE
is 0.13273 at K = 1 and 0.07567 at K = 10 (the paper prints 13.2% and 7.5%, consistent with
truncation). With ω² = 1/12, the value its stated inputs imply, the three numbers are 727,
0.12852 and 0.06801.

**What a budget buys.** Two conditions, paired, no fixed cost per task, equal K, planning
values ω² = 0.02 and σ² = 0.15 per condition. For binary rewards at a pass rate of 0.5 these
correspond to an ICC of 0.4 and a pairing correlation of 0.9; attempts account for 94% of
the single-attempt paired variance, inside the range Wang 2025 reports. They are assumptions,
to be replaced by pilot estimates. Each cell: N × K, MDE at 80% power, power for a true
difference of 0.10.

| Budget | Cost per attempt | Pool of 50 tasks | Pool of 100 | Pool of 200 |
|---|---|---|---|---|
| $150 | $0.25 | 50×6, 0.107, 0.75 | 100×3, 0.098, 0.82 | 150×2, 0.095, 0.84 |
| $150 | $0.50 | 50×3, 0.140, 0.52 | 75×2, 0.135, 0.55 | 150×1, 0.130, 0.58 |
| $150 | $1.00 | 37×2, 0.195, 0.30 | 75×1, 0.185, 0.33 | 75×1, 0.185, 0.33 |
| $300 | $0.10 | 50×30, 0.070, 0.98 | 100×15, 0.057, 1.00 | 187×8, 0.049, 1.00 |
| $300 | $0.25 | 50×12, 0.086, 0.90 | 100×6, 0.075, 0.96 | 200×3, 0.069, 0.98 |
| $300 | $0.50 | 50×6, 0.107, 0.75 | 100×3, 0.098, 0.82 | 150×2, 0.095, 0.84 |
| $300 | $1.00 | 50×3, 0.140, 0.52 | 75×2, 0.135, 0.55 | 150×1, 0.130, 0.58 |
| $300 | $2.00 | 37×2, 0.195, 0.30 | 75×1, 0.185, 0.33 | 75×1, 0.185, 0.33 |
| $600 | $0.50 | 50×12, 0.086, 0.90 | 100×6, 0.075, 0.96 | 200×3, 0.069, 0.98 |
| $600 | $1.00 | 50×6, 0.107, 0.75 | 100×3, 0.098, 0.82 | 150×2, 0.095, 0.84 |
| $600 | $2.00 | 50×3, 0.140, 0.52 | 75×2, 0.135, 0.55 | 150×1, 0.130, 0.58 |

Reading the table: the number of paid attempts sets the scale (300 attempts per condition
give an MDE near 0.10), a larger pool helps by a few points at most, and at $1 or more per
attempt a $300 experiment can only detect differences of 13 points or more. The dollar
figures are illustrative inputs; no trial cost was measured for this note.

**Sensitivity to the variance split** at N = 100, K = 3: (ω², σ²) = (0.005, 0.12) → MDE
0.082; (0.02, 0.15) → 0.098; (0.05, 0.10) → 0.097; (0.10, 0.075) → 0.110.

**Several treatments against one control**, Bonferroni-level α = 0.05/m, N = 100, K = 3: MDE
0.098 (m = 1), 0.108 (m = 2), 0.114 (m = 3), 0.118 (m = 4), with 600, 900, 1,200 and 1,500
attempts in total. Each added condition costs N·K attempts and widens every comparison.

**Tasks needed** for 80% power with ω² = 0.02, σ² = 0.15 per condition (normal / exact t):

| True difference | K = 1 | K = 3 | K = 5 |
|---|---|---|---|
| 0.05 | 1005 / 1007 | 377 / 379 | 252 / 254 |
| 0.10 | 252 / 254 | 95 / 97 | 63 / 65 |
| 0.15 | 112 / 114 | 42 / 44 | 28 / 30 |

**Small true effects.** At N = 100, K = 3 (SE 0.0346) a true difference of 0.03 has power
0.139; a result that reaches significance has the wrong sign with probability 0.017 and
overstates the difference by a factor of 2.84 on average. A true difference of 0.10 has
power 0.816 (0.823 by the normal formula).

### 3.8 Interim looks

A fixed design (N and K set in advance, one analysis at the end) is the default. Testing
repeatedly at the nominal level inflates the type I error; for equally spaced looks at a
normally distributed statistic with nominal two-sided α = 0.05 [computed by recursive
numerical integration, Monte Carlo check at 2 and 5 looks]:

| Looks | 1 | 2 | 3 | 4 | 5 | 10 | 20 | 50 |
|---|---|---|---|---|---|---|---|---|
| Actual type I error | 0.0500 | 0.0831 | 0.1073 | 0.1262 | 0.1417 | 0.1934 | 0.2479 | 0.3205 |

If stopping early matters (it saves money when the effect is large), pre-register a
group-sequential design: the number of looks, the fraction of *tasks* completed under all
conditions at each look, and a boundary. Two-sided z boundaries for overall α = 0.05 and
equally spaced looks [computed two ways: recursive integration and scipy's multivariate
normal rectangle probability, which returned 0.050000 for every row]:

| Looks | Pocock (same at every look) | O'Brien-Fleming |
|---|---|---|
| 2 | 2.1783 (nominal p 0.0294) | 2.7965, 1.9774 |
| 3 | 2.2895 (0.0221) | 3.4711, 2.4544, 2.0040 |
| 4 | 2.3613 (0.0182) | 4.0486, 2.8628, 2.3375, 2.0243 |
| 5 | 2.4132 (0.0158) | 4.5617, 3.2256, 2.6337, 2.2809, 2.0401 |

- The two-look Pocock value reproduces the "α = 0.029 at each of two looks" of Albers 2019
  [read]. The constants agree with the classical tables as I recall them; those tables were
  not opened (1.12).
- [judgment] Pocock boundaries stop early more often and cost more at the final look.
  O'Brien-Fleming boundaries almost never stop at the first look and leave the final test
  nearly unchanged (1.977 against 1.960 for two looks), which suits a study that mainly
  wants protection against an accidental peek.
- The boundaries are for z statistics. [judgment] With t statistics on few tasks, convert
  each boundary to its nominal p-value (`2·(1 − Φ(b))`) and compare the paired t-test's
  p-value with it. This was not validated by simulation here.
- An effect estimate reported after stopping early for significance is biased away from
  zero [judgment; Nie 2018 documents bias of sample means under adaptive data collection].
  Report it with that caveat.
- Fully sequential, anytime-valid methods exist (Howard 2021; Waudby-Smith & Ramdas 2020;
  Ramdas 2023; applied to LLM evaluation by Hsu & Shekhar 2026) [read: abstracts]. They
  allow a look after every task at the price of wider intervals. They are not specified
  here; add them only if continuous monitoring is a requirement.
- Adaptive allocation (dropping conditions, concentrating attempts on informative tasks)
  changes the sampling distribution of the estimates [read: Nie 2018 abstract]. It is out of
  scope for a confirmatory comparison at this budget.

### 3.9 What was validated and what was not

Validated by simulation (section 5): formula (2) for the standard error; formula (4) for
power; type I error of the paired t-test, sign-flip and McNemar variants; coverage of the
single-condition intervals; the bootstrap inflation factor. Validated by an independent
numerical route: (8), (9), the group-sequential constants, every known answer in section 4.

Not validated: N below 20; K above 5 in the coverage and test studies (10 in the bootstrap
study); family clustering; unbalanced attempt counts; reward distributions other than
Bernoulli and Beta; the t-statistic use of the group-sequential boundaries; the effect of
re-planning from a pilot.

---

## 4. Implementation checklist

A developer can implement the module from this section alone. Names and signatures are
suggestions; the mathematical definitions, edge-case behaviour and known answers are the
contract. Every known answer was produced by the reference implementation
`.scratch/stm/calc/refstats.py` and confirmed by the second route named in the entry
(statsmodels, scipy, a published table, a hand calculation or exact enumeration). A final
script holds 775 of these values as typed here and recomputes each one; a second script
confirms that every number with four or more decimals in sections 3 and 4 appears in the
first or is a rounding of one that does (section 6).

### 4.1 Conventions

- Suggested module: `cascadebench.evalstats` (one file). Not created by this note.
- Dependencies: numpy and scipy only. statsmodels is used only in tests as a cross-check.
  **Note:** numpy and scipy are in the `analysis` dependency group of `pyproject.toml`, not in
  `[project].dependencies`; importing this module from the core package needs a decision on
  that (not changed here).
- Pure functions: no I/O, no global random state. Functions that use randomness take `seed`
  and create `numpy.random.default_rng(seed)`.
- `scores`: a sequence of per-task sequences of floats (ragged allowed), or a 2-D float array
  with NaN for missing attempts. Rewards must lie in [0, 1]; otherwise `ValueError`.
- Paired functions take two aligned inputs (same tasks, same order). Aligning by task id is
  the caller's job.
- All sample variances use the n−1 denominator unless stated. `numpy.var` defaults to n.
- `confidence` in (0, 1); `alpha = 1 − confidence`; `z = Φ⁻¹(1 − alpha/2)`.
- Invalid arguments raise `ValueError`. Quantities that are undefined for valid data (the
  standard error of a single task, a variance component without repeated attempts) are
  returned as NaN, with a `degenerate` flag where noted.
- Return small frozen dataclasses (or TypedDicts) with the field names used below.

### 4.2 Toy data

```
T1   = [[1,1,1],[1,1,0],[0,0,0],[1,0,0],[1,1,1],[0,0,1]]                 6 tasks × 3 attempts
T2A  = [[1,1,1,0],[1,0,1,1],[0,0,1,0],[1,1,1,1],[0,1,0,0],[1,1,0,1],[0,0,0,0],[1,0,1,1]]
T2B  = [[1,0,1,0],[0,0,1,1],[0,0,0,0],[1,1,0,1],[0,0,0,0],[1,0,0,1],[0,0,0,1],[1,0,0,0]]
T3B  = [[1,1,1,1],[0,0,0,0],[0,0,0,0],[1,1,1,1],[1,1,0,1],[0,0,0,1],[0,0,0,0],[1,0,0,0]]
RAGGED = [[1,1,1],[1,0],[0,0,0,0],[1],[0,1,1]]
V8   = [0.2, 0.4, 0.4, 0.6, 1.0, 0.0, 0.8, 0.6]
W6   = [0.0, 0.2, 0.6, 0.2, 0.4, 0.0]
V5   = [0.0, 0.2, 0.4, 0.4, 1.0]
D10  = [0.4, -0.2, 0.6, 0.0, 0.2, 0.8, -0.4, 0.2, 0.6, 0.2]
D18  = [0.2,0.6,0.6,0.2,0.2,0.2,0.4,0.2,0.4,-0.6,0.8,0.2,0.4,0.2,0.2,0.4,0.4,0.2]
U18  = [1,1,0,1,0,0,0,1,1,1,1,0,0,0,1,1,0,1]     with clusters
C18  = [0,0,0,0,0,1,1,1,2,2,3,3,3,3,4,5,5,5]
P15  = [0.0001,0.0004,0.0019,0.0095,0.0201,0.0278,0.0298,0.0344,0.0459,
        0.3240,0.4262,0.5719,0.6528,0.7590,1.000]          (Benjamini & Hochberg 1995, p. 295)
P6   = [0.04, 0.001, 0.04, 0.03, 0.5, 0.012]
```

Task means: T1 → (1, 2/3, 0, 1/3, 1, 1/3); T2A → (0.75, 0.75, 0.25, 1, 0.25, 0.75, 0, 0.75);
T2B → (0.5, 0.5, 0, 0.75, 0, 0.5, 0.25, 0.25); T3B → (1, 0, 0, 1, 0.75, 0.25, 0, 0.25).
`D8 = means(T2A) − means(T3B) = (−0.25, 0.75, 0.25, 0, −0.5, 0.5, 0, 0.5)`;
`means(T2A) − means(T2B) = (0.25, 0.25, 0.25, 0.25, 0.25, 0.25, −0.25, 0.5)`.

### 4.3 Functions: estimation and testing

#### F1 `binomial_interval(successes, n, confidence=0.95, method="wilson") -> (lo, hi)`

For x successes in n **independent** Bernoulli trials with a common success probability
(tasks at K = 1, or attempts on one task). Not for pooled attempts over tasks. `p̂ = x/n`.

- `"wald"`: `p̂ ± z·sqrt(p̂(1−p̂)/n)`.
- `"wilson"`: `( p̂ + z²/(2n) ± z·sqrt( p̂(1−p̂)/n + z²/(4n²) ) ) / (1 + z²/n)`.
- `"agresti-coull"`: `ñ = n + z²`, `p̃ = (x + z²/2)/ñ`, `p̃ ± z·sqrt(p̃(1−p̃)/ñ)`.
- `"clopper-pearson"`: `lo = Beta⁻¹(alpha/2; x, n−x+1)` (0 if x = 0),
  `hi = Beta⁻¹(1−alpha/2; x+1, n−x)` (1 if x = n).
- `"jeffreys"`: the alpha/2 and 1−alpha/2 quantiles of `Beta(x+½, n−x+½)`.
- `"bayes-uniform"`: the same quantiles of `Beta(x+1, n−x+1)` (Bowyer 2025 eq. 7).
- Clip every result to [0, 1]. `n` may be a positive real number for `"wilson"` and `"wald"`
  (needed by F5).
- Edge cases: `n ≤ 0`, `x < 0`, `x > n`, confidence outside (0, 1) → `ValueError`. At x = 0
  the Wald interval is (0, 0) and the Wilson lower limit is exactly 0 (floating point may
  give ±1e-17; clip). At x = 0 or x = n the Jeffreys and Bayes intervals do not contain p̂.
- Sources: formulas from Agresti & Coull 1998 and Bowyer 2025 appendix A [read].
- Known answers, 95% (ours = statsmodels `proportion_confint` = scipy `binomtest().proportion_ci`
  where available, maximum difference 2.2e-16):

  | x, n | wilson | clopper-pearson | jeffreys | agresti-coull |
  |---|---|---|---|---|
  | 0, 10 | (0, 0.277532799863) | (0, 0.308497107819) | (0.000047890433, 0.217196267509) | (0, 0.320887305751) |
  | 1, 10 | (0.017876213095, 0.404150026795) | (0.002528578544, 0.445016117028) | (0.011011673763, 0.381314771067) | (0, 0.425967737395) |
  | 7, 20 | (0.181191824101, 0.567145723315) | (0.153909204785, 0.592188534533) | (0.172276213632, 0.567766093841) | (0.179926361438, 0.568411185978) |
  | 20, 20 | (0.838874841947, 1) | (0.831566529017, 1) | (0.883361017095, 0.999975753522) | (0.810190439458, 1) |
  | 15, 50 | (0.191035535009, 0.437503504645) | (0.178617845664, 0.446082325661) | (0.186877132536, 0.435527907702) | (0.190270703423, 0.438268336230) |
  | 0, 1 | (0, 0.793450685623) | (0, 0.975) | (0.000385580981, 0.853253683690) | (0, 0.832500514521) |

  Also: 7, 20 `"wald"` (0.140962696905, 0.559037303095); `"bayes-uniform"`
  (0.181071625540, 0.569675482904); 0, 10 `"bayes-uniform"` (0.002298972214, 0.284914152918).
  At 90%: 7, 20 wilson (0.202260040057, 0.533487311152), clopper-pearson
  (0.177310917574, 0.558034511315). At 99%: wilson (0.146393441377, 0.628338178953),
  clopper-pearson (0.113879763267, 0.656568584232).
- Validation of the whole family: exact mean coverage under a uniform prior reproduces
  Agresti & Coull 1998 table 1 for n = 5, 15, 30, 50, 100 (all 15 entries within 0.0005).

#### F2 `task_means(scores) -> (means, counts)`

Per-task mean over non-missing attempts and the number of non-missing attempts. A task with
no valid attempt has mean NaN and count 0.

- Known answers [hand]: T1 → means (1, 0.666666666667, 0, 0.333333333333, 1, 0.333333333333),
  counts (3,3,3,3,3,3). RAGGED → (1, 0.5, 0, 1, 0.666666666667), (3, 2, 4, 1, 3).
  `[[1, 0, nan], [nan, nan, nan], [0.5, 0.25, 1.0]]` → (0.5, nan, 0.583333333333), (2, 0, 3).

#### F3 `mean_ci(values, confidence=0.95, dist="t") -> {mean, se, lo, hi, df, n}`

One value per independent unit (task means, per-task differences, family means).
`se = s/√n`, `s² = Σ(v−v̄)²/(n−1)`, `df = n−1`, interval `mean ± q·se` with
`q = t_{1−alpha/2, df}` (`dist="t"`) or `z` (`dist="z"`).

- Edge cases: empty → `ValueError`; n = 1 → se, lo, hi NaN, df 0; all values equal → se 0 and
  a zero-width interval (callers flag it as degenerate).
- Known answers (= `scipy.stats.sem` and `scipy.stats.t.interval`): V8 → mean 0.5, se
  0.113389341903, df 7, t interval (0.231876812265, 0.768123187735), z interval
  (0.277760973640, 0.722239026360). Task means of T1 → mean 0.555555555556, se
  0.164804410824, df 5, (0.131912330658, 0.979198780453).

#### F4 `clustered_mean_se(values, clusters, correction="cr1") -> {mean, se, n_units, n_clusters, df}`

Mean of all units with a cluster-robust standard error. With `e_j = y_j − ȳ` and
`S_g = Σ_{j in g} e_j`:

```
V_CR0 = Σ_g S_g² / n²          V_CR1 = G/(G−1) · V_CR0          se = sqrt(V),  df = G − 1
```

- Use: attempts clustered by task, or task-level values clustered by family. With equal
  cluster sizes CR1 equals the standard error of the mean of cluster means; with clusters of
  size one it equals `s/√n` [derived; computed].
- Edge cases: lengths differ or empty → `ValueError`; G = 1 with `"cr1"` → se NaN. The
  cluster-robust SE can be smaller than the naive SE when the within-cluster correlation in
  the sample is negative; with few clusters that is noise.
- Known answers (= statsmodels `OLS(y, 1).fit(cov_type="cluster", cov_kwds={"groups": g})`,
  whose default small-sample factor is `G/(G−1)·(n−1)/(n−k)` with k = 1; CR0 matches
  `use_correction=False`; agreement 1e-16): U18 with C18 → mean 0.555555555556, CR1 se
  0.106916716517, CR0 se 0.097601162351, n_clusters 6, df 5. The 18 attempts of T1 clustered
  by task → 0.164804410824 (the F3 value; the naive pooled SE is 0.120516921010). D8 with
  families (0,0,1,1,2,2,3,3) → se 0.059839194235, df 3 (the unclustered SE is
  0.148935958193).
- Miller 2024 eq. 4 uses slightly different finite-sample scaling (U18/C18: 0.101650843662);
  it is not the definition used here.

#### F5 `wilson_effective_interval(mean, se, n_fallback, confidence=0.95, n_max=None) -> {lo, hi, n_eff}`

Wilson interval for a mean pass rate estimated from clustered binary data.

```
n_eff = mean·(1 − mean) / se²        if se > 0 and 0 < mean < 1
n_eff = n_fallback                    otherwise (pass the number of tasks)
n_eff = min(n_eff, n_max) if n_max is given;   n_eff = max(n_eff, 1)
(lo, hi) = binomial_interval with p̂ = mean and n = n_eff, method "wilson"
```

- `mean` and `se` come from F3 on task means (or F4 with family clusters). For K = 1 this
  gives `n_eff = N − 1`.
- The effective-sample-size idea is the one documented for Inspect's `ci_wilson(cluster=…)`
  [read]; the formula is this note's. Coverage 0.909 to 0.975 in simulation for binary
  rewards (5.1). For fractional rewards it is a heuristic (5.5).
- Known answers [computed; the Wilson step equals F1]: T1 (mean 0.555555555556, se
  0.164804410824, n_fallback 6) → n_eff 9.090909090909, (0.267730384475, 0.810376039422).
  Degenerate (mean 1.0, se 0.0, n_fallback 6) → n_eff 6, (0.609665712098, 1.0), equal to
  `binomial_interval(6, 6)`.

#### F6 `stratified_mean_se(values, strata, weights=None) -> {mean, se}`

For families treated as fixed strata. With stratum means `m_f`, variances `s²_f` and sizes
`n_f`: `mean = Σ_f W_f·m_f`, `se² = Σ_f W_f²·s²_f/n_f`; default weights `W_f = n_f/n`.

- Edge cases: a stratum with one unit has no variance estimate → se NaN; weights must be
  non-negative and sum to 1 (tolerance 1e-9), else `ValueError`.
- Known answers [numpy and hand calculation]: D8 with strata (0,0,1,1,2,2,3,3) → mean
  0.15625, se 0.190086329072; with weights (0.4, 0.3, 0.2, 0.1) → mean 0.1625, se
  0.228103594886. Values (1,0,1, 1,0,0,1, 0.5,0.5) with strata (a,a,a,b,b,b,b,c,c) → mean
  0.555555555556, se 0.169725025739.

#### F7 `variance_components(scores) -> {mean, n_tasks, s2_task_means, se_mean, var_within, var_between_raw, var_between, icc}`

Method-of-moments estimates of τ² and σ² for one condition.

```
ȳ_i, K_i, s²_i     per-task mean, attempt count, attempt variance (n−1; defined if K_i ≥ 2)
mean          = (1/N) Σ ȳ_i
s2_task_means = Σ (ȳ_i − mean)² / (N − 1)
se_mean       = sqrt(s2_task_means / N)
var_within    = average of s²_i over tasks with K_i ≥ 2                    estimates σ²
noise_i       = s²_i / K_i  if K_i ≥ 2,  else  var_within / K_i
var_between_raw = s2_task_means − (1/N) Σ noise_i                          estimates τ²
var_between   = max(0, var_between_raw)
icc           = var_between / (var_between + var_within)
```

- Unbiased for τ² and σ² under the model of 2.1, including unequal within-task variances
  [derived: `E[s2_task_means] = τ² + mean of σ²_i/K_i`]. For balanced data it is the
  one-way ANOVA estimator `(MSB − MSW)/K` and equals Wang 2025's corrected estimator up to
  the n versus n−1 convention for the variance of task means [computed].
- Edge cases: fewer than two tasks with data → `ValueError`; no task with K_i ≥ 2 →
  var_within, var_between_raw, var_between, icc all NaN (se_mean is still valid); report
  `var_between_raw` even when negative; icc NaN if both components are 0.
- Known answers: T1 → mean 0.555555555556, s2_task_means 0.162962962963, se_mean
  0.164804410824, var_within 0.166666666667, var_between 0.107407407407, icc 0.391891891892
  (ANOVA by hand: MSB 0.488888888889, MSW 0.166666666667; statsmodels `MixedLM` REML with the
  default optimiser: 0.1074087, 0.1666662). RAGGED → mean 0.633333333333, s2_task_means
  0.172222222222, se_mean 0.185592145428, var_within 0.208333333333, var_between
  0.058333333333, icc 0.21875 [hand]. `[[1],[0],[1],[1]]` → se_mean 0.25, components NaN.
  `[[1,0],[0,1],[1,0],[0,1]]` → var_within 0.5, var_between_raw −0.25, var_between 0, icc 0.

#### F8 `paired_variance_components(scores_a, scores_b) -> {mean_diff, n_tasks, s2_diff, se_diff, var_within_a, var_within_b, omega2_raw, omega2, var_between_a_raw, var_between_b_raw, cov_task_means, corr_task_means_observed, corr_task_means_disattenuated}`

Estimates of ω², σ²_A, σ²_B (Miller's planning quantities) and of the pairing correlation.
`D_i = ȳ_i(first) − ȳ_i(second)`; tasks without data in either condition are dropped.

```
s2_diff     = sample variance of D_i;      se_diff = sqrt(s2_diff / N)
var_within_c, noise_ic                      as in F7, per condition
omega2_raw  = s2_diff − mean_i(noise_iA) − mean_i(noise_iB);     omega2 = max(0, omega2_raw)
cov_task_means = sample covariance of (ȳ_iA, ȳ_iB)              unbiased for Cov(μ_A, μ_B)
corr_task_means_disattenuated = cov / sqrt(var_between_a_raw · var_between_b_raw),
                                clipped to [−1, 1]; NaN if either raw variance ≤ 0
```

- Identity for balanced data: `omega2_raw = var_between_a_raw + var_between_b_raw − 2·cov`
  [computed, exact].
- Known answers [computed; the paired SE equals `scipy.stats.ttest_rel`; the components match
  Wang 2025's array formulas after converting between the n and n−1 conventions]: (T2A, T3B)
  → mean_diff 0.15625, s2_diff 0.177455357143,
  se_diff 0.148935958193, var_within_a 0.1875, var_within_b 0.09375, omega2 0.107142857143,
  var_between_a_raw 0.073660714286, var_between_b_raw 0.171875, cov 0.069196428571,
  observed correlation 0.450983639821, disattenuated 0.614977690665. (T2A, T2B) → mean_diff
  0.21875, s2_diff 0.043526785714, se_diff 0.073762105544, var_within 0.1875 and 0.21875,
  omega2_raw −0.058035714286, omega2 0, var_between_b_raw 0.015625, cov 0.073660714286,
  observed correlation 0.800132264199, disattenuated 1.0 (clipped).

#### F9 `conditional_se(scores) -> float`

Standard error of the mean of task means with the task set held fixed (estimand E3):
`sqrt( Σ_i s²_i / K_i ) / N`. For a paired difference: `sqrt(se_A² + se_B²)`.

- Edge cases: any task with fewer than two attempts → NaN.
- Known answers [hand]: T1 → 0.096225044865 (= `sqrt((1/3)/36)`). T2A and T3B combined →
  0.09375; T2A and T2B combined → 0.112673477358.

#### F10 `paired_diff_ci(first, second=None, confidence=0.95) -> {diff, se, lo, hi, t, df, p, n, degenerate}`

Paired t procedure on per-task values; returns first − second (pass differences alone as
`first`). `diff = mean(D)`, `se = s_D/√N`, `df = N−1`, `t = diff/se`,
`p = 2·(1 − F_t(|t|; df))`, interval `diff ± t_{1−alpha/2, df}·se`.

- Edge cases: N < 2 → se, interval, t, p NaN. se = 0 and diff = 0 → t = 0, p = 1,
  degenerate. se = 0 and diff ≠ 0 → t and p NaN, degenerate (the caller reports F12 and the
  fallback of 2.4, never "p = 0").
- Known answers (= `scipy.stats.ttest_rel` / `ttest_1samp` and their confidence intervals):
  means(T2A), means(T3B) → diff 0.15625, se 0.148935958193, (−0.195927578677,
  0.508427578677), t 1.049108636328, df 7, p 0.328993310584. means(T2A), means(T2B) → diff
  0.21875, se 0.073762105544, (0.044330336382, 0.393169663618), t 2.965614910077, p
  0.020937570207. D10 → diff 0.24, se 0.118509258898, (−0.028086568873, 0.508086568873), t
  2.025158221667, df 9, p 0.073507134117.

#### F11 `welch_diff_ci(a, b, confidence=0.95) -> {diff, se, lo, hi, t, df, p}`

Unpaired comparison of per-task values from two independent task samples.
`se² = s²_a/n_a + s²_b/n_b`; Welch-Satterthwaite
`df = (s²_a/n_a + s²_b/n_b)² / ( (s²_a/n_a)²/(n_a−1) + (s²_b/n_b)²/(n_b−1) )`.

- Do not use on paired data (valid but wasteful, 5.2).
- Known answers (= `scipy.stats.ttest_ind(equal_var=False)`): V8, W6 → diff 0.266666666667,
  se 0.148216915257, df 11.999816711868, t 1.799164867280, p 0.097171167788,
  (−0.056270796942, 0.589604130276). means(T2A), means(T3B) → se 0.198698331110, df
  13.256946250798, p 0.445481662014.

#### F12 `sign_flip_pvalue(diffs, n_resamples=9999, seed=0, max_exact_n=20) -> {p, exact, n_nonzero}`

Two-sided paired randomization test. Drop zero differences (m remain). `T = |Σ d_i|`.

- Exact (m ≤ max_exact_n): `p = #{ s ∈ {−1,+1}^m : |Σ s_i·|d_i|| ≥ T − tol } / 2^m`.
- Monte Carlo (m > max_exact_n): draw B sign vectors uniformly;
  `p = (1 + #{T* ≥ T − tol}) / (B + 1)`.
- `tol = 1e-12 · max(1, Σ|d_i|)` guards floating-point ties.
- Edge cases: all differences zero → p = 1, exact; the smallest possible exact p is `2/2^m`.
- For ±1 differences the exact p equals the exact conditional McNemar p-value [computed].
- Known answers (= `scipy.stats.permutation_test(permutation_type="samples",
  n_resamples=np.inf)`): D10 → 54/512 = 0.10546875. D8 → 28/64 = 0.4375 (two zeros dropped).
  means(T2A) − means(T2B) → 16/256 = 0.0625. One +1, seven −1 and thirteen zeros → 18/256 =
  0.0703125. D18 → 366/262144 = 0.00139617919921875. Monte Carlo path: D10 repeated three
  times (27 non-zero) has exact p 245274/2²⁷ = 0.001827433705 [dynamic programming over
  integer sums]; with B = 99,999 accept 0.00183 ± 0.0007 (five Monte Carlo standard errors).

#### F13 `mcnemar(b, c, method="mid-p") -> {statistic, p, n_discordant}`

Paired binary outcomes at K = 1. b and c are the two discordant counts, n = b + c,
`f(x) = C(n, x)/2^n`, `F(x) = Σ_{j≤x} f(j)`.

- `"asymptotic"`: statistic `(b−c)²/n`, p from χ² with 1 df.
- `"asymptotic-cc"`: statistic `(|b−c| − 1)²/n`, p from χ² with 1 df.
- `"exact"`: `p = min(1, 2·F(min(b, c)))`.
- `"mid-p"`: `p = 2·F(min(b, c)) − f(min(b, c))` if b ≠ c, and `1 − f(b)/2` if b = c.
- Definitions are Fagerland 2013 equations 1 to 6 [read]. Recommended: mid-p (or
  asymptotic); the other two are provided for comparison only.
- Edge cases: negative counts → `ValueError`; n = 0 → p = 1, statistic NaN. With b = c the
  continuity-corrected statistic is 1/n, not 0 (same as statsmodels).
- Known answers (asymptotic, cc and exact = statsmodels `mcnemar`; mid-p = direct summation
  over outcomes at least as extreme; all four = Fagerland 2013 table 6 to the four digits
  printed there):

  | b, c | asymptotic | asymptotic-cc | exact | mid-p |
  |---|---|---|---|---|
  | 1, 7 | 0.033894853525 | 0.077099871744 | 0.0703125 | 0.0390625 |
  | 6, 16 | 0.033006257661 | 0.055008833629 | 0.052478790283 | 0.034689664841 |
  | 3, 3 | 1.0 | 0.683091398310 | 1.0 | 0.84375 |
  | 0, 5 | 0.025347318677 | 0.073638270120 | 0.0625 | 0.03125 |
  | 10, 10 | 1.0 | 0.823063273758 | 1.0 | 0.911901473999 |
  | 0, 1 | 0.317310507863 | 1.0 | 1.0 | 0.5 |

#### F14 `paired_binary_diff_ci(n11, n10, n01, n00, confidence=0.95, method="wald+2") -> {diff, center, se, lo, hi}`

Interval for P(first = 1) − P(second = 1) from a paired 2×2 table at K = 1. n10 counts
tasks where only the first condition succeeded, n01 where only the second did,
`n = n11 + n10 + n01 + n00`.

```
"wald":    b = n10, c = n01, m = n
"wald+2":  b = n10 + 0.5, c = n01 + 0.5, m = n + 2          (Agresti & Min 2005, eq. 2, N = 2)
center = (b − c)/m;   se = sqrt( (b + c) − (b − c)²/m ) / m;   center ± z·se, clipped to [−1, 1]
diff   = (n10 − n01)/n                                        (the point estimate, unshrunk)
```

- Edge cases: n = 0 → `ValueError`. No discordant pairs: Wald gives (0, 0); Wald+2 gives a
  proper interval.
- Known answers (= Agresti & Min 2005 table V to three decimals, and an independent
  weighted-moments calculation): table (53, 16, 8, 9) → diff 0.093023255814; `"wald"` se
  0.056074746764, (−0.016881228286, 0.202927739914); `"wald+2"` center 0.090909090909, se
  0.055985635970, (−0.018820739244, 0.200638921063). (10, 0, 0, 10) `"wald+2"` → center 0,
  se 0.045454545455, (−0.089089272025, 0.089089272025). (0, 5, 0, 0) `"wald+2"` → center
  0.714285714286, se 0.222626777850, (0.277945247706, 1.0).

#### F15 `cluster_bootstrap_ci(values, clusters=None, confidence=0.95, n_resamples=10000, seed=0) -> {mean, se, lo, hi}`

Percentile bootstrap of the mean of cluster means; whole clusters are resampled with
replacement. With `clusters=None` every value is its own cluster (pass task means or
per-task differences). `se` is the standard deviation of the bootstrap means; `lo`, `hi`
are their alpha/2 and 1−alpha/2 quantiles (`numpy.quantile`, default method).

- Reference call sequence, for bit-reproducibility: `idx = rng.integers(0, G, size=(B, G))`,
  `boot = cluster_means[idx].mean(axis=1)`.
- Sensitivity analysis only; at N = 20 it under-covers like the t-interval (5.1).
- Edge cases: one cluster → se 0 and a zero-width interval; flag it.
- Known answers [exact enumeration of all 5⁵ = 3,125 resamples]: V5 → mean 0.4; the exact
  bootstrap standard deviation is `sqrt(Σ(x−x̄)²)/n` = 0.149666295471 (accept ±2% at B =
  20,000); the 80% percentile interval converges to (0.20, 0.60), with at least 0.011 of
  probability mass separating each endpoint from its neighbour, so it is a stable test at
  B = 20,000. The 95% interval converges to (0.16, 0.72) but the lower endpoint is separated
  by only 0.0007 of mass; do not assert it. Values (0.0, 0.2, 0.4, 0.4, 1.0, 0.6) with
  clusters (0,0,1,1,2,2) → cluster means (0.1, 0.4, 0.8), mean 0.433333333333, exact
  bootstrap standard deviation 0.165551826953 [enumeration of 27 resamples]. With the
  reference call sequence, numpy 2.5.5, seed 3, B = 20,000, confidence 0.80: se
  0.14974440138211265, (0.2, 0.6).

#### F16 `holm(pvalues) -> adjusted`

Holm step-down adjusted p-values in the input order. Sort ascending `p_(1) ≤ … ≤ p_(m)`:
`adj_(i) = max_{j ≤ i} min(1, (m − j + 1)·p_(j))`. Reject where `adj ≤ α`. Controls the
family-wise error rate under any dependence.

- Edge cases: empty input → empty output; p outside [0, 1] or NaN → `ValueError`; ties keep
  equal adjusted values.
- Known answers (= statsmodels `multipletests(method="holm")`, difference 0): P15 →
  (0.0015, 0.0056, 0.0247, 0.114, 0.2211, 0.278, 0.278, 0.278, 0.3213, 1, 1, 1, 1, 1, 1),
  three rejections at 0.05. P6 → (0.12, 0.006, 0.12, 0.12, 0.5, 0.06). `[0.03]` → `[0.03]`.

#### F17 `benjamini_hochberg(pvalues, dependence="independent-or-positive") -> adjusted`

Benjamini-Hochberg step-up adjusted p-values in the input order:
`adj_(i) = min_{j ≥ i} min(1, m·p_(j)/j)`. With `dependence="arbitrary"` multiply by
`Σ_{j=1..m} 1/j` first (Benjamini-Yekutieli).

- Known answers (= statsmodels `fdr_bh` / `fdr_by` and `scipy.stats.false_discovery_control`,
  difference ≤ 1.2e-16): P15 → (0.0015, 0.003, 0.0095, 0.035625, 0.0603, 0.063857142857,
  0.063857142857, 0.0645, 0.0765, 0.486, 0.581181818182, 0.714875, 0.753230769231,
  0.813214285714, 1.0), four rejections at 0.05, as in Benjamini & Hochberg 1995 (Bonferroni,
  Holm and Hochberg reject three). P15 with `"arbitrary"` → first four 0.0049773435,
  0.0099546870, 0.0315231754, 0.1182119079; three rejections. P6 → (0.048, 0.006,
  0.048, 0.048, 0.5, 0.036); with `"arbitrary"` → (0.1176, 0.0147, 0.1176, 0.1176, 1.0,
  0.0882).

#### F18 `pass_at_k(c, n, k) -> float`

Unbiased estimate of `1 − (1−p)^k` from c successes in n attempts on one task:
`1 − C(n−c, k)/C(n, k)`, with `C(a, k) = 0` when a < k (Chen 2021).

#### F19 `pass_hat_k(c, n, k) -> float`

Unbiased estimate of `p^k`: `C(c, k)/C(n, k)`, 0 when c < k (Yao 2024).

- Both: `1 ≤ k ≤ n`, `0 ≤ c ≤ n`, integers, else `ValueError`. Use exact integer binomials
  (`math.comb`). Average the per-task values over tasks and analyse those values with F3 or
  F10; do not apply the formula to a pooled pass rate.
- Known answers [exact arithmetic; unbiasedness checked by summing over the binomial
  distribution, error < 1e-15]:

  | c, n, k | pass@k | pass^k |
  |---|---|---|
  | 3, 10, 1 | 0.3 | 0.3 |
  | 3, 10, 2 | 0.533333333333 | 0.066666666667 |
  | 3, 10, 3 | 0.708333333333 | 0.008333333333 |
  | 3, 10, 5 | 0.916666666667 | 0 |
  | 7, 10, 3 | 0.991666666667 | 0.291666666667 |
  | 4, 5, 2 | 1 | 0.6 |
  | 0, 5, 2 | 0 | 0 |
  | 5, 5, 3 | 1 | 1 |

  T1 with k = 2: per-task pass@2 (1, 1, 0, 0.666666666667, 1, 0.666666666667), mean
  0.722222222222; per-task pass^2 (1, 0.333333333333, 0, 0, 1, 0), mean 0.388888888889.
  Expectations: p = 0.3, n = 10, k = 3 → E[pass@k] = 0.657 = 1 − 0.7³, E[pass^k] = 0.027 =
  0.3³, Var[pass^k] = 0.002401875 (equal to eq. 33 of Milletarì & Kundu 2026); the plug-in
  estimators have means 0.613740 and 0.046740, which shows their bias.

### 4.4 Functions: design calculator

#### F20 `binary_variances(p, icc) -> (var_between, var_within)`

`(icc·p(1−p), (1−icc)·p(1−p))`. `0 ≤ p ≤ 1`, `0 ≤ icc ≤ 1`.
Known answers [hand]: (0.5, 0.5) → (0.125, 0.125); (0.3, 0.2) → (0.042, 0.168).

#### F21 `var_delta(var_between_a, var_between_b, corr) -> float`

`ω² = τ²_A + τ²_B − 2·corr·τ_A·τ_B`, `−1 ≤ corr ≤ 1`.
Known answers [hand]: (1/12, 1/12, 0.5) → 0.083333333333; (0.05, 0.08, 0.7) →
0.041456225515; (0.04, 0.04, 1.0) → 0.

#### F22 `design_effect(k, icc) -> float`

`1 + (k − 1)·icc`. Known answers: (32, 0.017) → 1.527 (Killip 2004); (5, 0.5) → 3.0.

#### F23 `effective_sample_size(n_tasks, k, icc) -> float`

`n_tasks·k / design_effect(k, icc)`. Known answer: (4, 32, 0.017) → 83.824492468893 (Killip
2004 prints 84).

#### F24 `se_mean(n_tasks, k, var_between, var_within) -> float`

`sqrt((τ² + σ²/k)/n_tasks)`, formula (1). Known answers [hand]: (100, 1, 1/12, 1/6) → 0.05;
(100, 2, 1/12, 1/6) → 0.040824829046; (50, 4, 0.05, 0.2) → 0.044721359550. The variance
ratio K = 2, 4, 6 to K = 1 is 2/3, 1/2, 4/9, as in Miller 2024 §3.1.

#### F25 `se_diff_paired(n_tasks, k_a, k_b, omega2, var_within_a, var_within_b) -> float`

`sqrt((ω² + σ²_A/k_a + σ²_B/k_b)/n_tasks)`, formula (2). Known answers [hand]:
(198, 1, 1, 1/9, 1/6, 1/6) → 0.047377936968; (198, 10, 10, 1/9, 1/6, 1/6) → 0.027009579711;
(100, 3, 3, 0.02, 0.15, 0.15) → 0.034641016151; (40, 5, 6, 0.02, 0.15, 0.15) →
0.043301270189.

#### F26 `se_diff_unpaired(n_a, n_b, k_a, k_b, var_between_a, var_between_b, var_within_a, var_within_b) -> float`

Formula (3). Known answers [hand]: (100, 100, 1, 1, 1/12, 1/12, 1/6, 1/6) → 0.070710678119;
(60, 40, 2, 3, 0.05, 0.08, 0.2, 0.15) → 0.075828754441.

F20 to F26: all arguments finite; variances ≥ 0; counts > 0 (reals allowed, for planning);
otherwise `ValueError`.

#### F27 `power_from_se(effect, se, alpha=0.05, df=None) -> float`

Two-sided power, formula (5) when `df is None`, formula (4) otherwise.

- Implement (4) with `scipy.special.nctdtr(df, λ, t)`: `upper = 1 − nctdtr(df, λ, t_c)`,
  `lower = nctdtr(df, λ, −t_c)`. **If `lower` is not finite, set it to 0** (see 4.5).
  Clamp the sum to [0, 1].
- Edge cases: se ≤ 0, alpha outside (0, 1), df ≤ 0 → `ValueError`; effect 0 → alpha.
- Known answers (= statsmodels `normal_power` and `TTestPower().power`, 12 digits):
  (0.10, 0.04) → 0.705418001114; with df = 49 → 0.688219349922; df = 19 → 0.659949876782;
  (0.05, 0.04, df = 99) → 0.235817296189; (0.112, 0.04) → 0.799556871436; (2.8, 1) →
  0.799556871436; (1.959963984540, 1) → 0.500044287719; (0, 1) → 0.05;
  (0.10, `sqrt(0.0012)`, df = 99) → 0.815588226135, where `sqrt(0.0012)` = 0.034641016151
  is `se_diff_paired(100, 3, 3, 0.02, 0.15, 0.15)` (pass the unrounded value).

#### F28 `mde_from_se(se, alpha=0.05, power=0.8, df=None, method="exact") -> float`

Formula (6). `"multiplier"`: normal or t quantile sum times se. `"exact"`: the root in
`effect/se` of `power_from_se = power`, bracketed on `[0, 4·(multiplier + 1)]`, tolerance
1e-12.

- Known answers for se = 1 (exact = plugging back into F27 returns 0.800000000000;
  statsmodels `solve_power` agrees to 1e-5, its root-finding tolerance):

  | df | None | 9 | 19 | 49 | 99 | 199 |
  |---|---|---|---|---|---|---|
  | exact | 2.8015817870 | 3.1496328865 | 2.9535848698 | 2.8580054165 | 2.8291263278 | 2.8151925664 |
  | multiplier | 2.8015852181 | 3.1455610225 | 2.9539746047 | 2.8585936357 | 2.8294839835 | 2.8153877442 |

  The exact normal value is below the multiplier because (5) counts the opposite tail.
  (se `sqrt(0.0012)`, df 99) → exact 0.098003810816, multiplier 0.098016200374; normal
  multiplier 0.097049758790. Miller 2024's example (normal multiplier): se
  `se_diff_paired(198, 1, 1, 1/9, 1/6, 1/6)` → 0.132733327874; se
  `se_diff_paired(198, 10, 10, 1/9, 1/6, 1/6)` → 0.075669639267.

#### F29 `required_tasks(effect, k_a, k_b, omega2, var_within_a, var_within_b, alpha=0.05, power=0.8, use_t=True) -> {n_real, n}`

Formula (7): `n_real = (z_{1−α/2} + z_{power})²·V₁/effect²`, `n = ceil(n_real)`. With
`use_t`, start from `max(2, n)` and increase n until
`power_from_se(effect, sqrt(V₁/n), alpha, n−1) ≥ power`.

- Known answers: (0.03, 1, 1, 1/9, 0, 0) → n_real 968.997498067789, n 969 without t (Miller
  2024: "≈ 969"), 971 with t. (0.10, 3, 3, 0.02, 0.15, 0.15) → n_real 94.186556812189, 95
  without t, 97 with t. (0.03, 1, 1, 1/12, 0, 0) → 727 without t.

#### F30 `optimal_k_continuous(var_between, var_within, cost_task, cost_attempt) -> float`

Formula (8) for one variance pair: `sqrt((var_within/var_between)·(cost_task/cost_attempt))`.
For a paired design call it per condition with `var_between = ω²`.

- Edge cases: var_between = 0 → +inf; cost_task = 0 → 0.0 (meaning K = 1, see 3.5);
  cost_attempt ≤ 0 → `ValueError`.
- Known answers: (0.2, 0.8, 10, 1) → 6.324555320337 (= `sqrt((1−ρ)/ρ·c_k/c_m)` with ρ =
  0.2, List, Sadoff & Wagner 2010 eq. 10); (0.02, 0.15, 2.0, 0.5) → 5.477225575052;
  (0.05, 0.2, 1.0, 0.25) → 4.0.

#### F31 `type_s_m(effect, se, alpha=0.05) -> {power, type_s, exaggeration}`

Design analysis for a normally distributed estimate (Gelman & Carlin 2014). With
`λ = effect/se`, `z = z_{1−α/2}`, effect > 0:

```
p_hi  = 1 − Φ(z − λ);   p_lo = Φ(−z − λ);   power = p_hi + p_lo;   type_s = p_lo / power
E|X|·1{significant} = effect·(p_hi − p_lo) + se·( φ(z − λ) + φ(−z − λ) )
exaggeration = E|X|·1{significant} / (power · effect)
```

- The closed form for the exaggeration ratio replaces the simulation in the paper's
  `retrodesign` [derived; checked against 4,000,000 simulated draws per case].
- Edge cases: effect ≤ 0 or se ≤ 0 → `ValueError` (pass the absolute effect).
- Known answers [closed form; simulation; published values in brackets]: (2.8, 1) → power
  0.799556871436, type_s 1.210842623e-06, exaggeration 1.12521878 [0.80, 1.2e-6, 1.12].
  (2, 8.1) → 0.0570129406, 0.2396176545, 9.53662759 [0.06, 24%, 9.7; the paper's value
  comes from 10,000 draws]. (0.1, 3.28) → 0.0501064821, 0.464422843, 76.68916411
  [46%, 77]. (1, 1) → 0.1700750458, 0.009045271963, 2.49092844 [power 17%]. (0.65, 1) →
  0.0996315976, 0.04544329191, 3.72548418 [power 10%]. (0.03, `sqrt(0.0012)`) → power
  0.139347699510, type_s 0.016912667264, exaggeration 2.844410493509.

#### F32 `optimal_design(budget, omega2, var_within_a, var_within_b, cost_task, cost_attempt_a, cost_attempt_b, max_tasks=None, min_tasks=20, max_k=50, equal_k=False, alpha=0.05, power=0.8) -> {n_tasks, k_a, k_b, cost, se, mde_normal, mde_t}`

Integer search of 3.5. For each `(k_a, k_b)` in `1…max_k` (only `k_a = k_b` if `equal_k`):
`n = floor(budget/(cost_task + k_a·cost_attempt_a + k_b·cost_attempt_b))`, capped at
`max_tasks`; skip if `n < min_tasks`; variance from formula (2). Choose the smallest
variance; ties by lower cost, then smaller `k_a + k_b`, then smaller `k_a`. `mde_normal` is
F28 `"multiplier"` with `df=None`; `mde_t` is F28 `"exact"` with `df = n − 1`.

- Edge cases: no feasible design → `ValueError`; guard the floor against floating-point
  error (add 1e-9 before flooring).
- Known answers [identical results from an independent brute-force enumeration; continuous
  optimum from (8) and (9) for comparison]. All use budget 300 and ω² = 0.02:

  | Scenario | Inputs (σ²_A, σ²_B; c₀, c_A, c_B; pool) | n, k_a, k_b | cost | se | mde_normal | mde_t |
  |---|---|---|---|---|---|---|
  | S1 | 0.15, 0.15; 0, 0.5, 0.5; none | 300, 1, 1 | 300 | 0.0326598632 | 0.0914993901 | 0.0917944734 |
  | S2 | same; pool 100 | 100, 3, 3 | 300 | 0.0346410162 | 0.0970497588 | 0.0980038108 |
  | S3 | 0.15, 0.15; 2.0, 0.5, 0.5; none | 40, 5, 6 | 300 | 0.0433012702 | 0.1213121985 | 0.1244033864 |
  | S4 | 0.20, 0.05; 1.0, 0.2, 0.8; none | 75, 7, 2 | 300 | 0.0313201593 | 0.0877460954 | 0.0889054083 |
  | S5 | S2 with `equal_k=True` | 100, 3, 3 | 300 | 0.0346410162 | 0.0970497588 | 0.0980038108 |

  Continuous optima: S3 `K_A* = K_B* = 5.477226`, `N* = 40.1218`, minimum variance
  0.001863630077; S4 `K_A* = 7.071068`, `K_B* = 1.767767`, `N* = 78.3612`, minimum variance
  0.000977123617. In S3 the pair (6, 5) ties with (5, 6); the tie-break selects (5, 6).
  Budget 300, both attempt costs 1.0, no fixed cost, pool 100, `equal_k=True` → (75, 2, 2),
  se 0.0476095229 (the "fewer tasks, one more attempt" case of 3.5).

#### F33 `group_sequential_bounds(n_looks, alpha=0.05, kind="pocock", info=None) -> array`

Two-sided z boundaries `b_1…b_L` with overall type I error alpha for a statistic with
independent normal increments observed at information fractions `info` (default
`j/n_looks`). `"pocock"`: `b_j = c`. `"obrien-fleming"`: `b_j = c/sqrt(info_j)`. Find c by
root finding on the crossing probability
`1 − P(|Z_j| < b_j for all j)`, with `Corr(Z_i, Z_j) = sqrt(info_i/info_j)` for i < j.

- Compute the crossing probability by recursive numerical integration of the sub-density of
  the partial sum over the continuation region (reference implementation: 4,001-point
  trapezoid grid per look), or with `scipy.stats.multivariate_normal(...).cdf(b,
  lower_limit=−b)`. The two routes agree to 1e-6 in probability.
- Edge cases: n_looks = 1 → `[z_{1−alpha/2}]`; info not strictly increasing, not ending at 1
  or not in (0, 1] → `ValueError`.
- Known answers (accept ±1e-4): the table in 3.8. Also Pocock with info (0.5, 1.0) →
  2.17827; O'Brien-Fleming with info (0.3, 0.6, 1.0) → (3.63831, 2.57268, 1.99279); Pocock,
  three looks, alpha 0.01 → 2.87296.

#### F34 `repeated_looks_alpha(n_looks, alpha=0.05) -> float`

Actual two-sided type I error when a z-test at nominal alpha is applied at each of n
equally spaced looks: the crossing probability of F33 with all boundaries equal to
`z_{1−alpha/2}`.

- Known answers (accept ±1e-4; Monte Carlo with 400,000 paths gave 0.0832 and 0.1415 for 2
  and 5 looks): the table in 3.8; (5, 0.01) → 0.032740506.

### 4.5 Numerical pitfalls found while computing the known answers

1. **Noncentral t, opposite tail.** In scipy 1.18.1 `scipy.stats.nct.cdf(−t_c, df, nc)` and
   `scipy.special.nctdtr(df, nc, −t_c)` return NaN once the noncentrality exceeds about 8
   (first failures at nc = 7.9 for df = 2, 8.65 for df = 9, 8.85 for df = 19, 8.25 for df =
   499), where the true value is below 1e-17. statsmodels `TTestPower().power` returns NaN
   in the same region (for example df = 19, nc = 15.8). The upper-tail term is unaffected.
   F27 must treat a non-finite lower term as 0; a root finder over a wide bracket fails
   otherwise.
2. **statsmodels `MixedLM`** with `method="lbfgs"` raised `LinAlgError: Singular matrix` on
   T1; the default optimiser, `bfgs`, `cg`, `powell` and `nm` converged to the ANOVA values.
3. **statsmodels has no mid-p McNemar test and no interval for a paired difference of
   proportions.** F13 and F14 implement them.
4. **Cluster-robust regression defaults.** statsmodels multiplies the cluster-robust
   variance by `G/(G−1)·(n−1)/(n−k)`. With an intercept only this equals CR1. With task
   fixed effects in the model k grows with N and the factor inflates the SE (7% in the
   60-task example).
5. **Floating-point ties** in F12: sums of differences such as 0.2 + 0.4 are not exact.
   Use the tolerance given, or integer arithmetic when rewards are multiples of 1/K.
6. **Percentile bootstrap tests** on small discrete samples jump between support points.
   Assert only endpoints with a wide probability margin (F15).
7. **`numpy.var` and `numpy.std` default to the n denominator.** Wang 2025's array formulas
   assume that default and add explicit corrections; the definitions here use n−1.
8. **Jeffreys and Bayes intervals exclude the point estimate** at 0 or n successes. A
   property test "lo ≤ p̂ ≤ hi" must exempt them.
9. **Binomial coefficients**: use exact integers for F18 and F19. Chen 2021 note that the
   direct formula is numerically unstable in floating point for large n.
10. **Continuity-corrected McNemar** returns a non-zero statistic when b = c. It is kept only
    for parity with statsmodels.

### 4.6 Tests to write

- One unit test per known answer above. Tolerances: 1e-10 absolute for closed forms; 1e-8
  for F28 `"exact"`; 1e-4 for F33 and F34; the stated statistical tolerances for F12 (Monte
  Carlo path) and F15.
- Cross-check tests against statsmodels and scipy on random inputs (skip if statsmodels is
  not installed): F1, F3, F4, F10, F11, F12 (exact path), F13, F16, F17, F27.
- Property tests (hypothesis): F1 symmetry `interval(x, n) = 1 − interval(n − x, n)`
  reversed, nesting in confidence, bounds in [0, 1]; F16 and F17 `p ≤ adj ≤ 1`, order
  preserved, permutation equivariance, `BH ≤ Holm`; F12 invariance to a global sign flip and
  to added zeros; F10 antisymmetry in the two arguments; F24 to F26 scale as `1/sqrt(N)`;
  F27 increasing in effect and equal to alpha at 0; F28 round trip with F27; F32 cost within
  budget and no design in the search grid with a smaller variance.
- Slow simulation tests (marker `slow`): F5 coverage above 0.90 and F10 type I error below
  0.065 on a few cells of section 5.

### 4.7 Deliberately left out

Beta-binomial and other Bayesian intervals for clustered data (Bowyer 2025; HiBayES);
confidence sequences; the Tango and Newcombe intervals; wild cluster bootstrap and adjusted
degrees of freedom for few clusters; max-T resampling adjustment; an optimiser for
unbalanced designs. Each needs a source that was not opened, a dependency that is not
installed, or more validation than this note could give.

---

## 5. Simulation evidence

Synthetic data, fixed seeds, each study under 20 seconds on 20 worker processes. The
studies support the recommendations within the regimes listed; they are not proofs. Rates
are proportions of replications; with 4,000 replications the Monte Carlo standard error of a
rate near 0.95 or 0.05 is 0.0034 (0.0028 with 6,000).

### 5.1 Coverage of 95% intervals for one condition, binary rewards

Task pass probabilities `p_i ~ Beta` with mean θ and ICC ρ (`a + b = 1/ρ − 1`); K Bernoulli
attempts per task. θ ∈ {0.1, 0.3, 0.5, 0.9}, ρ ∈ {0.2, 0.5, 0.8}, N ∈ {20, 50, 100}, K ∈ {1,
3, 5}: 108 cells × 4,000 replications; bootstrap with 500 resamples. Entries are minimum /
mean coverage over the cells of the column.

| Interval | all 108 | K = 1 (36) | K > 1 (72) | N = 20 (36) | N = 100 (36) | θ = 0.1, 0.9 (54) | θ = 0.3, 0.5 (54) | mean width |
|---|---|---|---|---|---|---|---|---|
| Wald on pooled attempts | 0.609 / 0.826 | 0.868 / 0.919 | 0.609 / 0.780 | 0.609 / 0.825 | 0.641 / 0.834 | 0.609 / 0.812 | 0.641 / 0.840 | 0.154 |
| Wilson on pooled attempts | 0.631 / 0.848 | 0.932 / 0.952 | 0.631 / 0.796 | 0.631 / 0.840 | 0.641 / 0.845 | 0.652 / 0.852 | 0.631 / 0.844 | 0.155 |
| z on task means | 0.836 / 0.922 | 0.868 / 0.919 | 0.836 / 0.923 | 0.836 / 0.903 | 0.927 / 0.939 | 0.836 / 0.903 | 0.921 / 0.941 | 0.197 |
| t on task means (F3) | 0.855 / 0.928 | 0.868 / 0.920 | 0.855 / 0.932 | 0.855 / 0.915 | 0.928 / 0.942 | 0.855 / 0.909 | 0.936 / 0.947 | 0.204 |
| Wilson with n_eff (F5) | 0.909 / 0.948 | 0.932 / 0.954 | 0.909 / 0.945 | 0.909 / 0.945 | 0.932 / 0.947 | 0.909 / 0.945 | 0.936 / 0.951 | 0.198 |
| Cluster bootstrap, percentile (F15) | 0.854 / 0.933 | 0.866 / 0.939 | 0.854 / 0.930 | 0.854 / 0.909 | 0.931 / 0.946 | 0.854 / 0.921 | 0.924 / 0.945 | 0.192 |

- Pooled-attempt intervals fail as soon as K > 1; the coverage matches
  `2·Φ(1.96/sqrt(1 + (K−1)ρ)) − 1` (K = 5: predicted 0.74 at ρ = 0.5 and 0.66 at ρ = 0.8;
  observed 0.70 to 0.75 and 0.61 to 0.66).
- The t-interval on task means is adequate for pass rates of 0.3 to 0.5 and under-covers
  near 0.1 or 0.9 unless N is about 100.
- The Wilson interval with an effective sample size is the most reliable of the six; its
  worst cell (0.909) is N = 20, K = 3, θ = 0.1, ρ = 0.8.

### 5.2 Paired comparison: type I error and power

`logit p_ic = β_c + u_i + v_ic` with task difficulty `u_i ~ N(0, σ_u²)` shared by the
conditions and a task-by-condition term `v_ic ~ N(0, σ_v²)`. β_A ∈ {0, −1.5} (pass rates
near 0.50 and 0.29), (σ_u, σ_v) ∈ {(2, 0), (2, 1), (1, 1), (3, 2)}, N ∈ {20, 50, 100}, K ∈
{1, 3, 5}; β_B = β_A (null) or β_A + 0.5 (true differences 0.047 to 0.090). 144 cells ×
4,000 replications; sign-flip with 999 flips. Rejection rates at nominal 0.05 under the
null, minimum / mean / maximum:

| Test | all 72 null cells | K = 1 (24) | K > 1, σ_v = 0 (12) | K > 1, σ_v > 0 (36) |
|---|---|---|---|---|
| Paired t on task differences, df = N−1 (F10) | 0.041 / 0.049 / 0.056 | 0.041 / 0.048 / 0.054 | 0.046 / 0.050 / 0.055 | 0.045 / 0.050 / 0.056 |
| Same statistic, normal critical value | 0.043 / 0.058 / 0.076 | 0.043 / 0.058 / 0.076 | 0.048 / 0.057 / 0.067 | 0.048 / 0.057 / 0.069 |
| Sign-flip (F12) | 0.011 / 0.032 / 0.046 | 0.011 / 0.024 / 0.037 | 0.018 / 0.034 / 0.041 | 0.025 / 0.038 / 0.046 |
| Welch on task means, pairing ignored | 0.000 / 0.012 / 0.043 | 0.011 / 0.021 / 0.043 | 0.000 / 0.001 / 0.002 | 0.002 / 0.010 / 0.027 |
| Two-proportion z on pooled attempts | 0.011 / 0.047 / 0.122 | 0.011 / 0.021 / 0.043 | 0.011 / 0.013 / 0.017 | 0.033 / 0.076 / 0.122 |
| McNemar on attempt-level pairs | 0.039 / 0.088 / 0.221 | 0.039 / 0.048 / 0.054 | 0.041 / 0.049 / 0.057 | 0.077 / 0.127 / 0.221 |

- The attempt-level McNemar test is valid only at K = 1 or when the condition effect is the
  same for every task (σ_v = 0). Otherwise its error rate follows
  `2·Φ(−1.96/sqrt(1 + (K−1)ρ_D))`: predicted 0.211 for the worst cell (K = 5, ρ_D = 0.36),
  observed 0.21 to 0.22.
- Power, three representative cells (true difference; paired t / sign-flip / Welch / formula
  (4)): β = 0, (2, 0), N = 100, K = 5, Δ = 0.075: 0.856 / 0.837 / 0.176 / 0.852. β = 0,
  (2, 1), N = 50, K = 3, Δ = 0.070: 0.251 / 0.210 / 0.056 / 0.251. β = −1.5, (1, 1), N = 100,
  K = 5, Δ = 0.076: 0.606 / 0.581 / 0.457 / 0.604.
- Formula checks over all 144 cells: empirical SD of Δ̂ over formula (2): 0.971 to 1.026,
  mean 0.998. Over the 72 cells with an effect: empirical power of the paired t-test minus
  formula (4): −0.014 to +0.019, mean 0.000. Coverage of the paired t-interval for the true
  difference: 0.939 to 0.961, mean 0.950.

### 5.3 Paired tests at extreme pass rates

Same model with β_A ∈ {−3.5, −1.5, 0, 3.5} (pass rates near 0.10, 0.29, 0.50, 0.90),
(σ_u, σ_v) ∈ {(2, 0), (2, 1)}, the same N and K, β_B − β_A ∈ {0, 1}. 144 cells × 6,000
replications.

| Test, null cells | min / mean / max |
|---|---|
| Paired t, all 72 | 0.020 / 0.047 / 0.059 |
| Sign-flip, all 72 | 0.000 / 0.027 / 0.046 |
| K = 1 (24 cells): paired t | 0.020 / 0.045 / 0.059 |
| K = 1: asymptotic McNemar | 0.020 / 0.045 / 0.059 |
| K = 1: mid-p McNemar (F13) | 0.004 / 0.035 / 0.051 |
| K = 1: exact McNemar | 0.000 / 0.019 / 0.034 |

- At K = 1 the paired t-test and the asymptotic McNemar test had the same rejection rate to
  three decimals in all 24 null cells, as the identity in 2.5 predicts. The Monte Carlo
  sign-flip test tracked the exact McNemar test (largest difference 0.005 in the null cells,
  from the 999 random flips).
- With few discordant tasks every test is conservative. At N = 20, K = 1 and pass rates near
  0.1 or 0.9 there were on average 2 to 3 discordant tasks and 4% to 8% of data sets had no
  discordant task at all.
- Power example (N = 50, K = 1, pass rates 0.285 against 0.425): paired t 0.448, mid-p 0.444,
  exact McNemar 0.357, sign-flip 0.350. With K = 5 at the same N: paired t 0.978, sign-flip
  0.970.

### 5.4 Which units to resample in a bootstrap

N = 50 tasks, θ = 0.5, 1,500 replications, 300 resamples each. Mean bootstrap standard error
of the mean pass rate (root mean square over replications), with the value predicted by the
formula in brackets.

| ICC | K | true SD of θ̂ | tasks only | tasks, then attempts | attempts within fixed tasks | all attempts pooled |
|---|---|---|---|---|---|---|
| 0.0 | 10 | 0.0224 | 0.0222 [0.0224] | 0.0307 [0.0308] | 0.0212 [0.0212] | 0.0223 [0.0224] |
| 0.2 | 5 | 0.0406 | 0.0420 [0.0424] | 0.0491 [0.0494] | 0.0253 [0.0253] | 0.0316 [0.0316] |
| 0.5 | 5 | 0.0544 | 0.0543 [0.0548] | 0.0578 [0.0583] | 0.0199 [0.0200] | 0.0314 [0.0316] |
| 0.8 | 5 | 0.0675 | 0.0639 [0.0648] | 0.0652 [0.0660] | 0.0127 [0.0126] | 0.0313 [0.0316] |

Predictions: tasks only `sqrt((τ² + σ²/K)/N)`; two-stage
`sqrt((τ² + σ²/K + ((K−1)/K)·σ²/K)/N)`; attempts only `sqrt(((K−1)/K)·σ²/(K·N))`; pooled
`sqrt((τ² + σ²)/(N·K))`. Only task-level resampling tracks the true standard deviation. The
same pattern held in the other cells (θ = 0.2 and 0.5, K = 2, 5 and 10, 24 cells in all).

### 5.5 Fractional rewards

Task means as in 5.1 with ρ ∈ {0.2, 0.6}; attempt rewards `Beta(p_i·c, (1−p_i)·c)` with c ∈
{2, 10}; θ ∈ {0.1, 0.5, 0.9}, N ∈ {20, 50, 100}, K ∈ {1, 3}: 72 cells × 4,000 replications.
Minimum / mean coverage of 95% intervals:

| Interval | all 72 | N = 20 (24) |
|---|---|---|
| z on task means | 0.846 / 0.919 | 0.846 / 0.891 |
| t on task means (F3) | 0.859 / 0.926 | 0.859 / 0.904 |
| Wilson with n_eff (F5) | 0.879 / 0.935 | 0.879 / 0.914 |
| Cluster bootstrap, percentile | 0.854 / 0.920 | 0.854 / 0.892 |

At θ = 0.5 the t-interval covered 0.943 to 0.955 in every cell. Near 0.1 or 0.9 no simple
interval reaches 0.95 at N = 20 (0.86 to 0.91 for t); at N = 100 the t-interval covered
0.931 to 0.945. With fractional rewards and a mean near the boundary, plan for N ≥ 50 and
treat intervals from smaller samples as approximate.

### 5.6 Limits of these studies

- Beta-binomial and logit-normal task populations. Real task sets can be more bimodal (many
  tasks that always pass or always fail), which mainly reduces the attempt share of the
  variance.
- N from 20 to 100, K up to 5 (10 in 5.4), balanced designs, no task families, no missing
  attempts.
- No comparison with the Bayesian intervals of Bowyer 2025 or HiBayES, which were not
  implemented.
- A rate reported as 0.94 is compatible with a true value between about 0.933 and 0.947.

---

## 6. Reproducing the numbers

Everything is under `.scratch/stm/`, which is gitignored and will not survive a clean
checkout. Copy what is needed before cleaning.

| Path | Content |
|---|---|
| `calc/refstats.py` | Reference implementation of F1 to F34 (numpy and scipy only). Scratch quality: it defines the numbers, not the production API. |
| `calc/check_doc.py` | Recomputes 775 values quoted in sections 3 and 4 and compares each with the value as typed. Last run: 0 mismatches. |
| `calc/doc_numbers.py` | Lists numbers in sections 3 and 4 that do not appear in `check_doc.py`. Last run: 18 of 365, all roundings of checked values, tolerances, or figures copied from the logs. |
| `calc/ka_binomial.py`, `ka_tests.py`, `ka_design.py`, `ka_extra.py`, `ka_final.py`, `ka_budget.py` | Known answers with their cross-checks against statsmodels, scipy, published tables and enumeration. |
| `calc/ka_models.py`, `calc/nct_probe.py` | Regression and mixed-model routes; the noncentral-t probe behind pitfall 1 of 4.5. |
| `calc/sim_single.py`, `sim_paired.py`, `sim_paired_extreme.py`, `sim_boot.py` | The studies of section 5 (seeded; a rerun reproduced every summary figure exactly). |
| `calc/run_all.sh`, `calc/out/` | Runs everything (about 4 minutes on this machine) and stores the logs. |
| `scripts/` | Download and text-extraction helpers used to read the sources. |

```
source scripts/env.sh
bash .scratch/stm/calc/run_all.sh
python .scratch/stm/calc/check_doc.py      # run from .scratch/stm/calc
```

How the sources were read: arXiv papers through their HTML full text; PubMed Central
articles as HTML; text PDFs with the `pdftotext` binary that ships with Git for Windows;
two scanned PDFs (Benjamini & Hochberg 1995, Agresti & Coull 1998) by decoding their page
images to PNG and reading the pages; abstracts of paywalled papers through the Europe PMC
and Crossref metadata APIs. No package was installed.

