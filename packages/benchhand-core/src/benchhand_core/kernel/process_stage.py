# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The process plugins in a build job: their measurements, their print files and ``print/hints.json`` (design-v8.7
§6 Boundary, FDM; §5 Build; M3.7e, bead bhn-ni4ib.46).

A build given :class:`Processes` runs each plugin over the made parts its kernels built in this build, once the parts
stages ran, through :func:`~benchhand_core.process.run.run_processes`:

- **The same resolved inputs.** :func:`resolved_materials` gives each served made part's material sub-table of the
  plugin's process, from the record the build read once; the check registry the expected set is made from and the run's
  :class:`~benchhand_core.process.run.BuildContext` both take that one mapping, so a plugin declares an exemption from
  the material it is then run with. :func:`resolved_machines` reads each plugin's machine from the version's snapshot,
  ``.benchhand/version/machines/<process>.json`` in the staged source, never from the live library, once, before any
  part runs, and only bytes whose sha256 is the manifest's ``machines`` entry, checked against the published schema
  before the model reads them; any other snapshot is a ``build.process_unrun`` warning and the plugin gets no
  machine.
- **Measurements.** Each request the plugin asks for is one ``kernel/inspect`` request of the operation it names, of
  ``inspect``, ``wall_thickness`` and ``mass_props``, on the provider of the kernel that built the part, over the
  STEP and GLB that kernel wrote, with their verified sha256, in a new folder ``process/<pn>/<n>/``; the STEP of a
  part built in a distinct manufactured state is its manufacturing STEP, the state it is printed in. ``mass_props``
  carries the part's density from its record: the part's own ``density_g_cm3``, else its material entry's. The
  output is checked against the generated JSON Schema before the model reads it, and only a ``pass`` reply with
  exactly one entry for the part counts: that entry, as JSON, is the plugin's measurement. Any other reply gives the
  plugin nothing for that key, so its check reads ``unknown``, never a pass, and the finding says why. A request of
  another provider's hook, or of an operation the build doesn't run, is ``build.process_unrun``.
- **Print files.** Each ``export`` output request is one ``kernel/export`` request of its one format, in the part's
  ``rotation`` (:func:`~benchhand_core.process.fdm.readback.export_rotation`), in a new folder
  ``process/<pn>/<n>/`` with ``exports/`` made before dispatch. The file counts only as the one verified artifact at
  its destination whose mesh check is closed and wound outward and that holds a mesh
  (:func:`~benchhand_core.kernel.exporting.not_kept`), from a reply that lists that one file, at that destination with
  its sha256 and size, and one check, of the part and format asked; else the role stays without bytes,
  ``output.missing``, and the finding says why. The run publishes the bytes at the role in the job's own directory,
  opened again with no link followed, create-only, and keeps their sha256 and size: the build credits the role only
  with those bytes. The receipt names the kernel provider as its producer.
- **``print/hints.json``** is the build's: one row per FDM part the core's plan names, from the part's hints, its
  resolved material and the machine (:meth:`~benchhand_core.process.fdm.plugin.FdmPlugin.hints_row`), published
  create-only, its sha256 and size kept as the print files' are.

A part reused from the part cache isn't run: its entry holds its print files with the kernel's results, and the
build publishes them from it (:mod:`~benchhand_core.kernel.reuse`), but its process checks read ``check.not_run``.
Nothing here judges a check: the plugins do."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.materials_schema import ProjectMaterial
from benchhand_contracts.models.provider.protocol_schema import (
    KernelExportInput,
    KernelExportOutput,
    KernelInspectInput,
    KernelName,
)
from benchhand_contracts.models.store.machine_snapshot_schema import MachineSnapshot
from pydantic import BaseModel, ValidationError

from benchhand_core.checks.expected import PROJECT, Parts
from benchhand_core.checks.outputs import SHARED_ROLES, PlannedOutput
from benchhand_core.kernel.assemble_stage import PartFiles
from benchhand_core.kernel.build_stage import REPLY_INVALID, provider_of
from benchhand_core.kernel.exporting import not_kept, role_of
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_export, answer_inspect
from benchhand_core.kernel.staging import ExpectedOutput, KernelStagingError, match_outputs
from benchhand_core.machines.snapshot import SNAPSHOT_DIR, parse_snapshot, read_snapshot_bytes
from benchhand_core.process.fdm.hints import hints_document
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.fdm.readback import export_rotation
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.registry import ProcessRegistry, resolved_material
from benchhand_core.process.run import BuildContext, DispatchPlan, run_processes
from benchhand_core.project.job import PATH_REFUSED, Job, make_new_job_folder, publish_in_job
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import PASS, HookOutcome, failed
from benchhand_core.record.finding import error, warning

__all__ = [
    "PROCESS_OUT",
    "PROCESS_UNRUN",
    "ProcessKernel",
    "ProcessRun",
    "Processes",
    "StageInputs",
    "publish_hints",
    "resolved_machines",
    "resolved_materials",
    "run_stage",
]

PROCESS_OUT = "process"
"""The folder in the job directory that holds one new folder per kernel request a plugin's part needs."""
PROCESS_UNRUN = "build.process_unrun"
_INSPECT_HOOK = "kernel/inspect"
_EXPORT_HOOK = "kernel/export"
_EXPORT = "export"
_FDM = "fdm"
_MEASURED = frozenset({"inspect", "wall_thickness", "mass_props"})
"""The ``kernel/inspect`` operations whose one entry per part the build hands a plugin as its measurement."""
_INSPECT_OUTPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelInspectOutput"
_EXPORT_OUTPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelExportOutput"
_MESSAGE_MAX = 4000


class ProcessKernel(Protocol):
    """The way a build job reaches a kernel provider's ``kernel/inspect`` and ``kernel/export`` hooks."""

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = "kernel/build"
    ) -> HookOutcome | ProviderFailure:
        """One ``hook`` request of the input ``stage``, as JSON, on the provider ``name``, writing below
        ``out_dir``."""
        ...


@dataclass(frozen=True)
class Processes:
    """What a build runs its process plugins with: the ``registry`` of plugins and the ``kernel`` that measures and
    exports their parts."""

    registry: ProcessRegistry
    kernel: ProcessKernel


@dataclass(frozen=True)
class StageInputs:
    """What the run reads of the build: each part's ``geometry`` and the kernel that built it, by part number, each
    part's ``densities`` from its record, and the resolved ``materials`` and ``machines``."""

    geometry: Mapping[str, tuple[KernelName, PartFiles]]
    densities: Mapping[str, float] = field(default_factory=dict)
    materials: Mapping[str, BaseModel] = field(default_factory=dict)
    machines: Mapping[str, BaseModel] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessRun:
    """What the plugins gave the build: their check ``results``, the outputs returned for roles no plugin planned,
    the producer of each print file by its role, the findings of the run and what it ``published``."""

    results: tuple[CheckResult, ...] = ()
    unplanned: tuple[PlannedOutput, ...] = ()
    producers: Mapping[str, str] = field(default_factory=dict)
    findings: tuple[Finding, ...] = ()
    published: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    """The sha256 and size of the bytes this run published at each print role: the only bytes there that count."""
    data: Mapping[str, bytes] = field(default_factory=dict)
    """The bytes this run published at each print role, which the part's part-cache entry stores."""


def resolved_materials(
    registry: ProcessRegistry, parts: Parts, materials: Mapping[str, ProjectMaterial]
) -> dict[str, BaseModel]:
    """Each served made part's material sub-table of its plugin's process, by part number, from the record's
    ``materials``; a part whose material entry has none is left out, so it gets its plugin's built-in material."""
    found: dict[str, BaseModel] = {}
    for plugin, part in registry.served(parts):
        entry = materials.get(part.file.material or "")
        table = getattr(entry, plugin.id, None) if entry is not None else None
        if isinstance(table, BaseModel):
            found[part.pn] = table
    return found


def resolved_machines(
    registry: ProcessRegistry, source: Path, saved: Mapping[str, str]
) -> tuple[dict[str, BaseModel], list[Finding]]:
    """Each plugin's machine from the version's snapshot of its process in the staged ``source``, by plugin id, read
    once and only when its bytes are the ones the version's manifest lists, ``saved`` by process, and they hold a
    machine of the plugin's model under the published schema. A ``build.process_unrun`` warning for each snapshot that
    doesn't read so, or that the manifest lists and the source lacks: the plugin then gets no machine, so the checks
    that need one read unknown."""
    machines: dict[str, BaseModel] = {}
    findings: list[Finding] = []
    for key, plugin in sorted(registry.plugins.items()):
        path = f"{SNAPSHOT_DIR}/{key}.json"
        try:
            snapshot = _saved_snapshot(source, key, saved.get(key))
        except (OSError, ValueError) as refused:
            message = (
                f"the machine snapshot {path} doesn't read as the version's ({refused}), so the {key} plugin has "
                "no machine"
            )
            findings.append(warning(PROCESS_UNRUN, path, message[:_MESSAGE_MAX], subject=PROJECT))
            continue
        if snapshot is not None and isinstance(snapshot.machine, plugin.machine_model):
            machines[key] = snapshot.machine
    return machines, findings


def _saved_snapshot(source: Path, process: str, sha256: str | None) -> MachineSnapshot | None:
    """The snapshot of ``process`` below ``source`` when its bytes have the manifest's ``sha256``; None when the
    manifest lists none and the source holds none. ``ValueError`` otherwise."""
    data = read_snapshot_bytes(source, process)
    if data is None and sha256 is None:
        return None
    if data is None:
        raise ValueError("the version's manifest lists it and the source holds none")
    if sha256 is None:
        raise ValueError("the version's manifest lists no snapshot of its process")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("its bytes aren't the ones the version's manifest lists")
    return parse_snapshot(data, process)


def run_stage(
    processes: Processes, job: Job, parts: Parts, plan: DispatchPlan, given: StageInputs
) -> ProcessRun:
    """Run each served part of ``parts``, each built in this build with its ``given`` geometry, through its plugin,
    with the print files published in the job directory at the roles ``plan`` gives
    (:func:`~benchhand_core.project.job.publish_in_job`: the job's own directory, opened again with no link
    followed, create-only)."""
    stage = _Stage(processes.kernel, job, given)
    context = BuildContext(stage.measure, stage.produce, given.machines, given.materials)
    kept: dict[str, bytes] = {}
    run = run_processes(
        processes.registry, parts, context, job.folder, plan, publish=_job_publisher(job, kept)
    )
    producers = {role: name for role, name in stage.producers.items() if role in run.published}
    findings = (*stage.findings, *run.findings)
    data = {
        role: kept[role]
        for role, (sha256, _) in run.published.items()
        if role in kept and hashlib.sha256(kept[role]).hexdigest() == sha256
    }
    return ProcessRun(run.results, run.unplanned, producers, findings, dict(run.published), data)


def _job_publisher(job: Job, kept: dict[str, bytes]) -> Callable[[str, bytes], Finding | None]:
    def publish(role: str, data: bytes) -> Finding | None:
        refused = _publish(job, role, data)
        if refused is None:
            kept[role] = data
        return refused

    return publish


def _publish(job: Job, role: str, data: bytes) -> Finding | None:
    """Publish ``data`` at ``role`` in the job directory, create-only: None once it is published, else
    ``build.path_refused``, an entry already there, such as a link or another writer's file, kept as it was."""
    try:
        published = publish_in_job(job, role, data)
    except FileExistsError:
        message = f"{role} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, role, message, subject=PROJECT)
    return published if isinstance(published, Finding) else None


def publish_hints(
    registry: ProcessRegistry, job: Job, plan: Sequence[PlannedOutput], given: StageInputs, parts: Parts
) -> tuple[str, int] | Finding | None:
    """Publish ``print/hints.json`` with a row for each FDM part the plan's role names, from the record's
    ``parts``, create-only: the sha256 and size of the bytes published, None when the plan has no such role, the
    refusal otherwise."""
    role = SHARED_ROLES[_FDM]
    planned = next((each for each in plan if each.role == role and each.process is None), None)
    plugin = registry.plugins.get(_FDM)
    if planned is None or not isinstance(plugin, FdmPlugin):
        return None
    rows = {}
    for pn in planned.rows:
        part = Part(pn, parts[pn])
        material = resolved_material(plugin, part, given.materials)
        rows[pn] = plugin.hints_row(part, material, given.machines.get(plugin.id))
    data = hints_document(rows)
    refused = _publish(job, role, data)
    return refused if refused is not None else (hashlib.sha256(data).hexdigest(), len(data))


@dataclass
class _Stage:
    """The build's side of one run: each part's requests, each in a new folder of its own."""

    kernel: ProcessKernel
    job: Job
    given: StageInputs
    findings: list[Finding] = field(default_factory=list)
    producers: dict[str, str] = field(default_factory=dict)
    folders: dict[str, int] = field(default_factory=dict)

    def measure(self, part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        found: dict[str, Any] = {}
        for request in requests:
            entry = self._measured(part.pn, request)
            if isinstance(entry, Finding):
                self.findings.append(entry)
            else:
                found[request.key] = entry
        return found

    def produce(self, part: Part, request: OutputRequest) -> bytes | Finding:
        name, folder, asked = self._export_request(part.pn, request)
        if isinstance(asked, Finding):
            return asked
        outcome = self.kernel.request(name, folder, asked, _EXPORT_HOOK)
        data = _exported(name, folder, asked, outcome)
        if isinstance(data, Finding):
            return data
        self.producers[request.role] = name
        return data

    def _folder(self, pn: str) -> Path | Finding:
        """A new folder for the next request of ``pn``: ``process/<pn>/<n>/``."""
        self.folders[pn] = self.folders.get(pn, 0) + 1
        return make_new_job_folder(self.job, f"{PROCESS_OUT}/{pn}/{self.folders[pn]}")

    def _geometry(self, pn: str) -> tuple[str, dict[str, Any]]:
        kernel, files = self.given.geometry[pn]
        geometry = {
            "pn": pn,
            "step": {"path": str(files.step), "sha256": files.step_sha256},
            "glb": {"path": str(files.glb), "sha256": files.glb_sha256},
            "source": files.source,
        }
        return provider_of(kernel), geometry

    def _measured(self, pn: str, request: MeasureRequest) -> dict[str, Any] | Finding:
        """The part's one entry of the reply to ``request``, or the finding that says why there is none."""
        if request.provider is not None or request.operation not in _MEASURED:
            return _unrun(pn, f"the measurement {request.key}, {request.operation}, isn't one a build runs")
        name, geometry = self._geometry(pn)
        asked: dict[str, Any] = {**request.arguments, "operation": request.operation}
        asked |= {"geometry": [geometry], "parts": [pn]}
        if request.operation == "mass_props" and pn in self.given.densities:
            asked["densities"] = [{"pn": pn, "gPerCm3": self.given.densities[pn]}]
        try:
            KernelInspectInput.model_validate(asked)
        except ValidationError as refused:
            return _unrun(
                pn,
                f"the measurement {request.key} breaks the kernel's contract: {refused.errors()[0]['msg']}",
            )
        folder = self._folder(pn)
        if isinstance(folder, Finding):
            return folder
        return _entry(name, pn, request.operation, self.kernel.request(name, folder, asked, _INSPECT_HOOK))

    def _export_request(self, pn: str, request: OutputRequest) -> tuple[str, Path, dict[str, Any] | Finding]:
        """The provider, the folder and the ``kernel/export`` request of one output ``request``, or the finding that
        says why none is sent."""
        name, geometry = self._geometry(pn)
        if request.provider is not None or request.operation != _EXPORT:
            return (
                name,
                Path(),
                _unrun(pn, f"the output {request.role}, {request.operation}, isn't one a build makes"),
            )
        folder = self._folder(pn)
        if isinstance(folder, Finding):
            return name, Path(), folder
        exports = make_new_job_folder(self.job, f"{PROCESS_OUT}/{pn}/{self.folders[pn]}/exports")
        if isinstance(exports, Finding):
            return name, folder, exports
        fmt = request.arguments.get("format")
        rotation = export_rotation(request.arguments.get("orientation"))
        asked = {
            "geometry": [geometry],
            "parts": [{"pn": pn, **({"rotation": rotation} if rotation is not None else {})}],
            "formats": [fmt],
            "outputs": [{"pn": pn, "format": fmt, "path": str(exports / f"{pn}.{fmt}")}],
        }
        try:
            KernelExportInput.model_validate(asked)
        except ValidationError as refused:
            why = f"the output {request.role} breaks the kernel's contract: {refused.errors()[0]['msg']}"
            return name, Path(), _unrun(pn, why)
        return name, folder, asked


def _unrun(pn: str, why: str) -> Finding:
    message = f"{why}, so the plugin's checks that need it read unknown"
    return error(PROCESS_UNRUN, PROCESS_OUT, message[:_MESSAGE_MAX], subject=pn)


def _invalid(name: str, pn: str, why: str) -> Finding:
    return error(REPLY_INVALID, name, f"the {why} reply of {name} for {pn} breaks its contract", subject=pn)


def _contradicts(name: str, pn: str, fmt: str, why: str) -> Finding:
    message = f"the {fmt} export reply of {name} for {pn} {why}, so its file isn't kept"
    return error(REPLY_INVALID, name, message, subject=pn)


def _outcome(outcome: HookOutcome | ProviderFailure) -> tuple[HookOutcome, Any]:
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw = (hooked.result or {}).get("output") if hooked.failure is None else None
    return hooked, raw


def _entry(
    name: str, pn: str, operation: str, outcome: HookOutcome | ProviderFailure
) -> dict[str, Any] | Finding:
    """The one entry for ``pn`` of a passing ``operation`` reply, as JSON; else the finding that says why not."""
    hooked, raw = _outcome(outcome)
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return _invalid(name, pn, operation)
    answer = answer_inspect(KernelReply(hooked, name), pn, operation)
    if answer.output is None or hooked.coverage != PASS or raw is None:
        return answer.findings[0] if answer.findings else _invalid(name, pn, operation)
    own = [each for each in raw["values"]["parts"] if each.get("pn") == pn]
    if len(own) != 1:
        return _invalid(name, pn, operation)
    return dict(own[0])


def _exported(
    name: str, folder: Path, asked: Mapping[str, Any], outcome: HookOutcome | ProviderFailure
) -> bytes | Finding:
    """The bytes of the one file ``asked`` names, from a reply whose verified artifact at its destination is a
    closed, outward-wound mesh and that agrees with itself: one file row, of the part and format asked, at the
    destination asked, with the artifact's sha256 and size, and one check of that part and format. Else the finding
    that says why the role gets none."""
    (output,) = asked["outputs"]
    pn, fmt = output["pn"], output["format"]
    hooked, raw = _outcome(outcome)
    if raw is not None and violations(_EXPORT_OUTPUT, raw):
        return _invalid(name, pn, "export")
    answer = answer_export(KernelReply(hooked, name), pn)
    if not isinstance(answer.output, KernelExportOutput) or hooked.coverage != PASS:
        return answer.findings[0] if answer.findings else _invalid(name, pn, "export")
    expected = [ExpectedOutput(pn, role_of(fmt), output["path"])]
    try:
        saved = match_outputs(str(folder), expected, hooked.artifacts)[pn][role_of(fmt)]
    except KernelStagingError as refused:
        return error(
            refused.code, name, f"the export reply of {name}: {refused.message}"[:_MESSAGE_MAX], subject=pn
        )
    files = [(row.pn, row.format.value, row.path, row.sha256, row.bytes) for row in answer.output.files]
    if files != [(pn, fmt, output["path"], saved.sha256, saved.size)]:
        return _contradicts(name, pn, fmt, "lists its files as other than the one verified file asked")
    checks = answer.output.checks
    if [(each.pn, each.format.value) for each in checks] != [(pn, fmt)]:
        return _contradicts(
            name, pn, fmt, "holds other mesh checks than the one of the part and format asked"
        )
    refused = not_kept(pn, fmt, checks[0], saved.data)
    return saved.data if refused is None else refused
