# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the sheet paints, in sheet millimetres. Typst paints exactly this list and the checks read exactly this
list, so a check never passes on an intention the sheet does not show."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_provider.sheet_text import ADVANCE_EM as ADVANCE_EM
from benchhand_provider.sheet_text import text_width

from benchhand_kernel.drawing.geometry import Box, Point, Segment

# DejaVu Sans Mono, which the Typst wheel embeds: every character a sheet paints advances 1233/2048 em
# (benchhand_provider.sheet_text, whose measure the core's record checks share), and with the text edges at the
# ascender and descender a line is 1 em tall. compose.verify_text_metrics checks this against Typst's own measure.
FONT = "DejaVu Sans Mono"


def text_size(text: str, size: float) -> tuple[float, float]:
    return text_width(text, size), size


@dataclass(frozen=True)
class Line:
    segment: Segment
    width: float
    role: str  # dimension, extension, leader, centre, frame or furniture
    owner: str
    dash: str | None = None  # None, "dashed" or "chain"

    @property
    def box(self) -> Box:
        return Box.around([self.segment.a, self.segment.b])


@dataclass(frozen=True)
class Polygon:
    points: tuple[Point, ...]
    filled: bool
    width: float
    role: str
    owner: str

    @property
    def box(self) -> Box:
        return Box.around(list(self.points))


@dataclass(frozen=True)
class Circle:
    centre: Point
    radius: float
    width: float
    role: str
    owner: str

    @property
    def box(self) -> Box:
        r = self.radius
        return Box(self.centre.x - r, self.centre.y - r, self.centre.x + r, self.centre.y + r)


@dataclass(frozen=True)
class Rect:
    box: Box
    width: float
    role: str  # frame (a tolerance or datum frame), basic (a basic dimension's box), cell or furniture
    owner: str


@dataclass(frozen=True)
class Text:
    text: str
    size: float
    box: Box  # the laid-out box: top-left is where Typst places it; a rotated text reads from the right
    rotated: bool
    role: str
    owner: str


@dataclass(frozen=True)
class Tag:
    """What a primitive is for, and the annotation that owns it."""

    role: str
    owner: str


def text_at(text: str, size: float, at: Point, tag: Tag, rotated: bool = False) -> Text:
    """A text whose box has its top-left corner at `at`."""
    w, h = text_size(text, size)
    if rotated:
        w, h = h, w
    return Text(text, size, Box(at.x, at.y, at.x + w, at.y + h), rotated, tag.role, tag.owner)


Primitive = Line | Polygon | Circle | Rect | Text


def line(a: Point, b: Point, width: float, tag: Tag, dash: str | None = None) -> Line:
    return Line(Segment(a, b), width, tag.role, tag.owner, dash)


@dataclass(frozen=True)
class FeaturePoint:
    """Where an extension line leaves the feature: a point on a plane's edge, or an axis centre and radius, and the
    feature's id, and whether the point is the centre of an arc that a radius locates by coordinates."""

    point: Point
    radius: float  # 0 for a plane; the sheet radius for an axis
    feature: str = ""  # the feature's id: an arc's own rim and centre mark are found by it
    arc: bool = False  # an arc's centre: its own drawn rim and centre mark attach it, never a full circle


@dataclass(frozen=True)
class PlacedDimension:
    id: str
    operation: str
    features: tuple[str, ...]
    view: str
    text: Text
    feature_points: tuple[FeaturePoint, ...]
    extension_lines: tuple[Line, ...]
    dimension_line: Line | None  # None for a diameter given on a leader
    shoulder: Line | None


@dataclass(frozen=True)
class PlacedFrame:
    id: str
    feature: str
    of_size: bool  # a feature of size: the frame goes with its size dimension
    view: str
    box: Box
    attached_to: str | None
    leader: Line | None
