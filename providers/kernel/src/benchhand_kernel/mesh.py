# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The mesh checks of the export (spec 016, FR-033), kernel-free: a mesh that is open, wound inward or cracked fails
by the condition it breaks, and the 3MF and the STL of a part hold the same triangles.

``measure`` reads a mesh as indexed triangles, as the 3MF writer takes it. A triangle with a repeated vertex has no
area and no edge worth counting, as the poles of a tessellated sphere give, so it is left out of every count.

- **closed** is false when an edge isn't shared by exactly two triangles: an open mesh has an edge with one, a crack
  has the edges of the triangle that is missing, and a non-manifold edge has more than two.
- **winding_consistent** is false when two triangles that share an edge run along it the same way, as one triangle
  that was turned over does.
- **outward** is true when the winding is consistent and every shell, a set of triangles joined edge to edge, is
  wound as its nesting asks: a shell inside an even number of the others (0 for an outer skin) has a positive signed
  volume, and one inside an odd number (the walls of a sealed cavity) a negative one, its normals pointing out of
  the material and into the void. A shell wound the other way is turned inside out, so a mesh with one is refused
  even when another shell's volume outweighs it. Whether one shell lies inside another is the generalised winding
  number of the other shell at a point of this one's largest triangle, taken only when the other's bounding box holds
  this one's.

``broken_conditions`` names what a report breaks, in that order, and ``crack`` of the report describes the first open
edge, for the finding. ``read_stl`` reads a binary STL as indexed triangles, merging the vertices whose coordinates
are the same, and ``same_triangles`` holds two meshes against each other triangle by triangle, whatever their order,
where the STL's single-precision coordinates and the 3MF's six decimals differ by less than ``tolerance_mm``."""

from __future__ import annotations

import math
import struct
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

Vertex = tuple[float, float, float]
Triangle = tuple[int, int, int]

STL_HEADER_BYTES = 80
STL_RECORD = struct.Struct("<12fH")
"""One binary STL triangle: a normal, three vertices as 32-bit floats, and the attribute bytes: 50 bytes."""
TOLERANCE_MM = 1e-3
"""How far apart the same corner may sit in an STL and a 3MF written from one tessellation: float32 has seven
digits, so the corner of a part 1 m across moves by about 6e-5 mm."""


class MeshError(ValueError):
    """A file that isn't a mesh this module can read."""


@dataclass(frozen=True)
class MeshReport:
    """What ``measure`` finds. ``crack`` describes the first edge that isn't shared by two triangles, or is None."""

    triangles: int
    shells: int
    closed: bool
    winding_consistent: bool
    outward: bool
    volume_mm3: float
    area_mm2: float
    bbox_mm: tuple[Vertex, Vertex]
    crack: str | None


def _solid(triangles: Sequence[Sequence[int]]) -> list[Triangle]:
    return [(a, b, c) for a, b, c in triangles if len({a, b, c}) == 3]


def _directed_edges(triangles: Sequence[Triangle]) -> Counter[tuple[int, int]]:
    return Counter(edge for a, b, c in triangles for edge in ((a, b), (b, c), (c, a)))


def _open_edges(directed: Counter[tuple[int, int]]) -> list[tuple[int, int]]:
    undirected: Counter[tuple[int, int]] = Counter()
    for (a, b), count in directed.items():
        undirected[(min(a, b), max(a, b))] += count
    return sorted(edge for edge, count in undirected.items() if count != 2)


def _describe(edges: list[tuple[int, int]], vertices: Sequence[Sequence[float]]) -> str:
    def corner(index: int) -> str:
        return "(" + ", ".join(f"{value:.6f}" for value in vertices[index]) + ")"

    first = edges[0]
    noun = "edge isn't" if len(edges) == 1 else "edges aren't"
    return f"{len(edges)} {noun} shared by two triangles, the first from {corner(first[0])} to {corner(first[1])}"


_FLAT = 1e-9
"""The volume, as a share of a shell's area to the power 1.5, under which a shell encloses nothing: a sphere's is about
0.094, a cube's 0.068, and the rounding of a flat shell's sum is about 1e-16."""


def _volume_and_area(
    vertices: Sequence[Sequence[float]], triangles: Sequence[Triangle]
) -> tuple[float, float]:
    volume = area = 0.0
    for a, b, c in triangles:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = vertices[a], vertices[b], vertices[c]
        volume += (ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)) / 6.0
        ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
        area += 0.5 * math.sqrt(
            (uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2
        )
    return volume, area


def _shells(triangles: Sequence[Triangle]) -> list[list[Triangle]]:
    """The triangles in groups joined edge to edge, in the order each group's first triangle comes."""
    parent = list(range(len(triangles)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    first: dict[tuple[int, int], int] = {}
    for position, (a, b, c) in enumerate(triangles):
        for edge in ((a, b), (b, c), (c, a)):
            other = first.setdefault((min(edge), max(edge)), position)
            parent[root(position)] = root(other)
    groups: dict[int, list[Triangle]] = {}
    for position, triangle in enumerate(triangles):
        groups.setdefault(root(position), []).append(triangle)
    return list(groups.values())


Box = tuple[Vertex, Vertex]


def _box(vertices: Sequence[Sequence[float]], triangles: Sequence[Triangle]) -> Box:
    used = [vertices[index] for index in sorted({index for triangle in triangles for index in triangle})]
    return (
        (min(v[0] for v in used), min(v[1] for v in used), min(v[2] for v in used)),
        (max(v[0] for v in used), max(v[1] for v in used), max(v[2] for v in used)),
    )


def _holds(outer: Box, inner: Box) -> bool:
    return all(outer[0][i] <= inner[0][i] and inner[1][i] <= outer[1][i] for i in range(3))


def _probe(vertices: Sequence[Sequence[float]], shell: Sequence[Triangle]) -> Vertex:
    """The centroid of the shell's largest triangle: a point on this shell that lies on no other closed shell."""

    def area(triangle: Triangle) -> float:
        return _volume_and_area(vertices, [triangle])[1]

    a, b, c = (vertices[index] for index in max(shell, key=area))
    return ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0)


def _winding(point: Vertex, vertices: Sequence[Sequence[float]], shell: Sequence[Triangle]) -> float:
    """The generalised winding number of ``shell`` at ``point``: about +1 or -1 inside a closed shell, by its winding,
    and about 0 outside it (the solid angle of each triangle, after Van Oosterom and Strackee)."""
    total = 0.0
    px, py, pz = point
    for a, b, c in shell:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = vertices[a], vertices[b], vertices[c]
        ax, ay, az, bx, by, bz, cx, cy, cz = (
            ax - px,
            ay - py,
            az - pz,
            bx - px,
            by - py,
            bz - pz,
            cx - px,
            cy - py,
            cz - pz,
        )
        la, lb, lc = math.hypot(ax, ay, az), math.hypot(bx, by, bz), math.hypot(cx, cy, cz)
        triple = ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
        dots = (
            (ax * bx + ay * by + az * bz) * lc
            + (ax * cx + ay * cy + az * cz) * lb
            + (bx * cx + by * cy + bz * cz) * la
        )
        total += 2.0 * math.atan2(triple, la * lb * lc + dots)
    return total / (4.0 * math.pi)


def _wound_as_nested(vertices: Sequence[Sequence[float]], shells: Sequence[Sequence[Triangle]]) -> bool:
    """Whether each shell's signed volume has the sign its nesting depth asks: strictly positive at an even depth,
    strictly negative at an odd one. A shell of no volume, flat or folded on itself, encloses nothing at any depth:
    its volume is within ``_FLAT`` of its area's cube, the rounding of the sum, of either sign."""
    boxes = [_box(vertices, shell) for shell in shells]
    for position, shell in enumerate(shells):
        probe: Vertex | None = None
        depth = 0
        for other, around in enumerate(shells):
            if other == position or not _holds(boxes[other], boxes[position]):
                continue
            probe = probe or _probe(vertices, shell)
            depth += abs(_winding(probe, vertices, around)) > 0.5
        volume, area = _volume_and_area(vertices, shell)
        enclosed = abs(volume) > _FLAT * area**1.5
        if not (enclosed and (volume > 0.0) == (depth % 2 == 0)):
            return False
    return True


def measure(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]) -> MeshReport:
    """The report of an indexed mesh. An index past ``vertices`` is a ``MeshError``."""
    solid = _solid(triangles)
    if any(not 0 <= index < len(vertices) for triangle in solid for index in triangle):
        raise MeshError("a triangle names a vertex past the ones given")
    if not solid:
        raise MeshError("the mesh has no triangle with three different vertices")
    directed = _directed_edges(solid)
    open_edges = _open_edges(directed)
    consistent = all(count == 1 for count in directed.values())
    volume, area = _volume_and_area(vertices, solid)
    shells = _shells(solid)
    if (
        open_edges
    ):  # an open shell holds no inside, so it has no nesting to judge: each shell must be positive
        wound = all(_volume_and_area(vertices, shell)[0] > 0.0 for shell in shells)
    else:
        wound = _wound_as_nested(vertices, shells)
    outward = consistent and wound
    box = _box(vertices, solid)
    return MeshReport(
        triangles=len(solid),
        shells=len(shells),
        closed=not open_edges,
        winding_consistent=consistent,
        outward=outward,
        volume_mm3=volume,
        area_mm2=area,
        bbox_mm=box,
        crack=_describe(open_edges, vertices) if open_edges else None,
    )


def broken_conditions(report: MeshReport) -> tuple[str, ...]:
    """The conditions a mesh breaks, by name: ``closed`` for an open or cracked mesh, ``winding_consistent`` for a
    triangle turned over, and ``outward`` for a mesh with a shell wound inward. A mesh whose winding isn't consistent has no
    outward side to judge, so it never breaks ``outward`` as well."""
    broken = []
    if not report.closed:
        broken.append("closed")
    if not report.winding_consistent:
        broken.append("winding_consistent")
    elif not report.outward:
        broken.append("outward")
    return tuple(broken)


def read_stl(data: bytes) -> tuple[list[Vertex], list[Triangle]]:
    """The triangles of a binary STL, as indexed triangles in file order. Corners with the same coordinates are one
    vertex. An ASCII STL, or a file whose size isn't its triangle count's, is a ``MeshError``."""
    if len(data) < STL_HEADER_BYTES + 4:
        raise MeshError("the file is too short to be a binary STL")
    (count,) = struct.unpack_from("<I", data, STL_HEADER_BYTES)
    if len(data) != STL_HEADER_BYTES + 4 + count * STL_RECORD.size:
        raise MeshError(f"the file holds {len(data)} bytes, and a binary STL of {count} triangles holds "
                        f"{STL_HEADER_BYTES + 4 + count * STL_RECORD.size}")  # fmt: skip
    index: dict[Vertex, int] = {}
    triangles: list[Triangle] = []
    for fields in STL_RECORD.iter_unpack(data[STL_HEADER_BYTES + 4 :]):
        corners = [fields[3 + 3 * each : 6 + 3 * each] for each in range(3)]
        triangles.append(tuple(index.setdefault(corner, len(index)) for corner in corners))  # type: ignore[arg-type]
    return list(index), triangles


def _corners(vertices: Sequence[Sequence[float]], triangle: Triangle) -> tuple[Vertex, Vertex, Vertex]:
    return tuple(tuple(vertices[index]) for index in triangle)  # type: ignore[return-value]


def _near(left: Sequence[float], right: Sequence[float], tolerance: float) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(left, right, strict=True))


def _cell(point: Sequence[float], size: float) -> tuple[int, int, int]:
    return (math.floor(point[0] / size), math.floor(point[1] / size), math.floor(point[2] / size))


def _centroid(corners: tuple[Vertex, Vertex, Vertex]) -> Vertex:
    return (
        sum(c[0] for c in corners) / 3.0,
        sum(c[1] for c in corners) / 3.0,
        sum(c[2] for c in corners) / 3.0,
    )


def _same_corners(
    left: tuple[Vertex, Vertex, Vertex], right: tuple[Vertex, Vertex, Vertex], tolerance: float
) -> bool:
    """Whether ``right`` is ``left`` with the same corners in the same winding, started at any corner."""
    return any(all(_near(left[i], right[(i + shift) % 3], tolerance) for i in range(3)) for shift in range(3))


def same_triangles(
    first: tuple[Sequence[Sequence[float]], Sequence[Sequence[int]]],
    second: tuple[Sequence[Sequence[float]], Sequence[Sequence[int]]],
    tolerance_mm: float = TOLERANCE_MM,
) -> str | None:
    """None when the two meshes (each ``(vertices, triangles)``) hold the same triangles, each with the same
    corners in the same winding, in any order, within ``tolerance_mm``. Else a sentence that says how they differ.
    Triangles without three different vertices are left out of both."""
    left = [_corners(first[0], each) for each in _solid(first[1])]
    right = [_corners(second[0], each) for each in _solid(second[1])]
    if len(left) != len(right):
        return f"the first mesh holds {len(left)} triangles and the second {len(right)}"
    size = 4 * tolerance_mm
    cells: dict[tuple[int, int, int], list[int]] = {}
    for position, corners in enumerate(right):
        cells.setdefault(_cell(_centroid(corners), size), []).append(position)
    taken: set[int] = set()
    for position, corners in enumerate(left):
        a, b, c = _cell(_centroid(corners), size)
        candidates = [
            found
            for x in (a - 1, a, a + 1)
            for y in (b - 1, b, b + 1)
            for z in (c - 1, c, c + 1)
            for found in cells.get((x, y, z), ())
            if found not in taken and _same_corners(corners, right[found], tolerance_mm)
        ]
        if not candidates:
            return f"triangle {position} of the first mesh, {corners}, is in no position in the second"
        taken.add(candidates[0])
    return None
