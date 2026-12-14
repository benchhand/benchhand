# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Refuse published schemas whose definitions refer to each other in a cycle across files.

datamodel-codegen generates wrong models from a cross-file ``$ref`` cycle (docs/contract/cel.md), so the
generator stops before it runs. The unit is a definition, not a file: ``flow/flow`` and ``flow/activation``
may each refer to the other while no definition reaches itself. A definition that reaches itself within one
file is legal.
"""

from __future__ import annotations

import posixpath
from collections import deque
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import unquote

Node = tuple[str, str]
"""``(contract path, definition name)``; the name is ``""`` for the part of the schema outside ``$defs``."""

_DEFS_PREFIX = "/$defs/"


def find_ref_cycle(schemas: Mapping[str, dict[str, Any]]) -> tuple[Node, Node] | None:
    """Two definitions of different files that each reach the other through ``$ref``s, or ``None``.

    ``schemas`` maps a contract path (``flow/flow.schema.json``) to its schema. The pair is the first in
    sorted order, so the answer is the same on every run.
    """
    graph = _graph(schemas)
    reach = {node: _reachable(graph, node) for node in sorted(graph)}
    for node, reached in reach.items():
        for other in sorted(reached):
            if other[0] != node[0] and node in reach.get(other, ()):
                return node, other
    return None


def describe(cycle: tuple[Node, Node]) -> str:
    first, second = (_name(node) for node in cycle)
    return f"{cycle[0][0]} and {cycle[1][0]} refer to each other in a $ref cycle ({first} -> {second} -> {first})"


def _name(node: Node) -> str:
    return f"{node[0]}#{_DEFS_PREFIX}{node[1]}" if node[1] else node[0]


def _graph(schemas: Mapping[str, dict[str, Any]]) -> dict[Node, set[Node]]:
    graph: dict[Node, set[Node]] = {}
    for rel_path, schema in schemas.items():
        for name, part in _parts(schema):
            graph[(rel_path, name)] = {
                target for ref in _refs(part) if (target := _target(rel_path, name, ref, schemas)) is not None
            }
    return graph


def _parts(schema: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    """The schema outside ``$defs`` and each definition in it, as ``(name, subschema)``."""
    yield "", {key: value for key, value in schema.items() if key != "$defs"}
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        yield from ((str(name), part) for name, part in sorted(defs.items()))


def _target(rel_path: str, name: str, ref: str, schemas: Mapping[str, Any]) -> Node | None:
    file_part, _, fragment = ref.partition("#")
    target_path = (
        posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), file_part)) if file_part else rel_path
    )
    if target_path not in schemas:
        return None
    fragment = unquote(fragment)
    if not fragment.startswith(_DEFS_PREFIX):
        return (target_path, "")
    token = fragment[len(_DEFS_PREFIX) :].split("/", 1)[0].replace("~1", "/").replace("~0", "~")
    return (target_path, token)


def _refs(node: Any) -> Iterable[str]:
    if isinstance(node, list):
        for item in node:
            yield from _refs(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs(value)


def _reachable(graph: Mapping[Node, set[Node]], start: Node) -> set[Node]:
    seen: set[Node] = set()
    pending = deque(graph[start])
    while pending:
        node = pending.popleft()
        if node not in seen:
            seen.add(node)
            pending.extend(graph.get(node, ()))
    return seen
