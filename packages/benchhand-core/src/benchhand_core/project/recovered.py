# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list`` and ``clear``: the slots write plans keep under ``.benchhand/recovered/`` (design-v8.7
§5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2].

Benchhand never deletes a slot it moved a user's file to, so cleanup is the user's. :func:`list_slots` reads the slot
records of write plans and one-path writes alike, so it works after the plan, its intent and its ``tmp/`` are gone:
each slot with its path, direction, start, ``start_held_by``, size and record time, whether its bytes equal the
start, and whether it is the only copy of them; and each goal name a link install kept, with the path it is of. A
slot is the only copy when its bytes differ from start or no commit holds start; equality alone doesn't prove that a
draft or version holds those bytes. The commit ``start_held_by`` names is looked up each time: it holds start only
while it is still in the repository with a blob of start's sha256 at the slot's path, since a draft can be pruned
after its slot was made (design-v8.7 §9). The listing takes no lock, so a slot that ``clear`` deletes while it runs
is listed without its file, or left out once its record or its plan's folder is gone. :func:`clear_slots` deletes one
plan's slots with their records and its kept goals, or every plan's, under the project lock. It is refused while a
plan is interrupted in this worktree, whose replay reads them, and with ``recovered.write_pending`` while a one-path
write that a kill interrupted still has its ``plan.json``: the next open rolls that write back from its slots, which
can hold the only copy of the file. Both refuse a ``.benchhand/recovered/`` that is a link or not a folder with
``write.path_outside``, so neither reads nor deletes outside the project."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.recovered_schema import KeptGoalReport, RecoveredSlots, SlotReport
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import WRITE_PREFIX, pending_paths
from benchhand_core.project.pause import pause
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.slots import (
    OTHER,
    RECOVERED_DIR,
    KeptGoal,
    Slot,
    goal_folders,
    observe,
    plan_ids,
    read_slots,
    retained_goals,
)
from benchhand_core.storage.atomic import kept_names, sync_folder
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["CLEAR_TARGET", "WRITE_PENDING", "clear_slots", "list_slots"]

CLEAR_TARGET = "recovered.target_missing"
WRITE_PENDING = "recovered.write_pending"
_NONE = "none"


def _measure(entry: Slot) -> tuple[int, str] | None:
    """The slot file's size and sha256, or None when it holds no regular file, or the file went meanwhile."""
    seen = observe(entry.file)
    if seen.sha256 is None or seen.sha256 == OTHER:
        return None
    try:
        return os.lstat(entry.file).st_size, seen.sha256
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
        blob = site.store.repo.get(commit.tree[path].id)
    except KeyError:
        return False
    return isinstance(blob, pygit2.Blob) and hashlib.sha256(blob.data).hexdigest() == record.start


def _report(site: PlanSite, entry: Slot) -> SlotReport:
    record = entry.record
    measured = _measure(entry)
    equals = None if measured is None else measured[1] == record.start
    return SlotReport.model_validate(
        {
            "plan_id": entry.plan_id,
            "attempt": entry.attempt_id,
            "path": record.path,
            "slot": entry.shown,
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


@dataclass(frozen=True)
class _Found:
    """The plans a call reads, with their slots and kept goals."""

    plans: list[str]
    slots: list[Slot]
    goals: list[KeptGoal]


def _goal_report(site: PlanSite, goal: KeptGoal) -> KeptGoalReport | None:
    """A kept goal's report, or None once its file went, as ``clear`` deleting it meanwhile makes."""
    try:
        size = os.lstat(goal.file).st_size
    except FileNotFoundError:
        return None
    shown = goal.file.relative_to(site.folder).as_posix()
    return KeptGoalReport.model_validate(
        {"plan_id": goal.plan_id, "path": goal.path, "file": shown, "size": size}
    )


def _slots(site: PlanSite, found: _Found) -> RecoveredSlots:
    reports = [_report(site, entry) for entry in found.slots]
    total = sum(report.size.root for report in reports if report.size is not None)
    goals = [report for goal in found.goals if (report := _goal_report(site, goal)) is not None]
    return RecoveredSlots(slots=reports, total_bytes=total, goals_kept=goals)


def list_slots(site: PlanSite) -> RecoveredSlots | Finding:
    """Every slot under ``.benchhand/recovered/``, in plan and attempt order, and every goal name a link install
    kept there. A record whose format this benchhand doesn't read gives ``store.format_unknown``."""
    with fault_hook(pause):  # a fault point crossed while it reads pauses by its name, for the race tests
        found = _read(site, None)
    return found if isinstance(found, Finding) else _slots(site, found)


def _read(site: PlanSite, plan_id: str | None) -> _Found | Finding:
    """The slots and kept goals of the plan ``plan_id``, or of every plan when it is None."""
    plans = plan_ids(site.folder) if plan_id is None else [plan_id]
    if isinstance(plans, Finding):
        return plans
    found = _Found(plans, [], [])
    for plan in plans:
        slots = read_slots(site.folder, plan)
        if isinstance(slots, Finding):
            return slots
        found.slots.extend(slots)
        found.goals.extend(retained_goals(site.folder, plan))
    return found


def clear_slots(site: PlanSite, plan_id: str | None) -> RecoveredSlots | Finding:
    """Delete the slots of the plan ``plan_id``, or of every plan when it is None, with their slot and check records
    and the plan's kept goals, and return what was deleted. Refused with ``write.interrupted`` while a plan is
    interrupted in this worktree, and with ``recovered.write_pending`` while a one-path write a kill left needs a slot
    it would delete."""
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            pending = interrupted(site)
            if pending is not None:
                return pending.model_copy(update={"severity": Severity.error})
            if (needed := _one_path_pending(site, plan_id)) is not None:
                return needed
            found = _read(site, plan_id)
            if isinstance(found, Finding):
                return found
            cleared = _slots(site, found)
            for entry in found.slots:
                _remove(entry)
            for plan in found.plans:
                _remove_plan(site, plan)
            return cleared
    except StorageBusyError as busy:
        return busy.finding()


def _one_path_pending(site: PlanSite, plan_id: str | None) -> Finding | None:
    """``recovered.write_pending`` for the first one-path write whose ``plan.json`` a kill left, among the plans the
    clear targets: the next open rolls it back from its slots, so they stay until then."""
    for plan in pending_paths(site.folder):
        pending_id = plan.parent.name.removeprefix(WRITE_PREFIX)
        targeted = plan_id is None or plan_id == pending_id
        if targeted and os.path.lexists(site.folder / RECOVERED_DIR / pending_id):
            shown = f"{RECOVERED_DIR}/{pending_id}"
            message = (
                f"a write that a kill interrupted is rolled back from the slots in {shown} on the next open, and they "
                "can hold the only copy of its file, so nothing was deleted; open the project, then clear them"
            )
            return Finding(code=WRITE_PENDING, severity=Severity.error, path=shown, message=message)
    return None


def _remove(entry: Slot) -> None:
    """Delete one slot: its file, its folder, then its check record and its slot record."""
    with contextlib.suppress(FileNotFoundError):
        shutil.rmtree(entry.slot_dir)
    for record in (entry.check_path, entry.record_path):
        record.unlink(missing_ok=True)
        for kept in kept_names(record):  # the record's other name, where it was published by a link
            kept.unlink(missing_ok=True)


def _remove_plan(site: PlanSite, plan_id: str) -> None:
    """Remove the plan's ``goal-<ulid>/`` folders, with the goal names kept in them, then the plan's folder once it is
    empty, and sync what held it."""
    for goal_dir in goal_folders(site.folder, plan_id):
        with contextlib.suppress(FileNotFoundError):
            shutil.rmtree(goal_dir)
    recovered = site.folder / RECOVERED_DIR
    with contextlib.suppress(OSError):
        (recovered / plan_id).rmdir()
    if recovered.is_dir():
        sync_folder(recovered)
