# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The overlap lint's tests on painted extents, shared by the sheet's check (``checks.lint_overlaps``) and the
automatic placer (``layout``), which keeps a placement only when it adds no overlap (design-v8.7 §10 Part sheets;
ported from ``research/drawing-layer/drawing_layer/checks.py``).

The classes follow the prototype's layout check (``reference/skills/cad-drawings/tests/test_part_drawings.py``,
``AnnotationClasses``): extension and leader lines may cross a view; text, frames and dimension lines may not. A
text's painted extent is its box, a frame's its box with half its stroke outside it, and a line's its centreline
with half its width on each side. Each extent shrinks by 0.05 mm before a test, so touching is not overlapping."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from benchhand_kernel.drawing.findings import Finding
from benchhand_kernel.drawing.geometry import EPSILON_MM, Box, Segment, segment_box_distance, segments_cross
from benchhand_kernel.drawing.plan import HIDDEN_MM, VISIBLE_MM, View
from benchhand_kernel.drawing.primitives import Line, Primitive, Rect, Text

Stroke = tuple[Segment, float]


def solids(primitives: Iterable[Primitive]) -> list[Text | Rect]:
    """The texts and the frames and basic boxes: what no line, stroke or other solid may paint into."""
    return [
        p for p in primitives if isinstance(p, Text) or (isinstance(p, Rect) and p.role in {"frame", "basic"})
    ]


def lines(primitives: Iterable[Primitive]) -> list[Line]:
    """The annotation lines, without a frame's own symbol strokes."""
    return [p for p in primitives if isinstance(p, Line) and p.role != "symbol"]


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
    return segment_box_distance(segment, box) < width / 2 - EPSILON_MM


def _apart(first: Text | Rect, second: Text | Rect) -> bool:
    return first.owner == second.owner or not painted_box(first).shrunk().overlaps(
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
        same_frame = isinstance(solid, Rect) and line.owner == solid.owner
        if not same_frame and covers(line.segment, line.width, painted):
            message = f"{name(solid)} is crossed by the {line.role} line of {line.owner}"
            found.append(Finding("overlap.line", message))
    return found


def geometry_findings(solid: Text | Rect, painted: Sequence[Stroke]) -> list[Finding]:
    box = painted_box(solid)
    if any(covers(s, width, box) for s, width in painted):
        return [Finding("overlap.geometry", f"{name(solid)} lies over the view geometry")]
    return []


def box_findings(
    placed: Sequence[Text | Rect], painted: Sequence[Stroke], crossing: Sequence[Line]
) -> list[Finding]:
    """Every solid against the solids after it, the view geometry and every annotation line, in the spike's
    order."""
    found: list[Finding] = []
    for index, first in enumerate(placed):
        found += pair_findings([first], placed[index + 1 :])
        found += geometry_findings(first, painted)
        found += crossed_findings(first, crossing)
    return found


def dimension_line_findings(crossing: Iterable[Line], geometry: Sequence[Segment]) -> list[Finding]:
    """Each dimension line that crosses a view's edges."""
    return [
        Finding("overlap.dimension_line", f"the dimension line of {line.owner} crosses the view")
        for line in crossing
        if line.role == "dimension" and any(segments_cross(line.segment, s) for s in geometry)
    ]
