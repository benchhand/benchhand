# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kernel tools' bodies share (spec 016, FR-053, FR-065): the call's project, the version resolved once, the
files each read reports to the call's stamp, and the envelope of an error.

A body never validates its arguments, checks policy, writes audit entries or builds the provenance stamp (FR-053):
spec 011's chain does. It resolves the version, sends the provider the geometry and the declarations the operation
reads, and gives the reply's values or its findings."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.export_schema import StagedBuildRef
from benchhand_contracts.models.provider.protocol_schema import KernelFileRef, PartGeometry, Source

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.kernel.versions import PartFiles, Preflight, ResolvedVersion, VersionRefused, resolve
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.providers import ProviderUse
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.tools.version_reads import report_reads, storage_choice

__all__ = ["error_envelope", "geometry_of", "no_project", "resolved", "selector_of"]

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


def resolved(
    call: CallState, selector: str | Mapping[str, str], preflight: Preflight | None = None
) -> ResolvedVersion | Envelope:
    """The version ``selector`` names, resolved once, with the files its read took in reported to the call. A
    refusal, ``preflight``'s among them, is the ``error`` envelope of its findings."""
    root = call.context.project_root
    if root is None:
        return no_project()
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
