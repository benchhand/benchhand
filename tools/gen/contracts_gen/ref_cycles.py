# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Refuse published schemas whose definitions refer to each other in a cycle across files.

datamodel-codegen generates wrong models from a cross-file ``$ref`` cycle (docs/contract/cel.md), so the
generator stops before it runs. The unit is the subschema a ``$ref`` points at, not a file: ``flow/flow`` and
``flow/activation`` may each refer to the other while no subschema reaches itself. A subschema that reaches
itself within one file is legal. Only schema positions are followed; ``examples``, ``default``, ``const`` and
``enum`` hold instance data, so a ``$ref`` string there is not a reference.
"""

from __future__ import annotations

import posixpath
from collections import deque
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import unquote

from .normalise import DATA_KEYWORDS, SCHEMA_MAPS

Node = tuple[str, str]
"""``(contract path, JSON pointer of a subschema)``; the pointer is ``""`` for the whole file."""

_DEFS = "$defs"


def find_ref_cycle(schemas: Mapping[str, dict[str, Any]]) -> list[Node] | None:
    """The nodes of a ``$ref`` cycle that spans more than one file, in order, or ``None``.

    ``schemas`` maps a contract path (``flow/flow.schema.json``) to its schema. The last node refers to the
    first. The cycle is the first found in sorted order, so the answer is the same on every run.
    """
    graph = _graph(schemas)
    for node in sorted(graph):
        paths = _paths(graph, node)
        for other in sorted(paths):
            if other[0] != node[0] and (back := _paths(graph, other).get(node)):
                return paths[other] + back[1:-1]
    return None


def describe(cycle: list[Node]) -> str:
    files = list(dict.fromkeys(path for path, _ in cycle))
    names = " -> ".join(_name(node) for node in [*cycle, cycle[0]])
    return f"{_join(files)} refer to each other in a $ref cycle ({names})"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _name(node: Node) -> str:
    return f"{node[0]}#{node[1]}" if node[1] else node[0]


def _graph(schemas: Mapping[str, dict[str, Any]]) -> dict[Node, set[Node]]:
    """Each subschema a ``$ref`` can reach, with the subschemas the ``$ref``s inside it point at."""
    pending = deque(_seeds(schemas))
    graph: dict[Node, set[Node]] = {}
    while pending:
        node = pending.popleft()
        if node in graph:
            continue
        rel_path, pointer = node
        part = _resolve(schemas[rel_path], pointer)
        targets = (_target(rel_path, ref, schemas) for ref in _refs(part))
        graph[node] = {target for target in targets if target is not None}
        pending.extend(graph[node])
    return graph


def _seeds(schemas: Mapping[str, dict[str, Any]]) -> Iterable[Node]:
    for rel_path, schema in sorted(schemas.items()):
        yield rel_path, ""
        defs = schema.get(_DEFS)
        if isinstance(defs, dict):
            yield from ((rel_path, f"/{_DEFS}/{_escape(str(name))}") for name in sorted(defs))


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _resolve(schema: Any, pointer: str) -> Any:
    """The subschema at ``pointer``, or ``None`` when there is none."""
    node = schema
    for token in pointer.split("/")[1:]:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            return None
    return node


def _target(rel_path: str, ref: str, schemas: Mapping[str, Any]) -> Node | None:
    file_part, _, fragment = ref.partition("#")
    target_path = (
        posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), file_part)) if file_part else rel_path
    )
    fragment = unquote(fragment)
    if target_path not in schemas or (fragment and not fragment.startswith("/")):
        return None
    return target_path, fragment


def _refs(node: Any) -> Iterable[str]:
    """The ``$ref`` of ``node`` and of each schema below it, not looking into data or ``$defs``."""
    if isinstance(node, list):
        for item in node:
            yield from _refs(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            elif key not in DATA_KEYWORDS and key != _DEFS:
                yield from _refs_below(key, value)


def _refs_below(key: str, value: Any) -> Iterable[str]:
    if key in SCHEMA_MAPS and isinstance(value, dict):
        for item in value.values():
            yield from _refs(item)
    else:
        yield from _refs(value)


def _paths(graph: Mapping[Node, set[Node]], start: Node) -> dict[Node, list[Node]]:
    """The shortest path from ``start`` to each node it reaches, both ends included."""
    paths: dict[Node, list[Node]] = {}
    pending = deque([[start]])
    while pending:
        path = pending.popleft()
        for node in sorted(graph.get(path[-1], ())):
            if node not in paths:
                paths[node] = [*path, node]
                pending.append(paths[node])
    return paths
