# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print plates of a build (design-v8.8 §14 M6.6a): the build's FDM parts laid out on the machine's bed, as a
3MF and a STEP per plate, read back.

A build given :class:`Plates` runs this stage once the process plugins ran, in a build of every part, over each made
FDM part it holds, built or reused:

1. **Bounds.** One ``kernel/inspect`` ``inspect`` request on :data:`~benchhand_core.kernel.process_stage.PRINT_KERNEL`'s
   provider, in ``plates/1/``, over the geometry each part is printed from, gives each part's bounds in its modelled
   frame. Only a ``pass`` reply of the generated schema with one entry per part counts.
2. **Layout and plan.** :func:`~benchhand_core.process.fdm.plates.layout` packs the parts on the machine's bed, from
   the version's machine snapshot, its id naming the plates. Each plate's two roles, ``print/plates/<name>.3mf`` and
   ``.step``, are planned before the plates are asked for, so a plate the build doesn't publish is
   ``output.missing``.
3. **Plates.** One ``kernel/export`` request of the plates alone on the same provider, in ``plates/2/`` with
   ``exports/`` made before dispatch. Each item names its part's ``print/<PN>.3mf`` in the job directory with the
   sha256 the build recorded as it published that file, from its fresh export or its part-cache entry, never one
   hashed again now: the 3MF the plate is made from and held against, which the provider reads against that digest.
   A part with no recorded 3MF is left out of its plate's request, and that plate isn't asked for.
4. **What counts.** A reply that names :data:`~benchhand_core.kernel.process_stage.PRINT_KERNEL`, passes, validates and
   lists exactly the plates asked, in order, each with both of its files at their destinations with their verified
   sha256 and size. Then each plate's files are published at its roles, create-only, and its readback kept. Any other
   reply keeps no plate.

Each part is laid out as many times as the BOM counts it (``PlateInputs.quantities``; bead bhn-tbmso), each copy an
item of the request while the part is defined once. The readback reaches each part's ``fdm.print_readback``
(:func:`~benchhand_core.process.fdm.plates.on_plate`) from each plate a copy of it is on: a pass stays a pass only
when each of them read back as one. Only the copies on a plate delivered count, one whose reply was verified and
whose files were both published, and still held when the final measurement names what is present: fewer than the
BOM counts, none included, fail the part (:func:`~benchhand_core.process.fdm.plates.short_of`), a reused part
too."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelExportInput, KernelInspectInput
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.checks.expected import PROJECT
from benchhand_core.checks.outputs import PlannedOutput
from benchhand_core.kernel.assemble_stage import PartFiles
from benchhand_core.kernel.build_stage import REPLY_INVALID, provider_of
from benchhand_core.kernel.process_stage import PRINT_KERNEL, ProcessKernel
from benchhand_core.kernel.replies import deadline_finding
from benchhand_core.kernel.staging import ExpectedOutput, KernelStagingError, match_outputs
from benchhand_core.process.fdm import measured
from benchhand_core.process.fdm.hints import orientation_of
from benchhand_core.process.fdm.plates import (
    PLATE_FORMATS,
    Footprint,
    Layout,
    PlateLayout,
    layout,
    on_plate,
    plate_failure,
    plate_roles,
    short_of,
    shortfall,
)
from benchhand_core.process.fdm.readback import PRINT_READBACK, export_rotation
from benchhand_core.process.outcome import finish
from benchhand_core.project.job import PATH_REFUSED, Job, make_new_job_folder, publish_in_job
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import PASS, HookOutcome, failed
from benchhand_core.providers.findings import failure_finding
from benchhand_core.record.finding import error, warning

__all__ = ["PLATES_OUT", "PLATES_UNRUN", "PlateInputs", "PlateRun", "Plates", "folded", "run_plates"]

PLATES_OUT = "plates"
"""The folder in the job directory that holds one new folder per request of the stage."""
PLATES_UNRUN = "build.plates_unrun"
_INSPECT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelInspectOutput")
_EXPORT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelExportOutput")
_FORMATS = ("3mf", "step")
_MESSAGE_MAX = 4000


@dataclass(frozen=True)
class Plates:
    """What a build lays its print plates out with: the ``kernel`` whose provider writes and reads them back."""

    kernel: ProcessKernel


@dataclass(frozen=True)
class PlateInputs:
    """What the stage reads of the build: the FDM machine's id and machine, None when the version has none, each
    made FDM part's record and the geometry it is printed from, by part number, and the sha256 the build recorded
    for each part's ``print/<PN>.3mf`` as it published it, fresh or from its part-cache entry, and how many of each
    part the BOM counts: one for a part it doesn't name."""

    machine: tuple[str, FdmMachine] | None
    parts: Mapping[str, PartFile]
    geometry: Mapping[str, PartFiles]
    prints: Mapping[str, str] = field(default_factory=dict)
    quantities: Mapping[str, int] = field(default_factory=dict)


@dataclass
class PlateRun:
    """What the stage gave: whether it ``ran``, the roles it ``planned``, the plates each part has a copy on, in
    order, how many copies of each part each plate holds as laid out, by plate, how many the BOM counts, each
    plate's readback row and the sha256 of its published files by format, what it ``published`` by role, and its
    findings."""

    ran: bool = False
    planned: tuple[PlannedOutput, ...] = ()
    plate_of: dict[str, tuple[str, ...]] = field(default_factory=dict)
    copies: dict[str, dict[str, int]] = field(default_factory=dict)
    wanted: dict[str, int] = field(default_factory=dict)
    readback: dict[str, dict[str, Any]] = field(default_factory=dict)
    files: dict[str, dict[str, str]] = field(default_factory=dict)
    published: dict[str, tuple[str, int]] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)


def _unrun(why: str) -> Finding:
    return warning(
        PLATES_UNRUN, PLATES_OUT, f"{why}, so no print plate is laid out"[:_MESSAGE_MAX], subject=PROJECT
    )


def _invalid(name: str, what: str) -> Finding:
    return error(REPLY_INVALID, name, f"the {what} reply of {name} for the print plates breaks its contract")


def _geometry(pn: str, files: PartFiles) -> dict[str, Any]:
    return {
        "pn": pn,
        "step": {"path": str(files.step), "sha256": files.step_sha256},
        "glb": {"path": str(files.glb), "sha256": files.glb_sha256},
        "source": files.source,
    }


def _call_failure(
    name: str, outcome: HookOutcome | ProviderFailure, method: str, operation: str
) -> Finding | None:
    """The finding of a call that failed, never a reply that breaks its contract: a request the host stopped at its
    deadline names the operation, the deadline and the setting that raises it (bead bhn-kfh1w), any other failure is
    its own finding. None for a call that answered."""
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    if failure is None:
        return None
    kind, _, hook_id = method.partition("/")
    return deadline_finding(failure, name, method, operation, PLATES_OUT) or failure_finding(
        failure, name, kind, hook_id
    )


def _reply(outcome: HookOutcome | ProviderFailure, schema: str) -> tuple[HookOutcome, dict[str, Any]] | None:
    """The outcome and output of a ``pass`` reply of the generated ``schema`` that names
    :data:`PRINT_KERNEL`, else None."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw = (hooked.result or {}).get("output") if hooked.failure is None else None
    if not isinstance(raw, dict) or hooked.coverage != PASS or violations(schema, raw):
        return None
    if raw.get("kernel", {}).get("name") != PRINT_KERNEL.value:
        return None
    return hooked, raw


@dataclass
class _Stage:
    plates: Plates
    job: Job
    inputs: PlateInputs
    run: PlateRun = field(default_factory=PlateRun)
    folders: int = 0

    @property
    def name(self) -> str:
        return provider_of(PRINT_KERNEL)

    def _folder(self) -> Path | Finding:
        self.folders += 1
        return make_new_job_folder(self.job, f"{PLATES_OUT}/{self.folders}")

    def bounds(self, pns: Sequence[str]) -> dict[str, Any] | Finding:
        """Each part's ``inspect`` entry, by part number, or why there are none."""
        asked = {
            "operation": "inspect",
            "geometry": [_geometry(pn, self.inputs.geometry[pn]) for pn in pns],
            "parts": list(pns),
            "strict_boolean": False,  # the layout reads only bounds_mm (bead bhn-zoiar)
        }
        try:
            KernelInspectInput.model_validate(asked)
        except ValidationError as refused:
            return _unrun(f"the bounds request breaks the kernel's contract: {refused.errors()[0]['msg']}")
        folder = self._folder()
        if isinstance(folder, Finding):
            return folder
        outcome = self.plates.kernel.request(self.name, folder, asked, "kernel/inspect")
        stopped = _call_failure(self.name, outcome, "kernel/inspect", "inspect")
        if stopped is not None:
            return stopped
        reply = _reply(outcome, _INSPECT_OUTPUT)
        if reply is None:
            return _invalid(self.name, "bounds")
        rows = reply[1].get("values", {}).get("parts", [])
        found: dict[str, Any] = {
            str(row["pn"]): row for row in rows if isinstance(row, dict) and isinstance(row.get("pn"), str)
        }
        if sorted(found) != sorted(pns) or len(rows) != len(pns):
            return _invalid(self.name, "bounds")
        return found

    def footprints(self, entries: Mapping[str, Any]) -> list[Footprint]:
        found = []
        for pn, entry in entries.items():
            box = measured.bounds({measured.BOUNDS: entry})
            if box is None:
                continue
            part = self.inputs.parts[pn]
            hints = part.hints.fdm if part.hints is not None else None
            orientation = hints.orientation if hints is not None else None
            found.append(Footprint(pn, part.material, box, orientation, self.inputs.quantities.get(pn, 1)))
        return found

    def prints(self, pns: Sequence[str]) -> dict[str, dict[str, str]]:
        """Each part's ``print/<PN>.3mf`` as a file reference bound to the sha256 the build recorded when it
        published it, never one read from the job directory now: the provider reads the file against that digest,
        so a file replaced since makes no plate. A part with no recorded 3MF has none."""
        return {
            pn: {"path": str(self.job.folder / f"print/{pn}.3mf"), "sha256": self.inputs.prints[pn]}
            for pn in pns
            if pn in self.inputs.prints
        }

    def _rotation(self, pn: str) -> dict[str, Any]:
        hints = self.inputs.parts[pn].hints
        fdm = hints.fdm if hints is not None else None
        turned = export_rotation(orientation_of(fdm.orientation if fdm is not None else None))
        return {"pn": pn, **({"rotation": turned} if turned is not None else {})}

    def export(self, plates: Sequence[PlateLayout], bed: tuple[float, float]) -> None:
        """Ask for ``plates``, each whole, and publish and keep what the reply credits."""
        pns = [item.pn for plate in plates for item in plate.items]
        prints = self.prints(pns)
        whole = [plate for plate in plates if all(item.pn in prints for item in plate.items)]
        for plate in plates:
            if plate not in whole:
                self.run.findings.append(_unrun(f"the build recorded no print 3MF of a part of {plate.name}"))
        if not whole:
            return
        folder = self._folder()
        if isinstance(folder, Finding):
            self.run.findings.append(folder)
            return
        exports = make_new_job_folder(self.job, f"{PLATES_OUT}/{self.folders}/exports")
        if isinstance(exports, Finding):
            self.run.findings.append(exports)
            return
        asked = self._request(whole, bed, prints, exports)
        if isinstance(asked, Finding):
            self.run.findings.append(asked)
            return
        self._credit(folder, asked, self.plates.kernel.request(self.name, folder, asked, "kernel/export"))

    def _request(
        self,
        plates: Sequence[PlateLayout],
        bed: tuple[float, float],
        prints: Mapping[str, dict[str, str]],
        exports: Path,
    ) -> dict[str, Any] | Finding:
        pns = list(dict.fromkeys(item.pn for plate in plates for item in plate.items))  # each part once
        asked: dict[str, Any] = {
            "geometry": [_geometry(pn, self.inputs.geometry[pn]) for pn in pns],
            "parts": [self._rotation(pn) for pn in pns],
            "formats": [],
            "outputs": [],
            "plates": [
                {
                    "name": plate.name,
                    "bed_mm": list(bed),
                    **({"material": plate.material} if plate.material else {}),
                    "items": [
                        {"pn": each.pn, "print": prints[each.pn], "at_mm": list(each.at_mm)}
                        for each in plate.items
                    ],
                    "outputs": [
                        {"format": fmt, "path": str(exports / f"{plate.name}.{fmt}")} for fmt in _FORMATS
                    ],
                }
                for plate in plates
            ],
        }
        try:
            KernelExportInput.model_validate(asked)
        except ValidationError as refused:
            return _unrun(f"the plates request breaks the kernel's contract: {refused.errors()[0]['msg']}")
        return asked

    def _credit(self, folder: Path, asked: Mapping[str, Any], outcome: HookOutcome | ProviderFailure) -> None:
        """Publish and keep each plate of a reply that agrees with what was asked."""
        stopped = _call_failure(self.name, outcome, "kernel/export", "plates")
        if stopped is not None:
            self.run.findings.append(stopped)
            return
        reply = _reply(outcome, _EXPORT_OUTPUT)
        if reply is None:
            self.run.findings.append(_invalid(self.name, "plates"))
            return
        hooked, raw = reply
        wanted = [
            ExpectedOutput(plate["name"], f"plate-{out['format']}", out["path"])
            for plate in asked["plates"]
            for out in plate["outputs"]
        ]
        try:
            matched = match_outputs(str(folder), wanted, hooked.artifacts)
        except KernelStagingError as refused:
            message = f"the plates reply of {self.name}: {refused.message}"
            self.run.findings.append(error(refused.code, self.name, message[:_MESSAGE_MAX]))
            return
        rows = raw.get("plates") or []
        if [row["name"] for row in rows] != [plate["name"] for plate in asked["plates"]] or any(
            _listed(row) != _verified(plate, matched[plate["name"]])
            for row, plate in zip(rows, asked["plates"], strict=True)
        ):
            self.run.findings.append(_invalid(self.name, "plates"))
            return
        for row in rows:
            self._publish(row["name"], {fmt: matched[row["name"]][f"plate-{fmt}"].data for fmt in _FORMATS})
            self.run.readback[row["name"]] = row["readback"]

    def _publish(self, name: str, data: Mapping[str, bytes]) -> None:
        published: dict[str, str] = {}
        for role, fmt in zip(plate_roles(name), _FORMATS, strict=True):
            try:
                refused = publish_in_job(self.job, role, data[fmt])
            except FileExistsError:
                message = f"{role} already holds an entry before the build published it, so nothing is written there"
                self.run.findings.append(error(PATH_REFUSED, role, message, subject=PROJECT))
                continue
            if isinstance(refused, Finding):
                self.run.findings.append(refused)
                continue
            digest = hashlib.sha256(data[fmt]).hexdigest()
            self.run.published[role] = (digest, len(data[fmt]))
            published[fmt] = digest
        self.run.files[name] = published


def _listed(row: Mapping[str, Any]) -> list[tuple[str, str, str, int]]:
    """A reply's plate files, as ``(format, path, sha256, bytes)``, sorted."""
    return sorted((each["format"], each["path"], each["sha256"], each["bytes"]) for each in row["files"])


def _verified(
    plate: Mapping[str, Any], matched: Mapping[str, VerifiedArtifact]
) -> list[tuple[str, str, str, int]]:
    """The plate files asked, at their destinations, with the sha256 and size of their verified copies, sorted."""
    return sorted(
        (
            out["format"],
            out["path"],
            matched[f"plate-{out['format']}"].sha256,
            matched[f"plate-{out['format']}"].size,
        )
        for out in plate["outputs"]
    )


def _plan(found: Layout) -> tuple[PlannedOutput, ...]:
    return tuple(
        PlannedOutput(role, PROJECT, tuple(dict.fromkeys(item.pn for item in plate.items)))
        for plate in found.plates
        for role in plate_roles(plate.name)
    )


def run_plates(plates: Plates, job: Job, inputs: PlateInputs) -> PlateRun:
    """Lay out, plan, write and read back the print plates of ``inputs``' parts."""
    stage = _Stage(plates, job, inputs)
    pns = sorted(pn for pn in inputs.parts if pn in inputs.geometry)
    if not pns:
        return stage.run
    stage.run.ran = True
    if inputs.machine is None:
        stage.run.findings.append(_unrun("the version has no FDM machine, whose bed the plates lie on"))
        return stage.run
    machine_id, machine = inputs.machine
    entries = stage.bounds(pns)
    if isinstance(entries, Finding):
        stage.run.findings.append(entries)
        return stage.run
    volume = [each.root for each in machine.build_volume_mm]
    found = layout(machine_id, volume, stage.footprints(entries))
    stage.run.planned = _plan(found)
    stage.run.plate_of = _plates_of(found)
    stage.run.copies = {plate.name: dict(Counter(item.pn for item in plate.items)) for plate in found.plates}
    stage.run.wanted = {pn: max(inputs.quantities.get(pn, 1), 1) for pn in pns}
    if found.unplaced:
        stage.run.findings.append(_unrun(f"{', '.join(found.unplaced)} fits no plate of {machine_id}'s bed"))
    if found.plates:
        stage.export(found.plates, (volume[0], volume[1]))
    return stage.run


def _plates_of(found: Layout) -> dict[str, tuple[str, ...]]:
    """Each part's plates, those that hold a copy of it, in order."""
    plates: dict[str, dict[str, None]] = {}
    for plate in found.plates:
        for item in plate.items:
            plates.setdefault(item.pn, {})[plate.name] = None
    return {pn: tuple(names) for pn, names in plates.items()}


def folded(
    results: Sequence[CheckResult],
    run: PlateRun,
    present: Collection[str] | None = None,
    parts: Collection[str] = (),
) -> tuple[CheckResult, ...]:
    """``results`` with each part's ``fdm.print_readback`` holding its plate's readback, once the stage ran. Given
    the roles ``present``, those the final measurement found holding the bytes this build published, a plate's pass
    counts only while both of its roles are among them; a failure it found stands either way. Each of ``parts`` on
    a plate with no ``fdm.print_readback`` result in ``results``, one reused from the part cache, gets the failure
    its plate found on it, if any (:func:`~benchhand_core.process.fdm.plates.plate_failure`), or else the failure of
    too few copies on the plates delivered (:func:`delivered`)."""
    if not run.ran:
        return tuple(results)
    found = [_on_plates(each, run, present) for each in results]
    seen = {each.subject for each in results if each.check == PRINT_READBACK}
    for pn in sorted(set(parts) - seen):
        failed = _reused_failure(pn, run, present)
        if failed is not None:
            found.append(failed)
    return tuple(found)


def _reused_failure(pn: str, run: PlateRun, present: Collection[str] | None) -> CheckResult | None:
    """A reused part's failure: the first its plates found on it, else too few copies on the plates delivered."""
    for plate in run.plate_of.get(pn, ()):
        failed = plate_failure(pn, plate, _readback(run, plate, present), run.files.get(plate, {}))
        if failed is not None:
            return failed
    placed, wanted = delivered(run, pn, present), run.wanted.get(pn, 0)
    return finish(pn, PRINT_READBACK, [shortfall(pn, placed, wanted)], {}) if placed < wanted else None


def _on_plates(each: CheckResult, run: PlateRun, present: Collection[str] | None) -> CheckResult:
    """``each`` with the readback of every plate its part has a copy on, then failed when the plates delivered hold
    too few of it."""
    plates = run.plate_of.get(each.subject, ())
    if not plates:
        each = on_plate(each, None, None, {})
    for plate in plates:
        each = on_plate(each, plate, _readback(run, plate, present), run.files.get(plate, {}))
    return short_of(each, delivered(run, each.subject, present), run.wanted.get(each.subject, 0))


def delivered(run: PlateRun, pn: str, present: Collection[str] | None = None) -> int:
    """How many copies of ``pn`` the plates delivered hold: each plate whose reply the stage credited, verified
    against what it asked, with both of its files published, and, given the roles ``present``, both still held."""
    return sum(
        run.copies.get(plate, {}).get(pn, 0)
        for plate in run.plate_of.get(pn, ())
        if plate in run.readback
        and set(run.files.get(plate, {})) == set(PLATE_FORMATS)
        and (present is None or all(role in present for role in plate_roles(plate)))
    )


def _readback(run: PlateRun, plate: str | None, present: Collection[str] | None) -> dict[str, Any] | None:
    """Plate ``plate``'s readback row as it counts: whole while both of its roles are ``present``, else only when
    it found a failure, which no lost file makes right."""
    readback = run.readback.get(plate) if plate is not None else None
    if readback is None or plate is None:
        return None
    if present is None or all(role in present for role in plate_roles(plate)):
        return readback
    return readback if readback.get("status") == "fail" else None
