# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version built through a job directory, without attach (design-v8.7 §5 Build, §3 Build tree; M3.7, bead
bhn-ni4ib.8).

:func:`build_version` is the work of one build job:

1. :func:`~benchhand_core.project.job.open_job` resolves the version to its commit V once and, under the project
   lock, creates ``.benchhand/tmp/job-<job_id>/`` with its owner record, ``job_id`` being the job service's id of
   this job, so the payload's ``job_id`` names the directory that holds its receipt. It then materialises V's
   source into it from git blobs, ``[build.inputs]`` included, read in the folder V's tag records. Nothing reads
   the working tree after this.
2. :func:`~benchhand_core.kernel.part_plan.part_stages` gives each kernel its ``parts`` stage over the staged source.
   The request is checked before any stage is sent: each part it names must be a part of V with a model, and the
   kernel it names, when it names one, must be every such part's (spec 016 FR-008). A part that fails either is
   failed with ``build.part_unknown`` or ``kernel.kernel_mismatch``, nothing is dispatched and the others are
   ``not_run``. The rows follow the request's order, or part-number order for a build of every part.
3. Each kernel's request has its own fresh output folder, ``kernel/<kernel>/`` in the job directory, with a folder
   per part, each made from the job directory with no link followed. Each stage goes to its kernel provider
   (:class:`~benchhand_core.kernel.build_stage.PartsKernel`), and
   :func:`~benchhand_core.kernel.build_stage.stage_outcome` accounts for every part by the reply: a part is built
   only with one passing row and a non-empty STEP that is the host's verified artifact at exactly the destination
   this job planned. A made part's STEP is published as the build tree's role ``step/<pn>.step``; any other
   part's stays in its kernel's folder, ``kernel/<kernel>/parts/<pn>/part.step``, its evidence. A part the
   kernel failed, a part refused before dispatch and every part of a stage whose call failed is ``failed`` with
   the code and message that say why; a build cancelled between stages leaves the rest ``not_run``.
3a. The assembly (:mod:`~benchhand_core.kernel.assemble_stage`): a build of every part that built them all, of a
   version with an ``assembly.toml``, sends one ``assemble`` stage, in its own fresh folder ``assemble/``, with the
   assembly's product and scene trees (:func:`~benchhand_core.kernel.scene.load_scene`) and each leaf part's STEP
   and GLB where its kernel wrote them, with the sha256 of the verified copies. The product STEP and GLB are
   published as ``step/product.step`` and ``viewer/product.glb``, and the payload's ``assembly`` is ``built``; the
   scene files stay in the stage's folder. A stage that fails, a cancel before it, or a product file that isn't
   its verified bytes when measured stops the build with that error and no receipt, every part still ``built``.
   A build of some parts, or of a version with no assembly, sends none: its ``assembly`` is ``not_run``.
4. The checks: the expected set of the staged record (:func:`~benchhand_core.checks.expected.expected_set`), the
   core's planned outputs (:func:`~benchhand_core.checks.outputs.core_outputs`) and ``outputs_present``, matched
   (:func:`~benchhand_core.checks.matching.match`) so each expected pair has exactly one result. The outputs are
   measured once (:func:`~benchhand_core.checks.outputs.measure`), contained, bounded and with no link followed,
   and that one measurement makes both ``outputs_present`` and the receipt's outputs. The same scan measures the
   STEP of each built part that isn't made, in its kernel's folder: no release output, so ``outputs_present``
   doesn't count it, but the receipt lists it. Every built part's STEP must still be its kernel's verified bytes
   there, else the part fails with ``build.output_changed``. A check this build doesn't run yet, such as
   ``readback``, or a process with no plugin dispatched here, reads ``unknown`` with its reason, never ``pass``.
   The outputs no bead builds yet, the report and the viewer's page, are ``output.missing``.
   ``checks.json`` (``store/checks``) holds the matched results.
5. ``receipt.json`` (``store/receipt``) is published last, and only when every requested part built and the
   assembly, when one was sent, did too: the job's
   and the project's ids, the sha256 of the ``checks.json`` bytes, the recipe, the expected pairs and each planned
   output that holds bytes, then the STEP of each built part that isn't made, each with its sha256, size and
   producer. Just before it, the build asks the job's commit gate (``ThreadWork.settle``): a cancel the job
   service accepted first stops the build with ``build.cancelled``, and no receipt. An output that is no longer
   the file measured, removed or replaced since, fails the build with ``build.output_changed``, and no receipt. So
   a job directory with a receipt has its checks and its outputs, and a job that failed a part, was cancelled or
   was killed before it has none: a job is credited only from its own receipt (ADR-0026), which
   :mod:`benchhand_core.kernel.build_evidence` checks again before any credit.

Every file goes through :func:`~benchhand_core.project.job.publish_in_job`: create-only, whole or not at all, below
the job directory opened again from the project folder with no link followed. Attach, the process plugins and the
report are later beads (M4.3, M3.6, M4.x)."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import KernelBuildPartsInput, KernelName
from benchhand_contracts.models.store.checks_schema import BuildChecks

from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, Record, expected_set, made_parts
from benchhand_core.checks.matching import match
from benchhand_core.checks.outputs import (
    OUTPUT_MISSING,
    Measured,
    PlannedOutput,
    changed_since,
    core_outputs,
    measure,
    outputs_present,
)
from benchhand_core.kernel.assemble_stage import (
    ASSEMBLE_OUT,
    ASSEMBLY_MODEL,
    PUBLISHED,
    BuildKernel,
    HostKernel,
    KernelAssembly,
    PartFiles,
    assemble_request,
    assembled,
    assembling_kernel,
)
from benchhand_core.kernel.build_stage import (
    REPLY_INVALID,
    STEP_ROLE,
    HostPartsKernel,
    KernelParts,
    PartsKernel,
    StageOutcome,
    provider_of,
    stage_outcome,
)
from benchhand_core.kernel.part_plan import PartStages, StagedFile, part_stages
from benchhand_core.kernel.scene import Refused as SceneRefused
from benchhand_core.kernel.scene import load_scene
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.assembly import ASSEMBLY_FILE
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.job import (
    Job,
    make_job_folder,
    open_job,
    open_job_folder,
    publish_in_job,
    write_receipt,
)
from benchhand_core.project.open import Opened
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import error, warning

__all__ = [
    "BUILD_CANCELLED",
    "CHECKS_FILE",
    "CORE_PRODUCER",
    "KERNEL_MISMATCH",
    "OUTPUT_CHANGED",
    "PART_UNKNOWN",
    "BuildCall",
    "BuildDone",
    "BuildKernel",
    "HostKernel",
    "HostPartsKernel",
    "KernelParts",
    "PartsKernel",
    "build_version",
    "provider_of",
]

CHECKS_FILE = "checks.json"
CHECKS_FORMAT = "benchhand.checks/1"
CORE_PRODUCER = "benchhand"
KERNEL_OUT = "kernel"
PLAN_OUT = "plan"
PART_NOT_BUILT = "build.part_not_built"
PART_UNKNOWN = "build.part_unknown"
KERNEL_MISMATCH = "kernel.kernel_mismatch"
OUTPUT_CHANGED = "build.output_changed"
BUILD_CANCELLED = "build.cancelled"
_PART_NUMBER = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")
"""A part number, as the kernel protocol's ``KernelPartNumber`` has it."""
_MESSAGE_MAX = 4000


@dataclass
class _Rows:
    """One build's job directory and staged inputs, each requested part's row, by part number, the producer of
    each STEP role the build holds, each built part's STEP role, the one it published for a made part or its
    kernel's folder's for any other, with the verified sha256 there, and the findings its reply carries."""

    job: Job
    inputs: Mapping[str, StagedFile]
    cancelled: Callable[[], bool]
    made: frozenset[str]
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    producers: dict[str, str] = field(default_factory=dict)
    steps: dict[str, tuple[str, str]] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    errors: dict[str, Finding] = field(default_factory=dict)
    geometry: dict[str, PartFiles] = field(default_factory=dict)
    kernels: set[KernelName] = field(default_factory=set)
    assembled: dict[str, str] = field(default_factory=dict)
    """The sha256 of each product file the ``assemble`` stage published, by its role."""
    assembly: str = "not_run"
    assembly_error: Finding | None = None
    """The error that stopped the ``assemble`` stage, or a product file changed since it was published."""

    def fail(self, pn: str, code: str, message: str) -> None:
        """Record ``pn`` failed with ``code`` and ``message``, and the error the reply names it with."""
        text = message[:_MESSAGE_MAX]
        self.rows[pn] = {"pn": pn, "state": "failed", "error": {"code": code, "message": text}}
        self.errors[pn] = error(code, KERNEL_OUT, f"{pn}: {text}"[:_MESSAGE_MAX], subject=pn)

    def stop(self, pns: Iterable[str], state: str) -> None:
        """Record each of ``pns`` ``cancelled`` or ``not_run``, as the build stopped before its kernel built it."""
        for pn in pns:
            self.rows[pn] = {"pn": pn, "state": state}
            message = f"{pn} has no output: the build was cancelled or stopped before its kernel built it"
            self.errors[pn] = error(PART_NOT_BUILT, KERNEL_OUT, message, subject=pn)


@dataclass(frozen=True)
class BuildDone:
    """A finished build job: its job directory, its part rows in request order, the matched check results
    ``checks.json`` holds, and the findings the reply carries."""

    job: Job
    job_id: str
    rows: tuple[Mapping[str, Any], ...]
    checks: tuple[CheckResult, ...]
    findings: tuple[Finding, ...]
    errors: tuple[Finding, ...] = ()
    """An error for each part that didn't build, in the rows' order, naming the part and why, and the error of a
    build stopped before its receipt."""
    stopped: bool = False
    """True when the build published no receipt for a reason beyond its rows: a cancel accepted before the receipt,
    an output changed since it was measured, or an ``assemble`` stage that failed."""
    assembly: str = "not_run"
    """``built`` once the ``assemble`` stage published the product files, else ``not_run``."""

    @property
    def failed(self) -> bool:
        """True when a part didn't build or the build was stopped before its receipt: the job ends in an error that
        carries the same payload."""
        return self.stopped or any(row["state"] != "built" for row in self.rows)

    def payload(self) -> dict[str, Any]:
        """The ``model/build`` ``BuildPayload`` of the build."""
        return {
            "job_id": self.job_id,
            "version": self.job.version,
            "version_commit": str(self.job.version_commit),
            "parts": [dict(row) for row in self.rows],
            "assembly": self.assembly,
        }


@dataclass(frozen=True)
class BuildCall:
    """What one build job builds: the saved ``version``, the job's id ``job_id``, which names its job directory and
    which the payload names, the ``parts`` asked in their order, None for every part, the ``kernel`` the request
    names, ``cancelled``, which the job asks between stages, and ``settle``, the job's commit gate, asked just
    before the receipt: False when a cancel was accepted first."""

    version: str
    job_id: str
    parts: Sequence[str] | None = None
    cancelled: Callable[[], bool] = lambda: False
    kernel: KernelName | None = None
    settle: Callable[[], bool] = lambda: True


def build_version(opened: Opened, kernel: BuildKernel, call: BuildCall) -> BuildDone | Finding:
    """Build ``call.version`` of the open project through a job directory: its parts on ``kernel``, then its
    assembly, its checks and its receipt. Gives the finding that stopped it before any part was asked, such as
    ``build.version_unknown``, or the finished build."""
    job = open_job(opened, call.version, job_id=call.job_id)
    if isinstance(job, Finding):
        return job
    inputs = {name: StagedFile(staged.path, staged.sha256) for name, staged in job.inputs.items()}
    planned = part_stages(job.source, inputs, job.folder / PLAN_OUT, parts=call.parts, make_folders=False)
    record, flow = _record(job.source)
    made = frozenset(pn for pn, _ in made_parts(record.parts))
    built = _Rows(job, inputs, call.cancelled, made, findings=list(job.findings))
    _refused(planned, built)
    refused = _request_refused(planned, call, built)
    order = list(call.parts) if call.parts is not None else None
    if not built.rows and not planned.stages:
        return planned.findings[0] if planned.findings else _nothing_to_build(call.version)
    for name, stage in sorted(planned.stages.items(), key=lambda item: item[0].value):
        pns = [each.pn for each in stage.parts]
        if refused or call.cancelled():
            built.stop((pn for pn in pns if pn not in built.rows), "not_run")
            continue
        _run_stage(kernel, name, pns, built)
    _assemble(kernel, built, call)
    return _finish(call, built, (record, flow), order)


def _nothing_to_build(version: str) -> Finding:
    message = f"the version {version} holds no part with a model to build"
    return error("build.request_invalid", "parts", message, subject=version)


def _refused(planned: PartStages, built: _Rows) -> None:
    """A row for each part refused before dispatch, failed with its first finding; every other finding is kept."""
    for finding in planned.findings:
        pn = finding.subject
        if pn is not None and pn not in built.rows and _is_part(pn):
            built.fail(pn, finding.code, finding.message)
        built.findings.append(finding)


def _is_part(subject: str) -> bool:
    return _PART_NUMBER.fullmatch(subject) is not None


def _request_refused(planned: PartStages, call: BuildCall, built: _Rows) -> bool:
    """Fail each part the request names that the version can't build, and each part whose kernel isn't the one
    the request names (FR-008), before anything is dispatched. True when the request is refused so: then no stage
    is sent."""
    staged = {each.pn: name for name, stage in planned.stages.items() for each in stage.parts}
    refused = False
    for pn in call.parts or ():
        if pn not in staged and pn not in built.rows:
            message = f"the version {call.version} holds no part {pn} with a model to build"
            built.fail(pn, PART_UNKNOWN, message)
            refused = True
    if call.kernel is not None:
        for pn, name in sorted(staged.items()):
            if name is not call.kernel:
                message = f"{pn}'s model builds on {name.value}, and the request names {call.kernel.value}"
                built.fail(pn, KERNEL_MISMATCH, message)
                refused = True
    return refused


def _run_stage(kernel: PartsKernel, name: KernelName, pns: list[str], built: _Rows) -> None:
    """Ask ``name``'s provider for the parts ``pns``, in a fresh output folder of its own, and record each part."""
    out_dir = _stage_folder(built.job, name, pns)
    if isinstance(out_dir, Finding):
        for pn in pns:
            built.fail(pn, out_dir.code, out_dir.message)
        return
    stage = part_stages(built.job.source, built.inputs, out_dir, parts=pns, make_folders=False).stages.get(
        name
    )
    if stage is None:
        for pn in pns:
            built.fail(pn, "build.request_invalid", f"{pn} could no longer be asked of {name.value}")
        return
    _ask_stage(kernel, name, (out_dir, stage), built)


def _stage_folder(job: Job, name: KernelName, pns: Sequence[str]) -> Path | Finding:
    """The stage's output folder ``kernel/<kernel>/`` and each part's folder in it, made from the job directory
    with no link followed."""
    folder = make_job_folder(job, f"{KERNEL_OUT}/{name.value}")
    for pn in pns:
        if isinstance(folder, Finding):
            break
        made = make_job_folder(job, f"{KERNEL_OUT}/{name.value}/parts/{pn}")
        if isinstance(made, Finding):
            return made
    return folder


def _ask_stage(
    kernel: PartsKernel, name: KernelName, asked: tuple[Path, KernelBuildPartsInput], built: _Rows
) -> None:
    out_dir, stage = asked
    pns = [each.pn for each in stage.parts]
    reply = kernel.build_parts(name, out_dir, stage)
    if reply.output is None and built.cancelled():
        built.stop(pns, "cancelled")
        return
    if reply.output is None:
        finding = reply.finding or error(REPLY_INVALID, reply.provider, "the kernel gave no parts output")
        built.findings.append(finding)
        for pn in pns:
            built.fail(pn, finding.code, finding.message)
        return
    outcome = stage_outcome(out_dir, stage, reply)
    for pn in pns:
        failure = outcome.failed.get(pn)
        if failure is not None:
            built.fail(pn, failure.code, failure.message)
        else:
            _record_part(pn, (name, outcome.steps[pn]), reply.provider, built)
            _record_geometry(pn, (name, out_dir, outcome), built)


def _record_geometry(pn: str, staged: tuple[KernelName, Path, StageOutcome], built: _Rows) -> None:
    """Keep the STEP and GLB of ``pn``, built, where its kernel wrote them, with their verified sha256, for the
    ``assemble`` stage. A part with no verified GLB has no geometry, so an assembly that names it isn't sent."""
    name, out_dir, outcome = staged
    step, glb = outcome.steps[pn], outcome.glbs.get(pn)
    if glb is None or built.rows.get(pn, {}).get("state") != "built":
        return
    built.geometry[pn] = PartFiles(out_dir / step.name, step.sha256, out_dir / glb.name, glb.sha256)
    built.kernels.add(name)


def _assemble(kernel: BuildKernel, built: _Rows, call: BuildCall) -> None:
    """The ``assemble`` stage (:mod:`~benchhand_core.kernel.assemble_stage`) of a build of every part that built
    them all, for a version with an assembly. A build of some parts, or one where a part didn't build, sends none
    and its assembly is ``not_run``; so is a version with no ``assembly.toml``."""
    rows = built.rows.values()
    if call.parts is not None or not rows or any(row["state"] != "built" for row in rows):
        return
    if not (built.job.source / ASSEMBLY_FILE).is_file():
        return
    built.assembly_error = _assembly(kernel, built, call)


def _assembly(kernel: BuildKernel, built: _Rows, call: BuildCall) -> Finding | None:
    """Send the stage and publish its product files: None once they are published, or the error that stopped it."""
    if call.cancelled():
        return _cancelled_before("its assembly")
    loaded = load_scene(built.job.source, ASSEMBLY_MODEL)
    if isinstance(loaded, SceneRefused):
        return loaded.findings[0]
    models = make_job_folder(built.job, f"{ASSEMBLE_OUT}/models/{ASSEMBLY_MODEL}")
    if isinstance(models, Finding):
        return models
    out_dir = built.job.folder / ASSEMBLE_OUT
    stage = assemble_request(loaded.tree, built.geometry, out_dir)
    if isinstance(stage, Finding):
        return stage
    reply = kernel.build_assemble(assembling_kernel(built.kernels), out_dir, stage)
    return _assembly_reply(call, (out_dir, stage), reply, built)


def _assembly_reply(
    call: BuildCall, asked: tuple[Path, Any], reply: KernelAssembly, built: _Rows
) -> Finding | None:
    """Account for the stage's ``reply`` and publish each product file as its build-tree role."""
    out_dir, stage = asked
    if reply.output is None:
        if call.cancelled():
            return _cancelled_before("its assembly")
        return reply.finding or error(REPLY_INVALID, reply.provider, "the kernel gave no assemble output")
    files = assembled(out_dir, stage, reply)
    if isinstance(files, Finding):
        return files
    for key, role in PUBLISHED.items():
        published = publish_in_job(built.job, role, files[key].data)
        if isinstance(published, Finding):
            return published
        built.producers[role] = reply.provider
        built.assembled[role] = files[key].sha256
    built.assembly = "built"
    return None


def _cancelled_before(what: str) -> Finding:
    message = f"the build was cancelled before {what}, so it has no receipt"
    return error(BUILD_CANCELLED, KERNEL_OUT, message, subject="project")


def _record_part(pn: str, step: tuple[KernelName, VerifiedArtifact], provider: str, built: _Rows) -> None:
    """Record ``pn`` built from its verified STEP, published as its role when it is a made part; a part of the
    scene keeps its STEP in the kernel's folder, since the plan has a role only for a made part. Either way that
    STEP is the part's evidence: it is measured with the plan and listed in the receipt."""
    name, artifact = step
    role = f"{STEP_ROLE}/{pn}.step" if pn in built.made else f"{KERNEL_OUT}/{name.value}/{artifact.name}"
    if pn in built.made:
        published = publish_in_job(built.job, role, artifact.data)
        if isinstance(published, Finding):
            built.fail(pn, published.code, published.message)
            return
    built.producers[role] = provider
    built.steps.setdefault(pn, (role, artifact.sha256))
    built.rows[pn] = {"pn": pn, "state": "built"}


def _finish(
    call: BuildCall, built: _Rows, recorded: tuple[Record, Any], order: Sequence[str] | None
) -> BuildDone | Finding:
    """The checks and the receipt of the parts ``built``: one measurement of the outputs, ``checks.json`` from it,
    then ``receipt.json`` last, from the same measurement."""
    job = built.job
    record, flow = recorded
    expected = expected_set(CheckRegistry(), record, flow)
    plan = core_outputs(record.parts)
    measured = _measured(job, (*plan, *_scene_steps(built)))
    if isinstance(measured, Finding):
        return measured
    _changed_steps(measured, built)
    _changed_products(measured, built)
    present = outputs_present(plan, None, measured=measured[: len(plan)])
    matched = match(expected, [present])
    checks = BuildChecks.model_validate(
        {"format": CHECKS_FORMAT, "version_commit": str(job.version_commit), "checks": list(matched.results)}
    )
    data = canonical_json(checks.model_dump(mode="json", by_alias=True, exclude_none=True))
    written = publish_in_job(job, CHECKS_FILE, data)
    if isinstance(written, Finding):
        return written
    stopped = None
    whole = built.assembly_error is None and all(row["state"] == "built" for row in built.rows.values())
    if whole:  # only a whole build gets its receipt
        stopped = _receipt(call, job, (expected, measured, data), built.producers)
        if isinstance(stopped, Finding) and stopped.code == "build.path_refused":
            return stopped
    findings = [*built.findings, *_missing(matched.results)]
    rows = tuple(built.rows[pn] for pn in _ordered(built.rows, order))
    errors = _errors(built, order, stopped)
    return BuildDone(
        job,
        call.job_id,
        rows,
        matched.results,
        tuple(findings),
        errors,
        stopped is not None or built.assembly_error is not None,
        built.assembly,
    )


def _errors(built: _Rows, order: Sequence[str] | None, stopped: Finding | None) -> tuple[Finding, ...]:
    """An error for each part that didn't build, in the rows' order, then the assembly's, then the receipt's."""
    errors = [built.errors[pn] for pn in _ordered(built.rows, order) if pn in built.errors]
    return tuple(each for each in (*errors, built.assembly_error, stopped) if each is not None)


def _ordered(rows: Mapping[str, Any], order: Sequence[str] | None) -> list[str]:
    """The part numbers of ``rows`` in the request's ``order``, or in part-number order for a build of every part;
    a row the request didn't name, such as none, goes last."""
    if order is None:
        return sorted(rows)
    return [pn for pn in order if pn in rows] + sorted(pn for pn in rows if pn not in order)


def _measured(job: Job, plan: Sequence[PlannedOutput]) -> tuple[Measured, ...] | Finding:
    """The one measurement of the build's planned outputs, below the job directory opened again."""
    fd = open_job_folder(job)
    if isinstance(fd, Finding):
        return fd
    try:
        return measure(plan, fd)
    finally:
        os.close(fd)


def _scene_steps(built: _Rows) -> tuple[PlannedOutput, ...]:
    """The STEP in its kernel's folder of each built part that isn't made: no release output, but the part's
    evidence, so it is measured with the plan and its receipt lists it."""
    return tuple(
        PlannedOutput(role, pn) for pn, (role, _) in sorted(built.steps.items()) if pn not in built.made
    )


def _changed_steps(measured: Sequence[Measured], built: _Rows) -> None:
    """Fail each built part whose STEP the measurement found missing or other than its kernel's verified bytes: a
    part is never built from a STEP that isn't the one its kernel gave."""
    found = {each.output.role: each.found for each in measured}
    for pn, (role, sha256) in sorted(built.steps.items()):
        if built.rows.get(pn, {}).get("state") != "built":
            continue
        row = found.get(role)
        if row is None or row.get("sha256") != sha256:
            built.fail(pn, OUTPUT_CHANGED, f"{role} isn't the verified STEP its kernel gave any more")


def _changed_products(measured: Sequence[Measured], built: _Rows) -> None:
    """Stop the build when a product file the measurement found missing or other than the bytes the ``assemble``
    stage verified and published: no build is credited with a product file its kernel didn't give."""
    found = {each.output.role: each.found for each in measured}
    for role, sha256 in sorted(built.assembled.items()):
        row = found.get(role)
        if built.assembly_error is None and (row is None or row.get("sha256") != sha256):
            message = f"{role} isn't the verified file the assemble stage gave any more"
            built.assembly_error = error(OUTPUT_CHANGED, role, message, subject="project")


def _receipt(
    call: BuildCall,
    job: Job,
    measured: tuple[ExpectedSet, Sequence[Measured], bytes],
    producers: Mapping[str, str],
) -> Finding | None:
    """Publish the receipt from the one measurement, after the commit gate: None once it is published, the
    error of a build stopped first, or ``build.path_refused`` when the job's folder isn't its own any more."""
    expected, outputs, checks = measured
    root = open_job_folder(job)
    if isinstance(root, Finding):
        return root
    try:
        changed = changed_since(outputs, root)
    finally:
        os.close(root)
    if changed:
        message = f"{changed[0]} was removed or replaced after the build measured it, so it has no receipt"
        return error(OUTPUT_CHANGED, changed[0], message[:_MESSAGE_MAX], subject="project")
    if not call.settle():
        message = "the build was cancelled before its receipt was published, so it has none"
        return error(BUILD_CANCELLED, KERNEL_OUT, message, subject="project")
    receipt = write_receipt(
        job,
        checks_sha256=hashlib.sha256(checks).hexdigest(),
        expected=_pairs(expected),
        outputs=_outputs(outputs, producers),
    )
    return receipt if isinstance(receipt, Finding) else None


def _record(source: Path) -> tuple[Record, Any]:
    loaded = load_project(source)
    parts = {pn: each.model for pn, each in loaded.parts.items() if each.model is not None}
    return Record(parts, loaded.assembly.model), loaded.flow.model


def _pairs(expected: ExpectedSet) -> list[tuple[str, str]]:
    return [pair.key for pair in expected.pairs]


def _outputs(measured: Sequence[Measured], producers: Mapping[str, str]) -> list[dict[str, object]]:
    """Each planned output with bytes as a receipt row, with the provider that wrote it or the core."""
    return [
        {**each.found, "producer": producers.get(each.output.role, CORE_PRODUCER)}
        for each in measured
        if each.found is not None
    ]


def _missing(results: Sequence[CheckResult]) -> list[Finding]:
    """A warning for the ``outputs_present`` result that names planned outputs without bytes."""
    found: list[Finding] = []
    for each in results:
        report = each.report or {}
        missing = report.get("missing") if isinstance(report, Mapping) else None
        if each.check == "outputs_present" and missing:
            message = f"the build has no {', '.join(str(role) for role in missing)}"[:_MESSAGE_MAX]
            found.append(warning(OUTPUT_MISSING, CHECKS_FILE, message, subject="project"))
    return found
