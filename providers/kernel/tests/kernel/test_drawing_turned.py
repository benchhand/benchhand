# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An axis datum on a turned part's sheet (M6.4b, bead bhn-bn3w.9.12).

``turned-spindle`` (``tests/fixtures/turned-spindle``) is a hollow spindle with domed ends: every face of SPN-0001 is
a cylinder, a sphere or a cone, so no plane can be a datum. Its table makes the small bore's axis datum A, with
``role = "axis"``, and holds the large bore to a circular runout of 0.05 about A. The sheet comes through
``draw_sheet`` on the real provider; the reconciliation's negative cases change its painted primitives in process. The
provider takes a few seconds, so these run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from provider_driver import provider
from repo_support import CHECKOUT
from test_drawing import SUITE, Built, draw

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import json  # noqa: E402

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.annotations import Datum  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Segment  # noqa: E402
from benchhand_kernel.drawing.layout import on_own_rim  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive  # noqa: E402
from benchhand_kernel.drawing.resolve import AXIS_MM, axial_extent  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402
from benchhand_kernel.drawing.turning import _datum_message, _off, _own_axis_message, turning_axis  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "turned-spindle"
PN = "SPN-0001"
DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]
PART = tomllib.loads((PROJECT / "parts" / PN / "part.toml").read_text(encoding="utf-8"))
TABLE = PART["drawing"]
TITLE_BLOCK = {
    "title": "Spindle, hollow",
    "material": "EN AW-6082",
    "finish": "As turned",
    "revision": "v0.1.0",
    "date": "2026-12-28",
}


@pytest.fixture(scope="module")
def spn_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    base = tmp_path_factory.mktemp("spindle")
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PROJECT / "parts" / PN / "model.py").read_text(encoding="utf-8")
    with provider(project, scratch) as host:
        request = {**part(project, out, PN, source), "parameters": PART["parameters"]}
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [(PN, "pass")]
    folder = out / "parts" / PN
    return Built(folder / "part.step", folder / "features.json")


@pytest.fixture(scope="module")
def drawn(spn_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(
        tmp_path_factory.mktemp("drawn"), PN, spn_0001, TABLE, defaults=DEFAULTS, title_block=TITLE_BLOCK
    )


@pytest.fixture(scope="module")
def sheet(spn_0001: Built) -> Sheet:
    entry = json.loads(spn_0001.features.read_text(encoding="utf-8"))["parts"][PN]["features"]
    record, defaults = (
        ProjectPartDrawing.model_validate(TABLE),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    title = Title(
        PN, TITLE_BLOCK["title"], TITLE_BLOCK["material"], TITLE_BLOCK["finish"], "v0.1.0", "2026-12-28"
    )
    return compose(bd.import_step(str(spn_0001.step)), entry, Asked(record, defaults), title)


def _items(result: dict[str, Any], owner: str) -> list[dict[str, Any]]:
    return [i for i in result["output"]["values"]["sheet"]["items"] if i["owner"] == owner]


def _texts(result: dict[str, Any], owner: str) -> list[str]:
    return [i["text"] for i in _items(result, owner) if i["kind"] == "text" and i["role"] == "value"]


def test_the_spindle_has_no_planar_face(spn_0001: Built) -> None:
    kinds = {face.geom_type for face in bd.import_step(str(spn_0001.step)).faces()}
    assert kinds == {bd.GeomType.CYLINDER, bd.GeomType.SPHERE, bd.GeomType.CONE}


def test_the_sheet_has_datum_a_on_the_small_bores_axis(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass", drawn["output"]["values"].get("findings")
    values = drawn["output"]["values"]
    assert values["annotations"]["datums"] == [{"label": "A", "feature": "small_bore"}]
    assert _texts(drawn, "datum_A") == ["A"]
    triangle = [i for i in _items(drawn, "datum_A") if i["kind"] == "polygon" and i["role"] == "datum"]
    assert len(triangle) == 1 and triangle[0]["filled"]
    shoulder = [
        i for i in _items(drawn, "small_bore_diameter") if i["kind"] == "line" and i["role"] == "leader"
    ]
    base = triangle[0]["points"][:2]
    assert any(
        abs(s["a"][1] - s["b"][1]) < 1e-9
        and all(abs(p[1] - s["a"][1]) < 1e-9 for p in base)
        and all(min(s["a"][0], s["b"][0]) <= p[0] <= max(s["a"][0], s["b"][0]) for p in base)
        and triangle[0]["points"][2][1] > s["a"][1]
        for s in shoulder
    ), "the triangle's base stands on the small bore's diameter shoulder, its apex below"
    assert _texts(drawn, "small_bore_diameter") == ["\u23006"]


def test_a_runout_frame_refers_to_datum_a(drawn: dict[str, Any]) -> None:
    frames = drawn["output"]["values"]["annotations"]["frames"]
    assert frames == [
        {
            "id": "large_bore_runout",
            "characteristic": "circular_runout",
            "feature": "large_bore",
            "zone_mm": 0.05,
            "zone": "0.05",
            "datums": ["A"],
        }
    ]
    assert sorted(_texts(drawn, "large_bore_runout")) == ["0.05", "A"]
    assert _texts(drawn, "large_bore_diameter") == ["\u230010"]


def test_the_adr_0029_checks_pass_on_the_painted_list(sheet: Sheet) -> None:
    assert checks.check_sheet(sheet) == []


def test_a_datum_triangle_off_the_diameters_shoulder_is_characteristic_missing(sheet: Sheet) -> None:
    moved = [
        dataclasses.replace(p, points=tuple(dataclasses.replace(q, y=q.y + 1.0) for q in p.points))
        if isinstance(p, Polygon) and p.owner == "datum_A" and p.role == "datum"
        else p
        for p in sheet.annotations
    ]
    assert [(f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=moved))] == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on small_bore")
    ]


def test_the_runout_symbol_left_out_is_characteristic_missing(sheet: Sheet) -> None:
    kept = [p for p in sheet.annotations if not (p.owner == "large_bore_runout" and p.role == "symbol")]
    assert [(f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=kept))] == [
        (
            "drawing.characteristic_missing",
            "tolerance large_bore_runout: its frame doesn't paint the circular_runout symbol",
        )
    ]


def test_a_spindle_sheet_is_byte_identical_across_two_runs(
    spn_0001: Built, drawn: dict[str, Any], tmp_path: Path
) -> None:
    again = draw(tmp_path, PN, spn_0001, TABLE, defaults=DEFAULTS, title_block=TITLE_BLOCK)
    assert [drawn["coverage"]["status"], again["coverage"]["status"]] == ["pass", "pass"]
    assert json.dumps(again["output"], sort_keys=True) == json.dumps(drawn["output"], sort_keys=True)


# PR #1497 review r1: what datum A and the runout frame must prove before layout, on variants of SPN-0001's STEP made
# in process. Each variant's sheet is composed with ``_layout`` replaced, so a table that passes every proof stops
# there (``_Reached``) and one that doesn't is refused before any annotation is placed.


class _Reached(Exception):
    """The composition reached the layout: every proof before it passed."""


def _stop_at_layout(*_: Any) -> Any:
    raise _Reached


def _entry(
    spn_0001: Built, **extra: tuple[tuple[float, float, float], tuple[float, float, float]]
) -> dict[str, Any]:
    """SPN-0001's features.json entry, with each of ``extra`` a bore of its own by one witness point and normal."""
    entry = json.loads(spn_0001.features.read_text(encoding="utf-8"))["parts"][PN]["features"]
    for name, (point, normal) in extra.items():
        patch = {
            **entry["small_bore"]["locator"]["patches"][0],
            "point_mm": list(point),
            "normal": list(normal),
        }
        entry[name] = {
            **entry["small_bore"],
            "locator": {**entry["small_bore"]["locator"], "patches": [patch]},
        }
    return entry


def _composed(
    shape: bd.Shape, entry: dict[str, Any], table: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> list:
    """The findings that refuse the sheet before layout; ``_Reached`` when every proof passes."""
    monkeypatch.setattr("benchhand_kernel.drawing.compose._layout", _stop_at_layout)
    record, defaults = (
        ProjectPartDrawing.model_validate(table),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    title = Title(PN, "Spindle", "EN AW-6082", "As turned", "v0.1.0", "2026-12-28")
    with pytest.raises(DrawingRefused) as raised:
        compose(shape, entry, Asked(record, defaults), title)
    return [(f.code, f.message) for f in raised.value.findings]


def _spindle(spn_0001: Built) -> bd.Shape:
    return bd.import_step(str(spn_0001.step))


def test_datum_a_on_half_a_spindle_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut lengthwise through its axis, the spindle keeps the half that holds both witnesses: each bore is half a
    cylinder, which a radius may measure but which holds no datum axis. The uncut spindle is the control."""
    whole, entry = _spindle(spn_0001), _entry(spn_0001)
    with pytest.raises(_Reached):
        _composed(whole, entry, TABLE, monkeypatch)
    half = whole.cut(bd.Box(200, 40, 20).moved(bd.Location((30, 0, -10))))
    assert len(half.solids()) == 1 and half.is_valid
    assert _composed(half, entry, TABLE, monkeypatch) == [
        (
            "drawing.unsupported",
            "datum A: role axis: small_bore isn't the whole wall of a bore or shaft by its face trims, so it holds no "
            "axis",
        ),
        ("drawing.unsupported", "tolerance large_bore_runout: datum A isn't drawn, so neither is its frame"),
    ]


OFFSET_BORE = ((15.0, 7.5, 1.0), (0.0, 0.0, -1.0))
"""A witness on the top of a bore of radius 1 parallel to the spindle's axis, 7.5 mm off it."""


def _faced_with_offset_bore(spn_0001: Built) -> tuple[bd.Shape, bd.Shape]:
    """The spindle faced square at x = 0 and x = 60, so a bore through it ends on planes, and that with a through
    bore of radius 1 parallel to its axis and 7.5 mm off it."""
    ends = [bd.Box(20, 40, 40).moved(bd.Location((x, 0, 0))) for x in (-10.0, 70.0)]
    faced = _spindle(spn_0001).cut(*ends)
    bore = bd.Solid.make_cylinder(1.0, 80.0, bd.Plane((-10.0, 7.5, 0.0), z_dir=(1.0, 0.0, 0.0)))
    return faced, faced.cut(bore)


def _on_offset_bore(**changes: Any) -> dict[str, Any]:
    """The table with datum A on the offset bore, sized, and the view still along the small bore's axis."""
    table = {
        **TABLE,
        "views": [{**TABLE["views"][0], "along_axis": "small_bore"}],
        "dimensions": [
            *TABLE["dimensions"],
            {"id": "offset_bore_diameter", "operation": "diameter", "features": ["offset_bore"]},
        ],
        "datum_features": {"A": {"feature": "offset_bore", "role": "axis"}},
    }
    return {**table, **changes}


def test_datum_a_on_a_parallel_offset_bore_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The offset bore is a whole bore, but the table's runout frame cites A, and a runout needs the part's turning
    axis, which the offset bore leaves the part without; nothing the view names can make one. The faced spindle
    without it, its datum A on the small bore, is the control."""
    faced, offset = _faced_with_offset_bore(spn_0001)
    entry = _entry(spn_0001, offset_bore=OFFSET_BORE)
    with pytest.raises(_Reached):
        _composed(faced, _entry(spn_0001), TABLE, monkeypatch)
    [(code, message), frame] = _composed(offset, entry, _on_offset_bore(), monkeypatch)
    assert frame == (
        "drawing.unsupported",
        "tolerance large_bore_runout: datum A isn't drawn, so neither is its frame",
    )
    assert code == "drawing.unsupported"
    assert message.startswith(
        "datum A: role axis: offset_bore: the part has no proven turning axis to match its axis against: "
    ), message
    assert message.endswith("faces are not of revolution about the axis of its first face of revolution"), (
        message
    )


def test_datum_a_on_a_parallel_offset_bore_that_no_runout_cites_reaches_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the runout frame, the offset bore's own whole wall proves its axis, though the part turns about no
    line (bead bhn-hdcaj.36, batch B2). The frame above, which cites A, still needs the part's turning axis."""
    _, offset = _faced_with_offset_bore(spn_0001)
    entry = _entry(spn_0001, offset_bore=OFFSET_BORE)
    with pytest.raises(_Reached):
        table = {k: v for k, v in _on_offset_bore().items() if k != "geometric_tolerances"}
        _composed(offset, entry, table, monkeypatch)


def _cross_holed(spn_0001: Built) -> bd.Shape:
    """The spindle with a ⌀2 cross hole along z at x = 10, through both sides of the small bore's wall: the bore's
    face keeps its whole circles at both ends, round two windows, and the hole leaves the part no turning axis."""
    return _spindle(spn_0001).cut(bd.Solid.make_cylinder(1.0, 40.0, bd.Plane((10.0, 0.0, -20.0))))


NO_RUNOUT = {k: v for k, v in TABLE.items() if k != "geometric_tolerances"}
"""The spindle's table without its runout frame, which needs the part's turning axis."""


@pytest.fixture(scope="module")
def cross_holed(spn_0001: Built) -> Sheet:
    entry = json.loads(spn_0001.features.read_text(encoding="utf-8"))["parts"][PN]["features"]
    record, defaults = (
        ProjectPartDrawing.model_validate(NO_RUNOUT),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    title = Title(PN, "Spindle", "EN AW-6082", "As turned", "v0.1.0", "2026-12-28")
    return compose(_cross_holed(spn_0001), entry, Asked(record, defaults), title)


def test_datum_a_on_a_cross_holed_small_bore_stands_on_its_diameter(cross_holed: Sheet) -> None:
    """The cross hole interrupts the small bore's wall, so it is no whole bore, but its one face goes once round its
    axis at each end and turns about that line, so the line is datum A (lead's D13, batch B3). Its indicator hangs
    from the bore's diameter, and the sheet passes every check. Without the indicator it fails them."""
    assert checks.check_sheet(cross_holed) == []
    assert [(d.label, d.feature, d.role) for d in cross_holed.model.datums] == [("A", "small_bore", "axis")]
    kept = [p for p in cross_holed.annotations if p.owner != "datum_A"]
    assert [
        (f.code, f.message) for f in checks.reconcile(dataclasses.replace(cross_holed, annotations=kept))
    ] == [("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on small_bore")]


def test_a_runout_about_a_cross_holed_small_bore_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The table's runout frame cites A, and a runout still needs a whole datum feature on the part's turning axis,
    which the cross hole leaves the part without."""
    shape = _cross_holed(spn_0001)
    assert len(shape.solids()) == 1 and shape.is_valid
    assert _composed(shape, _entry(spn_0001), TABLE, monkeypatch) == [
        (
            "drawing.unsupported",
            "datum A: role axis: small_bore isn't the whole wall of a bore or shaft by its face trims, so it holds no "
            "axis",
        ),
        ("drawing.unsupported", "tolerance large_bore_runout: datum A isn't drawn, so neither is its frame"),
    ]


def test_datum_a_on_a_small_bore_a_slot_runs_the_length_of_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slot 1 mm wide along the bottom of the small bore, past both of its ends, leaves its wall no whole circle
    anywhere: the wall never goes once round its axis, so it holds no datum (D13)."""
    slot = bd.Box(43.5, 1.0, 3.0).moved(bd.Location((9.25, 0.0, -3.5)))
    shape = _spindle(spn_0001).cut(slot)
    assert len(shape.solids()) == 1 and shape.is_valid
    assert _composed(shape, _entry(spn_0001), NO_RUNOUT, monkeypatch) == [
        (
            "drawing.unsupported",
            "datum A: role axis: small_bore isn't a whole bore or shaft by its face trims, nor one each piece of whose "
            "wall goes once round its axis and each face of which turns about its line, so it holds no axis",
        )
    ]


def _patched(
    support: str, point: tuple[float, float, float], normal: tuple[float, float, float]
) -> dict[str, Any]:
    return {"support_type": support, "point_mm": list(point), "normal": list(normal)}


SHAFT = {
    "shaft": {
        "kind": "shaft",
        "locator": {
            "patches": [
                _patched("cylinder", (5.0, 0.0, -5.0), (0.0, 0.0, -1.0)),
                _patched("cylinder", (-5.0, 0.0, -5.0), (0.0, 0.0, -1.0)),
            ]
        },
    },
    "top": {
        "kind": "plane_face",
        "locator": {"patches": [_patched("plane", (10.0, 2.0, 0.0), (1.0, 0.0, 0.0))]},
    },
}
"""A \u230010 shaft along x by a witness on each of its two pieces, at x = 5 and x = -5, and its end at x = 10."""

SHAFT_TABLE = {
    "type": "detail",
    "views": [{"id": "end", "kind": "orthographic", "along_axis": "A", "toward": "top"}],
    "features": {"shaft": {"size": "general"}},
    "dimensions": [{"id": "shaft_diameter", "operation": "diameter", "features": ["shaft"]}],
    "datum_features": {"A": {"feature": "shaft", "role": "axis"}},
}
"""Datum A on the shaft, on its diameter."""


def _grooved() -> bd.Shape:
    """A ⌀10 x 20 mm shaft about z with a groove 1 mm wide and 1 mm deep round its middle: two pieces, z -10..-0.5
    and 0.5..10."""
    return bd.Cylinder(5, 20) - (bd.Cylinder(6, 1) - bd.Cylinder(4, 1))


def _stacked(**upper: float) -> bd.Shape:
    """``_grooved`` built from its pieces, the upper one moved ``dx`` across or widened by ``dr``."""
    dx, dr = upper.get("dx", 0.0), upper.get("dr", 0.0)
    lower, neck = bd.Pos(0, 0, -5.25) * bd.Cylinder(5, 9.5), bd.Cylinder(4, 1)
    return lower + neck + bd.Pos(dx, 0, 5.25) * bd.Cylinder(5 + dr, 9.5)


PIECES = {
    "a cross hole": (lambda: _grooved() - bd.Pos(0, 0, 5) * bd.Rot(90, 0, 0) * bd.Cylinder(1, 12), None),
    "a slot the upper piece's length": (
        lambda: _grooved() - bd.Pos(0, 4.5, 5.5) * bd.Box(2, 2, 11),
        "datum A: role axis: shaft isn't a whole bore or shaft by its face trims, nor one each piece of whose wall "
        "goes once round its axis and each face of which turns about its line, so it holds no axis",
    ),
    "its upper piece 2e-6 mm across": (
        lambda: _stacked(dx=2e-6),
        "feature shaft: its 2 cylinder faces don't share one axis and radius",
    ),
    "its upper piece 2e-6 mm wider": (
        lambda: _stacked(dr=2e-6),
        "feature shaft: its 2 cylinder faces don't share one axis and radius",
    ),
}


@pytest.mark.parametrize(("part", "refusal"), PIECES.values(), ids=PIECES.keys())
def test_a_shaft_cut_beyond_its_groove_holds_datum_a_only_when_each_piece_goes_once_round_one_axis(
    part: Any, refusal: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A grooved shaft whose upper piece is cut again, on a part that turns about no line (D13). A cross hole leaves
    that piece its whole circles at both ends, so each piece goes once round the one axis and datum A is its line. A
    slot the piece's whole length leaves it no whole circle, so it holds no datum. A piece 2e-6 mm off the axis or the
    radius is no piece of one cylinder (batch E), whatever cuts it. Each is built about z and turned to lie along x."""
    shape = bd.Rot(0, 90, 0) * part()
    assert len(shape.solids()) == 1 and shape.is_valid
    if refusal is None:
        with pytest.raises(_Reached):
            _composed(shape, SHAFT, SHAFT_TABLE, monkeypatch)
    else:
        assert _composed(shape, SHAFT, SHAFT_TABLE, monkeypatch) == [("drawing.unsupported", refusal)]


ALONG_X = {
    "shaft": {
        "kind": "shaft",
        "locator": {
            "patches": [
                _patched("cylinder", (-5.0, -5.0, 0.0), (0.0, -1.0, 0.0)),
                _patched("cylinder", (10.0, -5.0, 0.0), (0.0, -1.0, 0.0)),
            ]
        },
    },
    "end": {
        "kind": "plane_face",
        "locator": {"patches": [_patched("plane", (-10.0, 2.0, 0.0), (-1.0, 0.0, 0.0))]},
    },
}
"""A \u230010 shaft built about z and turned to lie along x, by a witness on each of its two pieces, at x = -5 and
x = 10, and its end at x = -10."""

ALONG_X_TABLE = {**SHAFT_TABLE, "views": [{**SHAFT_TABLE["views"][0], "toward": "end"}]}
"""Datum A on the shaft, on its diameter."""


def _along_x(shape: bd.Shape) -> bd.Shape:
    return bd.Rot(0, 90, 0) * shape


def _tilted(start: tuple[float, float, float], slope: float, height: float) -> bd.Solid:
    """A \u230010 cylinder ``height`` long from ``start``, its axis tilted ``slope`` rad toward +x, its seam on +x."""
    return bd.Solid.make_cylinder(
        5.0, height, bd.Plane(start, x_dir=(1.0, 0.0, -slope), z_dir=(slope, 0.0, 1.0))
    )


def _necked(upper: bd.Shape, reference: float = 0.0) -> bd.Shape:
    """``upper``, from z = 0, joined by a \u23008 neck to a straight piece z -10..-1 on the line through the origin
    tilted ``reference`` rad toward +x."""
    lower = _tilted((-10.0 * reference, 0.0, -10.0), reference, 9.0)
    return lower + bd.Solid.make_cylinder(4.0, 2.0, bd.Plane((0.0, 0.0, -1.5))) + upper


def _slanted_piece(slope: float) -> bd.Shape:
    """A piece from z = 0, its axis 0.95e-6 mm across in +x there and tilted ``slope`` rad outward, cut by one plane
    from its seam at z = 20 to z = 150 opposite: its trim there is one elliptical edge, with its only vertex at 20."""
    cutter = bd.Plane((0.0, 0.0, 85.0), x_dir=(1.0, 0.0, -13.0), z_dir=(13.0, 0.0, 1.0)) * bd.Pos(0, 0, 500)
    return _tilted((0.95e-6, 0.0, 0.0), slope, 160.0) - cutter * bd.Box(1000, 1000, 1000)


def _pieces(shape: bd.Shape) -> list[bd.Face]:
    return [face for face in shape.faces() if face.geom_type == bd.GeomType.CYLINDER and face.radius > 4.5]


def _native(face: bd.Face) -> tuple[bd.Vector, bd.Vector]:
    axis = face.axis_of_rotation
    assert axis is not None
    return axis.position, axis.direction


def test_a_piece_whose_slanted_end_drifts_off_the_axis_between_its_vertices_holds_no_datum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The upper piece of a grooved shaft starts 0.95e-6 mm off the lower piece's axis and tilts outward 8e-10 rad;
    one slanted trim ends it from its seam vertex at z = 20 to z = 150 (#1592 review r1, P0). At the vertex its axis
    is 0.966e-6 mm off, within ``AXIS_MM``, but at the far end of the trim 1.07e-6 mm, so the piece holds no one exact
    axis with the other. Untilted, it stays 0.95e-6 mm off everywhere, and datum A is its line."""
    shape = _necked(_slanted_piece(8e-10))
    assert len(shape.solids()) == 1 and shape.is_valid
    reference, upper = _pieces(shape)
    own = _native(upper)
    assert max(v.Z for v in upper.vertices()) == pytest.approx(20.0, abs=1e-4)
    assert axial_extent(upper, own)[1] == pytest.approx(150.0, abs=1e-3)
    vertex, far = (own[0] + own[1] * t for t in (20.0, 150.0))
    assert _off(vertex, _native(reference)) == pytest.approx(0.966e-6, abs=1e-9)
    assert _off(far, _native(reference)) == pytest.approx(1.07e-6, abs=1e-9)
    assert _composed(_along_x(shape), ALONG_X, ALONG_X_TABLE, monkeypatch) == [
        (
            "drawing.unsupported",
            "datum A: role axis: shaft isn't a whole bore or shaft by its face trims, nor one each piece of whose wall "
            "goes once round its axis and each face of which turns about its line, so it holds no axis",
        )
    ]
    with pytest.raises(_Reached):
        _composed(_along_x(_necked(_slanted_piece(0.0))), ALONG_X, ALONG_X_TABLE, monkeypatch)


UNSIZED_TABLE = {key: value for key, value in ALONG_X_TABLE.items() if key != "dimensions"}
"""Datum A on the shaft, with no dimension: the sheet adds the shaft's general diameter for it, or none."""


def test_the_sheet_adds_a_datum_s_diameter_only_where_its_interrupted_wall_holds_one_exact_axis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The table sizes nothing, so the sheet adds the shaft's general diameter for datum A only where batch B3's proof
    holds one exact axis over its interrupted wall (lead's D13(b), batch B4). Straight, the two pieces hold it, and the
    sheet reaches the layout. The slanted piece's far end drifts 1.07e-6 mm off the axis between its vertices, so the
    sheet adds no diameter and the datum keeps its refusal: it has none to stand on."""
    with pytest.raises(_Reached):
        _composed(_along_x(_necked(_slanted_piece(0.0))), ALONG_X, UNSIZED_TABLE, monkeypatch)
    assert _composed(_along_x(_necked(_slanted_piece(8e-10))), ALONG_X, UNSIZED_TABLE, monkeypatch) == [
        ("drawing.unsupported", "datum A: role axis: shaft has no diameter for its indicator to stand on")
    ]


def test_a_piece_that_drifts_off_the_true_axis_but_not_off_its_rounded_line_holds_no_datum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lower piece's axis tilts -4e-10 rad, which nine decimals round to the vertical; the cross-holed upper piece
    starts 0.95e-6 mm off it at z = 0 and tilts +4e-10 rad to z = 100 (#1592 review r1, P0). There it is 1.03e-6 mm
    off the lower piece's own line but at most 0.99e-6 mm off the rounded one, so the proof must hold the faces to
    the line the STEP gives. Tilted with the lower piece, it stays 0.95e-6 mm off, and datum A is its line."""

    def part(slope: float) -> bd.Shape:
        hole = bd.Pos(0, 0, 50) * bd.Rot(90, 0, 0) * bd.Cylinder(1, 12)
        return _necked(_tilted((0.95e-6, 0.0, 0.0), slope, 100.0) - hole, reference=-4e-10)

    shape = part(4e-10)
    assert len(shape.solids()) == 1 and shape.is_valid
    reference, upper = _pieces(shape)
    far = _native(upper)[0] + _native(upper)[1] * 100.0
    rounded = (bd.Vector(*(round(c, 9) for c in _native(reference)[0])), bd.Vector(0, 0, 1))
    assert round(_native(reference)[1].X, 9) == 0.0
    assert _off(far, _native(reference)) == pytest.approx(1.03e-6, abs=1e-9)
    assert _off(far, rounded) <= 0.99e-6 < AXIS_MM
    assert _composed(_along_x(shape), ALONG_X, ALONG_X_TABLE, monkeypatch) == [
        (
            "drawing.unsupported",
            "datum A: role axis: shaft isn't a whole bore or shaft by its face trims, nor one each piece of whose wall "
            "goes once round its axis and each face of which turns about its line, so it holds no axis",
        )
    ]
    with pytest.raises(_Reached):
        _composed(_along_x(part(-4e-10)), ALONG_X, ALONG_X_TABLE, monkeypatch)


def test_a_runout_about_two_parallel_datum_axes_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, offset = _faced_with_offset_bore(spn_0001)
    runout = {**TABLE["geometric_tolerances"][0], "datum_frame": ["A", "B"]}
    table = _on_offset_bore(
        datum_features={**TABLE["datum_features"], "B": {"feature": "offset_bore", "role": "axis"}},
        geometric_tolerances=[runout],
    )
    assert _composed(offset, _entry(spn_0001, offset_bore=OFFSET_BORE), table, monkeypatch) == [
        (
            "drawing.unsupported",
            "tolerance large_bore_runout: circular_runout is drawn about one datum axis, and its frame names 2",
        )
    ]


def test_a_runout_on_its_datums_face_under_another_id_is_unsupported_before_layout(
    spn_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second id with its own witness on the small bore's one face names datum A's surface again."""
    entry = _entry(spn_0001, small_bore_again=((10.0, 0.0, 3.0), (0.0, 0.0, -1.0)))
    runout = {**TABLE["geometric_tolerances"][0], "features": ["small_bore_again"]}
    table = {**TABLE, "geometric_tolerances": [runout]}
    assert _composed(_spindle(spn_0001), entry, table, monkeypatch) == [
        (
            "drawing.unsupported",
            "tolerance large_bore_runout: small_bore_again is a face of the part's STEP that datum A's small_bore is "
            "too, so the runout would control its own datum",
        )
    ]


def _runout_leader(sheet: Sheet) -> Line:
    [leader] = [
        p
        for p in sheet.annotations
        if isinstance(p, Line) and p.owner == "large_bore_runout" and p.role == "leader"
    ]
    return leader


def test_the_runout_frame_has_its_own_leader_to_the_large_bores_rim(sheet: Sheet) -> None:
    """Circular runout controls the surface, so its frame leads to the bore's rim on a leader of its own, with its
    arrow there, and doesn't go with the bore's size (ISO 1101)."""
    tip = _runout_leader(sheet).segment.b
    large = sheet.features["large_bore"]
    assert isinstance(large, AxisFeature)
    assert any(on_own_rim(view, large, tip) for view in sheet.views.values())
    arrows = [
        p
        for p in sheet.annotations
        if isinstance(p, Polygon) and p.owner == "large_bore_runout" and p.role == "arrow"
    ]
    assert [(a.points[0] - tip).length() < 1e-9 for a in arrows] == [True]
    assert [f for f in sheet.frames if f.id == "large_bore_runout"][0].attached_to is None


def _redirected(sheet: Sheet) -> list[Primitive]:
    """The runout frame's leader and arrow moved from the large bore's rim to the small bore's, along the leader."""
    leader, small = _runout_leader(sheet), sheet.features["small_bore"]
    assert isinstance(small, AxisFeature)
    [view] = [sheet.views[f.view] for f in sheet.frames if f.id == "large_bore_runout"]
    centre = view.to_sheet(small.point)
    tip = centre + (leader.segment.b - centre).scaled(
        small.radius * view.scale / (leader.segment.b - centre).length()
    )
    shift = tip - leader.segment.b
    moved: list[Primitive] = []
    for p in sheet.annotations:
        if isinstance(p, Line) and p is leader:
            p = dataclasses.replace(p, segment=Segment(p.segment.a, tip))
        elif isinstance(p, Polygon) and p.owner == "large_bore_runout" and p.role == "arrow":
            p = dataclasses.replace(p, points=tuple(q + shift for q in p.points))
        moved.append(p)
    return moved


def test_the_runout_frames_leader_left_out_or_redirected_is_characteristic_missing(sheet: Sheet) -> None:
    missing = (
        "drawing.characteristic_missing",
        "tolerance large_bore_runout: its painted frame isn't on large_bore",
    )
    leader = _runout_leader(sheet)
    kept = [p for p in sheet.annotations if p is not leader]
    assert [(f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=kept))] == [
        missing
    ]
    redirected = dataclasses.replace(sheet, annotations=_redirected(sheet))
    assert [(f.code, f.message) for f in checks.reconcile(redirected)] == [missing]
    assert (
        "frame.leader_target",
        "tolerance large_bore_runout: the leader does not end on large_bore's rim",
    ) in [(f.code, f.message) for f in checks.check_frame_attachment(redirected)]


# PR #1497 review r2: a joined runout leader, a turning axis that holds across each face, a datum triangle that
# paints something.


def test_a_runout_leader_that_leaves_the_frame_for_its_midpoint_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The arrow stays on the large bore's rim and the leader still ends there, but its other end floats off the
    frame: nothing joins the frame to the rim."""
    leader = _runout_leader(sheet)
    middle = (leader.segment.a + leader.segment.b).scaled(0.5)
    floating = [
        dataclasses.replace(p, segment=Segment(middle, leader.segment.b)) if p is leader else p
        for p in sheet.annotations
    ]
    cut = dataclasses.replace(sheet, annotations=floating)
    assert [(f.code, f.message) for f in checks.reconcile(cut)] == [
        (
            "drawing.characteristic_missing",
            "tolerance large_bore_runout: its painted frame isn't on large_bore",
        )
    ]
    assert (
        "frame.leader_target",
        "tolerance large_bore_runout: the leader does not join the frame to large_bore's rim",
    ) in [(f.code, f.message) for f in checks.check_frame_attachment(cut)]


def test_a_runout_leader_drawn_end_for_end_is_still_joined(sheet: Sheet) -> None:
    """The predicate doesn't read the leader's direction: the control for the floating leader above."""
    leader = _runout_leader(sheet)
    turned = [
        dataclasses.replace(p, segment=Segment(leader.segment.b, leader.segment.a)) if p is leader else p
        for p in sheet.annotations
    ]
    cut = dataclasses.replace(sheet, annotations=turned)
    assert checks.reconcile(cut) == []
    assert checks.check_frame_attachment(cut) == []


def test_a_datum_axis_tilted_across_its_length_is_not_the_turning_axis() -> None:
    """From a point on the turning axis, tilted 5e-7 rad: within ``AXIS_MM`` in direction and at its point, but
    0.0005 mm off after 1000 mm, 500 times the tolerance."""
    tilt = 5e-7
    datum = Datum(label="A", feature="bore", role="axis")
    straight = AxisFeature("bore", (0, 0, 0), (0, 0, 1), 1.0, ((0, 0, 0), (0, 0, 1000)))
    tilted = AxisFeature("bore", (0, 0, 0), (tilt, 0, 1), 1.0, ((0, 0, 0), (tilt * 1000, 0, 1000)))
    turning = ((bd.Vector(0, 0, 0), bd.Vector(0, 0, 1)), "")
    assert _datum_message(datum, straight, True, turning) is None
    assert _datum_message(datum, tilted, True, turning) == (
        "datum A: role axis: bore: its axis is not the part's turning axis"
    )


def test_a_face_of_revolution_whose_axis_drifts_across_its_length_has_no_turning_axis() -> None:
    """Two cylinders 1000 mm long, the second's axis from the same point tilted 5e-7 rad off the first's: each passes
    the direction and point test against the other, and the far end of the second is 0.0005 mm off."""
    straight = bd.Solid.make_cylinder(5.0, 1000.0)
    tilted = bd.Solid.make_cylinder(3.0, 1000.0, bd.Plane((0, 0, 0), z_dir=(5e-7, 0, 1)))
    line, why = turning_axis(bd.Compound([straight, tilted]))
    assert line is None
    assert why.endswith("faces are not of revolution about the axis of its first face of revolution"), why
    line, _ = turning_axis(bd.Compound([straight]))
    assert line is not None


def _collapsed(sheet: Sheet) -> Sheet:
    """Datum A's triangle with its second base corner moved onto its first."""
    changed = []
    for p in sheet.annotations:
        if isinstance(p, Polygon) and p.owner == "datum_A" and p.role == "datum":
            first, _, apex = p.points
            p = dataclasses.replace(p, points=(first, first, apex))
        changed.append(p)
    return dataclasses.replace(sheet, annotations=changed)


def test_a_collapsed_datum_triangle_is_characteristic_missing(sheet: Sheet) -> None:
    """Two coincident corners on the shoulder and an unchanged apex still stand on the shoulder and still take the
    stem, but paint no filled triangle."""
    assert [(f.code, f.message) for f in checks.reconcile(_collapsed(sheet))] == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on small_bore")
    ]


def test_an_axis_datum_off_a_turned_part_holds_no_axis_when_a_face_drifts_off_its_line() -> None:
    """Off a turned part, datum A is its feature's own axis line, held to each of its cylinder faces at both ends of
    the face's length. The second face's axis, from the same point tilted 5e-7 rad, is within ``AXIS_MM`` in
    direction and at its point but 0.0005 mm off at its far end (batch B2). The feature on its first face alone is
    the control, and a feature whose wall isn't whole, nor goes once round in each piece, holds no axis however its
    faces lie."""
    straight = bd.Solid.make_cylinder(5.0, 1000.0).faces().filter_by(bd.GeomType.CYLINDER)[0]
    tilted = bd.Solid.make_cylinder(5.0, 1000.0, bd.Plane((0, 0, 0), z_dir=(5e-7, 0, 1)))
    faces = [straight, tilted.faces().filter_by(bd.GeomType.CYLINDER)[0]]
    datum = Datum(label="A", feature="bore", role="axis")
    line = ((0, 0, 0), (0, 0, 1), 5.0, ((0, 0, 0), (0, 0, 1000)))
    assert _own_axis_message(datum, AxisFeature("bore", *line, faces=(0, 1)), True, faces) == (
        "datum A: role axis: bore: 1 of its 2 cylinder faces don't turn about its axis line at both ends of their "
        "extent, so it holds no one exact axis"
    )
    assert _own_axis_message(datum, AxisFeature("bore", *line, faces=(0,)), True, faces) is None
    assert _own_axis_message(datum, AxisFeature("bore", *line, faces=(0,)), False, faces) == (
        "datum A: role axis: bore isn't a whole bore or shaft by its face trims, nor one each piece of whose wall "
        "goes once round its axis and each face of which turns about its line, so it holds no axis"
    )


def test_an_axis_datum_off_a_turned_part_holds_no_axis_when_a_slanted_end_drifts_off_its_line() -> None:
    """Batch B2's whole bore, its second face the slanted piece of the test above: from 0.95e-6 mm off the feature's
    line, tilted 8e-10 rad outward, its axis is 0.966e-6 mm off at its last vertex but 1.07e-6 mm off where its
    slanted end reaches z = 150, between vertices (#1592 review r1, P0). Untilted, the face turns about the line."""
    straight = (
        bd.Solid.make_cylinder(5.0, 9.0, bd.Plane((0, 0, -10))).faces().filter_by(bd.GeomType.CYLINDER)[0]
    )
    datum = Datum(label="A", feature="bore", role="axis")
    feature = AxisFeature("bore", (0, 0, -10), (0, 0, 1), 5.0, ((0, 0, -10), (0, 0, 150)), faces=(0, 1))
    faces = [straight, *_pieces(_slanted_piece(8e-10))]
    assert _own_axis_message(datum, feature, True, faces) == (
        "datum A: role axis: bore: 1 of its 2 cylinder faces don't turn about its axis line at both ends of their "
        "extent, so it holds no one exact axis"
    )
    assert _own_axis_message(datum, feature, True, [straight, *_pieces(_slanted_piece(0.0))]) is None
