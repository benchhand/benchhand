# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""JSON with comments, read for the doctor (bead bhn-spbi9).

OpenCode reads ``opencode.json`` and ``opencode.jsonc`` and accepts comments and trailing commas in both
(https://opencode.ai/docs/config, "Format"). The doctor judges what OpenCode reads, so it reads those files too. No
JSONC reader is among the dependencies, and the format is small: ``strip`` turns the text into plain JSON by blanking
the comments and removing the commas that sit before a closing bracket, outside every string, and the one strict
parse (``install.parse_strict``) reads the rest. The install never writes JSONC; it refuses a folder that holds one."""

from __future__ import annotations

__all__ = ["strip"]

_QUOTE = '"'
_ESCAPE = "\\"


def strip(text: str) -> str:
    """``text`` as plain JSON: each ``//`` comment to the end of its line and each ``/* */`` comment replaced by a
    space (a newline stays, so a position still counts its lines), and each comma followed only by whitespace and a
    closing ``}`` or ``]`` dropped. ``ValueError`` for a block comment that never ends."""
    out: list[str] = []
    i, length = 0, len(text)
    while i < length:
        char = text[i]
        if char == _QUOTE:
            end = _string_end(text, i)
            out.append(text[i:end])
            i = end
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = length if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("a block comment never ends")
            out.append(" ")
            i = end + 2
        else:
            out.append(char)
            i += 1
    return _without_trailing_commas("".join(out))


def _string_end(text: str, start: int) -> int:
    """The index after the string that opens at ``start``; the end of ``text`` for one that never closes, which the
    JSON parse then refuses."""
    i = start + 1
    while i < len(text):
        if text[i] == _ESCAPE:
            i += 2
        elif text[i] == _QUOTE:
            return i + 1
        else:
            i += 1
    return len(text)


def _without_trailing_commas(text: str) -> str:
    out: list[str] = []
    i, length = 0, len(text)
    while i < length:
        char = text[i]
        if char == _QUOTE:
            end = _string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        if char == ",":
            j = i + 1
            while j < length and text[j] in " \t\r\n":
                j += 1
            if j < length and text[j] in "}]":
                i += 1
                continue
        out.append(char)
        i += 1
    return "".join(out)
