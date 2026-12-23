# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a scope projects after its omissions: the refusals for a cycle of imports between contracts and for two
fields of one message with one JSON name, which ``buf`` would refuse without naming the scope."""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_contracts.finding import Finding

from .cel_scopes_model import Location, TypedScope
from .cel_scopes_names import proto_json_name
from .cel_scopes_walk import _not_structural, _Refusal, _walk_finding


def _projection_findings(scope: TypedScope, index: int) -> list[Finding]:
    """The refusals of what ``scope`` projects after its omissions, which ``buf`` would otherwise refuse without
    naming the scope: a cycle of imports between contracts, and two fields of a message with one JSON name.
    A message that reaches itself within one contract is legal: proto3 resolves it within the file."""
    pointer = f"/scopes/{index}"
    refusals = [*_import_cycle_refusals(scope), *_json_name_refusals(scope)]
    return [_walk_finding(refusal, pointer) for refusal in refusals]


def _import_edges(scope: TypedScope) -> dict[str, dict[str, Location]]:
    """For each contract of ``scope``, the other contracts its messages' fields reach, each with the first
    field that does, in message and field order."""
    by_name = {message.full_name: message for message in scope.messages}
    edges: dict[str, dict[str, Location]] = {}
    for message in scope.messages:
        source = message.source.rel_path
        targets = edges.setdefault(source, {})
        for field_ in message.fields:
            leaf = field_.type.element or field_.type
            target = by_name[leaf.name].source.rel_path if leaf.kind == "message" else source
            if target != source:
                targets.setdefault(target, message.source.child("properties", field_.name))
    return edges


def _import_cycle_refusals(scope: TypedScope) -> list[_Refusal]:
    """One refusal per cycle of imports, at the field of its first import, naming every contract and field of
    the cycle. The cycles are found by iteration: each found cycle's contracts leave the graph."""
    edges = _import_edges(scope)
    graph = {source: set(targets) for source, targets in edges.items()}
    refusals = []
    for _ in range(len(graph)):
        graph = _on_cycles(graph)
        if not graph:
            break
        cycle = _one_cycle(graph)
        fields = [edges[source][target] for source, target in zip(cycle, [*cycle[1:], cycle[0]], strict=True)]
        chain = " -> ".join([*cycle, cycle[0]])
        others = ", ".join(str(location) for location in fields[1:])
        reason = f"the contracts import each other in a cycle ({chain}), through this field and {others}"
        refusals.append(_not_structural(fields[0], reason))
        graph = {node: targets - set(cycle) for node, targets in graph.items() if node not in cycle}
    return refusals


def _on_cycles(graph: Mapping[str, set[str]]) -> dict[str, set[str]]:
    """``graph`` without, until none is left, each node that no edge enters or leaves. Each node left has an
    edge to another node left, so a walk along the edges comes back to a node it has passed."""
    nodes = set(graph)
    for _ in range(len(graph) + 1):
        incoming = {target for node in nodes for target in graph[node] if target in nodes}
        kept = {node for node in nodes if node in incoming and graph[node] & nodes}
        if kept == nodes:
            break
        nodes = kept
    return {node: graph[node] & nodes for node in sorted(nodes)}


def _one_cycle(graph: Mapping[str, set[str]]) -> list[str]:
    """A cycle of ``graph``, which ``_on_cycles`` left: the walk from its first node along each node's first
    edge, from the node it reaches twice."""
    node = min(graph)
    path: list[str] = []
    seen: dict[str, int] = {}
    while node not in seen:
        seen[node] = len(path)
        path.append(node)
        node = min(graph[node])
    return path[seen[node] :]


def _json_name_refusals(scope: TypedScope) -> list[_Refusal]:
    refusals = []
    for message in scope.messages:
        first: dict[str, str] = {}
        for field_ in message.fields:
            json_name = proto_json_name(field_.name)
            other = first.setdefault(json_name, field_.name)
            if other != field_.name:
                where = message.source.child("properties", field_.name)
                reason = (
                    f"it and {message.source.child('properties', other)} have the same JSON name "
                    f"{json_name}, which proto3 refuses in one message"
                )
                refusals.append(_not_structural(where, reason))
    return refusals
