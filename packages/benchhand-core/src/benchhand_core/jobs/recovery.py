# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Judging the unfinished rows of jobs another service started, and the answer of an interrupted one.

A row's owner is judged from its `owner`, `process` and `host` alone, by whether those processes still run on this
host (spec 004 FR-011 to FR-016, research R6). Nothing here signals a process read from a row (FR-015). An
unfinished row whose owner is `orphaned` or `gone` becomes `interrupted`, a final status (FR-018), and its answer
names the call that started it (FR-012). A build's child job, of a kind in `PARENT_RECOVERED_KINDS`, answers its
recorded `recoveryAction` instead: its parent's `model.build` call, because the child's own tool is private and no
surface can dispatch it (spec 016 FR-061).
"""

from __future__ import annotations

import copy
import socket
from enum import StrEnum

from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus, OwnToolJobKind, ReRunCall

from benchhand_core.jobs.identity import Unsupported, process_runs

# The job contract's own wording for an interrupted job (contracts/jobs/job.tsp, the interrupted example).
INTERRUPTED_ERROR = "the server that ran the job stopped before it finished"


class OwnerState(StrEnum):
    """`owned`: the owner still runs. `orphaned`: the owner is gone and its supervisor still runs, briefly, while it
    ends the job's group. `gone`: neither runs. `unverifiable`: another host, or no way to check from here."""

    owned = "owned"
    orphaned = "orphaned"
    gone = "gone"
    unverifiable = "unverifiable"


INTERRUPTS = frozenset({OwnerState.orphaned, OwnerState.gone})

PARENT_RECOVERED_KINDS = frozenset(
    {OwnToolJobKind.kernel_build_parts.value, OwnToolJobKind.kernel_build_assemble.value}
)
"""The kinds whose next action, once interrupted, is the recovery action their start recorded: a build's child
jobs, which a running parent's coordinator starts under a private tool (spec 016 FR-060, FR-061)."""


def of_another_host(entry: JobJournalEntry) -> bool:
    """Whether `entry` was written on another host, whose processes can't be seen from here (FR-016)."""
    return entry.host != socket.gethostname()


def judge_owner(entry: JobJournalEntry) -> OwnerState:
    """The state of `entry`'s owner. A row of another host is `unverifiable`: its processes can't be seen from here
    (FR-016)."""
    if of_another_host(entry):
        return OwnerState.unverifiable
    try:
        if process_runs(entry.owner.pid, entry.owner.identity):
            return OwnerState.owned
        if entry.process is not None and process_runs(entry.process.pid, entry.process.identity):
            return OwnerState.orphaned
    except Unsupported:
        return OwnerState.unverifiable
    return OwnerState.gone


def interrupted(entry: JobJournalEntry, finished_at: str) -> JobJournalEntry:
    """`entry` judged `interrupted` at `finished_at` (FR-011, FR-018)."""
    changes = {"status": JobStatus.interrupted, "error": INTERRUPTED_ERROR, "finished_at": finished_at}
    return JobJournalEntry.model_validate(entry.model_dump() | changes)


def rerun_call(entry: JobJournalEntry) -> ReRunCall:
    """The re-run call of an interrupted job (FR-012): the tool that started it with the arguments it recorded,
    the kind and the idempotency key included. A job of a kind in `PARENT_RECOVERED_KINDS` answers its recorded
    recovery action, the parent's `model.build` call, when it has one. A deep copy, so a caller that edits the call
    can't change the entry."""
    if entry.kind in PARENT_RECOVERED_KINDS and entry.recovery_action is not None:
        return entry.recovery_action.model_copy(deep=True)
    return ReRunCall(tool=entry.tool, arguments=copy.deepcopy(entry.arguments))
