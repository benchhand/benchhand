# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How an overlap component reads against the two mating surfaces of a press fit that states its limits and no
region (bead bhn-5ecrd, the lead's D18; provider protocol 2.31.0). ``interference`` reports the reading and the core
holds its depth to the fit's limits; ``joint_sweep`` holds it at each sample to the most the request gives.

- **The bore.** The hole's feature resolves (``features.faces_of_feature``) to faces that are cylinders about one
  axis, of one radius within ``AXIS_TOLERANCE_MM``, each facing that axis at its witnesses, so the hole's material lies
  outside the radius, and each filling the rectangle of angle and length its parameters span, its area within
  ``AREA_REL_TOLERANCE`` of that rectangle's, so its trims are straight. Any other bore is unresolved, and nothing is
  read against it.
- **The shaft.** The shaft's feature resolves to faces of its part, of any type.
- **Located.** A component is located only when all three hold, each of the whole component:

  - every face it takes from the shaft's occurrence comes from a face of the shaft's feature, by the Boolean's
    history (``measure.Overlap.images``);
  - the exact distance of the bore's axis to it is at least the bore's radius, less ``FOOTPRINT_TOLERANCE_MM``;
  - its footprint, a range of angle about the axis and of length along it that holds every point of it, lies over
    the bore's faces: faces whose length holds the footprint's, within the tolerance, and whose angles together
    cover its angle.

  The footprint is read from the component's bounding boxes in frames on the bore's axis, never from its centroid.
  A face of the hole's occurrence other than the bore, such as a side face where a rib ends at the bore's edge, may
  bound it, as the footprint keeps it over the bore.
- **Depth.** ``depth_mm`` is an upper bound on the component's radial penetration, how far it reaches past the
  bore's radius. In frames turned about the axis at most ``ANGLE_STEP`` apart across the footprint's angle, each box
  gives the most the component reaches along that frame's x. A point of the component lies between two of those
  directions, so it is no farther from the axis than the larger of the two over ``cos(step / 2)``. The rounding of the
  boxes, ``FOOTPRINT_TOLERANCE_MM``, is added once. Penetration is radial: the core compares it with half the largest
  shaft less the smallest hole, whose sizes are diameters."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts import fit_region

from benchhand_kernel import features, measure

FOOTPRINT_TOLERANCE_MM: Final = fit_region.REGION_TOLERANCE_MM
"""The rounding of the kernel's bounds, applied once to a component's footprint and depth."""
AXIS_TOLERANCE_MM: Final = 1e-6
"""How far the bore's faces may be from one axis and one radius."""
AXIS_COSINE: Final = 1 - 1e-9
"""How near the bore's faces' axes must be to parallel, as a cosine."""
FACING_COSINE: Final = features.NORMAL_COSINE
"""How near a bore witness's normal must be to pointing at the axis, as a cosine."""
AREA_REL_TOLERANCE: Final = 1e-6
"""How far a bore face's area may be, relative, from the rectangle of angle and length it spans."""
ANGLE_STEP: Final = 2 * math.pi / 128
"""The widest turn between two frames a depth is read in: over ``cos(step / 2)`` it overstates a radius by 0.03 %."""

Point = tuple[float, float, float]


class Unresolved(ValueError):
    """A fit whose surfaces can't be resolved: nothing is read against it."""


@dataclass(frozen=True)
class Span:
    """A bore face's rectangle on its axis: the angle it starts at and turns through, in radians, and its length."""

    start: float
    turn: float
    low: float
    high: float


@dataclass(frozen=True)
class Bore:
    """The hole's resolved bore, in its part's frame: its axis, an x direction across it, its radius and its faces'
    spans in that frame."""

    origin: Point
    axis: Point
    across: Point
    radius: float
    spans: tuple[Span, ...]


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


def _cylinder(face: Any) -> tuple[Any, tuple[float, float, float, float]]:
    """The cylinder ``face`` lies on, with its location, and its parameters' bounds; ``Unresolved`` for another
    surface."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.BRepTools import BRepTools  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cylinder  # noqa: PLC0415

    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() != GeomAbs_Cylinder:
        raise Unresolved("a face of the bore isn't a cylinder")
    return surface.Cylinder(), BRepTools.UVBounds_s(face)


def _area(face: Any) -> float:
    from OCP.BRepGProp import BRepGProp  # noqa: PLC0415
    from OCP.GProp import GProp_GProps  # noqa: PLC0415

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return float(props.Mass())


def _span(face: Any, first: Any) -> Span:
    """``face``'s span about the axis of the cylinder ``first``, the bore's first face's; ``Unresolved`` when it isn't
    on that axis at that radius, or its trims aren't straight."""
    cylinder, (u_low, u_high, v_low, v_high) = _cylinder(face)
    position, axis = cylinder.Position(), first.Position()
    z, origin = _triple(axis.Direction()), _triple(axis.Location())
    own_z, own_origin = _triple(position.Direction()), _triple(position.Location())
    offset = _minus(own_origin, origin)
    off_axis = math.hypot(*_cross(offset, z))
    if abs(_dot(own_z, z)) < AXIS_COSINE or off_axis > AXIS_TOLERANCE_MM:
        raise Unresolved("the bore's faces aren't on one axis")
    if abs(cylinder.Radius() - first.Radius()) > AXIS_TOLERANCE_MM:
        raise Unresolved("the bore's faces aren't of one radius")
    rectangle = cylinder.Radius() * (u_high - u_low) * (v_high - v_low)
    if abs(_area(face) - rectangle) > AREA_REL_TOLERANCE * rectangle:
        raise Unresolved("a face of the bore doesn't fill the rectangle of angle and length it spans")
    x, y = _triple(axis.XDirection()), _cross(z, _triple(axis.XDirection()))
    own_x, own_y = _triple(position.XDirection()), _triple(position.YDirection())
    turn = math.atan2(_dot(own_x, y), _dot(own_x, x))
    sense = 1.0 if _dot(own_y, _cross(z, own_x)) > 0 else -1.0
    start = turn + (u_low if sense > 0 else -u_high)
    along = _dot(offset, z)
    ends = sorted(along + v * _dot(own_z, z) for v in (v_low, v_high))
    return Span(start, u_high - u_low, ends[0], ends[1])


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


def _bore(shape: Any, feature: Mapping[str, Any]) -> Bore:
    found = features.faces_of_feature(feature, shape)
    if isinstance(found, str):
        raise Unresolved(f"the bore's feature doesn't resolve: {found}")
    faces = measure.faces_of(shape)
    first, _ = _cylinder(faces[found[0]])
    axis = first.Position()
    spans = tuple(_span(faces[index], first) for index in found)
    bore = Bore(
        _triple(axis.Location()),
        _triple(axis.Direction()),
        _triple(axis.XDirection()),
        float(first.Radius()),
        spans,
    )
    if not _facing(feature["locator"]["patches"], bore):
        raise Unresolved("the bore's faces don't face their axis, so they hold no hole")
    return bore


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


def _covered(bore: Bore, start: float, turn: float, low: float, high: float) -> bool:
    """Whether the bore's faces lie under the footprint from angle ``start`` through ``turn`` and from ``low`` to
    ``high`` along the axis: faces whose length holds it, within the tolerance, whose angles together cover it."""
    slack = FOOTPRINT_TOLERANCE_MM / bore.radius
    pieces = []
    for span in bore.spans:
        if span.low - FOOTPRINT_TOLERANCE_MM <= low and high <= span.high + FOOTPRINT_TOLERANCE_MM:
            begin = (span.start - start) % (2 * math.pi)
            pieces.extend(
                [(begin, begin + span.turn), (begin - 2 * math.pi, begin - 2 * math.pi + span.turn)]
            )
    reach = 0.0
    for begin, end in sorted(pieces):
        if begin > reach + slack:
            break
        reach = max(reach, end)
    return reach >= min(turn, 2 * math.pi) - slack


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
    shaft: Any,
    surfaces: Surfaces,
    placement: Sequence[float],
) -> Reading:
    """How ``component`` of the overlap ``found`` reads against ``surfaces``: ``shaft`` is the shaft's occurrence as
    the Boolean was given it, and ``placement`` the world placement of the hole's occurrence."""
    faces = measure.faces_of(shaft)
    others = found.images([face for index, face in enumerate(faces) if index not in surfaces.shaft_faces])
    if any(others.Contains(face) for face in measure.faces_of(component.solid)):
        return Reading(located=False)
    bore = surfaces.bore
    start, turn, low, high = _footprint(component.solid, bore, placement)
    if not _covered(bore, start, turn, low, high):
        return Reading(located=False)
    framed = _framed(component.solid, bore, placement, 0.0)
    if _axis_distance(framed, low, high) < bore.radius - FOOTPRINT_TOLERANCE_MM:
        return Reading(located=False)
    return Reading(located=True, depth_mm=_depth(component.solid, bore, placement, start, turn))
