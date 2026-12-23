# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list`` and ``clear``: the slots write plans keep under ``.benchhand/recovered/`` (design-v8.7
§5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2].

Benchhand never deletes a slot it moved a user's file to, so cleanup is the user's. :func:`list_slots` reads the slot
records of write plans and one-path writes alike, so it works after the plan, its intent and its ``tmp/`` are gone:
each slot with its path, direction, start, ``start_held_by``, size and record time, whether its bytes equal the
start, and whether it is the only copy of them; and each goal name a link install kept, with the path it is of and
whether that path holds it (``installed``) or not (``staged``). A
slot is the only copy when its bytes differ from start or no commit holds start; equality alone doesn't prove that a
draft or version holds those bytes. The commit ``start_held_by`` names is looked up each time: it holds start only
while it is still in the repository with a blob of start's sha256 at the slot's path, since a draft can be pruned
after its slot was made (design-v8.7 §9). The listing takes no lock, so a slot that ``clear`` deletes while it runs
is listed without its file, or left out once its record or its plan's folder is gone. :func:`clear_slots` deletes one
plan's slots with their records and its kept goals, or every plan's, under the project lock, after every mutator's
admission (:mod:`~benchhand_core.project.admission`), which settles a named save a crash interrupted. It is refused
while a plan is interrupted in this worktree, whose replay reads them, and with ``recovered.write_pending`` while a one-path
write that a kill interrupted still has its ``plan.json``: the next open rolls that write back from its slots, which
can hold the only copy of the file. Both refuse a ``.benchhand/recovered/`` that is a link or not a folder with
``write.path_outside``, so neither reads nor deletes outside the project. ``clear`` holds each plan's folder open,
with no link followed, from the listing of its names to their deletion, and deletes through that descriptor, so a
folder swapped for a link meanwhile sends no deletion elsewhere. A goal folder that holds anything but its one kept
file is ``recovered.goal_skipped``: listed as a warning, and left by ``clear``. So is a slot that holds a folder or
anything else that isn't a regular file, which a checkout put at a path between a write's read and its move and which
the write couldn't put back: it is listed as the only copy, since nothing benchhand hashed holds it, with
``recovered.slot_skipped``, and ``clear`` leaves it and its records for the user to empty."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.recovered_schema import KeptGoalReport, RecoveredSlots, SlotReport
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.admission import admit
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import WRITE_PREFIX, pending_path, pending_paths
from benchhand_core.project.pause import pause
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.slots import (
    OTHER,
    PROJECT,
    Goals,
    KeptGoal,
    Layout,
    PathOutsideError,
    PlanRef,
    Slot,
    contained,
    observe,
    path_outside,
    plan_ids,
    read_goals,
    record_names,
    slots_named,
)
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["CLEAR_TARGET", "SLOT_SKIPPED", "WRITE_PENDING", "Recovered", "clear_slots", "list_slots"]

CLEAR_TARGET = "recovered.target_missing"
SLOT_SKIPPED = "recovered.slot_skipped"
WRITE_PENDING = "recovered.write_pending"
_NONE = "none"


@dataclass(frozen=True)
class Recovered:
    """What ``list`` or ``clear`` reports: the slots and kept goals listed or deleted, and a
    ``recovered.goal_skipped`` warning for each goal folder it skipped."""

    slots: RecoveredSlots
    skipped: list[Finding]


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


def _holds_other(entry: Slot) -> bool:
    """Whether the slot holds a folder or anything else that isn't a regular file."""
    return observe(entry.file).sha256 == OTHER


def _slot_skipped(entry: Slot) -> Finding:
    message = (
        f"{entry.shown} holds a folder or something else that isn't a file, which a checkout put at {entry.record.path} "
        "while a write moved it aside; it can be the only copy of what it holds, so clear leaves it: move out what "
        "you need, then delete it yourself"
    )
    return Finding(code=SLOT_SKIPPED, severity=Severity.warning, path=entry.shown, message=message)


def _report(site: PlanSite, entry: Slot) -> SlotReport:
    record = entry.record
    measured = _measure(entry)
    equals = None if measured is None else measured[1] == record.start
    only = _holds_other(entry) or (measured is not None and (not equals or not _held(site, record)))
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
            "only_copy": only,
        }
    )


def _installed(site: PlanSite, goal: KeptGoal) -> bool:
    """Whether the goal's path holds the kept file itself; with no path known, whether the file has another name."""
    if goal.path is None:
        return goal.links > 1
    try:
        seen = os.lstat(site.folder / goal.path)
    except OSError:
        return False
    return (seen.st_dev, seen.st_ino) == goal.identity


def _goal_report(site: PlanSite, goal: KeptGoal) -> KeptGoalReport:
    return KeptGoalReport.model_validate(
        {
            "plan_id": goal.plan_id,
            "path": goal.path,
            "file": goal.file.relative_to(site.folder).as_posix(),
            "size": goal.size,
            "state": "installed" if _installed(site, goal) else "staged",
        }
    )


@dataclass
class _Found:
    """What a pass over the plans read: each slot's and kept goal's report, and each goal folder it skipped."""

    slots: list[SlotReport] = field(default_factory=list)
    goals: list[KeptGoalReport] = field(default_factory=list)
    skipped: list[Finding] = field(default_factory=list)

    def recovered(self) -> Recovered:
        total = sum(report.size.root for report in self.slots if report.size is not None)
        return Recovered(
            RecoveredSlots(slots=self.slots, total_bytes=total, goals_kept=self.goals), self.skipped
        )


def list_slots(site: PlanSite, layout: Layout = PROJECT) -> Recovered | Finding:
    """Every slot under the recovered folder, in plan and attempt order, and every goal name a link install kept
    there. A record whose format this benchhand doesn't read gives ``store.format_unknown``."""
    with fault_hook(pause):  # a fault point crossed while it reads pauses by its name, for the race tests
        found = _pass(site, None, layout, remove=False)
    return found if isinstance(found, Finding) else found.recovered()


def _pass(site: PlanSite, plan_id: str | None, layout: Layout, *, remove: bool) -> _Found | Finding:
    """Read the slots and kept goals of the plan ``plan_id``, or of every plan when it is None, each plan's through
    its folder's descriptor, and with ``remove`` delete them through it, before it is closed."""
    plans = plan_ids(site.folder, layout) if plan_id is None else [plan_id]
    if isinstance(plans, Finding):
        return plans
    found = _Found()
    for each in plans:
        plan = PlanRef(each, layout)
        try:
            with contained(site.folder, plan.parts, layout.recovered) as plan_fd:
                if plan_fd is None:
                    continue
                read = _read_plan(site, plan, plan_fd, found)
                if isinstance(read, Finding):
                    return read
                if remove:
                    _remove(plan_fd, *read)
        except PathOutsideError:
            return path_outside(layout.recovered)
        if remove:
            _remove_plan_folder(site, plan)
    return found


def _read_plan(
    site: PlanSite, plan: PlanRef, plan_fd: int, found: _Found
) -> tuple[list[str], list[Slot], Goals] | Finding:
    """One plan's names, the slots ``clear`` deletes, and its goals, read from its folder's descriptor, the reports of
    every slot and goal added to ``found``: a slot that holds anything but a regular file is reported, skipped with
    ``recovered.slot_skipped``, and left."""
    names = os.listdir(plan_fd)
    slots = slots_named(site.folder, plan, names)
    if isinstance(slots, Finding):
        return slots
    known = [slot.record.path for slot in slots]
    if (pending := pending_path(site.folder, plan.plan_id, plan.layout)) is not None:
        known.append(pending)
    goals = read_goals(site.folder, plan, plan_fd, names, known)
    other = [entry for entry in slots if _holds_other(entry)]
    found.slots.extend(_report(site, entry) for entry in slots)
    found.goals.extend(_goal_report(site, goal) for goal in goals.kept)
    found.skipped.extend(goals.skipped)
    found.skipped.extend(_slot_skipped(entry) for entry in other)
    return names, [entry for entry in slots if entry not in other], goals


def clear_slots(site: PlanSite, plan_id: str | None, layout: Layout = PROJECT) -> Recovered | Finding:
    """Delete the slots of the plan ``plan_id``, or of every plan when it is None, with their slot and check records
    and the plan's kept goals, and return what was deleted. Refused with ``write.interrupted`` while a plan is
    interrupted in this worktree, and with ``recovered.write_pending`` while a one-path write a kill left needs a slot
    it would delete. Every record is read before anything is deleted, so one it can't read deletes nothing."""
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            admitted = admit(site)
            if isinstance(admitted, Finding):
                return admitted
            if (needed := _one_path_pending(site, plan_id, layout)) is not None:
                return needed
            with fault_hook(_quiet):  # the fault points a test acts at are those of the pass that deletes
                read = _pass(site, plan_id, layout, remove=False)
            if isinstance(read, Finding):
                return read
            cleared = _pass(site, plan_id, layout, remove=True)
            return cleared if isinstance(cleared, Finding) else cleared.recovered()
    except StorageBusyError as busy:
        return busy.finding()


def _quiet(point: str) -> None:
    del point


def _one_path_pending(site: PlanSite, plan_id: str | None, layout: Layout) -> Finding | None:
    """``recovered.write_pending`` for the first one-path write whose ``plan.json`` a kill left, among the plans the
    clear targets: the next open rolls it back from its slots, so they stay until then."""
    for plan in pending_paths(site.folder, layout):
        pending_id = plan.parent.name.removeprefix(WRITE_PREFIX)
        targeted = plan_id is None or plan_id == pending_id
        if targeted and os.path.lexists(site.folder / layout.recovered / pending_id):
            shown = f"{layout.recovered}/{pending_id}"
            message = (
                f"a write that a kill interrupted is rolled back from the slots in {shown} on the next open, and they "
                "can hold the only copy of its file, so nothing was deleted; open the project, then clear them"
            )
            return Finding(code=WRITE_PENDING, severity=Severity.error, path=shown, message=message)
    return None


def _remove(plan_fd: int, names: list[str], slots: list[Slot], goals: Goals) -> None:
    """Delete through the plan's folder ``plan_fd`` each slot, its folder then its check record and its slot
    record, and each kept goal's folder and each empty one; a goal folder it skipped stays."""
    for entry in slots:
        _remove_folder(plan_fd, entry.attempt_id)
        for name in record_names(entry.attempt_id, names):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=plan_fd)
    for name in [*(goal.name for goal in goals.kept), *goals.empty]:
        _remove_folder(plan_fd, name)
    sync_fd(plan_fd)


def _remove_folder(plan_fd: int, name: str) -> None:
    """Delete the folder ``name`` in ``plan_fd`` and what it holds, following no link; anything else there stays."""
    try:
        if not stat.S_ISDIR(os.stat(name, dir_fd=plan_fd, follow_symlinks=False).st_mode):
            return
        shutil.rmtree(name, dir_fd=plan_fd)
    except FileNotFoundError:
        pass


def _remove_plan_folder(site: PlanSite, plan: PlanRef) -> None:
    """Remove the plan's folder once it is empty, through the recovered folder's descriptor, and sync that."""
    with contained(site.folder, plan.layout.recovered_parts, plan.layout.recovered) as recovered_fd:
        if recovered_fd is None:
            return
        with contextlib.suppress(OSError):
            os.rmdir(plan.plan_id, dir_fd=recovered_fd)
        sync_fd(recovered_fd)
