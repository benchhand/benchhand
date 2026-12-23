# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's readback of its own DXF: what it accepts, and each way it refuses a DXF that isn't the flat pattern.

The part is a Z profile with a hole: unequal flats and one bend each way, so a mirror, a swap or a move shows. flatmat
unfolds it in this process and the provider's own ``rendered_dxf`` writes its DXF; each negative case then changes that
DXF with ezdxf, as a faulty writer might have, and reads it back through ``read_back``.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable
from typing import Any

import flatmat
import pytest
from benchhand_sheet_flatmat import readback
from benchhand_sheet_flatmat.provider import coverage_of, rendered_dxf
from benchhand_sheet_flatmat.readback import read_back
from ezdxf.filemanagement import read
from ezdxf.math import Matrix44
from flatmat.model import Arc, FlatPattern, Line, Loop2D
from parts import Part, drilled, folded, write_step

Z_PART = Part(t=2.0, width=20.0, flats=(40.0, 20.0, 30.0), bends=((90.0, 2.0), (-90.0, 2.0)))
HOLE = (20.0, 10.0, 2.5)
"""``x`` along the first flat, ``z`` across it and the radius."""
LOW_HOLE = (20.0, 14.0, 2.5)
"""A hole whose centre lies at y = 6 in the flat: there a circle sampled through 360 degrees ends 1 ulp off its start
unless it is closed on its first point."""
STRIP = Part(t=1.0, width=2.0, flats=(20.0, 20.0), bends=((90.0, 1.0),))
"""A strip 2 mm wide: shrinking it by 0.0004 mm on each side stays within the point tolerance but takes 0.04 % off
its area."""


def _flat_of(folder: Any, shape: Any, name: str) -> tuple[Any, str]:
    step = write_step(shape, folder / f"{name}.step")
    pattern = flatmat.unfold_step(str(step), k=0.44)
    return pattern, rendered_dxf(pattern, str(folder)).decode()


@pytest.fixture(scope="module")
def flat(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, str]:
    """The Z part's flat pattern and the DXF the provider writes for it."""
    return _flat_of(tmp_path_factory.mktemp("z"), drilled(Z_PART, *HOLE), "z")


@pytest.fixture(scope="module")
def strip(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, str]:
    """The narrow strip's flat pattern and its DXF."""
    return _flat_of(tmp_path_factory.mktemp("strip"), folded(STRIP), "strip")


def changed(text: str, change: Callable[[Any], None]) -> str:
    """``text`` with ``change`` applied to its ezdxf document."""
    doc = read(io.StringIO(text))
    change(doc)
    out = io.StringIO()
    doc.write(out)
    return out.getvalue()


def on_layer(doc: Any, layer: str) -> list[Any]:
    return [entity for entity in doc.modelspace() if entity.dxf.layer == layer]


def codes(flat: tuple[Any, str], change: Callable[[Any], None]) -> list[str]:
    pattern, text = flat
    return sorted({problem["code"] for problem in read_back(changed(text, change), pattern)})


def test_the_pattern_is_what_the_cases_below_assume(flat) -> None:
    pattern, _ = flat
    assert (len(pattern.holes), [(b.id, b.direction) for b in pattern.bends]) == (1, [(1, "up"), (2, "down")])
    assert [round(line.p0[0], 4) for line in pattern.bend_lines] == [42.2619, 66.7858]
    assert round(pattern.size[0], 4) == 99.0478


def test_the_dxf_as_written_agrees_with_its_flat_pattern(flat) -> None:
    pattern, text = flat
    assert read_back(text, pattern) == []


def test_a_dxf_whose_units_were_changed_is_refused(flat) -> None:
    def to_inches(doc: Any) -> None:
        doc.header["$INSUNITS"] = 1

    assert codes(flat, to_inches) == ["units"]
    pattern, text = flat
    [problem] = read_back(changed(text, to_inches), pattern)
    assert problem["message"] == "the DXF's $INSUNITS is 1, not 4 (millimetres)"


def test_a_dxf_with_an_open_outline_is_refused(flat) -> None:
    def drop_an_edge(doc: Any) -> None:
        doc.modelspace().delete_entity(on_layer(doc, "OUTER")[0])

    assert codes(flat, drop_an_edge) == ["entity-count", "outline-open"]


def test_a_full_circle_hole_closes_wherever_it_lies(tmp_path) -> None:
    pattern, text = _flat_of(tmp_path, drilled(Z_PART, *LOW_HOLE), "low")
    assert [segment.center for segment in pattern.holes[0].segments] == [(20.0, 6.0)]
    assert read_back(text, pattern) == []


def _copy_of_the_hole(doc: Any) -> None:
    hole = on_layer(doc, "INNER")[0]
    doc.modelspace().add_circle(hole.dxf.center, hole.dxf.radius, dxfattribs={"layer": "INNER"})


def _polyline_on_the_outline(doc: Any) -> None:
    doc.modelspace().add_lwpolyline([(0.0, 0.0), (10.0, 0.0)], dxfattribs={"layer": "OUTER"})


def _line_on_a_layer_of_its_own(doc: Any) -> None:
    doc.modelspace().add_line((0.0, 0.0), (10.0, 0.0), dxfattribs={"layer": "CUT2"})


def _hole_extruded_the_other_way(doc: Any) -> None:
    on_layer(doc, "INNER")[0].dxf.extrusion = (0.0, 0.0, -1.0)


def _outline_line_lifted(doc: Any) -> None:
    line = next(each for each in on_layer(doc, "OUTER") if each.dxftype() == "LINE")
    line.dxf.start = (line.dxf.start.x, line.dxf.start.y, 1.0)


def _hole_of_no_radius(doc: Any) -> None:
    on_layer(doc, "INNER")[0].dxf.radius = 0.0


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_copy_of_the_hole, ["cut-overlap", "entity-count"]),
        (_polyline_on_the_outline, ["entity-unexpected"]),
        (_line_on_a_layer_of_its_own, ["layer-unknown"]),
        (_hole_extruded_the_other_way, ["cuts-differ"]),
        (_outline_line_lifted, ["not-planar"]),
        (_hole_of_no_radius, ["malformed"]),
    ],
    ids=["duplicate-cut", "lwpolyline", "unknown-layer", "extrusion", "z", "radius-zero"],
)
def test_a_dxf_whose_cut_entities_the_coordinates_alone_dont_show_is_refused(
    flat, change: Callable[[Any], None], expected: list[str]
) -> None:
    """A duplicated hole vanishes in a union of the line work, a polyline or a layer the readback didn't sample
    would go unseen, and a circle's centre is in its object coordinates: flipping its extrusion moves the hole to
    x = -20 without changing the centre's numbers."""
    assert codes(flat, change) == expected


def test_a_narrow_outline_shrunk_within_the_point_tolerance_is_refused_by_its_area(strip) -> None:
    pattern, _ = strip
    assert (round(pattern.size[1], 6), round(pattern.area, 4)) == (2.0, 84.5239)
    squeeze = (2.0 - 0.0008) / 2.0

    def shrink(doc: Any) -> None:
        for entity in on_layer(doc, "OUTER"):
            entity.transform(
                Matrix44.translate(0.0, -1.0, 0.0)
                @ Matrix44.scale(1.0, squeeze, 1.0)
                @ Matrix44.translate(0.0, 1.0, 0.0)
            )

    assert codes(strip, shrink) == ["area-differs"]


PLATE_HOLE = ((5.0, 5.0), 2.0)


def _plate(folder: Any, hole: tuple[Any, ...]) -> tuple[Any, str]:
    """A flat 10 mm square whose lower edge is two lines, from x = 0 to 6 and from 6 to 10, with a hole of the
    ``hole`` segments, and the DXF flatmat draws of it."""
    corners = [(0.0, 0.0), (6.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    outer = Loop2D(tuple(Line(a, b) for a, b in zip(corners, [*corners[1:], corners[0]], strict=True)))
    area = 100.0 - math.pi * PLATE_HOLE[1] ** 2
    pattern = FlatPattern(outer, (Loop2D(hole),), (), (), 1.0, "K=0.44", area)
    return pattern, rendered_dxf(pattern, str(folder)).decode()


@pytest.fixture(scope="module")
def square(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, str]:
    """The square with a round hole: a pattern edge made of two lines along one line."""
    return _plate(tmp_path_factory.mktemp("square"), (Arc(*PLATE_HOLE, 0.0, 2 * math.pi),))


@pytest.fixture(scope="module")
def plate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Any, str]:
    """The square with a hole of two half circles: two curves along one circle."""
    centre, radius = PLATE_HOLE
    return _plate(
        tmp_path_factory.mktemp("plate"),
        (Arc(centre, radius, 0.0, math.pi), Arc(centre, radius, math.pi, 2 * math.pi)),
    )


def _lower_edge_drawn_twice_over_4_to_6(doc: Any) -> None:
    second = next(each for each in on_layer(doc, "OUTER") if each.dxf.start.isclose((6.0, 0.0, 0.0)))
    second.dxf.start = (4.0, 0.0, 0.0)


def test_a_lower_edge_drawn_from_0_to_6_and_4_to_10_is_refused_though_its_count_union_and_area_agree(
    square,
) -> None:
    """The pattern's edge runs from 0 to 6 and from 6 to 10; lines from 0 to 6 and from 4 to 10 have its count, its
    union and its area, and a cutter would cut 4 to 6 twice."""
    pattern, text = square
    assert [(e.dxftype(), e.dxf.start.x) for e in on_layer(read(io.StringIO(text)), "OUTER")][:2] == [
        ("LINE", 0.0),
        ("LINE", 6.0),
    ]
    assert read_back(text, pattern) == []
    assert read_back(changed(text, _lower_edge_drawn_twice_over_4_to_6), pattern) == [
        {
            "code": "cut-overlap",
            "message": "two curves on the OUTER layer run along each other for 2.0000 mm, which would be cut twice",
        }
    ]


def test_a_hole_of_two_half_circles_closes_where_their_sampled_ends_are_an_ulp_apart(plate) -> None:
    """The lower half's end at 360 degrees is sampled at y = 4.999999999999999, its neighbour's start at y = 5."""
    pattern, text = plate
    assert sorted(e.dxf.start_angle for e in on_layer(read(io.StringIO(text)), "INNER")) == [0.0, 180.0]
    assert read_back(text, pattern) == []


def _upper_half_run_on_to_200_degrees(doc: Any) -> None:
    upper = next(each for each in on_layer(doc, "INNER") if each.dxf.start_angle == 0.0)
    upper.dxf.end_angle = 200.0


def _lower_half_mirrored_onto_itself(doc: Any) -> None:
    """The same half circle, drawn with its extrusion pointing down: it runs the other way in its own coordinates."""
    lower = next(each for each in on_layer(doc, "INNER") if each.dxf.start_angle == 180.0)
    x = PLATE_HOLE[0][0]
    lower.transform(
        Matrix44.translate(-x, 0.0, 0.0) @ Matrix44.scale(-1.0, 1.0, 1.0) @ Matrix44.translate(x, 0.0, 0.0)
    )
    assert lower.dxf.extrusion.isclose((0.0, 0.0, -1.0))


def _both(doc: Any) -> None:
    _upper_half_run_on_to_200_degrees(doc)
    _lower_half_mirrored_onto_itself(doc)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_upper_half_run_on_to_200_degrees, ["cut-overlap", "cuts-differ"]),
        (_lower_half_mirrored_onto_itself, []),
        (_both, ["cut-overlap", "cuts-differ"]),
    ],
    ids=["arcs-0-200-and-180-360", "arc-extruded-down", "arc-extruded-down-overlapped"],
)
def test_an_arc_run_on_past_its_neighbours_start_is_refused_and_one_extruded_down_is_placed_where_it_runs(
    plate, change: Callable[[Any], None], expected: list[str]
) -> None:
    """An arc from 0 to 200 degrees beside one from 180 to 360 cuts 180 to 200 twice. A half circle drawn with its
    extrusion down covers the same half as before, so it overlaps nothing until its neighbour runs on."""
    assert codes(plate, change) == expected


class _Reported:
    """A flat pattern whose reported size differs from its geometry by ``dx`` in x."""

    def __init__(self, pattern: Any, dx: float) -> None:
        self._pattern = pattern
        self.size = (pattern.size[0] + dx, pattern.size[1])

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pattern, name)


@pytest.mark.parametrize(("dx", "expected"), [(0.002, ["size-differs"]), (0.0009, [])])
def test_a_flat_size_the_dxfs_outline_doesnt_measure_is_refused(flat, dx: float, expected: list[str]) -> None:
    pattern, text = flat
    assert sorted({p["code"] for p in read_back(text, _Reported(pattern, dx))}) == expected


@pytest.mark.parametrize(("bound", "value"), [("MAX_ENTITIES", 5), ("MAX_POINTS", 100)])
def test_a_dxf_over_the_entity_or_point_budget_is_one_problem(
    flat, monkeypatch: pytest.MonkeyPatch, bound: str, value: int
) -> None:
    pattern, text = flat
    monkeypatch.setattr(readback, bound, value)
    assert [p["code"] for p in read_back(text, pattern)] == ["too-complex"]


def test_a_dxf_whose_outline_was_scaled_by_1_001_is_refused(flat) -> None:
    def scale_outline(doc: Any) -> None:
        for entity in on_layer(doc, "OUTER"):
            entity.transform(Matrix44.scale(1.001, 1.001, 1.0))

    assert codes(flat, scale_outline) == ["outline-differs"]


def test_a_mirrored_flat_is_refused(flat) -> None:
    width = flat[0].size[0]

    def mirror(doc: Any) -> None:
        for entity in doc.modelspace():
            entity.transform(Matrix44.scale(-1.0, 1.0, 1.0) @ Matrix44.translate(width, 0.0, 0.0))

    assert {"bend-line-missing", "cuts-differ"} <= set(codes(flat, mirror))


@pytest.mark.parametrize(("moved", "agrees"), [(0.1, False), (0.001, False), (0.0002, True)])
def test_a_hole_moved_more_than_the_tolerance_is_refused_and_one_moved_less_is_not(
    flat, moved: float, agrees: bool
) -> None:
    def move_hole(doc: Any) -> None:
        for entity in on_layer(doc, "INNER"):
            entity.transform(Matrix44.translate(moved, 0.0, 0.0))

    assert codes(flat, move_hole) == ([] if agrees else ["cuts-differ"])


def test_two_bend_lines_swapped_between_the_up_and_down_layers_are_refused(flat) -> None:
    def swap_layers(doc: Any) -> None:
        up, down = on_layer(doc, "BEND_UP")[0], on_layer(doc, "BEND_DOWN")[0]
        up.dxf.layer, down.dxf.layer = "BEND_DOWN", "BEND_UP"

    assert codes(flat, swap_layers) == ["bend-line-extra", "bend-line-missing"]


def test_two_bend_labels_swapped_are_refused(flat) -> None:
    def swap_labels(doc: Any) -> None:
        first, second = on_layer(doc, "TEXT")[:2]
        first.dxf.text, second.dxf.text = second.dxf.text, first.dxf.text

    pattern, text = flat
    problems = read_back(changed(text, swap_labels), pattern)
    assert [(p["code"], p["message"].split(" at ")[0]) for p in problems] == [
        ("bend-label-missing", "bend 1 has no label '+90 R2'"),
        ("bend-label-missing", "bend 2 has no label '-90 R2'"),
    ]


def test_text_ezdxf_cannot_read_is_one_problem_not_an_agreement(flat) -> None:
    [problem] = read_back("this is not a DXF", flat[0])
    assert problem["code"] == "unreadable"


def test_a_readback_that_disagrees_makes_the_call_a_fail_even_when_flatmat_was_clean() -> None:
    output = {
        "warnings": [],
        "readback": {"agrees": False, "problems": [{"code": "units", "message": "units differ"}] * 2},
    }
    assert coverage_of(output).model_dump(mode="json", exclude_none=True) == {
        "status": "fail",
        "reason": "the DXF's readback disagrees with the flat pattern: units differ (and 1 more)",
    }
