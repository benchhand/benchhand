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
import os
import shutil
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildAssembleInput,
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_core.checks import fea
from benchhand_core.checks.fea import LABEL, results
from benchhand_core.kernel import build_job
from benchhand_core.kernel.assemble_stage import KernelAssembly
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.fea_stage import solved_sha256
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import PinnedDistribution, Preflight
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import HOOK_MISSING, PROVIDER_TIMEOUT, ProviderFailure, host_failure
from benchhand_core.providers.environments.key import EnvironmentKey, LaunchedEnvironment
from benchhand_provider import contract
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from kernel.field_image_support import caption, field_png
from kernel.test_build_job import FakeKernel
from kernel.test_build_reuse import KEYS, LINUX, Accessor, Kernel

FEA_BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"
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
    applied: Sequence[float] = (0, 0, -10),
    ccx: str = "2.23",
    bands: Sequence[tuple[int, int, float | None]] | None = ((1, 400, 2.0), (2, 300, 1.0)),
) -> dict[str, Any]:
    """A ``SolverSolveOutput`` of one level of the one force ``applied`` on group 2, solved by the ccx ``ccx``: its
    loads kept, unless ``code`` says they weren't. Beside a stress, ``bands`` gives each band's group, nodes and
    stress, by default well below the peak round both the held group 1 and the loaded group 2."""
    force = list(applied)
    output: dict[str, Any] = {
        "ccxVersion": ccx,
        "nodes": nodes,
        "forces": [{"group": 2, "appliedN": force, "expectedN": force, "resultantN": force}],
        "reactionN": [-each for each in force],
        "nodesOutsideZone": outside,
    }
    if code is not None:
        return {**output, "code": code}
    output["maxDisplacementMm"] = displacement
    if stress is not None and outside:
        output["maxVonMisesMpa"] = stress
        if clearance is not None:
            output["peakClearanceMm"] = clearance
        if bands is not None:
            output["bands"] = [_band(*each) for each in bands]
    return output


def _band(group: int, nodes: int, stress: float | None) -> dict[str, Any]:
    band: dict[str, Any] = {"group": group, "nodes": nodes}
    return band if stress is None else {**band, "maxVonMisesMpa": stress}


def identity(input: Mapping[str, Any]) -> str:
    """The ``solvedSha256`` of a solve of ``input``, worked out as the protocol defines it and as the provider does,
    from the bytes of the mesh and the group map the request names."""

    def numbers(*values: float) -> bytes:
        return b"".join(struct.pack(">d", float(value) + 0.0) for value in values)

    material, held, forces = input["material"], input["held"], input["forces"]
    data = [
        b"benchhand.solver-solve/1\n",
        hashlib.sha256(Path(input["mesh"]).read_bytes()).digest(),
        hashlib.sha256(Path(input["groupMap"]).read_bytes()).digest(),
        numbers(material["eMpa"], material["nu"]),
        struct.pack(">I", len(held)),
        *(struct.pack(">I", group) for group in held),
        struct.pack(">I", len(forces)),
        *(struct.pack(">I", force["group"]) + numbers(*force["forceN"]) for force in forces),
        numbers(input["excludeMm"]),
    ]
    return hashlib.sha256(b"".join(data)).hexdigest()


@dataclass
class FakeSolver:
    """Answers each ``solver/mesh`` with a mesh of the level's size and its group map, unless ``mesh_reason`` names
    a refusal, and each ``solver/solve`` with the next of ``levels``: a ``SolverSolveOutput``, or a reason with no
    output. ``missing`` answers every call as a host with no solver provider does, and ``failure`` each solve as a
    host failure of that diagnostic. ``same_mesh`` gives one mesh's bytes at every size. Its probe gives ``key``,
    then ``later_key`` from the second probe on, when one is set; ``on_probe`` and ``on_solve`` run before the
    probe and each solve answer, with the count of such calls so far and the call's folder. ``features`` keeps the
    bytes of the features document each mesh request named. Each solve reply names the identity of the request it
    answers, unless ``replay`` maps its solve's number to an earlier one's, whose reply it gives again as it was, or
    ``unbound`` holds its number, when it names none."""

    levels: Sequence[dict[str, Any] | str] = ()
    mesh_reason: str | None = None
    missing: bool = False
    key: str | None = None
    later_key: str | None = None
    same_mesh: bool = False
    failure: str | None = None
    render_failure: str | None = None
    """A reason every ``solver/render`` gives as a ``fail``, with no picture."""
    draws: Callable[[dict[str, Any], dict[str, Any]], bytes] | None = None
    """What a ``solver/render`` request, and the reply's output, are answered with as the PNG's bytes, when not the
    picture :func:`field_png` makes of what the request asks."""
    on_probe: Callable[[int, Path], None] | None = None
    on_solve: Callable[[int, Path], None] | None = None
    replay: Mapping[int, int] = field(default_factory=dict)
    unbound: frozenset[int] = frozenset()
    calls: list[tuple[str, Path, Mapping[str, Any]]] = field(default_factory=list)
    replies: dict[int, dict[str, Any]] = field(default_factory=dict)
    features: list[bytes] = field(default_factory=list)
    probes: int = 0

    def environment_key(self, out_dir: Path) -> str | None:
        """The tools' key its probe gives, the sha256 of ``key``, as the provider's probe digests its tools; None by
        default, so nothing is keyed."""
        self.probes += 1
        if self.on_probe is not None:
            self.on_probe(self.probes, out_dir)
        found = self.later_key if self.probes > 1 and self.later_key is not None else self.key
        return None if found is None else hashlib.sha256(found.encode()).hexdigest()

    def call(self, method: str, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome | ProviderFailure:
        self.calls.append((method, out_dir, input))
        if self.missing:
            return host_failure(HOOK_MISSING, "no provider declares solver/mesh")
        if method == "solver/mesh":
            return self._mesh(out_dir, input)
        if method == "solver/render":
            return self._render(out_dir, input)
        if self.on_solve is not None:
            self.on_solve(self.solves(), out_dir)
        if self.failure is not None:
            return host_failure(self.failure, "the hook solver/solve passed its deadline of 1800 s")
        count = self.solves()
        reply = self.levels[count - 1]
        if isinstance(reply, str):
            return HookOutcome("unknown", reply, {"coverage": {"status": "unknown"}})
        stamped = reply if count in self.unbound else {"solvedSha256": identity(input), **reply}
        if count in self.replay:
            stamped = self.replies[self.replay[count]]
        self.replies[count] = stamped
        kept = (
            (_artifact(out_dir, input["results"], "results", b"frd %d" % count),)
            if "results" in input
            else ()
        )
        return HookOutcome("unknown", "one solve judges nothing", {"output": stamped}, kept)

    def _render(self, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome:
        if self.render_failure is not None:
            return HookOutcome("unknown", self.render_failure, {"coverage": {"status": "unknown"}})
        lines = caption(input["level"], input["converged"])
        output = {
            "solvedSha256": identity(input["solve"]),
            "scaleFactor": 5.04,
            "caption": lines,
            "width": 1,
            "height": 1,
        }
        data = field_png(lines) if self.draws is None else self.draws(dict(input), output)
        picture = _artifact(out_dir, input["image"], "image", data)
        return HookOutcome("unknown", "a picture judges nothing", {"output": output}, (picture,))

    def _mesh(self, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome:
        self.features.append(Path(input["features"]).read_bytes())
        if self.mesh_reason is not None:
            return HookOutcome("fail", self.mesh_reason, {"coverage": {"status": "fail"}})
        groups = [{"id": each["id"], "nodes": 4, "elements": 2} for each in input["groups"]]
        output = {"gmshVersion": "4.15.0", "order": 2, "nodes": 100, "elements": 40, "groups": groups}
        size = b"" if self.same_mesh else f"$Size\n{input['sizeMm']!r}\n".encode()
        mesh = _artifact(out_dir, input["mesh"], "mesh", b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n" + size)
        group_map = _artifact(out_dir, input["groupMap"], "group-map", json.dumps(input["groups"]).encode())
        return HookOutcome("unknown", "a mesh judges nothing", {"output": output}, (mesh, group_map))

    def solves(self) -> int:
        return sum(1 for each in self.calls if each[0] == "solver/solve")


def beam(
    tmp_path: Path,
    mechanical: str = "e_mpa = 2000\nnu = 0.35\nstrength_mpa = 40\n",
    part: Callable[[str], str] | None = None,
) -> tuple[World, str]:
    """A saved copy of fea-beam, with a ``spec.md``, whose PETG has the ``[petg.mechanical]`` table
    ``mechanical``, and whose ``part.toml`` is the text ``part`` gives of the fixture's."""
    (tmp_path / "w").mkdir(parents=True)
    source = tmp_path / "fea-beam"
    shutil.copytree(FEA_BEAM, source)
    if part is not None:
        toml = source / "parts/BEAM-0001/part.toml"
        toml.write_text(part(toml.read_text(encoding="utf-8")), encoding="utf-8")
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


def test_a_converged_eligible_stress_gives_only_the_regional_safety_factor_and_fails_below_1_naming_it(
    tmp_path: Path,
) -> None:
    """FEA reads no stress inside the zones, so a regional factor of 7 credits nothing for the whole part (bead
    bhn-1n1pz); one below 1 shows the part fails."""
    project, version = beam(tmp_path)
    strong = built(project, version, FakeSolver(CONVERGING))["fea.strength"]
    assert (strong.status.value, strong.reason, strong.measured) == ("unknown", "fea.strength_regional", None)
    report = strong.report or {}
    assert report["regional_safety_factor"] == pytest.approx(40 / 5.68)
    assert "safety_factor" not in report
    assert report["zone"] == {"exclude_mm": 5.0, "features": ["fixed_end", "load_end"]}

    weak_project, weak_version = beam(tmp_path / "weak", "e_mpa = 2000\nnu = 0.35\nstrength_mpa = 4\n")
    weak = built(weak_project, weak_version, FakeSolver(CONVERGING))["fea.strength"]
    assert weak.measured is not None
    assert (weak.status.value, weak.measured.quantity, weak.measured.value) == (
        "fail",
        "safety_factor",
        pytest.approx(4 / 5.68),
    )
    assert (weak.report or {})["regional_safety_factor"] == pytest.approx(4 / 5.68)
    # bhn-5p7ka: the fail types the factor of 1 it fell under; the unknown judged no factor, so it has none.
    assert (
        strong.limit,
        weak.limit is not None and weak.limit.model_dump(mode="json", exclude_none=True),
    ) == (
        None,
        {"quantity": "safety_factor", "comparison": "at_least", "value": 1.0, "unit": "dimensionless"},
    )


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


def test_a_ladder_whose_next_level_would_pass_the_node_budget_stops_there_and_says_why(
    tmp_path: Path,
) -> None:
    """bhn-6tdl8: the owner's ``hold`` case climbed all five levels, the last one 548.6 s of solve, and never
    converged. A ladder whose next level's predicted nodes, the last level's times its growth, pass
    ``NODE_BUDGET`` stops at the level it reached: ``not_converged``, ``stopped`` ``node_budget``, and the checks'
    message says so; it meshes and solves no further level (on main all five ran). A ladder that converges says
    ``converged``, and one whose levels ran out ``levels``."""
    project, version = beam(tmp_path)
    budget = fea.NODE_BUDGET
    climbing = [
        solved(2.0, stress, nodes=nodes) for stress, nodes in ((10.0, budget // 20), (12.0, budget // 4))
    ]
    solver = FakeSolver(climbing)

    found = built(project, version, solver)

    assert solver.solves() == 2
    assert [each[0] for each in solver.calls].count("solver/mesh") == 2
    for name in ("fea.strength", "fea.stiffness"):
        result = found[name]
        assert (result.status.value, result.reason, result.measured) == ("unknown", "fea.not_converged", None)
        assert ((result.report or {})["status"], (result.report or {})["stopped"]) == (
            "not_converged",
            "node_budget",
        )
        assert "it stopped at level 2: the next level's predicted nodes passed the budget" in result.message
    converged = built(*beam(tmp_path / "converged"), FakeSolver(CONVERGING))["fea.stiffness"]
    growing = [solved(2.0, stress) for stress in (10.0, 12.0, 14.4, 17.3, 20.7)]
    ran_out = built(*beam(tmp_path / "ran-out"), FakeSolver(growing))["fea.stiffness"]
    assert [(each.report or {})["stopped"] for each in (converged, ran_out)] == ["converged", "levels"]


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
        (FakeSolver(failure=PROVIDER_TIMEOUT), "fea.timeout"),
        (FakeSolver([{**solved(2.0, None), "peakClearanceMm": 40.0}]), "fea.solver_failed"),
        (FakeSolver([{**solved(2.0, None, outside=0), "bands": [_band(1, 400, 2.0)]}]), "fea.solver_failed"),
        (FakeSolver([{**solved(2.0), "solvedSha256": "0" * 64}]), "fea.solver_failed"),
        (FakeSolver([solved(2.0)], unbound=frozenset({1})), "fea.solver_failed"),
    ],
    ids=[
        "ccx-exits-1",
        "timeout",
        "load-mismatch",
        "feature-unknown",
        "mesh-failed",
        "unnamed",
        "no-provider",
        "host-deadline",
        "clearance-without-stress",
        "bands-without-stress",
        "another-request-s-identity",
        "no-identity",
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


def test_a_peak_just_beyond_one_coarse_element_from_the_zone_s_edge_is_regional_strength_evidence(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    edge = 5.0 + DIAGONAL / 20
    levels = [solved(1.98, 5.62, clearance=edge + 0.01), solved(2.0, 5.68, clearance=edge + 0.01)]
    strength = built(project, version, FakeSolver(levels))["fea.strength"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    assert (strength.report or {})["eligibility"]["eligible"] is True
    assert (strength.report or {})["eligibility"]["bands"] == [
        {"feature": "fixed_end", "nodes": 400, "max_von_mises_mpa": 2.0},
        {"feature": "load_end", "nodes": 300, "max_von_mises_mpa": 1.0},
    ]


@pytest.mark.parametrize(
    "bands",
    [
        ((1, 400, 4.0001), (2, 300, 1.0)),
        ((1, 400, 2.0), (2, 300, 5.0)),
        ((1, 0, None), (2, 300, 1.0)),
        None,
        ((1, 400, 2.0),),
    ],
    ids=[
        "held-band-above-80-percent",
        "loaded-band-at-the-peak",
        "band-with-no-node",
        "no-bands",
        "a-zone-without-a-band",
    ],
)
def test_the_bands_gate_nothing_so_a_stress_rising_toward_a_zone_still_gives_the_regional_figures(
    tmp_path: Path, bands: tuple[tuple[int, int, float | None], ...] | None
) -> None:
    """The band rule's credit path is gone (bead bhn-1n1pz): whatever the bands just outside the zones show, the
    region's 5 MPa peak gives its regional factor of 8, and the whole part's strength stays unknown."""
    project, version = beam(tmp_path)
    levels = [solved(1.98, 4.95), solved(2.0, 5.0, bands=bands)]
    found = built(project, version, FakeSolver(levels))
    strength, stiffness = found["fea.strength"], found["fea.stiffness"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    report = strength.report or {}
    assert (report["eligibility"]["eligible"], "reason" in report["eligibility"]) == (True, False)
    assert report["regional_safety_factor"] == pytest.approx(8.0)
    assert "safety_factor" not in report
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.value) == ("pass", 2.0)


def test_a_notch_inside_the_held_face_s_zone_gets_no_whole_part_credit_where_every_band_reads_low(
    tmp_path: Path,
) -> None:
    """The review's regression (bead bhn-1n1pz, rev-mvteh): two converged meshes with a 5 mm zone, a 10 MPa peak
    clear of the zone, bands of 2 and 3 MPa, and a 40 MPa strength, where a notch 2 mm from the held face carries
    50 MPa that no node read shows. The region's 4.0 is reported as regional, and never credited for the part."""
    project, version = beam(tmp_path)
    bands = ((1, 400, 2.0), (2, 300, 3.0))
    levels = [solved(1.98, 9.9, bands=bands), solved(2.0, 10.0, bands=bands)]
    found = built(project, version, FakeSolver(levels))
    strength, stiffness = found["fea.strength"], found["fea.stiffness"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    report = strength.report or {}
    assert "safety_factor" not in report
    assert report["regional_safety_factor"] == pytest.approx(4.0)
    assert report["levels"][-1]["max_von_mises_mpa"] == 10.0
    assert report["zone"] == {"exclude_mm": 5.0, "features": ["fixed_end", "load_end"]}
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.value) == ("pass", 2.0)


def test_a_regional_stress_above_the_strength_fails_the_part_even_where_it_rises_toward_a_zone(
    tmp_path: Path,
) -> None:
    """A region that fails proves the part fails, whatever the zones hold: a 50 MPa peak outside the zones against
    40 MPa is a ``fail`` at 0.8, measured, though the held face's band carries 45 MPa."""
    project, version = beam(tmp_path)
    bands = ((1, 400, 45.0), (2, 300, 3.0))
    levels = [solved(1.98, 49.5, bands=bands), solved(2.0, 50.0, bands=bands)]
    strength = built(project, version, FakeSolver(levels))["fea.strength"]
    assert strength.measured is not None
    assert (strength.status.value, strength.reason, strength.measured.quantity, strength.measured.value) == (
        "fail",
        None,
        "safety_factor",
        pytest.approx(0.8),
    )
    report = strength.report or {}
    assert (report["eligibility"]["eligible"], report["regional_safety_factor"]) == (True, pytest.approx(0.8))
    assert "safety_factor" not in report


def test_two_meshes_straddling_the_strength_within_the_convergence_band_give_unknown_not_fail(
    tmp_path: Path,
) -> None:
    """The review's case (bead bhn-1n1pz, r1): peaks of 39.9 and 40.1 MPa on two distinct eligible meshes, the
    displacement unchanged, a 35 MPa band and a 40 MPa strength. The stress changes by 0.5 %, so the study
    converges, but the meshes disagree on whether the limit is exceeded: ``unknown``, not ``fail``."""
    project, version = beam(tmp_path)
    bands = ((1, 400, 35.0), (2, 300, 3.0))
    levels = [solved(2.0, 39.9, bands=bands), solved(2.0, 40.1, bands=bands)]
    strength = built(project, version, FakeSolver(levels))["fea.strength"]
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    assert "the analysis can resolve" in strength.message
    report = strength.report or {}
    assert report["regional_safety_factor"] == pytest.approx(40 / 40.1)


def test_a_cached_report_with_a_whole_part_safety_factor_gets_no_strength_credit() -> None:
    """A part cache entry written before bead bhn-1n1pz holds an eligible report with the whole part's safety factor
    and no regional one: judged again, it credits nothing."""
    report = AnalysisReport.model_validate(
        {
            "part": "BEAM-0001",
            "load_case": "tip",
            "label": LABEL,
            "status": "converged",
            "levels": [
                {
                    "level": n,
                    "size_mm": 5.0 / n,
                    "nodes": 20000,
                    "max_displacement_mm": 2.0,
                    "max_von_mises_mpa": 5.0,
                    "nodes_outside_zone": 12000,
                }
                for n in (1, 2)
            ],
            "zone": {"exclude_mm": 5.0, "features": ["fixed_end", "load_end"]},
            "loads": [{"feature": "load_end", "applied_n": [0, 0, -10], "resultant_n": [0, 0, -10]}],
            "reaction_n": [0, 0, 10],
            "eligibility": {
                "eligible": True,
                "kept_fraction": 0.6,
                "bands": [
                    {"feature": "fixed_end", "nodes": 400, "max_von_mises_mpa": 2.0},
                    {"feature": "load_end", "nodes": 300, "max_von_mises_mpa": 1.0},
                ],
            },
            "displacement_mm": 2.0,
            "safety_factor": 8.0,
        }
    )
    strength, stiffness = results(report, 40.0)
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    # No requirement gives a displacement limit, so stiffness isn't judged (bead bhn-s25t2).
    assert (stiffness.status.value, stiffness.reason) == ("unknown", "limit.missing")


def test_a_build_without_a_solver_leaves_both_checks_not_built(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    done = build_version(project.open(), BeamKernel(), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone), done
    found = {each.check: each.reason for each in done.checks if each.subject == SUBJECT}
    assert found == {"fea.strength": "check.not_built", "fea.stiffness": "check.not_built"}


class LaunchingBeam(BeamKernel):
    """:class:`BeamKernel` with a launch record, as the host's kernel port keeps one: each kernel provider it was sent
    a stage for, launched in the environment of its key in ``KEYS``. The solver isn't reached through it."""

    def __init__(self) -> None:
        super().__init__()
        self.dispatched: list[str] = []

    def launched(self) -> dict[str, tuple[LaunchedEnvironment | None, ...]]:
        return {
            name: (LaunchedEnvironment(EnvironmentKey(KEYS[name]), (), LINUX),) for name in self.dispatched
        }

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.dispatched.append(f"kernel-{kernel.value}")
        return super().build_parts(kernel, out_dir, stage)


def test_a_solver_that_solved_with_no_tools_key_is_still_in_the_lock_so_with_no_environment_there_is_none(
    tmp_path: Path,
) -> None:
    """PR #1300 review: the solver's probe gives no tools' key and the accessor has no solver environment, yet mesh
    and solve ran and their levels are judged. A lock of the kernel alone would leave out a provider whose results
    the build credits, so no ``env/lock.txt`` is published and the error names the solver."""
    project, version = beam(tmp_path)
    solver = FakeSolver(CONVERGING, key=None)
    call = BuildCall(version, new_ulid())

    done = build_version(project.open(), LaunchingBeam(), call, Accessor(dict(KEYS)), solver)

    assert isinstance(done, BuildDone), done
    assert solver.solves() == 3
    assert {each.check: each.status.value for each in done.checks if each.subject == SUBJECT} == {
        "fea.strength": "unknown",
        "fea.stiffness": "pass",
    }
    assert not (done.job.folder / "env" / "lock.txt").exists()
    present = next(each for each in done.checks if each.check == "outputs_present")
    assert "env/lock.txt" in (present.report or {})["missing"]
    (unlocked,) = [each for each in done.findings if each.code == "build.environment_unlocked"]
    assert "solver-calculix: " in unlocked.message
    assert "kernel-cadquery" not in unlocked.message


class SolverAccessor(Accessor):
    """The reuse suite's accessor, which also keys ``solver-calculix`` over its own wheel and gives its launch
    digest, which a load case's result-cache key holds."""

    def launch_digests(self) -> dict[str, str]:
        return {"solver-calculix": "7" * 64}

    def preflight(self, name: str) -> Preflight:
        if name != "solver-calculix":
            return super().preflight(name)
        wheel = PinnedDistribution("benchhand-solver-calculix", "0.3.0", ("2" * 64,))
        entry = ("python", "-m", "benchhand_solver_calculix")
        return Preflight(name, EnvironmentKey("5" * 64), (wheel,), (), LINUX, entry, safe_path=True)


def _cached_build(
    project: World, version: str, solver: FakeSolver, kernel: Kernel | None = None, subject: str = SUBJECT
) -> tuple[BuildDone, dict[str, CheckResult]]:
    call = BuildCall(version, new_ulid())
    done = build_version(project.open(), kernel or Kernel(), call, SolverAccessor(dict(KEYS)), solver)
    assert isinstance(done, BuildDone), done
    return done, {each.check: each for each in done.checks if each.subject == subject}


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
    marks = {"message", "source", "reused_from"}
    for name in ("fea.strength", "fea.stiffness"):
        assert reused[name].model_dump(exclude=marks) == measured[name].model_dump(exclude=marks)
        assert measured[name].source is None
        assert reused[name].source == "reused"
        came = reused[name].reused_from
        assert came is not None
        assert (came.version, came.job) == (version, first.job_id)


def test_a_hit_refused_as_it_is_published_credits_none_of_its_cached_solves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r2 (P1.2): in a build of two parts with load cases, the only cached hit, BEAM-0001, is
    refused as its files are published, and BEAM-0002 is built and solved. The refused hit credits nothing: its
    cached solves give no FEA result, and the solver's key isn't among the keys the build reused, which
    ``env/lock.txt`` binds. The refusal is a write the job's folder refuses. The old code put the hit's solves in
    ``built.cached`` at its lookup, so the live solve of BEAM-0002 credited the solver key for them too."""
    project, version = beam(tmp_path)
    first, _ = _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    assert [row["state"] for row in first.rows] == ["built"]
    shutil.copytree(project.folder / "parts/BEAM-0001", project.folder / "parts/BEAM-0002")
    with (project.folder / "assembly.toml").open("a", encoding="utf-8") as stream:
        stream.write('\n[occurrence.second]\npn = "BEAM-0002"\nrole = "product"\nat = [0, 40, 0]\n')
    two = saved(project.save("a second beam")).version
    reused_keys: list[dict[str, Any]] = []
    real_stage = build_job.stage_reused

    def refused(job: Any, out_dir: Path, placed: Any) -> Any:
        if placed.pn != "BEAM-0001":
            return real_stage(job, out_dir, placed)
        return build_job.error("build.path_refused", "parts", "refused", subject=placed.pn)

    monkeypatch.setattr(build_job, "stage_reused", refused)
    # A build with a failed part skips its FEA (``build.fea_skipped``, bead bhn-nzo1t), so no solve would run; run the
    # analysis anyway, as this test guards the credit the analysis gives a refused hit, not the skip.
    monkeypatch.setattr(build_job, "_doomed", lambda *_: None)
    real_solver_ran = build_job._solver_ran

    def solver_ran(built: Any, reports: Any) -> None:
        real_solver_ran(built, reports)
        reused_keys.append({name: set(keys) for name, keys in built.reused_keys.items()})

    monkeypatch.setattr(build_job, "_solver_ran", solver_ran)
    again = FakeSolver(CONVERGING, key="tools-1")
    later, found = _cached_build(project, two, again)

    states = {row["pn"]: row["state"] for row in later.rows}
    assert states == {"BEAM-0001": "failed", "BEAM-0002": "built"}, later.rows
    assert again.solves() == 3  # BEAM-0002 alone was solved
    assert reused_keys, "the solver ran for BEAM-0002"
    assert all("solver-calculix" not in each for each in reused_keys), reused_keys
    assert all(each.status.value != "pass" for each in found.values()), found


def test_a_changed_strength_mpa_misses_the_cache_and_solves_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))

    again = FakeSolver(CONVERGING, key="tools-1")
    weaker = _resave(project, "materials.toml", "strength_mpa = 40", "strength_mpa = 8")
    later, found = _cached_build(project, weaker, again)

    assert [row["state"] for row in later.rows] == ["built"]
    assert again.solves() == 3
    assert (found["fea.strength"].report or {})["regional_safety_factor"] == pytest.approx(8 / 5.68)


def test_other_solver_tools_miss_the_cache_and_solve_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    again = FakeSolver(CONVERGING, key="tools-2")
    later, _ = _cached_build(project, _spec_only(project), again)
    assert ([row["state"] for row in later.rows], again.solves()) == (["reused"], 3)


def test_a_part_whose_solve_failed_is_stored_under_no_key_and_solves_again(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(["fea.timeout: ccx passed its bound"], key="tools-1"))
    again = FakeSolver(CONVERGING, key="tools-1")
    later, found = _cached_build(project, _spec_only(project), again)
    assert ([row["state"] for row in later.rows], again.solves()) == (["reused"], 3)
    assert found["fea.stiffness"].status.value == "pass"


def _job_folder(inside: Path) -> Path:
    """The job directory a folder the build hands a provider lies in."""
    return next(each for each in (inside, *inside.parents) if each.name.startswith("job-"))


def _edit(path: Path, old: str, new: str) -> None:
    """Replace ``old`` with ``new`` in the file ``path``, which the build may have left read-only."""
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.chmod(0o644)
    path.write_text(text.replace(old, new), encoding="utf-8")


@dataclass
class AssemblingKernel(Kernel):
    """The reuse suite's kernel, which runs ``assembling`` on the job directory before it assembles."""

    assembling: Callable[[Path], None] | None = None

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        if self.assembling is not None:
            self.assembling(_job_folder(out_dir))
        return super().build_assemble(kernel, out_dir, stage)


def _states(done: BuildDone) -> list[str]:
    return [row["state"] for row in done.rows]


def _unmeasured(found: Mapping[str, CheckResult], code: str) -> None:
    for name in ("fea.strength", "fea.stiffness"):
        assert (found[name].status.value, found[name].reason, found[name].measured) == ("unknown", code, None)


HEAVY = '[[load_case]]\nid = "heavy"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_end", n = [0.0, 0.0, -20.0] }]\n'
"""A second load case of the beam, twice the tip's force."""


def test_a_solve_reply_for_another_load_than_its_request_is_a_load_mismatch_and_its_part_is_stored_under_no_key(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path, part=lambda text: f"{text}\n{HEAVY}")
    replayed = FakeSolver([*CONVERGING, *CONVERGING], key="tools-1")  # the -10 N replies, again for -20 N

    first, tip = _cached_build(project, version, replayed)
    heavy = {each.check: each for each in first.checks if each.subject == "BEAM-0001/heavy"}

    assert (tip["fea.stiffness"].status.value, tip["fea.strength"].reason) == (
        "pass",
        "fea.strength_regional",
    )
    _unmeasured(heavy, "fea.load_mismatch")
    assert (heavy["fea.stiffness"].report or {})["status"] == "failed"
    again = FakeSolver([solved(each, 5.6, applied=(0, 0, -20)) for each in (3.9, 4.0)], key="tools-1")
    later, reused = _cached_build(project, _spec_only(project), again)
    assert (_states(later), again.solves()) == (["reused"], 2)  # the tip's converged solve is reused, alone
    assert (reused["fea.stiffness"].source, reused["fea.stiffness"].status.value) == ("reused", "pass")


def test_a_reply_that_checks_one_of_a_request_s_two_forces_is_a_load_mismatch(tmp_path: Path) -> None:
    two = 'forces = [{ feature = "load_end", n = [0.0, 0.0, -10.0] }, { feature = "top", n = [0.0, -5.0, 0.0] }]'
    project, version = beam(
        tmp_path,
        part=lambda text: text.replace('forces = [{ feature = "load_end", n = [0.0, 0.0, -10.0] }]', two),
    )
    solver = FakeSolver(CONVERGING)
    found = built(project, version, solver)
    assert [each["forceN"] for each in solver.calls[1][2]["forces"]] == [[0, 0, -10], [0, -5, 0]]
    _unmeasured(found, "fea.load_mismatch")


def test_a_material_edited_in_the_staged_copy_while_the_build_runs_is_not_the_one_solved_or_reused(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path, "e_mpa = 2000\nnu = 0.35\nstrength_mpa = 4\n")

    def stronger(job: Path) -> None:
        _edit(job / "source/materials.toml", "strength_mpa = 4", "strength_mpa = 40")

    first, live = _cached_build(
        project, version, FakeSolver(CONVERGING, key="tools-1"), AssemblingKernel(assembling=stronger)
    )
    again = FakeSolver(CONVERGING, key="tools-1")
    later, reused = _cached_build(project, version, again)

    for found in (live, reused):
        strength = found["fea.strength"]
        assert strength.measured is not None
        assert (strength.status.value, strength.measured.value) == ("fail", pytest.approx(4 / 5.68))
    assert (_states(first), _states(later), again.solves()) == (["built"], ["reused"], 0)


def test_a_load_edited_in_the_staged_copy_before_the_key_is_read_stores_no_solve_under_the_edited_load_s_key(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    part = "source/parts/BEAM-0001/part.toml"

    def heavier(count: int, folder: Path) -> None:
        if count == 1:  # the probe before any part runs, after the build read its record
            _edit(_job_folder(folder) / part, "n = [0.0, 0.0, -10.0]", "n = [0.0, 0.0, -20.0]")

    first, live = _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1", on_probe=heavier))
    assert live["fea.stiffness"].measured is not None
    assert (live["fea.stiffness"].report or {})["loads"][0]["applied_n"] == [0, 0, -10]

    heavy = _resave(project, "parts/BEAM-0001/part.toml", "n = [0.0, 0.0, -10.0]", "n = [0.0, 0.0, -20.0]")
    again = FakeSolver([solved(each, 5.6, applied=(0, 0, -20)) for each in (3.9, 4.0)], key="tools-1")
    later, found = _cached_build(project, heavy, again)
    assert (_states(later), again.solves()) == (["reused"], 2)  # a load isn't in the part's key
    assert (found["fea.stiffness"].report or {})["loads"][0]["applied_n"] == [0, 0, -20]
    assert found["fea.stiffness"].source is None
    assert first.rows[0]["state"] == "built"


FEATURES = b'{"of": "BEAM-0001"}'
"""The features document the reuse suite's kernel writes for the beam."""


def test_features_replaced_in_the_kernel_s_folder_after_it_was_verified_are_never_meshed(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)

    def replaced(job: Path) -> None:
        (found,) = (job / "kernel").glob("*/parts/BEAM-0001/*features*")
        found.chmod(0o644)
        found.write_bytes(b'{"of": "BEAM-0001", "other": "witnesses"}')

    solver = FakeSolver(CONVERGING, key="tools-1")
    first, live = _cached_build(project, version, solver, AssemblingKernel(assembling=replaced))
    assert (
        solver.features == [FEATURES] * 3
    )  # never the replaced document: the solves read the verified bytes
    # main's rule (#1234): a features document that isn't its kernel's verified bytes fails the part
    assert _states(first) == ["failed"]
    _unmeasured(live, "build.output_changed")

    again = FakeSolver(CONVERGING, key="tools-1")
    later, reused = _cached_build(project, version, again)
    assert (_states(later), again.solves()) == (["reused"], 0)
    stiffness = reused["fea.stiffness"]
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.value) == ("pass", pytest.approx(2.0))


def test_a_published_step_replaced_after_the_last_solve_leaves_neither_check_measured(tmp_path: Path) -> None:
    project, version = beam(tmp_path)

    def replaced(count: int, folder: Path) -> None:
        if count < 3:
            return
        job = _job_folder(folder)
        (step,) = [
            each
            for each in job.rglob("BEAM-0001*.step")
            if each.relative_to(job).parts[0] not in {"kernel", "fea", "source"}
        ]
        os.chmod(step, 0o644)
        step.write_bytes(b"another step")

    done = build_version(
        project.open(),
        BeamKernel(),
        BuildCall(version, new_ulid()),
        solver=FakeSolver(CONVERGING, on_solve=replaced),
    )
    assert isinstance(done, BuildDone), done
    assert [(row["state"], row["error"]["code"]) for row in done.rows] == [("failed", "build.output_changed")]
    _unmeasured({each.check: each for each in done.checks if each.subject == SUBJECT}, "build.output_changed")


def test_a_published_step_removed_after_checks_json_withdraws_both_fea_results_of_its_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-802iz: every result is withdrawn through the one map of the files it was judged from, so the FEA
    results of a part whose STEP is removed just after ``checks.json`` is written read ``unknown`` with
    ``build.output_changed`` in both ``checks.json`` and the build's own checks, never the pass solved from it."""
    project, version = beam(tmp_path)
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / "step" / "BEAM-0001.step").unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = build_version(
        project.open(), BeamKernel(), BuildCall(version, new_ulid()), solver=FakeSolver(CONVERGING)
    )

    assert isinstance(done, BuildDone), done
    assert "build.output_changed" in [each.code for each in done.errors]
    written = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    found = {each["check"]: each for each in written if each["subject"] == SUBJECT}
    for name in ("fea.strength", "fea.stiffness"):
        assert (found[name]["status"], found[name].get("reason"), found[name].get("measured")) == (
            "unknown",
            "build.output_changed",
            None,
        )
    _unmeasured({each.check: each for each in done.checks if each.subject == SUBJECT}, "build.output_changed")


def test_one_mesh_at_every_size_never_converges(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    solver = FakeSolver([solved(2.0, 5.68)] * 5, same_mesh=True)
    found = built(project, version, solver)
    assert solver.solves() == 5
    _unmeasured(found, "fea.not_converged")


def test_a_region_that_alternates_empty_and_a_measured_zero_stress_never_converges(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    empty, zero = solved(2.0, None, outside=0), solved(2.0, 0.0, outside=12000)
    solver = FakeSolver([empty, zero, empty, zero, empty])
    found = built(project, version, solver)
    assert solver.solves() == 5
    _unmeasured(found, "fea.not_converged")


def test_a_ccx_version_that_changes_between_levels_gives_no_credit(tmp_path: Path) -> None:
    project, version = beam(tmp_path)
    levels = [solved(1.90, 5.40), solved(1.98, 5.62, ccx="2.22"), solved(2.00, 5.68)]
    found = built(project, version, FakeSolver(levels))
    _unmeasured(found, "fea.solver_failed")


def test_tools_that_change_while_the_build_solves_give_no_live_credit_and_store_nothing(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    first, live = _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1", later_key="tools-2"))
    _unmeasured(live, "fea.solver_failed")
    assert _states(first) == ["built"]

    again = FakeSolver(CONVERGING, key="tools-1")
    later, _ = _cached_build(project, _spec_only(project), again)
    assert (_states(later), again.solves()) == (["reused"], 3)


@dataclass
class SolverElsewhere(Kernel):
    """The reuse suite's kernel with a launch record, as the host's kernel port keeps one: each kernel provider it
    was sent a stage for, in the environment of its key in ``KEYS``, and the solver in ``6…6``, never the ``5…5``
    :class:`SolverAccessor`'s preflight keys it in."""

    dispatched: list[str] = field(default_factory=list)

    def launched(self) -> dict[str, tuple[LaunchedEnvironment | None, ...]]:
        kernels = {
            name: (LaunchedEnvironment(EnvironmentKey(KEYS[name]), (), LINUX),) for name in self.dispatched
        }
        return {**kernels, "solver-calculix": (LaunchedEnvironment(EnvironmentKey("6" * 64), (), LINUX),)}

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.dispatched.append(f"kernel-{kernel.value}")
        return super().build_parts(kernel, out_dir, stage)


@pytest.mark.parametrize(
    ("mechanical", "solving"),
    [
        (None, lambda: FakeSolver(CONVERGING, key="tools-1", later_key="tools-2")),
        (None, lambda: FakeSolver(["fea.timeout: ccx passed its bound"], key="tools-1")),
        ("strength_mpa = 40\n", lambda: FakeSolver(CONVERGING, key="tools-1")),
    ],
    ids=["tools-changed-after-the-solves", "solve-failed", "no-report"],
)
def test_a_part_whose_solver_launched_in_another_environment_is_bound_to_no_key_whatever_its_solves_gave(
    tmp_path: Path, mechanical: str | None, solving: Callable[[], FakeSolver]
) -> None:
    """PR #1358 review: the receipt bound a part with load cases to its key before its solves were judged, and the
    solver's launch was checked only on the branch that stores it. A part solved in another environment than the
    preflight's, whose post-solve probe changed, whose solve failed or which has no report, named the preflight's
    solver key in the receipt. Now it names none, the build says why, and the next build solves it again."""
    project, version = beam(tmp_path) if mechanical is None else beam(tmp_path, mechanical)
    first, _ = _cached_build(project, version, solving(), SolverElsewhere())

    (row,) = json.loads((first.job.folder / "receipt.json").read_bytes())["parts"]
    assert (row["source"], "key" in row) == ("built", True)  # its geometry's key names no solver
    (elsewhere,) = [each for each in first.findings if each.code == "cache.store_failed"]
    assert (elsewhere.subject, "solver-calculix" in elsewhere.message) == ("BEAM-0001", True)

    again = FakeSolver(CONVERGING, key="tools-1")
    later, _ = _cached_build(project, _spec_only(project), again)
    assert (_states(later), again.solves()) == (["reused"], 0 if mechanical else 3)


def test_the_largest_load_case_the_record_allows_gives_a_mesh_request_the_protocol_accepts(
    tmp_path: Path,
) -> None:
    fixed = ", ".join(f'"held_{each}"' for each in range(64))
    forces = ", ".join(f'{{ feature = "loaded_{each}", n = [0.0, 0.0, -1.0] }}' for each in range(64))
    case = f'[[load_case]]\nid = "tip"\nfixed = [{fixed}]\nforces = [{forces}]\n'
    project, version = beam(tmp_path, part=lambda text: text.split("[[load_case]]")[0] + case)
    solver = FakeSolver(mesh_reason="fea.mesh_failed: stop after the request")
    built(project, version, solver)
    (method, _, request) = solver.calls[0]
    assert (method, len(request["groups"])) == ("solver/mesh", 128)
    assert contract.check("SolverMeshInput", dict(request)) == []


def test_the_core_works_out_a_solve_s_identity_as_the_provider_does() -> None:
    request = {
        "meshSha256": "11" * 32,
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "held": [1],
        "forces": [{"group": 2, "forceN": [0.0, -0.0, -10.0]}],
        "excludeMm": 5.0,
    }
    # providers/solver-calculix/tests/test_solve.py's IDENTITY, the provider's digest of the same solve
    assert (
        solved_sha256(request, "22" * 32)
        == "e00a75f7872007aaa05f8a60fa9b07af2e3e2af85be95704b6b2bed1fcf6cb37"
    )


def test_a_reply_replayed_from_the_first_mesh_for_the_second_is_no_level_and_its_part_is_stored_under_no_key(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path)
    replayed = FakeSolver(CONVERGING, key="tools-1", replay={2: 1})  # level 1's reply, for level 2's mesh

    first, found = _cached_build(project, version, replayed)

    assert (_states(first), replayed.solves()) == (["built"], 2)
    _unmeasured(found, "fea.solver_failed")
    assert (found["fea.stiffness"].report or {})["status"] == "failed"
    again = FakeSolver(CONVERGING, key="tools-1")
    later, clean = _cached_build(project, _spec_only(project), again)
    assert (_states(later), again.solves()) == (["reused"], 3)
    assert clean["fea.stiffness"].status.value == "pass"


SIDE = '[[load_case]]\nid = "side"\nfixed = ["fixed_end"]\nforces = [{ feature = "top", n = [0.0, 0.0, -10.0] }]\n'
"""A second load case of the beam: the tip's -10 N, held the same way, on another face."""


def test_a_case_s_replies_replayed_for_another_case_with_the_same_force_on_another_face_are_no_levels(
    tmp_path: Path,
) -> None:
    project, version = beam(tmp_path, part=lambda text: f"{text}\n{SIDE}")
    replayed = FakeSolver([*CONVERGING, *CONVERGING], key="tools-1", replay={4: 1, 5: 2, 6: 3})

    first, tip = _cached_build(project, version, replayed)
    side = {each.check: each for each in first.checks if each.subject == "BEAM-0001/side"}

    solves = [each[2] for each in replayed.calls if each[0] == "solver/solve"]
    assert (solves[0]["held"], solves[0]["forces"]) == (solves[3]["held"], solves[3]["forces"])
    assert (tip["fea.stiffness"].status.value, tip["fea.strength"].reason) == (
        "pass",
        "fea.strength_regional",
    )
    _unmeasured(side, "fea.solver_failed")
    assert replayed.solves() == 4
    again = FakeSolver(CONVERGING, key="tools-1")
    later, _ = _cached_build(project, _spec_only(project), again)
    assert (_states(later), again.solves()) == (["reused"], 3)  # the tip's converged solve is reused
