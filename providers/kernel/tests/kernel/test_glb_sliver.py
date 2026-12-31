# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A sliver face that meshes to no triangle at the export deflection (bhn-dkvmm).

LMP-0004 with a 2.15 mm shade wall has one face of about 0.0006 mm² (face 36, a surface of revolution where the shade
meets the neck) that OCCT gives no triangle at the part's 0.05 mm deflection, though it does at 0.005 mm. The files
are made from the one mesh ``glb.mesh_shape`` leaves, so that function meshes the shape again, finer, until every face
has a triangle, and a face that still has none is refused with its number. These tests build the real model, which
takes seconds, so they run in the CadQuery kernel suite, not on a pull request."""

from __future__ import annotations

import importlib.util
import os
import tomllib
from typing import Any

import pytest
from benchhand_kernel import adapters, export, glb
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "cadquery":
    pytest.skip("LMP-0004 is a CadQuery part", allow_module_level=True)

PART = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps" / "parts" / "LMP-0004"
SLIVER_FACE = 36
"""The face of LMP-0004 at a 2.15 mm shade wall that has no triangle at the export deflection."""


@pytest.fixture
def thin_shade() -> Any:
    """LMP-0004 built with a 2.15 mm shade wall, as its own model and parameters give it otherwise. Each test gets a
    shape never meshed: a mesh left on it by another test would stand in for the mesher's own."""
    parameters = tomllib.loads((PART / "part.toml").read_text(encoding="utf-8"))["parameters"]
    parameters["shade_wall"] = 2.15
    spec = importlib.util.spec_from_file_location("lmp_0004", PART / "model.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(parameters).wrapped


def _triangle_counts(shape: Any) -> list[int]:
    return [len(glb.face_triangles(face)[1]) for face in glb.sub_shapes(shape, "Face")]


def test_a_sliver_face_gets_triangles_at_the_export_deflection_so_the_glb_is_written(thin_shade: Any) -> None:
    data, layout = glb.part_glb(thin_shade, glb.deflection_mm(thin_shade))
    assert layout.faces == len(glb.sub_shapes(thin_shade, "Face"))
    assert layout.deflection_mm == 0.05
    assert len(data) > 0
    assert min(_triangle_counts(thin_shade)) >= 1


def test_a_sliver_face_gets_triangles_in_the_print_files_mesh(thin_shade: Any) -> None:
    vertices, triangles = export.tessellate(thin_shade)
    assert len(vertices) > 0
    assert len(triangles) > 0


def test_a_face_no_finer_mesh_covers_refuses_the_part_naming_the_face(
    thin_shade: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(glb, "REFINEMENTS", 1)
    with pytest.raises(glb.MeshError) as refused:
        glb.part_glb(thin_shade, glb.deflection_mm(thin_shade))
    assert str(refused.value) == (
        f"face {SLIVER_FACE} has no triangle at a deflection of 0.05 mm, nor when meshed finer, down to "
        "0.025 mm: it is a sliver too thin to mesh, so the part isn't exported"
    )
