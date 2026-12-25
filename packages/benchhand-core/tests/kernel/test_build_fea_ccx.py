# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fea-beam's load case solved to convergence by the core's build job on the real solver provider, with real gmsh
and ccx (design-v8.7 §6 Static analysis; M3.17, bead bhn-ni4ib.18).

The build job is ``build_version`` as the server runs it, its static analysis included. Its kernel is a stand-in that
gives the beam's STEP and ``features.json`` as the cadquery kernel wrote them for ``tests/fixtures/fea-beam``
(``providers/solver-calculix/tests/fixtures/fea-beam``), with a build record of the beam's bounds. Its solver is the
``solver-calculix`` provider, started by the conformance kit from the interpreter ``BENCHHAND_TEST_SOLVER_PYTHON``
names, which has the provider installed, with the ``gmsh`` and ``ccx`` that ``PATH`` finds, such as FreeCAD 1.1.4's
bundled ones. Each hook's artifacts are read back where the provider wrote them and checked against the sha256 it
lists, as the host does. Without both, the test is skipped. A run takes minutes: each level's ccx runs on one thread,
and the finest the beam reaches takes about 50 s."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
)
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from project.save_support import saved, world

from kernel.test_build_job import FakeKernel

ROOT = Path(__file__).resolve().parents[4]
PYTHON = os.environ.get("BENCHHAND_TEST_SOLVER_PYTHON", "")
TOOLS = {name: shutil.which(name) for name in ("gmsh", "ccx")}
MANIFEST = (
    ROOT
    / "packages/benchhand-core/src/benchhand_core/providers/builtin/solver-calculix/benchhand-provider.toml"
)
SOLVED = ROOT / "providers/solver-calculix/tests/fixtures"
FIXTURES = ROOT / "tests/fixtures"
TIP_DEFLECTION_MM = 2.0
"""Euler-Bernoulli's tip deflection of the beam, F L³ / (3 E I) = 10 × 100³ / (3 × 2000 × 833.3) mm."""
MID_SPAN_DEFLECTION_MM = 0.5854
"""The deflection at mid-span of ``fea-beam-span``, 160 × 12 × 16 mm, built in at both ends, with 200 N on a 4 mm strip.
Euler-Bernoulli's bending, F L³ / (192 E I) = 200 × 160³ / (192 × 2000 × 4096) = 0.5208 mm, and Timoshenko's shear,
F L / (4 κ G A) = 200 × 160 / (4 × 0.871 × 740.7 × 192) = 0.0646 mm, with Cowper's κ = 5 (1 + ν) / (6 + 5 ν) for ν = 0.35.
At 160 / 16 = 10 the shear is 12 % of the whole."""
MID_SPAN_STRESS_MPA = 7.619
"""The bending stress at the beam's mid-span, M / Z with Z = 12 × 16² / 6 = 512 mm³. The strip's moment is
F L / 8 less F a / 8 plus F a² / (24 L) = 4000 - 100 + 0.83 = 3900.8 N mm, for the strip's a = 4 mm."""

pytestmark = [
    pytest.mark.skipif(
        not PYTHON or None in TOOLS.values(),
        reason="needs BENCHHAND_TEST_SOLVER_PYTHON with the solver provider installed, and gmsh and ccx on PATH",
    ),
    pytest.mark.timeout(1800),
]


@dataclass
class FixtureKernel(FakeKernel):
    """Gives the part the STEP and features CadQuery wrote for the fixture ``name``, and a build record of its
    ``bounds``; it assembles as ``test_build_job``'s stand-in does."""

    name: str = "fea-beam"
    bounds: tuple[list[float], list[float]] = ([0.0, -5.0, -5.0], [100.0, 5.0, 5.0])

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        artifacts, rows = [], []
        record = {"metrics": {"bounds_mm": {"min": self.bounds[0], "max": self.bounds[1]}}}
        files = {
            "step": (SOLVED / self.name / "part.step").read_bytes(),
            "glb": b"glTF",
            "features": (SOLVED / self.name / "features.json").read_bytes(),
            "record": json.dumps(record).encode(),
        }
        roles = {"step": "step", "glb": "glb", "features": "features", "record": "part-build"}
        for part in stage.parts:
            outputs = part.outputs.model_dump(by_alias=True, exclude_none=True)
            for key, role in roles.items():
                artifacts.append(_written(out_dir, Path(outputs[key]), role, files[key]))
            record_path = Path(outputs["record"]).relative_to(out_dir).as_posix()
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record_path})
        output = KernelBuildPartsOutput.model_validate(
            {"stage": "parts", "kernel": {"name": kernel.value, "version": "2.5.2"}, "parts": rows}
        )
        return KernelParts(f"kernel-{kernel.value}", output, tuple(artifacts))


def _written(out_dir: Path, path: Path, role: str, data: bytes) -> VerifiedArtifact:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    name = path.relative_to(out_dir).as_posix()
    return VerifiedArtifact(
        name, "application/octet-stream", role, len(data), hashlib.sha256(data).hexdigest(), data
    )


class KitSolver:
    """The solver provider through one conformance-kit session: each call sent with the build's ``outDir``, its
    listed artifacts read back and checked against their sha256."""

    def __init__(self, kit: Kit, session: Any) -> None:
        self._kit, self._session = kit, session
        self.calls: list[str] = []

    def call(self, method: str, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome | ProviderFailure:
        """Send the call in the kit's own ``outDir``, with each path the stage put below ``out_dir`` moved there,
        and give each listed artifact back as the host would, from the bytes the provider wrote."""
        self.calls.append(method)
        params = self._kit.hook_params(self._session, method)
        kit_out = params["outDir"]
        moved = {
            name: value.replace(str(out_dir), kit_out, 1) if isinstance(value, str) else value
            for name, value in input.items()
        }
        params["input"] = moved
        result = self._kit.checked_call(self._session, method, params).message["result"]
        artifacts = []
        for each in result.get("artifacts") or []:
            data = (Path(kit_out) / each["path"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == each["sha256"]
            artifacts.append(
                VerifiedArtifact(
                    each["path"], each["mediaType"], each["role"], len(data), each["sha256"], data
                )
            )
        coverage = result["coverage"]
        return HookOutcome(coverage["status"], coverage.get("reason"), result, tuple(artifacts))

    def environment_key(self, out_dir: Path) -> str | None:
        return None


@contextmanager
def _solver(tmp_path: Path, path: str | None = None) -> Iterator[KitSolver]:
    scratch = tmp_path / "kit"
    scratch.mkdir()
    root = tmp_path / "no-freecad"
    root.mkdir()
    env = {
        **provider_environment([]),
        "PATH": path or os.environ["PATH"],
        "BENCHHAND_FREECAD_ROOT": str(root),
        "HOME": str(tmp_path),
    }
    manifest = load_manifest(MANIFEST)
    kit = Kit(
        command=[PYTHON, "-m", "benchhand_solver_calculix"], scratch=scratch, env=env, manifest=manifest
    )
    with kit.ready() as (session, _):
        yield KitSolver(kit, session)


def _build(tmp_path: Path, kernel: FixtureKernel, path: str | None = None) -> dict[str, CheckResult]:
    """The FEA results of a saved copy of the fixture ``kernel`` names, built on the real solver, by check."""
    source = tmp_path / kernel.name
    shutil.copytree(FIXTURES / kernel.name, source, ignore=shutil.ignore_patterns("__pycache__"))
    materials = (source / "materials.toml").read_text(encoding="utf-8")
    if "\nstrength_mpa = " not in materials:
        (source / "materials.toml").write_text(f"{materials}strength_mpa = 40\n", encoding="utf-8")
    (tmp_path / "w").mkdir()
    project = world(tmp_path / "w", source=source)
    version = saved(project.save("the part")).version
    with _solver(tmp_path, path) as solver:
        done = build_version(project.open(), kernel, BuildCall(version, new_ulid()), solver=solver)
    assert isinstance(done, BuildDone), done
    found = {each.check: each for each in done.checks if each.check.startswith("fea.")}
    print(json.dumps((found["fea.stiffness"].report or {}).get("levels"), indent=1))
    return found


def test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection(
    tmp_path: Path,
) -> None:
    found = _build(tmp_path, FixtureKernel())
    stiffness, strength = found["fea.stiffness"], found["fea.strength"]
    report = stiffness.report or {}
    assert report["status"] == "converged", report
    assert 2 <= len(report["levels"]) <= 5
    assert stiffness.status.value == "pass"
    assert stiffness.measured is not None
    assert abs(stiffness.measured.value - TIP_DEFLECTION_MM) / TIP_DEFLECTION_MM < 0.03
    # The cantilever's largest stress outside the zone lies at the zone's edge by the held face, which the
    # singularity there governs: C-06 gives it no strength credit.
    assert (strength.status.value, strength.reason) == ("unknown", "fea.strength_ineligible")
    assert report["eligibility"]["reason"] == "peak_at_zone_edge"


def test_the_fea_ear_wholly_inside_the_zone_gives_strength_ineligible_and_keeps_its_stiffness(
    tmp_path: Path,
) -> None:
    found = _build(tmp_path, FixtureKernel(name="fea-ear", bounds=([0.0, -4.0, -2.0], [8.0, 4.0, 2.0])))
    stiffness, strength = found["fea.stiffness"], found["fea.strength"]
    report = strength.report or {}
    assert report["status"] == "converged", report
    assert {each["nodes_outside_zone"] for each in report["levels"]} == {0}
    assert report["eligibility"] == {"eligible": False, "reason": "region_empty", "kept_fraction": 0.0}
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_ineligible",
        None,
    )
    assert stiffness.status.value == "pass"
    assert stiffness.measured is not None
    assert stiffness.measured.value > 0


def test_a_ccx_that_exits_1_leaves_both_checks_unknown_with_fea_solver_failed(tmp_path: Path) -> None:
    """The real gmsh meshes the beam; a ``ccx`` ahead of the real one on ``PATH`` reports CalculiX 2.23, as ccx
    does, and exits 1 when asked to solve, once the provider ran it on the level's deck, ``ccx -i job``."""
    stub = tmp_path / "stub"
    stub.mkdir()
    ccx, asked = stub / "ccx", tmp_path / "ccx-asked.txt"
    banner = "\\n  This is Version 2.23\\n"
    ccx.write_text(
        f"#!/bin/sh\nif [ \"$1\" = -v ]; then printf '{banner}'; exit 201; fi\n"
        f"printf '%s\\n' \"$*\" >> '{asked}'\nexit 1\n",
        encoding="utf-8",
    )
    ccx.chmod(0o755)
    found = _build(tmp_path, FixtureKernel(), f"{stub}:{os.environ['PATH']}")
    assert asked.read_text(encoding="utf-8").splitlines() == ["-i job"]
    for name in ("fea.strength", "fea.stiffness"):
        assert (found[name].status.value, found[name].reason, found[name].measured) == (
            "unknown",
            "fea.solver_failed",
            None,
        )
    assert (found["fea.stiffness"].report or {})["status"] == "failed"


SPAN = FixtureKernel(name="fea-beam-span", bounds=([0.0, -6.0, -8.0], [160.0, 6.0, 8.0]))
"""BEAM-0002 of ``tests/fixtures/fea-beam-span``: a beam built in at both ends with a 4 mm load strip at mid-span, whose
largest stress lies at mid-span, 16 mm from the strip, beyond the zone and a coarse element (5 mm + 8.06 mm)."""


@pytest.fixture(scope="module")
def span_checks(tmp_path_factory: pytest.TempPathFactory) -> dict[str, CheckResult]:
    """One build of the fea-beam-span on the real tools, which the cases below read."""
    return _build(tmp_path_factory.mktemp("span"), SPAN)


def test_the_beam_built_in_at_both_ends_converges_to_the_analytic_mid_span_deflection(
    span_checks: dict[str, CheckResult],
) -> None:
    stiffness = span_checks["fea.stiffness"]
    report = stiffness.report or {}
    assert report["status"] == "converged", report
    assert 2 <= len(report["levels"]) <= 5
    assert stiffness.status.value == "pass"
    assert stiffness.measured is not None
    assert abs(stiffness.measured.value - MID_SPAN_DEFLECTION_MM) / MID_SPAN_DEFLECTION_MM < 0.03


def test_the_largest_stress_of_the_beam_built_in_at_both_ends_lies_at_mid_span_away_from_every_held_and_loaded_face(
    span_checks: dict[str, CheckResult],
) -> None:
    """The stress outside the zone is the bending stress at mid-span, and its peak lies farther from the held ends and
    the load strip than the zone and one coarse element: the stress counts as strength evidence (C-06)."""
    report = span_checks["fea.strength"].report or {}
    finest = report["levels"][-1]
    assert report["eligibility"]["eligible"] is True, report["eligibility"]
    assert abs(finest["max_von_mises_mpa"] - MID_SPAN_STRESS_MPA) / MID_SPAN_STRESS_MPA < 0.05
    assert report["zone"]["features"] == ["fixed_left", "fixed_right", "load_strip"]


def test_the_strength_of_the_beam_built_in_at_both_ends_is_measured_and_met_with_its_safety_factor_credited(
    span_checks: dict[str, CheckResult],
) -> None:
    strength = span_checks["fea.strength"]
    report = strength.report or {}
    assert (strength.status.value, strength.reason) == ("pass", None)
    assert strength.measured is not None
    assert (strength.measured.quantity, strength.measured.unit.value) == ("safety_factor", "dimensionless")
    assert strength.measured.value == pytest.approx(40 / report["levels"][-1]["max_von_mises_mpa"])
    assert abs(strength.measured.value - 40 / MID_SPAN_STRESS_MPA) / (40 / MID_SPAN_STRESS_MPA) < 0.05
    assert strength.measured.value >= 2, "the fixture's requirement: a safety factor of at least 2"
