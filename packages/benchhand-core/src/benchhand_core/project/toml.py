# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Parse one project TOML file, or name why it can't be (design-v8.3 §2, representable or not; bead bhn-yxm1r.3).

A TOML parse error is unrepresentable input: the file can't be one document per key, so a named save refuses it
with ``save.invalid``, naming the file, the line and the column. v4's ``process = "fdm"`` followed by
``[process.fdm]`` is one: TOML can't hold a key that is both a string and a table. The parser's own message can
quote the source, so the finding keeps only its position.

The capped read is :mod:`benchhand_core.project.read`, the loaders and the ``+++`` front matter are
:mod:`benchhand_core.project.load`, and the split assembly is :mod:`benchhand_core.project.assembly` (M1.4)."""

from __future__ import annotations

import re
import tomllib
from itertools import islice
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.config.lines import MAX_DEPTH, parse_error_position
from benchhand_core.record.finding import Severity

SAVE_INVALID = "save.invalid"

_KEY = r"""(?:[A-Za-z0-9_-]+|"(?:[^"\\\n]|\\.)*"|'[^'\n]*')"""
_KEY_PART = re.compile(_KEY)
_DOTTED = rf"{_KEY}(?:[ \t]*\.[ \t]*{_KEY})*"
_KEY_LINE = re.compile(
    rf"^[ \t]*(?:\[\[?[ \t]*(?P<header>{_DOTTED})[ \t]*\]|(?P<key>{_DOTTED}))", re.MULTILINE
)


def _parts(dotted: str) -> int:
    """The parts of a dotted key, counted up to ``MAX_DEPTH + 1``."""
    return sum(1 for _ in islice(_KEY_PART.finditer(dotted), MAX_DEPTH + 1))


def deep_key_position(text: str) -> tuple[int, int] | None:
    """The 1-based line and column of the first key whose path nests past ``MAX_DEPTH`` levels: its own parts
    plus those of the table header above it, or ``None``. A cheap scan of the lines that open with a key or a
    header, run before ``tomllib`` reads ``text``. The parser holds a tuple of every prefix of each dotted key
    in a set until it finishes, so distinct deeply dotted keys cost memory that grows with the square of their
    depth, and the 4 MiB cap on size doesn't bound it. A key path past the cap is refused anyway once the
    document parses (:func:`benchhand_core.project.load.too_deep_finding`). A header is judged only by the keys
    under it, a line inside a multi-line string that reads as a key is judged like one, and an inline table's
    keys aren't scanned."""
    header = 0
    for found in _KEY_LINE.finditer(text):
        if found["header"] is not None:
            header = _parts(found["header"])
        elif header + _parts(found["key"]) > MAX_DEPTH:
            start = found.start("key")
            return text.count("\n", 0, start) + 1, start - text.rfind("\n", 0, start)
    return None


def parse_toml(path: str, text: str, *, line_offset: int = 0) -> dict[str, Any] | Finding:
    """The document ``text`` holds, or a ``save.invalid`` finding at the parse error's line and column.

    ``path`` is the file's path relative to the project folder, as the finding names it. ``line_offset`` is the
    number of lines of the file above ``text``, so a decision's front matter names its line in the file. Two refusals have no
    position, so their finding names only the file: an integer too long to convert, a plain ``ValueError``, and
    nesting past the interpreter's recursion limit, a ``RecursionError``. Neither error says where it is. A key whose
    path is deeper than ``MAX_DEPTH`` is refused before the parser reads anything, at the key (:func:`deep_key_position`)."""
    deep = deep_key_position(text)
    if deep is not None:
        return Finding(
            code=SAVE_INVALID,
            severity=Severity.error,
            path=path,
            line=deep[0] + line_offset,
            column=deep[1],
            message=f"{path} has a key nested deeper than {MAX_DEPTH} levels, so it isn't read",
        )
    try:
        return tomllib.loads(text)
    except (
        ValueError,
        RecursionError,
    ) as error:  # TOMLDecodeError is a ValueError, as is an overlong integer.
        line, column = parse_error_position(error, text)
        message = f"{path} isn't valid TOML, so it can't be saved as a version"
        if line is None:
            return Finding(code=SAVE_INVALID, severity=Severity.error, path=path, message=message)
        return Finding(
            code=SAVE_INVALID,
            severity=Severity.error,
            path=path,
            line=line + line_offset,
            column=column,
            message=message,
        )
