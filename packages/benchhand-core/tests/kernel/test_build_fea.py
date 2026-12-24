# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved fea-beam built through a job directory with its load case solved and judged (design-v8.7 §6 Static
analysis; M3.17, bead bhn-ni4ib.18).

The kernel and the solver are in-process stand-ins for the ``kernel/build``, ``solver/mesh`` and ``solver/solve``
hooks. The solver answers each level with the values a test gives, as the host hands over a verified reply, so the
build's convergence study, its eligibility rules and its two checks run as they do on the real provider, whose own
suite (``providers/solver-calculix/tests``) and ``tests/test_fea_ccx.py`` run the real gmsh and ccx."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
)
from benchhand_core.checks.fea import LABEL
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import PinnedDistribution, Preflight
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import HOOK_MISSING, ProviderFailure, host_failure
from benchhand_core.providers.environments.key import EnvironmentKey
from project.save_support import World, saved, world

from kernel.test_build_job import FakeKernel
from kernel.test_build_reuse import KEYS, LINUX, Accessor, Kernel

FEA_BEAM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "fea-beam"
SUBJECT = "BEAM-0001/tip"
BOUNDS = {"min": [0.0, -5.0, -5.0], "max": [100.0, 5.0, 5.0]}
DIAGONAL = 100.99504938362078
"""The diagonal of the beam's bounds, √(100² + 10² + 10²) mm: level 1 meshes at a twentieth of it."""
ROLES = {"step": "step", "glb": "glb", "record": "part-build", "features": "features"}


def _artifact(out_dir: Path, path: str, role: str, data: bytes) -> VerifiedArtifact:
    name = Path(path).relative_to(out_dir).as_posix()
    (out_dir / name).parent.mkdir(parents=True, exist_ok=True)
    (out_dir / name).write_bytes(data)
    return VerifiedArtifact(
        name, "application/octet-stream", role, len(data), hashlib.sha256(data).hexdigest(), data
    )


class BeamKernel(FakeKernel):
    """Passes each part with a STEP, a GLB, a features document and a build record that gives its bounds, and
    assembles as ``test_build_job``'s stand-in does."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        rows: list[dict[str, Any]] = []
        artifacts: list[VerifiedArtifact] = []
        for part in stage.parts:
            outputs = part.outputs.model_dump(by_alias=True, exclude_none=True)
            for key, role in ROLES.items():
                data = (
                    json.dumps({"metrics": {"bounds_mm": BOUNDS}}).encode()
                    if key == "record"
                    else key.encode()
                )
                artifacts.append(_artifact(out_dir, outputs[key], role, data))
            record = Path(outputs["record"]).relative_to(out_dir).as_posix()
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record})
        kernel_id = {"name": kernel.value, "version": "0.13.0"}
        output = KernelBuildPartsOutput.model_validate({"stage": "parts", "kernel": kernel_id, "parts": rows})
        return KernelParts(f"kernel-{kernel.value}", output, tuple(artifacts))


def solved(  # noqa: PLR0913 - one level's values, each keyword-only
    displacement: float,
    stress: float | None = 5.0,
    *,
    nodes: int = 20000,
    outside: int = 12000,
    clearance: float | None = 40.0,
    code: str | None = None,
) -> dict[str, Any]:
    """A ``SolverSolveOutput`` of one level: its loads kept, unless ``code`` says they weren't."""
    output: dict[str, Any] = {
        "ccxVersion": "2.23",
        "nodes": nodes,
        "forces": [
            {"group": 2, "appliedN": [0, 0, -10], "expectedN": [0, 0, -10], "resultantN": [0, 0, -10]}
        ],
        "reactionN": [0, 0, 10],
        "nodesOutsideZone": outside,
    }
    if code is not None:
        return {**output, "code": code}
    output["maxDisplacementMm"] = displacement
    if stress is not None and outside:
        output["maxVonMisesMpa"] = stress
        if clearance is not None:
            output["peakClearanceMm"] = clearance
    return output


@dataclass
class FakeSolver:
    """Answers each ``solver/mesh`` with a mesh and its group map, unless ``mesh_reason`` names a refusal, and each
    ``solver/solve`` with the next of ``levels``: a ``SolverSolveOutput``, or a reason with no output. ``missing``
    answers every call as a host with no solver provider does."""

    levels: Sequence[dict[str, Any] | str] = ()
    mesh_reason: str | None = None
    missing: bool = False
    key: str | None = None
    calls: list[tuple[str, Path, Mapping[str, Any]]] = field(default_factory=list)

    def environment_key(self, out_dir: Path) -> str | None:
        """The tools' key its probe gives: ``key``, None by default, so nothing is keyed."""
        return self.key

    def call(self, method: str, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome | ProviderFailure:
        self.calls.append((method, out_dir, input))
        if self.missing:
            return host_failure(HOOK_MISSING, "no provider declares solver/mesh")
        if method == "solver/mesh":
            return self._mesh(out_dir, input)
        reply = self.levels[sum(1 for each in self.calls if each[0] == "solver/solve") - 1]
        if isinstance(reply, str):
            return HookOutcome("unknown", reply, {"coverage": {"status": "unknown"}})
        return HookOutcome("unknown", "one solve judges nothing", {"output": reply})

    def _mesh(self, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome:
        if self.mesh_reason is not None:
            return HookOutcome("fail", self.mesh_reason, {"coverage": {"status": "fail"}})
        groups = [{"id": each["id"], "nodes": 4, "elements": 2} for each in input["groups"]]
        output = {"gmshVersion": "4.15.0", "order": 2, "nodes": 100, "elements": 40, "groups": groups}
        mesh = _artifact(out_dir, input["mesh"], "mesh", b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n")
        group_map = _artifact(out_dir, input["groupMap"], "group-map", b'{"groups": []}')
        return HookOutcome("unknown", "a mesh judges nothing", {"output": output}, (mesh, group_map))

    def solves(self) -> int:
        return sum(1 for each in self.calls if each[0] == "solver/solve")


def beam(
    tmp_path: Path, mechanical: str = "e_mpa = 2000\nnu = 0.35\nstrength_mpa = 40\n"
) -> tuple[World, str]:
    """A saved copy of fea-beam, with a ``spec.md``, whose PETG has the ``[petg.mechanical]`` table
    ``mechanical``."""
    (tmp_path / "w").mkdir(parents=True)
    source = tmp_path / "fea-beam"
    shutil.copytree(FEA_BEAM, source)
    (source / "spec.md").write_text("# The beam\n\nA cantilever.\n", encoding="utf-8")
    text = (source / "materials.toml").read_text(encoding="utf-8")
    head = text.split("[petg.mechanical]")[0]
    (source / "materials.toml").write_text(f"{head}[petg.mechanical]\n{mechanical}", encoding="utf-8")
    project = world(tmp_path / "w", source=source)
    return project, saved(project.save("the beam")).version


def built(project: World, version: str, solver: FakeSolver) -> dict[str, CheckResult]:
    """The build's ``fea.strength`` and ``fea.stiffness`` results of the beam's load case, by check."""
    done = build_version(project.open(), BeamKernel(), BuildCall(version, new_ulid()), solver=solver)
    assert isinstance(done, BuildDone), done
    found = {each.check: each for each in done.checks if each.subject == SUBJECT}
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    assert [each for each in checks if each["subject"] == SUBJECT] == [
        found[name].model_dump(mode="json", exclude_none=True) for name in ("fea.strength", "fea.stiffness")
    ]
    return found


CONVERGING = [solved(1.90, 5.40), solved(1.98, 5.62), solved(2.00, 5.68)]
"""Three levels whose last two differ by 1.0 % in displacement and 1.1 % in stress: converged at level 3."""


def test_a_load_case_converges_once_both_values_change_by_under_3_percent_and_no_more_levels_run(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    solver = FakeSolver(CONVERGING)

    found = built(project, version, solver)

    assert solver.solves() == 3
    sizes = [each[2]["sizeMm"] for each in solver.calls if each[0] == "solver/mesh"]
    assert sizes == pytest.approx([DIAGONAL / 20, DIAGONAL / 30, DIAGONAL / 45])
    stiffness = found["fea.stiffness"]
    assert (stiffness.status.value, stiffness.reason) == ("pass", None)
    assert stiffness.measured is not None
    assert (stiffness.measured.quantity, stiffness.measured.value, stiffness.measured.unit.value) == (
        "displacement",
        2.0,
        "mm",
    )
    report = stiffness.report or {}
    assert report["status"] == "converged"
    assert [each["max_displacement_mm"] for each in report["levels"]] == [1.90, 1.98, 2.00]
    assert report["convergence"]["displacement_pct"] == pytest.approx(1.0)


def test_a_converged_eligible_stress_gives_the_safety_factor_and_fails_below_1_naming_it(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    strong = built(project, version, FakeSolver(CONVERGING))["fea.strength"]
    assert strong.measured is not None
    assert (strong.status.value, strong.measured.quantity, strong.measured.unit.value) == (
        "pass",
        "safety_factor",
        "dimensionless",
    )
    assert strong.measured.value == pytest.approx(40 / 5.68)

    weak_project, weak_version = beam(tmp_path / "weak", "e_mpa = 2000\nnu = 0.35\nstrength_mpa = 4\n")
    weak = built(weak_project, weak_version, FakeSolver(CONVERGING))["fea.strength"]
    assert weak.measured is not None
    assert (weak.status.value, weak.measured.value) == ("fail", pytest.approx(4 / 5.68))
    assert "safety factor 0.7042" in weak.message


def test_each_measured_value_carries_the_model_s_label(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    found = built(project, version, FakeSolver(CONVERGING))
    for name in ("fea.strength", "fea.stiffness"):
        assert LABEL in found[name].message
        assert (found[name].report or {})["label"] == LABEL


def test_a_stress_that_grows_at_every_level_is_not_converged_with_the_values_per_level_and_no_measured(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    growing = [solved(2.0, stress) for stress in (10.0, 12.0, 14.4, 17.3, 20.7)]
    solver = FakeSolver(growing)

    found = built(project, version, solver)

    assert solver.solves() == 5
    for name in ("fea.strength", "fea.stiffness"):
        result = found[name]
        assert (result.status.value, result.reason, result.measured) == ("unknown", "fea.not_converged", None)
        report = result.report or {}
        assert [each["max_von_mises_mpa"] for each in report["levels"]] == [10.0, 12.0, 14.4, 17.3, 20.7]
        assert "displacement_mm" not in report
        assert "level 5 at" in result.message


@pytest.mark.parametrize(
    ("solver", "code"),
    [
        (FakeSolver(["fea.solver_failed: ccx exited with 1"]), "fea.solver_failed"),
        (FakeSolver(["fea.timeout: ccx passed its bound of 1800 s"]), "fea.timeout"),
        (FakeSolver([solved(2.0, code="fea.load_mismatch")]), "fea.load_mismatch"),
        (FakeSolver(mesh_reason="fea.feature_unknown: load_end lies on no face"), "fea.feature_unknown"),
        (FakeSolver(mesh_reason="fea.mesh_failed: gmsh exited with 1"), "fea.mesh_failed"),
        (FakeSolver(["ccx said something no code names"]), "fea.solver_failed"),
        (FakeSolver(missing=True), "fea.solver_missing"),
    ],
    ids=[
        "ccx-exits-1",
        "timeout",
        "load-mismatch",
        "feature-unknown",
        "mesh-failed",
        "unnamed",
        "no-provider",
    ],
)
def test_a_solve_that_fails_leaves_both_checks_unknown_with_its_code_and_no_measured(
    tmp_path: Path, solver: FakeSolver, code: str
) -> None:
    project, version = beam(tmp_path)
    found = built(project, version, solver)
    for name in ("fea.strength", "fea.stiffness"):
        assert (found[name].status.value, found[name].reason, found[name].measured) == ("unknown", code, None)


def test_a_material_without_strength_mpa_gives_strength_material_missing_and_keeps_the_stiffness(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path, "e_mpa = 2000\nnu = 0.35\n")
    found = built(project, version, FakeSolver(CONVERGING))
    strength, stiffness = found["fea.strength"], found["fea.stiffness"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.material_missing",
        None,
    )
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.value) == ("pass", 2.0)


def test_a_material_without_its_elastic_data_solves_nothing_and_both_checks_read_material_missing(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path, "strength_mpa = 40\n")
    solver = FakeSolver(CONVERGING)
    found = built(project, version, solver)
    assert solver.calls == []
    for name in ("fea.strength", "fea.stiffness"):
        assert (found[name].reason, found[name].measured) == ("fea.material_missing", None)


@pytest.mark.parametrize(
    ("finest", "reason"),
    [
        (solved(2.0, None, outside=0), "region_empty"),
        (solved(2.0, 5.68, nodes=20000, outside=1999), "region_small"),
        (solved(2.0, 5.68, nodes=8000, outside=999), "region_small"),
        (solved(2.0, 5.68, clearance=5.0 + DIAGONAL / 20), "peak_at_zone_edge"),
        (solved(2.0, 5.68, clearance=None), "peak_at_zone_edge"),
    ],
    ids=[
        "ear-wholly-inside-the-zone",
        "kept-share-under-10-percent",
        "under-1000-kept",
        "peak-at-edge",
        "no-clearance",
    ],
)
def test_a_converged_stress_that_isn_t_strength_evidence_gives_strength_ineligible_and_keeps_the_stiffness(
    tmp_path: Path, finest: dict[str, Any], reason: str
) -> None:
    project, version = beam(tmp_path)
    before = {**finest, "maxDisplacementMm": 1.98}
    if "maxVonMisesMpa" in before:
        before["maxVonMisesMpa"] = 5.62
    found = built(project, version, FakeSolver([before, finest]))
    strength, stiffness = found["fea.strength"], found["fea.stiffness"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_ineligible",
        None,
    )
    assert (strength.report or {})["eligibility"]["reason"] == reason
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.value) == ("pass", 2.0)


def test_a_peak_just_beyond_one_coarse_element_from_the_zone_s_edge_is_strength_evidence(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    edge = 5.0 + DIAGONAL / 20
    levels = [solved(1.98, 5.62, clearance=edge + 0.01), solved(2.0, 5.68, clearance=edge + 0.01)]
    strength = built(project, version, FakeSolver(levels))["fea.strength"]
    assert (strength.status.value, strength.reason) == ("pass", None)


def test_a_build_without_a_solver_leaves_both_checks_not_built(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    done = build_version(project.open(), BeamKernel(), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone), done
    found = {each.check: each.reason for each in done.checks if each.subject == SUBJECT}
    assert found == {"fea.strength": "check.not_built", "fea.stiffness": "check.not_built"}


class SolverAccessor(Accessor):
    """The reuse suite's accessor, which also keys ``solver-calculix`` over its own wheel."""

    def preflight(self, name: str) -> Preflight:
        if name != "solver-calculix":
            return super().preflight(name)
        wheel = PinnedDistribution("benchhand-solver-calculix", "0.3.0", ("2" * 64,))
        return Preflight(name, EnvironmentKey("5" * 64), (wheel,), (), LINUX)


def _cached_build(
    project: World, version: str, solver: FakeSolver
) -> tuple[BuildDone, dict[str, CheckResult]]:
    call = BuildCall(version, new_ulid())
    done = build_version(project.open(), Kernel(), call, SolverAccessor(dict(KEYS)), solver)
    assert isinstance(done, BuildDone), done
    return done, {each.check: each for each in done.checks if each.subject == SUBJECT}


def _resave(project: World, path: str, old: str, new: str) -> str:
    file = project.folder / path
    file.write_text(file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return saved(project.save(f"edit {path}")).version


def _spec_only(project: World) -> str:
    return _resave(project, "spec.md", "A cantilever.", "A held beam.")


def test_a_second_version_that_changes_only_spec_md_reuses_the_solve_and_starts_no_solver(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    first, measured = _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    assert [row["state"] for row in first.rows] == ["built"]

    again = FakeSolver(CONVERGING, key="tools-1")
    later, reused = _cached_build(project, _spec_only(project), again)

    assert [row["state"] for row in later.rows] == ["reused"]
    assert again.calls == []
    for name in ("fea.strength", "fea.stiffness"):
        assert reused[name].model_dump(exclude={"message"}) == measured[name].model_dump(exclude={"message"})


def test_a_changed_strength_mpa_misses_the_cache_and_solves_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))

    again = FakeSolver(CONVERGING, key="tools-1")
    weaker = _resave(project, "materials.toml", "strength_mpa = 40", "strength_mpa = 8")
    later, found = _cached_build(project, weaker, again)

    assert [row["state"] for row in later.rows] == ["built"]
    assert again.solves() == 3
    strength = found["fea.strength"].measured
    assert strength is not None
    assert strength.value == pytest.approx(8 / 5.68)


def test_other_solver_tools_miss_the_cache_and_solve_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    again = FakeSolver(CONVERGING, key="tools-2")
    later, _ = _cached_build(project, _spec_only(project), again)
    assert ([row["state"] for row in later.rows], again.solves()) == (["built"], 3)


def test_a_part_whose_solve_failed_is_stored_under_no_key_and_solves_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(["fea.timeout: ccx passed its bound"], key="tools-1"))
    again = FakeSolver(CONVERGING, key="tools-1")
    later, found = _cached_build(project, _spec_only(project), again)
    assert ([row["state"] for row in later.rows], again.solves()) == (["built"], 3)
    assert found["fea.stiffness"].status.value == "pass"
