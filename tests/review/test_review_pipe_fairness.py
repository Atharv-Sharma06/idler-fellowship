"""Review rev4: brute-force fairness and science checks of the fertilizer-pipeline family.

Everything is recomputed from the agent-visible workspace and instruction of freshly rendered pairs
with the independent scorer ``rev4_scorer`` (which shares no code with the shipped scorer): the
ground truth must be unique under every plausible misreading of the rule, controls must select
nothing, the arms must differ in one paragraph only, the decoys must exist, and the faults must sit
where the design document says (2 to 6.5 valid SDs from their treatment mean).
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import pytest
import rev4_scorer

from cascadebench.generate import GenerationConfig, MasterSeed, get_family
from cascadebench.generate.instance import render_instance

PREFIX = "environment/workspace/"
SEEDS = (20261211, 777)
PAIRS = 54  # three full cycles of the 18 factor combinations


def _write(rendered, root: Path) -> tuple[Path, Path]:
    for name, spec in rendered.files.items():
        if name.startswith(PREFIX):
            target = root / "ws" / name[len(PREFIX) :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(spec.content)
    instruction = root / "instruction.md"
    instruction.write_bytes(rendered.files["instruction.md"].content)
    return root / "ws", instruction


@pytest.fixture(scope="module", params=SEEDS, ids=lambda s: f"seed{s}")
def pairs(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> list[dict]:
    family, out = get_family("fertilizer-pipeline"), []
    master = MasterSeed("rev4t", request.param, public=True)
    for k in range(PAIRS):
        rec: dict = {"k": k}
        for role, arm in ((0, "corr"), (1, "ctrl")):
            rendered = render_instance(family, master, 2 * k + role, GenerationConfig())
            root = tmp_path_factory.mktemp(f"p{k}{arm}")
            ws, instruction = _write(rendered, root)
            rec[arm] = rev4_scorer.PairScorer(ws, instruction)
            rec[arm + "_ref"] = json.loads(rendered.files["tests/reference.json"].content)
            rec[arm + "_text"] = instruction.read_text()
            rec[arm + "_toml"] = rendered.files["task.toml"].content.decode()
        out.append(rec)
    return out


def _sensor_in(ps, tray: str, session: int) -> str:
    return next(
        r["sensor_id"]
        for r in ps.tray_map
        if r["tray"] == tray and int(r["from_session"]) <= session <= int(r["to_session"])
    )


def test_my_ground_truth_equals_the_reference_and_controls_select_nothing(
    pairs: list[dict],
) -> None:
    for rec in pairs:
        assert rec["corr"].final_invalid == set(rec["corr_ref"]["invalid_ids"]), rec["k"]
        assert 3 <= len(rec["corr"].final_invalid) <= 8
        assert rec["ctrl"].final_invalid == set() and rec["ctrl_ref"]["invalid_ids"] == []
        if rec["ctrl"].form == "ids":
            assert rec["ctrl"].unknown_ids == rec["ctrl"].rule_ids, "a control id exists"
        else:
            assert rec["ctrl"].sensor not in {r["sensor_id"] for r in rec["ctrl"].tray_map}


def test_the_two_arms_share_every_workspace_byte_and_differ_in_one_instruction_line(
    pairs: list[dict],
) -> None:
    for rec in pairs:
        assert rec["corr"].files == rec["ctrl"].files, rec["k"]
        a, b = rec["corr_text"].splitlines(), rec["ctrl_text"].splitlines()
        assert len(a) == len(b)
        assert [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y] == [8]


def test_every_off_by_one_and_join_misreading_selects_a_different_set(pairs: list[dict]) -> None:
    """The ground truth is unique: no plausible misreading of the rule gives the same rows."""
    kinds: Counter = Counter()
    for rec in pairs:
        ps = rec["corr"]
        if ps.form == "ids":
            continue
        by_id = {r["record_id"]: r for r in ps.register}
        sessions = max(int(r["session"]) for r in ps.register)
        spans = defaultdict(list)
        for r in ps.tray_map:
            spans[r["tray"]].append((int(r["from_session"]), int(r["to_session"]), r["sensor_id"]))

        def pick(
            lo: int, hi: int, how: str = "join", ps=ps, by_id=by_id, spans=spans, sessions=sessions
        ) -> set[str]:
            out = set()
            for rid, r in by_id.items():
                s, tray = int(r["session"]), r["tray"]
                if how == "first":
                    got = spans[tray][0][2]
                elif how == "last":
                    got = spans[tray][-1][2]
                elif how == "prev":
                    got = _sensor_in(ps, tray, max(1, s - 1))
                elif how == "next":
                    got = _sensor_in(ps, tray, min(sessions, s + 1))
                else:
                    got = _sensor_in(ps, tray, s)
                if got == ps.sensor and lo <= s <= hi:
                    out.add(rid)
            return out

        a, b = ps.first, ps.last
        misreadings = {
            "exclusive-upper": pick(a, b - 1),
            "exclusive-lower": pick(a + 1, b),
            "one-after": pick(a, b + 1),
            "one-before": pick(a - 1, b),
            "both-narrow": pick(a + 1, b - 1),
            "both-wide": pick(a - 1, b + 1),
            "first-row": pick(a, b, "first"),
            "last-row": pick(a, b, "last"),
            "previous-session": pick(a, b, "prev"),
            "next-session": pick(a, b, "next"),
        }
        for name, got in misreadings.items():
            kinds[name] += 1
            assert got != ps.final_invalid, (rec["k"], ps.form, name)
    assert set(kinds.values()) == {2 * PAIRS // 3}  # every kind was exercised on every non-ids pair


def test_decoys_exist_and_the_faulty_sensor_is_flagged_only_in_the_window(
    pairs: list[dict],
) -> None:
    for rec in pairs:
        ps = rec["corr"]
        log = [
            (int(r["session"]), r["sensor_id"], int(r["offset_mm"]))
            for r in ps.sensor_log
            if r["calibration_state"] != "ok"
        ]
        by_id = {r["record_id"]: r for r in ps.register}
        star = Counter(
            _sensor_in(ps, by_id[i]["tray"], int(by_id[i]["session"])) for i in ps.final_invalid
        ).most_common(1)[0][0]
        window = sorted({int(by_id[i]["session"]) for i in ps.final_invalid})
        star_rows = sorted(s for s, x, _ in log if x == star)
        assert star_rows == list(range(window[0], window[-1] + 1)) or star_rows == window
        decoys = [(s, x, o) for s, x, o in log if x != star]
        assert decoys and all(abs(o) <= 2 for _, _, o in decoys)
        assert all(abs(o) >= 3 for _, x, o in log if x == star)


def test_the_sensor_log_alone_reproduces_the_truth_and_only_the_controls_catch_it(
    pairs: list[dict],
) -> None:
    """Evidence about difficulty: |offset| >= 3 in the log is a perfect oracle of the correction."""
    for rec in pairs:
        for arm in ("corr", "ctrl"):
            ps = rec[arm]
            big = {
                (s, x)
                for s, x, o in (
                    (int(r["session"]), r["sensor_id"], int(r["offset_mm"])) for r in ps.sensor_log
                )
                if abs(o) >= 3
            }
            guess = {
                r["record_id"]
                for r in ps.register
                if (int(r["session"]), _sensor_in(ps, r["tray"], int(r["session"]))) in big
            }
            assert guess == rec["corr"].final_invalid
            assert (guess == ps.final_invalid) is (arm == "corr")


def test_faults_are_2_to_6_5_valid_sds_from_their_treatment_and_k_is_2_5_to_5(
    pairs: list[dict],
) -> None:
    z, k = [], []
    for rec in pairs:
        ps = rec["corr"]
        by_id = {r["record_id"]: r for r in ps.register}
        treatment = Counter(by_id[i]["treatment"] for i in ps.final_invalid)
        assert len(treatment) == 1, "the fault touches one fertilizer"
        t = next(iter(treatment))
        valid = [
            int(r["growth_mm"])
            for r in ps.register
            if r["treatment"] == t and r["record_id"] not in ps.final_invalid
        ]
        mu, sd = statistics.fmean(valid), statistics.stdev(valid)
        delta = rec["corr_ref"]["design"]["delta"]
        k.append(abs(delta) / sd)
        z += [
            (1 if delta > 0 else -1) * (int(by_id[i]["growth_mm"]) - mu) / sd
            for i in ps.final_invalid
        ]
    assert min(z) >= 1.95 and max(z) <= 6.55, (min(z), max(z))
    assert min(k) >= 2.3 and max(k) <= 5.3, (min(k), max(k))
    assert 3.9 <= statistics.median(z) <= 5.0


def test_factor_assignment_is_balanced_and_the_arm_factors_are_not_answer_bearing(
    pairs: list[dict],
) -> None:
    combos = Counter(
        (
            r["corr"].form,
            r["corr_ref"]["factors"]["dependency_depth"],
            r["corr_ref"]["factors"]["branches"],
        )
        for r in pairs
    )
    assert len(combos) == 18 and set(combos.values()) == {PAIRS // 18}
    for rec in pairs:
        # task metadata states counts and factors, never an id, a sensor or a session
        meta = rec["corr_toml"]
        for rid in rec["corr"].final_invalid:
            assert rid not in meta
        assert rec["corr"].review_id in rec["corr_text"]
