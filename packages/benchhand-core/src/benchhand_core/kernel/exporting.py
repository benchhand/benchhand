# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.export`` tool body (spec 016, FR-030 to FR-033, FR-053, FR-055, FR-065; bead bhn-3bcme).

The body resolves the version the call names once (``kernel.versions``), a sealed label through spec 003's snapshot
or a staged build by its job id, and sends the ``kernel/export`` hook the geometry of the parts to export, each part's
colour and material from that version's record, the formats and one destination per part and format under a fresh
request root (FR-069). The provider never resolves a label.

At the reply the host matches each expected file, by part and format, to exactly one verified artifact
(``kernel.staging.match_outputs``) and keeps only that copy. A file whose mesh check passed, closed and wound outward,
is written under ``.benchhand/exports/<version>/`` (``<version>`` is the label, or the staged build's job id), each
atomically, and never into the record, staging or ``.benchhand/sealed/`` (FR-055, FR-065). A file whose mesh is open,
wound inward or cracked, or that has no check, is not kept, and the call ends in an ``error`` with one finding for it
that names the part, the format and the condition; its check is still in the payload, and so are the files that were
kept. A file that is empty, 0 bytes or a mesh with no triangle, is not kept either, whatever its check says, with
``kernel.export_empty``. Nothing is written for a call the provider answered with no output.

Before anything is sent, the export is estimated (``kernel.estimate``, spec 011 FR-011): over 30 s it is refused with
``kernel.job_required``, as no job service runs yet.

The files can be rebuilt byte for byte from the version, and no evidence credits them: they are machine data."""

from __future__ import annotations

import io
import re
import struct
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.export_schema import ExportInput
from benchhand_contracts.models.provider.protocol_schema import (
    Artifact,
    KernelExportInput,
    KernelExportOutput,
)
from benchhand_contracts.models.provider.protocol_schema import Check as ExportCheck

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.kernel.common import error_envelope, geometry_of, no_project, resolved, selector_of
from benchhand_core.kernel.estimate import job_required, pass_seconds, step_bytes
from benchhand_core.kernel.link import KernelLink, KernelReply, request_root
from benchhand_core.kernel.replies import answer_export, finding_of
from benchhand_core.kernel.staging import (
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    prepare_destinations,
)
from benchhand_core.kernel.versions import GEOMETRY_MISSING, ResolvedVersion
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import Severity
from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["EXPORT_EMPTY", "EXPORT_MESH_FAILED", "export_body", "role_of"]

TOOL = "model.export"
EXPORT_MESH_FAILED = "kernel.export_mesh_failed"
EXPORT_EMPTY = "kernel.export_empty"
_STL_HEAD = 80
_TRIANGLE = re.compile(rb"<(?:[A-Za-z_][\w.-]*:)?triangle[\s/>]")
_CHUNK = 1 << 20
_MODEL_READ = 1 << 30
"""The most bytes of a 3MF's model part the emptiness check inflates, 1 GiB, the bound of a staged copy."""
_FORMAT_ORDER = {"stl": 0, "3mf": 1}
MEDIA_TYPES = {"stl": "model/stl", "3mf": "model/3mf"}


def role_of(fmt: str) -> str:
    """The role a provider lists an export file under, ``export-stl`` or ``export-3mf``."""
    return f"export-{fmt}"


@dataclass(frozen=True)
class Request:
    """What a call asks: the parts, the formats, and the expected files with their destinations under the root."""

    pns: list[str]
    formats: list[str]
    expected: list[ExpectedOutput]
    model: KernelExportInput
    seconds: float


def _parts_of(arguments: ExportInput, version: ResolvedVersion) -> list[str]:
    """The parts to export: those named, else every part with geometry. A part the version has no geometry for is
    refused by name, and so is a version with none."""
    names = list(version.geometry) if arguments.parts is None else list(dict.fromkeys(arguments.parts))
    missing = [pn for pn in names if pn not in version.geometry]
    if missing or not names:
        raise KernelStagingError(
            GEOMETRY_MISSING,
            f"{version.key} holds no built geometry for {', '.join(missing) or 'any part'}, so nothing is exported",
        )
    return names


def _request(arguments: ExportInput, version: ResolvedVersion, out_dir: Path) -> Request:
    pns = _parts_of(arguments, version)
    formats = sorted((fmt.value for fmt in arguments.formats), key=_FORMAT_ORDER.__getitem__)
    expected = [
        ExpectedOutput(pn, role_of(fmt), str(out_dir / "exports" / f"{pn}.{fmt}"))
        for pn in pns
        for fmt in formats
    ]
    prepare_destinations(str(out_dir), expected)
    declared = []
    for pn in pns:
        found = version.declarations.get(pn)
        entry: dict[str, Any] = {"pn": pn}
        if found is not None and found.colour is not None:
            entry["colour"] = found.colour
        if found is not None and found.material is not None:
            entry["material"] = found.material
        declared.append(entry)
    model = KernelExportInput.model_validate(
        {
            "geometry": [
                each.model_dump(mode="json", by_alias=True)
                for each in geometry_of([version.geometry[pn] for pn in pns])
            ],
            "parts": declared,
            "formats": formats,
            "outputs": [
                {"pn": each.owner, "format": each.role.removeprefix("export-"), "path": each.path}
                for each in expected
            ],
        }
    )
    seconds = pass_seconds("export", [step_bytes(version.geometry[pn].step) for pn in pns], len(formats))
    return Request(pns, formats, expected, model, seconds)


def _condition(check: ExportCheck | None) -> str:
    """What a file's mesh breaks, in words, for the finding."""
    if check is None:
        return "has no mesh check"
    broken = []
    if not check.closed:
        broken.append("isn't closed" + (f" ({check.crack})" if check.crack else ""))
    if not check.outward:
        broken.append("isn't wound outward")
    return " and ".join(broken)


def _failure(pn: str, fmt: str, check: ExportCheck | None) -> Finding:
    message = f"the {fmt} of {pn} {_condition(check)}, so it isn't kept"
    return finding_of(EXPORT_MESH_FAILED, Severity.error, pn, message)


def _model_has_triangle(package: zipfile.ZipFile, name: str) -> bool:
    """Whether the model part ``name`` holds a triangle element, read in chunks up to ``_MODEL_READ`` bytes."""
    tail, read = b"", 0
    with package.open(name) as stream:
        while read < _MODEL_READ and (chunk := stream.read(_CHUNK)):
            read += len(chunk)
            if _TRIANGLE.search(tail + chunk):
                return True
            tail = chunk[-64:]
    return False


def _emptiness(fmt: str, data: bytes) -> str | None:
    """Why a file holds no mesh, or None when it holds a triangle: 0 bytes, an STL whose count is 0, or a 3MF whose
    model parts hold no triangle element."""
    if not data:
        return "is empty, 0 bytes"
    if fmt == "stl":
        if len(data) < _STL_HEAD + 4 or struct.unpack_from("<I", data, _STL_HEAD)[0] == 0:
            return "holds no triangle"
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            models = [each for each in package.namelist() if each.lower().endswith(".model")]
            found = any(_model_has_triangle(package, name) for name in models)
    except (zipfile.BadZipFile, OSError, RuntimeError, EOFError, ValueError):
        return "isn't a 3MF package that reads"
    return None if found else "holds no triangle"


def _empty(pn: str, fmt: str, reason: str) -> Finding:
    return finding_of(EXPORT_EMPTY, Severity.error, pn, f"the {fmt} of {pn} {reason}, so it isn't kept")


def _publish(version: ResolvedVersion, pn: str, fmt: str, saved: VerifiedArtifact) -> Path:
    make_dirs(version.exports)
    target = version.exports / f"{pn}.{fmt}"
    write_atomic(target, saved.data)
    return target


def _artifact(path: Path, fmt: str, saved: VerifiedArtifact) -> Artifact:
    return Artifact.model_validate(
        {
            "path": str(path),
            "mediaType": MEDIA_TYPES[fmt],
            "role": role_of(fmt),
            "bytes": saved.size,
            "sha256": saved.sha256,
        }
    )


def _kept(
    call: CallState,
    version: ResolvedVersion,
    output: KernelExportOutput,
    matched: Mapping[str, Mapping[str, VerifiedArtifact]],
) -> tuple[list[dict[str, Any]], list[Artifact], list[Finding]]:
    """Write each file whose mesh check passed, and say why each other one isn't kept."""
    root = call.context.project_root
    assert root is not None  # a resolved version needs a project root
    checks = {(each.pn, each.format.value): each for each in output.checks}
    files: list[dict[str, Any]] = []
    artifacts: list[Artifact] = []
    failures: list[Finding] = []
    for pn, by_role in matched.items():
        for role, saved in sorted(
            by_role.items(), key=lambda each: _FORMAT_ORDER[each[0].removeprefix("export-")]
        ):
            fmt = role.removeprefix("export-")
            check = checks.get((pn, fmt))
            if check is None or not (check.closed and check.outward):
                failures.append(_failure(pn, fmt, check))
                continue
            if (emptiness := _emptiness(fmt, saved.data)) is not None:
                failures.append(_empty(pn, fmt, emptiness))
                continue
            target = _publish(version, pn, fmt, saved)
            files.append(
                {
                    "pn": pn,
                    "format": fmt,
                    "path": target.relative_to(root).as_posix(),
                    "sha256": saved.sha256,
                    "bytes": saved.size,
                }
            )
            artifacts.append(_artifact(target, fmt, saved))
    return files, artifacts, failures


def _checks_of(output: KernelExportOutput) -> list[dict[str, Any]]:
    ordered = sorted(output.checks, key=lambda each: (each.pn, _FORMAT_ORDER[each.format.value]))
    return [each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in ordered]


def _finish(
    call: CallState, version: ResolvedVersion, request: Request, out_dir: Path, reply: KernelReply
) -> Envelope:
    answer = answer_export(reply, TOOL)
    findings = [*version.findings, *answer.findings]
    if answer.output is None:
        return error_envelope(findings, reply.uses)
    output: KernelExportOutput = answer.output  # type: ignore[assignment]
    try:
        matched = match_outputs(str(out_dir), request.expected, reply.outcome.artifacts)
    except KernelStagingError as refused:
        return error_envelope(
            [finding_of(refused.code, Severity.error, TOOL, refused.message), *findings], reply.uses
        )
    files, artifacts, failures = _kept(call, version, output, matched)
    payload = {"files": files, "checks": _checks_of(output)}
    return build(
        ResultParts(
            status=EnvelopeStatus.error if failures else EnvelopeStatus.ok,
            findings=[*failures, *findings],
            payload=payload,
            artifacts=artifacts,
            provider_uses=reply.uses,
        )
    )


def _planned(
    call: CallState, arguments: ExportInput, out_dir: Path
) -> tuple[ResolvedVersion, Request] | Envelope:
    version = resolved(call, selector_of(arguments.version))
    if isinstance(version, Envelope):
        return version
    try:
        request = _request(arguments, version, out_dir)
    except KernelStagingError as refused:
        return error_envelope([finding_of(refused.code, Severity.error, TOOL, refused.message)])
    if refused_call := job_required(TOOL, request.seconds):
        return error_envelope([refused_call, *version.findings])
    return version, request


def export_body(link: KernelLink) -> ToolBody:
    """The body of ``model.export`` over ``link``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ExportInput):
            raise TypeError("model.export runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return no_project()
        with request_root(ProjectLayout(root)) as out_dir:
            planned = _planned(call, arguments, out_dir)
            if isinstance(planned, Envelope):
                return planned
            version, request = planned
            wire = request.model.model_dump(mode="json", by_alias=True, exclude_none=True)
            return _finish(call, version, request, out_dir, link.send(call, "export", out_dir, wire))

    return body
