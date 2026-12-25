# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The horizontal skins of a part in its print orientation, and what each wall ray is beside them (design-v8.8 §14
M6.5; ``wall_thickness`` of ``kernel/inspect``).

A skin is a pair of opposed horizontal planar faces of a valid closed solid: the upper faces up and the lower faces
down, as the outward normals of a floor or a roof are, with their regions overlapping in x and y. Its thickness is
the exact distance between the two planes in z, never a sample, so a consumer can judge it in layers; it is never
rounded up, as :func:`_apart` gives it, so a skin a hair short of a whole layer never reads as one. A floor modelled
away from z = 0 can read a hair thinner than it was drawn, as 10.6 - 10.0 is in floating point. The part is turned by the print orientation first, about the origin, so a face is horizontal when
its normal is along z in the turned part; the faces are named by the B-rep index they have in the part's STEP, which
the turn doesn't change.

Only planar faces pair: a face of a dome, a cone or a slope is in no pair. A pair may span a cavity, as the top and
bottom of a hollow block do, and each skin of the cavity is its own pair. A part with more than ``SKIN_FACES_MAX``
horizontal planar faces, over all its solids, gets no list, which lists nothing and is no claim that it has no skin.
At most ``SKIN_PAIRS_MAX`` pairs are kept, the thinnest, so a pair that isn't listed is thicker than each that is.

:meth:`Listing.kind` sorts a wall ray, cast in the part as modelled, by the listed skins: ``skin`` when it runs from
one face of a listed pair to the other, the first face it leaves the material through, so it crosses that skin's
material and measures its thickness; ``inside`` when both its ends lie in a listed skin of its own solid (between the
two planes, over the region their faces share) and it is at least as long as that skin is thick, so the skin is the
thinner way across there; otherwise ``across`` or ``up`` by its direction in the turned part."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from benchhand_kernel import measure, rotation

__all__ = ["SKIN_FACES_MAX", "SKIN_PAIRS_MAX", "Listing", "Skin", "listing", "turn_of", "turned"]

SKIN_FACES_MAX = 400
"""The most horizontal planar faces of a part the provider pairs: each pair is a Boolean, so the work is bounded."""
SKIN_PAIRS_MAX = 1000
"""The most pairs kept, the thinnest."""
LATERAL_TOLERANCE = 1e-9
"""How far a unit normal's x and y may be from 0 for a face to count as horizontal."""
SEPARATION_MIN_MM = 1e-9
"""The least distance in z between two planes for a pair: coincident planes are not a skin."""
OVERLAP_MIN_MM2 = 1e-6
"""The least area two faces share in x and y for a pair."""
INSIDE_TOLERANCE_MM = 1e-6
"""How far outside a skin's region a ray's end may be and still lie in it, as a ray along a side face of a plate is."""


@dataclass(frozen=True)
class Skin:
    """A pair: the B-rep indices of its faces and the exact distance between their planes in z."""

    lower_face: int
    upper_face: int
    thickness_mm: float


@dataclass(frozen=True)
class _Face:
    face: Any
    index: int
    z: float
    solid: int


@dataclass(frozen=True)
class _Prism:
    """A listed skin's region in the turned part: between its planes, over the faces ``region`` its faces share."""

    solid: int
    lower_z: float
    upper_z: float
    region: list[Any]
    box: Any

    def holds(self, point: measure.Vector) -> bool:
        from OCP.BRepClass import BRepClass_FaceClassifier  # noqa: PLC0415
        from OCP.gp import gp_Pnt  # noqa: PLC0415
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON  # noqa: PLC0415

        x, y, z = point
        if not self.lower_z - INSIDE_TOLERANCE_MM <= z <= self.upper_z + INSIDE_TOLERANCE_MM:
            return False
        level = gp_Pnt(x, y, self.upper_z)
        if self.box.IsOut(level):
            return False
        return any(
            BRepClass_FaceClassifier(face, level, INSIDE_TOLERANCE_MM).State() in (TopAbs_IN, TopAbs_ON)
            for face in self.region
        )


def turn_of(axis: Sequence[float], deg: float) -> rotation.Matrix:
    """The rotation by ``deg`` degrees about ``axis``. ``ValueError`` for an axis of no length or a value that isn't
    finite, which no rotation is."""
    found = rotation.matrix(list(axis), deg)
    if found is None:
        raise ValueError("the rotation has an axis of no length or a value that isn't finite")
    return found


def turned(shape: Any, turn: rotation.Matrix) -> Any:
    """``shape`` turned by ``turn`` about the origin; its faces keep their B-rep indices."""
    (a, b, c), (d, e, f), (g, h, i) = turn
    return measure.placed(shape, [a, b, c, 0.0, d, e, f, 0.0, g, h, i, 0.0, 0.0, 0.0, 0.0, 1.0])


def _apply(turn: rotation.Matrix, point: measure.Vector) -> measure.Vector:
    x, y, z = point
    (a, b, c), (d, e, f), (g, h, i) = turn
    return (a * x + b * y + c * z, d * x + e * y + f * z, g * x + h * y + i * z)


def _level(face: Any) -> tuple[bool, float] | None:
    """Whether ``face`` faces up, and the height of its plane, when it is a horizontal planar face of its solid: its
    outward normal is along +z or -z. None for any other face."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Vec  # noqa: PLC0415

    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() != GeomAbs_Plane:
        return None
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(surface.FirstUParameter(), surface.FirstVParameter(), point, normal)
    length = normal.Magnitude()
    if length <= 0.0:
        return None
    x, y, z = normal.X() / length, normal.Y() / length, normal.Z() / length
    if abs(x) > LATERAL_TOLERANCE or abs(y) > LATERAL_TOLERANCE:
        return None
    return z > 0.0, float(point.Z())


def _region(upper: _Face, lower: _Face) -> list[Any]:
    """The faces of what the two faces share in x and y, in the upper face's plane: the common part of the upper face
    and the lower one moved up into its plane. Empty when they share no area."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.gp import gp_Trsf, gp_Vec  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    lift = gp_Trsf()
    lift.SetTranslation(gp_Vec(0.0, 0.0, upper.z - lower.z))
    moved = lower.face.Moved(TopLoc_Location(lift))
    if measure.box(upper.face).IsOut(measure.box(moved)):
        return []
    common = BRepAlgoAPI_Common(upper.face, moved)
    if not common.IsDone():
        return []
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(common.Shape(), props)
    return measure.faces_of(common.Shape()) if props.Mass() > OVERLAP_MIN_MM2 else []


def _apart(upper_z: float, lower_z: float) -> float:
    """The distance from ``lower_z`` up to ``upper_z``, never more than it is: the float nearest their exact
    difference, or the next one down when that nearest is above it."""
    exact = Fraction(upper_z) - Fraction(lower_z)
    found = float(exact)
    return math.nextafter(found, 0.0) if Fraction(found) > exact else found


def _solid_pairs(up: list[_Face], down: list[_Face]) -> list[tuple[Skin, _Prism]]:
    """The pairs of one solid's up-facing and down-facing faces, each with its region."""
    found = []
    for upper in up:
        for lower in down:
            if upper.z - lower.z <= SEPARATION_MIN_MM:
                continue
            region = _region(upper, lower)
            if region:
                skin = Skin(lower.index, upper.index, _apart(upper.z, lower.z))
                box = measure.box(measure.compound(region))
                found.append((skin, _Prism(upper.solid, lower.z, upper.z, region, box)))
    return found


class Listing:
    """The skins of a part in the orientation ``turn`` (None as modelled), and what each of its wall rays is beside
    them. :func:`listing` builds one."""

    def __init__(
        self, shape: Any, turn: rotation.Matrix, pairs: list[tuple[Skin, _Prism]], solids: dict[int, int]
    ):
        pairs.sort(key=lambda each: (each[0].thickness_mm, each[0].lower_face, each[0].upper_face))
        kept = pairs[:SKIN_PAIRS_MAX]
        self.skins = [skin for skin, _ in kept]
        self._prisms: dict[int, list[tuple[float, _Prism]]] = {}
        for skin, prism in kept:
            self._prisms.setdefault(prism.solid, []).append((skin.thickness_mm, prism))
        self._pairs = {frozenset((skin.lower_face, skin.upper_face)) for skin in self.skins}
        self._turn = turn
        self._solids = solids
        self._faces = measure.FaceIndex(shape)

    def kind(self, face: Any, out: Any, start: measure.Vector, end: measure.Vector) -> str:
        """What the ray from ``start`` on ``face`` to ``end`` on ``out``, in the part as modelled, is: see the module."""
        first, last = self._faces.of(face), self._faces.of(out)
        if first is not None and last is not None and frozenset((first, last)) in self._pairs:
            return measure.RAY_SKIN
        low, high = _apply(self._turn, start), _apply(self._turn, end)
        length = math.dist(low, high)
        solid = self._solids.get(first) if first is not None else None
        for thickness, prism in self._prisms.get(solid, []) if solid is not None else []:
            if length >= thickness and prism.holds(low) and prism.holds(high):
                return measure.RAY_INSIDE
        dx, dy, dz = (b - a for a, b in zip(low, high, strict=True))
        return measure.RAY_UP if abs(dz) >= math.hypot(dx, dy) else measure.RAY_ACROSS


def _solid_levels(
    solid: Any, ordinal: int, index: measure.FaceIndex, solids: dict[int, int]
) -> tuple[list[_Face], list[_Face]]:
    """The up-facing and the down-facing horizontal planar faces of the solid numbered ``ordinal``, recording the
    solid of each of its faces in ``solids``."""
    up: list[_Face] = []
    down: list[_Face] = []
    for face in measure.faces_of(solid):
        found = index.of(face)
        if found is None:
            continue
        solids.setdefault(found, ordinal)
        level = _level(face)
        if level is not None:
            (up if level[0] else down).append(_Face(face, found, level[1], ordinal))
    return up, down


def listing(shape: Any, turn: rotation.Matrix | None) -> Listing | None:
    """The skins of ``shape`` turned by ``turn``: each pair of opposed horizontal planar faces of each valid closed
    solid, thinnest first and at most ``SKIN_PAIRS_MAX`` of them. None when the part has more horizontal planar faces,
    over all its solids, than ``SKIN_FACES_MAX``."""
    turn = turn or rotation.IDENTITY
    lying = turned(shape, turn)
    index = measure.FaceIndex(lying)
    solids: dict[int, int] = {}
    levels = [
        _solid_levels(solid, ordinal, index, solids)
        for ordinal, solid in enumerate(measure.closed_solids(lying))
    ]
    if sum(len(up) + len(down) for up, down in levels) > SKIN_FACES_MAX:
        return None
    pairs = [pair for up, down in levels for pair in _solid_pairs(up, down)]
    return Listing(shape, turn, pairs, solids)
