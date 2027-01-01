# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Detail views on part sheets (design-v8.7 §10 Part sheets, Detail views; M4.14). A ``detail`` view enlarges the
region round its ``feature`` at its own ``scale``. This module holds what a detail view is and reads, and needs no
kernel; ``detail_draw`` draws one on the part and ``detail_layout`` places it.

The boundary is a circle round the feature's projected faces in the first view that shows them, 20 % larger than they
are. The sheet draws that parent view again at the detail's scale and clips it to the circle, in both places the view
is read: the sampled edges the checks read (each segment is cut at the circle) and the image Typst paints (the view's
SVG holds a clip path of the same circle, and its size and viewBox crop it to the circle's box). The parent view gets
the circle and the detail's letter, and the detail view the label ``B (5:1)``. Letters run A, B, C in view order and
skip I, O and Q, in one sequence with the section views' (``letters``), so no two views of a sheet share one.

Every view needs its own id, of at most 64 characters, as ``drawing/sheet`` names views; a repeated or a longer id is
refused before any view is drawn. What the layer doesn't draw yet is refused with ``drawing.unsupported``: a detail of
a plane feature or of an axis that no parent view shows, a scale that isn't larger than the sheet's, and ``auto``. A
detail whose record states no scale is refused with ``detail.label``, as its label could not read one."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields, replace
from typing import Any

from benchhand_kernel.drawing.findings import RENDER_FAILED, refused
from benchhand_kernel.drawing.geometry import EPSILON_MM, Box, Point, Segment
from benchhand_kernel.drawing.layout import NARROW_MM, along_view
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Circle, Primitive
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, dot

LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"  # A to Z without I, O and Q
MARGIN = 1.2  # the circle is 20 % larger than the feature's projected faces
CLIP_ID = "detail_clip"
TOLERANCE_MM = 1e-6
MAX_ID = 64  # drawing/sheet's SheetSlug
SAGITTA_MM = 0.005  # a circle's chords lie this near it, as views.MAX_SAGITTA_MM samples a curved edge


def kind(view: Any) -> str:
    return str(getattr(view.kind, "value", view.kind))


def text_of(value: Any) -> str:
    root = getattr(value, "root", value)
    return str(getattr(root, "value", root))


def is_detail(view: Any) -> bool:
    return kind(view) == "detail"


def records(drawing: Any) -> list[Any]:
    """The record's detail views, in view order."""
    return [v for v in drawing.views or () if is_detail(v)]


def ordinary_records(drawing: Any) -> list[Any]:
    return [v for v in drawing.views or () if not is_detail(v)]


LETTERED = frozenset({"detail", "section"})
"""The kinds of view that a letter names on the sheet: a detail's circle and a section's cutting plane."""


def letters(drawing: Any) -> dict[str, str]:
    """The letter of each detail and section view, by view id: one sequence for the sheet, A, B, C in view order, so a
    detail and a section never share one. A sheet with only details, or only sections, keeps the letters each kind
    took on its own. ``compose`` bounds the views at 16 before any is drawn, within the 23 letters."""
    lettered = [v for v in drawing.views or () if kind(v) in LETTERED]
    return {v.id: letter for letter, v in zip(LETTERS, lettered, strict=False)}


@dataclass(frozen=True)
class Boundary:
    """A circle in a view's plane, in part millimetres: its centre along the view's right and up, and its radius."""

    u: float
    v: float
    radius: float


def boundary(feature: AxisFeature, parent: View) -> Boundary:
    """The circle round the feature's projected faces, which a view along its axis sees as its own circle, with the
    20 % margin."""
    plan = parent.plan
    return Boundary(dot(feature.point, plan.right), dot(feature.point, plan.up), MARGIN * feature.radius)


def parent_circle(parent: View, bound: Boundary) -> tuple[Point, float]:
    """Where the parent view paints the circle, on the sheet."""
    return (
        Point(parent.origin.x + parent.scale * bound.u, parent.origin.y - parent.scale * bound.v),
        parent.scale * bound.radius,
    )


def _along(segment: Segment, centre: Point, radius: float) -> bool:
    middle = (segment.a + segment.b).scaled(0.5)
    return all(abs((p - centre).length() - radius) <= 0.01 for p in (segment.a, segment.b, middle))


def drawn_rim(view: View, feature: AxisFeature) -> list[Segment]:
    """The visible edges a view draws along the feature's circle."""
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    return [s for s in view.visible if _along(s, centre, radius)]


def shows(view: View, feature: Feature) -> bool:
    """Whether a view draws the feature's circle: a round feature seen along its axis, with a visible edge on its
    circle. Whether that edge is the feature's own rim is ``detail_draw.rim_seen``'s."""
    if not isinstance(feature, AxisFeature) or not along_view(view, feature):
        return False
    return bool(drawn_rim(view, feature))


@dataclass(frozen=True)
class DetailView(View):
    """A detail view: the parent view's edges at the detail's scale, cut at the circle. ``box`` is the circle's.
    ``rim_seen`` is what ``detail_draw.rim_seen`` found on the part for the parent view's direction."""

    parent: str
    letter: str
    scale_text: str
    feature: str
    bound: Boundary
    rim_seen: bool

    @property
    def centre(self) -> Point:
        return parent_circle(self, self.bound)[0]  # where its own view, at its scale, has the circle

    @property
    def sheet_radius(self) -> float:
        return self.scale * self.bound.radius

    @property
    def box(self) -> Box:
        c, r = self.centre, self.sheet_radius
        return Box(c.x - r, c.y - r, c.x + r, c.y + r)

    @property
    def label(self) -> str:
        return f"{self.letter} ({self.scale_text})"

    def holds(self, feature: Feature) -> bool:
        """Whether the feature's circle lies inside the detail's."""
        if not isinstance(feature, AxisFeature):
            return False
        gap = (self.to_sheet(feature.point) - self.centre).length() + feature.radius * self.scale
        return gap <= self.sheet_radius + TOLERANCE_MM

    def moved(self, by: Point) -> DetailView:
        base = View.moved(self, by)
        return replace(self, **{f.name: getattr(base, f.name) for f in fields(View)})


def holds(view: View, feature: Feature) -> bool:
    """Whether a view has the feature in it: every ordinary view does, and a detail view when its circle holds it."""
    return not isinstance(view, DetailView) or view.holds(feature)


def ordinary(views: dict[str, View]) -> dict[str, View]:
    return {k: v for k, v in views.items() if not isinstance(v, DetailView)}


def clip_segment(segment: Segment, centre: Point, radius: float) -> Segment | None:
    """The part of the segment inside the circle, or None when none of it is."""
    d, f = segment.b - segment.a, segment.a - centre
    a, b, c = d.x * d.x + d.y * d.y, 2 * (f.x * d.x + f.y * d.y), f.x * f.x + f.y * f.y - radius * radius
    if a == 0:
        return segment if c <= 0 else None
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    root = math.sqrt(disc)
    low, high = max(0.0, (-b - root) / (2 * a)), min(1.0, (-b + root) / (2 * a))
    if high - low <= 1e-12:
        return None
    if low <= 0.0 and high >= 1.0:
        return segment
    return Segment(segment.a + d.scaled(low), segment.a + d.scaled(high))


def _number(value: float) -> str:
    return format(value + 0.0, ".9g")  # + 0.0 turns -0.0 into 0.0, so the bytes are stable


def written(value: float) -> float:
    """The number as the clipped SVG holds it, at nine significant digits: what a check that reads the SVG must
    compare with, however far the part is from its origin."""
    return float(_number(value))


SVG_OPEN = re.compile(r"<svg\b[^>]*>")


def crop(bound: Boundary, scale: float) -> tuple[str, str, str]:
    """The SVG's width and height and its viewBox for the circle's box: the SVG's own units are part millimetres
    with y down, so the circle's centre is (u, -v)."""
    u, v, r = bound.u, -bound.v, bound.radius
    size = f"{_number(2 * r * scale)}mm"
    return size, size, f"{_number(u - r)} {_number(v - r)} {_number(2 * r)} {_number(2 * r)}"


def clipped_svg(svg: str, bound: Boundary, scale: float) -> str:
    """The view's SVG with its image box cut to the circle's box and its drawing clipped to the circle."""
    opening = SVG_OPEN.search(svg)
    if opening is None:
        raise refused(RENDER_FAILED, "the view's SVG has no svg element")
    width, height, view_box = crop(bound, scale)
    u, v, r = bound.u, -bound.v, bound.radius
    head = (
        f'<svg width="{width}" height="{height}" viewBox="{view_box}" version="1.1" '
        'xmlns="http://www.w3.org/2000/svg">'
        f'<defs><clipPath id="{CLIP_ID}"><circle cx="{_number(u)}" cy="{_number(v)}" r="{_number(r)}"/></clipPath></defs>'
        f'<g clip-path="url(#{CLIP_ID})">'
    )
    body = svg[opening.end() :]
    return svg[: opening.start()] + head + body.replace("</svg>", "</g></svg>")


# --- the circles on the parent views, as the overlap lint reads them ------------------------------------------------


def callouts(details: Iterable[DetailView], views: dict[str, View]) -> list[Circle]:
    """The circle each detail paints on its parent view in ``views``."""
    out = []
    for view in details:
        centre, radius = parent_circle(views[view.parent], view.bound)
        out.append(Circle(centre, radius, NARROW_MM, "detail", view.plan.id))
    return out


def _circles(painted: Iterable[Primitive]) -> list[Circle]:
    return [p for p in painted if isinstance(p, Circle) and p.role == "detail"]


def _arc(circle: Circle) -> list[Segment]:
    """The circle as chords within ``SAGITTA_MM`` of it, as a view's curved edges are sampled."""
    radius = max(circle.radius, 1e-6)
    step = 2 * math.acos(max(-1.0, 1 - SAGITTA_MM / radius))
    n = max(8, math.ceil(2 * math.pi / step))
    points = [
        circle.centre + Point(radius * math.cos(2 * math.pi * i / n), radius * math.sin(2 * math.pi * i / n))
        for i in range(n + 1)
    ]
    return [Segment(a, b) for a, b in zip(points, points[1:], strict=False)]


def circle_strokes(painted: Iterable[Primitive]) -> list[tuple[Segment, float]]:
    """Each detail circle's stroke, as the lint reads a view's edges: its chords with the circle's line width."""
    return [(s, c.width) for c in _circles(painted) for s in _arc(c)]


def _cross(first: Circle, second: Circle) -> bool:
    """Whether two circles' strokes meet: their centres are nearer than their radii's sum and farther than their
    difference, each widened by half of both strokes, less the touching allowance."""
    reach = (first.width + second.width) / 2 - EPSILON_MM
    apart = (first.centre - second.centre).length()
    return abs(first.radius - second.radius) - reach < apart < first.radius + second.radius + reach


def crossings(painted: Sequence[Primitive]) -> list[tuple[str, str]]:
    """Each pair of detail circles whose strokes cross, later detail first."""
    circles = _circles(painted)
    return [
        (second.owner, first.owner)
        for index, first in enumerate(circles)
        for second in circles[index + 1 :]
        if _cross(first, second)
    ]


# --- what the record asks for that the sheet doesn't draw ----------------------------------------------------------


def shared_ids(drawing: Any) -> list[str]:
    """A view id that two views share, which would draw one view over the other: a table that contradicts itself."""
    ids = [v.id for v in drawing.views or ()]
    return [
        f"views: id {name} names {ids.count(name)} views; each view needs its own id"
        for name in dict.fromkeys(ids)
        if ids.count(name) > 1
    ]


def id_messages(drawing: Any) -> list[str]:
    """A view id or a detail's feature longer than ``drawing/sheet``'s ids."""
    messages: list[str] = []
    for view in drawing.views or ():
        if len(view.id) > MAX_ID:
            messages.append(f"view {view.id}: its id is longer than the sheet's {MAX_ID} characters")
        if is_detail(view) and view.feature is not None and len(view.feature) > MAX_ID:
            messages.append(
                f"view {view.id}: feature {view.feature}: its id is longer than the sheet's {MAX_ID} characters"
            )
    return messages


def view_messages(view: Any, multi_sheet: bool = False) -> list[str]:
    """What a detail view's record states that the sheet doesn't honour: it is placed by its feature, not along a
    reference, and on one sheet unless the host negotiated ``multi-sheet`` (``multi_sheet``), where its ``sheet`` must
    be its parent view's (``detail_draw.plan_details``)."""
    stated = (
        "normal_to",
        "along_axis",
        "parallel_to",
        "perpendicular_to",
        "opposite",
        "through",
        "normal_axis",
        "toward",
    )
    messages = [
        f"view {view.id}: {field}: a detail view is placed by its feature, not along a reference"
        for field in stated
        if getattr(view, field) is not None
    ]
    if view.sheet not in (None, 1) and not multi_sheet:
        messages.append(
            f"view {view.id}: sheet {view.sheet}: the sheet draws one sheet for a host that doesn't negotiate "
            "multi-sheet"
        )
    return messages


def dimension_messages(drawing: Any) -> list[str]:
    """What a dimension of presentation detail asks for that the sheet doesn't draw: a diameter of one feature that
    one detail view enlarges."""
    details: dict[str, list[str]] = {}
    for view in records(drawing):
        details.setdefault(view.feature, []).append(view.id)
    messages = []
    for dimension in drawing.dimensions or ():
        if dimension.presentation is None or text_of(dimension.presentation) != "detail":
            continue
        operation = text_of(dimension.operation)
        if operation != "diameter" or len(dimension.features) != 1:
            messages.append(
                f"dimension {dimension.id}: presentation detail: the sheet draws a diameter of one feature there"
            )
        elif len(details.get(dimension.features[0], [])) != 1:
            messages.append(
                f"dimension {dimension.id}: presentation detail: {dimension.features[0]} needs exactly one detail view"
            )
    return messages
