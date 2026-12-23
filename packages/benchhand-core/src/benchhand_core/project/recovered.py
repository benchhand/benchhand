# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list`` and ``clear``: the slots write plans keep under ``.benchhand/recovered/``
(design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2].

Benchhand never deletes a slot it moved a user's file to, so cleanup is the user's. :func:`list_slots` reads the
slot records, so it works after the plan, its intent and its ``tmp/`` are gone: each slot with its path, direction,
start, ``start_held_by``, size and record time, whether its bytes equal the start, and whether it is the only copy
of them. A slot is the only copy when its bytes differ from start or no commit holds start; equality alone doesn't
prove that a draft or version holds those bytes. The commit ``start_held_by`` names is looked up each time: it holds
start only while it is still in the repository with start's blob at the slot's path, since a draft can be pruned
after its slot was made (design-v8.7 §9). The listing takes no lock, so a slot that ``clear`` deletes while it runs
is listed without its file, or left out once its record is gone. :func:`clear_slots` deletes one plan's slots with their records, or
every plan's, under the project lock, and is refused while a plan is interrupted in this worktree, whose replay
reads them."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
from pathlib import PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.recovered_schema import RecoveredSlots, SlotReport
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite, SlotEntry, plan_folder, read_slots
from benchhand_core.storage.atomic import sync_folder
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["CLEAR_TARGET", "clear_slots", "list_slots"]

CLEAR_TARGET = "recovered.target_missing"
_NONE = "none"


def _measure(entry: SlotEntry) -> tuple[int, str] | None:
    """The slot file's size and blob id, or None when it holds no regular file, or the file went meanwhile."""
    try:
        info = os.lstat(entry.file)
        if not stat.S_ISREG(info.st_mode):
            return None
        return info.st_size, str(pygit2.hashfile(str(entry.file)))
    except FileNotFoundError:
        return None


def _held(site: PlanSite, record: SlotRecord) -> bool:
    """Whether the commit the record names as ``start_held_by`` is in the repository with start at its path."""
    if record.start_held_by == _NONE:
        return False
    commit = site.store.repo.get(record.start_held_by)
    if not isinstance(commit, pygit2.Commit):
        return False
    path = (PurePosixPath(site.project_path) / record.path).as_posix()
    try:
        return str(commit.tree[path].id) == record.start
    except KeyError:
        return False


def _report(site: PlanSite, entry: SlotEntry) -> SlotReport:
    record = entry.record
    measured = _measure(entry)
    equals = None if measured is None else measured[1] == record.start
    return SlotReport.model_validate(
        {
            "plan_id": entry.plan_id,
            "attempt": entry.attempt,
            "path": record.path,
            "slot": entry.file.relative_to(site.folder).as_posix(),
            "plan_kind": record.plan_kind.value,
            "direction": record.direction.value,
            "start": record.start,
            "start_held_by": record.start_held_by,
            "at": record.at,
            "size": None if measured is None else measured[0],
            "equals_start": equals,
            "only_copy": measured is not None and (not equals or not _held(site, record)),
        }
    )


def _slots(site: PlanSite, entries: list[SlotEntry]) -> RecoveredSlots:
    reports = [_report(site, entry) for entry in entries]
    total = sum(report.size.root for report in reports if report.size is not None)
    return RecoveredSlots(slots=reports, total_bytes=total)


def list_slots(site: PlanSite) -> RecoveredSlots | Finding:
    """Every slot under ``.benchhand/recovered/``, in plan and attempt order. A record whose format this benchhand
    doesn't read gives ``store.format_unknown``."""
    entries = read_slots(site)
    return entries if isinstance(entries, Finding) else _slots(site, entries)


def clear_slots(site: PlanSite, plan_id: str | None) -> RecoveredSlots | Finding:
    """Delete the slots of the plan ``plan_id``, or of every plan when it is None, with their slot and check records,
    and return what was deleted. Refused with ``write.interrupted`` while a plan is interrupted in this worktree."""
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            pending = interrupted(site)
            if pending is not None:
                return pending.model_copy(update={"severity": Severity.error})
            entries = read_slots(site, plan_id)
            if isinstance(entries, Finding):
                return entries
            cleared = _slots(site, entries)
            for entry in entries:
                _remove(entry)
            for plan in sorted({entry.plan_id for entry in entries} | ({plan_id} if plan_id else set())):
                _remove_plan(site, plan)
            return cleared
    except StorageBusyError as busy:
        return busy.finding()


def _remove(entry: SlotEntry) -> None:
    """Delete one slot: its file, its folder, then its check record and its slot record."""
    with contextlib.suppress(FileNotFoundError):
        shutil.rmtree(entry.slot_folder)
    entry.check_path.unlink(missing_ok=True)
    entry.record_path.unlink(missing_ok=True)


def _remove_plan(site: PlanSite, plan_id: str) -> None:
    """Remove the plan's folder once it is empty, and sync what held it."""
    folder = plan_folder(site, plan_id)
    with contextlib.suppress(FileNotFoundError, OSError):
        folder.rmdir()
    if site.recovered.is_dir():
        sync_folder(site.recovered)
