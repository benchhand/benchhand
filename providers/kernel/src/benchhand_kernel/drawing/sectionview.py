# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A section view on a part sheet and what the layer paints for it, kernel-free (design-v8.7 §10 Part sheets, Section
views [O24]; ADR-0029 decision 2 as amended).

The view itself is drawn by ``section`` (build123d). Here are its cut faces in sheet millimetres and the primitives
painted for it:

- on the **parent view**, the cutting-plane line: a thin chain line with a wide stroke at each end, the plane's trace
  across the parent view's outline, clipped to the box round it and running past it by 8 mm on both sides, an
  arrowhead at each end pointing the way the section is seen, and the section's letter beyond each arrowhead
  (ISO 128-40), and, when the section is on another sheet (bead bhn-ap1t7), that sheet's locator beside the first
  letter, away from the line;
- on the **section view**, each cut face's lining or solid fill (``hatch``), and the label "A-A" beneath it, with its
  parent view's sheet's locator beneath that when the parent view is on another sheet.

The marks and the fills are functions of the final positions of the views. The marks are drawn before the sheet is
centred, for the placer and the sheet's extent, and again after it; the fills, which lie on the section view, only
after it, each piece counted against the sheet's items as it is made, so a fill past the budget stops there. The checks
hold the painted list to the same functions."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from benchhand_kernel.drawing import hatch
from benchhand_kernel.drawing.findings import OVER_BUDGET, DrawingRefused, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.hatch import Face
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Polygon, Primitive, Tag, Text, line, text_at, text_size
from benchhand_kernel.drawing.reference import LOCATOR_MM, beyond, locator
from benchhand_kernel.drawing.resolved import Vector, dot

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


def _clip(here: Point, along: Point, box: Box) -> tuple[float, float]:
    """Where the line through ``here`` along the unit ``along`` enters and leaves the box, as distances along it
    (Liang-Barsky); both 0 when it misses the box."""
    low, high = -math.inf, math.inf
    for start, step, lo, hi in ((here.x, along.x, box.x0, box.x1), (here.y, along.y, box.y0, box.y1)):
        if abs(step) < 1e-12:
            if not lo <= start <= hi:
                return 0.0, 0.0
            continue
        first, second = sorted(((lo - start) / step, (hi - start) / step))
        low, high = max(low, first), min(high, second)
    return (low, high) if low <= high else (0.0, 0.0)


def _line_ends(parent: View, origin: Vector, along: Point) -> tuple[Point, Point]:
    """The cutting-plane line's ends: the plane's trace across the parent view's outline, clipped to the box round it,
    and past it by the overshoot on both sides."""
    here = parent.to_sheet(origin)
    enter, leave = _clip(here, along, parent.box)
    return here + along.scaled(enter - OVERSHOOT_MM), here + along.scaled(leave + OVERSHOOT_MM)


def _arrow(end: Point, across: Point, seen: Point, owner: str) -> Polygon:
    """A filled arrowhead standing on the line's end, its tip first, pointing the way the section is seen."""
    tip = end + seen.scaled(ARROW_LENGTH_MM)
    base = (end + across.scaled(ARROW_HALF_WIDTH_MM), end - across.scaled(ARROW_HALF_WIDTH_MM))
    return Polygon((tip, *base), True, NARROW_MM, "section", owner)


def _letter(letter: str, end: Point, seen: Point, owner: str) -> Text:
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
    letters = [_letter(section.letter, tip, seen, owner) for tip in (start, end)]
    for tip, letter in zip((start, end), letters, strict=True):
        marks += [_arrow(tip, along, seen, owner), letter]
    there = section.view.plan.sheet
    if there != parent.plan.sheet:
        marks.append(beyond(letters[0], along.scaled(-1.0), locator(there), tag))
    return marks


def _over_budget(section: SectionView, budget: int) -> DrawingRefused:
    message = f"section {section.id}: its lining or solid fill needs more than the {budget} items the sheet has left"
    return refused(OVER_BUDGET, message)


def _fill_pieces(section: SectionView) -> Iterator[Primitive]:
    tag = Tag("hatch", section.id)
    faces = section.faces
    width = hatch.typical_width(faces)
    if hatch.is_thin(width):
        for face in faces:
            for points in hatch.iter_trapezoids(face):
                yield Polygon(points, True, SOLID_STROKE_MM, "hatch", section.id)
        return
    angle, spacing = hatch.lining_angle_deg(faces), hatch.spacing_for(width)
    anchor = section.view.origin
    for face in faces:
        for piece in hatch.iter_hatch_lines(face, angle, spacing, anchor):
            yield line(piece.a, piece.b, NARROW_MM, tag)


def fill_primitives(section: SectionView, budget: int = MAX_ITEMS) -> list[Primitive]:
    """The lining of the cut faces, or their solid fill when the part is thin, one lining for every face.
    ``drawing.over_budget`` as soon as it needs more than ``budget`` items, before the rest is made."""
    out: list[Primitive] = []
    for piece in _fill_pieces(section):
        if len(out) >= budget:
            raise _over_budget(section, budget)
        out.append(piece)
    return out


def label(section: SectionView) -> Primitive:
    """The view's label, "A-A", centred beneath it."""
    box = section.view.box
    width, _ = text_size(section.label, LABEL_MM)
    at = Point((box.x0 + box.x1) / 2 - width / 2, box.y1 + LABEL_GAP_MM)
    return text_at(section.label, LABEL_MM, at, Tag("section", section.id))


def labels(section: SectionView, parent: View) -> list[Primitive]:
    """The view's label, and beneath it, when its parent view is on another sheet, that sheet's locator."""
    caption = label(section)
    if section.view.plan.sheet == parent.plan.sheet:
        return [caption]
    words = locator(parent.plan.sheet)
    width, _ = text_size(words, LOCATOR_MM)
    box = caption.box
    at = Point((box.x0 + box.x1) / 2 - width / 2, box.y1 + LETTER_GAP_MM)
    return [caption, text_at(words, LOCATOR_MM, at, Tag("section", section.id))]


def section_marks(sections: Sequence[SectionView], views: dict[str, View]) -> list[Primitive]:
    """The marks painted for the sections, in view order: the marks on each parent view and each section's labels."""
    out: list[Primitive] = []
    for section in sections:
        parent = views[section.parent]
        out += plane_marks(parent, section)
        out += labels(section, parent)
    return out


def section_fills(sections: Sequence[SectionView], budget: int = MAX_ITEMS) -> list[Primitive]:
    """Each section's fill, in view order, all of them within one ``budget`` of painted items."""
    out: list[Primitive] = []
    for section in sections:
        out += fill_primitives(section, budget - len(out))
    return out


def extent(sections: Sequence[SectionView], primitives: Sequence[Primitive]) -> Box | None:
    """The box round the section views, their cut faces, which their fills lie on, and the painted primitives; None
    for none of them."""
    boxes = [s.view.box for s in sections] + [p.box for p in primitives]
    boxes += [Box.around([p for loop in face for p in loop]) for s in sections for face in s.faces]
    if not boxes:
        return None
    return Box(
        min(b.x0 for b in boxes), min(b.y0 for b in boxes), max(b.x1 for b in boxes), max(b.y1 for b in boxes)
    )
