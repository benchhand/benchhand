# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One topology run: the mesh, the core's copy of it, the density run and the record (design-v8.7 §6 Topology
optimisation; O25, C-25, C-42, K-3; M3.21, bead bhn-ni4ib.22).

The order is fixed. The core copies the part's STEP and features document from its build, held to the build's receipt
(:mod:`~benchhand_core.topopt.source`). ``solver/mesh`` on ``solver-calculix`` meshes that copy of the STEP with one group
for each feature and role (:mod:`~benchhand_core.topopt.plan`). The core checks and keeps its own copy of the mesh and the
group map (:mod:`~benchhand_core.topopt.mesh`). ``solver/density`` on ``topopt-scikit`` is sent that copy, never the files
the mesh provider wrote. A field the provider returns with an ``unknown`` coverage is read by the core
(:mod:`~benchhand_core.topopt.field`), its figures and field are held to the request and the mesh
(:mod:`~benchhand_core.topopt.figures`), and the field and its record (:mod:`~benchhand_core.topopt.record`) are
published together as a new folder of the project's topology cache (:mod:`~benchhand_core.topopt.publish`), never over
one that is there.

A run that converged, and one that reached its iteration limit (``topopt.not_converged``), have a field and a record.
Every other end, a build that doesn't hold, a refusal or a failure of either provider, a reply the core can't use or a
run folder that can't be published, has a finding and publishes nothing. So does a run whose job accepted a cancel
before the run reached publication, a cancel after the density reply included (``topopt.cancelled``): the run asks
the job's commit point immediately before it publishes (:class:`Cancel`), and a cancel that comes after it leaves the
job its field. A field is a suggestion: nothing here is a check or a pass."""

from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import SolverDensityOutput
from benchhand_contracts.models.solver.topopt_schema import TopoptRecord
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.middleware.step import ToolReport
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import ProviderFailure, ProviderHost, ProviderUse
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome, PendingCall
from benchhand_core.providers.findings import failure_finding
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.field import FieldError, read_field
from benchhand_core.topopt.figures import check_field, check_figures
from benchhand_core.topopt.mesh import CoreMesh, keep_mesh
from benchhand_core.topopt.plan import GroupPlan, plan_groups
from benchhand_core.topopt.publish import FIELD_NAME, RECORD_NAME, project_identity, publish
from benchhand_core.topopt.record import FieldFile, build_record, record_bytes
from benchhand_core.topopt.request import BuildSource, TopoptRequest
from benchhand_core.topopt.source import StagedSource, stage_source

__all__ = [
    "DENSITY_PROVIDER",
    "FIELD_ROLE",
    "MESH_PROVIDER",
    "NO_CANCEL",
    "BuildSource",
    "Cancel",
    "TopoptOutcome",
    "TopoptRequest",
    "run_topopt",
]

MESH_PROVIDER = "solver-calculix"
DENSITY_PROVIDER = "topopt-scikit"
FIELD_ROLE = "density-field"
_DENSITY_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/SolverDensityOutput")
_POLL_S = 0.25
_RUN = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
"""A run folder's name: a ULID."""


@dataclass(frozen=True)
class Cancel:
    """How a run's job cancels it. ``asked`` is true once a cancel was asked, which cancels the provider request the
    run waits for. ``settle`` is the job's commit point (:meth:`~benchhand_core.tools.thread_work.ThreadWork.settle`),
    asked immediately before publication: False when the job accepted a cancel first, such as one that came after
    the density reply, and the run then publishes nothing (``topopt.cancelled``); True settles the job, which no cancel
    changes from then on."""

    asked: Callable[[], bool] = lambda: False
    settle: Callable[[], bool] = lambda: True


NO_CANCEL = Cancel()
"""A run no job cancels."""


@dataclass(frozen=True)
class TopoptOutcome:
    """What a run came to: the ``record`` and the paths of the field and the record it published, or the ``finding``
    that stopped it. ``reason`` is a provider's coverage reason, which starts with its code, such as ``topopt.no_support``,
    when a provider refused the request."""

    record: TopoptRecord | None = None
    field: Path | None = None
    record_path: Path | None = None
    finding: Finding | None = None
    reason: str | None = None


class _Hooks:
    """The hooks of the solver providers, each as one lease and one request, over the job's ``report``, waited for
    until the reply, or until ``cancelled`` is true, which cancels the request. The host holds the uses of every hook
    the run called under the report's call, the mesh provider's beside the density provider's, so the stamp names
    both."""

    def __init__(self, host: ProviderHost, report: ToolReport, cancelled: Callable[[], bool]) -> None:
        self._host = host
        self._report = report
        self._cancelled = cancelled
        self._uses: dict[str, ProviderUse] = {}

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
        self._uses.update((use.name, use) for use in pending.uses)
        self._host.record_uses(self._report.context.call_id, tuple(self._uses.values()))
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
    cancel: Cancel = NO_CANCEL,
) -> TopoptOutcome:
    """Run ``request`` on the providers of ``host``, whose project folder holds the build of its source and the
    topology cache. ``work`` is an existing folder for the run's scratch: the run makes one folder of its own in it
    and removes that folder when it ends. ``cancel`` is how the run's job cancels it."""
    run = new_ulid() if request.run is None else request.run
    if not _RUN.fullmatch(run):
        stopped = Stopped.write_failed(f"the run folder's name {run[:64]!r} isn't a ULID")
        return TopoptOutcome(finding=stopped.finding)
    hooks = _Hooks(host, report, cancel.asked)
    folder = Path(tempfile.mkdtemp(prefix="topopt-", dir=work))
    try:
        identity = project_identity(host.project_root)
        source = stage_source(host.project_root, request.source, folder / "source", request.cases)
        plan = plan_groups(source.cases, request.keep)
        mesh = _mesh(hooks, (request, source), plan, folder)
        output, field = _density(hooks, (request, source), plan, mesh, folder)
        record = build_record(request, (source, plan, mesh), output, field)
        if not cancel.settle():
            raise Stopped.cancelled("the run was cancelled before its field was published, so none was")
        published = publish(host.project_root, run, (field.data, record_bytes(record)), identity)
    except Stopped as stopped:
        return TopoptOutcome(finding=stopped.finding, reason=stopped.reason)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return TopoptOutcome(record, published / FIELD_NAME, published / RECORD_NAME)


def _mesh(
    hooks: _Hooks, asked: tuple[TopoptRequest, StagedSource], plan: GroupPlan, folder: Path
) -> CoreMesh:
    """The core's copy of the mesh ``solver-calculix`` made of the staged source for ``plan``, in ``folder / core``."""
    request, source = asked
    out = folder / "mesh"
    out.mkdir()
    body = {
        "step": str(source.built.step.path),
        "features": str(source.built.features.path),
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
    hooks: _Hooks, asked: tuple[TopoptRequest, StagedSource], plan: GroupPlan, mesh: CoreMesh, folder: Path
) -> tuple[SolverDensityOutput, FieldFile]:
    """The run on the core's copy of ``mesh``, with the saved part's material: the provider's output and the field
    the core read, each checked."""
    request, source = asked
    out = folder / "density"
    out.mkdir()
    name = FIELD_NAME
    body = {
        "mesh": str(mesh.mesh),
        "meshSha256": mesh.mesh_sha256,
        "groupMap": str(mesh.group_map),
        "material": source.material.model_dump(mode="json", by_alias=True),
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
    if (
        outcome.coverage != "unknown"
        or output.iterations is None
        or len(fields) != 1
        or fields[0].name != name
    ):
        raise Stopped.density_refused(
            outcome.reason or f"solver/density gave coverage {outcome.coverage} and no field the core keeps"
        )
    check_figures(output, request.volume_fraction, request.max_iterations)
    field = _field(fields[0])
    check_field(field.field, output, mesh, (plan, request.volume_fraction))
    return output, field


def _output(outcome: HookOutcome) -> SolverDensityOutput:
    raw = (outcome.result or {}).get("output")
    if raw is None or violations(_DENSITY_OUTPUT, raw):
        raise Stopped.field_invalid(
            "the solver/density reply has no SolverDensityOutput its contract accepts"
        )
    return SolverDensityOutput.model_validate(raw)


def _field(artifact: VerifiedArtifact) -> FieldFile:
    try:
        return FieldFile(artifact.name, artifact.data, read_field(artifact.data))
    except FieldError as error:
        raise Stopped.field_invalid(str(error)) from error
