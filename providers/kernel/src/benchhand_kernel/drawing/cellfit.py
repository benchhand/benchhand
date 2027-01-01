# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a title block value fits its cell (design-v8.7 §10 Part sheets, Title block; limits audit, Drawing; beads
bhn-it4fx, bhn-lobti, bhn-sfyrf, bhn-h3q4z, bhn-2nqrr).

The fit and the measure are ``benchhand_provider.sheet_text``'s, which the core's record checks use too, so they
refuse before any build exactly what no cell holds: at the field's size, else shrunk down the ISO 3098-0 nominal
heights to 1.8 mm, else wrapped at a space onto two lines. A value that fits none of these is painted as it is, and
the sheet's check refuses it as ``title.overflow``. ``checks.check_title`` reads a value 1 mm right of the cell's left
edge to 0.5 mm inside its right edge."""

from __future__ import annotations

from benchhand_provider.sheet_text import (
    BOTTOM_MM,
    LABEL_GAP_MM,
    LABEL_MM,
    LABEL_TOP_MM,
    LEADING,
    LEFT_MM,
    MAX_LINES,
    RIGHT_MM,
    SIZES_MM,
    CellFit,
    fit_cell,
    line_fits,
    two_lines_fit,
)

__all__ = [
    "BOTTOM_MM",
    "LABEL_GAP_MM",
    "LABEL_MM",
    "LABEL_TOP_MM",
    "LEADING",
    "LEFT_MM",
    "MAX_LINES",
    "RIGHT_MM",
    "SIZES_MM",
    "CellFit",
    "fit_cell",
    "line_fits",
    "two_lines_fit",
]
