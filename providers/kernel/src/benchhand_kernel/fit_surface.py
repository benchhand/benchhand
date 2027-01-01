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
  the core compares it with half the largest shaft less the smallest hole, whose sizes are diameters.
- **A ribbed bore** (bead bhn-gaqnh; design note bhn-7m48k sections 3 and 4, which amend D18). A hole feature of kind
  ``ribbed_bore`` names its patches by region: ``tip``, ``seat``, ``flank`` and ``lead_in``
  (:func:`ribbed_bore_of`). Its *rib set*, its tips, flanks and lead-ins, takes the place of the bore's faces, its
  radius is R_tip, and it falls into the ``ribs`` groups it states: there is no rib recogniser. Its tip diameter must
  lie within the hole diameters the fit's limits give. A component is located against it when it has a face from a
  tip and one from the shaft's feature, no face from the shaft's other faces, every other face of the hole's
  occurrence is a plane across the axis, a *cap*, that ends it at the edge of a rib whose tip it meets: in the plane
  of one of that rib's own trims, on its side of the axis, on the inner side of each of its flanks' planes and no
  farther from the axis than R_seat (:func:`_caps`), so a ledge joined to a rib, or one in the plane of another rib's
  trim, explains nothing; and every other face of the shaft's is a cylinder or a cone about the axis that faces away
  from it or a plane across it: the side opposite the ribs is a surface of revolution, so a lug that presses a flank
  sideways explains nothing. Membership replaces the
  facing test for the rib set's own faces, so tapered flanks, which face the axis, are allowed, and a seat, which is
  never a mating face, isn't one of them. It lies outside R_tip and along the axis within the rib set's exact extent.
  Its depth is read as a bore's, past R_tip. A ``ribbed_bore`` on the shaft's end, ribs on both ends, is
  unresolved."""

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
FULL_TURN_TOLERANCE: Final = 1e-6
"""How far short of a full turn, in radians, a tip's angular span may be and still wrap the whole axis."""
FACING_COSINE: Final = features.NORMAL_COSINE
"""How near a bore witness's normal must be to pointing at the axis, as a cosine."""
ANGLE_STEP: Final = 2 * math.pi / 128
"""The widest turn between two frames a depth is read in: over ``cos(step / 2)`` it overstates a radius by 0.03 %."""
REVOLUTION_SAMPLES: Final = 128
"""The steps along each ``v`` bound of a cylinder's or a cone's face its facing is proved over."""
LEAD_IN: Final = "lead_in"
"""The region of a bore's patch that names a lead-in, such as its entry chamfer."""
RIBBED: Final = "ribbed_bore"
"""The kind of a crush-rib hole's feature, read by its rib set (bead bhn-gaqnh)."""
TIP: Final = "tip"
SEAT: Final = "seat"
FLANK: Final = "flank"
RIB_REGIONS: Final = (TIP, SEAT, FLANK, LEAD_IN)
"""The regions a ``ribbed_bore``'s patches name: each patch names one."""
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
class RibSection:
    """One rib of a ``ribbed_bore``, in the bore's frame: its *trims*, the edges that bound only one of its faces, and
    its cross-section, the plane of each of its flanks with its outward normal and the direction across the axis toward
    its first tip. A cap credits a rib only when it lies in the plane of one of that rib's trims and within its
    cross-section (:func:`_caps`)."""

    trims: tuple[Any, ...] = field(compare=False, repr=False)
    flanks: tuple[tuple[Point, Point], ...]
    toward: Point


@dataclass(frozen=True)
class Ribs:
    """A ``ribbed_bore``'s rib set beyond its tips, by B-rep index: the tips alone, each rib's faces (its tips, flanks
    and lead-ins), in the order of each rib's lowest index, the seats' radius, the rib set's exact extent along
    the axis, in the bore's frame, and each rib's trims and cross-section, in the order of ``groups``."""

    tips: frozenset[int]
    groups: tuple[frozenset[int], ...]
    seat_radius: float
    span: tuple[float, float]
    sections: tuple[RibSection, ...]


@dataclass(frozen=True)
class Bore:
    """The hole's resolved bore, in its part's frame: its axis, an x direction across it, its radius, its faces by
    B-rep index, and its trims, in the bore's frame (:func:`_framed`). A ``ribbed_bore``'s radius is R_tip, its faces
    are its rib set and ``ribs`` holds the rest; a bore's ``ribs`` is None."""

    origin: Point
    axis: Point
    across: Point
    radius: float
    faces: tuple[int, ...] = ()
    trims: tuple[Any, ...] = field(default=(), compare=False, repr=False)
    ribs: Ribs | None = field(default=None, compare=False, repr=False)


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
    ribs: tuple[int, ...] = ()
    """For a located component of a ``ribbed_bore``, the ribs whose tips it has a face from, by index."""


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


def _coaxial(face: Any, first: Any) -> float:
    """The radius of ``face``'s cylinder; ``Unresolved`` unless it lies on the axis of ``first``, the cylinder of the
    bore's first face."""
    cylinder = _cylinder(face)
    position, axis = cylinder.Position(), first.Position()
    z, origin = _triple(axis.Direction()), _triple(axis.Location())
    offset = _minus(_triple(position.Location()), origin)
    if (
        abs(_dot(_triple(position.Direction()), z)) < AXIS_COSINE
        or math.hypot(*_cross(offset, z)) > AXIS_TOLERANCE_MM
    ):
        raise Unresolved("the bore's faces aren't on one axis")
    return float(cylinder.Radius())


def _on_axis(face: Any, first: Any) -> None:
    """``Unresolved`` unless ``face`` lies on the cylinder of ``first``, the bore's first face's: on its axis, at its
    radius."""
    if abs(_coaxial(face, first) - first.Radius()) > AXIS_TOLERANCE_MM:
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


def _adjoined(faces: Sequence[Any], seats: Sequence[int], leads: Sequence[int]) -> Any:
    """``Unresolved`` unless each of ``leads``, B-rep indices of the bore's lead-ins, shares an edge with one of
    ``seats``, its cylinders, or with a lead-in that does. The edges of all of them, in a map (:func:`measure.shape_map`),
    when they do."""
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
    return reached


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


def _named(shape: Any, patches: Sequence[Mapping[str, Any]], what: str) -> list[int]:
    """The B-rep indices of the faces a ribbed bore's ``patches`` of one region name; ``Unresolved`` when one doesn't
    resolve."""
    if not patches:
        return []
    found = features.faces_of_feature({"locator": {"patches": list(patches)}}, shape)
    if isinstance(found, str):
        raise Unresolved(f"the ribbed bore's {what} don't resolve: {found}")
    return found


def _regions(patches: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """A ribbed bore's patches by region; ``Unresolved`` for a patch whose region isn't one of ``RIB_REGIONS``, or
    with no tip or no seat."""
    found: dict[str, list[Mapping[str, Any]]] = {name: [] for name in RIB_REGIONS}
    for index, patch in enumerate(patches):
        region = patch.get("region")
        if region not in found:
            raise Unresolved(f"the ribbed bore's patch {index} names no region tip, seat, flank or lead_in")
        found[region].append(patch)
    for needed in (TIP, SEAT):
        if not found[needed]:
            raise Unresolved(f"the ribbed bore names no {needed}")
    return found


def _seat_radius(faces: Sequence[Any], seats: Sequence[int], first: Any, bore: Bore) -> float:
    """The radius of a ribbed bore's ``seats``, R_seat: ``Unresolved`` unless they are cylinders on the tips' axis of
    one radius, larger than R_tip."""
    radii = [_coaxial(faces[index], first) for index in seats]
    if max(radii) - min(radii) > AXIS_TOLERANCE_MM:
        raise Unresolved("the ribbed bore's seats aren't of one radius")
    if radii[0] <= bore.radius + AXIS_TOLERANCE_MM:
        raise Unresolved("the ribbed bore's seats don't lie outside its tips")
    return radii[0]


def _flank(face: Any, bore: Bore, index: int) -> None:
    """``Unresolved`` unless ``face``, a flank of a ribbed bore in its part's frame, is a plane whose normal isn't
    along the bore's axis."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415

    surface = BRepAdaptor_Surface(_as_face(_framed(face, bore, IDENTITY, 0.0)), True)
    if surface.GetType() != GeomAbs_Plane:
        raise Unresolved(f"the ribbed bore's flank face {index} isn't a plane")
    normal = _triple(surface.Plane().Position().Direction())
    if math.hypot(normal[0], normal[1]) < ALONG_SINE:
        raise Unresolved(f"the ribbed bore's flank face {index} lies across its axis")


def _cylinder_face(radius: float, low: float, high: float) -> Any:
    """A cylinder face of ``radius`` about z, from ``low`` to ``high`` along it."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: PLC0415
    from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt  # noqa: PLC0415

    surface = gp_Cylinder(gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), radius)
    return BRepBuilderAPI_MakeFace(surface, 0.0, 2 * math.pi, low, high).Face()


def _plane_face(level: float, low: Point, high: Point) -> Any:
    """A plane face across z at ``level``, past the box from ``low`` to ``high`` across it."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: PLC0415
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt  # noqa: PLC0415

    plane = gp_Pln(gp_Pnt(0.0, 0.0, level), gp_Dir(0.0, 0.0, 1.0))
    return BRepBuilderAPI_MakeFace(plane, low[0] - 1.0, high[0] + 1.0, low[1] - 1.0, high[1] + 1.0).Face()


def _outer_reach(framed: Any) -> float:
    """The exact largest distance of the axis, z, to ``framed``, a shape in the bore's frame: the radius of a
    cylinder about z past the box that holds it, less the shape's exact distance to that cylinder."""
    low, high = _box(framed)
    outer = math.hypot(max(abs(low[0]), abs(high[0])), max(abs(low[1]), abs(high[1]))) + 1.0
    return outer - measure.distance(_cylinder_face(outer, low[2] - 1.0, high[2] + 1.0), framed)


def _axial(framed: Any) -> tuple[float, float]:
    """The exact extent along the axis, z, of ``framed``, a shape in the bore's frame: from planes across z past the
    box that holds it, less the shape's exact distance to each."""
    low, high = _box(framed)
    bottom, top = low[2] - 1.0, high[2] + 1.0
    return (
        bottom + measure.distance(_plane_face(bottom, low, high), framed),
        top - measure.distance(_plane_face(top, low, high), framed),
    )


def _in_annulus(face: Any, bore: Bore, seat_radius: float, index: int) -> None:
    """``Unresolved`` unless ``face``, a flank or a lead-in of a ribbed bore, lies wholly between R_tip and R_seat,
    within the tolerance, by its exact distances to the axis."""
    framed = _as_face(_framed(face, bore, IDENTITY, 0.0))
    low, high = _box(framed)
    if (
        _axis_distance(framed, low[2], high[2]) < bore.radius - FOOTPRINT_TOLERANCE_MM
        or _outer_reach(framed) > seat_radius + FOOTPRINT_TOLERANCE_MM
    ):
        raise Unresolved(f"the ribbed bore's face {index} doesn't lie wholly between its tips and its seats")


def _flanks_adjoined(faces: Sequence[Any], flanks: Sequence[int], reached: Any) -> None:
    """``Unresolved`` unless each of ``flanks`` shares an edge with a tip, or with a lead-in that does: one of
    ``reached``'s edges."""
    for index in flanks:
        if not any(reached.FindIndex(edge) != 0 for edge in _open_edges(faces[index])):
            raise Unresolved(
                f"the ribbed bore's flank face {index} shares no edge with a tip or a lead-in that does"
            )


def _groups(faces: Sequence[Any], members: Sequence[int]) -> tuple[frozenset[int], ...]:
    """``members``, B-rep indices, in the groups their shared edges join, each in the order of its lowest index."""
    edges, owners = measure.shape_map(), {index: index for index in members}

    def root(index: int) -> int:
        while owners[index] != index:
            owners[index] = owners[owners[index]]
            index = owners[index]
        return index

    first: dict[int, int] = {}
    for index in members:
        for edge in _open_edges(faces[index]):
            key = edges.FindIndex(edge) or edges.Add(edge)
            if key in first:
                owners[root(index)] = root(first[key])
            else:
                first[key] = index
    grouped: dict[int, set[int]] = {}
    for index in members:
        grouped.setdefault(root(index), set()).add(index)
    return tuple(sorted((frozenset(each) for each in grouped.values()), key=min))


def _partial(face: Any, index: int) -> None:
    """``Unresolved`` when ``face``, a tip of a ribbed bore, wraps the whole way around its axis: a full cylinder, such
    as a collar at the tips' radius, is no rib."""
    from OCP.BRepTools import BRepTools  # noqa: PLC0415

    u_low, u_high, _v_low, _v_high = BRepTools.UVBounds_s(face)
    if u_high - u_low >= 2 * math.pi - FULL_TURN_TOLERANCE:
        raise Unresolved(
            f"the ribbed bore's tip face {index} wraps the whole way around its axis, so it is no rib"
        )


def _flanked(groups: Sequence[frozenset[int]], flanks: frozenset[int]) -> None:
    """``Unresolved`` unless each of ``groups``, the ribs of a ribbed bore, holds a flank: a group of tips and lead-ins
    alone shows no rib, so it can't be counted as one."""
    for group in groups:
        if not group & flanks:
            raise Unresolved(
                f"the ribbed bore's faces {', '.join(map(str, sorted(group)))} hold no flank, so they show no rib"
            )


def _rib_set(shape: Any, named: Mapping[str, Sequence[Mapping[str, Any]]], bore: Bore, first: Any) -> Ribs:
    """A ribbed bore's rib set past its tips, ``bore``'s faces, each part of it checked; ``Unresolved`` says why it
    doesn't hold."""
    faces = measure.faces_of(shape)
    for index in bore.faces:
        _partial(faces[index], index)
    seats = _named(shape, named[SEAT], "seats")
    seat_radius = _seat_radius(faces, seats, first, bore)
    if not _facing(named[SEAT], bore):
        raise Unresolved("the ribbed bore's seats don't face their axis")
    flanks = _named(shape, named[FLANK], "flanks")
    leads = _named(shape, named[LEAD_IN], "lead-ins")
    for index in flanks:
        _flank(faces[index], bore, index)
    for index in leads:
        _lead_in(faces[index], bore)
    for index in (*flanks, *leads):
        _in_annulus(faces[index], bore, seat_radius, index)
    _flanks_adjoined(faces, flanks, _adjoined(faces, bore.faces, leads))
    members = sorted({*bore.faces, *flanks, *leads})
    groups = _groups(faces, members)
    _flanked(groups, frozenset(flanks))
    span = _axial(_framed(measure.compound([faces[index] for index in members]), bore, IDENTITY, 0.0))
    sections = tuple(_section(faces, group, frozenset(flanks), bore) for group in groups)
    return Ribs(frozenset(bore.faces), groups, seat_radius, span, sections)


def _section(faces: Sequence[Any], group: frozenset[int], flanks: frozenset[int], bore: Bore) -> RibSection:
    """The trims and the cross-section of one rib, ``group``, of a ribbed bore whose faces so far are its tips."""
    planes = []
    for index in sorted(group & flanks):
        found = _normal(_as_face(_framed(faces[index], bore, IDENTITY, 0.0)))
        if found is None:
            raise Unresolved(f"the ribbed bore's flank face {index} has no normal")
        planes.append(found)
    tip = _normal(_as_face(_framed(faces[min(group & frozenset(bore.faces))], bore, IDENTITY, 0.0)))
    across = math.hypot(tip[0][0], tip[0][1]) if tip is not None else 0.0
    if tip is None or across <= 0.0:
        raise Unresolved("a tip of the ribbed bore has no point off its axis")
    toward = (tip[0][0] / across, tip[0][1] / across, 0.0)
    return RibSection(_trims([faces[index] for index in sorted(group)], bore), tuple(planes), toward)


def ribbed_bore_of(shape: Any, feature: Mapping[str, Any]) -> Bore:
    """The ribbed bore that ``feature``, a stored ``ribbed_bore`` of the hole's part, names on ``shape``, the part's
    shape in its own frame (bead bhn-gaqnh; design note bhn-7m48k section 3): its tips, cylinders of one axis and one
    radius, R_tip, that face it; its seats, cylinders on that axis of one radius, R_seat, over R_tip, that face it;
    its flanks, planes whose normal isn't along the axis, and its lead-ins, cones about it that face it and hold no
    apex, each sharing an edge with a tip or with a lead-in that does and lying wholly between R_tip and R_seat. Its
    tips, flanks and lead-ins, the rib set, fall into exactly the ``ribs`` groups it states, each holding a flank, and
    no tip wraps the whole way around the axis, so a collar at R_tip is never counted as a rib. ``Unresolved`` says why
    it doesn't hold. The bore's radius is R_tip and its faces the rib set; seats are never mating faces."""
    ribs = feature.get("ribs")
    if not isinstance(ribs, int) or isinstance(ribs, bool) or ribs < 1:
        raise Unresolved("the ribbed bore states no rib count")
    named = _regions(feature["locator"]["patches"])
    shape_faces = measure.faces_of(shape)
    tips = _named(shape, named[TIP], "tips")
    first = _cylinder(shape_faces[tips[0]])
    for index in tips:
        _on_axis(shape_faces[index], first)
    axis = first.Position()
    bore = Bore(
        _triple(axis.Location()),
        _triple(axis.Direction()),
        _triple(axis.XDirection()),
        float(first.Radius()),
        tuple(tips),
    )
    if not _facing(named[TIP], bore):
        raise Unresolved("the ribbed bore's tips don't face their axis, so they hold no hole")
    rib_set = _rib_set(shape, named, bore, first)
    if len(rib_set.groups) != ribs:
        raise Unresolved(
            f"the ribbed bore's tips, flanks and lead-ins fall into {len(rib_set.groups)} groups joined by shared "
            f"edges, not the {ribs} ribs it states"
        )
    members = sorted(set().union(*rib_set.groups))
    trims = _trims([shape_faces[index] for index in members], bore)
    return Bore(bore.origin, bore.axis, bore.across, bore.radius, tuple(members), trims, rib_set)


def _sized(bore: Bore, diameter: tuple[float, float] | None) -> None:
    """``Unresolved`` unless a ribbed ``bore``'s tip diameter, twice R_tip, lies within ``diameter``, the smallest and
    the largest hole its fit's limits give, within the tolerance."""
    if diameter is None:
        raise Unresolved("the request gives no hole diameter to hold the ribbed bore's tips to")
    low, high = diameter
    measured = 2 * bore.radius
    if not low - FOOTPRINT_TOLERANCE_MM <= measured <= high + FOOTPRINT_TOLERANCE_MM:
        raise Unresolved(
            f"the ribbed bore's measured tip diameter, {measured:.6f} mm, lies outside the {low:g} to {high:g} mm "
            "its fit's limits give"
        )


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
    hole: Any,
    hole_feature: Mapping[str, Any] | None,
    shaft: Any,
    shaft_feature: Mapping[str, Any] | None,
    hole_diameter: tuple[float, float] | None = None,
) -> Surfaces:
    """The surfaces of a press fit, from the shapes of the hole's and the shaft's parts in their own frames and the
    features the fit names on each, None for a feature the part lacks. A ``ribbed_bore`` hole is read by its rib set
    (:func:`ribbed_bore_of`), its tips held to ``hole_diameter``, the smallest and the largest hole the fit's limits
    give; one on the shaft's end, ribs on both ends, is unresolved. ``Unresolved`` says why there are none."""
    if hole_feature is None or shaft_feature is None:
        raise Unresolved("the features file names no such feature of the part")
    if shaft_feature.get("kind") == RIBBED:
        raise Unresolved("the shaft's feature is a ribbed bore, so the fit has ribs on both ends")
    if hole_feature.get("kind") == RIBBED:
        bore = ribbed_bore_of(hole, hole_feature)
        _sized(bore, hole_diameter)
    else:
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


def _at_trim(trims: Sequence[Any], point: Point, normal: Point) -> bool:
    """Whether a cap, the plane through ``point`` with ``normal``, holds one of ``trims`` within the tolerance."""
    level = _dot(point, normal)
    for trim in trims:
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
    return not hole_side or facing is not Facing.ALONG or _at_trim(bore.trims, point, normal)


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


Cap = tuple[Any, Point, Point]
"""A cap of a component of a ribbed bore's fit: a face of the hole's occurrence, in the bore's frame, that is a plane
across the axis, with a point of it and its outward normal."""


def _rib_side(framed: Any, shaft_side: bool) -> bool | Cap:
    """Whether ``framed``, a face of a component of a ribbed bore's fit in the bore's frame, other than the rib set's,
    bounds it as an explained one: of the shaft's feature, a cylinder or a cone about the axis that faces away from it,
    or a plane across it, so the side opposite the ribs is a surface of revolution. Of the hole's occurrence, a plane
    across the axis is a cap, given back for a credited rib to explain (:func:`_caps`). A seat, a pocket wall or any
    other face explains nothing."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Plane  # noqa: PLC0415

    found = _facing_of(framed)
    if found is None:
        return False
    facing, point, normal = found
    if BRepAdaptor_Surface(framed, True).GetType() == GeomAbs_Plane:
        if math.hypot(normal[0], normal[1]) >= ALONG_SINE:
            return False
        return True if shaft_side else (framed, point, normal)
    return shaft_side and facing is Facing.AWAY


def _caps(cap: Cap, section: RibSection, seat_radius: float) -> bool:
    """Whether ``cap`` ends a component at the edge of one rib, ``section``: it lies in the plane of one of that rib's
    own trims, on its side of the axis, on the inner side of each of its flanks' planes and no farther from the axis
    than its seats, each within the tolerance. Another rib's trim in the same plane, such as one a ledge beside the
    rib reaches, explains nothing."""
    face, point, normal = cap
    if not _at_trim(section.trims, point, normal) or _extent(face, section.toward)[0] <= 0.0:
        return False
    if any(
        _extent(face, outward)[1] > _dot(on, outward) + FOOTPRINT_TOLERANCE_MM
        for on, outward in section.flanks
    ):
        return False
    return _outer_reach(face) <= seat_radius + FOOTPRINT_TOLERANCE_MM


def _rib_faces(
    component: measure.Component,
    found: measure.Overlap,
    occurrences: tuple[Any, Any],
    surfaces: Surfaces,
    placement: Sequence[float],
) -> tuple[set[int], list[Cap]] | None:
    """The ribs whose tips ``component`` has a face from and its caps, when it also has a face from the shaft's
    feature, none from the shaft's other faces, and every other face beside the rib set's and its caps bounds it as an
    explained one (:func:`_rib_side`); else None."""
    hole, shaft = occurrences
    ribs = surfaces.bore.ribs
    assert ribs is not None  # only a ribbed bore is read so
    faces, hole_faces = measure.faces_of(shaft), measure.faces_of(hole)
    named = found.images([face for index, face in enumerate(faces) if index in surfaces.shaft_faces])
    others = found.images([face for index, face in enumerate(faces) if index not in surfaces.shaft_faces])
    rib_set = found.images([hole_faces[index] for index in surfaces.bore.faces])
    tips = [found.images([hole_faces[index] for index in group & ribs.tips]) for group in ribs.groups]
    met: set[int] = set()
    caps: list[Cap] = []
    shafted = False
    for face in measure.faces_of(component.solid):
        if others.Contains(face):
            return None
        if rib_set.Contains(face):
            met |= {index for index, each in enumerate(tips) if each.Contains(face)}
            continue
        shaft_side = named.Contains(face)
        side = _rib_side(_as_face(_framed(face, surfaces.bore, placement, 0.0)), shaft_side)
        if side is False:
            return None
        if side is not True:
            caps.append(side)
        shafted = shafted or shaft_side
    return (met, caps) if met and shafted else None


def _rib_touches(
    component: measure.Component,
    found: measure.Overlap,
    occurrences: tuple[Any, Any],
    surfaces: Surfaces,
    placement: Sequence[float],
) -> tuple[int, ...] | None:
    """The ribs whose tips ``component`` has a face from, when its faces are explained (:func:`_rib_faces`) and each of
    its caps ends it at the edge of one of those ribs (:func:`_caps`); else None."""
    read = _rib_faces(component, found, occurrences, surfaces, placement)
    if read is None:
        return None
    ribs = surfaces.bore.ribs
    assert ribs is not None  # only a ribbed bore is read so
    met, caps = read
    for cap in caps:
        if not any(_caps(cap, ribs.sections[index], ribs.seat_radius) for index in sorted(met)):
            return None
    return tuple(sorted(met))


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
    bore = surfaces.bore
    ribs: tuple[int, ...] = ()
    if bore.ribs is None:
        if not _touches(component, found, occurrences, surfaces, placement):
            return Reading(located=False)
    else:
        met = _rib_touches(component, found, occurrences, surfaces, placement)
        if met is None or not _within_span(component.solid, bore, placement):
            return Reading(located=False)
        ribs = met
    start, turn, low, high = _footprint(component.solid, bore, placement)
    framed = _framed(component.solid, bore, placement, 0.0)
    if _axis_distance(framed, low, high) < bore.radius - FOOTPRINT_TOLERANCE_MM:
        return Reading(located=False)
    return Reading(located=True, depth_mm=_depth(component.solid, bore, placement, start, turn), ribs=ribs)


def _within_span(solid: Any, bore: Bore, placement: Sequence[float]) -> bool:
    """Whether ``solid``, a component of a ribbed bore's fit, lies along the axis within the rib set's exact extent,
    within the tolerance."""
    assert bore.ribs is not None  # only a ribbed bore has a span
    low, high = _axial(_framed(solid, bore, placement, 0.0))
    return (
        bore.ribs.span[0] - FOOTPRINT_TOLERANCE_MM <= low
        and high <= bore.ribs.span[1] + FOOTPRINT_TOLERANCE_MM
    )
