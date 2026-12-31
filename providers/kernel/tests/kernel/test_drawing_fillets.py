# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fillets on part sheets: a concave fillet's radius, a count over equal radii and an off-axis arc's centre (M6.4a,
bead bhn-bn3w.9.11).

``bracket-sheet-fillets`` (``tests/fixtures/bracket-sheet-fillets``) is ``bracket-sheet``'s L-bracket with an inner
bend of R3, a notch in the base's end whose two inner corners are filleted R3, and a groove across the base's top, an
arc whose centre lies above the base. BRK-0001's table states the inner bend's radius, the notch fillets' radii as
one radius with ``count`` (``2x R3``), and the groove's radius with ``centre = ["A", "B"]``, which locates its centre
by one coordinate from each datum's plane. The sheet's painted list and the refusals come through ``draw_sheet`` on
the real provider; the reconciliation's negative cases, which change the painted primitives, and the table's
refusals run in process on the same STEP. BRK-0002, the same solid in CadQuery, is drawn from the committed build
under ``fixtures/bracket-sheet-fillets-cq/``, which ``test_drawing_cadquery.py`` holds to a fresh build. The
provider takes a few seconds, so these run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import dataclasses
import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from provider_driver import provider
from repo_support import CHECKOUT
from test_drawing import SUITE, Built, draw, refusal

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, detail_draw  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import on_drawn_circle, on_view  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Text  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet-fillets"
CQ = Path(__file__).resolve().parents[1] / "fixtures" / "bracket-sheet-fillets-cq"
BRK_0002 = Built(CQ / "BRK-0002.step", CQ / "features.json")
DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]
TITLE = Title("BRK-0001", "L-bracket 2 mm", "PETG", "As printed; deburred", "v0.1.0", "2026-12-23")


def _part(pn: str) -> dict[str, Any]:
    return tomllib.loads((PROJECT / "parts" / pn / "part.toml").read_text(encoding="utf-8"))


TABLE = _part("BRK-0001")["drawing"]
SOURCE = (PROJECT / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")


def _build(base: Path, **changed: float) -> Built:
    """BRK-0001 built at its part.toml's parameters, with ``changed`` in place of any of them."""
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        request = {
            **part(project, out, "BRK-0001", SOURCE),
            "parameters": _part("BRK-0001")["parameters"] | changed,
        }
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("BRK-0001", "pass")]
    folder = out / "parts" / "BRK-0001"
    return Built(folder / "part.step", folder / "features.json")


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("fillets"))


def _compose(built: Built, table: dict[str, Any], pn: str = "BRK-0001") -> Sheet:
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"][pn]["features"]
    shape = bd.import_step(str(built.step))
    record, defaults = (
        ProjectPartDrawing.model_validate(table),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    return compose(shape, entry, Asked(record, defaults), TITLE)


@pytest.fixture(scope="module")
def unequal(tmp_path_factory: pytest.TempPathFactory) -> Built:
    """BRK-0001 with its back notch fillet R3.2, its front R3."""
    return _build(tmp_path_factory.mktemp("unequal"), notch_back_radius=3.2)


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return _compose(brk_0001, TABLE)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(tmp_path_factory.mktemp("drawn"), "BRK-0001", brk_0001, TABLE, defaults=DEFAULTS)


def _items(result: dict[str, Any], owner: str, role: str) -> list[dict[str, Any]]:
    return [
        i for i in result["output"]["values"]["sheet"]["items"] if i["owner"] == owner and i["role"] == role
    ]


def _texts(result: dict[str, Any], owner: str) -> list[str]:
    return [i["text"] for i in _items(result, owner, "value") if i["kind"] == "text"]


def _dimensions(result: dict[str, Any]) -> dict[str, tuple[str, list[str]]]:
    return {
        d["id"]: (d["text"], d["features"]) for d in result["output"]["values"]["annotations"]["dimensions"]
    }


def _refused(built: Built, table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as raised:
        _compose(built, table)
    return [(f.code, f.message) for f in raised.value.findings]


def _with_dimension(dimension_id: str, **changes: Any) -> dict[str, Any]:
    """The table with one dimension changed; a change to None drops that member."""
    dimensions = []
    for d in TABLE["dimensions"]:
        if d["id"] == dimension_id:
            d = {k: v for k, v in {**d, **changes}.items() if v is not None}
        dimensions.append(d)
    return {**TABLE, "dimensions": dimensions}


def _painted(sheet: Sheet, annotations: list) -> Sheet:
    return dataclasses.replace(sheet, annotations=annotations)


# --- acceptance ---------------------------------------------------------------------------------------------------


def test_the_inner_fillet_reads_r3_on_its_leader_with_no_axis_location(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass"
    assert _texts(drawn, "bend_inner_radius") == ["R3"]
    assert [i["kind"] for i in _items(drawn, "bend_inner_radius", "leader")] == ["line", "line"]
    assert [i["kind"] for i in _items(drawn, "bend_inner_radius", "arrow")] == ["polygon"]
    assert _items(drawn, "centre_bend_inner", "centre") == []
    located = [key for key, (_, features) in _dimensions(drawn).items() if "bend_inner" in features]
    assert located == ["bend_inner_radius"]


def test_two_equal_fillets_read_2x_r3_on_one_leader(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass"
    assert _dimensions(drawn)["notch_radii"] == ("2x R3", ["notch_front_fillet", "notch_back_fillet"])
    assert _texts(drawn, "notch_radii") == ["2x R3"]
    assert [i["kind"] for i in _items(drawn, "notch_radii", "leader")] == ["line", "line"]
    assert [i["kind"] for i in _items(drawn, "notch_radii", "arrow")] == ["polygon"]
    for fillet in ("notch_front_fillet", "notch_back_fillet"):
        assert _items(drawn, f"centre_{fillet}", "centre") == []


def test_a_count_over_radii_of_3_and_3_2_is_refused_with_count_unequal(
    unequal: Built, tmp_path: Path
) -> None:
    result = draw(tmp_path / "drawn", "BRK-0001", unequal, TABLE, defaults=DEFAULTS)
    assert refusal(result) == [
        (
            "drawing.count_unequal",
            "dimension notch_radii: count: its features' radii differ (notch_front_fillet R3, notch_back_fillet "
            "R3.2), so one value can't state them",
        )
    ]


def test_a_count_whose_two_ids_name_one_fillet_face_is_refused_not_read_2x(
    unequal: Built, tmp_path: Path
) -> None:
    """The back fillet is R3.2, but its id carries the front R3 fillet's own valid witness: both ids resolve to the
    one R3 face, which a count must not state twice as 2x R3."""
    features = json.loads(unequal.features.read_text(encoding="utf-8"))
    entry = features["parts"]["BRK-0001"]["features"]
    entry["notch_back_fillet"] = {
        **entry["notch_back_fillet"],
        "locator": entry["notch_front_fillet"]["locator"],
    }
    aliased = tmp_path / "features.json"
    aliased.write_text(json.dumps(features), encoding="utf-8")
    result = draw(tmp_path / "drawn", "BRK-0001", Built(unequal.step, aliased), TABLE, defaults=DEFAULTS)
    assert refusal(result) == [
        (
            "drawing.table_invalid",
            "dimension notch_radii: count: notch_front_fillet and notch_back_fillet name one face of the part's "
            "STEP, so the count would state one round twice",
        )
    ]


def _centre(sheet: Sheet, view: str) -> tuple[Point, float]:
    groove = sheet.features["groove"]
    assert isinstance(groove, AxisFeature)
    shown = sheet.views[view]
    return shown.to_sheet(groove.point), groove.radius * shown.scale


def _lines(sheet: Sheet, owner: str, role: str) -> list[Segment]:
    return [
        p.segment for p in sheet.annotations if isinstance(p, Line) and p.owner == owner and p.role == role
    ]


def test_the_groove_centres_extension_lines_continue_its_centre_mark_not_its_circle(sheet: Sheet) -> None:
    """The groove's centre is 1 mm above the base's top, so a horizontal ray from it meets no groove: the A
    coordinate's extension line from the centre runs along the painted centre line, past the groove's circle where
    the view draws no edge. B's runs down the centre line too."""
    placed = {d.id: d for d in sheet.dimensions}
    marks = _lines(sheet, "centre_groove", "centre")
    for coordinate in ("groove_radius_centre_a", "groove_radius_centre_b"):
        view = placed[coordinate].view
        assert view == "front"
        centre, radius = _centre(sheet, view)
        starts = [s.a for s in _lines(sheet, coordinate, "extension")]
        from_centre = [a for a in starts if abs((a - centre).length() - radius - 1.0) <= 0.1]
        assert len(from_centre) == 1, coordinate
        start = from_centre[0]
        assert any(
            distance_to_segment(centre, m) <= 0.01 and distance_to_segment(start, m) <= 0.01 for m in marks
        )
        rim = centre + (start - centre).unit().scaled(radius)
        if coordinate.endswith("_a"):  # the ray misses the arc: the circle there is imaginary
            assert not on_drawn_circle(rim, centre, radius, sheet.views[view])


@pytest.mark.parametrize("without", ["centre_mark", "rims"])
def test_an_arc_centres_extension_line_without_its_centre_mark_or_the_arcs_rim_is_detached(
    sheet: Sheet, without: str
) -> None:
    """Without the painted centre line the extension leaves the groove's imaginary rim; without the view seeing the
    groove's own rim, nothing shows the arc is the groove's."""
    assert checks.check_extension_lines(sheet) == []
    if without == "centre_mark":
        tampered = _painted(sheet, [p for p in sheet.annotations if p.owner != "centre_groove"])
    else:
        front = sheet.views["front"]
        kept = frozenset(r for r in front.rims if r[0] != "groove")
        tampered = dataclasses.replace(
            sheet, views={**sheet.views, "front": dataclasses.replace(front, rims=kept)}
        )
    assert [(f.code, f.message) for f in checks.check_extension_lines(tampered)] == [
        (
            "extension.detached",
            f"dimension groove_radius_centre_{label}: an extension line does not start at its feature",
        )
        for label in ("a", "b")
    ]


def test_a_straight_segment_on_a_circle_establishes_no_arc_centre(sheet: Sheet) -> None:
    """A view with no arc, only a straight segment from (-0.1, -4) to (0.1, -4), whose ends and middle lie within
    0.01 mm of the circle of radius 4 about (0, 0), doesn't hold an arc of that circle."""
    view = dataclasses.replace(
        sheet.views["front"],
        visible=(Segment(Point(-0.1, -4), Point(0.1, -4)),),
        hidden=(),
        circles=(),
        rims=frozenset(),
    )
    assert not on_view(Point(0, 0), 4.0, view)


def _with_front(sheet: Sheet, **changes: Any) -> Sheet:
    front = sheet.views["front"]
    return dataclasses.replace(sheet, views={**sheet.views, "front": dataclasses.replace(front, **changes)})


def _coordinates_detached(tampered: Sheet) -> None:
    """Both groove coordinates' extension lines are detached, and the reconciliation finds that neither reaches the
    groove: a finding of each coordinate's own, not only the radius leader's."""
    assert [(f.code, f.message) for f in checks.check_extension_lines(tampered)] == [
        (
            "extension.detached",
            f"dimension groove_radius_centre_{label}: an extension line does not start at its feature",
        )
        for label in ("a", "b")
    ]
    coordinates = [
        (f.code, f.message)
        for f in checks.reconcile(tampered)
        if f.message.startswith("dimension groove_radius_centre_")
    ]
    assert coordinates == [
        (
            "drawing.characteristic_missing",
            f"dimension groove_radius_centre_{label}: its painted lines don't reach {plane}, groove",
        )
        for label, plane in (("a", "base_bottom_face"), ("b", "upright_outer_face"))
    ]


def test_another_features_full_circle_on_the_arcs_circle_attaches_neither_centre_coordinate(
    sheet: Sheet,
) -> None:
    """A full circle drawn on the groove's circle in the front view, where the view doesn't see the groove's own rim,
    is another feature's, as a coaxial hole's would be: it says nothing of the groove's arc, so the coordinates'
    extension lines from its centre, with their centre marks, attach to nothing."""
    assert checks.check_extension_lines(sheet) == []
    assert checks.reconcile(sheet) == []
    centre, radius = _centre(sheet, "front")
    front = sheet.views["front"]
    tampered = _with_front(
        sheet,
        circles=(*front.circles, (centre, radius)),
        rims=frozenset(r for r in front.rims if r[0] != "groove"),
    )
    assert on_view(centre, radius, tampered.views["front"])  # the full circle is there
    _coordinates_detached(tampered)


def test_a_rim_tag_with_no_drawn_arc_under_it_attaches_neither_centre_coordinate(sheet: Sheet) -> None:
    """With the groove's visible arc taken out of the front view, its rim tags, centre marks and extension lines
    left, the view draws no rim of the groove: a tag is no drawn rim."""
    centre, radius = _centre(sheet, "front")
    front = sheet.views["front"]

    def on_arc(s: Segment) -> bool:
        middle = (s.a + s.b).scaled(0.5)
        return all(abs((p - centre).length() - radius) <= 0.01 for p in (s.a, s.b, middle))

    assert any(r[0] == "groove" for r in front.rims) and any(on_arc(s) for s in front.visible)
    tampered = _with_front(sheet, visible=tuple(s for s in front.visible if not on_arc(s)))
    assert tampered.views["front"].rims == front.rims
    _coordinates_detached(tampered)


def test_a_rim_tag_is_probed_on_the_arcs_own_step_face_not_on_any_face(sheet: Sheet, brk_0001: Built) -> None:
    """``with_rims`` tags the groove's rim where its own STEP face is: given another fillet's face, or none, the
    groove has no rim in the front view, though a face of the part lies under each tip it had."""
    shape = bd.import_step(str(brk_0001.step))
    groove, other = sheet.features["groove"], sheet.features["notch_front_fillet"]
    assert isinstance(groove, AxisFeature) and isinstance(other, AxisFeature)
    assert groove.face >= 0 and other.face not in {-1, groove.face}
    views = {"front": sheet.views["front"]}

    def tags(face: int) -> set[float]:
        probed = dataclasses.replace(groove, face=face, faces=(face,) if face >= 0 else ())
        rims = detail_draw.with_rims(shape, views, {"groove": probed}, {"groove"})["front"].rims
        return {angle for name, angle in rims if name == "groove"}

    assert tags(groove.face) == {a for n, a in views["front"].rims if n == "groove"} != set()
    assert tags(other.face) == set()
    assert tags(-1) == set()


def test_the_off_axis_arcs_centre_carries_two_coordinates_from_datums_a_and_b(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass"
    dimensions = _dimensions(drawn)
    assert {key: dimensions[key] for key in dimensions if key.startswith("groove")} == {
        "groove_radius": ("R2", ["groove"]),
        "groove_radius_centre_a": ("3", ["base_bottom_face", "groove"]),
        "groove_radius_centre_b": ("14", ["upright_outer_face", "groove"]),
    }
    for coordinate, value in (("groove_radius_centre_a", "3"), ("groove_radius_centre_b", "14")):
        assert _texts(drawn, coordinate) == [value]
        assert len(_items(drawn, coordinate, "extension")) == 2
        assert len(_items(drawn, coordinate, "dimension")) == 1
    assert _items(drawn, "centre_groove", "centre")  # the centre the coordinates end at is marked


@pytest.mark.parametrize(
    ("owner", "value"),
    [("bend_inner_radius", "R3"), ("notch_radii", "2x R3"), ("groove_radius_centre_a", "3")],
)
def test_deleting_a_fillets_dimension_from_the_painted_list_is_characteristic_missing(
    sheet: Sheet, owner: str, value: str
) -> None:
    assert checks.check_sheet(sheet) == []
    tampered = _painted(sheet, [p for p in sheet.annotations if p.owner != owner])
    assert [(f.code, f.message) for f in checks.check_sheet(tampered)] == [
        (
            "drawing.characteristic_missing",
            f"dimension {owner}: the sheet paints no value, not its value {value}",
        )
    ]


def test_a_count_painted_without_its_number_is_characteristic_missing(sheet: Sheet) -> None:
    """The reconciliation counts each instance: R3 on the leader states one fillet, not the two the count lists."""
    uncounted = [
        dataclasses.replace(p, text="R3") if isinstance(p, Text) and p.owner == "notch_radii" else p
        for p in sheet.annotations
    ]
    assert [(f.code, f.message) for f in checks.reconcile(_painted(sheet, uncounted))] == [
        (
            "drawing.characteristic_missing",
            "dimension notch_radii: the sheet paints ['R3'], not its value 2x R3",
        )
    ]


def test_brk_0002_in_cadquery_gives_the_same_values_within_0_005_mm(
    drawn: dict[str, Any], tmp_path: Path
) -> None:
    cadquery = draw(tmp_path, "BRK-0002", BRK_0002, _part("BRK-0002")["drawing"], defaults=DEFAULTS)
    assert cadquery["coverage"]["status"] == "pass"
    ours, theirs = (
        {d["id"]: d for d in result["output"]["values"]["annotations"]["dimensions"]}
        for result in (drawn, cadquery)
    )
    assert sorted(theirs) == sorted(ours)
    for key, dimension in ours.items():
        assert theirs[key]["text"] == dimension["text"]
        assert abs(theirs[key]["value_mm"] - dimension["value_mm"]) <= 0.005


@pytest.mark.parametrize("pn", ["BRK-0001", "BRK-0002"])
def test_a_sheet_is_byte_identical_across_two_runs(pn: str, brk_0001: Built, tmp_path: Path) -> None:
    built = brk_0001 if pn == "BRK-0001" else BRK_0002
    first, second = (
        draw(tmp_path / run, pn, built, _part(pn)["drawing"], defaults=DEFAULTS)
        for run in ("first", "second")
    )
    assert first["coverage"]["status"] == "pass"
    assert json.dumps(first, ensure_ascii=False).encode() == json.dumps(second, ensure_ascii=False).encode()


# --- what the table may ask for -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "findings"),
    [
        (
            {"id": "notch_radii", "features": ["notch_front_fillet"]},
            [
                (
                    "drawing.unsupported",
                    "dimension notch_radii: count: the sheet counts the equal radii of two or more features only",
                ),
            ],
        ),
        (
            {"id": "notch_radii", "count": None},
            [
                (
                    "drawing.unsupported",
                    "dimension notch_radii: the sheet doesn't measure radius on these features",
                )
            ],
        ),
        (
            {"id": "hole_diameter", "count": True},
            [
                (
                    "drawing.unsupported",
                    "dimension hole_diameter: count: the sheet counts the equal radii of two or more features only",
                )
            ],
        ),
        (
            {"id": "groove_radius", "centre": ["A", "C"]},
            [
                (
                    "drawing.unsupported",
                    "dimension groove_radius: centre: datum C's plane isn't parallel to groove's axis, so it gives the centre no coordinate",
                )
            ],
        ),
        (
            {"id": "groove_radius", "centre": ["A", "D"]},
            [
                (
                    "drawing.tolerance_invalid",
                    "dimension groove_radius: centre: datum D is not in datum_features",
                )
            ],
        ),
        (
            {"id": "notch_radii", "centre": ["A", "B"]},
            [
                (
                    "drawing.unsupported",
                    "dimension notch_radii: centre: the sheet locates the arc centre of a radius of one feature only",
                )
            ],
        ),
    ],
)
def test_a_count_or_centre_the_sheet_cant_honour_is_refused(
    brk_0001: Built, changes: dict[str, Any], findings: list[tuple[str, str]]
) -> None:
    assert _refused(brk_0001, _with_dimension(changes.pop("id"), **changes)) == findings


def test_a_centre_from_two_parallel_datum_planes_is_refused(brk_0001: Built) -> None:
    """Two datums whose planes are parallel give the centre one coordinate twice, never a location."""
    table = _with_dimension("groove_radius", centre=["A", "D"])
    table["datum_features"] = {**TABLE["datum_features"], "D": {"feature": "base_top_face", "role": "plane"}}
    assert _refused(brk_0001, table) == [
        (
            "drawing.unsupported",
            "dimension groove_radius: centre: datums A and D are parallel planes, so they don't fix the centre",
        )
    ]


def test_the_end_face_s_rear_half_behind_its_coplanar_front_half_gives_no_length_in_the_front_view(
    brk_0001: Built, tmp_path: Path
) -> None:
    """The notch splits the base's end face into two coplanar halves, one behind the other in the front view, their
    corners projecting alike. ``base_end_face`` names the front half, whose edge the front view draws, so the front
    view alone holds ``length``. Named by its witness on the rear half instead, the end face's corners lie behind the
    front half, which touches the plane ahead of them with no volume: that coincident contact is no proof the stroke
    is the rear half's, so the front view draws no edge of it and places no ``length`` (PR #1537 delta review 2,
    P0)."""
    table = {
        key: value
        for key, value in TABLE.items()
        if key not in {"geometric_tolerances", "features", "datum_features"}
    } | {
        "views": [view for view in TABLE["views"] if view["id"] == "front"],
        "dimensions": [d for d in TABLE["dimensions"] if d["id"] == "length"],
    }
    assert checks.check_sheet(_compose(brk_0001, table)) == []
    features = json.loads(brk_0001.features.read_text(encoding="utf-8"))
    end = features["parts"]["BRK-0001"]["features"]["base_end_face"]["locator"]["patches"][0]
    assert end["point_mm"][1] < 0  # the front half
    end["point_mm"][1] = -end["point_mm"][1]
    rear = tmp_path / "features.json"
    rear.write_text(json.dumps(features), encoding="utf-8")
    with pytest.raises(DrawingRefused) as refused:
        _compose(Built(brk_0001.step, rear), table)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        ("drawing.layout_unplaced", "dimension length: no placement on its views passes the overlap lint")
    ]
