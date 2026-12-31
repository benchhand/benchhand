# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part imported as STEP states its features in its part.toml ``[features]`` table, which the request carries as
``recordFeatures`` (bead bhn-4umo9; protocol 2.32.0; design note bhn-7m48k section 1, F6). The worker checks each
patch against the shape the part's STEP reads back as, as it checks a hook's, and also its face's surface type and its
kind's geometry, then writes the features with source ``record``. A table that doesn't hold, or one sent with a part
that has a model, fails the part with ``kernel.features_invalid`` and leaves nothing. Driven over the protocol
against the real provider and the real kernel; `task kernel-test -- cadquery|build123d` runs it."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters, step
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

PN = "IMP-0002"


def _tube(height: float = 10.0) -> Any:
    """A tube about z from z 0 to ``height``: its bore of radius 5 and its outside of radius 10."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: PLC0415 - the kernel's OCCT, imported in its suite
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder  # noqa: PLC0415
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt  # noqa: PLC0415

    def cylinder(radius: float, low: float, high: float) -> Any:
        return BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(0, 0, low), gp_Dir(0, 0, 1)), radius, high - low
        ).Shape()

    return BRepAlgoAPI_Cut(cylinder(10.0, 0.0, height), cylinder(5.0, -1.0, height + 1.0)).Shape()


def _patch(support: str, point: list[float], normal: list[float], **more: str) -> dict[str, Any]:
    return {"support_type": support, "point_mm": point, "normal": normal, **more}


BORE = _patch("cylinder", [0.0, 5.0, 5.0], [0.0, -1.0, 0.0])
OUTSIDE = _patch("cylinder", [0.0, 10.0, 5.0], [0.0, 1.0, 0.0])
TOP = _patch("plane", [0.0, 7.5, 10.0], [0.0, 0.0, 1.0])
BOTTOM = _patch("plane", [0.0, 7.5, 0.0], [0.0, 0.0, -1.0])
TABLE = {
    "bore": {"kind": "bore", "patches": [BORE]},
    "outer_diameter": {"kind": "shaft", "patches": [OUTSIDE, TOP]},
    "top_face": {"kind": "plane_face", "patches": [TOP]},
}
"""The tube's bore, its outside with its top end, a shaft, and its top face: each holds its kind's geometry."""


def _request(project: Path, out: Path, shape: Any, **fields: Any) -> dict[str, Any]:
    """The request of the imported part :data:`PN`, ``shape`` written as its STEP file below ``project``, its outputs
    below ``out``, with ``fields`` set on it."""
    model = project / "parts" / PN / "part.step"
    model.parent.mkdir(parents=True, exist_ok=True)
    step.write_step(shape, "Vendor tube", model)
    folder = out / "parts" / PN
    folder.mkdir(parents=True, exist_ok=True)
    request = {
        "pn": PN,
        "model": str(model),
        "modelFormat": "step",
        "kernel": SUITE,
        "outputs": {
            "step": str(folder / "part.step"),
            "glb": str(folder / "part.glb"),
            "record": str(folder / "build.json"),
            "features": str(folder / "features.json"),
        },
        "expectedSolids": 1,
        "sources": {
            "root": str(project),
            "files": {f"parts/{PN}/part.step": hashlib.sha256(model.read_bytes()).hexdigest()},
        },
    }
    return request | fields


def _build(tmp_path: Path, request_of: Any) -> tuple[Path, Result]:
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        return out, host.build(out, [request_of(project, out)], 1)


def test_an_imported_part_s_features_table_is_checked_and_written_with_source_record(tmp_path: Path) -> None:
    out, built = _build(tmp_path, lambda project, out: _request(project, out, _tube(), recordFeatures=TABLE))

    ((row,),) = (built.parts,)
    assert (row["pn"], row["status"]) == (PN, "pass"), row
    written = json.loads((out / "parts" / PN / "features.json").read_text(encoding="utf-8"))
    assert written == {
        "format": "benchhand.features/1",
        "parts": {
            PN: {
                "features": {
                    name: {"kind": each["kind"], "source": "record", "locator": {"patches": each["patches"]}}
                    for name, each in TABLE.items()
                }
            }
        },
    }


BAD = [
    ("no face", {"kind": "plane_face", "patches": [_patch("plane", [0.0, 7.5, 5.0], [0.0, 0.0, 1.0])]}, "no face"),
    ("two faces", {"kind": "plane_face", "patches": [_patch("plane", [0.0, 10.0, 10.0], [0.0, 0.0, 1.0])]}, "2 faces"),
    ("reversed normal", {"kind": "plane_face", "patches": [_patch("plane", [0.0, 7.5, 10.0], [0.0, 0.0, -1.0])]},
     "isn't the outward normal"),
    ("not unit", {"kind": "plane_face", "patches": [_patch("plane", [0.0, 7.5, 10.0], [0.0, 0.0, 2.0])]},
     "isn't a unit vector"),
    ("wrong support", {"kind": "plane_face", "patches": [_patch("cylinder", [0.0, 7.5, 10.0], [0.0, 0.0, 1.0])]},
     "the face it lies on is plane"),
    ("two planes", {"kind": "plane_face", "patches": [TOP, BOTTOM]}, "isn't in the plane of face"),
    ("bore on its outside", {"kind": "bore", "patches": [OUTSIDE]}, "don't face their axis"),
    ("bore on a plane", {"kind": "bore", "patches": [TOP]}, "isn't a cylinder"),
    ("shaft in its bore", {"kind": "shaft", "patches": [BORE]}, "faces its axis"),
    ("shaft with no cylinder", {"kind": "shaft", "patches": [TOP]}, "no cylinder"),
]  # fmt: skip
"""A feature of the tube that doesn't hold, and what its error says."""


@pytest.mark.parametrize(("feature", "says"), [case[1:] for case in BAD], ids=[case[0] for case in BAD])
def test_a_features_table_that_doesn_t_hold_fails_the_part_with_kernel_features_invalid_and_leaves_nothing(
    tmp_path: Path, feature: dict[str, Any], says: str
) -> None:
    out, built = _build(
        tmp_path, lambda project, out: _request(project, out, _tube(), recordFeatures={"named": feature})
    )

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.features_invalid"), row
    assert "[features] table at named" in row["error"]["message"]
    assert says in row["error"]["message"]
    assert list((out / "parts" / PN).iterdir()) == []


def test_a_step_file_replaced_after_its_table_was_written_fails_the_part(tmp_path: Path) -> None:
    """The table names the top face of a tube 10 mm tall; the STEP file is now 11 mm tall. Its witness lies on no face,
    so the part fails. The table is held to the STEP as it reads back now, not to the one it was written against: a
    replacement fails when a witness or its kind no longer validates on it."""
    out, built = _build(
        tmp_path, lambda project, out: _request(project, out, _tube(11.0), recordFeatures=TABLE)
    )

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.features_invalid"), row
    assert "lies on no face" in row["error"]["message"]
    assert list((out / "parts" / PN).iterdir()) == []


def test_a_part_with_a_model_and_a_features_table_fails_before_its_model_runs(tmp_path: Path) -> None:
    """A part with a model takes its features from its drawing_features hook; the schema refuses a part.toml that
    states both, and a request that carries both fails the part rather than drop the table."""

    def request_of(project: Path, out: Path) -> dict[str, Any]:
        model = project / "parts" / PN / "model.py"
        request = _request(project, out, _tube(), recordFeatures=TABLE)
        model.write_text("raise SystemExit('the model ran')\n", encoding="utf-8")
        return {key: value for key, value in request.items() if key not in ("modelFormat", "sources")} | {
            "model": str(model)
        }

    out, built = _build(tmp_path, request_of)

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.features_invalid"), row
    assert "only a part imported as STEP states" in row["error"]["message"]
    assert list((out / "parts" / PN).iterdir()) == []


def _pin() -> Any:
    """A pin about z: a cylinder of radius 5 from z 0 to 10 with a point, a cone from radius 5 at z 10 to its apex at
    z 15."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse  # noqa: PLC0415 - the kernel's OCCT, imported in its suite
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder  # noqa: PLC0415
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt  # noqa: PLC0415

    body = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 5.0, 10.0).Shape()
    point = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 10), gp_Dir(0, 0, 1)), 5.0, 0.0, 5.0).Shape()
    return BRepAlgoAPI_Fuse(body, point).Shape()


def test_a_shaft_whose_cone_holds_its_apex_fails_the_part(tmp_path: Path) -> None:
    """Over a cone about the axis ``n · r`` has one sign unless the face holds the apex, where it has none: such a
    face is never read as facing away."""
    side = 0.5**0.5
    shaft = {
        "kind": "shaft",
        "patches": [
            _patch("cylinder", [0.0, 5.0, 5.0], [0.0, 1.0, 0.0]),
            _patch("cone", [0.0, 2.5, 12.5], [0.0, side, side]),
        ],
    }

    out, built = _build(
        tmp_path, lambda project, out: _request(project, out, _pin(), recordFeatures={"journal": shaft})
    )

    ((row,),) = (built.parts,)
    assert (row["status"], row["error"]["code"]) == ("fail", "kernel.features_invalid"), row
    assert "holds no apex" in row["error"]["message"]
    assert list((out / "parts" / PN).iterdir()) == []
