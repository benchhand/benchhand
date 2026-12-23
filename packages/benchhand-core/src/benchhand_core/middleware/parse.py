# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one strict parser of a call's arguments (spec 011, FR-067, FR-069; research R4).

Dispatch parses the raw argument bytes an edge hands the chain once it has found the tool and checked the surface,
so a refusal here takes the chain's audited path like any other dispatch refusal. The parsed value is plain
``dict`` and ``list``, as ``json.loads`` builds it: the form the contract validator checks and strict JSON mode
accepts. A refusal's message names no argument value."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, NoReturn

from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.limits import ENTRIES
from benchhand_core.middleware.step import JsonObject

MAX_ARGUMENTS_BYTES = ENTRIES["chain.max_arguments_bytes"].default
"""The byte bound on a call's arguments, the default of the registry entry ``chain.max_arguments_bytes``."""
MAX_ARGUMENTS_DEPTH = ENTRIES["chain.max_arguments_depth"].default
"""The depth bound on a call's arguments, the default of the registry entry ``chain.max_arguments_depth``. The
arguments object is level 1, and each object or array inside it adds a level."""


@dataclass(frozen=True)
class ArgumentBounds:
    """The byte and depth bounds one chain applies to a call's arguments: the registry defaults, or the values in
    force for a run (``--limit``, the user's file, the project's file; spec 009, FR-072)."""

    max_bytes: int = MAX_ARGUMENTS_BYTES
    max_depth: int = MAX_ARGUMENTS_DEPTH


DEFAULT_BOUNDS = ArgumentBounds()
"""The bounds a chain applies when no run gives its own."""

_SIGNIFICANT = re.compile(r'["\\\[\]{}]')
"""The characters the depth scan acts on; it skips every other character without a step of its own."""
_SURROGATE = re.compile("[\ud800-\udfff]")
"""A surrogate code point. The decoder joins an escaped pair into one code point, so any left is a lone one."""


class ArgumentsRefused(ValueError):
    """Arguments the parser refuses: ``code`` is ``chain.validation.arguments_too_large`` or
    ``chain.validation.argument_not_json``, and ``message`` names no argument value."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_arguments(raw: bytes, bounds: ArgumentBounds = DEFAULT_BOUNDS) -> JsonObject:
    """The JSON object in the UTF-8 bytes ``raw``. It is refused when it passes the byte or depth bound, repeats
    a key, holds ``NaN``, an infinity, a number that overflows to one, an integer longer than Python's digit
    limit or a lone surrogate, or isn't one JSON object."""
    if len(raw) > bounds.max_bytes:
        _too_large(f"The arguments are {len(raw)} bytes, over the bound of {bounds.max_bytes} bytes.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _not_json("The arguments are not valid UTF-8.")
    if nests_deeper_than(text, bounds.max_depth):
        _too_large(f"The arguments are nested deeper than {bounds.max_depth} levels.")
    value = _decoded(text)
    if not isinstance(value, dict):
        _not_json("The arguments are not a JSON object.")
    if _holds_lone_surrogate(value):
        _not_json("The arguments hold a lone surrogate, which is not valid Unicode.")
    return value


UNTERMINATED = "\0"
"""What ``outside_strings`` yields last when the text ends inside a string. No pattern matches it."""


def outside_strings(text: str, pattern: re.Pattern[str]) -> Iterator[str]:
    """Each match of ``pattern`` in the JSON ``text`` that stands outside a string, in order, then ``UNTERMINATED``
    when the text ends inside one. The quotes that open and close a string aren't yielded, and ``pattern`` must
    match ``"`` and ``\\``, the two characters that decide where a string ends. One linear pass over the text,
    malformed text included: it tracks whether it is inside a string and which character an escape consumes."""
    in_string = False
    escaped = -1  # the index of the character the last backslash in a string escapes
    for match in pattern.finditer(text):
        at, char = match.start(), match.group()
        if at == escaped:
            continue
        if in_string:
            if char == "\\":
                escaped = at + 1
            in_string = char != '"'
        elif char == '"':
            in_string = True
        else:
            yield char
    if in_string:
        yield UNTERMINATED


def nests_deeper_than(text: str, bound: int) -> bool:
    """Whether the brackets outside strings in the JSON ``text`` nest deeper than ``bound``, the outermost
    counting as one, counted before parsing, so a deep value never reaches the recursive parser. One linear pass
    over the text, malformed text included (``outside_strings``). The CEL host's manifest read shares it (spec 002,
    FR-048)."""
    depth = 0
    for char in outside_strings(text, _SIGNIFICANT):
        if char in "[{":
            depth += 1
            if depth > bound:
                return True
        elif char in "]}":
            depth -= 1
    return False


def _decoded(text: str) -> Any:
    try:
        return json.loads(
            text,
            object_pairs_hook=_unique_keys,
            parse_constant=_no_constant,
            parse_float=_finite_float,
            parse_int=_integer,
        )
    except ArgumentsRefused:
        raise
    except ValueError:
        _not_json("The arguments are not valid JSON.")


def _holds_lone_surrogate(value: Any) -> bool:
    """Whether a key or a string anywhere in ``value`` holds a lone surrogate, walked without recursion."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if _SURROGATE.search(item):
                return True
        elif isinstance(item, dict):
            pending.extend(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        _not_json("The arguments repeat a key in one object.")
    return value


def _no_constant(constant: str) -> NoReturn:
    _not_json(f"The arguments hold {constant}, which is not a JSON number.")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        _not_json("The arguments hold a number too large to be finite.")
    return value


def _integer(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        _not_json("The arguments hold an integer with more digits than the parser takes.")


def _too_large(message: str) -> NoReturn:
    raise ArgumentsRefused(codes.VALIDATION_ARGUMENTS_TOO_LARGE, message)


def _not_json(message: str) -> NoReturn:
    raise ArgumentsRefused(codes.VALIDATION_ARGUMENT_NOT_JSON, message)
