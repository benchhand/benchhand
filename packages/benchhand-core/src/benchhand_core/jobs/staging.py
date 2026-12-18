# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Staging folders: which of `.benchhand/staging/<jobId>/` a build still needs, and the removal of the stale ones
at the service's start (spec 004 FR-033 to FR-038, FR-052, research R8).

A folder is judged in the order of research R8, and the first rule that fits decides:

1. it holds `build.json`, the complete mark: `complete`, kept (spec 003 removes it after a seal);
2. its job is in this service's memory: `running`, kept;
3. its journal entry's owner is `gone`: `stale`, removed;
4. the owner is `owned` or `orphaned`: `running`, kept;
5. a name that isn't a `JobId`, no entry, an unavailable journal, an unverifiable owner or a `queued` row whose gone
   owner never recorded its supervisor (the supervisor may still run the job): `unverifiable`, kept and
   named in the start report with its reason and the operator's action (FR-035).

The removal takes the project lock (spec 003 FR-069), checks that `build.json` is still missing, and calls
`shutil.rmtree`, which doesn't follow links. A link in `.benchhand/` is an accepted gap (ADR-0026), so the removal
only skips a candidate that is a link itself. It touches nothing outside `staging/`, and never runs spec 003's
garbage collection. An error is reported, never raised: the start goes on.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus

from benchhand_core.jobs.errors import LAUNCH_FAILED
from benchhand_core.jobs.identity import Unsupported, process_runs
from benchhand_core.jobs.journal import FINAL_STATUSES, JobJournal, JournalError, UnverifiableEntry
from benchhand_core.jobs.recovery import OwnerState, judge_owner, of_another_host
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import BUSY, ProjectLock, StorageBusyError

BUILD_MARK = "build.json"

# FR-035: the safe action for every folder the start kept without judging it, whatever the reason.
STAGING_ACTION = "delete the folder by hand once no server runs for the project"


class StagingState(StrEnum):
    """`complete`: it holds `build.json`. `running`: its job is in memory or its owner still runs. `stale`: its
    owner is gone. `unverifiable`: it can't be judged."""

    complete = "complete"
    running = "running"
    stale = "stale"
    unverifiable = "unverifiable"


class UnjudgedReason(StrEnum):
    """Why the start kept a folder that it couldn't remove: the five reasons a folder can't be judged, and the
    three that stopped the removal of a stale one. `storage.busy` is the finding code of a project lock held by
    another step."""

    not_a_job_id = "staging.not_a_job_id"
    no_journal_entry = "staging.no_journal_entry"
    journal_unavailable = "staging.journal_unavailable"
    owner_unverifiable = "staging.owner_unverifiable"
    supervisor_unrecorded = "staging.supervisor_unrecorded"
    storage_busy = BUSY
    lock_unavailable = "staging.lock_unavailable"
    remove_failed = "staging.remove_failed"


@dataclass(frozen=True)
class StagingJudgement:
    """A folder's state, and for `unverifiable` the reason."""

    state: StagingState
    reason: UnjudgedReason | None = None


@dataclass(frozen=True)
class UnjudgedStaging:
    """A staging folder that the start kept and couldn't judge or remove, for the start report (FR-035)."""

    name: str
    reason: UnjudgedReason
    action: str = STAGING_ACTION


def judge_staging(
    layout: ProjectLayout, name: str, journal: JobJournal, in_memory: Collection[str] = ()
) -> StagingJudgement:
    """The judgement of the direct child `name` of `.benchhand/staging/`, by the order of research R8."""
    try:
        folder = layout.staged_build(name)
    except ValueError:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.not_a_job_id)
    if os.path.lexists(folder / BUILD_MARK):
        return StagingJudgement(StagingState.complete)
    if name in in_memory:
        return StagingJudgement(StagingState.running)
    try:
        entry = journal.read(name)
    except JournalError:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.journal_unavailable)
    if entry is None:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.no_journal_entry)
    if isinstance(entry, UnverifiableEntry):
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
    match judge_owner(entry):
        case OwnerState.gone if entry.process is None:
            # The owner died before it recorded the supervisor, which may still run the job (FR-033). Recovery
            # writes such a row `interrupted` and keeps its null process, so any status counts here.
            return StagingJudgement(StagingState.unverifiable, UnjudgedReason.supervisor_unrecorded)
        case OwnerState.gone:
            return StagingJudgement(StagingState.stale)
        case OwnerState.unverifiable:
            return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
        case _:
            return StagingJudgement(StagingState.running)


def staging_state(
    layout: ProjectLayout, job_id: str, journal: JobJournal, in_memory: Collection[str] = ()
) -> StagingState:
    """The state of the staging folder of `job_id`, the one the start's removal uses (FR-038). A name that isn't a
    `JobId` is `unverifiable`."""
    return judge_staging(layout, job_id, journal, in_memory).state


def job_ended(journal: JobJournal, job_id: str) -> bool:
    """Whether the journal shows that the job `job_id` has ended: its row has a final status its owner wrote, or its
    owner and the supervisor it recorded are both gone. Spec 003's seal asks this of each staging folder without
    `build.json` before it collects (spec 003 FR-022, FR-068). An `interrupted` row, which recovery writes while the
    supervisor may still end the job's group, and a failed launch, whose stop may not have ended its work, count as
    ended only once the supervisor they record is confirmed gone (`_supervisor_gone`). A job it can't judge counts as
    live: no row, an unavailable journal, an unverifiable row or owner, or a gone owner that never recorded its
    supervisor (FR-033)."""
    try:
        entry = journal.read(job_id)
    except JournalError:
        return False
    if entry is None or isinstance(entry, UnverifiableEntry):
        return False
    if entry.status is JobStatus.interrupted or entry.error == LAUNCH_FAILED:
        return _supervisor_gone(entry)
    if entry.status in FINAL_STATUSES:
        return True
    return entry.process is not None and judge_owner(entry) is OwnerState.gone


def _supervisor_gone(entry: JobJournalEntry) -> bool:
    """Whether the supervisor `entry` records is confirmed gone: it is recorded, on this host, and no process with
    its pid and identity runs. One that isn't recorded, of another host or can't be checked here may still run."""
    if entry.process is None or of_another_host(entry):
        return False
    try:
        return not process_runs(entry.process.pid, entry.process.identity)
    except Unsupported:
        return False


def remove_stale_staging(
    layout: ProjectLayout, journal: JobJournal, in_memory: Collection[str] = ()
) -> tuple[UnjudgedStaging, ...]:
    """Remove every stale folder of `.benchhand/staging/` (FR-033) and return the folders kept without a judgement
    or whose removal failed, by name (FR-035). A staging folder that is a link, a candidate that is a link or not
    a folder, and a folder that turns complete before its removal, are left without a report. Never raises."""
    staging = layout.staging
    try:
        if staging.is_symlink() or not staging.is_dir():
            return ()
        candidates = sorted(
            entry.name for entry in os.scandir(staging) if entry.is_dir(follow_symlinks=False)
        )
    except OSError:
        return ()
    unjudged: list[UnjudgedStaging] = []
    stale: list[str] = []
    for name in candidates:
        judgement = judge_staging(layout, name, journal, in_memory)
        if judgement.state is StagingState.stale:
            stale.append(name)
        elif judgement.reason is not None:
            unjudged.append(UnjudgedStaging(name, judgement.reason))
    if stale:
        unjudged.extend(_remove_under_lock(layout, stale))
    return tuple(unjudged)


def _remove_under_lock(layout: ProjectLayout, names: list[str]) -> list[UnjudgedStaging]:
    try:
        with ProjectLock.hold(layout.root):
            if layout.staging.is_symlink():  # swapped while the lock was awaited
                return []
            return [kept for name in names if (kept := _remove(layout.staging / name)) is not None]
    except StorageBusyError:
        return [UnjudgedStaging(name, UnjudgedReason.storage_busy) for name in names]
    except (OSError, ValueError):  # a lock the file system lacks, or a lock path that leaves the project
        return [UnjudgedStaging(name, UnjudgedReason.lock_unavailable) for name in names]


def _remove(folder: Path) -> UnjudgedStaging | None:
    """Remove `folder` unless it turned complete or became a link since it was judged. None when it is gone or
    left on purpose, the report entry when `shutil.rmtree` failed."""
    if folder.is_symlink() or os.path.lexists(folder / BUILD_MARK):
        return None
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        return None
    except OSError:
        return UnjudgedStaging(folder.name, UnjudgedReason.remove_failed)
    return None
