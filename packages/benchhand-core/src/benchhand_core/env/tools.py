# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.doctor`` tool body (spec 009, FR-019 to FR-031, FR-054, FR-058; research R7).

It runs ``DoctorService`` over the Phase 3 sources and returns status ``ok``, the verdict of the report's status, and
the report as the payload. ``benchhand doctor`` and the MCP tool share it, so both give one report (FR-026). Until
spec 008's machine finding lands (bhn-xl9n) the checks stay in the payload, with no finding of their own.

The body reports its inputs to the call's ``ToolReport`` (FR-058): each configuration file the loader read, through
the run's inputs, and ``design/product.yaml`` when the FEA gate read it, under the project, with the digest of the
bytes it read. The provider manifests are not reported: the host read them at discovery, and the doctor reads its
inspection (spec 010, FR-045), so inside a project each provider has a manifest check and an environment check
(``provider_checks``). The host configurations have no check yet (spec 41). The FreeCAD check reads spec 28's supported
list, but gets no report here: it names the list under the ``package`` root as ``freecad/freecad-versions.toml``, the
``benchhand_core`` folder, while the edge's ``package`` root is the ``benchhand`` folder, so the report would refuse it
and leave the check ``unknown``. STUB(bhn-mfw8): the stamp lists the list once the ``package`` root holds it.

It installs, downloads and starts nothing (FR-023), providers included, and reads no environment variable of its own: the edge gives the
environment its probes, ``uv --version`` and the FreeCAD lookup's ``--version``, run in. ``--allow-unsupported``
reaches the FreeCAD check (FR-029)."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

from benchhand_contracts.models.env.doctor_schema import DoctorInput, DoctorReport, DoctorStatus
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.freecad.host import Host
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.providers import ProviderHost
from benchhand_core.record.rules import run_limits

from .checks import CheckSource, ConfigCheck, phase3_sources
from .doctor import DoctorService
from .freecad_check import FreeCADCheck
from .providers import provider_checks, provider_names

__all__ = ["VERDICT_OF_STATUS", "env_doctor_body"]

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


def _provider_sources(inputs: RunInputs) -> tuple[tuple[CheckSource, ...], tuple[str, ...]]:
    """The provider checks of the run's provider host and the names they cover, none outside a project, which binds
    no host. The checks read the host's inspection, which starts no provider."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost):
        return (), ()
    return provider_checks(host), provider_names(host.inspect())


def env_doctor_body(inputs: RunInputs) -> ToolBody:
    """The body of ``env.doctor``. It builds its sources on each call, from the call's project root."""

    def body(call: CallState) -> Envelope:
        arguments = _arguments(call)
        inputs.report_config(call)
        reads: dict[str, bytes] = {}
        freecad = FreeCADCheck(
            replace(Host.current(), environ=dict(inputs.environ)),
            allow_unsupported=arguments.allow_unsupported,
        )
        providers, names = _provider_sources(inputs)
        sources = phase3_sources(
            environ=inputs.environ,
            config=ConfigCheck(inputs.config_findings, inputs.limits),
            project_root=call.context.project_root,
            freecad=freecad,
            providers=providers,
            on_read=reads.__setitem__,
        )
        service = DoctorService(
            sources, benchhand_version=call.context.benchhand_version, provider_names=names
        )
        with run_limits.in_force(yaml_bytes=inputs.yaml_max_bytes):  # the FEA check reads product.yaml
            report = service.run()
        if call.context.project_root is not None:
            _report_reads(call, call.context.project_root, reads)
        return _envelope(report)

    return body


def _envelope(report: DoctorReport) -> Envelope:
    payload = report.model_dump(mode="json", by_alias=True, exclude_none=True)
    return build(
        ResultParts(status=EnvelopeStatus.ok, payload=payload, check=[VERDICT_OF_STATUS[report.status]])
    )
