"""Entry encoding, the hash chain, and the accounting rules, all on bytes in memory."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import MappingProxyType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.budget import (
    EMPTY_HEAD,
    GENESIS_HASH,
    Adjustment,
    Authorization,
    CostSource,
    Entry,
    EntryBody,
    EntryKind,
    Grant,
    Head,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerInvariantError,
    Release,
    Reservation,
    Spend,
    SpendNotAuthorized,
    Usage,
    verify_ledger,
)
from cascadebench.budget.accounting import Book, replay
from cascadebench.budget.chain import parse_ledger, scan
from cascadebench.budget.entries import canonical_json, decode_line, entry_hash, seal

D = Decimal
START = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
FAST = settings(database=None, deadline=None, max_examples=150)


def chain_of(bodies: Sequence[EntryBody]) -> tuple[bytes, list[Entry]]:
    """Seal ``bodies`` into a chain and return its file bytes and entries."""
    entries: list[Entry] = []
    prev = GENESIS_HASH
    for number, body in enumerate(bodies, start=1):
        entry = seal(seq=number, ts=START + timedelta(seconds=number), prev=prev, body=body)
        entries.append(entry)
        prev = entry.hash
    return b"".join(entry.to_line() + b"\n" for entry in entries), entries


def sample_bodies() -> list[EntryBody]:
    return [
        Grant(amount=D("200"), source="Console prepaid credit", ref="grant-001"),
        Authorization(
            experiment="pilot-1",
            limit=D("50"),
            approved_by="the account owner",
            instruction="message of 2026-12-05: 'run the pilot, up to 50 dollars'",
        ),
        Reservation(experiment="pilot-1", units={"u1": D("5"), "u2": D("5")}, basis="pilot p90"),
        Spend(
            experiment="pilot-1",
            unit="u1",
            amount=D("3.20"),
            model="claude-opus-5-5",
            source=CostSource.CLAUDE_CODE_ESTIMATE,
            source_ref="jobs/a/u1/result.json",
            usage=Usage(2_500, 25_000, 3_332_000, 118_000),
        ),
        Release(experiment="pilot-1", units={"u1": D("1.80")}, reason="unit finished"),
        Adjustment(
            amount=D("0.05"),
            reason="console shows 3.25 for the day",
            evidence="Console cost page, 2026-12-06",
            provider_figure=D("3.25"),
            ledger_figure=D("3.20"),
        ),
    ]


@pytest.fixture
def sample() -> tuple[bytes, list[Entry]]:
    return chain_of(sample_bodies())


def head_of(entries: Sequence[Entry]) -> Head:
    return Head(entries[-1].seq, entries[-1].hash)


def rehash(line: bytes, **changes: object) -> bytes:
    """Return ``line`` with top-level ``changes`` applied and a hash that matches them."""
    record = json.loads(line)
    record.update(changes)
    record.pop("hash")
    record["hash"] = entry_hash(record)
    return canonical_json(record)


def rehash_body(line: bytes, **changes: object) -> bytes:
    """Return ``line`` with ``changes`` applied to its body and a hash that matches them."""
    record = json.loads(line)
    record["body"].update(changes)
    record.pop("hash")
    record["hash"] = entry_hash(record)
    return canonical_json(record)


# --------------------------------------------------------------------------- golden lines

GOLDEN_HASH_1 = "4b4c4d46ba5db01a5a8679216922fe8381adbfa698ebb1254c957e0cb47bb2d4"
GOLDEN_HASH_2 = "dd96b152e0d1db95f71a5407f5c0c3b735cc5bd07136dc1c1e3fce3d63534706"
GOLDEN_UNSIGNED_1 = (
    '{"body":{"amount":"200","note":"","ref":"grant-001","source":"Console prepaid credit"},'
    '"kind":"grant","prev":"' + "0" * 64 + '","seq":1,"ts":"2026-12-05T12:00:00.000000Z","v":1}'
)
GOLDEN_UNSIGNED_2 = (
    '{"body":{"amount":"1.7664","experiment":"pilot-1","model":"claude-opus-5-5",'
    '"note":"caf\\u00e9","source":"claude_code_estimate",'
    '"source_ref":"jobs/x/trial-1/result.json","unit":"task-3/a0/opus",'
    '"usage":{"cache_read_tokens":3332000,"cache_write_1h_tokens":0,'
    '"cache_write_5m_tokens":118000,"output_tokens":25000,"uncached_input_tokens":2500}},'
    '"kind":"spend","prev":"'
    + GOLDEN_HASH_1
    + '","seq":2,"ts":"2026-12-05T12:00:01.500000Z","v":1}'
)


def golden_entries() -> tuple[Entry, Entry]:
    first = seal(
        seq=1,
        ts=datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC),
        prev=GENESIS_HASH,
        # 200.00 is stored canonically as "200".
        body=Grant(amount=D("200.00"), source="Console prepaid credit", ref="grant-001"),
    )
    second = seal(
        seq=2,
        # The same instant written in another time zone is stored in UTC.
        ts=datetime(2026, 12, 5, 13, 0, 1, 500000, tzinfo=timezone(timedelta(hours=1))),
        prev=first.hash,
        body=Spend(
            experiment="pilot-1",
            unit="task-3/a0/opus",
            amount=D("1.7664"),
            model="claude-opus-5-5",
            source=CostSource.CLAUDE_CODE_ESTIMATE,
            source_ref="jobs/x/trial-1/result.json",
            usage=Usage(2_500, 25_000, 3_332_000, 118_000),
            note="caf\u00e9",
        ),
    )
    return first, second


def test_the_hash_is_sha256_of_domain_tag_plus_canonical_json() -> None:
    first, second = golden_entries()
    domain = b"cascadebench.budget.ledger.v1\n"
    for entry, unsigned in ((first, GOLDEN_UNSIGNED_1), (second, GOLDEN_UNSIGNED_2)):
        assert canonical_json(entry.unsigned_record()) == unsigned.encode("ascii")
        assert entry.hash == hashlib.sha256(domain + unsigned.encode("ascii")).hexdigest()
    assert second.prev == first.hash


def test_golden_lines_are_stable() -> None:
    """Changing these bytes would make every existing ledger unreadable."""
    first, second = golden_entries()
    assert first.hash == GOLDEN_HASH_1
    assert second.hash == GOLDEN_HASH_2
    assert first.to_line() == (
        b'{"body":{"amount":"200","note":"","ref":"grant-001","source":"Console prepaid credit"},'
        b'"hash":"' + GOLDEN_HASH_1.encode() + b'","kind":"grant","prev":"' + b"0" * 64 + b'",'
        b'"seq":1,"ts":"2026-12-05T12:00:00.000000Z","v":1}'
    )
    assert second.to_line().isascii()
    assert b'"note":"caf\\u00e9"' in second.to_line()
    assert decode_line(first.to_line()) == first
    assert decode_line(second.to_line()) == second
    assert GENESIS_HASH == "0" * 64


def test_every_kind_round_trips_through_its_line(sample: tuple[bytes, list[Entry]]) -> None:
    data, entries = sample
    assert [entry.kind for entry in entries] == list(EntryKind)
    for entry, raw in zip(entries, data.splitlines(), strict=True):
        decoded = decode_line(raw)
        assert decoded == entry
        assert decoded.to_line() == raw
        assert decoded.expected_hash() == decoded.hash


def test_amounts_are_stored_as_strings_and_token_counts_as_integers(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, _ = sample
    text = data.decode("ascii")
    assert '"amount":"3.2"' in text
    assert '"units":{"u1":"5","u2":"5"}' in text
    assert '"cache_read_tokens":3332000' in text
    assert '"provider_figure":"3.25"' in text
    # No JSON number with a fraction or exponent anywhere: nothing a reader could turn into a float.
    fractional: list[str] = []
    for line in text.splitlines():
        json.loads(line, parse_float=fractional.append)
    assert fractional == []


# ------------------------------------------------------------------- body field validation


@pytest.mark.parametrize(
    "make",
    [
        lambda: Grant(amount=200.0, source="s", ref="r"),  # type: ignore[arg-type]
        lambda: Grant(amount=D("0"), source="s", ref="r"),
        lambda: Grant(amount=D("-1"), source="s", ref="r"),
        lambda: Grant(amount=D("NaN"), source="s", ref="r"),
        lambda: Grant(amount=True, source="s", ref="r"),  # type: ignore[arg-type]
        lambda: Grant(amount=D("1"), source=" ", ref="r"),
        lambda: Grant(amount=D("1"), source="s", ref=""),
        lambda: Grant(amount=D("1"), source="s", ref=" padded "),
        lambda: Grant(amount=D("1"), source="s", ref="line\nbreak"),
        lambda: Grant(amount=D("1"), source="s", ref="r" * 201),
        lambda: Grant(amount=D("1"), source="s", ref="r", note=5),  # type: ignore[arg-type]
        lambda: Authorization(experiment="e", limit=D("-0.01"), approved_by="a", instruction="i"),
        lambda: Authorization(experiment="e", limit=10.0, approved_by="a", instruction="i"),  # type: ignore[arg-type]
        lambda: Authorization(experiment="e", limit=D("10"), approved_by="", instruction="i"),
        lambda: Authorization(experiment="e", limit=D("10"), approved_by="a", instruction="  "),
        lambda: Authorization(experiment="", limit=D("10"), approved_by="a", instruction="i"),
        lambda: Reservation(experiment="e", units={}, basis="b"),
        lambda: Reservation(experiment="e", units={"u": D("0")}, basis="b"),
        lambda: Reservation(experiment="e", units={"u": D("-1")}, basis="b"),
        lambda: Reservation(experiment="e", units={"u": 1.5}, basis="b"),  # type: ignore[dict-item]
        lambda: Reservation(experiment="e", units={1: D("1")}, basis="b"),  # type: ignore[dict-item]
        lambda: Reservation(experiment="e", units={"": D("1")}, basis="b"),
        lambda: Reservation(experiment="e", units=[("u", D("1"))], basis="b"),  # type: ignore[arg-type]
        lambda: Reservation(experiment="e", units={"u": D("1")}, basis=""),
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=D("-1"),
            model="m",
            source=CostSource.OTHER,
            source_ref="r",
            note="n",
        ),
        lambda: Spend(
            experiment="e", unit="u", amount=D("1"), model="m", source="guess", source_ref="r"
        ),  # type: ignore[arg-type]
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=D("1"),
            model="m",
            source=CostSource.OTHER,
            source_ref="r",
        ),
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=D("1"),
            model="",
            source=CostSource.PRICE_TABLE,
            source_ref="r",
        ),
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=D("1"),
            model="m",
            source=CostSource.PRICE_TABLE,
            source_ref="",
        ),
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=D("1"),
            model="m",
            source=CostSource.PRICE_TABLE,
            source_ref="r",
            usage={"output_tokens": 1},
        ),  # type: ignore[arg-type]
        lambda: Spend(
            experiment="e",
            unit="u",
            amount=0.5,
            model="m",
            source=CostSource.PRICE_TABLE,
            source_ref="r",
        ),  # type: ignore[arg-type]
        lambda: Release(experiment="e", units={}, reason="r"),
        lambda: Release(experiment="e", units={"u": D("0")}, reason="r"),
        lambda: Release(experiment="e", units={"u": D("1")}, reason=""),
        lambda: Adjustment(amount=D("1"), reason="", evidence="e"),
        lambda: Adjustment(amount=D("1"), reason="r", evidence=""),
        lambda: Adjustment(amount=D("1"), reason="r", evidence="e", provider_figure=D("5")),
        lambda: Adjustment(amount=D("1"), reason="r", evidence="e", ledger_figure=D("5")),
        lambda: Adjustment(
            amount=D("1"), reason="r", evidence="e", provider_figure=D("5"), ledger_figure=D("3")
        ),
        lambda: Adjustment(amount=1.0, reason="r", evidence="e"),  # type: ignore[arg-type]
        lambda: Adjustment(amount=D("1"), reason="r", evidence="e", experiment=""),
    ],
)
def test_malformed_bodies_are_rejected(make: object) -> None:
    with pytest.raises(LedgerEntryError):
        make()  # type: ignore[operator]


def test_well_formed_edge_cases_are_accepted() -> None:
    assert Authorization(experiment="e", limit=D("0"), approved_by="a", instruction="i").limit == 0
    assert (
        Spend(
            experiment="e",
            unit="u",
            amount=D("0"),
            model="m",
            source="price_table",
            source_ref="r",  # type: ignore[arg-type]
        ).source
        is CostSource.PRICE_TABLE
    )
    zero = Adjustment(
        amount=D("0"), reason="r", evidence="e", provider_figure=D("7"), ledger_figure=D("7")
    )
    assert zero.amount == 0
    negative = Adjustment(
        amount=D("-2"), reason="r", evidence="e", provider_figure=D("5"), ledger_figure=D("7")
    )
    assert negative.amount == D("-2")
    assert Grant(amount="12.50", source="s", ref="r").amount == D("12.5")  # type: ignore[arg-type]
    assert Grant(amount=3, source="s", ref="r").amount == D(3)  # type: ignore[arg-type]


def test_bodies_are_immutable_and_do_not_alias_their_inputs() -> None:
    units = {"u2": D("2"), "u1": D("1.50")}
    reservation = Reservation(experiment="e", units=units, basis="b")
    units["u3"] = D("99")
    assert dict(reservation.units) == {"u1": D("1.5"), "u2": D("2")}
    assert list(reservation.units) == ["u1", "u2"]  # sorted, so the line is canonical
    assert isinstance(reservation.units, MappingProxyType)
    assert reservation.amount == D("3.5")
    with pytest.raises(TypeError):
        reservation.units["u1"] = D("5")  # type: ignore[index]
    with pytest.raises(AttributeError):
        reservation.basis = "other"  # type: ignore[misc]
    entry = seal(seq=1, ts=START, prev=GENESIS_HASH, body=reservation)
    with pytest.raises(AttributeError):
        entry.seq = 2  # type: ignore[misc]


def test_entries_need_aware_timestamps_and_valid_chain_fields() -> None:
    body = Grant(amount=D("1"), source="s", ref="r")
    with pytest.raises(LedgerEntryError, match="timezone-aware"):
        seal(seq=1, ts=datetime(2026, 12, 5, 12, 0, 0), prev=GENESIS_HASH, body=body)  # noqa: DTZ001
    with pytest.raises(LedgerEntryError, match="seq"):
        seal(seq=0, ts=START, prev=GENESIS_HASH, body=body)
    with pytest.raises(LedgerEntryError, match="seq"):
        seal(seq=True, ts=START, prev=GENESIS_HASH, body=body)
    with pytest.raises(LedgerEntryError, match="prev"):
        seal(seq=1, ts=START, prev="abc", body=body)
    with pytest.raises(LedgerEntryError, match="body"):
        seal(seq=1, ts=START, prev=GENESIS_HASH, body="grant")  # type: ignore[arg-type]


# -------------------------------------------------------------------- strict line decoding


def test_decode_rejects_lines_that_are_not_canonical_entries(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, _ = sample
    grant, _auth, reservation, spend = data.splitlines()[:4]
    hash_at = grant.index(b'"hash":"') + len(b'"hash":"')
    bad_lines = {
        "empty": b"",
        "not json": b"hello",
        "array": b"[]",
        "empty object": b"{}",
        "trailing space": grant + b" ",
        "carriage return": grant + b"\r",
        "space after colon": grant.replace(b'"seq":1', b'"seq": 1'),
        "reordered keys": b'{"v":1,' + grant[1:].replace(b',"v":1}', b"}"),
        "duplicate key": grant[:-1] + b',"v":1}',
        "non-ascii byte": grant.replace(b"Console", "Cons\u00f6le".encode()),
        "unescaped vs escaped": grant.replace(b"Console", b"\\u0043onsole"),
        "float amount": grant.replace(b'"amount":"200"', b'"amount":200.0'),
        "int amount": rehash_body(grant, amount=200),
        "exponent amount": rehash_body(grant, amount="2E+2"),
        "padded amount": rehash_body(grant, amount="200.00"),
        "negative grant": rehash_body(grant, amount="-200"),
        "nan": grant.replace(b'"amount":"200"', b'"amount":NaN'),
        "extra body key": rehash_body(grant, colour="blue"),
        "extra top key": rehash(grant, colour="blue"),
        "wrong version": rehash(grant, v=2),
        "version as string": rehash(grant, v="1"),
        "unknown kind": rehash(grant, kind="gift"),
        "seq zero": rehash(grant, seq=0),
        "seq bool": rehash(grant, seq=True),
        "seq string": rehash(grant, seq="1"),
        "ts without microseconds": rehash(grant, ts="2026-12-05T12:00:01Z"),
        "ts with offset": rehash(grant, ts="2026-12-05T12:00:01.000000+00:00"),
        "ts impossible": rehash(grant, ts="2026-13-45T12:00:01.000000Z"),
        "ts not a string": rehash(grant, ts=1),
        "prev too short": rehash(grant, prev="00"),
        "prev uppercase": rehash(grant, prev="A" * 64),
        "body not an object": rehash(grant, body="grant"),
        "units not an object": rehash_body(reservation, units=[["u1", "5"]]),
        "unit amount zero": rehash_body(reservation, units={"u1": "0"}),
        "unit amount number": rehash_body(reservation, units={"u1": 5}),
        "usage count as string": rehash_body(
            spend,
            usage={
                "uncached_input_tokens": "1",
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_5m_tokens": 0,
                "cache_write_1h_tokens": 0,
            },
        ),
        "usage count bool": rehash_body(
            spend,
            usage={
                "uncached_input_tokens": True,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_5m_tokens": 0,
                "cache_write_1h_tokens": 0,
            },
        ),
        "usage missing field": rehash_body(spend, usage={"output_tokens": 0}),
        "unknown source": rehash_body(spend, source="vibes"),
        "source not a string": rehash_body(spend, source=3),
        "wrong hash": grant[:hash_at] + b"0" * 64 + grant[hash_at + 64 :],
    }
    accepted = []
    for label, line in bad_lines.items():
        try:
            decode_line(line)
        except LedgerCorruptError:
            continue
        accepted.append(label)
    assert accepted == []


def test_decode_reports_why(sample: tuple[bytes, list[Entry]]) -> None:
    data, _ = sample
    grant = data.splitlines()[0]
    with pytest.raises(LedgerCorruptError, match="hash does not match"):
        decode_line(grant.replace(b'"amount":"200"', b'"amount":"900"'))
    with pytest.raises(LedgerCorruptError, match="canonical"):
        decode_line(grant + b" ")
    with pytest.raises(LedgerCorruptError, match="fraction or exponent"):
        decode_line(grant.replace(b'"amount":"200"', b'"amount":200.0'))
    with pytest.raises(LedgerCorruptError, match="canonical"):
        decode_line(rehash_body(grant, amount="200.00"))
    with pytest.raises(LedgerCorruptError, match="ASCII"):
        decode_line(grant.replace(b"Console", "Cons\u00f6le".encode()))


# -------------------------------------------------------------------------- chain checks


def test_an_intact_chain_verifies(sample: tuple[bytes, list[Entry]]) -> None:
    data, entries = sample
    result = scan(data)
    assert result.ok
    assert result.entries == tuple(entries)
    assert result.head == head_of(entries)
    assert result.torn_tail == b""
    assert result.valid_length == len(data)
    assert result.anchored is False  # no anchor was supplied
    anchored = scan(data, anchor=head_of(entries))
    assert anchored.ok
    assert anchored.anchored is True
    report = verify_ledger(data, anchor=head_of(entries))
    assert report.ok
    assert report.entries == 6
    assert report.anchored is True
    assert report.problems == ()


def test_an_empty_ledger_verifies() -> None:
    result = scan(b"")
    assert result.ok
    assert result.entries == ()
    assert result.head == EMPTY_HEAD
    assert verify_ledger(b"", anchor=EMPTY_HEAD).ok
    with pytest.raises(TypeError):
        scan("text")  # type: ignore[arg-type]


def lines_of(data: bytes) -> list[bytes]:
    return data.splitlines()


def join(lines: Sequence[bytes]) -> bytes:
    return b"".join(line + b"\n" for line in lines)


def test_editing_an_entry_is_detected(sample: tuple[bytes, list[Entry]]) -> None:
    data, _ = sample
    tampered = data.replace(b'"amount":"3.2"', b'"amount":"0.2"')
    assert tampered != data
    report = verify_ledger(tampered)
    assert not report.ok
    assert any(
        "line 4" in problem and "hash does not match" in problem for problem in report.problems
    )
    with pytest.raises(LedgerCorruptError, match="line 4"):
        parse_ledger(tampered)


def test_editing_an_entry_and_fixing_its_own_hash_breaks_the_next_link(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, _ = sample
    lines = lines_of(data)
    lines[3] = rehash_body(lines[3], amount="0.2")
    decode_line(lines[3])  # the forged line is, on its own, a perfectly valid entry
    report = verify_ledger(join(lines))
    assert not report.ok
    assert any(
        "line 5" in problem and "prev does not match" in problem for problem in report.problems
    )


def test_rewriting_the_whole_tail_is_caught_only_by_an_anchor(
    sample: tuple[bytes, list[Entry]],
) -> None:
    _, entries = sample
    bodies = sample_bodies()
    bodies[3] = Spend(
        experiment="pilot-1",
        unit="u1",
        amount=D("0.20"),
        model="claude-opus-5-5",
        source=CostSource.CLAUDE_CODE_ESTIMATE,
        source_ref="jobs/a/u1/result.json",
    )
    bodies[5] = Adjustment(amount=D("0"), reason="r", evidence="e")
    forged, _ = chain_of(bodies)
    # A forger who recomputes every later hash produces a chain that is consistent in itself.
    assert verify_ledger(forged).ok
    # The head recorded before the forgery exposes it.
    for kwargs in ({"anchor": head_of(entries)}, {"expected_head": head_of(entries)}):
        report = verify_ledger(forged, **kwargs)
        assert not report.ok
        assert "rewritten" in report.problems[0]


@pytest.mark.parametrize("victim", [0, 1, 2, 3, 4])
def test_removing_an_entry_from_the_middle_is_detected(
    sample: tuple[bytes, list[Entry]], victim: int
) -> None:
    data, _ = sample
    lines = lines_of(data)
    del lines[victim]
    report = verify_ledger(join(lines))
    assert not report.ok
    assert any("removed, inserted or reordered" in problem for problem in report.problems)


def test_reordering_duplicating_and_inserting_are_detected(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, _ = sample
    lines = lines_of(data)
    swapped = [*lines]
    swapped[2], swapped[3] = swapped[3], swapped[2]
    duplicated = [*lines[:3], lines[2], *lines[3:]]
    blank = [*lines[:3], b"", *lines[3:]]
    foreign, _ = chain_of([Grant(amount=D("1000000"), source="forged", ref="x")])
    inserted = [*lines, lines_of(foreign)[0]]
    crlf = data.replace(b"\n", b"\r\n")
    for tampered in (
        join(swapped),
        join(duplicated),
        join(blank),
        join(inserted),
        crlf,
        b"\n" + data,
    ):
        assert not verify_ledger(tampered).ok
        with pytest.raises(LedgerCorruptError):
            parse_ledger(tampered)


def test_cutting_entries_off_the_end_needs_an_anchor_to_be_noticed(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, entries = sample
    shortened = join(lines_of(data)[:-2])
    # The limit of any hash chain: a shorter chain is still a valid chain.
    unanchored = verify_ledger(shortened)
    assert unanchored.ok
    assert unanchored.anchored is False
    assert unanchored.entries == 4
    # With the head that was recorded when the ledger was whole, truncation is detected.
    for kwargs in ({"anchor": head_of(entries)}, {"expected_head": head_of(entries)}):
        report = verify_ledger(shortened, **kwargs)
        assert not report.ok
        assert "truncation" in report.problems[0]
        assert report.anchored is False
    # An anchor that lags behind (an older head) is fine: nothing is missing.
    assert verify_ledger(data, anchor=head_of(entries[:3])).ok
    assert verify_ledger(b"", anchor=head_of(entries)).ok is False


def test_an_unfinished_final_line_is_ignored_and_reported(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, entries = sample
    lines = lines_of(data)
    committed = join(lines[:5])
    for cut in range(1, len(lines[5]) + 1):  # every way the last append can be cut short
        torn = committed + lines[5][:cut]
        result = scan(torn, anchor=head_of(entries[:5]))
        assert result.ok
        assert result.entries == tuple(entries[:5])
        assert result.torn_tail == lines[5][:cut]
        assert result.valid_length == len(committed)
        report = verify_ledger(torn, anchor=head_of(entries[:5]))
        assert report.ok
        assert report.torn_tail_bytes == cut
    # Garbage of any kind after the last newline is equally ignored.
    assert scan(committed + b"\x00\x00\x00").ok
    # But if the anchor says the cut line had been committed, this is truncation, not a crash.
    assert not verify_ledger(committed + lines[5][:40], anchor=head_of(entries)).ok


def test_every_single_byte_change_is_detected_with_an_anchor(
    sample: tuple[bytes, list[Entry]],
) -> None:
    data, entries = sample
    anchor = head_of(entries)
    undetected = []
    for position in range(len(data)):
        original = data[position]
        for replacement in {original ^ 0x01, ord("0"), ord("\n"), ord(" "), ord('"')} - {original}:
            mutated = data[:position] + bytes([replacement]) + data[position + 1 :]
            if verify_ledger(mutated, anchor=anchor).ok:
                undetected.append((position, original, replacement))
    assert undetected == []


def test_every_truncation_is_detected_with_an_anchor(sample: tuple[bytes, list[Entry]]) -> None:
    data, entries = sample
    anchor = head_of(entries)
    assert verify_ledger(data, anchor=anchor).ok
    for length in range(len(data)):
        assert not verify_ledger(data[:length], anchor=anchor).ok, length


def test_head_validation() -> None:
    assert Head(0, GENESIS_HASH) == EMPTY_HEAD
    for seq, digest in (
        (-1, GENESIS_HASH),
        (1, "xyz"),
        (0, "a" * 64),
        (True, GENESIS_HASH),
        (1, "A" * 64),
    ):
        with pytest.raises(ValueError, match=r"head|genesis"):
            Head(seq, digest)


# ------------------------------------------------------------------------ accounting rules


def test_balances_follow_the_definitions(sample: tuple[bytes, list[Entry]]) -> None:
    _, entries = sample
    state = replay(entries).snapshot(head_of(entries))
    # granted 200; spent 3.20 + 0.05 adjustment; u2 still holds 5.
    assert state.total.granted == D("200")
    assert state.total.spent == D("3.25")
    assert state.total.reserved == D("5")
    assert state.total.available == D("191.75")
    pilot = state.experiment("pilot-1")
    assert pilot.authorized
    assert pilot.authorized_limit == D("50")
    assert pilot.granted == D("50")
    assert pilot.spent == D("3.2")  # the adjustment was not attributed to an experiment
    assert pilot.reserved == D("5")
    assert pilot.headroom == D("41.8")
    assert pilot.available == D("41.8")
    assert pilot.overrun == 0
    assert state.unattributed_adjustments == D("0.05")
    assert state.outstanding("pilot-1", "u1") == 0
    assert state.outstanding("pilot-1", "u2") == D("5")
    assert state.outstanding_units("pilot-1") == {"u2": D("5")}
    unit = state.unit("pilot-1", "u1")
    assert unit is not None
    assert (unit.reserved_total, unit.spent, unit.released_total, unit.outstanding) == (
        D("5"),
        D("3.2"),
        D("1.8"),
        D("0"),
    )
    assert state.unit("pilot-1", "nope") is None
    assert state.head == head_of(entries)


def test_an_unknown_experiment_has_nothing(sample: tuple[bytes, list[Entry]]) -> None:
    _, entries = sample
    other = replay(entries).snapshot().experiment("never-seen")
    assert other.authorized is False
    assert other.authorized_limit is None
    assert other.headroom is None
    assert (other.granted, other.spent, other.reserved, other.available) == (0, 0, 0, 0)


def book_with(*bodies: EntryBody) -> Book:
    book = Book()
    for body in bodies:
        book.apply(body)
    return book


def authorize(experiment: str, limit: str) -> Authorization:
    return Authorization(
        experiment=experiment, limit=D(limit), approved_by="tester", instruction="unit test"
    )


def spend(experiment: str, unit: str, amount: str, ref: str = "r1", model: str = "m") -> Spend:
    return Spend(
        experiment=experiment,
        unit=unit,
        amount=D(amount),
        model=model,
        source=CostSource.PRICE_TABLE,
        source_ref=ref,
    )


def test_a_spend_within_its_reservation_does_not_move_available_until_release() -> None:
    book = book_with(
        Grant(amount=D("100"), source="s", ref="g"),
        authorize("e", "40"),
        Reservation(experiment="e", units={"u": D("10")}, basis="b"),
    )
    assert book.snapshot().total.available == D("90")
    book.apply(spend("e", "u", "6"))
    state = book.snapshot()
    assert (state.total.spent, state.total.reserved, state.total.available) == (
        D("6"),
        D("4"),
        D("90"),
    )
    assert state.experiment("e").headroom == D("30")
    book.apply(Release(experiment="e", units={"u": D("4")}, reason="done"))
    state = book.snapshot()
    assert (state.total.spent, state.total.reserved, state.total.available) == (
        D("6"),
        D("0"),
        D("94"),
    )
    assert state.experiment("e").headroom == D("34")


def test_an_overrun_is_recorded_and_can_make_balances_negative() -> None:
    book = book_with(
        Grant(amount=D("10"), source="s", ref="g"),
        authorize("e", "8"),
        Reservation(experiment="e", units={"u": D("5")}, basis="b"),
    )
    book.apply(spend("e", "u", "12"))  # 7 more than was reserved; never refused
    state = book.snapshot()
    assert state.total.spent == D("12")
    assert state.total.reserved == D("0")
    assert state.total.available == D("-2")
    experiment = state.experiment("e")
    assert experiment.overrun == D("7")
    assert experiment.headroom == D("-4")
    assert experiment.available == D("-4")
    assert state.unit("e", "u").overrun == D("7")  # type: ignore[union-attr]
    # A spend with no reservation at all is recorded too, entirely as overrun.
    book.apply(spend("other", "x", "1"))
    assert book.snapshot().experiment("other").overrun == D("1")
    assert book.snapshot().experiment("other").authorized is False
    assert not book.gate("e", D("0.01")).allowed


def test_a_new_reservation_after_an_overrun_is_fully_open() -> None:
    book = book_with(
        Grant(amount=D("100"), source="s", ref="g"),
        authorize("e", "50"),
        Reservation(experiment="e", units={"u": D("5")}, basis="b"),
        spend("e", "u", "7", ref="first-run"),
        Reservation(experiment="e", units={"u": D("5")}, basis="retry"),
    )
    assert book.outstanding("e", "u") == D("5")
    assert book.snapshot().experiment("e").reserved == D("5")
    assert book.snapshot().experiment("e").spent == D("7")


def test_an_authorization_is_a_ceiling_that_replaces_the_previous_one() -> None:
    book = book_with(Grant(amount=D("100"), source="s", ref="g"), authorize("e", "30"))
    book.apply(authorize("e", "30"))  # recording the same approval twice changes nothing
    assert book.snapshot().experiment("e").authorized_limit == D("30")
    book.apply(authorize("e", "50"))  # the new total is 50, not 30 + 50
    assert book.snapshot().experiment("e").authorized_limit == D("50")
    book.apply(Reservation(experiment="e", units={"u": D("45")}, basis="b"))
    book.apply(authorize("e", "20"))  # lowering below what is committed is allowed...
    state = book.snapshot()
    assert state.experiment("e").headroom == D("-25")
    assert not book.gate("e", D("1")).allowed  # ...and stops further reservations
    book.apply(authorize("e", "0"))
    decision = book.gate("e", D("1"))
    assert not decision.allowed
    assert "revoked" in decision.reasons[0]


def test_rule_violations_raise_and_leave_the_book_unchanged() -> None:
    book = book_with(
        Grant(amount=D("100"), source="s", ref="g"),
        authorize("e", "20"),
        Reservation(experiment="e", units={"u": D("5")}, basis="b"),
        spend("e", "u", "2"),
    )
    before = book.snapshot()
    refused: list[tuple[EntryBody, type[Exception], str]] = [
        (Grant(amount=D("100"), source="s", ref="g"), LedgerInvariantError, "already recorded"),
        (
            Reservation(experiment="e", units={"u": D("1")}, basis="b"),
            LedgerInvariantError,
            "already hold",
        ),
        (
            Reservation(experiment="e", units={"v": D("1"), "u": D("1")}, basis="b"),
            LedgerInvariantError,
            "already hold",
        ),
        (
            Reservation(experiment="e", units={"v": D("15.01")}, basis="b"),
            SpendNotAuthorized,
            "headroom",
        ),
        (
            Reservation(experiment="nobody", units={"v": D("1")}, basis="b"),
            SpendNotAuthorized,
            "no authorization",
        ),
        (spend("e", "u", "2"), LedgerInvariantError, "already recorded"),
        (
            Release(experiment="e", units={"u": D("3.01")}, reason="r"),
            LedgerInvariantError,
            "only 3 USD is reserved",
        ),
        (
            Release(experiment="e", units={"ghost": D("1")}, reason="r"),
            LedgerInvariantError,
            "only 0 USD is reserved",
        ),
        (
            Release(experiment="x", units={"u": D("1")}, reason="r"),
            LedgerInvariantError,
            "only 0 USD",
        ),
        (Adjustment(amount=D("-2.01"), reason="r", evidence="e"), LedgerInvariantError, "negative"),
        (
            Adjustment(amount=D("-2.01"), reason="r", evidence="e", experiment="e"),
            LedgerInvariantError,
            "negative",
        ),
        (
            Adjustment(amount=D("-0.01"), reason="r", evidence="e", experiment="fresh"),
            LedgerInvariantError,
            "negative",
        ),
    ]
    for body, error, message in refused:
        with pytest.raises(error, match=message):
            book.apply(body)
        assert book.snapshot() == before
    with pytest.raises(LedgerInvariantError, match="not a ledger entry body"):
        book.apply("grant")  # type: ignore[arg-type]
    # The same unit can be spent again from other evidence or on another model.
    book.apply(spend("e", "u", "1", ref="r2"))
    book.apply(spend("e", "u", "1", model="m2"))
    assert book.snapshot().experiment("e").spent == D("4")


def test_the_gate_needs_both_authorization_headroom_and_balance() -> None:
    book = book_with(
        Grant(amount=D("10"), source="s", ref="g"),
        authorize("rich", "500"),
        authorize("tight", "3"),
    )
    allowed = book.gate("rich", D("10"))
    assert allowed.allowed
    assert allowed.reasons == ()
    assert (allowed.headroom, allowed.available, allowed.authorized_limit) == (
        D("500"),
        D("10"),
        D("500"),
    )
    over_balance = book.gate("rich", D("10.01"))
    assert not over_balance.allowed
    assert len(over_balance.reasons) == 1
    assert "available balance is 10 USD" in over_balance.reasons[0]
    over_headroom = book.gate("tight", D("3.01"))
    assert not over_headroom.allowed
    assert "authorization headroom is 3 USD" in over_headroom.reasons[0]
    assert book.gate("tight", D("3")).allowed  # exactly the headroom is allowed
    both = book.gate("unknown", D("11"))
    assert not both.allowed
    assert len(both.reasons) == 2
    for bad in (D("0"), D("-1"), 1.5, None, "lots", D("NaN")):
        with pytest.raises(LedgerEntryError):
            book.gate("rich", bad)  # type: ignore[arg-type]


def test_history_that_bypassed_the_gate_fails_verification() -> None:
    # A reservation sealed by hand, without any authorization: well-formed chain, bad history.
    data, entries = chain_of(
        [
            Grant(amount=D("100"), source="s", ref="g"),
            Reservation(experiment="e", units={"u": D("5")}, basis="hand-made"),
        ]
    )
    assert scan(data).ok
    with pytest.raises(LedgerInvariantError, match=r"entry 2 \(reservation\) was not authorized"):
        replay(entries)
    report = verify_ledger(data)
    assert not report.ok
    assert "was not authorized" in report.problems[0]
    # Likewise a release of money that was never reserved.
    data, _ = chain_of([Release(experiment="e", units={"u": D("5")}, reason="r")])
    report = verify_ledger(data)
    assert not report.ok
    assert "entry 1 (release)" in report.problems[0]


# ---------------------------------------------------------------- property: random histories

EXPERIMENTS = ("alpha", "beta")
UNITS = ("u1", "u2", "u3")
cents = st.integers(min_value=1, max_value=4_000).map(lambda value: D(value) / 100)

operations = st.one_of(
    st.tuples(st.just("grant"), cents, st.integers(0, 6)),
    st.tuples(
        st.just("authorize"),
        st.sampled_from(EXPERIMENTS),
        st.integers(0, 6_000).map(lambda v: D(v) / 100),
    ),
    st.tuples(
        st.just("reserve"),
        st.sampled_from(EXPERIMENTS),
        st.dictionaries(st.sampled_from(UNITS), cents, min_size=1, max_size=3),
    ),
    st.tuples(
        st.just("spend"),
        st.sampled_from(EXPERIMENTS),
        st.sampled_from(UNITS),
        cents,
        st.integers(0, 8),
    ),
    st.tuples(
        st.just("release"),
        st.sampled_from(EXPERIMENTS),
        st.dictionaries(st.sampled_from(UNITS), cents, min_size=1, max_size=2),
    ),
    st.tuples(
        st.just("adjust"),
        st.one_of(st.none(), st.sampled_from(EXPERIMENTS)),
        st.integers(-500, 500).map(lambda v: D(v) / 100),
    ),
)


def body_for(operation: tuple[object, ...]) -> EntryBody:
    kind = operation[0]
    if kind == "grant":
        return Grant(amount=operation[1], source="s", ref=f"g{operation[2]}")  # type: ignore[arg-type]
    if kind == "authorize":
        return authorize(operation[1], str(operation[2]))  # type: ignore[arg-type]
    if kind == "reserve":
        return Reservation(experiment=operation[1], units=operation[2], basis="b")  # type: ignore[arg-type]
    if kind == "spend":
        return spend(operation[1], operation[2], str(operation[3]), ref=f"r{operation[4]}")  # type: ignore[arg-type]
    if kind == "release":
        return Release(experiment=operation[1], units=operation[2], reason="r")  # type: ignore[arg-type]
    return Adjustment(amount=operation[2], reason="r", evidence="e", experiment=operation[1])  # type: ignore[arg-type]


@FAST
@given(st.lists(operations, max_size=40))
def test_random_histories_keep_every_invariant(ops: list[tuple[object, ...]]) -> None:
    book = Book()
    accepted: list[EntryBody] = []
    for operation in ops:
        body = body_for(operation)
        before = book.snapshot()
        try:
            book.apply(body)
        except (LedgerInvariantError, SpendNotAuthorized):
            assert book.snapshot() == before  # a refused entry changes nothing
            continue
        accepted.append(body)
        state = book.snapshot()
        total = state.total
        assert total.available == total.granted - total.spent - total.reserved
        assert total.spent >= 0
        assert total.reserved >= 0
        assert total.reserved == sum((unit.outstanding for unit in state.units.values()), D(0))
        for name, experiment in state.experiments.items():
            mine = [unit for (owner, _), unit in state.units.items() if owner == name]
            assert experiment.reserved == sum((unit.outstanding for unit in mine), D(0))
            assert experiment.spent >= 0
            assert all(unit.outstanding >= 0 for unit in mine)
            if experiment.authorized_limit is None:
                assert experiment.headroom is None
                assert experiment.available == min(D(0), total.available)
            else:
                assert experiment.headroom == (
                    experiment.authorized_limit - experiment.spent - experiment.reserved
                )
                assert experiment.available == min(experiment.headroom, total.available)
        if isinstance(body, Reservation):
            # The safety property of the gate: a reservation never overdraws anything.
            assert total.available >= 0
            headroom = state.experiment(body.experiment).headroom
            assert headroom is not None
            assert headroom >= 0

    # The same history, written out and read back, verifies and gives the same balances.
    data, entries = chain_of(accepted)
    report = verify_ledger(data, anchor=head_of(entries) if entries else EMPTY_HEAD)
    assert report.ok, report.problems
    head = head_of(entries) if entries else EMPTY_HEAD
    assert replay(parse_ledger(data).entries).snapshot(head) == book.snapshot(head)
