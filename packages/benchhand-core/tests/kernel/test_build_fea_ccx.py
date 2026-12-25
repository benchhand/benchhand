# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FEA fixtures' load cases solved to convergence by the core's build job on the real solver provider, with real
gmsh and ccx (design-v8.7 §6 Static analysis; M3.17, bead bhn-ni4ib.18; beads bhn-vagwp and bhn-mvteh).

The build job is ``build_version`` as the server runs it, its static analysis included. Its kernel is a stand-in that
gives a fixture's STEP and ``features.json`` as the cadquery kernel wrote them for ``tests/fixtures/<name>``
(``providers/solver-calculix/tests/fixtures/<name>``), with a build record of the part's bounds. Its solver is the
``solver-calculix`` provider, started by the conformance kit from the interpreter ``BENCHHAND_TEST_SOLVER_PYTHON``
names, which has the provider installed, with the ``gmsh`` and ``ccx`` that ``PATH`` finds, such as FreeCAD 1.1.4's
bundled ones. Each hook's artifacts are read back where the provider wrote them and checked against the sha256 it
lists, as the host does. Without both, the test is skipped. A run takes minutes: each level's ccx runs on one thread,
and the finest the beam reaches takes about 50 s. ``fea-kirsch``, a plate with a hole, is the curved case: its peak at
the hole's edge has an analytic value that straight-sided second-order elements must converge to (M3.18)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tomllib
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
from benchhand_core.checks.fea import BAND_SHARE, DEFAULT_KT
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from project.save_support import saved, world
from repo_support import CHECKOUT

from kernel.test_build_job import FakeKernel

ROOT = CHECKOUT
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
KIRSCH_GROSS_MPA = 400.0 / (40.0 * 2.0)
"""fea-kirsch's gross tension: 400 N over the plate's 40 by 2 mm section."""
KIRSCH_RATIO = 10.0 / 40.0
"""The hole's diameter over the plate's width."""
KIRSCH_PEAK_MPA = (2.0 + (1.0 - KIRSCH_RATIO) ** 3) / (1.0 - KIRSCH_RATIO) * KIRSCH_GROSS_MPA
"""The hoop stress at the hole's edge: Heywood's net-section factor 2 + (1 - d/W)³ = 2.422 over the net section,
3.229 on the gross stress, 16.146 MPa. Kirsch's factor for a hole in a plate of infinite width is 3; Howland's
solution for d/W = 0.25, as Peterson fits it, gives 3.230."""
KIRSCH_TOLERANCE = 0.03
"""How near the converged peak lies to :data:`KIRSCH_PEAK_MPA`: the 2 mm plate isn't in plane stress at its
mid-plane, which moves the 3D peak by a few per cent (README)."""
MID_SPAN_DEFLECTION_MM = 0.5854
"""The point-load approximation of the deflection at mid-span of ``fea-beam-span``, 160 × 12 × 16 mm, built in at both
ends, with 200 N treated as a point load at mid-span. Euler-Bernoulli's bending, F L³ / (192 E I) = 200 × 160³ /
(192 × 2000 × 4096) = 0.5208 mm, and Timoshenko's shear, F L / (4 κ G A) = 200 × 160 / (4 × 0.871 × 740.7 × 192) =
0.0646 mm, with Cowper's κ = 5 (1 + ν) / (6 + 5 ν) for ν = 0.35. Spreading the force over the 4 mm strip takes both
terms down to about 0.5843 mm, within the 3 % the test allows."""
MID_SPAN_STRESS_MPA = 7.619
"""The bending stress at the beam's mid-span, M / Z with Z = 12 × 16² / 6 = 512 mm³. The strip's moment is
F L / 8 less F a / 8 plus F a² / (24 L) = 4000 - 100 + 0.83 = 3900.8 N mm, for the strip's a = 4 mm. It isn't the beam's
largest: each built-in end carries F L / 8 - F a² / (24 L) = 3999.2 N mm, 7.811 MPa, inside the zone."""
NECK_STRESS_MPA = 10.0
"""The bending stress of ``fea-beam-neck``'s neck, 12 mm wide and 8 mm high, under the couple of its two 64 N forces
20 mm apart: M / Z = 64 × 20 / (12 × 8² / 6) = 1280 / 128 mm³ = 10.0 MPa, the same all along the neck."""
BLOCK_STRESS_MPA = 2.5
"""The bending stress of ``fea-beam-neck``'s root block, 16 mm high, under the same couple: 1280 / (12 × 16² / 6) =
1280 / 512 mm³ = 2.5 MPa, a quarter of the neck's. The tip block carries no more."""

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


def _build(
    tmp_path: Path, kernel: FixtureKernel, path: str | None = None, *, strength_mpa: float | None = None
) -> dict[str, CheckResult]:
    """The FEA results of a saved copy of the fixture ``kernel`` names, built on the real solver, by check. With
    ``strength_mpa``, the copy's material, which must state none, gets that strength."""
    source = tmp_path / kernel.name
    shutil.copytree(FIXTURES / kernel.name, source, ignore=shutil.ignore_patterns("__pycache__"))
    if strength_mpa is not None:
        materials = (source / "materials.toml").read_text(encoding="utf-8")
        assert all("strength_mpa" not in each["mechanical"] for each in tomllib.loads(materials).values())
        (source / "materials.toml").write_text(
            f"{materials}strength_mpa = {strength_mpa}\n", encoding="utf-8"
        )
    (tmp_path / "w").mkdir()
    project = world(tmp_path / "w", source=source)
    version = saved(project.save("the part")).version
    with _solver(tmp_path, path) as solver:
        done = build_version(project.open(), kernel, BuildCall(version, new_ulid()), solver=solver)
    assert isinstance(done, BuildDone), done
    found = {each.check: each for each in done.checks if each.check.startswith("fea.")}
    report = found["fea.stiffness"].report or {}
    print(json.dumps({"levels": report.get("levels"), "eligibility": report.get("eligibility")}, indent=1))
    return found


def test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection(
    tmp_path: Path,
) -> None:
    found = _build(tmp_path, FixtureKernel(), strength_mpa=40)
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


def test_the_kirsch_plate_converges_to_the_peak_at_its_hole_s_edge_on_straight_sided_elements(
    tmp_path: Path,
) -> None:
    """A curved stress raiser on second-order elements whose mid-side nodes lie on straight edges (M3.18): the hole of
    fea-kirsch is neither held nor loaded, so its edge lies outside the zone, and the study converges there to the
    analytic peak within :data:`KIRSCH_TOLERANCE`, which a faceted hole that read low, or a peak moved off the hole,
    would miss. The whole part's strength is then credited at the material's strength over that peak."""
    found = _build(tmp_path, FixtureKernel(name="fea-kirsch", bounds=([0.0, -20.0, -1.0], [80.0, 20.0, 1.0])))
    stiffness, strength = found["fea.stiffness"], found["fea.strength"]
    report = strength.report or {}
    assert report["status"] == "converged", report
    assert report["eligibility"]["eligible"] is True, report["eligibility"]
    peak = report["levels"][-1]["max_von_mises_mpa"]
    assert abs(peak - KIRSCH_PEAK_MPA) / KIRSCH_PEAK_MPA < KIRSCH_TOLERANCE, (peak, KIRSCH_PEAK_MPA)
    assert (strength.status.value, strength.reason) == ("pass", None)
    assert strength.measured is not None
    assert (strength.measured.quantity, strength.measured.unit.value) == ("safety_factor", "dimensionless")
    assert strength.measured.value == pytest.approx(40.0 / peak)
    assert stiffness.status.value == "pass"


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


def _requirement(fixture: str) -> dict[str, Any]:
    """The one requirement of the fixture, as its ``requirements.toml`` authors it."""
    [requirement] = tomllib.loads(
        (FIXTURES / fixture / "requirements.toml").read_text(encoding="utf-8")
    ).values()
    return requirement


def _strength_mpa(fixture: str) -> float:
    """The strength the fixture's material authors."""
    [material] = tomllib.loads((FIXTURES / fixture / "materials.toml").read_text(encoding="utf-8")).values()
    return float(material["mechanical"]["strength_mpa"])


def _bands(report: Mapping[str, Any]) -> dict[str, float]:
    """The largest stress of each feature's band, each band holding a node."""
    bands = report["eligibility"]["bands"]
    assert all(each["nodes"] > 0 for each in bands), bands
    return {each["feature"]: each["max_von_mises_mpa"] for each in bands}


SPAN = FixtureKernel(name="fea-beam-span", bounds=([0.0, -6.0, -8.0], [160.0, 6.0, 8.0]))
"""BEAM-0002 of ``tests/fixtures/fea-beam-span``: a uniform beam built in at both ends with a 4 mm load strip at
mid-span. Its largest stress outside the zone lies at mid-span, 16 mm below the strip, but the built-in ends carry more
inside the zone: the negative control of the whole-part strength rule (C-06)."""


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


def test_the_beam_built_in_at_both_ends_gets_no_whole_part_strength_credit_since_its_built_in_ends_may_govern(
    span_checks: dict[str, CheckResult],
) -> None:
    """The retained stress is the mid-span bending stress and its peak clears the zone's edge by a coarse element, but
    the stress just outside each built-in end's zone is over 80 % of it, rising into the zone: the requirement's
    subject reads ``unknown`` with no safety factor (C-06)."""
    stiffness, strength = span_checks["fea.stiffness"], span_checks["fea.strength"]
    report = strength.report or {}
    assert report["status"] == "converged", report
    assert (stiffness.status.value, stiffness.measured is not None) == ("pass", True)
    peak = report["levels"][-1]["max_von_mises_mpa"]
    assert abs(peak - MID_SPAN_STRESS_MPA) / MID_SPAN_STRESS_MPA < 0.05
    assert (report["eligibility"]["eligible"], report["eligibility"]["reason"]) == (False, "zone_may_govern")
    bands = _bands(report)
    assert set(bands) == {"fixed_left", "fixed_right", "load_strip"}
    assert min(bands["fixed_left"], bands["fixed_right"]) > BAND_SHARE * peak, bands
    [verified] = _requirement("fea-beam-span")["verified_by"]
    assert (verified["check"], verified["subject"]) == (strength.check, strength.subject)
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_ineligible",
        None,
    )
    assert "safety_factor" not in report


NECK = FixtureKernel(name="fea-beam-neck", bounds=([0.0, -6.0, -8.0], [160.0, 6.0, 8.0]))
"""BEAM-0003 of ``tests/fixtures/fea-beam-neck``: a beam held at its 16 mm root block, with an 8 mm neck between two
smooth tapers and a 16 mm tip block that carries a couple. The neck governs, 36 mm and more from every zone."""


@pytest.fixture(scope="module")
def neck_checks(tmp_path_factory: pytest.TempPathFactory) -> dict[str, CheckResult]:
    """One build of the fea-beam-neck on the real tools, which the cases below read."""
    return _build(tmp_path_factory.mktemp("neck"), NECK)


def test_every_zone_of_the_necked_beam_is_shown_not_to_govern_by_its_band_s_stress_below_80_percent_of_the_peak(
    neck_checks: dict[str, CheckResult],
) -> None:
    """The peak is the neck's bending stress, and the stress just outside each zone is the blocks' quarter of it."""
    report = neck_checks["fea.strength"].report or {}
    assert report["status"] == "converged", report
    peak = report["levels"][-1]["max_von_mises_mpa"]
    assert abs(peak - NECK_STRESS_MPA) / NECK_STRESS_MPA < 0.05
    bands = _bands(report)
    assert set(bands) == {"fixed_root", "couple_down", "couple_up"}
    assert max(bands.values()) <= BAND_SHARE * peak, bands
    assert abs(bands["fixed_root"] - BLOCK_STRESS_MPA) / BLOCK_STRESS_MPA < 0.1
    assert report["eligibility"]["eligible"] is True, report["eligibility"]


def test_the_nominal_stress_of_each_zone_s_sections_of_the_necked_beam_times_kt_stays_below_the_peak(
    neck_checks: dict[str, CheckResult],
) -> None:
    """Bead bhn-1n1pz: the sections through the root block's zone carry the couple, so their nominal stress is the
    block's M / Z, 2.5 MPa, and every zone's, times the default kt of 3, stays below the neck's 10 MPa."""
    report = neck_checks["fea.strength"].report or {}
    eligibility, peak = report["eligibility"], report["levels"][-1]["max_von_mises_mpa"]
    nominal = {each["feature"]: each["nominal_mpa"] for each in eligibility["sections"]}
    assert set(nominal) == {"fixed_root", "couple_down", "couple_up"}, eligibility["sections"]
    assert eligibility["kt"] == DEFAULT_KT
    assert abs(nominal["fixed_root"] - BLOCK_STRESS_MPA) / BLOCK_STRESS_MPA < 0.1, nominal
    assert max(nominal.values()) * DEFAULT_KT < peak, nominal


def test_the_strength_of_the_necked_beam_is_measured_and_meets_its_requirement_with_its_safety_factor_credited(
    neck_checks: dict[str, CheckResult],
) -> None:
    strength = neck_checks["fea.strength"]
    report = strength.report or {}
    requirement = _requirement("fea-beam-neck")
    [verified] = requirement["verified_by"]
    assert (verified["check"], verified["subject"]) == (strength.check, strength.subject)
    assert (strength.status.value, strength.reason) == ("pass", None)
    assert strength.measured is not None
    assert (strength.measured.quantity, strength.measured.unit.value) == (
        requirement["quantity"],
        requirement["limit"]["unit"],
    )
    strength_mpa = _strength_mpa("fea-beam-neck")
    assert strength.measured.value == pytest.approx(strength_mpa / report["levels"][-1]["max_von_mises_mpa"])
    expected = strength_mpa / NECK_STRESS_MPA
    assert abs(strength.measured.value - expected) / expected < 0.05
    assert strength.measured.value >= requirement["limit"]["min"]
