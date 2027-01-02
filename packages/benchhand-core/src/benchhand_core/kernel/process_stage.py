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
  ``inspect``, ``wall_thickness``, ``mass_props`` and ``support_map``, on the provider of the kernel that built the part, over the
  STEP and GLB that kernel wrote, with their verified sha256, in a new folder ``process/<pn>/<n>/``. ``support_map``
  goes to :data:`PRINT_KERNEL`'s provider instead, the one that exports the print files, as the map bounds the
  triangles of their mesh, which another OCCT may cut differently, and a reply that names another kernel counts for
  nothing. The STEP of a
  part built in a distinct manufactured state is its manufacturing STEP, the state it is printed in, and its
  ``support_map`` is ``build.process_unrun``, as its features document holds the installed state's witnesses, which
  a face of the manufacturing STEP may hold by chance. ``mass_props``
  carries the part's density from its record: the part's own ``density_g_cm3``, else its material entry's. The
  output is checked against the generated JSON Schema before the model reads it, and only a ``pass`` reply with
  exactly one entry for the part counts: that entry, as JSON, is the plugin's measurement. Any other reply gives the
  plugin nothing for that key, so its check reads ``unknown``, never a pass, and the finding says why. A request of
  another provider's hook, or of an operation the build doesn't run, is ``build.process_unrun``.
- **Print files.** The plugin's ``export`` measurement of a part's print pair is one ``kernel/export`` request of
  both formats, in the part's ``rotation`` (:func:`~benchhand_core.process.fdm.readback.export_rotation`), on
  :data:`PRINT_KERNEL`'s provider whatever kernel built the part, as lib3mf and trimesh, which read the files back,
  are in the build123d environment only (M3.20). It goes in a new folder ``process/<pn>/<n>/`` with ``exports/``
  made before dispatch. A file counts only as the verified artifact at its destination whose mesh check is closed
  and wound outward and that holds a mesh (:func:`~benchhand_core.kernel.exporting.not_kept`), from a reply that
  names :data:`PRINT_KERNEL` as its kernel, lists exactly the two files asked, at their destinations with their
  sha256 and size, and one check of each, none closed with a crack, and whose ``fail`` coverage, if it fails, a
  mesh check that isn't closed and wound outward explains; a reply that contradicts itself keeps neither. The
  part's measurement is the reply's ``readback`` with the sha256 of each kept file: the whole readback only when both
  files are kept, else only a ``fail`` that names the fields found wrong, which is never a pass, so
  ``fdm.print_readback`` fails naming them or reads unknown.
  Each ``export`` output request of the part is then given the kept bytes of its format, or the finding that says
  why there are none: one asked in another orientation than the pair, or of a part whose pair wasn't exported,
  gets none. The run publishes the bytes at the role in the job's own directory, opened again with no link
  followed, create-only, and keeps their sha256 and size: the build credits the role only with those bytes, and a
  ``fdm.print_readback`` pass only while both of its part's roles hold them
  (:func:`~benchhand_core.process.fdm.readback.held`). The receipt names the kernel provider as its producer.
- **``print/hints.json``** is the build's: one row per FDM part the core's plan names, from the part's hints, its
  resolved material, the machine and the part's infill suggestion, when the analysis gave one
  (:meth:`~benchhand_core.process.fdm.plugin.FdmPlugin.hints_row`), published create-only, its sha256 and size kept
  as the print files' are. The build publishes it after the static analysis, which the suggestion reads.
- **Cut files.** The sheet plugin's two rounds of ``cad-app/unfold`` (:mod:`~benchhand_core.process.sheet.unfold`) go
  to ``sheet-flatmat``, each in a new folder ``process/<pn>/<n>/``, over the build's own copy of the part's verified
  STEP, ``process/<pn>/<pn>.step``, outside every provider's folder: the STEP its kernel wrote, read once within
  ``sheet-flatmat``'s cap and published create-only only when its sha256 is the verified one, else
  ``build.process_unrun`` and no unfold is sent. The DXF is
  written there as ``<pn>.dxf``. The plugin's measurement is the hook's result as it reads it: its coverage and its
  output, which the host checked (:mod:`~benchhand_core.providers.unfold`). A request the host didn't send for an
  outdated provider is ``unknown`` with ``sheet.provider_outdated``, so the plugin says so; any other call that gave
  no result gives the plugin nothing for that key. The plugin's ``cut/<PN>.dxf`` is the DXF of the unfold its
  request names by the measurement's key, kept only from a ``pass`` that lists it as the verified ``dxf`` artifact
  at its destination, and the receipt names ``sheet-flatmat`` as its producer; ``cut/<PN>.bends.json`` is the
  plugin's own document. A ``sheet.unfold`` pass counts only while both cut roles hold the bytes the run published
  (:func:`~benchhand_core.process.sheet.plugin.held`).

A part reused from the part cache is run through its plugin again, over what its entry gave, the lookup having
verified each file by its sha256 (:func:`rerun_stage`): the measurements the build that stored it ran for the plugin
(``process.json``, ``store/part-cache-process``), which :func:`run_stage` gives each part it ran
(``ProcessRun.measured``), and its print files, which the build published from the entry
(:mod:`~benchhand_core.kernel.reuse`). A measurement counts only for the request this build asks, density included,
and the print pair's readback only while the files it names by sha256 are the ones the entry gave; a measurement the
entry lacks, or holds for another request, is ``build.process_unrun`` naming why, and the checks that need it read
``unknown``, never a pass. No kernel sees a reused part.
Nothing here judges a check: the plugins do."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmInfillSuggestion
from benchhand_contracts.models.provider.protocol_schema import (
    KernelExportInput,
    KernelExportOutput,
    KernelInspectInput,
    KernelName,
)
from benchhand_contracts.models.store.machine_snapshot_schema import MachineSnapshot
from benchhand_contracts.models.store.part_cache_process_schema import PartCacheMeasurement, PartCacheProcess
from benchhand_contracts.schema_ids import contract_id
from pydantic import BaseModel, ValidationError

from benchhand_core.checks.expected import PROJECT, Parts
from benchhand_core.checks.outputs import SHARED_ROLES, PlannedOutput
from benchhand_core.kernel.assemble_stage import PartFiles
from benchhand_core.kernel.build_stage import REPLY_INVALID, provider_of
from benchhand_core.kernel.exporting import not_kept, role_of
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.overlap import together
from benchhand_core.kernel.part_cache import PROCESS_FORMAT
from benchhand_core.kernel.replies import answer_export, answer_inspect
from benchhand_core.kernel.staging import ExpectedOutput, KernelStagingError, match_outputs
from benchhand_core.machines.snapshot import SNAPSHOT_DIR, parse_snapshot, read_snapshot_bytes
from benchhand_core.process.fdm.hints import hints_document
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.fdm.readback import (
    PRINT_FORMATS,
    PRINT_MEASURE,
    export_rotation,
    held,
    print_roles,
)
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.registry import ProcessRegistry, resolved_material, resolved_materials
from benchhand_core.process.run import BuildContext, DispatchPlan, run_processes
from benchhand_core.process.sheet.plugin import held as cut_held
from benchhand_core.process.sheet.unfold import OPERATION as UNFOLD_OPERATION
from benchhand_core.process.sheet.unfold import PROVIDER as SHEET_PROVIDER
from benchhand_core.project.job import PATH_REFUSED, Job, make_new_job_folder, publish_in_job
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import FAIL, PASS, UNKNOWN, HookOutcome, failed
from benchhand_core.providers.negotiation import MAX_IN_FLIGHT_CAP
from benchhand_core.providers.unfold import PROVIDER_OUTDATED
from benchhand_core.record.finding import error, warning
from benchhand_core.storage.inside import read_regular

__all__ = [
    "PRINT_KERNEL",
    "PROCESS_OUT",
    "PROCESS_UNRUN",
    "ProcessKernel",
    "ProcessRun",
    "Processes",
    "ReusedProcess",
    "StageInputs",
    "joined",
    "publish_hints",
    "rerun_stage",
    "resolved_machines",
    "resolved_materials",
    "resolved_snapshots",
    "run_stage",
]

PROCESS_OUT = "process"
"""The folder in the job directory that holds one new folder per kernel request a plugin's part needs."""
PROCESS_UNRUN = "build.process_unrun"
_INSPECT_HOOK = "kernel/inspect"
_EXPORT_HOOK = "kernel/export"
_UNFOLD_HOOK = "cad-app/unfold"
_DXF = "dxf"
_EXPORT = "export"
_FDM = "fdm"
_MEASURED = frozenset({"inspect", "wall_thickness", "mass_props", "support_map"})
"""The ``kernel/inspect`` operations whose one entry per part the build hands a plugin as its measurement."""
_INSPECT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelInspectOutput")
_EXPORT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelExportOutput")
_MESSAGE_MAX = 4000
_UNFOLD_STEP_MAX = 256 * 1024**2
"""The most bytes of a STEP copied for an unfold: ``sheet-flatmat``'s own cap on the STEP it reads."""
PRINT_KERNEL = KernelName.build123d
"""The kernel whose provider exports and reads back the print files: the only environment with lib3mf and trimesh."""


@dataclass(frozen=True)
class _Pair:
    """A part's exported print pair: the ``rotation`` it was exported in, the ``provider`` that exported it, by
    format, the kept bytes of each file or the finding that says why it isn't kept, and the digest of the environment
    key the host ``launched`` that provider's process in for the export, None when it reports none."""

    rotation: dict[str, Any] | None
    provider: str
    files: Mapping[str, bytes | Finding]
    launched: str | None = None


class ProcessKernel(Protocol):
    """The way a build job reaches a kernel provider's ``kernel/inspect`` and ``kernel/export`` hooks."""

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = "kernel/build"
    ) -> HookOutcome | ProviderFailure:
        """One ``hook`` request of the input ``stage``, as JSON, on the provider ``name``, writing below
        ``out_dir``."""
        ...

    def launch_key(self, name: str) -> str | None:
        """The digest of the environment key the host launched the process of ``name`` in that ran its latest
        request, or None when the host doesn't report one: the key of what ran it, not of a preflight."""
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
    part's ``densities`` from its record, the resolved ``materials`` and ``machines``, and each part's ``features``
    document where its kernel wrote it, with the sha256 the build verified, for a part built in one state alone: the
    document's witnesses lie on the installed STEP, not on a manufacturing STEP the part is measured from."""

    geometry: Mapping[str, tuple[KernelName, PartFiles]]
    densities: Mapping[str, float] = field(default_factory=dict)
    materials: Mapping[str, BaseModel] = field(default_factory=dict)
    machines: Mapping[str, BaseModel] = field(default_factory=dict)
    features: Mapping[str, tuple[Path, str]] = field(default_factory=dict)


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
    launched: Mapping[str, str | None] = field(default_factory=dict)
    """The digest of the environment key each part's print pair was exported in, by part number, None when the host
    reported none: a part's entry stores its print files only under that key."""
    measured: Mapping[str, PartCacheProcess] = field(default_factory=dict)
    """The measurements the kernel gave each part's plugin, by part number, each with the request it answered: a
    part's entry stores them as its ``process.json``."""


@dataclass(frozen=True)
class ReusedProcess:
    """What a part reused from the part cache is run through its plugin again over: its ``entry``, as the receipt
    names it, the ``process`` measurements the entry holds, None when it holds none, and the bytes of each print file
    the build published from it, by role. The lookup verified each by its sha256."""

    entry: str
    process: PartCacheProcess | None
    printed: Mapping[str, bytes] = field(default_factory=dict)


def resolved_machines(
    registry: ProcessRegistry, source: Path, saved: Mapping[str, str]
) -> tuple[dict[str, BaseModel], list[Finding]]:
    """Each plugin's machine from the version's snapshot of its process in the staged ``source``, by plugin id, read
    once and only when its bytes are the ones the version's manifest lists, ``saved`` by process, and they hold a
    machine of the plugin's model under the published schema. A ``build.process_unrun`` warning for each snapshot that
    doesn't read so, or that the manifest lists and the source lacks: the plugin then gets no machine, so the checks
    that need one read unknown."""
    snapshots, findings = resolved_snapshots(registry, source, saved)
    return {key: snapshot.machine for key, snapshot in snapshots.items()}, findings


def resolved_snapshots(
    registry: ProcessRegistry, source: Path, saved: Mapping[str, str]
) -> tuple[dict[str, MachineSnapshot], list[Finding]]:
    """Each plugin's machine snapshot, the machine with its id, as :func:`resolved_machines` reads it."""
    machines: dict[str, MachineSnapshot] = {}
    findings: list[Finding] = []
    for key, plugin in sorted(registry.plugins.items()):
        path = f"{SNAPSHOT_DIR}/{key}.json"
        try:
            snapshot = _saved_snapshot(source, key, saved.get(key))
        except (OSError, ValueError) as refused:
            message = (
                f"the machine saved with the version, {path}, can't be read ({refused}), so the {key} checks have "
                "no machine. Save the version again"
            )
            findings.append(warning(PROCESS_UNRUN, path, message[:_MESSAGE_MAX], subject=PROJECT))
            continue
        if snapshot is not None and isinstance(snapshot.machine, plugin.machine_model):
            machines[key] = snapshot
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
    followed, create-only). The parts' requests go out at once (bead bhn-qtk93), each part with a stage of its own,
    and each part's findings, producers, print pairs and measurements are joined in the parts' order."""
    stages = {part.pn: _Stage(processes.kernel, job, given) for _, part in processes.registry.served(parts)}

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        return stages[part.pn].measure(part, requests)

    def produce(part: Part, request: OutputRequest) -> bytes | Finding:
        return stages[part.pn].produce(part, request)

    context = BuildContext(measure, produce, given.machines, given.materials)
    kept: dict[str, bytes] = {}
    run = run_processes(
        processes.registry,
        parts,
        context,
        job.folder,
        plan,
        publish=_job_publisher(job, kept),
        runner=_at_once,
    )
    ordered = list(stages.values())
    producers = {
        role: name for stage in ordered for role, name in stage.producers.items() if role in run.published
    }
    findings = _once((*(each for stage in ordered for each in stage.findings), *run.findings))
    results = tuple(cut_held(held(each, run.published), run.published) for each in run.results)
    data = {
        role: kept[role]
        for role, (sha256, _) in run.published.items()
        if role in kept and hashlib.sha256(kept[role]).hexdigest() == sha256
    }
    launched = {pn: pair.launched for stage in ordered for pn, pair in stage.pairs.items()}
    plugins = {part.pn: plugin.id for plugin, part in processes.registry.served(parts)}
    measured = {
        pn: found
        for stage in ordered
        for pn, rows in stage.kept.items()
        if (found := _cached(pn, plugins.get(pn), rows))
    }
    return ProcessRun(
        results, run.unplanned, producers, findings, dict(run.published), data, launched, measured
    )


def _at_once(works: Sequence[Callable[[], None]]) -> None:
    """Run the parts' work side by side: each request goes through its provider's lease, which sends no more at
    once than the provider's ``maxInFlight``; a wait for a slot counts against the request's deadline (FR-019)."""
    together(works, MAX_IN_FLIGHT_CAP)


def _cached(pn: str, plugin: str | None, rows: Sequence[dict[str, Any]]) -> PartCacheProcess | None:
    """The measurements of ``pn`` that its entry stores, None when no plugin ran it or they don't fit the
    contract: its entry then holds none, and a build that reuses it judges nothing from them."""
    if plugin is None:
        return None
    try:
        return PartCacheProcess.model_validate(
            {"format": PROCESS_FORMAT, "pn": pn, "plugin": plugin, "measurements": rows}
        )
    except ValidationError:
        return None


def _described(request: MeasureRequest, density: float | None) -> dict[str, Any]:
    """The request a measurement answers, with no path, as JSON: its operation, its arguments and, for
    ``mass_props``, the part's density, which the key doesn't cover. A cached measurement counts only for this."""
    found: dict[str, Any] = {"operation": request.operation, "arguments": dict(request.arguments)}
    if request.operation == "mass_props" and density is not None:
        found["density_g_cm3"] = density
    return json.loads(json.dumps(found, allow_nan=False))


def rerun_stage(
    registry: ProcessRegistry,
    parts: Parts,
    plan: DispatchPlan,
    given: StageInputs,
    reused: Mapping[str, ReusedProcess],
) -> ProcessRun:
    """Run each served part of ``parts``, each reused from the part cache, through its plugin again, with the
    resolved materials and machines ``given``, over what its entry gave in ``reused``: no kernel sees it, and no
    file is written, as its print files are published already. Its results are this build's."""
    replay = _Replay(reused, given.densities)
    context = BuildContext(replay.measure, replay.produce, given.machines, given.materials)
    run = run_processes(registry, parts, context, Path(), plan, publish=replay.publish)
    results = tuple(cut_held(held(each, run.published), run.published) for each in run.results)
    return ProcessRun(results, run.unplanned, findings=_once((*replay.findings, *run.findings)))


def joined(first: ProcessRun, then: ProcessRun) -> ProcessRun:
    """``first`` with the results, unplanned outputs and findings of ``then``, a run of other parts."""
    return replace(
        first,
        results=(*first.results, *then.results),
        unplanned=(*first.unplanned, *then.unplanned),
        findings=(*first.findings, *then.findings),
    )


@dataclass
class _Replay:
    """The build's side of a reused part's run: its measurements from its entry, and its print files as the build
    published them from it."""

    reused: Mapping[str, ReusedProcess]
    densities: Mapping[str, float]
    findings: list[Finding] = field(default_factory=list)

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
        data = self.reused[part.pn].printed.get(request.role)
        if data is None:
            return _unrun(part.pn, f"the output {request.role} isn't a file its entry gave")
        return data

    def publish(self, role: str, data: bytes) -> Finding | None:
        """None for the bytes the build published at ``role`` from a reused part's entry: they are there already."""
        if any(each.printed.get(role) == data for each in self.reused.values()):
            return None
        message = f"{role} isn't a file a reused part's entry gave, so nothing is written there"
        return error(PATH_REFUSED, role, message, subject=PROJECT)

    def _measured(self, pn: str, request: MeasureRequest) -> dict[str, Any] | Finding:
        """The entry's measurement of ``request``, or the finding that says why it has none that counts."""
        reused = self.reused[pn]
        what = f"{pn} was reused from {reused.entry}, whose entry holds"
        rows = reused.process.measurements if reused.process is not None else ()
        row = next((each for each in rows if each.key == request.key), None)
        if reused.process is None:
            return _unrun(pn, f"{what} no measurements of its process plugin")
        if row is None:
            return _unrun(pn, f"{what} no {request.key} measurement ({request.operation})")
        if _typed(row.request) != _typed(_described(request, self.densities.get(pn))):
            return _unrun(
                pn, f"{what} its {request.key} measurement for another request than this build asks"
            )
        if request.key == PRINT_MEASURE and not _same_files(row, reused.printed, pn):
            return _unrun(pn, f"{what} a print readback of other files than the ones it gave")
        return dict(row.value)


def _typed(value: Any) -> str:
    """``value`` as JSON that keeps each value's type, so ``false`` isn't ``0`` and ``1`` isn't ``1.0``, as they are
    to Python's ``==``."""
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _same_files(row: PartCacheMeasurement, printed: Mapping[str, bytes], pn: str) -> bool:
    """Whether the print readback ``row`` names, by sha256, exactly the print files the entry gave."""
    files = row.value.get("files")
    roles = dict(zip(PRINT_FORMATS, print_roles(pn), strict=True))
    if not isinstance(files, Mapping) or set(files) != set(roles):
        return False
    return all(
        roles[fmt] in printed and hashlib.sha256(printed[roles[fmt]]).hexdigest() == files[fmt]
        for fmt in roles
    )


def _once(findings: Sequence[Finding]) -> tuple[Finding, ...]:
    """``findings`` with each one given once: the finding of an export reply refused whole is each file's."""
    seen: set[int] = set()
    kept = []
    for each in findings:
        if id(each) not in seen:
            seen.add(id(each))
            kept.append(each)
    return tuple(kept)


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


def publish_hints(  # noqa: PLR0913 - the plan's inputs, then the suggestions the analysis gave
    registry: ProcessRegistry,
    job: Job,
    plan: Sequence[PlannedOutput],
    given: StageInputs,
    parts: Parts,
    infill: Mapping[str, FdmInfillSuggestion] | None = None,
) -> tuple[str, int] | Finding | None:
    """Publish ``print/hints.json`` with a row for each FDM part the plan's role names, from the record's
    ``parts`` and the ``infill`` suggestion of each part that has one, create-only: the sha256 and size of the bytes
    published, None when the plan has no such role, the refusal otherwise."""
    role = SHARED_ROLES[_FDM]
    planned = next((each for each in plan if each.role == role and each.process is None), None)
    plugin = registry.plugins.get(_FDM)
    if planned is None or not isinstance(plugin, FdmPlugin):
        return None
    rows = {}
    for pn in planned.rows:
        part = Part(pn, parts[pn])
        material = resolved_material(plugin, part, given.materials)
        rows[pn] = plugin.hints_row(part, material, given.machines.get(plugin.id), (infill or {}).get(pn))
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
    pairs: dict[str, _Pair] = field(default_factory=dict)
    kept: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Each measurement the kernel gave, by part number, with the request it answered, as its entry stores it."""
    dxfs: dict[tuple[str, str], bytes] = field(default_factory=dict)
    """The verified DXF of each passing unfold, by part number and the measurement's key."""
    copies: dict[str, Path | Finding] = field(default_factory=dict)
    """The build's copy of each sheet part's verified STEP its unfolds read, or why there is none, by part number."""

    def measure(self, part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        found: dict[str, Any] = {}
        for request in requests:
            entry = self._measured(part.pn, request)
            if isinstance(entry, Finding):
                self.findings.append(entry)
            elif entry is not None:
                found[request.key] = entry
                asked = _described(request, self.given.densities.get(part.pn))
                row = {"key": request.key, "request": asked, "value": entry}
                self.kept.setdefault(part.pn, []).append(row)
        return found

    def produce(self, part: Part, request: OutputRequest) -> bytes | Finding:
        """The kept bytes of the format ``request`` asks for from the part's exported pair, or why there are none."""
        if request.provider == SHEET_PROVIDER:
            return self._cut(part.pn, request)
        pair = self.pairs.get(part.pn)
        fmt = str(request.arguments.get("format"))
        if (
            request.provider is not None
            or request.operation != _EXPORT
            or pair is None
            or fmt not in pair.files
        ):
            return _unrun(part.pn, f"the output {request.role}, {request.operation}, isn't one a build makes")
        if export_rotation(request.arguments.get("orientation")) != pair.rotation:
            return _unrun(
                part.pn, f"the output {request.role} asks another orientation than its print pair's"
            )
        data = pair.files[fmt]
        if isinstance(data, bytes):
            self.producers[request.role] = pair.provider
        return data

    def _cut(self, pn: str, request: OutputRequest) -> bytes | Finding:
        """The verified DXF of the unfold ``request`` names by its measurement's key, or why there is none."""
        asked = request.arguments
        data = None
        if request.operation == UNFOLD_OPERATION and asked.get("artifact") == _DXF:
            data = self.dxfs.get((pn, str(asked.get("measurement"))))
        if data is None:
            return _unrun(pn, f"the output {request.role} isn't the verified DXF of an unfold the build ran")
        self.producers[request.role] = SHEET_PROVIDER
        return data

    def _unfolded(self, pn: str, request: MeasureRequest) -> dict[str, Any] | Finding:
        """One ``cad-app/unfold`` request on ``sheet-flatmat`` of the build's own copy of the part's verified STEP,
        with its DXF written in a new folder: the result as the sheet plugin reads it, with the DXF kept from a pass,
        or why there is none."""
        step = self._step_copy(pn)
        if isinstance(step, Finding):
            return step
        folder = self._folder(pn)
        if isinstance(folder, Finding):
            return folder
        asked = {**request.arguments, "step": str(step), _DXF: str(folder / f"{pn}.dxf")}
        outcome = self.kernel.request(SHEET_PROVIDER, folder, asked, _UNFOLD_HOOK)
        found, dxf = _unfold_result(pn, request.key, outcome)
        if dxf is not None:
            self.dxfs[(pn, request.key)] = dxf
        return found

    def _step_copy(self, pn: str) -> Path | Finding:
        """The build's copy of the part's verified STEP that each of its unfolds reads, ``process/<pn>/<pn>.step``,
        outside every provider's folder: the STEP its kernel wrote, read once within :data:`_UNFOLD_STEP_MAX`
        and published create-only only when its sha256 is the verified one, so no unfold reads other bytes. Made
        once for the part; why there is none, for every round, when the read or the digest doesn't hold."""
        made = self.copies.get(pn)
        if made is None:
            made = _verified_copy(self.job, pn, self.given.geometry[pn][1])
            self.copies[pn] = made
        return made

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

    def _measured(self, pn: str, request: MeasureRequest) -> dict[str, Any] | Finding | None:
        """The part's one entry of the reply to ``request``, or the finding that says why there is none; None for a
        print pair that isn't both kept, whose files' findings are their roles'."""
        if request.provider == SHEET_PROVIDER and request.operation == UNFOLD_OPERATION:
            return self._unfolded(pn, request)
        if request.provider is None and request.operation == _EXPORT:
            return self._paired(pn, request)
        if request.provider is not None or request.operation not in _MEASURED:
            return _unrun(pn, f"the measurement {request.key}, {request.operation}, isn't one a build runs")
        name, geometry = self._geometry(pn)
        asked: dict[str, Any] = {**request.arguments, "operation": request.operation}
        asked |= {"geometry": [geometry], "parts": [pn]}
        if request.operation == "mass_props" and pn in self.given.densities:
            asked["densities"] = [{"pn": pn, "gPerCm3": self.given.densities[pn]}]
        if request.operation == "support_map":
            # the map bounds the print files' mesh, so it reads the mesh where they are made
            name = provider_of(PRINT_KERNEL)
            features = self._features(pn, request.key)
            if isinstance(features, Finding):
                return features
            asked["features"] = features
        if request.operation == "wall_thickness" and pn in self.given.features:
            # a ribbed_bore's rib rays are held to the rib limit (bead bhn-gaqnh); without features none is
            path, digest = self.given.features[pn]
            asked["features"] = {"path": str(path), "sha256": digest}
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

    def _features(self, pn: str, key: str) -> dict[str, str] | Finding:
        """The ``features.json`` reference of a ``support_map`` request of ``pn``, or why the build has none."""
        features = self.given.features.get(pn)
        if features is None:
            return _unrun(
                pn,
                f"the measurement {key} needs a features.json of the state {pn} is measured in, which the build"
                " lacks: a part's features are its installed state's",
            )
        return {"path": str(features[0]), "sha256": features[1]}

    def _paired(self, pn: str, request: MeasureRequest) -> dict[str, Any] | Finding | None:
        """Export the part's print pair in one request and keep each file; the measurement is the reply's readback
        with each kept file's sha256: all of it when both are kept, else only a failed readback of the part
        (:func:`_failure_only`); None when it holds neither, and the finding of a pair not asked."""
        if pn in self.pairs or list(request.arguments.get("formats") or ()) != list(PRINT_FORMATS):
            return _unrun(pn, f"the measurement {request.key} isn't the one print pair a build exports")
        rotation = export_rotation(request.arguments.get("orientation"))
        name = provider_of(PRINT_KERNEL)
        folder, asked = self._export_request(pn, rotation)
        if isinstance(asked, Finding):
            self.pairs[pn] = _Pair(rotation, name, dict.fromkeys(PRINT_FORMATS, asked))
            return None
        outcome = self.kernel.request(name, folder, asked, _EXPORT_HOOK)
        files, readback = _exported(name, folder, asked, outcome)
        self.pairs[pn] = _Pair(rotation, name, files, self.kernel.launch_key(name))
        kept = {fmt: data for fmt, data in files.items() if isinstance(data, bytes)}
        if len(kept) != len(PRINT_FORMATS) and readback is not None:
            readback = _failure_only(pn, readback)
        if readback is None:
            return None
        digests = {fmt: hashlib.sha256(data).hexdigest() for fmt, data in kept.items()}
        return {"readback": readback, "files": digests}

    def _export_request(
        self, pn: str, rotation: dict[str, Any] | None
    ) -> tuple[Path, dict[str, Any] | Finding]:
        """The folder and the ``kernel/export`` request of the part's print pair, or the finding that says why none
        is sent."""
        _, geometry = self._geometry(pn)
        folder = self._folder(pn)
        if isinstance(folder, Finding):
            return Path(), folder
        exports = make_new_job_folder(self.job, f"{PROCESS_OUT}/{pn}/{self.folders[pn]}/exports")
        if isinstance(exports, Finding):
            return folder, exports
        asked = {
            "geometry": [geometry],
            "parts": [{"pn": pn, **({"rotation": rotation} if rotation is not None else {})}],
            "formats": list(PRINT_FORMATS),
            "outputs": [
                {"pn": pn, "format": fmt, "path": str(exports / f"{pn}.{fmt}")} for fmt in PRINT_FORMATS
            ],
        }
        try:
            KernelExportInput.model_validate(asked)
        except ValidationError as refused:
            why = f"the print export request is invalid: {refused.errors()[0]['msg']}"
            return Path(), _unrun(pn, why)
        return folder, asked


def _unrun(pn: str, why: str) -> Finding:
    message = f"{why}, so the checks that need it are unknown"
    return error(PROCESS_UNRUN, PROCESS_OUT, message[:_MESSAGE_MAX], subject=pn)


def _verified_copy(job: Job, pn: str, files: PartFiles) -> Path | Finding:
    """``process/<pn>/<pn>.step``, published create-only from one bounded read of ``files.step`` whose sha256 is
    ``files.step_sha256``; ``build.process_unrun`` when the read fails or its bytes aren't the verified STEP, and
    the refusal of the publish."""
    try:
        data = read_regular(files.step, _UNFOLD_STEP_MAX)
    except OSError as refused:
        return _unrun(pn, f"the verified STEP of {pn} can't be read for its unfold: {refused}")
    if hashlib.sha256(data).hexdigest() != files.step_sha256:
        return _unrun(
            pn, f"{files.step.name} isn't the verified STEP its kernel gave any more, so it isn't unfolded"
        )
    role = f"{PROCESS_OUT}/{pn}/{pn}.step"
    try:
        return publish_in_job(job, role, data)
    except FileExistsError:
        return _unrun(pn, f"{role} already holds an entry, so the STEP isn't copied there to be unfolded")


def _unfold_result(
    pn: str, key: str, outcome: HookOutcome | ProviderFailure
) -> tuple[dict[str, Any] | Finding, bytes | None]:
    """An unfold's result as the sheet plugin reads it, ``{"coverage", "output"?}``, and the DXF of a pass that
    lists it as its verified ``dxf`` artifact at ``<pn>.dxf``, else None. A request the host didn't send to an
    outdated provider is unknown with ``sheet.provider_outdated``; any other failed call is the finding that says
    why it gave nothing."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    failure = hooked.failure
    if failure is not None and failure.code == PROVIDER_OUTDATED:
        return {"coverage": {"status": UNKNOWN, "reason": PROVIDER_OUTDATED}}, None
    if failure is not None:
        why = f"the unfold by {SHEET_PROVIDER} gave no result: {failure.message}"
        return _unrun(pn, why), None
    coverage: dict[str, Any] = {"status": hooked.coverage}
    if hooked.reason:
        coverage["reason"] = hooked.reason
    found: dict[str, Any] = {"coverage": coverage}
    output = (hooked.result or {}).get("output")
    if output is not None:
        found["output"] = output
    dxf = next(
        (each.data for each in hooked.artifacts if (each.name, each.role) == (f"{pn}.dxf", _DXF)), None
    )
    return found, dxf if hooked.coverage == PASS else None


def _failure_only(pn: str, readback: list[Any]) -> list[Any] | None:
    """The part's rows of a pair ``readback`` when a file of the pair isn't kept: kept only when each is a ``fail``
    that names a field found wrong, as a mesh the export's own check marks bad reads back, since a failure found is
    never softened and never a pass; None for any other, which read files the build doesn't keep."""
    own = [each for each in readback if isinstance(each, Mapping) and each.get("pn") == pn]
    if own and all(each.get("status") == FAIL and each.get("failures") for each in own):
        return own
    return None


def _invalid(name: str, pn: str, why: str) -> Finding:
    return error(REPLY_INVALID, name, f"the {why} reply of {name} for {pn} breaks its contract", subject=pn)


def _contradicts(name: str, pn: str, why: str) -> Finding:
    message = f"the print export reply of {name} for {pn} {why}, so neither of its files is kept"
    return error(REPLY_INVALID, name, message, subject=pn)


def _outcome(outcome: HookOutcome | ProviderFailure) -> tuple[HookOutcome, Any]:
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw = (hooked.result or {}).get("output") if hooked.failure is None else None
    return hooked, raw


def _entry(
    name: str, pn: str, operation: str, outcome: HookOutcome | ProviderFailure
) -> dict[str, Any] | Finding:
    """The one entry for ``pn`` of a passing ``operation`` reply, as JSON; else the finding that says why not. A
    ``support_map`` reply must name :data:`PRINT_KERNEL`, whose mesh of the part the print files hold."""
    hooked, raw = _outcome(outcome)
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return _invalid(name, pn, operation)
    if raw is not None and operation == "support_map" and raw["kernel"]["name"] != PRINT_KERNEL.value:
        why = f"names the kernel {raw['kernel']['name']}, not {PRINT_KERNEL.value}, which exports the print files"
        return error(REPLY_INVALID, name, f"the support_map reply of {name} for {pn} {why}", subject=pn)
    answer = answer_inspect(KernelReply(hooked, name), pn, operation)
    if answer.output is None or hooked.coverage != PASS or raw is None:
        return answer.findings[0] if answer.findings else _invalid(name, pn, operation)
    own = [each for each in raw["values"]["parts"] if each.get("pn") == pn]
    if len(own) != 1:
        return _invalid(name, pn, operation)
    return dict(own[0])


def _disagreement(output: KernelExportOutput, coverage: str) -> str | None:
    """Why a print-pair reply's ``output`` disagrees with itself or with its ``coverage``, or None: another kernel
    than :data:`PRINT_KERNEL`, a mesh check closed with a crack, or a ``fail`` no mesh check explains, as each of
    the provider's fails names an open or inward mesh."""
    if output.kernel.name is not PRINT_KERNEL:
        return f"names the kernel {output.kernel.name.value}, not {PRINT_KERNEL.value}, the one asked"
    if any(each.closed and each.crack is not None for each in output.checks):
        return "holds a mesh check that is closed and has a crack"
    if coverage == FAIL and all(each.closed and each.outward for each in output.checks):
        return "fails while each of its mesh checks is closed and wound outward"
    return None


def _whole(
    name: str, folder: Path, asked: Mapping[str, Any], outcome: HookOutcome | ProviderFailure
) -> tuple[KernelExportOutput, dict[str, VerifiedArtifact], Any] | Finding:
    """The output, each verified artifact by format and the raw readback of a print-pair reply that agrees with
    itself: of :data:`PRINT_KERNEL`, a ``pass``, or a ``fail`` whose mesh checks say which file broke, of exactly
    the two files asked, each at its destination with its artifact's sha256 and size, and one mesh check of each, no
    closed one with a crack. Else the finding that says why neither file is kept."""
    outputs = asked["outputs"]
    pn = outputs[0]["pn"]
    hooked, raw = _outcome(outcome)
    if raw is not None and violations(_EXPORT_OUTPUT, raw):
        return _invalid(name, pn, "export")
    answer = answer_export(KernelReply(hooked, name), pn)
    if (
        not isinstance(answer.output, KernelExportOutput)
        or hooked.coverage not in {PASS, FAIL}
        or raw is None
    ):
        return answer.findings[0] if answer.findings else _invalid(name, pn, "export")
    expected = [ExpectedOutput(pn, role_of(each["format"]), each["path"]) for each in outputs]
    try:
        matched = match_outputs(str(folder), expected, hooked.artifacts)[pn]
    except KernelStagingError as refused:
        return error(
            refused.code, name, f"the export reply of {name}: {refused.message}"[:_MESSAGE_MAX], subject=pn
        )
    saved = {each["format"]: matched[role_of(each["format"])] for each in outputs}
    wanted = sorted(
        (pn, each["format"], each["path"], saved[each["format"]].sha256, saved[each["format"]].size)
        for each in outputs
    )
    files = sorted((row.pn, row.format.value, row.path, row.sha256, row.bytes) for row in answer.output.files)
    if files != wanted:
        return _contradicts(name, pn, "lists its files as other than the two verified files asked")
    if sorted((each.pn, each.format.value) for each in answer.output.checks) != sorted(
        (pn, fmt) for fmt in saved
    ):
        return _contradicts(name, pn, "holds other mesh checks than one of each file asked")
    disagreement = _disagreement(answer.output, hooked.coverage)
    if disagreement is not None:
        return _contradicts(name, pn, disagreement)
    return answer.output, saved, raw.get("readback")


def _exported(
    name: str, folder: Path, asked: Mapping[str, Any], outcome: HookOutcome | ProviderFailure
) -> tuple[dict[str, bytes | Finding], list[Any] | None]:
    """The bytes of each file of the print pair ``asked`` names, by format, or the finding that says why it isn't
    kept, and the reply's raw readback, None unless the reply agrees with itself and holds one. A file counts only
    when its verified artifact is a closed, outward-wound mesh (:func:`~benchhand_core.kernel.exporting.not_kept`)."""
    formats = [each["format"] for each in asked["outputs"]]
    pn = asked["outputs"][0]["pn"]
    whole = _whole(name, folder, asked, outcome)
    if isinstance(whole, Finding):
        return dict.fromkeys(formats, whole), None
    output, saved, readback = whole
    checks = {each.format.value: each for each in output.checks}
    files: dict[str, bytes | Finding] = {}
    for fmt in formats:
        refused = not_kept(pn, fmt, checks[fmt], saved[fmt].data)
        files[fmt] = saved[fmt].data if refused is None else refused
    return files, readback if isinstance(readback, list) else None
