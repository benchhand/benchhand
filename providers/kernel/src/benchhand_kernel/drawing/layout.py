# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Annotation layout on placed views, with the automatic placer (design-v8.7 §10 Part sheets, Lay out; ported from
``research/drawing-layer/drawing_layer/layout.py``, whose layout hints aren't record data and go).

The primitives follow the spike: ISO 129-1 linear dimensions, a diameter on a leader with its ISO 1101 tolerance
frames beneath, a radius on a leader to its arc, ISO 5459 datum feature indicators (an axis datum on its feature's
diameter: below the shoulder of its leader, or, across the outline in a section, in line with its dimension line
beyond an arrow), a frame on a surface on its own leader, a runout frame on its own leader to its feature's rim, a
note's flag (its painted number in a frame, within ``annotations.FLAG_REACH_MM`` of the feature its ``reference``
names, in a view that sees a face of it; ruling D4), and centre lines through each feature of size and each arc whose
centre a radius locates. The placer puts the annotations in a fixed order: diameters with their frames, radii,
datums, surface frames, flags, then linear dimensions from the shortest to the longest, so a
shorter one sits nearer the view. For each it tries the views in the order ``ranked`` scores them for it (M6.4d):
its feature at true size or edge-on, no hidden edge under it, its datum in the same view, ties to the earlier view in
record order. In each view it tries the sides away from the other views first, then the tiers or positions in a fixed
order, and keeps the first placement that adds no overlap, no dimension
line along another, and whose own extension lines or leader pass their checks: a leader of a diameter or a radius
must end where the view draws an edge of the feature's circle, not only on the circle the feature computes. An
annotation with no such placement is refused with ``drawing.layout_unplaced``. The placer returns its choices, so
the sheet is laid out again with the same choices once the views are centred on it. A linear dimension between
planes that a view sees edge-on but whose normal it draws at a slant, such as a depth between inclined planes, stands
off the view along the planes' edges, its dimension line along the normal and its value upright (M6.4c). A dimension of presentation
detail is placed in its detail view by ``detail_layout``; it still makes its feature one of size, whose centre lines
every view draws, and the circles of the detail views are strokes the placer keeps texts, frames and dimension lines
off."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace

from benchhand_kernel.drawing import lint
from benchhand_kernel.drawing.annotations import (
    RUNOUT,
    Annotations,
    Dimension,
    EdgeFlag,
    NoteFlag,
    ProfileFrame,
    ToleranceFrame,
    centred,
)
from benchhand_kernel.drawing.extension import (
    ON_GEOMETRY_MM,
    centre_owner,
    extension_findings,
    leader_findings,
    leader_tip,
    leaders,
)
from benchhand_kernel.drawing.findings import LAYOUT_UNPLACED, UNSUPPORTED, DrawingRefused, Finding, refused
from benchhand_kernel.drawing.geometry import (
    JOIN_GAP_MM,
    Box,
    Point,
    Segment,
    collinear_overlap,
    distance_to_line,
    distance_to_segment,
    leader_direction,
    runs,
)
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import (
    Circle,
    FeaturePoint,
    Line,
    PlacedDimension,
    PlacedFrame,
    Polygon,
    Primitive,
    Rect,
    Tag,
    Text,
    line,
    text_at,
    text_size,
)
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, Vector, dot

TEXT_MM = 3.5  # ISO 3098 lettering of the 0.5 line group
NARROW_MM, FRAME_LINE_MM = 0.25, 0.35
ARROW_LENGTH, ARROW_HALF_WIDTH = 3.0, 0.8  # a closed filled 30-degree arrowhead (ISO 129-1)
EXTENSION_GAP_MM, EXTENSION_OVERSHOOT_MM = 1.0, 2.0
TEXT_GAP_MM = 0.8  # between a dimension line and its value
FIRST_OFFSET_MM, TIER_STEP_MM = 10.0, 8.0
BASIC_PAD_MM = 0.6
FRAME_HEIGHT_MM = 2 * TEXT_MM  # ISO 1101: a frame compartment is twice the lettering height
CELL_PAD_MM = 1.0
DATUM_TRIANGLE_HALF, DATUM_TRIANGLE_HEIGHT = 1.75, 3.0
CENTRE_OVERSHOOT_MM = 2.0

OUTWARD = {"above": Point(0, -1), "below": Point(0, 1), "left": Point(-1, 0), "right": Point(1, 0)}
SIDES = ("above", "below", "left", "right")
TIERS = tuple(range(1, 9))
LEADER_LENGTHS = (6.0, 10.0, 14.0, 19.5, 25.0, 32.0)
LEADER_ANGLES = (60.0, 45.0, 30.0, 120.0, 135.0, 150.0, 300.0, 240.0, 315.0, 225.0, 330.0, 210.0)
ALONG = (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9, 0.25, 0.75)
DATUM_STEMS = (3.0, 7.0, 11.0, 15.0)
FRAME_OFFSETS = (4.0, 6.0, 8.0, 12.0, 16.0)
COLLINEAR_MM = 0.05
CLEARANCE_MM = 0.5
"""How much farther than the lint the placer keeps a candidate's texts and frames from everything else, so a
placement at the touching limit never becomes an overlap once the sheet is centred."""


@dataclass(frozen=True)
class LinearPlace:
    view: str
    side: str  # above, below, left or right of the view
    tier: int  # 1 is nearest the view


@dataclass(frozen=True)
class AlignedPlace:
    """A linear dimension between planes whose normal the view draws at a slant: its extension lines run along the
    planes' edges toward ``outward``, a unit sheet direction, and its dimension line along the normal."""

    view: str
    outward: Point
    tier: int  # 1 is nearest the view


@dataclass(frozen=True)
class LeaderPlace:
    view: str
    angle_deg: float  # the leader's direction from the hole centre, anticlockwise from the sheet's +x
    length: float  # sheet mm beyond the circle


@dataclass(frozen=True)
class SurfacePlace:
    view: str
    at: float  # where along the feature's edge in the view, 0 to 1
    side: str  # the side the symbol stands off to
    offset: float  # sheet mm the frame or the datum's label stands off beyond the edge


@dataclass(frozen=True)
class AcrossPlace:
    """A diameter across the outline in a section that carries its feature's axis datum (ISO 5459): the dimension
    line's place, and the end of the dimension line, 0 or 1 in sheet order along it, on whose extension line the
    datum's triangle stands beyond the arrow, in line with the dimension line, its stem ``stem`` sheet mm on."""

    view: str
    side: str
    tier: int
    end: int
    stem: float


@dataclass(frozen=True)
class FlagPlace:
    """A note's flag by its feature: its frame centred ``distance`` sheet mm from ``anchor``, a point of the feature
    the view sees, at ``angle_deg`` anticlockwise from the sheet's +x. A profile frame (``profile_frame``) takes the
    same place: its leader runs from ``anchor`` that far that way to the middle of the frame's near side."""

    view: str
    angle_deg: float
    distance: float
    anchor: Vector


FLAG_DISTANCES = (5.0, 7.5, 10.0, 13.0, 16.0)  # never past annotations.FLAG_REACH_MM
FLAG_ANGLES = (45.0, 135.0, 315.0, 225.0, 0.0, 90.0, 180.0, 270.0)
MAX_FLAG_ANCHORS = 8  # the seen points of its feature a flag is tried by, per view
PROFILE_DISTANCES = (6.0, 9.0, 12.0, 16.0, 22.0, 30.0)  # sheet mm from the surface's point to the frame
DOT_MM = 0.75  # the radius of the dot that ends a leader on a surface (ISO 1101, ISO 128-2)
DOT_SIDES = 12
PROFILE_ARC_STEPS = 16  # the straight runs of the profile symbol's half circle


Place = LinearPlace | AlignedPlace | LeaderPlace | SurfacePlace | AcrossPlace | FlagPlace


@dataclass
class Layout:
    primitives: list[Primitive] = field(default_factory=list)
    dimensions: list[PlacedDimension] = field(default_factory=list)
    frames: list[PlacedFrame] = field(default_factory=list)

    def extend(self, part: Layout) -> None:
        self.primitives += part.primitives
        self.dimensions += part.dimensions
        self.frames += part.frames


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def _arrow(tip: Point, pointing: Point, owner: str) -> Polygon:
    """A filled arrowhead with its tip at ``tip``, pointing along the unit vector ``pointing``."""
    back = tip - pointing.scaled(ARROW_LENGTH)
    side = Point(-pointing.y, pointing.x).scaled(ARROW_HALF_WIDTH)
    return Polygon((tip, back + side, back - side), True, NARROW_MM, "arrow", owner)


def edge_on(view: View, feature: PlaneFeature) -> bool:
    """Whether ``view`` sees the plane edge-on and draws its edge: a section, which draws only the kept side, draws
    a plane's edge only where its cut meets the plane's own faces (``View.trace``). A blind bore's floor lies inside
    the part, so only a section draws its edge (``PlaneFeature.floor_of``)."""
    if feature.floor_of is not None and view.traces is None:
        return False
    return abs(dot(feature.normal, view.plan.direction)) <= 1e-9 and bool(plane_edge(view, feature))


def along_view(view: View, feature: AxisFeature) -> bool:
    return abs(abs(dot(feature.direction, view.plan.direction)) - 1) <= 1e-9


def plane_edge(view: View, feature: PlaneFeature) -> list[Point]:
    """The points of a plane's own edge in ``view``, the plane seen edge-on, never another face's stroke on that line:
    in a section the ends of the plane's own trace on the cutting plane; in a view of the whole part its projected
    corners that a ray proves the view draws (``View.edges``), or every projected corner where the view is unprobed.
    They lie on one line."""
    trace = view.trace(feature.id)
    if trace is not None:
        return [end for segment in trace for end in (segment.a, segment.b)]
    owned = view.edge(feature.id)
    if owned is not None:
        return list(owned)
    return [view.to_sheet(v) for v in feature.vertices]


def edge_points(view: View, feature: PlaneFeature, outward: Point) -> list[Point]:
    """The plane's projected corners on its edge nearest ``outward``; the plane must be seen edge-on."""
    points = plane_edge(view, feature)
    far = max(_dot(p, outward) for p in points)
    return sorted((p for p in points if _dot(p, outward) > far - 1e-6), key=lambda p: (p.x, p.y))


def _feature_point(view: View, feature: Feature, outward: Point, arc: bool = False) -> FeaturePoint:
    if isinstance(feature, AxisFeature):
        return FeaturePoint(view.to_sheet(feature.point), feature.radius * view.scale, feature.id, arc)
    return FeaturePoint(edge_points(view, feature, outward)[0], 0.0, feature.id)


def _extension(fp: FeaturePoint, outward: Point, at: float, owner: str) -> Line:
    start = fp.point + outward.scaled(fp.radius + EXTENSION_GAP_MM)
    reach = at + EXTENSION_OVERSHOOT_MM - _dot(start, outward)
    return line(start, start + outward.scaled(reach), NARROW_MM, Tag("extension", owner))


def _value_text(dimension: Dimension, middle: Point, horizontal: bool) -> tuple[Text, list[Primitive]]:
    """The value above a horizontal dimension line, or left of a vertical one reading from the right; ``middle`` is
    the middle of the dimension line."""
    pad = BASIC_PAD_MM if dimension.basic else 0.0
    w, h = text_size(dimension.text, TEXT_MM)
    if horizontal:
        corner = Point(middle.x - w / 2, middle.y - TEXT_GAP_MM - pad - h)
    else:
        corner = Point(middle.x - TEXT_GAP_MM - pad - h, middle.y - w / 2)
    return _boxed_value(dimension, corner, pad, rotated=not horizontal)


def _slanted_value(dimension: Dimension, middle: Point, outward: Point) -> tuple[Text, list[Primitive]]:
    """The value of a dimension whose line the view draws at a slant, upright (ISO 129-1's unidirectional reading):
    centred on the line's middle, beyond it toward ``outward`` by the text gap."""
    pad = BASIC_PAD_MM if dimension.basic else 0.0
    w, h = text_size(dimension.text, TEXT_MM)
    reach = TEXT_GAP_MM + pad + (abs(outward.x) * w + abs(outward.y) * h) / 2
    centre = middle + outward.scaled(reach)
    return _boxed_value(dimension, Point(centre.x - w / 2, centre.y - h / 2), pad, rotated=False)


def _boxed_value(
    dimension: Dimension, corner: Point, pad: float, rotated: bool
) -> tuple[Text, list[Primitive]]:
    text = text_at(dimension.text, TEXT_MM, corner, Tag("value", dimension.id), rotated=rotated)
    extra: list[Primitive] = []
    if dimension.basic:
        extra.append(Rect(text.box.grown(pad), NARROW_MM, "basic", dimension.id))
    return text, extra


def _along(outward: Point) -> Point:
    """The dimension line's direction, square to ``outward``: the sheet's +x or +y for a side of the view, else the
    one of the two with a positive x."""
    if outward.x == 0 or outward.y == 0:
        return Point(abs(outward.y), abs(outward.x))
    return Point(-outward.y, outward.x) if outward.y < 0 else Point(outward.y, -outward.x)


def linear_dimension(
    dimension: Dimension, place: LinearPlace | AlignedPlace, view: View, features: dict[str, Feature]
) -> Layout:
    outward = place.outward if isinstance(place, AlignedPlace) else OUTWARD[place.side]
    axis = axis_length(dimension, features)
    if axis is not None:
        assert isinstance(place, LinearPlace)  # _length_places offers no slanted place
        return length_dimension(dimension, place, view, axis)
    points = [_feature_point(view, features[f], outward, f == dimension.arc) for f in dimension.features]
    return _linear_between(dimension, points, place, view)


def _linear_between(
    dimension: Dimension, points: list[FeaturePoint], place: LinearPlace | AlignedPlace, view: View
) -> Layout:
    """A linear dimension between the feature ``points``: their extension lines away from the view, the dimension
    line at the place's tier beyond it, its arrows and its value."""
    slanted = isinstance(place, AlignedPlace)
    outward = place.outward if isinstance(place, AlignedPlace) else OUTWARD[place.side]
    box = view.box
    corners = [Point(x, y) for x in (box.x0, box.x1) for y in (box.y0, box.y1)]
    at = max(_dot(c, outward) for c in corners) + FIRST_OFFSET_MM + (place.tier - 1) * TIER_STEP_MM
    extensions = [_extension(fp, outward, at, dimension.id) for fp in points]
    along = _along(outward)
    ends = sorted(
        (fp.point + outward.scaled(at - _dot(fp.point, outward)) for fp in points),
        key=lambda p: _dot(p, along),
    )
    span = _dot(ends[1] - ends[0], along)
    width = text_size(dimension.text, TEXT_MM)[0]
    beside = not slanted and width > span  # ISO 129-1: a value too wide to stand between goes beyond an arrow
    prims: list[Primitive] = list(extensions)
    if span >= 2 * ARROW_LENGTH + 1.0 and not beside:
        dim_line = line(ends[0], ends[1], NARROW_MM, Tag("dimension", dimension.id))
        prims += [_arrow(ends[0], along.scaled(-1), dimension.id), _arrow(ends[1], along, dimension.id)]
    else:  # arrows outside, pointing in; a value beside stands on the line's run beyond the second arrow
        reach = along.scaled(ARROW_LENGTH + 2.0)
        past = along.scaled(TEXT_GAP_MM + width + TEXT_GAP_MM) if beside else Point(0, 0)
        dim_line = line(ends[0] - reach, ends[1] + reach + past, NARROW_MM, Tag("dimension", dimension.id))
        prims += [_arrow(ends[0], along, dimension.id), _arrow(ends[1], along.scaled(-1), dimension.id)]
    middle = (ends[0] + ends[1]).scaled(0.5)
    if beside:
        middle = ends[1] + along.scaled(ARROW_LENGTH + 2.0 + TEXT_GAP_MM + width / 2)
    text, extra = (
        _slanted_value(dimension, middle, outward)
        if slanted
        else _value_text(dimension, middle, outward.x == 0)
    )
    prims += [dim_line, text, *extra]
    placed = PlacedDimension(
        dimension.id,
        dimension.operation,
        dimension.features,
        view.plan.id,
        text,
        tuple(points),
        tuple(extensions),
        dim_line,
        None,
    )
    return Layout(prims, [placed], [])


def arrows_inside(dimension: Dimension, span: float) -> bool:
    """Whether a linear dimension ``span`` sheet mm long, square to the sheet, draws its arrows and its value between
    its extension lines (``_linear_between``): else its arrows stand outside, pointing in."""
    return span >= 2 * ARROW_LENGTH + 1.0 and text_size(dimension.text, TEXT_MM)[0] <= span


def _cell_texts(frame: ToleranceFrame) -> list[str]:
    return [frame.zone, *frame.datums]


def frame_width(frame: ToleranceFrame) -> float:
    cells = [max(FRAME_HEIGHT_MM, text_size(t, TEXT_MM)[0] + 2 * CELL_PAD_MM) for t in _cell_texts(frame)]
    return FRAME_HEIGHT_MM + sum(cells)


def symbol(characteristic: str, cell: Box, owner: str) -> list[Primitive]:
    """GD&T symbols as vectors, not glyphs (ADR-0029 decision 5): position is a circle and a cross, flatness a
    parallelogram, circular runout (ISO 1101) one arrow rising to the right with an open head, perpendicularity an
    upright on a base line, coaxiality two concentric circles, and the profile of a surface a half circle closed by its
    diameter, flat side down."""
    s, x, y = cell.width, cell.x0, cell.y0
    if characteristic == "profile_surface":
        centre, radius = Point(x + 0.5 * s, y + 0.68 * s), 0.34 * s
        arc = tuple(
            centre + Point(math.cos(a), -math.sin(a)).scaled(radius)
            for a in (math.pi * k / PROFILE_ARC_STEPS for k in range(PROFILE_ARC_STEPS + 1))
        )
        return [Polygon(arc, False, NARROW_MM, "symbol", owner)]
    if characteristic == "perpendicularity":
        tag = Tag("symbol", owner)
        base = y + 0.75 * s
        return [
            line(Point(x + 0.2 * s, base), Point(x + 0.8 * s, base), NARROW_MM, tag),
            line(Point(x + 0.5 * s, base), Point(x + 0.5 * s, y + 0.2 * s), NARROW_MM, tag),
        ]
    if characteristic == "coaxiality":
        centre = Point(x + s / 2, y + s / 2)
        return [
            Circle(centre, 0.36 * s, NARROW_MM, "symbol", owner),
            Circle(centre, 0.18 * s, NARROW_MM, "symbol", owner),
        ]
    if characteristic == "circular_runout":
        tag = Tag("symbol", owner)
        tip = Point(x + 0.75 * s, y + 0.25 * s)
        return [
            line(Point(x + 0.25 * s, y + 0.75 * s), tip, NARROW_MM, tag),
            line(tip, Point(x + 0.5 * s, y + 0.3 * s), NARROW_MM, tag),
            line(tip, Point(x + 0.7 * s, y + 0.5 * s), NARROW_MM, tag),
        ]
    if characteristic == "position":
        centre = Point(x + s / 2, y + s / 2)
        arm = 0.42 * s
        return [
            Circle(centre, 0.28 * s, NARROW_MM, "symbol", owner),
            line(centre - Point(arm, 0), centre + Point(arm, 0), NARROW_MM, Tag("symbol", owner)),
            line(centre - Point(0, arm), centre + Point(0, arm), NARROW_MM, Tag("symbol", owner)),
        ]
    corners = ((0.15, 0.65), (0.7, 0.65), (0.85, 0.35), (0.3, 0.35))
    return [
        Polygon(tuple(Point(x + a * s, y + b * s) for a, b in corners), False, NARROW_MM, "symbol", owner)
    ]


def tolerance_frame(frame: ToleranceFrame, corner: Point) -> tuple[Box, list[Primitive]]:
    """The frame with its top-left corner at ``corner``: the symbol, the zone, then each datum."""
    h = FRAME_HEIGHT_MM
    box = Box(corner.x, corner.y, corner.x + frame_width(frame), corner.y + h)
    prims: list[Primitive] = [Rect(box, FRAME_LINE_MM, "frame", frame.id)]
    prims += symbol(frame.characteristic, Box(corner.x, corner.y, corner.x + h, corner.y + h), frame.id)
    x = corner.x + h
    for value in _cell_texts(frame):
        prims.append(line(Point(x, corner.y), Point(x, corner.y + h), FRAME_LINE_MM, Tag("frame", frame.id)))
        tw, th = text_size(value, TEXT_MM)
        w = max(h, tw + 2 * CELL_PAD_MM)
        prims.append(
            text_at(value, TEXT_MM, Point(x + (w - tw) / 2, corner.y + (h - th) / 2), Tag("value", frame.id))
        )
        x += w
    return box, prims


@dataclass(frozen=True)
class OnSize:
    """What a diameter's leader carries beside its value: the frames on its feature and its feature's axis datums."""

    frames: Sequence[ToleranceFrame] = ()
    datums: Sequence[str] = ()


def diameter_with_frames(
    dimension: Dimension,
    place: LeaderPlace,
    view: View,
    feature: AxisFeature,
    marks: OnSize,
) -> Layout:
    """A diameter or a radius on a leader to the circle, with each frame of the feature directly beneath the value
    and above the shoulder (ISO 1101: the frame goes with the size dimension of the feature it controls); a radius
    has no frame. The shoulder runs on the side the leader points to. Each axis datum on the feature (ISO 5459,
    M6.4b) hangs below the shoulder at its far end, its triangle's base on the shoulder."""
    frames, datums = marks.frames, marks.datums
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    u = leader_direction(place.angle_deg)
    tip, knee = centre + u.scaled(radius), centre + u.scaled(radius + place.length)
    w, h = text_size(dimension.text, TEXT_MM)
    span = max([w, *(frame_width(f) for f in frames)])
    x0 = knee.x + 0.5 if u.x >= 0 else knee.x - 0.5 - span  # the shoulder carries on the leader's way
    end = x0 + span + 0.5 if u.x >= 0 else x0 - 0.5
    shoulder = line(knee, Point(end, knee.y), NARROW_MM, Tag("leader", dimension.id))
    prims: list[Primitive] = [line(tip, knee, NARROW_MM, Tag("leader", dimension.id)), shoulder]
    prims.append(_arrow(tip, u.scaled(-1), dimension.id))
    top = knee.y - TEXT_GAP_MM
    placed_frames = []
    for frame in reversed(frames):
        box, frame_prims = tolerance_frame(frame, Point(x0, top - FRAME_HEIGHT_MM))
        prims += frame_prims
        placed_frames.append(
            PlacedFrame(frame.id, frame.feature, True, view.plan.id, box, dimension.id, None)
        )
        top = box.y0
    text = text_at(dimension.text, TEXT_MM, Point(x0, top - 0.5 - h), Tag("value", dimension.id))
    prims.append(text)
    far = end - DATUM_TRIANGLE_HALF - 0.5 if u.x >= 0 else end + DATUM_TRIANGLE_HALF + 0.5
    for label in datums:
        prims += _datum_marks(label, Point(far, knee.y), OUTWARD["below"], DATUM_STEMS[0])
    placed = PlacedDimension(
        dimension.id, dimension.operation, dimension.features, view.plan.id, text, (), (), None, shoulder
    )
    return Layout(prims, [placed], placed_frames)


def _surface_target(
    view: View, feature: PlaneFeature, place: SurfacePlace, half: float = 0.0
) -> tuple[Point, Point]:
    """Where on the plane's own edge a mark stands: ``place.at`` of the way along the spans it may stand on
    (``mark_spans``), taken end to end. A mark ``half`` wide each way along the edge stands, in a section, wholly on
    one run of the plane's own trace."""
    outward = OUTWARD[place.side]
    spans = mark_spans(view, feature, outward, half)
    if len(spans) == 1:  # a view of the whole part, or a trace with no gap
        first, last = spans[0].a, spans[0].b
        return first + (last - first).scaled(place.at), outward
    reach = sum(s.length() for s in spans) * place.at
    for span in spans[:-1]:
        if reach <= span.length():
            return span.a + (span.b - span.a).scaled(reach / span.length()), outward
        reach -= span.length()
    last = spans[-1]
    return last.a + (last.b - last.a).scaled(min(reach / last.length(), 1.0)), outward


def edge_spans(view: View, feature: PlaneFeature, outward: Point) -> list[Segment]:
    """The stretches of the plane's own edge nearest ``outward`` that a mark may stand on, in sheet order: in a view
    of the whole part the one line through its projected corners there; in a section each segment of its own trace
    on that line, never the gaps between them, where the cut meets no face of the plane."""
    trace = view.trace(feature.id)
    if trace is None:
        edge = edge_points(view, feature, outward)
        return [Segment(edge[0], edge[-1])]
    far = max(_dot(p, outward) for s in trace for p in (s.a, s.b))
    on = [s for s in trace if min(_dot(s.a, outward), _dot(s.b, outward)) > far - 1e-6 and s.length() > 0]
    ordered = [Segment(*sorted((s.a, s.b), key=lambda p: (p.x, p.y))) for s in runs(on, ON_GEOMETRY_MM)]
    return sorted(ordered, key=lambda s: (s.a.x, s.a.y))


def mark_spans(view: View, feature: PlaneFeature, outward: Point, half: float) -> list[Segment]:
    """Where on the plane's own edge the middle of a mark ``half`` wide each way along it may stand (``edge_spans``):
    in a section each run of the plane's own trace narrowed by ``half`` at both ends, so the whole mark stands on
    that run and none of it over a gap, and no run shorter than the mark. A view of the whole part keeps its one
    line."""
    spans = edge_spans(view, feature, outward)
    if half <= 0 or view.trace(feature.id) is None:
        return spans
    narrowed = []
    for span in spans:
        if span.length() > 2 * half:
            u = (span.b - span.a).unit()
            narrowed.append(Segment(span.a + u.scaled(half), span.b - u.scaled(half)))
    return narrowed


def surface_frame(frame: ToleranceFrame, place: SurfacePlace, view: View, feature: PlaneFeature) -> Layout:
    """A frame on a surface: a leader from the frame ends with its arrow on the surface's edge."""
    target, outward = _surface_target(view, feature, place)
    near = target + outward.scaled(place.offset)
    corner = Point(target.x - FRAME_HEIGHT_MM / 2, near.y if outward.y > 0 else near.y - FRAME_HEIGHT_MM)
    box, prims = tolerance_frame(frame, corner)
    leader = line(near, target, NARROW_MM, Tag("leader", frame.id))
    prims += [leader, _arrow(target, outward.scaled(-1), frame.id)]
    placed = PlacedFrame(frame.id, frame.feature, False, view.plan.id, box, None, leader)
    return Layout(prims, [], [placed])


def rim_frame(frame: ToleranceFrame, place: LeaderPlace, view: View, feature: AxisFeature) -> Layout:
    """A frame on a surface of revolution, as circular runout controls (ISO 1101): its own leader from the middle of
    the frame's near side ends with its arrow on the feature's rim, in a view along its axis. It controls the
    surface, not the derived axis, so it doesn't go with the feature's size."""
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    u = leader_direction(place.angle_deg)
    tip, knee = centre + u.scaled(radius), centre + u.scaled(radius + place.length)
    width = frame_width(frame)
    x0 = knee.x if u.x >= 0 else knee.x - width
    box, prims = tolerance_frame(frame, Point(x0, knee.y - FRAME_HEIGHT_MM / 2))
    leader = line(knee, tip, NARROW_MM, Tag("leader", frame.id))
    prims += [leader, _arrow(tip, u.scaled(-1), frame.id)]
    placed = PlacedFrame(frame.id, frame.feature, False, view.plan.id, box, None, leader)
    return Layout(prims, [], [placed])


def datum_indicator(label: str, place: SurfacePlace, view: View, feature: PlaneFeature) -> Layout:
    """ISO 5459: a filled triangle on the edge, a stem, and the label in a square frame. In a section the triangle's
    whole base stands on one run of the plane's own trace (``mark_spans``)."""
    target, outward = _surface_target(view, feature, place, DATUM_TRIANGLE_HALF)
    return Layout(_datum_marks(label, target, outward, place.offset), [], [])


def _datum_marks(label: str, target: Point, outward: Point, stem: float) -> list[Primitive]:
    """A datum indicator: a filled triangle whose base is centred on ``target``, its apex ``outward``, a stem of
    ``stem`` sheet mm, and the label in a square frame."""
    across = Point(-outward.y, outward.x)
    apex = target + outward.scaled(DATUM_TRIANGLE_HEIGHT)
    near = apex + outward.scaled(stem)
    s = FRAME_HEIGHT_MM
    centre = near + outward.scaled(s / 2)
    box = Box(centre.x - s / 2, centre.y - s / 2, centre.x + s / 2, centre.y + s / 2)
    owner = f"datum_{label}"
    tw, th = text_size(label, TEXT_MM)
    triangle = (
        target + across.scaled(DATUM_TRIANGLE_HALF),
        target - across.scaled(DATUM_TRIANGLE_HALF),
        apex,
    )
    prims: list[Primitive] = [
        Polygon(triangle, True, NARROW_MM, "datum", owner),
        line(apex, near, NARROW_MM, Tag("leader", owner)),
        Rect(box, FRAME_LINE_MM, "frame", owner),
        text_at(label, TEXT_MM, Point(centre.x - tw / 2, centre.y - th / 2), Tag("value", owner)),
    ]
    return prims


def centre_lines(view: View, feature: AxisFeature) -> list[Primitive]:
    """Chain lines through a hole: crossed where the axis points at the viewer, along the axis otherwise."""
    tag = Tag("centre", centre_owner(feature.id))
    if along_view(view, feature):
        centre = view.to_sheet(feature.point)
        arm = feature.radius * view.scale + CENTRE_OVERSHOOT_MM
        return [
            line(centre - Point(arm, 0), centre + Point(arm, 0), NARROW_MM, tag, "chain"),
            line(centre - Point(0, arm), centre + Point(0, arm), NARROW_MM, tag, "chain"),
        ]
    if abs(dot(feature.direction, view.plan.direction)) > 1e-9:
        return []  # an axis seen at a slant: the sheet draws principal views only, so it never is
    a, b = (view.to_sheet(end) for end in feature.ends)
    reach = (b - a).unit().scaled(CENTRE_OVERSHOOT_MM)
    return [line(a - reach, b + reach, NARROW_MM, tag, "chain")]


# --- which view shows a characteristic best (M6.4d) -----------------------------------------------------------------


def shows(view: View, feature: Feature) -> bool:
    """Whether ``view`` shows the feature at true size or edge-on: a plane edge-on with its own edge drawn
    (``edge_on``) or face-on, an axis end-on or square to the view."""
    if isinstance(feature, PlaneFeature):
        face_on = abs(abs(dot(feature.normal, view.plan.direction)) - 1) <= 1e-9
        return edge_on(view, feature) or (face_on and (feature.floor_of is None or view.traces is not None))
    if isinstance(feature, AxisFeature):
        return along_view(view, feature) or abs(dot(feature.direction, view.plan.direction)) <= 1e-9
    return False


def _on_any(point: Point, segments: Sequence[Segment]) -> bool:
    return any(distance_to_segment(point, s) <= ON_GEOMETRY_MM for s in segments)


def _span_visible(view: View, owned: Sequence[Point]) -> bool:
    """Whether the view's visible strokes run unbroken along the plane's whole projected span, between its two
    farthest owned corners: the corners alone are point evidence, and a hidden stretch between two visible corners
    isn't clear."""
    far = max(owned, key=lambda q: (q - owned[0]).length())
    span = Segment(max(owned, key=lambda q: (q - far).length()), far)
    if span.length() <= ON_GEOMETRY_MM:
        return True
    along = [
        s
        for s in view.visible
        if s.length() > 0
        and distance_to_line(s.a, span) <= ON_GEOMETRY_MM
        and distance_to_line(s.b, span) <= ON_GEOMETRY_MM
    ]
    return any(
        collinear_overlap(run, span, ON_GEOMETRY_MM) >= span.length() - ON_GEOMETRY_MM
        for run in runs(along, ON_GEOMETRY_MM)
    )


def _plane_clear(view: View, feature: PlaneFeature) -> bool:
    if not edge_on(view, feature):
        return False
    trace = view.trace(feature.id)
    if trace is not None:
        return True  # edge_on: the section draws its own trace
    owned = view.edge(feature.id)
    if not owned:
        return False  # unprobed: unknown is never clear
    every = all(
        any((view.to_sheet(v) - q).length() <= ON_GEOMETRY_MM for q in owned) for v in feature.vertices
    )
    if not every or not _span_visible(view, owned):
        return False
    return not any(_on_any(p, view.hidden) and not _on_any(p, view.visible) for p in owned)


def clear(view: View, feature: Feature) -> bool:
    """Whether ``view`` proves that no hidden edge is under the feature: a plane seen edge-on in a view of the whole
    part has each projected corner among the corners the view draws as its own (``View.edges``), none of them on a
    hidden stroke alone, and its visible strokes run along its whole projected span between them; in a section its
    own trace; an axis seen end-on has its own rim at every leader angle
    (``View.rims``), and one square to a section its own wall there (``View.wall``). Anything unprobed is not clear."""
    if isinstance(feature, PlaneFeature):
        return _plane_clear(view, feature)
    if isinstance(feature, AxisFeature):
        if along_view(view, feature):
            return all((feature.id, angle) in view.rims for angle in LEADER_ANGLES)
        return abs(dot(feature.direction, view.plan.direction)) <= 1e-9 and bool(view.wall(feature.id))
    return False


def _datum_seen(view: View, feature: Feature) -> bool:
    """Whether a datum's indicator could stand in ``view`` on what the view draws of the datum's own feature, with
    no hidden edge under it: a plane's on its edge (``clear``), an axis's on its diameter, in a view along it that
    sees its own rim."""
    if isinstance(feature, PlaneFeature):
        return _plane_clear(view, feature)
    return isinstance(feature, AxisFeature) and sees_rim(view, feature)


def view_score(
    view: View, names: Sequence[str], datums: Sequence[str | None], features: dict[str, Feature]
) -> tuple[bool, bool, bool]:
    """A view's marks for a characteristic on the features ``names`` whose frame names the datum features
    ``datums``, in the order they rank: each feature shown (``shows``), each clear (``clear``), each datum where its
    indicator could stand in the same view (``_datum_seen``). A datum whose indicator the orthographic views don't
    hold, one only a section draws, is None and fails the third. With no datum, every view has the third."""
    own = [features[name] for name in names if name in features]
    return (
        bool(own) and len(own) == len(names) and all(shows(view, f) for f in own),
        bool(own) and len(own) == len(names) and all(clear(view, f) for f in own),
        all(name is not None and name in features and _datum_seen(view, features[name]) for name in datums),
    )


def ranked(
    views: dict[str, View], names: Sequence[str], datums: Sequence[str | None], features: dict[str, Feature]
) -> dict[str, View]:
    """``views`` with the best scoring first (``view_score``); ties keep their record order, so the earlier view
    wins. The placer tries a characteristic's views in this order. It credits nothing: the checks read the painted
    list alone."""
    order = sorted(
        views, key=lambda key: [not mark for mark in view_score(views[key], names, datums, features)]
    )
    return {key: views[key] for key in order}


# --- the automatic placer -----------------------------------------------------------------------------------------


def sheet_direction(view: View, normal: tuple[float, float, float]) -> str | None:
    """The side of the view a plane's outward normal points to on the sheet, or None when it points elsewhere."""
    x, y = dot(normal, view.plan.right), -dot(normal, view.plan.up)
    for side, unit in OUTWARD.items():
        if abs(x - unit.x) <= 1e-9 and abs(y - unit.y) <= 1e-9:
            return side
    return None


def _sides(view: View, views: Sequence[View], choices: Sequence[str]) -> list[str]:
    """``choices`` with the side that has the most room to the next view first, then in ``SIDES`` order."""

    def room(side: str) -> float:
        out = OUTWARD[side]
        here = view.box
        gaps = []
        for other in views:
            if other is view:
                continue
            box = other.box
            across = (
                box.x0 < here.x1 and here.x0 < box.x1 if out.x == 0 else box.y0 < here.y1 and here.y0 < box.y1
            )
            ahead = {
                "above": here.y0 - box.y1,
                "below": box.y0 - here.y1,
                "left": here.x0 - box.x1,
                "right": box.x0 - here.x1,
            }[side]
            if across and ahead >= 0:
                gaps.append(ahead)
        return min(gaps, default=math.inf)

    return sorted(choices, key=lambda side: (-room(side), SIDES.index(side)))


def _measured_side(view: View, dimension: Dimension, features: dict[str, Feature]) -> tuple[str, ...] | None:
    """The sides a linear dimension can go on in ``view``: above and below for one along the sheet's x, left and
    right for one along its y, or None when the view doesn't show it."""
    normal = None
    for name in dimension.features:
        feature = features[name]
        if isinstance(feature, PlaneFeature):
            if not edge_on(view, feature):
                return None
            normal = feature.normal
        elif not along_view(view, feature):
            return None
    side = sheet_direction(view, normal) if normal is not None else None
    if side is None:
        return None
    return ("above", "below") if side in {"left", "right"} else ("left", "right")


def _slant_outwards(view: View, dimension: Dimension, features: dict[str, Feature]) -> tuple[Point, ...]:
    """The two ways a dimension between planes can stand off ``view`` when the view sees every plane edge-on but
    draws their normal at a slant: along the planes' edges, each way; none when it doesn't."""
    planes = [features[name] for name in dimension.features]
    if not planes or not all(isinstance(p, PlaneFeature) and edge_on(view, p) for p in planes):
        return ()
    first = planes[0]
    assert isinstance(first, PlaneFeature)
    normal = first.normal
    across = Point(dot(normal, view.plan.right), -dot(normal, view.plan.up))
    if sheet_direction(view, normal) is not None or across.length() < 1 - 1e-9:
        return ()
    edge = Point(-across.y, across.x).unit()
    return (edge, edge.scaled(-1)) if edge.y <= 0 else (edge.scaled(-1), edge)


def carries(view: View, dimension: Dimension, features: dict[str, Feature]) -> bool:
    """Whether ``view`` can hold a linear dimension: it sees each of its planes edge-on and each of its axes
    end-on, square to the sheet or at a slant; for a length of a bore or shaft, it proves the feature's own wall
    from end to end (``length_ends``)."""
    axis = axis_length(dimension, features)
    if axis is not None:
        return bool(length_ends(view, axis))
    return _measured_side(view, dimension, features) is not None or bool(
        _slant_outwards(view, dimension, features)
    )


def _linear_places(
    dimension: Dimension, views: dict[str, View], features: dict[str, Feature]
) -> Iterator[Place]:
    axis = axis_length(dimension, features)
    if axis is not None:
        return _length_places(axis, views)
    return _plane_places(dimension, views, features)


def _plane_places(
    dimension: Dimension, views: dict[str, View], features: dict[str, Feature]
) -> Iterator[Place]:
    for view in views.values():
        sides = _measured_side(view, dimension, features)
        if sides is None:
            for outward in _slant_outwards(view, dimension, features):
                for tier in TIERS:
                    yield AlignedPlace(view.plan.id, outward, tier)
            continue
        for side in _sides(view, list(views.values()), sides):
            for tier in TIERS:
                yield LinearPlace(view.plan.id, side, tier)


def leader_targets(annotations: Annotations) -> set[str]:
    """The features an ordinary view's diameter or radius leader ends on: a detail's are in detail_layout."""
    return {
        d.features[0] for d in annotations.dimensions if d.detail is None and d.operation in LEADER_OPERATIONS
    }


def rim_angles(view: View, feature: AxisFeature) -> list[float]:
    """The leader angles, in placing order, whose tip on the feature's circle the view draws on the feature's own
    rim (``View.rims``): none when the view doesn't look along the axis."""
    if not along_view(view, feature):
        return []
    return [angle for angle in LEADER_ANGLES if (feature.id, angle) in view.rims]


def sees_rim(view: View, feature: AxisFeature) -> bool:
    """Whether the view sees the feature's own rim at the tip of some leader angle."""
    return bool(rim_angles(view, feature))


def on_own_rim(view: View, feature: AxisFeature, tip: Point) -> bool:
    """Whether a leader's tip on the feature's circle is where the view sees the feature's own rim: at the tip of a
    leader angle where the part has the feature's face and a ray found its rim exposed. Elsewhere on the circle the
    drawn edge may be another feature's rim, over the feature's hidden one or where it has none, so a tip there
    reaches nothing."""
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    return any(
        (centre + leader_direction(angle).scaled(radius) - tip).length() <= ON_GEOMETRY_MM
        for angle in rim_angles(view, feature)
    )


def _leader_places(feature: AxisFeature, views: dict[str, View]) -> Iterator[Place]:
    for view in views.values():
        angles = rim_angles(view, feature)
        for length in LEADER_LENGTHS:
            for angle in angles:
                yield LeaderPlace(view.plan.id, angle, length)


# --- a diameter across the outline in a section ----------------------------------------------------------------


def _sheet_axis(view: View, feature: AxisFeature) -> Point:
    """The feature's axis direction drawn on the sheet."""
    d = feature.direction
    return Point(dot(d, view.plan.right), -dot(d, view.plan.up))


ACROSS_MIN_RADIUS_MM = 2 * ON_GEOMETRY_MM
"""The least sheet radius a diameter across the outline is drawn at: below it the two lines of its wall lie within two
tolerances of each other, so no check could tell one side's extension line and arrow from the other's."""
SIDE_FRACTION = 0.25
"""How far, as a share of the sheet radius, a wall segment may lie off its side's line and still be on it."""


def wall_sides(view: View, feature: AxisFeature) -> tuple[list[Segment], list[Segment]] | None:
    """The feature's own wall in a section on each side of its axis: the segments of ``View.walls`` that run along
    the axis at the feature's radius from it on the sheet, one side and then the other. Each segment is given the
    side its signed offset from the axis lies on, before it is matched to that side's line within a tolerance
    smaller than the radius, so one segment never counts for both. None unless the view draws the axis square to the
    sheet's x or y, the sheet radius is at least ``ACROSS_MIN_RADIUS_MM``, and its own wall stands on both sides, so
    the two lines a diameter across the outline joins are both the feature's, and distinct."""
    wall = view.wall(feature.id)
    radius = feature.radius * view.scale
    if not wall or sheet_direction(view, feature.direction) is None or radius < ACROSS_MIN_RADIUS_MM:
        return None
    axis = _sheet_axis(view, feature)
    across, centre = Point(-axis.y, axis.x), view.to_sheet(feature.point)
    tolerance = min(ON_GEOMETRY_MM, SIDE_FRACTION * radius)
    sides: tuple[list[Segment], list[Segment]] = ([], [])
    for segment in wall:
        offsets = [_dot(p - centre, across) for p in (segment.a, segment.b)]
        sign = 1.0 if offsets[0] > 0 else -1.0
        if all(abs(offset - sign * radius) <= tolerance for offset in offsets):
            sides[sign > 0].append(segment)
    return sides if all(sides) else None


def _wall_end(side: Sequence[Segment], outward: Point) -> Point:
    """The end of one side of the wall farthest toward ``outward``, which the extension line leaves."""
    return max((p for s in side for p in (s.a, s.b)), key=lambda p: (_dot(p, outward), p.x, p.y))


def across_dimension(
    dimension: Dimension,
    place: LinearPlace | AcrossPlace,
    view: View,
    feature: AxisFeature,
    datums: Sequence[str] = (),
) -> Layout:
    """A diameter across the outline in a section: extension lines along the axis from the ends of the feature's
    own wall on its two sides (``wall_sides``), a dimension line across them beyond the view and its value. At an
    ``AcrossPlace`` each of ``datums``, the feature's axis datum, stands in line with the dimension line (ISO 5459,
    ISO 129-1): its triangle's base on the extension line at the place's end, centred where the dimension line meets
    it, beyond the arrow, its apex and its stem running on along the dimension line, away from the other end."""
    sides = wall_sides(view, feature)
    assert sides is not None  # a place is offered only where the view proves the wall
    outward = OUTWARD[place.side]
    points = [FeaturePoint(_wall_end(side, outward), 0.0, feature.id) for side in sides]
    drawn = _linear_between(dimension, points, LinearPlace(place.view, place.side, place.tier), view)
    if isinstance(place, AcrossPlace):
        dim_line = drawn.dimensions[0].dimension_line
        assert dim_line is not None  # _linear_between paints one
        ends = (dim_line.segment.a, dim_line.segment.b)
        target, other = ends[place.end], ends[1 - place.end]
        for label in datums:
            drawn.primitives += _datum_marks(label, target, (target - other).unit(), place.stem)
    return drawn


def _across_span(view: View, feature: AxisFeature, outward: Point) -> float:
    """How far apart, on the sheet, the two ends a diameter across the outline joins lie (``across_dimension``)."""
    sides = wall_sides(view, feature)
    assert sides is not None
    a, b = (_wall_end(side, outward) for side in sides)
    return abs(_dot(b - a, _along(outward)))


def _across_places(
    dimension: Dimension, feature: AxisFeature, views: dict[str, View], datums: Sequence[str] = ()
) -> Iterator[Place]:
    """Each place of a diameter across the outline; with an axis datum, each also with the end and the stem of the
    datum's indicator, and only where the arrows stand between the extension lines, so the triangle beyond an arrow
    meets none (``arrows_inside``)."""
    for view in views.values():
        if wall_sides(view, feature) is None:
            continue
        side = sheet_direction(view, feature.direction)
        choices = ("above", "below") if side in {"above", "below"} else ("left", "right")
        for chosen in _sides(view, list(views.values()), choices):
            if not datums:
                yield from (LinearPlace(view.plan.id, chosen, tier) for tier in TIERS)
            elif arrows_inside(dimension, _across_span(view, feature, OUTWARD[chosen])):
                yield from _datum_across_places(view.plan.id, chosen)


def _datum_across_places(view: str, side: str) -> Iterator[AcrossPlace]:
    for tier in TIERS:
        for stem in DATUM_STEMS:
            yield from (AcrossPlace(view, side, tier, end, stem) for end in (1, 0))


# --- a length of one bore or shaft, between its ends, in a section -----------------------------------------------


def axis_length(dimension: Dimension, features: dict[str, Feature]) -> AxisFeature | None:
    """The bore or shaft a ``length`` is measured along, between its ends, or None for any other dimension."""
    if dimension.operation != "length" or len(dimension.features) != 1:
        return None
    feature = features[dimension.features[0]]
    return feature if isinstance(feature, AxisFeature) else None


def length_ends(view: View, feature: AxisFeature) -> list[tuple[str, tuple[Point, Point]]]:
    """Each side of the view a length of the feature can stand on, with the two points its extension lines leave: a
    side of the feature's own wall in a section (``wall_sides``) that reaches both ends of its axis, each a corner of
    one of that side's own wall segments where the end's rim (``AxisFeature.rims``) meets the cut. The extension
    lines run square to the axis, away from it, so the side names where the wall lies; each leaves its end, or the
    far end of the outline that runs on from it along its line (``outline_reach``). A view of the whole part proves
    no wall, so it gives none."""
    return [(name, reach) for name, _, reach in length_walls(view, feature)]


def length_walls(
    view: View, feature: AxisFeature
) -> list[tuple[str, tuple[Point, Point], tuple[Point, Point]]]:
    """``length_ends``, with the two ends of the wall on each side before the outline that runs on from them: the
    line an extension line lies on is the wall end's own, not the outline's, so its tolerance is spent once. An end
    lies at a corner of one of the side's own wall segments; for a length on a full-diameter basis
    (``AxisFeature.full_diameter``, the lead's ruling D10) it lies instead on one of them, a straight segment along
    the axis that holds the station resolve proved, both to 1e-6 mm in model space (``JOIN_GAP_MM`` times the view's
    scale): that circumference is no edge of the part, so no corner need mark it."""
    sides = wall_sides(view, feature)
    if sides is None:
        return []
    axis = _sheet_axis(view, feature)
    across, radius = Point(-axis.y, axis.x), feature.radius * view.scale
    rims = feature.rims or feature.ends
    exact = JOIN_GAP_MM * view.scale
    found = []
    for sign, side in zip((-1.0, 1.0), sides, strict=True):
        outward = across.scaled(sign)
        name = next((n for n, d in OUTWARD.items() if (d - outward).length() <= COLLINEAR_MM), None)
        ends = (
            view.to_sheet(rims[0]) + outward.scaled(radius),
            view.to_sheet(rims[1]) + outward.scaled(radius),
        )
        corners = [p for s in side for p in (s.a, s.b)]
        on_wall = [
            any(
                distance_to_segment(end, s) <= exact
                and all(distance_to_line(p, Segment(end, end + axis)) <= exact for p in (s.a, s.b))
                for s in side
            )
            if feature.full_diameter
            else any((p - end).length() <= ON_GEOMETRY_MM for p in corners)
            for end in ends
        ]
        if name is not None and all(on_wall):
            reach = (outline_reach(view, ends[0], outward), outline_reach(view, ends[1], outward))
            found.append((name, ends, reach))
    return found


def outline_reach(view: View, end: Point, outward: Point) -> Point:
    """Where the extension line from ``end`` toward ``outward`` leaves: ``end``, or, where a visible outline of the
    view runs on from ``end`` along that line, the outline's far end, so the outline is that part of the extension
    line (ISO 129-1 lets an outline serve as one) and no painted extension line lies on it. The outline is a chain of
    the view's visible straight edges of the part (``View.lines``), never a sampled chord of a curved one, each
    holding the point where the last ended and each lying on the line through ``end`` along ``outward``, both to
    model-space precision (``JOIN_GAP_MM`` in the model, so times the view's scale on the sheet): a connected,
    exactly collinear continuation of the wall's end. A gap, an offset, a kink or a curve anywhere stops it, so the
    extension line never moves onto another edge that only lies near the line (PR #1537 review r1 and delta
    review)."""
    exact = JOIN_GAP_MM * view.scale
    line = Segment(end, end + outward)
    on = [s for s in view.lines if all(distance_to_line(p, line) <= exact for p in (s.a, s.b))]
    here = end
    while True:
        step = next(
            (
                far
                for s in on
                for far in (s.a, s.b)
                if distance_to_segment(here, s) <= exact and _dot(far - here, outward) > exact
            ),
            None,
        )
        if step is None:
            return here
        here = step


def length_dimension(dimension: Dimension, place: LinearPlace, view: View, feature: AxisFeature) -> Layout:
    """A length of a bore or shaft in a section: extension lines square to its axis from the two ends of its own
    wall on the place's side (``length_ends``), a dimension line along the axis beyond the view and its value."""
    ends = dict(length_ends(view, feature))[place.side]  # a place is offered only where the view proves both
    return _linear_between(dimension, [FeaturePoint(end, 0.0, feature.id) for end in ends], place, view)


def _length_places(feature: AxisFeature, views: dict[str, View]) -> Iterator[Place]:
    """Each side a length can stand on, in each view; a side whose extension lines both leave the wall's own ends
    first, before one where an outline runs on from an end and the dimension could be read from the outline's far
    corner instead (PR #1537 review r1)."""
    for view in views.values():
        found = length_walls(view, feature)
        plain = [side for side, ends, reach in found if reach == ends]
        shared = [side for side, ends, reach in found if reach != ends]
        for chosen in [
            *_sides(view, list(views.values()), plain),
            *_sides(view, list(views.values()), shared),
        ]:
            for tier in TIERS:
                yield LinearPlace(view.plan.id, chosen, tier)


def _surface_places(
    feature: PlaneFeature,
    views: dict[str, View],
    offsets: Sequence[float],
    vertical_only: bool,
    half: float = 0.0,
) -> Iterator[Place]:
    for view in views.values():
        side = sheet_direction(view, feature.normal) if edge_on(view, feature) else None
        if side is None or (vertical_only and side in {"left", "right"}):
            continue
        if not mark_spans(view, feature, OUTWARD[side], half):
            continue  # no run of the section's trace holds the whole mark
        for offset in offsets:
            for at in ALONG:
                yield SurfacePlace(view.plan.id, at, side, offset)


@dataclass(frozen=True)
class Item:
    """One annotation to place: its name in a refusal, its candidate placements, and how a placement draws it."""

    key: str
    places: Callable[[], Iterator[Place]]
    draw: Callable[[Place, dict[str, View]], Layout]
    frames: tuple[str, ...] = ()
    """The ids of the frames drawn with it, which a refusal to place it names (``unplaced_findings``)."""


def _plane(features: dict[str, Feature], name: str) -> PlaneFeature:
    feature = features[name]
    if not isinstance(feature, PlaneFeature):
        raise refused(UNSUPPORTED, f"feature {name}: a plane feature is needed here")
    return feature


def _frames_on_size(
    annotations: Annotations, features: dict[str, Feature]
) -> dict[str, list[ToleranceFrame]]:
    """The frames on an axis feature's derived axis, by feature: a position, a perpendicularity or a coaxiality frame,
    each beneath that feature's diameter, with its datum letters after its zone (ISO 1101). The diameter must be
    there, on a leader or in a detail: one drawn across a section carries no frame, so a frame never goes with it
    (``section_layout.can_go_across``). ``drawing.unsupported`` names each frame with no diameter to go with. A
    runout frame controls the surface, and has its own leader to the rim (``rim_frame``)."""
    on_size: dict[str, list[ToleranceFrame]] = {}
    for frame in annotations.frames:
        if isinstance(features[frame.feature], AxisFeature) and frame.characteristic not in RUNOUT:
            on_size.setdefault(frame.feature, []).append(frame)
    sized = {d.features[0] for d in annotations.dimensions if d.operation == "diameter" and not d.across}
    findings = [
        Finding(
            UNSUPPORTED,
            f"tolerance {frame.id}: {feature} has no diameter for its {frame.characteristic} frame to go with",
        )
        for feature, frames in on_size.items()
        if feature not in sized
        for frame in frames
    ]
    if findings:
        raise DrawingRefused(findings)
    return on_size


LEADER_OPERATIONS = ("diameter", "radius")


def _drawn_with(
    frames: Sequence[ToleranceFrame], on_size: Sequence[ToleranceFrame], datums: Sequence[str]
) -> tuple[str, ...]:
    """The ids of the ``frames`` drawn with an annotation: the ``on_size`` ones beneath its diameter, and each that
    refers to a datum of ``datums``, whose indicator the annotation draws. A frame is drawn with its annotation, or
    not at all."""
    sized = {f.id for f in on_size}
    return tuple(f.id for f in frames if f.id in sized or any(d in datums for d in f.datums))


def unplaced_findings(message: str, key: str, frames: Sequence[str]) -> list[Finding]:
    """``drawing.layout_unplaced`` for the annotation ``key`` names, as ``message`` says, and for each of the
    ``frames`` drawn with it: the sheet refuses them together, so the refusal names each frame beside it."""
    return [
        Finding(LAYOUT_UNPLACED, message),
        *(
            Finding(LAYOUT_UNPLACED, f"tolerance {frame}: its frame is drawn with {key}, which has no place")
            for frame in frames
        ),
    ]


def _items(annotations: Annotations, views: dict[str, View], features: dict[str, Feature]) -> list[Item]:
    """Every annotation in placing order: diameters with their frames, radii, datums, surface frames, flags, the
    linear dimensions from the shortest, then the profile frames, which free leaders place where the rest leave
    room."""
    on_size = _frames_on_size(annotations, features)
    frames = annotations.cited or annotations.every_frame  # the section views' hold none of their own
    axis_datums: dict[str, list[str]] = {}
    for datum in annotations.datums:
        if datum.role == "axis":  # drawn on its feature's diameter, which the annotation model requires
            axis_datums.setdefault(datum.feature, []).append(datum.label)
    labelled = {d.label: d.feature for d in annotations.datums}

    def best(names: Sequence[str], cited: Sequence[ToleranceFrame] = ()) -> dict[str, View]:
        # every datum of the cited frames, None where these views hold no indicator of it
        datums = [labelled.get(label) for frame in cited for label in frame.datums]
        return ranked(views, names, datums, features)

    dimensions = [d for d in annotations.dimensions if d.detail is None]  # a detail's are in detail_layout
    leaders = [
        (d, _marks(d, on_size, axis_datums))
        for operation in LEADER_OPERATIONS
        for d in dimensions
        if d.operation == operation and not d.across
    ]
    items = [
        _diameter_item(d, features, best(d.features, marks.frames), marks, frames) for d, marks in leaders
    ]
    items += [
        _across_item(d, features, best(d.features), axis_datums, frames)
        for d in dimensions
        if d.across and _walled(d, features, views)
    ]
    items += [
        _datum_item(d.label, _plane(features, d.feature), best((d.feature,)), frames)
        for d in annotations.datums
        if d.role != "axis"
    ]
    items += [
        _surface_item(f, _plane(features, f.feature), best((f.feature,), (f,)))
        for f in annotations.frames
        if f.feature not in on_size and f.characteristic not in RUNOUT
    ]
    items += [
        _rim_item(f, features[f.feature], best((f.feature,), (f,)))
        for f in annotations.frames
        if f.characteristic in RUNOUT
    ]
    items += [
        _flag_item(flag, best((flag.feature,))) for flag in (*annotations.flags, *annotations.edge_flags)
    ]
    linear = sorted((d for d in dimensions if d.operation not in LEADER_OPERATIONS), key=lambda d: d.value)
    items += [_linear_item(d, features, best(d.features)) for d in linear]
    return items + [_profile_item(p, best((p.frame.feature,), (p.frame,))) for p in annotations.profiles]


def _walled(dimension: Dimension, features: dict[str, Feature], views: dict[str, View]) -> bool:
    """Whether one of ``views`` proves the diameter's feature's own wall: an across diameter is placed only among
    the sections, and the orthographic views' placer leaves it out."""
    feature = features[dimension.features[0]]
    return isinstance(feature, AxisFeature) and any(
        wall_sides(v, feature) is not None for v in views.values()
    )


def _across_item(
    dimension: Dimension,
    features: dict[str, Feature],
    views: dict[str, View],
    axis_datums: dict[str, list[str]],
    frames: Sequence[ToleranceFrame],
) -> Item:
    feature = features[dimension.features[0]]
    assert isinstance(feature, AxisFeature)  # _walled
    datums = axis_datums.get(feature.id, [])

    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, LinearPlace | AcrossPlace)
        return across_dimension(dimension, place, placed[place.view], feature, datums)

    return Item(
        f"dimension {dimension.id}",
        lambda: _across_places(dimension, feature, views, datums),
        draw,
        _drawn_with(frames, (), datums),
    )


def _marks(
    dimension: Dimension, on_size: dict[str, list[ToleranceFrame]], axis_datums: dict[str, list[str]]
) -> OnSize:
    """What the leader of ``dimension`` carries: a diameter's frames and axis datums, and a radius's none."""
    feature = dimension.features[0]
    if dimension.operation != "diameter":
        return OnSize()
    return OnSize(on_size.get(feature, []), axis_datums.get(feature, []))


def _diameter_item(
    dimension: Dimension,
    features: dict[str, Feature],
    views: dict[str, View],
    marks: OnSize,
    frames: Sequence[ToleranceFrame],
) -> Item:
    feature = features[dimension.features[0]]
    # the annotation model measures a diameter or radius on an axis only
    assert isinstance(feature, AxisFeature)
    with_it = _drawn_with(frames, marks.frames, marks.datums)
    if not any(sees_rim(view, feature) for view in views.values()):
        message = (
            f"dimension {dimension.id}: no view draws {feature.id}'s own rim, so no leader can end on it"
        )
        raise DrawingRefused(unplaced_findings(message, f"dimension {dimension.id}", with_it))

    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, LeaderPlace)
        return diameter_with_frames(dimension, place, placed[place.view], feature, marks)

    return Item(f"dimension {dimension.id}", lambda: _leader_places(feature, views), draw, with_it)


def _datum_item(
    label: str, feature: PlaneFeature, views: dict[str, View], frames: Sequence[ToleranceFrame]
) -> Item:
    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, SurfacePlace)
        return datum_indicator(label, place, placed[place.view], feature)

    return Item(
        f"datum {label}",
        lambda: _surface_places(feature, views, DATUM_STEMS, False, DATUM_TRIANGLE_HALF),
        draw,
        _drawn_with(frames, (), (label,)),
    )


def note_flag(flag: NoteFlag | EdgeFlag, place: FlagPlace, view: View) -> Layout:
    """A note's flag (ruling D4): the note's painted number in a square frame of ISO 7083's proportions, two
    lettering heights a side, centred at ``place`` from the point of the feature it stands by."""
    angle = math.radians(place.angle_deg)
    at = view.to_sheet(place.anchor) + Point(math.cos(angle), -math.sin(angle)).scaled(place.distance)
    s = FRAME_HEIGHT_MM
    tw, th = text_size(flag.number, TEXT_MM)
    return Layout(
        [
            Rect(
                Box(at.x - s / 2, at.y - s / 2, at.x + s / 2, at.y + s / 2),
                FRAME_LINE_MM,
                "frame",
                flag.owner,
            ),
            text_at(flag.number, TEXT_MM, Point(at.x - tw / 2, at.y - th / 2), Tag("note", flag.owner)),
        ],
        [],
        [],
    )


def _seen_places(
    seen: NoteFlag | EdgeFlag | ProfileFrame, views: dict[str, View], distances: Sequence[float]
) -> Iterator[Place]:
    """Each place by a point of a feature a view sees: in each view, at each of ``distances``, round each of up to
    ``MAX_FLAG_ANCHORS`` seen points, at each of ``FLAG_ANGLES``."""
    for view_id in (v for v in views if v in seen.views):
        anchors = seen.anchors(view_id)[:MAX_FLAG_ANCHORS]
        for distance in distances:
            for anchor in anchors:
                for angle in FLAG_ANGLES:
                    yield FlagPlace(view_id, angle, distance, anchor)


def _flag_item(flag: NoteFlag | EdgeFlag, views: dict[str, View]) -> Item:
    def places() -> Iterator[Place]:
        return _seen_places(flag, views, FLAG_DISTANCES)

    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, FlagPlace)
        return note_flag(flag, place, placed[place.view])

    return Item(flag.label, places, draw)


def surface_dot(centre: Point, owner: str) -> Polygon:
    """The filled dot a leader ends with on a surface, a polygon of ``DOT_SIDES`` round ``centre``."""
    corners = tuple(
        centre + Point(math.cos(a), math.sin(a)).scaled(DOT_MM)
        for a in (2 * math.pi * k / DOT_SIDES for k in range(DOT_SIDES))
    )
    return Polygon(corners, True, NARROW_MM, "arrow", owner)


def profile_frame(profile: ProfileFrame, place: FlagPlace, view: View) -> Layout:
    """A profile tolerance's frame on one surface (ruling D6): its own leader runs from the middle of the frame's
    near side to a point of the surface the view sees, where it ends with a dot (ISO 1101: a leader to a surface it
    controls, not to its outline)."""
    angle = math.radians(place.angle_deg)
    u = Point(math.cos(angle), -math.sin(angle))
    tip = view.to_sheet(place.anchor)
    at = tip + u.scaled(place.distance)
    frame = profile.frame
    width = frame_width(frame)
    x0 = at.x if u.x >= 0 else at.x - width
    box, prims = tolerance_frame(frame, Point(x0, at.y - FRAME_HEIGHT_MM / 2))
    leader = line(at, tip, NARROW_MM, Tag("leader", frame.id))
    prims += [leader, surface_dot(tip, frame.id)]
    return Layout(prims, [], [])


def _profile_item(profile: ProfileFrame, views: dict[str, View]) -> Item:
    def places() -> Iterator[Place]:
        return _seen_places(profile, views, PROFILE_DISTANCES)

    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, FlagPlace)
        return profile_frame(profile, place, placed[place.view])

    return Item(f"tolerance {profile.tolerance}: frame on {profile.frame.feature}", places, draw)


def _surface_item(frame: ToleranceFrame, feature: PlaneFeature, views: dict[str, View]) -> Item:
    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, SurfacePlace)
        return surface_frame(frame, place, placed[place.view], feature)

    return Item(f"tolerance {frame.id}", lambda: _surface_places(feature, views, FRAME_OFFSETS, True), draw)


def _rim_item(frame: ToleranceFrame, feature: Feature, views: dict[str, View]) -> Item:
    # the annotation model's zone rule puts a runout frame on an axis feature only
    assert isinstance(feature, AxisFeature)
    if not any(sees_rim(view, feature) for view in views.values()):
        message = f"tolerance {frame.id}: no view draws {feature.id}'s own rim, so no leader can end on it"
        raise refused(LAYOUT_UNPLACED, message)

    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, LeaderPlace)
        return rim_frame(frame, place, placed[place.view], feature)

    return Item(f"tolerance {frame.id}", lambda: _leader_places(feature, views), draw)


def _linear_item(dimension: Dimension, features: dict[str, Feature], views: dict[str, View]) -> Item:
    def draw(place: Place, placed: dict[str, View]) -> Layout:
        assert isinstance(place, LinearPlace | AlignedPlace)
        return linear_dimension(dimension, place, placed[place.view], features)

    return Item(f"dimension {dimension.id}", lambda: _linear_places(dimension, views, features), draw)


@dataclass
class _Board:
    """What is placed so far, against which the placer tests a candidate."""

    views: dict[str, View]
    features: dict[str, Feature]
    primitives: list[Primitive]
    strokes: lint.Painted
    geometry: list[Segment]

    def clashes(self, part: Layout) -> bool:
        """Whether ``part`` adds an overlap, a dimension line along another, or an extension line or a leader that
        fails its own check."""
        own_solids, new_lines = lint.solids(part.primitives), lint.lines(part.primitives)
        new_solids = [replace(p, box=p.box.grown(CLEARANCE_MM)) for p in own_solids]
        old_solids, old_lines = lint.solids(self.primitives), lint.lines(self.primitives)
        found = lint.box_findings(own_solids, [], new_lines)
        found += [f for solid in new_solids for f in lint.geometry_findings(solid, self.strokes)]
        found += [f for solid in new_solids for f in lint.crossed_findings(solid, old_lines)]
        found += lint.pair_findings(new_solids, old_solids)
        found += [f for solid in new_solids for f in lint.filled_findings(solid, lint.fills(self.primitives))]
        found += [f for solid in old_solids for f in lint.crossed_findings(solid, new_lines)]
        found += lint.dimension_line_findings(new_lines, self.geometry)
        return bool(found) or _along_another(new_lines, old_lines) or bool(self._own_findings(part))

    def _own_findings(self, part: Layout) -> list[Finding]:
        """The candidate's own lines checked against its own primitives and the centre lines, which an extension
        line from a located arc's centre continues."""
        centres = [p for p in self.primitives if p.role == "centre"]
        own = [
            f
            for d in part.dimensions
            if d.dimension_line
            for f in extension_findings(d, self.views[d.view], [*part.primitives, *centres])
        ]
        own += [
            Finding(LAYOUT_UNPLACED, f"dimension {d.id}: its leader ends on no edge the view draws")
            for d in part.dimensions
            if d.shoulder is not None and not self._tip_drawn(d.id, d.view, d.features[0], part.primitives)
        ]
        return own + [f for p in part.frames if not p.of_size for f in self._frame_leader(p, part.primitives)]

    def _frame_leader(self, frame: PlacedFrame, painted: Sequence[Primitive]) -> list[Finding]:
        """A surface frame's own leader checked: on an axis feature's rim for a runout frame, else on the plane."""
        if not isinstance(self.features[frame.feature], AxisFeature):
            return leader_findings(frame, self.views[frame.view], painted)
        if len(leaders(painted, frame.id)) == 1 and self._tip_drawn(
            frame.id, frame.view, frame.feature, painted
        ):
            return []
        return [Finding(LAYOUT_UNPLACED, f"tolerance {frame.id}: its leader ends on no rim the view draws")]

    def _tip_drawn(self, owner: str, view_id: str, feature_id: str, painted: Sequence[Primitive]) -> bool:
        view, feature = self.views[view_id], self.features[feature_id]
        assert isinstance(feature, AxisFeature)
        centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
        tip = leader_tip(painted, owner, centre, radius, view)
        return tip is not None and on_own_rim(view, feature, tip)


def _along_another(new: Sequence[Line], old: Sequence[Line]) -> bool:
    """Whether a new dimension line runs along a placed one."""
    return any(
        collinear_overlap(a.segment, b.segment) > COLLINEAR_MM
        for a in new
        if a.role == "dimension"
        for b in old
        if b.role == "dimension"
    )


def place(
    annotations: Annotations,
    views: dict[str, View],
    features: dict[str, Feature],
    strokes: Sequence[lint.Stroke] = (),
    fixed: Sequence[Primitive] = (),
) -> list[Place]:
    """The first placement of each annotation, in placing order, that clashes with nothing placed before it, with
    ``strokes`` painted beside the views' edges, such as a detail's circle, nor with the ``fixed`` primitives, which
    are already painted, such as a section's cutting-plane marks. ``DrawingRefused`` with
    ``drawing.layout_unplaced`` names every annotation that has none, the first first, in one pass (bead
    bhn-jgkqe): each one that has none is left off the board, and the rest are still placed."""
    centre = [*_centre_lines(views, features, annotations), *fixed]
    painted = lint.strokes(views.values()) + list(strokes)
    board = _Board(views, features, centre, lint.Painted(painted), _geometry(views) + [s for s, _ in strokes])
    chosen: list[Place] = []
    unplaced: list[Item] = []
    for item in _items(annotations, views, features):
        for candidate in item.places():
            part = item.draw(candidate, views)
            if not board.clashes(part):
                board.primitives += part.primitives
                chosen.append(candidate)
                break
        else:
            unplaced.append(item)
    if unplaced:
        raise Unplaced(
            unplaced[0].key, unplaced[0].frames, [(each.key, each.frames) for each in unplaced[1:]]
        )
    return chosen


class Unplaced(DrawingRefused):
    """``drawing.layout_unplaced`` for the annotation ``key`` names, as ``place`` refuses it, and for each of its
    ``frames`` (``unplaced_findings``), then the same for each of the ``others`` that have no place either."""

    def __init__(
        self, key: str, frames: Sequence[str] = (), others: Sequence[tuple[str, Sequence[str]]] = ()
    ) -> None:
        self.key = key
        self.keys = (key, *(each for each, _ in others))
        found = [
            finding
            for each, drawn in ((key, frames), *others)
            for finding in unplaced_findings(
                f"{each}: no placement on its views passes the overlap lint", each, drawn
            )
        ]
        super().__init__(found)


def lay_out(
    annotations: Annotations, views: dict[str, View], features: dict[str, Feature], chosen: Sequence[Place]
) -> Layout:
    """Every annotation drawn at its chosen placement, after the centre lines of each axis feature."""
    out = Layout(_centre_lines(views, features, annotations), [], [])
    for item, candidate in zip(_items(annotations, views, features), chosen, strict=True):
        out.extend(item.draw(candidate, views))
    return out


def _centre_lines(
    views: dict[str, View], features: dict[str, Feature], annotations: Annotations
) -> list[Primitive]:
    """The centre lines of each axis feature ``centred`` names: a feature of size, or an arc whose centre a radius
    locates, not a fillet's round."""
    sized = centred(annotations)
    return [
        p
        for view in views.values()
        for name, feature in sorted(features.items())
        if isinstance(feature, AxisFeature) and name in sized and keeps_axis(view, feature)
        for p in centre_lines(view, feature)
    ]


def keeps_axis(view: View, feature: AxisFeature) -> bool:
    """Whether ``view`` may draw the feature's centre lines: a view of the whole part always, a section only where
    its kept side proves the feature's own wall on both sides of the axis (``wall_sides``). A section whose cut
    discards the bore, or meets it only on a chord, draws no axis of it."""
    return view.traces is None or wall_sides(view, feature) is not None


def _geometry(views: dict[str, View]) -> list[Segment]:
    return [s for view in views.values() for s in (*view.visible, *view.hidden)]
