# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kernel tools' bodies share (spec 016, FR-053, FR-065): the call's project, the version resolved once, the
files each read reports to the call's stamp, and the envelope of an error.

A body never validates its arguments, checks policy, writes audit entries or builds the provenance stamp (FR-053):
spec 011's chain does. It resolves the version, sends the provider the geometry and the declarations the operation
reads, and gives the reply's values or its findings."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.export_schema import StagedBuildRef
from benchhand_contracts.models.provider.protocol_schema import KernelFileRef, PartGeometry, Source

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.kernel.staging import KernelStagingError
from benchhand_core.kernel.version_reads import report_reads, storage_choice
from benchhand_core.kernel.versions import (
    EXPORT_REFUSED,
    VERSION_UNKNOWN,
    PartFiles,
    Preflight,
    ResolvedVersion,
    VersionRefused,
    resolve,
)
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.providers import ProviderUse
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.storage.atomic import write_atomic_at
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "VersionReader",
    "error_envelope",
    "geometry_of",
    "no_project",
    "publish_export",
    "resolved",
    "selector_of",
]

_NO_PROJECT = "the call names no project, so there is no version to read"


def error_envelope(findings: Sequence[Finding], uses: Sequence[ProviderUse] = ()) -> Envelope:
    """An ``error`` with ``findings`` and no payload."""
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings, provider_uses=uses))


def no_project() -> Envelope:
    """The ``error`` of a call that names no project."""
    return error_envelope([error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)])


def selector_of(version: object) -> str | Mapping[str, str]:
    """The version a call names, as ``resolve`` takes it: its label, or ``{"staged": job_id}``."""
    if isinstance(version, StagedBuildRef):
        return {"staged": version.staged}
    return str(getattr(version, "root", version))


def geometry_of(files: Sequence[PartFiles]) -> list[PartGeometry]:
    """The ``PartGeometry`` entries of ``files``, for a provider's request."""
    return [
        PartGeometry(
            pn=each.pn,
            step=KernelFileRef(path=str(each.step), sha256=each.step_sha256),
            glb=KernelFileRef(path=str(each.glb), sha256=each.glb_sha256),
            source=Source.built,
        )
        for each in files
    ]


class VersionReader(Protocol):
    """How a tool reads the version a call names: the version resolved once, or the ``error`` envelope that ends
    the call. :func:`resolved` reads the old layout's sealed versions and staged builds; ``kernel.built_version``
    reads a v8 project's saved versions from their build's job directory. ``parts`` are the parts the call needs
    geometry of, every part of the version when None, for a reader that picks one of several builds of a version.
    """

    def __call__(
        self,
        call: CallState,
        selector: str | Mapping[str, str],
        preflight: Preflight | None = None,
        parts: Sequence[str] | None = None,
    ) -> ResolvedVersion | Envelope: ...


_SEALED_LABEL = re.compile(r"v[1-9][0-9]*")


def resolved(
    call: CallState,
    selector: str | Mapping[str, str],
    preflight: Preflight | None = None,
    parts: Sequence[str] | None = None,
) -> ResolvedVersion | Envelope:
    """The version ``selector`` names, resolved once, with the files its read took in reported to the call. A
    refusal, ``preflight``'s among them, is the ``error`` envelope of its findings. A name that isn't a sealed
    version's label, such as a v8 project's ``0.1.0``, names no version of the old layout. ``parts`` picks nothing:
    an old-layout version has one set of files."""
    del parts
    root = call.context.project_root
    if root is None:
        return no_project()
    if isinstance(selector, str) and not _SEALED_LABEL.fullmatch(selector):
        message = f"{selector} is no sealed version of this project, so there is nothing to read"
        return error_envelope(
            [error(VERSION_UNKNOWN, documents.PRODUCT.path, message, subject=selector[:64])]
        )
    try:
        found = resolve(root, selector, storage_choice(call, ProjectLayout(root)), preflight)
    except RecordError as failure:
        return error_envelope(failure.findings())
    except VersionRefused as refused:
        report_reads(call.report, refused.reads)
        return error_envelope(refused.findings)
    except OSError as failure:
        message = f"a file of the version couldn't be read ({failure.strerror or 'an unknown error'})"
        return error_envelope([error(VERSION_READ_FAILED, documents.PRODUCT.path, message)])
    report_reads(call.report, found.reads)
    return found


VERSION_READ_FAILED = "version.read_failed"


def publish_export(
    root: Path, identity: tuple[int, int], version: ResolvedVersion, name: str, data: bytes
) -> Path:
    """Write ``data`` whole as ``name`` in the version's export folder below the project folder ``root``, and give
    its path: every folder from ``root`` down is opened with no link followed, and a missing one made, so a linked
    ``.benchhand``, ``exports`` or version folder sends nothing elsewhere. ``identity`` is the project folder's
    device and inode as the request started (``folder_identity``), which ``root`` is held to: a project moved while
    the request ran, with a link or another folder at its old path, sends nothing there. A link at one, a folder
    that isn't the request's, or a file in a folder's place, is ``kernel.export_refused`` (``KernelStagingError``),
    and nothing is written."""
    try:
        parts = version.exports.relative_to(root).parts
        folder = open_folder_below(root, parts, create=True, sync_above=True, identity=identity)
    except (ValueError, OSError) as refused:  # LinkedFolderError among them
        message = (
            f"the export folder of {version.key} isn't a folder below the project, with no link: {refused}"
        )
        raise KernelStagingError(EXPORT_REFUSED, message[:4000]) from None
    assert folder is not None  # each missing folder was made
    try:
        write_atomic_at(folder, name, data)
    finally:
        os.close(folder)
    return version.exports / name
