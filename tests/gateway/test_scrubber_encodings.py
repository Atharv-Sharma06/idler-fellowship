"""The scrubber finds a secret in every spelling that a log line, an error or an echo can carry.

Independent review finding I06: the scrubber knew the text of a secret, its JSON-escaped and its
URL-quoted spellings, and not its base64 (so an upstream that echoed ``Authorization: Basic
<base64 of the key>`` back in an error would have gone through unredacted).  What is checked here,
for the credentials the gateway actually holds (an API key, the per-run token) and for arbitrary
printable secrets:

* base64 in the standard and the URL-safe alphabet, with and without padding, wherever the secret
  sits in the encoded text (0, 1 or 2 bytes into a group of three, with any bytes around it),
* percent-encoding: ``quote`` with and without ``/`` kept, with upper and lower case escapes, and
  every character escaped,
* hexadecimal in both cases,
* and no false positive: ordinary text, other credentials' encodings and random encoded data are
  left alone.
"""

from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import quote

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from mock_upstream import FAKE_KEY, Reply

from cascadebench.gateway import Scrubber
from cascadebench.gateway.credentials import REDACTED, generate_token

MARKER = "independent-review-synthetic-marker%+"
#: Fixed: the parameter ids must be the same in every pytest-xdist worker.
TOKEN = "cbgw-Q7xK2mP9vL4nR8sT1wY6zB3cD5fG0hJ-_aeiou1"
SECRETS = [MARKER, FAKE_KEY, TOKEN, "x" * 8, 'ab/cd+ef=gh"ij-0123456789', "~!@#$%^&*()_+"]
PRINTABLE = st.text(alphabet=[chr(c) for c in range(0x21, 0x7F)], min_size=8, max_size=60)
HEX = settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


def encodings(data: bytes) -> list[bytes]:
    """Every way the standard library writes ``data`` as base64, with and without padding."""
    forms = [
        base64.b64encode(data),
        base64.urlsafe_b64encode(data),
        base64.standard_b64encode(data),
        binascii.b2a_base64(data, newline=False),
    ]
    return forms + [form.rstrip(b"=") for form in forms]


# ------------------------------------------------------------------------------------ base64


@pytest.mark.parametrize("secret", SECRETS)
def test_a_secret_encoded_on_its_own_is_found_in_every_base64_form(secret: str) -> None:
    scrubber = Scrubber([secret])
    for form in encodings(secret.encode()):
        assert scrubber.found_in(form), form
        assert scrubber.found_in(b"before " + form + b" after")
        assert form not in scrubber.data(b"x" + form + b"y")  # the core is replaced


@pytest.mark.parametrize("secret", SECRETS)
@pytest.mark.parametrize("before", range(6))
@pytest.mark.parametrize("after", range(4))
def test_a_secret_is_found_wherever_it_sits_in_a_longer_base64_text(
    secret: str, before: int, after: int
) -> None:
    """The three alignments of a base64 group, and the neighbours that change the edge characters."""
    scrubber = Scrubber([secret])
    data = b"a-prefix-of-any-bytes\x00\xfe"[:before] + secret.encode() + b"\x01\xfd\x7f\x80"[:after]
    for form in encodings(data):
        assert scrubber.found_in(form), (before, after, form)


def test_a_freshly_generated_token_is_found_in_every_base64_form_and_position() -> None:
    for _ in range(25):  # random each time: not a parameter id, which xdist needs to be stable
        token = generate_token()
        scrubber = Scrubber([token])
        for prefix in (b"", b"a", b"ab", b"Bearer ", b"user:"):
            for form in encodings(prefix + token.encode()):
                assert scrubber.found_in(form), (token, prefix, form)


def test_basic_authorization_with_the_key_as_the_password_is_found_and_redacted() -> None:
    scrubber = Scrubber([FAKE_KEY])
    header = "Authorization: Basic " + base64.b64encode(f"user:{FAKE_KEY}".encode()).decode()
    assert scrubber.found_in(header.encode())
    cleaned = scrubber.text(f"the provider answered: {header}")
    assert REDACTED in cleaned and not scrubber.found_in(cleaned.encode())
    assert cleaned.startswith("the provider answered: Authorization: Basic ")
    # the 5 bytes of "user:" put the secret 2 bytes into a group, the third alignment
    assert scrubber.found_in(base64.b64encode(b"user:" + FAKE_KEY.encode()))
    assert scrubber.found_in(base64.b64encode(b"u:" + FAKE_KEY.encode()))
    assert scrubber.found_in(base64.b64encode(b"us:" + FAKE_KEY.encode()))


@settings(parent=HEX)
@given(
    PRINTABLE,
    st.binary(max_size=7),
    st.binary(max_size=7),
    st.sampled_from(["standard", "urlsafe"]),
    st.booleans(),
)
def test_any_secret_is_found_in_any_base64_context(
    secret: str, before: bytes, after: bytes, alphabet: str, padded: bool
) -> None:
    # A secret that is a piece of the marker itself ("[REDACTE") is found in what replaces it.
    assume(secret not in REDACTED)
    scrubber = Scrubber([secret])
    data = before + secret.encode() + after
    form = base64.urlsafe_b64encode(data) if alphabet == "urlsafe" else base64.b64encode(data)
    form = form if padded else form.rstrip(b"=")
    assert scrubber.found_in(form)
    redacted = scrubber.data(form)
    assert REDACTED.encode() in redacted and len(redacted) < len(form) + 10
    # what is left of the encoded secret is too short to give it away: fewer than 5 characters
    # of the secret's own base64 (the unstable edges), never a stretch that decodes to the secret
    assert not scrubber.found_in(redacted)


@settings(parent=HEX)
@given(PRINTABLE, st.binary(max_size=7), st.binary(max_size=7))
def test_a_secrets_base64_is_not_found_in_the_base64_of_something_else(
    secret: str, before: bytes, after: bytes
) -> None:
    scrubber = Scrubber([secret])
    other = before + secret[::-1].encode() + after  # a different string of the same characters
    if secret.encode() in other:
        return  # a palindrome: the same string
    for form in encodings(other):
        assert not scrubber.found_in(form), (secret, form)


# -------------------------------------------------------------------- percent-encoding, hexadecimal


@pytest.mark.parametrize("secret", SECRETS)
def test_percent_encoded_and_hexadecimal_spellings_are_found(secret: str) -> None:
    scrubber = Scrubber([secret])
    raw = secret.encode()
    everything = "".join(f"%{byte:02X}" for byte in raw)
    spellings = {
        quote(secret, safe=""),
        quote(secret),
        quote(secret, safe="").lower() if quote(secret, safe="") != secret else secret,
        everything,
        everything.lower(),
        raw.hex(),
        raw.hex().upper(),
        json.dumps(secret)[1:-1],
    }
    for spelling in spellings:
        assert scrubber.found_in(spelling.encode()), spelling
        assert REDACTED in scrubber.text(f"<{spelling}>")
        assert spelling not in scrubber.text(f"<{spelling}>")
    # the reviewer's own two probes
    assert scrubber.found_in(quote(secret, safe="").encode("ascii"))
    assert scrubber.found_in(base64.b64encode(secret.encode("ascii")))


def test_lower_case_escapes_of_a_reserved_character_are_found() -> None:
    scrubber = Scrubber(["a/b+c=d&e"])  # quote(safe="") is a%2Fb%2Bc%3Dd%26e
    assert scrubber.found_in(b"a%2Fb%2Bc%3Dd%26e") and scrubber.found_in(b"a%2fb%2bc%3dd%26e")
    assert scrubber.found_in(b"a/b%2Bc%3Dd%26e")  # quote() keeps the slash


# ------------------------------------------------------------------------------ false positives


ORDINARY = [
    b"The quick brown fox jumps over the lazy dog. " * 40,
    b'{"model":"claude-opus-5-5","max_tokens":1000,"messages":[{"role":"user","content":"hello"}]}',
    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\nx-request-id: gw-0f3a9c11-00000007\r\n",
    base64.b64encode(bytes(range(256)) * 8),
    base64.urlsafe_b64encode(bytes(range(255, -1, -1)) * 8),
    ("0123456789abcdef" * 64).encode(),
    b"%41%42%43%44%45%46%47%48%49%4A%4B%4C" * 10,
    b"sk-ant-api03-" + b"A" * 90,
    b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
]


@pytest.mark.parametrize("secret", SECRETS)
def test_ordinary_text_and_other_encodings_are_not_mistaken_for_a_secret(secret: str) -> None:
    scrubber = Scrubber([secret])
    for text in ORDINARY:
        assert not scrubber.found_in(text), text[:40]
        assert scrubber.data(text) == text
    # another credential of the same shape, in every encoding
    other = secret[:-1] + ("Z" if secret[-1] != "Z" else "Y")
    for form in [other.encode(), *encodings(other.encode()), quote(other, safe="").encode()]:
        assert not scrubber.found_in(form), (other, form)


def test_a_secret_shorter_than_eight_characters_is_not_scrubbed_in_any_form() -> None:
    scrubber = Scrubber(["short"])
    assert not scrubber.found_in(b"short") and not scrubber.found_in(base64.b64encode(b"short"))
    assert scrubber.text("short") == "short"


def test_the_shortest_secret_still_has_a_base64_core_that_cannot_occur_by_chance() -> None:
    # 8 bytes: the least of the three cores is 10 base64 characters, 60 bits.
    scrubber = Scrubber(["12345678"])
    cores = [v for v in scrubber._variants if v not in ("12345678", "3132333435363738")]
    assert cores and all(len(core) >= 10 for core in cores if "%" not in core)


# ---------------------------------------------------------------------- through the gateway


def test_a_provider_that_echoes_the_key_in_base64_reaches_nobody(start_gateway) -> None:  # type: ignore[no-untyped-def]
    """The echo is redacted in what the client gets and in the request log, as the plain key is."""
    h = start_gateway()
    echoes = [
        base64.b64encode(FAKE_KEY.encode()).decode(),
        base64.urlsafe_b64encode(FAKE_KEY.encode()).decode().rstrip("="),
        base64.b64encode(f"x-api-key:{FAKE_KEY}".encode()).decode(),
    ]
    for echo in echoes:
        message = f"upstream said: Basic {echo} and {quote(FAKE_KEY, safe='')}"
        error = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
        h.mock.script(Reply(status=400, body=error, headers={"x-echo": echo}))
        response = h.post()
        seen = response.text + json.dumps(dict(response.headers))
        assert echo[10:-10] not in seen and "[REDACTED]" in seen
    log = h.config.request_log_path.read_text()
    for echo in echoes:
        assert echo[10:-10] not in log
    for path in (h.config.status_path, h.ledger.path, h.ledger.head_path):
        data = path.read_bytes()
        assert not any(form in data for echo in echoes for form in (echo.encode()[10:-10],))
