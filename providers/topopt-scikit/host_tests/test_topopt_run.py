# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The topology run end to end, with the real providers (design-v8.7 §6 Topology optimisation; O25, C-25, C-42, K-3;
M3.21, bead bhn-ni4ib.22).

The design space is ``topopt-cantilever``: a 120 x 40 x 10 mm block, x along its length, held at the end face x = 0,
with 100 N down (-y) on the 10 mm strip at the lower edge of the end face x = 120, and a pad of the top face, from
x = 50 to 70, to keep. gmsh writes its STEP, with the strip and the pad as faces of their own, and the core runs the
whole flow on it as ``benchhand`` does from this checkout: the shipped ``solver-calculix`` and ``topopt-scikit`` manifests
and locks, each built into its own environment, gmsh meshing the STEP at 5 mm, the core's copy of that mesh, scikit-topt
on it and the record beside the field. The two environments need the network and a minute or more on a cold cache.

They need a gmsh of a version ``solver-calculix`` accepts: one in the managed FreeCAD install, or on PATH. With
``BENCHHAND_TEST_GMSH_FROM_FREECAD=1``, as ``freecad-qualification.yml`` sets it, only the managed install's gmsh
counts, and the tests fail rather than skip without it."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.project.part_schema import LoadCase
from benchhand_contracts.models.provider.protocol_schema import SolverElasticMaterial
from benchhand_core.env.solvers import pinned_installs
from benchhand_core.freecad.host import Host
from benchhand_core.middleware.step import ToolReport
from benchhand_core.topopt import TopoptOutcome, TopoptRequest, run_topopt
from support import checkout_edge

BUNDLE_ONLY = "BENCHHAND_TEST_GMSH_FROM_FREECAD"
RECORD_SCHEMA = "https://benchhand.dev/contracts/solver/topopt.schema.json"
UV = shutil.which("uv")
PART = "BLOCK-0001"
MAX_WAIT_S = 1800


def _gmsh() -> Path | None:
    installs, _ = pinned_installs(Host.current())
    bundled = [bin_folder / "gmsh" for _, bin_folder in installs if (bin_folder / "gmsh").is_file()]
    if bundled:
        return bundled[0]
    found = None if os.environ.get(BUNDLE_ONLY) == "1" else shutil.which("gmsh")
    return None if found is None else Path(found)


GMSH = _gmsh()
pytestmark = [
    pytest.mark.skipif(UV is None, reason="needs uv"),
    pytest.mark.skipif(GMSH is None and os.environ.get(BUNDLE_ONLY) != "1", reason="needs a gmsh"),
]

GEOMETRY = """SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 120, 40, 10};
Point(101) = {120, 0, 0}; Point(102) = {120, 10, 0}; Point(103) = {120, 10, 10}; Point(104) = {120, 0, 10};
Line(101) = {101, 102}; Line(102) = {102, 103}; Line(103) = {103, 104}; Line(104) = {104, 101};
Curve Loop(101) = {101, 102, 103, 104}; Plane Surface(101) = {101};
Point(201) = {50, 40, 0}; Point(202) = {70, 40, 0}; Point(203) = {70, 40, 10}; Point(204) = {50, 40, 10};
Line(201) = {201, 202}; Line(202) = {202, 203}; Line(203) = {203, 204}; Line(204) = {204, 201};
Curve Loop(201) = {201, 202, 203, 204}; Plane Surface(201) = {201};
BooleanFragments{ Volume{1}; Delete; }{ Surface{101, 201}; Delete; }
Save "block.step";
"""
"""The block, with its end face at x = 120 cut so the strip y = 0 to 10 is a face, and its top face cut so the pad
x = 50 to 70 is one."""
FEATURES = {
    "format": "benchhand.features/1",
    "parts": {
        PART: {
            "features": {
                name: {
                    "kind": "plane_face",
                    "locator": {"patches": [{"normal": normal, "point_mm": point, "support_type": "plane"}]},
                    "source": "drawing_features",
                }
                for name, normal, point in (
                    ("fixed_end", [-1.0, 0.0, 0.0], [0.0, 20.0, 5.0]),
                    ("load_strip", [1.0, 0.0, 0.0], [120.0, 5.0, 5.0]),
                    ("top_pad", [0.0, 1.0, 0.0], [60.0, 40.0, 5.0]),
                )
            }
        }
    },
}


def _block_step(folder: Path) -> Path:
    assert GMSH is not None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "block.geo").write_text(GEOMETRY, encoding="utf-8")
    environ = {**os.environ, "HOME": str(folder), "TMPDIR": str(folder)}
    subprocess.run(  # noqa: S603 - the gmsh the lookup found, on a script of this test
        [str(GMSH), str(folder / "block.geo"), "-parse_and_exit", "-v", "0"],
        cwd=folder,
        env=environ,
        check=True,
        capture_output=True,
        timeout=120,
    )
    return folder / "block.step"


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[TopoptOutcome, Path]]:
    """The cantilever run three times on one host: twice to convergence, and once stopped at 20 iterations, short of the 44 it needs. Each
    outcome with its destination folder."""
    root = tmp_path_factory.mktemp("topopt")
    monkeypatch = pytest.MonkeyPatch()
    try:
        assert GMSH is not None
        installs, _ = pinned_installs(Host.current())
        monkeypatch.setenv("PATH", f"{GMSH.parent}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv(
            "BENCHHAND_FREECAD_ROOT", str(Host.current().managed_root if installs else root / "no-freecad")
        )
        step = _block_step(root / "geometry")
        features = root / "geometry" / "block.features.json"
        features.write_text(json.dumps(FEATURES), encoding="utf-8")
        edge = checkout_edge(root, monkeypatch)
        host = edge.providers
        assert host is not None
        request = TopoptRequest(
            part=PART,
            step=step,
            features=features,
            material=SolverElasticMaterial.model_validate({"eMpa": 2000, "nu": 0.35}),
            cases=[
                LoadCase.model_validate(
                    {
                        "id": "tip",
                        "fixed": ["fixed_end"],
                        "forces": [{"feature": "load_strip", "n": [0, -100, 0]}],
                    }
                )
            ],
            keep=["top_pad"],
            size_mm=5.0,
            volume_fraction=0.4,
            filter_radius_mm=7.5,
            max_iterations=200,
            destination=root / "first",
        )
        work = root / "work"
        work.mkdir()
        done: dict[str, tuple[TopoptOutcome, Path]] = {}
        try:
            for name, changes in (
                ("first", {}),
                ("second", {"destination": root / "second"}),
                ("short", {"destination": root / "short", "max_iterations": 20}),
            ):
                asked = replace(request, **changes)
                done[name] = (
                    run_topopt(host, ToolReport(edge.context()), asked, work),
                    asked.destination,
                )
        finally:
            host.close()
        return done
    finally:
        monkeypatch.undo()


def _record(destination: Path) -> dict[str, object]:
    return json.loads((destination / "density.record.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_the_cantilever_converges_within_200_iterations_to_the_volume_target_with_a_compliance_below_its_start(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    outcome, destination = runs["first"]
    assert outcome.finding is None, outcome.finding
    record = _record(destination)
    assert violations(RECORD_SCHEMA, record) == []
    assert record["converged"] is True and "code" not in record
    assert 1 <= record["iterations"] <= 200  # type: ignore[operator]
    assert abs(record["achievedVolumeFraction"] - 0.4) <= 0.004  # type: ignore[operator]
    compliance = record["compliance"]
    assert compliance[-1] < compliance[0]  # type: ignore[index]
    assert 0.0 <= record["density"]["min"] <= record["density"]["max"] <= 1.0  # type: ignore[index]


def test_the_record_names_the_mesh_digest_the_version_the_part_the_load_cases_and_the_keep_set(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    _, destination = runs["first"]
    record = _record(destination)
    mesh = record["mesh"]
    assert isinstance(mesh, dict)
    assert len(mesh["sha256"]) == 64
    assert record["part"] == PART
    assert record["library"] == {"name": "scikit-topt", "version": "0.3.15"}
    assert record["units"] == {"length": "mm", "force": "N", "stress": "MPa"}
    assert record["cases"] == [
        {"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}
    ]
    assert record["keep"] == [{"group": 3, "feature": "top_pad"}]
    assert [(each["id"], each["role"], each["feature"]) for each in mesh["groups"]] == [
        (1, "held", "fixed_end"),
        (2, "loaded", "load_strip"),
        (3, "keep", "top_pad"),
    ]
    assert all(each["nodes"] > 0 and each["elements"] > 0 for each in mesh["groups"])
    assert record["field"]["sha256"] == hashlib.sha256((destination / "density.vtu").read_bytes()).hexdigest()  # type: ignore[index]


def test_two_runs_give_the_same_units_groups_mesh_quality_density_bounds_and_achieved_fraction(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    first, second = (_record(runs[name][1]) for name in ("first", "second"))
    for key in ("units", "mesh", "density", "achievedVolumeFraction", "cases", "keep"):
        assert first[key] == second[key], key
    assert (runs["first"][1] / "density.record.json").read_bytes() == (
        runs["second"][1] / "density.record.json"
    ).read_bytes()


def test_the_field_is_one_vtu_with_one_value_for_each_element_and_no_step_stl_or_glb_is_written(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    outcome, destination = runs["first"]
    assert outcome.record is not None
    assert sorted(path.name for path in destination.iterdir()) == ["density.record.json", "density.vtu"]
    assert outcome.record.field.elements == outcome.record.mesh.elements
    assert (destination / "density.vtu").read_bytes().startswith(b"<?xml")
    work = runs["first"][1].parent / "work"
    assert list(work.iterdir()) == []  # the scratch folder of each run is gone, with its meshes


def test_a_run_stopped_before_it_converges_returns_its_field_with_topopt_not_converged(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    outcome, destination = runs["short"]
    assert outcome.finding is None, outcome.finding
    record = _record(destination)
    assert (record["converged"], record["code"], record["iterations"]) == (False, "topopt.not_converged", 20)
    assert (destination / "density.vtu").is_file()
