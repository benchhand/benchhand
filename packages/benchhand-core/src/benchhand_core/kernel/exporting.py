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
kept. A file that is empty is not kept either, whatever its check says, with ``kernel.export_empty``: 0 bytes, a
binary STL whose triangle count is 0 or whose length isn't the 84 + 50 bytes a triangle its count says, or a 3MF whose
model, the part its ``_rels/.rels`` relates the package to, parsed as XML to its end, holds no ``triangle`` element
of a mesh; a model that doesn't parse to its end is a 3MF that doesn't read.
Nothing is written for a call the provider answered with no output.

Before anything is sent, the export is estimated (``kernel.estimate``, spec 011 FR-011): over 30 s it is refused with
``kernel.job_required``, as no job service runs yet. A sealed version is estimated before its bundle is verified
(its record snapshot's reader still hashes first, a known gap design v8 removes with the seal).

The files can be rebuilt byte for byte from the version, and no evidence credits them: they are machine data."""

from __future__ import annotations

import io
import struct
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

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
from benchhand_core.kernel.common import (
    VersionReader,
    error_envelope,
    geometry_of,
    no_project,
    publish_export,
    resolved,
    selector_of,
)
from benchhand_core.kernel.estimate import hash_seconds, job_required, pass_seconds, step_bytes
from benchhand_core.kernel.link import KernelLink, KernelReply, with_request_root
from benchhand_core.kernel.replies import answer_export, finding_of
from benchhand_core.kernel.staging import (
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    prepare_destinations,
)
from benchhand_core.kernel.versions import GEOMETRY_MISSING, Preflight, ResolvedVersion
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.record.finding import Severity
from benchhand_core.storage.inside import folder_identity
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["EXPORT_EMPTY", "EXPORT_MESH_FAILED", "export_body", "not_kept", "role_of"]

TOOL = "model.export"
EXPORT_MESH_FAILED = "kernel.export_mesh_failed"
EXPORT_EMPTY = "kernel.export_empty"
_STL_HEAD = 80
_STL_TRIANGLE = 50
_CHUNK = 1 << 20
_MODEL_READ = 1 << 30
"""The most bytes of a 3MF's model part the emptiness check inflates, 1 GiB, the bound of a staged copy."""
_RELS_READ = 1 << 20
_RELS_PART = "_rels/.rels"
_RELATIONSHIPS = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_MODEL_RELATIONSHIP = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
_CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
_MESH_TRIANGLE = (f"{_CORE}mesh", f"{_CORE}triangles", f"{_CORE}triangle")
"""Where a 3MF core model holds a triangle: in an object's mesh, under its ``triangles``."""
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
    """The request of the call, with no side effect: the destinations are prepared once the call is decided."""
    pns = _parts_of(arguments, version)
    formats = sorted((fmt.value for fmt in arguments.formats), key=_FORMAT_ORDER.__getitem__)
    expected = [
        ExpectedOutput(pn, role_of(fmt), str(out_dir / "exports" / f"{pn}.{fmt}"))
        for pn in pns
        for fmt in formats
    ]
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
    sizes = [step_bytes(version.geometry[pn].step) for pn in pns]
    seconds = pass_seconds("export", sizes, len(formats)) + hash_seconds(version.hashed_bytes)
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


def _model_part(package: zipfile.ZipFile) -> str | None:
    """The model part ``_rels/.rels`` relates the package to, as a name in the package, or None."""
    with package.open(_RELS_PART) as stream:
        rels = ElementTree.fromstring(stream.read(_RELS_READ))
    for each in rels.iter(_RELATIONSHIPS):
        if each.get("Type") == _MODEL_RELATIONSHIP and each.get("Target"):
            return str(each.get("Target")).lstrip("/")
    return None


class _Triangles:
    """The target of a parse that keeps no tree: only the tags of the open elements, and whether a mesh's triangle
    opened."""

    def __init__(self) -> None:
        self._path: list[str] = []
        self.found = False

    def start(self, tag: str, _attrib: Mapping[str, str]) -> None:
        self._path.append(tag)
        if tuple(self._path[-3:]) == _MESH_TRIANGLE:
            self.found = True

    def end(self, _tag: str) -> None:
        self._path.pop()

    def close(self) -> bool:
        return self.found


def _model_has_triangle(package: zipfile.ZipFile, name: str) -> bool:
    """Whether the model part ``name``, parsed as XML to its end, holds a mesh's triangle. The parse is fed in chunks
    and builds no tree, so it holds a chunk and the open elements' tags. XML that doesn't parse to its end, such as a
    model cut short, or a model over ``_MODEL_READ`` bytes, raises."""
    target = _Triangles()
    parser = ElementTree.XMLParser(target=target)
    read = 0
    with package.open(name) as stream:
        while read < _MODEL_READ and (chunk := stream.read(min(_CHUNK, _MODEL_READ - read))):
            read += len(chunk)
            parser.feed(chunk)
        if read >= _MODEL_READ and stream.read(1):
            raise ValueError("the model part is over the most bytes the check inflates")
    return bool(parser.close())


def _stl_emptiness(data: bytes) -> str | None:
    if len(data) < _STL_HEAD + 4 or (count := struct.unpack_from("<I", data, _STL_HEAD)[0]) == 0:
        return "holds no triangle"
    size = _STL_HEAD + 4 + _STL_TRIANGLE * count
    if len(data) != size:
        return f"is {len(data)} bytes, and the triangle count {count} its header gives takes {size}"
    return None


def _emptiness(fmt: str, data: bytes) -> str | None:
    """Why a file holds no mesh, or None when it holds a triangle: 0 bytes, a binary STL that holds no triangle
    record, or a 3MF whose related model holds no mesh triangle."""
    if not data:
        return "is empty, 0 bytes"
    if fmt == "stl":
        return _stl_emptiness(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            model = _model_part(package)
            found = model is not None and _model_has_triangle(package, model)
    except (
        zipfile.BadZipFile,
        KeyError,
        ElementTree.ParseError,
        OSError,
        RuntimeError,
        EOFError,
        ValueError,
    ):
        return "isn't a 3MF package that reads"
    return None if found else "holds no triangle"


def _empty(pn: str, fmt: str, reason: str) -> Finding:
    return finding_of(EXPORT_EMPTY, Severity.error, pn, f"the {fmt} of {pn} {reason}, so it isn't kept")


def not_kept(pn: str, fmt: str, check: ExportCheck | None, data: bytes) -> Finding | None:
    """Why the exported ``fmt`` file of ``pn``, of bytes ``data``, isn't kept: its mesh ``check`` is missing, open or
    wound inward (``kernel.export_mesh_failed``), or it holds no mesh (``kernel.export_empty``); None to keep it."""
    if check is None or not (check.closed and check.outward):
        return _failure(pn, fmt, check)
    emptiness = _emptiness(fmt, data)
    return None if emptiness is None else _empty(pn, fmt, emptiness)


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
    identity: tuple[int, int],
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
            refused = not_kept(pn, fmt, checks.get((pn, fmt)), saved.data)
            if refused is not None:
                failures.append(refused)
                continue
            target = publish_export(root, identity, version, f"{pn}.{fmt}", saved.data)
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
    call: CallState,
    planned: tuple[tuple[int, int], ResolvedVersion, Request],
    out_dir: Path,
    reply: KernelReply,
) -> Envelope:
    """The envelope of the reply: ``planned`` is the project folder's identity as the request started, the version
    and the request."""
    identity, version, request = planned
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
    try:
        files, artifacts, failures = _kept(call, identity, version, output, matched)
    except KernelStagingError as refused:  # the version's export folder is a link: nothing was written
        return error_envelope(
            [finding_of(refused.code, Severity.error, TOOL, refused.message), *findings], reply.uses
        )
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


def _preflight(arguments: ExportInput, out_dir: Path) -> Preflight:
    """The decision on a sealed version before its bundle is verified; a request refused is left to that refusal."""

    def decide(version: ResolvedVersion) -> Finding | None:
        try:
            return job_required(TOOL, _request(arguments, version, out_dir).seconds)
        except KernelStagingError:
            return None

    return decide


def _planned(
    call: CallState, arguments: ExportInput, out_dir: Path, versions: VersionReader
) -> tuple[ResolvedVersion, Request] | Envelope:
    version = versions(call, selector_of(arguments.version), _preflight(arguments, out_dir), arguments.parts)
    if isinstance(version, Envelope):
        return version
    try:
        request = _request(arguments, version, out_dir)
        if refused_call := job_required(TOOL, request.seconds):
            return error_envelope([refused_call, *version.findings])
        prepare_destinations(str(out_dir), request.expected)
    except KernelStagingError as refused:
        return error_envelope([finding_of(refused.code, Severity.error, TOOL, refused.message)])
    return version, request


def export_body(link: KernelLink, versions: VersionReader = resolved) -> ToolBody:
    """The body of ``model.export`` over ``link``, reading its version through ``versions``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, ExportInput):
            raise TypeError("model.export runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return no_project()
        identity = folder_identity(root)  # held from the request's start to the write of each export

        def run(out_dir: Path) -> Envelope:
            planned = _planned(call, arguments, out_dir, versions)
            if isinstance(planned, Envelope):
                return planned
            version, request = planned
            wire = request.model.model_dump(mode="json", by_alias=True, exclude_none=True)
            return _finish(
                call, (identity, version, request), out_dir, link.send(call, "export", out_dir, wire)
            )

        return with_request_root(ProjectLayout(root), TOOL, run)

    return body
