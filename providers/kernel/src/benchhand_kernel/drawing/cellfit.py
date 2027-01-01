# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a title block value fits its cell (design-v8.7 §10 Part sheets, Title block; limits audit, Drawing; beads
bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-h3q4z, bhn-2nqrr).

A value is painted at its field's size, 5 mm for the title and the identification number and 3.5 mm for the rest.
One that is too wide for its cell is shrunk down the ISO 3098-0 nominal heights to 1.8 mm, the smallest, which the
cell labels use too, and a value still too wide is wrapped at a space onto two lines, at the largest of those sizes
the cell holds two lines of. ISO 7200 states no character height of its own. A value that fits none of these is
painted as it is, and the sheet's check refuses it as ``title.overflow``. The record checks of the core refuse such a
value before any build, with the same fit (``benchhand_core.drawing.cellfit``).

The geometry is the painted one: a value starts 1 mm right of the cell's left edge and ends 0.5 mm inside its right
edge, where ``checks.check_title`` reads it; its last line sits 0.8 mm above the cell's bottom edge, and two lines
stay clear of the label, which is 1.8 mm tall and 0.6 mm below the top edge. The two lines of a wrapped value are
the value with one space taken out, so the value is the lines joined by one space."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_kernel.drawing.primitives import ADVANCE_EM

SIZES_MM = (5.0, 3.5, 2.5, 1.8)
"""ISO 3098-0's nominal heights of lettering, from the title's down to the smallest."""
LEFT_MM, RIGHT_MM, BOTTOM_MM = 1.0, 0.5, 0.8
LABEL_MM, LABEL_TOP_MM, LABEL_GAP_MM = 1.8, 0.6, 0.2
LEADING = 0.2
"""The space between two lines of a value, as a fraction of its size."""
MAX_LINES = 2
_EPSILON = 1e-9


@dataclass(frozen=True)
class CellFit:
    """The size a value is painted at and its lines, top first."""

    size: float
    lines: tuple[str, ...]


def line_fits(text: str, width: float, size: float) -> bool:
    """Whether one line of ``text`` at ``size`` is within ``width`` of a cell."""
    return len(text) * ADVANCE_EM * size <= width - LEFT_MM - RIGHT_MM + _EPSILON


def two_lines_fit(height: float, size: float) -> bool:
    """Whether a cell ``height`` tall holds two lines at ``size`` below its label."""
    room = height - BOTTOM_MM - LABEL_TOP_MM - LABEL_MM - LABEL_GAP_MM
    return (MAX_LINES + LEADING) * size <= room + _EPSILON


def _wrapped(text: str, width: float, size: float) -> tuple[str, str] | None:
    """``text`` split at the last space that leaves its first line within ``width``, if its second fits too."""
    for at in range(len(text) - 1, 0, -1):
        if text[at] == " " and line_fits(text[:at], width, size):
            rest = text[at + 1 :]
            return (text[:at], rest) if rest and line_fits(rest, width, size) else None
    return None


def fit_cell(text: str, width: float, height: float, size: float) -> CellFit | None:
    """How ``text`` fits a cell of ``width`` by ``height`` whose field is painted at ``size``: on one line at the
    largest size from ``size`` down, else on two lines likewise, else None."""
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
