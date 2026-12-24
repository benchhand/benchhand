# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version built through a job directory, without attach (design-v8.7 §5 Build, §3 Build tree; M3.7, bead
bhn-ni4ib.8).

:func:`build_version` is the work of one build job:

1. :func:`~benchhand_core.project.job.open_job` resolves the version to its commit V once and, under the project
   lock, creates ``.benchhand/tmp/job-<ulid>/`` with its owner record, then materialises V's source into it from
   git blobs, ``[build.inputs]`` included. Nothing reads the working tree after this.
2. :func:`~benchhand_core.kernel.part_plan.part_stages` gives each kernel its ``parts`` stage over the staged source.
   Each kernel's request has its own fresh output folder, ``kernel/<kernel>/`` in the job directory, because the host
   refuses a folder that holds a file the reply doesn't list.
3. Each stage goes to its kernel provider (:class:`PartsKernel`). A part passes only with its STEP artifact, verified
   by the host's sha256; that STEP is published as the build tree's role ``step/<pn>.step``. A part the kernel
   failed, a part refused before dispatch, and every part of a stage whose call failed is ``failed`` with the code
   and message that say why; a build cancelled between stages leaves the rest ``not_run``.
4. The checks: the expected set of the staged record (:func:`~benchhand_core.checks.expected.expected_set`), the
   core's planned outputs (:func:`~benchhand_core.checks.outputs.core_outputs`) and ``outputs_present`` over the job
   directory, matched (:func:`~benchhand_core.checks.matching.match`) so each expected pair has exactly one result.
   A check this build doesn't run yet, such as ``readback``, or a process with no plugin dispatched here, reads
   ``unknown`` with its reason, never ``pass``. The outputs no bead builds yet, the report, the viewer and the product
   STEP, are ``output.missing``. ``checks.json`` (``store/checks``) holds the matched results.
5. ``receipt.json`` (``store/receipt``) is published last, and only when every requested part built: the recipe,
   the expected pairs and each planned output that holds bytes, with its sha256, size and producer. So a job
   directory with a receipt has its checks and its outputs, and a job that failed a part, was cancelled or was
   killed before it has none: a job is credited only from its own receipt (ADR-0026).

Every file goes through :func:`~benchhand_core.project.job.publish_in_job`: create-only, whole or not at all, below
the job directory opened again from the project folder with no link followed. Attach, the product and scene trees,
the process plugins and the report are later beads (M4.3, M3.3, M3.6, M4.x)."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
    KernelPartStatus,
)
from benchhand_contracts.models.store.checks_schema import BuildChecks

from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, Record, expected_set, made_parts
from benchhand_core.checks.matching import match
from benchhand_core.checks.outputs import (
    OUTPUT_MISSING,
    PlannedOutput,
    core_outputs,
    measured_outputs,
    outputs_present,
)
from benchhand_core.kernel.part_plan import PartStages, StagedFile, part_stages
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.middleware.step import ToolReport
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.job import Job, open_job, publish_in_job, write_receipt
from benchhand_core.project.open import Opened
from benchhand_core.providers import ProviderFailure, ProviderHost
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.findings import failure_finding
from benchhand_core.record.finding import error, warning

__all__ = [
    "CHECKS_FILE",
    "CORE_PRODUCER",
    "BuildCall",
    "BuildDone",
    "HostPartsKernel",
    "KernelParts",
    "PartsKernel",
    "build_version",
]

CHECKS_FILE = "checks.json"
CHECKS_FORMAT = "benchhand.checks/1"
CORE_PRODUCER = "benchhand"
KERNEL_OUT = "kernel"
PLAN_OUT = "plan"
STEP_ROLE = "step"
REPLY_INVALID = "kernel.reply_invalid"
PART_NOT_BUILT = "build.part_not_built"
_PARTS_OUTPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelBuildPartsOutput"
_POLL_S = 0.25
_PART_NUMBER = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")
"""A part number, as the kernel protocol's ``KernelPartNumber`` has it."""
_MESSAGE_MAX = 4000


@dataclass(frozen=True)
class KernelParts:
    """What one kernel's ``parts`` stage came to: the ``provider`` that answered, the validated ``output``, each
    part's verified artifacts by part number and role, and the ``finding`` of a call that gave no usable output."""

    provider: str
    output: KernelBuildPartsOutput | None = None
    artifacts: Mapping[str, Mapping[str, VerifiedArtifact]] = field(default_factory=dict)
    finding: Finding | None = None


class PartsKernel(Protocol):
    """The way a build job reaches a kernel provider's ``kernel/build`` hook."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        """One ``kernel/build`` request of ``stage`` on the provider of ``kernel``, writing below ``out_dir``."""
        ...


def provider_of(kernel: KernelName) -> str:
    """The kernel provider that builds on ``kernel``: ``kernel-build123d`` or ``kernel-cadquery``."""
    return f"kernel-{kernel.value}"


class HostPartsKernel:
    """:class:`PartsKernel` over spec 010's provider host: the provider of the stage's kernel, its files opened
    through the job's ``report``, one lease for the one request, and a wait that ends only with the reply or with
    ``cancelled``, which cancels the request."""

    def __init__(self, host: ProviderHost, report: ToolReport, cancelled: Callable[[], bool]) -> None:
        self._host = host
        self._report = report
        self._cancelled = cancelled

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        name = provider_of(kernel)
        try:
            opened = self._host.open_inputs(self._report, [name])
        except ProviderFailure as failure:
            return _failed(name, failure)
        lease = self._host.lease(name, report=self._report, inputs=opened)
        if lease.failure is not None:
            return _failed(name, lease.failure)
        params = {
            "projectRoot": str(self._host.project_root),
            "outDir": str(out_dir),
            "input": stage.model_dump(mode="json", by_alias=True, exclude_none=True),
        }
        with lease:
            pending = lease.call("kernel/build", params)
            outcome = self._wait(pending)
        self._host.record_uses(self._report.context.call_id, pending.uses)
        for use in pending.uses:
            self._report.provider(use.name)
        return parts_of(name, outcome)

    def _wait(self, pending: Any) -> HookOutcome:
        while True:
            try:
                return pending.result(_POLL_S)
            except TimeoutError:
                if self._cancelled():
                    pending.cancel()
                    return pending.result(None)


def _failed(name: str, failure: ProviderFailure) -> KernelParts:
    return KernelParts(name, finding=failure_finding(failure, name, "kernel", "build"))


def parts_of(name: str, outcome: HookOutcome) -> KernelParts:
    """The stage's result from the hook's ``outcome``: its output, checked against the generated JSON Schema before
    the model reads it, and the verified artifacts by part number and role; or the finding of a failed call or of
    an output that breaks its contract."""
    if outcome.failure is not None:
        return _failed(name, outcome.failure)
    raw: Any = (outcome.result or {}).get("output")
    if raw is None or violations(_PARTS_OUTPUT, raw):
        message = f"the kernel/build reply of {name} has no parts output its contract accepts"
        return KernelParts(name, finding=error(REPLY_INVALID, name, message, subject=name))
    output = KernelBuildPartsOutput.model_validate(raw)
    artifacts: dict[str, dict[str, VerifiedArtifact]] = {}
    for artifact in outcome.artifacts:
        pn = _artifact_part(artifact.name)
        if pn is not None:
            artifacts.setdefault(pn, {})[artifact.role] = artifact
    return KernelParts(name, output, artifacts)


def _artifact_part(name: str) -> str | None:
    """The part number of an artifact at ``parts/<pn>/<file>`` below the request's folder."""
    parts = name.split("/")
    return parts[1] if len(parts) == 3 and parts[0] == "parts" else None


@dataclass
class _Rows:
    """One build's job directory and staged inputs, each requested part's row, by part number, the producer of
    each STEP role the build published, and the findings its reply carries."""

    job: Job
    inputs: Mapping[str, StagedFile]
    cancelled: Callable[[], bool]
    made: frozenset[str]
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    producers: dict[str, str] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    errors: dict[str, Finding] = field(default_factory=dict)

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
    """A finished build job: its job directory, its part rows in part-number order, the matched check results
    ``checks.json`` holds, and the findings the reply carries."""

    job: Job
    job_id: str
    rows: tuple[Mapping[str, Any], ...]
    checks: tuple[CheckResult, ...]
    findings: tuple[Finding, ...]
    errors: tuple[Finding, ...] = ()
    """An error for each part that didn't build, in part-number order, naming the part and why."""

    @property
    def failed(self) -> bool:
        """True when a part didn't build: the job ends in an error that carries the same payload."""
        return any(row["state"] != "built" for row in self.rows)

    def payload(self) -> dict[str, Any]:
        """The ``model/build`` ``BuildPayload`` of the build."""
        return {
            "job_id": self.job_id,
            "version": self.job.version,
            "version_commit": str(self.job.version_commit),
            "parts": [dict(row) for row in self.rows],
            "assembly": "not_run",
        }


@dataclass(frozen=True)
class BuildCall:
    """What one build job builds: the saved ``version``, the job's id ``job_id``, which the payload names, the
    ``parts`` asked, None for every part, and ``cancelled``, which the job asks between stages."""

    version: str
    job_id: str
    parts: Collection[str] | None = None
    cancelled: Callable[[], bool] = lambda: False


def build_version(opened: Opened, kernel: PartsKernel, call: BuildCall) -> BuildDone | Finding:
    """Build ``call.version`` of the open project through a job directory: its parts on ``kernel``, then its checks
    and its receipt. Gives the finding that stopped it before any part was asked, such as ``build.version_unknown``,
    or the finished build."""
    version, parts, cancelled = call.version, call.parts, call.cancelled
    job = open_job(opened, version)
    if isinstance(job, Finding):
        return job
    inputs = {name: StagedFile(staged.path, staged.sha256) for name, staged in job.inputs.items()}
    planned = part_stages(job.source, inputs, job.folder / PLAN_OUT, parts=parts)
    record, flow = _record(job.source)
    made = frozenset(pn for pn, _ in made_parts(record.parts))
    built = _Rows(job, inputs, cancelled, made, findings=list(job.findings))
    _refused(planned, built)
    if not built.rows and not planned.stages:
        return planned.findings[0] if planned.findings else _nothing_to_build(version)
    for name, stage in sorted(planned.stages.items(), key=lambda item: item[0].value):
        if cancelled():
            built.stop((each.pn for each in stage.parts), "not_run")
            continue
        _run_stage(kernel, name, [each.pn for each in stage.parts], built)
    return _finish(call.job_id, built, record, flow)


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


def _run_stage(kernel: PartsKernel, name: KernelName, pns: list[str], built: _Rows) -> None:
    """Ask ``name``'s provider for the parts ``pns``, in a fresh output folder of its own, and record each part."""
    out_dir = built.job.folder / KERNEL_OUT / name.value
    out_dir.mkdir(parents=True)
    stage = part_stages(built.job.source, built.inputs, out_dir, parts=pns).stages.get(name)
    if stage is None:
        for pn in pns:
            built.fail(pn, "build.request_invalid", f"{pn} could no longer be asked of {name.value}")
        return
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
    answered = {each.pn: each for each in reply.output.parts}
    for pn in pns:
        _record_part(pn, answered.get(pn), reply, built)


def _record_part(pn: str, result: Any, reply: KernelParts, built: _Rows) -> None:
    if result is None:
        built.fail(pn, REPLY_INVALID, f"the reply of {reply.provider} has no row for {pn}")
        return
    if result.status is not KernelPartStatus.pass_:
        found = result.error
        if found is None:
            built.fail(pn, REPLY_INVALID, f"the reply of {reply.provider} fails {pn} with no error")
        else:
            built.fail(pn, found.code, found.message)
        return
    step = reply.artifacts.get(pn, {}).get(STEP_ROLE)
    if step is None:
        built.fail(pn, REPLY_INVALID, f"the reply of {reply.provider} passes {pn} with no verified STEP file")
        return
    if (
        pn not in built.made
    ):  # its STEP stays in the kernel's folder: the plan has a role only for a made part
        built.rows[pn] = {"pn": pn, "state": "built"}
        return
    published = publish_in_job(built.job, f"{STEP_ROLE}/{pn}.step", step.data)
    if isinstance(published, Finding):
        built.fail(pn, published.code, published.message)
        return
    built.producers[f"{STEP_ROLE}/{pn}.step"] = reply.provider
    built.rows[pn] = {"pn": pn, "state": "built"}


def _finish(job_id: str, built: _Rows, record: Record, flow: Any) -> BuildDone | Finding:
    """The checks and the receipt of the parts ``built``: ``checks.json``, then ``receipt.json`` last."""
    job = built.job
    expected = expected_set(CheckRegistry(), record, flow)
    plan = core_outputs(record.parts)
    matched = match(expected, [outputs_present(plan, job.folder)])
    checks = BuildChecks.model_validate(
        {"format": CHECKS_FORMAT, "version_commit": str(job.version_commit), "checks": list(matched.results)}
    )
    document = checks.model_dump(mode="json", by_alias=True, exclude_none=True)
    written = publish_in_job(job, CHECKS_FILE, canonical_json(document))
    if isinstance(written, Finding):
        return written
    if all(row["state"] == "built" for row in built.rows.values()):  # only a whole build gets its receipt
        receipt = write_receipt(
            job, expected=_pairs(expected), outputs=_outputs(plan, job.folder, built.producers)
        )
        if isinstance(receipt, Finding):
            return receipt
    findings = [*built.findings, *_missing(matched.results)]
    rows = tuple(built.rows[pn] for pn in sorted(built.rows))
    errors = tuple(built.errors[pn] for pn in sorted(built.errors) if pn in built.rows)
    return BuildDone(job, job_id, rows, matched.results, tuple(findings), errors)


def _record(source: Path) -> tuple[Record, Any]:
    loaded = load_project(source)
    parts = {pn: each.model for pn, each in loaded.parts.items() if each.model is not None}
    return Record(parts, loaded.assembly.model), loaded.flow.model


def _pairs(expected: ExpectedSet) -> list[tuple[str, str]]:
    return [pair.key for pair in expected.pairs]


def _outputs(
    plan: Sequence[PlannedOutput], root: Path, producers: Mapping[str, str]
) -> list[dict[str, object]]:
    """Each planned output with bytes as a receipt row, with the provider that wrote it or the core."""
    return [
        {**found, "producer": producers.get(output.role, CORE_PRODUCER)}
        for output, found in measured_outputs(plan, root)
        if found is not None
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
