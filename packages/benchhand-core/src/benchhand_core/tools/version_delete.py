# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.delete`` tool body (design-v8.7 §5 Delete; bead bhn-dvcjf.3, M5.3).

It runs :func:`~benchhand_core.project.delete.delete_version` on the project open in this worktree and adds no rule of
its own. A deleted version is ``ok`` with its tombstone, and a rerun after a crash gives the same reply. Any
refusal, such as a version that is released, pending or unknown, is an ``error`` with the core's finding, as
``version.restore`` gives its own, and changes nothing."""

from __future__ import annotations

from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.version.delete_schema import VersionDeleteArguments

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error

__all__ = ["version_delete_body"]

_NO_PROJECT = "the call names no project, so it has no versions to delete"


def _failed(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _deleted(deleted: Deleted) -> dict[str, Any]:
    return {
        "version": deleted.version,
        "tombstone": deleted.tombstone,
        "record": deleted.record.model_dump(mode="json", by_alias=True),
    }


def version_delete_body() -> ToolBody:
    """The body of ``version.delete``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionDeleteArguments):
            raise TypeError("version.delete runs only on its validated arguments")
        root = call.context.project_root
        opened = None if root is None else inspect_project(root)
        if not isinstance(opened, Opened):
            return _failed(error(NO_PROJECT, ".", _NO_PROJECT) if opened is None else opened.finding)
        deleted = delete_version(opened, arguments.version)
        if isinstance(deleted, Finding):
            return _failed(deleted)
        payload = _deleted(deleted)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=list(deleted.findings)))

    return body
