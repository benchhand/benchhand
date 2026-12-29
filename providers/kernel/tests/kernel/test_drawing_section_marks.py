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
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import EXTENSION_GAP_MM, ON_GEOMETRY_MM  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.plan import ViewPlan  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature  # noqa: E402
from benchhand_kernel.drawing.section import Cut, build_section  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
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
    """The front bore splits the front face's trace in two at the axis. The triangle's base is centred on one of the
    two segments, never across the gap between them, where the cut meets no face of the plane."""
    (section,) = sheet.sections
    trace = section.view.trace("front_face")
    assert trace is not None and len(trace) == 2
    (triangle,) = _owned(sheet, "datum_A", Polygon, "datum")
    base = (triangle.points[0] + triangle.points[1]).scaled(0.5)
    assert any(distance_to_segment(base, s) <= ON_GEOMETRY_MM for s in trace)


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


def test_extension_lines_moved_onto_the_coaxial_rear_bore_s_wall_are_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The extension lines moved to leave the rear bore's wall, on the same two lines and 1 mm beyond its ends at the
    rear face, running away from it: the rear bore's wall is no wall of the front bore, so the diameter no longer reaches its
    feature."""
    (section,) = sheet.sections
    rear = section.view.to_sheet((0.0, 10.0, 0.0))
    front = section.view.to_sheet((0.0, 0.0, 0.0))
    away = (rear - front).unit()
    lines = sorted(
        _owned(sheet, "front_bore_diameter", Line, "extension"),
        key=lambda ln: (ln.segment.a.x, ln.segment.a.y),
    )
    swapped = {}
    rear_ends = [end + (rear - front) for end in _ends_toward(section.view.wall("front_bore"), front)]
    for ln, end in zip(lines, rear_ends, strict=True):
        start = end + away.scaled(EXTENSION_GAP_MM)
        swapped[id(ln)] = dataclasses.replace(ln, segment=Segment(start, start + away.scaled(20.0)))
    tampered = dataclasses.replace(sheet, annotations=[swapped.get(id(p), p) for p in sheet.annotations])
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
