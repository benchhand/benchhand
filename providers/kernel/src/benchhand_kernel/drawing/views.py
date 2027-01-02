# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Orthographic views from build123d 0.14 ``drawing_view``: exact hidden-line removal, edges as lines, circles and
ellipses (design-v8.7 §10 Part sheets; ported from ``research/drawing-layer/drawing_layer/views.py``). A view's edges
are serialised by ``ExportSVG`` for the sheet and sampled into segments for the checks, at most 200,000 points a view,
counted before any is sampled, with an edge of n segments taking its n + 1 points; and the view's SVG holds at most
4 MiB, as ``drawing/sheet`` bounds it, checked as soon as it is written and before any edge is sampled. Past either
the sheet is ``drawing.over_budget``. The plan of the views, which needs no
kernel, is ``plan.plan_views``."""

from __future__ import annotations

import io
import math
import re

import build123d as bd

from benchhand_kernel.drawing.findings import OVER_BUDGET, RENDER_FAILED, refused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.memo import ShapeMemo
from benchhand_kernel.drawing.plan import HIDDEN_MM, VISIBLE_MM, View, ViewPlan

VIEWPOINT_DISTANCE = 1000.0
MAX_SAGITTA_MM = 0.005  # sampling error of a curved edge on the sheet
MAX_SAMPLES = 200_000  # sampled points of one view's edges
MAX_SVG_BYTES = 4 * 1024 * 1024  # drawing/sheet's bound on one view's SVG
HIDDEN_LINES = ShapeMemo("hidden-lines", limit=8)
"""Each view's hidden-line removal by the part and the view's direction and up, which a layout at another scale
asks again (bead bhn-dqwa3): the parts of the sheets being drawn and a section's kept side or two."""


def samples(edge: bd.Edge, scale: float) -> int:
    if edge.geom_type == bd.GeomType.LINE:
        return 1
    radius = max((edge.radius if edge.geom_type == bd.GeomType.CIRCLE else edge.length) * scale, 1e-6)
    step = 2 * math.acos(max(-1.0, 1 - MAX_SAGITTA_MM / radius))
    return max(4, math.ceil(edge.length * scale / radius / step))


def _segments(edges: list[bd.Edge], counts: list[int], scale: float, origin: Point) -> tuple[Segment, ...]:
    out: list[Segment] = []
    for edge, n in zip(edges, counts, strict=True):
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


def draw_view(part: bd.Part, plan: ViewPlan, scale: float, hidden_edges: bool = True) -> View:
    """The view with the model origin at sheet (0, 0); `moved` places it. A section view leaves its hidden edges
    out (``hidden_edges=False``)."""
    viewpoint = tuple(c * VIEWPOINT_DISTANCE for c in plan.direction)
    visible, hidden = HIDDEN_LINES.get(
        part,
        (viewpoint, tuple(plan.up)),
        lambda: part.drawing_view(viewpoint, up=plan.up, look_at=(0, 0, 0)),
    )
    seen, unseen = list(visible), list(hidden) if hidden_edges else []
    seen_counts, unseen_counts = [samples(e, scale) for e in seen], [samples(e, scale) for e in unseen]
    points = sum(n + 1 for n in (*seen_counts, *unseen_counts))  # n segments of an edge take n + 1 points
    if points > MAX_SAMPLES:
        raise refused(
            OVER_BUDGET, f"view {plan.id}: its edges need {points} sampled points, over {MAX_SAMPLES}"
        )
    origin = Point(0.0, 0.0)
    straight = [edge for edge in seen if edge.geom_type == bd.GeomType.LINE]
    svg = _svg(seen, unseen, scale)
    if len(svg.encode()) > MAX_SVG_BYTES:
        raise refused(OVER_BUDGET, f"view {plan.id}: its SVG is over {MAX_SVG_BYTES} bytes")
    match = VIEWBOX.search(svg)
    if match is None:
        raise refused(RENDER_FAILED, f"view {plan.id}: ExportSVG wrote no viewBox")
    x, y, w, h = (float(v) for v in match.groups())
    svg_box = Box(scale * x, scale * y, scale * (x + w), scale * (y + h))
    return View(
        plan,
        scale,
        origin,
        _segments(seen, seen_counts, scale, origin),
        _segments(unseen, unseen_counts, scale, origin),
        _circles(seen, scale, origin),
        svg,
        svg_box,
        lines=_segments(straight, [1] * len(straight), scale, origin),
    )
