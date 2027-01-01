# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``section.plane_marked``, and the section checks as one (design-v8.7 §10 Part sheets, Section and detail checks).

A section view's cutting-plane line, its arrowheads and its letters must be painted on its parent view, where the
plane stands edge-on, and its label "A-A" beneath it. The marks are drawn again from the painted parent view and the
plane (``sectionview.plane_marks``), and the painted marks of role ``section`` the section owns must be exactly those
strokes, polygons and texts and its label, each as often as it is drawn, so a mark left out, moved to another view or
painted beside them, such as a third arrowhead pointing the other way, is a finding, and so is a letter that the section
shares with another section or a detail view. The cutting-plane line and its
arrowheads may cross their parent view only: one that paints into another view's geometry is ``overlap.geometry``.
``section.no_material`` and ``section.hatch`` are ``hatchcheck``'s; a hatch or section item that no section of the
sheet owns, or hatch that is neither a line nor a filled polygon, is a finding of its own. Each reads the painted
primitives, never the layout's intention."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from benchhand_kernel.drawing import hatchcheck, lint
from benchhand_kernel.drawing.findings import PLANE_MARKED, SECTION_HATCH, Finding
from benchhand_kernel.drawing.geometry import Box, Segment, segment_box_distance
from benchhand_kernel.drawing.plan import VISIBLE_MM, View
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive, Text
from benchhand_kernel.drawing.sectionview import SectionView, labels, plane_marks
from benchhand_kernel.drawing.sheet import Sheet, item


def _keys(primitives: Sequence[Primitive]) -> Counter[str]:
    return Counter(repr(item(p)) for p in primitives)


def plane_marked_findings(section: SectionView, parent: View, painted: Sequence[Primitive]) -> list[Finding]:
    """The cutting-plane line, arrowheads and letters of ``section`` missing from its painted parent view, its
    missing label, and any mark of the section painted beyond them: the painted marks of role ``section`` that the
    section owns must be exactly the expected ones, each as many times as it is expected."""
    name = f"section {section.id}"
    held = _keys([p for p in painted if p.owner == section.id and p.role == "section"])
    marks, captions = plane_marks(parent, section), labels(section, parent)
    expected = [*marks, *captions]
    kinds = (
        ("cutting-plane line", [p for p in marks if isinstance(p, Line)]),
        ("arrowheads", [p for p in marks if isinstance(p, Polygon)]),
        ("letters", [p for p in marks if isinstance(p, Text)]),
        ("label", captions),
    )
    findings = []
    for what, marks in kinds:
        absent = sum((_keys(marks) - held).values())
        if absent:
            where = "beneath the section view" if what == "label" else f"on its parent view {parent.plan.id}"
            findings.append(
                Finding(
                    PLANE_MARKED,
                    f"{name}: {absent} of its {what} {'is' if absent == 1 else 'are'} not painted {where}",
                )
            )
    extra = sum((held - _keys(expected)).values())
    if extra:
        message = f"{name}: {extra} painted marks of it are not its cutting plane's line, arrowheads, letters or label"
        findings.append(Finding(PLANE_MARKED, message))
    return findings


def _mark_strokes(section: SectionView, painted: Sequence[Primitive]) -> list[lint.Stroke]:
    """The painted strokes of the section's cutting-plane lines and arrowheads."""
    strokes: list[lint.Stroke] = []
    for p in painted:
        if p.owner != section.id or p.role != "section":
            continue
        if isinstance(p, Line):
            strokes.append((p.segment, p.width))
        elif isinstance(p, Polygon):
            ring = (*p.points[1:], p.points[0])
            strokes += [(Segment(a, b), p.width) for a, b in zip(p.points, ring, strict=True)]
    return strokes


def _reaches(segment: Segment, width: float, box: Box) -> bool:
    return segment_box_distance(segment, box) < width / 2


def mark_overlap_findings(
    section: SectionView, views: Sequence[View], painted: Sequence[Primitive]
) -> list[Finding]:
    """The section's cutting-plane lines and arrowheads belong to its parent view; each other view whose geometry
    they paint into is ``overlap.geometry``."""
    strokes = _mark_strokes(section, painted)
    findings = []
    for view in views:
        if view.plan.id == section.parent:
            continue
        near = [(s, w) for s, w in strokes if _reaches(s, w + VISIBLE_MM, view.box.grown(VISIBLE_MM))]
        geometry = lint.strokes([view]) if near else []
        if any(lint.stroke_hits(s, w, geometry) for s, w in near):
            message = f"the cutting-plane marks of section {section.id} lie over the geometry of view {view.plan.id}"
            findings.append(Finding("overlap.geometry", message))
    return findings


def _unowned_findings(sheet: Sheet) -> list[Finding]:
    """Hatch and section marks owned by no section of the sheet, and hatch that is neither a line nor a fill."""
    ids = {section.id for section in sheet.sections}
    findings = []
    marks = sum(p.role == "section" and p.owner not in ids for p in sheet.annotations)
    if marks:
        findings.append(
            Finding(PLANE_MARKED, f"{marks} painted section items belong to no section view of the sheet")
        )
    hatched = sum(p.role == "hatch" and p.owner not in ids for p in sheet.annotations)
    if hatched:
        findings.append(
            Finding(SECTION_HATCH, f"{hatched} painted hatch items belong to no section view of the sheet")
        )
    odd = sum(
        p.role == "hatch" and not (isinstance(p, Line) or (isinstance(p, Polygon) and p.filled))
        for p in sheet.annotations
    )
    if odd:
        findings.append(
            Finding(SECTION_HATCH, f"{odd} painted hatch items are neither lines nor filled polygons")
        )
    return findings


def section_findings(section: SectionView, parent: View, painted: Sequence[Primitive]) -> list[Finding]:
    """The three section checks on one section view."""
    own = [p for p in painted if p.owner == section.id and p.role == "hatch"]
    lines = [p for p in own if isinstance(p, Line)]
    fills = [p for p in own if isinstance(p, Polygon) and p.filled]
    return (
        hatchcheck.no_material_findings(section.id, section.faces)
        + hatchcheck.hatch_findings(section.id, section.faces, lines, fills)
        + plane_marked_findings(section, parent, painted)
    )


def check_sections(sheet: Sheet) -> list[Finding]:
    """Every section view of the sheet against its painted primitives; a section whose parent view the sheet doesn't
    hold is itself a finding."""
    findings: list[Finding] = []
    for section in sheet.sections:
        parent = sheet.views.get(section.parent)
        if parent is None:
            findings.append(
                Finding(
                    PLANE_MARKED,
                    f"section {section.id}: its parent view {section.parent} is not on the sheet",
                )
            )
            continue
        findings += section_findings(section, parent, sheet.annotations)
        findings += mark_overlap_findings(section, sheet.drawn_views, sheet.annotations)
    return findings + _letter_findings(sheet) + _unowned_findings(sheet)


def _letter_findings(sheet: Sheet) -> list[Finding]:
    """A letter that a section shares with another section or with a detail view: one sequence letters both kinds,
    so a letter on the sheet names one view."""
    letters = {section.letter for section in sheet.sections}
    return [
        Finding(
            PLANE_MARKED,
            f"letter {letter}: a section view shares it with another section or detail view of the sheet",
        )
        for letter in sheet.shared_letters()
        if letter in letters
    ]
