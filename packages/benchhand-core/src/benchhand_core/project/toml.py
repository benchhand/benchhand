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

import tomllib
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.config.lines import parse_error_position
from benchhand_core.record.finding import Severity

SAVE_INVALID = "save.invalid"

MAX_DEPTH = 64
"""The most levels of tables and arrays a project file holds or an edit builds: far past any project file, and well
under the interpreter's recursion limit, which a deeper document meets in the contract engine, tomlkit and the
reader of key positions. A header such as ``[a.a.a. ...]`` is deep in a few bytes, so the cap on size doesn't
bound it."""


def parse_toml(path: str, text: str, *, line_offset: int = 0) -> dict[str, Any] | Finding:
    """The document ``text`` holds, or a ``save.invalid`` finding at the parse error's line and column.

    ``path`` is the file's path relative to the project folder, as the finding names it. ``line_offset`` is the
    number of lines of the file above ``text``, so a decision's front matter names its line in the file. Two refusals have no
    position, so their finding names only the file: an integer too long to convert, a plain ``ValueError``, and
    nesting past the interpreter's recursion limit, a ``RecursionError``. Neither error says where it is."""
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


def depth_over(value: Any, limit: int) -> int:
    """The levels of mappings and lists ``value`` nests, counted up to ``limit + 1``: a deeper value, or one that
    holds itself, stops the count there, and it takes no recursion."""
    deepest = 0
    work: list[tuple[Any, int]] = [(value, 0)]
    while work and deepest <= limit:
        node, level = work.pop()
        if isinstance(node, dict):
            children = list(node.values())
        elif isinstance(node, (list, tuple)):
            children = list(node)
        else:
            continue
        deepest = max(deepest, level + 1)
        work.extend((child, level + 1) for child in children)
    return deepest
