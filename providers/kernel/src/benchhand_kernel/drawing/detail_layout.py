# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a part sheet's detail views and their annotations go (design-v8.7 §10 Part sheets, Detail views; M4.14).

A detail view stands to the right of the other views, top to bottom. The circles on the parent views are fixed by
their features, and are strokes the overlap lint reads like a view's edges: the placer of the ordinary annotations
and the placer here keep every text and frame off them and every dimension line from crossing them, and two circles
that cross are refused with ``drawing.layout_unplaced``, since no placement moves them. Only a circle's own parent
geometry may run across it. The placer then finds each letter, label and dimension a placement that clashes with
nothing placed before it.

A dimension with ``presentation = "detail"`` is drawn in the detail view of its feature, across the circle's two
ends, as a linear dimension in sheet millimetres: its value is measured on the part, so it reads 6 at any scale, and
its extension lines keep their 1 mm gap and 2 mm overshoot on the sheet, not in the part. When it is the feature's
only diameter, the feature's tolerance frames go with it (ISO 1101): stacked beneath its value, below the dimension
line, where its extension lines end, so the dimension is drawn below the view."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from benchhand_kernel.drawing import lint
from benchhand_kernel.drawing.annotations import RUNOUT, Annotations, Dimension, ToleranceFrame
from benchhand_kernel.drawing.detail import DetailView, callouts, circle_strokes, crossings, parent_circle
from benchhand_kernel.drawing.findings import LAYOUT_UNPLACED, DrawingRefused, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.layout import (
    Layout,
    LinearPlace,
    _Board,
    _geometry,
    centre_lines,
    linear_dimension,
    tolerance_frame,
    unplaced_findings,
)
from benchhand_kernel.drawing.pages import page_of
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import PlacedFrame, Primitive, Tag, text_at, text_size
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature

LETTER_MM = 5.0
NEAR_MM = 15.0  # the letter stands this near its circle
GAP_MM = 32.0  # between a detail view and what is to its left
STACK_MM = 48.0  # between detail views, which leave room for a label above and a dimension below
ANGLES = (45.0, 135.0, 315.0, 225.0, 90.0, 0.0, 180.0, 270.0)
LETTER_GAPS = (1.5, 4.0, 8.0)
LABEL_GAPS = (3.0, 6.0, 10.0)
FRAME_GAP_MM = 0.5  # between the end of a detail diameter's extension lines and its first frame


@dataclass(frozen=True)
class Item:
    """One thing to place: its name in a refusal, its candidate placements, and how a placement draws it."""

    key: str
    places: Callable[[], Iterator[Any]]
    draw: Callable[[Any], Layout]
    frames: tuple[str, ...] = ()
    """The ids of the frames drawn with it, which a refusal to place it names (``layout.unplaced_findings``)."""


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
        return Layout([text_at(detail.letter, LETTER_MM, Point(middle.x - w / 2, middle.y - h / 2), tag)])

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
            name, (sign * right[0], sign * right[1], sign * right[2]), point, (point,), point
        )  # the plane touches the circle at one point, which is its centre too
    return replace(dimension, features=names), planes


def _frames_beneath(frames: Sequence[ToleranceFrame], drawn: Layout, view: DetailView) -> Layout:
    """The frames stacked beneath the dimension's value, from where its extension lines end below the view."""
    [placed] = drawn.dimensions
    top = max(max(e.segment.a.y, e.segment.b.y) for e in placed.extension_lines) + FRAME_GAP_MM
    out = Layout()
    for frame in frames:
        box, prims = tolerance_frame(frame, Point(placed.text.box.x0, top))
        out.primitives += prims
        out.frames.append(PlacedFrame(frame.id, frame.feature, True, view.plan.id, box, placed.id, None))
        top = box.y1
    return out


def _dimension_item(
    dimension: Dimension, view: DetailView, feature: AxisFeature, frames: Sequence[ToleranceFrame]
) -> Item:
    across, planes = _across(dimension, view, feature)
    sides = ("below",) if frames else ("below", "above")

    def places() -> Iterator[LinearPlace]:
        return (LinearPlace(view.plan.id, side, tier) for side in sides for tier in range(1, 9))

    def draw(place: LinearPlace) -> Layout:
        drawn = linear_dimension(across, place, view, planes)
        placed = [replace(d, features=dimension.features) for d in drawn.dimensions]
        out = Layout(drawn.primitives, placed, [])
        if frames:
            out.extend(_frames_beneath(frames, out, view))
        return out

    return Item(f"dimension {dimension.id}", places, draw, tuple(f.id for f in frames))


def detail_frames(dimension: Dimension, annotations: Annotations) -> list[ToleranceFrame]:
    """The frames that go with a detail's diameter: its feature's, when it is the feature's first diameter of
    presentation detail and the feature has no other diameter."""
    name = dimension.features[0]
    diameters = [d for d in annotations.dimensions if d.operation == "diameter" and d.features == (name,)]
    ordinary = [d for d in diameters if d.detail is None]
    if ordinary or diameters[0] is not dimension:
        return []
    return [
        f for f in annotations.frames if f.feature == name and f.characteristic not in RUNOUT
    ]  # runout: rim_frame


def _items(views: dict[str, View], annotations: Annotations, features: dict[str, Feature]) -> list[Item]:
    items: list[Item] = []
    for view in views.values():
        if not isinstance(view, DetailView):
            continue
        items += [_letter_item(view, views[view.parent]), _label_item(view)]
        for dimension in annotations.dimensions:
            feature = features[dimension.features[0]]
            if dimension.detail == view.plan.id and isinstance(feature, AxisFeature):
                frames = detail_frames(dimension, annotations)
                items.append(_dimension_item(dimension, view, feature, frames))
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


def _fixed(views: dict[str, View], annotations: Annotations, features: dict[str, Feature]) -> list[Primitive]:
    """What a detail paints that no placement moves: the circles on the parent views and the centre lines."""
    details = [v for v in views.values() if isinstance(v, DetailView)]
    return [*callouts(details, views), *_centre(views, annotations, features)]


@dataclass(frozen=True)
class Details:
    """The detail views of a sheet, placed, and where each of their annotations goes."""

    views: dict[str, DetailView]
    choices: tuple[Any, ...]

    def lay_out(
        self, views: dict[str, View], annotations: Annotations, features: dict[str, Feature]
    ) -> Layout:
        """The detail annotations on ``views``, which hold the detail views where this sheet has them."""
        out = Layout(_fixed(views, annotations, features), [], [])
        for item, choice in zip(_items(views, annotations, features), self.choices, strict=True):
            out.extend(item.draw(choice))
        return out


def _stacked(drawn: Sequence[DetailView], extents: Mapping[int, Box]) -> dict[str, DetailView]:
    """Each detail view right of what its sheet holds (``extents``, by sheet), top to bottom on each sheet."""
    placed: dict[str, DetailView] = {}
    tops = {number: box.y0 for number, box in extents.items()}
    for view in drawn:
        box, extent = view.box, extents[view.plan.sheet]
        moved = view.moved(Point(extent.x1 + GAP_MM - box.x0, tops[view.plan.sheet] - box.y0))
        placed[view.plan.id] = moved
        tops[view.plan.sheet] = moved.box.y1 + STACK_MM
    return placed


def _extents(views: Iterable[View], laid_out: Iterable[Primitive]) -> dict[int, Box]:
    """The box round each sheet's views and painted items, by sheet (``pages``)."""
    boxes = [(v.plan.sheet, v.box) for v in views] + [(page_of(p.box), p.box) for p in laid_out]
    extents: dict[int, Box] = {}
    for number, box in boxes:
        extents[number] = box if number not in extents else extents[number].union(box)
    return extents


def place_details(
    drawn: Sequence[DetailView],
    ordinary_views: dict[str, View],
    annotations: Annotations,
    features: dict[str, Feature],
    laid_out: Sequence[Primitive],
) -> Details:
    """The detail views to the right of the other views of their sheet, top to bottom, and a placement for each letter, label and
    dimension that clashes with nothing placed before it. ``DrawingRefused`` with ``drawing.layout_unplaced`` names
    two circles that cross, or the first item that has no placement and each frame drawn with it."""
    if not drawn:
        return Details({}, ())
    circles = callouts(drawn, ordinary_views)
    for later, earlier in crossings(circles):
        raise refused(LAYOUT_UNPLACED, f"detail {later}: its circle crosses the circle of detail {earlier}")
    placed = _stacked(drawn, _extents(ordinary_views.values(), laid_out))
    views: dict[str, View] = {**ordinary_views, **placed}
    painted = circle_strokes(circles)
    board = _Board(
        views,
        features,
        [*laid_out, *_fixed(views, annotations, features)],
        lint.strokes(views.values()) + painted,
        _geometry(views) + [s for s, _ in painted],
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
            message = f"{item.key}: no placement passes the overlap lint"
            raise DrawingRefused(unplaced_findings(message, item.key, item.frames))
    return Details(placed, tuple(choices))
