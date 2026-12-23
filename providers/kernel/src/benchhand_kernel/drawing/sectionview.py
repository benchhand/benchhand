# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A section view on a part sheet and what the layer paints for it, kernel-free (design-v8.7 §10 Part sheets, Section
views [O24]; ADR-0029 decision 2 as amended).

The view itself is drawn by ``section`` (build123d). Here are its cut faces in sheet millimetres and the primitives
painted for it:

- on the **parent view**, the cutting-plane line: a thin chain line with a wide stroke at each end, running past the
  part's outline on both sides, an arrowhead at each end pointing the way the section is seen, and the section's
  letter beyond each arrowhead (ISO 128-40);
- on the **section view**, each cut face's lining or solid fill (``hatch``), and the label "A-A" beneath it.

The marks and the fills are functions of the final positions of the views, so they are drawn again after the sheet
is centred; the checks hold the painted list to the same functions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_kernel.drawing import hatch
from benchhand_kernel.drawing.findings import OVER_BUDGET, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.hatch import Face
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Polygon, Primitive, Tag, line, text_at, text_size
from benchhand_kernel.drawing.resolved import Vector, dot

LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"
"""A, B, C in view order, skipping I, O and Q."""
NARROW_MM, WIDE_MM = 0.25, 0.5  # ISO 128-20 line widths of the 0.5 group
END_LENGTH_MM = 8.0  # the wide stroke at each end of the cutting-plane line
OVERSHOOT_MM = 8.0  # how far the cutting-plane line runs past the parent view's outline
ARROW_LENGTH_MM, ARROW_HALF_WIDTH_MM = 5.0, 1.5
LETTER_MM, LABEL_MM = 5.0, 5.0
LETTER_GAP_MM, LABEL_GAP_MM = 1.0, 4.0
SOLID_STROKE_MM = 0.05
MAX_ITEMS = 20_000  # drawing/sheet's bound on the painted items, which no section may pass on its own


@dataclass(frozen=True)
class SectionView:
    """A section view as drawn: its id, letter and parent view's id, the cutting plane (a point on it and its unit
    normal, in the STEP's coordinates), the view of the part's kept side and its cut faces in sheet mm."""

    id: str
    letter: str
    parent: str
    origin: Vector
    normal: Vector
    view: View
    faces: tuple[Face, ...]

    @property
    def label(self) -> str:
        return f"{self.letter}-{self.letter}"

    def moved(self, by: Point) -> SectionView:
        faces = tuple(tuple(tuple(p + by for p in loop) for loop in face) for face in self.faces)
        return SectionView(
            self.id, self.letter, self.parent, self.origin, self.normal, self.view.moved(by), faces
        )


def _plane_axes(parent: View, normal: Vector) -> tuple[Point, Point]:
    """On the parent view's sheet: the unit direction of the cutting-plane line and the unit direction the section
    is seen along, the normal's own projection reversed (the viewer is on the normal's side, the part behind)."""
    u = Point(dot(normal, parent.plan.right), -dot(normal, parent.plan.up))
    return Point(-u.y, u.x), Point(-u.x, -u.y)


def _line_ends(parent: View, origin: Vector, along: Point) -> tuple[Point, Point]:
    """The cutting-plane line's ends: the plane's trace on the parent view, past the part's outline on both sides."""
    here, box = parent.to_sheet(origin), parent.box
    corners = [Point(box.x0, box.y0), Point(box.x1, box.y0), Point(box.x0, box.y1), Point(box.x1, box.y1)]
    reach = [(c.x - here.x) * along.x + (c.y - here.y) * along.y for c in corners]
    return here + along.scaled(min(reach) - OVERSHOOT_MM), here + along.scaled(max(reach) + OVERSHOOT_MM)


def _arrow(end: Point, across: Point, seen: Point, owner: str) -> Polygon:
    """A filled arrowhead standing on the line's end, its tip first, pointing the way the section is seen."""
    tip = end + seen.scaled(ARROW_LENGTH_MM)
    base = (end + across.scaled(ARROW_HALF_WIDTH_MM), end - across.scaled(ARROW_HALF_WIDTH_MM))
    return Polygon((tip, *base), True, NARROW_MM, "section", owner)


def _letter(letter: str, end: Point, seen: Point, owner: str) -> Primitive:
    width, height = text_size(letter, LETTER_MM)
    reach = ARROW_LENGTH_MM + LETTER_GAP_MM
    centre = end + seen.scaled(reach) + Point(seen.x * width / 2, seen.y * height / 2)
    return text_at(
        letter, LETTER_MM, Point(centre.x - width / 2, centre.y - height / 2), Tag("section", owner)
    )


def plane_marks(parent: View, section: SectionView) -> list[Primitive]:
    """The marks on the parent view: the cutting-plane line, an arrowhead at each end and the letter beyond each."""
    owner, tag = section.id, Tag("section", section.id)
    along, seen = _plane_axes(parent, section.normal)
    start, end = _line_ends(parent, section.origin, along)
    inner = (start + along.scaled(END_LENGTH_MM), end - along.scaled(END_LENGTH_MM))
    marks: list[Primitive] = [
        line(start, inner[0], WIDE_MM, tag),
        line(inner[0], inner[1], NARROW_MM, tag, "chain"),
        line(inner[1], end, WIDE_MM, tag),
    ]
    for tip in (start, end):
        marks += [_arrow(tip, along, seen, owner), _letter(section.letter, tip, seen, owner)]
    return marks


def fill_primitives(section: SectionView) -> list[Primitive]:
    """The lining of the cut faces, or their solid fill when the part is thin, one lining for every face."""
    tag = Tag("hatch", section.id)
    faces = section.faces
    width = hatch.typical_width(faces)
    if hatch.is_thin(width):
        return [
            Polygon(points, True, SOLID_STROKE_MM, "hatch", section.id)
            for face in faces
            for points in hatch.trapezoids(face)
        ]
    angle, spacing = hatch.lining_angle_deg(faces), hatch.spacing_for(width)
    anchor = section.view.origin
    stripes = sum(hatch.stripe_count(face, angle, spacing, anchor) for face in faces)
    if stripes > MAX_ITEMS:
        message = (
            f"section {section.id}: its lining needs up to {stripes} lines; a sheet holds {MAX_ITEMS} items"
        )
        raise refused(OVER_BUDGET, message)
    return [
        line(piece.a, piece.b, NARROW_MM, tag)
        for face in faces
        for piece in hatch.hatch_lines(face, angle, spacing, anchor)
    ]


def label(section: SectionView) -> Primitive:
    """The view's label, "A-A", centred beneath it."""
    box = section.view.box
    width, _ = text_size(section.label, LABEL_MM)
    at = Point((box.x0 + box.x1) / 2 - width / 2, box.y1 + LABEL_GAP_MM)
    return text_at(section.label, LABEL_MM, at, Tag("section", section.id))


def section_primitives(sections: Sequence[SectionView], views: dict[str, View]) -> list[Primitive]:
    """Everything painted for the sections, in view order: the marks on each parent view, each section's fill and
    its label."""
    out: list[Primitive] = []
    for section in sections:
        out += plane_marks(views[section.parent], section)
        out += fill_primitives(section)
        out.append(label(section))
    return out


def extent(sections: Sequence[SectionView], primitives: Sequence[Primitive]) -> Box | None:
    """The box round the section views and their painted primitives; None for no sections."""
    boxes = [s.view.box for s in sections] + [p.box for p in primitives]
    if not boxes:
        return None
    return Box(
        min(b.x0 for b in boxes), min(b.y0 for b in boxes), max(b.x1 for b in boxes), max(b.y1 for b in boxes)
    )
