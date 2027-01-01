# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A rear view out of its projected place (ISO 5456-2 reference arrangement; ported from the prototype's
``drawing._relieve``, ``reference/skills/cad-drawings/tests/test_view_planning.py:99-110``).

A rear view goes right of every other orthographic view, in the principal's row. When that row doesn't fit the sheet
(``compose``), the rear view is packed below the other views instead, and those keep their projected places. It is
then lettered: a reference arrow on the first view in record order that sees the rear view's direction in its plane
(its base), pointing the way the rear view is seen, with the letter beyond its tail, and the same letter over the rear
view. The letter is the first the detail and section views and the datum features don't take, so a letter still
names one view of the sheet. A view off sheet 1 (``pages``, bead bhn-ap1t7) is lettered the same way, its arrow on the
first view of sheet 1 in its projected place that sees its direction in its plane (``off_sheet``), and each end names
the other's sheet (``locator``): "SHEET 2" beyond the letter by the arrow, "SHEET 1" after the letter over the view.
A sheet whose other views all look along the rear view's direction has no base, so its rear view isn't relieved. The
arrow is a filled polygon and a line of role ``arrow``, the letters and locators texts of role ``label``, all owned by
``view_<id>``: ``check_reference`` reads them from the painted list."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_kernel.drawing.detail import LETTERS, letters
from benchhand_kernel.drawing.findings import CHARACTERISTIC_MISSING, UNSUPPORTED, Finding, refused
from benchhand_kernel.drawing.geometry import Point
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive, Tag, Text, line, text_at, text_size
from benchhand_kernel.drawing.resolved import dot

NARROW_MM = 0.25  # ISO 128-20, the 0.5 group
ARROW_LENGTH_MM, ARROW_HALF_WIDTH_MM = 5.0, 1.5
SHAFT_MM = 10.0  # the arrow's whole length, head and shaft
ARROW_GAP_MM = 5.0  # between the base view's outline and the arrow's tip
LETTER_MM, LETTER_GAP_MM, LABEL_GAP_MM = 5.0, 1.0, 4.0
LOCATOR_MM = 2.5  # a sheet locator's height: ISO 3098-0's smallest, as it stands by the letter


def locator(number: int) -> str:
    """The text that names sheet ``number`` at one end of a reference between two sheets (PR #1780 review r1)."""
    return f"SHEET {number}"


def beyond(text: Text, seen: Point, words: str, tag: Tag) -> Text:
    """``words`` at ``LOCATOR_MM`` beyond ``text`` along the unit ``seen``, a letter gap from its box: away from the
    mark ``text`` stands beyond, so a locator never crosses its arrow."""
    width, height = text_size(words, LOCATOR_MM)
    box = text.box
    centre = Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    reach = Point(
        seen.x * ((box.x1 - box.x0) / 2 + LETTER_GAP_MM + width / 2),
        seen.y * ((box.y1 - box.y0) / 2 + LETTER_GAP_MM + height / 2),
    )
    at = centre + reach
    return text_at(words, LOCATOR_MM, Point(at.x - width / 2, at.y - height / 2), tag)


@dataclass(frozen=True)
class Reference:
    """A view packed out of its projected place: its id, the view its reference arrow stands on, and its letter."""

    view: str
    base: str
    letter: str

    @property
    def owner(self) -> str:
        return f"view_{self.view}"


def _rear(views: Mapping[str, View]) -> View | None:
    return next((v for v in views.values() if v.plan.beside == "rear" and v.plan.sheet == 1), None)


def _base(views: Mapping[str, View], rear: View) -> View | None:
    """The first view in record order that sees the rear view's direction in its plane."""
    return next(
        (
            v
            for v in views.values()
            if v.plan.id != rear.plan.id and abs(dot(v.plan.direction, rear.plan.direction)) <= 1e-9
        ),
        None,
    )


def free_letter(drawing: Any, taken: Iterable[str] = ()) -> str:
    """The first letter no detail or section view takes, no datum feature's label, nor ``taken``. ``compose`` bounds
    the views at 16, and the datums at 26 labels, of which a part names few."""
    used = set(letters(drawing).values()) | set(drawing.datum_features or {}) | set(taken)
    return next(letter for letter in LETTERS if letter not in used)


def _host(views: Mapping[str, View], view: View, lettered: Iterable[str]) -> View | None:
    """The view that carries the reference arrow of ``view``, off sheet 1 (the prototype's ``arrow_host``): the
    first, in record order, of the views on sheet 1 that no letter names, which sees its direction in its plane, so
    the arrow never stands where a view's own letter does."""
    named = set(lettered)
    return next(
        (
            v
            for v in views.values()
            if v.plan.sheet == 1
            and v.plan.id not in named
            and v.plan.id != view.plan.id
            and abs(dot(v.plan.direction, view.plan.direction)) <= 1e-9
        ),
        None,
    )


def names_all(views: Mapping[str, View], lettered: Iterable[str]) -> bool:
    """Whether each view off sheet 1 has a view to carry its reference arrow, with ``lettered`` the views out of
    their projected place on sheet 1."""
    named = set(lettered) | {key for key, v in views.items() if v.plan.sheet != 1}
    return all(_host(views, v, named) is not None for v in views.values() if v.plan.sheet != 1)


def off_sheet(views: Mapping[str, View], drawing: Any, taken: Sequence[Reference]) -> list[Reference]:
    """A reference for each orthographic view off sheet 1 that ``taken`` doesn't name (bead bhn-ap1t7): its letter,
    the first free one, and its arrow on its host (``_host``). ``drawing.unsupported`` for one that no view can host,
    so no arrow can name it."""
    out = list(taken)
    named = {r.view for r in taken} | {key for key, v in views.items() if v.plan.sheet != 1}
    for view in views.values():
        if view.plan.sheet == 1 or any(r.view == view.plan.id for r in out):
            continue
        base = _host(views, view, named)
        if base is None:
            raise refused(
                UNSUPPORTED,
                f"view {view.plan.id}: sheet {view.plan.sheet}: no view on sheet 1 in its projected place sees its "
                "direction in its plane, so no reference arrow can name it off sheet 1",
            )
        out.append(Reference(view.plan.id, base.plan.id, free_letter(drawing, [r.letter for r in out])))
    return out[len(taken) :]


def relieve(views: Mapping[str, View], drawing: Any, gap: float) -> tuple[dict[str, View], Reference] | None:
    """``views``, the orthographic views placed in their row, with the rear view packed ``gap`` below every other,
    level with the leftmost, and room for its letter over it; None when the sheet has no rear view or no base for its
    arrow. The other views keep their places, and the views their record order."""
    rear = _rear(views)
    base = _base(views, rear) if rear is not None else None
    if rear is None or base is None:
        return None
    others = [v.box for v in views.values() if v is not rear and v.plan.sheet == 1]
    top = max(b.y1 for b in others) + gap + LETTER_MM + LABEL_GAP_MM
    moved = rear.moved(Point(min(b.x0 for b in others) - rear.box.x0, top - rear.box.y0))
    relieved = {key: moved if view is rear else view for key, view in views.items()}
    return relieved, Reference(rear.plan.id, base.plan.id, free_letter(drawing))


def _seen(reference: Reference, views: Mapping[str, View]) -> Point:
    """The sheet direction on the base view toward the rear view's viewer: the arrow points back along it."""
    direction, base = views[reference.view].plan.direction, views[reference.base].plan
    return Point(dot(direction, base.right), -dot(direction, base.up))


def _letter(letter: str, beyond: Point, seen: Point, tag: Tag) -> Text:
    width, height = text_size(letter, LETTER_MM)
    centre = beyond + seen.scaled(LETTER_GAP_MM) + Point(seen.x * width / 2, seen.y * height / 2)
    return text_at(letter, LETTER_MM, Point(centre.x - width / 2, centre.y - height / 2), tag)


def reference_marks(references: Sequence[Reference], views: Mapping[str, View]) -> list[Primitive]:
    """Each relieved view's reference arrow on its base view, beyond the middle of the base's outline on the side the
    viewer stands, its tip toward the outline, the letter beyond its tail, and the letter over the relieved view."""
    out: list[Primitive] = []
    for reference in references:
        seen, box = _seen(reference, views), views[reference.base].box
        middle = Point(
            (box.x0 + box.x1) / 2 + seen.x * box.width / 2, (box.y0 + box.y1) / 2 + seen.y * box.height / 2
        )
        tip = middle + seen.scaled(ARROW_GAP_MM)
        neck, tail = tip + seen.scaled(ARROW_LENGTH_MM), tip + seen.scaled(SHAFT_MM)
        across = Point(-seen.y, seen.x).scaled(ARROW_HALF_WIDTH_MM)
        arrows, labels = Tag("arrow", reference.owner), Tag("label", reference.owner)
        letter = _letter(reference.letter, tail, seen, labels)
        out += [
            Polygon((tip, neck + across, neck - across), True, NARROW_MM, "arrow", reference.owner),
            line(neck, tail, NARROW_MM, arrows),
            letter,
        ]
        here, there = views[reference.base].plan.sheet, views[reference.view].plan.sheet
        if here != there:
            out.append(beyond(letter, seen, locator(there), labels))
        view = views[reference.view].box
        width, _ = text_size(reference.letter, LETTER_MM)
        at = Point((view.x0 + view.x1) / 2 - width / 2, view.y0 - LABEL_GAP_MM - LETTER_MM)
        over = text_at(reference.letter, LETTER_MM, at, labels)
        out.append(over)
        if here != there:
            words = locator(here)
            out.append(text_at(words, LOCATOR_MM, Point(over.box.x1 + LETTER_GAP_MM, at.y), labels))
    return out


def _in_row(view: View, views: Mapping[str, View]) -> bool:
    """Whether the rear view stands in its projected place: level with the principal, right of every other view."""
    principal = next(iter(views.values()))
    others = [v.box.x1 for v in views.values() if v is not view and v.plan.sheet == view.plan.sheet]
    return abs(view.origin.y - principal.origin.y) <= 1e-6 and view.box.x0 >= max(others)


def _painted(painted: Sequence[Primitive], owner: str) -> tuple[list[Polygon], list[Line], list[Text]]:
    own = [p for p in painted if p.owner == owner]
    heads = [p for p in own if isinstance(p, Polygon) and p.role == "arrow" and p.filled]
    shafts = [p for p in own if isinstance(p, Line) and p.role == "arrow"]
    return heads, shafts, [p for p in own if isinstance(p, Text) and p.role == "label"]


def _reference_message(
    reference: Reference | None, view: View, views: Mapping[str, View], painted
) -> str | None:
    """Why a rear view out of its place isn't lettered as the reference arrangement asks, or None."""
    where = f"view {view.plan.id}: out of its projected place"
    if reference is None:
        return f"{where}, with no reference arrow and letter"
    expected = reference_marks([reference], views)
    heads, shafts, texts = _painted(painted, reference.owner)
    want_heads, want_shafts, want_texts = _painted(expected, reference.owner)
    letters = [(t.text, t.box) for t in texts if t.text == reference.letter]
    if letters != [(t.text, t.box) for t in want_texts if t.text == reference.letter]:
        return f"{where}: the sheet doesn't paint its letter {reference.letter} over it and by its arrow"
    if [(t.text, t.box) for t in texts] != [(t.text, t.box) for t in want_texts]:
        here, there = views[reference.base].plan.sheet, view.plan.sheet
        named = f"sheet {there} by its arrow on {reference.base} and sheet {here} over it"
        return f"{where}: the sheet doesn't name {named}"
    if [h.points for h in heads] != [h.points for h in want_heads] or [s.segment for s in shafts] != [
        s.segment for s in want_shafts
    ]:
        return f"{where}: the sheet paints no reference arrow on {reference.base} pointing the way it is seen"
    return None


def check_reference(
    views: Mapping[str, View], references: Sequence[Reference], painted: Sequence[Primitive]
) -> list[Finding]:
    """Each rear view out of its projected place, and each view off sheet 1, with its letter over it and its reference
    arrow with that letter on its base view, the arrow pointing the way the view is seen, and each end of a reference
    between two sheets naming the other's sheet, as the painted list holds them."""
    by_view = {r.view: r for r in references}
    findings = []
    for view in views.values():
        placed = view.plan.beside != "rear" or _in_row(view, views)
        if view.plan.sheet == 1 and placed and view.plan.id not in by_view:
            continue
        message = _reference_message(by_view.get(view.plan.id), view, views, painted)
        if message is not None:
            findings.append(Finding(CHARACTERISTIC_MISSING, message))
    return findings
