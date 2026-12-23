# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The overlap policy of the kernel's checked sheet, kept at the painter's boundary (design-v8.7 §10 Part sheets,
The four fatal checks; ``benchhand_kernel.drawing.lint``, which the core can't import).

The kernel checks its own layout before it writes ``sheet.json``. The painter takes a list from outside that check, so it
holds the list to the same policy on what the list itself states: text and frames (``solids``) may not overlap each
other, an annotation line may not paint into one, and two views stay 5 mm apart. A text's extent is its box, a frame's
and a basic box's its box with half its stroke outside, and a line's its centreline with half its width on each side.
Each extent shrinks by 0.05 mm before a test, so touching is not overlapping. What the list doesn't state, the view
geometry inside each SVG, is not read here: that part of the kernel's lint stays the kernel's.

The border and the title block are held to it too. No annotation enters the title block (``sheet.outside``, the kernel's
rule), and the texts of the furniture may not overlap each other or a furniture line, whoever owns them: the label and
the value of one cell have one owner, and two values of two fields have two. A cell's own rectangle is not a
collision, because it encloses its texts.

An annotation's owner is its kind and its id (``_owner``): a section's items, of role ``section`` or ``hatch``, a
detail view's, of role ``detail`` or ``label``, and a dimension's may name one id, since a drawing keeps its view ids
and its dimension ids apart, and they are still two annotations.

The solids sit in a grid of ``CELL_MM`` cells, so the tests run on neighbours and not on every pair."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain, islice
from typing import Any

from benchhand_contracts.models.drawing.sheet_schema import SheetFinding

from benchhand_core.drawing.extent import Box, Point, box_of, extent, name

EPSILON_MM = 0.05
VIEW_CLEARANCE_MM = 5.0
CELL_MM = 25.0
FURNITURE_ROLES = frozenset({"furniture", "cell"})
"""The roles that start the border and the title block, which the list holds after the annotations. A ``label`` does
not: a detail view's label is an annotation, and the title block's labels follow its border."""
SECTION_ROLES = frozenset({"section", "hatch"})
"""The roles of a section view's items, which no other annotation paints."""
DETAIL_ROLES = frozenset({"detail", "label"})
"""The roles of a detail view's items among the annotations, which no other annotation paints: its circle and letter on
its parent view, and its label, as the kernel's lint reads them."""

Owner = tuple[str, str]


@dataclass(frozen=True)
class Solid:
    name: str
    owner: Owner
    box: Box
    """What the solid covers on paper."""
    frame: bool = False
    """A frame or a basic box, whose own lines may cross it."""


@dataclass(frozen=True)
class Stroke:
    role: str
    owner: str
    a: Point
    b: Point
    width: float
    key: Owner
    """Whose the stroke is, as ``_owner`` says."""


def annotation_items(items: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    """The items before the border and the title block: the list's annotations first, then the furniture, which starts
    at its first item of role ``furniture`` or ``cell``. A detail view's label, of role ``label``, is among the
    annotations, so the items after it are held to the annotations' policy too."""
    stop = next((i for i, item in enumerate(items) if item["role"] in FURNITURE_ROLES), len(items))
    return items[:stop]


def furniture(items: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    return items[len(annotation_items(items)) :]


def _owner(item: Mapping[str, Any]) -> Owner:
    """Whose an item is: the kind of annotation, a section, a detail view or another, and its id."""
    if item["role"] in SECTION_ROLES:
        return ("section", item["owner"])
    return ("detail" if item["role"] in DETAIL_ROLES else "annotation", item["owner"])


def _solid(item: Mapping[str, Any]) -> Solid | None:
    if item["kind"] == "text":
        return Solid(f"text {item['text']!r} of {item['owner']}", _owner(item), box_of(item["box"]))
    if item["kind"] == "rect" and item["role"] in {"frame", "basic"}:
        x0, y0, x1, y1 = box_of(item["box"])
        half = item["width_mm"] / 2
        return Solid(
            f"{item['role']} of {item['owner']}",
            _owner(item),
            (x0 - half, y0 - half, x1 + half, y1 + half),
            True,
        )
    return None


def _stroke(item: Mapping[str, Any]) -> Stroke | None:
    if item["kind"] == "line" and item["role"] != "symbol":
        a, b = tuple(item["a"]), tuple(item["b"])
        return Stroke(item["role"], item["owner"], a, b, item["width_mm"], _owner(item))  # type: ignore[arg-type]
    return None


def _shrunk(box: Box, by: float = EPSILON_MM) -> Box:
    return (box[0] + by, box[1] + by, box[2] - by, box[3] - by)


def _overlaps(first: Box, second: Box) -> bool:
    return first[0] < second[2] and second[0] < first[2] and first[1] < second[3] and second[1] < first[3]


def _cells(box: Box) -> Iterable[tuple[int, int]]:
    xs = range(math.floor(box[0] / CELL_MM), math.floor(box[2] / CELL_MM) + 1)
    ys = range(math.floor(box[1] / CELL_MM), math.floor(box[3] / CELL_MM) + 1)
    return ((x, y) for x in xs for y in ys)


def _grid(solids: Sequence[Solid]) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, solid in enumerate(solids):
        for cell in _cells(solid.box):
            grid[cell].append(index)
    return grid


def _near(grid: Mapping[tuple[int, int], Sequence[int]], box: Box) -> set[int]:
    return {index for cell in _cells(box) for index in grid.get(cell, ())}


def _pair_findings(
    solids: Sequence[Solid], grid: Mapping[tuple[int, int], Sequence[int]], same_owner: bool = False
) -> Iterator[SheetFinding]:
    for index, first in enumerate(solids):
        for other in sorted(_near(grid, first.box)):
            second = solids[other]
            if (
                other > index
                and (same_owner or first.owner != second.owner)
                and _overlaps(_shrunk(first.box), _shrunk(second.box))
            ):
                yield SheetFinding(code="overlap.annotation", message=f"{first.name} overlaps {second.name}")


def _distance_to_box(p: Point, box: Box) -> float:
    return math.hypot(max(box[0] - p[0], 0.0, p[0] - box[2]), max(box[1] - p[1], 0.0, p[1] - box[3]))


def _distance_to_segment(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _hits(a: Point, b: Point, box: Box) -> bool:
    """Whether the segment meets the box (Liang-Barsky)."""
    low, high = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - box[0]), (dx, box[2] - a[0]), (-dy, a[1] - box[1]), (dy, box[3] - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        low, high = (max(low, t), high) if p < 0 else (low, min(high, t))
        if low > high:
            return False
    return True


def _segment_box_distance(a: Point, b: Point, box: Box) -> float:
    if _hits(a, b, box):
        return 0.0
    corners = ((box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3]))
    return min(
        _distance_to_box(a, box),
        _distance_to_box(b, box),
        *(_distance_to_segment(c, a, b) for c in corners),
    )


def _crossed(solid: Solid, stroke: Stroke) -> bool:
    """Whether the stroke paints into the solid by more than the touching allowance, a frame's own lines aside."""
    if solid.frame and stroke.key == solid.owner:
        return False
    return _segment_box_distance(stroke.a, stroke.b, solid.box) < stroke.width / 2 - EPSILON_MM


def _crossing_findings(
    solids: Sequence[Solid], grid: Mapping[tuple[int, int], Sequence[int]], strokes: Iterable[Stroke]
) -> Iterator[SheetFinding]:
    for stroke in strokes:
        reach = stroke.width / 2
        around = (
            min(stroke.a[0], stroke.b[0]) - reach,
            min(stroke.a[1], stroke.b[1]) - reach,
            max(stroke.a[0], stroke.b[0]) + reach,
            max(stroke.a[1], stroke.b[1]) + reach,
        )
        for index in sorted(_near(grid, around)):
            if _crossed(solids[index], stroke):
                message = f"{solids[index].name} is crossed by the {stroke.role} line of {stroke.owner}"
                yield SheetFinding(code="overlap.line", message=message)


def _grown(box: Box, by: float) -> Box:
    return (box[0] - by, box[1] - by, box[2] + by, box[3] + by)


def _view_findings(views: Sequence[Mapping[str, Any]]) -> Iterator[SheetFinding]:
    for index, first in enumerate(views):
        for second in views[index + 1 :]:
            if _overlaps(_grown(box_of(first["box"]), VIEW_CLEARANCE_MM), box_of(second["box"])):
                message = f"views {first['id']} and {second['id']} are closer than 5 mm"
                yield SheetFinding(code="overlap.view", message=message)


def _title_block(items: Sequence[Mapping[str, Any]]) -> Box | None:
    """The one rectangle of the title block, or ``None`` when the list has none or several (``guard`` says so)."""
    blocks = [
        box_of(i["box"])
        for i in furniture(items)
        if i["kind"] == "rect" and i["role"] == "furniture" and i["owner"] == "title_block"
    ]
    return blocks[0] if len(blocks) == 1 else None


def _enters(item: Mapping[str, Any], block: Box) -> bool:
    """Whether the item paints into the block by more than the touching allowance."""
    if item["kind"] == "line":
        return (
            _segment_box_distance(tuple(item["a"]), tuple(item["b"]), block)
            < item["width_mm"] / 2 - EPSILON_MM
        )  # type: ignore[arg-type]
    return _overlaps(_shrunk(extent(item)), block)


def _title_block_findings(items: Sequence[Mapping[str, Any]]) -> Iterator[SheetFinding]:
    block = _title_block(items)
    if block is not None:
        for item in annotation_items(items):
            if _enters(item, block):
                yield SheetFinding(code="sheet.outside", message=f"{name(item)} is on the title block")


def _furniture_findings(items: Sequence[Mapping[str, Any]]) -> Iterator[SheetFinding]:
    """The furniture's texts against each other and its lines, a cell's own rectangle aside."""
    solids = [s for s in map(_solid, filter(_is_text, items)) if s is not None]
    strokes = [s for s in map(_stroke, items) if s is not None]
    grid = _grid(solids)
    yield from _pair_findings(solids, grid, same_owner=True)
    yield from _crossing_findings(solids, grid, strokes)


def _is_text(item: Mapping[str, Any]) -> bool:
    return bool(item["kind"] == "text")


def overlap_findings(document: Mapping[str, Any], limit: int) -> list[SheetFinding]:
    """Each overlap of the list's annotations, each annotation on the title block, each overlap in the furniture and
    each pair of views too close, at most ``limit`` of them."""
    items = annotation_items(document["items"])
    solids = [s for s in map(_solid, items) if s is not None]
    strokes = [s for s in map(_stroke, items) if s is not None]
    grid = _grid(solids)
    found = chain(
        _view_findings(document["views"]),
        _pair_findings(solids, grid),
        _crossing_findings(solids, grid, strokes),
        _title_block_findings(document["items"]),
        _furniture_findings(furniture(document["items"])),
    )
    return list(islice(found, limit))
