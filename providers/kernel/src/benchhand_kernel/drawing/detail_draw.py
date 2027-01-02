# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Drawing a part sheet's detail views on the part, with build123d (design-v8.7 §10 Part sheets, Detail views;
M4.14). What a detail view is, and what the checks read of it, is ``detail``, which needs no kernel.

A detail's parent is the first view that shows its feature: one that looks along the axis, draws a visible edge on
the feature's circle, and sees the feature's own rim. ``rim_seen`` tests the rim on the part: a ray toward the viewer
from the rim edge itself, at the end nearest the viewer, meets no material. The ray
starts on the rim, so a wall between the rim and the viewer blocks it however thin. So a hole behind another hole's
rim on the same circle is never credited with that rim, even when the two diameters differ by less than the 0.01 mm
the drawn circle is matched within. A face the rim bounds must be seen beside it too (``_rim_face_seen``), so a rear
bore whose opening is clear through a nearer coaxial bore of its diameter, but whose rim that bore's hides, is never
credited with the nearer rim. The parent view is then drawn again at the detail's scale and cut at the circle
(``detail.clipped_svg``).

An ordinary view's diameter or radius leader ends where the view sees its feature's own rim at the leader's tip:
``with_rims`` tests, under the tip of each leader angle, that one of the feature's own STEP faces (``AxisFeature.faces``)
is there and the feature's own rim is seen from the rim edge (``_rim_clear``), for the leader targets only, within
``MAX_RIM_PROBES`` (``rim_budget``);
the placer and the reconciliation read what it found (``View.rims``), and an arc centre's coordinate holds a tag
only where the view also draws a visible edge along the circle under it (``extension.drawn_rim``)."""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

import build123d as bd

from benchhand_kernel.drawing.detail import (
    TOLERANCE_MM,
    DetailView,
    boundary,
    clip_segment,
    clipped_svg,
    letters,
    records,
    shows,
    text_of,
)
from benchhand_kernel.drawing.extension import ON_GEOMETRY_MM
from benchhand_kernel.drawing.findings import DETAIL_LABEL, OVER_BUDGET, TABLE_INVALID, UNSUPPORTED, refused
from benchhand_kernel.drawing.geometry import Box, Point, Segment, distance_to_segment
from benchhand_kernel.drawing.layout import LEADER_ANGLES, along_view, leader_direction
from benchhand_kernel.drawing.memo import ShapeMemo
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, Vector, cross, dot
from benchhand_kernel.drawing.views import MAX_SVG_BYTES, draw_view

RIM_INSET_MM = (
    1e-4  # the rays start this far inside the rim, toward the axis: a hundredth of the circle's match
)
RAYS = 8  # round the rim, for a detail's parent
RAY_MET_MM = 1e-6  # a ray that runs through more material than this is blocked
ON_FACE_MM = 1e-4  # a point this near a face of the part is on it
ON_RIM_MM = 1e-3  # the face of a feature's cylinder is tested this far back from its rim
MAX_RIM_PROBES = 2400  # the probes of the part one sheet makes: 100 leader targets, each seen along two views
MAX_CORNER_PROBES = (
    2400  # the plane corners one sheet probes: 100 planes, each with 12 corners seen in two views
)


def _across(direction: Vector) -> tuple[Vector, Vector]:
    """Two unit vectors square to ``direction`` and to each other."""
    helper: Vector = (1.0, 0.0, 0.0) if abs(direction[0]) < 0.9 else (0.0, 1.0, 0.0)
    first = cross(direction, helper)
    size = math.sqrt(dot(first, first))
    first = (first[0] / size, first[1] / size, first[2] / size)
    return first, cross(direction, first)


def _times(k: float, v: Vector) -> Vector:
    return (k * v[0], k * v[1], k * v[2])


def _sum(a: Vector, b: Vector) -> Vector:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


@functools.lru_cache(maxsize=2)
def _reach(shape: bd.Shape) -> float:
    """How far a probe from the part must run to leave it: twice its bounding box's diagonal, and a millimetre. A
    probe runs once per ray and per corner of a sheet, and the box of a shape that doesn't change costs tens of
    milliseconds, so it is measured once (``Shape`` hashes and compares by its TShape and location)."""
    return 2 * shape.bounding_box().diagonal + 1.0


RAYS_CLEAR = ShapeMemo("rays-clear", limit=8)
"""Each ray's answer by the part, its start and its direction, which a layout at another scale asks again (bead
bhn-dqwa3)."""


def _ray_clear(shape: bd.Shape, start: bd.Vector, direction: Vector) -> bool:
    """Whether a ray from ``start`` toward the viewer along ``direction`` meets no material of the part."""
    key = (start.X, start.Y, start.Z, *direction)
    return RAYS_CLEAR.get(shape, key, lambda: _ray_met_nothing(shape, start, direction))


def _ray_met_nothing(shape: bd.Shape, start: bd.Vector, direction: Vector) -> bool:
    reach = _reach(shape)
    met = shape.intersect(bd.Edge.make_line(start, start + bd.Vector(*direction) * reach))
    return met is None or sum(e.length for e in met.edges()) <= RAY_MET_MM


def _clear(shape: bd.Shape, feature: AxisFeature, direction: Vector, across: Vector) -> bool:
    """Whether a ray toward the viewer along ``direction``, from the rim itself at the axis end nearest the viewer, on
    the unit ``across`` square to the axis, meets no material of the part. The ray starts on the rim edge, not beside
    it, so a wall between the rim and the viewer blocks it however thin, and however little of the rim it covers: an
    annulus a hundredth of the circle's match wide over the rim hides it (PR #1490 review r2, P0)."""
    near = max(feature.ends, key=lambda end: dot(end, direction))
    return _ray_clear(shape, bd.Vector(*near) + bd.Vector(*across) * feature.radius, direction)


FACING = (
    1e-3  # a face whose normal is nearer square to the view than this is seen edge-on, as a bore's wall is
)
MAX_PATCH_PROBES = 64  # the witness patches a note's flag probes per view (ruling D4)


def seen_points(shape: bd.Shape, patches: list[Any], direction: Vector) -> tuple[Vector, ...]:
    """The points of a feature the viewer along ``direction`` sees: each of its witness ``patches`` (a
    ``features.json`` locator's, whose point lies on the face it names) that faces the viewer, with a ray toward the
    viewer from its point meeting no material. Only the first ``MAX_PATCH_PROBES`` are probed, so a feature seen
    through none of them reads unseen, never seen."""
    seen = []
    for patch in patches[:MAX_PATCH_PROBES]:
        normal, point = tuple(patch["normal"]), tuple(float(c) for c in patch["point_mm"])
        if dot(normal, direction) > FACING and _ray_clear(shape, bd.Vector(*point), direction):
            seen.append((point[0], point[1], point[2]))
    return tuple(seen)


def seen_behind(shape: bd.Shape, patches: list[Any], origin: Vector, direction: Vector) -> tuple[Vector, ...]:
    """The points of a feature a section sees: each of its witness ``patches`` on the kept side of the cutting plane
    through ``origin`` with unit normal ``direction``, the viewer on the normal's side, that faces the viewer, with a
    ray toward the viewer from its point meeting no material before the plane, as the cut removes what lies beyond it
    (bead bhn-y9xhv: a section through a pocket sees the pocket). Only the first ``MAX_PATCH_PROBES`` are probed."""
    seen = []
    for patch in patches[:MAX_PATCH_PROBES]:
        normal, point = tuple(patch["normal"]), tuple(float(c) for c in patch["point_mm"])
        behind = -dot(tuple(p - o for p, o in zip(point, origin, strict=True)), direction)
        if behind <= RAY_MET_MM or dot(normal, direction) <= FACING:
            continue
        start = bd.Vector(*point)
        met = shape.intersect(bd.Edge.make_line(start, start + bd.Vector(*direction) * behind))
        if met is None or sum(e.length for e in met.edges()) <= RAY_MET_MM:
            seen.append((point[0], point[1], point[2]))
    return tuple(seen)


def _boxes(shape: bd.Shape) -> list[tuple[bd.Face, bd.BoundBox]]:
    return [(face, face.bounding_box()) for face in shape.faces()]


def _near(box: bd.BoundBox, point: bd.Vector) -> bool:
    low, high = box.min, box.max
    return all(
        getattr(low, a) - ON_FACE_MM <= getattr(point, a) <= getattr(high, a) + ON_FACE_MM for a in "XYZ"
    )


def _rim_face_seen(
    shape: bd.Shape,
    faces: list[tuple[bd.Face, bd.BoundBox]],
    feature: AxisFeature,
    rim: tuple[Vector, Vector],
) -> bool:
    """Whether the viewer sees a face the rim bounds, beside the rim: on a face of the part through the rim point on
    the unit ``across`` at the axis end nearest the viewer along ``direction`` (``rim``), the point nearest one
    ``RIM_INSET_MM`` off the rim across the axis, either side, faces the viewer and its ray toward the viewer meets no
    material. A bore's wall, seen edge-on, is no such face. So a rim is seen only where its own edge is drawn, not
    where a nearer coaxial bore's rim of the same circle hides it and only its opening is clear (PR #1490 review r1,
    P0)."""
    direction, across = rim
    near = max(feature.ends, key=lambda end: dot(end, direction))
    point = bd.Vector(*near) + bd.Vector(*across) * feature.radius
    view = bd.Vector(*direction)
    touching = [face for face, box in faces if _near(box, point) and face.distance_to(point) <= ON_FACE_MM]
    for side in (1.0, -1.0):
        probe = point + bd.Vector(*across) * (side * RIM_INSET_MM)
        for face in touching:
            _, on, _ = face.distance_to_with_closest_points(probe)
            if (on - point).length < RIM_INSET_MM / 2 or face.normal_at(on).dot(view) <= FACING:
                continue
            if _ray_clear(shape, on, direction):
                return True
    return False


def _rim_clear(
    shape: bd.Shape,
    faces: list[tuple[bd.Face, bd.BoundBox]],
    feature: AxisFeature,
    rim: tuple[Vector, Vector],
) -> bool:
    """Whether the viewer sees the feature's own rim at ``rim``: its opening is clear (``_clear``) and a face it
    bounds is seen beside it (``_rim_face_seen``)."""
    direction, across = rim
    return _clear(shape, feature, direction, across) and _rim_face_seen(shape, faces, feature, rim)


def rim_seen(shape: bd.Shape, feature: AxisFeature, direction: Vector) -> bool:
    """Whether a viewer along ``direction`` (from the part toward the viewer) sees the feature's own rim anywhere:
    at one of eight points round the rim, its opening is clear and a face it bounds is seen (``_rim_clear``)."""
    first, second = _across(feature.direction)
    faces = _boxes(shape)
    for index in range(RAYS):
        angle = 2 * math.pi * index / RAYS
        across = _sum(_times(math.cos(angle), first), _times(math.sin(angle), second))
        if _rim_clear(shape, faces, feature, (direction, across)):
            return True
    return False


def _leader_axes(
    views: dict[str, View], features: dict[str, Feature], targets: set[str]
) -> list[tuple[str, AxisFeature]]:
    """The views, by key, that look along each ordinary leader target's axis, with the target."""
    axes = [f for name, f in sorted(features.items()) if name in targets and isinstance(f, AxisFeature)]
    return [(key, f) for key, view in views.items() for f in axes if along_view(view, f)]


def rim_budget(drawing: Any, views: dict[str, View], features: dict[str, Feature], targets: set[str]) -> None:
    """The probes the sheet's rim tests make of the part within ``MAX_RIM_PROBES``, before any is made: one per
    leader angle (its face and its ray) for each ordinary leader target in each view along its axis, and a ray
    round the rim (eight) for each detail in each view that shows its feature."""
    probes = len(_leader_axes(views, features, targets)) * len(LEADER_ANGLES)
    probes += RAYS * sum(
        shows(view, features[r.feature]) for r in records(drawing) for view in views.values()
    )
    if probes > MAX_RIM_PROBES:
        message = f"the sheet's rim tests make {probes} probes of the part; a sheet makes {MAX_RIM_PROBES}"
        raise refused(OVER_BUDGET, message)


def _has_face(face: bd.Face, feature: AxisFeature, direction: Vector, across: Vector) -> bool:
    """Whether the feature's own cylinder face (``face``, the STEP face it resolved to) is on the unit ``across``
    square to its axis, just behind the rim nearest a viewer along ``direction``: a partial cylinder, such as a
    round's arc or half a bore, has none outside its arc, where the circle a view draws there, or another face of
    the part on it, is another feature's. The point is ``ON_RIM_MM`` back from the rim, so a face at the rim's end,
    square to the axis, is not taken for the cylinder's."""
    near, far = sorted(feature.ends, key=lambda end: dot(end, direction), reverse=True)
    along = bd.Vector(*far) - bd.Vector(*near)
    back = along.normalized() * min(ON_RIM_MM, along.length / 2) if along.length > 0 else along
    point = bd.Vector(*near) + back + bd.Vector(*across) * feature.radius
    return face.distance_to(point) <= ON_FACE_MM


def with_rims(
    shape: bd.Shape, views: dict[str, View], features: dict[str, Feature], targets: set[str]
) -> dict[str, View]:
    """Each view with the leader angles at which it sees each ordinary leader target's own rim (``View.rims``): the
    view looks along the target's axis, and under the tip of a leader at that angle the target's cylinder has a
    face (``_has_face``, one of its own STEP faces, ``AxisFeature.faces``) and the feature's own rim is seen
    (``_rim_clear``). A target whose faces are unknown has no rim. The rim a view draws on the
    circle there may be another feature's, over the target's hidden rim or where the target has none, which a
    leader to the target must not end on. Only ``targets`` are probed."""
    rims: dict[str, set[tuple[str, float]]] = {key: set() for key in views}
    faces = list(shape.faces())  # the STEP's faces, in the order ``resolve`` numbered them
    boxes = _boxes(shape) if targets else []
    for key, feature in _leader_axes(views, features, targets):
        own = [faces[number] for number in feature.faces if 0 <= number < len(faces)]
        if not own:
            continue
        plan = views[key].plan
        for angle in LEADER_ANGLES:
            u = leader_direction(angle)  # sheet +y runs down the view's up
            across = _sum(_times(u.x, plan.right), _times(-u.y, plan.up))
            if any(_has_face(face, feature, plan.direction, across) for face in own) and _rim_clear(
                shape, boxes, feature, (plan.direction, across)
            ):
                rims[key].add((feature.id, angle))
    return {key: replace(view, rims=frozenset(rims[key])) for key, view in views.items()}


def _edge_on(views: dict[str, View], features: dict[str, Feature]) -> Iterator[tuple[str, PlaneFeature]]:
    """Each plane feature, by the key of each view that sees it edge-on."""
    planes = [f for f in features.values() if isinstance(f, PlaneFeature)]
    for key, view in views.items():
        for plane in planes:
            if abs(dot(plane.normal, view.plan.direction)) <= 1e-9:
                yield key, plane


def corner_budget(views: dict[str, View], features: dict[str, Feature]) -> None:
    """The corners the sheet's plane-edge tests probe on the part within ``MAX_CORNER_PROBES``, before any is probed:
    each projected corner (``_nearest``) of each plane feature in each view that sees it edge-on. Each takes a
    boolean of the part and a distance from its faces (``_drawn_corners``), and the views are drawn again at each
    scale the sheet tries, so they are bounded like the rim tests (``rim_budget``) (PR #1537 delta review 2, P2)."""
    probes = sum(len(_nearest(views[key], plane)) for key, plane in _edge_on(views, features))
    if probes > MAX_CORNER_PROBES:
        message = f"the sheet's plane-edge tests probe {probes} corners of the part; a sheet probes {MAX_CORNER_PROBES}"
        raise refused(UNSUPPORTED, message)


def with_plane_edges(
    shape: bd.Shape, views: dict[str, View], features: dict[str, Feature]
) -> dict[str, View]:
    """Each view with its planes' own drawn corners (``View.edges``), for each plane feature the view sees edge-on
    (``_drawn_corners``). The sheet bounds them first (``corner_budget``)."""
    faces = list(shape.faces())  # the STEP's faces, in the order ``resolve`` numbered them
    part = (shape, _boxes(shape), faces)
    edges: dict[str, list[tuple[str, tuple[Point, ...]]]] = {key: [] for key in views}
    for key, plane in _edge_on(views, features):
        edges[key].append((plane.id, _drawn_corners(part, views[key], plane)))
    return {key: replace(view, edges=tuple(edges[key])) for key, view in views.items()}


def _nearest(view: View, plane: PlaneFeature) -> list[tuple[Point, Vector]]:
    """Each point of the sheet the plane's corners project to, with the corner nearest the viewer among them."""
    direction = view.plan.direction
    nearest: list[tuple[Point, Vector]] = []
    for corner in plane.vertices:
        point = view.to_sheet(corner)
        at = next((i for i, (p, _) in enumerate(nearest) if (p - point).length() <= ON_GEOMETRY_MM), None)
        if at is None:
            nearest.append((point, corner))
        elif dot(corner, direction) > dot(nearest[at][1], direction):
            nearest[at] = (nearest[at][0], corner)
    return nearest


_Part = tuple[bd.Shape, list[tuple[bd.Face, bd.BoundBox]], list[bd.Face]]
"""The part, its faces with their boxes, and a list of faces: the STEP's, or a plane's own."""


def _drawn_corners(part: _Part, view: View, plane: PlaneFeature) -> tuple[Point, ...]:
    """The plane's projected corners the view draws as its own: each where no material lies between the plane's own
    corner nearest the viewer that projects there and the viewer, within the attachment tolerance of the corner on the
    plane's outward side (``_attachment_clear``), and no other face of the part touches the plane's strip ahead of the
    corner (``_coincident_ahead``), so its own edge is the visible stroke there; or, behind material, where the view
    draws a hidden stroke on it and no visible one, so its own hidden edge is the only stroke there. A
    visible stroke over a hidden corner is another face's, as a foreground step's edge over a floor's projection is
    (PR #1537 review r1, P0), and so is one a hair above it (PR #1537 delta review, P0) or one exactly level with it,
    as a coplanar foreground pad's, whose contact has no volume (PR #1537 delta review 2, P0)."""
    shape, boxes, faces = part
    direction = view.plan.direction
    own = [faces[number] for number in plane.faces if 0 <= number < len(faces)]
    band = ON_GEOMETRY_MM / view.scale
    return tuple(
        p
        for p, corner in _nearest(view, plane)
        if (
            _attachment_clear(shape, corner, (plane.normal, direction), band)
            and not _coincident_ahead((shape, boxes, own), corner, (plane.normal, direction), band)
        )
        or (_on_any(p, view.hidden) and not _on_any(p, view.visible))
    )


def _attachment_clear(shape: bd.Shape, corner: Vector, axes: tuple[Vector, Vector], band: float) -> bool:
    """Whether no material of the part lies between ``corner`` and the viewer within ``band`` of it: in the box from
    the corner toward the viewer along ``direction``, ``band`` deep along the plane's outward ``normal`` (``axes``)
    and ``band`` either side square to both. A stroke the reconciliation would attach to lies within ``band`` of the
    corner on the sheet, so material there could draw it instead of the plane's own edge: a pad 5e-5 mm above the
    plane in front of it hides the corner and paints its own edge there. Material on the plane's inward side, below
    the plane, hides none of it; a face that only touches the box, with no volume in it, is
    ``_coincident_ahead``'s to refuse."""
    normal, direction = axes
    across = cross(direction, normal)
    reach = _reach(shape)
    origin = bd.Vector(*corner) - bd.Vector(*across) * band
    box = bd.Solid.make_box(2 * band, reach, band, bd.Plane(origin, x_dir=across, z_dir=normal))
    met = shape.intersect(box)
    volume = sum(solid.volume for solid in met.solids()) if met is not None else 0.0
    return volume <= 2 * band * RAY_MET_MM * RAY_MET_MM


def _coincident_ahead(
    part: _Part,
    corner: Vector,
    axes: tuple[Vector, Vector],
    band: float,
) -> bool:
    """Whether a face of the part other than the plane's own faces and their neighbours comes within ``band`` of the
    strip of the plane ahead of ``corner``: from the corner toward the viewer along ``direction``, ``band`` either
    side square to it (``axes``). Such a face meets the plane's level in front of the corner, or passes within the
    attachment tolerance of it, even where it holds no volume on the plane's outward side, as a foreground pad whose
    top is coplanar with the plane does: its edge may be the stroke the view draws over the corner, so the corner is
    ambiguous and isn't the plane's own (PR #1537 delta review 2, P0). Zero volume is no proof the corner is clear.
    The plane's own faces, and the faces that share a corner with them, as the side face, chamfer or round its edge
    runs into, or a face that meets it only at the corner, meet the strip only at the plane's own boundary. A plane whose faces are unknown has no own faces, so a
    corner of it with any face beside it is ambiguous."""
    shape, boxes, own = part
    normal, direction = axes
    across = bd.Vector(*cross(direction, normal)) * band
    start = bd.Vector(*corner)
    ahead = bd.Vector(*direction) * _reach(shape)
    strip = bd.Face(
        bd.Wire.make_polygon([start - across, start + across, start + across + ahead, start - across + ahead])
    )
    reach = strip.bounding_box()
    own_vertices = [vertex for face in own for vertex in face.vertices()]
    for face, box in boxes:
        if face in own or not _boxes_meet(box, reach, band) or face.distance_to(strip) > band:
            continue
        if not any(vertex.is_same(mine) for vertex in face.vertices() for mine in own_vertices):
            return True
    return False


def _boxes_meet(first: bd.BoundBox, second: bd.BoundBox, margin: float) -> bool:
    return all(
        getattr(first.min, a) - margin <= getattr(second.max, a)
        and getattr(second.min, a) - margin <= getattr(first.max, a)
        for a in "XYZ"
    )


def _on_any(point: Point, segments: tuple[Segment, ...]) -> bool:
    return any(distance_to_segment(point, s) <= ON_GEOMETRY_MM for s in segments)


@dataclass(frozen=True)
class DetailPlan:
    id: str
    letter: str
    feature: str
    scale_text: str
    factor: float
    parent: str


def _parent(shape: bd.Shape, ordinary_views: dict[str, View], feature: Feature) -> View | None:
    """The first view that draws the feature's circle and sees the feature's own rim."""
    for view in ordinary_views.values():
        if shows(view, feature):
            assert isinstance(feature, AxisFeature)  # shows() holds for a round feature only
            if rim_seen(shape, feature, view.plan.direction):
                return view
    return None


def _factor(record: Any, parse: Callable[[str], float], sheet_factor: float) -> tuple[str, float]:
    text = None if record.scale is None else text_of(record.scale)
    if text is None:
        raise refused(DETAIL_LABEL, f"detail {record.id}: it states no scale, so its label can't read one")
    if text == "auto":
        raise refused(UNSUPPORTED, f"detail {record.id}: scale auto: the sheet draws a stated scale")
    factor = parse(text)
    if factor <= sheet_factor * (1 + 1e-12):
        raise refused(UNSUPPORTED, f"detail {record.id}: scale {text} doesn't enlarge the sheet's scale")
    return text, factor


def plan_details(
    shape: bd.Shape,
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
) -> list[DetailPlan]:
    """Each detail view's plan with its parent view, the first view that shows its feature, and its letter in the
    sheet's one sequence of detail and section letters."""
    sheet_factor = next(iter(ordinary_views.values())).scale
    lettered = letters(drawing)
    plans = []
    for record in records(drawing):
        text, factor = _factor(record, parse, sheet_factor)
        parent = _parent(shape, ordinary_views, features[record.feature])
        if parent is None:
            raise refused(
                UNSUPPORTED,
                f"detail {record.id}: no view draws {record.feature} as a round feature seen along its axis",
            )
        if record.sheet is not None and record.sheet != parent.plan.sheet:
            raise refused(
                TABLE_INVALID,
                f"view {record.id}: sheet {record.sheet}: a detail view goes on its parent view "
                f"{parent.plan.id}'s sheet, {parent.plan.sheet}",
            )
        plans.append(DetailPlan(record.id, lettered[record.id], record.feature, text, factor, parent.plan.id))
    return plans


def draw_detail(shape: bd.Shape, plan: DetailPlan, parent: View, feature: AxisFeature) -> DetailView:
    """The parent view drawn again at the detail's scale and cut at the circle; the model origin is at sheet (0, 0)."""
    bound = boundary(feature, parent)
    drawn = draw_view(shape, replace(parent.plan, id=plan.id, beside="detail"), plan.factor)
    scale = plan.factor
    centre, radius = Point(scale * bound.u, -scale * bound.v), scale * bound.radius
    clipped = [
        [c for s in edges if (c := clip_segment(s, centre, radius)) is not None]
        for edges in (drawn.visible, drawn.hidden)
    ]
    circles = tuple((c, r) for c, r in drawn.circles if (c - centre).length() + r <= radius + TOLERANCE_MM)
    svg = clipped_svg(drawn.svg, bound, scale)
    if len(svg.encode()) > MAX_SVG_BYTES:  # the clip adds a few hundred bytes to a view that fitted
        raise refused(OVER_BUDGET, f"detail {plan.id}: its SVG is over {MAX_SVG_BYTES} bytes")
    box = Box(centre.x - radius, centre.y - radius, centre.x + radius, centre.y + radius)
    return DetailView(
        drawn.plan, scale, drawn.origin, tuple(clipped[0]), tuple(clipped[1]), circles, svg, box,
        parent.plan.id, plan.letter, plan.scale_text, plan.feature, bound, True,
    )  # fmt: skip


def draw_details(
    shape: bd.Shape,
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
) -> Iterator[DetailView]:
    """Every detail view of the record, drawn and cut at its circle, with the model origin at sheet (0, 0), each
    yielded as it is drawn, so the caller bounds the views' SVG before the next is drawn. ``parse`` reads a scale
    ``n:d`` as a factor, within the sheet's bounds on scales, and ``ordinary_views`` are at the sheet's scale."""
    for plan in plan_details(shape, drawing, ordinary_views, features, parse):
        feature = features[plan.feature]
        assert isinstance(feature, AxisFeature)  # a parent view shows a round feature only
        yield draw_detail(shape, plan, ordinary_views[plan.parent], feature)
