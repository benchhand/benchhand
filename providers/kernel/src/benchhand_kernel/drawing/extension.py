# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The extension-line check of one dimension and the leader check of one frame on a surface, read from painted
segments (ADR-0029 decision 4; design-v8.7 §10 Part sheets; ported from
``research/drawing-layer/drawing_layer/checks.py``). The sheet's checks run them on every dimension and frame, and the
placer on each candidate.

Each extension line leaves its feature with a 1 mm gap, square to the dimension line, runs across the painted
dimension line, ends 2 mm past it, and doesn't lie on the part outline. The lines checked are the painted ones that
the dimension owns; the placed record says only where its features are. An extension line from the centre of an
arc, which the view draws as an arc and not a full circle, continues the arc's painted centre line, in a view that
draws the arc's own rim: the circle the arc lies on is no evidence, as a ray from the centre may miss the arc, and
nor is a full circle of another feature on it. A frame on a surface ends its own leader on
the surface's edge, never inside a hole. A diameter's or a radius's leader ends on the feature's circle where the
view draws that circle: on a drawn edge that runs along the circle, both its ends and its middle on it, not on
another edge that only crosses or touches it there. Each gap and overshoot is held to ±0.1 mm."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_kernel.drawing.findings import Finding
from benchhand_kernel.drawing.geometry import (
    Point,
    Segment,
    collinear_overlap,
    distance_to_line,
    distance_to_segment,
    leader_direction,
)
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
    """Whether ``point`` lies on an edge of ``view``, or, with a radius, is the centre of one of its full circles.
    An arc is not established here: a drawn piece that runs along a circle doesn't say whose arc it is
    (``from_arc_centre``)."""
    if radius == 0:
        return any(distance_to_segment(point, s) <= ON_GEOMETRY_MM for s in (*view.visible, *view.hidden))
    return any(
        (point - centre).length() <= ON_GEOMETRY_MM and abs(r - radius) <= ON_GEOMETRY_MM
        for centre, r in view.circles
    )


def centre_owner(feature: str) -> str:
    """The owner of the centre lines the sheet paints through an axis feature's centre."""
    return f"centre_{feature}"


def drawn_rim(centre: Point, radius: float, feature: str, view: View) -> bool:
    """Whether the view draws ``feature``'s own rim on the circle of ``radius`` about ``centre``: at the tip of a
    leader angle where a ray on the part found the feature's own face and rim exposed (``View.rims``), a visible
    edge runs along the circle. A tag with no drawn edge under it is no rim the view draws."""
    return any(
        name == feature
        and on_drawn_circle(centre + leader_direction(angle).scaled(radius), centre, radius, view)
        for name, angle in view.rims
    )


def from_arc_centre(extension: Segment, fp: FeaturePoint, view: View, painted: Sequence[Primitive]) -> bool:
    """Whether ``extension`` leaves the centre of ``fp``'s arc: the view draws the arc's own rim (``drawn_rim``),
    and the line runs through the centre and starts on the arc's painted centre line through it, so it continues
    the centre mark. The circle the arc lies on is no evidence, as a ray from the centre may miss the arc, and nor
    is another feature's full circle on it."""
    start, centre = extension.a, fp.point
    if (start - centre).length() <= ON_GEOMETRY_MM or extension.length() <= 0:
        return False
    if distance_to_line(centre, extension) > ON_GEOMETRY_MM:
        return False
    if not drawn_rim(centre, fp.radius, fp.feature, view):
        return False
    return any(
        distance_to_segment(centre, line.segment) <= ON_GEOMETRY_MM
        and distance_to_segment(start, line.segment) <= ON_GEOMETRY_MM
        for line in owned(painted, centre_owner(fp.feature), "centre")
    )


def _attached(fp: FeaturePoint, extension: Segment, view: View, painted: Sequence[Primitive]) -> bool:
    """Whether the extension line leaves its feature: a plane's edge or an axis's full circle the view draws, or a
    located arc's centre mark (``from_arc_centre``). The centre of an arc that a radius locates is attached only by
    its own rim and its centre mark, even where a full circle of another feature lies on its circle."""
    if fp.arc:
        return from_arc_centre(extension, fp, view, painted)
    if on_view(fp.point, fp.radius, view):
        return True
    return fp.radius > 0 and from_arc_centre(extension, fp, view, painted)


def _meets(extension: Segment, dimension_line: Segment) -> bool:
    """Whether the painted extension line and the painted dimension line cross: the point where the dimension line
    meets the extension's line lies on the painted dimension line and not before the extension's start, where the
    two marks would leave a gap. A crossing past the extension's end is the overshoot's to refuse."""
    u = unit(extension)
    reach = _dot(dimension_line.a - extension.a, u)
    crossing = extension.a + u.scaled(reach)
    return reach >= -ON_GEOMETRY_MM and distance_to_segment(crossing, dimension_line) <= ON_GEOMETRY_MM


def _detached(
    name: str, fp: FeaturePoint, extension: Segment, view: View, painted: Sequence[Primitive]
) -> list[Finding]:
    """An extension line that doesn't start at its feature, or starts beside the feature's ray."""
    u, offset = unit(extension), extension.a - fp.point
    sideways = abs(offset.x * u.y - offset.y * u.x)
    if _attached(fp, extension, view, painted) and sideways <= ON_GEOMETRY_MM:
        return []
    return [Finding("extension.detached", f"{name}: an extension line does not start at its feature")]


def _one_line(name: str, fp: FeaturePoint, extension: Segment, level: Segment, view: View) -> list[Finding]:
    fp_point, fp_radius = fp.point, fp.radius
    findings = []
    if not _meets(extension, level):
        findings.append(
            Finding("extension.off_dimension", f"{name}: an extension line misses the dimension line")
        )
    u, along = unit(extension), unit(level)
    offset = extension.a - fp_point
    gap = _dot(offset, u) - fp_radius
    overshoot = _dot(extension.b - level.a, u)
    if abs(_dot(u, along)) > 1e-6:
        findings.append(
            Finding("extension.angle", f"{name}: an extension line is not square to the dimension line")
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
        for f in [
            *_one_line(name, fp, extension.segment, level, view),
            *_detached(name, fp, extension.segment, view, painted),
        ]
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
