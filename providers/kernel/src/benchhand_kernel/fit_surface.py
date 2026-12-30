# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How an overlap component reads against the two mating surfaces of a press fit that states its limits and no
region (bead bhn-5ecrd, the lead's D18; provider protocol 2.31.0). ``interference`` reports the reading and the core
holds its depth to the fit's limits; ``joint_sweep`` holds it at each sample to the most the request gives.

- **The bore.** The hole's feature resolves (``features.faces_of_feature``) to faces that are cylinders about one
  axis, of one radius within ``AXIS_TOLERANCE_MM``, each facing that axis at its witnesses, so the hole's material lies
  outside the radius. Any other bore is unresolved, and nothing is read against it. A face is read as it is trimmed,
  never as the rectangle of angle and length its parameters span. Its *trims* are its edges other than a seam and
  other than an edge it shares with another face of the bore.
- **The shaft.** The shaft's feature resolves to faces of its part, of any type.
- **Located.** By the Boolean's history (``measure.Overlap.images``), each face of a component comes from a face of
  the shaft's occurrence or of the hole's. A component is located only when all of these hold:

  - it has a face from the bore and a face from the shaft's feature: it touches both mating faces as trimmed;
  - no face comes from a face of the shaft other than its feature's;
  - every other face faces away from the axis or along it, never toward it: its outward normal ``n`` and the
    radial direction ``r`` at each of its points have ``n · r`` of at least ``-FOOTPRINT_TOLERANCE_MM`` (in mm, over
    the distance to the axis). Only planes and cylinders about the bore's axis are read; a face of any other surface
    explains nothing;
  - a face of the hole's occurrence other than the bore that lies along the axis, a *cap* such as the hole's end
    face where a rib runs out past the bore's edge, lies in the plane of one of the bore's trims, within the
    tolerance: it is proved to end the component at the bore's edge;
  - the exact distance of the bore's axis to it is at least the bore's radius, less ``FOOTPRINT_TOLERANCE_MM``.

  Together these make each point of the component explained: the ray from it toward the axis stays in the component
  until it leaves through a face that faces the axis, and only the bore's do, so it ends on the bore as trimmed. A
  part of a component that lies beyond a void, such as the far wall of a pocket in the hole's wall, is bounded by a
  face that faces the axis, so the whole component explains nothing.
- **Depth.** ``depth_mm`` is an upper bound on the component's radial penetration, how far it reaches past the
  bore's radius. Its footprint is the range of angle about the axis that holds it, read from its bounding boxes in
  frames on the axis, never from its centroid. In frames turned about the axis at most ``ANGLE_STEP`` apart across
  that range, each box gives the most the component reaches along that frame's x. A point of the component lies
  between two of those directions, so it is no farther from the axis than the larger of the two over
  ``cos(step / 2)``. The rounding of the boxes, ``FOOTPRINT_TOLERANCE_MM``, is added once. Penetration is radial:
  the core compares it with half the largest shaft less the smallest hole, whose sizes are diameters."""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import fit_region

from benchhand_kernel import features, measure

FOOTPRINT_TOLERANCE_MM: Final = fit_region.REGION_TOLERANCE_MM
"""The rounding of the kernel's bounds, applied once to a component's footprint, its faces' facing and its depth."""
AXIS_TOLERANCE_MM: Final = 1e-6
"""How far the bore's faces, or a component's cylinder, may be from one axis and one radius."""
AXIS_COSINE: Final = 1 - 1e-9
"""How near the bore's faces' axes must be to parallel, as a cosine."""
ALONG_SINE: Final = 1e-9
"""How near a plane's normal must be to the axis for the plane to lie across it, as a sine."""
FACING_COSINE: Final = features.NORMAL_COSINE
"""How near a bore witness's normal must be to pointing at the axis, as a cosine."""
ANGLE_STEP: Final = 2 * math.pi / 128
"""The widest turn between two frames a depth is read in: over ``cos(step / 2)`` it overstates a radius by 0.03 %."""
IDENTITY: Final = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)

Point = tuple[float, float, float]


class Unresolved(ValueError):
    """A fit whose surfaces can't be resolved: nothing is read against it."""


class Facing(enum.Enum):
    """How a face of a component faces the bore's axis."""

    AWAY = "away"
    ALONG = "along"
    TOWARD = "toward"


@dataclass(frozen=True)
class Bore:
    """The hole's resolved bore, in its part's frame: its axis, an x direction across it, its radius, its faces by
    B-rep index, and its trims, in the bore's frame (:func:`_framed`)."""

    origin: Point
    axis: Point
    across: Point
    radius: float
    faces: tuple[int, ...] = ()
    trims: tuple[Any, ...] = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class Surfaces:
    """A resolved press fit: the bore of the hole's part, and the faces of the shaft's part, by B-rep index."""

    bore: Bore
    shaft_faces: frozenset[int]


@dataclass(frozen=True)
class Reading:
    """A component against a fit: located or not, and when located, the upper bound on its depth in mm."""

    located: bool
    depth_mm: float | None = None


def _dot(one: Sequence[float], other: Sequence[float]) -> float:
    return math.fsum(a * b for a, b in zip(one, other, strict=True))


def _minus(one: Sequence[float], other: Sequence[float]) -> Point:
    return one[0] - other[0], one[1] - other[1], one[2] - other[2]


def _cross(one: Sequence[float], other: Sequence[float]) -> Point:
    return (
        one[1] * other[2] - one[2] * other[1],
        one[2] * other[0] - one[0] * other[2],
        one[0] * other[1] - one[1] * other[0],
    )


def _triple(direction: Any) -> Point:
    return direction.X(), direction.Y(), direction.Z()


def _cylinder(face: Any) -> Any:
    """The cylinder ``face`` lies on, with its location; ``Unresolved`` for another surface."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cylinder  # noqa: PLC0415

    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() != GeomAbs_Cylinder:
        raise Unresolved("a face of the bore isn't a cylinder")
    return surface.Cylinder()


def _on_axis(face: Any, first: Any) -> None:
    """``Unresolved`` unless ``face`` lies on the cylinder of ``first``, the bore's first face's: on its axis, at its
    radius."""
    cylinder = _cylinder(face)
    position, axis = cylinder.Position(), first.Position()
    z, origin = _triple(axis.Direction()), _triple(axis.Location())
    offset = _minus(_triple(position.Location()), origin)
    if (
        abs(_dot(_triple(position.Direction()), z)) < AXIS_COSINE
        or math.hypot(*_cross(offset, z)) > AXIS_TOLERANCE_MM
    ):
        raise Unresolved("the bore's faces aren't on one axis")
    if abs(cylinder.Radius() - first.Radius()) > AXIS_TOLERANCE_MM:
        raise Unresolved("the bore's faces aren't of one radius")


def _facing(patches: Sequence[Mapping[str, Any]], bore: Bore) -> bool:
    """Whether each witness's normal points at the bore's axis, so the hole's material lies outside its radius."""
    for patch in patches:
        point = patch["point_mm"]
        offset = _minus(point, bore.origin)
        along = _dot(offset, bore.axis)
        radial = _minus(offset, tuple(along * each for each in bore.axis))
        length = math.hypot(*radial)
        if length <= 0.0 or _dot(patch["normal"], radial) / length > -FACING_COSINE:
            return False
    return True


def _edges(face: Any) -> list[Any]:
    from OCP.TopAbs import TopAbs_EDGE  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    cast = getattr(TopoDS, "Edge_s", None) or TopoDS.Edge
    found, walk = [], TopExp_Explorer(face, TopAbs_EDGE)
    while walk.More():
        found.append(cast(walk.Current()))
        walk.Next()
    return found


def _trims(faces: Sequence[Any], bore: Bore) -> tuple[Any, ...]:
    """The bore's trims, in its frame: each edge of its faces that is no seam and bounds only one of them."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415

    seen, uses = measure.shape_map(), []
    for face in faces:
        for edge in _edges(face):
            if BRep_Tool.IsClosed_s(edge, face):
                continue
            index = seen.FindIndex(edge)
            if index == 0:
                index = seen.Add(edge)
                uses.append(0)
            uses[index - 1] += 1
    return tuple(
        _framed(seen.FindKey(index + 1), bore, IDENTITY, 0.0)
        for index, count in enumerate(uses)
        if count == 1
    )


def _bore(shape: Any, feature: Mapping[str, Any]) -> Bore:
    found = features.faces_of_feature(feature, shape)
    if isinstance(found, str):
        raise Unresolved(f"the bore's feature doesn't resolve: {found}")
    faces = measure.faces_of(shape)
    first = _cylinder(faces[found[0]])
    for index in found:
        _on_axis(faces[index], first)
    axis = first.Position()
    bore = Bore(
        _triple(axis.Location()),
        _triple(axis.Direction()),
        _triple(axis.XDirection()),
        float(first.Radius()),
        tuple(found),
    )
    if not _facing(feature["locator"]["patches"], bore):
        raise Unresolved("the bore's faces don't face their axis, so they hold no hole")
    trims = _trims([faces[index] for index in found], bore)
    return Bore(bore.origin, bore.axis, bore.across, bore.radius, bore.faces, trims)


def resolve(
    hole: Any, hole_feature: Mapping[str, Any] | None, shaft: Any, shaft_feature: Mapping[str, Any] | None
) -> Surfaces:
    """The surfaces of a press fit, from the shapes of the hole's and the shaft's parts in their own frames and the
    features the fit names on each, None for a feature the part lacks. ``Unresolved`` says why there are none."""
    if hole_feature is None or shaft_feature is None:
        raise Unresolved("the features file names no such feature of the part")
    bore = _bore(hole, hole_feature)
    found = features.faces_of_feature(shaft_feature, shaft)
    if isinstance(found, str):
        raise Unresolved(f"the shaft's feature doesn't resolve: {found}")
    return Surfaces(bore, frozenset(found))


def _framed(solid: Any, bore: Bore, placement: Sequence[float], turn: float) -> Any:
    """``solid``, in world coordinates, in the bore's frame turned by ``turn`` about its axis: z along the axis."""
    from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    placed = gp_Trsf()
    placed.SetValues(*placement[:12])
    frame = gp_Trsf()
    frame.SetTransformation(gp_Ax3(gp_Pnt(*bore.origin), gp_Dir(*bore.axis), gp_Dir(*bore.across)))
    spin = gp_Trsf()
    spin.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), -turn)
    return solid.Moved(TopLoc_Location(spin.Multiplied(frame.Multiplied(placed.Inverted()))))


def _box(shape: Any) -> tuple[Point, Point]:
    """A box that holds ``shape``, from its geometry and its tolerances, never from a mesh."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415

    found = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, found, False, True)
    low, high = found.CornerMin(), found.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


def _extent(shape: Any, direction: Point) -> tuple[float, float]:
    """The range of ``direction · p`` over the points ``p`` of ``shape``, from a box that holds it in a frame whose z is
    ``direction``: the box's rounding only widens it."""
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    frame = gp_Trsf()
    frame.SetTransformation(gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(*direction)))
    low, high = _box(shape.Moved(TopLoc_Location(frame)))
    return low[2], high[2]


def _normal(face: Any) -> tuple[Point, Point] | None:
    """A point of ``face``'s surface and the face's outward unit normal there, or None where it has none."""
    from OCP.BRepGProp import BRepGProp_Face  # noqa: PLC0415
    from OCP.BRepTools import BRepTools  # noqa: PLC0415
    from OCP.gp import gp_Pnt, gp_Vec  # noqa: PLC0415

    u_low, u_high, v_low, v_high = BRepTools.UVBounds_s(face)
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal((u_low + u_high) / 2, (v_low + v_high) / 2, point, normal)
    if normal.Magnitude() <= 0.0:
        return None
    normal.Normalize()
    return _triple(point), _triple(normal)


def _plane_facing(face: Any, normal: Point) -> Facing:
    """How a plane, ``face`` in the bore's frame with its outward ``normal``, faces the axis: ``n · r`` over the face is
    the least of ``m · p`` along ``m``, ``n`` less its part along the axis, which is linear in ``p``."""
    across = math.hypot(normal[0], normal[1])
    if across < ALONG_SINE:
        return Facing.ALONG
    least = _extent(face, (normal[0] / across, normal[1] / across, 0.0))[0]
    if least >= FOOTPRINT_TOLERANCE_MM:
        return Facing.AWAY
    return Facing.ALONG if least > -FOOTPRINT_TOLERANCE_MM else Facing.TOWARD


def _cylinder_facing(cylinder: Any, point: Point, normal: Point) -> Facing | None:
    """How a cylinder about the bore's axis faces it, from its outward ``normal`` at ``point``; None for a cylinder
    about another axis."""
    position = cylinder.Position()
    location, direction = _triple(position.Location()), _triple(position.Direction())
    if abs(direction[2]) < AXIS_COSINE or math.hypot(location[0], location[1]) > AXIS_TOLERANCE_MM:
        return None
    return Facing.AWAY if normal[0] * point[0] + normal[1] * point[1] > 0.0 else Facing.TOWARD


def _facing_of(face: Any) -> tuple[Facing, Point, Point] | None:
    """How ``face``, in the bore's frame, faces its axis, with a point of it and its normal there; None for a face that
    isn't a plane or a cylinder about the axis."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane  # noqa: PLC0415

    found = _normal(face)
    if found is None:
        return None
    point, normal = found
    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() == GeomAbs_Plane:
        return _plane_facing(face, normal), point, normal
    if surface.GetType() == GeomAbs_Cylinder:
        facing = _cylinder_facing(surface.Cylinder(), point, normal)
        return None if facing is None else (facing, point, normal)
    return None


def _at_trim(bore: Bore, point: Point, normal: Point) -> bool:
    """Whether a cap, the plane through ``point`` with ``normal``, holds one of the bore's trims within the
    tolerance."""
    level = _dot(point, normal)
    for trim in bore.trims:
        low, high = _extent(trim, normal)
        if level - FOOTPRINT_TOLERANCE_MM <= low and high <= level + FOOTPRINT_TOLERANCE_MM:
            return True
    return False


def _as_face(shape: Any) -> Any:
    """``shape`` as a ``TopoDS_Face``: OCP 7.9 names the cast ``Face_s``, OCP 8 ``Face``."""
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    return (getattr(TopoDS, "Face_s", None) or TopoDS.Face)(shape)


def _explained(face: Any, bore: Bore, placement: Sequence[float], hole_side: bool) -> bool:
    """Whether a face of a component, other than the bore's, bounds it as an explained one: it faces away from the
    axis or along it, and as a cap of the hole's, lies in the plane of a trim."""
    found = _facing_of(_as_face(_framed(face, bore, placement, 0.0)))
    if found is None or found[0] is Facing.TOWARD:
        return False
    facing, point, normal = found
    return not hole_side or facing is not Facing.ALONG or _at_trim(bore, point, normal)


def _touches(
    component: measure.Component,
    found: measure.Overlap,
    occurrences: tuple[Any, Any],
    surfaces: Surfaces,
    placement: Sequence[float],
) -> bool:
    """Whether ``component`` touches the bore and the shaft's feature, as trimmed, and every other face of it bounds
    it as an explained one."""
    hole, shaft = occurrences
    faces = measure.faces_of(shaft)
    named = found.images([face for index, face in enumerate(faces) if index in surfaces.shaft_faces])
    others = found.images([face for index, face in enumerate(faces) if index not in surfaces.shaft_faces])
    bore = found.images([measure.faces_of(hole)[index] for index in surfaces.bore.faces])
    met = set()
    for face in measure.faces_of(component.solid):
        if others.Contains(face):
            return False
        if bore.Contains(face):
            met.add("bore")
            continue
        shaft_side = named.Contains(face)
        if not _explained(face, surfaces.bore, placement, not shaft_side):
            return False
        if shaft_side:
            met.add("shaft")
    return met == {"bore", "shaft"}


def _angles(low: Point, high: Point) -> tuple[float, float] | None:
    """The range of angle about z that holds the box from ``low`` to ``high``, or None when the box holds the axis or
    lies behind it."""
    if low[0] <= 0.0:
        return None
    least = math.atan2(low[1], low[0] if low[1] < 0 else high[0])
    most = math.atan2(high[1], low[0] if high[1] > 0 else high[0])
    return least, most


def _axis_distance(framed: Any, low: float, high: float) -> float:
    """The exact distance of the axis to a component in the bore's frame, over a segment past both its ends."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415

    segment = BRepBuilderAPI_MakeEdge(gp_Pnt(0.0, 0.0, low - 1.0), gp_Pnt(0.0, 0.0, high + 1.0)).Edge()
    return measure.distance(segment, framed)


def _footprint(solid: Any, bore: Bore, placement: Sequence[float]) -> tuple[float, float, float, float]:
    """The angle a component's footprint starts at and turns through, and its length's ends along the axis."""
    low, high = _box(_framed(solid, bore, placement, 0.0))
    middle = math.atan2((low[1] + high[1]) / 2, (low[0] + high[0]) / 2)
    low, high = _box(_framed(solid, bore, placement, middle))
    angles = _angles(low, high)
    if angles is None:
        return middle - math.pi, 2 * math.pi, low[2], high[2]
    return middle + angles[0], angles[1] - angles[0], low[2], high[2]


def _depth(solid: Any, bore: Bore, placement: Sequence[float], start: float, turn: float) -> float:
    """The upper bound on how far past the bore's radius a component reaches, over its footprint's angle."""
    count = max(1, math.ceil(turn / ANGLE_STEP))
    step = turn / count
    reach = max(
        _box(_framed(solid, bore, placement, start + index * step))[1][0] for index in range(count + 1)
    )
    return max(reach, 0.0) / math.cos(step / 2) + FOOTPRINT_TOLERANCE_MM - bore.radius


def read(
    component: measure.Component,
    found: measure.Overlap,
    occurrences: tuple[Any, Any],
    surfaces: Surfaces,
    placement: Sequence[float],
) -> Reading:
    """How ``component`` of the overlap ``found`` reads against ``surfaces``: ``occurrences`` are the hole's and the
    shaft's occurrences as the Boolean was given them, and ``placement`` the world placement of the hole's."""
    if not _touches(component, found, occurrences, surfaces, placement):
        return Reading(located=False)
    bore = surfaces.bore
    start, turn, low, high = _footprint(component.solid, bore, placement)
    framed = _framed(component.solid, bore, placement, 0.0)
    if _axis_distance(framed, low, high) < bore.radius - FOOTPRINT_TOLERANCE_MM:
        return Reading(located=False)
    return Reading(located=True, depth_mm=_depth(component.solid, bore, placement, start, turn))
