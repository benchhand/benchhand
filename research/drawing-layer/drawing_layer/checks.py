# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet's own checks, each fatal: the overlap lint, the extension lines, the tolerance frame's attachment and
the title block. They read the painted primitives and the placed records, never the layout's intentions.

The overlap classes follow the prototype's layout check (reference/skills/cad-drawings/tests/test_part_drawings.py,
AnnotationClasses): extension and leader lines may cross a view; text, frames and dimension lines may not. The lint
also covers what build123d-techdraw's `sheet.lint()` missed (spike bhn-x2k3s, defect c): a frame over the outline.
"""

from __future__ import annotations

from drawing_layer.findings import Finding
from drawing_layer.geometry import (
    Point,
    Segment,
    collinear_overlap,
    distance_to_segment,
    segment_hits_box,
    segments_cross,
)
from drawing_layer.layout import EXTENSION_GAP_MM, EXTENSION_OVERSHOOT_MM
from drawing_layer.primitives import Line, PlacedDimension, PlacedFrame, Primitive, Rect, Text
from drawing_layer.sheet import Sheet
from drawing_layer.titleblock import check_title_block
from drawing_layer.views import View

ON_GEOMETRY_MM = 0.01  # the sampled edges are within 0.005 mm of the exact curve
EXTENSION_TOLERANCE_MM = 0.1  # "about 1 mm" and "about 2 mm" are held to 0.1 mm
FRAME_STACK_GAP_MM = 1.0  # a frame goes directly beneath the size dimension's value


def _solid(primitives: list[Primitive]) -> list[Text | Rect]:
    return [
        p for p in primitives if isinstance(p, Text) or (isinstance(p, Rect) and p.role in {"frame", "basic"})
    ]


def _name(p: Primitive) -> str:
    return f"text {p.text!r} of {p.owner}" if isinstance(p, Text) else f"{p.role} of {p.owner}"


def _geometry(sheet: Sheet) -> list[Segment]:
    return [s for view in sheet.views.values() for s in (*view.visible, *view.hidden)]


def _box_findings(solids: list[Text | Rect], geometry: list[Segment], lines: list[Line]) -> list[Finding]:
    findings = []
    for index, first in enumerate(solids):
        inner = first.box.shrunk()
        for second in solids[index + 1 :]:
            if first.owner != second.owner and inner.overlaps(second.box.shrunk()):
                findings.append(Finding("overlap.annotation", f"{_name(first)} overlaps {_name(second)}"))
        if any(segment_hits_box(s, inner) for s in geometry):
            findings.append(Finding("overlap.geometry", f"{_name(first)} lies over the view geometry"))
        for crossing in lines:
            same_frame = isinstance(first, Rect) and crossing.owner == first.owner
            if not same_frame and segment_hits_box(crossing.segment, inner):
                message = f"{_name(first)} is crossed by the {crossing.role} line of {crossing.owner}"
                findings.append(Finding("overlap.line", message))
    return findings


def _area_findings(sheet: Sheet) -> list[Finding]:
    findings = []
    for p in sheet.annotations:
        if not sheet.frame.shrunk(5.0).contains(p.box) or p.box.shrunk().overlaps(sheet.title_block):
            findings.append(
                Finding("sheet.outside", f"{_name(p)} is outside the drawing frame or on the title block")
            )
    views = list(sheet.views.values())
    for index, view in enumerate(views):
        if not sheet.drawing_area.contains(view.box):
            findings.append(Finding("sheet.outside", f"view {view.plan.id} is outside the drawing area"))
        for other in views[index + 1 :]:
            if view.box.grown(5.0).overlaps(other.box):
                findings.append(
                    Finding("overlap.view", f"views {view.plan.id} and {other.plan.id} are closer than 5 mm")
                )
    return findings


def lint_overlaps(sheet: Sheet) -> list[Finding]:
    """Text and frames over each other, over view geometry or over any annotation line; dimension lines across
    the geometry; anything outside the frame or on the title block; views on one another."""
    geometry = _geometry(sheet)
    lines = [p for p in sheet.annotations if isinstance(p, Line) and p.role != "symbol"]
    findings = _box_findings(_solid(sheet.annotations), geometry, lines)
    for dimension_line in (p for p in lines if p.role == "dimension"):
        if any(segments_cross(dimension_line.segment, s) for s in geometry):
            findings.append(
                Finding(
                    "overlap.dimension_line", f"the dimension line of {dimension_line.owner} crosses the view"
                )
            )
    return findings + _area_findings(sheet)


def _unit(segment: Segment) -> Point:
    return (segment.b - segment.a).unit()


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def _on_view(point: Point, radius: float, view: View) -> bool:
    if radius == 0:
        return any(distance_to_segment(point, s) <= ON_GEOMETRY_MM for s in (*view.visible, *view.hidden))
    return any(
        (point - centre).length() <= ON_GEOMETRY_MM and abs(r - radius) <= ON_GEOMETRY_MM
        for centre, r in view.circles
    )


def _extension_findings(dimension: PlacedDimension, view: View) -> list[Finding]:
    assert dimension.dimension_line is not None
    along = _unit(dimension.dimension_line.segment)
    level = dimension.dimension_line.segment.a
    findings = []
    for fp, extension in zip(dimension.feature_points, dimension.extension_lines, strict=True):
        u = _unit(extension.segment)
        name = f"dimension {dimension.id}"
        offset = extension.segment.a - fp.point
        sideways = abs(offset.x * u.y - offset.y * u.x)
        gap = _dot(offset, u) - fp.radius
        overshoot = _dot(extension.segment.b - level, u)
        if abs(_dot(u, along)) > 1e-6:
            findings.append(
                Finding("extension.angle", f"{name}: an extension line is not square to the dimension line")
            )
        if not _on_view(fp.point, fp.radius, view) or sideways > ON_GEOMETRY_MM:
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
        if any(collinear_overlap(extension.segment, s) > 0.05 for s in view.visible):
            findings.append(
                Finding("extension.on_outline", f"{name}: an extension line lies on the part outline")
            )
    return findings


def check_extension_lines(sheet: Sheet) -> list[Finding]:
    """Each extension line leaves its feature with a 1 mm gap, square to the dimension line, ends 2 mm past it,
    and does not run along the outline (spike bhn-x2k3s, defect b)."""
    findings = []
    for dimension in sheet.dimensions:
        if dimension.dimension_line is None:
            continue
        if len(dimension.extension_lines) != 2:
            findings.append(
                Finding("extension.detached", f"dimension {dimension.id}: expected 2 extension lines")
            )
            continue
        findings += _extension_findings(dimension, sheet.views[dimension.view])
    return findings


def _size_frame_findings(
    frame: PlacedFrame, dimensions: dict[str, PlacedDimension], stack_top: float
) -> list[Finding]:
    size = dimensions.get(frame.attached_to or "")
    name = f"tolerance {frame.id}"
    if size is None or size.operation != "diameter" or size.features != (frame.feature,):
        return [
            Finding(
                "frame.detached",
                f"{name}: a frame on a feature of size goes with that feature's size dimension",
            )
        ]
    findings = []
    if not 0 <= frame.box.y0 - stack_top <= FRAME_STACK_GAP_MM or abs(frame.box.x0 - size.text.box.x0) > 0.5:
        findings.append(
            Finding("frame.detached", f"{name}: the frame is not directly beneath {size.id}'s value")
        )
    if size.shoulder is None or size.shoulder.segment.a.y < frame.box.y1:
        findings.append(
            Finding("frame.detached", f"{name}: {size.id}'s leader does not run beneath the frame")
        )
    if frame.leader is not None:
        findings.append(
            Finding("frame.leader", f"{name}: the frame has its own leader; ISO 1101 joins it to {size.id}")
        )
    return findings


def _surface_frame_findings(frame: PlacedFrame, view: View) -> list[Finding]:
    name = f"tolerance {frame.id}"
    if frame.attached_to is not None or frame.leader is None:
        return [Finding("frame.leader", f"{name}: a frame on a surface needs its own leader to the surface")]
    tip = frame.leader.segment.b
    inside = any((tip - centre).length() < r - ON_GEOMETRY_MM for centre, r in view.circles)
    if not _on_view(tip, 0, view) or inside:
        return [Finding("frame.leader_target", f"{name}: the leader does not end on the surface's edge")]
    return []


def check_frame_attachment(sheet: Sheet) -> list[Finding]:
    """ISO 1101: a frame on a feature of size sits beneath that feature's size dimension; a frame on a surface ends
    its leader on the surface's outline, never inside a hole (spike bhn-x2k3s, defect d)."""
    dimensions = {d.id: d for d in sheet.dimensions}
    findings: list[Finding] = []
    stacks: dict[str, float] = {}
    for frame in sorted(sheet.frames, key=lambda f: (f.attached_to or "", f.box.y0)):
        if frame.of_size:
            size = dimensions.get(frame.attached_to or "")
            top = stacks.get(frame.attached_to or "", size.text.box.y1 if size else 0.0)
            findings += _size_frame_findings(frame, dimensions, top)
            stacks[frame.attached_to or ""] = frame.box.y1
        else:
            findings += _surface_frame_findings(frame, sheet.views[frame.view])
    return findings


def check_title(sheet: Sheet) -> list[Finding]:
    """No placeholder, no approval the gate state doesn't back, and every value inside its cell."""
    findings = check_title_block(sheet.fields, sheet.gate, sheet.draft_date)
    for cell in sheet.cells:
        if cell.value is not None and not cell.box.shrunk(0.5).contains(cell.value.box):
            findings.append(Finding("title.overflow", f"{cell.key} does not fit its cell"))
    return findings


def check_sheet(sheet: Sheet) -> list[Finding]:
    return (
        lint_overlaps(sheet)
        + check_extension_lines(sheet)
        + check_frame_attachment(sheet)
        + check_title(sheet)
    )
