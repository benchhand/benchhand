# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print plates of ``kernel/export`` (design-v8.8 §14 M6.6a; provider/protocol 2.29.0). Each case runs in the
provider's environment (``task kernel-test -- build123d``): the provider exports two real parts' print 3MFs, then a
plate of both, and lib3mf reads the plate back.

A plate's 3MF holds each part's own 3MF mesh, placed by an item transform whose turn is the part's rotation and
whose shift sets the turned part's low corner where the layout put it, on the bed; its STEP holds both solids; both
read back as a pass, and one layout gives the same bytes twice. A layout that puts a part past the bed or two parts
on one another, and a plate changed in one way after it was written, fail the readback by the field they break,
naming the part."""

from __future__ import annotations

import hashlib
import os
import re
import zipfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import plate_readback, rotation, step, threemf
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from provider_driver import provider

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d":
    pytest.skip("lib3mf and trimesh are in the build123d lock only", allow_module_level=True)

TALL, FLAT = "TST-0001", "TST-0002"
TURNED = {"axis": [1, 0, 0], "deg": 90}
"""The tall box, 10 by 20 by 30 mm, lies 10 by 30 by 20 mm on the bed once turned 90° about X."""
BED = [100.0, 100.0]
AT = {TALL: [5.0, 5.0], FLAT: [20.0, 5.0]}
SIZES = {TALL: (10.0, 20.0, 30.0), FLAT: (40.0, 40.0, 5.0)}
PARTS = [{"pn": TALL, "rotation": TURNED}, {"pn": FLAT}]
ORIGIN = (-3.0, 7.0, 1.0)
BOXES = {pn: (ORIGIN, size) for pn, size in SIZES.items()}
"""Each part's box: its low corner in the part's own model space and its size."""


def _geometry(base: Path, boxes: dict[str, Any] = BOXES) -> list[dict[str, Any]]:
    snapshot = base / "snapshot"
    snapshot.mkdir(parents=True)
    found = []
    for pn, (origin, size) in boxes.items():
        path = snapshot / f"{pn}.step"
        step.write_step(BRepPrimAPI_MakeBox(gp_Pnt(*origin), *size).Shape(), pn, path)
        (snapshot / f"{pn}.glb").write_bytes(b"glTF")
        found.append(
            {
                "pn": pn,
                "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                "glb": {"path": str(snapshot / f"{pn}.glb"), "sha256": hashlib.sha256(b"glTF").hexdigest()},
                "source": "built",
            }
        )
    return found


def _plate_request(
    geometry: list[dict[str, Any]],
    prints: dict[str, Path],
    out: Path,
    at: dict[str, list[float]],
    copies: tuple[tuple[str, list[float]], ...] = (),
) -> dict[str, Any]:
    items = [
        {
            "pn": pn,
            "print": {"path": str(prints[pn]), "sha256": hashlib.sha256(prints[pn].read_bytes()).hexdigest()},
            "at_mm": spot,
        }
        for pn, spot in [*at.items(), *copies]
    ]
    outputs = [{"format": fmt, "path": str(out / "exports" / f"tst-1.{fmt}")} for fmt in ("3mf", "step")]
    plate = {"name": "tst-1", "bed_mm": BED, "material": "PETG", "items": items, "outputs": outputs}
    parts = [each for each in PARTS if each["pn"] in at]
    return {"geometry": geometry, "parts": parts, "formats": [], "outputs": [], "plates": [plate]}


def plated(
    base: Path,
    at: dict[str, list[float]] = AT,
    boxes: dict[str, Any] = BOXES,
    copies: tuple[tuple[str, list[float]], ...] = (),
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """The provider's result of a plate of both parts laid out at ``at``, and of each further copy ``copies`` names
    at its spot, from each part's own print 3MF exported first, and the bytes of each part's 3MF and of the plate's
    files by role."""
    (base / "project").mkdir(parents=True)
    (base / "tmp").mkdir()
    for folder in ("parts", "plate"):
        (base / folder / "exports").mkdir(parents=True)
    geometry = _geometry(base, boxes)
    prints = {pn: base / "parts" / "exports" / f"{pn}.3mf" for pn in boxes}
    parts = {
        "geometry": geometry,
        "parts": [each for each in PARTS if each["pn"] in boxes],
        "formats": ["3mf"],
        "outputs": [{"pn": pn, "format": "3mf", "path": str(path)} for pn, path in prints.items()],
    }
    with provider(base, base / "tmp") as host:
        assert host.export(base / "parts", parts).result["coverage"]["status"] == "pass"
        result = host.export(
            base / "plate", _plate_request(geometry, prints, base / "plate", at, copies)
        ).result
    written = {pn: path.read_bytes() for pn, path in prints.items()}
    for fmt in ("3mf", "step"):
        path = base / "plate" / "exports" / f"tst-1.{fmt}"
        if path.exists():
            written[fmt] = path.read_bytes()
    return result, written


@pytest.fixture(scope="module")
def laid_out(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], dict[str, bytes]]:
    return plated(tmp_path_factory.mktemp("plate"))


def _placed(vertices: list[Any], transform: str | None) -> list[tuple[float, float, float]]:
    numbers = [float(each) for each in (transform or "").split()]
    turn = (
        (numbers[0], numbers[3], numbers[6]),
        (numbers[1], numbers[4], numbers[7]),
        (numbers[2], numbers[5], numbers[8]),
    )
    return [(x + numbers[9], y + numbers[10], z + numbers[11]) for x, y, z in rotation.turn(vertices, turn)]


def test_each_plate_item_is_its_part_s_3mf_under_the_item_s_transform_inside_the_bed_and_reads_back_as_a_pass(
    laid_out: tuple[dict[str, Any], dict[str, bytes]],
) -> None:
    result, written = laid_out
    (row,) = result["output"]["plates"]
    assert row["readback"] == {"status": "pass", "failures": []}
    assert {each["format"]: each["sha256"] for each in row["files"]} == {
        fmt: hashlib.sha256(written[fmt]).hexdigest() for fmt in ("3mf", "step")
    }
    plate = threemf.read(written["3mf"])
    assert [each.name for each in plate.objects] == [TALL, FLAT]
    for pn, item, placed in zip(SIZES, plate.build, plate.objects, strict=True):
        (own,) = threemf.read(written[pn]).objects
        assert (placed.vertices, placed.triangles) == (own.vertices, own.triangles)
        corners = _placed(placed.vertices, item.transform)
        low = tuple(round(min(each[axis] for each in corners), 6) for axis in range(3))
        high = tuple(round(max(each[axis] for each in corners), 6) for axis in range(3))
        assert low == (AT[pn][0], AT[pn][1], 0.0)
        assert all(0 <= high[axis] <= BED[axis] for axis in (0, 1))
    assert {TALL: _placed_size(plate, 0), FLAT: _placed_size(plate, 1)} == {
        TALL: (10.0, 30.0, 20.0),
        FLAT: (40.0, 40.0, 5.0),
    }


def _placed_size(plate: threemf.Model, index: int) -> tuple[float, ...]:
    corners = _placed(plate.objects[index].vertices, plate.build[index].transform)
    return tuple(
        round(max(each[axis] for each in corners) - min(each[axis] for each in corners), 6)
        for axis in range(3)
    )


def test_the_plate_s_step_holds_both_parts_solids_on_the_bed(
    laid_out: tuple[dict[str, Any], dict[str, bytes]], tmp_path: Path
) -> None:
    _, written = laid_out
    path = tmp_path / "tst-1.step"
    path.write_bytes(written["step"])
    read = step.read_step(path)
    assert (read.name, read.solids) == ("tst-1", 2)
    low, high = read.bounds_mm
    assert [round(each, 3) for each in low] == [5.0, 5.0, 0.0]
    assert [round(each, 3) for each in high] == [60.0, 45.0, 20.0]


def test_one_layout_gives_the_same_plate_bytes_twice(
    laid_out: tuple[dict[str, Any], dict[str, bytes]], tmp_path: Path
) -> None:
    _, again = plated(tmp_path)
    _, written = laid_out
    assert (again["3mf"], again["step"]) == (written["3mf"], written["step"])


def test_a_part_the_request_lays_out_twice_is_two_build_items_of_it_and_reads_back_as_a_pass(
    tmp_path: Path,
) -> None:
    """bhn-tbmso: the exporter refused a plates request that repeats a part's item, the copies a BOM counts, so a
    part needed twice had no plate. Each item is a build item of its own, the part defined once in the request."""
    result, written = plated(tmp_path, copies=((FLAT, [20.0, 50.0]),))

    (row,) = result["output"]["plates"]
    assert row["readback"] == {"status": "pass", "failures": []}
    plate = threemf.read(written["3mf"])
    named = {each.id: each.name for each in plate.objects}
    assert [named[item.objectid] for item in plate.build] == [TALL, FLAT, FLAT]
    path = tmp_path / "tst-1.step"
    path.write_bytes(written["step"])
    assert step.read_step(path).solids == 3


def test_a_layout_that_puts_a_part_past_the_bed_fails_the_readback_naming_it(tmp_path: Path) -> None:
    result, _ = plated(tmp_path, {TALL: [5.0, 5.0], FLAT: [70.0, 5.0]})
    (row,) = result["output"]["plates"]
    assert row["readback"]["status"] == "fail"
    assert [(each["field"], each.get("pn")) for each in row["readback"]["failures"]] == [
        ("plate.bed", FLAT),
        ("plate.step", None),
    ]


def test_a_layout_that_puts_two_parts_on_one_another_fails_the_readback_naming_both(tmp_path: Path) -> None:
    result, _ = plated(tmp_path, {TALL: [5.0, 5.0], FLAT: [5.0, 5.0]})
    (row,) = result["output"]["plates"]
    assert row["readback"]["status"] == "fail"
    (failure,) = row["readback"]["failures"]
    assert (failure["field"], failure["pn"]) == ("plate.overlap", FLAT)
    assert TALL in failure["message"]


def _model_edited(package: bytes, edit: Callable[[str], str]) -> bytes:
    with zipfile.ZipFile(BytesIO(package)) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in entries.items():
            text = edit(data.decode()) if name == threemf.MODEL_PART else data.decode()
            archive.writestr(name, text.encode())
    return out.getvalue()


def _second_transform(edit: Callable[[list[str]], list[str]]) -> Callable[[str], str]:
    def change(text: str) -> str:
        found = list(re.finditer(r'transform="([^"]*)"', text))[1]
        numbers = edit(found.group(1).split())
        return text[: found.start(1)] + " ".join(numbers) + text[found.end(1) :]

    return change


def _moved_off(numbers: list[str]) -> list[str]:
    return [*numbers[:9], f"{float(numbers[9]) + 80:.6f}", *numbers[10:]]


def _moved_along(numbers: list[str]) -> list[str]:
    """FLAT 20 mm further along X: still on the bed and clear of TALL, but not where the request put it."""
    return [*numbers[:9], f"{float(numbers[9]) + 20:.6f}", *numbers[10:]]


def _turned(numbers: list[str]) -> list[str]:
    return ["0", "1", "0", "-1", "0", "0", "0", "0", "1", *numbers[9:]]


def _corner_moved(text: str) -> str:
    second = text.index('<object id="2"')
    found = re.compile(r'<vertex x="([^"]*)"').search(text, second)
    assert found is not None
    return text[: found.start(1)] + f"{float(found.group(1)) + 0.5:.6f}" + text[found.end(1) :]


@pytest.mark.parametrize(
    ("edit", "failures"),
    [
        (_second_transform(_moved_off), [("plate.placement", FLAT), ("plate.bed", FLAT)]),
        (_second_transform(_moved_along), [("plate.placement", FLAT)]),
        (
            _second_transform(_turned),
            [
                ("plate.transform", FLAT),
                ("plate.placement", FLAT),
                ("plate.bed", FLAT),
                ("plate.overlap", FLAT),
            ],
        ),
        (_corner_moved, [("plate.triangles", FLAT)]),
        (lambda text: text.replace('<item objectid="2"', '<item objectid="1"'), [("plate.items", FLAT)]),
        (lambda text: text.replace('unit="millimeter"', 'unit="inch"'), [("plate.read", None)]),
    ],
    ids=[
        "an item moved off the bed",
        "an item moved on the bed",
        "an item turned",
        "a corner moved",
        "an item of another part",
        "in inches",
    ],
)
def test_a_plate_changed_in_one_way_fails_the_readback_by_the_field_it_breaks_naming_the_part(
    laid_out: tuple[dict[str, Any], dict[str, bytes]],
    tmp_path: Path,
    edit: Callable[[str], str],
    failures: list[tuple[str, str | None]],
) -> None:
    _, written = laid_out
    path = tmp_path / "tst-1.step"
    path.write_bytes(written["step"])
    items = tuple((pn, written[pn], (AT[pn][0], AT[pn][1])) for pn in (TALL, FLAT))
    expected = plate_readback.Expected(items, 2, (BED[0], BED[1]))
    assert plate_readback.read_back(written["3mf"], path, expected)["status"] == "pass"

    found = plate_readback.read_back(_model_edited(written["3mf"], edit), path, expected)

    assert found["status"] == "fail"
    assert [(each["field"], each.get("pn")) for each in found["failures"]] == failures


def _boxes_at(x: float, wide: float) -> dict[str, Any]:
    """TALL's box at model X ``x`` of width ``wide``, FLAT's at the model's origin."""
    return {TALL: ((x, 0.0, 0.0), (wide, 20.0, 30.0)), FLAT: ((0.0, 0.0, 0.0), (40.0, 40.0, 5.0))}


def test_an_item_past_lib3mf_s_precision_is_never_a_pass_and_names_its_part(tmp_path: Path) -> None:
    """The review's box: model X 65536 to 65546.002 placed at X 5 ends at 15.002, 0.002 mm into the item at 15, but
    lib3mf's 32-bit floats round its far edge to 65546, so the placed edge reads 15.000."""
    result, _ = plated(
        tmp_path,
        {TALL: [5.0, 5.0], FLAT: [15.0, 5.0]},
        _boxes_at(65536.0, 10.002),
    )
    (row,) = result["output"]["plates"]
    readback = row["readback"]
    assert readback["status"] == "unknown"
    assert readback["reason"] == "readback.not_compared"
    assert [(each["field"], each["pn"]) for each in readback["failures"]] == [("plate.read", TALL)]
    assert "32-bit coordinates" in readback["failures"][0]["message"]


def test_a_part_near_the_origin_still_passes_and_so_does_its_exact_edge_contact(tmp_path: Path) -> None:
    result, _ = plated(tmp_path, {TALL: [5.0, 5.0], FLAT: [15.0, 5.0]}, _boxes_at(3.0, 10.0))
    (row,) = result["output"]["plates"]
    assert row["readback"] == {"status": "pass", "failures": []}


def test_a_part_that_overlaps_near_the_origin_still_fails(tmp_path: Path) -> None:
    result, _ = plated(tmp_path, {TALL: [5.0, 5.0], FLAT: [15.0, 5.0]}, _boxes_at(3.0, 10.002))
    (row,) = result["output"]["plates"]
    assert row["readback"]["status"] == "fail"
    (failure,) = row["readback"]["failures"]
    assert (failure["field"], failure["pn"]) == ("plate.overlap", FLAT)
