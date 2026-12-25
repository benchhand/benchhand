# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The nominal stress of the part's sections through each exclusion zone (design-v8.7 §6 Strength eligibility,
C-06; bead bhn-1n1pz).

The stress a solve reads is the largest outside the zone round the held and loaded faces, so a notch wholly inside
a zone can carry more than any node read while every band just outside it reads low. A zone's own, separate
assessment is the nominal stress of the part's sections through it, from the forces the solve itself gave:

- *Cuts.* The mesh's tetrahedra, by their corner nodes, are cut by planes across each of the part's three axes,
  evenly spaced over the extent along that axis of the zone's corner nodes, at most a quarter of ``excludeMm`` apart
  and at most ``MAX_CUTS`` to an axis, each at the middle of its share of that extent. A corner on a plane counts as
  below it. A tetrahedron with corners on both sides gives a triangle or a quadrilateral of the cut, and the pieces
  of a cut are those joined by an edge the plane crosses. Each piece that holds a corner node of the zone is judged.
- *What a piece carries.* The bodies on each side of a cut are its corner nodes on that side joined by a
  tetrahedron; a mid-side node lies in the body of a corner on its side of an element it belongs to. The force and
  the moment a piece carries are the sum, with the moment about the piece's centroid, of the forces ccx gives
  (``FORC``) at the held and loaded groups' nodes of a body on one side that the piece alone bounds: the reactions
  and the loads. A piece that bounds no body alone, such as one beside a hole, shares its bodies' forces with other
  pieces in a split the forces don't fix, so it is judged as though it carried all of either body's, whichever gives
  the greater stress, as the weakest leg of a frame is.
- *Its nominal stress.* From the piece's area ``A``, perimeter ``P`` and second moments about its principal axes:
  the axial force over the area, plus each principal bending moment over the second moment about its axis times
  the farthest corner from that axis, with ``SHEAR_FACTOR`` times the mean shear stress and the twist's shear
  ``T P / (2 TORSION_SHARE A²)``, combined as von Mises. ``2 A / P`` is the piece's wall: a solid rectangle ``b``
  by ``t``'s peak torsional shear is at most ``T / (0.208 b t²)`` and a thin open wall's ``3 T / (A t)``, each below
  that bound, and a square's or a disc's lies at less than half of it. A piece of no area or no bending stiffness
  can't be judged (``section_irregular``), and neither can a zone no cut meets.

A nominal stress leaves out a notch's concentration: the core takes it times a factor before it compares it with
the peak (``checks/fea.py``). The provider judges nothing with it: it gives, for each group, how many pieces it
judged and the largest nominal stress among them with the piece that gave it, or why it judged none."""

from __future__ import annotations

import bisect
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

Vec = tuple[float, float, float]
Tet = tuple[int, int, int, int]
Edge = tuple[int, int]
Force = tuple[int, Vec, Vec]

AXES = ("x", "y", "z")
STEP_SHARE = 0.25
"""How far apart the cuts across one axis lie at most, in ``excludeMm``."""
MAX_CUTS = 64
"""The most cuts across one axis through one zone."""
SHEAR_FACTOR = 1.5
"""The peak shear stress of a solid rectangle over its mean."""
TORSION_SHARE = 0.208
"""Saint-Venant's least factor of a solid rectangle's peak torsional shear, ``T / (0.208 b t²)``, a square's."""
IRREGULAR = "section_irregular"
_PAIRS = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))


class _Find:
    """A union-find over hashable keys."""

    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}

    def find(self, key: Any) -> Any:
        parent = self.parent.setdefault(key, key)
        while parent != key:
            grand = self.parent[parent]
            self.parent[key] = grand
            key, parent = parent, self.parent[grand]
        return key

    def union(self, one: Any, other: Any) -> None:
        first, second = self.find(one), self.find(other)
        if first != second:
            self.parent[second] = first


@dataclass
class _Piece:
    """One piece of a cut as it is gathered: its area integrals in the plane's two other axes, its corners, each
    segment of its slices by the pair of crossed edges it joins with its length and count, whether it holds a corner
    node of the zone, and a corner node of it on each side."""

    area: float = 0.0
    first: list[float] = field(default_factory=lambda: [0.0, 0.0])
    second: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    corners: list[tuple[float, float]] = field(default_factory=list)
    segments: Counter[frozenset[Edge]] = field(default_factory=Counter)
    lengths: dict[frozenset[Edge], float] = field(default_factory=dict)
    touches: bool = False
    above: int = 0
    below: int = 0

    def add(self, polygon: Sequence[tuple[float, float]], edges: Sequence[Edge]) -> None:
        """Add a convex polygon, in either order round it, whose corners lie on ``edges`` (Green's theorem)."""
        sums = [0.0] * 6
        for index, (u0, v0) in enumerate(polygon):
            following = (index + 1) % len(polygon)
            u1, v1 = polygon[following]
            cross = u0 * v1 - u1 * v0
            sums[0] += cross / 2
            sums[1] += (u0 + u1) * cross / 6
            sums[2] += (v0 + v1) * cross / 6
            sums[3] += (u0 * u0 + u0 * u1 + u1 * u1) * cross / 12
            sums[4] += (v0 * v0 + v0 * v1 + v1 * v1) * cross / 12
            sums[5] += (u0 * v1 + 2 * u0 * v0 + 2 * u1 * v1 + u1 * v0) * cross / 24
            segment = frozenset((edges[index], edges[following]))
            self.segments[segment] += 1
            self.lengths[segment] = math.hypot(u1 - u0, v1 - v0)
        sign = -1.0 if sums[0] < 0 else 1.0
        self.area += sign * sums[0]
        self.first = [self.first[0] + sign * sums[1], self.first[1] + sign * sums[2]]
        self.second = [self.second[index] + sign * sums[3 + index] for index in range(3)]
        self.corners.extend(polygon)

    @property
    def perimeter(self) -> float:
        """The length of the segments no two slices share: the piece's outline."""
        return math.fsum(self.lengths[each] for each, count in self.segments.items() if count == 1)


@dataclass(frozen=True)
class Cut:
    """One judged piece: the axis its plane lies across, where, its area, what it carries and its nominal stress."""

    axis: int
    at_mm: float
    area_mm2: float
    axial_n: float
    shear_n: float
    bending_nmm: float
    torsion_nmm: float
    nominal_mpa: float

    def as_json(self) -> dict[str, Any]:
        return {
            "axis": AXES[self.axis],
            "atMm": self.at_mm,
            "areaMm2": self.area_mm2,
            "axialN": self.axial_n,
            "shearN": self.shear_n,
            "bendingNmm": self.bending_nmm,
            "torsionNmm": self.torsion_nmm,
        }


class _Unassessed(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _cross(a: Sequence[float], b: Sequence[float]) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


@dataclass(frozen=True)
class Carried:
    """The forces of a body: their sum, and their moment about the origin."""

    force: Vec
    moment: Vec


def carried(forces: Iterable[Force]) -> Carried:
    force, moment = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for _, point, value in forces:
        turn = _cross(point, value)
        for index in range(3):
            force[index] += value[index]
            moment[index] += turn[index]
    return Carried((force[0], force[1], force[2]), (moment[0], moment[1], moment[2]))


class Sections:
    """The mesh's tetrahedra by their corner nodes, from its volume ``elements`` in gmsh's order, corners first,
    with the forces ccx gave at the held and loaded groups' nodes."""

    def __init__(
        self, coordinates: Mapping[int, Vec], elements: Sequence[tuple[int, ...]], forces: Mapping[int, Vec]
    ) -> None:
        self.coordinates = coordinates
        self.tets: list[Tet] = [(each[0], each[1], each[2], each[3]) for each in elements]
        self.corners = frozenset(node for tet in self.tets for node in tet)
        self.forces: list[Force] = [(node, coordinates[node], force) for node, force in forces.items()]
        self.around: dict[int, tuple[int, ...]] = {}
        for each in elements:
            for node in each[4:]:
                if node in forces:
                    self.around[node] = (*self.around.get(node, ()), *each[:4])
        self._by_axis = []
        for axis in range(3):
            spans = sorted(
                (min(coordinates[n][axis] for n in tet), max(coordinates[n][axis] for n in tet), index)
                for index, tet in enumerate(self.tets)
            )
            self._by_axis.append(([each[0] for each in spans], spans))

    def assess(self, group: int, zone: frozenset[int], exclude_mm: float) -> dict[str, Any]:
        """The ``SolverZoneSection`` of ``group``, whose zone holds the corner nodes ``zone``."""
        cuts: list[Cut] = []
        try:
            for axis in range(3):
                for at in planes([self.coordinates[node][axis] for node in zone], exclude_mm):
                    cuts.extend(self._judged(axis, at, zone))
            if not cuts:
                raise _Unassessed(IRREGULAR)
        except _Unassessed as stop:
            return {"group": group, "cuts": len(cuts), "unassessed": stop.reason}
        worst = max(cuts, key=lambda each: each.nominal_mpa)
        return {"group": group, "cuts": len(cuts), "nominalMpa": worst.nominal_mpa, "cut": worst.as_json()}

    def _above(self, node: int, axis: int, at: float) -> bool:
        return self.coordinates[node][axis] > at

    def _crossing(self, axis: int, at: float) -> list[Tet]:
        mins, spans = self._by_axis[axis]
        return [self.tets[index] for _, high, index in spans[: bisect.bisect_right(mins, at)] if high > at]

    def _pieces(self, axis: int, at: float, zone: frozenset[int]) -> list[_Piece]:
        crossing = self._crossing(axis, at)
        joined = _Find()
        slices = []
        for tet in crossing:
            edges, polygon = self._slice(tet, axis, at)
            for edge in edges[1:]:
                joined.union(edges[0], edge)
            slices.append((tet, edges, polygon))
        pieces: dict[Any, _Piece] = {}
        for tet, edges, polygon in slices:
            piece = pieces.setdefault(joined.find(edges[0]), _Piece())
            piece.add(polygon, edges)
            piece.touches = piece.touches or any(node in zone for node in tet)
            piece.above = next(node for node in tet if self._above(node, axis, at))
            piece.below = next(node for node in tet if not self._above(node, axis, at))
        return list(pieces.values())

    def _slice(self, tet: Tet, axis: int, at: float) -> tuple[list[Edge], list[tuple[float, float]]]:
        """The edges of ``tet`` the plane crosses, in order round the polygon it cuts from it, and that polygon's
        corners on them, in the plane's two other axes."""
        above = [node for node in tet if self._above(node, axis, at)]
        below = [node for node in tet if not self._above(node, axis, at)]
        if len(above) == 2:  # noqa: PLR2004 - a quadrilateral: its edges run round the two pairs
            pairs = [(above[0], below[0]), (above[0], below[1]), (above[1], below[1]), (above[1], below[0])]
        else:
            pairs = [(a, b) for a in above for b in below]
        u, v = (axis + 1) % 3, (axis + 2) % 3
        points = []
        for a, b in pairs:
            pa, pb = self.coordinates[a], self.coordinates[b]
            t = (pa[axis] - at) / (pa[axis] - pb[axis])
            points.append((pa[u] + t * (pb[u] - pa[u]), pa[v] + t * (pb[v] - pa[v])))
        return [(min(a, b), max(a, b)) for a, b in pairs], points

    def _bodies(self, axis: int, at: float) -> _Find:
        """The corner nodes on each side of the plane joined by a tetrahedron on that side."""
        joined = _Find()
        for tet in self.tets:
            above = [node for node in tet if self._above(node, axis, at)]
            below = [node for node in tet if not self._above(node, axis, at)]
            for side in (above, below):
                for node in side[1:]:
                    joined.union(side[0], node)
        return joined

    def _body_of(self, bodies: _Find, node: int, axis: int, at: float) -> Any:
        """The body a node of a held or loaded group lies in: a corner node's own, and a mid-side node's that of a
        corner on its side of an element it belongs to, which the element's material on that side joins it to."""
        if node in self.corners:
            return bodies.find(node)
        side = self._above(node, axis, at)
        corner = next(
            (each for each in self.around.get(node, ()) if self._above(each, axis, at) == side), None
        )
        if corner is None:
            raise _Unassessed(IRREGULAR)
        return bodies.find(corner)

    def _judged(self, axis: int, at: float, zone: frozenset[int]) -> list[Cut]:
        pieces = self._pieces(axis, at, zone)
        touched = [piece for piece in pieces if piece.touches]
        if not touched:
            return []
        if len(pieces) == 1:
            above = [each for each in self.forces if each[1][axis] > at]
            return [nominal(touched[0], carried(above), (axis, at))]
        bodies = self._bodies(axis, at)
        bounding = Counter(bodies.find(node) for piece in pieces for node in (piece.above, piece.below))
        loads: dict[Any, list[Force]] = {}
        for each in self.forces:
            loads.setdefault(self._body_of(bodies, each[0], axis, at), []).append(each)
        found = []
        for piece in touched:
            sides = [bodies.find(piece.above), bodies.find(piece.below)]
            chosen = [body for body in sides if bounding[body] == 1][:1] or sides
            judged = [nominal(piece, carried(loads.get(body, [])), (axis, at)) for body in chosen]
            found.append(max(judged, key=lambda each: each.nominal_mpa))
        return found


def planes(values: Sequence[float], exclude_mm: float) -> list[float]:
    """Where the cuts across one axis lie: over the extent of ``values``, each at the middle of its share of it, at
    most a quarter of ``exclude_mm`` apart and at most ``MAX_CUTS`` of them."""
    if not values:
        return []
    low, high = min(values), max(values)
    count = max(1, min(MAX_CUTS, math.ceil((high - low) / (STEP_SHARE * exclude_mm))))
    return [low + (high - low) * (index + 0.5) / count for index in range(count)]


def _principal(piece: _Piece, centre: tuple[float, float]) -> tuple[float, tuple[float, float]]:
    """The angle of the piece's first principal direction from the plane's first axis, and the integral of the
    squared distance along each principal direction, about its centroid."""
    uu = piece.second[0] - piece.area * centre[0] ** 2
    vv = piece.second[1] - piece.area * centre[1] ** 2
    uv = piece.second[2] - piece.area * centre[0] * centre[1]
    angle = 0.5 * math.atan2(2 * uv, uu - vv)
    c, s = math.cos(angle), math.sin(angle)
    return angle, (uu * c * c + 2 * uv * s * c + vv * s * s, uu * s * s - 2 * uv * s * c + vv * c * c)


def nominal(piece: _Piece, load: Carried, plane: tuple[int, float]) -> Cut:
    """The nominal stress of ``piece``, of the cut across ``plane``'s axis at its distance, under ``load``, the
    forces of a body it bounds. Raises ``_Unassessed`` for a piece of no area or bending stiffness."""
    axis, at = plane
    if piece.area <= 0:
        raise _Unassessed(IRREGULAR)
    u, v = (axis + 1) % 3, (axis + 2) % 3
    centre = (piece.first[0] / piece.area, piece.first[1] / piece.area)
    angle, along = _principal(piece, centre)
    if min(along) <= 0:
        raise _Unassessed(IRREGULAR)
    point = [0.0, 0.0, 0.0]
    point[axis], point[u], point[v] = at, centre[0], centre[1]
    force = load.force
    moment = [m - t for m, t in zip(load.moment, _cross(point, force), strict=True)]
    c, s = math.cos(angle), math.sin(angle)
    first = [abs((p[0] - centre[0]) * c + (p[1] - centre[1]) * s) for p in piece.corners]
    second = [abs(-(p[0] - centre[0]) * s + (p[1] - centre[1]) * c) for p in piece.corners]
    about_first, about_second = moment[u] * c + moment[v] * s, -moment[u] * s + moment[v] * c
    bending = abs(about_first) * max(second) / along[1] + abs(about_second) * max(first) / along[0]
    shear, twist = math.hypot(force[u], force[v]), abs(moment[axis])
    sigma = abs(force[axis]) / piece.area + bending
    tau = SHEAR_FACTOR * shear / piece.area + twist * piece.perimeter / (2 * TORSION_SHARE * piece.area**2)
    stress = math.sqrt(sigma**2 + 3 * tau**2)
    return Cut(axis, at, piece.area, abs(force[axis]), shear, math.hypot(moment[u], moment[v]), twist, stress)
