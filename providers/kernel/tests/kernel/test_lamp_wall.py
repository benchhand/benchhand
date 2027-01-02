# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The wall of lamp-fdm's base plate, and the sliver an engraving can leave (bead bhn-11xo2).

`task kernel-test -- cadquery providers/kernel/tests/kernel/test_lamp_wall.py`. Every build of lamp-fdm on the real
CadQuery kernel failed ``fdm.min_feature`` at LMP-0001: a sampled wall of 0.0498 mm under the 0.4 mm limit. Its sample
lay at z 15.46, on the walls of the engraving, where the "M" of the base plate's "LMP" leaves wedges of plate between its
stems and diagonals: a wedge's apex is 0.035 mm wide and the wedge is under 0.4 mm over its first 1.4 mm. The wall is
real, the sampler read it right, and the fixture's text was the fault. These tests pin both halves: the sampler reads
a thin wedge as thin, and the plate as the lamp builds it has no wall under the nozzle."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.process.fdm.feature import min_feature
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.plugin import Part
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Pnt, gp_Vec
from provider_driver import provider
from repo_support import CHECKOUT
from test_inspect import World, box

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
FONT = "assets/fonts/base-engraving.ttf"
BASE_PLATE = "LMP-0001"
NOZZLE_MM = 0.4
MACHINE = FdmMachine.model_validate(
    {
        "process": "fdm",
        "build_volume_mm": [256, 256, 256],
        "nozzle_mm": [NOZZLE_MM],
        "hotend_max_c": 300,
        "bed_max_c": 110,
        "enclosed": True,
        "layer_min_mm": 0.08,
        "layer_max_mm": 0.3,
    }
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _judged(row: dict[str, Any]) -> CheckResult:
    """``fdm.min_feature`` over the provider's wall ``row`` of a part printed on the 0.4 mm nozzle."""
    document = {"title": "Plate", "supply": "make", "material": "petg", "process": "fdm"}
    part = Part(BASE_PLATE, PartFile.model_validate(document))
    return min_feature(Inputs(part, None, MACHINE, {"wall": row}))


def _wall_row(world: World, shape: Any = None, step: Path | None = None) -> dict[str, Any]:
    """The one part's sampled wall row, of ``shape`` or of the STEP file at ``step``."""
    geometry = world.part(BASE_PLATE, shape) if step is None else world.entry(BASE_PLATE, step)
    (row,) = world.values({"operation": "wall_thickness", "geometry": [geometry]})["parts"]
    assert row["status"] == "sampled"
    return row


def _prism(points: list[tuple[float, float]], z0: float, height: float) -> Any:
    """The polygon through ``points`` at height ``z0``, extruded up by ``height``."""
    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in points:
        polygon.Add(gp_Pnt(x, y, z0))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape()


def _plate_with_a_wedge_in_a_pocket(apex_mm: float) -> Any:
    """A 20 x 20 x 3 mm plate with a 0.6 mm deep pocket that leaves a wedge of plate standing in it: ``apex_mm`` wide
    at its apex, 1.7 mm long and opening 0.5 mm wider, the shape the M of a bold sans leaves between a stem and a
    diagonal. The pocket's floor is 2.4 mm thick, so no skin of the plate is thin."""
    plate = box((0, 0, 0), (20, 20, 3))
    half, opening = apex_mm / 2.0, apex_mm / 2.0 + 0.25
    pocket = _prism([(2, 2), (18, 2), (18, 18), (2, 18)], 2.4, 1.0)
    wedge = _prism([(10 - half, 10), (10 + half, 10), (10 + opening, 8.3), (10 - opening, 8.3)], 2.0, 2.0)
    return BRepAlgoAPI_Cut(plate, BRepAlgoAPI_Cut(pocket, wedge).Shape()).Shape()


def test_a_thin_wedge_of_plate_reads_as_thin_and_fails_the_nozzle(world: World) -> None:
    """What the M left: the sampler measures the wedge's real width near its apex, as the printer would meet it."""
    row = _wall_row(world, _plate_with_a_wedge_in_a_pocket(0.035))
    assert row["sampled_min_mm"] < 0.1, "the sample near the apex reads the wedge's own width"
    found = _judged(row)
    assert found.status.value == "fail"
    assert found.basis is not None
    assert (
        "a wall measures" in found.message
        and "under the 0.4 mm set as the least feature this machine prints" in found.message
    )


def test_the_same_wedge_blunted_to_the_nozzle_passes(world: World) -> None:
    """The same shape with an apex wider than the nozzle has no wall under it, and the pocket's floor and walls are not
    misread as thin."""
    row = _wall_row(world, _plate_with_a_wedge_in_a_pocket(0.6))
    assert row["sampled_min_mm"] >= NOZZLE_MM - 1e-6
    assert _judged(row).status.value != "fail"


@pytest.mark.skipif(SUITE != "cadquery", reason="the lamp's base plate is a CadQuery model")
def test_the_lamp_base_plate_has_no_wall_under_the_nozzle(world: World, tmp_path: Path) -> None:
    """LMP-0001 of lamp-fdm, built by the real provider: its thinnest sampled wall is no thinner than the nozzle, and
    ``fdm.min_feature`` does not fail it. Before the engraving left the M out, this was 0.0498 mm at z 15.46."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    font = source / FONT
    inputs = {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}
    out = tmp_path / "out"
    stages = part_stages(source, inputs, out, parts={BASE_PLATE})
    assert stages.findings == (), stages.findings
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    with provider(source, scratch) as host:
        for stage in stages.stages.values():
            value = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
            for each in value["parts"]:
                each["outputs"].pop("features", None)
            result = host.build(out, value["parts"], value["workers"], value.get("font"))
            assert [row["status"] for row in result.parts] == ["pass"]
    row = _wall_row(world, step=out / "parts" / BASE_PLATE / "part.step")
    assert row["sampled_min_mm"] >= NOZZLE_MM, f"the thinnest sample is {row['sampled_min_mm']} mm"
    assert _judged(row).status.value != "fail"
