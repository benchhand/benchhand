# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The topology run end to end, with the real providers (design-v8.7 §6 Topology optimisation; O25, C-25, C-42, K-3;
M3.21, bead bhn-ni4ib.22).

The design space is ``topopt-cantilever``: a 120 x 40 x 10 mm block, x along its length, held at the end face x = 0,
with 100 N down (-y) on the 10 mm strip at the lower edge of the end face x = 120, and a pad of the top face, from
x = 50 to 70, to keep. The block is saved as a made part with that load case, and gmsh writes its STEP, with the strip
and the pad as faces of their own, into a build job directory of the part with its features document and the receipt
that lists both (``support.hand_built``), and the core
runs the whole flow on that build as ``benchhand`` does from this checkout: the shipped ``solver-calculix`` and
``topopt-scikit`` manifests and locks, each built into its own environment, the core's copy of the built STEP, gmsh
meshing it at 5 mm, the core's copy of that mesh, scikit-topt on it and the record published with the field. The two
environments need the network and a minute or more on a cold cache.

The run is made four times on one host: twice to convergence at a volume fraction of 0.4, which two runs compare on the
units, groups, mesh counts and quality, density bounds and achieved fraction (K-3), never on their bytes; once stopped
after its first iteration, which can't converge, since the criteria compare two; and once at a volume fraction of 1,
stopped after its first iteration, whose field is solid and whose compliance is the stiff block's own. The compliance of a uniform
density of 0.4 on that mesh is that one over the stiffness SIMP gives a density of 0.4, ``E_MIN + (1 - E_MIN) * 0.4 **
3`` of the solid's, since the stiffness of every element scales by the same share.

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
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.project.part_schema import LoadCase
from benchhand_contracts.models.provider.protocol_schema import SolverElasticMaterial
from benchhand_core.env.solvers import pinned_installs
from benchhand_core.freecad.host import Host
from benchhand_core.middleware.step import ToolReport
from benchhand_core.topopt import TopoptOutcome, TopoptRequest, run_topopt
from support import checkout_edge, hand_built

BUNDLE_ONLY = "BENCHHAND_TEST_GMSH_FROM_FREECAD"
RECORD_SCHEMA = "https://benchhand.dev/contracts/solver/topopt.schema.json"
UV = shutil.which("uv")
PART = "BLOCK-0001"
TIP = {"id": "tip", "fixed": ["fixed_end"], "forces": [{"feature": "load_strip", "n": [0, -100, 0]}]}
TIP_TOML = '\n[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_strip", n = [0, -100, 0] }]\n'
"""The saved part's ``tip`` case, which the run is asked for."""
MAX_WAIT_S = 1800
PENALTY, E_MIN = 3.0, 1e-3
"""SIMP's power and the void's share of the stiffness, ``benchhand_topopt_scikit.run``'s ``PENALTY`` and
``E_MIN_COEFF``: an element of density ``rho`` is ``E_MIN + (1 - E_MIN) * rho ** PENALTY`` of the material's."""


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
    """The cantilever run four times on one host (the module's docstring), each outcome with its run folder."""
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
        edge = checkout_edge(root, monkeypatch, v8=True)
        host = edge.providers
        assert host is not None
        files = (step.read_bytes(), json.dumps(FEATURES).encode())
        source = hand_built(host.project_root, PART, files, TIP_TOML)
        request = TopoptRequest(
            source=source,
            material=SolverElasticMaterial.model_validate({"eMpa": 2000, "nu": 0.35}),
            cases=[LoadCase.model_validate(TIP)],
            keep=["top_pad"],
            size_mm=5.0,
            volume_fraction=0.4,
            filter_radius_mm=7.5,
            max_iterations=200,
        )
        work = root / "work"
        work.mkdir()
        done: dict[str, tuple[TopoptOutcome, Path]] = {}
        try:
            for name, changes in (
                ("first", {}),
                ("second", {}),
                ("short", {"max_iterations": 1}),
                ("solid", {"volume_fraction": 1.0, "max_iterations": 1}),
            ):
                outcome = run_topopt(host, ToolReport(edge.context()), replace(request, **changes), work)
                assert outcome.field is not None, (name, outcome.finding)
                done[name] = (outcome, outcome.field.parent)
        finally:
            host.close()
        return done
    finally:
        monkeypatch.undo()


def _record(destination: Path) -> dict[str, Any]:
    return json.loads((destination / "density.record.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _root(destination: Path) -> Path:
    """The fixture's folder, from a run folder ``<root>/project/.benchhand/cache/topopt/<run>``."""
    return destination.parents[4]


def _saved_commit(project: Path) -> str:
    """The version commit of the project's one save, ``support.hand_built``'s."""
    found = subprocess.run(  # noqa: S603 - git on the test's own repository
        ["git", "-C", str(project), "rev-parse", "v0.1.0^{commit}"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return found.stdout.strip()


def test_the_cantilever_converges_within_200_iterations_to_the_volume_target(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    outcome, destination = runs["first"]
    assert outcome.finding is None, outcome.finding
    record = _record(destination)
    assert violations(RECORD_SCHEMA, record) == []
    assert record["converged"] is True and "code" not in record
    assert 2 <= record["iterations"] <= 200
    assert abs(record["achievedVolumeFraction"] - 0.4) <= 0.004
    assert 0.0 <= record["density"]["min"] <= record["density"]["max"] <= 1.0


def test_the_final_compliance_is_below_that_of_a_uniform_density_of_0_4_on_the_same_mesh(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    """The uniform density's compliance is the solid run's over the stiffness SIMP gives a density of 0.4."""
    record, solid = _record(runs["first"][1]), _record(runs["solid"][1])
    assert solid["mesh"] == record["mesh"]
    solid_bounds = (solid["density"]["min"], solid["density"]["max"], solid["achievedVolumeFraction"])
    assert solid_bounds == pytest.approx((1.0, 1.0, 1.0), abs=1e-9)  # the inverse projection's rounding of 1
    uniform = solid["compliance"][0] / (E_MIN + (1 - E_MIN) * 0.4**PENALTY)
    assert record["compliance"][-1] < uniform


def test_the_record_names_the_mesh_digest_the_version_the_part_the_load_cases_and_the_keep_set(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    _, destination = runs["first"]
    record = _record(destination)
    mesh = record["mesh"]
    assert len(mesh["sha256"]) == 64
    assert record["part"] == PART
    assert record["source"] == {
        "versionCommit": _saved_commit(_root(destination) / "project"),
        "stepSha256": hashlib.sha256(
            (_root(destination) / "geometry" / "block.step").read_bytes()
        ).hexdigest(),
        "featuresSha256": hashlib.sha256(json.dumps(FEATURES).encode()).hexdigest(),
    }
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
    assert record["field"]["sha256"] == hashlib.sha256((destination / "density.vtu").read_bytes()).hexdigest()


def test_two_runs_give_the_same_units_groups_mesh_quality_density_bounds_and_achieved_fraction(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    first, second = (_record(runs[name][1]) for name in ("first", "second"))
    assert runs["first"][1] != runs["second"][1]
    for key in ("units", "density", "achievedVolumeFraction", "cases", "keep", "source"):
        assert first[key] == second[key], key
    digests = ("sha256", "groupMapSha256")
    assert {key: value for key, value in first["mesh"].items() if key not in digests} == {
        key: value for key, value in second["mesh"].items() if key not in digests
    }


def test_the_field_is_one_vtu_with_one_value_for_each_element_and_no_step_stl_or_glb_is_written(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    outcome, destination = runs["first"]
    assert outcome.record is not None
    assert sorted(path.name for path in destination.iterdir()) == ["density.record.json", "density.vtu"]
    assert outcome.record.field.elements == outcome.record.mesh.elements
    assert (destination / "density.vtu").read_bytes().startswith(b"<?xml")
    assert destination.parent == _root(destination).joinpath("project", ".benchhand", "cache", "topopt")
    assert (
        list((_root(destination) / "work").iterdir()) == []
    )  # the scratch folder of each run is gone, with its copies and meshes


def test_a_run_stopped_before_it_converges_returns_its_field_with_topopt_not_converged(
    runs: dict[str, tuple[TopoptOutcome, Path]],
) -> None:
    """Stopped after one iteration, which can't converge: the criteria compare two."""
    outcome, destination = runs["short"]
    assert outcome.finding is None, outcome.finding
    record = _record(destination)
    assert (record["converged"], record["code"], record["iterations"]) == (False, "topopt.not_converged", 1)
    assert (destination / "density.vtu").is_file()
