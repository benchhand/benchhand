# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Build job directories: which of `.benchhand/tmp/job-<ulid>/` still belong to a live process, and the removal of
the stale ones (design-v8.7 §§5 Open step 4, 9 Ownership, 13 `jobs/`; §19 INV-11; M3.7).

A job directory's owner is the process its `owner.json` (`store/job-owner`) names: the pid, its start identity and
the host. `project/job.py` creates the directory and publishes `owner.json` under the project lock, so a folder
judged under that lock with no `owner.json` was left by a creator that died between the two. A folder is judged in
this order, and the first rule that fits decides:

1. a name that isn't `job-<ulid>`: `unverifiable`, kept;
2. no `owner.json`: `stale` once the project lock is held, `unknown` before (judged again under the lock);
3. an `owner.json` that can't be read as a regular file of its contract: `unverifiable`, kept;
4. an owner of another host, or with no start identity: `unverifiable`, kept, since its process can't be seen here;
5. an owner that still runs, by pid and start identity (`jobs/identity.py`): `running`, kept;
6. otherwise its owner is gone: `stale`, removed.

The removal is the one step of the job service that moves files, so it alone takes the project lock (the store
lock of `storage.lock`), with the lock's 10 s bound, and only when a folder is stale or unknown. A lock held past
the bound leaves every candidate in place and names it with `storage.busy`; Open step 4, which holds the lock
already, passes `contextlib.nullcontext` and removes them (§5 Open). Under the lock each folder is judged again,
since its owner may have published `owner.json` during the wait, and `shutil.rmtree`, which follows no link, removes
it. A `tmp` that is a link, and a candidate that is a link or not a folder, are left without a report. An error is
reported, never raised: the start goes on. Threat model: ADR-0026.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus

from benchhand_core.jobs.database import LockHold
from benchhand_core.jobs.errors import LAUNCH_FAILED
from benchhand_core.jobs.identity import Unsupported, process_runs
from benchhand_core.jobs.journal import FINAL_STATUSES, JobJournal, JournalError, UnverifiableEntry
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS, OWNER_FILE, job_dirs
from benchhand_core.jobs.recovery import OwnerState, judge_owner, of_another_host
from benchhand_core.project.ulid import is_ulid
from benchhand_core.storage.inside import read_regular_below
from benchhand_core.storage.lock import BUSY, StorageBusyError

OWNER_MAX_BYTES = 4096
"""The most bytes of `owner.json` read: a record of three short fields."""
_OWNER_SCHEMA = "https://benchhand.dev/contracts/store/job-owner.schema.json"
_UNKNOWN = "unknown"  # what `project/job.py` writes for a start identity or a host it couldn't read

# The safe action for every folder kept without a judgement, whatever the reason.
STAGING_ACTION = "delete the folder by hand once no server runs for the project"


class StagingState(StrEnum):
    """`running`: its owner still runs. `stale`: its owner is gone. `unknown`: no `owner.json` yet, judged again
    under the project lock. `unverifiable`: it can't be judged."""

    running = "running"
    stale = "stale"
    unknown = "unknown"
    unverifiable = "unverifiable"


class UnjudgedReason(StrEnum):
    """Why a folder was kept that a removal couldn't judge or take. `storage.busy` is the finding code of a project
    lock held past its bound."""

    not_a_job_dir = "staging.not_a_job_dir"
    owner_unreadable = "staging.owner_unreadable"
    owner_unverifiable = "staging.owner_unverifiable"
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
    """A job directory kept that couldn't be judged or removed, for the start report (spec 004 FR-035)."""

    name: str
    reason: UnjudgedReason
    action: str = STAGING_ACTION


def _owner(root: Path, name: str) -> dict[str, object] | None:
    """The job directory's `owner.json`, validated against its contract; None when it is absent. Raises ValueError
    for one that isn't a regular file, is over the cap, or breaks its contract."""
    parts = [*JOB_DIRS.split("/"), name, OWNER_FILE]
    try:
        raw = read_regular_below(root, parts, OWNER_MAX_BYTES)
    except FileNotFoundError:
        return None
    except OSError as error:  # a link, a special file, a file over the cap, or a failed read
        raise ValueError("owner.json can't be read") from error
    try:
        found = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("owner.json isn't JSON") from error
    if violations(_OWNER_SCHEMA, found):
        raise ValueError("owner.json breaks its contract")
    return found


def judge_job_dir(root: Path, name: str, *, locked: bool = False) -> StagingJudgement:
    """The judgement of the direct child `name` of `.benchhand/tmp/` below the project folder `root`, by the
    module's order. `locked` says the caller holds the project lock."""
    if not (name.startswith(JOB_DIR_PREFIX) and is_ulid(name[len(JOB_DIR_PREFIX) :])):
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.not_a_job_dir)
    try:
        owner = _owner(root, name)
    except ValueError:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unreadable)
    if owner is None:
        return StagingJudgement(StagingState.stale if locked else StagingState.unknown)
    pid, start, host = owner["pid"], owner["start_time"], owner["host"]
    if host != socket.gethostname() or start == _UNKNOWN or host == _UNKNOWN:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
    try:
        runs = process_runs(int(str(pid)), str(start))
    except Unsupported:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
    return StagingJudgement(StagingState.running if runs else StagingState.stale)


def staging_state(root: Path, name: str) -> StagingState:
    """The state of the job directory `name` below the project folder `root`, judged without the project lock."""
    return judge_job_dir(root, name).state


def _candidates(root: Path) -> list[str]:
    """The folders directly below `.benchhand/tmp/`, by name; none when `tmp` is absent, a link or unreadable."""
    folder = job_dirs(root)
    try:
        if folder.is_symlink() or not folder.is_dir():
            return []
        return sorted(entry.name for entry in os.scandir(folder) if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []


def remove_stale_staging(root: Path, project_lock: LockHold | None) -> tuple[UnjudgedStaging, ...]:
    """Remove every stale job directory below the project folder `root`, under the project lock `project_lock`
    takes, and return the folders kept without a judgement or whose removal failed, by name. With no lock to take,
    a stale folder stays and is named with `staging.lock_unavailable`. Never raises."""
    unjudged: list[UnjudgedStaging] = []
    removable: list[str] = []
    for name in _candidates(root):
        judgement = judge_job_dir(root, name)
        if judgement.state in (StagingState.stale, StagingState.unknown):
            removable.append(name)
        elif judgement.reason is not None:
            unjudged.append(UnjudgedStaging(name, judgement.reason))
    if removable:
        unjudged.extend(_remove_under_lock(root, removable, project_lock))
    return tuple(unjudged)


def _remove_under_lock(root: Path, names: list[str], project_lock: LockHold | None) -> list[UnjudgedStaging]:
    if project_lock is None:
        return [UnjudgedStaging(name, UnjudgedReason.lock_unavailable) for name in names]
    try:
        with project_lock():
            if job_dirs(root).is_symlink():  # swapped while the lock was awaited
                return []
            return [kept for name in names if (kept := _remove(root, name)) is not None]
    except StorageBusyError:
        return [UnjudgedStaging(name, UnjudgedReason.storage_busy) for name in names]
    except OSError:  # a lock the file system lacks, or a lock folder that can't be made
        return [UnjudgedStaging(name, UnjudgedReason.lock_unavailable) for name in names]


def _remove(root: Path, name: str) -> UnjudgedStaging | None:
    """Under the project lock: `name` judged again and removed when still stale. None when it is gone, kept on
    purpose, or removed; the report entry when it can't be judged now or `shutil.rmtree` failed."""
    folder = job_dirs(root) / name
    if folder.is_symlink():
        return None
    judgement = judge_job_dir(root, name, locked=True)
    if judgement.state is not StagingState.stale:
        return None if judgement.reason is None else UnjudgedStaging(name, judgement.reason)
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        return None
    except OSError:
        return UnjudgedStaging(name, UnjudgedReason.remove_failed)
    return None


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
