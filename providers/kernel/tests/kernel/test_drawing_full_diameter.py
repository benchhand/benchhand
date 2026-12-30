# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A length on a full-diameter basis (bead bhn-hdcaj.36, batch D2, the lead's ruling D10): a ``length`` of one bore
with ``basis = "full_diameter"`` is the axial interval over which its wall keeps its full diameter, from the first
complete circumference past one end to the last before the other, proven from the wall's trims.

The part is ``test_drawing_linear``'s 40 x 20 x 20 mm block, its bed face datum A, with a ⌀8 cross bore along y at
z 10 and a ⌀6 bore down the z axis from the top face that breaks into it. The cross bore's cylinder trims the ⌀6
bore's lower end from z 12.646 at x = ±3 to z 14 at x = 0, so its wall keeps its full diameter from z 14 to its top
rim at z 20: 6 mm. The section through the ⌀6 bore's axis holds the frame's x axis, so it cuts the wall at x = ±3,
where the wall runs on below z 14 to z 12.646: the lower station lies inside a wall segment, at no corner of it."""

from __future__ import annotations

import copy
import dataclasses
import math
from typing import Any

import pytest
from test_drawing import SUITE

if SUITE != "build123d":
    pytest.skip("the drawing layer is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point  # noqa: E402
from benchhand_kernel.drawing.layout import length_walls  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from test_drawing_frame import D_HEAD, REFERENCE_BLOCKS, _fitted, _painted_values  # noqa: E402
from test_drawing_frame import _shape as _lamp_shape  # noqa: E402
from test_drawing_incline import DEFAULTS, TITLE, _plane_patch  # noqa: E402
from test_drawing_linear import FEATURES, _shifted, _table  # noqa: E402


def _block(side_hole: bool = False, slot: bool = False) -> bd.Shape:
    """The block with its step, the ⌀8 cross bore along y at z 10 and the ⌀6 bore from the top face down into it;
    with ``side_hole``, a ⌀2 hole along x through the ⌀6 bore's +x wall at z 17; with ``slot``, a slot 1 mm wide
    through that wall along the bore's whole length."""
    block = bd.Pos(0, 0, 10) * bd.Box(40, 20, 20) - bd.Pos(15, 0, 17.5) * bd.Box(10, 20, 5)
    block = (
        block
        - bd.Pos(0, 0, 10) * bd.Rot(90, 0, 0) * bd.Cylinder(4, 40)
        - bd.Pos(0, 0, 15) * bd.Cylinder(3, 10)
    )
    if slot:
        return block - bd.Pos(3, 0, 15) * bd.Box(2, 1, 12)
    return block - bd.Pos(3, 0, 17) * bd.Rot(0, 90, 0) * bd.Cylinder(1, 2) if side_hole else block


ENTRY_FEATURES = {
    "bed_face": FEATURES["bed_face"],
    "top_face": FEATURES["top_face"],
    "step_face": FEATURES["step_face"],
    "entry": _plane_patch((-3.0, 0.0, 17.0), (1.0, 0.0, 0.0), "cylinder"),
}
ENTRY_DEPTH = {"id": "entry_depth", "operation": "length", "features": ["entry"], "basis": "full_diameter"}


def _entry_table(dimensions: list[dict[str, Any]]) -> dict[str, Any]:
    """``test_drawing_linear``'s top view and section, through the ⌀6 bore's axis, in a frame on datum A and it."""
    table = _table(dimensions)
    return table | {
        "coordinate_frame": {
            "origin": {"intersection": ["A", "entry"]},
            "z": {"normal_to": "A", "toward": "top_face"},
            "x": {"toward": "step_face"},
        },
        "views": [
            {"id": "top", "kind": "orthographic", "normal_to": "top_face"},
            {"id": "section_a", "kind": "section", "through": ["entry"]},
        ],
    }


def _compose(dimensions: list[dict[str, Any]], side_hole: bool = False, slot: bool = False) -> Sheet:
    asked = Asked(
        ProjectPartDrawing.model_validate(_entry_table(dimensions)),
        ProjectProductDrawing.model_validate(DEFAULTS),
        (),
    )
    return compose(_block(side_hole, slot), ENTRY_FEATURES, asked, TITLE)


def _refusal(
    dimensions: list[dict[str, Any]], side_hole: bool = False, slot: bool = False
) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        _compose(dimensions, side_hole, slot)
    return [(f.code, f.message) for f in refusal.value.findings]


@pytest.fixture(scope="module")
def sheet() -> Sheet:
    return _compose([ENTRY_DEPTH])


def test_a_bore_s_full_diameter_interval_runs_from_the_breakthrough_s_highest_point_to_its_top_rim() -> None:
    """The cross bore's trim reaches z 14 at its highest, and the top rim is at z 20: those are the interval's two
    complete circumferences, read from the trims' exact geometry, so the bore's ends are its stations."""
    resolved = resolve_features(_block(), ENTRY_FEATURES, {"entry"}, {"entry": "entry_depth"})["entry"]
    assert isinstance(resolved, AxisFeature) and resolved.full_diameter
    assert resolved.rims is not None
    assert [r[2] for r in resolved.rims] == pytest.approx([14.0, 20.0], abs=1e-6)
    plain = resolve_features(_block(), ENTRY_FEATURES, {"entry"})["entry"]
    assert isinstance(plain, AxisFeature) and plain.rims is None and not plain.full_diameter


def test_a_length_on_a_full_diameter_basis_is_drawn_in_the_section_from_a_station_inside_the_wall(
    sheet: Sheet,
) -> None:
    """The 6 stands in the section, and the sheet passes every check. The lower extension line leaves the wall at
    z 14, inside the wall's segment from z 12.646, square to the axis."""
    assert checks.check_sheet(sheet) == []
    assert [d.text for d in sheet.model.dimensions] == ["6"]
    assert [d.view for d in sheet.dimensions] == ["section_a"]
    (section,) = sheet.sections
    entry = sheet.features["entry"]
    assert isinstance(entry, AxisFeature)
    found = length_walls(section.view, entry)
    assert found, "a side of the wall holds both stations"
    lows = [section.view.to_sheet((x, 0.0, 14.0)) for x in (-3.0, 3.0)]
    for _, ends, _ in found:
        assert min((end - low).length() for end in ends for low in lows) <= 1e-6


def test_a_length_whose_station_lies_inside_a_wall_segment_needs_the_basis_to_stand_there(
    sheet: Sheet,
) -> None:
    """Without the basis, the same stations inside the wall's segment are no corner of it, so no side holds them:
    a length between square ends needs the wall to end there."""
    (section,) = sheet.sections
    entry = sheet.features["entry"]
    assert isinstance(entry, AxisFeature)
    assert length_walls(section.view, dataclasses.replace(entry, full_diameter=False)) == []


@pytest.mark.parametrize("slide", [0.5, 1e-4])
def test_a_full_diameter_length_whose_extension_lines_slid_inside_the_wall_off_its_stations_is_characteristic_missing(
    sheet: Sheet, slide: float
) -> None:
    """The length's extension lines, dimension line, arrows and value slid along the axis, by 0.5 mm or by 1e-4 mm,
    fifty times the 1e-6 mm x scale the stations hold to: the lower extension line still leaves the wall inside its
    segment, but off the station resolve proved, so the reconciliation refuses it."""
    by = Point(0.0, slide)
    tampered = dataclasses.replace(
        sheet,
        annotations=[_shifted(p, by) if p.owner == "entry_depth" else p for p in sheet.annotations],
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension entry_depth: its painted extension lines don't leave the ends of entry's own wall in a section",
        )
    ]


def test_a_full_diameter_station_moved_off_the_wall_s_line_is_held_by_no_side(sheet: Sheet) -> None:
    """A station 1e-5 mm off the axis is no longer on the wall's line to 1e-6 mm in model space, so no side holds
    it, and a station past the wall's end lies on no segment."""
    (section,) = sheet.sections
    entry = sheet.features["entry"]
    assert isinstance(entry, AxisFeature) and entry.rims is not None
    low, high = entry.rims
    off = dataclasses.replace(entry, point=(1e-5, 0.0, entry.point[2]), rims=((1e-5, 0.0, low[2]), high))
    assert length_walls(section.view, off) == []
    past = dataclasses.replace(entry, rims=(low, (high[0], high[1], high[2] + 0.5)))
    assert length_walls(section.view, past) == []


def test_a_bore_a_side_hole_leaves_two_full_diameter_intervals_in_has_no_such_length() -> None:
    """A ⌀2 hole through the wall at z 17 leaves the wall whole from z 14 to 16 and from 18 to 20: neither is the
    length, so it is ``drawing.unsupported``."""
    assert _refusal([ENTRY_DEPTH], side_hole=True) == [
        (
            "drawing.unsupported",
            "dimension entry_depth: length: basis full_diameter: entry's wall keeps its full diameter over 2 "
            "intervals between its trims, so no one is its length",
        )
    ]


def test_a_length_of_the_bore_without_the_basis_is_unsupported() -> None:
    """Without the record's stated basis, the length runs between square ends, and the breakthrough's end is none:
    the sheet never infers the basis."""
    plain = {key: value for key, value in ENTRY_DEPTH.items() if key != "basis"}
    assert _refusal([plain]) == [
        (
            "drawing.unsupported",
            "dimension entry_depth: length: entry's wall doesn't end in a whole circle square to its axis at each "
            "end, so no one length lies between its ends",
        )
    ]


def test_a_basis_on_anything_but_a_length_of_one_feature_or_beside_a_plain_length_is_unsupported() -> None:
    """A full-diameter basis belongs to a length of one bore or shaft. A feature whose length is also asked between
    its square ends would take its ends from the interval for both, so it is refused too."""
    diameter = {
        "id": "entry_diameter",
        "operation": "diameter",
        "features": ["entry"],
        "basis": "full_diameter",
    }
    plain = {"id": "entry_length", "operation": "length", "features": ["entry"]}
    assert _refusal([diameter]) == [
        (
            "drawing.unsupported",
            "dimension entry_diameter: basis full_diameter: the sheet measures a full-diameter basis on a length of "
            "one bore or shaft only",
        )
    ]
    assert _refusal([copy.deepcopy(ENTRY_DEPTH), plain]) == [
        (
            "drawing.unsupported",
            "dimension entry_depth: basis full_diameter: entry's length is asked between its square ends too, by "
            "entry_length; the sheet measures a feature's lengths on one basis",
        )
    ]


def test_a_bore_a_slot_runs_the_whole_length_of_keeps_its_full_diameter_nowhere() -> None:
    """A slot through the wall from the breakthrough to the top face crosses every station, so no band of the wall
    goes all round: no full-diameter interval exists, and the length is ``drawing.unsupported``."""
    assert _refusal([ENTRY_DEPTH], slot=True) == [
        (
            "drawing.unsupported",
            "dimension entry_depth: length: basis full_diameter: entry's wall keeps its full diameter over no "
            "interval between its trims, so it has no such length",
        )
    ]


TILTED = (0.6000000004, 0.0, (1 - 0.6000000004**2) ** 0.5)
"""A unit axis whose x component rounds, at nine decimals, to 0.6: rounding tilts it by about 5e-10 rad."""


def test_a_full_diameter_interval_of_a_tilted_wide_cylinder_is_read_in_its_own_unrounded_frame() -> None:
    """A cylinder of radius 5000 mm and height 10 mm, square-ended, on the tilted axis. Projected on the rounded axis,
    each 5000 mm rim would span about ±2.5e-6 mm along it and shorten the interval by about 5e-6 mm; read in the
    cylinder's own frame, each station is its rim's centre to 1e-6 mm, with no relative tolerance."""
    axis = bd.Vector(*TILTED)
    across = axis.cross(bd.Vector(0, 1, 0)).normalized()
    shape = bd.Plane(origin=(0, 0, 0), z_dir=axis) * bd.Cylinder(5000, 10)
    features = {"wall": _plane_patch(tuple(across * 5000), tuple(across), "cylinder")}
    resolved = resolve_features(shape, features, {"wall"}, {"wall": "wall_length"})["wall"]
    assert isinstance(resolved, AxisFeature) and resolved.full_diameter and resolved.rims is not None
    for station, centre in zip(resolved.rims, (axis * -5, axis * 5), strict=True):
        assert (bd.Vector(*station) - centre).length <= 1e-6


WINDOW_TOP = 19.9999992
"""The top of a window through the ⌀6 bore's wall, 8e-7 mm below its top rim at z 20: less than ``AXIS_MM``."""


def _windowed() -> bd.Shape:
    """The block with a rectangular window 1 mm wide through the ⌀6 bore's +x wall, from z 18 to ``WINDOW_TOP``."""
    height = WINDOW_TOP - 18
    return _block() - bd.Pos(3, 0, 18 + height / 2) * bd.Box(2, 1, height)


def test_a_second_band_too_short_to_certify_still_makes_the_full_diameter_interval_ambiguous() -> None:
    """The window leaves the wall whole from z 14 to 18 and again from ``WINDOW_TOP`` to the top rim at z 20, a band
    8e-7 mm long. The window doesn't touch the rim: the top face still holds the bore's mouth as one whole circle, and
    the window's roof is a face of its own at ``WINDOW_TOP``. Too short to certify, the second band is still a band, so neither is the
    length, and it is ``drawing.unsupported``."""
    shape = _windowed()
    (top,) = [f for f in shape.faces() if f.geom_type == bd.GeomType.PLANE and abs(f.center().Z - 20) < 1e-9]
    mouths = [e for e in top.edges() if e.geom_type == bd.GeomType.CIRCLE and e.radius == pytest.approx(3)]
    assert len(mouths) == 1 and mouths[0].is_closed
    roof = [
        f for f in shape.faces() if f.geom_type == bd.GeomType.PLANE and abs(f.center().Z - WINDOW_TOP) < 1e-9
    ]
    assert len(roof) == 1 and all(v.Z == pytest.approx(WINDOW_TOP, abs=1e-9) for v in roof[0].vertices())
    asked = Asked(
        ProjectPartDrawing.model_validate(_entry_table([ENTRY_DEPTH])),
        ProjectProductDrawing.model_validate(DEFAULTS),
        (),
    )
    with pytest.raises(DrawingRefused) as refusal:
        compose(shape, ENTRY_FEATURES, asked, TITLE)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "dimension entry_depth: length: basis full_diameter: entry's wall keeps its full diameter over 2 "
            "intervals between its trims, so no one is its length",
        )
    ]


@pytest.fixture(scope="module")
def lamp() -> dict[str, Any]:
    return {"LMP-0004": _lamp_shape("LMP-0004")}


def test_the_cable_entry_s_depth_on_its_full_diameter_basis_is_drawn_between_its_complete_circumferences(
    lamp: dict[str, Any],
) -> None:
    """On LMP-0004's real STEP, with the block's ``basis = "full_diameter"`` (the lead's ruling D10), the depth is the
    interval over which the entry keeps its ⌀7: from its first complete circumference past the mouth, where the
    neck's underside cuts the wall highest, at z 40 - √(8² - 3.5²) ≈ 32.806, to its last before the cable run breaks
    through, at z 37. Both raw stations hold to 1e-6 mm. The section through the cap's axis holds the entry's axis too,
    and the lower station lies inside the wall's segment there. The sheet passes every check."""
    based = next(d for d in REFERENCE_BLOCKS["LMP-0004"]["dimensions"] if d["id"] == "cable_entry_depth")
    assert based["basis"] == "full_diameter"
    sheet = _fitted(lamp, "LMP-0004", D_HEAD | {"dimensions": [*D_HEAD["dimensions"], copy.deepcopy(based)]})
    assert checks.check_sheet(sheet) == []
    entry = sheet.features["cable_entry"]
    assert isinstance(entry, AxisFeature) and entry.rims is not None
    assert sorted(r[2] for r in entry.rims) == pytest.approx(
        [40 - math.sqrt(8**2 - 3.5**2), 37.0], rel=0, abs=1e-6
    )
    painted = f"{math.sqrt(8**2 - 3.5**2) - 3:.3f}"  # 37 - (40 - √(8² - 3.5²)), 4.194
    assert _painted_values(sheet, "cable_entry_depth") == [painted]
    assert {d.id: d.view for d in sheet.dimensions}["cable_entry_depth"] == "section_mid"
