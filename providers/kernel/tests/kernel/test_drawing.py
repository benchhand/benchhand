# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part sheets in the kernel provider (design-v8.7 §10 Part sheets, §14 M4.11; bead bhn-hdcaj.11): ``draw_sheet``
on kernel-build123d, driven over the protocol against the real provider for the sheet it returns, and in process on
the same STEP for the checks, whose negative cases change the painted primitives.

``bracket-sheet`` (``tests/fixtures/bracket-sheet``) is the drawing spike's study L-bracket as a project. BRK-0001 is
built here, through the provider, with its ``features.json``; BRK-0002, the same solid in CadQuery, is the committed
STEP and ``features.json`` of ``fixtures/bracket-sheet-cq``, which ``test_drawing_cadquery.py`` holds to a fresh
CadQuery build.

Ported, as behaviour, from the spike's tests (``research/drawing-layer/tests/``): the extension-line, frame-attachment,
overlap and title-block cases. The spike's APPROVED-sheet cases aren't ported, because a sheet in a build never reads
APPROVED (ADR-0029 as amended, C-59); its layout-hint cases go with the hints. Each test here starts from one built
part and one drawn sheet, which the module builds once; the provider takes a few seconds, so these run in the kernel
suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import os
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from benchhand_kernel import adapters
from provider_driver import provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip(
        "draw_sheet is kernel-build123d's; test_drawing_cadquery.py holds kernel-cadquery's answer",
        allow_module_level=True,
    )

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Box, Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.plan import VISIBLE_MM  # noqa: E402
from benchhand_kernel.drawing.primitives import FeaturePoint, Line, Rect, Tag, Text, line  # noqa: E402
from benchhand_kernel.drawing.resolved import PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "bracket-sheet"
CQ = Path(__file__).resolve().parents[1] / "fixtures" / "bracket-sheet-cq"
DATE, REVISION = "2026-12-23", "v0.1.0"
TITLE = {
    "title": "L-bracket 2 mm",
    "material": "PETG",
    "finish": "As printed; deburred",
    "revision": REVISION,
    "date": DATE,
}


def _table(pn: str) -> dict[str, Any]:
    return tomllib.loads((PROJECT / "parts" / pn / "part.toml").read_text(encoding="utf-8"))["drawing"]


DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]


def _ref(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@dataclasses.dataclass(frozen=True)
class Built:
    step: Path
    features: Path


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    """BRK-0001 built by kernel-build123d, with its features.json."""
    base = tmp_path_factory.mktemp("brk-0001")
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PROJECT / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")
    with provider(project, scratch) as host:
        request = part(project, out, "BRK-0001", source)
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("BRK-0001", "pass")]
    folder = out / "parts" / "BRK-0001"
    return Built(folder / "part.step", folder / "features.json")


BRK_0002 = Built(CQ / "BRK-0002.step", CQ / "features.json")


def draw(
    tmp_path: Path, pn: str, built: Built, drawing: dict[str, Any] | None = None, title: dict | None = None
):
    """One draw_sheet request through kernel-build123d, and its result."""
    (tmp_path / "project").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    request = {
        "operation": "draw_sheet",
        "pn": pn,
        "step": _ref(built.step),
        "features": _ref(built.features),
        "drawing": drawing if drawing is not None else _table(pn),
        "defaults": DEFAULTS,
        "title_block": title if title is not None else TITLE,
    }
    with provider(tmp_path / "project", tmp_path / "tmp") as host:
        return host.inspect(tmp_path / "out", request).result


def compose_sheet(pn: str, built: Built, drawing: dict[str, Any] | None = None) -> Sheet:
    """The sheet composed in process, before its checks run, from the same STEP and features."""
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"][pn]["features"]
    shape = bd.import_step(str(built.step))
    title = Title(pn, TITLE["title"], TITLE["material"], TITLE["finish"], REVISION, DATE)
    record = ProjectPartDrawing.model_validate(drawing if drawing is not None else _table(pn))
    return compose(shape, entry, record, ProjectProductDrawing.model_validate(DEFAULTS), title)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(tmp_path_factory.mktemp("drawn"), "BRK-0001", brk_0001)


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return compose_sheet("BRK-0001", brk_0001)


def _findings(result: dict[str, Any]) -> list[tuple[str, str]]:
    return [(f["code"], f["message"]) for f in result["output"]["values"]["findings"]]


def _texts(painted: list[dict[str, Any]], owner: str) -> list[str]:
    return [
        i["text"] for i in painted if i["kind"] == "text" and i["role"] == "value" and i["owner"] == owner
    ]


# --- the sheet ----------------------------------------------------------------------------------------------------


def test_brk_0001_draws_the_spike_s_sheet_with_no_layout_hints(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass"
    values = drawn["output"]["values"]
    painted, model = values["sheet"], values["annotations"]
    assert [(v["id"], v["beside"]) for v in painted["views"]] == [
        ("front", "principal"),
        ("top", "below"),
        ("right", "left"),
    ]
    assert (painted["scale"], painted["projection"], painted["page"]["size"]) == ("2:1", "first_angle", "A3")
    assert {d["id"]: (d["text"], d["basic"]) for d in model["dimensions"]} == {
        "length": ("40", False),
        "height": ("30", False),
        "base_thickness": ("2", False),
        "upright_thickness": ("2", False),
        "width": ("20", False),
        "hole_diameter": ("\u23006", False),
        "hole_location_x": ("25", True),
        "hole_location_y": ("10", True),
    }
    assert [
        (f["id"], f["characteristic"], f["feature"], f["zone"], f["datums"]) for f in model["frames"]
    ] == [
        ("hole_position", "position", "hole", "\u23000.1", ["A", "B", "C"]),
        ("datum_a_flatness", "flatness", "base_bottom_face", "0.05", []),
    ]
    assert [(d["label"], d["feature"]) for d in model["datums"]] == [
        ("A", "base_bottom_face"),
        ("B", "upright_outer_face"),
        ("C", "front_face"),
    ]
    items = painted["items"]
    assert {
        owner: _texts(items, owner) for owner in ("length", "hole_diameter", "hole_position", "texture")
    } == {
        "length": ["40"],
        "hole_diameter": ["\u23006"],
        "hole_position": ["\u23000.1", "A", "B", "C"],
        "texture": ["Ra 3.2"],
    }
    assert {i["owner"] for i in items if i["role"] == "basic"} == {"hole_location_x", "hole_location_y"}
    assert {i["owner"] for i in items if i["kind"] == "rect" and i["role"] == "frame"} == {
        "hole_position",
        "datum_a_flatness",
        "datum_A",
        "datum_B",
        "datum_C",
    }
    assert [i["text"] for i in items if i["role"] == "note"] == [
        "1. Dimensions in mm.",
        "2. Inside bend radius R2, outside R4.",
        "3. Remove burrs; edges per ISO 13715.",
    ]


def test_the_position_frame_sits_beneath_the_hole_diameter(drawn: dict[str, Any]) -> None:
    items = drawn["output"]["values"]["sheet"]["items"]
    frame = next(
        i["box"]
        for i in items
        if i["kind"] == "rect" and i["role"] == "frame" and i["owner"] == "hole_position"
    )
    value = next(i["box"] for i in items if i["kind"] == "text" and i["owner"] == "hole_diameter")
    assert (round(frame["y0"] - value["y1"], 4), frame["x0"] == value["x0"]) == (0.5, True)


def test_a4_cant_hold_the_sheet_so_it_is_drawn_on_a3_and_an_a4_only_sheet_is_too_small(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = _table("BRK-0001")
    assert table["sheet"]["sizes"] == ["A4", "A3"]
    table["sheet"]["sizes"] = ["A4"]
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "fail"
    [(code, message)] = _findings(result)
    assert code == "drawing.sheet_too_small"
    assert message.startswith("no sheet of A4 holds the views and annotations (")


def test_the_sheet_is_drawn_on_the_build123d_0_14_lock(drawn: dict[str, Any]) -> None:
    """C-26: M3.19's lock, build123d 0.14.0, is what draws the sheet."""
    assert drawn["output"]["kernel"] == {"name": "build123d", "version": "0.14.0"}


def test_every_extension_line_has_a_1_mm_gap_and_a_2_mm_overshoot(sheet: Sheet) -> None:
    measured = set()
    for dimension in sheet.dimensions:
        if dimension.dimension_line is None:
            continue
        level = dimension.dimension_line.segment.a
        for fp, extension in zip(dimension.feature_points, dimension.extension_lines, strict=True):
            u = (extension.segment.b - extension.segment.a).unit()
            gap = (
                (extension.segment.a - fp.point).x * u.x
                + (extension.segment.a - fp.point).y * u.y
                - fp.radius
            )
            over = (extension.segment.b - level).x * u.x + (extension.segment.b - level).y * u.y
            assert abs(gap - 1.0) <= 0.1 and abs(over - 2.0) <= 0.1
            measured.add((dimension.id, f"{gap:.3f}", f"{over:.3f}"))
    names = (
        "length",
        "height",
        "base_thickness",
        "upright_thickness",
        "width",
        "hole_location_x",
        "hole_location_y",
    )
    assert measured == {(name, "1.000", "2.000") for name in names}
    assert checks.check_sheet(sheet) == []


def _points(view) -> list[Point]:
    return [p for s in view.visible + view.hidden for p in (s.a, s.b)]


def _apart(first, second) -> float:
    """How far a sampled point of one view's edges lies from the other's, at most."""
    edges = second.visible + second.hidden
    return max(
        min(distance_to_segment(p - first.origin + second.origin, s) for s in edges) for p in _points(first)
    )


def test_brk_0002_s_views_and_dimension_values_equal_brk_0001_s(sheet: Sheet, tmp_path: Path) -> None:
    """The CadQuery bracket's AP242, read by build123d, gives the same sheet within 0.005 mm: each view's edges lie on
    the other's both ways, relative to each view's model origin, and each measured value is the same."""
    other = compose_sheet("BRK-0002", BRK_0002)
    assert list(other.views) == list(sheet.views)
    for name, view in sheet.views.items():
        assert max(_apart(view, other.views[name]), _apart(other.views[name], view)) <= 0.005, name
    assert {d.id: round(d.value, 3) for d in other.model.dimensions} == {
        d.id: round(d.value, 3) for d in sheet.model.dimensions
    }
    assert all(
        abs(a.value - b.value) <= 0.005
        for a, b in zip(sheet.model.dimensions, other.model.dimensions, strict=True)
    )
    assert draw(tmp_path, "BRK-0002", BRK_0002)["coverage"]["status"] == "pass"


def test_the_title_block_reads_draft_not_approved_the_version_and_benchhand(drawn: dict[str, Any]) -> None:
    fields = {f["key"]: f["value"] for f in drawn["output"]["values"]["sheet"]["fields"]}
    items = drawn["output"]["values"]["sheet"]["items"]
    painted = {
        i["owner"]: i["text"]
        for i in items
        if i["kind"] == "text" and i["role"] == "value" and i["owner"] in fields
    }
    expected = {
        "document_status": "DRAFT",
        "approval_person": "NOT APPROVED",
        "revision": REVISION,
        "date_of_issue": DATE,
        "creator": "benchhand",
        "legal_owner": "",
        "identification_number": "BRK-0001",
    }
    assert {key: fields[key] for key in expected} == expected
    assert {key: painted[key] for key in expected} == expected


# --- the checks' negative cases, each made by changing the painted primitives --------------------------------------


def _with_extension(sheet: Sheet, dimension_id: str, index: int, segment: Segment) -> Sheet:
    tampered = copy.copy(sheet)
    dimensions = []
    for dimension in sheet.dimensions:
        if dimension.id == dimension_id:
            lines = list(dimension.extension_lines)
            lines[index] = dataclasses.replace(lines[index], segment=segment)
            dimension = dataclasses.replace(dimension, extension_lines=tuple(lines))
        dimensions.append(dimension)
    tampered.dimensions = dimensions
    return tampered


def _dimension(sheet: Sheet, dimension_id: str):
    return next(d for d in sheet.dimensions if d.id == dimension_id)


def test_a_stub_that_ends_short_of_the_dimension_line_is_refused(sheet: Sheet) -> None:
    length = _dimension(sheet, "length")
    start = length.extension_lines[1].segment.a
    stub = Segment(start, start + Point(0, -5.0))  # 5 mm long, whatever the dimension line's distance
    findings = checks.check_extension_lines(_with_extension(sheet, "length", 1, stub))
    assert [f.code for f in findings] == ["extension.overshoot"]
    assert findings[0].message.startswith(
        "dimension length: the extension line passes the dimension line by -"
    )


def test_an_extension_line_on_the_part_outline_is_refused(sheet: Sheet) -> None:
    """The 30's lower extension line drawn inward, along the base's bottom edge."""
    height = _dimension(sheet, "height")
    fp = height.feature_points[0].point
    side = (height.extension_lines[0].segment.b - height.extension_lines[0].segment.a).unit()
    inward = Segment(fp - side.scaled(1.0), fp - side.scaled(40.0))
    findings = checks.check_extension_lines(_with_extension(sheet, "height", 0, inward))
    assert "extension.on_outline" in {f.code for f in findings}
    assert "dimension height: an extension line lies on the part outline" in {f.message for f in findings}


def test_an_extension_line_that_misses_the_finite_dimension_line_is_refused(sheet: Sheet) -> None:
    """The dimension runs (0,0)-(5,0). The witness from the feature at (10,10), drawn (10,9)-(10,-2), has the 1 mm
    gap and the 2 mm overshoot against the dimension line's supporting line, but never meets the dimension line."""
    view = dataclasses.replace(sheet.views["front"], visible=(Segment(Point(0, 10), Point(10, 10)),))
    length = _dimension(sheet, "length")
    assert length.dimension_line is not None
    good = Segment(Point(0, 9), Point(0, -2))
    dimension = dataclasses.replace(
        length,
        id="witness",
        view="front",
        feature_points=(FeaturePoint(Point(0, 10), 0.0), FeaturePoint(Point(10, 10), 0.0)),
        extension_lines=tuple(
            dataclasses.replace(length.extension_lines[0], segment=s)
            for s in (good, Segment(Point(10, 9), Point(10, -2)))
        ),
        dimension_line=dataclasses.replace(length.dimension_line, segment=Segment(Point(0, 0), Point(5, 0))),
    )
    tampered = copy.copy(sheet)
    tampered.views = {"front": view}
    tampered.dimensions = [dimension]
    assert [(f.code, f.message) for f in checks.check_extension_lines(tampered)] == [
        ("extension.off_dimension", "dimension witness: an extension line misses the dimension line"),
    ]


def _painted(sheet: Sheet, annotations: list) -> Sheet:
    tampered = copy.copy(sheet)
    tampered.annotations = annotations
    return tampered


def _moved(p, by: Point):
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    if isinstance(p, (Rect, Text)):
        box = p.box
        return dataclasses.replace(p, box=Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y))
    return p


def test_a_frame_on_its_own_leader_into_the_hole_centre_is_refused(sheet: Sheet) -> None:
    centre = sheet.views["top"].circles[0][0]
    position = next(f for f in sheet.frames if f.id == "hole_position")
    leader = line(Point(position.box.x0, position.box.y1), centre, 0.25, Tag("leader", "hole_position"))
    tampered = _painted(sheet, [*sheet.annotations, leader])
    tampered.frames = [
        dataclasses.replace(f, attached_to=None, leader=leader) if f.id == "hole_position" else f
        for f in sheet.frames
    ]
    assert [(f.code, f.message) for f in checks.check_frame_attachment(tampered)] == [
        (
            "frame.detached",
            "tolerance hole_position: a frame on a feature of size goes with that feature's size dimension",
        ),
    ]


def test_a_frame_painted_away_from_its_size_dimension_is_detached(sheet: Sheet) -> None:
    away = Point(20, -30)
    painted = [_moved(p, away) if p.owner == "hole_position" else p for p in sheet.annotations]
    assert [f.message for f in checks.check_frame_attachment(_painted(sheet, painted))] == [
        "tolerance hole_position: the frame is not directly beneath hole_diameter's value",
        "tolerance hole_position: hole_diameter's leader does not run beneath the frame",
    ]


def test_a_size_dimension_painted_without_its_shoulder_is_detached(sheet: Sheet) -> None:
    size = _dimension(sheet, "hole_diameter")
    assert size.shoulder is not None
    shoulder = next(
        p for p in sheet.annotations if isinstance(p, Line) and p.segment == size.shoulder.segment
    )
    findings = checks.check_frame_attachment(_painted(sheet, [p for p in sheet.annotations if p != shoulder]))
    assert [(f.code, f.message) for f in findings] == [
        ("frame.detached", "tolerance hole_position: hole_diameter's leader does not run beneath the frame"),
    ]


def test_an_outline_whose_stroke_paints_into_a_frame_is_an_overlap(sheet: Sheet) -> None:
    """A 0.50 mm outline whose centreline sits 0.10 mm outside a 0.35 mm frame: the strokes overlap on paper."""
    frame = next(
        p for p in sheet.annotations if isinstance(p, Rect) and p.role == "frame" and p.owner == "datum_C"
    )
    assert (frame.width, VISIBLE_MM) == (0.35, 0.5)
    below = frame.box.y1 + 0.10
    outline = Segment(Point(frame.box.x0, below), Point(frame.box.x1, below))
    tampered = copy.copy(sheet)
    top = sheet.views["top"]
    tampered.views = {**sheet.views, "top": dataclasses.replace(top, visible=(*top.visible, outline))}
    assert [(f.code, f.message) for f in checks.lint_overlaps(tampered)] == [
        ("overlap.geometry", "frame of datum_C lies over the view geometry"),
    ]


def test_a_position_frame_without_its_basic_location_dimensions_is_refused(brk_0001: Built) -> None:
    table = _table("BRK-0001")
    table["dimensions"] = [
        d for d in table["dimensions"] if d["id"] not in {"hole_location_x", "hole_location_y"}
    ]
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001, table)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (
            "frame.location_undefined",
            "tolerance hole_position: basic dimensions from its datums do not fully define hole's theoretically "
            "exact location",
        ),
    ]


def _with_painted(sheet: Sheet, key: str, value: str) -> Sheet:
    """The sheet with the title block's painted ``key`` value changed and its side records left as they were."""
    tampered = copy.copy(sheet)
    tampered.furniture = [
        dataclasses.replace(p, text=value)
        if isinstance(p, Text) and p.role == "value" and p.owner == key
        else p
        for p in sheet.furniture
    ]
    return tampered


def test_a_placeholder_field_is_refused(sheet: Sheet) -> None:
    for value in ("TBD", "", "MECHANICAL PROJECT", "REVIEW: material", "n/a"):
        findings = checks.check_title(_with_painted(sheet, "material", value))
        assert [(f.code, f.message) for f in findings] == [
            ("title.placeholder", f"material reads {value!r}, a placeholder")
        ], value


def test_a_field_that_claims_approval_is_unbacked_and_the_required_not_approved_is_not(sheet: Sheet) -> None:
    """C-59: the check refuses a claim of approval, not the word inside the required disclaimer."""
    assert checks.check_title(sheet) == []
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "document_status", "APPROVED"))
    ] == [
        ("title.unbacked", "document_status reads 'APPROVED'; a sheet in a build reads 'DRAFT'"),
    ]
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "approval_person", "A. Owner"))
    ] == [
        ("title.unbacked", "approval_person reads 'A. Owner'; a sheet in a build reads 'NOT APPROVED'"),
    ]
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "title", "L-bracket, approved"))
    ] == [
        ("title.unbacked", "title reads 'L-bracket, approved': a sheet in a build claims no approval"),
    ]
    assert checks.check_title(_with_painted(sheet, "title", "L-bracket, NOT APPROVED")) == []


# --- reconciliation [C-21] ----------------------------------------------------------------------------------------


def test_a_drawing_dimension_deleted_from_the_painted_list_is_missing(sheet: Sheet) -> None:
    painted = _painted(sheet, [p for p in sheet.annotations if p.owner != "length"])
    assert [(f.code, f.message) for f in checks.reconcile(painted)] == [
        ("drawing.characteristic_missing", "dimension length: the sheet paints no value, not its value 40"),
    ]
    assert checks.reconcile(sheet) == []


def test_a_tolerance_dropped_from_the_painted_list_is_missing(sheet: Sheet) -> None:
    painted = _painted(sheet, [p for p in sheet.annotations if p.owner != "hole_position"])
    assert [(f.code, f.message) for f in checks.reconcile(painted)] == [
        (
            "drawing.characteristic_missing",
            "tolerance hole_position: the sheet paints no frame reading \u23000.1 | A | B | C",
        ),
    ]


def test_a_tolerance_moved_to_another_feature_is_missing(sheet: Sheet) -> None:
    """The flatness frame's leader repainted to end on the base's top face, beside its own target."""
    flatness = next(f for f in sheet.frames if f.id == "datum_a_flatness")
    view = sheet.views[flatness.view]
    top_face = sheet.features["base_top_face"]
    assert isinstance(top_face, PlaneFeature)
    ends = sorted((view.to_sheet(v) for v in top_face.vertices), key=lambda p: (p.x, p.y))
    target = (ends[0] + ends[-1]).scaled(0.5)
    moved = [
        dataclasses.replace(p, segment=Segment(p.segment.a, target))
        if isinstance(p, Line) and p.role == "leader" and p.owner == "datum_a_flatness"
        else p
        for p in sheet.annotations
    ]
    assert [(f.code, f.message) for f in checks.reconcile(_painted(sheet, moved))] == [
        (
            "drawing.characteristic_missing",
            "tolerance datum_a_flatness: its painted frame isn't on base_bottom_face",
        ),
    ]


# --- refusals before layout ---------------------------------------------------------------------------------------


def test_an_id_that_features_json_lacks_is_feature_unknown(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    table["dimensions"].append({"id": "slot_width", "operation": "diameter", "features": ["slot"]})
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "fail"
    assert _findings(result) == [
        ("drawing.feature_unknown", "feature slot: features.json names no such feature of the part")
    ]


def test_a_datum_on_the_flatness_frame_is_refused_before_layout(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    for tolerance in table["geometric_tolerances"]:
        if tolerance["id"] == "datum_a_flatness":
            tolerance["datum_frame"] = ["B"]
    assert _findings(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        (
            "drawing.tolerance_invalid",
            "tolerance datum_a_flatness: flatness is a form tolerance and takes no datum",
        ),
    ]
