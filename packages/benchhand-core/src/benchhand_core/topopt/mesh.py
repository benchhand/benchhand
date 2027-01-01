# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's copy of a mesh and its group map (design-v8.7 §6 Topology optimisation; C-25; M3.21).

``solver/mesh`` gives the verified bytes of both files, and the host has already held each to its listed size and
digest. :func:`keep_mesh` then reads them as the core does before a provider sees them: the reply is an ``unknown``
mesh with its output and exactly one artifact of each role, the group map names the digest of the mesh bytes, its groups
are the plan's, in its order, with the roles and features requested, and the counts of the mesh's output are the map's.
The mesh itself is read (:mod:`~benchhand_core.topopt.msh`): its volume elements and the nodes they use are the counts
of the output, and every node and element of a group is one of the mesh's. Every group holds a node and a volume
element: a group of faces that no tetrahedron owns, a kept feature above all, would be named in the record with
nothing of the mesh behind it, so it is refused before ``solver/density``. The bytes are written to the run's own
folder, and ``solver/density`` is sent that copy and never the folder the mesh provider wrote to."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import SolverGroupMap, SolverMeshOutput
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.providers.calls import HookOutcome
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.msh import MeshCells, MshError, read_cells
from benchhand_core.topopt.plan import GroupPlan

__all__ = ["GROUP_MAP_ROLE", "MESH_ROLE", "CoreMesh", "keep_mesh"]

MESH_ROLE = "mesh"
GROUP_MAP_ROLE = "group-map"
_PROTOCOL = contract_id("provider/protocol.schema.json#/$defs/")
MESH_NAME = "mesh.msh"
GROUP_MAP_NAME = "groups.json"


@dataclass(frozen=True)
class CoreMesh:
    """The core's copy: the two files' paths and digests, the mesh hook's output, the group map as read and the
    mesh's volume elements, ``cells``, as the core read them."""

    mesh: Path
    group_map: Path
    mesh_sha256: str
    group_map_sha256: str
    output: SolverMeshOutput
    groups: SolverGroupMap
    cells: MeshCells


def keep_mesh(outcome: HookOutcome, plan: GroupPlan, folder: Path) -> CoreMesh:
    """The core's copy of the mesh and group map ``outcome`` holds, written into ``folder``. Raises
    :class:`~benchhand_core.topopt.errors.Stopped` for a reply that breaks a rule above."""
    if outcome.coverage != "unknown" or outcome.result is None:
        raise Stopped.mesh_invalid(
            f"a solver/mesh reply has coverage {outcome.coverage} or no result, not an unknown mesh"
        )
    output = _read(SolverMeshOutput, "SolverMeshOutput", outcome.result.get("output"))
    files = {
        role: [each for each in outcome.artifacts if each.role == role]
        for role in (MESH_ROLE, GROUP_MAP_ROLE)
    }
    if any(len(found) != 1 for found in files.values()) or len(outcome.artifacts) != 2:
        raise Stopped.mesh_invalid(
            "a solver/mesh reply doesn't list exactly one mesh and one group-map artifact"
        )
    mesh, group_map = files[MESH_ROLE][0], files[GROUP_MAP_ROLE][0]
    try:
        document = json.loads(group_map.data)
    except ValueError as error:
        raise Stopped.mesh_invalid(f"the group map isn't JSON: {error}") from error
    groups = _read(SolverGroupMap, "SolverGroupMap", document)
    digest = hashlib.sha256(mesh.data).hexdigest()
    _check(plan, output, groups, digest)
    try:
        cells = read_cells(mesh.data)
    except MshError as error:
        raise Stopped.mesh_invalid(f"the mesh can't be read: {error}") from error
    _check_cells(output, groups, cells)
    folder.mkdir(parents=True, exist_ok=True)
    write_atomic(folder / MESH_NAME, mesh.data)
    write_atomic(folder / GROUP_MAP_NAME, group_map.data)
    return CoreMesh(
        folder / MESH_NAME,
        folder / GROUP_MAP_NAME,
        digest,
        hashlib.sha256(group_map.data).hexdigest(),
        output,
        groups,
        cells,
    )


def _read[T](model: type[T], name: str, raw: Any) -> T:
    """``raw`` as ``model``, after the generated schema ``name`` accepts it."""
    if raw is None or violations(_PROTOCOL + name, raw):
        raise Stopped.mesh_invalid(f"the solver/mesh reply has no {name} its contract accepts")
    return model.model_validate(raw)  # type: ignore[attr-defined, no-any-return]


def _check(plan: GroupPlan, output: SolverMeshOutput, groups: SolverGroupMap, digest: str) -> None:
    """Raise unless the map names ``digest``, holds the plan's groups in order, and the counts of ``output`` are its."""
    if groups.mesh_sha256 != digest:
        raise Stopped.mesh_invalid("the group map names another mesh than the bytes of the mesh artifact")
    asked = [(each["id"], each["role"], each["feature"]) for each in plan.groups]
    held = [(each.id, each.role.value, each.feature) for each in groups.groups]
    if held != asked:
        raise Stopped.mesh_invalid(
            "the group map's groups aren't the groups the mesh request named, in its order"
        )
    counted = [(each.id, each.nodes, each.elements) for each in output.groups]
    members = [(each.id, len(each.nodes), len(each.elements)) for each in groups.groups]
    if counted != members or output.order != 1:
        raise Stopped.mesh_invalid("the mesh output's order or group counts aren't the group map's")


def _check_cells(output: SolverMeshOutput, groups: SolverGroupMap, cells: MeshCells) -> None:
    """Raise unless the mesh's volume elements and their nodes are the counts of ``output``, and each group holds a
    node and a volume element, each of the mesh's."""
    if (len(cells.volume), len(cells.nodes)) != (output.elements, output.nodes):
        raise Stopped.mesh_invalid(
            f"the mesh holds {len(cells.volume)} volume elements on {len(cells.nodes)} nodes, but its output says "
            f"{output.elements} on {output.nodes}"
        )
    for group in groups.groups:
        nodes = {node.root for node in group.nodes}
        elements = {element.root for element in group.elements}
        if not nodes or not elements:
            raise Stopped.mesh_invalid(
                f"the {group.role.value} group {group.id} of {group.feature} holds no node or no volume element, "
                "so nothing of the mesh is behind it"
            )
        for kind, foreign in (("node", nodes - cells.nodes), ("element", elements - cells.volume.keys())):
            if foreign:
                raise Stopped.mesh_invalid(
                    f"the group {group.id} of {group.feature} names {kind} {min(foreign)}, which isn't a {kind} of "
                    "the mesh's volume elements"
                )
