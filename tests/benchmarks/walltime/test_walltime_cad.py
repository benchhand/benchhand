# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the CAD kernels behind the providers: a part model built into a shape and written as STEP
through the kernel provider's adapters (CadQuery, build123d), and the same part made and exported in FreeCAD through
the FreeCAD provider's `run_job`.

No kernel is in the workspace lock: CadQuery pins OCP 7.9 and build123d OCP 8.0, so no one environment holds both
(providers/kernel/pyproject.toml), and FreeCAD can't be installed from PyPI. The CadQuery and build123d benchmarks
skip where their library is not importable, and the FreeCAD one skips where no `freecadcmd` is found. Each runs in
an environment that has its kernel."""

from __future__ import annotations

import hashlib
import tempfile
import threading
from pathlib import Path

import pytest
from benchhand_contracts.models.provider.freecad_job_schema import JobResult
from benchhand_contracts.models.provider.protocol_schema import HookParamsBase
from benchhand_provider import Context
from benchhand_provider.context import Request
from pytest_codspeed import BenchmarkFixture

REPOSITORY = Path(__file__).resolve().parents[3]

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


FREECAD_JOB = """\
import hashlib
import json
import os

import FreeCAD
import Part

spec = json.load(open(os.environ["BENCHHAND_FREECAD_JOB_SPEC"]))
step = os.path.join(spec["params"]["outDir"], "part.step")
document = FreeCAD.newDocument("bench")
try:
    box = document.addObject("Part::Box", "Plate")
    box.Length, box.Width, box.Height = 40, 30, 10
    document.recompute()
    Part.export([box], step)
finally:
    FreeCAD.closeDocument(document.Name)
data = open(step, "rb").read()
artifact = {
    "path": step,
    "mediaType": "model/step",
    "role": "step",
    "bytes": len(data),
    "sha256": hashlib.sha256(data).hexdigest(),
}
result = {
    "run_id": spec["run_id"],
    "status": "ok",
    "result": {"coverage": {"status": "pass"}, "artifacts": [artifact]},
}
temporary = spec["result_path"] + ".tmp"
with open(temporary, "w") as stream:
    json.dump(result, stream)
os.replace(temporary, spec["result_path"])
"""
"""The job script: it runs under FreeCAD's own Python, which has none of the workspace's packages, so it builds the
part, exports STEP under the request's `outDir`, lists it as an artifact and writes the result with the standard
library. The provider's runner does the rest."""


def model_file(folder: Path, kernel: str) -> Path:
    path = folder / "model.py"
    path.write_text(MODELS[kernel], encoding="utf-8")
    return path


# walltime-justified: native kernel work over seconds, threaded, plus the STEP file write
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


# walltime-justified: native kernel work over seconds, threaded, plus the STEP file write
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


# walltime-justified: native kernel work over seconds, threaded, plus the STEP file write
def test_freecad_makes_a_part_and_exports_step(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export runs as a job through the FreeCAD provider's `run_job`: the runner starts `freecadcmd` in its own
    group, the job builds the part and writes the result, and the runner reads it back."""
    from benchhand_cad_app_freecad import runner
    from benchhand_provider import ExternalMissing

    try:
        runner.freecadcmd()
    except ExternalMissing as missing:
        pytest.skip(str(missing))
    script = tmp_path / "job.py"
    script.write_text(FREECAD_JOB, encoding="utf-8")
    environment = tmp_path / "environment"
    for folder in ("site", "user", "Mod"):
        (environment / folder).mkdir(parents=True)
    project = tmp_path / "project"
    out_dir = project / "out"
    out_dir.mkdir(parents=True)
    step = out_dir / "part.step"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    params = HookParamsBase.model_validate({"projectRoot": str(project), "outDir": str(out_dir), "input": {}})
    context = Context(
        Request(1, out_dir, frozenset({"artifacts"}), threading.Event()), lambda _method, _params: None
    )

    def export() -> JobResult:
        return runner.run_job("cad-app/drawing", script, params, context, environment)

    # `pedantic` returns the result of a final call made after measurement, so the digest below and `part.step` come
    # from the same export. Plain `benchmark(export)` returns the first call's result, and later calls rewrite the file.
    result = benchmark.pedantic(export, rounds=3)
    assert result.status.value == "ok", result.finding.message if result.finding else result
    assert result.result is not None
    (artifact,) = result.result.root.artifacts
    assert (artifact.path, artifact.role, artifact.media_type) == (str(step), "step", "model/step")
    assert artifact.bytes == step.stat().st_size > 0
    assert artifact.sha256 == hashlib.sha256(step.read_bytes()).hexdigest()
