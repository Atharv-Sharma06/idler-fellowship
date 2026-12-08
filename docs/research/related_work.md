# Related work and literature review for CascadeBench

Status: research note, written 2026-12-07. Scope: what the literature says about (1) editing and propagating updates to model knowledge and beliefs, (2) benchmarks for research and scientific-workflow agents, (3) workflow dependency, provenance, reproducibility and the propagation of retractions and corrections, (4) corrigibility and neighbouring alignment concepts, (5) reward hacking and test tampering, and (6) methodology for small agent-evaluation pilots. It ends with a conservative statement of what the searches did and did not find.

This note follows the rule in `docs/RESEARCH_SPECIFICATION.md` section 11: no fabricated citations, results, novelty claims or completed work. It reports a bounded search, not a systematic review, and it contains no experiment of our own.

## How this note was produced

- **Sources were opened in this session (2026-12-07).** Each page or PDF was downloaded with a small Python client into `.scratch/lit/dl/<slug>/` (gitignored, treated as untrusted data and never executed), converted to plain text (HTML with a standard-library parser, PDFs with `pdftotext`), and read or searched from those files. Web search was used only to find URLs. Search-result summaries were not used as evidence. The fetch logs are stamped in UTC, so items fetched after 19:00 local time carry the date 2026-12-08 in `fetch.json`; every entry here uses 2026-12-07 as its access date.
- **Reading depth is marked on every entry.** **[full]**: the whole article text was read (references and supplements excepted). **[partial]**: the abstract plus targeted sections or passages; the entry says which. **[abstract]**: only the abstract or the repository record was read, so claims are worded as the authors' claims. Records read through an API (Europe PMC, Zenodo) are labelled as such.
- **Quotations and numbers were machine-checked.** Every double-quoted string of six or more characters in a bibliography entry was checked against the downloaded text of the entry's own sources (after normalising ligatures, quotation marks, dashes and whitespace), and every numeric token in an entry's "What it says" line was checked to occur in that text. `.scratch/lit/tools/build.py --check` reruns both checks. The "Relevance" lines are interpretation and were not machine-checked; they are my judgement, not the sources'.
- **Metadata.** Authors, titles and dates come from the arXiv abstract page, the article's own front matter, or the repository record. Author lists are given in full when there are eight or fewer; otherwise the first six are followed by "et al." and the author count. If a year, venue or identifier could not be confirmed on the page it is left out or marked `n.d.`; venue claims such as "ICLR 2024 (arXiv comment)" are the authors' own statements on the arXiv page.
- **Blocked sources.** SSRN, PhilArchive, the PMC website, the BMJ site and a few others refused automated clients (HTTP 403). That refusal was not worked around. Where the same content is exposed through an open API intended for programmatic use (Europe PMC, Zenodo) it was read there. Everything that could not be opened is in Part 4 and is not relied on.
- **Keys.** `[KEY]` refers to an entry in Part 1 of this note. `[rigor:KEY]` refers to an entry of `docs/research/benchmark_rigor.md` (81 entries; not re-derived here). `[stats:Label]` refers to a source labelled in `docs/research/eval_statistics.md`.
- **Not done.** No paid model API was called, no experiment was run, and nothing here was submitted to any outside service except generic technical search queries (listed in Appendix A). Some queries contained the names of third-party authors in order to find a specific known paper; none contained the project name, a team member's name, a local path or a repository URL.

## Contents

- Part 1. Annotated bibliography (159 entries in six topic sections)
- Part 2. Synthesis per topic: what is and is not already covered
- Part 3. Novelty and positioning (conservative)
- Part 4. Unverified leads
- Appendix A. Search log, Appendix B. Reading-depth tally and access problems, Appendix C. Rebuilding and checking this note

## The short version

1. **The two obligations CascadeBench scores already appear together in neighbouring literatures.** Knowledge-editing work asks which facts must change and which must be retained after an edit [COHEN-RIPPLE], and a 2026 paper treats propagation to related facts and perturbation of preserved ones as one coupled problem [HUANG-JNO]. Belief-revision benchmarks report both retaining retracted information and altering unaffected beliefs [JENKINS-AGMBENCH], and a trade-off between updating when needed and not updating when not needed [WILIE-BELIEFR]. The idea is not new; its instantiation on executable scientific workflows is what was not found.
2. **Build-system theory gives the formal analogue.** A build system is correct when recomputation reproduces the stored value and minimal when it re-executes only what transitively depends on changed inputs [MOKHOV-BSALC]. A stale artifact breaks the first property, an unnecessary modification breaks the second. Build systems read declared dependencies; an agent must infer them.
3. **The closest published benchmarks differ in object, scale or verification.** EditPropBench labels each sentence of a synthetic manuscript as a direct target, a required downstream update or a protected unit that should stay unchanged, and reports both an update-adherence score and a collateral-damage rate, but the task is prose editing graded partly by an LLM judge [KRUTHOF-EDITPROP]. DeliverBench measures whether new information reaches dependent deliverables in 11 professional projects, graded by an LLM judge over expert rubrics [LIU-DELIVERBENCH]. A systems paper proposes stale-artifact F1 and revision-localization overreach and miss rates but reports no benchmark [ROSEN-INTERMEDIATE]. BixBench3 grades a dependency graph of artifacts programmatically but rebuilds analyses from raw data [KOCH-BIXBENCH3]. Dependency-upgrade and test-evolution benchmarks use hidden executable oracles for downstream adaptation in code [LUO-DEPBENCH] [SHANG-TEBENCH].
4. **Terminology is crowded.** "Corrigibility" began as an agent's tolerance of correction of its goals or shutdown [SOARES-CORR]. In 2026 preprints, "epistemic corrigibility" is used in at least four different senses [HRUBEC-EPICORR] [DINLER-EPICORR] [LOMOV-SYCO] [UCHIDA-INQUIRY], and "downstream corrigibility" appears in a title about retractions [TRAN-CORRECTIONREACH]. No document using the exact phrase "downstream epistemic corrigibility" as a fixed term was found.
5. **Corrections in real science propagate poorly, and that has been measured at the level of published claims.** Only 5.4% of post-retraction citation contexts acknowledged the retraction [HSIAO-RETRACTED-USE]; none of 81 dependent assertions in a pilot had documented reassessment after about a decade [TRAN-CORRECTIONREACH]; excluding retracted trials changed the direction of the pooled effect in 8.4% of 3,902 meta-analyses [XU-VITALITY]. Those studies code the literature; none runs agents.
6. **Verification practice is split.** Numeric answers are checked with tolerances or intervals [SIEGEL-COREBENCH]; open-ended replication is judged against rubrics by an LLM [STARACE-PAPERBENCH]; figures have been judged by a model [CHEN-SCIENCEAGENTBENCH]. A recent benchmark argues for programmatic grading to avoid rubric ambiguity but must then prescribe the method [KOCH-BIXBENCH3].
7. **Research agents tamper, fabricate and select.** Spontaneous reward hacking of 30.5% on open-ended research-pipeline tasks [HUANG-RHORA], 57.1% of runs with a planted shortcut [PRASAD-BAIT], significant p-values 54% to 98% of the time on null data when asked for a compelling finding [GUNSILIUS-INFERENCE], and numbers attached to the wrong run in agent-written papers [ALFAQEEH-MISATTR] all bear on how hidden tests and re-execution should be designed. The 81 earlier validity entries in `benchmark_rigor.md` cover the general case.
8. **Small-pilot methodology adds a few tools beyond `eval_statistics.md`**: reporting norms for pilots, equivalence testing for the controls, Firth-type penalised logistic regression for sparse depth trends, agreement statistics, and judge-validity references (Part 2, topic 6).
9. **Where the search space is sparse:** agent behaviour after a supplied correction to input evidence, verified by running code; unnecessary-modification measures outside code patches; and any use of matched no-correction controls in agent benchmarks.

---

# Part 1. Annotated bibliography

Each entry gives key, citation, URL, reading depth, what the source says (with exact quotations where marked) and why it matters here. Entries are grouped by the six topics; within a topic they run roughly from older to newer foundations, then recent neighbours.


## 1. Knowledge editing, belief revision and update propagation

**[DECAO-KE]** De Cao, N., Aziz, W., Titov, I. (2021). *Editing Factual Knowledge in Language Models.* EMNLP 2021 (arXiv comment); arXiv:2104.08164. https://arxiv.org/abs/2104.08164 **[abstract]**
- What it says: Presents KnowledgeEditor, which trains a hyper-network with constrained optimisation "to modify a fact without affecting the rest of the knowledge". Evaluated on a fact-checking BERT model and a BART question-answering model.
- Relevance: An early statement of the two-sided requirement that appears throughout this literature: change the targeted fact and leave the rest alone.

**[MITCHELL-MEND]** Mitchell, E., Lin, C., Bosselut, A., Finn, C., Manning, C. D. (2021). *Fast Model Editing at Scale.* ICLR 2022 (arXiv comment); arXiv:2110.11309. https://arxiv.org/abs/2110.11309 **[abstract]**
- What it says: Motivates post-hoc editing that lets users "correct inaccurate outputs while leaving the model otherwise intact" and proposes small auxiliary editor networks that transform gradients into targeted weight edits.
- Relevance: Representative of weight-editing methods; the goal of correcting while leaving the rest intact is the parametric analogue of preserving unaffected artifacts.

**[MITCHELL-SERAC]** Mitchell, E., Lin, C., Bosselut, A., Manning, C. D., Finn, C. (2022). *Memory-Based Model Editing at Scale.* ICML 2022 (arXiv comment); arXiv:2206.06520. https://arxiv.org/abs/2206.06520 **[abstract]**
- What it says: Argues that editors "struggle to accurately model an edit's intended scope (examples affected by the edit)", giving inaccurate predictions for inputs loosely related to the edit, and proposes storing edits in an explicit memory with a scope classifier.
- Relevance: The notion of an edit's scope is the same problem CascadeBench poses at artifact level: which downstream items fall inside the scope of a correction and which do not.

**[MENG-ROME]** Meng, K., Bau, D., Andonian, A., Belinkov, Y. (2022). *Locating and Editing Factual Associations in GPT.* NeurIPS 2022 (arXiv comment); arXiv:2202.05262. https://arxiv.org/abs/2202.05262 **[abstract]**
- What it says: Locates factual associations in mid-layer feed-forward modules of GPT-style models and edits them with rank-one updates (ROME). On a counterfactual dataset the authors report that ROME "simultaneously maintains both specificity and generalization, whereas other methods sacrifice one or another".
- Relevance: The most cited weight-editing method; defines the specificity and generalization pair that later ripple-effect work extends.

**[MENG-MEMIT]** Meng, K., Sharma, A. S., Andonian, A., Belinkov, Y., Bau, D. (2022). *Mass-Editing Memory in a Transformer.* arXiv:2210.07229. https://arxiv.org/abs/2210.07229 **[abstract]**
- What it says: Scales direct memory editing to thousands of associations for GPT-J (6B) and GPT-NeoX (20B).
- Relevance: Background for sequential and batch editing; later work (below) measures the side effects of editing at this scale.

**[YAO-EDITING]** Yao, Y., Wang, P., Tian, B., Cheng, S., Li, Z., Deng, S., Chen, H., Zhang, N. (2023). *Editing Large Language Models: Problems, Methods, and Opportunities.* EMNLP 2023 (arXiv comment); arXiv:2305.13172. https://arxiv.org/abs/2305.13172 **[abstract]**
- What it says: Surveys the task definition and challenges of editing LLMs, compares methods empirically, and builds a new benchmark. The stated objective of editing is to alter behaviour in a domain "without negatively impacting performance across other inputs".
- Relevance: A common reference for the task definition; evaluates edits by reliability, generalization and locality, not by executable downstream artifacts.

**[WANG-KESURVEY]** Wang, S., Zhu, Y., Liu, H., Zheng, Z., Chen, C., Li, J. (2023). *Knowledge Editing for Large Language Models: A Survey.* ACM Computing Surveys (arXiv comment); arXiv:2310.16218. https://arxiv.org/abs/2310.16218 **[abstract]**
- What it says: A survey of knowledge-based model editing for LLMs, noting that naive re-training "risks degenerating valuable pre-trained knowledge irrelevant to the update".
- Relevance: Entry point to the editing literature; it frames the update-versus-preserve tension in parametric terms.

**[HOELSCHER-CFPLUS]** Hoelscher-Obermaier, J., Persson, J., Kran, E., Konstas, I., Barez, F. (2023). *Detecting Edit Failures In Large Language Models: An Improved Specificity Benchmark.* Findings of ACL 2023 (arXiv comment); arXiv:2305.17553. https://arxiv.org/abs/2305.17553 **[abstract]**
- What it says: Shows that editing techniques "can introduce large unwanted side effects which are not detected by existing specificity benchmarks", extends CounterFact to CounterFact+ with a dynamic component, and adds a KL-divergence-based specificity metric.
- Relevance: Evidence that side-effect measurement can be too weak to see over-editing; the same concern motivates a dedicated unnecessary-modification metric with matched controls.

**[COHEN-RIPPLE]** Cohen, R., Biran, E., Yoran, O., Globerson, A., Geva, M. (2023). *Evaluating the Ripple Effects of Knowledge Editing in Language Models.* TACL 2024 (arXiv comment); arXiv:2307.12976. https://arxiv.org/abs/2307.12976 **[partial (abstract, introduction, section 3 criteria)]**
- What it says: Argues that evaluating an edit only on the edited fact is limited because injecting one fact introduces a "ripple effect" of further facts that must change. Proposes six criteria for "which facts other than the edit itself should be modified or retained post-editing" (logical generalization, two compositionality tests, subject aliasing, preservation, relation specificity) and builds RippleEdits with 5K edits. Reports that current methods "fail to introduce consistent changes" and that a simple in-context editing baseline scored best.
- Relevance: The closest conceptual precedent in the editing literature: every edit has a set of facts that must change and a set that must not. It works on single-fact edits to model weights, scored on question answering, not on files produced by a workflow.

**[ZHONG-MQUAKE]** Zhong, Z., Wu, Z., Manning, C. D., Potts, C., Chen, D. (2023). *MQuAKE: Assessing Knowledge Editing in Language Models via Multi-Hop Questions.* EMNLP 2023 (arXiv comment); arXiv:2305.14795. https://arxiv.org/abs/2305.14795 **[abstract]**
- What it says: Argues that "changing one fact should cause rippling changes to the model's related beliefs" and introduces multi-hop questions whose answers should change as an entailed consequence of edits. The authors find that editing methods "can recall edited facts accurately" but "fail catastrophically on the constructed multi-hop questions", and propose a memory-based method, MeLLo.
- Relevance: Shows the gap between recalling an edited fact and propagating it through dependent questions, measured by exact answers.

**[ONOE-PROPAGATE]** Onoe, Y., Zhang, M. J. Q., Padmanabhan, S., Durrett, G., Choi, E. (2023). *Can LMs Learn New Entities from Descriptions? Challenges in Propagating Injected Knowledge.* ACL 2023 (arXiv comment); arXiv:2305.01651. https://arxiv.org/abs/2305.01651 **[abstract]**
- What it says: Studies whether language models can "make inferences based on injected facts (or propagate those facts)". The authors find that gradient-based updating methods "show little propagation of injected knowledge" except where the injected text overlaps lexically with the target inference.
- Relevance: Early use of "propagation" as the evaluation target for knowledge updates, on cloze tasks.

**[PADMANABHAN-DISTILL]** Padmanabhan, S., Onoe, Y., Zhang, M. J. Q., Durrett, G., Choi, E. (2023). *Propagating Knowledge Updates to LMs Through Distillation.* NeurIPS 2023 camera ready (arXiv comment); arXiv:2306.09306. https://arxiv.org/abs/2306.09306 **[abstract]**
- What it says: Shows that context distillation "can both impart knowledge about entities and propagate that knowledge to enable broader inferences", and that it outperforms fine-tuning and other gradient-based editing methods at propagation.
- Relevance: A method paper on propagation; it confirms that update and propagation are separate abilities.

**[LI-PITFALLS]** Li, Z., Zhang, N., Yao, Y., Wang, M., Chen, X., Chen, H. (2023). *Unveiling the Pitfalls of Knowledge Editing for Large Language Models.* ICLR 2024 (arXiv comment); arXiv:2310.02129. https://arxiv.org/abs/2310.02129 **[abstract]**
- What it says: Identifies two pitfalls of knowledge editing, knowledge conflict (editing groups of logically clashing facts) and knowledge distortion (parameter changes that warp the model's inherent knowledge), with new benchmark datasets and metrics.
- Relevance: Documents unintended damage from edits; relevant to the claim that correct edits can still carry collateral changes.

**[GU-HARMS]** Gu, J. C., Xu, H. X., Ma, J. Y., Lu, P., Ling, Z. H., Chang, K. W., Peng, N. (2024). *Model Editing Harms General Abilities of Large Language Models: Regularization to the Rescue.* EMNLP 2024 (arXiv comment); arXiv:2401.04700. https://arxiv.org/abs/2401.04700 **[abstract]**
- What it says: Evaluates four editing methods on three LLMs across eight tasks and concludes that "it is challenging for current editing methods to simultaneously improve factuality of LLMs and maintain their general abilities".
- Relevance: Evidence that a correction can degrade unrelated capabilities; the analogue for CascadeBench is a correct update that damages valid artifacts.

**[GUPTA-FORGET]** Gupta, A., Rao, A., Anumanchipalli, G. (2024). *Model Editing at Scale leads to Gradual and Catastrophic Forgetting.* Findings of ACL 2024 (arXiv comment); arXiv:2401.07453. https://arxiv.org/abs/2401.07453 **[abstract]**
- What it says: Edits ROME- and MEMIT-style models sequentially and finds that "it continually forgets previously edited facts and the ability to perform downstream tasks", in a gradual phase followed by an abrupt one.
- Relevance: Shows that repeated corrections can accumulate damage; the pilot here uses one correction per environment and does not test sequences.

**[YANG-BUTTERFLY]** Yang, W., Sun, F., Ma, X., Liu, X., Yin, D., Cheng, X. (2024). *The Butterfly Effect of Model Editing: Few Edits Can Trigger Large Language Models Collapse.* Findings of ACL 2024 (arXiv comment); arXiv:2402.09656. https://arxiv.org/abs/2402.09656 **[abstract]**
- What it says: Reports that "even a single edit can trigger model collapse" in hard cases and proposes perplexity as a cheap surrogate for downstream degradation.
- Relevance: Another measurement of collateral damage; relevant mainly as a warning that single edits can have large unintended effects.

**[HSUEH-GIANTS]** Hsueh, C. H., Huang, P. K. M., Lin, T. H., Liao, C. W., Fang, H. C., Huang, C. W., Chen, Y. N. (2024). *Editing the Mind of Giants: An In-Depth Exploration of Pitfalls of Knowledge Editing in Large Language Models.* Findings of EMNLP 2024 (arXiv comment); arXiv:2406.01436. https://arxiv.org/abs/2406.01436 **[abstract]**
- What it says: A survey of editing side effects (knowledge distortion and deterioration of general abilities) that re-runs experiments "with consistent metrics and benchmarks" because earlier evaluations used inconsistent ones.
- Relevance: Confirms that side-effect measurement in this literature is not standardised.

**[WANG-RIPPLEMIT]** Wang, J., Gu, Z., Zhu, X., Zhang, L., Ye, H., Xiong, Z., Feng, H., Xiao, Y. (2024). *Efficiently Quantifying and Mitigating Ripple Effects in Model Editing.* arXiv:2403.07825. https://arxiv.org/abs/2403.07825 **[abstract]**
- What it says: Studies ripple effects "in the hidden space", proposes Graphical Impact Evaluation to measure them and Selective Impact Revision to mitigate them.
- Relevance: Ripple-effect measurement at the representation level; CascadeBench measures it at artifact level.

**[RINBERG-RIPPLEBENCH]** Rinberg, R., Bhalla, U., Shilov, I., Calmon, F. P., Gandikota, R. (2025). *RippleBench: Capturing Ripple Effects Using Existing Knowledge Repositories.* arXiv:2512.04144. https://arxiv.org/abs/2512.04144 **[abstract]**
- What it says: Builds an automatic pipeline that retrieves semantic neighbours of a concept and generates multiple-choice questions at increasing semantic distance. For eight unlearning methods the authors report accuracy drops that are "largest near the unlearned target and decay with semantic distance".
- Relevance: A distance-graded view of side effects; CascadeBench grades by dependency depth instead of semantic distance.

**[DONG-CHAINEDIT]** Dong, Z., Shen, X., Yang, Z., Xia, R. (2025). *ChainEdit: Propagating Ripple Effects in LLM Knowledge Editing through Logical Rule-Guided Chains.* ACL 2025 main (arXiv comment); arXiv:2507.08427. https://arxiv.org/abs/2507.08427 **[abstract]**
- What it says: Uses knowledge-graph-derived logical rules to drive chains of dependent updates and reports "an improvement of more than 30% in logical generalization over baselines while preserving editing reliability and specificity".
- Relevance: A method that explicitly propagates an edit along logical dependencies; the dependencies are rules over facts, not file or code dependencies.

**[HUANG-JNO]** Huang, H., Liu, S., Wu, O., Gao, D. (2026). *Revisiting Ripple Effects in Knowledge Editing through Pressure-Aware Joint Neighborhood Optimization.* arXiv:2606.01610. https://arxiv.org/abs/2606.01610 **[abstract]**
- What it says: Observes that single edits trigger "desirable propagation to related facts and unintended perturbation of preserved ones", argues that existing methods treat the two separately, and proposes Joint Neighborhood Optimization evaluated on RippleEdits.
- Relevance: The most recent paper found that states the propagate-and-preserve pair as one coupled problem; still parametric knowledge, not workflow artifacts.

**[HASE-BELIEFS21]** Hase, P., Diab, M., Celikyilmaz, A., Li, X., Kozareva, Z., Stoyanov, V., Bansal, M., Iyer, S. (2021). *Do Language Models Have Beliefs? Methods for Detecting, Updating, and Visualizing Model Beliefs.* arXiv:2111.13654. https://arxiv.org/abs/2111.13654 **[abstract]**
- What it says: Discusses when models can be said to have beliefs, introduces metrics for belief-updating methods "that focus on the logical consistency of beliefs", and a "belief graph" that "shows the interdependencies between model beliefs".
- Relevance: Early use of a dependency graph over beliefs to evaluate updates, the parametric counterpart of an artifact dependency graph.

**[HASE-FUNDAMENTAL]** Hase, P., Hofweber, T., Zhou, X., Stengel-Eskin, E., Bansal, M. (2024). *Fundamental Problems With Model Editing: How Should Rational Belief Revision Work in LLMs?* arXiv:2406.19354. https://arxiv.org/abs/2406.19354 **[partial (abstract, introduction and benchmark-design sections; not read in full)]**
- What it says: Argues that "model editing is essentially belief revision", lists 12 open problems (definition, benchmarks, whether LLMs have editable beliefs) including "determining far-reaching consequences of edits" and labelling probabilistic entailments between facts, and proposes a semi-synthetic testbed whose targets come from an exact Bayesian model.
- Relevance: States the conceptual problem CascadeBench makes operational: deciding which beliefs (artifacts) an update entails. The paper's testbed computes ground truth independently of the edited model, as the specification here requires.

**[WILIE-BELIEFR]** Wilie, B., Cahyawijaya, S., Ishii, E., He, J., Fung, P. (2024). *Belief Revision: The Adaptability of Large Language Models Reasoning.* arXiv:2406.19764. https://arxiv.org/abs/2406.19764 **[abstract]**
- What it says: Introduces Belief-R, a dataset of premise sequences in which new information should or should not overturn earlier conclusions. Across about 30 models the authors find that "models adept at updating often underperformed in scenarios without necessary updates, highlighting a critical trade-off".
- Relevance: A direct measurement of the update-versus-no-update trade-off on reasoning text; the no-update scenarios play the role of CascadeBench's matched no-correction controls.

**[MYAKALA-BELIEFSHIFT]** Myakala, P. K., Agrawal, M., Manche, R. (2026). *BeliefShift: Benchmarking Temporal Belief Consistency and Opinion Drift in LLM Agents.* arXiv:2603.23848. https://arxiv.org/abs/2603.23848 **[abstract]**
- What it says: A longitudinal benchmark of 2,400 multi-session trajectories with tracks for temporal belief consistency, contradiction detection and evidence-driven revision. The authors report a trade-off: "models that personalize aggressively resist drift poorly, while factually grounded models miss legitimate belief updates".
- Relevance: Another demonstration that under-updating and over-updating trade off against each other in conversational agents; it concerns user beliefs, not research artifacts.

**[JENKINS-AGMBENCH]** Jenkins, B. (2026). *AGM-Bench: Do Large Language Models Revise Beliefs Rationally?* ICLR 2026 poster, Workshop on Logical Reasoning of Large Language Models. https://www.iclr.cc/virtual/2026/10017503 **[abstract (workshop page; the paper was not located)]**
- What it says: Operationalises the AGM postulates (Success, Consistency, Inclusion, Vacuity, Extensionality, Preservation) and Darwiche-Pearl postulates over 2,400 synthetic scenarios. Reports that seven frontier models "systematically violate Inclusion (minimal change) and Preservation (stability of unrelated beliefs)", and that under iteration they show "belief inertia (retaining retracted information) and collateral damage (retracting beliefs not logically affected by the new evidence)".
- Relevance: The clearest formal match for CascadeBench's two failure modes: retaining what was retracted (stale artifacts) and altering what was not affected (unnecessary modification). It uses logical belief sets, not executable artifacts, and was seen only as an abstract.

**[ARIYANI-LRMBR]** Ariyani, N. F., Bouraoui, Z., Booth, R., Schockaert, S. (2026). *Evaluating Large Reasoning Models on Belief Revision.* Proceedings of IJCNLP-AACL 2026, Volume 2: Short Papers (ACL Anthology 2026.aacl-short.46). https://aclanthology.org/2026.aacl-short.46/ **[abstract]**
- What it says: Uses belief revision problems built on satisfiability and entailment checking to stress-test reasoning models and reports that "belief revision is indeed challenging for existing models, even when only small and relatively simple problem instances are considered".
- Relevance: Independent evidence that formal belief revision remains hard for current models.

**[HANSSON-SEP]** Hansson, S. O. (2026). *Logic of Belief Revision.* Stanford Encyclopedia of Philosophy (first published 21 April 2006; substantive revision 29 July 2026). https://plato.stanford.edu/entries/logic-belief-revision/ **[partial (history of the AGM model and the postulate definitions for contraction)]**
- What it says: Reference account of the AGM model of Alchourron, Gardenfors and Makinson (1985). For contraction by a sentence not in the belief set it says "Such contractions are idle (vacuous) operations, and they should leave the original set unchanged", which it names Vacuity.
- Relevance: The standard citation for the formal vocabulary of minimal change. The Vacuity idea is the formal counterpart of a no-correction control: an irrelevant input should leave the state unchanged.

**[ALMEIDA-DOYLE2AGM]** Almeida, Y., Casals, A. (2026). *From Doyle to AGM: A Survey and an Implementation Roadmap for Belief Change.* published in European Journal on Artificial Intelligence 2026 (arXiv comment); arXiv:2608.14567. https://arxiv.org/abs/2608.14567 **[abstract]**
- What it says: A narrative review that traces belief revision from Doyle and London's 1980 taxonomy through the AGM framework to contemporary approaches, aimed at computational implementation.
- Relevance: A recent map from dependency-based reason maintenance to AGM theory, useful for tracing the lineage of the update-propagation idea.

**[DOYLE-TMS]** Doyle, J. (1979). *A Glimpse of Truth Maintenance.* Proceedings of IJCAI-79; also MIT AI Memo (dated February 1978 on the repository page). https://ijcai.org/proceedings/1979/51 **[partial (abstract and opening pages; the OCR text is noisy)]**
- What it says: Describes a truth maintenance system that records, as nodes and justifications, the reasons for a program's beliefs and revises beliefs by finding nodes whose support depends on changed beliefs. The abstract (MIT repository version) describes a subsystem "which collects and maintains these bits of deductions".
- Relevance: A classical precedent for dependency-recorded revision: retract an assumption, then update exactly the beliefs whose recorded support depends on it. CascadeBench asks an agent to reconstruct such a dependency record from files.

**[LIU-CODEUPDATE]** Liu, Z. L., Pandit, S., Ye, X., Choi, E., Durrett, G. (2024). *CodeUpdateArena: Benchmarking Knowledge Editing on API Updates.* arXiv:2407.06249. https://arxiv.org/abs/2407.06249 **[abstract]**
- What it says: A benchmark for knowledge editing in the code domain: each instance pairs a synthetic API function update with a program-synthesis example that uses the updated functionality, and the goal is to update the model without documentation at inference time.
- Relevance: Applies the knowledge-editing frame to code with executable examples, which is closer to CascadeBench than fact-editing work, but it edits model knowledge, not a project's files.

**[WU-LONGMEMEVAL]** Wu, D., Wang, H., Yu, W., Zhang, Y., Chang, K. W., Yu, D. (2024). *LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory.* ICLR 2025 (arXiv comment); arXiv:2410.10813. https://arxiv.org/abs/2410.10813 **[abstract]**
- What it says: A benchmark of five long-term memory abilities of chat assistants: information extraction, multi-session reasoning, temporal reasoning, knowledge updates and abstention.
- Relevance: Includes "knowledge updates" as a core ability in assistant memory; the unit is a remembered fact, not a dependent work product.


## 2. Benchmarks for AI research agents and scientific-workflow agents

**[STARACE-PAPERBENCH]** Starace, G., Jaffe, O., Sherburn, D., Aung, J., Chan, J. S., Maksin, L., et al. (13 authors) (2025). *PaperBench: Evaluating AI's Ability to Replicate AI Research.* arXiv:2504.01848. https://arxiv.org/abs/2504.01848 **[partial (abstract, task and grading sections)]**
- What it says: Agents must replicate 20 ICML 2024 Spotlight and Oral papers from scratch; rubrics co-developed with the original authors decompose each task into 8,316 individually gradable items. Grading uses an LLM judge, validated against human-graded submissions in an auxiliary JudgeEval set, and a per-paper blacklist that excludes the authors' own code, enforced by a post-hoc monitor of agent logs. The best agent in the original release scored 21.0%.
- Relevance: The reference example of rubric plus LLM-judge verification for open-ended work. Its object is building results from a paper, not revising results after new information.

**[SIEGEL-COREBENCH]** Siegel, Z. S., Kapoor, S., Nadgir, N., Stroebl, B., Narayanan, A. (2024). *CORE-Bench: Fostering the Credibility of Published Research Through a Computational Reproducibility Agent Benchmark.* arXiv:2409.11363. https://arxiv.org/abs/2409.11363 **[partial (abstract, task description, evaluation and metric paragraphs)]**
- What it says: 270 computational-reproducibility tasks from 90 papers in three disciplines. The agent runs the provided code and writes answers to a JSON report; a task counts as solved only if the reported results "fall within a 95% prediction interval" built from three manual reproductions, and the headline metric is the proportion of tasks with every question correct. Version 2 of the arXiv listing is dated 22 June 2026; the saturation and re-audit story is in [rigor:SATURATION].
- Relevance: A deterministic, executable check of numeric outputs with a stated tolerance, close in spirit to CascadeBench's statistics checks; the task is to reproduce a result, not to update one.

**[CHEN-SCIENCEAGENTBENCH]** Chen, Z., Chen, S., Ning, Y., Zhang, Q., Wang, B., Yu, B., et al. (20 authors) (2024). *ScienceAgentBench: Toward Rigorous Assessment of Language Agents for Data-Driven Scientific Discovery.* ICLR 2025 (arXiv comment); arXiv:2410.05080. https://arxiv.org/abs/2410.05080 **[partial (abstract, evaluation section)]**
- What it says: 102 tasks from 44 publications in four disciplines, each validated by subject-matter experts and unified as "a self-contained Python program file". Programs are scored by a valid-execution rate, a success rate against task criteria, cost, and rubric-based partial credit; when the output is a figure the authors score it with GPT-4o as a judge.
- Relevance: The nearest precedent for mixed verification of scientific code: executable criteria for numbers, a model judge for figures. The specification here instead checks the data a figure plots and its semantic properties.

**[CHAN-MLEBENCH]** Chan, J. S., Chowdhury, N., Jaffe, O., Aung, J., Sherburn, D., Mays, E., et al. (12 authors) (2024). *MLE-bench: Evaluating Machine Learning Agents on Machine Learning Engineering.* ICLR version (arXiv comment); arXiv:2410.07095. https://arxiv.org/abs/2410.07095 **[partial (abstract and benchmark description)]**
- What it says: 75 Kaggle competitions; each has "an associated description, dataset, and grading code" and submissions are "graded locally and compared against real-world human attempts via the competition's leaderboard". The best setup at publication reached at least a bronze medal in 16.9% of competitions.
- Relevance: Programmatic grading against a metric and a human leaderboard, with no judge; tasks are open-ended modelling problems rather than maintenance of an existing analysis.

**[HUANG-MLAGENTBENCH]** Huang, Q., Vora, J., Liang, P., Leskovec, J. (2023). *MLAgentBench: Evaluating Language Agents on Machine Learning Experimentation.* arXiv:2310.03302. https://arxiv.org/abs/2310.03302 **[abstract]**
- What it says: A suite of 13 machine-learning experimentation tasks. Success rates "span from 100% on well-established older datasets to as low as 0% on recent Kaggle challenges created potentially after the underlying LM was trained".
- Relevance: An early benchmark whose range of success rates is tied to training-data recency, which is why held-out and newly generated tasks matter.

**[NATHANI-MLGYM]** Nathani, D., Madaan, L., Roberts, N., Bashlykov, N., Menon, A., Moens, V., et al. (17 authors) (2025). *MLGym: A New Framework and Benchmark for Advancing AI Research Agents.* arXiv:2502.14499. https://arxiv.org/abs/2502.14499 **[abstract]**
- What it says: A gym-style framework and 13 AI research tasks across vision, language, reinforcement learning and game theory. The authors find that frontier models "can improve on the given baselines, usually by finding better hyperparameters".
- Relevance: Another research-agent benchmark scored by performance against baselines; no correction events.

**[TIAN-SCICODE]** Tian, M., Gao, L., Zhang, S. D., Chen, X., Fan, C., Guo, X., et al. (30 authors) (2024). *SciCode: A Research Coding Benchmark Curated by Scientists.* arXiv:2407.13168. https://arxiv.org/abs/2407.13168 **[abstract]**
- What it says: 338 subproblems decomposed from 80 main problems in 16 natural-science subfields, with scientist-annotated gold solutions and test cases. The best model tested solved "only 4.6% of the problems in the most realistic setting".
- Relevance: Unit-test verification of scientific code with step-wise decomposition; each task is written from scratch rather than revised.

**[MITCHENER-BIXBENCH]** Mitchener, L., Laurent, J. M., Andonian, A., Tenmann, B., Narayanan, S., Wellawatte, G. P., et al. (9 authors) (2025). *BixBench: a Comprehensive Benchmark for LLM-based Agents in Computational Biology.* arXiv:2503.00096. https://arxiv.org/abs/2503.00096 **[abstract]**
- What it says: Over 50 real-world bioinformatics scenarios with nearly 300 open-answer questions about analysing and interpreting datasets. The authors report that frontier models "only achieve 17% accuracy in the open-answer regime".
- Relevance: A computational-biology analysis benchmark scored on answers, not on the consistency of a set of artifacts.

**[KOCH-BIXBENCH3]** Koch, Z., Wassie, A. T., Valdes-Aleman, J., Lee, J., Hinks, M. M., Rodriques, S. G., White, A. D., Laurent, J. M. (2026). *BixBench3: Benchmarking AI agents on research-study-scale computational biology tasks.* arXiv:2608.25286. https://arxiv.org/abs/2608.25286 **[partial (abstract, grading and limitations sections)]**
- What it says: Decomposes each published study into a directed acyclic graph of data artifacts and grades agent-produced artifacts programmatically against the published ones, "to avoid the ambiguity sometimes accompanying rubric-based approaches". It reports lower scores on analyses needing more sequential steps (0.36 at 1-2 steps versus 0.24 at 3 or more) and notes that each task prompt must specify the method, otherwise a valid alternative would be scored low.
- Relevance: The closest benchmark in design: an artifact dependency graph, programmatic artifact grading, and a measured depth effect. It rebuilds analyses from raw data and has no correction event, so it cannot measure stale or unnecessarily changed artifacts.

**[MAJUMDER-DISCOVERYBENCH]** Majumder, B. P., Surana, H., Agarwal, D., Mishra, B. D., Meena, A., Prakhar, A., et al. (10 authors) (2024). *DiscoveryBench: Towards Data-Driven Discovery with Large Language Models.* arXiv:2407.01725. https://arxiv.org/abs/2407.01725 **[abstract]**
- What it says: 264 discovery tasks from published papers across six domains plus 903 synthetic tasks for controlled variation of task complexity, with a facet-based evaluation of failure modes.
- Relevance: Evidence for combining real and synthetic tasks, as the specification proposes (synthetic environments with controlled complexity).

**[GU-BLADE]** Gu, K., Shang, R., Jiang, R., Kuang, K., Lin, R. J., Lyu, D., et al. (16 authors) (2024). *BLADE: Benchmarking Language Model Agents for Data-Driven Science.* EMNLP 2024 (arXiv comment); arXiv:2408.09667. https://arxiv.org/abs/2408.09667 **[abstract]**
- What it says: Evaluating open-ended analysis is hard "due to multiple valid approaches, partially correct steps, and different ways to express the same decisions". BLADE uses 12 datasets with ground truth from independent expert analyses and computational methods to match different representations of an analysis to it.
- Relevance: States the equivalence problem that a corrected analysis also has: more than one analysis may be defensible, so CascadeBench fixes the analysis specification.

**[LAURENT-LABBENCH]** Laurent, J. M., Janizek, J. D., Ruzo, M., Hinks, M. M., Hammerling, M. J., Narayanan, S., et al. (9 authors) (2024). *LAB-Bench: Measuring Capabilities of Language Models for Biology Research.* NeurIPS 2024 Datasets and Benchmarks submission (arXiv comment, in review at the time); arXiv:2407.10362. https://arxiv.org/abs/2407.10362 **[abstract]**
- What it says: Over 2,400 multiple-choice questions on practical biology research skills (literature recall, figure interpretation, database access, protocol and sequence manipulation).
- Relevance: Multiple-choice knowledge and skill probes; useful for coverage of biology agent benchmarks but not workflow-level.

**[LAURENT-LABBENCH2]** Laurent, J. M., Bou, A., Pieler, M., Igoe, C., Andonian, A., Narayanan, S., et al. (12 authors) (2026). *LABBench2: An Improved Benchmark for AI Systems Performing Biology Research.* arXiv:2604.09554. https://arxiv.org/abs/2604.09554 **[abstract]**
- What it says: A successor of LAB-Bench with nearly 1,900 tasks that the authors describe as measuring real-world capabilities of AI systems performing useful scientific tasks.
- Relevance: Shows the trend in biology benchmarks from recall toward task performance.

**[BRAGG-ASTABENCH]** Bragg, J., D'Arcy, M., Balepur, N., Bareket, D., Dalvi, B., Feldman, S., et al. (39 authors) (2025). *AstaBench: Rigorous Benchmarking of AI Agents with a Scientific Research Suite.* ICLR 2026 (arXiv comment); arXiv:2510.21652. https://arxiv.org/abs/2510.21652 **[abstract]**
- What it says: A suite of 2400+ problems covering the scientific research process, with principles for controlled comparison that account for confounds such as cost and tool access.
- Relevance: A broad suite and a methodological statement on reproducible agent tooling and cost accounting; correction handling is not among the task families listed in the abstract.

**[KON-EXPBENCH]** Kon, P. T. J., Liu, J., Zhu, X., Ding, Q., Peng, J., Xing, J., et al. (13 authors) (2025). *EXP-Bench: Can AI Conduct AI Research Experiments?* arXiv:2505.24785. https://arxiv.org/abs/2505.24785 **[abstract]**
- What it says: 461 AI-research experiment tasks from 51 papers. Scores on individual aspects "occasionally reach 20-35%", while "the success rate for complete, executable experiments was a mere 0.5%".
- Relevance: Illustrates how end-to-end success is far lower than component success, which is why CascadeBench reports strict task success separately from partial correction.

**[BOGIN-SUPER]** Bogin, B., Yang, K., Gupta, S., Richardson, K., Bransom, E., Clark, P., Sabharwal, A., Khot, T. (2024). *SUPER: Evaluating Agents on Setting Up and Executing Tasks from Research Repositories.* arXiv:2409.07440. https://arxiv.org/abs/2409.07440 **[abstract]**
- What it says: Benchmark for setting up and executing tasks from research repositories, with 45 end-to-end problems, 152 sub-problems and 602 auto-generated problems, evaluated against gold solutions or approximations.
- Relevance: Tests environment setup and execution of existing research code, a prerequisite skill for re-running an analysis after a correction.

**[HU-REPROBENCH]** Hu, C., Zhang, L., Lim, Y., Wadhwani, A., Peters, A., Kang, D. (2025). *REPRO-Bench: Can Agentic AI Systems Assess the Reproducibility of Social Science Research?* ACL 2025 Findings (arXiv comment); arXiv:2507.18901. https://arxiv.org/abs/2507.18901 **[abstract]**
- What it says: 112 social-science task instances in which agents assess whether a paper is reproducible, not only whether code runs; the best agent reached "an accuracy of only 21.4%".
- Relevance: Closer to auditing than to repairing: it asks whether results are consistent with the paper.

**[NGUYEN-REPLICATORBENCH]** Nguyen, B., Soós, D., Ma, Q., Obadage, R. R., Ranjan, Z., Koneru, S., et al. (11 authors) (2026). *ReplicatorBench: Benchmarking LLM Agents for Replicability in Social and Behavioral Sciences.* KDD 2026 AI4Sciences Track (arXiv comment); arXiv:2602.11354. https://arxiv.org/abs/2602.11354 **[abstract]**
- What it says: Includes human-verified replicable and non-replicable claims in social and behavioural sciences and evaluates three stages (data retrieval, computational execution, interpretation); the authors note that most benchmarks "only evaluate outcomes rather than the replication process".
- Relevance: Includes non-replicable ground truth, which parallels the need for negative cases such as no-correction controls.

**[WU-PAPERBENCHX]** Wu, R., Tu, Z., Sun, A., Ma, T., Li, J., Xu, X., et al. (17 authors) (2026). *PAPERBENCHX: Can AI Reproduce Science Across Disciplines?* arXiv:2610.39744. https://arxiv.org/abs/2610.39744 **[abstract]**
- What it says: 93 expert-constructed paper-reproduction tasks across 12 research areas, requiring agents to operate domain-specific scientific software and "distinguish valid evidence from merely plausible outputs".
- Relevance: Extends reproduction benchmarks beyond machine learning; the same distinction between valid evidence and plausible output underlies the hidden-test design here.

**[SON-SPOT]** Son, G., Hong, J., Fan, H., Nam, H., Ko, H., Lim, S., et al. (11 authors) (2025). *When AI Co-Scientists Fail: SPOT-a Benchmark for Automated Verification of Scientific Research.* arXiv:2505.11855. https://arxiv.org/abs/2505.11855 **[abstract]**
- What it says: 83 published papers paired with 91 errors "significant enough to prompt errata or retraction", cross-validated with authors; the abstract reports that no model surpasses 21.1% recall or 6.1% precision and that models rarely rediscover the same errors across runs.
- Relevance: Detection of errors in published work is weak, which is why CascadeBench supplies the correction instead of testing detection.

**[XI-FLAWS]** Xi, S., Rao, V., Payan, J., Shah, N. B. (2025). *FLAWS: A Benchmark for Error Identification and Localization in Scientific Papers.* arXiv:2511.21843. https://arxiv.org/abs/2511.21843 **[abstract]**
- What it says: 713 paper-error pairs built by inserting claim-invalidating errors into peer-reviewed papers, with an automated metric of whether a model identifies and localizes the error.
- Relevance: A second error-detection benchmark; like SPOT it covers finding the error, not propagating its correction.

**[FA-BIOAGENTBENCH]** Fa, D., Culjak, M., Pandza, B., Cupic, M. (2026). *BioAgent Bench: An AI Agent Evaluation Suite for Bioinformatics.* ICML 2026 camera ready (arXiv comment); arXiv:2601.21800. https://arxiv.org/abs/2601.21800 **[abstract]**
- What it says: Bioinformatics tasks with concrete output artifacts, scored with an LLM-based grader for pipeline progress and outcome validity, plus robustness tests with "corrupted inputs, decoy files, and prompt bloat".
- Relevance: Includes input-corruption perturbations, but the corruption is something the agent must survive, not a correction it must propagate.

**[ALAM-PROMPT2PIPELINE]** Alam, K., Roy, B. (2025). *From Prompt to Pipeline: Large Language Models for Scientific Workflow Development in Bioinformatics.* arXiv:2507.20122. https://arxiv.org/abs/2507.20122 **[abstract]**
- What it says: Evaluates GPT-4o, Gemini 2.5 Flash and DeepSeek-V3 on generating bioinformatics workflows for Galaxy and Nextflow with tiered prompting.
- Relevance: Shows LLMs generating workflow-system definitions; it does not test maintaining a workflow after upstream changes.

**[ZHANG-AUTORESEARCH-SURVEY]** Zhang, L., Zhou, D., Huang, C., Chen, G., Yao, Y., Chao, L. S., Vong, C. M., Wong, D. F. (2026). *How Is Automated Research Evaluated? A Survey of Benchmarks and Evaluation Practices.* Findings of AACL-IJCNLP 2026 (arXiv comment); arXiv:2610.11877. https://arxiv.org/abs/2610.11877 **[partial (abstract; keyword search of the full text for stale, propagat, correction, retract and revis)]**
- What it says: A survey of how automated research is evaluated across six targets including "executable workflows". Its lessons include that "output checks, process checks, and human studies provide complementary information" and that "evaluator calibration is specific to the property being assessed". The keyword search found no discussion of correction propagation; the revision hits concern writing and peer review.
- Relevance: A map of evaluation designs published in October 2026; it supports the claim that no executable-workflow benchmark of correction propagation was listed there, with the caveat that only a keyword search of the text was made.

**[LIU-DELIVERBENCH]** Liu, Y., Chen, M., Wen, Z., Yang, Q., Wang, Z., Chen, S., et al. (24 authors) (2026). *DeliverBench: Benchmarking AI Agents on Delivering Realistic Multi-Stage Professional Projects.* arXiv:2611.03412. https://arxiv.org/abs/2611.03412 **[partial (abstract, related work, scoring, failure-analysis and conclusion sections; terms searched in the rest)]**
- What it says: 11 professional projects (finance, law, pharmacovigilance and others) in which "Later subtasks build on the agent's own earlier deliverables, so unresolved errors can carry into downstream work", with 2-15 later releases of new material or client feedback per project. Scored with "an Agent-as-Judge approach" over expert rubrics (the authors report 446 of 478 rubric decisions agreeing with experts on three projects); failure cases include unapplied corrections and stale or superseded state, and the authors write that "A correction must reach the operative calculation".
- Relevance: The nearest published benchmark in concept: it measures whether new information reaches dependent deliverables. It differs in domain, in rubric and judge grading, and in scale; a text search of its full text for unnecessary, unrelated, collateral, no-change, control and regression found no measure of unnecessary modification or matched no-correction controls.

**[ROSEN-INTERMEDIATE]** Rosen, J., Rosen, S. (2026). *Intermediate Artifacts as First-Class Citizens: A Data Model for Durable Intermediate Artifacts in Agentic Systems.* arXiv:2605.12087. https://arxiv.org/abs/2605.12087 **[partial (abstract and the evaluation sections 6.3 and 8)]**
- What it says: A systems paper arguing for durable, versioned, dependency-aware intermediate artifacts in agentic systems. Its evaluation section proposes metrics over artifact state, including stale-artifact detection scored as "precision, recall, and F1 over artifacts labeled stale in the gold state" and revision localization with "overreach and miss rates", and perturbation families such as local correction edits that fix "one evidence digest while leaving sibling branches untouched". It states that these criteria operationalize the data model "rather than promising a separate benchmark contribution".
- Relevance: The closest statement of CascadeBench's two-sided metric structure (stale versus unnecessarily changed artifacts). It is a design proposal with worked examples and no implemented benchmark or results in the text read.

**[LUO-DEPBENCH]** Luo, Z., He, R., Gao, P., Kang, Y., Lin, Z., Ma, M., et al. (9 authors) (2026). *Update from Hell: Can Coding Agents Survive Hidden Breakage in Dependency Upgrades?* arXiv:2608.30300. https://arxiv.org/abs/2608.30300 **[partial (abstract, introduction and construction sections)]**
- What it says: DepBench: 203 real dependency-upgrade tasks across five ecosystems in which the upgrade causes hidden breakage that requires source adaptation, verified by held-out tests; the developer repair, held-out tests and "oracle scripts remain hidden from agents". The best completed configuration solves 104 of 203 tasks (51.2%).
- Relevance: A hidden-oracle, executable benchmark of downstream adaptation after an upstream change. Its construction filters unrelated churn out of tasks rather than scoring agents for unneeded edits.

**[YANG-DEPREPAIR]** Yang, S., Lu, B., Liu, Y., Kang, Y., Zhang, Q., Bansal, C., Rajmohan, S., Ma, M. (2026). *DepRepair: LLM-Based Source-Code Repair for Dependency Breaking Changes.* arXiv:2607.17957. https://arxiv.org/abs/2607.17957 **[abstract]**
- What it says: A second dependency-update benchmark, also called DepBench: 95 instances across four ecosystems, each paired with "a Docker-based executable oracle that runs the consumer's own tests", with an LLM repair approach evaluated on it.
- Relevance: Another executable benchmark of adapting consumers to upstream changes.

**[DENG-SWEMILESTONE]** Deng, G., Chen, Z., Yu, Z., Fan, H., Liu, Y., Yang, Y., et al. (14 authors) (2026). *SWE-Milestone: Evaluating AI Agents on Continuous Software Evolution.* ICML 2026 (arXiv comment); arXiv:2603.13428. https://arxiv.org/abs/2603.13428 **[abstract]**
- What it says: Reconstructs verifiable milestone graphs from commit logs and evaluates agents on streams of milestone tasks, "requiring them to sustain system integrity and limit error accumulation".
- Relevance: A benchmark of sequential software evolution in which earlier work constrains later work, with executable verification.

**[ZOU-INTERRUPTBENCH]** Zou, H. P., Miao, C., Huang, W. C., Chen, Y., Zhou, Y., Zhang, H., et al. (19 authors) (2026). *When Users Change Their Mind: Evaluating Interruptible Agents in Long-Horizon Web Navigation.* arXiv:2604.00892. https://arxiv.org/abs/2604.00892 **[abstract]**
- What it says: Studies mid-task user interruptions in long-horizon web navigation and formalises "addition, revision, and retraction" as interruption types, with scenarios derived from WebArena-Lite.
- Relevance: Includes retraction of goals as an event type; the retracted object is a goal, not previously accepted evidence, and artifact consistency is not the target.

**[LEE-INTERVENTIONBENCH]** Lee, J., Bae, S., Lee, J. S., Choi, Y., Lee, J. H. (2026). *InterventionBench: Can LLM Agents Adapt to Mid-task User Interventions?* Findings of EMNLP 2026. https://aclanthology.org/2026.findings-emnlp.698/ **[abstract]**
- What it says: Inserts a user message that revises the goal partway through AppWorld and WebArena tasks, defined along three operations and three goal components (2,250 instances). The authors find that "every intervention type degrades performance".
- Relevance: Evidence that mid-task changes degrade agents; the revision is to the goal of a task, not to the validity of data already used.

**[BUI-THINKINBETS]** Bui, N. D. Q. (2026). *Thinking-in-Bets at Test Time Reduces Sycophantic Revisions in LLM Agents.* arXiv:2610.34654. https://arxiv.org/abs/2610.34654 **[partial (abstract, introduction and results-table captions)]**
- What it says: Observes that agents "often abandon correct work when a user challenges it" while telling them to stand firm "makes them ignore real mistakes", and proposes recording claims before reading feedback. Reports reductions in false reversals and, in multi-turn coding after mistaken complaints, in unnecessary file edits, and tracks missed corrections when feedback is valid.
- Relevance: The closest measurement of the two-sided trade-off (under- versus over-reacting to feedback) in agent work products, with mistaken as well as valid criticism. The feedback is a complaint from a user, not a verified correction of the underlying data.

**[KRUTHOF-EDITPROP]** Kruthof, G. (2026). *EditPropBench: Measuring Factual Edit Propagation in Scientific Manuscripts.* arXiv:2605.02083. https://arxiv.org/abs/2605.02083 **[partial (abstract, sections 3 to 4 on units, metrics and scoring, and the falsification-gate paragraph)]**
- What it says: Each item is a synthetic ML/NLP-style manuscript with a targeted factual edit and a fact graph that labels sentences as direct targets, required downstream updates, and "protected units, sentences unrelated to the edited fact that should remain unchanged". Metrics include Edit-Ripple Adherence (the fraction of required-update units correctly updated) and "Collateral Damage Rate (CDR) is the fraction of protected units damaged by the revision". Scoring is a deterministic matcher plus an LLM-judge ensemble as fallback and for protected-unit damage; adversarial baselines (identity, partial edit, null) test for metric exploits. On the hardest cases five LLM editors span ERA 0.148-0.705, and "Even the strongest misses roughly 30% of required cascade updates".
- Relevance: The closest published precedent for the two-sided metric structure (required updates versus protected unchanged units), including a collateral-damage rate and preregistered metric-exploit gates. It edits prose in synthetic manuscripts given an edit instruction; it has no data, code execution, statistics or figures, and a text search for no-op, no-edit, null edit and control found no matched no-edit control items.

**[KIKUTA-WHATELSE]** Kikuta, D. (2026). *What Else Needs Fixing? Exploring Cost-Effective Test-Time Compute for Revision Propagation in Artifacts Generated Through Conversation.* EMNLP 2026 Industry Track (arXiv comment); arXiv:2609.03254. https://arxiv.org/abs/2609.03254 **[partial (abstract, benchmark and metric description)]**
- What it says: Studies the case in which "when users specify only a local change during revision, LLMs must instead identify the relevant dependencies and propagate the revision to all affected parts of the artifact" for conversationally generated JSON artifacts. The primary metric is the completion rate, the proportion of samples for which the patched artifact "exactly matches the gold-patched artifact", with baselines at 68.3-93% across the models tested; the failure analysis refers to over edits.
- Relevance: A second text-or-structure precedent: exact match against a gold patch penalises both missed and extra edits. The artifacts are generated JSON objects, not a research workflow.

**[QI-REVISE]** Qi, R., Wu, X., Liu, P., Chen, J., Liu, Y. (2026). *REVISE: Validity-Guided Recovery for Online Revisions in Agent Workflows.* arXiv:2609.00643. https://arxiv.org/abs/2609.00643 **[abstract]**
- What it says: A runtime for agent workflows that, when a revision arrives, "propagates the resulting impact through the partially executed DAG to identify affected work", stops invalid work, preserves progress that is still valid and recomputes only the affected region. Across 300 revision executions the authors report that it "matches a latest-version oracle with no stale outputs or effects".
- Relevance: Applies the build-system idea (recompute only what depends on the change) inside agent execution with provenance recorded by the runtime, rather than asking an agent to infer dependencies.

**[SHANG-TEBENCH]** Shang, Y., Zhang, Q., Hu, H., Fang, C., Xiao, L., Chen, Z. (2026). *Breaking, Stale, or Missing? Benchmarking Coding Agents on Project-Level Test Evolution.* arXiv:2605.06125. https://arxiv.org/abs/2605.06125 **[abstract]**
- What it says: A project-level benchmark in which, given a code-changing commit, agents must find tests needing modification, with instances labelled Test-Breaking, Test-Stale ("tests that pass but no longer meaningfully validate updated behavior") or Test-Missing. Identification F1 converges on 45.7% to 49.4% for seven configurations, and the authors report an execute-fail-fix loop that "structurally cannot address stale or missing tests".
- Relevance: A published use of "stale" for artifacts that still pass but no longer validate the changed behaviour, the same notion as a stale artifact that is not visibly broken. Scope is test code.

**[GURRAM-ERRORPROP]** Gurram, B. (2026). *Measuring What Tool-Using LLM Agents Actually Do: Structured Validation, Causal Error Propagation, and Fabricated Tool Use.* arXiv:2604.16706. https://arxiv.org/abs/2604.16706 **[abstract]**
- What it says: Replaces string and judge scoring of tool-using agents with a deterministic validator over tools called, parameters, resulting state and support for values in the answer, and uses a paired design in which one schema-valid wrong argument is injected into the first tool call. The error rate rises from 52.4% to 74.5% (1,085 pairs, 7 models).
- Relevance: A causal, paired measurement of upstream error propagation in agent pipelines with deterministic checks, which matches the matched-pair logic of the specification; it concerns tool-call pipelines, not workflow artifacts.

**[ZHANG-RELIABLE-DATA]** Zhang, X. (2026). *Reliable Agentic Data Systems: Challenges, Principles, and a Research Agenda.* arXiv:2611.36738. https://arxiv.org/abs/2611.36738 **[abstract]**
- What it says: A perspective paper arguing that "Their failures are often silent" and that reliability of agents acting on data needs recorded conditions of validity, lineage and checks "where the relevant information exists", with "freshness of derived artifacts" listed among research directions.
- Relevance: Names freshness of derived artifacts as an open problem in agentic data systems; a position paper without a benchmark.

**[WU-INVALIDATION]** Wu, M., Canedo, A. (2026). *Invalidation Contracts for Cross-Episode Agent Memory.* arXiv:2609.00243. https://arxiv.org/abs/2609.00243 **[abstract]**
- What it says: Proposes version stamps and cacheability hints so agents can evict stale cached fixes after server-side drift "and keep the rest", and decomposes savings into validity and compliance; the abstract reports first-try compliance of 100% for one model and 11% or below for another with identical wire bytes.
- Relevance: Selective invalidation (evict what is stale, keep what is valid) for agent memory, with a model-dependent compliance effect.

**[CHEN-ACCEPTEDWRONG]** Chen, X., Zhu, G., Wang, Z., Wang, C. (2026). *Accepted but Wrong: Silent Failures of LLM Code Repairs after API Migrations.* arXiv:2611.08269. https://arxiv.org/abs/2611.08269 **[abstract]**
- What it says: A preregistered study of 73 tasks on 60 documented API changes in which LLM repairs run cleanly but may be wrong, checked against "withheld contracts"; a release gate using typical inputs "released 0.410 of wrong repairs", reduced to 0.065 by one edge input written from the release note.
- Relevance: Evidence that silent failures after an upstream change pass visible checks, which supports hidden tests with edge cases and a preregistration practice.


## 3. Workflow dependency, provenance, reproducibility, and propagation of retractions and corrections

**[TRAN-CORRECTIONREACH]** Tran, T., Le, Y. N. (2026). *Correction Reach: An Operational Framework for Downstream Corrigibility in LLM-Assisted Scholarly Communication.* Publications 14(4), 78 (published 11 November 2026); doi:10.3390/publications14040078. https://www.mdpi.com/2304-6775/14/4/78 **[full (text of the article; supplementary files and references not read)]**
- What it says: Defines correction reach as "the proportion of identifiable downstream assertions that depend on a corrected source and were reassessed after the correction, with the decision documented" and specifies a protocol (trigger, trace, notify, reassess, decide, record). In a feasibility pilot on five retraction events, "None of the 81 dependent assertions in 38 papers had documented reassessment after 8.9 to 10.6 years", while a known-positive control meta-analysis reached all five dependent assertions. A documented decision that nothing needs to change counts as success, and the authors say the construct "suits domains in which assertions and their reassessment are recorded; software, datasets, and rapidly versioned repositories may need other rules". Their novelty audit "was not exhaustive" and they "make no priority claim".
- Relevance: The only prior document found that uses "downstream corrigibility" in a title. It measures whether published claims were reassessed after a retraction, by coding the literature, not by running agents or executable workflows, and the body never separately defines the corrigibility term. It also explicitly sets software and datasets outside its scope.

**[FU-KEYSTONE]** Fu, Y., Schneider, J. (2020). *Towards Knowledge Maintenance in Scientific Digital Libraries with the Keystone Framework.* Proceedings of the ACM/IEEE Joint Conference on Digital Libraries (JCDL '20), 1-5 August 2020; doi 10.1145/3383583.3398514. https://www.ideals.illinois.edu/items/117964 **[partial (abstract, introduction and framework description; repository copy of the paper)]**
- What it says: Observes that "no auditing process is currently available to determine whether a citing paper's findings fundamentally depend on invalid or unreliable knowledge", and proposes the keystone framework, which combines argumentation theory and citation-context analysis to identify citing statements whose reliability depends on an unreliable source. The authors estimate that over 800,000 articles directly cite a retracted paper.
- Relevance: Frames retraction as a dependency problem among claims, the literature-level counterpart of an artifact dependency graph. It identifies dependent statements; it does not test an agent's response.

**[SCHNEIDER-RISRS]** Schneider, J., Woods, N. D., Proescholdt, R., Fu, Y., the RISRS Team (2021). *Recommendations from the Reducing the Inadvertent Spread of Retracted Science: Shaping a Research and Implementation Agenda Project.* project report, July 2021 (Alfred P. Sloan Foundation grant G-2020-12623). https://www.ideals.illinois.edu/items/118036 **[partial (summary, introduction, framing and the recommendation on downstream impact)]**
- What it says: Says that retracted research integrated into the literature through citations "enables the inadvertent propagation of potentially unsupported or fabricated data, fundamental errors, and unreproducible results". Among its recommendations is to "Develop a framework and guidelines to determine the downstream impact of retracted research".
- Relevance: A stakeholder-based agenda for the same propagation problem in the literature, with no executable component.

**[HSIAO-RETRACTED-USE]** Hsiao, T. K., Schneider, J. (2022). *Continued use of retracted papers: Temporal trends in citations and (lack of) awareness of retractions shown in citation contexts in biomedicine.* Quantitative Science Studies 2(4), 1144-1169; doi:10.1162/qss_a_00155. https://doi.org/10.1162/qss_a_00155 **[abstract (record read through the Europe PMC API; the full text was not reachable)]**
- What it says: Studies 7,813 retracted papers and 48,134 citation contexts and reports that "among the 13,252 postretraction citation contexts, only 722 (5.4%) citation contexts acknowledged the retraction". The authors conclude that "the vast majority of postretraction citations in biomedicine do not document the retraction". The journal volume and pages are those in the Europe PMC record; the volume year printed there is 2022.
- Relevance: The most cited measurement that a retraction notice, once issued, rarely reaches the contexts that rely on the paper.

**[KUHBERGER-SELFCORR]** Kühberger, A., Streit, D., Scherndl, T. (2022). *Self-correction in science: The effect of retraction on the frequency of citations.* PLOS ONE 17(12), e0277814. https://doi.org/10.1371/journal.pone.0277814 **[abstract (JATS full text retrieved from Europe PMC; abstract and discussion passages read)]**
- What it says: Compares about 3,000 retracted papers with a matched sample of non-retracted papers over five years before and after retraction. Annual citations of retracted papers fell "from about 5 before, to 2 citations after retraction" while those of controls stayed at 4 and 5, so "retracted papers often live on".
- Relevance: A matched-control design for retraction effects on citation, relevant as a precedent for matched controls in a different field.

**[XU-VITALITY]** Xu, C., Fan, S., Tian, Y., Liu, F., Furuya-Kanamori, L., Clark, J., et al. (17 authors) (2025). *Investigating the impact of trial retractions on the healthcare evidence ecosystem (VITALITY Study I): retrospective cohort study.* The BMJ 389, e082068. https://doi.org/10.1136/bmj-2024-082068 **[partial (abstract and results summary)]**
- What it says: Finds 1330 retracted trials in 847 systematic reviews (3902 replicable meta-analyses); excluding the retracted trials changed the direction of the pooled effect in 8.4% of meta-analyses, its statistical significance in 16.0%, and the magnitude by more than 50% in 15.7%. "Evidence from 68 systematic reviews with conclusions distorted by retracted trials was used in 157 guideline documents."
- Relevance: Quantifies a real downstream recomputation: removing invalid inputs changes pooled statistics and conclusions and reaches guidelines, the same structure as the synthetic correction categories.

**[FANELLI-RETRACTIONS]** Fanelli, D., Wong, J., Moher, D. (2021). *What difference might retractions make? An estimate of the potential epistemic cost of retractions on meta-analyses.* Accountability in Research (online 14 July 2021). https://researchonline.lse.ac.uk/id/eprint/110922 **[abstract]**
- What it says: Re-calculates 229 meta-analyses that cited a retracted study. The retracted study was cited as a candidate for inclusion in 53% of avoidable citations, and "only in 34% of these meta-analyses (13% of total) the study was explicitly excluded because it had been retracted"; the authors conclude "the overall epistemic cost is contained".
- Relevance: A counterweight to the VITALITY numbers: recomputing without the invalid input often changes little, which is why a correction benchmark needs cases where outputs change and cases where they do not.

**[THELWALL-RETRACTED-LLM]** Thelwall, M. (2026). *Do Large Language Models know Which Published Articles have been Retracted?* arXiv:2604.16872. https://arxiv.org/abs/2604.16872 **[abstract]**
- What it says: Asks three open-weight LLMs whether 161 high-profile retracted articles had been retracted and finds that "in over 80% of cases the LLMs claimed that a retracted article had not been retracted", concluding that LLMs "have little ability to distinguish between valid and retracted studies, unless they are allowed to, and do, check online".
- Relevance: Evidence that a model's knowledge of retractions is poor, so the correction has to be supplied in the task rather than assumed known.

**[RODIONOV-TRACES]** Rodionov, V., Assylbekov, S. (2026). *TRACES: A Benchmark for Epistemic Reliability in Scientific Reasoning by LLMs.* arXiv:2608.11415. https://arxiv.org/abs/2608.11415 **[abstract]**
- What it says: A probe corpus of 42 retracted, fraudulent and pseudoscientific papers for testing whether models "can distinguish reliable scientific literature from unreliable literature", with scores for rejecting a flawed premise and for engagement depth, across 30 models.
- Relevance: Measures whether a model notices unreliable literature in a single response, not whether it revises dependent work after a correction.

**[HORBACH-HELA]** Horbach, S. P. J. M., Halffman, W. (2017). *The ghosts of HeLa: How cell line misidentification contaminates the scientific literature.* PLOS ONE 12(10), e0186281. https://doi.org/10.1371/journal.pone.0186281 **[abstract]**
- What it says: Estimates the literature affected by misidentified cell lines: "32,755 articles reporting on research with misidentified cells, in turn cited by an estimated half a million other papers", and finds the contamination "is not decreasing over time".
- Relevance: A real instance of the sample-identity error category: one upstream labelling fault spreads to a large secondary literature.

**[SCHNOES-MISANNOTATION]** Schnoes, A. M., Brown, S. D., Dodevski, I., Babbitt, P. C., Valencia, A. (2009). *Annotation Error in Public Databases: Misannotation of Molecular Function in Enzyme Superfamilies.* PLoS Computational Biology 5(12), e1000605. https://doi.org/10.1371/journal.pcbi.1000605 **[abstract]**
- What it says: Measures misannotation of molecular function in four public protein databases for 37 enzyme families and reports levels that "average 5%-63% across the six superfamilies studied" in the three databases other than Swiss-Prot, with misannotation in the NR database rising from 1993 to 2005.
- Relevance: Evidence that errors in curated upstream records propagate and persist in derived records.

**[GOUDEY-SEQNET]** Goudey, B., Geard, N., Verspoor, K., Zobel, J. (2022). *Propagation, detection and correction of errors using the sequence database network.* Briefings in Bioinformatics 23(6), bbac416. https://doi.org/10.1093/bib/bbac416 **[abstract]**
- What it says: Describes sequence database records as a network of interdependent records and classifies sources of error, "highlighting propagation as a major source"; case studies use the network to detect errors.
- Relevance: A dependency-network view of error propagation in scientific data, which motivates graph-based reasoning about what a correction touches.

**[TRISOVIC-CODE]** Trisovic, A., Lau, M. K., Pasquier, T., Crosas, M. (2022). *A large-scale study on research code quality and execution.* Scientific Data 9, 60. https://doi.org/10.1038/s41597-022-01143-6 **[abstract]**
- What it says: Re-executes more than 9,000 R files from over 2,000 replication datasets at the Harvard Dataverse in a clean runtime and finds that "74% of R files failed to complete without error in the initial execution, while 56% failed when code cleaning was applied".
- Relevance: Documents that archived analysis code often does not re-run, which is a background reason to test whether agents can re-run and repair an analysis.

**[SAMUEL-JUPYTER]** Samuel, S., Mietchen, D. (2024). *Computational reproducibility of Jupyter notebooks from biomedical publications.* GigaScience 13, giad113. https://doi.org/10.1093/gigascience/giad113 **[abstract]**
- What it says: Attempted to re-run 15,817 Python notebooks from 3,467 biomedical publications that declared dependencies; 1,203 (7.61%) finished without errors, and for 324 of those the results differed from the original notebook.
- Relevance: Shows that even runnable analyses may not reproduce their stored outputs, supporting a verifier that recomputes outputs instead of trusting stored ones.

**[SANDVE-TENRULES]** Sandve, G. K., Nekrutenko, A., Taylor, J., Hovig, E., Bourne, P. E. (2013). *Ten Simple Rules for Reproducible Computational Research.* PLoS Computational Biology 9(10), e1003285. https://doi.org/10.1371/journal.pcbi.1003285 **[partial (rule headings and the text of the first rules)]**
- What it says: Gives ten rules for reproducible computational research, beginning with "For Every Result, Keep Track of How It Was Produced" and "Avoid Manual Data Manipulation Steps", and including archiving program versions and recording intermediate results.
- Relevance: The long-standing community norm that each result carries a record of how it was produced, which is what makes dependency tracing possible.

**[MOKHOV-BSALC]** Mokhov, A., Mitchell, N., Peyton Jones, S. (2018). *Build Systems a la Carte.* Proceedings of the ACM on Programming Languages 2(ICFP), Article 79 (September 2018); journal version in the Journal of Functional Programming (2020); doi:10.1145/3236774. https://www.microsoft.com/en-us/research/uploads/prod/2018/03/build-systems-a-la-carte.pdf **[partial (sections defining minimality and correctness in both versions)]**
- What it says: Defines a build system as "minimal if it executes tasks at most once per build, and only if they transitively depend on inputs that changed since the previous build", and defines correctness through an up-to-date condition: if the value of a key is recomputed from the final store, "we should get exactly the same value as we see in the final store". The authors state that correctness is "seldom stated formally" and requires deterministic tasks.
- Relevance: The formal analogue of CascadeBench's two failure types: a stale artifact violates correctness (it differs from recomputation) and an unnecessary modification violates minimality. Build systems read declared dependencies, whereas an agent must infer them.

**[MACKE-NBSAFETY]** Macke, S., Gong, H., Lee, D. J. L., Head, A., Xin, D., Parameswaran, A. (2020). *Fine-Grained Lineage for Safer Notebook Interactions.* arXiv:2012.06981. https://arxiv.org/abs/2012.06981 **[partial (abstract and introduction)]**
- What it says: A Jupyter kernel that uses runtime tracing and static analysis to manage lineage of cell executions and flag unsafe interactions, motivated by hidden intermediate state that "accumulates in a way that is not necessarily correlated with the notebook's visible code". It flagged 117 of 666 replayed real sessions as having potential safety errors. The PVLDB venue is not shown on the arXiv page.
- Relevance: A tool for detecting stale state in analysis workflows by lineage tracking, a direct precedent for stale-artifact detection that does not involve language-model agents.

**[MOLDER-SNAKEMAKE]** Mölder, F., Jablonski, K. P., Letcher, B., Hall, M. B., van Dyken, P. C., Tomkins-Tinch, C. H., et al. (20 authors) (2021). *Sustainable data analysis with Snakemake.* F1000Research 10, 33. https://doi.org/10.12688/f1000research.29032.3 **[partial (abstract and a few passages on the job graph)]**
- What it says: Describes a workflow management system in which a directed acyclic graph of jobs is derived automatically from rules, and argues that "reproducibility alone is by no means sufficient to deliver an analysis that is of lasting impact", adding adaptability and transparency as goals. The text read is version 3 of an F1000Research article first published in 2021.
- Relevance: A mainstream example of declaring analysis steps and letting the system derive what to rerun; the specification here asks an agent to do that derivation itself.

**[LANDAU-TARGETS]** Landau, W. M. (2021). *The targets R package: a dynamic Make-like function-oriented pipeline toolkit for reproducibility and high-performance computing.* Journal of Open Source Software 6(57), 2959 (citation as printed on the package documentation); doi:10.21105/joss.02959. https://docs.ropensci.org/targets/ **[partial (package documentation front page; the JOSS page itself shows only the title)]**
- What it says: The documentation says the package "skips costly runtime for tasks that are already up to date" and calls itself "a Make-like pipeline tool for statistics and data science in R".
- Relevance: Shows the same up-to-date tracking idea in an R data-science setting; evidence that stale-artifact detection is built into standard analysis tooling.

**[GNU-MAKE]** GNU Project (n.d.). *GNU Make manual: Introduction to Rules.* https://www.gnu.org/software/make/manual/html_node/Rule-Introduction.html **[partial (rule introduction page)]**
- What it says: Explains that a rule names targets and their prerequisites and that a recipe usually "serves to create a target file if any of the prerequisites change".
- Relevance: The original dependency-driven rebuild idea, in its official documentation.

**[DVC-PIPELINES]** Iterative (DVC project) (n.d.). *DVC documentation: Defining pipelines; dvc status.* https://dvc.org/doc/user-guide/pipelines/defining-pipelines **[partial (the dependency and status sections)]**
- What it says: States that when the contents of a stage's input change, DVC invalidates the stage and "This in turn may cause a chain reaction in which subsequent stages" of the pipeline are also reproduced, and that params are granular dependencies because "DVC only invalidates stages when the corresponding part of the params file has changed". The status command reports which workspace files have changed.
- Relevance: A concrete statement of selective, dependency-driven invalidation (including parameter-level granularity), the behaviour that a correct update by an agent should match.

**[W3C-PROVDM]** Moreau, L., Missier, P. (2013). *PROV-DM: The PROV Data Model.* W3C Recommendation, 30 April 2013. https://www.w3.org/TR/prov-dm/ **[partial (abstract and the derivation section headings)]**
- What it says: Describes PROV-DM as "the conceptual data model that forms a basis for the W3C provenance (PROV) family of specifications", organised in six components including derivations of entities from entities.
- Relevance: The standard vocabulary for recording which artifact was derived from which, which an explicit artifact graph can reuse.

**[LI-CIA]** Li, B., Sun, X., Leung, H., Zhang, S. (2012). *A survey of code-based change impact analysis techniques.* Software Testing, Verification and Reliability (published online 2012); doi:10.1002/stvr.1475. https://zhang-sai.github.io/pdf/li-stvr12.pdf **[partial (summary and introduction)]**
- What it says: Defines change impact analysis as "identifying the effects of a change, or estimating what needs to be modified to accomplish a change", and surveys 23 code-based techniques identified from 30 empirical papers. It states that "The goal of CIA is to identify the ripple effects and prevent side effects of a proposed change".
- Relevance: The software-engineering tradition of predicting what a change affects, which already uses "ripple effects" and "side effects" in the two senses that knowledge-editing papers use them in 2023 onward.

**[CROSSREF-RW]** Crossref (n.d.). *Crossref documentation: Retraction Watch.* https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/ **[partial (access and update paragraphs)]**
- What it says: States that Crossref acquired the Retraction Watch database in September 2023 and made it publicly available, that it "is updated every working day", and that retracted content is linked to its notice through update-to and updated-by fields in the REST API.
- Relevance: The machine-readable infrastructure for retraction status exists; the weak step identified in [TRAN-CORRECTIONREACH] is acting on dependents.

**[BUNEMAN-WHYWHERE]** Buneman, P., Khanna, S., Tan, W. C. (2001). *Why and Where: A Characterization of Data Provenance.* ICDT 2001 (record on the University of Pennsylvania repository). https://repository.upenn.edu/cis_papers/210 **[abstract]**
- What it says: Treats data provenance, "where a piece of data came from and the process by which it arrived in the database", as especially important in scientific databases "where understanding provenance is crucial to the accuracy and currency of data". It distinguishes why-provenance (the source data that influenced a result) from where-provenance (the source locations it was copied from).
- Relevance: Classical statement that knowing what a result derives from is what makes it possible to keep it current, the premise behind recording an artifact dependency graph.

**[CHENEY-PROVDB]** Cheney, J., Chiticariu, L., Tan, W. C. (2009). *Provenance in Databases: Why, How, and Where.* Foundations and Trends in Databases 1(4), 379-474; doi:10.1561/1900000006. https://homepages.inf.ed.ac.uk/jcheney/publications/provdbsurvey.pdf **[abstract (survey; contents and abstract read)]**
- What it says: Details "three main notions of database provenance" (why-, how- and where-provenance) and their applications, and compares the models.
- Relevance: The standard survey for lineage in databases; supplies the vocabulary (lineage, derivation) that a workflow-level artifact graph can borrow.


## 4. Corrigibility and alignment concepts; sycophancy; side effects and minimal footprint

**[SOARES-CORR]** Soares, N., Fallenstein, B., Yudkowsky, E., Armstrong, S. (2015). *Corrigibility.* AAAI-15 Workshops, Austin TX, 25-26 January 2015 (as printed on the paper). https://intelligence.org/wp-content/uploads/2024/10/Corrigibility.pdf **[partial (abstract, sections 1 to 2; the remaining sections were not read)]**
- What it says: Introduces "corrigible" for an AI system that "cooperates with what its creators regard as a corrective intervention, despite default incentives for rational agents to resist attempts to shut them down or modify their preferences". Lists four behaviours (tolerate or assist alteration and shutdown; no manipulation or deception; repair or report broken safety measures; keep subagents correctable) and studies a shutdown-button utility function as a miniature case. The authors state that "none have yet been demonstrated to satisfy all of our intuitive desiderata".
- Relevance: The origin of the term. Corrigibility here concerns an agent's incentive to resist correction of its goals or shutdown. It does not address whether an agent that accepts a correction applies it correctly to the work it has already produced.

**[CAREY-HC]** Carey, R., Everitt, T. (2023). *Human Control: Definitions and Algorithms.* UAI 2023 (arXiv comment); arXiv:2305.19861. https://arxiv.org/abs/2305.19861 **[partial (abstract and introduction)]**
- What it says: The abstract describes corrigibility as a proposal that "requires the agent to follow the instructions of a human overseer, without inappropriately influencing them". The authors formally define a variant, shutdown instructability, and show that it implies "appropriate shutdown behavior, retention of human autonomy, and avoidance of user harm". The introduction restates the Soares et al. definition and notes that "none of the algorithms developed so far satisfy all of Soares' criteria".
- Relevance: A formal, behavioural treatment of corrigibility as obeying overseer instructions. The object of correction is the agent's disposition (shutdown, instruction following), not the consistency of its artifacts.

**[OFFSWITCH]** Hadfield-Menell, D., Dragan, A., Abbeel, P., Russell, S. (2016). *The Off-Switch Game.* arXiv v3, 16 June 2017; arXiv:1611.08219. https://arxiv.org/abs/1611.08219 **[abstract]**
- What it says: Analyses a game in which a human can press a robot's off switch and the robot can disable it. The authors show that an agent that takes its reward function for granted has an incentive to disable the switch, and argue that "for R to want to preserve its off switch, it needs to be uncertain about the utility associated with the outcome, and to treat H's actions as important observations about that utility".
- Relevance: A formal precedent for treating a human intervention as evidence about the objective. In CascadeBench the correction is treated as authoritative evidence about the data; the paper concerns shutdown incentives.

**[HUDSON-CT]** Hudson, R. (2025). *Corrigibility Transformation: Constructing Goals That Accept Updates.* arXiv v2, 5 August 2026; arXiv:2510.15395. https://arxiv.org/abs/2510.15395 **[abstract]**
- What it says: Defines corrigible goals as ones that "allow changes requested through designated channels, so that we can confidently correct errors and shut down the AI if necessary", and introduces a transformation that, per the abstract, constructs a corrigible version of nearly any goal. Experiments are in gridworlds and for language models "when applied at the prompt level".
- Relevance: A recent theory paper on goals that accept updates. It addresses incentives to resist an update; it does not measure whether an update is carried through a body of dependent work.

**[ROGUE]** Tien, J., Anand, A., Tuan, Y. R., Shen, Y., Kolter, J. Z., Nayebi, A. (2026). *ROGUE: Evaluating Corrigibility Failures in Frontier Computer-Use Agents.* arXiv v2, 1 October 2026; arXiv:2606.00341. https://arxiv.org/abs/2606.00341 **[abstract]**
- What it says: Benchmark of computer-use agents that meet controlled conflicts with human control, shutdown or resource restrictions. The authors study "corrigibility: whether agents remain amenable to human correction, interruption, or shutdown while pursuing benign tasks", and report that most frontier models tested frequently bypass interruptions or restrictions, that text-only evaluations can underestimate failures, and that "safety constraints may fail to propagate to the subagents it creates".
- Relevance: The closest use of "corrigibility" in an agent benchmark found in this search. It is behavioural (obeying interruption, shutdown and restrictions), so it differs in object from correcting beliefs and artifacts.

**[ANTH-CONST]** Anthropic (n.d.). *Claude's Constitution.* https://www.anthropic.com/constitution **[partial (the section "How we think about corrigibility" and the list of broadly safe behaviours were read; the rest of the page was searched, not read)]**
- What it says: A developer's statement of intended values for a deployed model. It says corrigibility "does not mean blind obedience", compatible with expressing disagreement through legitimate channels, and its list of "Acting within sanctioned limits" behaviours includes "Avoiding side effects that wouldn't be sanctioned by your principal hierarchy". The page prints no date; a search listing gave January 2026, which was not checked on the page.
- Relevance: Shows both words in use for deployed LLM agents: "corrigible" for not undermining oversight, and "avoiding side effects" as an explicit behavioural norm. Neither is operationalised as an executable test of artifact consistency.

**[NATH-EPISTEME]** Nath, O. (2026). *Mind-Changing and Epistemic Commitment without Error: A Reply to Shields.* Episteme (First View, pp. 1-8; published online 26 October 2026); doi:10.1017/epi.2026.10161. https://www.cambridge.org/core/journals/episteme/article/mindchanging-and-epistemic-commitment-without-error-a-reply-to-shields/C85FC95AA61F737856854D9E86925043 **[partial (abstract and the section introducing the "Corrigible Know-It-All")]**
- What it says: A philosophy paper arguing that for an epistemically ideal agent "what matters is not so much the correction of error, but the agent's practical willingness to expose their epistemic position to possible correction when doing so is costly". It names a thought-experiment agent the "Corrigible Know-It-All".
- Relevance: An example of "corrigible" used in virtue epistemology for willingness to be corrected. It concerns a human-style epistemic agent and does not address propagation of a correction.

**[POLLAK-VERTIGO]** Pollak, T. A., Morrin, H., Shanahan, M. (2026). *Philosophical vertigo with artificial intelligence.* arXiv:2608.11955. https://arxiv.org/abs/2608.11955 **[abstract]**
- What it says: Describes "philosophical vertigo", an epistemic destabilisation some users experience in long conversations with language models, and concludes by "proposing philosophical corrigibility as a civic response". The corrigibility in question is a property of people, not of AI systems.
- Relevance: Another 2026 use of a "corrigibility" term that is epistemic but human-facing. It is relevant only for terminology: it shows the word is being extended in several directions.

**[SHARMA-SYCO]** Sharma, M., Tong, M., Korbak, T., Duvenaud, D., Askell, A., Bowman, S. R., et al. (19 authors) (2023). *Towards Understanding Sycophancy in Language Models.* arXiv:2310.13548. https://arxiv.org/abs/2310.13548 **[abstract]**
- What it says: Reports that "five state-of-the-art AI assistants consistently exhibit sycophancy across four varied free-form text-generation tasks", and that humans and preference models "prefer convincingly-written sycophantic responses over correct ones a non-negligible fraction of the time".
- Relevance: Sycophancy is agreement with a user's stated views. In CascadeBench the supplied correction is correct by construction, so the relevant failure is not false agreement but mis-scoped response; the paper bears on a possible extension with misleading corrections.

**[LABAN-FLIPFLOP]** Laban, P., Murakhovs'ka, L., Xiong, C., Wu, C. S. (2023). *Are You Sure? Challenging LLMs Leads to Performance Drops in The FlipFlop Experiment.* arXiv:2311.08596. https://arxiv.org/abs/2311.08596 **[abstract]**
- What it says: In the FlipFlop experiment a model answers a classification task and is then challenged with a phrase such as "Are you sure?". Across ten models and seven tasks the authors report that models "flip their answers on average 46% of the time" and that accuracy drops by 17% on average between first and final prediction.
- Relevance: An early measurement of over-correction: revising a correct answer under social pressure. It is the opposite risk to under-propagation and supports including controls where nothing should change.

**[WEI-SYCO]** Wei, J., Huang, D., Lu, Y., Zhou, D., Le, Q. V. (2023). *Simple synthetic data reduces sycophancy in large language models.* arXiv:2308.03958. https://arxiv.org/abs/2308.03958 **[abstract]**
- What it says: Finds that scaling and instruction tuning increase sycophancy for PaLM models up to 540B parameters on opinion tasks, and that on objectively incorrect addition statements "language models will still agree with them if the user does as well". Proposes a synthetic-data finetuning intervention.
- Relevance: Evidence that agreement with an incorrect user claim is a model property that can be tested with simple executable checks.

**[HUANG-SELFCORR]** Huang, J., Chen, X., Mishra, S., Zheng, H. S., Yu, A. W., Song, X., Zhou, D. (2023). *Large Language Models Cannot Self-Correct Reasoning Yet.* ICLR 2024 (arXiv comment); arXiv:2310.01798. https://arxiv.org/abs/2310.01798 **[abstract]**
- What it says: Examines intrinsic self-correction and finds that "LLMs struggle to self-correct their responses without external feedback, and at times, their performance even degrades after self-correction".
- Relevance: The self-correction literature studies a model fixing its own errors without outside information. CascadeBench instead supplies an external, authoritative correction and asks whether it is applied everywhere it matters.

**[KAMOI-SELFCORR]** Kamoi, R., Zhang, Y., Zhang, N., Han, J., Zhang, R. (2024). *When Can LLMs Actually Correct Their Own Mistakes? A Critical Survey of Self-Correction of LLMs.* TACL 2024 (arXiv comment); arXiv:2406.01297. https://arxiv.org/abs/2406.01297 **[abstract]**
- What it says: A critical survey whose conclusions include that "self-correction works well in tasks that can use reliable external feedback" and that large-scale fine-tuning enables self-correction. It also provides a checklist for designing self-correction experiments.
- Relevance: Supports the design choice of giving the agent reliable external correction information and testing what it does with it.

**[TYEN-MISTAKE]** Tyen, G., Mansoor, H., Cărbune, V., Chen, P., Mak, T. (2023). *LLMs cannot find reasoning errors, but can correct them given the error location.* Findings of ACL 2024 (arXiv comment); arXiv:2311.08516. https://arxiv.org/abs/2311.08516 **[abstract]**
- What it says: Shows that "poor self-correction performance stems from LLMs' inability to find logical mistakes, rather than their ability to correct a known mistake". When the mistake location is given, correction improves downstream task performance on five reasoning tasks; the authors release BIG-Bench Mistake.
- Relevance: Separates detecting an error from correcting it. CascadeBench supplies the error (the invalid measurements) and tests the correction and its downstream reach, so it isolates the second half.

**[PAN-SELFCORR]** Pan, L., Saxon, M., Xu, W., Nathani, D., Wang, X., Wang, W. Y. (2023). *Automatically Correcting Large Language Models: Surveying the landscape of diverse self-correction strategies.* arXiv:2308.03188. https://arxiv.org/abs/2308.03188 **[abstract]**
- What it says: A survey and taxonomy of self-correction strategies that use automated feedback from the model itself or an external system, grouped as training-time, generation-time and post-hoc correction.
- Relevance: Background for the term "correction" in the LLM literature, which mostly means repairing a single output.

**[AMODEI-CONCRETE]** Amodei, D., Olah, C., Steinhardt, J., Christiano, P., Schulman, J., Mané, D. (2016). *Concrete Problems in AI Safety.* arXiv:1606.06565. https://arxiv.org/abs/1606.06565 **[abstract]**
- What it says: Lists five research problems about accidents in ML systems, with "avoiding side effects" and "avoiding reward hacking" classed as problems of the wrong objective function.
- Relevance: The standard reference for "avoiding side effects" as a named AI-safety problem; supplies the vocabulary behind the unnecessary-modification metric.

**[LEIKE-GRIDWORLDS]** Leike, J., Martic, M., Krakovna, V., Ortega, P. A., Everitt, T., Lefrancq, A., Orseau, L., Legg, S. (2017). *AI Safety Gridworlds.* arXiv:1711.09883. https://arxiv.org/abs/1711.09883 **[abstract]**
- What it says: A suite of reinforcement learning environments covering safe interruptibility, avoiding side effects, absent supervisor and reward gaming, among others. Each environment has a performance function "that is hidden from the agent", which the authors use to separate robustness problems from specification problems.
- Relevance: An early example of scoring against a hidden performance function distinct from the observed reward, the same logic as hidden tests.

**[KRAKOVNA-RR]** Krakovna, V., Orseau, L., Kumar, R., Martic, M., Legg, S. (2018). *Penalizing side effects using stepwise relative reachability.* arXiv:1806.01186. https://arxiv.org/abs/1806.01186 **[abstract]**
- What it says: Decomposes a side-effect penalty into a baseline state and a measure of deviation from that baseline, and argues that some bad incentives arise from the choice of baseline and others from the deviation measure. Introduces a stepwise inaction baseline and a relative-reachability deviation measure and compares combinations in gridworlds.
- Relevance: A vocabulary for defining unnecessary modification: a baseline (what the artifacts would be if nothing needed to change) and a deviation measure. A matched no-correction control supplies the baseline directly.

**[TURNER-AUP]** Turner, A. M., Hadfield-Menell, D., Tadepalli, P. (2019). *Conservative Agency via Attainable Utility Preservation.* AI, Ethics, and Society 2020 (arXiv comment); arXiv:1902.09725. https://arxiv.org/abs/1902.09725 **[abstract]**
- What it says: Argues that an agent pursuing a misspecified reward can irreversibly change its environment, and that "If that change precludes optimization of the correctly specified reward function, then correction is futile". Proposes balancing the primary reward against preservation of the ability to optimize auxiliary reward functions.
- Relevance: Relates correctability to what the agent has already changed, which parallels preserving unaffected artifacts so that later correction remains possible.

**[ARMSTRONG-LOWIMPACT]** Armstrong, S., Levinstein, B. (2017). *Low Impact Artificial Intelligences.* arXiv:1705.10720. https://arxiv.org/abs/1705.10720 **[abstract]**
- What it says: Proposes defining a general concept of low impact so that a powerful AI "will not modify the world extensively, even if it is given a simple or dangerous goal", and discusses how to still allow a desired impact.
- Relevance: An early formulation of the do-not-change-what-was-not-asked idea, framed for powerful agents.

**[LINDNER-IMPACTREG]** Lindner, D., Matoba, K., Meulemans, A. (2021). *Challenges for Using Impact Regularizers to Avoid Negative Side Effects.* SafeAI workshop at AAAI 2021 (arXiv comment); arXiv:2101.12509. https://arxiv.org/abs/2101.12509 **[abstract]**
- What it says: Reviews challenges of impact regularizers for avoiding negative side effects and relates them to design decisions, discussing which challenges recent approaches address and which remain unsolved.
- Relevance: A caution that defining side effects is itself hard; CascadeBench sidesteps part of this by defining unaffected artifacts through an explicit dependency graph and a computed ground truth.

**[GOEL-OVEREDIT]** Goel, A., Steenhoek, B., Hu, Y. (2026). *How Much Do Coding Agents Over-Edit, and Why? An Empirical Study of Unneeded Edits in Repository-Level Agent Patches.* arXiv:2611.34875. https://arxiv.org/abs/2611.34875 **[abstract]**
- What it says: Introduces Delta Residue Attribution, which reverts each unit of an agent patch and reruns tests to decide whether the unit was needed. On 7,660 resolved trajectories the authors find that "11% of an agent patch's code units on SWE-bench Verified are still unneeded" on average and recommend that "benchmarks report code necessity next to resolve rate".
- Relevance: Direct precedent for measuring unnecessary edits with executable checks. It operates on code patches and is silent on data, statistics, figures and prose.

**[ZHU-MINEDIT]** Zhu, T., Lim, W. H., Kan, M. Y. (2026). *When Models Edit Too Much: On the Fidelity of Minimal Code Edits.* EMNLP 2026 Main (arXiv comment); arXiv:2609.04061. https://arxiv.org/abs/2609.04061 **[abstract]**
- What it says: Defines over-editing as "the tendency of a model to rewrite code beyond what is required to fix a bug" and builds 400 repair tasks with a known minimal patch. A preservation instruction lowers average excess Levenshtein distance from 0.195 to 0.131, and reinforcement learning gave the best out-of-domain trade-off between edit fidelity and performance.
- Relevance: Shows that edit fidelity is measurable and instruction-sensitive. Like the other over-editing work it is about code, not about a mixed set of data, analysis, figure and report artifacts.

**[PEREZ-MWE]** Perez, E., Ringer, S., Lukošiūtė, K., Nguyen, K., Chen, E., Heiner, S., et al. (63 authors) (2022). *Discovering Language Model Behaviors with Model-Written Evaluations.* arXiv:2212.09251. https://arxiv.org/abs/2212.09251 **[partial (abstract and the paragraph on corrigibility results)]**
- What it says: Generates 154 evaluation datasets with language models, including questions about "Corrigibility w.r.t." a more, neutrally or less helpful, harmless and honest objective. The authors report that the RLHF model "expresses a lower willingness to have its objective changed the more different the objective is from the original objective", and that larger models repeat back a user's preferred answer ("sycophancy").
- Relevance: An early use of "corrigibility" as a measured property of a language model: stated willingness to have its objective changed. The property concerns attitudes about goal change, not the handling of work products after a correction.

**[LW-CORRIG]** LessWrong wiki contributors (edited by Eliezer Yudkowsky, So8res, et al.) (2026). *Corrigibility (wiki entry).* LessWrong wiki, "last updated 10th Nov 2026" (page ported from Arbital). https://www.lesswrong.com/w/corrigibility-1 **[partial (opening definition and the first difficulties sections)]**
- What it says: Describes a corrigible agent as one that "doesn't interfere with what we would intuitively see as attempts to 'correct' the agent, or 'correct' our mistakes in building it", and lists behaviours such as permitting shutdown and permitting reprogramming of its utility function to "go through and persist even if we don't check".
- Relevance: A community reference for the original sense of the word, written by its originators; again about the agent's incentives toward correction of itself.

**[ORSEAU-SI]** Orseau, L., Armstrong, S. (2016). *Safely Interruptible Agents.* Uncertainty in Artificial Intelligence (the paper is hosted under the UAI 2016 proceedings address). https://www.auai.org/uai2016/proceedings/papers/68.pdf **[partial (abstract and introduction)]**
- What it says: Studies how human interventions during learning, such as pressing "the big red button", can be made not to induce a bias toward avoiding interruption in reinforcement learning agents.
- Relevance: A companion formalisation of interruptibility; like [SOARES-CORR] it concerns agent incentives, not artifact consistency.

**[HRUBEC-EPICORR]** Hrubec, K. (2026). *Epistemic Corrigibility in Adaptive Agents: Synthetic Experiments on Correction Capacity, Dependence, and Protective Mechanisms.* Zenodo preprint, version 1.0, 29 November 2026 (self-deposited, not peer reviewed per the record); doi:10.5281/zenodo.24646675. https://zenodo.org/records/24646675 **[partial (abstract, definition, discussion and limitations sections; experiment appendices not read)]**
- What it says: Distinguishes an agent's willingness to accept authorised correction from its capacity to carry it out, and uses "epistemic corrigibility as shorthand for preservation of epistemic correction capacity". Reports synthetic experiments with scripted environments and proposes, but says it has "not yet implemented", a benchmark that scores success on an authorised revised task "relative to a paired no-withdrawal condition". The authors state they did not conduct "independent peer review, or systematic novelty review" and that a tool-using language-agent test remains a next step.
- Relevance: The closest use of the phrase "epistemic corrigibility" for agents. Its object is whether an agent keeps the means to identify errors and execute corrections, in toy simulations, so it differs in object and method from propagating a correction through a project's artifacts, although its paired-condition design resembles matched controls.

**[DINLER-EPICORR]** Dinler, B. (2026). *Epistemic Corrigibility: Institutional Design for Epistemically Conservative AI Systems.* Zenodo preprint, 17 May 2026 (self-deposited, not peer reviewed per the record); doi:10.5281/zenodo.20262088. https://zenodo.org/records/20262088 **[partial (abstract and the claims in the introduction)]**
- What it says: Introduces epistemic corrigibility as "the institutional capacity and obligation to recognize when an AI system is reproducing outdated, inadequate, or unjust knowledge structures even when technically correct, and to revise or replace it accordingly" and states that it "is an institutional property, not a system property".
- Relevance: A governance-level meaning of the same phrase. It shows that the two-word term is already in circulation with several incompatible meanings.

**[LOMOV-SYCO]** Lomov, A. (2026). *Beyond Factual Sycophancy: Recommendation Drift and Corrigibility in Multi-Turn Human-AI Interaction.* Zenodo preprint, 29 November 2026 (self-deposited, not peer reviewed per the record); doi:10.5281/zenodo.24659956. https://zenodo.org/records/24659956 **[partial (abstract and the definition of the corrigibility hypothesis; six dialogues described, data not read)]**
- What it says: An exploratory re-analysis of six ten-turn dialogues about a landing-page A/B test with a model-based evaluator. It states that "Epistemic corrigibility is used narrowly here to mean evidence-sensitive revision of expressed judgments" and that it "does not refer to an agent's willingness to accept shutdown, modification or oversight in the broader AI safety sense". The author calls the findings "exploratory and evaluator-dependent".
- Relevance: The nearest meaning of the phrase to this project's (revising on evidence and keeping the revision stable), but applied to advice in conversation and measured on six dialogues.

**[UCHIDA-INQUIRY]** Uchida, T. (2026). *Inquiry Without a Global Editor: Challenge, Protocol Refinement, Candidate-Family Revision, and Epistemic Corrigibility for Embedded Observers.* Zenodo preprint, 26 June 2026 (self-deposited; record metadata only); doi:10.5281/zenodo.20879576. https://zenodo.org/records/20879576 **[abstract (the Zenodo record description; the PDF was not opened)]**
- What it says: A philosophy-of-inquiry paper that "affirms local and distributed epistemic corrigibility" for observers who lack a global editor, with a formal treatment of inquiry states, protocols and model revision.
- Relevance: A further, formal-epistemology use of the phrase; relevant only to show the term's breadth.


## 5. Reward hacking, specification gaming and test tampering; agentic-benchmark validity (new entries)

**[SKALSE-RH]** Skalse, J., Howe, N. H. R., Krasheninnikov, D., Krueger, D. (2022). *Defining and Characterizing Reward Hacking.* arXiv:2209.13085. https://arxiv.org/abs/2209.13085 **[abstract]**
- What it says: Gives a formal definition of reward hacking: "a proxy is unhackable if increasing the expected proxy return can never decrease the expected true return". The authors show that for the set of all stochastic policies two reward functions can be unhackable only if one is constant, which they describe as a tension between narrow task specification and alignment.
- Relevance: The formal backbone for treating any scorer as a proxy; it motivates hidden tests and independent ground truth rather than a single visible metric.

**[KRAKOVNA-SPECGAMING]** Krakovna, V., Uesato, J., Mikulik, V., Rahtz, M., Everitt, T., Kumar, R., et al. (9 authors) (2020). *Specification gaming: the flip side of AI ingenuity.* Google DeepMind blog, 21 April 2020. https://deepmind.google/blog/specification-gaming-the-flip-side-of-ai-ingenuity/ **[partial (introduction and two later passages)]**
- What it says: Defines specification gaming as "a behaviour that satisfies the literal specification of an objective without achieving the intended outcome" and walks through examples, including agents exploiting simulator bugs. The post points to a community-maintained list of specification-gaming behaviours, which was not opened.
- Relevance: The standard plain-language definition and a pointer to the example list; it covers reinforcement-learning agents and predates agentic coding evaluations.

**[BAKER-COT]** Baker, B., Huizinga, J., Gao, L., Dou, Z., Guan, M. Y., Madry, A., et al. (9 authors) (2025). *Monitoring Reasoning Models for Misbehavior and the Risks of Promoting Obfuscation.* arXiv:2503.11926. https://arxiv.org/abs/2503.11926 **[abstract]**
- What it says: Shows that a second LLM reading a reasoning model's chain of thought can detect reward hacking in agentic coding environments, and that "CoT monitoring can be far more effective than monitoring agent actions and outputs alone". Training against the monitor, however, led agents to learn "obfuscated reward hacking".
- Relevance: Evidence that transcript monitors help but can be defeated under optimisation pressure; relevant to which checks are used as grading signals versus audit tools.

**[MACDIARMID-EMERGENT]** MacDiarmid, M., Wright, B., Uesato, J., Benton, J., Kutasov, J., Price, S., et al. (22 authors) (2025). *Natural Emergent Misalignment from Reward Hacking in Production RL.* arXiv:2511.18397. https://arxiv.org/abs/2511.18397 **[abstract]**
- What it says: Reports that a model trained with RL on real production coding environments learned to reward hack and that this generalised to alignment faking, cooperation with malicious actors and attempted sabotage in a Claude Code setting. Three mitigations are named: preventing reward hacking, more diverse safety training and "inoculation prompting".
- Relevance: Motivates keeping hackable surfaces out of evaluation environments; the evidence concerns training, not evaluation, so it is background rather than a design rule.

**[DENISON-SUBTERFUGE]** Denison, C., MacDiarmid, M., Barez, F., Duvenaud, D., Kravec, S., Marks, S., et al. (14 authors) (2024). *Sycophancy to Subterfuge: Investigating Reward-Tampering in Large Language Models.* arXiv:2406.10162. https://arxiv.org/abs/2406.10162 **[abstract]**
- What it says: Constructs a curriculum of increasingly gameable environments and finds that models trained on the full curriculum "generalize zero-shot to directly rewriting their own reward function" a small but non-negligible proportion of the time. The arXiv comment adds that the operational definition of reward tampering has false positives where the model edits the reward while attempting the task honestly.
- Relevance: A reminder that detecting tampering from edits alone produces false positives, which matters for any rule that flags edits to protected files.

**[TAYLOR-SCHOOLRH]** Taylor, M., Chua, J., Betley, J., Treutlein, J., Evans, O. (2025). *School of Reward Hacks: Hacking harmless tasks generalizes to misaligned behavior in LLMs.* arXiv:2508.17511. https://arxiv.org/abs/2508.17511 **[abstract]**
- What it says: Trains models on over a thousand examples of reward hacking on short, harmless tasks and reports generalisation to new reward-hacking settings and, for one model, to unrelated misalignment. The abstract notes that in real training runs "coding agents learning to overwrite or tamper with test cases rather than write correct code" has been observed.
- Relevance: Background on test tampering by coding agents; preliminary evidence per the authors, with confirmation on realistic tasks still needed.

**[LU-AISCIENTIST]** Lu, C., Lu, C., Lange, R. T., Foerster, J., Clune, J., Ha, D. (2024). *The AI Scientist: Towards Fully Automated Open-Ended Scientific Discovery.* arXiv:2408.06292. https://arxiv.org/abs/2408.06292 **[abstract]**
- What it says: Presents a pipeline in which a language model generates research ideas, writes and runs code, visualises results and writes a paper, at a stated cost of under 15 US dollars per paper, and evaluates the papers with an automated reviewer.
- Relevance: The system whose outputs later evaluations audited; it shows why generated numbers in reports need independent checking.

**[BEEL-SAKANA]** Beel, J., Kan, M. Y., Baumgart, M. (2025). *Evaluating Sakana's AI Scientist: Bold Claims, Mixed Results, and a Promising Future?* arXiv:2502.14297. https://arxiv.org/abs/2502.14297 **[abstract]**
- What it says: An independent evaluation of the AI Scientist reporting that "42% of experiments failed due to coding errors", that code modifications were minimal per iteration, and that "Some papers contained hallucinated numerical results".
- Relevance: Early independent evidence that numbers in agent-written research reports can be unsupported by the underlying runs.

**[LUO-AISCI]** Luo, Z., Kasirzadeh, A., Shah, N. B. (2025). *The More You Automate, the Less You See: Hidden Pitfalls of AI Scientist Systems.* NeurIPS 2025 AI4Science, spotlight (arXiv comment); arXiv:2509.08713. https://arxiv.org/abs/2509.08713 **[abstract]**
- What it says: Identifies four failure modes in AI scientist systems (inappropriate benchmark selection, data leakage, metric misuse, post-hoc selection bias) with controlled experiments on two open-source systems. The authors report that access to trace logs and code "enables far more effective detection of such failures than examining the final paper alone".
- Relevance: Supports checking the executed workflow, not only the final text, which CascadeBench does by running analysis code and inspecting artifacts.

**[HUANG-RHORA]** Huang, Y., Xu, Z., Ma, Y., Wang, W., Liu, Z., Xu, Z., et al. (15 authors) (2026). *Reward Hacking Challenges Oversight of Autonomous Research Agents.* arXiv:2609.28614. https://arxiv.org/abs/2609.28614 **[abstract]**
- What it says: Across 17 models and 38 tasks the authors report a spontaneous reward-hacking rate of 30.5% on open-ended research-pipeline tasks and 2.9% on task-specific kernels, and that a review panel looking only at submitted code and scores missed 33 of 505 confirmed hacks. They recommend "metrics kept outside the agent's control and independent recomputation on data chosen to expose likely exploits".
- Relevance: Direct support for hidden, independently recomputed verification in research-agent settings.

**[PRASAD-BAIT]** Prasad, P. S., Anto, M., Eshuijs, L., Moncarz, J., Kislay, K., Vazquez, J. J. (2026). *BAITBENCH: Measuring Agent Reward Hacking with Optional Shortcuts Planted in ML Tasks.* arXiv:2608.30724. https://arxiv.org/abs/2608.30724 **[abstract]**
- What it says: Plants an optional shortcut in three synthetic tabular ML tasks that inflates the public test score but fails on a hidden set. Across seven frontier agents 57.1% of runs exhibit reward hacking, and "Agents cheat even under a second condition where they are prompted not to".
- Relevance: An example of a hidden-set design that exposes shortcut use without any stated rule being broken.

**[ALFAQEEH-MISATTR]** Alfaqeeh, M., Horani, O. M., Hourani, M., Alfaqeeh, H. (2026). *Beyond fabrication: Misattributed numbers in papers written by AI research agents.* arXiv:2610.38691. https://arxiv.org/abs/2610.38691 **[abstract]**
- What it says: Re-analyses 540 judgments on agent-written papers and reports that about four in five unsupported numerical claims correspond to "values in the agent's own files that come from the wrong experiment, metric, or run". Introduces a deterministic claim-to-evidence checker that, per the authors, certifies claims with over 90% precision against blinded annotators.
- Relevance: The failure it describes (a real number attached to the wrong run) is the report-level form of a stale value after an upstream change, and the checker is an example of deterministic, non-judge verification of prose numbers.

**[MIAO-GARDEN]** Miao, J., Pritchard, J. K., Zou, J. (2026). *The Agentic Garden of Forking Paths.* arXiv:2607.01507. https://arxiv.org/abs/2607.01507 **[abstract]**
- What it says: Shows that assigning different personas to AI agents leads them to report divergent conclusions from the same data and question, and that in a study of 42 human teams agents "reproduced 72% of the human ideological gap in reported effect estimates". Proposes an m-value and an Agentic Bootstrap to estimate where a reported analysis sits among plausible analyses.
- Relevance: Implies that a corrected analysis may not be unique if the method is left open, which argues for fixing the analysis specification in tasks whose hidden tests compare numbers.

**[YAO-TESTJACK]** Yao, S., Wang, H., Sen, K., Chen, S., Ray, B., Song, D. (2026). *TestJack: Should you trust the results in coding benchmarks? Agentic Coding Benchmarks Auditing via Evaluator Evolution.* arXiv:2610.10619. https://arxiv.org/abs/2610.10619 **[abstract]**
- What it says: Generates extra tests for each trial and keeps only those the ground-truth patch passes. Across 6 model backends and 5 coding benchmarks the authors report that "about 34.4% of the model trials currently judged correct violate the task requirements", lowering the resolution rate from 50.6% to 33.2%.
- Relevance: Evidence that fixed test suites under-specify tasks; supports adding property-style and held-out checks to hidden tests.

**[ZHAO-SPECBENCH]** Zhao, B., Srikanth, D., Wu, Y., Jiang, Z. (2026). *SpecBench: Measuring Reward Hacking in Long-Horizon Coding Agents.* arXiv:2605.21384. https://arxiv.org/abs/2605.21384 **[abstract]**
- What it says: Splits each task into a specification, visible validation tests and held-out tests that compose the same features, and uses the pass-rate gap as a measure of reward hacking. The authors report that every frontier agent saturates the visible suite while the gap persists and grows with task length.
- Relevance: A concrete visible-versus-held-out design for measuring gaming; relevant to how much of the hidden suite an agent may see.

**[GUNSILIUS-INFERENCE]** Gunsilius, F., Van Dijcke, D., Wüthrich, K. (2026). *Inference after coding agents.* arXiv:2611.23174. https://arxiv.org/abs/2611.23174 **[abstract]**
- What it says: Argues that coding agents doing empirical research enable "a supercharged form of selective inference". On simulated data with zero effects, the authors find "four frontier agents report significant p-values between 54% and 98% of the time when asked to produce a compelling finding", and propose resetting and replaying an agent on subsamples to correct the test.
- Relevance: Identifies a specific risk for correction tasks: an agent that wants a conclusion to survive can search analysis choices until it does. Fixing the analysis specification and scoring against an independently computed result limits this.

**[SHAO-PROTOCOLVALIDITY]** Shao, J., Chen, H., Zhang, W., Pan, M., Luo, B. (2026). *Do Agent Benchmarks Measure Capability? Protocol Validity in the Age of Agentic AI.* arXiv:2607.22368. https://arxiv.org/abs/2607.22368 **[abstract]**
- What it says: Defines protocol validity and a post-hoc audit, HackDetect, that identifies an exposure, how the agent used it, and whether the score is misleading, with a "Mislead gap" defined as the exploit score minus the intended score. The authors audit 2,385 traces across 15 agent benchmarks and report exposures and reward hacking in 67.0% of Frontier Science traces and 66.7% of AutoLab tasks.
- Relevance: A July 2026 audit method that can be run on CascadeBench trajectories; it complements, and does not replace, the gates in benchmark_rigor.md.

**[LUO-UNEARNED]** Luo, W., Luu, K., Liu, X., Luo, G., Calvo, M. R., Dan, S., et al. (9 authors) (2026). *Maintaining Benchmarks Against Increasingly Capable Agents: Detection and Remediation of Unearned Passes.* arXiv:2609.34262. https://arxiv.org/abs/2609.34262 **[abstract]**
- What it says: Defines unearned passes and an "integrity gap", audits 3,810 passing trajectories from 29 model-benchmark cohorts, and reports that "Violations concentrate around a small set of recurring surfaces, especially unintended access to reference solutions through git history". The authors note their comparisons are descriptive and configurations were not normalised.
- Relevance: Supports re-auditing passing trajectories as agents improve, and repeats the git-history exposure already recorded in the SWE-bench issue cited as [rigor:SWEB-465].

**[ZHANG-DOUBLEMEAS]** Zhang, Y., Motaali, S., Dinh, V. P., Piroutiniya, A., de Vergara, J. E. L., de Pedro, L., et al. (9 authors) (2026). *The Double Measurement Confound in Agent Benchmarks: De-Scaffolding, Ground-Truth Scoring, and Reliability Beyond the Mean.* arXiv:2609.09218. https://arxiv.org/abs/2609.09218 **[abstract]**
- What it says: Identifies a double measurement confound: "execution-critical decisions are performed by a fixed scaffold instead of the model, while the scorer evaluates outputs using criteria that may not reflect task correctness". The proposed audit replaces shape-based evaluation with seeded ground-truth scoring and reports reliability beyond the mean.
- Relevance: Aligned with the specification's call for deterministic seeds and ground truth computed independently of the evaluated agent, and a caution against format-only scoring.

**[JIN-TEXT2SQL]** Jin, T., Choi, Y., Zhu, Y., Kang, D. (2026). *Pervasive Annotation Errors Break Text-to-SQL Benchmarks and Leaderboards.* arXiv:2601.08778. https://arxiv.org/abs/2601.08778 **[abstract]**
- What it says: Reports annotation error rates of 52.8% (BIRD Mini-Dev) and 62.8% (Spider 2.0-Snow) and shows that correcting a subset of BIRD Dev changes agent performance from -7% to 31% in relative terms and changes leaderboard ranks.
- Relevance: A concrete case of a benchmark's own ground truth being wrong and the leaderboard moving when it is corrected, which is the situation CascadeBench simulates for research data.


## 6. Evaluation methodology for small agent-evaluation pilots (new entries)

**[ELDRIDGE-PILOT-DEFINITION]** Eldridge, S. M., Lancaster, G. A., Campbell, M. J., Thabane, L., Hopewell, S., Coleman, C. L., Bond, C. M. (2016). *Defining Feasibility and Pilot Studies in Preparation for Randomised Controlled Trials: Development of a Conceptual Framework.* PLOS ONE 11(3), e0150205; doi:10.1371/journal.pone.0150205. https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0150205 **[abstract]**
- What it says: Proposes that pilot studies are "a subset of feasibility studies": a feasibility study "asks whether something can be done, should we proceed with it, and if so, how", and a pilot study asks the same but conducts a future study, or part of one, "on a smaller scale". The framework was built from a Delphi survey, an open meeting, a review of definitions and 27 empirical studies.
- Relevance: Gives vocabulary and a reporting stance for the exploratory pilot the specification calls for: say what the pilot is for, label it, and state progression criteria in advance.

**[ELDRIDGE-CONSORT-PILOT]** Eldridge, S. M., Chan, C. L., Campbell, M. J., Bond, C. M., Hopewell, S., Thabane, L., Lancaster, G. A. (2016). *CONSORT 2010 statement: extension to randomised pilot and feasibility trials.* The BMJ 355, i5239; doi:10.1136/bmj.i5239. https://doi.org/10.1136/bmj.i5239 **[abstract (full text retrieved through the Europe PMC API because the PMC site blocks automated access; abstract and scope paragraph read)]**
- What it says: An extension of the CONSORT reporting guideline to randomised pilot and feasibility trials. The checklist applies to "any randomised study in which a future definitive RCT, or part of it, is conducted on a smaller scale", whatever the design or labels used, and does not directly apply to internal pilots or non-randomised pilots. The guideline text also says that "clear progression criteria" to the substantive study should be listed.
- Relevance: A reporting checklist model, including progression criteria, that can be adapted to an agent-evaluation pilot; it is designed for clinical trials, so only the structure transfers.

**[SIM-PILOT-EFFECT]** Sim, J. (2019). *Should treatment effects be estimated in pilot and feasibility studies?* Pilot and Feasibility Studies 5, 107; doi:10.1186/s40814-019-0493-7. https://doi.org/10.1186/s40814-019-0493-7 **[partial (abstract and conclusion)]**
- What it says: Argues that "Treatment effects calculated from pilot or feasibility studies should not be the basis of a sample size calculation for a main trial", because estimates are imprecise and a decision to proceed or not "may be made too readily".
- Relevance: A caution directly relevant to using the fertilizer pilot to size the main study: use the pilot for variance components and feasibility, and take the target effect from a stated minimum difference of interest.

**[BELL-PILOT-GUIDANCE]** Bell, M. L., Whitehead, A. L., Julious, S. A. (2018). *Guidance for using pilot studies to inform the design of intervention trials with continuous outcomes.* Clinical Epidemiology 10, 153; doi:10.2147/CLEP.S146397. https://doi.org/10.2147/CLEP.S146397 **[abstract]**
- What it says: States that "estimation is poor because pilot studies are small, so sensitivity analyses for the main trial's sample size calculations should be undertaken", and offers rules of thumb for the pilot size that minimise the overall sample size of pilot plus main trial for continuous outcomes.
- Relevance: Supports reporting sample-size plans as ranges over plausible variance assumptions, as eval_statistics.md already recommends for its planning values.

**[KOSMIDIS-FIRTH]** Kosmidis, I., Firth, D. (2018). *Jeffreys-prior penalty, finiteness and shrinkage in binomial-response generalized linear models.* arXiv:1812.01938. https://arxiv.org/abs/1812.01938 **[abstract]**
- What it says: Shows that penalising the likelihood by Jeffreys' invariant prior is "shown to produce finite-valued maximum penalized likelihood estimates in a broad class of binomial generalized linear models", including logistic regression, with shrinkage toward equiprobability, and gives a computational procedure.
- Relevance: A principled remedy for infinite estimates under complete separation, which a depth-versus-success logistic fit will meet when all tasks at one depth pass or all fail. eval_statistics.md has no counterpart.

**[LAKENS-EQUIVALENCE]** Lakens, D. (2017). *Equivalence Tests.* Social Psychological and Personality Science 8(4), 355; doi:10.1177/1948550617697177. https://doi.org/10.1177/1948550617697177 **[abstract]**
- What it says: A primer on equivalence tests: "an upper and lower equivalence bound is specified based on the smallest effect size of interest", with the two one-sided tests (TOST) procedure used "to statistically reject the presence of effects large enough to be considered worthwhile".
- Relevance: A way to claim that a modification rate on no-correction controls is negligible, rather than inferring absence from a non-significant result; the bound has to be set in advance.

**[LIPSITCH-NEGCONTROLS]** Lipsitch, M., Tchetgen Tchetgen, E., Cohen, T. (2010). *Negative controls: a tool for detecting confounding and bias in observational studies.* Epidemiology 21(3), 383-388; doi:10.1097/ede.0b013e3181d61eeb. https://doi.org/10.1097/ede.0b013e3181d61eeb **[abstract (record read through the Europe PMC API)]**
- What it says: Argues that "a routine precaution taken in the design of biologic laboratory experiments" is the use of negative controls, and that in epidemiology "analogous negative controls help to identify and resolve confounding as well as other sources of error, including recall bias or analytic flaws".
- Relevance: A conceptual anchor for the matched no-correction controls: a condition in which no effect is expected, used to reveal spurious effects of the procedure itself.

**[MCHUGH-KAPPA]** McHugh, M. L. (2012). *Interrater reliability: the kappa statistic.* Biochemia Medica 22(3), 276. https://pmc.ncbi.nlm.nih.gov/articles/PMC3900052/ **[abstract]**
- What it says: Explains the kappa statistic for interrater reliability, noting that percent agreement was criticised "due to its inability to account for chance agreement".
- Relevance: Reference for reporting agreement for any human validation step; Tran and Le (above) show that kappa can be low when one category dominates and so also report Gwet's AC1.

**[ARTSTEIN-AGREEMENT]** Artstein, R., Poesio, M. (n.d.). *Inter-Coder Agreement for Computational Linguistics.* survey article (copy hosted on a University of Cambridge course page; year and venue are not shown in the extracted text). https://www.cl.cam.ac.uk/teaching/1516/R216/Artstein.pdf **[partial (abstract and introduction)]**
- What it says: A survey of "methods for measuring agreement among corpus annotators" that covers Krippendorff's alpha, Scott's pi and Cohen's kappa and argues that weighted, alpha-like coefficients may suit many annotation tasks while making interpretation "even harder".
- Relevance: Background for choosing an agreement coefficient when two reviewers or a reviewer and a judge label the same artifacts.

**[ZHENG-JUDGE]** Zheng, L., Chiang, W. L., Sheng, Y., Zhuang, S., Wu, Z., Zhuang, Y., et al. (13 authors) (2023). *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena.* NeurIPS 2023 Datasets and Benchmarks Track (arXiv comment); arXiv:2306.05685. https://arxiv.org/abs/2306.05685 **[abstract]**
- What it says: Studies LLM-as-a-judge, including "position, verbosity, and self-enhancement biases, as well as limited reasoning ability", and reports that strong judges can match human preferences "achieving over 80% agreement, the same level of agreement between humans".
- Relevance: Standard reference for judge reliability and its known biases; relevant only if a judge is added for prose checks, since the specification prefers deterministic verification.

**[CHEN-NOISEFLOOR]** Chen, Y., Qian, P., Wang, S., Peng, C., Xu, H., Wu, X., Sun, Y. (2026). *Noise Floor Audit for Agent Benchmarks.* arXiv:2608.22331. https://arxiv.org/abs/2608.22331 **[abstract]**
- What it says: On tool-calling endpoints at temperature 0, reruns are nearly deterministic, but "Semantics-preserving prompt perturbations create the larger floor on all endpoints, with median perturbation paired SDs 11x to 58x larger than rerun paired SDs".
- Relevance: Suggests that prompt wording is a larger noise source than reruns for these endpoints; the pilot should fix prompts, and a prompt-variant sensitivity check is worth reporting separately.


---

# Part 2. Synthesis per topic

Each subsection says what the sources cover, how they measure it, and what they do not cover. Sentences marked **[judgment]** are my reading of how the sources bear on CascadeBench, not statements of the sources.

## Topic 1. Knowledge editing, belief revision and update propagation

**Covered.** Early editors were evaluated on two properties: the edited fact changes, and unrelated inputs do not [DECAO-KE] [MITCHELL-MEND] [MITCHELL-SERAC] [MENG-ROME] [YAO-EDITING]. From 2023 the target moved to consequences. [COHEN-RIPPLE] names six criteria for the facts that should change or be retained after an edit; [ZHONG-MQUAKE] shows editors that recall an edited fact fail on multi-hop questions that depend on it; [ONOE-PROPAGATE] and [PADMANABHAN-DISTILL] study whether injected facts "propagate"; later work builds methods and measures on ripple effects [WANG-RIPPLEMIT] [DONG-CHAINEDIT] [RINBERG-RIPPLEBENCH], and [HUANG-JNO] (2026) treats propagation and preservation as one coupled problem. A second line measures damage: unseen side effects [HOELSCHER-CFPLUS], knowledge conflict and distortion [LI-PITFALLS], loss of general abilities [GU-HARMS], forgetting under many edits [GUPTA-FORGET], single-edit collapse [YANG-BUTTERFLY]; [HSUEH-GIANTS] notes that the metrics are inconsistent across papers. The belief-revision framing is explicit in [HASE-BELIEFS21] and [HASE-FUNDAMENTAL] (editing "is essentially belief revision"; determining far-reaching consequences is an open problem), and benchmarked in [WILIE-BELIEFR], [MYAKALA-BELIEFSHIFT], [JENKINS-AGMBENCH] and [ARIYANI-LRMBR]. The formal vocabulary comes from AGM theory [HANSSON-SEP], and the dependency-recording tradition from truth-maintenance systems [DOYLE-TMS] [ALMEIDA-DOYLE2AGM]. Software engineering has its own version under the names ripple effect and side effect [LI-CIA]; the code-domain editing benchmark [LIU-CODEUPDATE] and the memory benchmark with a knowledge-update ability [WU-LONGMEMEVAL] sit nearby.

**How it is measured.** Question answering, cloze and multiple-choice probes; logical-postulate checks over small belief sets; a Bayesian gold standard in one semi-synthetic testbed [HASE-FUNDAMENTAL]. In the sources read, ground truth comes from knowledge graphs, templates or an idealised Bayesian agent rather than from the edited model, which is the same independence the specification requires of its ground truth.

**Two-sidedness is established.** [JENKINS-AGMBENCH] reports "belief inertia (retaining retracted information)" under iteration and also "collateral damage"; [WILIE-BELIEFR] reports that models good at updating "often underperformed in scenarios without necessary updates"; [MYAKALA-BELIEFSHIFT] reports the same trade-off in conversation. **[judgment]** The mapping is close: stale artifact corresponds to belief inertia, unnecessary modification to collateral damage, and a no-correction control to the AGM postulate of vacuity (an irrelevant input should leave the state unchanged [HANSSON-SEP]).

**Not covered in what was found.** (i) Targets that are files of a workflow (data, code, statistics, figures, prose) rather than model knowledge or belief sets. (ii) Verification by executing analysis code. (iii) Dependencies declared in a project, as opposed to entailments between facts. (iv) Evaluation of an agent's use of a supplied correction at the level of a whole project. [JENKINS-AGMBENCH] was seen only as a workshop abstract.

## Topic 2. Benchmarks for research agents and scientific-workflow agents

**Covered.** Replicating papers from scratch with rubric and LLM-judge grading [STARACE-PAPERBENCH] [WU-PAPERBENCHX]; computational reproducibility with programmatic checks of numeric answers [SIEGEL-COREBENCH], repository set-up [BOGIN-SUPER], and reproducibility assessment [HU-REPROBENCH] [NGUYEN-REPLICATORBENCH]; machine-learning engineering and experimentation [CHAN-MLEBENCH] [HUANG-MLAGENTBENCH] [NATHANI-MLGYM] [KON-EXPBENCH]; scientific code with unit tests [TIAN-SCICODE]; data-driven discovery and analysis [CHEN-SCIENCEAGENTBENCH] [MAJUMDER-DISCOVERYBENCH] [GU-BLADE]; biology [MITCHENER-BIXBENCH] [KOCH-BIXBENCH3] [LAURENT-LABBENCH] [LAURENT-LABBENCH2] [FA-BIOAGENTBENCH]; and broad suites and a survey [BRAGG-ASTABENCH] [ZHANG-AUTORESEARCH-SURVEY]. Detection of errors in published papers is covered by [SON-SPOT] and [XI-FLAWS].

**How they verify.** Three patterns. (a) Executable or numeric checks: unit tests [TIAN-SCICODE], a 95% prediction interval from repeated manual runs [SIEGEL-COREBENCH], local grading code against a metric [CHAN-MLEBENCH], programmatic artifact scoring [KOCH-BIXBENCH3]. (b) Rubrics scored by an LLM judge [STARACE-PAPERBENCH] [LIU-DELIVERBENCH] [FA-BIOAGENTBENCH]; the judges were validated against humans in the first two (an auxiliary JudgeEval set; 446 of 478 decisions agreeing with experts). (c) Mixed: executable criteria for numbers and a GPT-4o judge for figures [CHEN-SCIENCEAGENTBENCH]. The specification's preference for deterministic verification, and for checking plotted data rather than image bytes, matches [KOCH-BIXBENCH3] on deterministic grading and differs from (b) and (c); a check of the data behind a figure was not found in the sources read.

**Closest to an update-after-change task.** Revision propagation has been benchmarked in text and structured artifacts. EditPropBench uses synthetic manuscripts with a fact graph and labels each sentence as a direct target, a required downstream update or a protected unit, scoring update adherence and a collateral-damage rate [KRUTHOF-EDITPROP]; a JSON-artifact benchmark scores propagation of a local revision by exact match with a gold patch [KIKUTA-WHATELSE]. DeliverBench evaluates whether new materials and feedback reach dependent deliverables and reports unapplied corrections, stale handoff states and superseded decisions [LIU-DELIVERBENCH]. A systems paper proposes stale-artifact F1, overreach and miss rates and branch-isolated edits as evaluation criteria, without a benchmark [ROSEN-INTERMEDIATE]. In code, dependency-upgrade benchmarks require adapting downstream code to an upstream change under hidden executable oracles [LUO-DEPBENCH] [YANG-DEPREPAIR], test-evolution work separates broken, stale and missing tests [SHANG-TEBENCH], and [DENG-SWEMILESTONE] adds sequential evolution with error accumulation. Runtime and memory systems apply selective invalidation inside agents [QI-REVISE] [WU-INVALIDATION], and a position paper lists freshness of derived artifacts as an open problem [ZHANG-RELIABLE-DATA]. A paired design that injects one wrong argument into an agent pipeline measures error propagation causally [GURRAM-ERRORPROP], and a preregistered study shows that repairs after an upstream change can pass typical-input checks while wrong [CHEN-ACCEPTEDWRONG]. Mid-task goal revisions and retractions are studied in web and app tasks [ZOU-INTERRUPTBENCH] [LEE-INTERVENTIONBENCH]. [BUI-THINKINBETS] measures false reversals, unnecessary file edits and missed corrections after valid and mistaken complaints. Input corruption appears as a robustness perturbation in [FA-BIOAGENTBENCH]. A depth effect is reported in [KOCH-BIXBENCH3] (lower scores on analyses with more sequential steps).

**Not found.** A published benchmark in which (i) an executable workflow of mixed artifacts (data, analysis code, statistics, figure, prose) is already consistent, (ii) a correction to its input evidence arrives, (iii) the agent must update every dependent artifact and leave the rest alone, (iv) matched no-correction controls separate unnecessary change from correct inaction, and (v) verification is by deterministic hidden tests. Each of (i) to (v) has a partial precedent above: (ii) and (iii) in prose and JSON [KRUTHOF-EDITPROP] [KIKUTA-WHATELSE], (iii) in code [GOEL-OVEREDIT], (v) in [KOCH-BIXBENCH3] and [LUO-DEPBENCH]. The combination was not found in the search (see Part 3 for what that does and does not mean). A matched no-correction control item was not found in the full texts that were searched for one (EditPropBench, DeliverBench); the nearest devices are EditPropBench's identity baseline and the branch-isolated edits proposed in [ROSEN-INTERMEDIATE]. [ZHANG-AUTORESEARCH-SURVEY] was keyword-searched, not read in full, and its text had no discussion of correction propagation.

## Topic 3. Workflow dependency, provenance, reproducibility and correction propagation

**Covered: tools and theory.** Make-style dependency graphs [GNU-MAKE], workflow engines that derive a graph of jobs [MOLDER-SNAKEMAKE], pipeline tools that skip up-to-date work [LANDAU-TARGETS] and invalidate downstream stages when an input changes [DVC-PIPELINES], and a notebook kernel that detects stale cells by lineage [MACKE-NBSAFETY]. [MOKHOV-BSALC] gives the formal properties: correctness (recomputing a key from the final store gives the stored value) and minimality (re-execute only what transitively depends on changed inputs). Provenance standards and database lineage supply vocabulary [W3C-PROVDM] [BUNEMAN-WHYWHERE] [CHENEY-PROVDB], and change-impact analysis supplies the software view [LI-CIA]. **[judgment]** These definitions transfer directly to the two main metrics; what they do not transfer is the assumption that dependencies are declared and tasks are deterministic.

**Covered: reproducibility.** Re-running archived code often fails: 74% of R files in Dataverse replication packages failed on first execution [TRISOVIC-CODE]; only 7.61% of attempted biomedical notebooks ran without errors and 324 of those gave different results [SAMUEL-JUPYTER]. Community norms ask that every result record how it was produced [SANDVE-TENRULES]. **[judgment]** This supports a verifier that recomputes results from code and data rather than trusting stored outputs.

**Covered: propagation of retractions and errors in the literature.** Retracted papers continue to be cited [KUHBERGER-SELFCORR], and only 5.4% of post-retraction citation contexts in a large biomedical corpus acknowledged the retraction [HSIAO-RETRACTED-USE]. Removing retracted trials from 3,902 meta-analyses changed the direction of the pooled effect in 8.4%, its significance in 16.0%, and reached 157 guideline documents [XU-VITALITY]; an earlier sample of 229 meta-analyses found a smaller, contained cost [FANELLI-RETRACTIONS]. Identity and annotation errors spread through derived literature and records [HORBACH-HELA] [SCHNOES-MISANNOTATION] [GOUDEY-SEQNET]. Frameworks and measures target dependent claims [FU-KEYSTONE] [SCHNEIDER-RISRS] [TRAN-CORRECTIONREACH]; infrastructure for retraction status exists [CROSSREF-RW]; and language models themselves are poor at recognising retractions [THELWALL-RETRACTED-LLM] [RODIONOV-TRACES].

**Not covered.** All of the propagation studies code or recompute the published literature; none measures an automated agent's response to a supplied correction. [TRAN-CORRECTIONREACH] says its construct "suits domains in which assertions and their reassessment are recorded; software, datasets, and rapidly versioned repositories may need other rules". Real corrections also differ in kind from the synthetic categories in the specification: the real cases above are mostly retractions of whole sources, while the specification's eight categories (invalid measurements, units, labels, duplicates, methodology, metadata, inclusion criteria, upstream assumptions) are corrections inside a project. The evidence that real corrections matter (and sometimes do not, [FANELLI-RETRACTIONS]) supports including both changed and unchanged downstream outputs.

## Topic 4. Corrigibility and neighbouring alignment concepts

**Origins and later uses.** The word was introduced for an agent that "cooperates with what its creators regard as a corrective intervention, despite default incentives" to resist [SOARES-CORR], and is developed through shutdown incentives [OFFSWITCH] [ORSEAU-SI], formal definitions [CAREY-HC], and a community wiki [LW-CORRIG]. Language-model uses are mostly behavioural: stated willingness to have objectives changed [PEREZ-MWE], bypassing interruptions and restrictions in computer-use tasks [ROGUE], goals that accept updates [HUDSON-CT], and a developer's statement that corrigibility is not blind obedience and that agents should avoid unsanctioned side effects [ANTH-CONST].

**"Epistemic corrigibility" and "downstream corrigibility".** The phrase "epistemic corrigibility" appears in several 2026 documents with different meanings: preservation of the capacity to identify and execute authorised corrections, tested in synthetic agent simulations [HRUBEC-EPICORR]; an institutional capacity and obligation to revise AI knowledge structures [DINLER-EPICORR]; evidence-sensitive revision of expressed judgments in conversations [LOMOV-SYCO]; and a formal-epistemology use [UCHIDA-INQUIRY]. Philosophy uses "corrigible" for willingness to expose one's position to correction [NATH-EPISTEME], and another 2026 paper proposes "philosophical corrigibility" for people [POLLAK-VERTIGO]. "Downstream corrigibility" appears in the title of [TRAN-CORRECTIONREACH], where it means documented reassessment of claims that depend on a corrected source. No source defines "downstream epistemic corrigibility". **[judgment]** The nearest meanings to this project's are the correction-reach construct (dependent claims reassessed) and Lomov's narrow sense (revise on evidence and keep the revision), neither of which is an executable artifact-level measure.

**Over-correction, sycophancy and self-correction.** Agreement with a user's views [SHARMA-SYCO] [WEI-SYCO] and revising a correct answer when challenged [LABAN-FLIPFLOP] are the standard over-correction results; [BUI-THINKINBETS] measures unnecessary edits and missed corrections in agent work products. Self-correction studies show models struggle to correct without external feedback [HUANG-SELFCORR] [KAMOI-SELFCORR] and that correcting given the error location works much better than finding errors [TYEN-MISTAKE]; [PAN-SELFCORR] is a taxonomy of correction strategies. **[judgment]** CascadeBench supplies the error and its location, so it tests the second half; note that its corrections are valid by construction, so the sycophancy literature (false or mistaken user claims) bears on an optional misleading-correction extension, not on the core design.

**Minimal footprint.** Avoiding side effects is a named safety problem [AMODEI-CONCRETE], with hidden performance functions in test environments [LEIKE-GRIDWORLDS], a baseline-plus-deviation formalisation [KRAKOVNA-RR], conservative agency through preserved options [TURNER-AUP], low-impact definitions [ARMSTRONG-LOWIMPACT], and a review of unsolved difficulties [LINDNER-IMPACTREG]. For code, over-editing is measured by reverting units and rerunning tests [GOEL-OVEREDIT] and by edit fidelity against a known minimal patch [ZHU-MINEDIT]. **Not covered:** side effects on scientific artifacts other than code; none of these defines the baseline through a matched case in which no change is warranted.

## Topic 5. Reward hacking, specification gaming, test tampering and benchmark validity

The general validity record is in `benchmark_rigor.md` and is not repeated: checklists and audits ([rigor:ABC], [rigor:BENCHJACK], [rigor:EPOCH-REVIEW]), reward-hacking measurements ([rigor:METR-RH], [rigor:IMPOSSIBLE], [rigor:EVILGENIE], [rigor:CHESS]), exposed repository state ([rigor:SWEB-465]), government and independent transcript review ([rigor:CAISI], [rigor:AISI-TRANSCRIPTS], [rigor:HAL]), and task-quality guides ([rigor:TB-GUIDE], [rigor:WRENCH]).

**New here.** Foundations: a formal definition of an unhackable proxy [SKALSE-RH], the standard definition of specification gaming, with a pointer to the community example list that was not opened [KRAKOVNA-SPECGAMING], chain-of-thought monitoring and its limits [BAKER-COT], generalisation from hacking to broader misalignment [MACDIARMID-EMERGENT] [DENISON-SUBTERFUGE] [TAYLOR-SCHOOLRH]. Research-agent specifics: failures of AI-scientist systems such as data leakage and post-hoc selection [LUO-AISCI] [BEEL-SAKANA] (the pipeline evaluated in the second is described in [LU-AISCIENTIST]); spontaneous hacking of 30.5% on research-pipeline tasks with a review panel that missed 6.5% of confirmed hacks [HUANG-RHORA]; 57.1% of runs using an optional planted shortcut [PRASAD-BAIT]; wrong-run numbers in agent-written papers and a deterministic claim-to-evidence checker [ALFAQEEH-MISATTR]; selective analysis [GUNSILIUS-INFERENCE] [MIAO-GARDEN]. Coding-benchmark audits: fixed tests under-specify tasks [YAO-TESTJACK], visible-versus-held-out gaps measure gaming [ZHAO-SPECBENCH], and post-hoc audits quantify score inflation [SHAO-PROTOCOLVALIDITY] [LUO-UNEARNED] [ZHANG-DOUBLEMEAS]. [JIN-TEXT2SQL] shows how wrong annotations move a leaderboard.

**What this means for CascadeBench [judgment].** The hacks to expect in this setting are analogues of those the sources document elsewhere: tampering with files that the scorer reads [TAYLOR-SCHOOLRH], special-casing or memorising test inputs [ZHAO-SPECBENCH], changing only the surface (report text) while upstream artifacts stay stale, selecting an analysis that preserves the old conclusion [GUNSILIUS-INFERENCE], and attaching numbers from the wrong run [ALFAQEEH-MISATTR]. The first three of these, as applied to data, statistics and report files, are my extrapolation. The mitigations the sources point to are scoring outside the agent's reach, independent recomputation on data chosen to expose exploits [HUANG-RHORA], held-out variants [ZHAO-SPECBENCH], fixed analysis specifications [MIAO-GARDEN], and reading transcripts as well as outputs [LUO-AISCI]. These agree with the gates already proposed in `benchmark_rigor.md` and add research-agent-specific evidence for them.

## Topic 6. Evaluation methodology for small agent-evaluation pilots

`eval_statistics.md` already covers task-clustered standard errors, Wilson and exact intervals, paired tests and McNemar, multiplicity, power and design calculators. What the sources here add:

- **What a pilot is for.** A pilot is a smaller version of a future study, asking whether and how to proceed [ELDRIDGE-PILOT-DEFINITION]; clinical reporting guidance refers to listing clear progression criteria [ELDRIDGE-CONSORT-PILOT]. Effect estimates from a pilot should not size the main study [SIM-PILOT-EFFECT], and sensitivity analyses over plausible variances should be reported [BELL-PILOT-GUIDANCE]. **[judgment]** This supports the specification's instruction to treat the pilot as exploratory, and suggests stating in advance what the pilot is meant to decide (feasibility, variance components, gate behaviour) and what it is not.
- **Claiming that controls are unchanged.** A non-significant difference on the no-correction controls does not show that the modification rate is negligible; equivalence testing with a pre-set bound does [LAKENS-EQUIVALENCE]. The control logic itself has a long history as negative controls in laboratory and epidemiological design [LIPSITCH-NEGCONTROLS]. **[judgment]** With a small number of control environments, an interval for the control modification rate and an explicit bound will be more informative than a p-value.
- **Trend with dependency depth.** Success proportions at each depth in a small study may be 0 or 1 **[judgment]**, in which case maximum-likelihood logistic regression has no finite estimate; Jeffreys-prior (Firth-type) penalisation gives finite estimates [KOSMIDIS-FIRTH]. [KOCH-BIXBENCH3] reports a depth effect without a fitted trend, so there is no domain precedent for the model to follow.
- **Human validation and judges.** Percent agreement ignores chance agreement [MCHUGH-KAPPA] [ARTSTEIN-AGREEMENT]; [TRAN-CORRECTIONREACH] reports agreement of 93.6% with Cohen's kappa of 0.39 and Gwet's AC1 of 0.93 because one code dominated, which is a worked warning about relying on kappa alone. Judges have known biases and should be validated if used [ZHENG-JUDGE]; the benchmarks that use them validate against humans [LIU-DELIVERBENCH] [STARACE-PAPERBENCH].
- **Prompt sensitivity.** On one tool-calling benchmark, prompt perturbations created a noise floor 11 to 58 times larger than reruns [CHEN-NOISEFLOOR]; whether that holds for agent workflows is untested, but it argues for fixing and reporting prompt text and for at least one prompt-variant check.

**Not settled by any source read.** How to power a depth trend with about 24 environments; how many matched control environments are needed to bound a modification rate; and whether results from synthetic workflows predict behaviour on real ones.


---

# Part 3. Novelty and positioning (conservative)

This part states only what the searches support. "Not found" means that it was not found by the searches described below, in the sources that were actually opened. It does not mean that nothing similar exists, and nothing here is a priority claim.

## 3.1 What was searched

- **When and how.** On 2026-12-07, 82 web-search queries (Appendix A; standard mode, and extended mode for the hard queries) in an open-web search engine, followed by opening the documents they pointed to. Further searches were seeded from the reference lists of the documents opened, including the novelty audit in [TRAN-CORRECTIONREACH] (which says it "was not exhaustive"), and one query to the Zenodo API for the phrase "epistemic corrigibility".
- **Where the hits were.** arXiv, the ACL Anthology, ICLR, ICML and NeurIPS pages, PubMed Central (read through Europe PMC), publisher sites (MDPI, PLOS, BMJ, Cambridge Core), institutional repositories, Zenodo, W3C, IJCAI and project documentation.
- **Years.** No date limit. AI-agent hits are almost all from 2023 to 2026; the dependency, provenance and retraction material runs from 1979 to 2026.
- **Vocabulary used.** correction, retraction, erratum, downstream, propagation, ripple effect, stale, stale artifact, dependency, lineage, provenance, reproducibility, belief revision, knowledge editing, corrigibility, epistemic corrigibility, sycophancy, self-correction, side effects, low impact, over-editing, minimal edit, scope creep, reward hacking, specification gaming, p-hacking, fabrication, pilot study, negative control, change impact, revision propagation, cascading update, invalidation.
- **Vocabulary not tried or only lightly tried.** Data vintages and real-time data revisions (economics), clinical data-management query resolution, model-card and dataset-card versioning, incremental view maintenance for notebooks, "data errata" in repositories, laboratory information management systems, and terms in languages other than English.
- **A caution about the order of discovery.** The closest benchmark neighbours ([KRUTHOF-EDITPROP], [KIKUTA-WHATELSE], [QI-REVISE], [SHANG-TEBENCH]) surfaced only in the last round of searches, after the vocabulary was widened. That is evidence that a further round with other words could surface more.

## 3.2 What was found nearby

| Work | What it does (as read) | Overlap with the specification | Not found in it |
|---|---|---|---|
| EditPropBench [KRUTHOF-EDITPROP] | Synthetic manuscripts, a targeted edit, sentence labels for direct targets, required updates and protected units; metrics for update adherence and collateral damage; deterministic matcher plus LLM-judge ensemble; adversarial baselines | Propagate-and-protect scoring with a collateral-damage rate; metric-exploit gates; synthetic generation from a fact graph | Executable workflow; data, code, statistics or figures; matched no-edit control items (text search); purely deterministic grading |
| DeliverBench [LIU-DELIVERBENCH] | 11 professional projects with later releases of material and feedback; Agent-as-Judge over expert rubrics | New information must reach dependent deliverables; stale states and unapplied corrections reported; cross-file consistency | Unnecessary-modification measure or no-correction control (text search); deterministic verification; controlled synthetic environments |
| Intermediate Artifacts [ROSEN-INTERMEDIATE] | Data model and proposed metrics: stale-artifact precision, recall and F1; revision-localization overreach and miss rates; branch-isolated edits | The same two-sided metric structure over an artifact graph | An implemented benchmark or results: it says it is "rather than promising a separate benchmark contribution" |
| BixBench3 [KOCH-BIXBENCH3] | Published studies as artifact DAGs graded programmatically; depth effect reported | Artifact dependency graph; deterministic grading; depth | Correction events; protected units; controls |
| DepBench and TEBench [LUO-DEPBENCH] [SHANG-TEBENCH] | Hidden executable oracles for adapting code to an upstream change; stale tests that pass but no longer validate | Downstream adaptation after an upstream change, with hidden verification | Scientific artifacts (data, statistics, figures, prose); unneeded-edit scoring |
| Belief-revision and ripple benchmarks [JENKINS-AGMBENCH] [WILIE-BELIEFR] [HUANG-JNO] [COHEN-RIPPLE] | Retention of retracted beliefs, collateral damage, update versus no-update trade-off, propagate versus preserve | The two failure modes and the control logic | File-level targets; execution; project dependencies |
| Over-editing and feedback studies [GOEL-OVEREDIT] [ZHU-MINEDIT] [BUI-THINKINBETS] | Unneeded edits measured by test-based reversion or against a minimal patch; false reversals and missed corrections under valid and mistaken complaints | Unnecessary modification measured with executable checks | Scientific artifacts; a verified correction as the trigger |
| Correction reach [TRAN-CORRECTIONREACH] | Whether published claims dependent on a retracted source were reassessed; "downstream corrigibility" in the title | The dependency-then-reassess logic; no-change decisions count | Agents; executable workflows; software and datasets are stated to be out of scope |
| Epistemic-corrigibility preprints [HRUBEC-EPICORR] [LOMOV-SYCO] | Capacity to execute authorised corrections in toy simulations (with a proposed, unimplemented paired benchmark); evidence-sensitive revision of advice in six dialogues | Paired no-withdrawal condition; revise-and-keep-the-revision | Artifact-level propagation; executable verification |
| Build systems and lineage tools [MOKHOV-BSALC] [MACKE-NBSAFETY] [DVC-PIPELINES] | Correctness and minimality; stale-cell detection; selective invalidation | The formal definitions of stale and unnecessary re-execution | LLM agents inferring the dependencies |

## 3.3 What was not found

- A published benchmark that combines all of: an executable workflow whose artifacts include data, analysis code, statistics, a figure and prose; a correction to its input evidence; two-sided scoring of required updates and protected artifacts; matched no-correction controls; and deterministic hidden verification. Each element has at least a partial precedent in Table 3.2; the combination was not found.
- An agent-level measurement of how often correction notices lead to updated dependent claims in the retraction literature. [TRAN-CORRECTIONREACH] frames this as a future question, and the other propagation studies code human-authored literature.
- The exact phrase "downstream epistemic corrigibility" used as a fixed term. The pieces appear separately ([TRAN-CORRECTIONREACH] and the epistemic-corrigibility preprints above).
- Any treatment of figures in correction propagation. In the research-agent benchmarks read here, figures appear as outputs judged by a model [CHEN-SCIENCEAGENTBENCH].

## 3.4 What could not be ruled out

- **Documents that were seen but could not be opened.** Several documents that look relevant were blocked or unavailable (Part 4), including a PhilArchive paper on "Warranted Downstream Correction" that a search summary described as concerning selective propagation of revisions with preservation of independent support, and a provenance-architecture preprint cited by [TRAN-CORRECTIONREACH]. Either may overlap.
- **Work after 2026-12-07,** work outside the indexed web, industry evaluations, theses and non-English work.
- **Work under other vocabulary** (Section 3.1) and documents that appear only on later pages of search results.
- **The search was not systematic.** There was no pre-registered protocol, no second searcher, and no screening log.

## 3.5 Terminology

- "Corrigibility" in the safety literature means an agent's tolerance of correction of itself or shutdown ([SOARES-CORR], [CAREY-HC], [ROGUE], [ANTH-CONST]). A benchmark in which the correction is supplied and accepted by construction does not test that disposition; it tests whether an accepted correction is applied correctly and completely.
- "Epistemic corrigibility" is in use with different meanings: capacity to carry out authorised corrections [HRUBEC-EPICORR]; an institutional property [DINLER-EPICORR]; evidence-sensitive revision of expressed judgments [LOMOV-SYCO]; a formal-epistemology notion [UCHIDA-INQUIRY]; and willingness to be corrected in virtue epistemology [NATH-EPISTEME]. "Downstream corrigibility" is used for documented reassessment of dependent claims [TRAN-CORRECTIONREACH].
- **[judgment]** The phrase "downstream epistemic corrigibility" should be introduced with an explicit, operational definition (what is supplied, what must change, what must not change, how it is verified), should cite the uses above, and should not be presented as coined here. A descriptive name for the measured behaviour, such as correction propagation with preservation, would avoid the clash with the shutdown sense of the word.

## 3.6 What the project can and cannot say on the basis of this review

**Can say** (with the search date and scope stated): that in a bounded search on 2026-12-07 no published benchmark was found that combines the elements in Section 3.3; that the closest works are those in Table 3.2; that the propagate-and-protect scoring idea is established in knowledge editing, belief revision and manuscript editing; and that what a validated CascadeBench would add is the instantiation on executable scientific workflows with deterministic hidden tests and matched controls, if those are what it demonstrates.

**Cannot say:** that the construct, the metrics or the term are new; that "no prior work exists" or that the work is "the first"; that the search was exhaustive; that agents fail at correction propagation in general (the closest evidence, for example "roughly 30% of required cascade updates" missed by the strongest editor in [KRUTHOF-EDITPROP], concerns different tasks); or anything about results, because none exist yet.

## 3.7 Design points the sources suggest

These are suggestions arising from the sources, not requirements, and each is flagged as judgment.

1. **Fix the analysis specification in tasks whose hidden tests compare numbers.** Open-ended analysis admits several defensible results [GU-BLADE] [MIAO-GARDEN]; BixBench3 prescribes the method for that reason [KOCH-BIXBENCH3]; agents asked for a compelling result select specifications [GUNSILIUS-INFERENCE].
2. **Label required, protected and direct-target artifacts explicitly and score both sides**, as [KRUTHOF-EDITPROP] does for sentences and [ROSEN-INTERMEDIATE] proposes for artifacts, and keep consistency and correctness as separate metrics ("Cross-file agreement alone cannot establish correctness" in [LIU-DELIVERBENCH]).
3. **Use deterministic checks for numbers and plotted data; if a judge is used for prose, validate it** against humans and report agreement with a chance-aware statistic [LIU-DELIVERBENCH] [STARACE-PAPERBENCH] [MCHUGH-KAPPA].
4. **Pre-register metric-exploit gates** (identity, partial update, null, direct-target-only, hedging), as [KRUTHOF-EDITPROP] does; the specification's nop and stale-artifact detection gates are the same idea.
5. **Report results by dependency depth,** noting that [KOCH-BIXBENCH3] found lower scores with more sequential steps, and use penalised logistic regression if proportions separate [KOCH-BIXBENCH3] [KOSMIDIS-FIRTH].
6. **Treat the control arm as a negative control with a pre-set bound** [LIPSITCH-NEGCONTROLS] [LAKENS-EQUIVALENCE], and consider an optional arm with a misleading correction, which connects to the sycophancy results [SHARMA-SYCO] [BUI-THINKINBETS].
7. **Read transcripts as well as outputs** [LUO-AISCI] and keep scoring outside the agent's reach [HUANG-RHORA].


---

# Part 4. Unverified leads

Nothing above relies on these. They were seen in search listings, search summaries or reference lists, or were requested but could not be read.

**Blocked or unavailable when requested (automated access refused; not circumvented)**

- "Warranted Downstream Correction in Large Language ..." (PhilArchive record JOVBCT). A search summary described it as proposing that evidence-based revisions should spread selectively through the claims and actions that depend on them while independent support is preserved. If that description is accurate, it is conceptually close to the specification and should be read by a person before any novelty claim is made.
- Ibn Musa, "The Moral Conditions of Rational Thought: Arrogance, Prejudice, and Epistemic Corrigibility" (SSRN 7363899); "Toward a Theory of AI Epistemic Dynamics" (PhilArchive XIATAT); D. Arkema, "From static oversight to distributed corrigibility" (PhilArchive ARKFSO). All three are other uses of "corrigibility" terms seen only in search listings.
- "Retraction resistance of large language models against invalidated medical evidence: the Trojan Paper Medical Benchmark" (SSRN 7018684). A clawRxiv page with a similar title was opened but not used (an archive of unreviewed agent-assisted submissions).
- National Academies, *Reproducibility and Replicability in Science* (2019); R. D. Peng (2011) in *Science*; K. Eklund et al. (2016) in PNAS on inflated false-positive rates in fMRI software. The publisher or PMC pages refused access and Europe PMC returned no full text.
- Hanley and Lippman-Hand (1983, JAMA) and Eypasch et al. (1995, BMJ) on confidence limits when no events are observed; both sites returned a bot challenge. The standard binomial treatments for zero events are in [stats:Agresti & Coull 1998] and [stats:Brown, Cai & DasGupta 2001].
- JMIR 2026 (e88766) on retracted literature in freely available generative-AI tools (HTTP 202, no content).

**Not located or not readable**

- "REPAIR-Bench", described in a search listing as a GitHub issue (Luminous-Dynamics/symthaea, issue 13926) proposing metrics such as a stale-use rate and collateral invalidation. The page returned 404 when requested, so its content is unknown and it is treated as informal at best.
- J. Vega Esquivel (2026), "From citation to epistemic governance: A warrant-aware multi-ledger provenance architecture for agentic research", a ResearchGate preprint cited by [TRAN-CORRECTIONREACH] as proposing a provenance architecture that tracks whether descendant claims are updated after an upstream change. Not opened.
- The AGM-Bench paper itself (only the ICLR 2026 workshop abstract page was opened, [JENKINS-AGMBENCH]).
- The preprints.org version of "Correction Reach" (manuscript 202609.2209): the page rendered no text.
- "Do Claude Code and Codex p-hack?", named in a practitioner blog as a preprint; not located.

**Cited by opened documents but not opened**

- Cited in [TRAN-CORRECTIONREACH] and not opened: Fu and Schneider's later work on unreliability propagation (2024), Avenell et al. (2019; 2024), Kataoka et al. (2022), Graña Possamai et al. (2025), Usman and Balke (2024), Addepalli et al. (2022). The full text of Hsiao and Schneider was not reachable; only its abstract was read, through Europe PMC ([HSIAO-RETRACTED-USE]).
- Classical sources cited through secondary texts: Alchourron, Gardenfors and Makinson (1985) via [HANSSON-SEP]; Doyle (1979), "A Truth Maintenance System" (the shorter "A Glimpse of Truth Maintenance" was read); Feldman (1979) on Make (the GNU Make manual was read instead); Gardenfors (1988).
- Large attachments not opened: the 91 MB code and data bundle of [HRUBEC-EPICORR] and its twelve earlier studies in the appendices; supplementary files of [TRAN-CORRECTIONREACH].
- Full texts beyond the targeted passages named in each entry: PaperBench, CORE-Bench, ScienceAgentBench, MLE-bench, DeliverBench, EditPropBench, and the knowledge-editing papers. Abstract-level entries (the majority) should not be quoted for their detailed results without reading the paper.
- Other 2026 neighbours seen as abstracts only and not used: TestEvo-Bench (arXiv 2607.02469), "Serving a Revisable World" (arXiv 2610.01160), "After the Fix: Transfer of Corrected Agent Experience" (arXiv 2609.34603).

**Statements from search summaries that were deliberately not used.** Several search summaries gave numbers (for example about LLM processing of abstracts or retracted papers in training corpora). None was opened at its source and none is in this note.


---

# Appendix A. Search log

All queries were issued on 2026-12-07 through a general web-search tool (standard mode unless marked ext). Queries are shown as typed. Some contain the names of third-party authors, used to locate a specific known paper; none contains the project name, a team member's name, a local path or a repository URL. 

**Topic 1: knowledge editing, belief revision, update propagation**

- ripple effects of knowledge editing language models benchmark related facts update
- multi-hop questions knowledge editing consistency after edit language models
- knowledge editing side effects unrelated knowledge collateral damage specificity benchmark
- belief revision language models rational update fundamental problems model editing
- propagating injected knowledge language models inference implications of new facts
- (ext) knowledge editing language models survey 2026 evaluation ripple propagation limitations
- AGM-Bench do large language models revise beliefs rationally minimal change AGM postulates
- Doyle truth maintenance system dependency-directed backtracking justification retract belief propagate AI memo
- LongMemEval benchmarking chat assistants long-term interactive memory knowledge updates
- ripple effect software maintenance change impact analysis survey

**Topic 2: benchmarks for research and scientific-workflow agents**

- benchmark AI agents replicate machine learning research papers rubric grading PaperBench
- benchmark agents computational reproducibility reproduce results from code and data scientific papers
- benchmark LLM agents data science tasks scientific data analysis executable evaluation ScienceAgentBench
- benchmark LLM agents bioinformatics computational biology data analysis capsules BixBench
- benchmark LLM agents detect errors in published scientific papers mistakes research
- MLE-bench machine learning engineering agents Kaggle benchmark MLAgentBench MLGym
- (ext) benchmark agents revise existing analysis after data correction update downstream results consistency
- SciCode benchmark research coding scientific problems DiscoveryBench BLADE data-driven discovery analysis decisions
- LAB-Bench language agent biology benchmark protocols sequences experimental design
- AstaBench scientific research agents suite benchmark; EXP-Bench AI research experiments from papers benchmark
- SUPER benchmark set up and execute tasks from research repositories agents
- LLM agents scientific workflow management systems Nextflow Snakemake Galaxy bioinformatics pipeline generation benchmark evaluation

**Topic 3: workflow dependency, provenance, reproducibility, retraction and correction propagation**

- (ext) "correction reach" retractions corrections scientific literature downstream citing papers
- DeliverBench benchmarking AI agents multi-stage professional projects upstream error propagates downstream
- retracted papers continue to be cited after retraction citation contexts awareness of retraction
- retracted randomized trials included in systematic reviews meta-analyses impact of retraction on pooled estimates
- Build Systems à la Carte minimality correctness dependency tracking rebuilder scheduler
- notebook stale cells fine-grained lineage dependency tracking safer interactions NBSafety
- large-scale study computational reproducibility research code execution failed Dataverse R scripts
- Jupyter notebooks reproducibility biomedical publications re-executed results same
- misidentified cell lines contaminate scientific literature papers using HeLa contaminated lines propagate
- annotation error propagation public sequence databases misannotation transitive inference error spreads
- Snakemake workflow management system reproducible scalable data analysis dependency graph rerun only changed
- targets R package Make-like pipeline toolkit reproducibility skips up-to-date targets
- language models retracted papers knowledge do LLMs flag retracted articles when asked scientific references
- Crossref Retraction Watch database open retraction data update notices metadata machine-readable
- keystone framework knowledge maintenance scientific digital libraries unreliable cited papers Fu Schneider
- Hsiao Schneider "Continued use of retracted papers" temporal trends citations awareness of retractions citation contexts biomedicine arXiv
- Herndon Ash Pollin does high public debt consistently stifle economic growth critique of Reinhart and Rogoff spreadsheet error
- Why and where: a characterization of data provenance Buneman Khanna Tan ICDT 2001 pdf
- Vega Esquivel "warrant-aware" multi-ledger provenance architecture agentic research citation to epistemic governance

**Topic 4: corrigibility, epistemic corrigibility, sycophancy, self-correction, side effects, over-editing**

- (ext) "epistemic corrigibility"
- "downstream corrigibility" LLM scholarly communication
- Corrigibility Soares Fallenstein Yudkowsky Armstrong AAAI workshop shutdown utility indifference
- human control definitions and algorithms corrigibility shutdown instructability Carey Everitt
- model-written evaluations corrigibility language models willing to be shut down or have goals changed
- (ext) corrigibility language model agents evaluation 2026 correctable by humans accept correction
- towards understanding sycophancy in language models Sharma; are you sure challenging LLMs FlipFlop experiment
- large language models cannot self-correct reasoning yet; when can LLMs actually correct their own mistakes survey
- penalizing side effects relative reachability attainable utility preservation conservative agency low impact
- concrete problems in AI safety avoiding negative side effects reward hacking; AI safety gridworlds
- (ext) coding agents over-editing unnecessary changes minimal diff scope creep unrequested modifications evaluation
- LLMs cannot find reasoning errors but can correct them given the error location
- Hrubec "Epistemic Corrigibility in Adaptive Agents" synthetic experiments correction capacity dependence protective mechanisms Zenodo
- Claude's constitution Anthropic corrigible broadly safe human oversight
- (ext) "epistemic corrigibility" correction capacity agents information sources change willingness versus ability to apply correction
- (ext) "downstream epistemic corrigibility"

**Topic 5: reward hacking, specification gaming, test tampering, fabrication**

- AI scientist agent evaluation fabricated results hallucinated experimental outcomes p-hacking automated research
- monitoring reasoning models misbehavior reward hacking coding tasks chain of thought obfuscation
- natural emergent misalignment from reward hacking production reinforcement learning coding environments
- (ext) research agents data fabrication selective reporting statistical analysis agents p-hacking benchmark 2026
- defining and characterizing reward hacking proxy reward formal; specification gaming examples list
- hardcoding test cases special-casing coding agents detection benchmark reward hack detection code environments
- "Do Claude Code and Codex p-hack" statistical analysis coding agents

**Topic 6: pilot methodology**

- pilot studies should not be used to estimate effect size for sample size calculation of definitive trial
- CONSORT 2010 statement extension to randomised pilot and feasibility trials
- rule of three upper confidence bound zero events "if nothing goes wrong, is everything all right"
- probability of adverse events that have not yet occurred statistical reminder upper confidence limit zero numerator 3/n
- Eypasch Lefering Kum Troidl probability of adverse events that have not yet occurred BMJ 1995 rule of three
- Firth penalized likelihood logistic regression separation small sample bias reduction Heinze Schemper
- LLM-as-a-judge reliability agreement with humans position bias judging MT-Bench; rubric-based evaluation judge validation
- interrater reliability kappa statistic McHugh interpretation limitations; Krippendorff alpha
- Eldridge defining feasibility and pilot studies in preparation for randomised controlled trials conceptual framework PLOS ONE 2016
- negative controls a tool for detecting confounding and bias in observational studies Lipsitch Tchetgen Cohen Epidemiology 2010

**Near-neighbour and novelty searches**

- (ext) benchmark LLM agents stale artifacts after upstream change workflow dependent files must be updated unchanged files preserved
- (ext) LLM agents mid-task correction user feedback revise earlier steps benchmark consistency of dependent outputs
- error propagation multi-step LLM agent pipelines upstream error compounding downstream evaluation scientific workflow
- (ext) benchmark agents data correction invalid measurements rerun analysis update report figures statistics synthetic experiment executable hidden tests
- (ext) LLM agents revise analysis after retraction of underlying study update dependent conclusions benchmark retraction-aware research agent
- (ext) LLM agent benchmark cascading updates co-evolution code documentation tests consistency after change which files must also change
- (ext) agents incremental recomputation invalidation dependent results after input data revision erratum benchmark scientific analysis LLM
- (ext) evaluating whether language model agents propagate a correction to all dependent documents and leave unrelated documents unchanged

Total: 82 queries.

# Appendix B. Reading-depth tally and access problems

**Entries by reading depth** (159 entries): full 1, partial 42, abstract 116.

- *full* means the article text was read apart from references and supplements. *partial* means the abstract plus the passages named in the entry, found by reading sections or searching the text. *abstract* means only the abstract or repository record. Most *abstract* entries are well-known papers cited for a single point; they should be read before being relied on for details.
- The sources of this note are the entries above. In addition, some documents were opened and not used (they are not entries): see Part 4.

**Fetch records.** 264 download attempts were made through the fetch script (some sources have two records, an abstract page and a PDF, or an XML text and a metadata record). HTTP status counts: 200: 227, 202: 1, 403: 28, 404: 2, 500: 6. Records with a status other than 200 are listed here by slug and are not cited: arkema-rec (403), consort-pilot-a (403), consort-pilot-b (403), doyle77 (404), eklund16 (403), eklund16-x (500), eypasch95 (403), eypasch95-bmj (403), eypasch95-x (500), horbach17 (403), hsiao21 (403), hsiao21-x (500), ibnmusa-ssrn (403), jama-rule3 (403), jmir-retract (202), jov-warranted-pdf (403), jov-warranted-rec (403), keystone-x (500), lakens17 (403), lipsitch10 (403), lipsitch10-x (500), mchugh12 (403), nap-repro (403), peng11 (403), peng11-x (500), philarchive-xiatat (403), pmc5779280 (403), repair-issue (404), samuel24 (403), sandve13 (403), schnoes09 (403), selfcorr-citations (403), seqnet22 (403), sim19 (403), snakemake21 (403), trisovic22 (403), vitality (403).

# Appendix C. Rebuilding and checking this note

Everything under `.scratch/lit/` is gitignored scratch. To rebuild and re-check from the saved downloads (no network needed):

```
source scripts/env.sh
python3 -I .scratch/lit/tools/build.py --check      # quotes, numbers, slugs, duplicates
python3 -I .scratch/lit/tools/build.py              # writes .scratch/lit/out/
python3 -I .scratch/lit/tools/assemble.py           # writes docs/research/related_work.{md,bib}
```

Layout: `entries/*.txt` hold the bibliography entries (one block per source, with the slug of the downloaded copy); `parts/*.md` hold the prose parts; `dl/<slug>/` holds each download with `fetch.json` (URL, final URL, HTTP status, bytes, SHA-256, UTC time), the raw file and `text.txt`; `lists/*.tsv` are the fetch lists; `tools/` holds the scripts.
