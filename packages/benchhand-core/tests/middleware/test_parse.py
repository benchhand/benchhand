# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The strict parser of spec 011 (FR-067, FR-069; research R4): the byte and depth bounds, a repeated key, NaN,
the infinities, an overflowing number, an over-long integer and a lone surrogate are refused, the depth scan is
linear, and the value is plain ``dict`` and ``list``."""

from __future__ import annotations

import sys

import pytest
from benchhand_core.middleware import findings
from benchhand_core.middleware.parse import (
    MAX_ARGUMENTS_BYTES,
    MAX_ARGUMENTS_DEPTH,
    ArgumentsRefused,
    parse_arguments,
)
from depth_scan_support import count_scan_steps

SEED = "seed-51c2"


def nested(levels: int) -> bytes:
    """An arguments object ``levels`` deep: the object itself, then arrays inside it."""
    return ('{"a":' + "[" * (levels - 1) + "]" * (levels - 1) + "}").encode()


def padded(size: int) -> bytes:
    """An arguments object of exactly ``size`` bytes."""
    frame = b'{"pad":""}'
    return frame[:-2] + b"x" * (size - len(frame)) + frame[-2:]


def refusal(raw: bytes) -> ArgumentsRefused:
    with pytest.raises(ArgumentsRefused) as refused:
        parse_arguments(raw)
    return refused.value


def test_the_value_is_plain_dict_and_list() -> None:
    value = parse_arguments(b'{"list": [1, {"inner": true}], "object": {"text": "x"}}')

    assert type(value) is dict
    assert type(value["list"]) is list
    assert type(value["list"][1]) is dict
    assert type(value["object"]) is dict
    assert value == {"list": [1, {"inner": True}], "object": {"text": "x"}}


def test_a_repeated_key_is_refused_as_not_json() -> None:
    refused = refusal(b'{"inner": {"a": 1, "a": 2}}')

    assert refused.code == findings.VALIDATION_ARGUMENT_NOT_JSON


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_the_infinities_are_refused_as_not_json(constant: str) -> None:
    refused = refusal(f'{{"value": {constant}}}'.encode())

    assert refused.code == findings.VALIDATION_ARGUMENT_NOT_JSON


@pytest.mark.parametrize("raw", [b"[1, 2]", b'"text"', b"", b"{", b"\xff{}"])
def test_anything_but_one_json_object_is_refused_as_not_json(raw: bytes) -> None:
    assert refusal(raw).code == findings.VALIDATION_ARGUMENT_NOT_JSON


def test_the_byte_bound_admits_its_bound_and_refuses_one_byte_more() -> None:
    assert parse_arguments(padded(MAX_ARGUMENTS_BYTES))["pad"]

    assert refusal(padded(MAX_ARGUMENTS_BYTES + 1)).code == findings.VALIDATION_ARGUMENTS_TOO_LARGE


def test_the_depth_bound_admits_its_bound_and_refuses_one_level_more() -> None:
    assert parse_arguments(nested(MAX_ARGUMENTS_DEPTH))

    assert refusal(nested(MAX_ARGUMENTS_DEPTH + 1)).code == findings.VALIDATION_ARGUMENTS_TOO_LARGE


def test_brackets_inside_strings_count_no_depth() -> None:
    text = "[{" * MAX_ARGUMENTS_DEPTH + '\\"'

    assert parse_arguments(f'{{"text": "{text}"}}'.encode()) == {"text": text.replace('\\"', '"')}


def test_a_value_deeper_than_the_parser_can_recurse_is_refused_as_too_large() -> None:
    assert refusal(b'{"a":' + b"[" * 100_000 + b"]" * 100_000 + b"}").code == (
        findings.VALIDATION_ARGUMENTS_TOO_LARGE
    )


def test_an_escaped_quote_keeps_the_brackets_after_it_inside_the_string() -> None:
    text = '\\"' + "[" * (MAX_ARGUMENTS_DEPTH + 1)

    assert parse_arguments(f'{{"text": "{text}"}}'.encode()) == {"text": text.replace('\\"', '"')}


def test_an_escaped_backslash_ends_its_escape_so_the_brackets_after_the_string_count() -> None:
    deep = "[" * MAX_ARGUMENTS_DEPTH + "]" * MAX_ARGUMENTS_DEPTH

    assert refusal(f'{{"a": "\\\\", "b": {deep}}}'.encode()).code == findings.VALIDATION_ARGUMENTS_TOO_LARGE


def exactly_the_bound(prefix: str, run: str) -> bytes:
    """``prefix`` then ``run`` repeated, cut to exactly the byte bound."""
    return (prefix + run * (MAX_ARGUMENTS_BYTES // len(run) + 1)).encode()[:MAX_ARGUMENTS_BYTES]


# Each case with the steps its depth scan takes: one for each of the 1,048,574 characters the scan acts on, and
# 382 where the brackets pass the depth bound and the scan stops.
ADVERSARIAL = {
    "quote-backslash runs": (exactly_the_bound('{"a":', '"\\'), 1_048_574),
    "escaped quotes in an unterminated string": (exactly_the_bound('{"a":"', '\\"'), 1_048_574),
    "a run of backslashes": (exactly_the_bound('{"a":"', "\\"), 1_048_574),
    "a run of quotes": (exactly_the_bound('{"a":', '"'), 1_048_574),
    "brackets between unterminated strings": (exactly_the_bound('{"a":', '["\\'), 382),
}


@pytest.mark.parametrize(
    ("raw", "steps"),
    [pytest.param(raw, steps, id=name) for name, (raw, steps) in ADVERSARIAL.items()],
)
def test_the_depth_scan_of_a_bound_sized_adversarial_input_takes_one_step_for_each_character_it_acts_on(
    raw: bytes, steps: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The scan that matched each string with a backtracking pattern took 19 s on 64 KiB of quote-backslash runs
    # and grew with the square of the size. One linear pass takes one step for each character it acts on, so the
    # work is counted, not timed.
    assert len(raw) == MAX_ARGUMENTS_BYTES
    scan = count_scan_steps(monkeypatch)

    refused = refusal(raw)

    assert scan.taken == steps
    assert refused.code in {findings.VALIDATION_ARGUMENT_NOT_JSON, findings.VALIDATION_ARGUMENTS_TOO_LARGE}


@pytest.mark.parametrize("number", ["1e400", "-1e999", "1.8e308"])
def test_a_number_that_overflows_to_an_infinity_is_refused_as_not_json(number: str) -> None:
    refused = refusal(f'{{"value": [{number}]}}'.encode())

    assert refused.code == findings.VALIDATION_ARGUMENT_NOT_JSON
    assert "finite" in refused.message


def test_a_number_that_underflows_is_a_finite_zero() -> None:
    assert parse_arguments(b'{"value": 1e-400}') == {"value": 0.0}


def test_an_integer_over_the_digit_limit_is_refused_as_not_json() -> None:
    refused = refusal(b'{"value": ' + b"9" * (sys.get_int_max_str_digits() + 1) + b"}")

    assert refused.code == findings.VALIDATION_ARGUMENT_NOT_JSON
    assert "digits" in refused.message


@pytest.mark.parametrize(
    "raw",
    [
        rb'{"value": "\ud800"}',
        rb'{"\udc00": 1}',
        rb'{"value": ["x", {"in": "a\udfffb"}]}',
        rb'{"v": "\ude00\ud83d"}',
    ],
)
def test_an_escaped_lone_surrogate_is_refused_as_not_json(raw: bytes) -> None:
    refused = refusal(raw)

    assert refused.code == findings.VALIDATION_ARGUMENT_NOT_JSON
    assert "surrogate" in refused.message


def test_an_escaped_surrogate_pair_is_one_code_point() -> None:
    assert parse_arguments(rb'{"value": "\ud83d\ude00"}') == {"value": "\N{GRINNING FACE}"}


@pytest.mark.parametrize(
    "raw",
    [f'{{"{SEED}": 1, "{SEED}": 2}}'.encode(), f'{{"{SEED}": NaN}}'.encode(), f'["{SEED}"]'.encode()],
)
def test_a_refusal_names_no_argument_value(raw: bytes) -> None:
    refused = refusal(raw)

    assert SEED not in refused.message
    assert SEED not in str(refused)
