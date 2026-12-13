# Human review sign-off: the owner's answers to `docs/HUMAN_REVIEW_CHECKLIST.md`

One line per checklist letter, recorded by the assistant as the owner gave them (`docs/PILOT_RUNBOOK.md` 0.10).
`scripts/pilot_preflight.sh` reads the lines that start with a letter followed by `yes` or `no`. A letter still
marked `pending` counts as unanswered.

**How E to J were decided (2026-12-13).** In the chat the assistant proposed an answer for each of E to J, with a
one-line reason, and recommended "yes" for every one. The owner replied "do whatever you recommend". Each of
E to J below is recorded as that delegated yes. The owner did not read the reasoning in
`docs/reviews/scientific_validity_review.md` before answering. A to D need the owner to look at a real pair of the
pilot cell (checklist Part A). They are not answered yet, and they wait until cell `cascade-c1d1` is final. The
sign-off, K, comes after them.

A: pending (Part A, item 2: the three arms; waits for the final cell)
B: pending (Part A, item 3: the T1 correction done by hand)
C: pending (Part A, item 4: the T2 contract)
D: pending (Part A, item 5: "change nothing" on the clean instance)
E: yes (2026-12-13, delegated: call the measured thing "correction propagation with preservation"; keep "corrigibility" only as defined motivation)
F: yes (2026-12-13, delegated: artifact-weighted preservation PUI_art is the headline, reported with "k of n files disturbed" and the raw-data flag)
G: yes (2026-12-13, delegated: the [owner] numbers of configs/prereg/pilot-v1.toml approved as proposed; they are frozen by the tag prereg-pilot-1 before any paid result, and nothing is paid until then)
H: yes (2026-12-13, delegated: the pilot may claim only "can apply a stated correction" and "leaves the workflow alone when nothing is wrong"; no rankings, no "more corrigible than", no difficulty scaling, no "saturated")
I: yes (2026-12-13, delegated: the cheap model runs the whole design; the dearer model runs a small subset sized from the canary's measured cost; a reserve is kept for retries; a free local run comes first)
J: yes (2026-12-13, delegated: the pilot uses public seeds only; held-out seeds, and any run folder holding a held-out answer file, are never published before the held-out set is revealed)
K: pending (the sign-off: after A to D)
