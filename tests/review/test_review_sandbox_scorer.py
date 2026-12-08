"""Review of the sandbox kit, scorer side: candidate bytes must never become a scorer exception (docs/reviews/sandbox_review.md).

A scorer that raises writes no reward: Harbor reports ``RewardFileNotFoundError``, the runner files it
as ``infra.verifier`` (retried up to three times, excluded when unresolved).  A candidate that can
make the scorer raise therefore turns a failed attempt into an infrastructure error.  Every test
here names the finding it demonstrates (S1, S2, ...); each fails on the original kit
(``SBXREV_KIT_DIR`` = a snapshot of it) and passes on the fixed one.  No Docker, no root.
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pytest

_KIT_DIR = os.environ.get("SBXREV_KIT_DIR")
if _KIT_DIR:  # the original snapshot: import it as the top-level modules the verifier copies
    sys.path.insert(0, _KIT_DIR)
    import pipeline_sandbox as sbx  # type: ignore[no-redef]
    import pipeline_sandbox_behaviour as behaviour  # type: ignore[no-redef]
else:
    from cascadebench.generate.families import pipeline_sandbox as sbx
    from cascadebench.generate.families import pipeline_sandbox_behaviour as behaviour

EXPECTED = {"n": 9, "mean": 5.5, "sd": 1.25, "name": "x", "ok": True, "rows": [1, 2.5]}


def _result(data: bytes, path: str = "out.json") -> sbx.CandidateResult:
    base = sbx._failed_to_start("x")
    return sbx.CandidateResult(
        outcome="completed", reason="exit:0", exit_code=0, term_signal=None, started=True,
        stdout=b"", stderr=b"", stdout_truncated=False, stderr_truncated=False, stdout_size=0,
        stderr_size=0, outputs={path: data}, output_problems={}, workdir_listing=(), usage=base.usage,
    )  # fmt: skip


def _probe(**kw) -> behaviour.Probe:
    return behaviour.Probe(
        "p", {}, [], {"out.json": behaviour.flatten_facts(EXPECTED)}, abs_tol=1e-9, **kw
    )


def _doc(**overrides) -> bytes:
    return json.dumps({**EXPECTED, **overrides}).encode()


@pytest.mark.parametrize("digits", [310, 400, 4000])
@pytest.mark.parametrize("sign", ["", "-"])
def test_s1_a_huge_integer_where_a_float_is_expected_is_a_mismatch_not_a_scorer_crash(
    digits: int, sign: str
) -> None:
    """S1 (major): ``float(10**400)`` raised ``OverflowError`` inside ``compare_facts``: the scorer died."""
    data = _doc(mean=0).replace(
        b'"mean": 0', b'"mean": ' + sign.encode() + b"1" + b"0" * (digits - 1)
    )
    reason, differences = behaviour.judge(_probe(), _result(data))
    assert reason == "p/fact_mismatch/out.json/value:/mean", reason
    assert differences and differences[0].kind == "value"


def test_s1_the_record_of_a_huge_integer_stays_small() -> None:
    """The mismatch record goes to science_metrics.json: a 4000-digit number must not be copied into it."""
    data = _doc(mean=0).replace(b'"mean": 0', b'"mean": 1' + b"0" * 3999)
    _, differences = behaviour.judge(_probe(), _result(data))
    text = json.dumps([m.to_record() for m in differences])
    assert len(text) < 2000, len(text)


class _Boom(Exception):
    pass


def _bad_utf8_parser(data: bytes) -> dict:
    return {"/x": float(data.decode("utf-8").split(",")[0])}


@pytest.mark.parametrize("payload", [b"\xff\xfe", b"abc,1", b"\xc3(,1", b""])
def test_s2_a_family_parser_that_raises_something_else_is_scored_as_an_unparseable_output(
    payload: bytes,
) -> None:
    """S2 (major): only ``OutputProblem`` was caught; ``UnicodeDecodeError`` / ``ValueError`` from a CSV parser escaped ``judge``."""
    probe = behaviour.Probe(
        "q", {}, [], {"out.csv": {"/x": 1.0}}, parsers={"out.csv": _bad_utf8_parser}
    )
    reason, _ = behaviour.judge(probe, _result(payload, "out.csv"))
    assert reason.startswith("q/output_unparseable/out.csv/"), reason
    assert reason != "q/ok"


def test_s2_even_an_unforeseen_error_of_the_comparison_is_not_a_scorer_exception(
    monkeypatch,
) -> None:
    """The net is deliberate: hostile bytes reaching a kit bug end as metric 0 with a reason, not as a verifier error."""
    monkeypatch.setattr(
        behaviour, "compare_facts", lambda *a, **k: (_ for _ in ()).throw(_Boom("x"))
    )
    reason, _ = behaviour.judge(_probe(), _result(_doc()))
    assert reason == "p/output_unparseable/out.json/internal__Boom", reason


def test_s2_a_correct_output_still_scores_ok() -> None:
    assert behaviour.judge(_probe(), _result(_doc())) == ("ok", [])


def test_s3_a_member_named_like_a_count_fact_cannot_stand_in_for_a_container() -> None:
    """S3 (minor): ``{"a": {}}`` and ``{"a#object": 0}`` flattened to the same facts, so a candidate could answer the first with the second."""
    assert behaviour.flatten_facts({"a": {}}) != behaviour.flatten_facts({"a#object": 0})
    assert behaviour.flatten_facts({"a": []}) != behaviour.flatten_facts({"a#array": 0})
    expected = {"out.json": behaviour.flatten_facts({"a": {}})}
    probe = behaviour.Probe("p", {}, [], expected)
    reason, _ = behaviour.judge(probe, _result(b'{"a#object": 0}'))
    assert reason != "ok", "a scalar member named a#object was accepted for an empty object"
    assert behaviour.judge(probe, _result(b'{"a": {}}'))[0] == "ok"


def test_o1_an_expected_output_that_is_also_a_staged_file_is_refused(tmp_path: Path) -> None:
    """O1 (minor): a staged input is owned by the candidate, so it passed the owner check when it was collected as the 'output'."""
    script = tmp_path / "analysis.py"
    script.write_text("pass\n")
    with pytest.raises(ValueError, match="staged"):
        sbx.Sandbox().run(str(script), [], {"stats.json": b"{}"}, ["stats.json"])
    with pytest.raises(ValueError, match="staged"):
        sbx.Sandbox().run(str(script), [], {}, ["analysis.py"])


@pytest.mark.skipif(_KIT_DIR is not None, reason="the original kit has no read-only tree probe")
def test_f2_the_read_only_tree_probe_is_bounded_even_inside_one_huge_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent decides what its workspace holds: the probe must not scale with it (it runs before every candidate)."""
    for i in range(300):
        (tmp_path / f"f{i}").write_text("")
    calls: list[str] = []
    monkeypatch.setattr(os, "access", lambda path, mode, **kw: calls.append(path) or False)
    assert sbx._probe_readonly_tree(str(tmp_path), limit=50) == []
    assert len(calls) <= 50, len(calls)
    calls.clear()
    monkeypatch.setattr(os, "access", lambda path, mode, **kw: calls.append(path) or True)
    found = sbx._probe_readonly_tree(str(tmp_path), limit=10_000)
    assert len(found) == 12 and len(calls) == 12, (
        len(found),
        len(calls),
    )  # findings are capped too


def _good_selftest_report() -> dict:
    lim = sbx._SELFTEST_LIMITS
    cpu = math.ceil(lim["timeout_s"]) + 1
    return {
        "uids": [62001] * 4, "gids": [62001] * 4, "groups": "", "cap_eff": "0" * 16, "cap_prm": "0" * 16,
        "no_new_privs": "1", "fds": [0, 1, 2, 3],
        "limits": {
            "NPROC": [lim["max_processes"]] * 2, "AS": [lim["memory_mb"] << 20] * 2, "CPU": [cpu, cpu + 1],
            "FSIZE": [lim["max_output_bytes"] + 1] * 2, "NOFILE": [lim["max_open_files"]] * 2,
            "CORE": [0, 0], "MSGQUEUE": [0, 0], "MEMLOCK": [0, 0], "STACK": [8 << 20, 8 << 20], "RTPRIO": [0, 0],
        },
        "flags": {"no_site": 1, "no_user_site": 1, "safe_path": True, "dont_write_bytecode": 1, "hash_randomization": 0},
        "env": {**{k: "x" for k in sbx.scrubbed_env("")}, "HOME": "/tmp/w"}, "cwd": "/tmp/w", "sid_is_pid": True,
        "nice": 10, "umask": 0o077, "oom_score_adj": "1000", "sys_path": ["/usr/local/lib/python313.zip"],
        "sig_ign": "0000000001001000", "sig_blk": "0000000000000000",
    }  # fmt: skip


@pytest.mark.skipif(_KIT_DIR is not None, reason="the original kit has no signal check")
def test_g1_the_self_test_notices_signal_state_inherited_from_the_scorer() -> None:
    """G1 (minor): the measure ``signal_reset`` had no test (the documentation named a mutation that does not touch it)."""
    good = _good_selftest_report()
    assert sbx._selftest_problems(good, 62001, 62001, False) == []
    none_ignored = {**good, "sig_ign": "0" * 16}  # fewer ignored signals than Python's own: fine
    assert sbx._selftest_problems(none_ignored, 62001, 62001, False) == []
    term_ignored = {**good, "sig_ign": format(0x1001000 | (1 << 14), "016x")}  # SIGTERM ignored
    assert any(
        p.startswith("ignored signals")
        for p in sbx._selftest_problems(term_ignored, 62001, 62001, False)
    )
    blocked = {**good, "sig_blk": format(1 << 11, "016x")}  # SIGUSR2 blocked
    assert any(
        p.startswith("signal mask") for p in sbx._selftest_problems(blocked, 62001, 62001, False)
    )
    missing = {k: v for k, v in good.items() if k not in ("sig_ign", "sig_blk")}
    assert len(sbx._selftest_problems(missing, 62001, 62001, False)) == 2
