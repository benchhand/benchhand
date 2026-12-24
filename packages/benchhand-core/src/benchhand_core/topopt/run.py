# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One topology run: the mesh, the core's copy of it, the density run and the record (design-v8.7 §6 Topology
optimisation; O25, C-25, C-42, K-3; M3.21, bead bhn-ni4ib.22).

The order is fixed. ``solver/mesh`` on ``solver-calculix`` meshes the part's STEP with one group for each feature and role
(:mod:`~benchhand_core.topopt.plan`). The core checks and keeps its own copy of the mesh and the group map
(:mod:`~benchhand_core.topopt.mesh`). ``solver/density`` on ``topopt-scikit`` is sent that copy, never the files the mesh
provider wrote. A field the provider returns is read by the core (:mod:`~benchhand_core.topopt.field`), and the field and
its record (:mod:`~benchhand_core.topopt.record`) are written to the request's destination, the field first and the record
last, each by an atomic rename. A run that wrote only the field has no record, and a later run replaces both.

A run that converged, and one that reached its iteration limit (``topopt.not_converged``), have a field and a record.
Every other end, a refusal or a failure of either provider, a reply the core can't use or a destination that can't be
written, has a finding and writes nothing. A field is a suggestion: nothing here is a check or a pass."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import SolverDensityOutput
from benchhand_contracts.models.solver.topopt_schema import TopoptRecord

from benchhand_core.middleware.step import ToolReport
from benchhand_core.providers import ProviderFailure, ProviderHost
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome, PendingCall
from benchhand_core.providers.findings import failure_finding
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.field import FieldError, read_density
from benchhand_core.topopt.mesh import CoreMesh, keep_mesh
from benchhand_core.topopt.plan import GroupPlan, plan_groups
from benchhand_core.topopt.record import FieldFile, build_record, record_bytes
from benchhand_core.topopt.request import TopoptRequest

__all__ = ["DENSITY_PROVIDER", "FIELD_ROLE", "MESH_PROVIDER", "TopoptOutcome", "TopoptRequest", "run_topopt"]

MESH_PROVIDER = "solver-calculix"
DENSITY_PROVIDER = "topopt-scikit"
FIELD_ROLE = "density-field"
_DENSITY_OUTPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/SolverDensityOutput"
_POLL_S = 0.25


@dataclass(frozen=True)
class TopoptOutcome:
    """What a run came to: the ``record`` and the paths of the field and the record it wrote, or the ``finding`` that
    stopped it. ``reason`` is a provider's coverage reason, which starts with its code, such as ``topopt.no_support``,
    when a provider refused the request."""

    record: TopoptRecord | None = None
    field: Path | None = None
    record_path: Path | None = None
    finding: Finding | None = None
    reason: str | None = None


class _Hooks:
    """The hooks of the solver providers, each as one lease and one request, over the job's ``report``, waited for
    until the reply, or until ``cancelled`` is true, which cancels the request."""

    def __init__(self, host: ProviderHost, report: ToolReport, cancelled: Callable[[], bool]) -> None:
        self._host = host
        self._report = report
        self._cancelled = cancelled

    def call(self, provider: str, hook: str, out_dir: Path, body: Mapping[str, Any]) -> HookOutcome:
        """``solver/<hook>`` on ``provider`` writing below ``out_dir``. Raises :class:`Stopped` when the call failed."""
        try:
            opened = self._host.open_inputs(self._report, [provider])
        except ProviderFailure as failure:
            raise _failed(failure, provider, hook) from failure
        lease = self._host.lease(provider, report=self._report, inputs=opened)
        if lease.failure is not None:
            raise _failed(lease.failure, provider, hook)
        with lease:
            params = {
                "projectRoot": str(self._host.project_root),
                "outDir": str(out_dir),
                "input": dict(body),
            }
            pending = lease.call(f"solver/{hook}", params)
            outcome = self._wait(pending)
        self._host.record_uses(self._report.context.call_id, pending.uses)
        for use in pending.uses:
            self._report.provider(use.name)
        if outcome.failure is not None:
            raise _failed(outcome.failure, provider, hook)
        return outcome

    def _wait(self, pending: PendingCall) -> HookOutcome:
        while True:
            try:
                return pending.result(_POLL_S)
            except TimeoutError:
                if self._cancelled():
                    pending.cancel()
                    return pending.result(None)


def _failed(failure: ProviderFailure, provider: str, hook: str) -> Stopped:
    return Stopped(failure_finding(failure, provider, "solver", hook), failure.message)


def run_topopt(
    host: ProviderHost,
    report: ToolReport,
    request: TopoptRequest,
    work: Path,
    cancelled: Callable[[], bool] = lambda: False,
) -> TopoptOutcome:
    """Run ``request`` on the providers of ``host``. ``work`` is an existing folder for the run's scratch: the run
    makes one folder of its own in it and removes that folder when it ends."""
    hooks = _Hooks(host, report, cancelled)
    plan = plan_groups(request.cases, request.keep)
    folder = Path(tempfile.mkdtemp(prefix="topopt-", dir=work))
    try:
        mesh = _mesh(hooks, request, plan, folder)
        output, field = _density(hooks, request, plan, mesh, folder)
        record = build_record(request, plan, mesh, output, field)
        field_path, record_path = _publish(request, field, record)
    except Stopped as stopped:
        return TopoptOutcome(finding=stopped.finding, reason=stopped.reason)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return TopoptOutcome(record, field_path, record_path)


def _mesh(hooks: _Hooks, request: TopoptRequest, plan: GroupPlan, folder: Path) -> CoreMesh:
    """The core's copy of the mesh ``solver-calculix`` made for ``plan``, in ``folder / core``."""
    out = folder / "mesh"
    out.mkdir()
    body = {
        "step": str(request.step),
        "features": str(request.features),
        "sizeMm": request.size_mm,
        "order": 1,
        "groups": list(plan.groups),
        "mesh": str(out / "mesh.msh"),
        "groupMap": str(out / "groups.json"),
    }
    outcome = hooks.call(MESH_PROVIDER, "mesh", out, body)
    if outcome.coverage == "fail":
        raise Stopped.mesh_refused(outcome.reason or "solver/mesh failed with no reason")
    return keep_mesh(outcome, plan, folder / "core")


def _density(
    hooks: _Hooks, request: TopoptRequest, plan: GroupPlan, mesh: CoreMesh, folder: Path
) -> tuple[SolverDensityOutput, FieldFile]:
    """The run on the core's copy of ``mesh``: the provider's output and the field the core read."""
    out = folder / "density"
    out.mkdir()
    name = f"{request.name}.vtu"
    body = {
        "mesh": str(mesh.mesh),
        "meshSha256": mesh.mesh_sha256,
        "groupMap": str(mesh.group_map),
        "material": request.material.model_dump(mode="json", by_alias=True),
        "cases": list(plan.cases),
        "keep": list(plan.keep),
        "volumeFraction": request.volume_fraction,
        "filterRadiusMm": request.filter_radius_mm,
        "maxIterations": request.max_iterations,
        "field": str(out / name),
    }
    outcome = hooks.call(DENSITY_PROVIDER, "density", out, body)
    output = _output(outcome)
    fields = [each for each in outcome.artifacts if each.role == FIELD_ROLE]
    if output.iterations is None or len(fields) != 1 or fields[0].name != name:
        raise Stopped.density_refused(outcome.reason or "solver/density gave no field")
    return output, _field(fields[0])


def _output(outcome: HookOutcome) -> SolverDensityOutput:
    raw = (outcome.result or {}).get("output")
    if raw is None or violations(_DENSITY_OUTPUT, raw):
        raise Stopped.field_invalid(
            "the solver/density reply has no SolverDensityOutput its contract accepts"
        )
    return SolverDensityOutput.model_validate(raw)


def _field(artifact: VerifiedArtifact) -> FieldFile:
    try:
        return FieldFile(artifact.name, artifact.data, read_density(artifact.data))
    except FieldError as error:
        raise Stopped.field_invalid(str(error)) from error


def _publish(request: TopoptRequest, field: FieldFile, record: TopoptRecord) -> tuple[Path, Path]:
    """Write the field, then its record, in the request's destination."""
    field_path = request.destination / field.name
    record_path = request.destination / f"{request.name}.record.json"
    try:
        request.destination.mkdir(parents=True, exist_ok=True)
        write_atomic(field_path, field.data)
        write_atomic(record_path, record_bytes(record))
    except OSError as error:
        raise Stopped.write_failed(
            f"the field and its record couldn't be written below {request.destination}: {error}"
        ) from error
    return field_path, record_path
