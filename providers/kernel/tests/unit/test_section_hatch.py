# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A section's lining and cutting-plane marks, held to the painted list (design-v8.7 §10 Part sheets, Section and
detail checks; bead bhn-hdcaj.13, M4.13), kernel-free. The cases are those of the prototype's
``reference/skills/cad-drawings/tests/test_section_hatch.py`` that need no solid: cut faces are built by hand, the
lining is painted from them as the sheet paints it, and each check reads the painted lines and polygons only. The
prototype's FreeCAD fixtures (a tube, a plate and a block cut through real solids) are the real-bracket cases in
``tests/kernel/test_drawing_section.py``; its two-parts-touching cases (a pin in a bore) have no counterpart because
a part sheet draws one part."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import pytest
from benchhand_kernel.drawing import hatch
from benchhand_kernel.drawing.findings import NO_MATERIAL, PLANE_MARKED, SECTION_HATCH, DrawingRefused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.hatch import Face
from benchhand_kernel.drawing.hatchcheck import hatch_findings, no_material_findings
from benchhand_kernel.drawing.plan import View, ViewPlan
from benchhand_kernel.drawing.primitives import Line, Polygon, Tag, line
from benchhand_kernel.drawing.sectioncheck import plane_marked_findings
from benchhand_kernel.drawing.sectionview import SectionView, fill_primitives, label, plane_marks

OWNER = "cut"
ANCHOR = Point(100.0, 100.0)


def rectangle(x0: float, y0: float, width: float, height: float, turn_deg: float = 0.0) -> tuple[Point, ...]:
    c, s = math.cos(math.radians(turn_deg)), math.sin(math.radians(turn_deg))
    corners = ((0, 0), (width, 0), (width, height), (0, height))
    return tuple(
        Point(100 + x0 + c * x + s * y, 100 + y0 - s * x + c * y) for x, y in corners
    )  # turned as printed


def circle(radius: float, points: int = 720, reverse: bool = False) -> tuple[Point, ...]:
    ring = tuple(
        Point(
            100 + radius * math.cos(2 * math.pi * k / points),
            100 + radius * math.sin(2 * math.pi * k / points),
        )
        for k in range(points)
    )
    return ring[::-1] if reverse else ring


def lined(faces: list[Face], *, angle: float | None = None, spacing: float | None = None) -> list[Line]:
    """The lining the sheet paints over ``faces``, or one with the given angle or spacing."""
    width = hatch.typical_width(faces)
    angle = hatch.lining_angle_deg(faces) if angle is None else angle
    spacing = hatch.spacing_for(width) if spacing is None else spacing
    return [
        line(piece.a, piece.b, 0.25, Tag("hatch", OWNER))
        for face in faces
        for piece in hatch.hatch_lines(face, angle, spacing, ANCHOR)
    ]


def solid(face: Face) -> list[Polygon]:
    return [Polygon(points, True, 0.05, "hatch", OWNER) for points in hatch.trapezoids(face)]


def messages(faces: Sequence[Face], lines: Sequence[Line], fills: Sequence[Polygon] = ()) -> list[str]:
    found = hatch_findings(OWNER, faces, lines, fills)
    assert {f.code for f in found} <= {SECTION_HATCH}
    return [f.message for f in found]


@pytest.mark.parametrize(
    ("faces", "width", "spacing"),
    [
        ([(rectangle(0, 0, 25, 4),)], 100 / 29, 100 / 87),  # a 4 mm plate's face
        ([(rectangle(0, 0, 25, 4),), (rectangle(35, 0, 25, 4),)], 100 / 29, 100 / 87),
        ([(circle(10.0), circle(8.0, reverse=True))], 2.0, 0.7),  # a tube's wall, at the least spacing
        ([(rectangle(0, 0, 25, 20),)], 1000 / 90, 3.0),  # a 20 mm block's face, at the greatest
        ([(rectangle(0, 0, 30, 20),), (rectangle(0, 30, 40, 1.5),)], 1320 / 183, 1320 / 549),
    ],
)
def test_the_typical_width_is_twice_the_area_over_the_loops_and_the_spacing_a_third_of_it(
    faces: list[Face], width: float, spacing: float
) -> None:
    assert hatch.typical_width(faces) == pytest.approx(width, abs=1e-3)
    assert hatch.spacing_for(hatch.typical_width(faces)) == pytest.approx(spacing, abs=1e-3)


def test_a_part_with_a_thick_and_a_thin_face_is_lined_alike_and_passes() -> None:
    """A 30 x 20 body and a 1.5 mm shell of the same part take one lining, spaced 1320/549 mm."""
    faces: list[Face] = [(rectangle(0, 0, 30, 20),), (rectangle(0, 30, 40, 1.5),)]
    lines = lined(faces)
    assert messages(faces, lines) == []
    shell = [p for p in lines if hatch.contains(faces[1], (p.segment.a + p.segment.b).scaled(0.5))]
    assert shell, "the thin face carries the part's lining"
    levels = sorted({round(p.segment.a.x + p.segment.a.y, 3) for p in lines})
    assert min(b - a for a, b in zip(levels, levels[1:], strict=False)) == pytest.approx(
        1320 / 549 * math.sqrt(2), abs=2e-3
    )


def test_a_part_lined_two_ways_fails() -> None:
    thick, thin = (rectangle(0, 0, 30, 20),), (rectangle(0, 30, 40, 1.5),)
    faces = [thick, thin]
    body = [p for p in lined(faces) if hatch.contains(thick, (p.segment.a + p.segment.b).scaled(0.5))]
    two_ways = [
        "section cut is filled 2 ways across its cut faces; one part takes one lining or one solid fill in a view"
    ]
    assert messages(faces, body, solid(thin)) == two_ways
    assert messages(faces, body + lined([thin], spacing=0.9, angle=135.0)) == two_ways


def test_a_thin_part_is_solid_in_every_face_and_a_lining_there_fails() -> None:
    faces: list[Face] = [(rectangle(0, 0, 40, 1.5),), (rectangle(0, 10, 40, 1.5),)]
    assert hatch.is_thin(hatch.typical_width(faces))
    assert messages(faces, [], solid(faces[0]) + solid(faces[1])) == []
    assert any(
        "lines across its 1.45 mm typical width, under 3" in m
        for m in messages(faces, lined(faces, spacing=0.7))
    )


def test_a_wide_face_with_a_hole_is_lined_around_the_hole_and_passes() -> None:
    face: Face = (circle(30.0), circle(10.0, reverse=True))
    lines = lined([face])
    assert messages([face], lines) == []
    assert lines
    assert hatch.lining_angle_deg([face]) == 45.0
    hole = circle(10.0)
    assert not any(hatch.contains((hole,), (p.segment.a + p.segment.b).scaled(0.5)) for p in lines)


def test_lining_over_a_faces_own_hole_fails() -> None:
    face: Face = (circle(30.0), circle(10.0, reverse=True))
    over = lined([(face[0],)])  # the lattice of the outer loop alone: its lines run across the hole
    assert any("over a hole or outside every cut face" in m for m in messages([face], over))


def test_a_line_that_leaves_the_face_across_an_off_centre_hole_fails() -> None:
    hole = tuple(Point(100 + 5 + x, 100 + 14 + y) for x, y in ((0, 0), (0, 4), (4, 4), (4, 0)))
    face: Face = (rectangle(0, 0, 40, 20), hole)
    lines = lined([face])
    assert messages([face], lines) == []
    across = lined([(face[0],)])
    found = messages([face], across)
    assert any("run over its own hole or past its outline" in m for m in found)


def test_a_face_without_a_fill_fails() -> None:
    first, second = (rectangle(0, 0, 30, 30),), (rectangle(40, 0, 30, 30),)
    assert messages([first, second], lined([first, second])[: len(lined([first]))]) == [
        "section cut: face 1 has a missing fill"
    ]


def test_a_line_missing_from_a_faces_lining_leaves_a_stripe_bare() -> None:
    face: Face = (rectangle(0, 0, 30, 30),)
    lines = lined([face])
    found = messages([face], lines[:-3])
    assert found == ["section cut: the lining of face 0 leaves 3 stripes bare"]


def test_spacing_density_and_a_solid_fill_on_a_wide_part_are_each_refused() -> None:
    strip: list[Face] = [(rectangle(0, 0, 40, 2),)]  # typical width 1.90 mm: solid
    assert messages(strip, [], solid(strip[0])) == []
    found = messages(strip, lined(strip, spacing=0.7))
    assert any("gives 2.7 lines across its 1.90 mm typical width, under 3" in m for m in found)
    assert any("is lined at a typical width of 1.90 mm, which is solid" in m for m in found)
    narrow = messages(strip, lined(strip, spacing=0.5))
    assert any("under the 0.7 mm minimum" in m for m in narrow)
    block: list[Face] = [(rectangle(0, 0, 25, 20),)]
    assert messages(block, [], solid(block[0])) == [
        "section cut is filled solid at a typical width of 11.11 mm, which takes a lining"
    ]
    wide = messages(block, lined(block, spacing=1.5))
    assert any("spaces its lines 1.50 mm, not the 3.00 mm" in m for m in wide)


def test_a_solid_fill_that_leaves_part_of_the_face_bare_fails() -> None:
    face: Face = (rectangle(0, 0, 40, 1.5),)
    half = solid(face)[:1]
    assert half and len(hatch.trapezoids(face)) == 1
    short = Polygon(tuple(Point(p.x, p.y) for p in half[0].points[:3]), True, 0.05, "hatch", OWNER)
    assert any("covers" in m for m in messages([face], [], [short]))


def test_a_solid_fill_of_a_face_with_a_hole_is_the_face_less_the_hole() -> None:
    ring: Face = (circle(10.0, 120), circle(9.0, 120, reverse=True))
    area = sum(hatch.polygon_area(points) for points in hatch.trapezoids(ring))
    assert area == pytest.approx(hatch.face_area(ring), rel=1e-9)
    assert messages([ring], [], solid(ring)) == []


def test_a_section_through_no_material_fails() -> None:
    assert [f.code for f in no_material_findings("cut", [])] == [NO_MATERIAL]
    assert [f.code for f in no_material_findings("cut", [(rectangle(0, 0, 0, 5),)])] == [NO_MATERIAL]
    assert no_material_findings("cut", [(rectangle(0, 0, 5, 5),)]) == []


@pytest.mark.parametrize(
    ("turn", "angle"),
    [(0.0, 45.0), (30.0, 75.0), (-0.5, 44.5), (90.0, 45.0)],
)
def test_the_lining_runs_at_45_degrees_to_the_main_outline(turn: float, angle: float) -> None:
    face: Face = (rectangle(0, 0, 40, 10, turn),)
    assert hatch.lining_angle_deg([face]) == pytest.approx(angle, abs=1e-6)
    assert messages([face], lined([face])) == []
    assert any("not 45° to the main outline" in m for m in messages([face], lined([face], angle=angle + 10)))


def test_a_face_with_no_main_outline_is_lined_at_45_degrees_to_the_sheet() -> None:
    face: Face = (circle(30.0), circle(10.0, reverse=True))
    assert hatch.main_outline_deg(face) == 0.0
    assert hatch.lining_angle_deg([face]) == 45.0


# --- the cutting-plane marks -------------------------------------------------------------------------------------

PARENT = ViewPlan("top", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), "below")
SECTION_PLAN = ViewPlan("section_a", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "section")


def _view(plan: ViewPlan, at: Point) -> View:
    corners = (Point(0, 0), Point(40, 0), Point(40, 20), Point(0, 20))
    edges = tuple(Segment(a + at, b + at) for a, b in zip(corners, (*corners[1:], corners[0]), strict=True))
    return View(plan, 2.0, at, edges, (), (), "<svg/>", Box(at.x, at.y, at.x + 40, at.y + 20))


def _section() -> tuple[SectionView, View]:
    parent = _view(PARENT, Point(100.0, 150.0))
    face: Face = (rectangle(0, 0, 10, 10),)
    section = SectionView(
        "section_a",
        "A",
        "top",
        (25.0, 0.0, 0.0),
        (0.0, -1.0, 0.0),
        _view(SECTION_PLAN, Point(200.0, 60.0)),
        (face,),
    )
    return section, parent


def test_the_cutting_plane_is_marked_on_its_parent_view_and_the_section_is_labelled() -> None:
    section, parent = _section()
    marks = plane_marks(parent, section)
    painted = [*marks, label(section)]
    assert plane_marked_findings(section, parent, painted) == []
    thick = [m for m in marks if isinstance(m, Line) and m.width == 0.5]
    chain = [m for m in marks if isinstance(m, Line) and m.dash == "chain"]
    assert (len(thick), len(chain)) == (2, 1)
    here = parent.to_sheet(section.origin)
    assert all(
        abs(m.segment.a.y - here.y) < 1e-9 and abs(m.segment.b.y - here.y) < 1e-9 for m in (*thick, *chain)
    )
    ends = [p.x for m in thick for p in (m.segment.a, m.segment.b)]
    assert (min(ends), max(ends)) == (parent.box.x0 - 8.0, parent.box.x1 + 8.0)
    arrows = [m for m in marks if isinstance(m, Polygon)]
    assert [(a.points[0].y - here.y) for a in arrows] == [-5.0, -5.0], (
        "the arrows point the way the section is seen"
    )


@pytest.mark.parametrize(
    ("drop", "what"),
    [
        (lambda m: not (isinstance(m, Line) and m.dash == "chain"), "cutting-plane line"),
        (lambda m: not isinstance(m, Polygon), "arrowheads"),
        (lambda m: not hasattr(m, "text"), "letters"),
    ],
)
def test_a_cutting_plane_line_arrows_or_letters_missing_from_the_parent_view_fail(
    drop: Callable[[object], bool], what: str
) -> None:
    section, parent = _section()
    painted = [m for m in plane_marks(parent, section) if drop(m)] + [label(section)]
    found = plane_marked_findings(section, parent, painted)
    assert [f.code for f in found] == [PLANE_MARKED]
    assert what in found[0].message


def test_marks_painted_on_another_view_and_a_missing_label_fail() -> None:
    section, parent = _section()
    elsewhere = _view(PARENT, Point(300.0, 150.0))
    found = plane_marked_findings(section, parent, plane_marks(elsewhere, section))
    assert [f.code for f in found] == [PLANE_MARKED] * 4
    assert "label" in found[-1].message


def test_a_lining_that_needs_more_lines_than_a_sheet_holds_is_over_budget() -> None:
    big = tuple(Point(x, y) for x, y in ((0, 0), (100000, 0), (100000, 100000), (0, 100000)))
    section = SectionView(
        "section_a",
        "A",
        "top",
        (0.0, 0.0, 0.0),
        (0.0, -1.0, 0.0),
        _view(SECTION_PLAN, Point(0, 0)),
        ((big,),),
    )
    with pytest.raises(DrawingRefused) as raised:
        fill_primitives(section)
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
