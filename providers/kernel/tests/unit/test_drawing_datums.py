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
    table = _with(dimensions=[TABLE["dimensions"][1]])
    assert _refused(table) == [
        (
            "drawing.unsupported",
            "datum A: role axis: small_bore has no diameter for its indicator to stand on",
        )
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
