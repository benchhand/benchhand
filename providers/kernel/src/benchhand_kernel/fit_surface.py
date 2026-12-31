# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How an overlap component reads against the two mating surfaces of a press fit that states its limits and no
region (bead bhn-5ecrd, the lead's D18; provider protocol 2.31.0). ``interference`` reports the reading and the core
holds its depth to the fit's limits; ``joint_sweep`` holds it at each sample to the most the request gives.

- **The bore.** The hole's feature resolves (``features.faces_of_feature``) to faces that are cylinders about one
  axis, of one radius within ``AXIS_TOLERANCE_MM``, each facing that axis at its witnesses, so the hole's material lies
  outside the radius. Its patches of region ``lead_in`` (bead bhn-4umo9) are its *lead-ins*, such as an entry
  chamfer: each is a cone about that axis that faces it, holds no apex, lies wholly outside the radius, less
  ``FOOTPRINT_TOLERANCE_MM``, and shares an edge with a cylinder of the bore or with a lead-in that does. A lead-in
  faces the axis but holds no part of a component further from it than the bore does, so it is one of the bore's
  faces. Any other bore is unresolved, and nothing is read against it. A face is read as it is trimmed, never as the
  rectangle of angle and length its parameters span. Its *trims* are its edges, a lead-in's among them, other than a
  seam and other than an edge it shares with another face of the bore.
- **The shaft.** The shaft's feature resolves to faces of its part, of any type.
- **Located.** By the Boolean's history (``measure.Overlap.images``), each face of a component comes from a face of
  the shaft's occurrence or of the hole's. A component is located only when all of these hold:

  - it has a face from the bore and a face from the shaft's feature: it touches both mating faces as trimmed;
  - no face comes from a face of the shaft other than its feature's;
  - every other face faces away from the axis or along it, never toward it: its outward normal ``n`` and the
    radial direction ``r`` at each of its points have ``n · r`` of at least ``-FOOTPRINT_TOLERANCE_MM`` (in mm, over
    the distance to the axis). Only planes, and cylinders and cones about the bore's axis, are read, and a cylinder's or
    a cone's facing is proved over its whole face, never read at one point of it: an axis tilted within
    ``AXIS_COSINE`` can turn the sign of a steep cone's ``n · r`` across a face (r1 review on PR #1694). A face that
    holds a cone's apex is never read (bead bhn-4umo9). A face of any other surface explains nothing, and nor does a
    cone of the hole's occurrence other than the bore's lead-ins;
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
REVOLUTION_SAMPLES: Final = 128
"""The steps along each ``v`` bound of a cylinder's or a cone's face its facing is proved over."""
LEAD_IN: Final = "lead_in"
"""The region of a bore's patch that names a lead-in, such as its entry chamfer."""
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


def _about_axis(position: Any) -> bool:
    """Whether a surface's ``position``, an axis placement in the bore's frame, lies on the bore's axis, z."""
    location, direction = _triple(position.Location()), _triple(position.Direction())
    return abs(direction[2]) >= AXIS_COSINE and math.hypot(location[0], location[1]) <= AXIS_TOLERANCE_MM


def _holds_apex(face: Any, cone: Any) -> bool:
    """Whether ``face``, on ``cone``, holds its apex, within the tolerance: there ``n · r`` changes sign."""
    return measure.distance(measure.vertex(_triple(cone.Apex())), face) <= FOOTPRINT_TOLERANCE_MM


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


def _lead_in(face: Any, bore: Bore) -> None:
    """``Unresolved`` unless ``face``, a lead-in of the bore in its part's frame, is a cone about the bore's axis that
    faces it, holds no apex and lies wholly outside the bore's radius, less the tolerance."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cone  # noqa: PLC0415

    framed = _as_face(_framed(face, bore, IDENTITY, 0.0))
    if BRepAdaptor_Surface(framed, True).GetType() != GeomAbs_Cone:
        raise Unresolved("a lead-in of the bore isn't a cone")
    facing = _facing_of(framed)
    if facing is None:
        raise Unresolved(
            "a lead-in of the bore isn't a cone about its axis that holds no apex, with its facing proved over it"
        )
    if facing[0] is not Facing.TOWARD:
        raise Unresolved("a lead-in of the bore doesn't face its axis, so it holds no hole")
    low, high = _box(framed)
    if _axis_distance(framed, low[2], high[2]) < bore.radius - FOOTPRINT_TOLERANCE_MM:
        raise Unresolved("a lead-in of the bore reaches inside the bore's radius")


def _open_edges(face: Any) -> list[Any]:
    """The edges of ``face`` other than its seams."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415

    return [edge for edge in _edges(face) if not BRep_Tool.IsClosed_s(edge, face)]


def _adjoined(faces: Sequence[Any], seats: Sequence[int], leads: Sequence[int]) -> None:
    """``Unresolved`` unless each of ``leads``, B-rep indices of the bore's lead-ins, shares an edge with one of
    ``seats``, its cylinders, or with a lead-in that does."""
    reached = measure.shape_map()
    for index in seats:
        for edge in _open_edges(faces[index]):
            reached.Add(edge)
    left = set(leads)
    grew = True
    while left and grew:
        grew = False
        for index in sorted(left):
            edges = _open_edges(faces[index])
            if any(reached.FindIndex(edge) != 0 for edge in edges):
                for edge in edges:
                    reached.Add(edge)
                left.discard(index)
                grew = True
    if left:
        raise Unresolved(
            f"the bore's lead-in face {min(left)} shares no edge with the bore or a lead-in that does"
        )


def _lead_ins(shape: Any, patches: Sequence[Mapping[str, Any]], bore: Bore) -> list[int]:
    """The B-rep indices of the bore's lead-ins, its ``patches`` of region ``lead_in``, each checked
    (:func:`_lead_in`, :func:`_adjoined`). ``Unresolved`` when one doesn't hold."""
    if not patches:
        return []
    found = features.faces_of_feature({"locator": {"patches": list(patches)}}, shape)
    if isinstance(found, str):
        raise Unresolved(f"the bore's lead-ins don't resolve: {found}")
    faces = measure.faces_of(shape)
    for index in found:
        _lead_in(faces[index], bore)
    _adjoined(faces, bore.faces, found)
    return found


def bore_of(shape: Any, feature: Mapping[str, Any]) -> Bore:
    """The bore that ``feature``, a stored feature of the hole's part, names on ``shape``, the part's shape in its own
    frame: its cylinders and its lead-ins, checked. ``Unresolved`` says why there is none."""
    patches = feature["locator"]["patches"]
    seats = [patch for patch in patches if patch.get("region") != LEAD_IN]
    if not seats:
        raise Unresolved("the bore's feature names no cylinder, only lead-ins")
    found = features.faces_of_feature({"locator": {"patches": seats}}, shape)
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
    if not _facing(seats, bore):
        raise Unresolved("the bore's faces don't face their axis, so they hold no hole")
    leads = [patch for patch in patches if patch.get("region") == LEAD_IN]
    held = tuple(sorted({*found, *_lead_ins(shape, leads, bore)}))
    trims = _trims([faces[index] for index in held], bore)
    return Bore(bore.origin, bore.axis, bore.across, bore.radius, held, trims)


def _is_cylinder(face: Any) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cylinder  # noqa: PLC0415

    return BRepAdaptor_Surface(face, True).GetType() == GeomAbs_Cylinder


def _shaft_face(index: int, face: Any) -> None:
    """``Unresolved`` unless ``face``, B-rep face ``index`` of a shaft in the frame of its axis, is a cylinder or a cone
    about that axis, holding no apex, that faces away from it, or a plane across the axis or along it that never faces
    it."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415

    found = _facing_of(face)
    if found is None:
        raise Unresolved(
            f"its face {index} isn't a plane, or a cylinder or a cone about its axis that holds no apex, with its "
            "facing proved over it"
        )
    facing, _point, normal = found
    if facing is Facing.TOWARD:
        raise Unresolved(f"its face {index} faces its axis")
    tilted = math.hypot(normal[0], normal[1]) >= ALONG_SINE and abs(normal[2]) >= ALONG_SINE
    if tilted and BRepAdaptor_Surface(face, True).GetType() == GeomAbs_Plane:
        raise Unresolved(f"its face {index} is a plane neither across its axis nor along it")


def shaft_of(shape: Any, feature: Mapping[str, Any]) -> None:
    """``Unresolved`` unless ``feature``, a stored feature of a part, names on ``shape`` a shaft: cylinders and cones
    about one axis, which its first cylinder gives, that face away from it, and planes across that axis or along it,
    such as a journal's flats, that never face it (bead bhn-4umo9)."""
    found = features.faces_of_feature(feature, shape)
    if isinstance(found, str):
        raise Unresolved(f"the shaft's feature doesn't resolve: {found}")
    faces = measure.faces_of(shape)
    first = next((faces[index] for index in found if _is_cylinder(faces[index])), None)
    if first is None:
        raise Unresolved("it names no cylinder to give its axis")
    axis = _cylinder(first).Position()
    frame = Bore(_triple(axis.Location()), _triple(axis.Direction()), _triple(axis.XDirection()), 0.0)
    for index in found:
        _shaft_face(index, _as_face(_framed(faces[index], frame, IDENTITY, 0.0)))


def resolve(
    hole: Any, hole_feature: Mapping[str, Any] | None, shaft: Any, shaft_feature: Mapping[str, Any] | None
) -> Surfaces:
    """The surfaces of a press fit, from the shapes of the hole's and the shaft's parts in their own frames and the
    features the fit names on each, None for a feature the part lacks. ``Unresolved`` says why there are none."""
    if hole_feature is None or shaft_feature is None:
        raise Unresolved("the features file names no such feature of the part")
    bore = bore_of(hole, hole_feature)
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


def _revolution(surface: Any) -> tuple[Any, float, float] | None:
    """The axis placement, the reference radius and the semi-angle of ``surface``, a cylinder's 0, when it is a cylinder
    or a cone; None for another surface."""
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder  # noqa: PLC0415

    kind = surface.GetType()
    if kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        return cylinder.Position(), float(cylinder.Radius()), 0.0
    if kind == GeomAbs_Cone:
        cone = surface.Cone()
        return cone.Position(), float(cone.RefRadius()), float(cone.SemiAngle())
    return None


def _radial_dot(revolved: tuple[Any, float, float]) -> tuple[Any, Any]:
    """On a cylinder or a cone, ``revolved`` (:func:`_revolution`), in the bore's frame: ``m(u)``, a unit normal of the
    surface along its parameter line ``u``, and ``f(u, v) = m(u) · r(u, v)``, ``r`` the radial direction about the
    bore's axis, z, at the surface's point ``(u, v)``."""
    position, radius, angle = revolved
    x, y, z = _triple(position.XDirection()), _triple(position.YDirection()), _triple(position.Direction())
    origin = _triple(position.Location())
    cosine, sine = math.cos(angle), math.sin(angle)

    def around(u: float) -> Point:
        return (
            math.cos(u) * x[0] + math.sin(u) * y[0],
            math.cos(u) * x[1] + math.sin(u) * y[1],
            math.cos(u) * x[2] + math.sin(u) * y[2],
        )

    def normal(u: float) -> Point:
        out = around(u)
        return cosine * out[0] - sine * z[0], cosine * out[1] - sine * z[1], cosine * out[2] - sine * z[2]

    def value(u: float, v: float) -> float:
        out, reach = around(u), radius + v * sine
        point = [origin[index] + reach * out[index] + v * cosine * z[index] for index in range(2)]
        along = normal(u)
        return along[0] * point[0] + along[1] * point[1]

    return normal, value


def _bounds(along: Any, low: float, high: float) -> tuple[float, float]:
    """Bounds on ``along(u)``, a trigonometric polynomial of degree 2 in ``u``, over ``low`` to ``high``: its values
    at ``REVOLUTION_SAMPLES`` steps ``h`` apart, widened by ``K h / 2``, ``K`` the bound on its slope its coefficients
    give, read exactly from eight values over a turn."""
    turns = [2 * math.pi * index / 8 for index in range(8)]
    values = [along(each) for each in turns]
    slope = 0.0
    for order in (1, 2):
        cosine = math.fsum(f * math.cos(order * t) for f, t in zip(values, turns, strict=True)) / 4
        sine = math.fsum(f * math.sin(order * t) for f, t in zip(values, turns, strict=True)) / 4
        slope += order * math.hypot(cosine, sine)
    step = (high - low) / REVOLUTION_SAMPLES
    found = [along(low + index * step) for index in range(REVOLUTION_SAMPLES + 1)]
    slack = slope * abs(step) / 2
    return min(found) - slack, max(found) + slack


def _radial_facing(face: Any, revolved: tuple[Any, float, float], normal: Point) -> Facing | None:
    """How ``face``, on a cylinder or a cone about the bore's axis, ``revolved`` (:func:`_revolution`), in the bore's
    frame, faces it, proved over the whole face; None when ``n · r`` may take both signs on it (r1 review on PR #1694).
    The surface's normal is ``±m(u)``, its sign that of the face's outward ``normal`` at its UV midpoint, and
    ``m(u) · r`` is linear in ``v`` and a trigonometric polynomial of degree 2 in ``u``. So over the face's UV bounds,
    which hold it as trimmed, its extremes lie on their two ``v`` bounds, and :func:`_bounds` holds them there. An axis
    tilted within ``AXIS_COSINE`` can turn the sign of a steep cone's ``n · r`` across a face: no point of it tells."""
    from OCP.BRepTools import BRepTools  # noqa: PLC0415

    u_low, u_high, v_low, v_high = BRepTools.UVBounds_s(face)
    _position, radius, angle = revolved
    if (radius + v_low * math.sin(angle)) * (radius + v_high * math.sin(angle)) <= 0.0:
        return None
    along, value = _radial_dot(revolved)
    sign = _dot(normal, along((u_low + u_high) / 2))
    if abs(sign) < 0.5:
        return None
    edges = [_bounds(lambda u, v=v: value(u, v), u_low, u_high) for v in (v_low, v_high)]
    least, most = min(each[0] for each in edges), max(each[1] for each in edges)
    if sign < 0.0:
        least, most = -most, -least
    if least > 0.0:
        return Facing.AWAY
    return Facing.TOWARD if most < 0.0 else None


def _facing_of(face: Any) -> tuple[Facing, Point, Point] | None:
    """How ``face``, in the bore's frame, faces its axis, with a point of it and its normal there; None for a face that
    isn't a plane, a cylinder about the axis or a cone about the axis that holds no apex, or for one of those two whose
    facing isn't proved over the whole face (:func:`_radial_facing`)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Plane  # noqa: PLC0415

    found = _normal(face)
    if found is None:
        return None
    point, normal = found
    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() == GeomAbs_Plane:
        return _plane_facing(face, normal), point, normal
    revolved = _revolution(surface)
    if revolved is None or not _about_axis(revolved[0]):
        return None
    if surface.GetType() == GeomAbs_Cone and _holds_apex(face, surface.Cone()):
        return None
    facing = _radial_facing(face, revolved, normal)
    return None if facing is None else (facing, point, normal)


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
    axis or along it, and as a cap of the hole's, lies in the plane of a trim. A cone of the hole's other than the
    bore's lead-ins, which the Boolean's history gives as the bore's, explains nothing (r1 review on PR #1694): such as
    the taper outside a ring a rib breaks through, it is no face the fit names."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Cone  # noqa: PLC0415

    framed = _as_face(_framed(face, bore, placement, 0.0))
    if hole_side and BRepAdaptor_Surface(framed, True).GetType() == GeomAbs_Cone:
        return False
    found = _facing_of(framed)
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
