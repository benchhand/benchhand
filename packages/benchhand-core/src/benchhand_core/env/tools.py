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
bytes it read. The provider manifests and the host configurations are not read yet: their owners' checks read nothing
(spec 010, spec 41), so nothing of them is reported. STUB(bhn-grp9): the manifest and environment checks report them
when spec 010's runtime lands. The FreeCAD check reads spec 28's supported list, but gets no report here: it names the
list under the ``package`` root as ``freecad/freecad-versions.toml``, the ``benchhand_core`` folder, while the edge's
``package`` root is the ``benchhand`` folder, so the report would refuse it and leave the check ``unknown``.
STUB(bhn-mfw8): the stamp lists the list once the ``package`` root holds it.

It installs, downloads and starts nothing (FR-023), and reads no environment variable of its own: the edge gives the
environment its probes, ``uv --version`` and the FreeCAD lookup's ``--version``, run in. ``--allow-unsupported``
reaches the FreeCAD check (FR-029)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.env.doctor_schema import DoctorInput, DoctorReport, DoctorStatus
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.freecad.host import Host
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.record.rules import run_limits

from .checks import ConfigCheck, phase3_sources
from .doctor import DoctorService
from .findings import doctor_findings
from .freecad_check import FreeCADCheck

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


def env_doctor_body(inputs: RunInputs) -> ToolBody:
    """The body of ``env.doctor``. It builds its sources on each call, from the call's project root."""

    def body(call: CallState) -> Envelope:
        arguments = _arguments(call)
        inputs.report_config(call)
        reads: dict[str, bytes] = {}
        config = ConfigCheck(inputs.config_findings, inputs.limits)
        freecad = FreeCADCheck(
            replace(Host.current(), environ=dict(inputs.environ)),
            allow_unsupported=arguments.allow_unsupported,
        )
        sources = phase3_sources(
            environ=inputs.environ,
            config=config,
            project_root=call.context.project_root,
            freecad=freecad,
            on_read=reads.__setitem__,
        )
        service = DoctorService(sources, benchhand_version=call.context.benchhand_version)
        with run_limits.in_force(yaml_bytes=inputs.yaml_max_bytes):  # the FEA check reads product.yaml
            report = service.run()
        if call.context.project_root is not None:
            _report_reads(call, call.context.project_root, reads)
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
