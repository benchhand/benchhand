# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What an item or a view paints on the sheet, stroke included (design-v8.7 §10 Part sheets, Paint).

Typst paints a stroke half its width on each side of its path, so a point test on a line's ends or a polygon's vertices
would credit a stroke that half runs off the page or into the title block. A line has butt caps (``sheet.typ``), so its
paint reaches half a width to the side of its path and not past its ends: a perpendicular centring mark may end exactly
at the trim edge. A filled polygon has no stroke."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

Point = tuple[float, float]
Box = tuple[float, float, float, float]
"""x0, y0, x1, y1 in mm."""


def box_of(box: Mapping[str, float]) -> Box:
    return (box["x0"], box["y0"], box["x1"], box["y1"])


def _bounds(points: Sequence[Sequence[float]], grow: float) -> Box:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow)


def line_corners(a: Sequence[float], b: Sequence[float], width: float) -> list[Point]:
    """The four corners of a butt-capped line's paint. A line of no length paints nothing, so its two ends."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return [(a[0], a[1]), (b[0], b[1])]
    nx, ny = -dy / length * width / 2, dx / length * width / 2
    return [(p[0] + s * nx, p[1] + s * ny) for p in (a, b) for s in (-1, 1)]


def extent(item: Mapping[str, Any]) -> Box:
    """The box that the item's paint lies in. A view has no kind, and its box is its image."""
    kind = item.get("kind")
    if kind == "line":
        return _bounds(line_corners(item["a"], item["b"], item["width_mm"]), 0.0)
    if kind == "polygon":
        return _bounds(item["points"], 0.0 if item["filled"] else item["width_mm"] / 2)
    if kind == "circle":
        (x, y), r = item["centre"], item["radius_mm"] + item["width_mm"] / 2
        return (x - r, y - r, x + r, y + r)
    x0, y0, x1, y1 = box_of(item["box"])
    half = item["width_mm"] / 2 if kind == "rect" else 0.0
    return (x0 - half, y0 - half, x1 + half, y1 + half)


def name(item: Mapping[str, Any]) -> str:
    """What a finding calls the item."""
    if item["kind"] == "text":
        return f"text {item['text']!r} of {item['owner']}"
    return f"{item['kind']} of {item['owner']}"
