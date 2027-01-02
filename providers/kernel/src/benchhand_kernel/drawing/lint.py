# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The overlap lint's tests on painted extents, shared by the sheet's check (``checks.lint_overlaps``) and the
automatic placer (``layout``), which keeps a placement only when it adds no overlap (design-v8.7 §10 Part sheets;
ported from ``research/drawing-layer/drawing_layer/checks.py``).

The classes follow the prototype's layout check (``reference/skills/cad-drawings/tests/test_part_drawings.py``,
``AnnotationClasses``): extension and leader lines may cross a view; text, frames and dimension lines may not, and
no text or frame may lie under a section's filled arrowheads or solid fill. A section's cutting-plane marks may cross
their own parent view only (``sectioncheck``, with ``stroke_hits``). A text's painted extent is its box, a frame's
its box with half its stroke outside it, a line's its centreline with half its width on each side, and a filled
polygon's its inside with half its stroke outside it. Each extent shrinks by 0.05 mm before a test, so touching is not
overlapping. An owner is the kind of annotation and its id (``owner_of``): a section or a detail view and a dimension
may share an id, since the record keeps view ids and dimension ids apart, and their primitives are still two
annotations'."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence

from benchhand_kernel.drawing.findings import Finding
from benchhand_kernel.drawing.geometry import (
    EPSILON_MM,
    ROUNDOFF,
    Box,
    Point,
    Segment,
    distance_to_segment,
    roundoff_slack,
    segment_box_distance,
    segments_cross,
)
from benchhand_kernel.drawing.plan import HIDDEN_MM, VISIBLE_MM, View
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive, Rect, Text

Stroke = tuple[Segment, float]


def solids(primitives: Iterable[Primitive]) -> list[Text | Rect]:
    """The texts and the frames and basic boxes: what no line, stroke or other solid may paint into."""
    return [
        p for p in primitives if isinstance(p, Text) or (isinstance(p, Rect) and p.role in {"frame", "basic"})
    ]


def lines(primitives: Iterable[Primitive]) -> list[Line]:
    """The annotation lines, without a frame's own symbol strokes."""
    return [p for p in primitives if isinstance(p, Line) and p.role != "symbol"]


SECTION_ROLES = frozenset({"section", "hatch"})
"""The roles of a section's primitives, which no other annotation paints."""
FILLED_ROLES = SECTION_ROLES
DETAIL_ROLES = frozenset({"detail", "label"})
"""The roles of a detail view's primitives among the annotations: its circle and letter on the parent view, and its
label; the title block's labels are furniture, which the lint never reads with the annotations."""


def owner_of(p: Primitive) -> tuple[str, str]:
    """Whose a primitive is: the kind of annotation, a section, a detail view or another, and its id."""
    if p.role in SECTION_ROLES:
        return ("section", p.owner)
    return ("detail" if p.role in DETAIL_ROLES else "annotation", p.owner)


def fills(primitives: Iterable[Primitive]) -> list[Polygon]:
    """A section's filled polygons, its arrowheads and a solid fill: what no text or frame may lie on."""
    return [p for p in primitives if isinstance(p, Polygon) and p.filled and p.role in FILLED_ROLES]


def _inside(points: Sequence[Point], p: Point) -> bool:
    inside = False
    for a, b in zip(points, (*points[1:], points[0]), strict=True):
        if (a.y > p.y) != (b.y > p.y) and p.x < a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y):
            inside = not inside
    return inside


def fill_covers(polygon: Polygon, box: Box) -> bool:
    """Whether a filled polygon paints into the box: its outline's stroke does, or the box lies inside it."""
    points = polygon.points
    if any(
        covers(Segment(a, b), polygon.width, box)
        for a, b in zip(points, (*points[1:], points[0]), strict=True)
    ):
        return True
    return _inside(points, Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2))


def filled_findings(solid: Text | Rect, polygons: Iterable[Polygon]) -> list[Finding]:
    """Each filled polygon of another owner that paints into ``solid``."""
    painted = painted_box(solid)
    return [
        Finding("overlap.annotation", f"{name(solid)} lies under the {p.role} fill of {p.owner}")
        for p in polygons
        if owner_of(p) != owner_of(solid)
        and p.box.grown(p.width).overlaps(painted)
        and fill_covers(p, painted)
    ]


def name(p: Primitive) -> str:
    return f"text {p.text!r} of {p.owner}" if isinstance(p, Text) else f"{p.role} of {p.owner}"


def painted_box(solid: Text | Rect) -> Box:
    """What the solid covers on paper: a text's box, or a rectangle's box with half its stroke outside it."""
    return solid.box if isinstance(solid, Text) else solid.box.grown(solid.width / 2)


def strokes(views: Iterable[View]) -> list[Stroke]:
    """The view geometry as painted: each edge's centreline with its ISO 128-20 line width."""
    return [
        (s, width)
        for view in views
        for edges, width in ((view.visible, VISIBLE_MM), (view.hidden, HIDDEN_MM))
        for s in edges
    ]


def covers(segment: Segment, width: float, box: Box) -> bool:
    """Whether a stroke of ``width`` along ``segment`` paints into the box by more than the touching allowance."""
    reach = width / 2 - EPSILON_MM
    a, b = segment.a, segment.b
    # The distance is at least the gap between the segment's and the box's extents on either axis, so a gap of
    # ``reach`` or more settles it without the exact distance, which most strokes of a sheet are far enough to skip.
    # The gap must clear ``reach`` by the exact distance's roundoff, so near the cutoff that distance decides.
    far = reach + roundoff_slack(a.x, a.y, b.x, b.y, box.x0, box.y0, box.x1, box.y1, reach)
    if (
        min(a.x, b.x) - box.x1 >= far
        or box.x0 - max(a.x, b.x) >= far
        or min(a.y, b.y) - box.y1 >= far
        or box.y0 - max(a.y, b.y) >= far
    ):
        return False
    return segment_box_distance(segment, box) < reach


def _apart(first: Text | Rect, second: Text | Rect) -> bool:
    return owner_of(first) == owner_of(second) or not painted_box(first).shrunk().overlaps(
        painted_box(second).shrunk()
    )


def pair_findings(first: Sequence[Text | Rect], second: Sequence[Text | Rect]) -> list[Finding]:
    """Each solid of ``first`` that overlaps a solid of ``second`` of another annotation."""
    return [
        Finding("overlap.annotation", f"{name(a)} overlaps {name(b)}")
        for a in first
        for b in second
        if not _apart(a, b)
    ]


def crossed_findings(solid: Text | Rect, crossing: Iterable[Line]) -> list[Finding]:
    """Each annotation line that paints into ``solid``, but a frame's own lines."""
    painted = painted_box(solid)
    found = []
    for line in crossing:
        same_frame = isinstance(solid, Rect) and owner_of(line) == owner_of(solid)
        if not same_frame and covers(line.segment, line.width, painted):
            message = f"{name(solid)} is crossed by the {line.role} line of {line.owner}"
            found.append(Finding("overlap.line", message))
    return found


CELL_MM = 20.0
"""The side of a cell of ``Painted``'s grid."""
MAX_CELLS = 4096
"""The most cells a stroke's extent is filed in; a longer one is tested against every box."""


class Painted:
    """The view geometry as painted, filed by the grid cells its strokes' extents lie in, so a box is tested only
    against the strokes whose extents come within ``covers``' shortcut of it (bead bhn-dqwa3). A stroke left out is
    one whose extent is apart from the box on an axis by more than the widest stroke's reach and the largest
    roundoff slack of any stroke and the box, which ``covers`` answers False for by its own shortcut, so each box
    reads as it reads against every stroke."""

    def __init__(self, strokes: Iterable[Stroke]) -> None:
        self.strokes = list(strokes)
        self._cells: dict[tuple[int, int], list[int]] = {}
        self._always: list[int] = []
        self._reach = max((width / 2 - EPSILON_MM for _, width in self.strokes), default=0.0)
        self._scale = 0.0
        for index, (s, width) in enumerate(self.strokes):
            values = (s.a.x, s.a.y, s.b.x, s.b.y)
            if not all(math.isfinite(v) for v in (*values, width)):
                self._always.append(index)
                continue
            self._scale = max(self._scale, *(abs(v) for v in values))
            xs, ys = (
                _cells(min(s.a.x, s.b.x), max(s.a.x, s.b.x)),
                _cells(min(s.a.y, s.b.y), max(s.a.y, s.b.y)),
            )
            if len(xs) * len(ys) > MAX_CELLS:
                self._always.append(index)
                continue
            for x in xs:
                for y in ys:
                    self._cells.setdefault((x, y), []).append(index)

    def near(self, box: Box) -> Iterator[Stroke]:
        """The strokes ``covers`` may find painting into ``box``, in their order."""
        corners = (box.x0, box.y0, box.x1, box.y1)
        if not all(math.isfinite(v) for v in corners):
            yield from self.strokes
            return
        scale = max(self._scale, *(abs(v) for v in corners), abs(self._reach), EPSILON_MM)
        far = self._reach + ROUNDOFF * (1.0 + scale)
        found = set(self._always)
        for x in _cells(box.x0 - far, box.x1 + far):
            for y in _cells(box.y0 - far, box.y1 + far):
                found.update(self._cells.get((x, y), ()))
        for index in sorted(found):
            yield self.strokes[index]


def _cells(low: float, high: float) -> range:
    return range(math.floor(low / CELL_MM), math.floor(high / CELL_MM) + 1)


def geometry_findings(solid: Text | Rect, painted: Sequence[Stroke] | Painted) -> list[Finding]:
    box = painted_box(solid)
    near = painted.near(box) if isinstance(painted, Painted) else painted
    if any(covers(s, width, box) for s, width in near):
        return [Finding("overlap.geometry", f"{name(solid)} lies over the view geometry")]
    return []


def box_findings(
    placed: Sequence[Text | Rect], painted: Sequence[Stroke], crossing: Sequence[Line]
) -> list[Finding]:
    """Every solid against the solids after it, the view geometry and every annotation line, in the spike's
    order."""
    found: list[Finding] = []
    filed = Painted(painted)
    for index, first in enumerate(placed):
        found += pair_findings([first], placed[index + 1 :])
        found += geometry_findings(first, filed)
        found += crossed_findings(first, crossing)
    return found


def _distance(first: Segment, second: Segment) -> float:
    """The least distance between two segments; 0 when they cross."""
    if segments_cross(first, second, trim=0.0):
        return 0.0
    return min(
        distance_to_segment(first.a, second),
        distance_to_segment(first.b, second),
        distance_to_segment(second.a, first),
        distance_to_segment(second.b, first),
    )


def stroke_hits(segment: Segment, width: float, painted: Iterable[Stroke]) -> bool:
    """Whether a stroke of ``width`` along ``segment`` paints into one of the ``painted`` strokes."""
    return any(
        _distance(segment, other) < (width + other_width) / 2 - EPSILON_MM for other, other_width in painted
    )


def dimension_line_findings(crossing: Iterable[Line], geometry: Sequence[Segment]) -> list[Finding]:
    """Each dimension line that crosses a view's edges."""
    return [
        Finding("overlap.dimension_line", f"the dimension line of {line.owner} crosses the view")
        for line in crossing
        if line.role == "dimension" and any(segments_cross(line.segment, s) for s in geometry)
    ]
