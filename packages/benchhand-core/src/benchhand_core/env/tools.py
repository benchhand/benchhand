# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.doctor`` tool body (spec 009, FR-019 to FR-031, FR-054, FR-058; research R7).

It runs ``DoctorService`` over the Phase 3 sources and returns status ``ok``, the verdict of the report's status, and
the report as the payload. ``benchhand doctor`` and the MCP tool share it, so both give one report (FR-026). Until
the checks are in the payload, and each one that isn't ``pass`` or ``skip`` is also a finding (``doctor.<id>.<status>``,
spec 009 FR-009).

The body reports its inputs to the call's ``ToolReport`` (FR-058): each configuration file the loader read, through
the run's inputs, and ``design/product.yaml`` when the FEA gate read it, under the project, with the digest of the
bytes it read. The agent hosts' configuration files are read by the ``host`` check (``harness.check``): the project's
``.mcp.json`` is under the project, so it is reported with the others; the user's host files lie outside every root,
and are read as the state of the machine, as ``uv --version`` runs, so they are not. The FreeCAD check reads spec
28's supported list, but gets no report
here: it names the list under the ``package`` root as ``freecad/freecad-versions.toml``, the ``benchhand_core``
folder, while the edge's ``package`` root is the ``benchhand`` folder, so the report would refuse it and leave the
check ``unknown``. STUB(bhn-mfw8): the stamp lists the list once the ``package`` root holds it. The provider checks
read the manifests through the host's inspection, so the body reports each manifest the host read (``input_files``), under
the root the host places it in (``provider`` for an installed one) with the digest of the bytes discovery
validated: a change to a manifest changes the stamp. Once a settings or manifest file no longer holds the bytes
discovery read, a later call of the same session, whose provider checks fail with ``infra.provider.manifest_changed``,
carries no stamp. The checks and the stamp read one snapshot of the host, taken inside one admission
(``ProviderHost.evidence``): the host adopts no change to how a provider starts while they run, so every check reads
one launch of each provider. Once every check ran, the input check runs again: a refused admission, a file that no
longer validates, or a change taken or queued meanwhile, a declaration edit of an unselected provider included,
turns each provider check that would pass into its refusal, ``unknown`` for a pending change, and leaves the call
unstamped (bead bhn-6esof). This opens no provider input for a lease and starts nothing.

The provider checks are those of the run's provider host, which the edge gives (``providers``), or, for a server
bound after start, of the host its ``hosts`` gives for the call's project, with the names of the CLI's core commands
(``reserved``), which no provider is mounted under: a provider named like one shows ``cli.provider_name_reserved`` in
its manifest check (FR-053). A run with no host, such as one outside a project, has no provider checks.

It installs, downloads and starts nothing (FR-023), and reads no environment variable of its own: the edge gives the
environment its probes, ``uv --version`` and the FreeCAD lookup's ``--version``, run in. ``--allow-unsupported``
reaches the FreeCAD check (FR-029)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.env.doctor_schema import DoctorInput, DoctorReport, DoctorStatus
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

from benchhand_core.config import in_force
from benchhand_core.config.load import ConfigRead
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.freecad.host import Host
from benchhand_core.harness.check import HostsCheck
from benchhand_core.harness.hosts import HostPlaces
from benchhand_core.kernel.fea_stage import SOLVER
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.providers.inputs import InputFile

from .checks import CheckSource, ConfigCheck, FeaSolver, phase3_sources
from .doctor import DoctorService, fold_status
from .findings import doctor_findings
from .freecad_check import FreeCADCheck
from .providers import (
    EvidenceHost,
    Places,
    ProviderEvidence,
    ProviderView,
    provider_checks,
    provider_names,
    superseded_checks,
)
from .readback import KernelReadbackCheck, KernelReadbackLockCheck, ReadbackHost

__all__ = ["VERDICT_OF_STATUS", "DoctorProviders", "env_doctor_body"]


DoctorProviders = EvidenceHost
"""What the doctor reads of the run's provider host: one admission with the snapshot it holds then
(``ProviderHost.evidence``), whose inspection, input and lock checks and files every check and the stamp read."""


VERDICT_OF_STATUS = {
    DoctorStatus.pass_: Verdict.pass_,
    DoctorStatus.fail: Verdict.fail,
    DoctorStatus.unknown: Verdict.unknown,
}
"""The envelope's verdict of each report status, so the exit code follows FR-006."""


def _arguments(call: CallState) -> DoctorInput:
    if not isinstance(call.input, DoctorInput):
        raise TypeError("env.doctor runs only on its validated arguments")
    return call.input


def _target(root: Path, path: str) -> str:
    """The project-relative path ``path`` resolves to, or ``path`` itself when it resolves outside the project, which
    the report then refuses."""
    try:
        return (root / path).resolve().relative_to(root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return path


def _report_reads(call: CallState, root: Path, reads: dict[str, bytes]) -> None:
    """Report each project file a check read, by its project-relative path, with the sha256 of the bytes it read. A
    refused one is kept as the report's refusal; one gone since its read leaves the call unstampable."""
    for path, data in sorted(reads.items()):
        try:
            call.report.pre_read_input(None, _target(root, path), sha256=hashlib.sha256(data).hexdigest())
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            call.report.unstampable = "a file the doctor read was removed after it was read"


def _report_manifests(call: CallState, evidence: ProviderEvidence, config: Sequence[ConfigRead]) -> None:
    """Report each manifest of the snapshot the doctor's checks judged (``evidence``), under its root with the digest
    discovery validated (FR-058). The caller stamps only once the last input check passed, so those digests are the
    bytes on disk and the host still holds that snapshot. The settings files are the run's own report
    (``report_config``), the files ``config`` names. A refused one is kept as the report's refusal; one gone since
    its read leaves the call unstampable. So does a settings file the snapshot holds with other bytes than the run's
    report names, as once the host took the server's own write of ``benchhand.toml`` (bead bhn-9v7xw): the provider
    checks judged the host's bytes, and the stamp would name the run's."""
    files = evidence.input_files()
    if not _same_settings(files, config):
        call.report.unstampable = "the provider host holds other settings files than the ones this run loaded"
        return
    for file in files:
        if file.kind != "manifest":
            continue
        try:
            call.report.pre_read_input(file.root, file.path, sha256=file.sha256)
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            call.report.unstampable = "a provider manifest the doctor read was removed after it was read"


def _same_settings(files: Sequence[InputFile], config: Sequence[ConfigRead]) -> bool:
    """Whether each settings file of the host's ``files`` is one of ``config``, at the same resolved path with the
    same digest."""
    loaded = {(read.resolved, read.sha256) for read in config}
    return all((file.real, file.sha256) in loaded for file in files if file.kind == "settings")


def _settled(
    call: CallState, report: DoctorReport, evidence: ProviderEvidence, checked: tuple[set[str], Places]
) -> DoctorReport:
    """``report`` as the last input check leaves it, run once every check has: while the host still holds the
    snapshot the checks judged, with its files' bytes, it stands. Else a refused admission, a changed file that no
    longer validates, or a change taken or queued since the snapshot (``reload.change_pending``) turns each provider
    check of ``checked`` that would pass into the refusal's (``superseded_checks``), and the call is left
    unstamped: the checks judged a launch the files on disk no longer give (bead bhn-6esof)."""
    failure = evidence.check_inputs()
    if failure is None:
        return report
    ids, places = checked
    call.report.unstampable = "the provider host has changed settings or manifests the doctor didn't check"
    checks = superseded_checks(report.checks, ids, failure, places)
    return report.model_copy(update={"checks": checks, "status": fold_status(checks)})


def _providers(
    host: ProviderView | None, reserved: Collection[str], places: Places
) -> tuple[tuple[CheckSource, ...], tuple[str, ...]]:
    """The provider sources of ``host`` and the provider names it reports now, or none of either without a host."""
    if host is None:
        return (), ()
    return provider_checks(host, reserved, places), provider_names(host.inspect())


def _readback(host: DoctorProviders | None) -> tuple[CheckSource, ...]:
    """The ``kernel.readback.lock`` and ``kernel.readback`` sources over a host that resolves a provider's
    distributions (``ProviderHost``), or none (bead bhn-pc07o)."""
    if not isinstance(host, ReadbackHost):
        return ()
    return KernelReadbackLockCheck(host), KernelReadbackCheck(host)


def _fea_solver(evidence: ProviderEvidence | None) -> FeaSolver | None:
    """The provider FEA solves on and what the snapshot says of it, or None with no provider host to ask. Runnable
    wins over another entry of the same name, as the host runs it."""
    if evidence is None:
        return None
    found = {each.authorization for each in evidence.inspect().providers if each.name == SOLVER}
    if "runnable" in found:
        return FeaSolver(SOLVER, "selected")
    if "unselected" in found:
        return FeaSolver(SOLVER, "unselected")
    return FeaSolver(SOLVER, "refused" if found else "missing")


def _host_of(
    call: CallState, providers: DoctorProviders | None, hosts: Callable[[Path], DoctorProviders | None] | None
) -> DoctorProviders | None:
    """The provider host the call's checks read: the run's start host, or, for a server whose session
    ``project.open`` bound after start, the host ``hosts`` gives for the call's project, which the bind already made
    (bhn-ph5oq, F2). A call with no project, or whose project has no host, has none."""
    if providers is not None:
        return providers
    root = call.context.project_root
    if hosts is None or root is None:
        return None
    return hosts(root.resolve())


def env_doctor_body(
    inputs: RunInputs,
    *,
    providers: DoctorProviders | None = None,
    reserved: Collection[str] = (),
    hosts: Callable[[Path], DoctorProviders | None] | None = None,
) -> ToolBody:
    """The body of ``env.doctor``. It builds its sources on each call, from the call's project root and the
    providers its host reports then, with ``reserved`` the core commands' names (FR-053). The host is ``providers``,
    the run's start host, or else the one ``hosts`` gives for the call's project: a server that started outside a
    project and was bound by ``project.open`` has no start host, and its doctor still checks the providers."""

    def body(call: CallState) -> Envelope:
        host = _host_of(call, providers, hosts)
        if host is None:
            return _run(call, None, None)
        # take a change first, so the checks enumerate the launches they judge
        with host.evidence() as evidence:
            return _run(call, host, evidence)

    def _run(call: CallState, host: DoctorProviders | None, evidence: ProviderEvidence | None) -> Envelope:
        arguments = _arguments(call)
        inputs.report_config(call)
        reads: dict[str, bytes] = {}
        places = Places(call.context.project_root, inputs.home)
        provider_sources, names = _providers(evidence, reserved, places)
        # a project bound after start: its binding's own load, the findings and the files its limits came from
        config = ConfigCheck(
            in_force.findings(inputs.config_findings),
            in_force.resolved(inputs.limits),
            files_read=len(in_force.reads(inputs.config_files)),
        )
        freecad = FreeCADCheck(
            replace(Host.current(), environ=dict(inputs.environ)),
            allow_unsupported=arguments.allow_unsupported,
        )
        sources = phase3_sources(
            environ=inputs.environ,
            config=config,
            project_root=call.context.project_root,
            freecad=freecad,
            providers=(*provider_sources, *_readback(host)),
            hosts=HostsCheck(
                HostPlaces(inputs.home, inputs.environ, call.context.project_root), on_read=reads.__setitem__
            ),
            fea_solver=_fea_solver(evidence),
            on_read=reads.__setitem__,
        )
        service = DoctorService(
            sources, benchhand_version=call.context.benchhand_version, provider_names=names
        )
        report = service.run()
        if call.context.project_root is not None:
            _report_reads(call, call.context.project_root, reads)
        if evidence is not None:
            report = _settled(call, report, evidence, ({each.id for each in provider_sources}, places))
            if call.report.unstampable is None:
                _report_manifests(call, evidence, in_force.reads(inputs.config_files))
        lead = config.lead
        return _envelope(report, {config.id: lead} if lead is not None else {})

    return body


def _envelope(report: DoctorReport, places: Mapping[str, Finding]) -> Envelope:
    payload = report.model_dump(mode="json", by_alias=True, exclude_none=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            findings=doctor_findings(report.checks, places),
            payload=payload,
            check=[VERDICT_OF_STATUS[report.status]],
        )
    )
