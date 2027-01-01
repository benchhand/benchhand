# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The plan of a sheet's views and a placed view, both kernel-free (design-v8.7 §10 Part sheets; ported from
``research/drawing-layer/drawing_layer/views.py``).

Each record view is orthographic. It looks along the outward normal of the plane it is ``normal_to``, along the axis
it names in ``along_axis`` from the side of the feature it is ``toward``, or from the side ``opposite`` an earlier
view. The first view is the principal view. In the model's frame its up is the model's +z, and a principal view
along z is refused. In a stated ``coordinate_frame`` its up is the frame's z, or the frame's y when it looks along z,
and a principal view along no axis of the frame is refused. Every other view must be a principal projection of it,
placed where the projection method puts it: first angle draws the view from above below the principal and the view
from the right on its left, and the view from the rear on the right of them all, in either method. Each view is on
the sheet its ``sheet`` names, sheet 1 when it names none; a principal view on another sheet is
``drawing.table_invalid``, and a view off sheet 1 is placed by ``pages``, not by the projection method. A detail view,
a view along another reference, an ``along_axis`` with no ``toward``, and an ``opposite`` that names no earlier
view are refused with ``drawing.unsupported``. A section view isn't
planned here: ``compose`` takes it out before this plan, and ``section`` draws it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from benchhand_kernel.drawing.findings import TABLE_INVALID, UNSUPPORTED, refused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.resolved import (
    MODEL_FRAME,
    AxisFeature,
    Feature,
    Frame,
    PlaneFeature,
    Vector,
    centre,
    cross,
    dot,
    neg,
)

VISIBLE_MM, HIDDEN_MM = 0.5, 0.25  # ISO 128-20 line widths of the 0.5 group: wide and narrow
UP: Vector = (0.0, 0.0, 1.0)


def _same(a: Vector, b: Vector) -> bool:
    return dot(a, b) > 1 - 1e-9


@dataclass(frozen=True)
class ViewPlan:
    """Where a view looks from, the sheet's up and right in model space, and where it goes beside the principal."""

    id: str
    direction: Vector  # from the part toward the viewer
    up: Vector
    right: Vector
    beside: str  # principal, above, below, left or right of the principal view, or rear: right of them all
    sheet: int = 1  # the sheet the view is drawn on (``pages``); the principal view is on sheet 1


def _kind(view: Any) -> str:
    return str(getattr(view.kind, "value", view.kind))


@dataclass(frozen=True)
class Seen:
    """What a view's direction is read from beside the features: the datums' features by label, the centre of each
    feature a view is ``toward``, and the drawing's frame."""

    datums: Mapping[str, str] = field(default_factory=dict)
    centres: Mapping[str, Vector] = field(default_factory=dict)
    frame: Frame = MODEL_FRAME

    def feature(self, name: str) -> str:
        return self.datums.get(name, name)


def _along(view: Any, features: Mapping[str, Feature], seen: Seen) -> Vector:
    """The direction of a view ``along_axis``: the axis, sensed toward the feature the view is ``toward``."""
    axis = features.get(seen.feature(view.along_axis))
    if not isinstance(axis, AxisFeature):
        raise refused(UNSUPPORTED, f"view {view.id}: along_axis {view.along_axis} is not an axis feature")
    if view.toward is None:
        raise refused(UNSUPPORTED, f"view {view.id}: along_axis needs toward, the side the view is seen from")
    target = seen.centres[seen.feature(view.toward)]
    offset = dot(axis.direction, tuple(t - c for t, c in zip(target, centre(axis), strict=True)))
    if abs(offset) < 1e-6:
        raise refused(
            UNSUPPORTED, f"view {view.id}: toward {view.toward} lies square to its axis, so it gives no side"
        )
    return axis.direction if offset > 0 else neg(axis.direction)


def _direction(
    view: Any, features: Mapping[str, Feature], seen: Seen, planned: Mapping[str, ViewPlan]
) -> Vector:
    """From the part toward the viewer, as the view's one selector states it."""
    if view.opposite is not None:
        earlier = planned.get(view.opposite)
        if earlier is None:
            raise refused(UNSUPPORTED, f"view {view.id}: opposite {view.opposite} names no earlier view")
        return neg(earlier.direction)
    if view.along_axis is not None:
        return _along(view, features, seen)
    feature = features.get(view.normal_to) if isinstance(view.normal_to, str) else None
    if not isinstance(feature, PlaneFeature):
        raise refused(UNSUPPORTED, f"view {view.id}: normal_to {view.normal_to} is not a plane feature")
    return feature.normal


def _principal(view_id: str, direction: Vector, frame: Frame) -> ViewPlan:
    if not frame.stated:
        if abs(dot(direction, UP)) > 1e-9:
            raise refused(UNSUPPORTED, f"view {view_id}: a principal view along z has no +z up")
        return ViewPlan(view_id, direction, UP, cross(neg(direction), UP), "principal")
    if _same(direction, frame.z) or _same(direction, neg(frame.z)):
        up = frame.y
    elif any(_same(direction, axis) or _same(direction, neg(axis)) for axis in (frame.x, frame.y)):
        up = frame.z
    else:
        raise refused(
            UNSUPPORTED, f"view {view_id}: the principal view looks along no axis of the coordinate_frame"
        )
    return ViewPlan(view_id, direction, up, cross(neg(direction), up), "principal")


def plan_views(
    views: Sequence[Any], features: Mapping[str, Feature], projection: str, seen: Seen | None = None
) -> list[ViewPlan]:
    """The record's views, the principal one first, in ``seen.frame``, the model's when none is given."""
    seen = seen if seen is not None else Seen()
    plans: list[ViewPlan] = []
    for view in views:
        if _kind(view) != "orthographic":
            raise refused(UNSUPPORTED, f"view {view.id}: the sheet draws orthographic views only here")
        direction = _direction(view, features, seen, {plan.id: plan for plan in plans})
        number = view.sheet or 1
        if not plans:
            if number != 1:
                raise refused(
                    TABLE_INVALID, f"view {view.id}: the principal view is on sheet {number}, not sheet 1"
                )
            plans.append(_principal(view.id, direction, seen.frame))
            continue
        plans.append(replace(_projected(view.id, direction, plans[0], projection), sheet=number))
    if not plans:
        raise refused(UNSUPPORTED, "the drawing names no view")
    return plans


def _projected(view_id: str, direction: Vector, principal: ViewPlan, projection: str) -> ViewPlan:
    flip = {"above": "below", "below": "above", "left": "right", "right": "left", "rear": "rear"}
    placements = [
        (principal.up, neg(principal.direction), "below"),  # seen from above
        (neg(principal.up), principal.direction, "above"),  # seen from below
        (principal.right, principal.up, "left"),  # seen from the right
        (neg(principal.right), principal.up, "right"),  # seen from the left
        (neg(principal.direction), principal.up, "rear"),  # seen from the rear
    ]
    for seen_from, up, first_angle in placements:
        if _same(direction, seen_from):
            beside = first_angle if projection == "first_angle" else flip[first_angle]
            return ViewPlan(view_id, direction, up, cross(neg(direction), up), beside)
    raise refused(UNSUPPORTED, f"view {view_id}: not a principal projection of the first view")


@dataclass(frozen=True)
class View:
    """A placed view: the sheet position of the model origin, its scale, its edges as sheet segments, and its SVG."""

    plan: ViewPlan
    scale: float
    origin: Point
    visible: tuple[Segment, ...]
    hidden: tuple[Segment, ...]
    circles: tuple[tuple[Point, float], ...]  # the visible full circles: centre and sheet radius
    svg: str
    svg_box: Box  # the sheet box the SVG image covers
    rims: frozenset[tuple[str, float]] = field(default=frozenset(), kw_only=True)
    """Each ordinary leader target's id with a leader angle at whose tip this view sees the target's own rim
    (``detail_draw.with_rims``), as a ray on the part finds it: a visible edge on a feature's circle may be another
    feature's rim over the feature's hidden one, on part of the circle or all of it. A view that is given none
    sees no feature's rim."""
    traces: tuple[tuple[str, tuple[Segment, ...]], ...] | None = field(default=None, kw_only=True)
    """For a section, which draws only the part's kept side: each named plane's own drawn edge, its faces' trace on
    the cutting plane as sheet segments, and only for a plane the cut meets. None for a view of the whole part, where
    a plane seen edge-on is drawn along its projected corners."""
    edges: tuple[tuple[str, tuple[Point, ...]], ...] | None = field(default=None, kw_only=True)
    """For a view of the whole part: each named plane's own drawn corners where the view sees it edge-on, the
    projected corners at which a ray on the part toward the viewer, from the plane's own corner nearest the viewer
    there, meets no material (``detail_draw.with_plane_edges``). A stroke the view draws over a hidden corner is
    another face's, as a foreground step's edge over a floor's projection is, so it never stands for the plane's.
    None when unprobed, where a plane seen edge-on is drawn along its projected corners."""
    lines: tuple[Segment, ...] = field(default=(), kw_only=True)
    """The view's visible straight edges of the part, each as the one exact sheet segment between its ends, never a
    sampled chord of a curved edge: only such an edge may serve as part of an extension line
    (``layout.outline_reach``). Empty when not drawn by ``views.draw_view``."""
    walls: tuple[tuple[str, tuple[Segment, ...]], ...] = field(default=(), kw_only=True)
    """For a section whose cutting plane holds an axis feature's axis: the feature's own wall in the cut, the edges
    in the cutting plane of the kept faces that descend, by the split's own history, from the feature's own cylinder
    faces, as sheet segments. A coaxial bore's faces, or a face imprinted on the wall, never descend from the
    feature's, so their walls never stand for the feature's. Empty in a view of the whole part."""

    def trace(self, feature: str) -> tuple[Segment, ...] | None:
        """The plane's own drawn edge in a section, empty when the cut doesn't meet it; None in a view of the whole
        part."""
        if self.traces is None:
            return None
        return next((segments for name, segments in self.traces if name == feature), ())

    def edge(self, feature: str) -> tuple[Point, ...] | None:
        """The plane's own drawn corners in a view of the whole part (``edges``), empty when the view draws none of
        them; None when unprobed."""
        if self.edges is None:
            return None
        return next((points for name, points in self.edges if name == feature), ())

    def wall(self, feature: str) -> tuple[Segment, ...]:
        """The axis feature's own wall in a section (``walls``), empty when the section proves none."""
        return next((segments for name, segments in self.walls if name == feature), ())

    def to_sheet(self, p: Vector) -> Point:
        return Point(
            self.origin.x + self.scale * dot(p, self.plan.right),
            self.origin.y - self.scale * dot(p, self.plan.up),
        )

    @property
    def box(self) -> Box:
        return Box.around([s.a for s in self.visible] + [s.b for s in self.visible])

    def moved(self, by: Point) -> View:
        def shift(s: Segment) -> Segment:
            return Segment(s.a + by, s.b + by)

        box = self.svg_box
        return View(
            self.plan,
            self.scale,
            self.origin + by,
            tuple(shift(s) for s in self.visible),
            tuple(shift(s) for s in self.hidden),
            tuple((c + by, r) for c, r in self.circles),
            self.svg,
            Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y),
            rims=self.rims,
            traces=None
            if self.traces is None
            else tuple((name, tuple(shift(s) for s in segments)) for name, segments in self.traces),
            lines=tuple(shift(s) for s in self.lines),
            walls=tuple((name, tuple(shift(s) for s in segments)) for name, segments in self.walls),
            edges=None
            if self.edges is None
            else tuple((name, tuple(p + by for p in points)) for name, points in self.edges),
        )
