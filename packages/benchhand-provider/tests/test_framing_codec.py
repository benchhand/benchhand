# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The JSON codec of the provider protocol's framing: msgspec decodes a body, and ``json`` still decides what
msgspec refuses or can't prove free of duplicate keys. The reference here is ``json`` with the strict hooks, the
decoder this module had before msgspec."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from importlib.resources import files
from typing import Any

import msgspec
import pytest
from benchhand_provider import framing
from hypothesis import given, settings
from hypothesis import strategies as st

PARSE = "ParseError"
FRAMING = "FramingError"


def reference(body: bytes) -> tuple[str, Any]:
    """What ``json`` makes of ``body``, strictly, as a (kind, value) pair."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in items:
            if key in out:
                raise KeyError(key)
            out[key] = value
        return out

    def constant(name: str) -> Any:
        raise ValueError(name)

    try:
        text = body.decode("utf-8")
        if text.startswith("\ufeff"):
            return PARSE, None
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except KeyError:
        return FRAMING, None
    except RecursionError:
        return FRAMING, None
    except ValueError:  # a UnicodeDecodeError and a JSONDecodeError are ValueErrors
        return PARSE, None
    return ("ok", value) if framing.depth_of(value) <= framing.MAX_DEPTH else (FRAMING, None)


def outcome(body: bytes) -> tuple[str, Any]:
    try:
        return "ok", framing.loads_strict(body)
    except framing.ParseError:
        return PARSE, None
    except framing.FramingError:
        return FRAMING, None


def nested(depth: int) -> bytes:
    return b'{"a":' * depth + b"1" + b"}" * depth


def arrays(depth: int) -> bytes:
    return b"[" * depth + b"]" * depth


def empty_lists(depth: int) -> Any:
    return [] if depth == 1 else [empty_lists(depth - 1)]


def single_key_objects(depth: int) -> Any:
    return 1 if depth == 0 else {"a": single_key_objects(depth - 1)}


# (name, body, the outcome both msgspec-backed loads_strict and json give)
HOSTILE: list[tuple[str, bytes, tuple[str, Any]]] = [
    ("NaN", b"NaN", (PARSE, None)),
    ("NaN in an array", b"[NaN]", (PARSE, None)),
    ("Infinity", b"[Infinity]", (PARSE, None)),
    ("-Infinity", b'{"a":-Infinity}', (PARSE, None)),
    ("an exponent that overflows", b"1e400", ("ok", float("inf"))),
    ("a duplicate key", b'{"a":1,"a":2}', (FRAMING, None)),
    ("a duplicate key spelled with an escape", b'{"a":1,"\\u0061":2}', (FRAMING, None)),
    ("a duplicate key with a colon in it", b'{"x:y":1,"x:y":2}', (FRAMING, None)),
    ("a duplicate key in a nested object", b'[{"a":{"b":1,"b":2}}]', (FRAMING, None)),
    ("a duplicate key among escaped strings", b'{"x":"\\"q\\"","a\\n":1,"a\\n":2}', (FRAMING, None)),
    ("too deep a nesting among escaped strings", b'{"s":"\\"[[["}' + b"", ("ok", {"s": '"[[['})),
    ("the same key in two objects", b'[{"a":1},{"a":2}]', ("ok", [{"a": 1}, {"a": 2}])),
    ("colons inside strings", b'{"a":"b:c","d":":"}', ("ok", {"a": "b:c", "d": ":"})),
    ("an escaped quote before a colon", b'{"a\\\\":"\\"::"}', ("ok", {"a\\": '"::'})),
    ("an int past 2^64", b"123456789012345678901234567890", ("ok", 123456789012345678901234567890)),
    ("an int past 2^53", b"[9007199254740993]", ("ok", [9007199254740993])),
    ("a float past 2^53", b"9007199254740993.0", ("ok", 9007199254740992.0)),
    ("an int of 5000 digits", b"1" * 5000, (PARSE, None)),
    ("nesting of 64", arrays(64), ("ok", empty_lists(64))),
    ("nesting of 65 beside an escaped string", b'["\\n",' + arrays(64) + b"]", (FRAMING, None)),
    ("nesting of 65", arrays(65), (FRAMING, None)),
    ("nesting of 1000", arrays(1000), (FRAMING, None)),
    ("nesting of 100000", b"[" * 100000, (FRAMING, None)),
    ("object nesting of 64", nested(64), ("ok", single_key_objects(64))),
    ("object nesting of 65", nested(65), (FRAMING, None)),
    ("a byte that is never UTF-8", b"\xff", (PARSE, None)),
    ("non-UTF-8 inside a string", b'"\xc0\xaf"', (PARSE, None)),
    ("a UTF-8 encoded surrogate", b'"\xed\xa0\x80"', (PARSE, None)),
    ("a byte order mark", b"\xef\xbb\xbf{}", (PARSE, None)),
    ("a lone surrogate escape", b'"\\ud800"', ("ok", "\ud800")),
    ("a surrogate pair escape", b'"\\ud83d\\ude00"', ("ok", "\U0001f600")),
    ("a lone surrogate escape as a key", b'{"\\ud800":1}', ("ok", {"\ud800": 1})),
    ("an empty body", b"", (PARSE, None)),
    ("trailing text", b'{"a":1} x', (PARSE, None)),
    ("a trailing comma", b"[1,]", (PARSE, None)),
    ("a control character in a string", b'"\x01"', (PARSE, None)),
    (
        "leading whitespace",
        b' \t\r\n{"a":[1.0,1e2,-0,null,true]}',
        ("ok", {"a": [1.0, 100.0, 0, None, True]}),
    ),
    ("a vertical tab as whitespace", b"\x0b1", (PARSE, None)),
    ("a no-break space as whitespace", b"\xc2\xa01", (PARSE, None)),
]


@pytest.mark.parametrize(("name", "body", "expected"), HOSTILE, ids=[case[0] for case in HOSTILE])
def test_loads_strict_gives_what_json_gives_on_a_hostile_body(
    name: str, body: bytes, expected: tuple[str, Any]
) -> None:
    assert reference(body) == expected, name
    assert outcome(body) == expected, name


def packaged_messages() -> list[Any]:
    path = files("benchhand_contracts") / "examples" / "provider" / "protocol.examples.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return [m for case in cases for m in case["valid"]] + [
        bad["instance"] for case in cases for bad in case["invalid"]
    ]


def test_the_packaged_protocol_messages_are_a_corpus_worth_testing() -> None:
    assert len(packaged_messages()) >= 50


@pytest.mark.parametrize("ascii_only", [True, False])
@pytest.mark.parametrize("indent", [None, 2])
def test_msgspec_and_json_decode_every_packaged_protocol_message_identically(
    ascii_only: bool, indent: int | None
) -> None:
    for message in packaged_messages():
        body = json.dumps(message, ensure_ascii=ascii_only, indent=indent).encode("utf-8")
        assert msgspec.json.decode(body) == json.loads(body) == message
        assert outcome(body) == ("ok", message)


def test_a_valid_body_is_decoded_by_msgspec_and_never_reaches_json(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("json parsed a body msgspec could")

    monkeypatch.setattr(framing.json, "loads", refuse)
    body = b'{"jsonrpc":"2.0","id":1,"result":{"at":"12:30:00","n":[1,2.5,null],"t":"a:b"}}'
    assert framing.loads_strict(body) == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"at": "12:30:00", "n": [1, 2.5, None], "t": "a:b"},
    }


def test_a_duplicate_key_is_refused_with_its_name_whichever_decoder_found_it() -> None:
    with pytest.raises(framing.FramingError, match="duplicate key 'a'"):
        framing.loads_strict(b'{"b":"x:y","a":1,"a":2}')


@st.composite
def mutated_bodies(draw: st.DrawFn) -> bytes:
    """A valid body, with a run of bytes cut, inserted or replaced."""
    values = st.recursive(
        st.none()
        | st.booleans()
        | st.integers(-(2**70), 2**70)
        | st.floats(allow_nan=False, allow_infinity=False)
        | st.text(),
        lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=6), inner, max_size=4),
        max_leaves=20,
    )
    body = json.dumps(
        draw(values), ensure_ascii=draw(st.booleans()), indent=draw(st.sampled_from([None, 1]))
    ).encode()
    if not draw(st.booleans()):
        return body
    start = draw(st.integers(0, len(body)))
    stop = draw(st.integers(start, len(body)))
    junk = draw(
        st.sampled_from(
            [b"", b",", b":", b'"', b"\\", b"\xff", b"1e999", b"NaN", b"[", b"}", b'"a":1,"a":2,']
        )
    )
    return body[:start] + junk + body[stop:]


@settings(max_examples=400, deadline=None)
@given(body=mutated_bodies())
def test_loads_strict_agrees_with_json_on_generated_and_damaged_bodies(body: bytes) -> None:
    assert outcome(body) == reference(body)


@settings(max_examples=400, deadline=None)
@given(
    digits=st.text(alphabet="0123456789", min_size=1, max_size=30),
    fraction=st.text(alphabet="0123456789", min_size=1, max_size=30),
    exponent=st.integers(-330, 330),
)
def test_a_float_decodes_to_the_same_float_in_msgspec_and_json(
    digits: str, fraction: str, exponent: int
) -> None:
    body = f"[{digits.lstrip('0') or '0'}.{fraction}e{exponent}]".encode()
    assert outcome(body) == reference(body)


# What goes out stays the bytes json wrote: the bound `maxMessageBytes` is measured on them, and msgspec
# writes the same value in other bytes ("é" as two bytes, 1e22 as 1e22, NaN as null).
DUMPS: list[tuple[str, Any, bytes]] = [
    ("compact separators and key order", {"b": 1, "a": [True, None]}, b'{"b":1,"a":[true,null]}'),
    ("non-ASCII text", {"s": "\u00e9\u2028\x7f"}, b'{"s":"\\u00e9\\u2028\\u007f"}'),
    ("a character outside the BMP", ["\U0001f600"], b'["\\ud83d\\ude00"]'),
    ("a lone surrogate", ["\ud800"], b'["\\ud800"]'),
    ("a large exponent", [1e22, 1e16, 1.5e300], b"[1e+22,1e+16,1.5e+300]"),
    ("a small exponent", [1e-5, 1.2345e-5], b"[1e-05,1.2345e-05]"),
    ("a float that stays plain", [0.1, 100.0, -0.0], b"[0.1,100.0,-0.0]"),
    ("an int past 64 bits", [2**70], b"[1180591620717411303424]"),
]


@pytest.mark.parametrize(("name", "value", "expected"), DUMPS, ids=[case[0] for case in DUMPS])
def test_dumps_writes_the_bytes_json_writes(name: str, value: Any, expected: bytes) -> None:
    assert framing.dumps(value) == expected, name


def test_dumps_refuses_a_number_json_cant_write() -> None:
    with pytest.raises(ValueError, match="Out of range float values are not JSON compliant"):
        framing.dumps([float("nan")])


def large_body() -> bytes:
    rows = [
        {
            "id": i,
            "name": f"face-{i}",
            "area": i * 0.37,
            "pts": [i * 0.1, i * 0.2, i * 0.3],
            "at": "2026-01-01T12:30:00",
        }
        for i in range(20000)
    ]
    return framing.dumps({"jsonrpc": "2.0", "id": 1, "result": {"rows": rows}})


def best_of(work: Callable[[], object], runs: int = 7) -> float:
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.bench
def test_loads_strict_is_faster_than_json_on_a_megabyte_result() -> None:
    body = large_body()
    before = best_of(lambda: reference(body))
    after = best_of(lambda: framing.loads_strict(body))
    print(
        f"{len(body) / 1e6:.1f} MB body: json {before * 1000:.1f} ms, msgspec {after * 1000:.1f} ms, {before / after:.1f}x"
    )
    assert after < before / 1.5


def test_the_large_body_decodes_the_same_through_both_decoders() -> None:
    body = large_body()
    assert outcome(body) == reference(body)
