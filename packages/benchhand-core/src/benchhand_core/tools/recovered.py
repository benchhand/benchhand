# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bodies of ``recovered.list`` and ``recovered.clear``, which ``benchhand recovered list`` and ``clear`` run
through the chain (design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2].

Each opens nothing and writes nothing to find the project: :func:`~benchhand_core.project.open.inspect_project`
reads what an earlier open recorded in the folder the call names, and a folder it refuses is the envelope's
``error`` with that finding. The work is :mod:`benchhand_core.project.recovered`'s. Both are admin tools, so no MCP
client lists or clears the slots."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.store.recovered_schema import RecoveredClearInput, RecoveredListInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.open import Refused, inspect_project
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.recovered import CLEAR_TARGET, Recovered, clear_slots, list_slots
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.store import Store, find_store

__all__ = ["folder_site", "recovered_clear_body", "recovered_list_body"]


def folder_site(folder: str) -> PlanSite | Finding:
    """The plan site of the project that an earlier open recorded in ``folder``, or the finding that refuses it."""
    opened = inspect_project(Path(folder))
    if isinstance(opened, Refused):
        return opened.finding
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError("an opened project's folder is in a repository")
    state = WorktreeState(opened.project_id, opened.worktree_id)
    return PlanSite(store, state, opened.folder, opened.project_path)


def _envelope(found: Recovered | Finding) -> Envelope:
    """The envelope of a listing or a clear: ``ok`` with its slots and kept goals, and a ``recovered.goal_skipped``
    warning for each goal folder it skipped, or ``error`` with the finding that stopped it."""
    if isinstance(found, Finding):
        return build(ResultParts(status=EnvelopeStatus.error, findings=[found]))
    payload = found.slots.model_dump(mode="json", by_alias=True, exclude_none=False)
    return build(ResultParts(status=EnvelopeStatus.ok, findings=found.skipped, payload=payload))


def recovered_list_body(inputs: RunInputs) -> ToolBody:
    """The body of ``recovered.list``: every slot and kept goal of the project the call names."""
    del inputs

    def body(call: CallState) -> Envelope:
        if not isinstance(call.input, RecoveredListInput):
            raise TypeError("recovered.list runs only on its validated arguments")
        site = folder_site(call.input.folder)
        return _envelope(site if isinstance(site, Finding) else list_slots(site))

    return body


def recovered_clear_body(inputs: RunInputs) -> ToolBody:
    """The body of ``recovered.clear``: delete one plan's slots and kept goals, or every plan's."""
    del inputs

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecoveredClearInput):
            raise TypeError("recovered.clear runs only on its validated arguments")
        if (arguments.plan_id is None) == (not arguments.all):
            message = "name the one plan whose slots to clear, or clear every plan's with --all, not both"
            finding = Finding(code=CLEAR_TARGET, severity=Severity.error, subject="project", message=message)
            action = EnvelopeNextAction(
                tool="recovered.list",
                arguments={"folder": arguments.folder},
                reason="see each plan's slots",
                needs_user=False,
            )
            return build(
                ResultParts(
                    status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action]
                )
            )
        site = folder_site(arguments.folder)
        return _envelope(site if isinstance(site, Finding) else clear_slots(site, arguments.plan_id))

    return body
