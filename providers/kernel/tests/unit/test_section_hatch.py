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
from collections.abc import Callable, Iterator, Sequence

import pytest
from benchhand_kernel.drawing import cover, hatch, lint
from benchhand_kernel.drawing.findings import NO_MATERIAL, PLANE_MARKED, SECTION_HATCH, DrawingRefused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.hatch import Face
from benchhand_kernel.drawing.hatchcheck import hatch_findings, no_material_findings
from benchhand_kernel.drawing.plan import View, ViewPlan
from benchhand_kernel.drawing.primitives import Line, Polygon, Rect, Tag, line, text_at
from benchhand_kernel.drawing.sectioncheck import mark_overlap_findings, plane_marked_findings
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
    assert any("gives 2.72 lines across its 1.90 mm typical width, under 3" in m for m in found)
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
    assert [f.code for f in found] == [PLANE_MARKED] * 5
    assert "label" in found[3].message
    assert "7 painted marks of it are not its cutting plane's" in found[4].message, (
        "the marks painted elsewhere"
    )


def test_a_contradictory_arrowhead_beside_the_marks_fails() -> None:
    """Every valid A-A mark is painted, and a third arrowhead at one end points back toward the removed half."""
    section, parent = _section()
    marks = plane_marks(parent, section)
    arrow = next(m for m in marks if isinstance(m, Polygon))
    tip, base = arrow.points[0], arrow.points[1:]
    end = (base[0] + base[1]).scaled(0.5)
    back = Polygon((end.scaled(2) - tip, *base), True, arrow.width, arrow.role, arrow.owner)
    assert plane_marked_findings(section, parent, [*marks, label(section)]) == []
    found = plane_marked_findings(section, parent, [*marks, back, label(section)])
    assert [(f.code, f.message) for f in found] == [
        (
            PLANE_MARKED,
            "section section_a: 1 painted marks of it are not its cutting plane's line, arrowheads, letters or label",
        )
    ]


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


def test_a_solid_fill_over_a_hole_that_leaves_a_strip_bare_fails() -> None:
    """One rectangle over [0, 18] x [0, 2] has its centroid on material and the face's area, 36 mm\u00b2, but fills
    the hole [4, 8] x [0.5, 1.5] and leaves [18, 20] bare."""
    outer = tuple(Point(x, y) for x, y in ((0, 0), (20, 0), (20, 2), (0, 2)))
    hole = tuple(Point(x, y) for x, y in ((4, 0.5), (4, 1.5), (8, 1.5), (8, 0.5)))
    face: Face = (outer, hole)
    assert hatch.face_area(face) == pytest.approx(36.0)
    assert hatch.is_thin(hatch.typical_width([face]))
    paint = Polygon(
        tuple(Point(x, y) for x, y in ((0, 0), (18, 0), (18, 2), (0, 2))), True, 0.05, "hatch", OWNER
    )
    assert hatch.polygon_area(paint.points) == pytest.approx(36.0) and hatch.contains(
        face, hatch.centroid(paint.points)
    )
    found = messages([face], [], [paint])
    assert found == [
        "section cut: the solid fill of face 0 covers 32.00 of its 36.00 mm², with 4.00 mm² off the face and "
        "0.00 mm² painted twice"
    ]
    assert messages([face], [], solid(face)) == []


def test_a_solid_fill_whose_edge_crosses_the_outline_mid_slab_fails() -> None:
    """The fill's lower edge crosses the face's at x = 5, so it leaves a triangle bare on one side and paints one off
    the face on the other; the face's area and the fill's agree, and so would the two at the slab's middle."""
    face: Face = (tuple(Point(x, y) for x, y in ((0, 0), (10, 0), (10, 1.5), (0, 1.5))),)
    tilted = Polygon(
        tuple(Point(x, y) for x, y in ((0, -0.5), (10, 0.5), (10, 1.5), (0, 1.5))), True, 0.05, "hatch", OWNER
    )
    measured = cover.cover(face, [tilted.points])
    assert measured is not None
    assert (measured.bare, measured.outside, measured.twice) == pytest.approx((1.25, 1.25, 0.0))
    assert any("1.25 mm² off the face" in m for m in messages([face], [], [tilted]))


def test_a_solid_fill_painted_twice_over_part_of_a_face_fails() -> None:
    face: Face = (rectangle(0, 0, 40, 1.5),)
    twice = [*solid(face), Polygon(rectangle(0, 0, 10, 1.5), True, 0.05, "hatch", OWNER)]
    assert any("15.00 mm² painted twice" in m for m in messages([face], [], twice))


@pytest.mark.parametrize(
    ("spacing", "message"),
    [
        (0.69, "section cut spaces its lines 0.69 mm, under the 0.7 mm minimum"),
        (0.71, "section cut gives 2.96 lines across its 2.10 mm typical width, under 3"),
    ],
)
def test_a_lined_part_below_the_least_spacing_or_density_fails(spacing: float, message: str) -> None:
    """A 3 x 7 mm face is 2.1 mm wide, so it is lined, at 0.7 mm; a complete lattice at 0.69 mm is too close and one at
    0.71 mm gives under 3 lines across it, though both are within the spacing's proportional tolerance."""
    face: Face = (rectangle(0, 0, 7, 3),)
    width = hatch.typical_width([face])
    assert width == pytest.approx(2.1) and not hatch.is_thin(width)
    assert messages([face], lined([face])) == []
    lines = lined([face], spacing=spacing)
    assert len(lines) > 5
    assert messages([face], lines) == [message]


def test_the_cutting_plane_line_is_clipped_to_its_parent_and_clears_the_view_beside_it() -> None:
    """A tilted plane's trace on the right view, beside the front one: projecting the parent's corners onto the trace
    ran its chain line back across both of the front view's outlines."""
    front_plan = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
    right_plan = ViewPlan("right", (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), "right")
    front = _outline(front_plan, Point(0.0, 0.0), Box(-20, -100, 20, 100))
    right = _outline(right_plan, Point(152.0, 0.0), Box(52, -100, 252, 100))
    normal = (0.0, 0.5, math.sqrt(3) / 2)
    section = SectionView(
        "section_a",
        "A",
        "right",
        (0.0, -95.0, -90.0),
        normal,
        _view(SECTION_PLAN, Point(400, 0)),
        ((rectangle(0, 0, 10, 10),),),
    )
    marks = plane_marks(right, section)
    clear = front.box.grown(2.0)
    for mark in marks:
        assert not mark.box.overlaps(clear), mark
    assert mark_overlap_findings(section, [front, right], marks) == []
    across = line(Point(-30.0, 0.0), Point(60.0, 0.0), 0.25, Tag("section", "section_a"))
    found = mark_overlap_findings(section, [front, right], [*marks, across])
    assert [(f.code, f.message) for f in found] == [
        (
            "overlap.geometry",
            "the cutting-plane marks of section section_a lie over the geometry of view front",
        )
    ]


def _outline(plan: ViewPlan, origin: Point, box: Box) -> View:
    corners = (Point(box.x0, box.y0), Point(box.x1, box.y0), Point(box.x1, box.y1), Point(box.x0, box.y1))
    edges = tuple(Segment(a, b) for a, b in zip(corners, (*corners[1:], corners[0]), strict=True))
    return View(plan, 1.0, origin, edges, (), (), "<svg/>", box)


def _counting(monkeypatch: pytest.MonkeyPatch, name: str) -> list[int]:
    """Count the pieces ``hatch.<name>`` yields."""
    made = [0]
    original = getattr(hatch, name)

    def counted(*args: object) -> Iterator[object]:
        for piece in original(*args):
            made[0] += 1
            yield piece

    monkeypatch.setattr(hatch, name, counted)
    return made


def _comb(teeth: int, thick: float) -> Face:
    """A comb's outline: a spine 2 mm high and ``teeth`` teeth 30 mm long, each ``thick`` wide with a gap as wide."""
    points = [Point(0.0, 0.0)]
    for k in range(teeth):
        x = 2 * k * thick
        points += [Point(x, -30.0), Point(x + thick, -30.0), Point(x + thick, 0.0), Point(x + 2 * thick, 0.0)]
    points += [Point(2 * teeth * thick, 2.0), Point(0.0, 2.0)]
    return (tuple(points),)


@pytest.mark.parametrize(("thick", "name"), [(12.0, "iter_hatch_lines"), (0.6, "iter_trapezoids")])
def test_a_fill_past_its_budget_stops_as_soon_as_it_passes_it(
    monkeypatch: pytest.MonkeyPatch, thick: float, name: str
) -> None:
    """A 400-tooth comb's lining and its solid fill each have far more pieces than the 50 items the sheet has left:
    neither is made past them."""
    made = _counting(monkeypatch, name)
    section = SectionView(
        "section_a",
        "A",
        "top",
        (0.0, 0.0, 0.0),
        (0.0, -1.0, 0.0),
        _view(SECTION_PLAN, Point(0, 0)),
        (_comb(400, thick),),
    )
    assert hatch.is_thin(hatch.typical_width(section.faces)) == (name == "iter_trapezoids")
    with pytest.raises(DrawingRefused) as raised:
        fill_primitives(section, budget=50)
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    assert made[0] == 51


def _serrated() -> Face:
    """A 2 x 20 mm face with a shallow hole whose serrated top edge steps from x = 0.5 to 1.5 mm in 0.0008 mm, every
    step narrower than a micrometre, as a finely sampled or toothed edge gives."""
    top = [Point(round(100.5 + 0.0008 * k, 4), 110.0 + 0.0005 * (k % 2)) for k in range(1251)]
    return (rectangle(0, 0, 2, 20), (*top, Point(101.5, 109.9), Point(100.5, 109.9)))


def test_a_solid_fill_over_a_serrated_hole_covers_every_narrow_slab() -> None:
    """Each slab between two of the hole's 1251 x positions is 0.8 µm wide; together they are the 1 mm stripe from
    x = 0.5 to 1.5 mm, nearly 20 mm\u00b2 of the face, and the fill paints every one of them."""
    face = _serrated()
    assert hatch.is_thin(hatch.typical_width([face]))
    pieces = hatch.trapezoids(face)
    assert sum(hatch.polygon_area(points) for points in pieces) == pytest.approx(
        hatch.face_area(face), rel=1e-9
    )
    measured = cover.cover(face, pieces)
    assert measured is not None
    assert (measured.bare, measured.outside, measured.twice) == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)
    assert messages([face], [], solid(face)) == []


def test_a_solid_fill_that_leaves_a_serrated_stripe_bare_fails() -> None:
    """A fill of the two sides beside the serrated hole, which leaves the stripe over it bare: the check measures each
    0.8 µm slab, so the stripe's 19.9 mm\u00b2 is bare."""
    face = _serrated()
    sides = [
        Polygon(tuple(Point(x, y) for x, y in corners), True, 0.05, "hatch", OWNER)
        for corners in (
            ((100, 100), (100.5, 100), (100.5, 120), (100, 120)),
            ((101.5, 100), (102, 100), (102, 120), (101.5, 120)),
        )
    ]
    found = messages([face], [], sides)
    assert len(found) == 1
    assert found[0].startswith(
        f"section cut: the solid fill of face 0 covers 20.00 of its {hatch.face_area(face):.2f} mm²"
    )


@pytest.mark.parametrize(
    ("spacing", "message"),
    [
        (0.69, "section cut spaces its lines 0.69 mm, under the 0.7 mm minimum"),
        (0.71, "section cut gives 2.96 lines across its 2.10 mm typical width, under 3"),
    ],
)
def test_every_face_s_lining_is_held_to_the_least_spacing_and_density(spacing: float, message: str) -> None:
    """Two 3 x 7 mm faces of one part, the first lined at its 0.7 mm and the second at ``spacing``: one lining by the
    part's tolerance, yet the second face's lines are too close, or too few across it."""
    faces: list[Face] = [(rectangle(0, 0, 7, 3),), (rectangle(20, 0, 7, 3),)]
    assert hatch.typical_width(faces) == pytest.approx(2.1)
    lines = lined(faces[:1]) + lined(faces[1:], spacing=spacing)
    assert messages(faces, lined(faces)) == []
    assert messages(faces, lines) == [message]


def test_a_section_and_a_dimension_of_one_id_are_two_owners_to_the_lint() -> None:
    """The record keeps view ids and dimension ids apart, so a section and a dimension may both be ``height``. Its
    letter over the dimension's value, its arrowhead under it and its cutting-plane line across a frame are
    overlaps; a dimension's own items are one owner's still."""
    value = text_at("30", 3.5, Point(10.0, 10.0), Tag("value", "height"))
    letter = text_at("A", 5.0, Point(10.0, 9.0), Tag("section", "height"))
    middle = Point((value.box.x0 + value.box.x1) / 2, (value.box.y0 + value.box.y1) / 2)
    arrow = Polygon(
        (middle + Point(-3, 0), middle + Point(2, -1.5), middle + Point(2, 1.5)),
        True,
        0.25,
        "section",
        "height",
    )
    frame = Rect(Box(30.0, 10.0, 40.0, 15.0), 0.35, "frame", "height")
    across = line(Point(28.0, 12.5), Point(42.0, 12.5), 0.5, Tag("section", "height"))
    assert [f.code for f in lint.pair_findings([value], [letter])] == ["overlap.annotation"]
    assert [f.message for f in lint.filled_findings(value, [arrow])] == [
        "text '30' of height lies under the section fill of height"
    ]
    assert [f.code for f in lint.crossed_findings(frame, [across])] == ["overlap.line"]
    assert lint.pair_findings([value], [text_at("A", 5.0, Point(10.0, 9.0), Tag("value", "height"))]) == []
    assert (
        lint.crossed_findings(frame, [line(Point(28, 12.5), Point(42, 12.5), 0.5, Tag("leader", "height"))])
        == []
    )
