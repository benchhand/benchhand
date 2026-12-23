# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cycles of a dependency graph, shared by the catalogue and the specs checkers so that both report them alike."""

from __future__ import annotations

from collections.abc import Iterator


def find_cycles(edges: dict[str, list[str]]) -> Iterator[list[str]]:
    """Each cycle of the graph once, from its first node in ``edges`` order: the nodes along it, the first again last."""
    done: set[str] = set()
    for start in edges:
        path = _cycle_from(start, edges, [], done)
        if path:
            yield path
            done.update(path)


def _cycle_from(node: str, edges: dict[str, list[str]], trail: list[str], done: set[str]) -> list[str]:
    if node in trail:
        return [*trail[trail.index(node) :], node]
    if node in done or node not in edges:
        return []
    for target in edges[node]:
        found = _cycle_from(target, edges, [*trail, node], done)
        if found:
            return found
    done.add(node)
    return []
