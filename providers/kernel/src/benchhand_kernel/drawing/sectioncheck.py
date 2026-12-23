# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``section.plane_marked``, and the section checks as one (design-v8.7 §10 Part sheets, Section and detail checks).

A section view's cutting-plane line, its arrowheads and its letters must be painted on its parent view, where the
plane stands edge-on, and its label "A-A" beneath it. The marks are drawn again from the painted parent view and the
plane (``sectionview.plane_marks``) and each stroke, polygon and text of that must be in the painted list, so a mark
left out or moved to another view is a finding. ``section.no_material`` and ``section.hatch`` are
``hatchcheck``'s. Each reads the painted primitives of the section's own id, never the layout's intention."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_kernel.drawing import hatchcheck
from benchhand_kernel.drawing.findings import PLANE_MARKED, Finding
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive, Text
from benchhand_kernel.drawing.sectionview import SectionView, label, plane_marks
from benchhand_kernel.drawing.sheet import Sheet, item


def _strokes(primitives: Sequence[Primitive]) -> set[str]:
    return {repr(item(p)) for p in primitives}


def _missing(expected: Sequence[Primitive], painted: set[str]) -> int:
    return sum(repr(item(p)) not in painted for p in expected)


def plane_marked_findings(section: SectionView, parent: View, painted: Sequence[Primitive]) -> list[Finding]:
    """The cutting-plane line, arrowheads and letters of ``section`` missing from its painted parent view, and its
    missing label."""
    name = f"section {section.id}"
    own = [p for p in painted if p.owner == section.id and p.role == "section"]
    held = _strokes(own)
    expected = plane_marks(parent, section)
    kinds = (
        ("cutting-plane line", [p for p in expected if isinstance(p, Line)]),
        ("arrowheads", [p for p in expected if isinstance(p, Polygon)]),
        ("letters", [p for p in expected if isinstance(p, Text)]),
        ("label", [label(section)]),
    )
    findings = []
    for what, marks in kinds:
        absent = _missing(marks, held)
        if absent:
            where = "beneath the section view" if what == "label" else f"on its parent view {parent.plan.id}"
            findings.append(
                Finding(
                    PLANE_MARKED,
                    f"{name}: {absent} of its {what} {'is' if absent == 1 else 'are'} not painted {where}",
                )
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
    return findings
