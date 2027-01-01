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
6. a folder that holds `receipt.json`, a regular file, whose owner is gone: `built`, kept. A build's receipt is
   published last, so the folder holds a whole build, which a later status or result read checks and credits, and
   which attach takes into a build tree (M4.3). Until then nothing removes it;
7. otherwise its owner is gone: `stale`, removed.

The removal is the one step of the job service that moves files, so it alone takes the project lock (the store
lock of `storage.lock`), with the lock's 10 s bound, and only when a folder is stale or unknown. A lock held past
the bound leaves every candidate in place and names it with `storage.busy`; Open step 4, which holds the lock
already, passes `contextlib.nullcontext` and removes them (§5 Open), after it has checked its site again. Every
judgement and removal is made relative to a descriptor of `tmp` opened from the project folder with no link
followed, pinned again under the lock, as the creator's own cleanup removes by name in the `tmp` it made the folder
in (`project/job.py`): a `tmp` or `.benchhand` swapped for a link to another worktree after a check leads nowhere
else. Under the lock each folder is judged again, since its owner may have published `owner.json` during the wait,
and `shutil.rmtree`, by its name in that descriptor and only while the name is still the folder judged, removes it.
A `tmp` that is a link, and a candidate that is a link or not a folder, are left without a report. A malformed
`owner.json`, one nested past the decoder's depth included, is `owner_unreadable`. An error is reported, never
raised: the start goes on. Threat model: ADR-0026.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import socket
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobStatus
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.jobs.database import LockHold
from benchhand_core.jobs.errors import LAUNCH_FAILED
from benchhand_core.jobs.identity import Unsupported, process_runs
from benchhand_core.jobs.journal import FINAL_STATUSES, JobJournal, JournalError, UnverifiableEntry
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS, OWNER_FILE, RECEIPT_FILE
from benchhand_core.jobs.recovery import OwnerState, judge_owner, of_another_host
from benchhand_core.middleware.parse import nests_deeper_than
from benchhand_core.project.ulid import is_ulid
from benchhand_core.storage.lock import BUSY, StorageBusyError

OWNER_MAX_BYTES = 4096
"""The most bytes of `owner.json` read: a record of three short fields."""
_OWNER_SCHEMA = contract_id("store/job-owner.schema.json")
_OWNER_MAX_DEPTH = 4  # the record is one object of scalars; a little room for a later format
_UNKNOWN = "unknown"  # what `project/job.py` writes for a start identity or a host it couldn't read
_ROOT_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_FOLDER_FLAGS = _ROOT_FLAGS | os.O_NOFOLLOW
_OWNER_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC

# The safe action for every folder kept without a judgement, whatever the reason.
STAGING_ACTION = "delete the folder by hand once no server runs for the project"


class StagingState(StrEnum):
    """`running`: its owner still runs. `stale`: its owner is gone. `built`: its owner is gone and it holds a
    whole build, its receipt. `unknown`: no `owner.json` yet, judged again under the project lock. `unverifiable`:
    it can't be judged."""

    running = "running"
    built = "built"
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


def _owner(job: int) -> dict[str, object] | None:
    """The `owner.json` of the open job directory `job`, validated against its contract; None when it is absent.
    Raises ValueError for one that isn't a regular file, is over the cap, nests past the decoder's depth, or breaks
    its contract."""
    try:
        fd = os.open(OWNER_FILE, _OWNER_FLAGS, dir_fd=job)
    except FileNotFoundError:
        return None
    except OSError as error:  # a link, or a file that can't be opened
        raise ValueError("owner.json can't be read") from error
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("owner.json isn't a regular file")
        raw = _read_capped(fd)
    except OSError as error:
        raise ValueError("owner.json can't be read") from error
    finally:
        os.close(fd)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("owner.json isn't UTF-8") from error
    # Counted before the recursive decoder runs: a record of a few KiB can nest deep enough to exhaust a thread's
    # stack or the interpreter's recursion bound, and the record is one flat object.
    if nests_deeper_than(text, _OWNER_MAX_DEPTH):
        raise ValueError("owner.json nests too deep")
    try:
        found = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError("owner.json isn't JSON") from error
    if violations(_OWNER_SCHEMA, found):
        raise ValueError("owner.json breaks its contract")
    return found


def _read_capped(fd: int) -> bytes:
    """At most `OWNER_MAX_BYTES` of `fd`; a longer file is an OSError (EFBIG)."""
    chunks: list[bytes] = []
    left = OWNER_MAX_BYTES + 1
    while left > 0 and (chunk := os.read(fd, left)):
        chunks.append(chunk)
        left -= len(chunk)
    if left <= 0:
        raise OSError(errno.EFBIG, "owner.json is over its cap")
    return b"".join(chunks)


def judge_job_dir(root: Path, name: str, *, locked: bool = False) -> StagingJudgement:
    """The judgement of the direct child `name` of `.benchhand/tmp/` below the project folder `root`, by the
    module's order. `locked` says the caller holds the project lock. A `tmp` that is absent or a link, or a child
    that is absent, a link or not a folder, is `unverifiable` with no reason: there is no job directory to judge."""
    tmp = _pinned_tmp(root)
    if tmp is None:
        return StagingJudgement(StagingState.unverifiable)
    try:
        return _judged(tmp, name, locked=locked)[0]
    finally:
        os.close(tmp)


def staging_state(root: Path, name: str) -> StagingState:
    """The state of the job directory `name` below the project folder `root`, judged without the project lock."""
    return judge_job_dir(root, name).state


def _judged(tmp: int, name: str, *, locked: bool) -> tuple[StagingJudgement, os.stat_result | None]:
    """The judgement of `name` in the open `tmp` folder, and the identity of the folder judged. The folder is
    opened from `tmp` with no link followed, and its `owner.json` from it, so what is judged is that folder."""
    if not (name.startswith(JOB_DIR_PREFIX) and is_ulid(name[len(JOB_DIR_PREFIX) :])):
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.not_a_job_dir), None
    try:
        job = os.open(name, _FOLDER_FLAGS, dir_fd=tmp)
    except OSError:  # gone, a link or not a folder: no job directory to judge or report
        return StagingJudgement(StagingState.unverifiable), None
    try:
        identity = os.fstat(job)
        owner = _owner(job)
        built = _holds_receipt(job)
    except (ValueError, OSError):
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unreadable), None
    finally:
        os.close(job)
    judgement = _judged_owner(owner, locked=locked)
    if judgement.state is StagingState.stale and owner is not None and built:
        return StagingJudgement(StagingState.built), identity
    return judgement, identity


def _holds_receipt(job: int) -> bool:
    """Whether the open job directory `job` holds `receipt.json` as a regular file, with no link followed."""
    try:
        info = os.stat(RECEIPT_FILE, dir_fd=job, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode)


def _judged_owner(owner: dict[str, object] | None, *, locked: bool) -> StagingJudgement:
    if owner is None:
        return StagingJudgement(StagingState.stale if locked else StagingState.unknown)
    return judge_owner_record(owner)


def judge_owner_record(owner: Mapping[str, object]) -> StagingJudgement:
    """The judgement of a `store/job-owner` record's process, by rules 4 and 5 of the module's order: `unverifiable`
    for an owner of another host or with no start identity, `running` while it runs, else `stale`. A live-job pin's
    owner is judged by the same rules (`project/pins.py`)."""
    pid, start, host = owner["pid"], owner["start_time"], owner["host"]
    if host != socket.gethostname() or start == _UNKNOWN or host == _UNKNOWN:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
    try:
        runs = process_runs(int(str(pid)), str(start))
    except Unsupported:
        return StagingJudgement(StagingState.unverifiable, UnjudgedReason.owner_unverifiable)
    return StagingJudgement(StagingState.running if runs else StagingState.stale)


def _pinned_tmp(root: Path | int) -> int | None:
    """`.benchhand/tmp/` below `root`, the project folder's path or a descriptor of it, opened from that folder with
    no link followed: the descriptor every judgement and removal is made relative to. None when it is absent, a
    link, not a folder, or can't be opened."""
    try:
        fd = os.dup(root) if isinstance(root, int) else os.open(root, _ROOT_FLAGS)
    except OSError:
        return None
    for name in JOB_DIRS.split("/"):
        try:
            child = os.open(name, _FOLDER_FLAGS, dir_fd=fd)
        except OSError:
            return None
        finally:
            os.close(fd)
        fd = child
    return fd


def _candidates(tmp: int) -> list[str]:
    """The folders directly in the open `tmp` folder, by name; none when it can't be read."""
    try:
        with os.scandir(tmp) as entries:
            return sorted(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []


def remove_stale_staging(root: Path | int, project_lock: LockHold | None) -> tuple[UnjudgedStaging, ...]:
    """Remove every stale job directory below the project folder `root`, under the project lock `project_lock`
    takes, and return the folders kept without a judgement or whose removal failed, by name. `root` is the folder's
    path, or a descriptor of it that Open pinned before it checked its site, so both passes judge that folder
    whatever its path names by then. With no lock to take, a stale folder stays and is named with
    `staging.lock_unavailable`. Never raises."""
    tmp = _pinned_tmp(root)
    if tmp is None:
        return ()
    unjudged: list[UnjudgedStaging] = []
    removable: list[str] = []
    try:
        for name in _candidates(tmp):
            judgement = _judged(tmp, name, locked=False)[0]
            if judgement.state in (StagingState.stale, StagingState.unknown):
                removable.append(name)
            elif judgement.reason is not None:
                unjudged.append(UnjudgedStaging(name, judgement.reason))
    finally:
        os.close(tmp)
    if removable:
        unjudged.extend(_remove_under_lock(root, removable, project_lock))
    return tuple(unjudged)


def _remove_under_lock(
    root: Path | int, names: list[str], project_lock: LockHold | None
) -> list[UnjudgedStaging]:
    """Under the project lock: `tmp` pinned again, since it may have been swapped during the wait, then each
    folder judged again and removed relative to that descriptor."""
    if project_lock is None:
        return [UnjudgedStaging(name, UnjudgedReason.lock_unavailable) for name in names]
    try:
        with project_lock():
            tmp = _pinned_tmp(root)
            if tmp is None:  # gone, or swapped for a link while the lock was awaited
                return []
            try:
                return [kept for name in names if (kept := _remove(tmp, name)) is not None]
            finally:
                os.close(tmp)
    except StorageBusyError:
        return [UnjudgedStaging(name, UnjudgedReason.storage_busy) for name in names]
    except OSError:  # a lock the file system lacks, or a lock folder that can't be made
        return [UnjudgedStaging(name, UnjudgedReason.lock_unavailable) for name in names]


def _remove(tmp: int, name: str) -> UnjudgedStaging | None:
    """Under the project lock: `name` in the pinned `tmp` judged again and removed when still stale, by its name in
    that descriptor, and only while the name is still the folder judged. None when it is gone, kept on purpose, or
    removed; the report entry when it can't be judged now or the removal failed."""
    judgement, judged = _judged(tmp, name, locked=True)
    if judgement.state is not StagingState.stale or judged is None:
        return None if judgement.reason is None else UnjudgedStaging(name, judgement.reason)
    try:
        now = os.stat(name, dir_fd=tmp, follow_symlinks=False)
        if (now.st_dev, now.st_ino) != (judged.st_dev, judged.st_ino):
            return None  # replaced since it was judged: judged again by the next start
        shutil.rmtree(name, dir_fd=tmp)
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
