# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet's general surface texture indication (ISO 21920-1), which ``compose`` paints beside the title block and
the reconciliation in ``checks`` derives again from the sheet's frame and title block, so it requires each of the
symbol's strokes in the painted list, not only its text (design-v8.7 §10 Part sheets; ADR-0029 decision 4)."""

from __future__ import annotations

from benchhand_kernel.drawing.annotations import Texture
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.layout import NARROW_MM, TEXT_MM
from benchhand_kernel.drawing.primitives import Circle, Primitive, Tag, line, text_at, text_size

AREA_MARGIN = 5.0
"""How far the drawing area, the notes and the texture keep inside the frame and clear of the title block."""


def texture_symbol(texture: Texture, right: float, bottom: float) -> list[Primitive]:
    """The ISO 21920-1 general indication (ISO 1302 before it): the symbol, a bar when removal is required or a
    circle when it is prohibited, and the requirement under the long leg's extension."""
    owner, tag = "texture", Tag("texture", "texture")
    h1, h2 = 1.4 * TEXT_MM, 3.0 * TEXT_MM
    w, _ = text_size(texture.text, TEXT_MM)
    vertex = Point(right - w - 2.0 - h2 / 3**0.5, bottom)
    short_end = vertex + Point(-h1 / 3**0.5, -h1)
    long_end = vertex + Point(h2 / 3**0.5, -h2)
    prims: list[Primitive] = [
        line(vertex, short_end, NARROW_MM, tag),
        line(vertex, long_end, NARROW_MM, tag),
        line(long_end, long_end + Point(w + 2.0, 0), NARROW_MM, tag),
        text_at(texture.text, TEXT_MM, Point(long_end.x + 1.0, long_end.y + 0.6), Tag("value", owner)),
    ]
    if texture.process == "removal_required":
        prims.append(line(short_end, Point(vertex.x + h1 / 3**0.5, short_end.y), NARROW_MM, tag))
    elif texture.process == "removal_prohibited":
        prims.append(Circle(vertex + Point(0, -h1 / 2), h1 / 3.2, NARROW_MM, "texture", owner))
    return prims


def texture_corner(frame: Box, title_block: Box) -> tuple[float, float]:
    """Where the texture indication ends: its right edge and its foot, inside the frame left of the title block."""
    return title_block.x0 - AREA_MARGIN, frame.y1 - AREA_MARGIN
