# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The extension-line check of one dimension and the leader check of one frame on a surface, read from painted
segments (ADR-0029 decision 4; design-v8.7 §10 Part sheets; ported from
``research/drawing-layer/drawing_layer/checks.py``). The sheet's checks run them on every dimension and frame, and the
placer on each candidate.

Each extension line leaves its feature with a 1 mm gap, square to the dimension line, runs across the painted
dimension line, ends 2 mm past it, and doesn't lie on the part outline. The lines checked are the painted ones that
the dimension owns; the placed record says only where its features are. A frame on a surface ends its own leader on
the surface's edge, never inside a hole. A diameter's or a radius's leader ends on the feature's circle where the
view draws that circle: on a drawn edge that runs along the circle, both its ends and its middle on it, not on
another edge that only crosses or touches it there. Each gap and overshoot is held to ±0.1 mm."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_kernel.drawing.findings import Finding
from benchhand_kernel.drawing.geometry import Point, Segment, collinear_overlap, distance_to_segment
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import FeaturePoint, Line, PlacedDimension, PlacedFrame, Primitive

EXTENSION_GAP_MM, EXTENSION_OVERSHOOT_MM = 1.0, 2.0
ON_GEOMETRY_MM = 0.01  # the sampled edges are within 0.005 mm of the exact curve
EXTENSION_TOLERANCE_MM = 0.1  # "about 1 mm" and "about 2 mm" are held to 0.1 mm


def unit(segment: Segment) -> Point:
    return (segment.b - segment.a).unit()


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def on_view(point: Point, radius: float, view: View) -> bool:
    """Whether ``point`` lies on an edge of ``view``, or, with a radius, is the centre of one of its circles or of an
    arc it draws, such as a groove's whose centre a radius locates."""
    if radius == 0:
        return any(distance_to_segment(point, s) <= ON_GEOMETRY_MM for s in (*view.visible, *view.hidden))
    circle = any(
        (point - centre).length() <= ON_GEOMETRY_MM and abs(r - radius) <= ON_GEOMETRY_MM
        for centre, r in view.circles
    )
    return circle or any(_along_circle(s, point, radius) for s in view.visible)


def _meets(extension: Segment, dimension_line: Segment) -> bool:
    """Whether the extension line's run crosses the painted dimension line, not only the line that it lies on."""
    u = unit(extension)
    crossing = extension.a + u.scaled(_dot(dimension_line.a - extension.a, u))
    return distance_to_segment(crossing, dimension_line) <= ON_GEOMETRY_MM


def _one_line(name: str, fp: FeaturePoint, extension: Segment, level: Segment, view: View) -> list[Finding]:
    fp_point, fp_radius = fp.point, fp.radius
    findings = []
    if not _meets(extension, level):
        findings.append(
            Finding("extension.off_dimension", f"{name}: an extension line misses the dimension line")
        )
    u, along = unit(extension), unit(level)
    offset = extension.a - fp_point
    sideways = abs(offset.x * u.y - offset.y * u.x)
    gap = _dot(offset, u) - fp_radius
    overshoot = _dot(extension.b - level.a, u)
    if abs(_dot(u, along)) > 1e-6:
        findings.append(
            Finding("extension.angle", f"{name}: an extension line is not square to the dimension line")
        )
    if not on_view(fp_point, fp_radius, view) or sideways > ON_GEOMETRY_MM:
        findings.append(
            Finding("extension.detached", f"{name}: an extension line does not start at its feature")
        )
    if abs(gap - EXTENSION_GAP_MM) > EXTENSION_TOLERANCE_MM:
        findings.append(
            Finding("extension.gap", f"{name}: the gap from the feature is {gap:.2f} mm, not 1 mm")
        )
    if abs(overshoot - EXTENSION_OVERSHOOT_MM) > EXTENSION_TOLERANCE_MM:
        message = f"{name}: the extension line passes the dimension line by {overshoot:.2f} mm, not 2 mm"
        findings.append(Finding("extension.overshoot", message))
    if any(collinear_overlap(extension, s) > 0.05 for s in view.visible):
        findings.append(
            Finding("extension.on_outline", f"{name}: an extension line lies on the part outline")
        )
    return findings


def owned(painted: Sequence[Primitive], owner: str, role: str) -> list[Line]:
    return [p for p in painted if isinstance(p, Line) and p.role == role and p.owner == owner]


def _paired(points: Sequence[FeaturePoint], lines: Sequence[Line]) -> list[tuple[FeaturePoint, Line]]:
    """Each feature point with the painted extension line that starts nearest it, each line taken once."""
    left, pairs = list(lines), []
    for fp in points:
        nearest = min(left, key=lambda each: abs((each.segment.a - fp.point).length() - fp.radius))
        left.remove(nearest)
        pairs.append((fp, nearest))
    return pairs


def extension_findings(dimension: PlacedDimension, view: View, painted: Sequence[Primitive]) -> list[Finding]:
    """The findings of one linear dimension's painted extension lines against its painted dimension line. A
    dimension with no painted dimension line has none here: the reconciliation finds it missing."""
    name = f"dimension {dimension.id}"
    levels = owned(painted, dimension.id, "dimension")
    if dimension.dimension_line is None or len(levels) != 1:
        return []
    lines = owned(painted, dimension.id, "extension")
    if len(lines) != len(dimension.feature_points):
        return [
            Finding("extension.detached", f"{name}: expected {len(dimension.feature_points)} extension lines")
        ]
    level = levels[0].segment
    return [
        f
        for fp, extension in _paired(dimension.feature_points, lines)
        for f in _one_line(name, fp, extension.segment, level, view)
    ]


def _along_circle(segment: Segment, centre: Point, radius: float) -> bool:
    """Whether a drawn segment is a piece of the circle: its ends and its middle on it. A sampled arc's chord is
    within 0.005 mm of its arc; a straight edge that crosses or touches the circle isn't."""
    middle = (segment.a + segment.b).scaled(0.5)
    return all(abs((p - centre).length() - radius) <= ON_GEOMETRY_MM for p in (segment.a, segment.b, middle))


def on_drawn_circle(point: Point, centre: Point, radius: float, view: View) -> bool:
    """Whether ``point`` lies on a visible edge the view draws along the circle of ``radius`` about ``centre``."""
    return any(
        distance_to_segment(point, s) <= ON_GEOMETRY_MM and _along_circle(s, centre, radius)
        for s in view.visible
    )


def leader_tip(
    painted: Sequence[Primitive], owner: str, centre: Point, radius: float, view: View
) -> Point | None:
    """Where the owner's painted leader ends on the circle of ``radius`` about ``centre``, where the view draws
    that circle, or None when it ends on no such point."""
    for segment in leaders(painted, owner):
        for end in (segment.a, segment.b):
            if abs((end - centre).length() - radius) <= ON_GEOMETRY_MM and on_drawn_circle(
                end, centre, radius, view
            ):
                return end
    return None


def leaders(painted: Sequence[Primitive], owner: str) -> list[Segment]:
    return [p.segment for p in painted if isinstance(p, Line) and p.role == "leader" and p.owner == owner]


def leader_findings(frame: PlacedFrame, view: View, painted: Sequence[Primitive]) -> list[Finding]:
    """A frame on a surface has its own one leader, which ends on the surface's edge and not inside a hole."""
    name = f"tolerance {frame.id}"
    own = leaders(painted, frame.id)
    if frame.attached_to is not None or len(own) != 1:
        return [Finding("frame.leader", f"{name}: a frame on a surface needs its own leader to the surface")]
    tip = own[0].b
    inside = any((tip - centre).length() < r - ON_GEOMETRY_MM for centre, r in view.circles)
    if not on_view(tip, 0, view) or inside:
        return [Finding("frame.leader_target", f"{name}: the leader does not end on the surface's edge")]
    return []
