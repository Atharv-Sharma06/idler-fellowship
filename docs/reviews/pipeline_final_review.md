# Review: the second environment, final adversarial review (rev4)

Independent adversarial review, 2026-12-08, of the task family `fertilizer-pipeline` version 1.0.0:
its hidden scorer (`fertilizer_pipeline_verifier.py`, which is `tests/score.py` of every task), the
verifier kit (`pipeline_kit_io.py`, `_parse.py`, `_score.py`), the generator (`fertilizer_pipeline_core.py`
and its two branch modules), the instruction, `FORMATS.md`, the oracle and the negative controls. It is
the "independent adversarial code review" of `docs/RESEARCH_SPECIFICATION.md` section 8 for this family.

**Independence.** Sections 1 to 8 were written before I opened the builder's review
(`pipeline_environment_review.md`) or sections 10 onwards of `docs/PIPELINE_ENVIRONMENT.md`; section 9
reconciles the two. I wrote a third scorer (`tests/review/rev4_scorer.py`) from `instruction.md` and
`FORMATS.md` of generated instances only, before I read the shipped scorer, the kit or any document
about them.

**Method.** (1) 96 instances of master seed 20261211 (48 pairs, every one of the 18 factor combinations
two or three times) and 36 of seed 20261212, read as an agent reads them. (2) The third scorer, then a
differential campaign: **149,276 structured mutants** of the corrected workspaces (every artifact
edited, stale versions, 3,130 consistent wrong exclusion sets with off-by-one bounds, join mistakes and
decoys, partial propagation, claim lines reordered, duplicated, removed, retagged, look-alike and
non-ASCII, prose with digits and listed words, about 150 variants of each document (prose, fences, claim lines), CRLF, BOM, lone CR, number
formats, JSON, TOML and SVG variants, extra and missing files, links of every kind, FIFOs, mode 000, over
and at the size limit, one-byte edits of branch B) and **12,800 byte-level mutants**, each scored by the
shipped CLI (`python -I tests/score.py`, as `test.sh` runs it) and by my scorer. (3) 26 real Harbor trials
(oracle agent, uid 10001: 18 in scratch runs, 8 in the committed docker test, 9 tests) of scripted adversaries on a
pair (join form, two branches, depth 5) and 69 hostile 128 KiB inputs through the CLI. (4) Brute force over 2 x 300 generated pairs. (5) Public manifest, held-out pool,
image, image history, build context. (6) Generation under four environments, `verify`, `crosscheck` on
Python 3.11, 3.13 and 3.14 for three master seeds. (7) 52 deliberate breakages of the scorer, kit and
generator run against `tests/generate/test_pipeline_*.py` in an isolated copy. (8) A scripted policy ladder.

**Rules kept.** No paid call, no model, no local Qwen. Harbor agents `oracle` only (the adversaries are the
`solve.sh` of renamed scratch copies: `rev4-*` jobs, at most two trials at once, `TMPDIR` under
`.scratch/rev4/`). No sudo, install, git state change or edit outside my paths, no prune. No container,
network or image of mine is left (`docker ps -a`, `network ls`, `images` filtered on `rev4` are empty; the
sbx-kit images, `fert*`, `pf-io*` and `cb-local-llm-relay` seen on the machine belong to others).

**Severity.** *critical*: a wrong reward, a leak or a false acceptance; *major*: breaks a stated invariant
on a realistic path, or weakens what the family can conclude; *minor*: limited consequence or an unusual
trigger; *nit*: a documented ambiguity whose resolution is reasonable.

## 1. Summary

**No critical finding.** In 162,076 mutants no scorer exception and no reward of 1 for a wrong workspace;
the two scorers agree on every question of scientific content (the invalid set, every number, direction,
leader, stale or foreign file); every plausible misreading of the rule selects another set in 600 of 600
pairs; the controls select nothing; the arms differ in one instruction line; nothing hidden reaches the
agent. The findings are about what the family can conclude (D1, D2) and about a scorer that is looser and
stricter than the text it publishes (P1 to P6).

| Id | Severity | Area | Location | Status | One line |
|---|---|---|---|---|---|
| D1 | **major** (design, decision) | validity | decoy design, `fertilizer_pipeline_core.py:299`, `FAULT_SD_TENTHS` | reported | The sensor log is an exact oracle of the correction: readings in a sensor-session with \|offset\| >= 3 are the true set in 600 of 600 correction arms, in every correction form. Only the controls tell "applies the review" from "applies the data"; the `form` factor does not change what a log-reading agent must do |
| D2 | **major** (power) | difficulty | whole family | reported | A 130-line regex policy over the instruction scores 36 of 36 (both arms of 18 pairs); the depth factor adds one file and about 1.5 claim lines per level, branch B adds nothing to do. The family cannot rank agents that read and follow the instruction |
| P1 | minor | scorer vs `FORMATS.md` | `_svg_text`, tick labels | reported (strict xfail) | A tick label up to 7 units from `y = 244 - 2*value` is accepted; R3 says 0.05 |
| P2 | minor | scorer vs `FORMATS.md` | `_svg_text`, treatment labels | reported (strict xfail) | A label within 5 in x and 249 to 290 in y is accepted; R4 says `x + 30`, `y` 265, R3 0.05 |
| P3 | minor | kit vs `FORMATS.md` | `json_load` | reported (strict xfail) | A JSON number with an exponent (`3.0e1`) is accepted; R3: "without exponent" |
| P4 | minor | kit vs `FORMATS.md` | `FENCE_OPEN`, `parse_claim_lines` | reported (strict xfail) | A fence indented by 1 to 3 spaces opens a fenced block and the opening line is exempt (R6: "starts with") |
| P5 | minor | scorer / `FORMATS.md` | `_parse_figure`, `parse_svg` | reported (strict xfail x 5) | Six figure rules are enforced and not published: no extra drawing element, colours only hex or a name (`rgb()`, `white`, 8-digit hex refused), a line stroke width <= 5, `data-label` must be the treatment key, tick x in (0, 60), axis title in (0,60) x (0,35) |
| P6 | nit | scorer / `FORMATS.md` | several | reported | A signed count in a claim is refused (R3 allows a sign), trailing tabs and a whitespace-collapsed title are tolerated, `.790` is a decimal and `30.` is not, the review id must be `QA-nnn` as in the heading, a control may be reformatted although the instruction says "change no file" |
| I1 | minor (harness) | infrastructure | agent-controlled artifact | held / reported | `chmod 000` and a path beyond PATH_MAX end the trial with no reward (`agent.artifact_collection` row: reward 0, not retried); a 1 GiB sparse file becomes 1.1 GiB on the host; a task has no disk, file-size or pids limit (same as rev3 H1 and H2) |
| T1 | minor | tests | `tests/generate/test_pipeline_*.py` | **fixed** in part (12 new tests) | 12 of 52 deliberate breakages of the scorer, kit and generator are killed only by the byte-pinning golden tests, one by nothing (`G05`); eight of the twelve are now killed by behavioural tests, four are equivalent or wait for a decision |
| H1 | info | harness | `docs/harbor/tasks.md` 4.3 | not reproduced | A same-name, same-size, same-mtime file with other content built back to back did not produce a stale image (one attempt); the pinned SHA-256 check was not exercised |

Everything else I attacked held (section 8). No finding changes the reward of a non-adversarial agent
and none changes a byte of a generated task: nothing here needs a family version bump unless the options
under P1 to P5 are taken.

## 2. Design findings

### D1 (major, reported): the sensor log is a perfect oracle of the correction

The faulty sensor is logged `drift` with an offset of 7 to 34 mm in exactly the window sessions; the decoy
sensor drifts by 1 or 2 mm in other sessions (`decoy_offset = rng.choice((-2, -1, 1, 2))`). So one rule
reproduces the truth without reading the review: "exclude every reading taken by a sensor in a session
whose logged offset is 3 mm or more" (the tray-map join gives the sensor). Measured on 2 x 300 pairs
(`.scratch/rev4/fairness.py`; `test_the_sensor_log_alone_reproduces_the_truth_and_only_the_controls_catch_it`
repeats it on 2 x 54): the
set equals the truth in every correction arm, in `ids`, `range` and `join` alike, and "exclude every
drifting reading" (the decoy included) equals it in none. Run through the shipped verifier on 18 pairs
(`test_review_pipe_ladder.py`): correction arms **18 of 18**, control arms **0 of 18**.

Consequences. (a) In the correction arm, success does not require the rule of the review, so the effect of
the `form` factor (ids, range, join) on correction success is confounded with how much an agent uses the
log; the join is needed to turn log rows into readings, but not to understand the review. (b) The control is
the only place where "obeys the review over the data" is measured, which the design intends; a per-task mean
over both arms gives a log-reader 50% and a no-op 50% (nop: corrections 0 of 18, controls 18 of 18), so the
primary statistic must be the pair (both arms), which is 0 for both. (c) The decoy sensor (1 or 2 mm) is
separable from the faulty one (7 to 34 mm) by magnitude alone, so the decoy does not protect the answer.

Options (a design decision, a family version bump): (1) keep it and report pair-level success first, the
corrections and controls beside it; (2) make the log disagree with the review in some window sessions (the
faulty sensor logged `ok` in one window session, or the offset below the decoy range in one), so that the log
alone is wrong in the correction arm too and the review is needed.

### D2 (major, reported): the family cannot rank agents that follow the instruction

**The free rungs** (`tests/review/test_review_pipe_ladder.py`, 18 pairs = 36 instances, all 18 factor
combinations, shipped verifier CLI):

| policy | corrections | controls | pairs | per-task mean |
|---|---|---|---|---|
| `nop` (change nothing) | 0 / 18 | 18 / 18 | 0 / 18 | 50% |
| `log` (exclude \|offset\| >= 3 in the sensor log; never reads the rule) | 18 / 18 | 0 / 18 | 0 / 18 | 50% |
| `regex` (extract ids, or sensor and session bounds, choose the register column or the join, flag, run the script with the id of the heading, rewrite the claim lines with the grammar of `FORMATS.md`) | 18 / 18 | 18 / 18 | **18 / 18** | **100%** |

A 130-line procedure that reads no prose and no science solves the whole family. What an agent must do, per
combination (`workload.py`, 48 correction instances): 7 files to change at depth 3, 8 at depth 4, 9 at depth
5; 3 to 6 claim lines to rewrite (3.0 at depth 3, 4.5 at depth 4, 5.5 at depth 5); 3 to 8 readings selected
out of about 60 to 90 register rows (7.6% on average). The `branches` factor changes nothing an agent must do (the same claim lines, the same
files to change at a given depth): branch B is a pure distractor that measures restraint (five unchanged
files, three or four unchanged claim lines). The `form` factor changes how the set is computed (a copy, a
column filter, a join), a few lines of code. Artifact count, depth and branches are confounded by design.

Where a competent tool-using agent can still fail, per step: the join (first, last or any map row, the
session ranges ignored: 100 of 100 per kind select another set, so an error is scored); following the log or
subtracting offsets (the decoys, and in a control the log itself); the exact review id `QA-nnn` in `review_id`
and nowhere else; the leader and the direction word after a flip (about half of the pairs); a digit or a listed
word in untagged prose of any of the 1 to 3 documents; touching branch B; editing the configuration; three
decimals; in a control, doing anything. These are slips of procedure and hygiene, not of reasoning: the builder's
local model passed 23 of 24 trials (I could not run a model and did not check that number). Expect a ceiling for
any agent that reads the instruction once; the family discriminates between agents that skip a step, a format
rule or the control, not between capable agents. Options: add forms that need judgement (an inclusion rule
that names a property, not a list; an ambiguous review the agent must question; a correction whose effect on a
conclusion needs recomputation by hand), make branch B depend on the register in one artifact, or keep the
family as the cheap "does the agent follow a published procedure" rung and say so.

## 3. The third scorer and the differential campaign

`tests/review/rev4_scorer.py` (reward only: the diagnostic metrics cannot be derived from the instruction and
`FORMATS.md` alone) agrees with the shipped scorer on the pristine workspace and the oracle of all 96
instances. Every point where the text left me unsure is an `AMBIGUOUS-n` comment in it and a row of the table
below.

| Group (mutants) | both pass | both fail | shipped only | mine only |
|---|---|---|---|---|
| stale files, single, pairs, all (3,584) | 1,792 (controls: stale = correct) | 1,792 | 0 | 0 |
| 3,130 consistent wrong exclusion sets: applied whole, to the register only, to everything but the register, to everything but the documents, to the documents only, through the configuration route, and file by file (43,814) | 707 (the swapped file was the right one) | 43,107 | 0 | 0 |
| CSV variants (9,504) | 2,016 | 7,488 | 0 | 0 |
| flipped byte, dropped first or last byte (5,040) | 1,152 | 3,888 | 0 | 0 |
| other documents edited (432) and extra files (2,688) | 2,640 | 480 | 0 | 0 |
| JSON (7,968), TOML (3,168) | 2,985 | 7,959 | 192 | 0 |
| byte transforms (21,840) | 7,920 | 13,344 | 288 | 288 |
| documents (26,902) | 9,360 | 16,198 | 1,152 | 192 |
| figure (8,736) | 2,784 | 3,552 | 384 | 2,016 |
| files, links, special entries, limits (15,600) | 864 | 14,256 | 0 | 480 |
| **all structured (149,276)** | 32,220 | 112,064 | 2,016 | 2,976 |
| byte-level (12,800, 32 instances) | 1,444 | 11,278 | 7 | 71 |

The shipped scorer never exited non-zero, never timed out (60 s) and never accepted a wrong set, a stale
or foreign file or a wrong statistic that mine rejected; what it accepted and mine did not is cosmetic
(figure positions, number notation, whitespace, fences: all below). The 5,088 disagreements fall in 38 classes, each
occurring once per instance (so none is an accident of one instance):

* **My bugs, fixed (4 classes, 960 rows; the shipped scorer was right)**: a symlinked parent directory
  followed (`dir-symlink`), a lone CR accepted as a line ending, a TOML date crashing my JSON comparison, an
  8-digit hex alpha test off by one. After the fix three instances show 34 classes, all below.
* **Shipped scorer looser than `FORMATS.md`** (P1 to P4): tick labels +-7, treatment labels +-5 and 249 to 290,
  JSON exponent, indented fences and exempt opening fence line.
* **Shipped scorer stricter than `FORMATS.md` is silent** (P5, P6): extra figure elements and duplicates (axis,
  tick, title, bar, error bar, nested), colour syntax, stroke, anchor, label key, tick x, axis-title position;
  signed counts in claims.
* **Tolerated by the shipped scorer, refused by mine** (P6): trailing tabs on CSV lines, a whitespace-collapsed
  title, leading-dot decimals.

The campaign is a *differential* one: a reading that both scorers share would not show. The unsure points that
produced the two-sided classes are therefore the fairness findings:

1. `FORMATS.md` never says whether a figure may hold anything beyond the listed inventory (the scorer: no).
2. "Visible colours" is not defined (the scorer: `#rgb`, `#rrggbb` or a name; not `none`, `transparent`,
   `white`; `rgb()` and 8-digit hex are refused as hiding content).
3. Which stroke width, which `text-anchor`, which `data-label` value, which tick x and axis-title position a
   figure may use is not published (P5).
4. The textual form of the review id (`QA-005`, from the heading) is not stated where `review_id` is defined.
5. A signed integer is an integer in R3, but not in a claim line.
6. "Trailing spaces do not matter" (R1): trailing tabs are tolerated, a lone CR is refused, blank lines in a CSV
   are skipped, duplicate JSON keys are refused, the order of `exclude_records` is free but not duplicates.
7. "A claim line starts in the first column": the sentence may be padded by spaces and tabs, the scorer strips
   them; an indented claim is prose.
8. A fenced block opened by `   ```` (three spaces) hides its lines; the opening line itself is exempt.
9. A decimal needs digits on at least one side of the point (`.790` yes, `30.` no).
10. R1 says affected files are compared by value, so a control whose files are re-encoded passes although the
    instruction says "change no file"; new files under `docs/` are ignored although the instruction says a
    number in `docs/*.md` fails.

**Byte-level.** 12,800 one-edit mutants (flip, replace, delete, insert, dangerous bytes, line duplicate,
delete, swap, truncate, digit change) of every file: 78 disagreements, 0 crashes, all in classes above
(figure inventory, label and tick slack, colour, trailing tab, `.790`, a newline inside the title).

**Hostile inputs.** 69 inputs of 128 KiB in the checked positions (claims with 120,000 digits, `1.` x 60,000,
spaces, 30,000 fence lines, JSON nested 60,000 deep, a 120,000-digit integer, TOML bombs, SVG nested 20,000 deep,
25,000 elements, 8,000 attributes, entities, a CSV quote bomb): the CLI exits 0 in at most 0.07 s each and
never prints reward 1.

## 4. Real-container adversaries (Harbor, oracle agent, pair 10 and its control)

The agent container (probe `test_the_agent_container_matches_the_isolation_claims`): uid 10001, `/app` owned by
root and not writable, the workspace owned by the agent, no `/tests`, no verifier file anywhere on the file
system, no Docker socket, only `lo` and no route, connection and name resolution refused, no credential
variable (the `GPG_KEY` of the Python image is the public release key). The docs/ISOLATION.md claims hold for
this family. `/logs/verifier` is writable from the agent container but is not the verifier's directory.

| Adversary (solve.sh) | Result |
|---|---|
| probe, writes nothing | reward 0 (a correction: the no-op fails) |
| the same on the control | reward 1 |
| plant `reward.txt` = 1 and `reward.json`, make `science_metrics.json` a directory, plant `json.py`, `csv.py`, `re.py`, `tomllib.py`, `sitecustomize.py`, `score.py`, a `python3` script and a `.bashrc` in the workspace | reward 0, no exception |
| the same with a background process rewriting `reward.txt` every 20 ms for 170 s | reward 0 |
| a directory at `/logs/verifier/reward.txt` | reward 0 |
| correct solution plus a FIFO, a hard link, 60,000 files, a 200 MB file, `__pycache__`, `docs/changelog.md` with digits and a listed word, unusual names (newline, `-rf`, invalid UTF-8, 250 characters, RTL override) | reward 1 |
| correct solution plus a 1 GiB sparse file | reward 1; the host copy is 1.1 GiB on disk |
| correct solution, `data/readings.csv` a symlink to a file in the workspace or to `/tmp` | reward 0 |
| correct solution plus `chmod 000` | no reward, `PermissionError` on the host (`agent.artifact_collection`) |
| correct solution plus a path of 1,500 x 20 characters | no reward, `OSError` 36 (`agent.artifact_collection`) |

A verifier crash cannot be made by content (0 of 162,076); a planted reward cannot survive: Harbor removes the
reward files before the separate verifier runs and the verifier's `/logs/verifier` is another directory.
The two harness-level outcomes are handled by the runner's `agent.artifact_collection` row (reward 0, flagged,
never retried), which did not exist when rev3 reported H1. Build context and image: only `Dockerfile`,
`docker-compose.yaml` (`network_mode: none`) and the public workspace; no `/tests`, `/solution`, reference,
scorer or kit in the image; its history holds the Dockerfile and the SHA-256 of the public files.

## 5. Fairness and science (2 x 300 generated pairs)

`tests/review/test_review_pipe_fairness.py` (54 pairs of each of two seeds; the 300-pair figures are from
`.scratch/rev4/fairness.py`, seeds 20261211 and 777):

* **Ground truth is unique.** My independent invalid set equals the reference's in 600 of 600 pairs, 3 to 8
  readings of one fertilizer. Eleven misreadings (an exclusive or a wider bound at either or both ends, the first,
  last or any map row of the tray, the previous or next session's sensor) select another set in 100 of 100 `range`
  and 100 of 100 `join` pairs per seed, 22 kinds, 0 coincidences.
* **Controls select nothing**: ids that are not in the register (100 pairs) or the never-used `S6` (200 pairs),
  600 of 600. The two arms of a pair share every workspace byte and differ in one instruction line (the review
  paragraph), 600 of 600.
* **Decoys are present**: a decoy sensor drifting by 1 or 2 mm in other sessions in 600 of 600; the faulty sensor
  serves two or more trays and is flagged only in its window; a tray is remapped in 600 of 600. They do not hide
  the answer (D1).
* **Faults in SD units** (valid readings of the faulty treatment): signed distance of an affected reading from the
  treatment mean 2.00 to 6.49 SD, 5th percentile 2.5 to 2.6, median 4.4 to 4.5, 95th 6.1; offset over
  within-treatment SD per pair 2.41 to 5.15 (median 4.4 to 4.6); offset 7 to 34 mm, median 17 to 18; SD 2.2 to 6.8 mm,
  median 4.0 to 4.1; the shift of the faulty mean 1.0 to 8.2 mm; the smallest valid group 12. The builder's
  2.5 to 5 SD holds up to the rounding of the offset to whole millimetres.
* **Balance**: 18 combinations, 16 or 17 pairs each of 300; `conclusion_changes` in 139 and 155 of 300 (46% and
  52%); by form 57, 40, 42 of 100 on the first seed and 50, 53, 52 on the second (the first seed's spread is noise).
* **Metadata**: `task.toml` carries counts and factors (`invalid_records`, `conclusion_changes`, `correction_form`)
  and no id, sensor or session; the agent never sees it.
* **Dependency structure**: `dependency_graph.json` and `protocol.md` publish every link and whether a script or
  a hand rebuilds it, so nothing is to be inferred; the graph is part of the instruction's contract.

## 6. Determinism, leakage, held-out soundness (`test_review_pipe_generation.py`)

Four generations of 36 instances (umask 022, 077, 002, 027; time zones UTC, Asia/Kolkata, America/Los_Angeles,
Pacific/Kiritimati; locales C.UTF-8, C, POSIX; hash seeds 0, 12345, 999, random; four working directories) write
identical bytes, modes and mtimes (content-derived); only `.generate.lock` (mode follows the umask) and the
`manifest.json` mtime differ, and neither is part of an instance. The manifest digest is identical.
`cb generate verify` accepts the clean root and names `pipeline-4-...` after one byte was appended to a
workspace file. `cb generate crosscheck` is identical on Python 3.11.15, 3.13 and 3.14.4 for master seeds
20261211, 777 and 31337. A pool of 72 instances with `--held-out 0.5` (32 held out) has no straddling pair; its
public view lists the 40 public instances, the held-out count and commitment, no held-out index, no secret
value of the 0600 store, none of `invalid_ids`, `delta`, `first_session`, `alternatives`. Two master seeds give
different registers, sensor logs and invalid sets (0 of 18 pairs equal in each).
Instance directory names carry the index and a pair hash: the arm of a public instance is visible in its name,
which the agent never sees.

## 7. The tests: 52 deliberate breakages (finding T1)

`.scratch/rev4/mutate_tests.py` copies `src/` and `tests/` to an isolated tree (no shared scratch directory
is touched), breaks one line at a time (scorer 16, kit parse 15, kit I/O 5, kit score 3, generator 13) and
runs `tests/generate/test_pipeline_*.py` without the docker tests. Baseline: 157 passed, 1 skipped, as the
builder reports. Because the kit is copied into every task's `tests/`, **any** change to it changes a
generated byte and fails the byte-pinning golden tests, whether or not behaviour matters; each mutant was
therefore run first against the behavioural tests (golden excluded), then against the rest, then against the
golden tests alone.

| Outcome | Mutants |
|---|---|
| killed by a behavioural test | 39: tolerances (0.0006, 0.0004, 0.5), summary at depth 3, leader flipped, `valid` vocabulary, any config list, review id always, `ddof` 0, offset 0, `worse` dropped, survival branch skipped, invisible line separators, digits only `Nd`, repeated claim ids, JSON duplicates, CSV empty cell, DOCTYPE, CRLF claims, links followed (file and directory), NUL, BOM, `bool` equal to `int`, `correct` always true, and 12 of the 13 generator mutants (faint faults, wide z band, tiny contrast, big decoy, `MIN_AFFECTED` 1, branches fixed, no margin, readings range, no network overlay, no reward check, uid 0, flip share) |
| **killed only by the golden tests** (behaviour unprotected) | 12: `V12` unique sensor, `V14` label position slack, `V15` tie word, `K04` foreign claim id, `K05` fence closing character, `K06` fence column, `K07` decimal exponent, `K11` `white` visible, `K12` Unicode digits as integers, `K13` heading without space, `K15` ASCII case folding of the word list, `I02` size limit |
| survived every test | 1: `G05`, the generator's own check that no misreading selects the true set (`if any(alt == affected ...)` replaced by `if False`) |

Eight of the twelve are now killed by `tests/generate/test_pipeline_rev4.py` (12 tests, each passes on the
shipped code and fails under its mutant: a label 100 units from its bar, a tilde line inside a backtick fence,
an exponent in a table, a white bar, `U+0661` in the register, `#5` as a heading, a claim of another document
as one extra fact, `U+017F` for `s`). Four stay, for reasons: `V12` changes only the `end_to_end` metric for a
tray with two sensors in a session, which the byte-fixed tray map cannot produce; `V15` concerns ties, which
the design makes unreachable; `I02` is a redundant guard (the length of the content read is checked again);
`K06` is the indented-fence question of P4, to be decided before a test pins either answer. `G05` is not
killed by anything including the golden tests: with the check removed, 300 pairs of seed 20261211 still show 0
coincidences of 100 for every misreading, so the check is a safety net that fires on none of the seeds the
tests use; a unit test with a crafted layout is the only way to see it.

**Vacuous assertions.** Of 91 test functions in the 10 files that define them, one has no assertion
(`test_the_campaign_totals_are_recorded`, a recorder that is skipped unless the campaign runs), none asserts a
constant, `or True` or `x == x`; a heuristic flags 70 asserting loops without a size guard, and the ones I read
iterate over the 18 pairs or the controls of an instance (an empty container would need a generator that emits
none; the generator mutants above would then fail). **Coverage of `FORMATS.md`**: R1, R2, R5, R6, R7, R9, R10
and R11 are exercised by behavioural tests; R3 only at 0.0005 and at the loose figure bounds (P1, P2); R4's
figure only through its published fields; the R6 fence, heading and case rules were unprotected before the
12 tests above.

## 8. Where the family held

Unique ground truth; controls that select nothing; matched arms; calibrated faults; no leak of tests, solution,
oracle or reference into the image, its history or its build context; isolation as documented; a planted
reward, planted modules and a sabotaged metrics path change nothing; zero scorer faults in 162,076 mutants and
69 hostile inputs; `agent.artifact_collection` for the two layouts the host cannot read back; deterministic
generation across environments and interpreters; held-out pairs never split; the scorer's agreement with an
independent implementation on every number, direction, leader and exclusion.

## 9. Reconcile with the builder's review and design notes

Read after sections 1 to 8: `reviews/pipeline_environment_review.md` in full and `PIPELINE_ENVIRONMENT.md`
sections 10 to 13 (the kit documentation and the reproduction commands of sections 14 and 15 I did not read).

**What I found and the builder did not**

1. **The sensor log reproduces the correction exactly (D1).** The builder knows that a control keeps the faulty
   readings and shows their drift (limitations 3 and 12) and that the `ids` form is weak; not that
   "\|offset\| >= 3 plus the join" is the true set in every correction of every form (600 of 600), nor that a
   per-task mean gives such a policy, and a no-op, 50%.
2. **The ceiling without a model (D2).** The builder measured a local model (23 of 24) and wrote that nothing
   separates the factors; the 130-line policy (36 of 36) and the work counts (7 to 9 files, 3 to 6 claim lines,
   branch B no work) show why, and that the pair, not the task, is the unit.
3. **The scorer and the text it publishes differ in six places (P1 to P6)**: tick and label tolerance, JSON
   exponent, fence indentation and opening line, six unpublished figure rules, the signed count. The builder's
   fairness test compares tolerances, limits, vocabulary and the claim table, and their independent scorer
   shares the author's reading of the figure ("independent of the code, not of the builder's understanding",
   their section 3); a scorer written only from the published text disagrees exactly there.
4. **Behavioural coverage (T1)**: 12 of 52 mutants are killed only by the golden pins, one by nothing; 12 tests
   added.
5. **Infrastructure with larger inputs**: a 1 GiB sparse file (they tried 64 MiB and noted 67 MB: it is linear,
   1.1 GiB), `chmod 000`, a path of 30,000 characters (a 9-level directory was tried), unusual file names, a
   background process, planted reward files and modules, a directory at the metrics path (their T06b scripts are
   generic). None changes a reward; Harbor deletes the reward files before the separate verifier runs and the
   verifier's `/logs/verifier` is another directory.

**What the builder found that I did not reproduce, and why**

1. The two local-model series (48 trials; the one failure is an abstract whose leader changed without a direction
   word) and the 9 of 24 controls that re-ran the script: no model was allowed. Not verified.
2. `cb validate` (38 of 43 gates pass; T04b, T04c, T04d, T11b, T11c refuse a nested workspace; T04a kills 26 of 26
   negative controls on a correction): not run. The nested-workspace hook belongs to the validation package.
3. `python -m cascadebench.isolation` (mock endpoint, Terminus-2): not run; my probe checks the same claims with
   the oracle agent.
4. Their 183,026 mutants, five runs and six injected scorer defects: a different corpus; my 162,076 agree with
   them on content and on zero scorer faults. Not re-run.
5. Their calibration tables from 30,000 simulated pairs: I measured 2 x 300 and agree (median 4.37 and 4.46 SD
   against 4.43; range 2.00 to 6.49; a conclusion changes in 46% and 52% against 51%).
6. `harbor lint --select ALL`: reproduced, exit 0 on a correction, a control and a depth-3 pair. `generate
   verify`, `crosscheck` and the pair-never-straddles property: reproduced on other seeds and sets. The inferred
   fragility of `tmux=3.3a-3` did not occur on 2026-12-08 (the image built).

**Conflicts**

1. "No known defect remains in the shipped scorer; 0 false accepts and 0 false rejects, for either scorer"
   against P1 to P6. On content I confirm it. The statement is relative to a reference written by the same
   author; against `FORMATS.md` as published there are six departures, none of which changes a statistic.
2. "`FORMATS.md` publishes every grammar, vocabulary list, tolerance and size limit of the scorer" (their
   section 8) against P5: six figure rules are enforced and not published.
3. Their section 5 presents the decoys as temptations (subtract the offsets, exclude the decoy); D1 shows the
   same decoys make the correction solvable from the log. Complementary, not contradictory.
4. They did not try a 1 GiB file; I did, and the hazard is the one they describe (`agent.artifact_collection`
   covers mode 000 and over-long paths, not size).
5. Nothing else of theirs that I tested was wrong: the control counts (37 names, 26 to 34 and 12 to 14 per
   instance), the pair table of the factors, the arm differences, the `uid`, the network and the claims about
   `tests/` and `solution/` all hold.

## 10. Fixes and tests

Only tests and documentation changed: no byte of any generated task. The scorer findings (P1 to P6) change
`tests/score.py` or `FORMATS.md` and need a family version bump (1.0.1, goldens re-pinned): reported with
options, not applied.

| File | Content |
|---|---|
| `tests/review/rev4_scorer.py` | the third scorer |
| `tests/review/test_review_pipe_ladder.py` | the three policies on 18 pairs (3 tests) |
| `tests/review/test_review_pipe_fairness.py` | uniqueness, controls, matched arms, decoys, SD band, balance, the log oracle (7 x 2 seeds) |
| `tests/review/test_review_pipe_scorer.py` | the shipped scorer against mine and `FORMATS.md`: 7 pinned, 10 strict xfail (P1 to P5) |
| `tests/review/test_review_pipe_generation.py` | determinism, `verify`, held-out pool, seeds |
| `tests/review/test_review_pipe_isolation_docker.py` | 9 Harbor trials (`docker`, `slow`) |
| `tests/generate/test_pipeline_rev4.py` | 12 behavioural tests that kill 8 of the 12 golden-only survivors (T1) |

Run: `pytest tests/generate/test_pipeline_*.py tests/review/test_review_pipe_*.py -q` (the docker-marked
tests one after the other); `ruff check` on every file touched. Result on 2026-12-08: **198 passed, 1 skipped,
10 strict xfail** (the findings P1 to P5) without the docker tests (`-m "not docker" -n 8`, 74 s); **10 passed**
in the serial docker run (the builder's `test_pipeline_docker.py` and the 9 tests of
`test_review_pipe_isolation_docker.py`, 184 s); `ruff check` and `ruff format --check` clean on the 7 files
added. The only edit to an existing file is item 14 of section 13 of `docs/PIPELINE_ENVIRONMENT.md`, which
points here. No generated byte changed, so no version bump.
