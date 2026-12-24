# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The group map a ``solver/density`` request names, checked against its mesh, and the request in its terms.

The map is the core's own copy of what ``solver/mesh`` wrote (``SolverGroupMap``). The provider refuses a request
with ``invalid-params`` (protocol, the ``solver`` kind) when:

- the map isn't JSON, names one key twice in an object, breaks ``SolverGroupMap``, or its ``meshSha256`` isn't the
  digest of the mesh's bytes;
- a node or element id of the map isn't in the mesh;
- a group the request names isn't in the map, or has another role there: a held group must be ``held``, a loaded
  one ``loaded`` and a kept one ``keep``;
- a loaded group holds no node, or shares a node with a held group of its case, whose support would take part of
  its force.

Every group the request names is checked so before the provider decides that the cases have no support or
different supports. Every failure is a :class:`GroupError` with that message.

The supports are checked against the mesh before any solve (:func:`support_problem`): each part of the mesh whose
elements are joined by shared faces must hold three held nodes that aren't on one line, or it is free to move or
turn, and the solve of a free part means nothing. Parts that meet only at a node or along an edge are two parts:
that join is a hinge.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import numpy as np
from benchhand_provider import contract
from numpy.typing import NDArray

from .mesh import Mesh, read_bounded

MAX_GROUP_MAP_BYTES = 16 * 1024**2
"""The largest group map the provider reads: a fixed read cap (ADR-0026). A map of 128 groups, each with every node
and element of a mesh at the caps, would be larger, but a group holds a feature's faces, not the whole mesh."""
MAP_DEFINITION = "SolverGroupMap"


class GroupError(ValueError):
    """The group map or a group of the request is refused: the message says why."""


@dataclass(frozen=True)
class Group:
    """One group of the map, as indices into the mesh's ``points`` and ``elements``."""

    role: str
    nodes: NDArray[np.int64]
    elements: NDArray[np.int64]


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object, refused when it names a key twice: the later value would silently replace the earlier."""
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise GroupError(f"the group map names the key {key[:40]!r} twice in one object")
        value[key] = item
    return value


def _decoded(body: bytes) -> Any:
    try:
        return json.loads(body, object_pairs_hook=_object)
    except GroupError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise GroupError("the input's group map is not JSON") from None


def read_group_map(path: str, mesh: Mesh, mesh_sha256: str) -> dict[int, Group]:
    """The groups of the map at ``path`` by id, checked against ``mesh``, whose bytes have ``mesh_sha256``."""
    value = _decoded(read_bounded(path, MAX_GROUP_MAP_BYTES, "group map"))
    try:
        found = contract.check(MAP_DEFINITION, value)
    except RecursionError:
        raise GroupError(f"the group map breaks {MAP_DEFINITION}: it nests too deeply") from None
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
    """One load case: the groups it holds and their nodes, the nodal force array ``(nodes, 3)`` in N, each load
    spread evenly over its group's nodes, and the nodes of its loaded groups."""

    id: str
    held_groups: frozenset[int]
    held: NDArray[np.int64]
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


def _union(parts: list[NDArray[np.int64]]) -> NDArray[np.int64]:
    return np.unique(np.concatenate(parts)) if parts else np.zeros(0, np.int64)


def case_of(entry: dict[str, Any], groups: dict[int, Group], mesh: Mesh) -> Case:
    """One case of the request, each group it names checked against the map."""
    held = _union([group_of(groups, group_id, "held").nodes for group_id in entry["held"]])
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
    return Case(
        id=entry["id"], held_groups=frozenset(entry["held"]), held=held, forces=forces, nodes=_union(nodes)
    )


def cases_of(request: dict[str, Any], groups: dict[int, Group], mesh: Mesh) -> tuple[Case, ...]:
    return tuple(case_of(entry, groups, mesh) for entry in request["cases"])


def kept_elements(request: dict[str, Any], groups: dict[int, Group]) -> NDArray[np.int64]:
    return _union([group_of(groups, group_id, "keep").elements for group_id in request["keep"]])


def holds_still(points: NDArray[np.float64]) -> bool:
    """Whether fixing nodes at ``points`` in every direction stops a connected part moving: they don't all lie on
    one line. Nodes on one line leave the part free to turn about it."""
    if len(points) < 3:
        return False
    spread = points - points.mean(axis=0)
    scale = float(np.abs(spread).max())
    return scale > 0 and int(np.linalg.matrix_rank(spread, tol=1e-9 * scale)) >= 2


FACES = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
"""The corners of each face of a tetrahedron."""


def element_parts(mesh: Mesh) -> tuple[int, NDArray[np.int64]]:
    """How many parts the mesh's elements make, and the part of each element: two elements that share a face are
    in one part. Elements that share only a node or an edge are in two, since such a join is a hinge, which leaves
    each side free to turn about it."""
    from scipy.sparse import coo_matrix  # noqa: PLC0415 - scipy only for a request whose groups check
    from scipy.sparse.csgraph import connected_components  # noqa: PLC0415

    count = len(mesh.element_ids)
    faces = np.sort(mesh.elements[:, FACES], axis=2).reshape(-1, 3)
    owners = np.repeat(np.arange(count), len(FACES))
    order = np.lexsort(faces.T[::-1])
    faces, owners = faces[order], owners[order]
    shared = np.flatnonzero((faces[1:] == faces[:-1]).all(axis=1))
    graph = coo_matrix(
        (np.ones(len(shared), np.int8), (owners[shared], owners[shared + 1])), shape=(count, count)
    )
    parts, labels = connected_components(graph, directed=False)
    return int(parts), labels


def _part_nodes(mesh: Mesh, labels: NDArray[np.int64]) -> NDArray[np.int64]:
    """Each pair of a part and a node of it, ``(pairs, 2)``, sorted by part and then node: a node where parts
    meet is in each of them."""
    pairs = np.column_stack([np.repeat(labels, 4), mesh.elements.ravel()])
    return np.unique(pairs, axis=0)


def support_problem(mesh: Mesh, held: NDArray[np.int64]) -> str | None:
    """Why fixing ``held`` doesn't stop the mesh moving, or None: a part of the mesh (``element_parts``) with no
    held node is free to move, and one whose held nodes lie on one line is free to turn. Either makes the
    stiffness singular, whatever the density, so the run is refused before it solves."""
    parts, labels = element_parts(mesh)
    members = _part_nodes(mesh, labels)
    starts = np.searchsorted(members[:, 0], np.arange(parts + 1))
    is_held = np.zeros(len(mesh.node_ids), np.bool_)
    is_held[held] = True
    for part in range(parts):
        nodes = members[starts[part] : starts[part + 1], 1]
        mine = nodes[is_held[nodes]]
        if holds_still(mesh.points[mine]):
            continue
        node = int(mesh.node_ids[nodes[0]])
        if len(mine) == 0:
            return (
                f"the mesh has {parts} parts that share no face, and the part with node {node} touches no held "
                "group, so nothing stops it moving"
            )
        if parts == 1:
            return "the held nodes lie on one line, so they don't stop the part turning"
        return (
            f"the mesh has {parts} parts that share no face, and the held nodes of the part with node {node} lie "
            "on one line, so they don't stop it turning"
        )
    return None


def problem_of(
    request: dict[str, Any], mesh: Mesh, cases: tuple[Case, ...], kept: NDArray[np.int64]
) -> Problem:
    """The run of a request whose cases share one held set, which isn't empty."""
    return Problem(
        mesh=mesh,
        held=cases[0].held,
        loaded=_union([case.nodes for case in cases]),
        kept=kept,
        cases=cases,
        e_mpa=float(request["material"]["eMpa"]),
        nu=float(request["material"]["nu"]),
        volume_fraction=float(request["volumeFraction"]),
        filter_radius_mm=float(request["filterRadiusMm"]),
        max_iterations=int(request["maxIterations"]),
    )
