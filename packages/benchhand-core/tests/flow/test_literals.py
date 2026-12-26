# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The escapes CEL defines inside a string or bytes literal, as the literal scan reads them (spec 001, FR-064).

The scan fails closed: a literal with an escape CEL doesn't define is not one it is sure of, so the loader shows no
excerpt of the expression. Each row below gives the expression and either the content span of each literal the scan
found or None when it is unsure. A wrong escape length shows up as a literal that ends at the wrong quote.
"""

from __future__ import annotations

import pytest
from benchhand_core.flow.literals import scan

# Every row is written out: the escape, the digits it needs and the literal the scan finds. Offsets count the
# characters of the expression text.
CERTAIN = [
    # simple escapes: a backslash and one character, two long
    pytest.param(r'"\a"', [(1, 3)], id="simple-a"),
    pytest.param(r'"\b"', [(1, 3)], id="simple-b"),
    pytest.param(r'"\f"', [(1, 3)], id="simple-f"),
    pytest.param(r'"\n"', [(1, 3)], id="simple-n"),
    pytest.param(r'"\r"', [(1, 3)], id="simple-r"),
    pytest.param(r'"\t"', [(1, 3)], id="simple-t"),
    pytest.param(r'"\v"', [(1, 3)], id="simple-v"),
    pytest.param(r'"\\"', [(1, 3)], id="simple-backslash"),
    pytest.param(r'"\?"', [(1, 3)], id="simple-question"),
    pytest.param(r'"\`"', [(1, 3)], id="simple-backtick"),
    pytest.param("'\\''", [(1, 3)], id="simple-single-quote"),
    pytest.param('"\\""', [(1, 3)], id="simple-double-quote"),
    pytest.param('"a\\"b" + "c"', [(1, 5), (10, 11)], id="escaped-quote-does-not-end-the-literal"),
    # \x takes exactly two hex digits, upper or lower case
    pytest.param(r'"\x41" + "b"', [(1, 5), (10, 11)], id="x-two-digits"),
    pytest.param(r'"\X4f" + "b"', [(1, 5), (10, 11)], id="capital-x-two-digits"),
    pytest.param(r'"\xAF1"', [(1, 6)], id="x-takes-two-digits-and-no-more"),
    # \u takes four, \U eight
    pytest.param(r'"\u00e9" + "b"', [(1, 7), (12, 13)], id="u-four-digits"),
    pytest.param(r'"\u00E9AB"', [(1, 9)], id="u-takes-four-digits-and-no-more"),
    pytest.param(r'"\U0001F600" + "b"', [(1, 11), (16, 17)], id="capital-u-eight-digits"),
    pytest.param(r'"\U0001F6001"', [(1, 12)], id="capital-u-takes-eight-digits-and-no-more"),
    # octal takes three digits, up to \377
    pytest.param(r'"\000" + "b"', [(1, 5), (10, 11)], id="octal-000"),
    pytest.param(r'"\101" + "b"', [(1, 5), (10, 11)], id="octal-101"),
    pytest.param(r'"\377" + "b"', [(1, 5), (10, 11)], id="octal-377"),
    pytest.param(r'"\1011"', [(1, 6)], id="octal-takes-three-digits-and-no-more"),
    # bytes literals take \x and octal, as strings do
    pytest.param(r'b"\x41" + "b"', [(2, 6), (11, 12)], id="bytes-x"),
    pytest.param(r'b"\377"', [(2, 6)], id="bytes-octal"),
    pytest.param(r'B"\n"', [(2, 4)], id="bytes-simple"),
    # a raw literal keeps every backslash as it is, so no escape is read
    pytest.param(r'r"\z"', [(2, 4)], id="raw-undefined-escape"),
    pytest.param(r'r"\u12"', [(2, 6)], id="raw-short-u"),
    pytest.param(r'rb"\400"', [(3, 7)], id="raw-bytes-octal-too-high"),
    # a triple-quoted literal reads the same escapes
    pytest.param('"""\\x41"""', [(3, 7)], id="triple-x"),
]

UNSURE = [
    # \x, \u and \U need every digit, and hex ones
    pytest.param(r'"\x4"', id="x-one-digit"),
    pytest.param(r'"\x"', id="x-no-digits"),
    pytest.param(r'"\xg1"', id="x-not-hex"),
    pytest.param(r'"\X4"', id="capital-x-one-digit"),
    pytest.param(r'"\u004"', id="u-three-digits"),
    pytest.param(r'"\u00g1"', id="u-not-hex"),
    pytest.param(r'"\U0000004"', id="capital-u-seven-digits"),
    pytest.param(r'"\U0000004g"', id="capital-u-not-hex"),
    # bytes have no \u or \U, whatever digits follow
    pytest.param(r'b"\u0041"', id="bytes-u"),
    pytest.param(r'b"\U00000041"', id="bytes-capital-u"),
    # octal needs three digits and a first digit of 0 to 3
    pytest.param(r'"\10"', id="octal-two-digits"),
    pytest.param(r'"\1"', id="octal-one-digit"),
    pytest.param(r'"\400"', id="octal-above-377"),
    pytest.param(r'"\777"', id="octal-777"),
    pytest.param(r'"\189"', id="octal-with-an-eight"),
    pytest.param(r'"\8"', id="digit-eight"),
    # anything else
    pytest.param(r'"\z"', id="unknown-letter"),
    pytest.param(r'"\ "', id="backslash-space"),
    pytest.param('"\\', id="backslash-at-the-end"),
    pytest.param(r'"\e"', id="e-is-no-escape"),
]


@pytest.mark.parametrize(("text", "spans"), CERTAIN)
def test_an_escape_cel_defines_is_read_to_its_full_length(text: str, spans: list[tuple[int, int]]) -> None:
    result = scan(text)

    assert result.certain
    assert [(item.content_start, item.content_end) for item in result.literals] == spans


@pytest.mark.parametrize("text", UNSURE)
def test_an_escape_cel_does_not_define_leaves_the_scan_unsure(text: str) -> None:
    result = scan(text)

    assert not result.certain
    assert result.literals == ()
    assert not result.plain


def test_a_bad_escape_keeps_the_literals_found_before_it() -> None:
    result = scan(r'"ok" + "\z"')

    assert not result.certain
    assert [(item.content_start, item.content_end) for item in result.literals] == [(1, 3)]
    assert result.masked == frozenset({1, 2})
