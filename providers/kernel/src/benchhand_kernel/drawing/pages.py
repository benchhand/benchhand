# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part drawn on several sheets (design-v8.8 §M6.4d; bead bhn-ap1t7; ported from the prototype's
``part_views.plan_views``, ``drawing._relieve`` and ``drawing.arrange``, ``reference/skills/cad-drawings/tests/
test_view_planning.py:62-74,112-133``).

A view is on the sheet its record's ``sheet`` names, sheet 1 when it names none, and a detail view on its parent's.
The principal view is on sheet 1 (``plan``), and the sheets the views fill are numbered from 1 with none skipped
(:func:`refuse_gaps`). Sheet 1 keeps the projection method's places. Each further sheet has no principal view, so it
packs its views in a row, the largest first, from its top left; the sheet then centres them in its drawing area. A
view off sheet 1 is named as a rear view out of its place is (``reference``): a letter over it, and a reference arrow
with that letter on a view that sees its direction in its plane.

Every sheet is laid out in one plane, sheet ``n``'s content offset by :func:`offset`, ``PITCH_MM`` along both axes, so
one placer gives each annotation one view of the whole drawing, and no annotation of one sheet meets another sheet's.
:func:`page_of` reads the sheet of a painted item from where it lies; ``sheet.painted_list`` gives each sheet its own
page coordinates.

With ``multi_sheet = true`` (:func:`spilled`), a sheet whose views and annotations don't fit sends its last view, in
record order, other than the principal view and a view its record pins to its sheet (:func:`pinned`), to the next
sheet, with the detail views on it; a view alone on its sheet stays, and the sheet size is then the next one tried."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from benchhand_kernel.drawing.detail import DetailView
from benchhand_kernel.drawing.findings import TABLE_INVALID, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.sectionview import SectionView

PITCH_MM = float(2**20)
"""How far apart, along x and along y, two sheets lie in the layout plane: past any drawing a sheet holds, and a power
of two, so a sheet's offset adds and subtracts with no more than a rounding of its last bit."""
MAX_SHEETS = 16  # one view on each sheet, at most, of the 16 a drawing holds


def offset(number: int) -> Point:
    """Where sheet ``number``'s page coordinates start in the layout plane."""
    return Point((number - 1) * PITCH_MM, (number - 1) * PITCH_MM)


def page_of(box: Box) -> int:
    """The sheet whose part of the layout plane holds ``box``'s centre."""
    return max(1, round((box.x0 + box.x1) / 2 / PITCH_MM) + 1)


def refuse_gaps(numbers: Iterable[int]) -> None:
    """``drawing.table_invalid`` when the sheets the views fill skip a number."""
    used = sorted(set(numbers))
    if used != list(range(1, len(used) + 1)):
        raise refused(TABLE_INVALID, f"the drawing's views fill sheets {used}; number them 1 to {len(used)}")


def on_sheet[V: View](view: V, number: int) -> V:
    """``view`` on sheet ``number``."""
    return replace(view, plan=replace(view.plan, sheet=number))


def section_on(section: SectionView, number: int) -> SectionView:
    return replace(section, view=on_sheet(section.view, number))


def packed(views: Mapping[str, View], gap: float, head: float) -> dict[str, View]:
    """``views`` with each further sheet's in a row from its top left, the largest first, ``gap`` apart and ``head``
    below the row's top, the room for each letter over its view; sheet 1's as they are, and the record order kept."""
    out = dict(views)
    numbers = sorted({v.plan.sheet for v in views.values() if v.plan.sheet > 1})
    for number in numbers:
        here = [v for v in views.values() if v.plan.sheet == number]
        start = offset(number)
        x, top = start.x, start.y + head
        for view in sorted(here, key=lambda v: -v.box.width * v.box.height):
            moved = view.moved(Point(x - view.box.x0, top - view.box.y0))
            out[view.plan.id] = moved
            x = moved.box.x1 + gap
    return {key: out[key] for key in views}


def sheets_of(views: Iterable[View]) -> int:
    """How many sheets ``views`` fill."""
    return max((v.plan.sheet for v in views), default=1)


def pinned(records: Iterable[Any], details: Iterable[DetailView] = ()) -> frozenset[str]:
    """The views whose records name their ``sheet``, and the parent view of each of ``details`` that is one, which
    carries the detail with it: no overflow moves them (PR #1780 review r1)."""
    named = {r.id for r in records if r.sheet is not None}
    return frozenset(named | {d.parent for d in details if d.plan.id in named})


def movable(
    local: Mapping[str, View],
    sections: Sequence[SectionView],
    number: int,
    nameable: Callable[[str], bool],
    fixed: Collection[str] = frozenset(),
) -> str | None:
    """The view sheet ``number`` sends to the next sheet when it doesn't fit: its last view in record order, a section
    or an orthographic one other than the principal view, that isn't ``fixed`` (:func:`pinned`), and for which
    ``nameable`` holds (every view off sheet 1 keeps a view to carry its reference arrow with it sent on); None when
    the sheet holds one such view or less, as a view alone on a sheet stays, or when every such view is ``fixed``."""
    principal = next(iter(local))
    ordinary = [key for key, v in local.items() if v.plan.sheet == number and not isinstance(v, DetailView)]
    cut = [s.id for s in sections if s.view.plan.sheet == number]
    if len(ordinary) + len(cut) < 2 or number >= MAX_SHEETS:
        return None
    candidates = [key for key in ordinary if key != principal and key not in fixed and nameable(key)]
    candidates += [key for key in cut if key not in fixed]
    return candidates[-1] if candidates else None


def spilled(
    local: Mapping[str, View],
    details: Sequence[DetailView],
    sections: Sequence[SectionView],
    moving: str,
) -> tuple[dict[str, View], list[DetailView], list[SectionView]]:
    """The views with ``moving``, and the detail views on it, one sheet on."""
    section = next((s for s in sections if s.id == moving), None)
    if section is not None:
        number = section.view.plan.sheet + 1
        return dict(local), list(details), [section_on(s, number) if s is section else s for s in sections]
    number = local[moving].plan.sheet + 1
    views = {key: on_sheet(v, number) if key == moving else v for key, v in local.items()}
    moved = [on_sheet(d, number) if d.parent == moving else d for d in details]
    return views, moved, list(sections)
