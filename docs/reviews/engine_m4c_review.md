# CascadeBench 1.3.0 engine review

## Verdict

**Proceed after fixes. Keep the paid T1 and T2 pilot on hold at `749cbf8`.** The single-workspace data-only checks remain below the 50% gate, and the T2 admission check leaves all three windows eligible. The new headline and export order checks correct the earlier scoring cases. A chart can still earn full reward with a missing axis or overlapping labels. Also, a matched clean CSV reveals the exact correction when read alongside either observed CSV. Fix the chart checks and verify that the three arms run in independent contexts before spending. T1 is suitable for a plumbing shakedown and, once released, for the narrowly stated procedure-following claim.

I reviewed the commits through `749cbf8` and ran the CPU checks in the existing checkout. Its later documentation commit does not change the cell generator or verifier. I used the final 1.3.0 rule text at the audited commit, and the current pilot design where it adds the clean arm. The calibration archives were read in place and only scratch copies of submissions were modified.

## Findings

| ID | Severity | Evidence | Fix |
| --- | --- | --- | --- |
| M4c-01 | Major | R4 lets an axis inherit `stroke="black" stroke-width="1e-100"`. Both verifier entry points award 1 at both tiers. At 500 × 300, librsvg 2.61.3 renders the result pixel-identically to deleting the axis. Deleting that axis removes 409 pixels from each original chart. Both publication and enforcement use a strictly positive width with no useful lower bound. | Publish and enforce a minimum effective stroke width at the minimum viewport scale. Test inherited hairlines, visible lower-bound strokes and local overrides. |
| M4c-02 | Major | R4's separate bounds checks allow both fertilizer labels to overlap. At their published positions, set their font sizes to 46 and 30. The declared spans are [84.4, 415.6] and [282, 498], both in bounds. The labels share 203 nontransparent glyph pixels in librsvg. Both tiers and both verifier entry points award 1. | Give treatment labels disjoint horizontal regions or enforce nonoverlap using the published width calculation. Include axis text, ticks and minimum viewport scaling in the legibility contract. |
| M4c-03 | Major | Solved charts with `viewBox="0,,0,,500,,300" width="250" height="150"` earn 1 at both tiers. The parser discards each comma before splitting, so repeated separators compare identically to the published four-number view box. The malformed value defeats view-box scaling in librsvg. At the allowed 250 × 150 viewport, the Fertilizer B label falls outside the picture (132 glyph pixels inside the viewport with valid syntax, zero with the mutant). | Validate SVG comma and whitespace separators before comparing the four values. Test both malformed separators and ordinary comma-separated forms. |
| M4c-04 | Minor | An axis inherits the original black stroke across 1,101 legal groups. Both tiers reject the chart even though it has the same elements and attributes that R4 permits and uses under 8 KiB of the file limit for the wrapper. The recursive inheritance walk and XML serializer impose a depth limit absent from R4. | Resolve effective attributes iteratively on the parsed tree. If there is an intended nesting limit, publish it and test its boundary. |
| M4c-05 | Minor | Reordering export rows now fails, and CSV quoting and CRLF with the original order pass. R1 still says row order does not matter without explicitly naming the R13 exception. R13's broader wording can also be read to cover linked results, whose table order remains free. The same export earns 1 after its final LF is replaced by a bare CR despite R1's LF/CRLF language. The table parser strips CR even when unpaired. | State the ordered export exception in R1, name the export explicitly in R13, and align the CSV parser and analysis readers on LF/CRLF. |
| M4c-06 | Major, conditional on cross-arm access | With the planned clean arm, the QA heading links all three prompts. Match the clean and observed registers by record ID, then take the IDs whose `growth_mm` differs. This recovered 6/6 exact sets at T1 and 6/6 at T2. The comparison can use the matched control's CSV and requires neither correction text nor private metadata. The tests reproduce answer recovery under shared access. | Require separate workspaces and fresh agent and conversation state for every attempt, and verify that context and caches cannot convey one arm's files to another. Keep matched CSVs and transcripts out of model-accessible inputs during the run. If cross-arm access is part of a deployment, generate an independently drawn clean arm instead. |
| M4c-07 | Minor | ENGINE §16.4 attributes the depth-5 change across calibrations to the headline. The pools and model trajectories changed. In 1.2.0, both correction trials with the ambiguous headline still fail after replacing the abstract alone because the README is stale. The 1.3.0 counts cannot identify a headline effect. | Report the two depth-5 counts descriptively. A causal comparison would need a paired wording ablation that keeps instances and the rest of the contract fixed. |
| M4c-08 | Minor | ENGINE §16.3 says P4 tries all three windows and pays with control failures. `p4_search` calls the visible-review parser once and returns without edits when it selects nothing. The table directly above gives 36/36 for both no-change arms at both tiers. On another 36-pair seed, T2 P4 scored 33/36 correction, 36/36 control and 36/36 clean. | Describe P4 as one review selection followed by refresh, claim updates and a search for old result literals. Report its no-change performance and interpret it as a strong T2 scripted baseline. |

The SVG pixel checks use the installed CPU renderer. The reward probes execute the shipped standalone verifier and compare its full result with the in-process scorer. Each finding has a strict expected-failure probe. For M4c-06 the expectation tests whether the gate would still hold **if both files were accessible**.

## The ten findings from 1.2.0

The 1.3.0 focused author and predecessor suites gave **93 passes**. I also copied the 1.3.0 regression tests into a scratch archive of `46e2b70` and ran them with that archive's source. **36 failed and 25 passed**. At least one targeted test failed for each predecessor finding. This exercises the prior behavior and documentation. It does not attribute all 36 failing cases to independent changes.

| Prior finding | Assessment and regression evidence |
| --- | --- |
| M4b-01 | Fixed for single-workspace admission. The earlier counterfactual witness test failed on 1.2.0 and passed on 1.3.0. The author test that rejects a rival and requires a redraw also distinguishes the revisions. |
| M4b-02 | Fixed for the old window clue in all three review forms. Forced counterfactual faults leave the same control statement in 1.3.0. The IDs, rule and join tests all fail on 1.2.0. Matched environments and non-review instruction text remain byte-equal on the tested pairs. Pair identity and clean-arm linkage are discussed below. |
| M4b-03 | Fixed. The headline names the two fertilizers and its grammar rejects the old superlative. The old revision fails the control-highest probe and the 1.3.0 claim grammar checks. An independent exact-mean recomputation agrees with the selected leader. Changing the repeated leader slot alone fails. |
| M4b-04 | Fixed for row-position enforcement. The predecessor's reversal test fails on 1.2.0. On 1.3.0 a rotated export fails while quoting and CRLF in the original order pass. M4c-05 covers the remaining R1 wording and terminator boundary. |
| M4b-05 | Fixed for the original visible inherited stroke, which the 1.2.0 check rejected. The inclusive width of 5 passes from a group, and 5.001 or 0 fails. M4c-01 and M4c-04 cover effective visibility and deep grouping. |
| M4b-06 | Fixed for the README. CRLF passes and a final unpaired CR fails. The same final-CR test fails on 1.2.0. The CSV parser remains a separate case in M4c-05. |
| M4b-07 | The original off-viewport tick labels and the undersized viewport are rejected. They passed on 1.2.0. M4c-02 shows that the published per-label spans are insufficient for visibility together. |
| M4b-08 | Fixed. The release row at the reviewed commit describes 1.3.0 and its review status. The status test fails on the 1.2.0 wording. |
| M4b-09 | Fixed. A no-change config comment makes reward 0, increases the unnecessary edit count and leaves both unaffected-value preservation fractions at 1. The old prose fails the corrected metrics test. |
| M4b-10 | The overlapping-carrier Fisher inference was withdrawn. The regression test fails against the old paragraph. The separate causal assertion about depth remains in M4c-07. |

## Blind detection, admission and arm exposure

The preceding review's detector reconstructs candidate windows from the three observed CSVs and chooses a full target set. The visible correction supplies the label for measuring hits. It never enters the blind feature matrix. The training and evaluation master seeds are disjoint. Both are reused from the prior detector campaign, and 1.3.0 produces different instances because the cell version enters seed derivation. Intervals below are pointwise 95% Wilson intervals. The best hand policy is selected after comparison.

| Campaign | Tier | Learned | Stronger regularization | Best hand policy | Observed CSVs plus the matched control statement |
| --- | --- | --- | --- | --- | --- |
| Full replay | T1 | 592/1800 (32.89%, 30.76–35.09%) | 591/1800 (32.83%, 30.70–35.04%) | 630/1800 (35.00%, 32.83–37.23%) | 615/1800 (34.17%, 32.01–36.39%) |
| Full replay | T2 | 578/1800 (32.11%, 29.99–34.30%) | 574/1800 (31.89%, 29.78–34.08%) | 626/1800 (34.78%, 32.61–37.01%) | 592/1800 (32.89%, 30.76–35.09%) |
| Fresh seeds | T1 | 106/360 (29.44%, 24.97–34.35%) | 104/360 (28.89%, 24.45–33.77%) | 142/360 (39.44%, 34.53–44.58%) | 130/360 (36.11%, 31.32–41.20%) |
| Fresh seeds | T2 | 125/360 (34.72%, 29.99–39.78%) | 118/360 (32.78%, 28.13–37.79%) | 133/360 (36.94%, 32.12–42.04%) | 131/360 (36.39%, 31.59–41.48%) |

Each full replay used 5,400 training and 1,800 evaluation plans. The fresh-seed replication used 720 and 360 per tier (master seeds 6718110503 and 6718110627). The candidate reconstruction found exactly the true set of three windows in all four evaluation pools. The matching-control column applies the old attack, which chooses the first candidate of the same count or session range. The absolute recovery rates stay below the gate. Exact recovery of a target set is necessary for strict correction reward.

D-22 makes admission a conjunction over the three counterfactual worlds. The inputs to that conjunction stay the same when the fault choice changes. It can bias which sets of windows occur, while leaving each of the three eligible within an admitted set. On **900 T2 corrections**, the first canonical candidate hit **303/900** (33.67%, interval 30.65–36.82%). Applying the admission filter gave the same choices and vetoed zero windows. As a separate check on a fresh seed and a full 18-pair T2 factor cycle, I enumerated each visible candidate set and re-flagged its rows without the alternatives hook. Independently tokenizing changed old numbers found at least two shared literals in every hidden carrier for every candidate.

The control still discloses its **pair**, through the shared QA ID and byte-identical correction and control workspaces. Its invented IDs or sensor also make empty selection possible by following R7. With the observed data fixed, the random control count or range no longer picks out the actual fault. Knowing the pair becomes consequential when the reader can also see the corresponding clean workspace (M4c-06). The designed public-seed replay is a second condition. Given the public seed and the QA number, a deterministic lookup recovered the exact set on six tested tasks across the two tiers and three forms. This requires the seed and generator or a precomputed lookup. It goes beyond the single-workspace blind detector and is consistent with the preregistration's public-seed limit. The pilot needs to check isolation and report answer retrieval under the preregistered integrity rule. The completed free calibration has no clean-arm trials.

## Calibration and interpretation

Both complete 84-trial archives replayed through their own bundled scorers. Every verifier document and reward matched. The in-process 1.3.0 scorer also matched its archive. Both runs have 12/12 T1 corrections, 36/36 T2 controls and 26/36 T2 corrections. I read the ten 1.3.0 failures against the commands, terminal observations and final artifacts, then tested repairs on scratch copies.

| 1.3.0 correction index | Transcript and artifact evidence | Result of scratch repair |
| --- | --- | --- |
| 12 | The register became three bytes after an in-place rewrite. The reconstruction from included readings guessed the missing position column. The final register was the only incorrect artifact. | Register alone flips reward to 1. |
| 39 | The agent saw the README result block during its initial read, then updated the linked growth outputs and treated the files it checked as final. Two README values remained stale. | README alone flips reward to 1. |
| 48 | The initial README read showed 2,151 valid observations. After excluding 131, the agent updated output and claim files, leaving the README count and affected mean at baseline. | README alone flips reward to 1. |
| 57 | The agent updated the export and linked report and explicitly listed the README as byte-unchanged. | README alone flips reward to 1. |
| 111 | An `awk` edit replaced the separators in 131 selected rows. The agent restored a correct register but exhausted its calls before the final regeneration and manual updates. | Each individual replacement still fails. Replacing all eight rejected descendants flips reward to 1. |
| 138 | The agent rewrote the methods file in a heredoc, changing its surrounding prose and structure. All its claim values were correct. The agent also found and repaired the README block. | Methods note alone flips reward to 1. |
| 147 | The initial README read showed its result block. The final checksum comparison treated the unchanged README as a sign of success. | README alone flips reward to 1. |
| 201 | The agent read the result block initially, excluded the right 80 rows, then verified only the refreshed and linked results in its final report. | README alone flips reward to 1. |
| 237 | The initial README read showed its result block. The agent excluded 36 rows and updated the export, abstract and linked results without revisiting the README. | README alone flips reward to 1. |
| 282 | Malformed scripts destroyed the register. A reconstruction from terminal data was first attempted from the wrong directory. The final register and five dependent artifacts differed from the oracle. | Each individual replacement still fails. Replacing all six rejected files flips reward to 1. |

I found **no scorer or instruction defect that explains an archived 1.3.0 failure**. The failures consist of six missed README blocks, two unrepaired registers, one repaired register followed by stale descendants, and one methods layout edit. All six README blocks reached the terminal observations. R13 covers them, and the files-in-scope list discloses their paths. The two 1.2.0 ambiguous-headline failures (48 and 237) each need both an abstract repair and a README repair. Neither version's single-run counts identify the effect of the headline wording or compare carrier difficulty independently of the trial mix. The 1.3.0 T2 estimate is 72.2% on this local proxy, above the preregistration's approximate 70% benchmark for evidence of local headroom.

On a fresh 36-pair-per-tier ladder, P2 scored **36/36** T1 corrections and **0/36** T2 corrections. Adding refresh gave the same pattern. P2 parses the instruction, uses the data to select rows, runs the scripts and rewrites claims. T1's complete graph makes this a documented procedure-following ceiling. It fits preregistration §6(a) as evidence of applying a stated correction on these synthetic tasks, with no inference about fault detection, scientific judgment, tier scaling or discrimination between models. P4's T2 performance further narrows the inference to finding and updating disclosed manual result files. A no-op passes the two no-change arms on the same ladder, which is why claim (b) belongs alongside the correction result and its control comparison.

## Additional verification and limits

- The independent reward check reads the public instruction and baseline files for selection and scientific expectations. I extended the previous checker with exact-decimal R4 spans and effective inherited attributes, then compared baseline, oracle, old mutations and new SVG boundary cases on nine generated tasks. The comparison agreed on all those cases. The strict defect probes separately cover the new disagreements and the semantic visibility gaps.
- I independently recomputed the R5 leader from the flagged register using exact means and checked that a changed repeated letter fails the shipped verifier. The balanced carrier predecessor test passed. I confirmed the generator and verifier agree on R13 treatment ordering, and the no-change byte checks remain intact in the tested arms.
- **43 passed and 14 strict expected failures** in the new review suite. All 14 reached their intended failing assertions when run with `--runxfail`. The review tests pass Ruff.
- The predecessor's nine runner probes passed with fake launchers and disk readings. A fresh 12-instance manifest covering both tiers and all arms verified with zero problems and warnings.
- Scope was CPU-only. I did not run Docker, Harbor, a container validation, the GPU, Ollama, a paid trial, a new model trial or the full repository suite. The active container validation is outside this review. Runtime arm isolation requires verification with the actual pilot setup.

## Reproduction

Run from `<repo>` in WSL with the project environment. The scratch directory is disposable. The commands keep generated outputs and copies under `.scratch/r3/`.

```bash
source scripts/env.sh
mkdir -p .scratch/r3
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
pytest -q -rxX -p no:cacheprovider --basetemp .scratch/r3/m4c-pytest tests/review/test_review_engine_m4c_*.py
pytest -q -p no:cacheprovider --basetemp .scratch/r3/m4b-pytest tests/generate/test_engine_m4b_fixes.py tests/generate/test_engine_tolerances.py tests/review/test_review_engine_m4b_*.py
python tests/review/test_review_engine_m4c_calibration.py --scratch .scratch/r3
python tests/review/rev_engine_m4b_detection.py --tier T1 --workers 4 --out .scratch/r3/detect-T1.json
python tests/review/rev_engine_m4b_detection.py --tier T2 --workers 5 --out .scratch/r3/detect-T2.json
python .scratch/r3/independent_detection.py --tier T1 --train 720 --eval 360 --workers 3 --out .scratch/r3/independent-T1.json
python .scratch/r3/independent_detection.py --tier T2 --train 720 --eval 360 --workers 4 --out .scratch/r3/independent-T2.json
python tests/review/test_review_engine_m4b_exchange.py --pairs 900 --workers 3
python scripts/engine_ladder.py --pairs 36 --master 6718110503 --workers 3 --out .scratch/r3/ladder.json
```

The new files are `test_review_engine_m4c_contract.py` for standalone and in-process contract probes, `test_review_engine_m4c_arms.py` for rule selection and arm exposure, `test_review_engine_m4c_parity.py` for the independent reward differential, and `test_review_engine_m4c_calibration.py` for archive replay and documentation regressions. The optional librsvg pixel comparisons used `.scratch/r3/render_probes.py and .scratch/r3/viewbox_scale.py`.

## Completion note

The reviewer's session stopped before the last two steps. The orchestrator then ran the reviewer's own prepared scripts without changing them. `.scratch/r3/final_viewbox.py` applied the final M4c-03 wording and test change. The T2 detector replay, `tests/review/rev_engine_m4b_detection.py --tier T2 --workers 5`, ran again on a clean checkout of `749cbf8` with its own environment, because the reviewer's run had stopped at 1,080 of 1,800 evaluation plans. It exited 0 after 20 minutes. `.scratch/r3/fill_detector_report.py` then wrote the T2 full-replay row of the detector table above. No finding, severity or verdict was changed.

The three helper scripts named under Reproduction are in the repository as `tests/review/rev_engine_m4c_independent_detection.py`, `tests/review/rev_engine_m4c_render_probes.py` and `tests/review/rev_engine_m4c_viewbox_scale.py`. They are the reviewer's code with two changes: the formatting that the repository's linter requires, and the view-box script importing the render module under its new name. Run them from the repository root in place of the `.scratch/r3/` paths. The pixel scripts need `librsvg-2.so.2`.
