# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``gc.collect``, which ``benchhand gc`` runs through the chain (design-v8.7 §9 Ownership; M5.2, bead
bhn-dvcjf.2; bead bhn-4u4ii) [C-07, RI-8].

It finds the project as ``recovered.list`` does, from what an earlier open recorded in the folder the call names, and
hands it to :func:`~benchhand_core.project.gc.collect`, which takes the project's store lock itself, waiting at most
``LOCK_WAIT_SECONDS``, and keeps every refusal it makes. The outcomes:

- a :class:`~benchhand_core.project.gc.Collected` is ``ok`` with the counts of each area, and a
  ``worktree.gone_cleared`` finding for each worktree it cleared;
- a finding, ``gc.root_unreadable``, is an ``error`` and nothing was deleted;
- a lock held past its wait, ``storage.busy``, is an ``error`` and nothing was deleted;
- a :class:`~benchhand_core.project.write_stop.WriteStopped` is an ``error`` with its ``publication``, always
  ``not_published`` for a sweep.

An admin tool, so no MCP client sweeps the store."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.store.gc_schema import GcCollectInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.gc import Collected, collect
from benchhand_core.project.open import Opened, Refused, inspect_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.write_stop import WriteStopped
from benchhand_core.storage.lock import StorageBusyError

__all__ = ["gc_collect_body"]


def _failed(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _collected(done: Collected) -> Envelope:
    """The envelope of a sweep: its counts, and the worktrees it cleared as findings."""
    payload = {
        "worktrees_cleared": len(done.swept.cleared),
        "large_removed": len(done.large),
        "pins_removed": len(done.pins),
        "cache_evicted": done.evicted.count,
        "cache_swept": len(done.evicted.swept),
        "cache_failed": len(done.evicted.failed),
    }
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=done.findings))


def _run(folder: Path) -> Envelope:
    opened = inspect_project(folder)
    if isinstance(opened, Refused):
        return _failed(opened.finding)
    return _sweep(opened)


def _sweep(opened: Opened) -> Envelope:
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError("an opened project's folder is in a repository")
    try:
        done = collect(store, opened.project_id)
    except StorageBusyError as busy:
        return _failed(busy.finding())
    if isinstance(done, WriteStopped):
        return build(
            ResultParts(status=EnvelopeStatus.error, payload=done.payload(), findings=[done.finding])
        )
    return _failed(done) if isinstance(done, Finding) else _collected(done)


def gc_collect_body(inputs: RunInputs) -> ToolBody:
    """The body of ``gc.collect``: one sweep of the project the call names."""
    del inputs

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, GcCollectInput):
            raise TypeError("gc.collect runs only on its validated arguments")
        return _run(Path(arguments.folder))

    return body
