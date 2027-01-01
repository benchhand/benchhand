# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a part sheet holds of a record's values, judged before any build (limits audit, Drawing; beads bhn-it4fx,
bhn-lobti, bhn-sfyrf, bhn-fla3u, bhn-h3q4z, bhn-2nqrr, bhn-1q9hw; review of PR #1797 r1).

A painted value is taken in normalization form C, as the build sends it (``benchhand_provider.sheet_text``, whose
measure and fit the drawing provider paints by). One that then holds a character the sheet's font doesn't paint one
cell wide, a combining mark, a zero-width, format or control character among them, is ``drawing.text_unsupported``
by its code point. A title block value its cell can't hold at the field's size, shrunk down the ISO 3098-0 nominal
heights to 1.8 mm or wrapped at a space onto two lines is ``drawing.cell_unfit``. A value past the 200 characters
the drawing request and the painted list carry, a stated scale of the sheet or of a view that the sheet doesn't
draw, past three digits a side or outside 1:100 to 100:1, more than 100 notes on a sheet, the record's and those of
its clearance-only fits together, or a note past 195 characters, the 200 of its painted line less its number, are
``drawing.over_budget``. A sheet orientation or size the drawing layer doesn't draw, portrait or an ANSI size, is
``drawing.unsupported``, naming the values it draws, from its own tables (``benchhand_provider.sheet_support``). The
record checks refuse such a value where it is written (``record.edit``), the save's
``schema`` check fails on it, and a build plans no sheet of it, so it is never a drawing failure after a build.

Each walker below reads a document as its file holds it and skips a value of the wrong type, which the contract
check reports: reading stays tolerant."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_provider.sheet_support import ORIENTATIONS, SHEET_SIZES_MM
from benchhand_provider.sheet_text import (
    MAX_TEXT_CHARS,
    MAX_VALUE_CHARS,
    SIZES_MM,
    exact,
    fit_cell,
    normalised,
    one_line_max,
    two_lines_fit,
    unpainted,
)

CELL_UNFIT = "drawing.cell_unfit"
OVER_BUDGET = "drawing.over_budget"
TEXT_UNSUPPORTED = "drawing.text_unsupported"
UNSUPPORTED = "drawing.unsupported"


@dataclass(frozen=True)
class CellSpec:
    """A title block cell a record value is painted in: its label, width and height in mm, and the field's size."""

    label: str
    width: float
    height: float
    size: float


CELLS: Mapping[str, CellSpec] = {
    "title": CellSpec("Title", 120.0, 11.0, 5.0),
    "material": CellSpec("Material", 70.0, 9.0, 3.5),
    "finish": CellSpec("Finish", 110.0, 9.0, 3.5),
    "revision": CellSpec("Rev.", 20.0, 9.0, 3.5),
    "scale": CellSpec("Scale", 25.0, 9.0, 3.5),
    "general_tolerances": CellSpec("General tolerances", 55.0, 9.0, 3.5),
}
"""The drawing provider's ``titleblock.TITLE_CELLS`` and sizes of the fields a record supplies."""

MAX_SCALE_DIGITS, MAX_SCALE = 3, 100
MAX_NOTES = 100
"""``drawing/annotations``' bound on a sheet's notes, the record's and its clearance-only fits' together."""
MAX_NOTE_CHARS = MAX_TEXT_CHARS - len(f"{MAX_NOTES + 1}. ")
"""A painted text's 200 characters less the number of the last note, which follows the sheet's first note."""


@dataclass(frozen=True)
class Why:
    """Why a sheet can't hold a value: its finding code and the reason, worded after the value's name."""

    code: str
    text: str


def text_problem(text: str) -> Why | None:
    """``drawing.text_unsupported`` and why, for a normalised ``text`` with a character no sheet paints, or None."""
    char = unpainted(text)
    return (
        None
        if char is None
        else Why(TEXT_UNSUPPORTED, f"holds {char}, which a part sheet's font doesn't paint")
    )


def cell_problem(key: str, text: str) -> Why | None:
    """The code and why the title block's cell ``key`` can't hold ``text`` as the build sends it, or None."""
    text = normalised(text)
    unsupported = text_problem(text)
    if unsupported is not None:
        return unsupported
    cell = CELLS[key]
    if fit_cell(text, cell.width, cell.height, cell.size) is None:
        most = one_line_max(cell.width)
        wrap = " on two lines split at a space" if two_lines_fit(cell.height, SIZES_MM[-1]) else ""
        return Why(
            CELL_UNFIT,
            f"is {len(text):,} characters, which the title block's {cell.label} cell doesn't hold even at "
            f"{SIZES_MM[-1]:g} mm{wrap}: at most {most} on one line",
        )
    if len(text) > MAX_VALUE_CHARS:
        return Why(
            OVER_BUDGET,
            f"is {len(text):,} characters, past the {MAX_VALUE_CHARS} a title block value carries",
        )
    return None


def tolerance_text(policy: Mapping[str, Any]) -> str | None:
    """The General tolerances cell's text of a policy as the drawing provider paints it (``compose.general_tolerance``),
    or None for one whose values aren't of their type."""
    if policy.get("kind") == "standard":
        grade = policy.get("class")
        return f"ISO 2768-{grade}" if isinstance(grade, str) else None
    linear, angular = _number(policy.get("linear_mm")), _number(policy.get("angular_deg"))
    if linear is None or (angular is None and "angular_deg" in policy):
        return None
    text = f"\u00b1{exact(linear)} mm"
    return text if angular is None else f"{text}, \u00b1{exact(angular)}\u00b0"


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def scale_problem(text: str) -> str | None:
    """Why the sheet doesn't draw the stated scale ``n:d``, or None: past three digits a side, or outside 1:100 to
    100:1 (the drawing provider's ``compose._scale``). ``auto`` and a value that isn't ``n:d`` in ASCII digits are
    the contract's. No side is parsed before its length is known to be within three digits."""
    numerator, colon, denominator = text.partition(":")
    if not (colon and _digits(numerator) and _digits(denominator)):
        return None
    if len(numerator) > MAX_SCALE_DIGITS or len(denominator) > MAX_SCALE_DIGITS:
        return f"is {text[:16]}, past the {MAX_SCALE_DIGITS} digits a side of the scales a sheet draws, 1:100 to 100:1"
    if int(denominator) == 0:
        return None
    if not 1 / MAX_SCALE <= int(numerator) / int(denominator) <= MAX_SCALE:
        return f"is {text}, outside the scales a sheet draws, 1:100 to 100:1"
    return None


def stated_scales(drawing: Mapping[str, Any]) -> Iterator[tuple[tuple[str | int, ...], object]]:
    """Each scale a part's ``[drawing]`` table states, with its place: the sheet's, then each view's, a detail's
    too, which the drawing provider bounds alike (``compose._sheet_intent``, ``_view_scales``, ``detail_draw``)."""
    sheet = drawing.get("sheet")
    if isinstance(sheet, Mapping) and "scale" in sheet:
        yield ("drawing", "sheet", "scale"), sheet.get("scale")
    views = drawing.get("views")
    for index, view in enumerate(views if isinstance(views, list) else ()):
        if isinstance(view, Mapping) and "scale" in view:
            yield ("drawing", "views", index, "scale"), view.get("scale")


def note_problem(text: str) -> Why | None:
    """The code and why a sheet can't paint the note ``text`` as the build sends it, or None."""
    text = normalised(text)
    unsupported = text_problem(text)
    if unsupported is not None:
        return unsupported
    if len(text) > MAX_NOTE_CHARS:
        return Why(
            OVER_BUDGET,
            f"is {len(text):,} characters, past the {MAX_NOTE_CHARS} a sheet's note line holds after its number",
        )
    return None


def notes_count_problem(count: int, added: int = 0) -> str | None:
    """Why a sheet can't hold ``count`` record notes and ``added`` notes of clearance-only fits, or None."""
    if count + added <= MAX_NOTES:
        return None
    fits = f" and {added:,} of its clearance-only fits" if added else ""
    return f"holds {count:,} notes{fits}, past the {MAX_NOTES} a sheet's annotation model holds"


@dataclass(frozen=True)
class Problem:
    """A value a part sheet can't hold: its code, its place in its file and why. ``count`` is the list's length for
    a list that holds too many notes, so an edit that grows it is told from one that doesn't."""

    code: str
    at: tuple[str | int, ...]
    text: str
    why: str
    count: int = 0

    @property
    def field(self) -> str:
        """The value's place as a dotted name, such as ``drawing.notes[2].text``."""
        name = ""
        for part in self.at:
            name += f"[{part}]" if isinstance(part, int) else (f".{part}" if name else part)
        return name

    def message(self, path: str) -> str:
        return f"{path} {self.field} {self.why}, so no part sheet can be drawn with it"


def _cell(key: str, at: tuple[str | int, ...], value: object) -> Iterator[Problem]:
    if isinstance(value, str):
        found = cell_problem(key, value)
        if found is not None:
            yield Problem(found.code, at, value, found.text)


def _scales(drawing: Mapping[str, Any]) -> Iterator[Problem]:
    for at, value in stated_scales(drawing):
        why = scale_problem(value) if isinstance(value, str) else None
        if isinstance(value, str) and why is not None:
            yield Problem(OVER_BUDGET, at, value, why)


def _undrawn(value: str, drawn: Sequence[str]) -> str:
    return f"is {value}, which the sheet layer doesn't draw: it draws {', '.join(drawn)}"


def sheet_table_problems(sheet: object, at: tuple[str | int, ...]) -> Iterator[Problem]:
    """An orientation or a sheet size of a ``[drawing.sheet]`` or ``default_sheet`` table that the drawing layer
    doesn't draw, with the values it draws, from its own tables (``benchhand_provider.sheet_support``; bead
    bhn-tokcz): the record's contract names more than the layer draws yet."""
    if not isinstance(sheet, Mapping):
        return
    orientation = sheet.get("orientation")
    if isinstance(orientation, str) and orientation not in ORIENTATIONS:
        yield Problem(UNSUPPORTED, (*at, "orientation"), orientation, _undrawn(orientation, ORIENTATIONS))
    sizes = sheet.get("sizes")
    for index, size in enumerate(sizes if isinstance(sizes, list) else []):
        if isinstance(size, str) and size not in SHEET_SIZES_MM:
            yield Problem(UNSUPPORTED, (*at, "sizes", index), size, _undrawn(size, tuple(SHEET_SIZES_MM)))


def _notes(notes: Sequence[object], added: int) -> Iterator[Problem]:
    why = notes_count_problem(len(notes), added)
    if why is not None:
        yield Problem(OVER_BUDGET, ("drawing", "notes"), "", why, len(notes) + added)
    for index, note in enumerate(notes):
        text = note.get("text") if isinstance(note, Mapping) else None
        found = note_problem(text) if isinstance(text, str) else None
        if isinstance(text, str) and found is not None:
            yield Problem(found.code, ("drawing", "notes", index, "text"), text, found.text)


def part_problems(document: Mapping[str, Any], added_notes: int = 0) -> list[Problem]:
    """What a part's sheet can't hold of its ``part.toml``: its title and finish, its stated scales and its notes,
    with ``added_notes`` the notes of its clearance-only fits, for a part with a ``[drawing]`` table, which alone has
    a sheet."""
    drawing = document.get("drawing")
    if not isinstance(drawing, Mapping):
        return []
    found = [*_cell("title", ("title",), document.get("title"))]
    found += _cell("finish", ("finish",), document.get("finish"))
    found += _scales(drawing)
    found += sheet_table_problems(drawing.get("sheet"), ("drawing", "sheet"))
    notes = drawing.get("notes")
    found += _notes(notes if isinstance(notes, list) else [], added_notes)
    return found


def draws_sheets(settings: Mapping[str, Any]) -> bool:
    """Whether ``benchhand.toml``'s document has the ``[drawing]`` defaults every part sheet takes."""
    return isinstance(settings.get("drawing"), Mapping)


def draws_sheet(settings: Mapping[str, Any], part: Mapping[str, Any], drawing: object) -> bool:
    """Whether a build draws the sheet of a part whose document is ``part`` and whose ``[drawing]`` table is
    ``drawing``: a made part with that table, in a project whose ``settings`` have the defaults
    (``kernel.sheet_stage.plan_sheets``)."""
    return draws_sheets(settings) and part.get("supply") == "make" and isinstance(drawing, Mapping)


def materials_problems(document: Mapping[str, Any], settings: Mapping[str, Any]) -> list[Problem]:
    """Each material's ``name`` that the Material cell can't hold, in a project whose ``settings`` draw sheets: any
    part may draw in it."""
    if not draws_sheets(settings):
        return []
    found: list[Problem] = []
    for key, material in document.items():
        if isinstance(material, Mapping):
            found += _cell("material", (str(key), "name"), material.get("name"))
    return found


def settings_problems(document: Mapping[str, Any]) -> list[Problem]:
    """What a sheet can't hold of ``benchhand.toml``'s ``[drawing]``: its default stated scale, and each tolerance
    policy's text in the General tolerances cell, since any part may name it."""
    drawing = document.get("drawing")
    if not isinstance(drawing, Mapping):
        return []
    found: list[Problem] = []
    sheet = drawing.get("default_sheet")
    found.extend(sheet_table_problems(sheet, ("drawing", "default_sheet")))
    if isinstance(sheet, Mapping) and isinstance(sheet.get("scale"), str):
        why = scale_problem(sheet["scale"])
        if why is not None:
            found.append(Problem(OVER_BUDGET, ("drawing", "default_sheet", "scale"), sheet["scale"], why))
    policies = drawing.get("tolerance_policies")
    for name, policy in (policies if isinstance(policies, Mapping) else {}).items():
        text = tolerance_text(policy) if isinstance(policy, Mapping) else None
        if text is not None:
            found += _cell("general_tolerances", ("drawing", "tolerance_policies", str(name)), text)
    return found


def revision_problem(version: str) -> Why | None:
    """The code and why the Rev. cell can't hold the version's semver, or None."""
    return cell_problem("revision", version)
