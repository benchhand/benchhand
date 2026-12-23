# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Detail views on part sheets (design-v8.7 §10 Part sheets, Detail views; M4.14). A ``detail`` view enlarges the
region round its ``feature`` at its own ``scale``.

The boundary is a circle round the feature's projected faces in the first view that shows them, 20 % larger than they
are. The sheet draws that parent view again at the detail's scale and clips it to the circle, in both places the view
is read: the sampled edges the checks read (each segment is cut at the circle) and the image Typst paints (the view's
SVG holds a clip path of the same circle, and its image box is the circle's box). The parent view gets the circle and
the detail's letter, and the detail view the label ``B (5:1)``. Letters run A, B, C in view order and skip I, O and Q.

A detail view stands to the right of the other views. A dimension with ``presentation = "detail"`` is drawn in the
detail view of its feature, across the circle's two ends, as a linear dimension in sheet millimetres: its value is
measured on the part, so it reads 6 at any scale, and its extension lines keep their 1 mm gap and 2 mm overshoot on
the sheet, not in the part.

What the layer doesn't draw yet is refused with ``drawing.unsupported``: a detail of a plane feature or of an axis
that no parent view draws as a circle, a scale that isn't larger than the sheet's, and ``auto``. A detail whose
record states no scale is refused with ``detail.label``, as its label could not read one."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, fields, replace
from functools import reduce
from typing import Any

import build123d as bd

from benchhand_kernel.drawing import lint
from benchhand_kernel.drawing.annotations import Annotations, Dimension
from benchhand_kernel.drawing.findings import DETAIL_LABEL, LAYOUT_UNPLACED, OVER_BUDGET, UNSUPPORTED, refused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.layout import (
    NARROW_MM,
    Layout,
    LinearPlace,
    _Board,
    _geometry,
    along_view,
    centre_lines,
    linear_dimension,
)
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Circle, Primitive, Tag, text_at, text_size
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, dot
from benchhand_kernel.drawing.views import MAX_SVG_BYTES, draw_view

LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"  # A to Z without I, O and Q
MARGIN = 1.2  # the circle is 20 % larger than the feature's projected faces
LETTER_MM = 5.0
NEAR_MM = 15.0  # the letter stands this near its circle
GAP_MM = 32.0  # between a detail view and what is to its left
STACK_MM = 48.0  # between detail views, which leave room for a label above and a dimension below
CLIP_ID = "detail_clip"
ANGLES = (45.0, 135.0, 315.0, 225.0, 90.0, 0.0, 180.0, 270.0)
LETTER_GAPS = (1.5, 4.0, 8.0)
LABEL_GAPS = (3.0, 6.0, 10.0)
TOLERANCE_MM = 1e-6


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


def shows(view: View, feature: Feature) -> bool:
    """Whether a view draws the feature's faces: a round feature seen along its axis, with a visible edge on its
    circle."""
    if not isinstance(feature, AxisFeature) or not along_view(view, feature):
        return False
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    return any(_along(s, centre, radius) for s in view.visible)


@dataclass(frozen=True)
class DetailView(View):
    """A detail view: the parent view's edges at the detail's scale, cut at the circle. ``box`` is the circle's."""

    parent: str
    letter: str
    scale_text: str
    feature: str
    bound: Boundary

    @property
    def centre(self) -> Point:
        return Point(self.origin.x + self.scale * self.bound.u, self.origin.y - self.scale * self.bound.v)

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


@dataclass(frozen=True)
class DetailPlan:
    id: str
    letter: str
    feature: str
    scale_text: str
    factor: float


def plan_details(
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
    sheet_factor: float,
) -> list[tuple[DetailPlan, View]]:
    """Each detail view's plan with its parent view, which is the first view that shows its feature."""
    plans = []
    for index, record in enumerate(records(drawing)):
        text = None if record.scale is None else text_of(record.scale)
        if text is None:
            raise refused(
                DETAIL_LABEL, f"detail {record.id}: it states no scale, so its label can't read one"
            )
        if text == "auto":
            raise refused(UNSUPPORTED, f"detail {record.id}: scale auto: the sheet draws a stated scale")
        factor = parse(text)
        if factor <= sheet_factor * (1 + 1e-12):
            raise refused(UNSUPPORTED, f"detail {record.id}: scale {text} doesn't enlarge the sheet's scale")
        feature = features[record.feature]
        parent = next((v for v in ordinary_views.values() if shows(v, feature)), None)
        if parent is None:
            raise refused(
                UNSUPPORTED,
                f"detail {record.id}: no view draws {record.feature} as a round feature seen along its axis",
            )
        plans.append((DetailPlan(record.id, LETTERS[index], record.feature, text, factor), parent))
    return plans


def _clip(segment: Segment, centre: Point, radius: float) -> Segment | None:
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


SVG_OPEN = re.compile(r"<svg\b[^>]*>")


def clipped_svg(svg: str, bound: Boundary, scale: float) -> str:
    """The view's SVG with its image box cut to the circle's box and its drawing clipped to the circle. The SVG's own
    units are part millimetres with y down, so the circle's centre is (u, -v)."""
    opening = SVG_OPEN.search(svg)
    if opening is None:
        raise refused(UNSUPPORTED, "the view's SVG has no svg element")
    u, v, r = bound.u, -bound.v, bound.radius
    head = (
        f'<svg width="{_number(2 * r * scale)}mm" height="{_number(2 * r * scale)}mm" '
        f'viewBox="{_number(u - r)} {_number(v - r)} {_number(2 * r)} {_number(2 * r)}" version="1.1" '
        'xmlns="http://www.w3.org/2000/svg">'
        f'<defs><clipPath id="{CLIP_ID}"><circle cx="{_number(u)}" cy="{_number(v)}" r="{_number(r)}"/></clipPath></defs>'
        f'<g clip-path="url(#{CLIP_ID})">'
    )
    body = svg[opening.end() :]
    return svg[: opening.start()] + head + body.replace("</svg>", "</g></svg>")


def draw_detail(shape: bd.Shape, plan: DetailPlan, parent: View, feature: AxisFeature) -> DetailView:
    """The parent view drawn again at the detail's scale and cut at the circle; the model origin is at sheet (0, 0)."""
    bound = boundary(feature, parent)
    drawn = draw_view(shape, replace(parent.plan, id=plan.id, beside="detail"), plan.factor)
    scale = plan.factor
    centre, radius = Point(scale * bound.u, -scale * bound.v), scale * bound.radius
    clipped = [
        [c for s in edges if (c := _clip(s, centre, radius)) is not None]
        for edges in (drawn.visible, drawn.hidden)
    ]
    circles = tuple((c, r) for c, r in drawn.circles if (c - centre).length() + r <= radius + TOLERANCE_MM)
    svg = clipped_svg(drawn.svg, bound, scale)
    if len(svg.encode()) > MAX_SVG_BYTES:  # the clip adds a few hundred bytes to a view that fitted
        raise refused(OVER_BUDGET, f"detail {plan.id}: its SVG is over {MAX_SVG_BYTES} bytes")
    box = Box(centre.x - radius, centre.y - radius, centre.x + radius, centre.y + radius)
    return DetailView(
        drawn.plan, scale, drawn.origin, tuple(clipped[0]), tuple(clipped[1]), circles, svg, box,
        parent.plan.id, plan.letter, plan.scale_text, plan.feature, bound,
    )  # fmt: skip


@dataclass(frozen=True)
class Item:
    """One thing to place: its name in a refusal, its candidate placements, and how a placement draws it."""

    key: str
    places: Callable[[], Iterator[Any]]
    draw: Callable[[Any], Layout]


def _letter_item(detail: DetailView, parent: View) -> Item:
    centre, radius = parent_circle(parent, detail.bound)
    tag = Tag("detail", detail.plan.id)

    def places() -> Iterator[tuple[float, float]]:
        return ((angle, gap) for gap in LETTER_GAPS for angle in ANGLES)

    def draw(place: tuple[float, float]) -> Layout:
        angle, gap = place
        toward = Point(math.cos(math.radians(angle)), -math.sin(math.radians(angle)))
        middle = centre + toward.scaled(radius + gap + 0.8 * LETTER_MM)
        w, h = text_size(detail.letter, LETTER_MM)
        text = text_at(detail.letter, LETTER_MM, Point(middle.x - w / 2, middle.y - h / 2), tag)
        return Layout([Circle(centre, radius, NARROW_MM, "detail", detail.plan.id), text])

    return Item(f"detail {detail.plan.id}: its letter", places, draw)


def _label_item(detail: DetailView) -> Item:
    def places() -> Iterator[tuple[str, float]]:
        return ((side, gap) for side in ("above", "below") for gap in LABEL_GAPS)

    def draw(place: tuple[str, float]) -> Layout:
        side, gap = place
        box = detail.box
        w, h = text_size(detail.label, LETTER_MM)
        y = box.y0 - gap - h if side == "above" else box.y1 + gap
        text = text_at(
            detail.label, LETTER_MM, Point((box.x0 + box.x1) / 2 - w / 2, y), Tag("label", detail.plan.id)
        )
        return Layout([text])

    return Item(f"detail {detail.plan.id}: its label", places, draw)


def _across(
    dimension: Dimension, view: DetailView, feature: AxisFeature
) -> tuple[Dimension, dict[str, Feature]]:
    """A diameter across the circle as a distance between the two planes that touch it, which the circle's two ends
    on the sheet's x direction stand for."""
    right = view.plan.right
    names = (f"{dimension.id}_left", f"{dimension.id}_right")
    planes: dict[str, Feature] = {}
    for name, sign in zip(names, (-1.0, 1.0), strict=True):
        spot = tuple(p + sign * feature.radius * r for p, r in zip(feature.point, right, strict=True))
        point = (spot[0], spot[1], spot[2])
        planes[name] = PlaneFeature(
            name, (sign * right[0], sign * right[1], sign * right[2]), point, (point,)
        )
    return replace(dimension, features=names), planes


def _dimension_item(dimension: Dimension, view: DetailView, feature: AxisFeature) -> Item:
    across, planes = _across(dimension, view, feature)

    def places() -> Iterator[LinearPlace]:
        return (LinearPlace(view.plan.id, side, tier) for side in ("below", "above") for tier in range(1, 9))

    def draw(place: LinearPlace) -> Layout:
        return linear_dimension(across, place, view, planes)

    return Item(f"dimension {dimension.id}", places, draw)


def _items(views: dict[str, View], annotations: Annotations, features: dict[str, Feature]) -> list[Item]:
    items: list[Item] = []
    for view in views.values():
        if not isinstance(view, DetailView):
            continue
        items += [_letter_item(view, views[view.parent]), _label_item(view)]
        for dimension in annotations.dimensions:
            feature = features[dimension.features[0]]
            if dimension.detail == view.plan.id and isinstance(feature, AxisFeature):
                items.append(_dimension_item(dimension, view, feature))
    return items


def _centre(
    views: dict[str, View], annotations: Annotations, features: dict[str, Feature]
) -> list[Primitive]:
    """The centre lines of each feature of size that a detail view holds."""
    sized = {d.features[0] for d in annotations.dimensions if d.operation == "diameter"}
    sized |= {f.feature for f in annotations.frames}
    return [
        p
        for view in views.values()
        if isinstance(view, DetailView)
        for name, feature in sorted(features.items())
        if isinstance(feature, AxisFeature) and name in sized and view.holds(feature)
        for p in centre_lines(view, feature)
    ]


@dataclass(frozen=True)
class Details:
    """The detail views of a sheet, placed, and where each of their annotations goes."""

    views: dict[str, DetailView]
    choices: tuple[Any, ...]

    def lay_out(
        self, views: dict[str, View], annotations: Annotations, features: dict[str, Feature]
    ) -> Layout:
        """The detail annotations on ``views``, which hold the detail views where this sheet has them."""
        out = Layout(_centre(views, annotations, features), [], [])
        for item, choice in zip(_items(views, annotations, features), self.choices, strict=True):
            out.extend(item.draw(choice))
        return out


def place_details(
    drawn: Sequence[DetailView],
    ordinary_views: dict[str, View],
    annotations: Annotations,
    features: dict[str, Feature],
    laid_out: Sequence[Primitive],
) -> Details:
    """The detail views to the right of the other views and what is laid out on them, top to bottom, and a placement for each letter, label and
    dimension that clashes with nothing placed before it. ``DrawingRefused`` with ``drawing.layout_unplaced`` names
    the first that has none."""
    if not drawn:
        return Details({}, ())
    extent = reduce(Box.union, [*(v.box for v in ordinary_views.values()), *(p.box for p in laid_out)])
    placed: dict[str, DetailView] = {}
    top = extent.y0
    for view in drawn:
        box = view.box
        moved = view.moved(Point(extent.x1 + GAP_MM - box.x0, top - box.y0))
        placed[view.plan.id] = moved
        top = moved.box.y1 + STACK_MM
    views: dict[str, View] = {**ordinary_views, **placed}
    board = _Board(
        views,
        features,
        [*laid_out, *_centre(views, annotations, features)],
        lint.strokes(views.values()),
        _geometry(views),
    )
    choices: list[Any] = []
    for item in _items(views, annotations, features):
        for candidate in item.places():
            part = item.draw(candidate)
            if not board.clashes(part):
                board.primitives += part.primitives
                choices.append(candidate)
                break
        else:
            raise refused(LAYOUT_UNPLACED, f"{item.key}: no placement passes the overlap lint")
    return Details(placed, tuple(choices))


def draw_details(
    shape: bd.Shape,
    drawing: Any,
    ordinary_views: dict[str, View],
    features: dict[str, Feature],
    parse: Callable[[str], float],
) -> list[DetailView]:
    """Every detail view of the record, drawn and cut at its circle, with the model origin at sheet (0, 0). ``parse``
    reads a scale ``n:d`` as a factor, within the sheet's bounds on scales, and ``ordinary_views`` are at the
    sheet's scale."""
    sheet_factor = next(iter(ordinary_views.values())).scale
    drawn = []
    for plan, parent in plan_details(drawing, ordinary_views, features, parse, sheet_factor):
        feature = features[plan.feature]
        assert isinstance(feature, AxisFeature)  # shows() holds for a round feature only
        drawn.append(draw_detail(shape, plan, parent, feature))
    return drawn


def view_messages(view: Any) -> list[str]:
    """What a detail view's record states that the sheet doesn't honour: it is placed by its feature, not along a
    reference."""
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
    if view.sheet not in (None, 1):
        messages.append(f"view {view.id}: sheet {view.sheet}: the sheet draws one sheet")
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


def without(annotations: Annotations) -> Annotations:
    """The annotation model without the dimensions that a detail view draws, which the ordinary views' layout draws
    none of."""
    return replace(annotations, dimensions=tuple(d for d in annotations.dimensions if d.detail is None))
