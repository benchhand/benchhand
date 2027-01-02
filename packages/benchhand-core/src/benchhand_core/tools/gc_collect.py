# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``gc.collect``, which ``benchhand gc`` runs through the chain (design-v8.7 §9 Ownership; M5.2, bead
bhn-dvcjf.2; bead bhn-4u4ii) [C-07, RI-8].

It finds the project as ``recovered.list`` does, from what an earlier open recorded in the folder the call names, and
hands it to :func:`~benchhand_core.project.gc.collect`, which takes the project's store lock once, waiting at most
``LOCK_WAIT_SECONDS``, holds it to the end, and keeps every refusal it makes. The outcomes:

- a folder the open refuses, such as one whose worktree's benchhand state can't be read, is the open's finding, an
  ``error`` that deleted nothing;
- a :class:`~benchhand_core.project.gc.Collected` is ``ok`` with the counts of each area, and a
  ``worktree.gone_cleared`` finding for each worktree it cleared;
- a finding, ``gc.root_unreadable``, is an ``error`` and nothing was deleted;
- a lock held past its wait, ``storage.busy``, is an ``error`` and nothing was deleted;
- a :class:`~benchhand_core.project.gc.Stopped` is an ``error`` with ``publication: not_published``, as a sweep
  publishes nothing, and ``done``, the counts of what it had done by then, beside the worktrees it cleared.

An admin tool, so no MCP client sweeps the store."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.store.gc_schema import GcCollectInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.gc import Collected, Stopped, collect
from benchhand_core.project.open import Opened, Refused, inspect_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.storage.lock import StorageBusyError

__all__ = ["gc_collect_body"]


def _failed(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _counts(done: Collected) -> dict[str, int]:
    return {
        "worktrees_cleared": len(done.swept.cleared),
        "large_quarantined": len(done.large),
        "large_deleted": len(done.purged),
        "large_restored": len(done.restored),
        "pins_removed": len(done.pins),
        "cache_evicted": done.evicted.count,
        "cache_swept": len(done.evicted.swept),
        "cache_failed": len(done.evicted.failed),
        "results_evicted": done.results.count,
        "results_swept": len(done.results.swept),
        "results_failed": len(done.results.failed),
    }


def _collected(done: Collected) -> Envelope:
    """The envelope of a sweep: its counts, and the worktrees it cleared as findings."""
    return build(ResultParts(status=EnvelopeStatus.ok, payload=_counts(done), findings=done.findings))


def _stopped(stopped: Stopped) -> Envelope:
    """The envelope of a sweep a failure stopped: what it had done, and its failure after the worktrees it cleared."""
    payload = {**stopped.stopped.payload(), "done": _counts(stopped.done)}
    findings = [*stopped.done.findings, stopped.stopped.finding]
    return build(ResultParts(status=EnvelopeStatus.error, payload=payload, findings=findings))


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
    if isinstance(done, Stopped):
        return _stopped(done)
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
