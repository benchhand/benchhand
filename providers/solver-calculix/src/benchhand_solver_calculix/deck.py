# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CalculiX deck of one ``solver/solve`` request: one linear static step on a ``solver/mesh`` mesh (design-v8.7
§6 Static analysis; M3.16).

The deck holds the nodes of the mesh's volume elements and those elements, as ``C3D4`` or ``C3D10``, one isotropic
linear elastic material, every node of the held groups fixed in every direction, and each force as ``*CLOAD`` lines.
A force is a uniform traction over the faces of its group: its share of the force on a face is that face's share of
the group's area, and the consistent nodal loads of a uniform traction on a triangle give each corner of a linear one
a third, and each mid-side node of a second-order one a third and its corners nothing. The deck asks ccx for the
displacements and the stresses at the nodes (``.frd``), and for the total of the forces at the held nodes and at
each loaded group's nodes (``.dat``), which ``results`` reads back.

A group's faces are the faces of its volume elements whose corners are all nodes of the group and which no other
element shares, so a face inside the volume is never loaded. Numbers are written with 13 significant digits: ccx
reads no field of more than 20 characters. Two decks of one request are the same, byte for byte.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from benchhand_solver_calculix.meshing import FACES_OF_TETRAHEDRON, MIDS_OF_FACE
from benchhand_solver_calculix.msh import TETRAHEDRA, Msh

JOB = "job"
"""The deck's job name: ccx reads ``job.inp`` and writes ``job.frd`` and ``job.dat``."""
HELD_SET = "HELD"
CCX_ELEMENT = {TETRAHEDRA[0]: "C3D4", TETRAHEDRA[1]: "C3D10"}
CCX_ORDER = {TETRAHEDRA[0]: (0, 1, 2, 3), TETRAHEDRA[1]: (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)}
"""Each gmsh tetrahedron's nodes in ccx's order: a second-order one's last two mid-side nodes are swapped, since gmsh
puts the node of edge (2, 3) before that of edge (1, 3) and ccx after it."""

Vec = tuple[float, float, float]


class DeckError(ValueError):
    """The mesh or the group map can't make a deck: the message says why."""


@dataclass(frozen=True)
class Face:
    """A face of a volume element on the boundary: its corners, and its mid-side nodes on a second-order mesh."""

    corners: tuple[int, int, int]
    mids: tuple[int, ...]


@dataclass(frozen=True)
class Volume:
    """The volume elements of a mesh: each element's tag and its nodes in gmsh's order, and their gmsh type."""

    kind: int
    elements: dict[int, tuple[int, ...]]

    @property
    def nodes(self) -> list[int]:
        return sorted({node for nodes in self.elements.values() for node in nodes})


@dataclass(frozen=True)
class Load:
    """One force of the request on one group: the set name of its nodes in the deck, and its nodal loads."""

    group: int
    force: Vec
    nodes: tuple[int, ...]
    shares: dict[int, float]

    @property
    def set_name(self) -> str:
        return f"LOAD{self.group}"


def volume_of(mesh: Msh) -> Volume:
    """The volume elements of ``mesh``, which must be tetrahedra of one order."""
    blocks = list(mesh.of_dim(3))
    kinds = {block.kind for block in blocks}
    if len(kinds) != 1 or not kinds <= set(CCX_ELEMENT):
        raise DeckError("the mesh holds no volume of tetrahedra of one order")
    return Volume(kinds.pop(), {row[0]: row[1:] for block in blocks for row in block.rows})


def _candidates(volume: Volume, elements: Iterable[int], nodes: frozenset[int]) -> dict[frozenset[int], Face]:
    """The faces of ``elements`` whose corners are all in ``nodes``, by their corners, in a fixed order."""
    found: dict[frozenset[int], Face] = {}
    for element in sorted(elements):
        own = volume.elements[element]
        for face in FACES_OF_TETRAHEDRON:
            corners = (own[face[0]], own[face[1]], own[face[2]])
            if all(node in nodes for node in corners):
                mids = tuple(own[i] for i in MIDS_OF_FACE[face]) if len(own) > 4 else ()
                found[frozenset(corners)] = Face(corners, mids)
    return found


def boundary_faces(volume: Volume, elements: Iterable[int], nodes: frozenset[int]) -> list[Face]:
    """The faces of ``elements`` whose corners are all in ``nodes`` and which no other element of ``volume``
    shares, in a fixed order."""
    candidates = _candidates(volume, elements, nodes)
    owners = dict.fromkeys(candidates, 0)
    for own in volume.elements.values():
        for key in (frozenset(own[i] for i in face) for face in FACES_OF_TETRAHEDRON):
            if key in owners:
                owners[key] += 1
    return [face for key, face in candidates.items() if owners[key] == 1]


def area(points: tuple[Vec, Vec, Vec]) -> float:
    """The area of the flat triangle through ``points``."""
    a, b, c = points
    u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return math.sqrt(cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2) / 2


def shares(faces: list[Face], coordinates: dict[int, Vec]) -> dict[int, float]:
    """Each node's share of a uniform traction over ``faces``, the shares summing to 1: a third of each face's share
    of the area on each mid-side node of a second-order face, or on each corner of a linear one."""
    areas = [area(tuple(coordinates[node] for node in face.corners)) for face in faces]  # type: ignore[arg-type]
    total = math.fsum(areas)
    if not total > 0:
        raise DeckError("the group has no face of any area on the mesh's boundary")
    weights: dict[int, list[float]] = {}
    for face, face_area in zip(faces, areas, strict=True):
        for node in face.mids or face.corners:
            weights.setdefault(node, []).append(face_area / total / 3)
    return {node: math.fsum(parts) for node, parts in sorted(weights.items())}


def _number(value: float) -> str:
    return f"{value:.12e}"


def _set(name: str, nodes: Iterable[int]) -> list[str]:
    return [f"*NSET, NSET={name}", *(str(node) for node in nodes)]


def _elements(volume: Volume) -> list[str]:
    order = CCX_ORDER[volume.kind]
    lines = [f"*ELEMENT, TYPE={CCX_ELEMENT[volume.kind]}, ELSET=EALL"]
    for tag in sorted(volume.elements):
        own = volume.elements[tag]
        lines.append(", ".join(str(value) for value in (tag, *(own[i] for i in order))))
    return lines


def _cloads(loads: list[Load]) -> list[str]:
    lines = ["*CLOAD"]
    for load in loads:
        for node, share in load.shares.items():
            lines.extend(
                f"{node}, {axis + 1}, {_number(component * share)}"
                for axis, component in enumerate(load.force)
                if component != 0
            )
    return lines


def _outputs(loads: list[Load]) -> list[str]:
    lines = [f"*NODE PRINT, NSET={HELD_SET}, TOTALS=ONLY", "RF"]
    for load in loads:
        lines.extend([f"*NODE PRINT, NSET={load.set_name}, TOTALS=ONLY", "RF"])
    return [*lines, "*NODE FILE", "U", "*EL FILE", "S"]


def deck(
    mesh: Msh, volume: Volume, material: dict[str, float], held: Iterable[int], loads: list[Load]
) -> str:
    """The deck's text: the mesh, the material, ``held`` fixed, and one static step under ``loads``."""
    nodes = volume.nodes
    lines = ["** benchhand solver-calculix: one linear static step", "*NODE, NSET=NALL"]
    lines.extend(f"{node}, {', '.join(_number(value) for value in mesh.nodes[node])}" for node in nodes)
    lines.extend(_elements(volume))
    lines.extend(_set(HELD_SET, sorted(held)))
    for load in loads:
        lines.extend(_set(load.set_name, load.nodes))
    lines.extend(
        [
            "*MATERIAL, NAME=PART",
            "*ELASTIC",
            f"{_number(material['eMpa'])}, {_number(material['nu'])}",
            "*SOLID SECTION, ELSET=EALL, MATERIAL=PART",
            "*BOUNDARY",
            f"{HELD_SET}, 1, 3, 0",
            "*STEP",
            "*STATIC, SOLVER=SPOOLES",
        ]
    )
    return "\n".join([*lines, *_cloads(loads), *_outputs(loads), "*END STEP", ""])
