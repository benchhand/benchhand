# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Axis datums and circular runout frames in a part sheet's annotation model, kernel-free (M6.4b, bead
bhn-bn3w.9.12). The features are ``turned-spindle``'s two bores, as ``resolve`` finds them on SPN-0001's STEP
(``tests/kernel/test_drawing_turned.py`` draws that sheet), and a plane for the refusals."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_kernel.drawing.annotations import Datum, annotations_from_record
from benchhand_kernel.drawing.findings import DrawingRefused
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature

SMALL = AxisFeature(
    "small_bore", (-9.539, 0.0, 0.0), (1.0, 0.0, 0.0), 3.0, ((-9.539, 0.0, 0.0), (30.0, 0.0, 0.0)), faces=(3,)
)
LARGE = AxisFeature(
    "large_bore", (32.0, 0.0, 0.0), (1.0, 0.0, 0.0), 5.0, ((32.0, 0.0, 0.0), (68.66, 0.0, 0.0)), faces=(5,)
)
AGAIN = AxisFeature(
    "small_bore_again",
    (-9.539, 0.0, 0.0),
    (1.0, 0.0, 0.0),
    3.0,
    ((-9.539, 0.0, 0.0), (30.0, 0.0, 0.0)),
    faces=(3,),
)
"""The small bore's one STEP face again, under a second id with another witness."""
UNKNOWN = AxisFeature(
    "unknown_bore", (32.0, 0.0, 0.0), (1.0, 0.0, 0.0), 5.0, ((32.0, 0.0, 0.0), (68.66, 0.0, 0.0))
)
END = PlaneFeature("end_face", (1.0, 0.0, 0.0), (70.0, 0.0, 0.0), (), (70.0, 0.0, 0.0))
FEATURES: dict[str, Feature] = {f.id: f for f in (SMALL, LARGE, AGAIN, UNKNOWN, END)}
TABLE: dict[str, Any] = {
    "type": "detail",
    "datum_features": {"A": {"feature": "small_bore", "role": "axis"}},
    "dimensions": [
        {"id": "small_bore_diameter", "operation": "diameter", "features": ["small_bore"]},
        {"id": "large_bore_diameter", "operation": "diameter", "features": ["large_bore"]},
    ],
    "geometric_tolerances": [
        {
            "id": "large_bore_runout",
            "characteristic": "circular_runout",
            "features": ["large_bore"],
            "zone_mm": 0.05,
            "datum_frame": ["A"],
        }
    ],
}


def _model(table: dict[str, Any]) -> Any:
    return annotations_from_record(ProjectPartDrawing.model_validate(table), FEATURES)


def _refused(table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as raised:
        _model(table)
    return [(f.code, f.message) for f in raised.value.findings]


def _with(**changes: Any) -> dict[str, Any]:
    return {**TABLE, **changes}


def _runout(**changes: Any) -> dict[str, Any]:
    return _with(geometric_tolerances=[{**TABLE["geometric_tolerances"][0], **changes}])


def test_an_axis_datum_on_a_bore_and_a_runout_frame_that_refers_to_it() -> None:
    model = _model(TABLE)
    assert model.datums == (Datum("A", "small_bore", "axis"),)
    assert [(f.characteristic, f.feature, f.zone, f.datums) for f in model.frames] == [
        ("circular_runout", "large_bore", "0.05", ("A",))
    ]


def test_a_datum_of_the_axis_kind_on_a_plane_is_refused_before_layout() -> None:
    table = _with(datum_features={"A": {"feature": "end_face", "role": "axis"}})
    assert _refused(table) == [
        ("drawing.unsupported", "datum A: role axis: end_face is a plane, not an axis feature")
    ]


def test_a_datum_of_the_plane_kind_on_a_bore_is_refused_before_layout() -> None:
    table = _with(datum_features={"A": {"feature": "small_bore", "role": "plane"}}, geometric_tolerances=None)
    table = {k: v for k, v in table.items() if v is not None}
    assert _refused(table) == [
        ("drawing.unsupported", "datum A: role plane: small_bore is an axis, not a plane feature")
    ]


def test_an_axis_datum_with_no_diameter_of_its_feature_is_unsupported() -> None:
    """The datum isn't drawn, so neither is the frame that refers to it: each is named (bhn-hdcaj.36 batch C)."""
    table = _with(dimensions=[TABLE["dimensions"][1]])
    assert _refused(table) == [
        (
            "drawing.unsupported",
            "datum A: role axis: small_bore has no diameter for its indicator to stand on",
        ),
        ("drawing.unsupported", "tolerance large_bore_runout: datum A isn't drawn, so neither is its frame"),
    ]


def test_a_runout_frame_with_a_cylindrical_zone_breaks_iso_1101() -> None:
    assert _refused(_runout(diameter_zone=True)) == [
        (
            "drawing.tolerance_invalid",
            "tolerance large_bore_runout: circular_runout has a zone between two circles, not a cylindrical one",
        )
    ]


def _two_datums() -> dict[str, Any]:
    table = _runout(datum_frame=["A", "B"])
    table["datum_features"] = {**TABLE["datum_features"], "B": {"feature": "large_bore", "role": "axis"}}
    return table


def _no_datum() -> dict[str, Any]:
    table = _runout()
    del table["geometric_tolerances"][0]["datum_frame"]
    return table


def _plane_datum() -> dict[str, Any]:
    table = _runout(datum_frame=["B"])
    table["datum_features"] = {**TABLE["datum_features"], "B": {"feature": "end_face", "role": "plane"}}
    return table


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            _runout(features=["small_bore"]),
            "tolerance large_bore_runout: small_bore is a face of the part's STEP that datum A's small_bore is too, "
            "so the runout would control its own datum",
        ),
        (
            _runout(features=["small_bore_again"]),
            "tolerance large_bore_runout: small_bore_again is a face of the part's STEP that datum A's small_bore is "
            "too, so the runout would control its own datum",
        ),
        (
            _runout(features=["unknown_bore"]),
            "tolerance large_bore_runout: unknown_bore or datum A's small_bore names no known face of the part's STEP",
        ),
        (
            _two_datums(),
            "tolerance large_bore_runout: circular_runout is drawn about one datum axis, and its frame names 2",
        ),
        (
            _no_datum(),
            "tolerance large_bore_runout: circular_runout is drawn about one datum axis, and its frame names 0",
        ),
        (
            _plane_datum(),
            "tolerance large_bore_runout: circular_runout is measured about a datum axis, and datum B is no axis datum",
        ),
    ],
    ids=[
        "own-datum",
        "own-datum-face-under-another-id",
        "unknown-faces",
        "two-datums",
        "no-datum",
        "plane-datum",
    ],
)
def test_a_runout_frame_the_sheet_cant_prove_is_unsupported(table: dict[str, Any], expected: str) -> None:
    """PR #1497 review r1: one proven datum axis, and a controlled surface that shares no STEP face with it, whatever
    ids name the two."""
    assert _refused(table) == [("drawing.unsupported", expected)]


# Batch C (bhn-hdcaj.36): a perpendicularity of an axis to one datum plane and a coaxiality to one datum axis, each on
# an axis with a cylindrical zone, as the lamp's seat and insert hole have them.

OFFSET = AxisFeature(
    "offset_bore", (32.0, 0.5, 0.0), (1.0, 0.0, 0.0), 5.0, ((32.0, 0.5, 0.0), (68.66, 0.5, 0.0)), faces=(7,)
)
"""A bore parallel to the small bore, half a millimetre off its line."""
TILTED = AxisFeature(
    "tilted_bore",
    (32.0, 0.0, 0.0),
    (1.0, 1e-4, 0.0),
    5.0,
    ((32.0, 0.0, 0.0), (68.66, 0.0037, 0.0)),
    faces=(8,),
)
"""A bore from the small bore's line that turns off it, by 1e-4 rad."""
SIDE = PlaneFeature("side_face", (0.0, 1.0, 0.0), (0.0, 8.0, 0.0), (), (30.0, 8.0, 0.0), faces=(9,))
ORIENTED: dict[str, Feature] = FEATURES | {f.id: f for f in (OFFSET, TILTED, SIDE)}
FRAMES: dict[str, Any] = {
    "type": "detail",
    "datum_features": {
        "A": {"feature": "end_face", "role": "plane"},
        "B": {"feature": "small_bore", "role": "axis"},
        "S": {"feature": "side_face", "role": "plane"},
    },
    "dimensions": [
        {"id": f"{name}_diameter", "operation": "diameter", "features": [name]}
        for name in ("small_bore", "large_bore", "offset_bore", "tilted_bore")
    ],
    "geometric_tolerances": [
        {
            "id": "small_bore_perpendicularity",
            "characteristic": "perpendicularity",
            "features": ["small_bore"],
            "zone_mm": 0.2,
            "diameter_zone": True,
            "datum_frame": ["A"],
        },
        {
            "id": "large_bore_coaxiality",
            "characteristic": "coaxiality",
            "features": ["large_bore"],
            "zone_mm": 0.2,
            "diameter_zone": True,
            "datum_frame": ["B"],
        },
    ],
}


def _frames(table: dict[str, Any]) -> Any:
    return annotations_from_record(ProjectPartDrawing.model_validate(table), ORIENTED)


def _frames_refused(table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as raised:
        _frames(table)
    return [(f.code, f.message) for f in raised.value.findings]


def _one(index: int, **changes: Any) -> dict[str, Any]:
    tolerance = {**FRAMES["geometric_tolerances"][index], **changes}
    return {**FRAMES, "geometric_tolerances": [{k: v for k, v in tolerance.items() if v is not None}]}


def test_a_perpendicularity_to_a_datum_plane_and_a_coaxiality_to_a_datum_axis_are_drawn() -> None:
    model = _frames(FRAMES)
    assert [(f.characteristic, f.feature, f.zone, f.datums) for f in model.frames] == [
        ("perpendicularity", "small_bore", "\u23000.2", ("A",)),
        ("coaxiality", "large_bore", "\u23000.2", ("B",)),
    ]


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            _one(0, datum_frame=["B"]),
            (
                "drawing.unsupported",
                "tolerance small_bore_perpendicularity: perpendicularity is drawn to a datum plane, and datum B is no "
                "plane datum",
            ),
        ),
        (
            _one(0, datum_frame=["A", "S"]),
            (
                "drawing.unsupported",
                "tolerance small_bore_perpendicularity: perpendicularity is drawn to one datum plane, and its frame "
                "names 2",
            ),
        ),
        (
            _one(0, diameter_zone=None),
            (
                "drawing.unsupported",
                "tolerance small_bore_perpendicularity: the sheet draws a perpendicularity frame on an axis with a "
                "cylindrical zone only",
            ),
        ),
        (
            _one(0, features=["side_face"], diameter_zone=None),
            (
                "drawing.unsupported",
                "tolerance small_bore_perpendicularity: the sheet draws a perpendicularity frame on an axis with a "
                "cylindrical zone only",
            ),
        ),
        (
            _one(0, datum_frame=["S"]),
            (
                "drawing.tolerance_invalid",
                "tolerance small_bore_perpendicularity: small_bore's axis isn't square to datum S's plane side_face",
            ),
        ),
        (
            _one(1, datum_frame=["A"]),
            (
                "drawing.unsupported",
                "tolerance large_bore_coaxiality: coaxiality is measured about a datum axis, and datum A is no axis "
                "datum",
            ),
        ),
        (
            _one(1, diameter_zone=None),
            (
                "drawing.tolerance_invalid",
                "tolerance large_bore_coaxiality: coaxiality has a cylindrical zone, so its zone needs the diameter "
                "sign",
            ),
        ),
        (
            _one(1, features=["end_face"]),
            (
                "drawing.tolerance_invalid",
                "tolerance large_bore_coaxiality: coaxiality controls an axis, and end_face is a plane",
            ),
        ),
        (
            _one(1, features=["offset_bore"]),
            (
                "drawing.tolerance_invalid",
                "tolerance large_bore_coaxiality: offset_bore's axis isn't datum B's axis line, small_bore's",
            ),
        ),
        (
            _one(1, features=["tilted_bore"]),
            (
                "drawing.tolerance_invalid",
                "tolerance large_bore_coaxiality: tilted_bore's axis isn't datum B's axis line, small_bore's",
            ),
        ),
        (
            _one(1, features=["small_bore_again"]),
            (
                "drawing.unsupported",
                "tolerance large_bore_coaxiality: small_bore_again is a face of the part's STEP that datum B's "
                "small_bore is too, so the coaxiality would control its own datum",
            ),
        ),
    ],
    ids=[
        "perpendicularity-to-an-axis-datum",
        "perpendicularity-to-two-datums",
        "perpendicularity-zone-of-two-planes",
        "perpendicularity-of-a-plane",
        "perpendicularity-of-an-axis-not-square",
        "coaxiality-to-a-plane-datum",
        "coaxiality-with-no-diameter-sign",
        "coaxiality-of-a-plane",
        "coaxiality-of-a-parallel-offset-bore",
        "coaxiality-of-a-bore-turned-off-the-line",
        "coaxiality-on-its-datums-own-face",
    ],
)
def test_a_perpendicularity_or_coaxiality_frame_the_sheet_cant_draw_is_refused_before_layout(
    table: dict[str, Any], expected: tuple[str, str]
) -> None:
    """ISO 1101: each frame names one datum of its role, controls an axis within a cylindrical zone, and sits at its
    theoretically exact geometry from that datum: square to the plane, or on the datum's axis line."""
    assert _frames_refused(table) == [expected]


def test_a_coaxiality_a_few_microns_off_its_datum_axis_at_a_metre_is_refused() -> None:
    """The controlled axis is parallel to the datum axis and 2**-17 mm (about 7.6e-6 mm, above ``AXIS_MM``) off it,
    a metre or two along. Subtracting the squared projection from the squared offset rounds that to nought there; the
    cross product with the unit datum direction doesn't."""
    off = 2**-17
    datum = AxisFeature(
        "small_bore", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 3.0, ((0.0, 0.0, 0.0), (30.0, 0.0, 0.0)), faces=(3,)
    )
    far = AxisFeature(
        "far_bore",
        (1024.0, off, 0.0),
        (1.0, 0.0, 0.0),
        5.0,
        ((1024.0, off, 0.0), (2048.0, off, 0.0)),
        faces=(10,),
    )
    table = _one(1, features=["far_bore"])
    table["dimensions"] = [
        *table["dimensions"],
        {"id": "far_bore_diameter", "operation": "diameter", "features": ["far_bore"]},
    ]
    with pytest.raises(DrawingRefused) as raised:
        annotations_from_record(
            ProjectPartDrawing.model_validate(table), ORIENTED | {datum.id: datum, far.id: far}
        )
    assert [(f.code, f.message) for f in raised.value.findings] == [
        (
            "drawing.tolerance_invalid",
            "tolerance large_bore_coaxiality: far_bore's axis isn't datum B's axis line, small_bore's",
        )
    ]


def test_a_coaxiality_to_an_axis_datum_the_sheet_cant_draw_is_named_beside_it() -> None:
    """The datum's feature has no diameter, so its indicator has nothing to stand on: the datum and the frame that
    refers to it are each named, and the frame that doesn't refer to it isn't."""
    table = {**FRAMES, "dimensions": FRAMES["dimensions"][1:]}
    assert _frames_refused(table) == [
        (
            "drawing.unsupported",
            "datum B: role axis: small_bore has no diameter for its indicator to stand on",
        ),
        (
            "drawing.unsupported",
            "tolerance large_bore_coaxiality: datum B isn't drawn, so neither is its frame",
        ),
    ]
