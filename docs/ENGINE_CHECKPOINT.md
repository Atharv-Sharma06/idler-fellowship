CHECKPOINT-TEMPLATES-FROZEN-CANDIDATE /home/atharv/projects/CascadeBench/.scratch/engine/checkpoint/tasks/c1d1-15-54c4892f

(repository-relative: `.scratch/engine/checkpoint/tasks/c1d1-15-54c4892f`; the same pair's control is
`c1d1-16-54c4892f` and its clean instance `c1d1-17-54c4892f`; the whole pool is
`.scratch/engine/checkpoint/` with 54 instances = 18 pairs, indices 0 to 53, family `cascade-c1d1`
1.0.0, master seed label `engine-checkpoint`, value 20261210, public.)

Written 2026-12-08 when the first complete `instruction.md` and `FORMATS.md` of C1D1 at T1 existed.
An independent author should read only generated task files, and only what an agent could see:
`instruction.md` and `environment/workspace/**`. Everything under `tests/` and `solution/` is
hidden from the agent and must not be read.

What is stable (a change needs a new checkpoint and is announced here):

- the workspace file names and formats of fertilizer-pipeline 1.0.0 (register, tray map, sensor log,
  configuration, generated tables, figure, metadata, claim-line documents, branch B);
- the claim ids and their sentence grammar (table of `FORMATS.md` R5), the no-claim zone word list
  (R6) and the tolerances (R3);
- the structure of `instruction.md`: title, task, `**Quality review QA-nnn**`, the review statement
  (the only block that differs between the three instances of a pair), the audit paragraph, the
  protocol paragraph, the recording paragraph, the pointer to `FORMATS.md`, the scripts paragraph,
  the file list;
- the three review forms (`ids`, `rule`, `join`) and their statement texts, the control statement
  (a sensor or ids the experiment never used) and the clean statement (nothing to invalidate);
- the section ids of `FORMATS.md` (R1 to R11) and the `task.toml` metadata keys.

What may still change before the freeze (wording only, no format): the exact sentences of some
`FORMATS.md` paragraphs, the figure paragraph's tolerated placements, the numeric ranges of the
data generator, and the decoys in `data/sensor_log.csv` (one window session logged `ok`, one
session outside the window logged high with fine readings: the log is not an oracle).

Changes since the checkpoint (added after the engine's tests and Docker trials; nothing else changed):

- `.scratch/engine/checkpoint/` is untouched. The same 54 instances (same family version, master seed
  label and indices) were generated again into `.scratch/engine/checkpoint-2/` with the final text. In all
  54 task directories `instruction.md` and every workspace file are **byte-identical** to the checkpoint,
  except `environment/workspace/FORMATS.md`, which differs in two lines:
  1. R2 (the register): the sentences are in the order "Keep every row. Never delete a row and never change
     any other value of a row (...). Mark an invalid reading `valid=false`. The set of rows with
     `valid=false` must be exactly ..." (they come from the correction's published edit rules; the text of
     each rule is unchanged);
  2. R4 (`metadata.json`): "(for example `QA-005`)" became "(the letters QA, a hyphen and digits)", because
     the example was a real review id (invariant I-2: an id appears only in the instruction).
- Neither change alters a format, a grammar, a tolerance or a vocabulary list.
- `.scratch/engine/checkpoint-2/` was regenerated once more on the final bytes of the engine (after
  requirement R-4 added the hidden file `tests/tolerances.json`, which no agent sees) and compared with
  the previous `checkpoint-2` and with `checkpoint/`: every agent-visible file is byte-identical to the
  previous `checkpoint-2` in all 54 task directories, and `FORMATS.md` is the only file that differs from
  `checkpoint/` (54 of 54).
