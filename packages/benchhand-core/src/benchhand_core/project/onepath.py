# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one-path write and its recovery (design-v8.7 §5, One-path writes; bead bhn-gp6tx.3) [V7-1, FI-1, C-17].

A one-path write replaces one file that the user can have open in an editor, such as ``benchhand.toml``. It takes
the sha256 of the bytes the caller read (start, or absent for a file it creates) and the new bytes (goal), and runs
under the project's store lock, which its caller holds:

1. Write ``plan.json`` (the ``store/one-path-plan`` contract) and the goal's bytes into a new
   ``.benchhand/tmp/write-<ulid>/``, and sync them.
2. Classify by the bytes X at the path: X = goal succeeds at once, as a retry whose edit already landed does, once
   the path's folder is synced, since that edit's write may have failed before its own sync; X other
   than start is ``write.conflict``, and nothing moves; X = start, or nothing at the path, displaces the file into a
   slot (:mod:`~benchhand_core.project.slots`), checks it, and installs the goal by
   :func:`~benchhand_core.storage.atomic.rename_new_at`, the no-replace rename, which never replaces a name an
   editor recreated and leaves the installed file no second name in ``tmp/``. The walk to the path's folder syncs each
   folder that holds the next, the project folder first, so a folder an earlier write made and whose sync failed is
   on disk before the goal goes into it. The goal takes the permission bits of
   the file it replaces, read from the displaced file, so a mode an editor set after the plan was written stays. A
   displaced entry that isn't a regular file is put back, never replaced, and a goal that can't be moved to the path
   (``EXDEV``) has the displaced file linked back first. A caller's ``recheck`` runs after the classification and
   before the displacement, so a change it finds elsewhere, such as a rule list that a bundle is compiled from,
   refuses the write with nothing moved. A write that replaces a file that exists (``existing``) and finds nothing
   at the path, at the classification or by the displacement's rename, is ``missing``: it creates no file. Nor
   does it make a folder of the path that is gone by the install: the displaced bytes stay in their slot, and the
   write is ``missing`` with ``write.not_restored`` naming the slot. The plan records ``existing``, so no put-back of
   it, on the next open included, makes such a folder either.
3. Complete: the slot stays where it is. A slot whose bytes differ from start means an editor wrote through a
   descriptor it opened before the write, and the reply names it as ``write.recovered``. Then the
   ``tmp/write-<ulid>/`` folder is removed: a goal file still in it was never installed. A write that installed its
   goal removes the goal file before ``plan.json``, so a kill between the two leaves a plan the next open finishes;
   one that didn't, a refusal, removes ``plan.json`` first, so no kill leaves a plan whose goal file is gone, which
   would read as installed.

Every step works through folder descriptors, each folder opened from the one above it with no link followed
(:func:`~benchhand_core.project.slots.contained`): the staging in ``.benchhand/tmp/``, the reads of the path, the
displacement, the install and the rollback. A folder on the way that is a link or not a folder, perhaps swapped in
after an earlier step looked, is ``write.path_outside``, and nothing is written through it: a file already displaced
stays in its slot, and the plan stays for the next open, which puts it back once the folder is a real one again.

``limit`` bounds every read of the write, the slot's check and the completion's included, and the plan records it,
so the next open's recovery reads no further: a file past it is never start or goal, and a displaced one past it is
linked back as any other mismatch.

A system or file system without a no-replace rename installs the goal with ``link()``, which never replaces a name
either. The goal's staged name is first moved to ``recovered/<plan-ulid>/kept-<ulid>/<path>``, so the installed file
never has a name that benchhand removes, and the reply names it as ``write.goal_kept``. Once the goal is installed,
by either, an ``installed`` marker is created in ``tmp/write-<ulid>/``, synced, before the reply. A link that fails
gives the goal its staged name back first, so a staged goal always means that nothing was installed; a goal that
can't be staged again keeps its kept name.

:func:`recover_one_path_writes` runs on open, under the same lock, for each ``plan.json`` that a kill left. The
caller never got a reply, so an incomplete edit is rolled back: a displaced file is linked back to an empty path and
its slot keeps its name. Only a plan whose goal is still staged is known not to be installed, so only its path is
filled again. A plan with the ``installed`` marker, or whose goal the rename moved (no staged goal and no kept one),
finished its install, so a path found empty was emptied after it, as by the user's deletion or a move, and stays
empty. A plan whose goal has only its kept name was killed around the link of a link install: a kept file with a
second name was linked, as the link gives it and a move keeps it, so the install finished; otherwise whether the link
happened and the user deleted the file since can't be told, the path stays empty too, and ``write.not_restored``
names the slot that keeps the bytes it held. A plan whose install finished, or whose path holds its goal, gets its
caller's ``installed`` step, such as a decision's result [C-17], and so does a path whose folder is gone, which a
write of an ``existing`` file doesn't make again. A plan whose install can't be told, and whose path doesn't hold its
goal, gets its caller's ``undetermined`` step instead, such as a decision's record that keeps its ``op_id`` from
running again. No other plan gets either, and a plan that holds a decision's reply is left for a recovery that has
both steps. A slot whose record names another path or start than its plan is ``write.record_invalid``, and nothing
moves. Each folder the rollback relies on is synced
before the plan goes. No step deletes a slot, a slot record or a kept goal [V7-1, FI-1]."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.one_path_plan_schema import OnePathPlan
from benchhand_contracts.models.store.result_schema import AdvanceReply, DecisionReply, ExplorationReply
from benchhand_contracts.models.store.slot_check_schema import PutBack
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.plan_records import PLAN_TOO_LARGE
from benchhand_core.project.slots import (
    PATH_OUTSIDE,
    PROJECT,
    RECORD_CAP,
    KeptGoal,
    Layout,
    Observed,
    PathOutsideError,
    PlanRef,
    Slot,
    check,
    contained,
    cross_device,
    discard_goal,
    displace,
    is_regular,
    observe,
    observe_below,
    path_outside,
    put_back_other,
    read_record,
    read_slots,
    record_invalid,
    remove_unfilled,
    retained_goal,
    retained_goals,
    sync_nearest,
)
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.storage.atomic import kept_names, rename_new_at, sync_fd, sync_folder

__all__ = [
    "ABSENT",
    "CONFLICT",
    "GOAL_KEPT",
    "NOT_RESTORED",
    "RECOVERED",
    "WRITE_PREFIX",
    "Completion",
    "OnePathResult",
    "OnePathWrite",
    "Settlement",
    "TooManyEntries",
    "pending_path",
    "pending_paths",
    "pending_reply",
    "plan_too_large",
    "recover_one_path_writes",
    "sha256_of",
    "write_one_path",
]

CONFLICT = "write.conflict"
RECOVERED = "write.recovered"
GOAL_KEPT = "write.goal_kept"
NOT_RESTORED = "write.not_restored"
UNREADABLE = "record.unreadable"
ABSENT = "absent"
WRITE_PREFIX = "write-"
PLAN_NAME = "plan.json"
GOAL_NAME = "goal"
INSTALLED_NAME = "installed"
PLAN_FORMAT = "benchhand.plan/1"
PLAN_SCHEMA = contract_id("store/one-path-plan.schema.json")
_NEW_FILE_MODE = 0o644  # a file the write creates, narrowed by the umask (design-v8.7 §5, Write plans)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC


@dataclass(frozen=True)
class OnePathWrite:
    """One write: ``path`` relative to the project folder, the sha256 of the bytes the caller read there or None
    for a file the write creates, the new bytes, the call's ``op_id``, and an id the write allocated [C-17].

    ``limit`` bounds each read of the path and of its slot: a file past it is ``write.conflict``, as bytes other
    than start are. ``recheck`` runs under the lock once the path is classified as start or absent, before anything
    moves: a finding it returns refuses the write, and nothing at the path is touched. ``existing`` says the write
    replaces a file that exists: nothing at the path, when it is classified or when the displacement's rename
    finds it gone, refuses the write as ``missing``, and no file is created. ``finish`` runs once the path holds the
    goal, with the plan's id, before ``plan.json`` goes, such as to store the call's result [C-17]: a finding it
    returns keeps the plan, so the next open's recovery finishes it (:data:`Completion`). ``reply`` is a decision,
    exploration or ``flow.advance`` write's reply, kept in ``plan.json`` for that recovery [C-17]. ``landed`` False
    refuses a path found holding the goal already as ``write.conflict``, for a caller whose reply only its own
    install earns, such as ``flow.advance``'s, since an editor's save of the same bytes gives that too (PR #1867
    review r1)."""

    path: str
    start: str | None
    goal: bytes
    op_id: str | None = None
    allocated: str | None = None
    limit: int | None = None
    recheck: Callable[[], Finding | None] | None = None
    existing: bool = False
    finish: Callable[[str], Finding | None] | None = None
    reply: DecisionReply | ExplorationReply | AdvanceReply | None = None
    landed: bool = True


@dataclass(frozen=True)
class OnePathResult:
    """What a write did: ``written`` when the path holds the goal, installed now or found there; ``findings`` holds
    a refusal (``write.conflict``, ``write.cross_device``, ``write.path_outside``) or the ``write.recovered``
    warnings of its slots. ``missing`` is a write of an ``existing`` file that found nothing at the path: nothing
    was written, and the caller names the refusal. ``displaced`` says this write moved a file aside and installed
    over it, so its bytes are in a slot; a path found holding the goal already displaced nothing."""

    written: bool
    findings: tuple[Finding, ...] = ()
    missing: bool = False
    plan_id: str | None = None
    displaced: bool = False


@dataclass(frozen=True)
class Settlement:
    """How a recovery found a killed write's install, for the caller's :data:`Completion`. ``installed`` is true when
    the write's own records prove that it installed its goal: its ``installed`` marker, its staged goal renamed away
    with no kept name left, or a kept goal the link to the path gave a second name; no editor's save gives any of
    them. ``holds_goal`` is true when the path holds the goal's bytes now, which an editor's save of the same bytes
    gives as well, so it proves nothing about who wrote them. ``kept``, for a write whose install can't be told (a
    kill around the link of a link install, after which the path was saved over or removed), names the files,
    relative to the folder, that keep its bytes, sorted: its goal's kept names and its slots; None otherwise."""

    installed: bool
    holds_goal: bool
    kept: tuple[str, ...] | None = None


Completion = Callable[[str, OnePathPlan, Settlement], Finding | None]
"""What a recovery runs for each plan it settles, before the plan goes: given the plan's id, the plan and how its
install was found, it can finish what the write's caller had left to do, such as a decision's result [C-17], or keep
what the caller would otherwise do again from happening, such as a decision create giving a second number. A finding
stops the recovery with the plan kept."""


def sha256_of(data: bytes) -> str:
    """The sha256 of ``data``, in lowercase hex, as a write's start and goal name bytes."""
    return hashlib.sha256(data).hexdigest()


def write_one_path(folder: Path, write: OnePathWrite, layout: Layout = PROJECT) -> OnePathResult:
    """Replace ``write.path`` in the project folder ``folder`` with ``write.goal``, from the bytes whose sha256 is
    ``write.start``. The caller holds the project's store lock, or the library lock for the machine library, whose
    ``folder`` and ``layout`` are those of :data:`~benchhand_core.project.slots.LIBRARY`. An error raised partway
    leaves ``plan.json``, so the next open finishes or rolls back the write. A ``plan.json`` past the cap the next
    open reads, as a long ``reply`` can make it, is ``write.plan_too_large`` before anything is written, so no write
    starts that a kill would leave unrecoverable (:func:`plan_too_large`)."""
    plan_id = new_ulid()
    plan = _plan(write)
    data = _plan_bytes(plan)
    if len(data) > RECORD_CAP:
        return OnePathResult(False, (_plan_too_large(len(data)),))
    staged = _Staged(folder, layout, plan_id)
    try:
        _write_plan(staged, data, write.goal)
    except PathOutsideError:
        return OnePathResult(False, (path_outside(layout.tmp),))
    fault_point("plan.synced")
    result, done = _apply(staged, plan, write)
    result = replace(result, plan_id=plan_id)
    if not done:  # a displaced entry stays in its slot, and the next open settles it from the plan
        return result
    if result.written and write.finish is not None and (refused := write.finish(plan_id)) is not None:
        return replace(result, written=False, findings=(refused,))  # the plan stays for the next open
    _finish(staged.tmp, installed=result.written)
    return result


@dataclass(frozen=True)
class _Staged:
    """Where a write keeps its plan: ``tmp/write-<plan_id>/`` of ``layout`` in the folder ``folder``, and the plan's
    folder of slots."""

    folder: Path
    layout: Layout
    plan_id: str

    @property
    def parts(self) -> tuple[str, ...]:
        """``tmp/write-<plan_id>/`` below the folder, as :func:`~benchhand_core.project.slots.contained` opens it."""
        return (*PurePosixPath(self.layout.tmp).parts, f"{WRITE_PREFIX}{self.plan_id}")

    @property
    def tmp(self) -> Path:
        return self.folder.joinpath(*self.parts)

    @property
    def ref(self) -> PlanRef:
        return PlanRef(self.plan_id, self.layout)


def _plan(write: OnePathWrite) -> OnePathPlan:
    return OnePathPlan(
        format=PLAN_FORMAT,
        kind="single",
        path=write.path,
        start=write.start or ABSENT,
        goal=sha256_of(write.goal),
        op_id=write.op_id or new_ulid(),
        allocated=write.allocated,
        limit=write.limit,
        existing=True if write.existing else None,
        reply=write.reply,
    )


def _plan_bytes(plan: OnePathPlan) -> bytes:
    return canonical_json(plan.model_dump(mode="json", by_alias=True, exclude_none=True))


def plan_too_large(write: OnePathWrite) -> Finding | None:
    """``write.plan_too_large`` for a write whose ``plan.json`` would be past the cap the next open reads, the check
    :func:`write_one_path` makes first, so a caller can refuse before it writes anything of its own; None when it
    fits."""
    size = len(_plan_bytes(_plan(write)))
    return _plan_too_large(size) if size > RECORD_CAP else None


def _plan_too_large(size: int) -> Finding:
    message = (
        f"the write's plan.json would be {size} bytes, more than the {RECORD_CAP} the next open reads back to "
        "recover it, so nothing was written; give the call a shorter reply"
    )
    return Finding(code=PLAN_TOO_LARGE, severity=Severity.error, subject="project", message=message)


def _write_plan(staged: _Staged, plan: bytes, goal: bytes) -> None:
    """Step 1: the goal's bytes, then ``plan.json``, each synced, in a new folder opened with no link followed:
    ``PathOutsideError`` when a folder on the way to it is a link or not a folder, and nothing is written."""
    with contained(staged.folder, staged.parts, staged.layout.tmp, create=True) as fd:
        assert fd is not None  # each missing folder was made
        _create_at(fd, GOAL_NAME, goal)
        _publish_at(fd, PLAN_NAME, plan)
        sync_fd(fd)


def _create_at(folder_fd: int, name: str, data: bytes) -> None:
    """Create ``name`` in the open folder ``folder_fd`` holding ``data``, synced; a new file's mode."""
    fd = os.open(name, _CREATE, _NEW_FILE_MODE, dir_fd=folder_fd)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        sync_fd(fd)
    finally:
        os.close(fd)


def _publish_at(folder_fd: int, name: str, data: bytes) -> None:
    """Create ``name`` in benchhand's own open folder ``folder_fd`` whole: a temporary name, synced, then moved to
    ``name`` by the no-replace rename, or linked where there is none, so a kill never leaves it half written."""
    temporary = f".{name}.{new_ulid()}.tmp"
    try:
        _create_at(folder_fd, temporary, data)
        if not rename_new_at(folder_fd, temporary, folder_fd, name):
            os.link(temporary, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd, follow_symlinks=False)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=folder_fd)


def _apply(staged: _Staged, plan: OnePathPlan, write: OnePathWrite) -> tuple[OnePathResult, bool]:
    """Steps 2 and 3: classify, displace, check, install and complete. The flag says whether the write is done, so
    its ``tmp/write-<ulid>/`` goes; it is False only while a displaced entry the path held can't be put back, or a
    file it displaced stays in its slot behind a folder that became a link."""
    seen = _observed_start(staged.folder, plan.path, write.limit)
    if isinstance(seen, OnePathResult):
        return seen, True
    if (settled := _classified(plan, write, seen)) is not None:
        return (_landed(staged.folder, plan.path) if settled.written else settled), True
    fault_point("classified")
    if write.recheck is not None and (changed := write.recheck()) is not None:
        return OnePathResult(False, (changed,)), True
    slots: tuple[Slot, ...] = ()
    if seen.sha256 is not None:
        displaced = _displace(staged.folder, plan, staged.ref, seen)
        if isinstance(displaced, tuple):
            return displaced
        if displaced is None and write.existing:
            return OnePathResult(False, missing=True), True
        slots = () if displaced is None else (displaced,)
    try:
        return _check_and_install(staged, plan, slots)
    except PathOutsideError:
        return OnePathResult(False, (_outside_after(plan.path, slots),)), not slots


def _observed_start(folder: Path, path: str, limit: int | None) -> Observed | OnePathResult:
    """Step 2's read of what ``path`` holds, or the refusal that leaves it as it is: ``write.path_outside`` for a
    folder on the way that is a link or not a folder, and ``record.unreadable`` for the path, or a folder on the way,
    that the system won't search or read."""
    try:
        return observe_below(folder, path, limit)
    except PathOutsideError:
        return OnePathResult(False, (path_outside(path),))
    except OSError as failed:
        return OnePathResult(False, (_unreadable(path, failed),))


def _unreadable(path: str, failed: OSError) -> Finding:
    """``record.unreadable`` for the path whose bytes the classification can't read: nothing moved."""
    reason = failed.strerror or type(failed).__name__
    message = (
        f"{path} can't be read: {reason}, so whether it still holds start isn't known and nothing was written; "
        "make it readable again, then retry"
    )
    return Finding(code=UNREADABLE, severity=Severity.error, path=path, message=message)


def _landed(folder: Path, path: str) -> OnePathResult:
    """The path holds the goal already: an earlier write may have put it there and failed before its folder sync,
    so the path's folder is synced before this write's plan goes and the reply says the edit landed."""
    try:
        sync_nearest(folder, path)
    except PathOutsideError:
        return OnePathResult(False, (path_outside(path),))
    return OnePathResult(True)


def _classified(plan: OnePathPlan, write: OnePathWrite, seen: Observed) -> OnePathResult | None:
    """Step 2's outcome when it is decided by what the path holds: the goal already, other bytes, or, for a write of
    an ``existing`` file, nothing; None when the path holds start or is empty for a write that may create it."""
    if seen.sha256 == plan.goal:
        return OnePathResult(True) if write.landed else OnePathResult(False, (conflict(plan.path, ()),))
    if seen.sha256 is not None and seen.sha256 != plan.start:
        return OnePathResult(False, (conflict(plan.path, ()),))
    if seen.sha256 is None and write.existing:
        return OnePathResult(False, missing=True)
    return None


def _check_and_install(
    staged: _Staged, plan: OnePathPlan, slots: tuple[Slot, ...]
) -> tuple[OnePathResult, bool]:
    """Check the displaced file and install the goal. A write of an ``existing`` file makes no folder of the path
    that is gone, so the displaced bytes stay in their slot, and the write is ``missing``."""
    create = not plan.existing
    if slots and not _checked_equal(slots[0], plan.limit, create=create):
        return OnePathResult(False, (conflict(plan.path, slots),)), True
    installed = _install(staged, plan.path, slots, create=create)
    if installed is None:
        return OnePathResult(False, (not_restored(plan.path, slots[-1], live=True),), missing=True), True
    if isinstance(installed, Finding):
        return OnePathResult(False, (installed,)), True
    fault_point("installed")
    return OnePathResult(
        True, (*installed, *_recovered(slots, limit=plan.limit)), displaced=bool(slots)
    ), True


def not_restored(path: str, slot: Slot, *, live: bool = False, unknown: bool = False) -> Finding:
    """``write.not_restored``: ``path`` is empty, and the bytes it held stay in ``slot``. ``live`` for a write of an
    existing file whose folder went before the install; otherwise the next open's, ``unknown`` when a kill came
    around a link install, so whether the goal was installed and deleted since can't be told."""
    if live:
        why = f"a folder of {path} was removed while benchhand replaced it, so the edit wasn't installed and"
    elif unknown:
        why = (
            f"a kill interrupted a write of {path} as it linked the new file there, so whether the user deleted the "
            "file since can't be told, and"
        )
    else:
        why = f"a folder of {path} was removed after a kill interrupted a write of it, so"
    message = f"{why} benchhand left {path} empty rather than make it again; the bytes it held are kept in {slot.shown}"
    return Finding(code=NOT_RESTORED, severity=Severity.warning, path=path, message=message)


def _outside_after(path: str, slots: Sequence[Slot]) -> Finding:
    """``write.path_outside`` once the path's folder, or ``tmp/``, became a link or not a folder after the
    classification: a file the write displaced stays in its slot, and the next open puts it back."""
    if not slots:
        return path_outside(path)
    message = (
        f"a folder on the way to {path}, or .benchhand/tmp/, became a link or not a folder while benchhand replaced "
        f"it, so nothing was written there; the bytes it held are kept in {', '.join(slot.shown for slot in slots)}, "
        "and the next open puts them back once the folder is a real one again"
    )
    return Finding(code=PATH_OUTSIDE, severity=Severity.error, path=path, message=message)


def _displace(
    folder: Path, plan: OnePathPlan, ref: PlanRef, seen: Observed
) -> Slot | None | tuple[OnePathResult, bool]:
    """Move the start the path holds into a slot: the slot, None when the path was empty by the rename, or the
    write's result when the move refused or found something other than a regular file."""
    assert seen.mode is not None  # a regular file was hashed
    displaced = displace(folder, plan.path, ref, start=plan.start, start_mode=seen.mode)
    if isinstance(displaced, Finding):
        return OnePathResult(False, (displaced,)), True
    if displaced is not None and not is_regular(displaced.file):
        return _displaced_other(displaced, create=not plan.existing)
    return displaced


def _displaced_other(slot: Slot, *, create: bool) -> tuple[OnePathResult, bool]:
    """The rename moved something other than a regular file into the slot, such as a folder a checkout put at the
    path after the classification: it is put back and the write is ``write.conflict``. While the path is taken, or
    its folder is gone and ``create`` is off, it stays in its slot, which the refusal names, and the plan stays for
    the next open."""
    path = slot.record.path
    if not put_back_other(slot, create=create):
        return OnePathResult(False, (conflict(path, (slot,)),)), False
    if os.path.lexists(slot.file):
        return OnePathResult(False, (conflict(path, (slot,)),)), True
    remove_unfilled(slot, empty_folder=True)
    return OnePathResult(False, (conflict(path, ()),)), True


def _checked_equal(slot: Slot, limit: int | None, *, create: bool) -> bool:
    checked = check(slot, limit, create=create)
    return checked is not None and checked.equals_start


def _install(
    staged: _Staged, path: str, slots: Sequence[Slot], *, create: bool
) -> Finding | list[Finding] | None:
    """Move the goal's file to ``path`` by the no-replace rename, or by :func:`_link_install` where there is none,
    each through the folders' descriptors, at the permission bits of the file it replaces; then the ``installed``
    marker. ``write.conflict`` when an editor created the name meanwhile, which keeps it, and ``write.cross_device``
    when the path is on another file system than ``.benchhand/tmp/``. Returns the refusal, or the install's
    findings; None, with nothing installed, when a folder of the path is gone and ``create`` is off.
    ``PathOutsideError`` when a folder on the way is a link or not a folder, and nothing is installed."""
    folder = staged.folder
    parts = PurePosixPath(path).parts
    with (
        contained(folder, parts[:-1], path, create=create, sync_above=True) as target_fd,
        contained(folder, staged.parts, path) as tmp_fd,
    ):
        if target_fd is None:
            return None
        if tmp_fd is None:
            raise FileNotFoundError(errno.ENOENT, "the write's folder in .benchhand/tmp/ is gone", path)
        if slots:
            _take_mode(folder, slots[0], tmp_fd)
        try:
            found = _move_goal(staged, tmp_fd, target_fd, path)
        except FileExistsError:
            return conflict(path, slots)
        except OSError as failed:
            if failed.errno != errno.EXDEV:
                raise
            return _undo_displacement(folder, target_fd, path, slots)
        _create_at(tmp_fd, INSTALLED_NAME, b"")
        sync_fd(tmp_fd)
    return found


def _move_goal(staged: _Staged, tmp_fd: int, target_fd: int, path: str) -> list[Finding]:
    name = PurePosixPath(path).name
    if not rename_new_at(tmp_fd, GOAL_NAME, target_fd, name):
        return _link_install(staged, tmp_fd, target_fd, path)
    fault_point("goal.renamed")
    sync_fd(target_fd)
    sync_fd(tmp_fd)
    return []


def _take_mode(folder: Path, slot: Slot, tmp_fd: int) -> None:
    """Give the staged goal the permission bits of the file ``slot`` displaced, as it is in the slot now."""
    with contained(folder, slot.parts, slot.record.path) as slot_fd:
        if slot_fd is None:
            return
        try:
            mode = os.stat(
                PurePosixPath(slot.record.path).name, dir_fd=slot_fd, follow_symlinks=False
            ).st_mode
        except FileNotFoundError:
            return
    fd = os.open(GOAL_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=tmp_fd)
    try:
        os.fchmod(fd, stat.S_IMODE(mode))
        sync_fd(fd)
    finally:
        os.close(fd)


def _link_install(staged: _Staged, tmp_fd: int, target_fd: int, path: str) -> list[Finding]:
    """No no-replace rename: move the goal's staged name to a new ``kept-<ulid>/<path>`` beside the plan's slots, a
    name nothing unlinks, then ``link()`` it to ``path``, which never replaces a name either. The installed file then
    keeps a name that an editor's later writes stay in, and ``write.goal_kept`` names it. A link that fails gives the
    goal its staged name back, so the next open knows nothing was installed, and the kept name, never installed,
    goes with its folders."""
    folder = staged.folder
    kept = retained_goal(folder, staged.ref, path)
    kept_parts = kept.relative_to(folder).parts
    with contained(folder, kept_parts[:-1], path) as kept_fd:
        assert kept_fd is not None  # retained_goal made it
        name = kept_parts[-1]
        try:
            os.link(GOAL_NAME, name, src_dir_fd=tmp_fd, dst_dir_fd=kept_fd, follow_symlinks=False)
            os.unlink(GOAL_NAME, dir_fd=tmp_fd)  # never installed: its only other name is the kept one
            sync_fd(kept_fd)
            sync_fd(tmp_fd)
            fault_point("goal.retired")
            os.link(name, name, src_dir_fd=kept_fd, dst_dir_fd=target_fd, follow_symlinks=False)
            fault_point("goal.linked")
        except OSError:
            if _restage(kept_fd, name, tmp_fd):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=kept_fd)
                sync_folder(discard_goal(kept, path))
            raise
    sync_fd(target_fd)
    return [goal_kept(folder, path, kept)]


def _restage(kept_fd: int, name: str, tmp_fd: int) -> bool:
    """Give the goal whose link failed its staged name again, synced, before its kept name goes: a staged goal is
    how the next open knows that nothing was installed. Whether the goal has its staged name now: a link that fails
    keeps the kept name, the next open's evidence, as after a kill here."""
    if _staged_at(tmp_fd):
        return True
    try:
        os.link(name, GOAL_NAME, src_dir_fd=kept_fd, dst_dir_fd=tmp_fd, follow_symlinks=False)
    except OSError:
        return False
    sync_fd(tmp_fd)
    return True


def _staged_at(tmp_fd: int) -> bool:
    try:
        os.stat(GOAL_NAME, dir_fd=tmp_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def goal_kept(folder: Path, path: str | None, kept: Path) -> Finding:
    """``write.goal_kept``: the second name, ``kept``, that a link install gave the goal's file of ``path``, None
    when no record names it any more. The wording holds whether or not the link to ``path`` was made, since a replay
    after a kill doesn't know."""
    shown = kept.relative_to(folder).as_posix()
    of = "a file" if path is None else path
    target = "the file it wrote" if path is None else path
    message = (
        f"this file system has no no-replace rename, so a write of {of} kept its new file under a second name, "
        f"{shown}, which benchhand never removes; when {target} is that file, an editor's later writes to it land "
        "there too"
    )
    return Finding(code=GOAL_KEPT, severity=Severity.info, path=shown, message=message)


def _undo_displacement(folder: Path, target_fd: int, path: str, slots: Sequence[Slot]) -> Finding:
    """The goal can't be linked to the path, whose folder is open as ``target_fd``, as when ``.benchhand/tmp/`` is on
    another file system than the path but ``.benchhand/recovered/`` isn't: link the displaced file back, which never
    replaces a save an editor made meanwhile, and refuse with ``write.cross_device``. An error raised here leaves the
    plan, which the next open rolls back."""
    name = PurePosixPath(path).name
    for slot in slots:
        with contained(folder, slot.parts, path) as slot_fd:
            if slot_fd is None:
                continue
            try:
                os.link(name, name, src_dir_fd=slot_fd, dst_dir_fd=target_fd, follow_symlinks=False)
            except FileExistsError:
                return conflict(path, slots)
        sync_fd(target_fd)
    return cross_device(path)


def _recovered(
    slots: Sequence[Slot], severity: Severity = Severity.warning, *, limit: int | None = None
) -> list[Finding]:
    """``write.recovered`` for each slot whose bytes now differ from its start, read no further than ``limit``: an
    editor wrote into it through a descriptor it opened before the write."""
    found: list[Finding] = []
    for slot in slots:
        if observe(slot.file, limit).sha256 != slot.record.start:
            message = (
                f"an editor wrote to {slot.record.path} through a file it held open while benchhand replaced it; "
                f"those bytes are kept in {slot.shown}"
            )
            found.append(Finding(code=RECOVERED, severity=severity, path=slot.shown, message=message))
    return found


def conflict(path: str, slots: Sequence[Slot], severity: Severity = Severity.error) -> Finding:
    """``write.conflict`` on ``path``, naming the slots that hold other bytes of it."""
    kept = "" if not slots else f"; the other bytes are kept in {', '.join(slot.shown for slot in slots)}"
    message = (
        f"{path} changed since it was read, so benchhand left the bytes there in place{kept}; read it again and "
        "retry the edit"
    )
    return Finding(code=CONFLICT, severity=severity, path=path, message=message)


def _finish(tmp: Path, *, installed: bool) -> None:
    """Remove ``tmp/write-<ulid>/``. A goal file still in it was never installed, since the install moves it away.
    For a write that ``installed`` its goal, the goal file goes first, synced, so a kill before ``plan.json`` goes
    leaves a plan that the next open finishes. For one that didn't, ``plan.json`` goes first, synced, so a kill never
    leaves a plan whose goal file is gone, which would read as installed."""
    if not installed:
        _remove_plan(tmp)
        fault_point("plan.removed")
    (tmp / GOAL_NAME).unlink(missing_ok=True)
    sync_folder(tmp)
    fault_point("goal.removed")
    _remove_plan(tmp)
    (tmp / INSTALLED_NAME).unlink(missing_ok=True)  # once the plan is gone, nothing reads it
    with contextlib.suppress(OSError):  # a name benchhand didn't write keeps the folder; nothing reads it
        tmp.rmdir()
    sync_folder(tmp.parent)


def _remove_plan(tmp: Path) -> None:
    (tmp / PLAN_NAME).unlink(missing_ok=True)
    for kept in kept_names(tmp / PLAN_NAME):  # plan.json's second name, where an older write linked it
        kept.unlink(missing_ok=True)
    sync_folder(tmp)


class TooManyEntries(Exception):
    """The folder a bounded listing reads holds more entries than the bound lets it look at."""

    def __init__(self, most: int) -> None:
        super().__init__(f"more than {most:,} entries")
        self.most = most


def _plan_folders(folder: Path, layout: Layout, most: int | None = None) -> list[str]:
    """The ``write-<ulid>/`` folders in ``folder``'s ``tmp/``, in write order, listed through descriptors opened with
    no link followed: none when ``tmp/`` or ``folder`` is absent, or ``tmp/`` a link or not a folder, since no write
    stages a plan there. With ``most``, a ``tmp/`` of more entries than that raises :class:`TooManyEntries` without
    the rest of it read, so a folder of a million entries is never listed to its end."""
    try:
        with contained(folder, PurePosixPath(layout.tmp).parts, layout.tmp) as fd:
            if fd is None:
                return []
            with os.scandir(fd) as entries:
                names = _bounded(entries, most)
            return sorted(
                name
                for name in names
                if is_ulid(name.removeprefix(WRITE_PREFIX))
                and name.startswith(WRITE_PREFIX)
                and _is_folder_at(fd, name)
            )
    except (PathOutsideError, FileNotFoundError):
        return []


def _bounded(entries: Iterator[os.DirEntry[str]], most: int | None) -> list[str]:
    names: list[str] = []
    for entry in entries:
        if most is not None and len(names) >= most:
            raise TooManyEntries(most)
        names.append(entry.name)
    return names


def _is_folder_at(fd: int, name: str) -> bool:
    try:
        return stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return False


def pending_paths(folder: Path, layout: Layout = PROJECT, most: int | None = None) -> list[Path]:
    """The ``plan.json`` of each one-path write that a kill left in ``folder``, in write order. With ``most``, a
    ``tmp/`` of more entries raises :class:`TooManyEntries`."""
    root = folder / layout.tmp
    return [
        root / name / PLAN_NAME
        for name in _plan_folders(folder, layout, most)
        if os.path.lexists(root / name / PLAN_NAME)
    ]


def pending_path(folder: Path, plan_id: str, layout: Layout = PROJECT) -> str | None:
    """The path that the ``plan.json`` of the one-path write ``plan_id`` names, while a kill left it; None when there
    is none, or it can't be read."""
    if f"{WRITE_PREFIX}{plan_id}" not in _plan_folders(folder, layout):
        return None
    tmp = folder / layout.tmp / f"{WRITE_PREFIX}{plan_id}"
    try:
        plan = read_record(tmp / PLAN_NAME, folder, (PLAN_FORMAT, PLAN_SCHEMA, OnePathPlan))
    except FileNotFoundError:
        return None
    return None if isinstance(plan, Finding) else plan.path


def pending_reply(folder: Path, layout: Layout = PROJECT) -> bool:
    """Whether a one-path write that a kill left in ``folder`` holds a caller's reply, a decision write's, that only a
    recovery under its own project can store, or has a ``plan.json`` that can't be read to tell [C-17]."""
    root = folder / layout.tmp
    for name in _plan_folders(folder, layout):
        try:
            plan = read_record(root / name / PLAN_NAME, folder, (PLAN_FORMAT, PLAN_SCHEMA, OnePathPlan))
        except FileNotFoundError:  # a kill came before it was written
            continue
        if isinstance(plan, Finding) or plan.reply is not None:
            return True
    return False


def recover_one_path_writes(
    folder: Path, layout: Layout = PROJECT, completion: Completion | None = None
) -> list[Finding] | Finding:
    """Recover each one-path write that a kill left in the project folder ``folder``, under the store lock that the
    caller holds: roll back an incomplete edit, keep every slot, and remove its ``tmp/write-<ulid>/``. Returns the
    open's warnings (``write.conflict`` where an editor's bytes hold the path, ``write.recovered`` for a slot an
    editor wrote into, ``write.goal_kept`` for each goal name a link install kept), or the refusal of a ``plan.json``
    or slot record it can't read, ``store.format_unknown`` or ``write.record_invalid``, or of a folder on the way to
    the path or its slot that is a link or not a folder, ``write.path_outside``, with nothing moved and the plan kept
    for the next open. ``completion`` runs for each plan once it is settled and before it goes, told how its install
    was found; a plan whose install the write's own records don't prove goes with its ``plan.json`` first, so a kill
    during the removal never leaves a plan that reads as installed. A plan that holds a caller's reply,
    a decision write's, is left as it is without ``completion``, so no recovery that can't store the reply
    discards it [C-17]."""
    root = folder / layout.tmp
    found: list[Finding] = []
    for name in _plan_folders(folder, layout):
        plan_id = name.removeprefix(WRITE_PREFIX)
        recovered = _recover_plan(folder, plan_id, root / name, layout, completion)
        if isinstance(recovered, Finding):
            return recovered
        found.extend(recovered)
    return found


def _recover_plan(
    folder: Path, plan_id: str, tmp: Path, layout: Layout, completion: Completion | None
) -> list[Finding] | Finding:
    try:
        plan = read_record(tmp / PLAN_NAME, folder, (PLAN_FORMAT, PLAN_SCHEMA, OnePathPlan))
    except FileNotFoundError:  # a kill came before it was written
        plan = None
    if isinstance(plan, Finding):
        return plan
    if plan is None:
        _finish(tmp, installed=False)
        return []
    if plan.reply is not None and completion is None:
        return []  # only a recovery that can store the caller's reply settles it
    settled = _recover_paths(folder, plan, plan_id, layout, tmp)
    if isinstance(settled, Finding):
        return settled
    if completion is not None and (refused := completion(plan_id, plan, settled.settlement)) is not None:
        return refused
    _finish(tmp, installed=settled.settlement.installed)
    return settled.found


@dataclass(frozen=True)
class _Settled:
    """A plan's rollback: its findings, and how its install was found."""

    found: list[Finding]
    settlement: Settlement


_INSTALLED = "installed"
_STAGED = "staged"
_UNKNOWN = "unknown"


def _install_state(tmp: Path, kept: Sequence[KeptGoal]) -> str:
    """How far the killed write's install got, from what its ``tmp/write-<ulid>/`` holds and the goals a link install
    kept: ``installed`` with the marker, or with no staged goal and no kept one, which only the rename of the goal to
    the path leaves, since a refusal removes ``plan.json`` before its goal; ``staged`` while the goal is staged, so
    nothing was installed; ``installed`` for a kept goal whose file has a second name, which the link to the path gave
    it and a move of the path keeps; otherwise ``unknown``, a kill around the link of a link install, whose outcome a
    later deletion of the path hides."""
    if os.path.lexists(tmp / INSTALLED_NAME):
        return _INSTALLED
    if os.path.lexists(tmp / GOAL_NAME):
        return _STAGED
    if not kept or any(goal.links > 1 for goal in kept):
        return _INSTALLED
    return _UNKNOWN


def _recover_paths(
    folder: Path, plan: OnePathPlan, plan_id: str, layout: Layout, tmp: Path
) -> _Settled | Finding:
    """The rollback of one plan, its kept goals named, and every folder it relied on synced; and how its install was
    found (:class:`Settlement`): proven by its own records, its goal's bytes at the path, or an install that can't be
    told."""
    slots = read_slots(folder, plan_id, layout)
    if isinstance(slots, Finding):
        return slots
    if (mismatched := _mismatched(plan, slots)) is not None:
        return mismatched
    goals = retained_goals(folder, plan_id, layout, (plan.path,))
    state = _install_state(tmp, goals.kept)
    try:
        rolled = _roll_back(folder, plan, slots, state)
        holds_goal = observe_below(folder, plan.path, plan.limit).sha256 == plan.goal
    except PathOutsideError:
        return path_outside(plan.path)
    if isinstance(rolled, Finding):
        return rolled
    _sync_settled(folder, plan, slots)
    found = [*rolled, *(goal_kept(folder, plan.path, kept.file) for kept in goals.kept), *goals.skipped]
    if state != _UNKNOWN:
        return _Settled(found, Settlement(state == _INSTALLED, holds_goal))
    kept = {goal.file.relative_to(folder).as_posix() for goal in goals.kept}
    kept.update(slot.shown for slot in slots if slot.filled())
    return _Settled(found, Settlement(False, holds_goal, tuple(sorted(kept))))


def _mismatched(plan: OnePathPlan, slots: Sequence[Slot]) -> Finding | None:
    """``write.record_invalid`` for the first slot that isn't this plan's: its record names another path or start,
    or its check record contradicts itself. Each record can pass its contract alone, so the pair is checked before
    anything is linked."""
    for slot in slots:
        checked = slot.check
        torn = checked is not None and checked.equals_start != (checked.sha256 == slot.record.start)
        if slot.record.path != plan.path or slot.record.start != plan.start or torn:
            return record_invalid(slot.record_path.relative_to(slot.folder).as_posix())
    return None


def _sync_settled(folder: Path, plan: OnePathPlan, slots: Sequence[Slot]) -> None:
    """Sync the path's folder and each slot's folders before the plan goes: a kill after a rename or a link and
    before its sync leaves a name the replay sees, and that the plan alone could otherwise restore after a power
    loss."""
    folders = {
        (folder / plan.path).parent,
        *(slot.slot_dir for slot in slots),
        *(slot.plan_dir for slot in slots),
    }
    for path in sorted(folders):
        if path.is_dir():
            sync_folder(path)


def _roll_back(folder: Path, plan: OnePathPlan, slots: Sequence[Slot], state: str) -> list[Finding] | Finding:
    """The one-path recovery table: settle each slot, link a displaced file back to an empty path, then report.
    Only a plan whose goal is still staged (``state``) links a file back: one installed links nothing, since the path
    was emptied after the install, and one whose install can't be told links nothing either, and
    ``write.not_restored`` names the slot, as it does for a path whose folder is gone. A put-back that found the path
    taken, now or in the killed run, is ``write.conflict``, as the uninterrupted run gives. Every read stops at the
    plan's ``limit``; ``PathOutsideError`` when a folder on the way to the path or a slot is a link or not a folder,
    and nothing is linked."""
    settled = _settle(slots, plan.limit, create=not plan.existing)
    if isinstance(settled, Finding):
        return settled
    filled, named, taken = settled
    seen = observe_below(folder, plan.path, plan.limit)
    left: list[Finding] = []
    if seen.sha256 is None and filled and state != _INSTALLED:
        if state == _STAGED:
            taken = _link_back(folder, filled[-1], plan.path) or taken
            seen = observe_below(folder, plan.path, plan.limit)
        if seen.sha256 is None and not taken:
            left.append(not_restored(plan.path, filled[-1], unknown=state == _UNKNOWN))
    if taken:
        return [conflict(plan.path, named, Severity.warning)]
    return [*left, *_report(plan, filled, named, seen)]


def _link_back(folder: Path, slot: Slot, path: str) -> bool:
    """Link the slot's file back to the empty ``path``, each side through its folder's descriptor; True when the
    path was taken meanwhile. A slot or folder that is gone leaves the path empty."""
    parts = PurePosixPath(path).parts
    with (
        contained(folder, parts[:-1], path) as target_fd,
        contained(folder, slot.parts, path) as slot_fd,
    ):
        if target_fd is None or slot_fd is None:
            return False
        try:
            os.link(parts[-1], parts[-1], src_dir_fd=slot_fd, dst_dir_fd=target_fd, follow_symlinks=False)
        except FileExistsError:
            return True
        except FileNotFoundError:
            return False  # the slot holds nothing any more; the path stays empty
        sync_fd(target_fd)
    fault_point("rollback.linked")
    return False


def _settle(
    slots: Sequence[Slot], limit: int | None = None, *, create: bool = True
) -> tuple[list[Slot], list[Slot], bool] | Finding:
    """Remove the record of each slot whose rename never happened, put back each entry that isn't a regular file,
    check each filled one that has no check record yet, no further than ``limit``, and say whether any put-back, of
    the killed run or of this one, found the path taken. A put-back makes a folder of the path that is gone only with
    ``create``. Returns the slots that hold a regular file, every slot that keeps a name, and that flag; a checked
    slot whose file is gone is ``write.record_invalid``."""
    filled: list[Slot] = []
    named: list[Slot] = []
    taken = False
    for slot in slots:
        if not slot.filled():
            if slot.check is not None:  # the check hashed a file here, so only a hand edit removed it
                return record_invalid(slot.shown)
            remove_unfilled(slot, empty_folder=os.path.lexists(slot.slot_dir))
            continue
        if not is_regular(slot.file):
            kept, other_taken = _settle_other(slot, create=create)
            taken = taken or other_taken
            named.extend(kept)
            continue
        if slot.check is None:
            checked = check(slot, limit, create=create)
            taken = taken or (checked is not None and checked.put_back == PutBack.path_taken)
            slot = replace(slot, check=checked)
        elif slot.check.put_back != PutBack.none:
            taken = True  # the killed run's own put-back: an editor saved, and its conflict stands
        filled.append(slot)
        named.append(slot)
    return filled, named, taken


def _settle_other(slot: Slot, *, create: bool) -> tuple[list[Slot], bool]:
    """A slot that holds something other than a regular file, such as a folder: put it back at its path, and say
    whether it still has a name in the slot and whether the path was taken."""
    if not put_back_other(slot, create=create):
        return [slot], True
    if os.path.lexists(slot.file):
        return [slot], False
    remove_unfilled(slot, empty_folder=True)
    return [], False


def _report(
    plan: OnePathPlan, filled: Sequence[Slot], named: Sequence[Slot], seen: Observed
) -> list[Finding]:
    """What the open reports once the path is settled: nothing when the path holds a slot's own file (rolled back)
    or nothing at all; ``write.recovered`` for a changed slot when the path holds goal or start; otherwise an
    editor's bytes hold the path, ``write.conflict``, naming every slot that keeps a name."""
    if seen.sha256 is None or seen.identity in {observe(slot.file, plan.limit).identity for slot in filled}:
        return []
    if seen.sha256 in (plan.goal, plan.start):
        return _recovered(filled, limit=plan.limit)
    return [conflict(plan.path, named, Severity.warning)]
