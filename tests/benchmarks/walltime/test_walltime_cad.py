# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the CAD kernels behind the providers: a part model built into a shape and written as STEP
through the kernel provider's adapters (CadQuery, build123d), and the same part made and exported in FreeCAD.

No kernel is in the workspace lock: CadQuery pins OCP 7.9 and build123d OCP 8.0, so no one environment holds both
(providers/kernel/pyproject.toml), and FreeCAD can't be installed from PyPI. Each benchmark skips where its library
is not importable, and runs in an environment that has it."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_codspeed import BenchmarkFixture

MODELS = {
    "cadquery": (
        "import cadquery as cq\n\nPARAMS = {}\n\n\n"
        "def build(params):\n"
        "    return (\n"
        "        cq.Workplane('XY').box(40, 30, 10).faces('>Z').workplane()\n"
        "        .rect(24, 14, forConstruction=True).vertices().hole(4).edges('|Z').fillet(2)\n"
        "    )\n"
    ),
    "build123d": (
        "from build123d import Box, Cylinder, Pos, fillet\n\nPARAMS = {}\n\n\n"
        "def build(params):\n"
        "    plate = Box(40, 30, 10)\n"
        "    for x, y in ((12, 7), (12, -7), (-12, 7), (-12, -7)):\n"
        "        plate -= Pos(x, y, 0) * Cylinder(2, 10)\n"
        "    return fillet(plate.edges().filter_by(lambda edge: edge.length == 10), 2)\n"
    ),
}


def model_file(folder: Path, kernel: str) -> Path:
    path = folder / "model.py"
    path.write_text(MODELS[kernel], encoding="utf-8")
    return path


def test_cadquery_builds_a_part_and_writes_step(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    pytest.importorskip("cadquery")
    from benchhand_kernel.adapters import cadquery as adapter
    from benchhand_kernel.step import write_step

    model = model_file(tmp_path, "cadquery")
    step = tmp_path / "part.step"

    def build_and_write() -> None:
        write_step(adapter.load_shape(model), "BENCH-0001", step)

    benchmark(build_and_write)
    assert step.stat().st_size > 0


def test_build123d_builds_a_part_and_writes_step(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    pytest.importorskip("build123d")
    from benchhand_kernel.adapters import build123d as adapter
    from benchhand_kernel.step import write_step

    model = model_file(tmp_path, "build123d")
    step = tmp_path / "part.step"

    def build_and_write() -> None:
        write_step(adapter.load_shape(model), "BENCH-0001", step)

    benchmark(build_and_write)
    assert step.stat().st_size > 0


def test_freecad_makes_a_part_and_exports_step(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    freecad = pytest.importorskip("FreeCAD")
    part = pytest.importorskip("Part")
    step = tmp_path / "part.step"

    def make_and_export() -> None:
        document = freecad.newDocument("bench")
        try:
            box = document.addObject("Part::Box", "Plate")
            box.Length, box.Width, box.Height = 40, 30, 10
            document.recompute()
            part.export([box], str(step))
        finally:
            freecad.closeDocument(document.Name)

    benchmark(make_and_export)
    assert step.stat().st_size > 0
