# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The group map a ``solver/density`` request names, checked against its mesh, and the request in its terms.

The map is the core's own copy of what ``solver/mesh`` wrote (``SolverGroupMap``). The provider refuses a request
with ``invalid-params`` (protocol, the ``solver`` kind) when:

- the map breaks ``SolverGroupMap``, or its ``meshSha256`` isn't the digest of the mesh's bytes;
- a node or element id of the map isn't in the mesh;
- a group the request names isn't in the map, or has another role there: a held group must be ``held``, a loaded
  one ``loaded`` and a kept one ``keep``;
- a loaded group holds no node, or shares a node with a held group, whose support would take part of its force.

Every failure is a :class:`GroupError` with that message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import numpy as np
from benchhand_provider import contract
from numpy.typing import NDArray

from .mesh import Mesh, read_bounded

MAX_GROUP_MAP_BYTES = 64 * 1024**2
"""The largest group map the provider reads: a fixed read cap (ADR-0026)."""
MAP_DEFINITION = "SolverGroupMap"


class GroupError(ValueError):
    """The group map or a group of the request is refused: the message says why."""


@dataclass(frozen=True)
class Group:
    """One group of the map, as indices into the mesh's ``points`` and ``elements``."""

    role: str
    nodes: NDArray[np.int64]
    elements: NDArray[np.int64]


def read_group_map(path: str, mesh: Mesh, mesh_sha256: str) -> dict[int, Group]:
    """The groups of the map at ``path`` by id, checked against ``mesh``, whose bytes have ``mesh_sha256``."""
    body = read_bounded(path, MAX_GROUP_MAP_BYTES, "group map")
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GroupError("the input's group map is not JSON") from None
    found = contract.check(MAP_DEFINITION, value)
    if found:
        first = found[0]
        raise GroupError(f"the group map breaks {MAP_DEFINITION} at {first.pointer or '/'}: {first.message}")
    if value["meshSha256"] != mesh_sha256:
        raise GroupError("the group map's meshSha256 isn't the digest of the mesh")
    groups: dict[int, Group] = {}
    for entry in value["groups"]:
        if entry["id"] in groups:
            raise GroupError(f"the group map holds group {entry['id']} twice")
        groups[entry["id"]] = Group(
            role=entry["role"],
            nodes=_indices(mesh.node_ids, entry["nodes"], f"group {entry['id']} names node"),
            elements=_indices(mesh.element_ids, entry["elements"], f"group {entry['id']} names element"),
        )
    return groups


def _indices(ids: NDArray[np.int64], wanted: list[int], what: str) -> NDArray[np.int64]:
    """The positions of ``wanted`` in ``ids``, which is sorted for nodes and in file order for elements."""
    order = np.argsort(ids, kind="stable")
    asked = np.asarray(wanted, dtype=np.int64)
    at = np.minimum(np.searchsorted(ids, asked, sorter=order), len(ids) - 1)
    missing = asked[ids[order[at]] != asked]
    if len(missing):
        raise GroupError(f"the group map's {what} {int(missing[0])}, which the mesh doesn't hold")
    return np.sort(order[at])


@dataclass(frozen=True)
class Case:
    """One load case: the nodal force array ``(nodes, 3)`` in N, each load spread evenly over its group's nodes, and
    the nodes of its loaded groups."""

    id: str
    forces: NDArray[np.float64]
    nodes: NDArray[np.int64]


@dataclass(frozen=True)
class Problem:
    """A request in terms of the mesh: what the run needs, and nothing it doesn't."""

    mesh: Mesh
    held: NDArray[np.int64]
    loaded: NDArray[np.int64]
    kept: NDArray[np.int64]
    cases: tuple[Case, ...]
    e_mpa: float
    nu: float
    volume_fraction: float
    filter_radius_mm: float
    max_iterations: int


def group_of(groups: dict[int, Group], group_id: int, role: str) -> Group:
    """The group ``group_id`` of the map, which must have ``role``."""
    group = groups.get(group_id)
    if group is None:
        raise GroupError(f"the request names group {group_id}, which the group map doesn't hold")
    if group.role != role:
        raise GroupError(f"the request uses group {group_id} as {role}, but the group map says {group.role}")
    return group


def held_nodes(request: dict[str, Any], groups: dict[int, Group]) -> NDArray[np.int64]:
    """The nodes the request holds, which every case shares; empty when it holds none."""
    held = request["cases"][0]["held"]
    parts = [group_of(groups, group_id, "held").nodes for group_id in held]
    return np.unique(np.concatenate(parts)) if parts else np.zeros(0, np.int64)


def holds_still(mesh: Mesh, held: NDArray[np.int64]) -> bool:
    """Whether fixing ``held`` in every direction stops the part moving: the nodes don't all lie on one line.

    Nodes on one line leave the part free to turn about it, and the solve then gives a finite but meaningless
    compliance, so the run is refused instead."""
    points = mesh.points[held]
    if len(points) < 3:
        return False
    spread = points - points.mean(axis=0)
    scale = float(np.abs(spread).max())
    return scale > 0 and int(np.linalg.matrix_rank(spread, tol=1e-9 * scale)) >= 2


def case_of(entry: dict[str, Any], groups: dict[int, Group], mesh: Mesh, held: NDArray[np.int64]) -> Case:
    forces = np.zeros((len(mesh.node_ids), 3))
    nodes: list[NDArray[np.int64]] = []
    for load in entry["loads"]:
        group = group_of(groups, load["group"], "loaded")
        if len(group.nodes) == 0:
            raise GroupError(f"the loaded group {load['group']} holds no node")
        if np.isin(group.nodes, held).any():
            raise GroupError(
                f"the loaded group {load['group']} shares a node with a held group, which would take part of its force"
            )
        forces[group.nodes] += np.asarray(load["forceN"], dtype=np.float64) / len(group.nodes)
        nodes.append(group.nodes)
    return Case(id=entry["id"], forces=forces, nodes=np.unique(np.concatenate(nodes)))


def kept_elements(request: dict[str, Any], groups: dict[int, Group]) -> NDArray[np.int64]:
    parts = [group_of(groups, group_id, "keep").elements for group_id in request["keep"]]
    return np.unique(np.concatenate(parts)) if parts else np.zeros(0, np.int64)


def problem_of(
    request: dict[str, Any], mesh: Mesh, groups: dict[int, Group], held: NDArray[np.int64]
) -> Problem:
    """The run of a request whose cases share one held set ``held``, which isn't empty."""
    cases = tuple(case_of(entry, groups, mesh, held) for entry in request["cases"])
    loaded = np.unique(np.concatenate([case.nodes for case in cases]))
    return Problem(
        mesh=mesh,
        held=held,
        loaded=loaded,
        kept=kept_elements(request, groups),
        cases=cases,
        e_mpa=float(request["material"]["eMpa"]),
        nu=float(request["material"]["nu"]),
        volume_fraction=float(request["volumeFraction"]),
        filter_radius_mm=float(request["filterRadiusMm"]),
        max_iterations=int(request["maxIterations"]),
    )
