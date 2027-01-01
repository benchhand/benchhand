# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a part sheet sets a text, shared by the drawing provider, which paints it, and the core's record checks, which
refuse before any build what it can't paint (design-v8.7 §10 Part sheets, Title block; limits audit, Drawing; beads
bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-h3q4z, bhn-2nqrr; review of PR #1797 r1, P1 1 and 2).

**Characters.** A text is taken in Unicode normalization form C (:func:`normalised`). A sheet then paints only the
characters of ``sheet_glyphs.RANGES``, generated from the DejaVu Sans Mono face the painter embeds: each advances one
cell of 1233/2048 em, so a text's width is its length in cells (:func:`text_width`). A combining mark left after
normalization, a zero-width, format or control character, another space than U+0020, a right-to-left letter or a
character the face lacks is refused by its code point (:func:`unpainted`).

**Fit.** A value is painted at its field's size, 5 mm for the title and the identification number and 3.5 mm for the
rest. One too wide for its cell is shrunk down the ISO 3098-0 nominal heights to 1.8 mm, the smallest, which the cell
labels use too, and one still too wide is wrapped at a space onto two lines, at the largest of those sizes the cell
holds two lines of (:func:`fit_cell`). The size is the font's em, not a measured capital height: ISO 3098-0's nominal
height is the capital's, which is smaller in this face, and ISO 7200 states no character height of its own. The
geometry is the painted one: a value starts 1 mm right of the cell's left edge and ends 0.5 mm inside its right edge;
its last line sits 0.8 mm above the cell's bottom edge, and two lines stay clear of the label, which is 1.8 mm tall and
0.6 mm below the top edge. The two lines of a wrapped value are the value with one space taken out.

**Wire bounds.** A title block value crosses the drawing request as a ``KernelLabel`` and the painted list as a
``SheetField`` value, each at most ``MAX_VALUE_CHARS`` characters; a painted text is at most ``MAX_TEXT_CHARS``."""

from __future__ import annotations

import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal

from benchhand_provider.sheet_glyphs import RANGES

ADVANCE_EM = 1233 / 2048
"""DejaVu Sans Mono's advance of every character of ``RANGES``, in em."""
SIZES_MM = (5.0, 3.5, 2.5, 1.8)
"""ISO 3098-0's nominal heights of lettering, from the title's down to the smallest."""
LEFT_MM, RIGHT_MM, BOTTOM_MM = 1.0, 0.5, 0.8
LABEL_MM, LABEL_TOP_MM, LABEL_GAP_MM = 1.8, 0.6, 0.2
LEADING = 0.2
"""The space between two lines of a value, as a fraction of its size."""
MAX_LINES = 2
MAX_VALUE_CHARS = 200
"""``KernelLabel``'s and ``SheetField.value``'s bound, of a title block value."""
MAX_TEXT_CHARS = 200
"""``SheetText.text``'s bound, of one painted text."""
_EPSILON = 1e-9
_FIRSTS = tuple(first for first, _ in RANGES)


@dataclass(frozen=True)
class CellFit:
    """The size a value is painted at and its lines, top first."""

    size: float
    lines: tuple[str, ...]


def normalised(text: str) -> str:
    """``text`` in Unicode normalization form C, as a sheet paints it."""
    return unicodedata.normalize("NFC", text)


def painted(char: str) -> bool:
    """Whether a sheet paints the character ``char``, one cell wide."""
    code = ord(char)
    at = bisect_right(_FIRSTS, code) - 1
    return at >= 0 and code <= RANGES[at][1]


def unpainted(text: str) -> str | None:
    """The first character of ``text`` a sheet doesn't paint, named by its code point, such as
    ``U+0301 COMBINING ACUTE ACCENT``, or None. ``text`` is taken as it is: normalise it first."""
    for char in text:
        if not painted(char):
            return f"U+{ord(char):04X} {unicodedata.name(char, 'unnamed')}"
    return None


def text_width(text: str, size: float) -> float:
    """The width in mm of ``text``, of painted characters only, set at ``size``."""
    return len(text) * ADVANCE_EM * size


def line_fits(text: str, width: float, size: float) -> bool:
    """Whether one line of ``text`` at ``size`` is within ``width`` of a cell."""
    return text_width(text, size) <= width - LEFT_MM - RIGHT_MM + _EPSILON


def two_lines_fit(height: float, size: float) -> bool:
    """Whether a cell ``height`` tall holds two lines at ``size`` below its label."""
    room = height - BOTTOM_MM - LABEL_TOP_MM - LABEL_MM - LABEL_GAP_MM
    return (MAX_LINES + LEADING) * size <= room + _EPSILON


def one_line_max(width: float) -> int:
    """The most characters one line of a cell ``width`` wide holds at the smallest size."""
    return int((width - LEFT_MM - RIGHT_MM + _EPSILON) / (ADVANCE_EM * SIZES_MM[-1]))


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


def exact(value: float) -> str:
    """A value the record states, as a sheet writes it: the shortest decimal that reads back as the same float, with
    no exponent and no trailing zero, so 0.1234 is 0.1234 and 1.0 is 1."""
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + text
