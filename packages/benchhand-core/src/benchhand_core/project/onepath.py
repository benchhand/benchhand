# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one-path write and its recovery (design-v8.7 §5, One-path writes; bead bhn-gp6tx.3) [V7-1, FI-1, C-17].

A one-path write replaces one file that the user can have open in an editor, such as ``benchhand.toml``. It takes
the sha256 of the bytes the caller read (start, or absent for a file it creates) and the new bytes (goal), and runs
under the project's store lock, which its caller holds:

1. Write ``plan.json`` (the ``store/one-path-plan`` contract) and the goal's bytes into a new
   ``.benchhand/tmp/write-<ulid>/``, and sync them.
2. Classify by the bytes X at the path: X = goal succeeds at once, as a retry whose edit already landed does; X other
   than start is ``write.conflict``, and nothing moves, and so is nothing at the path when start names bytes, since
   an editor removed or moved the file the caller read; X = start displaces the file into a slot
   (:mod:`~benchhand_core.project.slots`), checks it, and installs the goal by
   :func:`~benchhand_core.storage.atomic.rename_new_at`, the no-replace rename, which never replaces a name an editor
   recreated and leaves the installed file no second name in ``tmp/``; nothing at the path with start ``absent``
   installs the goal the same way. A file that went from the path between the classification and the displacement
   is ``write.conflict`` too. A displaced entry that isn't a regular file
   is put back, never replaced, and a goal that can't be moved to the path (``EXDEV``) has the displaced file
   linked back first. Every step reaches the path through descriptors of its folders, each opened from the one
   above it with no link followed, an absent path's included: a folder on the way that is a link or not a folder
   is ``write.path_outside``, and nothing moves there. A caller's ``recheck`` runs after the classification and before the displacement, so a
   change it finds elsewhere, such as a rule list that a bundle is compiled from, refuses the write with nothing
   moved.
3. Complete: the slot stays where it is. A slot whose bytes differ from start means an editor wrote through a
   descriptor it opened before the write, and the reply names it as ``write.recovered``. Then the
   ``tmp/write-<ulid>/`` folder is removed: a goal file still in it was never installed. A write that installed its
   goal removes the goal file before ``plan.json``, so a kill between the two leaves a plan the next open finishes;
   one that didn't, a refusal, removes ``plan.json`` first, so no kill leaves a plan whose goal file is gone.

``limit`` bounds every read of the write, the slot's check and the completion's included, and the plan records it,
so the next open's recovery reads no further: a file past it is never start or goal, and a displaced one past it is
linked back as any other mismatch.

A system or file system without a no-replace rename installs the goal with ``link()``, which never replaces a name
either. The goal's staged name is first moved to ``recovered/<plan-ulid>/kept-<ulid>/<path>``, so the installed file
never has a name that benchhand removes, and the reply names it as ``write.goal_kept``. Once the goal is installed,
by either, an ``installed`` marker is created in ``tmp/write-<ulid>/``, synced, before the reply. A link that fails
gives the goal its staged name back first, so a staged goal always means that nothing was installed.

:func:`recover_one_path_writes` runs on open, under the same lock, for each ``plan.json`` that a kill left. The
caller never got a reply, so an incomplete edit is rolled back: a displaced file is linked back to its path and its
slot keeps its name. A slot whose record names another path or start than its plan is ``write.record_invalid``, and
nothing moves; a folder on the way to the path that is a link is ``write.path_outside``. Whether the install
happened is decided first, from what ``tmp/write-<ulid>/`` holds, never from the bytes at the path, which an editor
may have saved, moved or removed since: the ``installed`` marker; else a staged goal, which says nothing was
installed; else a kept goal of a link install, installed when the file has a name besides the kept one, as the link
to the path gives it and a move of the path keeps; else the rename moved the goal to the path, since a refusal
removes ``plan.json`` before the goal. Only a plan whose install didn't happen links a displaced file back to an
empty path: one whose install happened leaves a path an editor emptied after it, by a move or a deletion, as it is,
and gets its caller's ``installed`` step, such as a decision's result. Each folder the rollback relies on is synced
before the plan goes. No step deletes a slot, a slot record or a kept goal [V7-1, FI-1]."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.one_path_plan_schema import OnePathPlan
from benchhand_contracts.models.store.result_schema import DecisionReply
from benchhand_contracts.models.store.slot_check_schema import PutBack

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.slots import (
    PROJECT,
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
)
from benchhand_core.project.ulid import is_ulid, new_ulid
from benchhand_core.storage.atomic import (
    kept_names,
    make_dirs,
    rename_new_at,
    sync_fd,
    sync_folder,
    write_new,
)

__all__ = [
    "ABSENT",
    "CONFLICT",
    "GOAL_KEPT",
    "RECOVERED",
    "WRITE_PREFIX",
    "OnePathResult",
    "OnePathWrite",
    "pending_path",
    "pending_paths",
    "recover_one_path_writes",
    "sha256_of",
    "write_one_path",
]

CONFLICT = "write.conflict"
RECOVERED = "write.recovered"
GOAL_KEPT = "write.goal_kept"
ABSENT = "absent"
WRITE_PREFIX = "write-"
PLAN_NAME = "plan.json"
GOAL_NAME = "goal"
INSTALLED_NAME = "installed"
PLAN_FORMAT = "benchhand.plan/1"
PLAN_SCHEMA = "https://benchhand.dev/contracts/store/one-path-plan.schema.json"
_NEW_FILE_MODE = 0o644  # a file the write creates, narrowed by the umask (design-v8.7 §5, Write plans)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC


@dataclass(frozen=True)
class OnePathWrite:
    """One write: ``path`` relative to the project folder, the sha256 of the bytes the caller read there or None
    for a file the write creates, the new bytes, the call's ``op_id``, and an id the write allocated [C-17].

    ``limit`` bounds each read of the path: a file past it is ``write.conflict``, as bytes other than start are.
    ``recheck`` runs under the lock once the path is classified as start or absent, before anything moves: a
    finding it returns refuses the write, and nothing at the path is touched. ``finish`` runs once the path holds
    the goal, with the plan's id, before ``plan.json`` goes, such as to store the call's result [C-17]: a finding
    it returns keeps the plan, so the next open's recovery finishes it (:data:`Installed`). ``reply`` is a decision
    write's reply, kept in ``plan.json`` for that recovery [C-17]."""

    path: str
    start: str | None
    goal: bytes
    op_id: str | None = None
    allocated: str | None = None
    limit: int | None = None
    recheck: Callable[[], Finding | None] | None = None
    finish: Callable[[str], Finding | None] | None = None
    reply: DecisionReply | None = None


@dataclass(frozen=True)
class OnePathResult:
    """What a write did: ``written`` when the path holds the goal, installed now or found there; ``findings`` holds
    a refusal (``write.conflict``, ``write.cross_device``) or the ``write.recovered`` warnings of its slots."""

    written: bool
    findings: tuple[Finding, ...] = ()
    plan_id: str | None = None


Installed = Callable[[str, OnePathPlan], Finding | None]
"""What a recovery runs for a plan whose path holds its goal, before the plan goes: given the plan's id and the plan,
it can finish what the write's caller had left to do, such as a decision's result [C-17]; a finding stops the
recovery with the plan kept."""


def sha256_of(data: bytes) -> str:
    """The sha256 of ``data``, in lowercase hex, as a write's start and goal name bytes."""
    return hashlib.sha256(data).hexdigest()


def write_one_path(folder: Path, write: OnePathWrite, layout: Layout = PROJECT) -> OnePathResult:
    """Replace ``write.path`` in the project folder ``folder`` with ``write.goal``, from the bytes whose sha256 is
    ``write.start``. The caller holds the project's store lock, or the library lock for the machine library, whose
    ``folder`` and ``layout`` are those of :data:`~benchhand_core.project.slots.LIBRARY`. An error raised partway
    leaves ``plan.json``, so the next open finishes or rolls back the write. A folder on the way to the path that is
    a link or not a folder is ``write.path_outside``, and nothing moves."""
    try:
        mode = observe_below(folder, write.path, write.limit).mode
    except PathOutsideError:
        return OnePathResult(False, (path_outside(write.path),))
    plan_id = new_ulid()
    tmp = folder / layout.tmp / f"{WRITE_PREFIX}{plan_id}"
    plan = OnePathPlan(
        format=PLAN_FORMAT,
        kind="single",
        path=write.path,
        start=write.start or ABSENT,
        goal=sha256_of(write.goal),
        op_id=write.op_id or new_ulid(),
        allocated=write.allocated,
        limit=write.limit,
        reply=write.reply,
    )
    _write_plan(tmp, plan, write.goal, mode)
    fault_point("plan.synced")
    try:
        result, done = _apply(folder, plan, PlanRef(plan_id, layout), tmp / GOAL_NAME, write)
    except PathOutsideError:
        result, done = OnePathResult(False, (path_outside(write.path),)), True
    result = replace(result, plan_id=plan_id)
    if not done:  # a displaced entry stays in its slot, and the next open settles it from the plan
        return result
    if result.written and write.finish is not None and (refused := write.finish(plan_id)) is not None:
        return replace(result, written=False, findings=(refused,))  # the plan stays for the next open
    _finish(tmp, installed=result.written)
    return result


def _write_plan(tmp: Path, plan: OnePathPlan, goal: bytes, mode: int | None) -> None:
    """Step 1: the goal's bytes, with the mode the replaced file has (or a new file's), then ``plan.json``, each
    synced, in a new folder."""
    make_dirs(tmp)
    fd = os.open(tmp / GOAL_NAME, _CREATE, _NEW_FILE_MODE)
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        view = memoryview(goal)
        while view:
            view = view[os.write(fd, view) :]
        sync_fd(fd)
    finally:
        os.close(fd)
    write_new(tmp / PLAN_NAME, canonical_json(plan.model_dump(mode="json", exclude_none=True)))


def _apply(
    folder: Path, plan: OnePathPlan, ref: PlanRef, goal: Path, write: OnePathWrite
) -> tuple[OnePathResult, bool]:
    """Steps 2 and 3: classify, displace, check, install and complete. The flag says whether the write is done, so
    its ``tmp/write-<ulid>/`` goes; it is False only while a displaced entry the path held can't be put back."""
    seen = observe_below(folder, plan.path, write.limit)
    if seen.sha256 == plan.goal:
        return OnePathResult(True), True
    if seen.sha256 != (None if plan.start == ABSENT else plan.start):
        return OnePathResult(False, (conflict(plan.path, ()),)), True
    fault_point("classified")
    if write.recheck is not None and (changed := write.recheck()) is not None:
        return OnePathResult(False, (changed,)), True
    slots: tuple[Slot, ...] = ()
    if seen.sha256 is not None:
        displaced = _displace(folder, plan, ref, seen)
        if isinstance(displaced, tuple):
            return displaced
        if displaced is None:  # an editor removed or moved the file since the classification
            return OnePathResult(False, (conflict(plan.path, ()),)), True
        slots = (displaced,)
    if slots and not _checked_equal(slots[0], plan.limit):
        return OnePathResult(False, (conflict(plan.path, slots),)), True
    installed = _install(folder, ref, goal, plan.path, slots)
    if isinstance(installed, Finding):
        return OnePathResult(False, (installed,)), True
    fault_point("installed")
    return OnePathResult(True, (*installed, *_recovered(slots, limit=plan.limit))), True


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
        return _displaced_other(displaced)
    return displaced


def _displaced_other(slot: Slot) -> tuple[OnePathResult, bool]:
    """The rename moved something other than a regular file into the slot, such as a folder a checkout put at the
    path after the classification: it is put back and the write is ``write.conflict``. While the path is taken, it
    stays in its slot, which the refusal names, and the plan stays for the next open."""
    path = slot.record.path
    if not put_back_other(slot):
        return OnePathResult(False, (conflict(path, (slot,)),)), False
    if os.path.lexists(slot.file):
        return OnePathResult(False, (conflict(path, (slot,)),)), True
    remove_unfilled(slot, empty_folder=True)
    return OnePathResult(False, (conflict(path, ()),)), True


def _checked_equal(slot: Slot, limit: int | None) -> bool:
    checked = check(slot, limit)
    return checked is not None and checked.equals_start


def _install(
    folder: Path, ref: PlanRef, goal: Path, path: str, slots: Sequence[Slot]
) -> Finding | list[Finding]:
    """Move the goal's file to ``path`` by the no-replace rename, or by :func:`_link_install` where there is none,
    into the path's folder as a descriptor holds it, each folder above opened, and made, with no link followed.
    ``write.conflict`` when an editor created the name meanwhile, which keeps it, and ``write.cross_device`` when the
    path is on another file system than ``.benchhand/tmp/``. Returns the refusal, or the install's findings, once the
    ``installed`` marker is created, synced."""
    parts = PurePosixPath(path).parts
    with contained(folder, parts[:-1], path, create=True) as target_fd:
        assert target_fd is not None  # each missing folder was made
        source_fd = os.open(goal.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            renamed = rename_new_at(source_fd, goal.name, target_fd, parts[-1])
            found = [] if renamed else _link_install(folder, ref, goal, path, target_fd)
        except FileExistsError:
            return conflict(path, slots)
        except OSError as failed:
            if failed.errno != errno.EXDEV:
                raise
            return _undo_displacement(target_fd, path, slots)
        finally:
            os.close(source_fd)
        fault_point("goal.renamed" if renamed else "goal.linked")
        sync_fd(target_fd)
    sync_folder(goal.parent)
    _mark_installed(goal.parent)
    return found


def _mark_installed(tmp: Path) -> None:
    """Create the ``installed`` marker in ``tmp/write-<ulid>/``, synced: the next open's evidence that the goal was
    installed, whatever happened at the path since."""
    os.close(os.open(tmp / INSTALLED_NAME, _CREATE, _NEW_FILE_MODE))
    sync_folder(tmp)


def _link_install(folder: Path, ref: PlanRef, goal: Path, path: str, target_fd: int) -> list[Finding]:
    """No no-replace rename: move the goal's staged name to a new ``kept-<ulid>/<path>`` beside the plan's slots, a
    name nothing unlinks, then ``link()`` it to ``path``, which never replaces a name either. The installed file then
    keeps a name that an editor's later writes stay in, and ``write.goal_kept`` names it. A link that fails gives the
    goal its staged name back, so the next open knows nothing was installed, and the kept name, never installed,
    goes with its folders; a goal that can't be staged again keeps its kept name, which the next open reads as an
    install that didn't happen."""
    kept = retained_goal(folder, ref, path)
    try:
        os.link(goal, kept)
        goal.unlink()  # never installed: its only other name is the kept one
        sync_folder(kept.parent)
        sync_folder(goal.parent)
        fault_point("goal.retired")
        os.link(kept, PurePosixPath(path).name, dst_dir_fd=target_fd)
    except OSError:
        if _restaged(kept, goal):
            kept.unlink(missing_ok=True)
            sync_folder(discard_goal(kept, path))
        raise
    sync_fd(target_fd)
    return [goal_kept(folder, path, kept)]


def _restaged(kept: Path, goal: Path) -> bool:
    """Give the goal whose link failed its staged name again, synced, before its kept name goes: a staged goal is
    how the next open knows that nothing was installed. Whether the goal has its staged name now."""
    if os.path.lexists(goal):
        return True
    try:
        os.link(kept, goal, follow_symlinks=False)
    except OSError:
        return False
    sync_folder(goal.parent)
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


def _undo_displacement(target_fd: int, path: str, slots: Sequence[Slot]) -> Finding:
    """The goal can't be linked to ``target``, as when ``.benchhand/tmp/`` is on another file system than the path
    but ``.benchhand/recovered/`` isn't: link the displaced file back, which never replaces a save an editor made
    meanwhile, and refuse with ``write.cross_device``. An error raised here leaves the plan, which the next open rolls
    back."""
    for slot in slots:
        try:
            os.link(slot.file, PurePosixPath(path).name, dst_dir_fd=target_fd)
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
    leaves a plan that the next open finishes. For one that didn't, ``plan.json`` goes first, synced, so a kill
    never leaves a plan whose goal file is gone, which would read as installed."""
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
    for kept in kept_names(tmp / PLAN_NAME):  # plan.json's other name, where it was published by a link
        kept.unlink(missing_ok=True)
    sync_folder(tmp)


def pending_paths(folder: Path, layout: Layout = PROJECT) -> list[Path]:
    """The ``plan.json`` of each one-path write that a kill left in ``folder``, in write order."""
    root = folder / layout.tmp
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    return [
        root / name / PLAN_NAME
        for name in names
        if is_ulid(name.removeprefix(WRITE_PREFIX)) and os.path.lexists(root / name / PLAN_NAME)
    ]


def pending_path(folder: Path, plan_id: str, layout: Layout = PROJECT) -> str | None:
    """The path that the ``plan.json`` of the one-path write ``plan_id`` names, while a kill left it; None when there
    is none, or it can't be read."""
    tmp = folder / layout.tmp / f"{WRITE_PREFIX}{plan_id}"
    try:
        plan = read_record(tmp / PLAN_NAME, folder, (PLAN_FORMAT, PLAN_SCHEMA, OnePathPlan))
    except FileNotFoundError:
        return None
    return None if isinstance(plan, Finding) else plan.path


def recover_one_path_writes(
    folder: Path, layout: Layout = PROJECT, installed: Installed | None = None
) -> list[Finding] | Finding:
    """Recover each one-path write that a kill left in the project folder ``folder``, under the store lock that the
    caller holds: roll back an incomplete edit, keep every slot, and remove its ``tmp/write-<ulid>/``. Returns the
    open's warnings (``write.conflict`` where an editor's bytes hold the path, ``write.recovered`` for a slot an
    editor wrote into, ``write.goal_kept`` for each goal name a link install kept), or the refusal of a ``plan.json``
    or slot record it can't read, ``store.format_unknown`` or ``write.record_invalid``, with nothing moved.
    ``installed`` runs for each plan whose path holds its goal once the plan is settled, before it goes."""
    root = folder / layout.tmp
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    found: list[Finding] = []
    for name in names:
        plan_id = name.removeprefix(WRITE_PREFIX)
        if plan_id == name or not is_ulid(plan_id):
            continue
        recovered = _recover_plan(folder, plan_id, root / name, layout, installed)
        if isinstance(recovered, Finding):
            return recovered
        found.extend(recovered)
    return found


def _recover_plan(
    folder: Path, plan_id: str, tmp: Path, layout: Layout, installed: Installed | None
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
    slots = read_slots(folder, plan_id, layout)
    if isinstance(slots, Finding):
        return slots
    if (mismatched := _mismatched(plan, slots)) is not None:
        return mismatched
    goals = retained_goals(folder, plan_id, layout, (plan.path,))
    done = _install_state(tmp, goals.kept) == _INSTALLED
    try:
        rolled = _roll_back(folder, plan, slots, installed=done)
        done = done or observe_below(folder, plan.path, plan.limit).sha256 == plan.goal
    except PathOutsideError:
        return path_outside(plan.path)
    if isinstance(rolled, Finding):
        return rolled
    found = [*rolled, *(goal_kept(folder, plan.path, kept.file) for kept in goals.kept), *goals.skipped]
    _sync_settled(folder, plan, slots)
    if done and installed is not None and (refused := installed(plan_id, plan)) is not None:
        return refused
    _finish(tmp, installed=done)
    return found


_INSTALLED = "installed"
_STAGED = "staged"


def _install_state(tmp: Path, kept: Sequence[KeptGoal]) -> str:
    """How far the killed write's install got, from what its ``tmp/write-<ulid>/`` holds and the goals a link
    install kept: ``installed`` with the marker; ``staged`` while the goal is staged, so nothing was installed; for a
    kept goal, ``installed`` when its file has a name besides the kept one, as the link to the path gives it and a
    move of the path keeps, else ``staged``, a kill before the link; with none of these, ``installed``, since only the
    rename of the goal to the path leaves no goal behind, a refusal removing ``plan.json`` first."""
    if os.path.lexists(tmp / INSTALLED_NAME):
        return _INSTALLED
    if os.path.lexists(tmp / GOAL_NAME):
        return _STAGED
    if kept:
        linked = any(goal.links > 1 for goal in kept)
        return _INSTALLED if linked else _STAGED
    return _INSTALLED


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


def _roll_back(
    folder: Path, plan: OnePathPlan, slots: Sequence[Slot], *, installed: bool
) -> list[Finding] | Finding:
    """The one-path recovery table: settle each slot, link a displaced file back to an empty path when the plan
    wasn't ``installed``, then report. A path an editor emptied after the install stays empty. A put-back that found
    the path taken, now or in the killed run, is ``write.conflict``, as the uninterrupted run gives. Every read
    stops at the plan's ``limit``."""
    settled = _settle(slots, plan.limit)
    if isinstance(settled, Finding):
        return settled
    filled, named, taken = settled
    seen = observe_below(folder, plan.path, plan.limit)
    if seen.sha256 is None and filled and not installed:
        taken = _link_back(folder, plan.path, filled[-1]) or taken
        seen = observe_below(folder, plan.path, plan.limit)
    if taken:
        return [conflict(plan.path, named, Severity.warning)]
    return _report(plan, filled, named, seen)


def _link_back(folder: Path, path: str, slot: Slot) -> bool:
    """Link the slot's file back to the empty ``path``, through its folder's descriptor; whether the path was taken.
    A folder above it that is missing, or a slot that holds nothing any more, leaves the path empty."""
    parts = PurePosixPath(path).parts
    with contained(folder, parts[:-1], path) as fd:
        if fd is None:
            return False
        try:
            os.link(slot.file, parts[-1], dst_dir_fd=fd)
        except FileExistsError:
            return True
        except FileNotFoundError:
            return False  # the slot holds nothing any more; the path stays empty
        sync_fd(fd)
    fault_point("rollback.linked")
    return False


def _settle(slots: Sequence[Slot], limit: int | None = None) -> tuple[list[Slot], list[Slot], bool] | Finding:
    """Remove the record of each slot whose rename never happened, put back each entry that isn't a regular file,
    check each filled one that has no check record yet, no further than ``limit``, and say whether any put-back, of the killed run or of this
    one, found the path taken. Returns the slots that hold a regular file, every slot that keeps a name, and that
    flag; a checked slot whose file is gone is ``write.record_invalid``."""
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
            kept, other_taken = _settle_other(slot)
            taken = taken or other_taken
            named.extend(kept)
            continue
        if slot.check is None:
            checked = check(slot, limit)
            taken = taken or (checked is not None and checked.put_back == PutBack.path_taken)
            slot = replace(slot, check=checked)
        elif slot.check.put_back != PutBack.none:
            taken = True  # the killed run's own put-back: an editor saved, and its conflict stands
        filled.append(slot)
        named.append(slot)
    return filled, named, taken


def _settle_other(slot: Slot) -> tuple[list[Slot], bool]:
    """A slot that holds something other than a regular file, such as a folder: put it back at its path, and say
    whether it still has a name in the slot and whether the path was taken."""
    if not put_back_other(slot):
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
