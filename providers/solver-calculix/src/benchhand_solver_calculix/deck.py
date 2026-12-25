# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CalculiX deck of one ``solver/solve`` request: one linear static step on a ``solver/mesh`` mesh (design-v8.7
§6 Static analysis; M3.16).

The deck holds the nodes of the mesh's volume elements and those elements, as ``C3D4`` or ``C3D10``, one isotropic
linear elastic material, every node of the held groups' faces fixed in every direction, and the forces as
``*CLOAD`` lines, summed by node and direction over every force. The deck asks ccx for the displacements and the
stresses at the nodes (``.frd``), and for the total of the forces at the held nodes and at each loaded group's nodes
that aren't held (``.dat``), which ``results`` reads back.

A group's faces are the triangles of the mesh's physical surface whose tag is the group's id, which ``solver/mesh``
wrote: each one must be the face of exactly one volume element, with that face's mid-side nodes on a second-order
mesh, so a face inside the volume or a triangle the volume doesn't hold is a :class:`DeckError`. A group's faces are
never rebuilt from its nodes: the faces whose corners are all nodes of a group can be more than the group's.

A force is a uniform traction over its group's faces: each node's share of it is the integral of the node's shape
function over the faces, over their area (:func:`shares`). On a linear face that is a third of the face's area at
each corner. On a second-order face it is integrated against the face's own surface Jacobian, so a curved face gets
the consistent nodal loads of its shape, and a flat one with straight edges a third of its area at each mid-side
node and nothing at its corners.

The material's name and the names of the sets ccx totals carry the deck's mark, the first 32 hex digits of the
sha256 of the deck written with ``MARK_PLACEHOLDER`` in their place: ccx echoes the material's name in its
``.frd`` file and the sets' names in its ``.dat`` file, so results written for another deck, with another mesh,
material or load, are told apart. Numbers are written with 13 significant digits: ccx reads no field of more than
20 characters. Two decks of one request are the same, byte for byte.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache

from benchhand_solver_calculix.meshing import EDGES_OF_TETRAHEDRON, FACES_OF_TETRAHEDRON
from benchhand_solver_calculix.msh import TETRAHEDRA, TRIANGLES, Msh

JOB = "job"
"""The deck's job name: ccx reads ``job.inp`` and writes ``job.frd`` and ``job.dat``."""
CCX_ELEMENT = {TETRAHEDRA[0]: "C3D4", TETRAHEDRA[1]: "C3D10"}
FRD_ELEMENT = {TETRAHEDRA[0]: 3, TETRAHEDRA[1]: 6}
"""The type ccx's ``.frd`` file gives each element: 3 for a ``C3D4`` and 6 for a ``C3D10``."""
CCX_ORDER = {TETRAHEDRA[0]: (0, 1, 2, 3), TETRAHEDRA[1]: (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)}
"""Each gmsh tetrahedron's nodes in ccx's order: a second-order one's last two mid-side nodes are swapped, since gmsh
puts the node of edge (2, 3) before that of edge (1, 3) and ccx after it."""
MARK_PLACEHOLDER = "X" * 32
"""What stands for the deck's mark while the mark is taken: no other text of a deck holds an ``X``."""
GAUSS_POINTS = 6
"""The Gauss-Legendre points on each side of the square that is collapsed onto a second-order face to integrate it:
36 points, exact for a polynomial of degree 10, and within rounding of a curved face's integrals."""
SPLIT = 4
"""A second-order face is measured by the zone as ``SPLIT``² flat triangles through points of its own surface, its
six nodes among them, each with a bound on how far it lies from the surface (:func:`chord_bound`)."""

Vec = tuple[float, float, float]
EDGE_MID = {frozenset(edge): 4 + i for i, edge in enumerate(EDGES_OF_TETRAHEDRON)}
"""The place of the mid-side node of each edge of a second-order tetrahedron, by its two corners' places."""


class DeckError(ValueError):
    """The mesh or the group map can't make a deck: the message says why."""


@dataclass(frozen=True)
class Face:
    """A face of a volume element on the boundary: the element, the face's corners in the element's order, and on a
    second-order mesh the mid-side nodes of its edges (0, 1), (1, 2) and (2, 0)."""

    element: int
    corners: tuple[int, int, int]
    mids: tuple[int, ...]

    @property
    def nodes(self) -> tuple[int, ...]:
        return (*self.corners, *self.mids)


@dataclass(frozen=True)
class Chord:
    """A flat triangle that stands for a face, or a piece of it, in the zone, and ``bound``, how far at most any of
    its points lies from the face's own surface. Its corners lie on that surface."""

    corners: tuple[Vec, Vec, Vec]
    bound: float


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
    """One force of the request on one group: its share at each node, and the nodes of the group that aren't held,
    whose total ccx prints."""

    group: int
    force: Vec
    shares: dict[int, float]
    free: tuple[int, ...]


@dataclass(frozen=True)
class Names:
    """The names a deck gives ccx, each with the deck's mark."""

    mark: str

    @property
    def material(self) -> str:
        return f"M{self.mark}"

    @property
    def held(self) -> str:
        return f"HELD_{self.mark}"

    def load(self, group: int) -> str:
        return f"LOAD{group}_{self.mark}"


@dataclass(frozen=True)
class Deck:
    text: str
    names: Names


def volume_of(mesh: Msh) -> Volume:
    """The volume elements of ``mesh``, which must be tetrahedra of one order."""
    blocks = list(mesh.of_dim(3))
    kinds = {block.kind for block in blocks}
    if len(kinds) != 1 or not kinds <= set(CCX_ELEMENT):
        raise DeckError("the mesh holds no volume of tetrahedra of one order")
    return Volume(kinds.pop(), {row[0]: row[1:] for block in blocks for row in block.rows})


def _face(element: int, own: tuple[int, ...], face: tuple[int, int, int]) -> Face:
    corners = (own[face[0]], own[face[1]], own[face[2]])
    if len(own) == 4:
        return Face(element, corners, ())
    edges = ((face[0], face[1]), (face[1], face[2]), (face[2], face[0]))
    return Face(element, corners, tuple(own[EDGE_MID[frozenset(edge)]] for edge in edges))


def face_index(volume: Volume) -> dict[frozenset[int], list[Face]]:
    """Every face of every volume element, by its corners: a face on the boundary has one element, one inside two."""
    index: dict[frozenset[int], list[Face]] = {}
    for element in sorted(volume.elements):
        own = volume.elements[element]
        for face in FACES_OF_TETRAHEDRON:
            found = _face(element, own, face)
            index.setdefault(frozenset(found.corners), []).append(found)
    return index


def _owned(row: tuple[int, ...], group: int, index: Mapping[frozenset[int], list[Face]]) -> Face:
    """The one volume element's face that the triangle ``row`` of ``group`` is."""
    owners = index.get(frozenset(row[1:4]), [])
    if len(owners) != 1:
        where = "of no volume element" if not owners else "inside the volume, between two elements"
        raise DeckError(f"the mesh's triangle {row[0]} of group {group} is a face {where}")
    face = owners[0]
    if sorted(row[4:]) != sorted(face.mids):
        raise DeckError(
            f"the mesh's triangle {row[0]} of group {group} doesn't have the nodes of element {face.element}'s face"
        )
    return face


def group_faces(mesh: Msh, index: Mapping[frozenset[int], list[Face]], group: int) -> list[Face]:
    """The faces of ``group``: the triangles of the mesh's physical surface ``group``, each the face of one volume
    element, in the mesh's order."""
    faces: list[Face] = []
    seen: set[frozenset[int]] = set()
    for block in mesh.of_physical(2, group):
        if block.kind not in TRIANGLES:
            raise DeckError(f"the mesh's physical surface {group} holds elements that aren't triangles")
        for row in block.rows:
            corners = frozenset(row[1:4])
            if corners in seen:
                raise DeckError(f"the mesh's physical surface {group} holds one triangle twice")
            seen.add(corners)
            faces.append(_owned(row, group, index))
    if not faces:
        raise DeckError(f"the mesh has no triangle on the physical surface of group {group}")
    return faces


def _legendre(n: int, x: float) -> tuple[float, float]:
    """The Legendre polynomial of degree ``n`` at ``x`` and its derivative there."""
    p0, p1 = 1.0, x
    for k in range(2, n + 1):
        p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
    return p1, n * (x * p1 - p0) / (x * x - 1)


@cache
def _rule() -> tuple[tuple[float, float, float], ...]:
    """The points and weights ``(ξ, η, w)`` of a Gauss-Legendre rule of ``GAUSS_POINTS``² points collapsed onto the
    triangle ``ξ, η ≥ 0, ξ + η ≤ 1``, whose weights sum to its area, 1/2."""
    n = GAUSS_POINTS
    points: list[tuple[float, float]] = []
    for i in range(n):
        x = math.cos(math.pi * (i + 0.75) / (n + 0.5))
        for _ in range(50):
            value, slope = _legendre(n, x)
            x -= value / slope
        slope = _legendre(n, x)[1]
        points.append(((x + 1) / 2, 1 / ((1 - x * x) * slope * slope)))
    return tuple((a, b * (1 - a), wa * wb * (1 - a)) for a, wa in points for b, wb in points)


def _shape(xi: float, eta: float) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """The six shape functions of a second-order triangle at ``(ξ, η)``, corners then mid-side nodes of the edges
    (0, 1), (1, 2) and (2, 0), and their derivatives by ξ and by η."""
    lam = (1 - xi - eta, xi, eta)
    d_xi, d_eta = (-1.0, 1.0, 0.0), (-1.0, 0.0, 1.0)
    pairs = ((0, 1), (1, 2), (2, 0))
    values = (*(lam[i] * (2 * lam[i] - 1) for i in range(3)), *(4 * lam[i] * lam[j] for i, j in pairs))
    derivatives = tuple(
        (
            *((4 * lam[i] - 1) * d[i] for i in range(3)),
            *(4 * (d[i] * lam[j] + lam[i] * d[j]) for i, j in pairs),
        )
        for d in (d_xi, d_eta)
    )
    return values, derivatives[0], derivatives[1]


def _combine(weights: Iterable[float], points: list[Vec]) -> Vec:
    weights = tuple(weights)
    return (
        math.fsum(w * p[0] for w, p in zip(weights, points, strict=True)),
        math.fsum(w * p[1] for w, p in zip(weights, points, strict=True)),
        math.fsum(w * p[2] for w, p in zip(weights, points, strict=True)),
    )


def _cross(u: Vec, v: Vec) -> Vec:
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def area(points: tuple[Vec, Vec, Vec]) -> float:
    """The area of the flat triangle through ``points``."""
    a, b, c = points
    cross = _cross((b[0] - a[0], b[1] - a[1], b[2] - a[2]), (c[0] - a[0], c[1] - a[1], c[2] - a[2]))
    return math.sqrt(cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2) / 2


def face_integrals(face: Face, coordinates: Mapping[int, Vec]) -> dict[int, float]:
    """The integral of each of ``face``'s nodes' shape functions over the face: a third of its area at each corner of
    a linear face, and for a second-order one the six shape functions against its surface Jacobian. The integrals sum
    to the face's area; one that rounding alone keeps from zero is zero."""
    points = [coordinates[node] for node in face.nodes]
    if not face.mids:
        third = area((points[0], points[1], points[2])) / 3
        return dict.fromkeys(face.corners, third)
    sums: list[list[float]] = [[] for _ in points]
    for xi, eta, weight in _rule():
        values, d_xi, d_eta = _shape(xi, eta)
        normal = _cross(_combine(d_xi, points), _combine(d_eta, points))
        jacobian = weight * math.sqrt(normal[0] ** 2 + normal[1] ** 2 + normal[2] ** 2)
        for i, value in enumerate(values):
            sums[i].append(value * jacobian)
    integrals = [math.fsum(parts) for parts in sums]
    floor = 1e-12 * math.fsum(abs(value) for value in integrals)
    return {
        node: value if abs(value) > floor else 0.0 for node, value in zip(face.nodes, integrals, strict=True)
    }


def shares(faces: list[Face], coordinates: Mapping[int, Vec]) -> dict[int, float]:
    """Each node's share of a uniform traction over ``faces``, the shares summing to 1: the integral of its shape
    function over the faces, over their area. A node whose share is zero has none."""
    parts: dict[int, list[float]] = {}
    for face in faces:
        for node, value in face_integrals(face, coordinates).items():
            parts.setdefault(node, []).append(value)
    total = math.fsum(value for values in parts.values() for value in values)
    if not total > 0:
        raise DeckError("the group has no face of any area on the mesh's boundary")
    summed = {node: math.fsum(values) / total for node, values in sorted(parts.items())}
    return {node: share for node, share in summed.items() if share != 0}


def _sagitta(a: tuple[float, float], b: tuple[float, float], points: list[Vec]) -> float:
    """How far the face's surface at the middle of the parameter edge ``a, b`` lies from the chord between the
    surface's points at ``a`` and ``b``."""
    ends = (_combine(_shape(*a)[0], points), _combine(_shape(*b)[0], points))
    middle = _combine(_shape((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)[0], points)
    return math.dist(middle, tuple((ends[0][i] + ends[1][i]) / 2 for i in range(3)))


def chord_bound(corners: tuple[tuple[float, float], ...], points: list[Vec]) -> float:
    """A bound on how far any point of the flat triangle through the surface's points at the parameter points
    ``corners`` lies from the second-order face of ``points``. The surface less the flat triangle is a quadratic that
    is zero at the corners: at barycentric ``λ`` it is ``-½ Σ λᵢλⱼ Dᵢⱼ``, with ``Dᵢⱼ`` its second derivative along
    the edge ``i, j``, which is eight times that edge's sagitta ``sᵢⱼ``. Since ``Σ λᵢλⱼ ≤ 1/3`` and each ``λᵢλⱼ ≤
    1/4``, the distance is at most ``4/3 · max sᵢⱼ`` and at most ``Σ sᵢⱼ``."""
    pairs = ((0, 1), (1, 2), (2, 0))
    sagittas = [_sagitta(corners[i], corners[j], points) for i, j in pairs]
    return min(4 / 3 * max(sagittas), math.fsum(sagittas))


def face_triangles(face: Face, coordinates: Mapping[int, Vec]) -> list[Chord]:
    """The flat triangles the zone measures ``face`` by, each with its bound on how far it lies from the face: a
    linear face itself, at 0, and a second-order one as ``SPLIT``² triangles through points of its own surface, its
    corners and mid-side nodes among them, each at its :func:`chord_bound`."""
    points = [coordinates[node] for node in face.nodes]
    if not face.mids:
        return [Chord((points[0], points[1], points[2]), 0.0)]
    grid = {(i, j): (i / SPLIT, j / SPLIT) for i in range(SPLIT + 1) for j in range(SPLIT + 1 - i)}
    on_face = {key: _combine(_shape(*at)[0], points) for key, at in grid.items()}
    cells: list[tuple[tuple[int, int], ...]] = []
    for i in range(SPLIT):
        for j in range(SPLIT - i):
            cells.append(((i, j), (i + 1, j), (i, j + 1)))
            if i + j < SPLIT - 1:
                cells.append(((i + 1, j), (i + 1, j + 1), (i, j + 1)))
    return [
        Chord(
            (on_face[cell[0]], on_face[cell[1]], on_face[cell[2]]),
            chord_bound(tuple(grid[key] for key in cell), points),
        )
        for cell in cells
    ]


def nodal_loads(loads: Iterable[Load]) -> dict[int, Vec]:
    """The deck's load at each node, summed over every force, by node."""
    parts: dict[int, list[Vec]] = {}
    for load in loads:
        for node, share in load.shares.items():
            parts.setdefault(node, []).append(
                (load.force[0] * share, load.force[1] * share, load.force[2] * share)
            )
    return {
        node: (
            math.fsum(v[0] for v in values),
            math.fsum(v[1] for v in values),
            math.fsum(v[2] for v in values),
        )
        for node, values in sorted(parts.items())
    }


def _number(value: float) -> str:
    return f"{value:.12e}"


def _set(name: str, nodes: Iterable[int]) -> list[str]:
    return [f"*NSET, NSET={name}", *(str(node) for node in nodes)]


def ccx_nodes(volume: Volume, element: int) -> tuple[int, ...]:
    """The nodes of ``element`` in ccx's order."""
    own = volume.elements[element]
    return tuple(own[i] for i in CCX_ORDER[volume.kind])


def _elements(volume: Volume) -> list[str]:
    lines = [f"*ELEMENT, TYPE={CCX_ELEMENT[volume.kind]}, ELSET=EALL"]
    for tag in sorted(volume.elements):
        lines.append(", ".join(str(value) for value in (tag, *ccx_nodes(volume, tag))))
    return lines


def _cloads(loads: list[Load]) -> list[str]:
    lines = ["*CLOAD"]
    for node, load in nodal_loads(loads).items():
        lines.extend(
            f"{node}, {axis + 1}, {_number(component)}"
            for axis, component in enumerate(load)
            if component != 0
        )
    return lines


def _outputs(names: Names, loads: list[Load]) -> list[str]:
    lines = [f"*NODE PRINT, NSET={names.held}, TOTALS=ONLY", "RF"]
    for load in loads:
        lines.extend([f"*NODE PRINT, NSET={names.load(load.group)}, TOTALS=ONLY", "RF"])
    return [*lines, "*NODE FILE", "U,RF", "*EL FILE", "S"]


def deck(
    mesh: Msh, volume: Volume, material: Mapping[str, float], held: Iterable[int], loads: list[Load]
) -> Deck:
    """The deck: the mesh, the material, ``held`` fixed, and one static step under ``loads``, marked."""
    names = Names(MARK_PLACEHOLDER)
    lines = ["** benchhand solver-calculix: one linear static step", "*NODE, NSET=NALL"]
    lines.extend(
        f"{node}, {', '.join(_number(value) for value in mesh.nodes[node])}" for node in volume.nodes
    )
    lines.extend(_elements(volume))
    lines.extend(_set(names.held, sorted(held)))
    for load in loads:
        lines.extend(_set(names.load(load.group), load.free))
    lines.extend(
        [
            f"*MATERIAL, NAME={names.material}",
            "*ELASTIC",
            f"{_number(material['eMpa'])}, {_number(material['nu'])}",
            f"*SOLID SECTION, ELSET=EALL, MATERIAL={names.material}",
            "*BOUNDARY",
            f"{names.held}, 1, 3, 0",
            "*STEP",
            "*STATIC, SOLVER=SPOOLES",
        ]
    )
    text = "\n".join([*lines, *_cloads(loads), *_outputs(names, loads), "*END STEP", ""])
    mark = hashlib.sha256(text.encode("ascii")).hexdigest()[:32].upper()
    return Deck(text.replace(MARK_PLACEHOLDER, mark), Names(mark))
