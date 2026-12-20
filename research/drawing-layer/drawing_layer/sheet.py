# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The composed sheet: what is painted, where, and the placed records the checks read."""

from __future__ import annotations

from dataclasses import dataclass, field

from drawing_layer.geometry import Box
from drawing_layer.primitives import PlacedDimension, PlacedFrame, Primitive, Text
from drawing_layer.titleblock import Field, GateState
from drawing_layer.views import View


@dataclass(frozen=True)
class Cell:
    key: str
    box: Box
    value: Text | None  # the projection cell holds a symbol, not a text


@dataclass
class Sheet:
    size: str
    width: float
    height: float
    frame: Box  # the ISO 5457 drawing frame
    drawing_area: Box  # inside the frame, above the title block, where views and annotations go
    title_block: Box
    views: dict[str, View]
    annotations: list[Primitive]  # checked by the overlap lint
    furniture: list[Primitive]  # the border and the title block, checked by the title block check
    dimensions: list[PlacedDimension]
    frames: list[PlacedFrame]
    fields: list[Field]
    cells: list[Cell]
    gate: GateState
    draft_date: str
    images: list[tuple[str, Box]] = field(default_factory=list)  # each view's SVG file and the box it fills
