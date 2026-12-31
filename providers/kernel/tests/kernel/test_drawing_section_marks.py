# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sizes, datums and diameters that only a section view holds (bead bhn-hdcaj.36, batch F; the slice of M6.4d,
bhn-bn3w.9.14, that the lamp's sheets need).

The part is a 40 x 10 x 40 mm plate, y 0 to 10, with two blind ⌀10 bores on one axis along y: the front bore in
from the front face (y 0 to 4) and the rear bore in from the rear face (y 6 to 10), a web between them. The one
orthographic view looks at the rear face, so it sees the two faces face-on and the front bore's rim hidden behind
the web: only the section through the bores' axis sees the faces edge-on, on their own traces, which the front bore
splits, and the walls of both bores. The cases compose in process on build123d shapes; ``test_drawing_frame`` holds
the lamp's."""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest
from test_drawing import SUITE

if SUITE != "build123d":
    pytest.skip("the drawing layer is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.annotations import Dimension  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import EXTENSION_GAP_MM, ON_GEOMETRY_MM, centre_owner  # noqa: E402
from benchhand_kernel.drawing.geometry import (  # noqa: E402
    Box,
    Point,
    Segment,
    distance_to_line,
    distance_to_segment,
    runs,
)
from benchhand_kernel.drawing.layout import (  # noqa: E402
    OUTWARD,
    AcrossPlace,
    LinearPlace,
    _across_places,
    across_dimension,
    centre_lines,
    edge_spans,
    mark_spans,
    wall_sides,
)
from benchhand_kernel.drawing.plan import View, ViewPlan  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature, PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.section import Cut, Lineage, _trace, build_section  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, item  # noqa: E402
from test_drawing_incline import DEFAULTS, TABLE, TITLE, _plane_patch  # noqa: E402


def _plate() -> bd.Shape:
    along_y = bd.Rot(90, 0, 0)
    plate = bd.Pos(0, 5, 0) * bd.Box(40, 10, 40)
    return (
        plate - bd.Pos(0, 2, 0) * along_y * bd.Cylinder(5, 4) - bd.Pos(0, 8, 0) * along_y * bd.Cylinder(5, 4)
    )


FEATURES = {
    "front_face": _plane_patch((15.0, 0.0, 15.0), (0.0, -1.0, 0.0)),
    "rear_face": _plane_patch((15.0, 10.0, 15.0), (0.0, 1.0, 0.0)),
    "front_bore": _plane_patch((5.0, 2.0, 0.0), (-1.0, 0.0, 0.0), "cylinder"),
    "rear_bore": _plane_patch((5.0, 8.0, 0.0), (-1.0, 0.0, 0.0), "cylinder"),
}
THICKNESS = {"id": "plate_thickness", "operation": "thickness", "features": ["front_face", "rear_face"]}
DIAMETER = {"id": "front_bore_diameter", "operation": "diameter", "features": ["front_bore"]}


def _table(dimensions: list[dict[str, Any]], datums: dict[str, Any] | None = None) -> dict[str, Any]:
    """The view of the rear face and a section through the bores' axis."""
    table = {
        key: copy.deepcopy(TABLE[key]) for key in ("type", "tolerance_policy", "edges", "surface_texture")
    }
    table |= {
        "views": [
            {"id": "rear", "kind": "orthographic", "normal_to": "rear_face"},
            {"id": "section_a", "kind": "section", "through": ["front_bore"]},
        ],
        "dimensions": dimensions,
        "sheet": {"sizes": ["A3"], "orientation": "landscape", "scale": "2:1"},
    }
    return table | ({"datum_features": datums} if datums else {})


def _compose(table: dict[str, Any]) -> Sheet:
    asked = Asked(ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS))
    return compose(_plate(), FEATURES, asked, TITLE)


@pytest.fixture(scope="module")
def sheet() -> Sheet:
    return _compose(_table([THICKNESS, DIAMETER], {"A": {"feature": "front_face", "role": "plane"}}))


def _owned(sheet: Sheet, owner: str, kind: type, role: str) -> list:
    return [p for p in sheet.annotations if isinstance(p, kind) and p.owner == owner and p.role == role]


def test_the_plate_s_thickness_datum_and_front_bore_are_drawn_in_the_section_and_pass_every_check(
    sheet: Sheet,
) -> None:
    """Only the section sees the two faces edge-on and the front bore's own wall, so all three are drawn there, and
    the sheet's checks find nothing."""
    assert checks.check_sheet(sheet) == []
    placed = {d.id: d.view for d in sheet.dimensions}
    assert placed == {"plate_thickness": "section_a", "front_bore_diameter": "section_a"}
    assert [t.text for t in _owned(sheet, "plate_thickness", Text, "value")] == ["10"]
    assert [t.text for t in _owned(sheet, "front_bore_diameter", Text, "value")] == ["\u230010"]


def test_the_datum_triangle_stands_on_a_segment_of_the_front_face_s_own_trace_not_on_its_gap(
    sheet: Sheet,
) -> None:
    """The front bore splits the front face's trace in two at the axis. The triangle's whole base stands on one of
    the two segments, both its corners on it, never over the gap between them, where the cut meets no face of the
    plane."""
    (section,) = sheet.sections
    trace = section.view.trace("front_face")
    assert trace is not None and len(trace) == 2
    (triangle,) = _owned(sheet, "datum_A", Polygon, "datum")
    assert any(all(distance_to_segment(c, s) <= ON_GEOMETRY_MM for c in triangle.points[:2]) for s in trace)


def _shifted(p: Any, by: Point) -> Any:
    if isinstance(p, Polygon):
        return dataclasses.replace(p, points=tuple(q + by for q in p.points))
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    box = p.box
    return dataclasses.replace(
        p,
        box=dataclasses.replace(box, x0=box.x0 + by.x, x1=box.x1 + by.x, y0=box.y0 + by.y, y1=box.y1 + by.y),
    )


def test_a_datum_indicator_moved_onto_the_gap_of_its_trace_is_characteristic_missing(sheet: Sheet) -> None:
    """The indicator slid along the front face's line to the axis, where the bore leaves no face of the plane: the
    triangle still lies on the line the face's edge runs along, but on no segment of the face's own trace."""
    (section,) = sheet.sections
    axis = section.view.to_sheet((0.0, 0.0, 0.0))
    (triangle,) = _owned(sheet, "datum_A", Polygon, "datum")
    base = (triangle.points[0] + triangle.points[1]).scaled(0.5)
    by = axis - base
    tampered = dataclasses.replace(
        sheet, annotations=[_shifted(p, by) if p.owner == "datum_A" else p for p in sheet.annotations]
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on front_face")
    ]


def test_a_datum_indicator_slid_until_half_its_base_overhangs_the_bore_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The intact indicator slid along its segment of the front face's trace until the middle of its base is 0.1 mm
    inside the segment's end at the bore: the middle still lies on the trace, but half the base stands over the bore,
    where the cut meets no face of the plane."""
    (section,) = sheet.sections
    trace = section.view.trace("front_face")
    assert trace is not None
    axis = section.view.to_sheet((0.0, 0.0, 0.0))
    (triangle,) = _owned(sheet, "datum_A", Polygon, "datum")
    base = (triangle.points[0] + triangle.points[1]).scaled(0.5)
    (segment,) = [s for s in trace if distance_to_segment(base, s) <= ON_GEOMETRY_MM]
    near, far = sorted((segment.a, segment.b), key=lambda p: (p - axis).length())
    target = near + (far - near).unit().scaled(0.1)
    tampered = dataclasses.replace(
        sheet,
        annotations=[_shifted(p, target - base) if p.owner == "datum_A" else p for p in sheet.annotations],
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on front_face")
    ]


def _ends_toward(wall: tuple[Segment, ...], toward: Point) -> list[Point]:
    """The end of each segment of ``wall`` nearer ``toward``, ordered across the sheet."""
    ends = [min((s.a, s.b), key=lambda p: (p - toward).length()) for s in wall]
    return sorted(ends, key=lambda p: (p.x, p.y))


def test_the_front_bore_s_diameter_leaves_its_own_wall_at_the_front_never_the_rear_bore_s(
    sheet: Sheet,
) -> None:
    """The bores share their axis and radius, so their walls lie on two lines of the section. Toward the rear, an
    extension line would run on through the web and along the rear bore's wall, so the diameter stands off the front
    face, its extension lines 1 mm beyond the front bore's own wall's front ends, running away from it."""
    (section,) = sheet.sections
    wall = section.view.wall("front_bore")
    assert len(wall) == 2
    front, rear = (section.view.to_sheet((0.0, y, 0.0)) for y in (0.0, 10.0))
    ends = _ends_toward(wall, front)
    lines = sorted(
        _owned(sheet, "front_bore_diameter", Line, "extension"),
        key=lambda ln: (ln.segment.a.x, ln.segment.a.y),
    )
    assert len(lines) == 2
    away = (front - rear).unit()
    for end, ln in zip(ends, lines, strict=True):
        run = ln.segment.b - ln.segment.a
        assert ln.segment.a.x - end.x == pytest.approx(away.x * EXTENSION_GAP_MM, abs=1e-6)
        assert ln.segment.a.y - end.y == pytest.approx(away.y * EXTENSION_GAP_MM, abs=1e-6)
        assert run.x * away.x + run.y * away.y == pytest.approx(run.length(), abs=1e-6)


def _mirrored(p: Any, middle: Point, u: Point) -> Any:
    """``p`` reflected across the sheet line through ``middle`` square to the unit ``u``."""

    def flip(q: Point) -> Point:
        return q - u.scaled(2 * ((q.x - middle.x) * u.x + (q.y - middle.y) * u.y))

    if isinstance(p, Polygon):
        return dataclasses.replace(p, points=tuple(flip(q) for q in p.points))
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(flip(p.segment.a), flip(p.segment.b)))
    a, b = flip(Point(p.box.x0, p.box.y0)), flip(Point(p.box.x1, p.box.y1))
    box = dataclasses.replace(p.box, x0=min(a.x, b.x), y0=min(a.y, b.y), x1=max(a.x, b.x), y1=max(a.y, b.y))
    return dataclasses.replace(p, box=box)


def test_extension_lines_moved_onto_the_coaxial_rear_bore_s_wall_are_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The diameter mirrored across the web, so its extension lines leave the rear bore's wall, on the same two lines
    and 1 mm beyond its ends at the rear face, running away from it, and its dimension line and arrows still join
    them: the rear bore's wall is no wall of the front bore, so the diameter no longer reaches its feature."""
    (section,) = sheet.sections
    rear = section.view.to_sheet((0.0, 10.0, 0.0))
    front = section.view.to_sheet((0.0, 0.0, 0.0))
    middle, away = (front + rear).scaled(0.5), (rear - front).unit()
    tampered = dataclasses.replace(
        sheet,
        annotations=[
            _mirrored(p, middle, away) if p.owner == "front_bore_diameter" else p for p in sheet.annotations
        ],
    )
    lines = _owned(tampered, "front_bore_diameter", Line, "extension")
    rear_ends = [section.view.to_sheet((x, 10.0, 0.0)) for x in (-5.0, 5.0)]  # the rear bore's wall's ends
    assert all(
        any((ln.segment.a - end - away.scaled(EXTENSION_GAP_MM)).length() <= 1e-6 for ln in lines)
        for end in rear_ends
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension front_bore_diameter: its painted extension lines don't leave front_bore's own wall in a "
            "section",
        )
    ]


FRONT = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
TOP = ViewPlan("top", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), "below")


@dataclasses.dataclass(frozen=True)
class _Record:
    id: str


def test_a_cut_through_the_axis_proves_the_bore_s_wall_and_a_cut_beside_it_proves_none() -> None:
    """Cut through the axis, the section holds the front bore's own wall at its radius on each side, y 0 to 4. Cut
    2 mm off it, the plane meets the wall on a chord, not at the radius, so the section proves no wall and no
    diameter stands on it there."""
    shape = _plate()
    bore = resolve_features(shape, FEATURES, {"front_bore"})["front_bore"]
    assert isinstance(bore, AxisFeature)
    walls, views = {}, {}
    for x in (0.0, 2.0):
        cut = Cut((x, 0.0, 0.0), (1.0, 0.0, 0.0), TOP, FRONT, axes=(bore,))
        views[x] = build_section(shape, _Record("section_a"), "A", cut, 1.0).view
        walls[x] = views[x].wall("front_bore")
    assert walls[2.0] == ()
    drawn = sorted((round(p.x, 6), round(p.y, 6)) for s in walls[0.0] for p in (s.a, s.b))
    model = [views[0.0].to_sheet((0.0, y, z)) for y in (0.0, 4.0) for z in (-5.0, 5.0)]
    assert drawn == sorted((round(p.x, 6), round(p.y, 6)) for p in model)


def _imprinted() -> bd.Shape:
    """The plate with a patch imprinted on the front face, x -6 to 0 and z 8 to 14, and one on the front bore's wall,
    from its line at z 5 a quarter turn toward -x, y 1 to 3: each a face of its own whose whole boundary the
    surrounding face shares, and whose edge at x 0 lies on the cut there."""
    shape = _plate()
    patch = bd.Face.make_rect(6, 6, bd.Plane(origin=(-3, 0, 11), z_dir=(0, -1, 0)))
    quarter = bd.Solid.make_cylinder(5, 2, bd.Plane(origin=(0, 1, 0), z_dir=(0, 1, 0)), angle=90)
    (arc,) = [f for f in quarter.faces() if f.geom_type == bd.GeomType.CYLINDER]
    for tool in (patch, arc.rotate(bd.Axis((0, 0, 0), (0, 1, 0)), -90)):
        (shape,) = shape.split(tool, keep=bd.Keep.ALL)
    return shape


def _imprinted_section() -> View:
    """The imprinted plate cut at x 0, keeping x below it, along one boundary of each patch, with the patch kept."""
    shape = _imprinted()
    found = resolve_features(shape, FEATURES, {"front_face", "front_bore"})
    face, bore = found["front_face"], found["front_bore"]
    assert isinstance(bore, AxisFeature) and isinstance(face, PlaneFeature)
    cut = Cut((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), TOP, FRONT, planes=(face,), axes=(bore,))
    return build_section(shape, _Record("section_a"), "A", cut, 1.0).view


def _on(view: View, segments: tuple[Segment, ...], at: tuple[float, float, float]) -> bool:
    return any(distance_to_segment(view.to_sheet(at), s) <= ON_GEOMETRY_MM for s in segments)


def test_a_patch_imprinted_on_the_plane_and_kept_by_the_cut_is_no_part_of_its_trace() -> None:
    """The front face meets the cut at the patch only from the removed side, so its trace stops at the patch, z 8 to
    14, and resumes past it. Probing the patch's edges for points on the front face would credit the patch, whose
    whole boundary the face shares."""
    view = _imprinted_section()
    trace = view.trace("front_face")
    assert trace is not None
    assert [_on(view, trace, (0.0, 0.0, z)) for z in (-12.0, 6.5, 11.0, 17.0)] == [True, True, False, True]


def test_a_patch_imprinted_on_the_wall_and_kept_by_the_cut_is_no_part_of_the_bore_s_wall() -> None:
    """The bore's wall at z 5 meets the cut at the patch, y 1 to 3, only from the removed side, so the wall the
    section proves there stops at the patch and resumes past it; the side at z -5 is whole."""
    view = _imprinted_section()
    wall = view.wall("front_bore")
    assert [_on(view, wall, (0.0, y, 5.0)) for y in (0.5, 2.0, 3.5)] == [True, False, True]
    assert _on(view, wall, (0.0, 2.0, -5.0))


def _section_view(radius: float, sides: tuple[float, ...]) -> tuple[View, AxisFeature]:
    """A section at 1:10 that holds the axis of a bore of ``radius`` along y, its wall proven on each of ``sides``
    (-1 or 1) of the axis from y 0 to 4, inside a 4 x 4 mm outline."""
    bore = AxisFeature("tiny", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), radius, ((0.0, 0.0, 0.0), (0.0, 4.0, 0.0)))
    origin = Point(100.0, 100.0)

    def at(x: float, y: float) -> Point:
        return Point(origin.x + 0.1 * x, origin.y - 0.1 * y)

    wall = tuple(Segment(at(s * radius, 0.0), at(s * radius, 4.0)) for s in sides)
    corners = [at(-2.0, 0.0), at(2.0, 0.0), at(2.0, 4.0), at(-2.0, 4.0)]
    outline = tuple(Segment(corners[i], corners[(i + 1) % 4]) for i in range(4))
    view = View(
        TOP, 0.1, origin, outline, (), (), "", Box.around(corners), traces=(), walls=(("tiny", wall),)
    )
    return view, bore


def test_one_wall_of_a_bore_too_small_to_tell_its_sides_apart_is_no_diameter_across() -> None:
    """At 1:10 a 0.04 mm bore has a sheet radius of 0.004 mm, so one wall lies within 0.01 mm of both signed radii.
    It counts for one side at most, and below the least radius the across diameter is drawn at, for none: one wall,
    or two, give no place. A bore large enough to draw gets two distinct extension lines and two distinct arrows."""
    for sides in ((1.0,), (-1.0, 1.0)):
        view, bore = _section_view(0.04, sides)
        assert wall_sides(view, bore) is None
        dimension = Dimension("tiny_diameter", "diameter", ("tiny",), 0.08, False, across=True)
        assert list(_across_places(dimension, bore, {"top": view})) == []
    view, bore = _section_view(0.4, (-1.0, 1.0))
    found = wall_sides(view, bore)
    assert found is not None and all(len(side) == 1 for side in found) and found[0] != found[1]
    dimension = Dimension("tiny_diameter", "diameter", ("tiny",), 0.8, False, across=True)
    place = next(iter(_across_places(dimension, bore, {"top": view})))
    assert isinstance(place, LinearPlace)
    painted = across_dimension(dimension, place, view, bore).primitives
    lines = [p for p in painted if isinstance(p, Line) and p.role == "extension"]
    arrows = [p for p in painted if isinstance(p, Polygon) and p.role == "arrow"]
    origins = {(round(p.segment.a.x, 6), round(p.segment.a.y, 6)) for p in lines}
    tips = {(round(p.points[0].x, 6), round(p.points[0].y, 6)) for p in arrows}
    assert len(origins) == 2 and len(tips) == 2


def test_an_axis_datum_across_stands_in_line_with_the_dimension_line_and_needs_its_arrows_between() -> None:
    """A diameter across the outline that carries its feature's axis datum (batch B4): its triangle's base lies on
    the extension line at the place's end, centred where the dimension line meets it, and its apex and stem run on
    along the dimension line beyond that end, outside the arrow. Where the arrows can't stand between the extension
    lines, a triangle beyond one would lie on that arrow, so the view offers the datum no place; without the datum
    the same diameter keeps its places."""
    narrow, bore = _section_view(0.4, (-1.0, 1.0))
    dimension = Dimension("tiny_diameter", "diameter", ("tiny",), 0.8, False, across=True)
    assert list(_across_places(dimension, bore, {"top": narrow}, ["C"])) == []
    assert list(_across_places(dimension, bore, {"top": narrow}))
    view, bore = _section_view(100.0, (-1.0, 1.0))
    dimension = Dimension("tiny_diameter", "diameter", ("tiny",), 200.0, False, across=True)
    places = [p for p in _across_places(dimension, bore, {"top": view}, ["C"]) if isinstance(p, AcrossPlace)]
    assert places and len(places) == len(list(_across_places(dimension, bore, {"top": view}, ["C"])))
    assert {p.end for p in places} == {0, 1}
    for place in places[:2]:
        painted = across_dimension(dimension, place, view, bore, ["C"]).primitives
        (dim_line,) = [p.segment for p in painted if isinstance(p, Line) and p.role == "dimension"]
        extensions = [p.segment for p in painted if isinstance(p, Line) and p.role == "extension"]
        (triangle,) = [p for p in painted if isinstance(p, Polygon) and p.role == "datum"]
        a, b, apex = triangle.points
        end, other = (dim_line.a, dim_line.b)[place.end], (dim_line.a, dim_line.b)[1 - place.end]
        assert ((a + b).scaled(0.5) - end).length() <= 1e-9
        assert any(
            distance_to_segment(a, e) <= 1e-9 and distance_to_segment(b, e) <= 1e-9 for e in extensions
        )
        assert distance_to_line(apex, dim_line) <= 1e-9
        assert (apex - other).length() > (end - other).length()


def _retouched(sheet: Sheet, owner: str, change: Any) -> Sheet:
    return dataclasses.replace(
        sheet, annotations=[change(p) if p.owner == owner else p for p in sheet.annotations]
    )


def test_a_dimension_line_short_of_its_extension_lines_fails_the_painted_checks(sheet: Sheet) -> None:
    """The front bore's diameter with its dimension line and arrow tips 0.5 mm beyond the wall's front ends and each
    extension line from 1 mm to 2.5 mm: the gap and the overshoot past the dimension line's own line are right, but
    the dimension line crosses no painted extension line, and no arrow tip is on one."""
    (section,) = sheet.sections
    front, rear = (section.view.to_sheet((0.0, y, 0.0)) for y in (0.0, 10.0))
    away = (front - rear).unit()
    ends = _ends_toward(section.view.wall("front_bore"), front)
    tips = [end + away.scaled(0.5) for end in ends]

    def change(p: Any) -> Any:
        if isinstance(p, Line) and p.role == "extension":
            end = min(ends, key=lambda e: (e - p.segment.a).length())
            return dataclasses.replace(p, segment=Segment(end + away.scaled(1.0), end + away.scaled(2.5)))
        if isinstance(p, Line) and p.role == "dimension":
            return dataclasses.replace(p, segment=Segment(*tips))
        if isinstance(p, Polygon) and p.role == "arrow":
            tip = min(tips, key=lambda t: abs(t.x - p.points[0].x) + abs(t.y - p.points[0].y))
            return _shifted(p, tip - p.points[0])
        return p

    tampered = _retouched(sheet, "front_bore_diameter", change)
    found = {(f.code, f.message) for f in checks.check_sheet(tampered)}
    assert (
        "extension.off_dimension",
        "dimension front_bore_diameter: an extension line misses the dimension line",
    ) in found
    assert (
        "drawing.characteristic_missing",
        "dimension front_bore_diameter: the sheet paints its arrows off its extension lines for \u230010",
    ) in found


def test_an_arrow_collapsed_to_its_tip_is_no_arrow(sheet: Sheet) -> None:
    """Each arrow of the front bore's diameter collapsed to its tip, which doesn't move: the tips still meet the
    extension lines on the dimension line, but nothing filled is painted there."""

    def change(p: Any) -> Any:
        if isinstance(p, Polygon) and p.role == "arrow":
            return dataclasses.replace(p, points=(p.points[0],) * 3)
        return p

    tampered = _retouched(sheet, "front_bore_diameter", change)
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension front_bore_diameter: the sheet paints its arrows off its extension lines for \u230010",
        )
    ]


def test_a_hollow_arrowhead_is_no_arrow(sheet: Sheet) -> None:
    """Each arrow of the front bore's diameter changed in one thing only: it is no longer filled, a hollow triangle
    of the same corners."""

    def change(p: Any) -> Any:
        if isinstance(p, Polygon) and p.role == "arrow":
            return dataclasses.replace(p, filled=False)
        return p

    tampered = _retouched(sheet, "front_bore_diameter", change)
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension front_bore_diameter: the sheet paints its arrows off its extension lines for \u230010",
        )
    ]


def test_a_second_section_that_discards_the_bore_draws_no_centre_line_of_it() -> None:
    """A second section, square to x through a side bore at x -10, keeps x below it, beyond the front bore's radius,
    so its kept side holds none of the front bore. The first section keeps the diameter across the bore's own wall
    and its centre line; the second paints no stroke of the bore's centre line."""
    shape = _plate() - bd.Pos(-10, 2, 0) * bd.Rot(90, 0, 0) * bd.Cylinder(2, 4)
    features = FEATURES | {"side_bore": _plane_patch((-8.0, 2.0, 0.0), (-1.0, 0.0, 0.0), "cylinder")}
    table = _table([THICKNESS, DIAMETER])
    table["views"].append(
        {"id": "section_b", "kind": "section", "through": ["side_bore"], "normal_axis": "x"}
    )
    asked = Asked(ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS))
    drawn = compose(shape, features, asked, TITLE)
    assert checks.check_sheet(drawn) == []
    assert {d.id: d.view for d in drawn.dimensions}["front_bore_diameter"] == "section_a"
    sections = {s.id: s.view for s in drawn.sections}
    bore = drawn.features["front_bore"]
    assert isinstance(bore, AxisFeature)
    painted = {repr(item(p)) for p in drawn.annotations if p.owner == centre_owner("front_bore")}
    assert {repr(item(p)) for p in centre_lines(sections["section_a"], bore)} <= painted
    assert not {repr(item(p)) for p in centre_lines(sections["section_b"], bore)} & painted
    stray = _stray_centre_stroke(sections["section_b"], bore, 0.25, 0.75)
    tampered = dataclasses.replace(drawn, annotations=[*drawn.annotations, stray])
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "feature front_bore: the sheet paints a centre line of it in section section_b, whose kept side "
            "doesn't hold its own wall",
        )
    ]


def _stray_centre_stroke(view: View, bore: AxisFeature, start: float, end: float) -> Line:
    """The part of the stroke the placer would draw through the bore in ``view`` from ``start`` to ``end`` of its
    length: a stroke of the bore's centre line that isn't the stroke the placer draws."""
    (full,) = (p for p in centre_lines(view, bore) if isinstance(p, Line))
    along = full.segment.b - full.segment.a
    part = Segment(full.segment.a + along.scaled(start), full.segment.a + along.scaled(end))
    return dataclasses.replace(full, segment=part)


def _gapped_trace(gap: float) -> tuple[View, PlaneFeature]:
    """A section whose one plane has a trace of two 2 mm segments on one line, ``gap`` mm apart."""
    face = PlaneFeature("face", (0.0, 1.0, 0.0), (0.0, 0.0, 0.0), (), (0.0, 0.0, 0.0))
    first = Segment(Point(100.0, 100.0), Point(102.0, 100.0))
    second = Segment(Point(102.0 + gap, 100.0), Point(104.0 + gap, 100.0))
    box = Box(100.0, 90.0, 104.0 + gap, 100.0)
    view = View(TOP, 1.0, Point(100.0, 100.0), (), (), (), "", box, traces=(("face", (first, second)),))
    return view, face


def test_two_trace_segments_a_real_gap_apart_are_two_stretches_however_small_the_gap() -> None:
    """Two 2 mm segments 0.008 mm apart, within the point-on-edge tolerance, share no end: they are two runs, so no
    mark offered a place on the trace stands across the gap, and a segment that shares an end joins."""
    view, face = _gapped_trace(0.008)
    assert len(runs(view.trace("face") or (), ON_GEOMETRY_MM)) == 2
    assert len(edge_spans(view, face, OUTWARD["below"])) == 2
    assert mark_spans(view, face, OUTWARD["below"], 1.75) == []  # a 3.5 mm base fits neither 2 mm segment
    joined, _ = _gapped_trace(0.0)
    assert len(runs(joined.trace("face") or (), ON_GEOMETRY_MM)) == 1
    assert len(mark_spans(joined, face, OUTWARD["below"], 1.75)) == 1


def test_a_datum_base_centred_over_a_real_gap_in_its_trace_is_not_on_the_edge() -> None:
    """A 3.5 mm triangle base centred on the 0.008 mm gap between two 2 mm trace segments, each end 1.75 mm out on a
    segment, is on no continuous run of the trace."""
    view, face = _gapped_trace(0.008)
    middle = 102.004
    base = (Point(middle - 1.75, 100.0), Point(middle + 1.75, 100.0), Point(middle, 103.0))
    triangle = Polygon(base, True, 0.25, "datum", "datum_A")
    assert checks._base_on_edge(view, face, triangle) is False


class _History:
    """A split's record that gives one kept face to each of the part's faces in ``parents``."""

    def __init__(self, kept: bd.Face, parents: list[bd.Face]) -> None:
        self.kept, self.parents = kept, parents

    def modified(self, shape: Any) -> list[Any]:
        return [self.kept.wrapped] if any(shape.IsSame(p.wrapped) for p in self.parents) else []

    def generated(self, shape: Any) -> list[Any]:
        return []


def test_a_kept_face_the_split_gives_to_two_part_faces_is_the_trace_of_neither() -> None:
    """The split's history maps the part's faces A and B to the one kept face, a face of the plane y 0; the plane
    feature owns only A. With A alone mapped the kept face is A's trace; mapped from A and B too, it can't say which
    of them it is, and it is no trace of A."""
    block = bd.Box(4, 4, 4)
    on_plane = block.faces().sort_by(bd.Axis.X)[-1]  # the face at x 2, which the plane y 0 cuts along a line
    other = block.faces().sort_by(bd.Axis.X)[0]
    faces = list(block.faces())
    number = next(i for i, f in enumerate(faces) if f.wrapped.IsSame(on_plane.wrapped))
    face = PlaneFeature("a", (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (), (2.0, 0.0, 0.0), faces=(number,))
    front = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "below")
    view = View(front, 1.0, Point(0.0, 0.0), (), (), (), "", Box(0.0, 0.0, 1.0, 1.0))
    plane = bd.Plane.XZ
    one = Lineage((on_plane,), (_History(on_plane, [on_plane]),), tuple(faces))  # type: ignore[arg-type]
    both = Lineage((on_plane,), (_History(on_plane, [on_plane, other]),), tuple(faces))  # type: ignore[arg-type]
    assert _trace(one, faces, face, plane, view) != ()
    assert _trace(both, faces, face, plane, view) == ()
