# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Annotation layout on placed views: ISO 129-1 linear dimensions, a diameter on a leader with its ISO 1101
tolerance frame beneath, ISO 5459 datum feature indicators, centre lines. Each result is painted primitives plus
the placed record the checks read."""

from __future__ import annotations

import math
from dataclasses import dataclass

from drawing_layer.annotations import Annotations, Dimension, ToleranceFrame
from drawing_layer.bracket import AxisFeature, Feature, LeaderHint, LinearHint, PlaneFeature, SurfaceHint
from drawing_layer.geometry import Box, Point
from drawing_layer.primitives import (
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
from drawing_layer.views import View

TEXT_MM = 3.5  # ISO 3098 lettering of the 0.5 line group
NARROW_MM, FRAME_LINE_MM = 0.25, 0.35
ARROW_LENGTH, ARROW_HALF_WIDTH = 3.0, 0.8  # a closed filled 30-degree arrowhead (ISO 129-1)
EXTENSION_GAP_MM, EXTENSION_OVERSHOOT_MM = 1.0, 2.0
TEXT_GAP_MM = 0.8  # between a dimension line and its value
FIRST_OFFSET_MM, TIER_STEP_MM = 10.0, 8.0
BASIC_PAD_MM = 0.6
FRAME_HEIGHT_MM = 2 * TEXT_MM  # ISO 1101: a frame compartment is twice the lettering height
CELL_PAD_MM = 1.0
DATUM_TRIANGLE_HALF, DATUM_TRIANGLE_HEIGHT, DATUM_STEM = 1.75, 3.0, 3.0
CENTRE_OVERSHOOT_MM = 2.0

OUTWARD = {"above": Point(0, -1), "below": Point(0, 1), "left": Point(-1, 0), "right": Point(1, 0)}


class LayoutRefused(Exception):
    pass


@dataclass
class Layout:
    primitives: list[Primitive]
    dimensions: list[PlacedDimension]
    frames: list[PlacedFrame]


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def _dot3(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _arrow(tip: Point, pointing: Point, owner: str) -> Polygon:
    """A filled arrowhead with its tip at `tip`, pointing along the unit vector `pointing`."""
    back = tip - pointing.scaled(ARROW_LENGTH)
    side = Point(-pointing.y, pointing.x).scaled(ARROW_HALF_WIDTH)
    return Polygon((tip, back + side, back - side), True, NARROW_MM, "arrow", owner)


def edge_points(view: View, feature: PlaneFeature, outward: Point) -> list[Point]:
    """The plane's projected corners on its edge nearest `outward`; the plane must be seen edge-on."""
    if abs(_dot3(feature.normal, view.plan.direction)) > 1e-9:
        raise LayoutRefused(f"feature {feature.id} is not seen edge-on in view {view.plan.id}")
    points = [view.to_sheet(v) for v in feature.vertices]
    far = max(_dot(p, outward) for p in points)
    return sorted((p for p in points if _dot(p, outward) > far - 1e-6), key=lambda p: (p.x, p.y))


def _axis_centre(view: View, feature: AxisFeature) -> Point:
    if abs(abs(_dot3(feature.direction, view.plan.direction)) - 1) > 1e-9:
        raise LayoutRefused(f"feature {feature.id}: its axis is not along view {view.plan.id}")
    return view.to_sheet(feature.point)


def _feature_point(view: View, feature: Feature, outward: Point) -> FeaturePoint:
    if isinstance(feature, AxisFeature):
        return FeaturePoint(_axis_centre(view, feature), feature.radius * view.scale)
    return FeaturePoint(edge_points(view, feature, outward)[0], 0.0)


def _extension(fp: FeaturePoint, outward: Point, at: float, owner: str) -> Line:
    start = fp.point + outward.scaled(fp.radius + EXTENSION_GAP_MM)
    reach = at + EXTENSION_OVERSHOOT_MM - _dot(start, outward)
    return line(start, start + outward.scaled(reach), NARROW_MM, Tag("extension", owner))


def _value_text(dimension: Dimension, middle: Point, horizontal: bool) -> tuple[Text, list[Primitive]]:
    """The value above a horizontal dimension line, or left of a vertical one reading from the right; `middle` is
    the middle of the dimension line."""
    pad = BASIC_PAD_MM if dimension.basic else 0.0
    w, h = text_size(dimension.text, TEXT_MM)
    if horizontal:
        corner = Point(middle.x - w / 2, middle.y - TEXT_GAP_MM - pad - h)
    else:
        corner = Point(middle.x - TEXT_GAP_MM - pad - h, middle.y - w / 2)
    text = text_at(dimension.text, TEXT_MM, corner, Tag("value", dimension.id), rotated=not horizontal)
    extra: list[Primitive] = []
    if dimension.basic:
        extra.append(Rect(text.box.grown(pad), NARROW_MM, "basic", dimension.id))
    return text, extra


def linear_dimension(
    dimension: Dimension, hint: LinearHint, view: View, features: dict[str, Feature]
) -> Layout:
    outward = OUTWARD[hint.side]
    points = [_feature_point(view, features[f], outward) for f in dimension.features]
    corners = [Point(view.box.x0, view.box.y0), Point(view.box.x1, view.box.y1)]
    at = max(_dot(c, outward) for c in corners) + FIRST_OFFSET_MM + (hint.tier - 1) * TIER_STEP_MM
    extensions = [_extension(fp, outward, at, dimension.id) for fp in points]
    along = Point(abs(outward.y), abs(outward.x))
    ends = sorted(
        (fp.point + outward.scaled(at - _dot(fp.point, outward)) for fp in points),
        key=lambda p: _dot(p, along),
    )
    span = _dot(ends[1] - ends[0], along)
    prims: list[Primitive] = list(extensions)
    if span >= 2 * ARROW_LENGTH + 1.0:
        dim_line = line(ends[0], ends[1], NARROW_MM, Tag("dimension", dimension.id))
        prims += [_arrow(ends[0], along.scaled(-1), dimension.id), _arrow(ends[1], along, dimension.id)]
    else:  # arrows outside, pointing in
        reach = along.scaled(ARROW_LENGTH + 2.0)
        dim_line = line(ends[0] - reach, ends[1] + reach, NARROW_MM, Tag("dimension", dimension.id))
        prims += [_arrow(ends[0], along, dimension.id), _arrow(ends[1], along.scaled(-1), dimension.id)]
    middle = (ends[0] + ends[1]).scaled(0.5)
    text, extra = _value_text(dimension, middle, outward.x == 0)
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


def _cell_texts(frame: ToleranceFrame) -> list[str]:
    return [frame.zone, *frame.datums]


def frame_width(frame: ToleranceFrame) -> float:
    cells = [max(FRAME_HEIGHT_MM, text_size(t, TEXT_MM)[0] + 2 * CELL_PAD_MM) for t in _cell_texts(frame)]
    return FRAME_HEIGHT_MM + sum(cells)


def _symbol(characteristic: str, cell: Box, owner: str) -> list[Primitive]:
    s, x, y = cell.width, cell.x0, cell.y0
    if characteristic == "position":
        centre = Point(x + s / 2, y + s / 2)
        arm = 0.42 * s
        return [
            Circle(centre, 0.28 * s, NARROW_MM, "symbol", owner),
            line(centre - Point(arm, 0), centre + Point(arm, 0), NARROW_MM, Tag("symbol", owner)),
            line(centre - Point(0, arm), centre + Point(0, arm), NARROW_MM, Tag("symbol", owner)),
        ]
    if characteristic == "flatness":
        corners = ((0.15, 0.65), (0.7, 0.65), (0.85, 0.35), (0.3, 0.35))
        return [
            Polygon(tuple(Point(x + a * s, y + b * s) for a, b in corners), False, NARROW_MM, "symbol", owner)
        ]
    raise LayoutRefused(f"tolerance {owner}: no vector symbol for {characteristic} in the spike")


def tolerance_frame(frame: ToleranceFrame, corner: Point) -> tuple[Box, list[Primitive]]:
    """The frame with its top-left corner at `corner`: the symbol, the zone, then each datum."""
    h = FRAME_HEIGHT_MM
    box = Box(corner.x, corner.y, corner.x + frame_width(frame), corner.y + h)
    prims: list[Primitive] = [Rect(box, FRAME_LINE_MM, "frame", frame.id)]
    prims += _symbol(frame.characteristic, Box(corner.x, corner.y, corner.x + h, corner.y + h), frame.id)
    x = corner.x + h
    for value in _cell_texts(frame):
        prims.append(line(Point(x, corner.y), Point(x, corner.y + h), FRAME_LINE_MM, Tag("frame", frame.id)))
        w = max(h, text_size(value, TEXT_MM)[0] + 2 * CELL_PAD_MM)
        tw, th = text_size(value, TEXT_MM)
        prims.append(
            text_at(value, TEXT_MM, Point(x + (w - tw) / 2, corner.y + (h - th) / 2), Tag("value", frame.id))
        )
        x += w
    return box, prims


def diameter_with_frames(
    dimension: Dimension, hint: LeaderHint, view: View, feature: AxisFeature, frames
) -> Layout:
    """A diameter on a leader to the circle, with each frame of the feature directly beneath the value and above the
    shoulder (ISO 1101: the frame goes with the size dimension of the feature it controls)."""
    centre, radius = _axis_centre(view, feature), feature.radius * view.scale
    angle = math.radians(hint.angle_deg)
    u = Point(math.cos(angle), -math.sin(angle))
    tip, knee = centre + u.scaled(radius), centre + u.scaled(radius + hint.length)
    w, h = text_size(dimension.text, TEXT_MM)
    widths = [frame_width(f) for f in frames]
    x0 = knee.x + 0.5
    shoulder = line(knee, Point(x0 + max([w, *widths]) + 0.5, knee.y), NARROW_MM, Tag("leader", dimension.id))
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
    placed = PlacedDimension(
        dimension.id, dimension.operation, dimension.features, view.plan.id, text, (), (), None, shoulder
    )
    return Layout(prims, [placed], placed_frames)


def _surface_target(view: View, feature: PlaneFeature, hint: SurfaceHint) -> tuple[Point, Point]:
    outward = OUTWARD[hint.side]
    edge = edge_points(view, feature, outward)
    first, last = edge[0], edge[-1]
    return first + (last - first).scaled(hint.at), outward


def surface_frame(frame: ToleranceFrame, hint: SurfaceHint, view: View, feature: PlaneFeature) -> Layout:
    """A frame on a surface: a leader from the frame ends with its arrow on the surface's edge."""
    target, outward = _surface_target(view, feature, hint)
    if outward.x != 0:
        raise LayoutRefused(f"tolerance {frame.id}: the spike hangs a surface frame above or below its edge")
    near = target + outward.scaled(hint.offset)
    corner = Point(target.x - FRAME_HEIGHT_MM / 2, near.y if outward.y > 0 else near.y - FRAME_HEIGHT_MM)
    box, prims = tolerance_frame(frame, corner)
    leader = line(near, target, NARROW_MM, Tag("leader", frame.id))
    prims += [leader, _arrow(target, outward.scaled(-1), frame.id)]
    placed = PlacedFrame(frame.id, frame.feature, False, view.plan.id, box, None, leader)
    return Layout(prims, [], [placed])


def datum_indicator(label: str, hint: SurfaceHint, view: View, feature: PlaneFeature) -> Layout:
    """ISO 5459: a filled triangle on the edge, a stem, and the label in a square frame."""
    target, outward = _surface_target(view, feature, hint)
    across = Point(-outward.y, outward.x)
    apex = target + outward.scaled(DATUM_TRIANGLE_HEIGHT)
    near = apex + outward.scaled(DATUM_STEM)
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
    return Layout(prims, [], [])


def centre_lines(view: View, feature: AxisFeature) -> list[Primitive]:
    """Chain lines through a hole: crossed where the axis points at the viewer, along the axis otherwise."""
    owner = f"centre_{feature.id}"
    tag = Tag("centre", owner)
    if abs(abs(_dot3(feature.direction, view.plan.direction)) - 1) < 1e-9:
        centre = view.to_sheet(feature.point)
        arm = feature.radius * view.scale + CENTRE_OVERSHOOT_MM
        return [
            line(centre - Point(arm, 0), centre + Point(arm, 0), NARROW_MM, tag, "chain"),
            line(centre - Point(0, arm), centre + Point(0, arm), NARROW_MM, tag, "chain"),
        ]
    a, b = (view.to_sheet(end) for end in feature.ends)
    reach = (b - a).unit().scaled(CENTRE_OVERSHOOT_MM)
    return [line(a - reach, b + reach, NARROW_MM, tag, "chain")]


def lay_out(annotations: Annotations, views: dict[str, View], features: dict[str, Feature], hints) -> Layout:
    """Every annotation of the record, on the view its hint names; an annotation without a hint is refused."""
    dimension_hints, datum_hints, frame_hints = hints
    out = Layout([], [], [])
    for view in views.values():
        for feature in features.values():
            if isinstance(feature, AxisFeature):
                out.primitives += centre_lines(view, feature)
    on_size: dict[str, list[ToleranceFrame]] = {}
    for frame in annotations.frames:
        on_size.setdefault(frame.feature, []).append(frame)
    for part in _dimension_layouts(annotations, views, features, dimension_hints, on_size):
        _extend(out, part)
    for part in _surface_layouts(annotations, views, features, datum_hints, frame_hints):
        _extend(out, part)
    attached = {f.id for f in out.frames}
    for frame in annotations.frames:
        if frame.id not in attached:
            raise LayoutRefused(f"tolerance {frame.id}: its feature has no size dimension to go with")
    return out


def _surface_layouts(annotations, views, features, datum_hints, frame_hints):
    for frame in annotations.frames:
        if not isinstance(features[frame.feature], AxisFeature):
            hint = _hint(frame_hints, frame.id)
            yield surface_frame(frame, hint, views[hint.view], _plane(features, frame.feature))
    for datum in annotations.datums:
        hint = _hint(datum_hints, datum.label)
        yield datum_indicator(datum.label, hint, views[hint.view], _plane(features, datum.feature))


def _dimension_layouts(annotations, views, features, dimension_hints, on_size):
    for dimension in annotations.dimensions:
        hint = _hint(dimension_hints, dimension.id)
        view = views[hint.view]
        if isinstance(hint, LeaderHint):
            feature = features[dimension.features[0]]
            if not isinstance(feature, AxisFeature):
                raise LayoutRefused(f"dimension {dimension.id}: a leader diameter needs an axis feature")
            yield diameter_with_frames(dimension, hint, view, feature, on_size.get(feature.id, []))
        else:
            yield linear_dimension(dimension, hint, view, features)


def _hint(hints: dict, key: str):
    if key not in hints:
        raise LayoutRefused(f"{key}: the spike has no layout hint for it")
    return hints[key]


def _plane(features: dict[str, Feature], name: str) -> PlaneFeature:
    feature = features[name]
    if not isinstance(feature, PlaneFeature):
        raise LayoutRefused(f"feature {name}: a plane feature is needed here")
    return feature


def _extend(out: Layout, part: Layout) -> None:
    out.primitives += part.primitives
    out.dimensions += part.dimensions
    out.frames += part.frames
