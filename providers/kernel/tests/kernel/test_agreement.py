# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a part's GLB depicts the STEP shape it is placed for (spec 016, FR-023, FR-024, FR-025; bead bhn-4vnd1),
and what the build does with the verdict.

Ported, as behaviour, from the prototype's ``test_agreement.py`` and ``test_agreement_reference.py``: a mesh of the
same shape agrees, a cylinder of the block's volume does not, a mesh off by more than the reach does not and one
off by less does, a mesh that lacks the STEP's hole or has a hole the STEP lacks does not, and a reference mesh
beyond its budget, or a mesh that can't be read, makes the verdict unknown and never a pass. The shapes come from
this suite's kernel and the check runs on OCCT shapes, so one set of cases serves both suites.

The last cases drive ``benchhand_kernel.part.build_part``, the work function of a pool worker, in this process, with
the GLB writer or the budget changed: no model can make its own part's GLB disagree, so the build's two outcomes are
checked there. A disagreeing mesh fails the part with ``kernel.glb_disagrees`` and leaves no file. One the check
couldn't judge passes with ``unknown`` recorded and a ``kernel.agreement_unknown`` warning (FR-024)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from _builds import IMPORTS, model_source
from benchhand_kernel import adapters, glb, part, quiet, readback, step

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
quiet.install()

SHAPES = {
    "box": {"cadquery": "cq.Workplane('XY').box({0}, {1}, {2})", "build123d": "Box({0}, {1}, {2})"},
    "cylinder": {"cadquery": "cq.Workplane('XY').cylinder({1}, {0})", "build123d": "Cylinder({0}, {1})"},
    "sphere": {"cadquery": "cq.Workplane('XY').sphere({0})", "build123d": "Sphere({0})"},
}
BUILD123D_IMPORT = "from build123d import Box, Cylinder, Sphere\n"
BLOCK = (10.0, 20.0, 30.0)
CYLINDER_OF_THE_BLOCKS_VOLUME = (10.0, 6000.0 / (3.141592653589793 * 100.0))


def _shape(tmp_path: Path, kind: str, *size: float, name: str = "shape") -> Any:
    """The OCCT shape of ``kind`` as this suite's kernel makes it and as its STEP file reads back."""
    source = f"{IMPORTS[SUITE] if SUITE == 'cadquery' else BUILD123D_IMPORT}\nSHAPE = {SHAPES[kind][SUITE].format(*size)}\n"
    namespace: dict[str, Any] = {}
    exec(compile(source, "<shape>", "exec"), namespace)  # noqa: S102 - a literal expression of this test
    shape = namespace["SHAPE"]
    shape = shape.val() if SUITE == "cadquery" else shape
    path = tmp_path / f"{name}.step"
    step.write_step(shape, "PART", path)
    return step.read_shape(path)[1]


def _moved(shape: Any, dx: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform  # noqa: PLC0415
    from OCP.gp import gp_Trsf, gp_Vec  # noqa: PLC0415

    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(dx, 0.0, 0.0))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _glb_of(shape: Any, linear_mm: float | None = None) -> bytes:
    return glb.part_glb(shape, glb.deflection_mm(shape) if linear_mm is None else linear_mm)[0]


def _verdict(shape: Any, depicted: Any, **options: Any) -> readback.Agreement:
    """The agreement of the GLB of ``depicted`` with ``shape``, the deflection that of ``shape``."""
    return readback.agreement(shape, _glb_of(depicted, glb.deflection_mm(shape)), **options)


def test_a_mesh_of_the_same_shape_agrees(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)

    assert _verdict(block, block) == readback.Agreement("agree")


def test_a_cylinder_of_the_blocks_volume_does_not_agree(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)
    cylinder = _shape(tmp_path, "cylinder", *CYLINDER_OF_THE_BLOCKS_VOLUME, name="cylinder")

    verdict = _verdict(block, cylinder)

    assert verdict.status == "disagree"
    assert "a point of the GLB lies" in verdict.reason


def test_a_mesh_three_millimetres_off_does_not_agree(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)

    assert _verdict(block, _moved(block, 3.0)).status == "disagree"


def test_the_smallest_flagged_displacement_is_the_reach_at_the_glbs_deflection(tmp_path: Path) -> None:
    """The reach is twice the sum of the GLB's deflection and the reference's half of it, plus 0.005 mm. A flat
    block, where the tessellation adds no chord error, shows it exactly: 0.04 mm gives 0.125 mm."""
    block = _shape(tmp_path, "box", *BLOCK)
    reach = readback.reach_mm(glb.deflection_mm(block))

    assert readback.reach_mm(0.04) == pytest.approx(0.125)
    assert _verdict(block, _moved(block, reach + 0.01)).status == "disagree"
    assert _verdict(block, _moved(block, reach - 0.01)).status == "agree"


def test_the_deflection_of_a_large_part_stops_at_0_05_mm_and_its_reach_at_0_155_mm(tmp_path: Path) -> None:
    large = _shape(tmp_path, "box", 2000.0, 1000.0, 1000.0, name="large")
    small = _shape(tmp_path, "box", 20.0, 20.0, 50.0, name="small")

    assert glb.deflection_mm(large) == 0.05
    assert readback.reach_mm(0.05) == pytest.approx(0.155)
    assert glb.deflection_mm(small) == pytest.approx(0.0005 * (20.0**2 + 20.0**2 + 50.0**2) ** 0.5)


def test_a_reference_mesh_beyond_its_budget_makes_the_verdict_unknown(tmp_path: Path) -> None:
    """A ball's reference mesh sags a little from its surface, as any mesh does. Held to a budget of 0.0001 mm, the
    parameter, the verdict is unknown with the face and its type named, and never a pass: the code didn't compare
    the meshes."""
    ball = _shape(tmp_path, "sphere", 5.0)

    tight = readback.agreement(ball, _glb_of(ball), budget_mm=0.0001)
    default = readback.agreement(ball, _glb_of(ball))

    assert tight.status == "unknown"
    assert "face 1 (Sphere)" in tight.reason
    assert "beyond its 0.0001 mm budget" in tight.reason
    assert default.status == "agree"


def test_a_plane_or_a_cylinder_is_not_measured_and_still_agrees_under_a_tight_budget(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)
    cylinder = _shape(tmp_path, "cylinder", *CYLINDER_OF_THE_BLOCKS_VOLUME, name="cylinder")

    assert readback.agreement(block, _glb_of(block), budget_mm=0.0001).status == "agree"
    assert readback.agreement(cylinder, _glb_of(cylinder), budget_mm=0.0001).status == "agree"


def test_a_glb_that_cannot_be_read_is_unknown_and_not_a_pass(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)

    verdict = readback.agreement(block, b"not a glb at all")

    assert verdict.status == "unknown"
    assert verdict.reason.startswith("the GLB can't be read: ")


def _with_hole(shape: Any) -> Any:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder  # noqa: PLC0415
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt  # noqa: PLC0415

    drill = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, 0.0, -20.0), gp_Dir(0.0, 0.0, 1.0)), 3.0, 40.0
    ).Shape()
    return BRepAlgoAPI_Cut(shape, drill).Shape()


def test_a_mesh_lacking_the_steps_hole_does_not_agree(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)
    drilled = _with_hole(block)

    verdict = readback.agreement(drilled, _glb_of(block, glb.deflection_mm(drilled)))

    assert verdict.status == "disagree"
    assert "a point of the STEP shape lies" in verdict.reason


def test_a_mesh_with_a_hole_the_step_lacks_does_not_agree(tmp_path: Path) -> None:
    block = _shape(tmp_path, "box", *BLOCK)

    verdict = readback.agreement(block, _glb_of(_with_hole(block), glb.deflection_mm(block)))

    assert verdict.status == "disagree"
    assert "a point of the GLB lies" in verdict.reason


# ---- what the build does with the verdict ---------------------------------------------------------------------


def _request(tmp_path: Path, source: str) -> dict[str, Any]:
    model = tmp_path / "project" / "parts" / "TST-0001" / "model.py"
    model.parent.mkdir(parents=True)
    model.write_text(source, encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    return {
        "pn": "TST-0001",
        "name": "TST-0001",
        "model": str(model),
        "kernel": SUITE,
        "kernel_version": "0.0",
        "step": str(out / "part.step"),
        "glb": str(out / "part.glb"),
        "record": str(out / "build.json"),
        "out_dir": str(out),
        "expected_solids": 1,
        "project_root": str(tmp_path / "project"),
    }


def test_a_disagreeing_mesh_fails_the_part_with_kernel_glb_disagrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _request(tmp_path, model_source())
    write = glb.write_part_glb

    def shifted(shape: Any, path: Path) -> glb.Layout:
        return write(_moved(shape, 3.0), path)

    monkeypatch.setattr(glb, "write_part_glb", shifted)

    done = part.build_part(request)

    assert done["ok"] is False
    assert done["error"]["code"] == "kernel.glb_disagrees"
    assert done["error"]["message"].startswith("GlbDisagrees: a point of the GLB lies ")
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == []


def test_a_budget_abstaining_mesh_passes_with_kernel_agreement_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ball = f"{IMPORTS[SUITE] if SUITE == 'cadquery' else BUILD123D_IMPORT}\nPARAMS = {{}}\n\n\ndef build(params):\n    return {SHAPES['sphere'][SUITE].format(5.0)}\n"
    request = _request(tmp_path, ball)
    monkeypatch.setattr(readback, "BUDGET_FACTOR", 1e-6)

    done = part.build_part(request)

    assert done["ok"] is True, done
    record = json.loads((tmp_path / "out" / "build.json").read_text(encoding="utf-8"))
    assert record["readback"] == {"valid": True, "solids_match": True, "agreement": "unknown"}
    assert record["warnings"][0].startswith("kernel.agreement_unknown: the reference mesh lies ")
    assert (tmp_path / "out" / "part.glb").exists()
