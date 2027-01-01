# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a part sheet holds of a record's values, judged before any build (limits audit, Drawing; beads bhn-it4fx,
bhn-lobti, bhn-sfyrf, bhn-fla3u, bhn-h3q4z, bhn-2nqrr, bhn-1q9hw).

The title block's cells fit their values as the drawing provider paints them (``benchhand_kernel.drawing.cellfit``,
whose fit this is, kept equal to it by ``tests/drawing/test_cellfit_parity.py``): at the field's size, else shrunk down
the ISO 3098-0 nominal heights to 1.8 mm, else wrapped at a space onto two lines. A value that fits none of these is
``drawing.cell_unfit``. A stated scale the sheet doesn't draw, past three digits a side or outside 1:100 to 100:1,
and more than 100 notes or a note past 500 characters, the bounds of the annotation model, are
``drawing.over_budget``. The record checks refuse such a value where it is written (``record.edit``), the save's
``schema`` check fails on it, and a build plans no sheet of it, so it is never a drawing failure after a build.

Each walker below reads a document as its file holds it and skips a value of the wrong type, which the contract
check reports: reading stays tolerant."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

CELL_UNFIT = "drawing.cell_unfit"
OVER_BUDGET = "drawing.over_budget"

ADVANCE_EM = 1233 / 2048
"""DejaVu Sans Mono's advance, the drawing provider's ``primitives.ADVANCE_EM``."""
SIZES_MM = (5.0, 3.5, 2.5, 1.8)
LEFT_MM, RIGHT_MM, BOTTOM_MM = 1.0, 0.5, 0.8
LABEL_MM, LABEL_TOP_MM, LABEL_GAP_MM = 1.8, 0.6, 0.2
LEADING = 0.2
MAX_LINES = 2
_EPSILON = 1e-9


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
"""The drawing provider's ``compose.TITLE_CELLS`` and sizes of the fields a record supplies."""

MAX_SCALE_DIGITS, MAX_SCALE = 3, 100
MAX_NOTES, MAX_NOTE_CHARS = 100, 500
"""``drawing/annotations``' bounds: 100 notes, each at most 500 characters."""


@dataclass(frozen=True)
class CellFit:
    size: float
    lines: tuple[str, ...]


def line_fits(text: str, width: float, size: float) -> bool:
    return len(text) * ADVANCE_EM * size <= width - LEFT_MM - RIGHT_MM + _EPSILON


def two_lines_fit(height: float, size: float) -> bool:
    room = height - BOTTOM_MM - LABEL_TOP_MM - LABEL_MM - LABEL_GAP_MM
    return (MAX_LINES + LEADING) * size <= room + _EPSILON


def _wrapped(text: str, width: float, size: float) -> tuple[str, str] | None:
    for at in range(len(text) - 1, 0, -1):
        if text[at] == " " and line_fits(text[:at], width, size):
            rest = text[at + 1 :]
            return (text[:at], rest) if rest and line_fits(rest, width, size) else None
    return None


def fit_cell(text: str, width: float, height: float, size: float) -> CellFit | None:
    """The drawing provider's ``cellfit.fit_cell``: one line at the largest size from ``size`` down, else two."""
    sizes = [each for each in SIZES_MM if each <= size + _EPSILON]
    for each in sizes:
        if line_fits(text, width, each):
            return CellFit(each, (text,))
    for each in sizes:
        if not two_lines_fit(height, each):
            continue
        lines = _wrapped(text, width, each)
        if lines is not None:
            return CellFit(each, lines)
    return None


def one_line_max(key: str) -> int:
    """The most characters one line of the cell ``key`` holds at the smallest size."""
    cell = CELLS[key]
    return int((cell.width - LEFT_MM - RIGHT_MM + _EPSILON) / (ADVANCE_EM * SIZES_MM[-1]))


def cell_problem(key: str, text: str) -> str | None:
    """Why the title block's cell ``key`` can't hold ``text``, or None when it fits."""
    cell = CELLS[key]
    if fit_cell(text, cell.width, cell.height, cell.size) is not None:
        return None
    most = one_line_max(key)
    wrap = " on two lines split at a space" if two_lines_fit(cell.height, SIZES_MM[-1]) else ""
    return (
        f"is {len(text):,} characters, which the title block's {cell.label} cell doesn't hold even at "
        f"{SIZES_MM[-1]:g} mm{wrap}: at most {most} on one line"
    )


def exact(value: float) -> str:
    """The drawing provider's ``annotations.exact``: the shortest decimal that reads back as the same float."""
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + text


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


def scale_problem(text: str) -> str | None:
    """Why the sheet doesn't draw the stated scale ``n:d``, or None: past three digits a side, or outside 1:100 to
    100:1 (the drawing provider's ``compose._scale``). ``auto`` and a value that isn't ``n:d`` are the contract's."""
    numerator, colon, denominator = text.partition(":")
    if not (colon and numerator.isdigit() and denominator.isdigit()) or int(denominator) == 0:
        return None
    if len(numerator) > MAX_SCALE_DIGITS or len(denominator) > MAX_SCALE_DIGITS:
        return f"is {text[:16]}, past the {MAX_SCALE_DIGITS} digits a side of the scales a sheet draws, 1:100 to 100:1"
    if not 1 / MAX_SCALE <= int(numerator) / int(denominator) <= MAX_SCALE:
        return f"is {text}, outside the scales a sheet draws, 1:100 to 100:1"
    return None


def notes_problems(notes: Sequence[object]) -> Iterator[tuple[int | None, str, str]]:
    """Each note past ``MAX_NOTE_CHARS`` by its index, with its text, and the list past ``MAX_NOTES`` as None."""
    if len(notes) > MAX_NOTES:
        yield None, "", f"holds {len(notes):,} notes, past the {MAX_NOTES} a sheet's annotation model holds"
    for index, note in enumerate(notes):
        text = note.get("text") if isinstance(note, Mapping) else None
        if isinstance(text, str) and len(text) > MAX_NOTE_CHARS:
            yield index, text, f"is {len(text):,} characters, past the {MAX_NOTE_CHARS} a sheet's note holds"


@dataclass(frozen=True)
class Problem:
    """A value a part sheet can't hold: its code, its place in its file and why."""

    code: str
    at: tuple[str | int, ...]
    text: str
    why: str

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
        why = cell_problem(key, value)
        if why is not None:
            yield Problem(CELL_UNFIT, at, value, why)


def _scale(at: tuple[str | int, ...], value: object) -> Iterator[Problem]:
    if isinstance(value, str):
        why = scale_problem(value)
        if why is not None:
            yield Problem(OVER_BUDGET, at, value, why)


def part_problems(document: Mapping[str, Any]) -> list[Problem]:
    """What a part's sheet can't hold of its ``part.toml``: its title and finish, its stated scale and its notes, for
    a part with a ``[drawing]`` table, which alone has a sheet."""
    drawing = document.get("drawing")
    if not isinstance(drawing, Mapping):
        return []
    found = [*_cell("title", ("title",), document.get("title"))]
    found += _cell("finish", ("finish",), document.get("finish"))
    sheet = drawing.get("sheet")
    if isinstance(sheet, Mapping):
        found += _scale(("drawing", "sheet", "scale"), sheet.get("scale"))
    notes = drawing.get("notes")
    for index, text, why in notes_problems(notes if isinstance(notes, list) else ()):
        at: tuple[str | int, ...] = (
            ("drawing", "notes") if index is None else ("drawing", "notes", index, "text")
        )
        found.append(Problem(OVER_BUDGET, at, text, why))
    return found


def draws_sheets(settings: Mapping[str, Any]) -> bool:
    """Whether ``benchhand.toml``'s document has the ``[drawing]`` defaults every part sheet takes."""
    return isinstance(settings.get("drawing"), Mapping)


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
    if isinstance(sheet, Mapping):
        found += _scale(("drawing", "default_sheet", "scale"), sheet.get("scale"))
    policies = drawing.get("tolerance_policies")
    for name, policy in (policies if isinstance(policies, Mapping) else {}).items():
        text = tolerance_text(policy) if isinstance(policy, Mapping) else None
        if text is not None:
            found += _cell("general_tolerances", ("drawing", "tolerance_policies", str(name)), text)
    return found


def revision_problem(version: str) -> str | None:
    """Why the Rev. cell can't hold the version's semver, or None."""
    return cell_problem("revision", version)
