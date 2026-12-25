# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The horizontal skins of a part in its print orientation (design-v8.8 §14 M6.5; ``wall_thickness`` of
``kernel/inspect``).

A skin is a pair of opposed horizontal planar faces of a valid closed solid: the upper faces up and the lower faces
down, as the outward normals of a floor or a roof are, with their regions overlapping in x and y. Its thickness is
the exact distance between the two planes in z, never a sample, so a consumer can judge it in layers. The part is
turned by the print orientation first, about the origin, so a face is horizontal when its normal is along z in the
turned part; the faces are named by the B-rep index they have in the part's STEP, which the turn doesn't change.

Only planar faces pair: a face of a dome, a cone or a slope is in no pair. A pair may span a cavity, as the top and
bottom of a hollow block do, and each skin of the cavity is its own pair. A part with more than
``SKIN_FACES_MAX`` horizontal planar faces gets no list, which lists nothing and is no claim that it has no skin. At
most ``SKIN_PAIRS_MAX`` pairs are kept, the thinnest, so a pair that isn't listed is thicker than each that is."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from benchhand_kernel import measure, rotation

__all__ = ["SKIN_FACES_MAX", "SKIN_PAIRS_MAX", "Skin", "skins", "turned"]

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


def turned(shape: Any, axis: list[float], deg: float) -> Any:
    """``shape`` turned by ``deg`` degrees about ``axis`` through the origin. ``ValueError`` for an axis of no length
    or a value that isn't finite, which no rotation is."""
    found = rotation.matrix(axis, deg)
    if found is None:
        raise ValueError("the rotation has an axis of no length or a value that isn't finite")
    (a, b, c), (d, e, f), (g, h, i) = found
    return measure.placed(shape, [a, b, c, 0.0, d, e, f, 0.0, g, h, i, 0.0, 0.0, 0.0, 0.0, 1.0])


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


def _levels(shape: Any, solid: Any) -> tuple[list[_Face], list[_Face]]:
    """The up-facing and the down-facing horizontal planar faces of ``solid``, as faces of ``shape``."""
    up: list[_Face] = []
    down: list[_Face] = []
    for face in measure.faces_of(solid):
        level = _level(face)
        index = measure.face_index(shape, face) if level is not None else None
        if level is not None and index is not None:
            (up if level[0] else down).append(_Face(face, index, level[1]))
    return up, down


def _overlap_mm2(upper: _Face, lower: _Face) -> float:
    """The area, in x and y, that the two faces share: the common part of the upper face and the lower one moved
    up into its plane."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common  # noqa: PLC0415
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.gp import gp_Trsf, gp_Vec  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    lift = gp_Trsf()
    lift.SetTranslation(gp_Vec(0.0, 0.0, upper.z - lower.z))
    moved = lower.face.Moved(TopLoc_Location(lift))
    if measure.box(upper.face).IsOut(measure.box(moved)):
        return 0.0
    common = BRepAlgoAPI_Common(upper.face, moved)
    if not common.IsDone():
        return 0.0
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(common.Shape(), props)
    return float(props.Mass())


def _solid_skins(shape: Any, solid: Any) -> list[Skin] | None:
    """The pairs of one solid, None when it has more horizontal planar faces than the bound allows."""
    up, down = _levels(shape, solid)
    if len(up) + len(down) > SKIN_FACES_MAX:
        return None
    found = []
    for upper in up:
        for lower in down:
            if upper.z - lower.z > SEPARATION_MIN_MM and _overlap_mm2(upper, lower) > OVERLAP_MIN_MM2:
                found.append(Skin(lower.index, upper.index, upper.z - lower.z))
    return found


def skins(shape: Any) -> list[Skin] | None:
    """The skins of ``shape``, as it lies: each pair of opposed horizontal planar faces of each valid closed solid,
    thinnest first and at most ``SKIN_PAIRS_MAX`` of them; None when a solid has more horizontal planar faces than
    ``SKIN_FACES_MAX``."""
    found: list[Skin] = []
    for solid in measure.closed_solids(shape):
        own = _solid_skins(shape, solid)
        if own is None:
            return None
        found.extend(own)
    found.sort(key=lambda each: (each.thickness_mm, each.lower_face, each.upper_face))
    return found[:SKIN_PAIRS_MAX]
