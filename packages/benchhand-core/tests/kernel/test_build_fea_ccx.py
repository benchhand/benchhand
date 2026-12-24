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
from pathlib import Path
from typing import Any

import pytest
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
BEAM = ROOT / "providers/solver-calculix/tests/fixtures/fea-beam"
FEA_BEAM = ROOT / "tests/fixtures/fea-beam"
SUBJECT = "BEAM-0001/tip"
TIP_DEFLECTION_MM = 2.0
"""Euler-Bernoulli's tip deflection of the beam, F L³ / (3 E I) = 10 × 100³ / (3 × 2000 × 833.3) mm."""

pytestmark = [
    pytest.mark.skipif(
        not PYTHON or None in TOOLS.values(),
        reason="needs BENCHHAND_TEST_SOLVER_PYTHON with the solver provider installed, and gmsh and ccx on PATH",
    ),
    pytest.mark.timeout(1800),
]


class BeamKernel(FakeKernel):
    """Gives the beam the kernel-written STEP and features of the fixture, and a build record of its bounds."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        artifacts, rows = [], []
        record = {"metrics": {"bounds_mm": {"min": [0.0, -5.0, -5.0], "max": [100.0, 5.0, 5.0]}}}
        files = {
            "step": (BEAM / "part.step").read_bytes(),
            "glb": b"glTF",
            "features": (BEAM / "features.json").read_bytes(),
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
def _solver(tmp_path: Path) -> Iterator[KitSolver]:
    scratch = tmp_path / "kit"
    scratch.mkdir()
    root = tmp_path / "no-freecad"
    root.mkdir()
    env = {
        **provider_environment([]),
        "PATH": os.environ["PATH"],
        "BENCHHAND_FREECAD_ROOT": str(root),
        "HOME": str(tmp_path),
    }
    manifest = load_manifest(MANIFEST)
    kit = Kit(
        command=[PYTHON, "-m", "benchhand_solver_calculix"], scratch=scratch, env=env, manifest=manifest
    )
    with kit.ready() as (session, _):
        yield KitSolver(kit, session)


def test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection(
    tmp_path: Path,
) -> None:
    source = tmp_path / "fea-beam"
    shutil.copytree(FEA_BEAM, source)
    with (source / "materials.toml").open("a", encoding="utf-8") as file:
        file.write("strength_mpa = 40\n")
    (tmp_path / "w").mkdir()
    project = world(tmp_path / "w", source=source)
    version = saved(project.save("the beam")).version

    with _solver(tmp_path) as solver:
        done = build_version(project.open(), BeamKernel(), BuildCall(version, new_ulid()), solver=solver)

    assert isinstance(done, BuildDone), done
    found = {each.check: each for each in done.checks if each.subject == SUBJECT}
    stiffness, strength = found["fea.stiffness"], found["fea.strength"]
    report = stiffness.report or {}
    print(json.dumps(report["levels"], indent=1))
    assert report["status"] == "converged", report
    assert 2 <= len(report["levels"]) <= 5
    assert stiffness.status.value == "pass"
    assert stiffness.measured is not None
    assert abs(stiffness.measured.value - TIP_DEFLECTION_MM) / TIP_DEFLECTION_MM < 0.03
    # The cantilever's largest stress outside the zone lies at the zone's edge by the held face, which the
    # singularity there governs: C-06 gives it no strength credit.
    assert (strength.status.value, strength.reason) == ("unknown", "fea.strength_ineligible")
    assert report["eligibility"]["reason"] == "peak_at_zone_edge"
