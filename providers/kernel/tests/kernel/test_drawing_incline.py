# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A depth between parallel inclined planes on a part sheet (M6.4c, bead bhn-bn3w.9.13).

``bracket-sheet-incline`` (``tests/fixtures/bracket-sheet-incline``) is a block whose top runs down a 30 degree ramp
toward its back, with a pocket 4 deep sunk square to the ramp. The ramp and the pocket's floor are parallel, and
inclined to the plan and the front view, so neither sees them edge-on: only the section ``section_a``, cut square to
x through the pocket, does. BRK-0001's table asks for the pocket's ``depth`` between the two. The sheet and its
refusals come through ``draw_sheet`` on the real provider; the negative cases, which change the table or the painted
primitives, compose in process on the same STEP. The provider takes a few seconds, so these run in the kernel suites
(``provider-conformance``), not on a pull request."""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from provider_driver import provider
from repo_support import CHECKOUT
from test_drawing import FEATURES, SUITE, Built, _ref, _staged, draw, refusal
from test_drawing import TITLE as TITLE_BLOCK

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.layout import plane_edge  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features  # noqa: E402
from benchhand_kernel.drawing.resolved import PlaneFeature, dot  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet-incline"
DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]
TITLE = Title(
    "BRK-0001", "Block with an inclined pocket", "PETG", "As printed; deburred", "v0.1.0", "2026-12-29"
)
PART = tomllib.loads((PROJECT / "parts" / "BRK-0001" / "part.toml").read_text(encoding="utf-8"))
TABLE = PART["drawing"]
SOURCE = (PROJECT / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")
DEPTH = PART["parameters"]["pocket_depth"]
UNSHOWN = (
    "drawing.unsupported",
    "dimension pocket_depth: depth: no orthographic or section view of the sheet sees ramp_face and pocket_floor "
    "edge-on, and the sheet draws no auxiliary view yet",
)


def _build(base: Path, **parameters: float) -> Built:
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        request = {**part(project, out, "BRK-0001", SOURCE), "parameters": PART["parameters"] | parameters}
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("BRK-0001", "pass")]
    folder = out / "parts" / "BRK-0001"
    return Built(folder / "part.step", folder / "features.json")


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("incline"))


def _compose(built: Built, table: dict[str, Any]) -> Sheet:
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    shape = bd.import_step(str(built.step))
    asked = Asked(ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS))
    return compose(shape, entry, asked, TITLE)


def _table(views: list[dict[str, Any]] | None = None, **dimension: Any) -> dict[str, Any]:
    """BRK-0001's table with ``views`` in place of its own, and the pocket's depth changed by ``dimension``."""
    table = copy.deepcopy(TABLE)
    if views is not None:
        table["views"] = views
    (depth,) = [d for d in table["dimensions"] if d["id"] == "pocket_depth"]
    depth.update(dimension)
    return table


WITHOUT_SECTION = [v for v in TABLE["views"] if v["kind"] != "section"]


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return _compose(brk_0001, TABLE)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(tmp_path_factory.mktemp("drawn"), "BRK-0001", brk_0001, TABLE, defaults=DEFAULTS)


def _owned(sheet: Sheet, kind: type, role: str) -> list:
    return [
        p for p in sheet.annotations if isinstance(p, kind) and p.owner == "pocket_depth" and p.role == role
    ]


# --- acceptance ---------------------------------------------------------------------------------------------------


def test_the_pocket_depth_reads_its_modelled_value_in_the_section_that_shows_both_planes_edge_on(
    drawn: dict[str, Any], sheet: Sheet
) -> None:
    """The depth is measured along the planes' normal on the STEP within 0.001 mm of the modelled 4, painted ``4``,
    and drawn in ``section_a``, the one view that sees the ramp and the floor edge-on: its dimension line runs along
    their normal as the section draws it, at 60 degrees to the sheet's x, and the plan and front views see neither
    plane edge-on."""
    assert drawn["coverage"]["status"] == "pass"
    values = drawn["output"]["values"]
    (model,) = [d for d in values["annotations"]["dimensions"] if d["id"] == "pocket_depth"]
    assert (model["operation"], model["text"]) == ("depth", "4")
    assert abs(model["value_mm"] - DEPTH) <= 0.001
    painted = [i for i in values["sheet"]["items"] if i["owner"] == "pocket_depth"]
    assert [i["text"] for i in painted if i["kind"] == "text"] == ["4"]
    assert checks.check_sheet(sheet) == []
    (placed,) = [d for d in sheet.dimensions if d.id == "pocket_depth"]
    assert placed.view == "section_a"
    ramp, floor = sheet.features["ramp_face"], sheet.features["pocket_floor"]
    assert isinstance(ramp, PlaneFeature) and isinstance(floor, PlaneFeature)
    assert [abs(dot(ramp.normal, v.plan.direction)) > 0.4 for v in sheet.views.values()] == [True, True]
    (section,) = sheet.sections
    view = section.view
    across = Point(dot(ramp.normal, view.plan.right), -dot(ramp.normal, view.plan.up))
    (level,) = _owned(sheet, Line, "dimension")
    direction = (level.segment.b - level.segment.a).unit()
    assert abs(abs(direction.x * across.x + direction.y * across.y) - 1) <= 1e-9
    assert math.degrees(math.atan2(abs(direction.y), abs(direction.x))) == pytest.approx(60.0, abs=1e-6)
    starts = [e.segment.a for e in _owned(sheet, Line, "extension")]
    for plane in (ramp, floor):  # one extension line leaves each plane's edge in the section by 1 mm
        gaps = [distance_to_segment(start, _edge(view, plane)) for start in starts]
        assert sorted(gaps)[0] == pytest.approx(1.0, abs=1e-6)


def _edge(view: Any, plane: PlaneFeature) -> Segment:
    """The plane's edge as ``view`` draws it, the plane seen edge-on."""
    points = sorted(plane_edge(view, plane), key=lambda p: (p.x, p.y))
    return Segment(points[0], points[-1])


def test_without_the_section_the_depth_is_unsupported_naming_it(brk_0001: Built, tmp_path: Path) -> None:
    """With the section removed, no view of the sheet sees the ramp and the floor edge-on, and the sheet draws no
    auxiliary view yet, so the depth is ``drawing.unsupported``, naming it and its planes, and no sheet is drawn."""
    result = draw(tmp_path, "BRK-0001", brk_0001, _table(WITHOUT_SECTION), defaults=DEFAULTS)
    assert refusal(result) == [UNSHOWN]


def test_a_depth_between_planes_that_aren_t_parallel_is_refused_with_depth_not_parallel(
    brk_0001: Built,
) -> None:
    with pytest.raises(DrawingRefused) as raised:
        _compose(brk_0001, _table(features=["ramp_face", "top_face"]))
    assert [(f.code, f.message) for f in raised.value.findings] == [
        (
            "drawing.depth_not_parallel",
            "dimension pocket_depth: depth: ramp_face and top_face aren't parallel, so no one distance along their "
            "normal separates them",
        )
    ]


def test_a_floor_tilted_a_thousandth_of_a_degree_is_depth_not_parallel_and_draws_no_sheet(
    tmp_path: Path,
) -> None:
    """The pocket turned 0.001 degrees about x, the section's viewing axis, more than the ramp: both planes stay
    edge-on in ``section_a`` and their normals' cosine is within 2e-10 of 1, but they are a wedge, so the depth is
    ``drawing.depth_not_parallel`` and no sheet is painted."""
    tilted = _build(tmp_path / "tilted", floor_tilt_deg=0.001)
    result = draw(tmp_path / "drawn", "BRK-0001", tilted, TABLE, defaults=DEFAULTS)
    assert refusal(result) == [
        (
            "drawing.depth_not_parallel",
            "dimension pocket_depth: depth: ramp_face and pocket_floor aren't parallel, so no one distance along "
            "their normal separates them",
        )
    ]


HALF_NANORAD = 5.75e-10  # each plane turned this far about x from atan2(3, 4), the other way


def test_a_wedge_that_rounding_to_nine_places_hides_is_still_depth_not_parallel(tmp_path: Path) -> None:
    """The ramp at atan2(3, 4) + 5.75e-10 rad and the floor at atan2(3, 4) - 5.75e-10: after the STEP's read-back
    their analytic normals are 1.15e-9 apart, past the parallel bound, though both round to (0, 0.6, 0.8) at nine
    places. The test reads the unrounded normals, so the depth is ``drawing.depth_not_parallel`` and no sheet is
    painted (PR #1512 review r2, P0)."""
    middle = math.atan2(3, 4)
    ramp_deg, tilt_deg = math.degrees(middle + HALF_NANORAD), math.degrees(-2 * HALF_NANORAD)
    wedge = _build(tmp_path / "wedge", ramp_deg=ramp_deg, floor_tilt_deg=tilt_deg)
    entry = json.loads(wedge.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    shape = bd.import_step(str(wedge.step))
    resolved = resolve_features(shape, entry, {"ramp_face", "pocket_floor"})
    ramp, floor = resolved["ramp_face"], resolved["pocket_floor"]
    assert isinstance(ramp, PlaneFeature) and isinstance(floor, PlaneFeature)
    assert ramp.normal == floor.normal == (0.0, 0.6, 0.8)
    faces = list(shape.faces())
    ramp_normal, floor_normal = (faces[f.faces[0]].normal_at() for f in (ramp, floor))
    assert ramp_normal.cross(floor_normal).length == pytest.approx(2 * HALF_NANORAD, rel=1e-3)
    result = draw(tmp_path / "drawn", "BRK-0001", wedge, TABLE, defaults=DEFAULTS)
    assert refusal(result) == [
        (
            "drawing.depth_not_parallel",
            "dimension pocket_depth: depth: ramp_face and pocket_floor aren't parallel, so no one distance along "
            "their normal separates them",
        )
    ]


def test_an_orthographic_view_that_sees_both_planes_edge_on_holds_the_depth_at_a_slant(
    brk_0001: Built,
) -> None:
    """A view from the left, along x, sees the ramp and the floor edge-on too, and holds the depth without the
    section: the principal-view case of the bead."""
    side = {"id": "side", "kind": "orthographic", "normal_to": "left_face"}
    sheet = _compose(brk_0001, _table([*WITHOUT_SECTION, side]))
    assert checks.check_sheet(sheet) == []
    (placed,) = [d for d in sheet.dimensions if d.id == "pocket_depth"]
    assert placed.view == "side"
    assert [t.text for t in _owned(sheet, Text, "value")] == ["4"]


TWINS = {"pocket_width": 6.0, "twin_offset": 9.0}  # B, the table's pocket, at x 15; its twin A at x 24


@pytest.fixture(scope="module")
def twins(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("twins"), **TWINS)


def test_a_depth_of_a_twin_pocket_the_section_discards_draws_no_sheet(twins: Built, tmp_path: Path) -> None:
    """Two pockets alike, B at the section's cut and its twin A beside it along x, on the side the cut removes. A's
    floor projects onto B's drawn floor in ``section_a``, but the section draws only B's: asked for A's depth, the
    sheet doesn't take B's stroke for A's edge, and no sheet is drawn."""
    sheet = _compose(twins, TABLE)
    assert checks.check_sheet(sheet) == []
    (section,) = sheet.sections
    entry = json.loads(twins.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    resolved = resolve_features(bd.import_step(str(twins.step)), entry, {"twin_floor", "pocket_floor"})
    twin, floor = resolved["twin_floor"], resolved["pocket_floor"]
    assert isinstance(twin, PlaneFeature) and isinstance(floor, PlaneFeature)
    origin = section.origin
    assert dot(tuple(c - o for c, o in zip(twin.centre, origin, strict=True)), section.normal) > 1
    drawn = _edge(section.view, floor)
    corners = [section.view.to_sheet(v) for v in twin.vertices]
    assert max(_off_line(p, drawn) for p in corners) <= 1e-6
    result = draw(
        tmp_path, "BRK-0001", twins, _table(features=["ramp_face", "twin_floor"]), defaults=DEFAULTS
    )
    assert refusal(result) == [
        (
            "drawing.unsupported",
            "dimension pocket_depth: depth: no view of the sheet draws the edges of ramp_face and twin_floor: a "
            "section draws a plane's edge only where its cut meets the plane's own faces, a view of the whole part "
            "only where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


def _off_line(point: Point, segment: Segment) -> float:
    """How far ``point`` lies from the line through ``segment``."""
    u = (segment.b - segment.a).unit()
    d = point - segment.a
    return abs(d.x * u.y - d.y * u.x)


CAPPED = 1000  # serve.MAX_FINDINGS, the most findings a refused sheet's reply carries


def _counted_radius(brk_0001: Built, tmp_path: Path) -> tuple[Built, dict[str, Any]]:
    """BRK-0001 with 1,000 features on a cone, and a table whose counted radius names them, each
    ``drawing.unsupported``, and after them in id order ``zz_missing``, which the part's ``features.json`` doesn't
    hold: ``drawing.feature_unknown``."""
    document = json.loads(brk_0001.features.read_text(encoding="utf-8"))
    entry = document["parts"]["BRK-0001"]["features"]
    cone = copy.deepcopy(entry["ramp_face"])
    cone["locator"]["patches"][0]["support_type"] = "cone"
    cones = {f"cone_{n:04d}": cone for n in range(CAPPED)}
    entry |= cones
    features = tmp_path / "features.json"
    features.write_text(json.dumps(document), encoding="utf-8")
    table = copy.deepcopy(TABLE)
    many = {"id": "many", "operation": "radius", "count": True, "features": [*cones, "zz_missing"]}
    table["dimensions"] = [*table["dimensions"], many]
    return Built(brk_0001.step, features), table


def test_a_refusal_past_the_reply_s_findings_keeps_a_hard_finding_after_a_thousand_unsupported(
    brk_0001: Built, tmp_path: Path
) -> None:
    """A counted radius on 1,000 features on a cone, each ``drawing.unsupported``, and after them in id order one that
    the part's ``features.json`` doesn't hold, ``drawing.feature_unknown``: the reply carries 1,000 findings, the hard
    one last but for the finding that counts the omitted, so the core never reads the refusal as all
    ``drawing.unsupported`` and waives a failed sheet."""
    built, table = _counted_radius(brk_0001, tmp_path)
    result = draw(tmp_path / "drawn", "BRK-0001", built, table, defaults=DEFAULTS)
    found = refusal(result)
    assert len(found) == CAPPED
    assert {code for code, _ in found[:-2]} == {"drawing.unsupported"}
    assert found[-2][0] == "drawing.feature_unknown"
    assert "zz_missing" in found[-2][1]
    assert found[-1][1].startswith("2 further findings are omitted: ")


def test_a_refusal_the_reply_s_bytes_cut_before_its_hard_finding_counts_every_omitted_and_takes_its_code(
    brk_0001: Built, tmp_path: Path
) -> None:
    """The counted radius of 1,000 cone features and ``zz_missing``, as above, under the least ``maxMessageBytes``,
    65,536: the findings past ``MAX_FINDINGS`` (``bounded`` keeps the hard one among the 999 it lets through) and then
    the bytes cut it, so the hard finding no longer fits the reply. The last finding counts every finding the reply
    omits, those the limit and those the bytes drop, 1,001 in all less the kept, and has the hard finding's code, so
    the core never reads the cut refusal as all ``drawing.unsupported`` (GPT r1 on PR #1685, P2)."""
    least = 65536
    built, table = _counted_radius(brk_0001, tmp_path)
    (tmp_path / "project").mkdir()
    (tmp_path / "tmp").mkdir()
    staged = _staged(built, tmp_path / "project")
    request = {
        "operation": "draw_sheet",
        "pn": "BRK-0001",
        "step": _ref(staged.step),
        "features": _ref(staged.features),
        "drawing": table,
        "defaults": DEFAULTS,
        "title_block": TITLE_BLOCK,
    }
    with provider(tmp_path, tmp_path / "tmp", FEATURES, limit=least) as host:
        answer = host.inspect(tmp_path / "out", request)
    assert len(answer.body) <= least
    found = refusal(answer.result)
    kept, (code, message) = found[:-1], found[-1]
    assert 0 < len(kept) < CAPPED - 1
    assert {each for each, _ in kept} == {"drawing.unsupported"}
    assert (code, message) == (
        "drawing.feature_unknown",
        f"{1001 - len(kept)} further findings are omitted: a reply holds {least - 4096} bytes and {CAPPED} findings",
    )


# --- two pads on a rail: a section holds only what its kept side draws --------------------------------------------


def _plane_patch(
    point: tuple[float, ...], normal: tuple[float, ...], support: str = "plane"
) -> dict[str, Any]:
    return {
        "locator": {"patches": [{"support_type": support, "point_mm": list(point), "normal": list(normal)}]}
    }


def _rail(bores: bool = False) -> bd.Shape:
    """Two 10 x 10 x 10 mm pads, A at x 0..10 and B at x -20..-10, their front faces at y 0, joined behind them to a
    common rail at x -20..20, y 10..15. With ``bores``, a blind ⌀4 bore 4 deep opens toward +x in each pad, the two
    on one axis at y 5, z 5."""
    shape = (
        bd.Pos(0, 12.5, 5) * bd.Box(40, 5, 10)
        + bd.Pos(5, 5, 5) * bd.Box(10, 10, 10)
        + bd.Pos(-15, 5, 5) * bd.Box(10, 10, 10)
    )
    if bores:
        for opening in (10.0, -10.0):
            shape -= bd.Pos(opening - 2, 5, 5) * bd.Rot(0, 90, 0) * bd.Cylinder(2, 4)
    return shape


RAIL_FEATURES = {
    "rail_rear": _plane_patch((0.0, 15.0, 5.0), (0.0, 1.0, 0.0)),
    "a_front": _plane_patch((5.0, 0.0, 5.0), (0.0, -1.0, 0.0)),
    "a_bore": _plane_patch((8.0, 7.0, 5.0), (0.0, -1.0, 0.0), "cylinder"),
}


def _rail_table(through: str, dimension: dict[str, Any]) -> dict[str, Any]:
    """A rear view, looking along y, and a section normal to x through the centre of ``through``."""
    table = {
        key: copy.deepcopy(TABLE[key]) for key in ("type", "tolerance_policy", "edges", "surface_texture")
    }
    return table | {
        "views": [
            {"id": "rear", "kind": "orthographic", "normal_to": "rail_rear"},
            {"id": "section_a", "kind": "section", "through": [through], "normal_axis": "x"},
        ],
        "dimensions": [dimension],
        "sheet": {"sizes": ["A3"], "orientation": "landscape", "scale": "2:1"},
    }


def _rail_compose(shape: bd.Shape, table: dict[str, Any]) -> Sheet:
    asked = Asked(ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS))
    return compose(shape, RAIL_FEATURES, asked, TITLE)


RAIL_DEPTH = {"id": "pad_depth", "operation": "depth", "features": ["rail_rear", "a_front"]}


def test_a_pad_s_front_the_cut_only_touches_from_the_removed_side_has_no_edge_in_the_section() -> None:
    """Cut at x 0, the section keeps the rail's x < 0 and B. A's front face ends at the cut, on the side it removes,
    and B's front edge projects onto that boundary: the section draws no part of A, so the depth from the rail's rear
    to A is ``drawing.unsupported`` and no sheet is drawn (PR #1512 review r2, P0)."""
    with pytest.raises(DrawingRefused) as raised:
        _rail_compose(_rail(), _rail_table("rail_rear", RAIL_DEPTH))
    assert [(f.code, f.message) for f in raised.value.findings] == [
        (
            "drawing.unsupported",
            "dimension pad_depth: depth: no view of the sheet draws the edges of rail_rear and a_front: a section "
            "draws a plane's edge only where its cut meets the plane's own faces, a view of the whole part only "
            "where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


def test_a_cut_through_the_pad_holds_its_depth_from_the_rail_s_rear() -> None:
    """The positive control: cut at x 5, through A's middle, the section keeps half of A, and holds the depth, 15."""
    sheet = _rail_compose(_rail(), _rail_table("a_front", RAIL_DEPTH))
    assert checks.check_sheet(sheet) == []
    (placed,) = [d for d in sheet.dimensions if d.id == "pad_depth"]
    assert placed.view == "section_a"
    values = [p.text for p in sheet.annotations if isinstance(p, Text) and p.owner == "pad_depth"]
    assert values == ["15"]


def test_an_axis_distance_only_a_section_holds_is_unsupported_so_a_kept_bore_s_rim_earns_none() -> None:
    """Coaxial bores open toward +x in A and B; cut at x 0, the section keeps B's and draws its rim where A's would
    project. Asked for the distance from the rail's rear to A's bore, which only the section looks along, the sheet
    can't prove the circle is A's own, so it is ``drawing.unsupported`` (PR #1512 review r2, P0)."""
    distance = {"id": "bore_offset", "operation": "axis_distance", "features": ["rail_rear", "a_bore"]}
    with pytest.raises(DrawingRefused) as raised:
        _rail_compose(_rail(bores=True), _rail_table("rail_rear", distance))
    assert [(f.code, f.message) for f in raised.value.findings] == [
        (
            "drawing.unsupported",
            "dimension bore_offset: axis_distance: only a section view sees it, and a section holds sizes between "
            "planes only: it can't yet prove that a circle it draws is the named feature's own rim",
        )
    ]


# --- the reconciliation -------------------------------------------------------------------------------------------


def _painted(sheet: Sheet, annotations: list) -> Sheet:
    return dataclasses.replace(sheet, annotations=annotations)


def test_deleting_the_depth_from_the_painted_list_is_characteristic_missing(sheet: Sheet) -> None:
    tampered = _painted(sheet, [p for p in sheet.annotations if p.owner != "pocket_depth"])
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension pocket_depth: the sheet paints no value, not its value 4",
        )
    ]


def test_an_extension_line_moved_off_the_floor_s_edge_is_characteristic_missing(sheet: Sheet) -> None:
    """The floor's extension line started 2 mm farther out along itself still crosses the dimension line under its
    arrow, but no longer leaves the floor's edge with its 1 mm gap, and no other view sees the floor edge-on, so the
    depth's lines don't reach its features."""
    floor = sheet.features["pocket_floor"]
    assert isinstance(floor, PlaneFeature)
    (section,) = sheet.sections
    edge = _edge(section.view, floor)

    def moved(p: Any) -> Any:
        if isinstance(p, Line) and p.owner == "pocket_depth" and p.role == "extension":
            if distance_to_segment(p.segment.a, edge) < 1.1:
                shift = (p.segment.b - p.segment.a).unit().scaled(2.0)
                segment = dataclasses.replace(p.segment, a=p.segment.a + shift)
                return dataclasses.replace(p, segment=segment)
        return p

    tampered = _painted(sheet, [moved(p) for p in sheet.annotations])
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension pocket_depth: its painted lines don't reach ramp_face, pocket_floor",
        )
    ]


def test_a_sheet_is_byte_identical_across_two_runs(brk_0001: Built, tmp_path: Path) -> None:
    first, second = (
        draw(tmp_path / run, "BRK-0001", brk_0001, TABLE, defaults=DEFAULTS) for run in ("first", "second")
    )
    assert first["coverage"]["status"] == "pass"
    assert json.dumps(first, ensure_ascii=False).encode() == json.dumps(second, ensure_ascii=False).encode()
