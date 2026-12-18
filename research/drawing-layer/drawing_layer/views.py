# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Orthographic views from build123d 0.14 `drawing_view`: exact hidden-line removal, edges as lines, circles and
ellipses. A view's edges are serialised by `ExportSVG` for the sheet and sampled into segments for the checks."""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass

import build123d as bd

from drawing_layer.bracket import Feature, PlaneFeature, Vector
from drawing_layer.geometry import Box, Point, Segment

VIEWPOINT_DISTANCE = 1000.0
VISIBLE_MM, HIDDEN_MM = 0.5, 0.25  # ISO 128-20 line widths of the 0.5 group: wide and narrow
MAX_SAGITTA_MM = 0.005  # sampling error of a curved edge on the sheet


class ViewRefused(Exception):
    pass


def _cross(a: Vector, b: Vector) -> Vector:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _neg(a: Vector) -> Vector:
    return (-a[0], -a[1], -a[2])


def _same(a: Vector, b: Vector) -> bool:
    return _dot(a, b) > 1 - 1e-9


@dataclass(frozen=True)
class ViewPlan:
    """Where a view looks from, the sheet's up and right in model space, and where it goes beside the principal."""

    id: str
    direction: Vector  # from the part toward the viewer
    up: Vector
    right: Vector
    beside: str  # principal, above, below, left or right of the principal view


def plan_views(views: list[dict], features: dict[str, Feature], projection: str) -> list[ViewPlan]:
    """The record's orthographic views, each normal_to a plane feature. The first is the principal view, with the
    model's +z up (the spike's assumption; the record's coordinate_frame states it in production). The others go
    where the projection method puts them: first angle draws the view from above below the principal."""
    plans: list[ViewPlan] = []
    for view in views:
        if view.get("kind") != "orthographic" or "normal_to" not in view:
            raise ViewRefused(
                f"view {view.get('id')}: the spike draws orthographic views normal_to a plane only"
            )
        feature = features.get(view["normal_to"])
        if not isinstance(feature, PlaneFeature):
            raise ViewRefused(f"view {view['id']}: normal_to {view['normal_to']} is not a plane feature")
        direction = feature.normal
        if not plans:
            up: Vector = (0.0, 0.0, 1.0)
            plans.append(ViewPlan(view["id"], direction, up, _cross(_neg(direction), up), "principal"))
            continue
        plans.append(_projected(view["id"], direction, plans[0], projection))
    return plans


def _projected(view_id: str, direction: Vector, principal: ViewPlan, projection: str) -> ViewPlan:
    flip = {"above": "below", "below": "above", "left": "right", "right": "left"}
    placements = [
        (principal.up, _neg(principal.direction), "below"),  # seen from above
        (_neg(principal.up), principal.direction, "above"),  # seen from below
        (principal.right, principal.up, "left"),  # seen from the right
        (_neg(principal.right), principal.up, "right"),  # seen from the left
    ]
    for seen_from, up, first_angle in placements:
        if _same(direction, seen_from):
            beside = first_angle if projection == "first_angle" else flip[first_angle]
            return ViewPlan(view_id, direction, up, _cross(_neg(direction), up), beside)
    raise ViewRefused(f"view {view_id}: not a principal projection of the first view")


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

    def to_sheet(self, p: Vector) -> Point:
        return Point(
            self.origin.x + self.scale * _dot(p, self.plan.right),
            self.origin.y - self.scale * _dot(p, self.plan.up),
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
        )


def _samples(edge: bd.Edge, scale: float) -> int:
    if edge.geom_type == bd.GeomType.LINE:
        return 1
    radius = (edge.radius if edge.geom_type == bd.GeomType.CIRCLE else edge.length) * scale
    step = 2 * math.acos(max(-1.0, 1 - MAX_SAGITTA_MM / radius))
    return max(4, math.ceil(edge.length * scale / radius / step))


def _segments(edges: list[bd.Edge], scale: float, origin: Point) -> tuple[Segment, ...]:
    out: list[Segment] = []
    for edge in edges:
        n = _samples(edge, scale)
        points = [edge.position_at(i / n) for i in range(n + 1)]
        sheet = [Point(origin.x + scale * p.X, origin.y - scale * p.Y) for p in points]
        out.extend(Segment(a, b) for a, b in zip(sheet, sheet[1:], strict=False))
    return tuple(out)


def _circles(edges: list[bd.Edge], scale: float, origin: Point) -> tuple[tuple[Point, float], ...]:
    found = []
    for edge in edges:
        if edge.geom_type == bd.GeomType.CIRCLE and edge.is_closed:
            c = edge.arc_center
            found.append(
                (Point(origin.x + scale * c.X, origin.y - scale * c.Y), (edge.radius or 0.0) * scale)
            )
    return tuple(found)


def _svg(visible: list[bd.Edge], hidden: list[bd.Edge], scale: float) -> str:
    exporter = bd.ExportSVG(unit=bd.Unit.MM, scale=scale, margin=0, precision=4)
    exporter.add_layer("visible", line_weight=VISIBLE_MM)
    exporter.add_layer("hidden", line_weight=HIDDEN_MM, line_type=bd.LineType.ISO_DASH)
    exporter.add_shape(visible, layer="visible")
    if hidden:
        exporter.add_shape(hidden, layer="hidden")
    return _write(exporter)


def _write(exporter: bd.ExportSVG) -> str:
    buffer = io.BytesIO()
    exporter.write(buffer)
    return buffer.getvalue().decode()


VIEWBOX = re.compile(r'viewBox="([-0-9.e]+) ([-0-9.e]+) ([-0-9.e]+) ([-0-9.e]+)"')


def draw_view(part: bd.Part, plan: ViewPlan, scale: float) -> View:
    """The view with the model origin at sheet (0, 0); `moved` places it."""
    viewpoint = tuple(c * VIEWPOINT_DISTANCE for c in plan.direction)
    visible, hidden = part.drawing_view(viewpoint, up=plan.up, look_at=(0, 0, 0))
    origin = Point(0.0, 0.0)
    svg = _svg(list(visible), list(hidden), scale)
    match = VIEWBOX.search(svg)
    if match is None:
        raise ViewRefused(f"view {plan.id}: ExportSVG wrote no viewBox")
    x, y, w, h = (float(v) for v in match.groups())
    svg_box = Box(scale * x, scale * y, scale * (x + w), scale * (y + h))
    return View(
        plan,
        scale,
        origin,
        _segments(list(visible), scale, origin),
        _segments(list(hidden), scale, origin),
        _circles(list(visible), scale, origin),
        svg,
        svg_box,
    )
