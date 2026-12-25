# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.doctor`` tool body (spec 009, FR-019 to FR-031, FR-054, FR-058; research R7).

It runs ``DoctorService`` over the Phase 3 sources and returns status ``ok``, the verdict of the report's status, and
the report as the payload. ``benchhand doctor`` and the MCP tool share it, so both give one report (FR-026). Until
spec 008's machine finding lands (bhn-xl9n) the checks stay in the payload, with no finding of their own.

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
validated: a change to a manifest changes the stamp. Discovery's read is the session's snapshot, and that is what the
stamp names: an edited file takes effect after a server restart, so no later call reads it again to compare it. The
one live-path exception is the unread open a provider call makes too (``ProviderHost.check_inputs``): a settings or
manifest file gone since discovery, or one that resolves elsewhere now, fails every provider check with a restart as
its fix, and the call carries no stamp for it. This opens no provider input for a lease and starts nothing.

The provider checks are those of the run's provider host, which the edge gives (``providers``), with the names of the
CLI's core commands (``reserved``), which no provider is mounted under: a provider named like one shows
``cli.provider_name_reserved`` in its manifest check (FR-053). A run with no host, such as one outside a project, has
no provider checks.

It installs, downloads and starts nothing (FR-023), and reads no environment variable of its own: the edge gives the
environment its probes, ``uv --version`` and the FreeCAD lookup's ``--version``, run in. ``--allow-unsupported``
reaches the FreeCAD check (FR-029)."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from benchhand_contracts.models.env.doctor_schema import DoctorInput, DoctorReport, DoctorStatus
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.freecad.host import Host
from benchhand_core.harness.check import HostsCheck
from benchhand_core.harness.hosts import HostPlaces
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.middleware.step import CallContext
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.inputs import InputFile
from benchhand_core.record.rules import run_limits

from .checks import CheckSource, ConfigCheck, phase3_sources
from .doctor import DoctorService
from .freecad_check import FreeCADCheck
from .providers import Places, ProviderView, provider_checks, provider_names

__all__ = ["VERDICT_OF_STATUS", "DoctorProviders", "env_doctor_body"]


class DoctorProviders(ProviderView, Protocol):
    """What the doctor reads of the run's provider host: its inspection and the files it read."""

    def input_files(self, providers: Sequence[str] | None = None) -> tuple[InputFile, ...]:
        """Each settings and manifest file the host read, with its root, path and the digest it validated."""
        ...

    def check_inputs(self, context: CallContext) -> ProviderFailure | None:
        """The refusal a provider call would get now for a settings or manifest file gone or moved since discovery,
        from an unread open in ``context``, else None."""
        ...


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


def _report_manifests(call: CallState, host: DoctorProviders | None) -> None:
    """Report each manifest ``host`` read, under its root with the digest discovery validated (FR-058), through an
    unread open of the file discovery read (``expected``), so the same relative path in another folder of its root
    never takes its digest. The settings files are the run's own report (``report_config``). A refused one is kept
    as the report's refusal; one gone since its read leaves the call unstampable."""
    if host is None:
        return
    for file in host.input_files():
        if file.kind != "manifest":
            continue
        try:
            call.report.pre_read_input(file.root, file.path, sha256=file.sha256, expected=file.real)
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            call.report.unstampable = "a provider manifest the doctor read was removed after it was read"


def _providers(
    host: DoctorProviders | None, reserved: Collection[str], places: Places, context: CallContext
) -> tuple[tuple[CheckSource, ...], tuple[str, ...]]:
    """The provider sources of ``host`` and the provider names it reports now, or none of either without a host.
    The host's live-path check runs first, in the call's ``context``, so a settings or manifest file gone or moved
    since discovery fails every provider check before the report is folded."""
    if host is None:
        return (), ()
    refusal = host.check_inputs(context)
    return provider_checks(host, reserved, places, refusal), provider_names(host.inspect())


def env_doctor_body(
    inputs: RunInputs, *, providers: DoctorProviders | None = None, reserved: Collection[str] = ()
) -> ToolBody:
    """The body of ``env.doctor``. It builds its sources on each call, from the call's project root and the
    providers ``providers`` reports then, with ``reserved`` the core commands' names (FR-053)."""

    def body(call: CallState) -> Envelope:
        arguments = _arguments(call)
        inputs.report_config(call)
        reads: dict[str, bytes] = {}
        places = Places(call.context.project_root, inputs.home)
        provider_sources, names = _providers(providers, reserved, places, call.context)
        freecad = FreeCADCheck(
            replace(Host.current(), environ=dict(inputs.environ)),
            allow_unsupported=arguments.allow_unsupported,
        )
        sources = phase3_sources(
            environ=inputs.environ,
            config=ConfigCheck(inputs.config_findings, inputs.limits),
            project_root=call.context.project_root,
            freecad=freecad,
            providers=provider_sources,
            hosts=HostsCheck(
                HostPlaces(inputs.home, inputs.environ, call.context.project_root), on_read=reads.__setitem__
            ),
            on_read=reads.__setitem__,
        )
        service = DoctorService(
            sources, benchhand_version=call.context.benchhand_version, provider_names=names
        )
        with run_limits.in_force(yaml_bytes=inputs.yaml_max_bytes):  # the FEA check reads product.yaml
            report = service.run()
        if call.context.project_root is not None:
            _report_reads(call, call.context.project_root, reads)
        _report_manifests(call, providers)
        return _envelope(report)

    return body


def _envelope(report: DoctorReport) -> Envelope:
    payload = report.model_dump(mode="json", by_alias=True, exclude_none=True)
    return build(
        ResultParts(status=EnvelopeStatus.ok, payload=payload, check=[VERDICT_OF_STATUS[report.status]])
    )
