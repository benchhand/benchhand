# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The detail checks, each fatal (design-v8.7 §10 Part sheets, Section and detail checks; M4.14). They read the
painted list, never the layout's intentions: the circle and the letter on the parent view, the label on the detail
view, the detail's edges and its SVG are what the sheet shows.

- ``detail.boundary``: a detail whose circle or letter is missing from its parent view, whose circle doesn't hold
  the feature or isn't the circle round its projected faces with the 20 % margin, or whose view isn't clipped to
  that circle: an edge of it outside the circle, or an SVG whose clip path is not the circle or doesn't clip the
  whole drawing, or whose image box is not the circle's box;
- ``detail.label``: a detail view without its letter and scale, or with a label that reads another letter than the
  circle's or another scale than the view is drawn at, or a letter that two details share.

A detail's dimension across its circle is read by the reconciliation (``checks``), through ``diameter_reaches``."""

from __future__ import annotations

import re
from xml.etree import ElementTree

from benchhand_kernel.drawing.detail import NEAR_MM, DetailView, boundary, parent_circle
from benchhand_kernel.drawing.extension import EXTENSION_GAP_MM, EXTENSION_TOLERANCE_MM, owned
from benchhand_kernel.drawing.findings import DETAIL_BOUNDARY, DETAIL_LABEL, Finding
from benchhand_kernel.drawing.geometry import Point
from benchhand_kernel.drawing.layout import along_view
from benchhand_kernel.drawing.primitives import Circle, Text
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
    return []


def _letter_findings(sheet: Sheet, view: DetailView, name: str) -> list[Finding]:
    circles, letters = _circles(sheet, view), _letters(sheet, view)
    near = any(c.radius <= _away(t, c) <= c.radius + NEAR_MM for t in letters for c in circles)
    if [t.text for t in letters] != [view.letter] or (circles and not near):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its letter {view.letter} is missing from its parent view")]
    return []


def _svg_clip(svg: str) -> tuple[float, float, float] | None:
    """The clip circle (cx, cy, r) in the SVG's own units when one clip path clips everything the SVG draws."""
    try:
        root = ElementTree.fromstring(svg)  # noqa: S314 - the provider's own ExportSVG output
    except ElementTree.ParseError:
        return None
    paths = root.findall(f".//{SVG}clipPath")
    drawn = [child for child in root if child.tag != f"{SVG}defs"]
    if len(paths) != 1 or len(drawn) != 1:
        return None
    circle = paths[0].find(f"{SVG}circle")
    if circle is None or drawn[0].get("clip-path") != f"url(#{paths[0].get('id')})":
        return None
    return float(circle.get("cx", "nan")), float(circle.get("cy", "nan")), float(circle.get("r", "nan"))


def _clip_findings(view: DetailView, name: str) -> list[Finding]:
    centre, radius = view.centre, view.sheet_radius
    outside = [
        s
        for s in (*view.visible, *view.hidden)
        if any((p - centre).length() > radius + CLIP_MM for p in (s.a, s.b))
    ]
    if outside:
        return [Finding(DETAIL_BOUNDARY, f"{name}: {len(outside)} of its edges lie outside its circle")]
    clip = _svg_clip(view.svg)
    bound = view.bound
    if clip is None or any(
        abs(a - b) > CLIP_MM for a, b in zip(clip, (bound.u, -bound.v, bound.radius), strict=True)
    ):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its image isn't clipped to its circle")]
    box, drawn = view.box, view.svg_box
    if any(
        abs(a - b) > CLIP_MM
        for a, b in ((box.x0, drawn.x0), (box.y0, drawn.y0), (box.x1, drawn.x1), (box.y1, drawn.y1))
    ):
        return [Finding(DETAIL_BOUNDARY, f"{name}: its image doesn't fill its circle's box")]
    return []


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
    return []


def check_details(sheet: Sheet) -> list[Finding]:
    """The findings of every detail view's circle, letter, clipping and label."""
    details = [v for v in sheet.views.values() if isinstance(v, DetailView)]
    findings: list[Finding] = []
    for view in details:
        name = f"detail {view.plan.id}"
        findings += _circle_findings(sheet, view, name) + _letter_findings(sheet, view, name)
        findings += _clip_findings(view, name) + _label_findings(sheet, view, name)
    letters = [v.letter for v in details]
    if len(set(letters)) != len(letters):
        findings.append(Finding(DETAIL_LABEL, "two detail views share a letter"))
    return findings


def diameter_reaches(sheet: Sheet, owner: str, view_id: str, name: str) -> bool:
    """Whether a diameter's painted extension lines start 1 mm from the two ends of the feature's circle in the
    detail view, which holds it."""
    view, feature = sheet.views.get(view_id), sheet.features[name]
    if not isinstance(view, DetailView) or not isinstance(feature, AxisFeature):
        return False
    if not view.holds(feature) or not along_view(view, feature):
        return False
    centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
    starts = [line.segment.a for line in owned(sheet.annotations, owner, "extension")]
    return all(
        any(
            abs(s.x - (centre.x + sign * radius)) <= CIRCLE_MM
            and abs(abs(s.y - centre.y) - EXTENSION_GAP_MM) <= EXTENSION_TOLERANCE_MM
            for s in starts
        )
        for sign in (-1.0, 1.0)
    )
