# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The detail checks, each fatal (design-v8.7 §10 Part sheets, Section and detail checks; M4.14). They read the
painted list, never the layout's intentions: the circle and the letter on the parent view, the label on the detail
view, the detail's edges and its SVG are what the sheet shows. The circle each detail must have is computed again
from its parent view and its feature, and every other test is held to that circle, not to the one the detail view
carries.

- ``detail.boundary``: a detail view the record asks for that the sheet doesn't draw, of its feature at its scale, or
  one it draws that the record doesn't ask for; a detail whose circle or letter is missing from its parent view,
  whose circle doesn't hold the feature or isn't the circle round its projected faces with the 20 % margin, or whose
  parent view doesn't draw the feature's own rim; a detail view whose boundary isn't that circle, or that isn't
  clipped to it: an edge outside the circle, an SVG whose clip path is not the circle or doesn't clip the whole
  drawing, an SVG whose size and viewBox don't crop it to the circle's box at the view's scale, or an image box that
  is not the circle's box;
- ``detail.label``: a detail view without its letter and scale, a label that reads another letter than the circle's
  or another scale than the view is drawn at, a label not painted centred just above or below its own view, or a
  letter that a detail shares with another detail or with a section view: one sequence letters both kinds.

A detail's dimension across its circle is read by the reconciliation (``checks``), through ``diameter_reaches``; a
frame beneath it by the frame attachment, through ``frame_stack_top`` and ``under_dimension_line``."""

from __future__ import annotations

import re
from collections.abc import Sequence
from xml.etree import ElementTree

from benchhand_kernel.drawing.detail import (
    DetailView,
    boundary,
    crop,
    drawn_rim,
    parent_circle,
    records,
    text_of,
    written,
)
from benchhand_kernel.drawing.detail_layout import LABEL_GAPS, NEAR_MM
from benchhand_kernel.drawing.extension import (
    EXTENSION_GAP_MM,
    EXTENSION_TOLERANCE_MM,
    ON_GEOMETRY_MM,
    on_drawn_circle,
    owned,
)
from benchhand_kernel.drawing.findings import DETAIL_BOUNDARY, DETAIL_LABEL, Finding
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.layout import along_view
from benchhand_kernel.drawing.primitives import Circle, Primitive, Text
from benchhand_kernel.drawing.resolved import AxisFeature
from benchhand_kernel.drawing.sheet import Sheet

CIRCLE_MM = (
    0.01  # the painted circle against the one computed: as close as the sampled edges are to the curve
)
CLIP_MM = 1e-6
LABEL = re.compile(r"^([A-Z]) \((\d+):(\d+)\)$")
SVG = "{http://www.w3.org/2000/svg}"


def _circles(sheet: Sheet, view: DetailView) -> list[Circle]:
    return [
        p
        for p in sheet.annotations
        if isinstance(p, Circle) and p.role == "detail" and p.owner == view.plan.id
    ]


def _letters(sheet: Sheet, view: DetailView) -> list[Text]:
    return [
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "detail" and p.owner == view.plan.id
    ]


def _labels(sheet: Sheet, view: DetailView) -> list[Text]:
    return [
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "label" and p.owner == view.plan.id
    ]


def _away(text: Text, circle: Circle) -> float:
    """How far the middle of a text is from a circle's centre."""
    box = text.box
    return (Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2) - circle.centre).length()


def _expected(sheet: Sheet, view: DetailView) -> tuple[Point, float] | None:
    """Where the detail view must have its circle on the sheet: the circle round its feature in its parent view, at
    the detail's scale; None when the sheet has no such parent or feature."""
    parent, feature = sheet.views.get(view.parent), sheet.features.get(view.feature)
    if parent is None or not isinstance(feature, AxisFeature):
        return None
    return parent_circle(view, boundary(feature, parent))


def _circle_box(centre: Point, radius: float) -> Box:
    return Box(centre.x - radius, centre.y - radius, centre.x + radius, centre.y + radius)


def _circle_findings(sheet: Sheet, view: DetailView, name: str) -> list[Finding]:
    parent, feature = sheet.views.get(view.parent), sheet.features[view.feature]
    circles = _circles(sheet, view)
    if parent is None or len(circles) != 1 or not isinstance(feature, AxisFeature):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its circle is missing from its parent view {view.parent}")]
    centre, radius = circles[0].centre, circles[0].radius
    held = (centre - parent.to_sheet(feature.point)).length() + feature.radius * parent.scale
    if held > radius + CIRCLE_MM:
        return [Finding(DETAIL_BOUNDARY, f"{name}: its circle doesn't hold {view.feature}")]
    expected, expected_radius = parent_circle(parent, boundary(feature, parent))
    if (centre - expected).length() > CIRCLE_MM or abs(radius - expected_radius) > CIRCLE_MM:
        message = f"{name}: its circle isn't the circle round {view.feature} with a 20 % margin"
        return [Finding(DETAIL_BOUNDARY, message)]
    if not (view.rim_seen and along_view(parent, feature) and drawn_rim(parent, feature)):
        message = f"{name}: its parent view {view.parent} doesn't draw {view.feature}'s own rim"
        return [Finding(DETAIL_BOUNDARY, message)]
    return []


def _letter_findings(sheet: Sheet, view: DetailView, name: str) -> list[Finding]:
    circles, letters = _circles(sheet, view), _letters(sheet, view)
    near = any(c.radius <= _away(t, c) <= c.radius + NEAR_MM for t in letters for c in circles)
    if [t.text for t in letters] != [view.letter] or (circles and not near):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its letter {view.letter} is missing from its parent view")]
    return []


def _svg_root(svg: str) -> ElementTree.Element | None:
    try:
        return ElementTree.fromstring(svg)  # noqa: S314 - the provider's own ExportSVG output
    except ElementTree.ParseError:
        return None


def _svg_clip(root: ElementTree.Element) -> tuple[float, float, float] | None:
    """The clip circle (cx, cy, r) in the SVG's own units when one clip path clips everything the SVG draws."""
    paths = root.findall(f".//{SVG}clipPath")
    drawn = [child for child in root if child.tag != f"{SVG}defs"]
    if len(paths) != 1 or len(drawn) != 1:
        return None
    circle = paths[0].find(f"{SVG}circle")
    if circle is None or drawn[0].get("clip-path") != f"url(#{paths[0].get('id')})":
        return None
    return float(circle.get("cx", "nan")), float(circle.get("cy", "nan")), float(circle.get("r", "nan"))


def _numbers(text: str | None, unit: str = "") -> list[float]:
    """The numbers of an SVG attribute, such as a viewBox or a width in mm; none when it isn't one."""
    try:
        return [float(part.removesuffix(unit)) for part in (text or "").split()]
    except ValueError:
        return []


def _close(first: Sequence[float], second: Sequence[float]) -> bool:
    return len(first) == len(second) and all(
        abs(a - b) <= CLIP_MM for a, b in zip(first, second, strict=True)
    )


def _svg_findings(view: DetailView, name: str, sheet: Sheet) -> list[Finding]:
    """The SVG clipped to the circle its parent gives, and cropped to that circle's box at the view's scale, each
    read at the precision the SVG is written at."""
    parent, feature = sheet.views[view.parent], sheet.features[view.feature]
    assert isinstance(feature, AxisFeature)  # _expected holds
    bound = boundary(feature, parent)
    root = _svg_root(view.svg)
    clip = None if root is None else _svg_clip(root)
    if (
        root is None
        or clip is None
        or not _close(clip, [written(x) for x in (bound.u, -bound.v, bound.radius)])
    ):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its image isn't clipped to its circle")]
    width, height, view_box = crop(bound, view.scale)
    painted = [
        *_numbers(root.get("width"), "mm"),
        *_numbers(root.get("height"), "mm"),
        *_numbers(root.get("viewBox")),
    ]
    wanted = [*_numbers(width, "mm"), *_numbers(height, "mm"), *_numbers(view_box)]
    if not _close(painted, wanted):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its image isn't cropped to its circle's box")]
    return []


def _clip_findings(sheet: Sheet, view: DetailView, name: str) -> list[Finding]:
    expected = _expected(sheet, view)
    if expected is None:
        return []  # _circle_findings names the missing parent or feature
    centre, radius = expected
    if not _close((view.centre.x, view.centre.y, view.sheet_radius), (centre.x, centre.y, radius)):
        message = (
            f"{name}: its boundary isn't the circle round {view.feature} in its parent view {view.parent}"
        )
        return [Finding(DETAIL_BOUNDARY, message)]
    outside = [
        s
        for s in (*view.visible, *view.hidden)
        if any((p - centre).length() > radius + CLIP_MM for p in (s.a, s.b))
    ]
    if outside:
        return [Finding(DETAIL_BOUNDARY, f"{name}: {len(outside)} of its edges lie outside its circle")]
    found = _svg_findings(view, name, sheet)
    box, drawn = _circle_box(centre, radius), view.svg_box
    if not found and not _close((box.x0, box.y0, box.x1, box.y1), (drawn.x0, drawn.y0, drawn.x1, drawn.y1)):
        found = [Finding(DETAIL_BOUNDARY, f"{name}: its image doesn't fill its circle's box")]
    return found


def _beside(label: Text, box: Box) -> bool:
    """Whether a label is painted centred on the view's box, just above or just below it."""
    reach = max(LABEL_GAPS) + CIRCLE_MM
    middle = (label.box.x0 + label.box.x1) / 2
    above = 0 < box.y0 - label.box.y1 <= reach
    below = 0 < label.box.y0 - box.y1 <= reach
    return abs(middle - (box.x0 + box.x1) / 2) <= CIRCLE_MM and (above or below)


def _label_findings(sheet: Sheet, view: DetailView, name: str) -> list[Finding]:
    labels = _labels(sheet, view)
    match = LABEL.match(labels[0].text) if len(labels) == 1 else None
    if match is None:
        return [Finding(DETAIL_LABEL, f"{name}: its view has no label reading its letter and scale")]
    letter, numerator, denominator = match.group(1), int(match.group(2)), int(match.group(3))
    painted = [t.text for t in _letters(sheet, view)]
    if letter != view.letter or (painted and painted != [letter]):
        return [Finding(DETAIL_LABEL, f"{name}: its label reads {letter}, not the letter of its circle")]
    if denominator == 0 or abs(numerator / denominator - view.scale) > 1e-9 * view.scale:
        message = (
            f"{name}: its label reads {numerator}:{denominator}, but the view is drawn at {view.scale:g}"
        )
        return [Finding(DETAIL_LABEL, message)]
    expected = _expected(sheet, view)
    if expected is not None and not _beside(labels[0], _circle_box(*expected)):
        return [Finding(DETAIL_LABEL, f"{name}: its label isn't painted beside its view")]
    return []


def _scale(text: str) -> float:
    numerator, _, denominator = text.partition(":")
    return int(numerator) / int(denominator) if numerator.isdigit() and denominator.isdigit() else 0.0


def _requested_findings(sheet: Sheet, details: Sequence[DetailView]) -> list[Finding]:
    """Each detail view the record asks for, drawn of its feature at its scale, and no other."""
    findings = []
    asked = records(sheet.record)
    for record in asked:
        view = sheet.views.get(record.id)
        scale = None if record.scale is None else text_of(record.scale)
        if (
            not isinstance(view, DetailView)
            or view.feature != record.feature
            or view.scale_text != scale
            or abs(view.scale - _scale(scale or "")) > 1e-9 * view.scale
        ):
            message = f"detail {record.id}: the sheet draws no detail view of {record.feature} at {scale}"
            findings.append(Finding(DETAIL_BOUNDARY, message))
    ids = {r.id for r in asked}
    findings += [
        Finding(DETAIL_BOUNDARY, f"detail {v.plan.id}: the record asks for no such detail view")
        for v in details
        if v.plan.id not in ids
    ]
    return findings


def check_details(sheet: Sheet) -> list[Finding]:
    """The findings of every detail view the record asks for and the sheet draws: its circle, letter, clipping and
    label."""
    details = [v for v in sheet.views.values() if isinstance(v, DetailView)]
    findings = _requested_findings(sheet, details)
    for view in details:
        name = f"detail {view.plan.id}"
        findings += _circle_findings(sheet, view, name) + _letter_findings(sheet, view, name)
        findings += _clip_findings(sheet, view, name) + _label_findings(sheet, view, name)
    letters = {v.letter for v in details}
    for letter in sheet.shared_letters():
        if letter in letters:
            message = (
                f"letter {letter}: a detail view shares it with another detail or section view of the sheet"
            )
            findings.append(Finding(DETAIL_LABEL, message))
    return findings


def diameter_reaches(sheet: Sheet, owner: str, view_id: str, name: str) -> bool:
    """Whether a diameter's painted extension lines start 1 mm from the two ends of the feature's circle in the
    detail view of that feature, where the view draws the feature's own rim."""
    view, feature = sheet.views.get(view_id), sheet.features[name]
    if not isinstance(view, DetailView) or not isinstance(feature, AxisFeature) or view.feature != name:
        return False
    if not view.rim_seen or not view.holds(feature) or not along_view(view, feature):
        return False
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    starts = [line.segment.a for line in owned(sheet.annotations, owner, "extension")]
    for sign in (-1.0, 1.0):
        end = Point(centre.x + sign * radius, centre.y)
        if not on_drawn_circle(end, centre, radius, view):
            return False
        if not any(
            abs(s.x - end.x) <= CIRCLE_MM
            and abs(abs(s.y - end.y) - EXTENSION_GAP_MM) <= EXTENSION_TOLERANCE_MM
            for s in starts
        ):
            return False
    return True


def frame_stack_top(painted: Sequence[Primitive], size_id: str) -> float:
    """Where the frames beneath a detail's diameter start: the far end of its painted extension lines, below the
    view."""
    ends = [max(line.segment.a.y, line.segment.b.y) for line in owned(painted, size_id, "extension")]
    return max(ends, default=0.0)


def under_dimension_line(painted: Sequence[Primitive], size_id: str, frame: Box) -> bool:
    """Whether a frame hangs under a detail diameter's painted dimension line: the line is level, above the frame,
    and runs over the frame's left edge."""
    return any(
        abs(s.a.y - s.b.y) <= ON_GEOMETRY_MM
        and s.a.y <= frame.y0
        and min(s.a.x, s.b.x) <= frame.x0 <= max(s.a.x, s.b.x)
        for s in (line.segment for line in owned(painted, size_id, "dimension"))
    )
