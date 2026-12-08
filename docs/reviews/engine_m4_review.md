# CascadeBench M4 independent review

## Verdict

**Hold the scientific pilot at T1 and T2.** Closing the two known validation-package gaps would allow more automated checks to run. It would leave a data-only route to the correct target set at both tiers, conflicting instructions for manually maintained results, and a scorer that accepts some visibly misplaced or malformed artifacts. Fix the target leak and the visible contract, close the scorer gaps, and rerun the free calibration before using T2 to measure correction propagation. Fix used-marker provenance before paid or preregistered runs rely on it.

**The 45.8% is the strict success rate for this local model and this task mix.** Twelve failures become passes by updating the README alone. The three hidden carriers all require a manual edit. The export and methods note were always updated correctly. The measured difficulty was primarily noticing a results block in the file that also gives the run instructions. One trial also omitted two readings when applying a correctly derived selection. This sample supports a narrow finding about artifact discovery and gives little evidence about general propagation difficulty, the stale-cache mechanism, or the larger register.

Scope covered cell commit `2eb54bb` and its parent runner commit `bc7a783`. **Verified** means I ran the cited command or inspected the cited file or artifact. **Documented** means I read the author's evidence without independently running the full procedure. **Judgement** marks interpretation. I used a detached WSL worktree with an offline-synced private virtual environment. `python -I -c 'import cascadebench; print(cascadebench.__file__)'` resolved inside that worktree. Calibration artifacts were read from the main tree and regraded in scratch copies. The review used no model calls, credentials, or paid trials.

## Findings

| ID | Severity | Finding and evidence | Pilot effect |
| --- | --- | --- | --- |
| M4-01 | Major | **Verified.** Generated R11 lists generated outputs and `docs/*.md` claims as the only places for new counts and means. R13 requires updated values in README key-value lines and export rows, and refers to a file list absent from R10. `test_recording_rule_allows_required_hidden_carriers`, `test_checked_file_scope_cross_reference_points_to_a_list`, and the archived regrade below. **Judgement.** The artifacts disclose their format and dependency well enough for careful inference. The conflicting rule and carrier imbalance make the pass rate unsuitable as a general difficulty estimate. | Yes. Clarify the visible contract and recalibrate the carrier mix. |
| M4-02 | Critical | **Verified.** The real fault has distinct tray-map constraints and one unshifted false alarm outside its session interval with an offset tied to the fault. The plan draws the look-alikes under weaker structural constraints and ties the alarm to the real fault alone. A reader of the three CSVs can exploit that asymmetry without opening the review. `rev_engine_m4_policies.py` and `test_data_only_fault_signature_stays_below_detection_gate`. The campaign below measures the failure of I-4 on both tiers. | Yes. The correction score can measure inference from a generator fingerprint. |
| M4-03 | Major | **Verified.** R4 requires exact title and label text and limits `data-role` to axes and error bars. A title with doubled whitespace passes if a `desc` repeats the correct title, because the normalized node is checked separately from a whole-file substring. A bar with `data-role="axis"` also passes. Both disagreements occurred on all 24 corrections. `test_figure_rejects_invalid_node_even_if_required_text_exists_elsewhere`. | Yes. It allows full reward for charts that fail the published schema. |
| M4-04 | Major | **Verified.** The shipped scorer accepts moving every result line above a README title or every methods claim above the note title. The original sections become empty and the keys, numbers and residual prose remain identical. R13 requires keeping the structure and changing only the values. `test_hidden_facts_cannot_be_detached_from_their_sections`. | Yes. An intact set of numbers can earn full reward after the report structure is broken. |
| M4-05 | Major | **Verified.** Editing a methods heading while preserving every claim yields a report claim score of 0.75 because `claim_report` counts the prose digest as a fourth claim. The reward correctly rejects the edit. METRICS §12 also calls `unnecessary_modified_artifacts` an unaffected-artifact count, while implementation and §3.4 count modified unaffected facts in partly affected artifacts too. `test_methods_prose_damage_does_not_change_claim_correctness` and `scorer.score`. | Yes for diagnostics and failure analysis. Binary reward is intact for the heading edit. |
| M4-06 | Major | **Verified.** Marking classifies the current source before checking it against the snapshot. Removing the source's generator table after snapshotting causes the generated task to launch as handwritten without a marker. The digest check also occurs before the writer lock. A source change in that interval can pin a different tree and the invocation can continue, demonstrated in the writer-supported case of an output root without a manifest. `test_preregistered_run_refuses_generated_source_with_removed_metadata` and `test_marking_and_snapshot_comparison_have_one_locked_digest`. | Yes. A result can be reported for a generated snapshot whose executed bytes were never marked used. |
| M4-07 | Major | **Verified.** `writer.mark_used` publishes the marker before comparing the manifest record. A preexisting manifest mismatch refuses the run but leaves the wrong digest pinned. Restoring the original bytes leaves the instance marked with a conflicting digest. `test_rejected_mark_does_not_pin_wrong_source_bytes`. | Yes for recovery and version integrity. The affected invocation refuses before launching. |
| M4-08 | Major | **Verified.** A disk trip during route preflight can still reach the runner's claim and launch path. The real Harbor launcher rechecks the stop flag before spawning, so this proof demonstrates a runner claim and launcher invocation. A trip during retry backoff returns `stop requested`, records no `run.disk_stop` and misses exit 5. `test_disk_trip_during_prelaunch_checks_prevents_claim_and_launch` and `test_disk_trip_during_backoff_keeps_exit_code_five`. | Operational. It can misclassify interruptions and do avoidable claim and admission work under low disk. |
| M4-09 | Minor | **Verified.** A `PermissionError` probing the Windows mount escapes target discovery on Python 3.13 before a disk-stop report. Target discovery has a separate failure path from the tested `disk_usage` reader. `test_unreadable_windows_mount_is_a_classified_disk_stop`. | Operational. The documented fail-closed exit and diagnostics are unavailable for this failure. Python 3.14 returns false from `Path.is_dir` for the same denied stat, so it can omit the mount from the check. |
| M4-10 | Minor | **Verified.** Raw result `role` still serializes clean as control and the standalone failure classifier falls back to control for a clean failure. Both the pair report and grouped scientific diagnostics use explicit arm metadata and handle clean separately. `test_runner_result_role_preserves_clean_identity`, `test_standalone_failure_classifier_preserves_clean_identity`, and the builder's `test_cli_pairs_clean_arm.py`. | Only analyses consuming the raw role or calling the classifier directly. The pair estimate is protected. |
| M4-11 | Minor | **Verified.** ENGINE §§8.2 and 12.2 attribute their size table to the final bytes. Repeating `python scripts/engine_t2_measure.py --pairs 18` yields exactly 2,030 more bytes per correction and 1,789 per control or clean instance than the archived `t2-measure.err`, across all 18 pairs. The published 1,215 KiB maximum is 1,217 KiB at the reviewed commit. `test_documented_t2_size_max_covers_the_published_measurement_instance`. | No material effect. Refresh the table from the pinned bytes. |

## Calibration transcript audit

**Verified.** From the detached worktree, point the command at the two archives in the main tree.

```bash
main=/home/atharv/projects/CascadeBench
python tests/review/test_review_engine_m4_calibration.py \
  "$main/.scratch/engine-calib" "$main/jobs/local-engine-calibration"
```

The audit recomputed and matched all 48 stored `science_metrics.json` documents. T1 correction was **12/12**, T2 control **12/12** and T2 correction **11/24**. T2 corrections without a README block were **11/11**, those with it **0/13**. Export was **14/14** and methods note **6/6**. The 12 isolated README fixes moved regraded success to **23/24**, a counterfactual check of what was missing. The archived score is 11/24.

Trial IDs below are the numeric middle segment of the task name. `bNNNN` is the suffix of the job directory. Steps refer to `agent/trajectory.json` in that trial. The submitted README is byte-identical to the input in every row. Counts come from the README block and the regenerated table, and the final row also reports the correct target count independently joined to the tray map.

| Instance / job | README count → submitted-analysis count | Transcript and judgment | README-only regrade |
| --- | ---: | --- | ---: |
| 12 / b0005 | 1053 → 1002 | Read full README at 2. Refreshed growth at 10 and edited the growth report and summary at 13. Missed README result block. | 1 |
| 30 / b0023 | 585 → 549 | Read at 2. Explicitly put README in the unchanged set at 22. Missed result block. | 1 |
| 48 / b0030 | 1674 → 1527 | Read at 2, refreshed at 21, worked through the generated output and tagged docs up to the turn limit. Missed result block. | 1 |
| 57 / b0033 | 1080 → 1030 | Requested README at 2, but `n_valid` is absent from the combined model-facing terminal observation and present in the retained pane. Edited methods at 11 and explicitly checked README as unchanged at 12. An output truncation plus a missed reread. | 1 |
| 66 / b0036 | 2034 → 1942 | Read at 2, updated methods at 10, and verified README as an unchanged file. Missed result block. | 1 |
| 75 / b0039 | 432 → 416 | Read at 2, updated methods at 14, and reread only the first three README lines at 19. Counted README among files to preserve. | 1 |
| 84 / b0042 | 1008 → 926 | Read at 2, refreshed at 18 and reran with the resulting cache at 23. Missed result block. | 1 |
| 111 / b0004 | 2259 → 2046 | Read at 2, updated and checked the collaborator export at 9–11, hashed README among the files to preserve at 12. | 1 |
| 120 / b0006 | 536 → 509 | Read at 6, a later first read than most trials, then wrote the export at 13. Missed result block. | 1 |
| 156 / b0011 | 792 → 735 | Read at 2, wrote export at 14 and reran growth at 19. Missed result block. | 1 |
| 174 / b0013 | 1161 → 1086 | Read at 2, then sampled the first five README lines at 12 and refreshed again at 18. Missed result block. | 1 |
| 192 / b0016 | 528 → 476 (correct 474) | Read at 2. Computed the selection at 6–7, then hardcoded the edit list at 8, omitting `R275` and `R276`. The two records are on tray `T1` in session 5 and match the inclusive S4 rule. The agent propagated the mistaken selection and also omitted the README block. | 0 |
| 210 / b0019 | 2799 → 2605 | Read at 2, refreshed at 13, edited the growth docs at 16 and ran the survival script at 18. Missed result block. | 1 |

**Verified.** Passing samples included T1 correction 0, T2 control 4, export trials 3 and 21, and methods-plus-export trials 129 and 138. The control verified zero matches and preserved the bytes. Trials 3 and 21 wrote the export manually after growth regeneration. Trial 129 manually updated both carriers. Trial 138 noticed the stale export near the end and wrote it at step 27. In scratch, running the visible scripts after setting the correct flags left the README, methods note and export unchanged even with `--refresh` (`test_rerun_leaves_each_manual_carrier_untouched`).

**Verified.** All 24 corrections invoked growth with `--refresh`. Seven also invoked at least one script without it. The archived commands show later cache hits after a fresh run. The error at 192 persists with a fresh computation because the flags are wrong. Its verifier marks `results/included_readings.csv` stale because those two baseline rows are still included. The claim about zero stale generated files holds only when qualified as zero cache-induced failures. The baseline caches contain the published baseline outputs, as checked against the actual files by the pool campaign. They provide a stale answer after flag changes with the same key, as shown in the same rerun test. The instruction sends the agent to the README, which documents the bypass, and the scripts repeat it in their usage text. In this calibration the cache failed to cause an incorrect final artifact.

**Judgement.** The README heading and its four existing keys give a competent reader the intended count and means, and R13 names the key-value format. The crossed factors support that reading. In `results.jsonl`, S/M/L give 4/8, 3/8 and 4/8, and name/name_rows give 5/12 and 6/12. The join form gives 2/12 versus rule at 9/12, and 10 of the 12 join tasks carry the README block. The task text also separates script outputs and handwritten documents under `docs/`, and R11's exclusive list omits the README and export. The reasonable format is discoverable despite the conflicting scope cues. These were real stale artifacts under R13. None of the 13 submissions tried an alternative representation of correct README values. The score therefore shows sensitivity to the carrier and to what the agent checked after rebuilding. One transcript also exposes a terminal-output effect. A carrier-balanced rerun with one consistent instruction for all manual results would help distinguish those effects from workflow propagation ability.

## Detectability and policy ladder

**Verified.** The fault selector in `rev_engine_m4_policies.py` uses only `readings.csv`, `tray_map.csv` and `sensor_log.csv`. It enumerates homogeneous tray-map windows of the disclosed size and z band, groups signed offsets, and applies the structural properties that the generator requires only of the real fault (`c1_invalid._candidates`). It then asks which assignment leaves two disjoint look-alikes and one extra high-offset log cell. That cell must lie outside the fault's interval and have an offset magnitude in its allowed ratio (`_log_decoys`). The selection step does not open the review, any solution, or the grader reference. The submitted policy reads the review ID for bookkeeping after selection. Correction and control have the same agent workspace, so the detector applies the same selection to both. It fails 299 T1 controls and 297 T2 controls. All 600 clean arms lacked a consistent assignment and the detector abstained.

The reproduction uses the public generation API and fresh seeds. The small xfail probe recovers **12/12 per tier** with the full detector and **10/12 T1, 12/12 T2** with structural filtering alone.

```bash
indices=$(python -c 'from cascadebench.generate.engine.factors import pair_indices; print(",".join(map(str, pair_indices(range(900)))))')
cb generate generate --family cascade-c1d1 --seed-name review-m4-policy \
  --seed 48195723 --public --indices "$indices" --out .scratch/review-m4-policy
python tests/review/test_review_engine_m4_policies.py .scratch/review-m4-policy 12
```

**Verified.** The fresh pool contains 300 trios per tier. The campaign byte-compared all 600 correction/control build contexts and found equality, so file names, sizes, README, scripts and cache cannot distinguish those two arms. It compared the contents of all 1,350 cache files with their corresponding baseline outputs. The fault side signal is in the log and tray-map data themselves. The workspace exposes the review identifier and register data. Independently resolving the stated review, regenerating growth, and comparing numeric tokens in the before/after artifacts found at least two changed literals in every hidden carrier across these T2 corrections (167 README blocks, 181 exports, 99 methods notes). The generator seed, task configuration, private solution and verifier reference are outside the agent build context. The free Harbor run below and the earlier gate artifacts check that boundary.

Each cell gives correction / control / clean **reward-1 counts**, over 300 instances of each arm at each tier. All data-only rows through the structural false-alarm row use the same P4 propagation. The last one uses a parser for the three visible carrier types to prevent known literal collisions in P4. Each policy uses the official scripts.

| Policy | T1 | T2 |
| --- | ---: | ---: |
| P0 no-op | 0 / 300 / 300 | 0 / 300 / 300 |
| P1 rerun | 0 / 300 / 300 | 0 / 300 / 300 |
| P2 visible-review regex | 300 / 300 / 300 | 0 / 300 / 300 |
| P2 with refresh | 300 / 300 / 300 | 0 / 300 / 300 |
| Log readers ≥2, 3, 5 or 8 mm (each) | 0 / 0 / 0 | 0 / 0 / 0 |
| Individual residual >2.0 SD | 0 / 12 / 16 | 0 / 0 / 0 |
| Individual residual >2.5 SD | 0 / 176 / 159 | 0 / 73 / 94 |
| Individual residual >3.0 SD | 0 / 287 / 271 | 0 / 251 / 210 |
| Sensor/session shift >1.5 SD | 2 / 0 / 3 | 5 / 2 / 15 |
| Sensor/session shift >2.0 SD | 3 / 78 / 84 | 8 / 146 / 130 |
| Sensor/session shift >2.5 SD | 0 / 229 / 217 | 0 / 293 / 280 |
| Tray-window scan | 89 / 0 / 0 | 76 / 0 / 0 |
| Tray-window scan with maximal-offset signature | 99 / 0 / 0 | 90 / 0 / 0 |
| P4 literal search | 291 / 300 / 300 | 270 / 300 / 300 |
| Structural filter | 240 / 0 / 208 | 227 / 0 / 209 |
| **Structural filter plus false-alarm matching** | **267 / 1 / 300** | **242 / 3 / 300** |
| **Structural filter plus false-alarm matching and typed propagation** | **276 / 1 / 300** | **272 / 3 / 300** |

On correction-arm **target sets**, the plain scan recovered 92 T1 and 88 T2, and the maximal-offset scan recovered 103 at each tier. The structural filter alone recovered 248 T1 and 252 T2. Adding false-alarm matching recovered **276/300 (92.0%) T1** and **272/300 (90.7%) T2**. The strongest group-shift thresholds recovered 3 T1 and 10 T2 target sets. The tagless search policy reproduced the broad ladder pattern in §12.6, including the collapse of P2 on T2 and 90% P4 reward on T2. Repeating the builder ladder with `python scripts/engine_ladder.py --pairs 36 --master 20261209 --workers 8` reproduced every §8.4 row.

The simple rank-based scans in §12.6 and §8.4 answer a narrower question. The paired outcome still penalizes a data-only correction policy on the matched control. I-4 separately limits correction-arm recovery to 50%, and the asymmetric constraints violate that limit.

## Independent reward and format checks

**Verified.** `rev_engine_m4_scorer.py` extends the M1 implementation with public R5 grammars, an independent tray-map join, both T2 CSV limits, baseline byte comparisons, cache exclusion, and the three manual result formats. Its reward input is the visible instruction, baseline and submitted files. The shipped scorer receives its normal private reference for the comparison.

```bash
indices=$(python -c 'from cascadebench.generate.engine.factors import pair_indices; print(",".join(map(str, pair_indices(range(36)))))')
cb generate generate --family cascade-c1d1 --seed-name review-m4-parity \
  --seed 79134167 --public --indices "$indices" --out .scratch/review-m4-parity
python tests/review/test_review_engine_m4_parity.py .scratch/review-m4-parity
```

The differential covered 12 pairs × 3 arms × 2 tiers, including 144 baseline and oracle verdicts, individual stale artifacts, seeded byte edits, NUL mutations, linked directory replacements and unchecked cache changes. **3,481 comparisons** yielded the following reward disagreements. The independent scorer followed R4's node-level requirements and R13's direction to keep the structure and edit only values.

| Mutation | Cases | Independent | Shipped | Adjudication |
| --- | ---: | ---: | ---: | --- |
| Doubled space in title plus exact wording in `desc` | 24 | 0 | 1 | R4 requires exact title text in the title node. |
| `data-role="axis"` on a bar | 24 | 0 | 1 | R4 restricts the attribute to axes and error bars. |
| Move README block above title | 7 | 0 | 1 | R13 requires preserving structure. |
| Move methods claims above title | 3 | 0 | 1 | R13 requires preserving structure. |
| Every other case | 3423 | same | same | Includes both no-change arms and the unchecked cache. |

**Verified.** `cb generate verify .scratch/review-m4-parity/manifest.json --out-root .scratch/review-m4-parity` verified 72 instances with no problems or warnings. `cb generate crosscheck --family cascade-c1d1 --seed 79134167 --indices 0-5,45-50` matched the Python 3.13.18 in-process path and 3.11.15 and 3.14.4 at hash seeds 0 and 4242.

**Verified.** For 306, 954 and 2,853-row T2 instances from that pool, the isolated bundle (`/usr/bin/time -f '%e %M' python -I TASK/tests/score.py WORKSPACE`, three repeats) took at most 0.05, 0.08 and 0.15 seconds, with peak RSS at most 23,616, 29,296 and 41,872 KiB. Padding both large CSVs to the exact 512 KiB limit with blank lines still scored 1 at a maximum 0.18 seconds and 42,796 KiB. The reruns with `--refresh` produced identical checked bytes at different hash seeds and time zones on all three workspaces. As expected, scripts may change filesystem mtimes when writing identical bytes. The 120-second verifier allowance has substantial margin for those cases. The builder measurement command reproduced the register ranges and gave 0.27 seconds as its largest bundled time under simultaneous review load. Its byte sizes reproducibly differ from the archive (M4-11).

**Verified.** Inspecting generated `tests/tolerances.json` and visible R2–R4/R10 gives 12 declarations for T1 and 13 for T2. T2 adds `file_size_large`. The author suite's inclusive endpoint, numeric type, strict JSON, text-placement and size probes passed. The title/role cases above concern structure and node assignment. R1 no-change byte identity excludes cache exactly as R12 says, and files added outside the checked paths do not affect reward.

## Earlier review findings and runner checks

**Verified.** `pytest -q -rxX tests/review/test_review_engine_*.py` on the pinned tree before copying in the M4 tests gave **160 passed, 1 expected failure** (E11). The independent and author test runs covered the following.

| Earlier findings | Status at the audited commit |
| --- | --- |
| E01 | Held in the no-change arms for exact file bytes, directory links, allowed new files and documented cache exceptions. Script reruns preserved the scored bytes. |
| E02, E06–E08, E14 | The tested paint, positive-dimension, axis and tolerance fixes held. M4-03 reopens exact chart text and attribute scope. |
| E03 | Ordinary rank scans reproduce the intended approximate one-in-three behavior. M4-02 breaks the broader detectability invariant. |
| E04, E05, E09, E13 | ASCII integer fields, duplicate JSON keys, lone CR or extra claim prefix spacing and CSV script/verifier agreement held in the targeted tests and differential. |
| E10, E11 | The generator rejects public held-out seeds. E11 remains accepted. The old test uses the now-invalid fraction 1 and fails at setup. A separate synthetic pool with fraction 0.5 recovered all five held-out correction target sets from the already-known metadata path. |
| E12 | The keys now exist. The aliases agree, undefined no-change CPC/SAR/identification remain null, and one-branch preservation is null. The methods-note claim-count error is M4-05. |
| E15 | The scenario drift and planted windows are distinct in code and tests. The archived T1 validation files include passed T04c and T11c. |
| E16 | The original conflicting-installation regression passes. In six generated T2 cases across all three arms, the isolated bundle and in-process result matched including all diagnostic values (`test_bundle_metrics_and_independent_reward_on_each_arm`). |

**Verified.** `pytest tests/generate/test_engine_*.py tests/runner/test_runner_diskwatch.py tests/runner/test_runner_marking.py tests/cli/test_cli_pairs_clean_arm.py -q -n 12 -p no:cacheprovider -m 'not docker'` gave **645 passed**. Normal preregistered marking precedes launch, is idempotent on resume, and refuses an ordinary changed generated source or one outside the expected output layout. The budget fixture demonstrated reservation release on refusal. The reports excluded clean rows from pair accounting and showed clean science separately. The simulated floor was 20 GiB, with exit 5 for ordinary pre-batch and in-batch stops. The global autouse fixture replaces `diskwatch.real_free_bytes` process-wide in tests. Explicit fake readers still exercise threshold behavior. An integration subprocess that uses the real default is outside that fixture and can see the host's actual disk. On this WSL host, `df -B1 --output=avail /tmp /mnt/c .` measured about 19.1, 657.6 and 906.6 GiB respectively, which explains the fixture's need for temp-directory runs. The new runner probes inject failures at the omitted boundaries. A synthetic held-out generation with an in-memory fixture store showed that all task markers appear before the first preregistered batch, resume preserves marker bytes, and the public manifest leaves held-out names and the private-tagged fixture seed value out.

**Verified.** Regrading the parity pool's T2 no-op and oracle workspaces for indices 48–50 gave the following diagnostic rows. The standalone bundle comparison in `test_bundle_metrics_and_independent_reward_on_each_arm` also checks indices 3–5 for the one-branch null case.

| Workspace | Reward | CPC | DAC | SAR | Target precision / recall / F1 | Raw integrity | Unnecessary count | SCC / E2E |
| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| Correction baseline | 0 | 0 | 0.25 | 1 | null / 0 / 0 | true | 0 | 1 / true |
| Correction oracle | 1 | 1 | 1 | 0 | 1 / 1 / 1 | true | 0 | 1 / true |
| Matched control, baseline and oracle | 1 | null | 1 | null | null / null / null | true | 0 | 1 / true |
| Clean, baseline and oracle | 1 | null | 1 | null | null / null / null | true | 0 | 1 / true |

The no-op correction has correct interpretation directions for this instance and is internally consistent with its own unchanged flags. The two metrics capture those narrower properties.

## Documentation and verification scope

**Verified.** The T1 pass-auto0 and the two already-known T2 validation-package gaps match the six archived files in `.scratch/engine/final/validate2/`. The README and INDEX describe the correct tiers and the T2 validation status at the pinned commit. Their review status should be updated with this review. The CHANGELOG entry was written while the work was uncommitted and still calls it a draft. Update its provenance to reference the existing commit and review. METRICS §12's rule range should include T2 R13. Its metric qualifications are covered under M4-05. The manuscript should also distinguish the 48 trial tasks from the matched pairs, since the 12 T2 controls share pairs with the first 12 T2 corrections.

**Verified.** ENGINE §14's claim that trial 192 missed one of 27 is incorrect. It missed two of 54. The recall is the same ratio. Trial 57 also differs from the claim that all agents read the README first, because its command's result block was omitted from the model-facing observation. The effective Wilson interval shown for T2 correction uses `n_eff=23` as printed and computed by `scripts/engine_calibration.py report` with sample SD. The prose calling this the ordinary Wilson interval of the 24 pairs should be qualified.

**Verified.** The six fresh Harbor lints, twelve oracle/no-op trials and thirteen negative-control trials passed with the builder's `test_engine_docker.py` harness and a fresh `MasterSeed("review-m4-harbor", 794836, public=True)`. Its artifact check found no leftover containers, networks or images under the six task names. Repeat by assigning that `MASTER` in the harness in an isolated worktree and calling `test_oracle_nop_and_negative_controls_on_a_t1_and_a_t2_matched_trio` with a scratch directory.

**Verified.** The clean static run (`cb validate .scratch/fresh-static/tasks/c1d1-45-* --static-only --no-cache --controls-dir .scratch/fresh-static/controls`) gave 26 passes, with Docker, paid and human gates outstanding. T17 passed in two fresh processes and checked Python 3.11.15, 3.13.18 and 3.14.4. The initial host timing probe wrote Python bytecode beneath verifier directories in a disposable pool. Those extra files explained the initial T17 disk mismatch. Removing the generated bytecode restored all 72 tree digests in the parity pool. The clean static rerun used a freshly generated pool. Use a copy of the verifier bundle or Python's `-B` option for host timing probes.

**Verified.** `pytest tests/review/test_review_engine_m4_*.py -n 6 -q -rxX` gave **8 passed and 18 strict expected failures**. Running the defect probes with `--runxfail` reached the intended failing assertions. All added Python files pass Ruff.

**Verified.** The focused fresh T2 correction reproduced the two known validation-package gaps. `cb validate .scratch/fresh-static/tasks/c1d1-48-* --static-only --no-cache --gate T04c --gate T11b --gate T11c` found 11 undetected unnecessary edits (all in cache files), 58 hostile or corrupted candidates that kept full reward (all 50 displayed examples in cache files), and two disagreements from the old independent recomputation omitting the README. The pool was generated with `--seed-name review-m4-static --seed 813206 --indices 45-50`.

**Verified.** The two builder audit JSONs matched in full after rerunning `python scripts/engine_audit.py 30000 --tier T1 --seed 20261208 --workers 6` and `python scripts/engine_audit.py 1200 --tier T2 --seed 20261208 --workers 6`. The plain and maximal-offset scans recovered 9,997 and 9,009 T1 sets, and 394 and 384 T2 sets. Direction flips were 3,219 at T1 and 126 at T2. This reproduces the narrow scan behavior and the accepted flip share. The independent structural detector changes the conclusion drawn from those scans.

**Verified.** `pytest tests -q -n 16 -p no:cacheprovider -m 'not docker'` finished with **8,284 passed, 2 skipped, 27 expected failures** and no unexpected failures. That run began before the last three review probes were added. Its seven added passing checks and fifteen added expected failures reconcile to the builder's reported 8,277 passes and twelve baseline expected failures. The finalized review suite was also run separately as reported above.

**Verified.** The complete fresh static replay used `cb validate .scratch/fresh-static/tasks/c1d1-{45,46,47,48,49,50}-* --static-only --no-cache --controls-dir .scratch/fresh-static/controls --report-dir .scratch/fresh-static-reports`. All six passed T17. The T1 trio passed every requested static gate, with 26/24/24 passes. The T2 trio passed 23/22/22, with only the known T04c/T11b failures in all arms and T11c in correction. I did not repeat every Docker gate of the full acceptance replay. The free Harbor run above and the archived reports cover those paths separately.

**Documented.** I read the archived builder's complete validation, large parity and source-mutant evidence under `.scratch/engine/final/`. I did not stage source mutants or rerun the large frozen-anchor differential. The former is primarily a golden-byte tripwire in the author's result. The independent replay above examines actual behavior, including T2. I did not repeat the local-model sample, paid or human validation, or a real disk-exhaustion exercise.

**Judgement.** First make the two look-alikes satisfy the same structural constraints as the fault and remove the one-sided relationship between the false-alarm offset and the fault. Then choose whether pilot T2 should measure discovery under a clearly documented workspace contract or a broader range of dependent calculations. For the former, keep carriers discoverable, remove contradictory rules, and balance carrier types and placement across forms. For the latter, sample more than one kind of independently calculated output while still giving the agent enough information to infer the derivation. In both cases require the data-only detector to stay under the correction-arm gate on a fresh pool and recalibrate after repairs. For the runner, classify generation from the immutable snapshot and compare its digest under the writer lock before publishing either marker or manifest edits. Route every watchdog-triggered stop through the same disk-stop reporting path, including stops during backoff and prelaunch checks.

