# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The name of the message that types an object node, and the JSON name protoc gives a field (see the rule in
``cel_scopes``)."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator

from .cel_scopes_model import _UNIONS, PROTO_ROOT, Location, _tokens
from .sources import SCHEMA_SUFFIX


def message_name(location: Location) -> str:
    """The full name of the message that types the object node at ``location`` (module docstring)."""
    package = location.rel_path.removesuffix(SCHEMA_SUFFIX).replace("/", ".").replace("-", "_")
    tokens = _tokens(location.pointer)
    if len(tokens) >= 2 and tokens[0] == "$defs":
        name, rest = _pascal(tokens[1]), tokens[2:]
    else:
        name, rest = _pascal(posixpath.basename(location.rel_path).removesuffix(SCHEMA_SUFFIX)), tokens
    return f"{PROTO_ROOT}.{package}.{name}{''.join(_name_parts(rest))}"


def _name_parts(tokens: list[str]) -> Iterator[str]:
    position = 0
    while position < len(tokens):
        token = tokens[position]
        if token in ("properties", "$defs") and position + 1 < len(tokens):
            yield _pascal(tokens[position + 1])
            position += 2
        elif token in (*_UNIONS, "allOf"):
            position += 2
        else:
            yield {"items": "Item", "additionalProperties": "Value"}.get(token, _pascal(token))
            position += 1


def _pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\-.]", name) if part)


def proto_json_name(name: str) -> str:
    """The JSON name protoc gives a field: without its underscores, each letter after one in upper case
    (``foo_bar`` and ``foo__bar`` are ``fooBar``, ``_foo`` is ``Foo``)."""
    parts: list[str] = []
    upper = False
    for character in name:
        if character == "_":
            upper = True
        else:
            parts.append(character.upper() if upper else character)
            upper = False
    return "".join(parts)
