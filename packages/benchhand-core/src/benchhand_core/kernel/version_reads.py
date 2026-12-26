# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``version.*`` tool bodies and the kernel's readers share (spec 003, FR-051, FR-052): the storage choice of
``design/product.yaml``, read and reported, the report of each project file a storage service read with the sha256 of
its bytes, and the envelopes of a refusal. It sits below ``benchhand_core.tools``, so a reader the command line
reaches, such as ``benchhand serve``'s, reaches no tool body through it (spec 011, FR-022; bead bhn-dvcjf.10)."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.product_schema import Product, SealedBinaries

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolReport
from benchhand_core.record import documents
from benchhand_core.record.store import decoded_text, document_from_text, read_bytes
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["REMOVED", "refusal", "report_reads", "storage_choice"]

REMOVED = "a file the call read was removed before it was reported"
"""Why a call whose read file is gone at its report has no stamp."""
NOT_REOPENED = "a file the call read couldn't be opened again to report it"
"""Why a call whose read file can't be opened at its report, for another reason than its absence, has no stamp."""


def storage_choice(call: CallState, layout: ProjectLayout) -> SealedBinaries | None:
    """The storage choice of ``design/product.yaml``. Its bytes are reported as read, before they are decoded and
    parsed, so a record that doesn't parse is stamped too; one that is a link is stamped as its target, which is
    where the bytes came from. A product record that can't be read raises ``RecordError``."""
    path = documents.PRODUCT.path
    data = read_bytes(layout.root, path)
    report_reads(call.report, {_target(layout, path): hashlib.sha256(data).hexdigest()})
    product: Product = document_from_text(documents.PRODUCT, decoded_text(path, data))
    return product.storage.sealed_binaries if product.storage else None


def _target(layout: ProjectLayout, path: str) -> str:
    """The project-relative path `path` resolves to, or `path` itself when it resolves outside the project, which
    the report then refuses."""
    try:
        return (layout.root / path).resolve().relative_to(layout.root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return path


def report_reads(report: ToolReport, reads: Mapping[str, str]) -> None:
    """Report each project file read, by its project-relative path, with the sha256 of the bytes read. A refused
    one is kept as the report's refusal; one gone since its read, or that can't be opened again, leaves the call
    unstamped. The report is best-effort: it never raises an `OSError`, so a fault of its own reopen never replaces
    the outcome of the service that read the file, a refusal included (FR-051)."""
    for path, sha256 in sorted(reads.items()):
        try:
            report.pre_read_input(None, path, sha256=sha256)
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            report.unstampable = REMOVED
        except OSError:
            report.unstampable = NOT_REOPENED


def refusal(tool: str, findings: Sequence[Finding], refused: Collection[str]) -> Envelope:
    """The envelope of a storage refusal (FR-052): ``refused`` with the first finding's message as the reason and its
    action as the next action when that finding's code is one of `refused`, a precondition of the call; else
    ``error`` with the findings, the first actionable one first."""
    ordered = order_findings(list(findings))
    first = ordered[0]
    if first.code not in refused:
        return build(ResultParts(status=EnvelopeStatus.error, findings=ordered))
    action = first.action or f"Fix what the finding {first.code} names, then call {tool} again."
    step = EnvelopeNextAction(tool=tool, arguments={}, reason=action, needs_user=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused, findings=ordered, reason=first.message, next_actions=[step]
        )
    )
