# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each character of a TOML string value sits in the file, so a finding about a condition points at the
character the checker names (design-v8.7 section 5, Flow graph; M1.4's `config/lines.py` gives only each key's
position).

`string_offsets` reads the string that follows a key's `=`: a basic or literal string, on one line or in
triple quotes. It gives the offset in the text of each character of the string's value, an escape counting as
one character at its backslash. It checks its own reading against the value the parser gave, and gives None when
the two differ, so a finding then names the key and shows no excerpt (fail closed)."""

from __future__ import annotations

import re

_SIMPLE = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", "e": "\x1b", '"': '"', "\\": "\\"}
_HEX_LENGTH = {"x": 2, "u": 4, "U": 8}
_LINE_ENDING_BACKSLASH = re.compile(r"[ \t]*\r?\n[ \t\r\n]*")
_EQUALS = re.compile(r"[ \t]*=[ \t]*")


def string_offsets(text: str, key_start: int, value: object) -> list[int] | None:
    """The offset of each character of the string value of the key at `key_start`, or None when `value` isn't the
    string the text holds there."""
    if not isinstance(value, str):
        return None
    after = _after_key(text, key_start)
    if after is None:
        return None
    read = _read(text, after)
    if read is None:
        return None
    offsets, decoded = read
    return offsets if decoded == value else None


def _after_key(text: str, start: int) -> int | None:
    """The offset where the value starts: past the key's name (bare or quoted) and its `=`."""
    at = start
    if text.startswith(('"', "'"), at):
        end = text.find(text[at], at + 1)
        if end < 0:
            return None
        at = end + 1
    else:
        match = re.compile(r"[A-Za-z0-9_-]+").match(text, at)
        if match is None:
            return None
        at = match.end()
    equals = _EQUALS.match(text, at)
    return None if equals is None else equals.end()


def _read(text: str, at: int) -> tuple[list[int], str] | None:
    quote = text[at : at + 1]
    if quote not in ('"', "'"):
        return None
    triple = text.startswith(quote * 3, at)
    start = at + (3 if triple else 1)
    if triple:
        start = _after_first_newline(text, start)
    return _body(text, start, quote, triple)


def _after_first_newline(text: str, start: int) -> int:
    for newline in ("\r\n", "\n"):
        if text.startswith(newline, start):
            return start + len(newline)
    return start


def _body(text: str, start: int, quote: str, triple: bool) -> tuple[list[int], str] | None:
    offsets: list[int] = []
    decoded: list[str] = []
    at = start
    close = quote * 3 if triple else quote
    while at < len(text):
        if text.startswith(close, at) and not (triple and text.startswith(quote, at + 3)):
            return offsets, "".join(decoded)
        step = _character(text, at, quote, triple)
        if step is None:
            return None
        char, length = step
        if char is not None:
            offsets.append(at)
            decoded.append(char)
        at += length
    return None


def _character(text: str, at: int, quote: str, triple: bool) -> tuple[str | None, int] | None:
    """The character at `at` and the length of its source, `(None, length)` for source that gives none (a trimmed
    line ending), or None when the text isn't one this reading is sure of."""
    char = text[at]
    if char == "\n" and not triple:
        return None
    if char == "\r":
        return ("\n", 2) if text.startswith("\r\n", at) and triple else None
    if char != "\\" or quote == "'":
        return char, 1
    return _escape(text, at, triple)


def _escape(text: str, at: int, triple: bool) -> tuple[str | None, int] | None:
    following = text[at + 1 : at + 2]
    if triple:
        trimmed = _LINE_ENDING_BACKSLASH.match(text, at + 1)
        if trimmed is not None:
            return None, 1 + trimmed.end() - trimmed.start()
    if following in _SIMPLE:
        return _SIMPLE[following], 2
    length = _HEX_LENGTH.get(following)
    digits = text[at + 2 : at + 2 + length] if length else ""
    if length and len(digits) == length and re.fullmatch(r"[0-9A-Fa-f]+", digits):
        try:
            return chr(int(digits, 16)), 2 + length
        except ValueError:
            return None
    return None
