# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each solid of a built part, measured by the kernel from the STEP file it wrote (record/part-build 0.3.0, provider
protocol 2.11.0; bead bhn-hdcaj.35): the record's ``metrics.per_solid`` holds one box and one pose per solid, which the
core's expected FreeCAD document tree (M4.18) checks the readback against.

The oracle reads the STEP file again through OCCT's plain ``STEPControl_Reader`` and walks its solids with a
``TopExp_Explorer``, not the XCAF reader and the indexed map the kernel uses. The lamp's parts are CadQuery models, so
the lamp tests run in the CadQuery suite; the two-solid part and the 1,000-solid cap run in both suites. The lamp's
six parts build once for the module, about 16 seconds in the CadQuery suite, which CI's provider-conformance job runs
and a pull request's fast tier never does: one build of every part is what the acceptance names."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE, part
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_core.freecad.document_tree import expected_document_tree, measured_solids
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_kernel import part as part_module
from benchhand_kernel import step
from provider_driver import provider
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
FONT = "assets/fonts/base-engraving.ttf"
LAMP_PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")
TOLERANCE_MM = 1e-6
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
lamp_only = pytest.mark.skipif(SUITE != "cadquery", reason="the lamp's parts are CadQuery models")


def step_solids(path: Path) -> list[tuple[list[float], list[float]]]:
    """The box of each solid's geometry and its pose, as OCCT's plain STEP reader gives the file's solids."""
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.STEPControl import STEPControl_Reader  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    reader = STEPControl_Reader()
    assert reader.ReadFile(str(path)) == IFSelect_RetDone
    reader.TransferRoots()
    found = []
    explorer = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
    while explorer.More():
        solid = explorer.Current()
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(solid, box, False, False)
        low, high = box.CornerMin(), box.CornerMax()
        moved = solid.Location().Transformation()
        pose = [moved.Value(row, column) for row in (1, 2, 3) for column in (1, 2, 3, 4)] + [
            0.0,
            0.0,
            0.0,
            1.0,
        ]
        found.append(([low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z()], pose))
        explorer.Next()
    return found


def assert_close(found: list[float], expected: list[float]) -> None:
    assert len(found) == len(expected)
    assert all(abs(a - b) <= TOLERANCE_MM for a, b in zip(found, expected, strict=True)), (found, expected)


def record_of(out: Path, pn: str) -> dict[str, Any]:
    return json.loads((out / "parts" / pn / "build.json").read_bytes())


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Every lamp part, built once by the real provider from the core's own requests, without the optional
    features document, which no solid's measure reads: the out folder."""
    base = tmp_path_factory.mktemp("lamp")
    source = base / "source"
    shutil.copytree(LAMP_FDM, source)
    font = source / FONT
    inputs = {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}
    out = base / "out"
    stages = part_stages(source, inputs, out)
    assert stages.findings == (), stages.findings
    scratch = base / "tmp"
    scratch.mkdir()
    with provider(source, scratch) as host:
        for stage in stages.stages.values():
            value = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
            for each in value["parts"]:  # LMP-0004's drawing_features fails on main (kernel.features_invalid)
                each["outputs"].pop("features", None)
            result = host.build(out, value["parts"], value["workers"], value.get("font"))
            failed = [(row["pn"], row.get("error")) for row in result.parts if row["status"] != "pass"]
            assert failed == []
    return out


@lamp_only
def test_each_lamp_part_reports_one_box_and_pose_per_solid_of_its_step(lamp: Path) -> None:
    """Each record's ``per_solid`` numbers the STEP's solids, and each box and pose is the plain reader's own."""
    for pn in LAMP_PARTS:
        metrics = record_of(lamp, pn)["metrics"]
        expected = step_solids(lamp / "parts" / pn / "part.step")
        assert len(metrics["per_solid"]) == metrics["solids"] == len(expected), pn
        for each, (box, pose) in zip(metrics["per_solid"], expected, strict=True):
            assert_close(each["bounds_mm"], box)
            assert_close(each["pose"], pose)


def lamp_scene(out: Path) -> CadAppDocumentExportInput:
    """A scene of one occurrence of each lamp part at the origin."""
    parts = [
        {"pn": pn, "title": pn, "supply": "make", "step": str(out / "parts" / pn / "part.step")}
        for pn in LAMP_PARTS
    ]
    occurrences = [
        {"id": pn.lower(), "pn": pn, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"}
        for pn in LAMP_PARTS
    ]
    return CadAppDocumentExportInput.model_validate(
        {
            "project": "lamp-fdm",
            "version": {"name": "0.1.0", "commit": COMMIT},
            "parts": parts,
            "subassemblies": [],
            "occurrences": occurrences,
            "joints": [],
        }
    )


@lamp_only
def test_the_built_lamp_gives_an_expected_tree_that_checks_each_solids_box(lamp: Path) -> None:
    """The records of a built lamp make a tree that checks the geometry: every solid has its measured box, so the
    tree isn't ``structure_only``."""
    records = {pn: PartBuildRecord.model_validate(record_of(lamp, pn)) for pn in LAMP_PARTS}
    solids, poses, bounds = measured_solids(records)
    tree = expected_document_tree(lamp_scene(lamp), solids, poses, bounds)

    boxes = {
        each.label: each.properties.bound_box for each in tree.objects if each.type_id == "Part::Feature"
    }
    assert sorted(boxes) == [f"{pn} solid" for pn in LAMP_PARTS]
    for pn in LAMP_PARTS:
        (measured,) = record_of(lamp, pn)["metrics"]["per_solid"]
        assert boxes[f"{pn} solid"] == measured["bounds_mm"]


TWO_SOLIDS = {
    "cadquery": (
        "import cadquery as cq\n\n\ndef build(params):\n"
        "    moved = cq.Solid.makeBox(10, 20, 30).moved(cq.Location(cq.Vector(50, 0, 0)))\n"
        "    return cq.Compound.makeCompound([cq.Solid.makeBox(10, 20, 30), moved])\n"
    ),
    "build123d": (
        "from build123d import Box, Compound, Pos\n\n\ndef build(params):\n"
        "    return Compound([Box(10, 20, 30), Pos(50, 0, 0) * Box(10, 20, 30)])\n"
    ),
}
TWO_BOXES = {
    "cadquery": [[0.0, 0.0, 0.0, 10.0, 20.0, 30.0], [50.0, 0.0, 0.0, 60.0, 20.0, 30.0]],
    "build123d": [[-5.0, -10.0, -15.0, 5.0, 10.0, 15.0], [45.0, -10.0, -15.0, 55.0, 10.0, 15.0]],
}


def test_a_part_of_two_solids_reports_each_solids_box_and_pose(tmp_path: Path) -> None:
    """A part of two boxes 50 mm apart has two entries, each its own box, in the STEP's order, in either kernel."""
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir()
    request = part(project, out, "TWN-0001", TWO_SOLIDS[SUITE]) | {"expectedSolids": 2}
    with provider(project, scratch) as host:
        result = host.build(out, [request], 1)
    assert [row["status"] for row in result.parts] == ["pass"], result.parts

    metrics = record_of(out, "TWN-0001")["metrics"]
    assert metrics["solids"] == 2
    for each, box in zip(metrics["per_solid"], TWO_BOXES[SUITE], strict=True):
        assert_close(each["bounds_mm"], box)
        assert_close(each["pose"], IDENTITY)
    expected = step_solids(out / "parts" / "TWN-0001" / "part.step")
    assert len(expected) == 2
    for each, (box, pose) in zip(metrics["per_solid"], expected, strict=True):
        assert_close(each["bounds_mm"], box)
        assert_close(each["pose"], pose)


def boxes_step(path: Path, count: int) -> Path:
    """A STEP file of one compound of ``count`` unit cubes 2 mm apart along x, written by the kernel's writer."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for index in range(count):
        builder.Add(compound, BRepPrimAPI_MakeBox(gp_Pnt(2.0 * index, 0, 0), 1, 1, 1).Shape())
    step.write_step(compound, "boxes", path)
    return path


@pytest.mark.parametrize(("count", "measured"), [(1000, 1000), (1001, 0)])
def test_a_part_of_more_than_1000_solids_is_counted_and_none_of_its_solids_measured(
    tmp_path: Path, count: int, measured: int
) -> None:
    """The cap bounds the work, not only the record: at 1,000 solids each is measured and the record holds them; at
    1,001 the read-back counts them and measures none, and the record has no ``per_solid``."""
    read = step.read_step(boxes_step(tmp_path / "boxes.step", count))

    assert (read.solids, len(read.per_solid)) == (count, measured)
    assert len(part_module._per_solid(read).get("per_solid", [])) == measured
    if measured:
        assert_close(list(read.per_solid[-1].bounds_mm), [1998.0, 0.0, 0.0, 1999.0, 1.0, 1.0])
