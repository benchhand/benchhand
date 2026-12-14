# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The payload lists the cut may shorten (spec 008, FR-037; research R11; data-model.md, "Payload marks for the cut").

A payload contract marks such a list with ``@extension("x-bounded", true)`` on the array property. This module finds
the marked lists of a payload contract: each as the path of property names from the payload to the list. It follows
``$ref`` through the packaged contracts and walks object properties only, since a mark under a combinator, a
conditional or an array's items is refused by the contract test (data-model.md), so no such list is shortened. A
contract that can't be read has no marked list, so nothing of its payload is shortened (fail closed)."""

from __future__ import annotations

from functools import cache
from typing import Any
from urllib.parse import urljoin

from benchhand_contracts import UnknownSchemaError, schema_at

MARK = "x-bounded"
MAX_REF_HOPS = 16
MAX_DEPTH = 8

Path = tuple[str, ...]


@cache
def marked_lists(payload_schema_id: str | None) -> tuple[Path, ...]:
    """The paths of the marked lists of the payload contract ``payload_schema_id`` names (a contract's ``$id`` with
    an optional fragment), in the order the contract declares them. Empty for None, for an id no packaged contract
    has, and for a contract with no mark."""
    if payload_schema_id is None:
        return ()
    try:
        node = schema_at(payload_schema_id)
    except UnknownSchemaError:
        return ()
    found: list[Path] = []
    _walk(node, payload_schema_id, (), found)
    return tuple(found)


def _walk(node: Any, base: str, path: Path, found: list[Path]) -> None:
    resolved = _resolve(node, base)
    if resolved is None or len(path) > MAX_DEPTH:
        return
    node, base = resolved
    properties = node.get("properties")
    if not isinstance(properties, dict):
        return
    for name, child in properties.items():
        _visit(child, base, (*path, name), found)


def _visit(child: Any, base: str, path: Path, found: list[Path]) -> None:
    resolved = _resolve(child, base)
    if resolved is None:
        return
    node, here = resolved
    marked = child.get(MARK) is True or node.get(MARK) is True
    if marked and node.get("type") == "array":
        found.append(path)
    elif not marked and node.get("type") == "object":
        _walk(node, here, path, found)


def _resolve(node: Any, base: str) -> tuple[dict[str, Any], str] | None:
    """``node`` with its ``$ref`` followed, and the contract id that relative references in it resolve against;
    None when it isn't an object schema, or a reference can't be followed."""
    for _ in range(MAX_REF_HOPS):
        if not isinstance(node, dict):
            return None
        ref = node.get("$ref")
        if not isinstance(ref, str):
            return node, base
        base = urljoin(base, ref)
        try:
            node = schema_at(base)
        except UnknownSchemaError:
            return None
    return None
