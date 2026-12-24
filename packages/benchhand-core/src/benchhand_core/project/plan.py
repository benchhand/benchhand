# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The write-plan engine for multi-file plans (design-v8.7 §5 Write plans; bead bhn-gp6tx.2) [FI-1 to FI-4, C-18].

A plan lists, per path, ``expect`` and ``target``, each a blob id or absent, and the mode an install of each side
gives the file. :func:`begin_plan` creates ``<W>/intent``, create-only, and runs the plan to its target; a kill
leaves the intent, and :func:`replay` with ``resume`` or ``abort`` finishes it from whatever state it reached.
*Resume* goes from ``start = expect`` to ``goal = target``, *abort* from ``start = target`` to ``goal = expect``.
Everything runs under the project's store lock. Each path, in plan order:

The slots are the one-path write's (:mod:`~benchhand_core.project.slots`): a slot record names the sha256 of the
start bytes, so a path is classified by the sha256 of its bytes against those of the plan's start and goal blobs.

0. **Settle** each slot record of the path with no check record: sync the slot folder, then the path's folder, since
   the run that made it may have failed between its rename and either sync, then run step 3 on it against its
   recorded start, whatever the direction. A record whose rename never happened names only benchhand's own file
   and is removed.
1. **Classify** by the bytes X at the path: X = goal is done, once the path's folder is synced, since an earlier
   run may have put it there and failed before its own sync; X = start, or X absent, runs steps 2 to 4; anything
   else is ``write.conflict``, and nothing moves.
2. **Displace** (skipped when X is absent): the slot record, synced, then ``mkdir`` of a fresh slot folder, then the
   rename of the path into it, then the sync of the slot folder before the path's folder. No slot is reused, and a
   slot is never deleted. A displaced entry that isn't a regular file, which a checkout put there after step 1, is
   put back, never replaced, as ``write.conflict``.
3. **Check**: a displaced file that differs from start is linked back to the path, and the slot keeps its name
   [FI-1]; then the check record, synced. A mismatch is ``write.conflict`` naming the path and the slot.
4. **Install** the goal with ``write_new_at`` at the plan's mode, which publishes it by the no-replace rename and
   leaves it no second name for benchhand to remove; an editor that recreated the path keeps it, as
   ``write.conflict``. On a file system without that rename the goal's other name is kept under
   ``.benchhand/recovered/<plan-ulid>/kept-<ulid>/<path>``, as ``write.goal_kept``. A deletion installs nothing.
   Before the install, each folder that holds a folder above the path is synced, so a folder an earlier run made
   and whose sync it failed is on disk before the intent goes.
5. Remove a folder only when it is empty and absent from the goal's tree.

Every step works only below the project folder. Each rename, link and removal goes through folder descriptors,
each folder opened from the one above it with no link followed, the put-back of a replay included: a folder on the
way to the path, or ``.benchhand/recovered/`` and the plan's folder in it, that is a link or not a folder is
``write.path_outside``, and nothing moves there, even when a checkout swapped the link in after an earlier step
looked. The install opens its folders the same way and creates the goal through the last one's descriptor, so a
link swapped in after the check sends no file outside; a folder replaced meanwhile is ``write.path_outside`` once the
goal is in the folder it opened. The first path that stops,
with ``write.conflict``, ``write.path_outside`` or ``write.cross_device``, stops the run: no later path is written,
and the intent stays.

**Completion**, once no path conflicts: every slot is hashed again and stays; one whose bytes differ from its start
is named as ``write.recovered``, and each goal name a link install kept as ``write.goal_kept``, read from
``.benchhand/recovered/`` whenever a reply is given, so a replay or a retry names them too. Then the result
``<P>/results/<wt>/<op_id>`` is created, ``<W>/head`` is moved by matching update to the goal commit (``to`` on
resume; abort leaves it at ``from``), and the intent is deleted. A result, or a ``<W>/head`` already at its commit,
that a replay finds in place is synced again first, since the run that wrote it may have failed its sync. Once
the result exists a replay only resumes: ``abort`` is ``write.result_recorded``, and ``resume`` finishes the
stored reply [C-18]. A stored reply that another plan wrote is ``write.record_invalid``, and nothing moves.
``resume`` refuses with ``write.checkout_changed`` when git's ``HEAD`` names another ref than the intent recorded,
or is detached at another commit, whether or not the result exists; ``abort`` always runs [FI-4]. A replay whose
project folder isn't the one the intent names is ``project.moved``, and nothing moves (design-v8.7 §1, Project
location).

:func:`begin_plan` with an ``op_id`` whose result exists returns that stored reply and touches nothing, before it
reads ``<W>/head`` or creates an intent (design-v8.7 §5 Restore, step 1); while ``<W>/intent`` still carries that
``op_id``, as a kill between the result and the intent's deletion leaves it, the call is ``write.interrupted``
instead, since the plan isn't finished until a replay deletes the intent. A plan with no path creates no intent:
``<W>/head`` moves to its goal, then its result is created.

:func:`run_path` runs one path of a plan that another record holds, such as a named save's worktree plan, which
its pending-save record keeps (design-v8.7 §12 step 4): steps 0 to 5 as above, with no intent, result or
completion, which the caller owns.

Each step boundary calls :func:`~benchhand_core.project.pause.pause` with its name, such as ``displaced(a)``, for
the kill and race tests: a fault point of :mod:`~benchhand_core.project.slots` named ``displaced`` pauses as
``displaced(<path>)`` while the plan works on that path."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Protocol

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import GitHead, IntentRecord, PlanKind, PlanPath
from benchhand_contracts.models.store.result_schema import (
    Direction,
    Kind,
    PlanReply,
    RecoveredSlot,
    ResultRecord,
)
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.faults import fault_hook, fault_point
from benchhand_core.project.onepath import goal_kept
from benchhand_core.project.pause import pause
from benchhand_core.project.pending_save import settle_pending
from benchhand_core.project.plan_records import (
    PLAN_TOO_LARGE,
    RECORD_INVALID,
    PlanSite,
    read_intent,
    read_result,
    result_ref,
    utc_now,
    write_intent,
    write_result,
)
from benchhand_core.project.refs import delete_ref, sync_deleted, sync_ref, update_ref
from benchhand_core.project.slots import (
    CROSS_DEVICE,
    OTHER,
    PATH_OUTSIDE,
    SLOT_FORMAT,
    Observed,
    PathOutsideError,
    PlanRef,
    Slot,
    check,
    contained,
    cross_device,
    displace_record,
    is_regular,
    observe,
    observe_at,
    path_outside,
    put_back_other,
    read_slots,
    remove_unfilled,
    retained_goal,
    retained_goals,
    sync_displaced,
    sync_nearest,
)
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.atomic import sync_fd, write_new_at
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "ABORT",
    "CHECKOUT_CHANGED",
    "CONFLICT",
    "CROSS_DEVICE",
    "INTERRUPTED",
    "NOT_INTERRUPTED",
    "PATH_OUTSIDE",
    "PLAN_TOO_LARGE",
    "Plan",
    "RECOVERED",
    "RESULT_RECORDED",
    "RESUME",
    "PlanOwner",
    "PlanStep",
    "Replayed",
    "begin_plan",
    "interrupted",
    "replay",
    "run_path",
    "run_plan",
    "stored_reply",
]

RESUME = "resume"
ABORT = "abort"
CONFLICT = "write.conflict"
INTERRUPTED = "write.interrupted"
RECOVERED = "write.recovered"
RESULT_RECORDED = "write.result_recorded"
CHECKOUT_CHANGED = "write.checkout_changed"
NOT_INTERRUPTED = "write.not_interrupted"
MOVED = "project.moved"

_RESULT_KIND = {
    PlanKind.restore: Kind.restore,
    PlanKind.decision_rename: Kind.decision,
    PlanKind.flow_loop_back: Kind.flow,
}
_ABSENT = "absent"
_STOPS = frozenset({CONFLICT, CROSS_DEVICE, PATH_OUTSIDE})


@dataclass(frozen=True)
class PlanStep:
    """One path of a plan: ``expect`` and ``target``, each a blob id or None for no file, and the mode an install
    of each side gives the file, None for an absent side."""

    path: str
    expect: pygit2.Oid | None
    target: pygit2.Oid | None
    expect_mode: int | None = None
    target_mode: int | None = None


class PlanOwner(Protocol):
    """What one path's run reads of the plan it belongs to: the plan's id, which names its folder of slots, its
    kind, which its slot records name, and the commits it runs between, ``from_`` holding start on resume and ``to``
    the goal. An intent is one; a named save's worktree plan is another."""

    @property
    def plan_id(self) -> str: ...

    @property
    def kind(self) -> Enum: ...

    @property
    def from_(self) -> str: ...

    @property
    def to(self) -> str: ...


@dataclass(frozen=True)
class Replayed:
    """What a run or replay of a plan did. ``finished`` is true once the intent is gone, and ``to`` is then the
    commit ``<W>/head`` names. ``findings`` are its ``write.conflict``, ``write.recovered`` and ``write.goal_kept``
    findings; with a conflict the intent stays, and a replay goes on from there."""

    direction: str
    finished: bool
    findings: tuple[Finding, ...]
    to: str | None = None
    notes: tuple[Finding, ...] = field(default=(), kw_only=True)
    """The call's own warnings, such as a settlement's or a capture's, which aren't part of the plan's reply: a
    retry of the ``op_id`` gives the stored reply's ``findings`` and none of these."""


@dataclass(frozen=True)
class _Sides:
    """A path's start and goal in one direction: each a blob id or ``absent``, with the sha256 of its bytes, None
    for ``absent``; the goal's mode; the commit that holds start, and the direction."""

    start: str
    goal: str
    start_sha256: str | None
    goal_sha256: str | None
    goal_mode: int | None
    held_by: str
    direction: str


def _finding(
    code: str, message: str, *, path: str | None = None, severity: Severity = Severity.error
) -> Finding:
    if path is None:
        return Finding(code=code, severity=severity, subject="project", message=message)
    return Finding(code=code, severity=severity, subject="project", message=message, path=path)


@contextlib.contextmanager
def _locked(site: PlanSite) -> Iterator[None]:
    with hold_store_lock(site.store.common_dir, site.project_id):
        yield


@dataclass(frozen=True)
class Plan:
    """A multi-file write plan: its operation, the caller's ``op_id``, the commit it starts from (D), the commit it
    goes to (T), and its paths, in the order it runs them."""

    kind: PlanKind
    op_id: str
    start: pygit2.Oid
    goal: pygit2.Oid
    steps: Sequence[PlanStep]


def begin_plan(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """Create ``<W>/intent`` for ``plan``, then run it to its goal. ``<W>/head`` must name the plan's start. An
    ``op_id`` whose result exists returns that stored reply and touches nothing. While another intent exists the
    call is ``write.interrupted``, and nothing is written."""
    try:
        with _locked(site):
            settled = settle_pending(site)
            if isinstance(settled, Finding):
                return settled
            pause("plan.begin")
            stored = read_result(site, plan.op_id)
            if stored is not None:
                return stored if isinstance(stored, Finding) else stored_reply(site, stored)
            found = read_intent(site)
            if found is not None:
                return found if isinstance(found, Finding) else _interrupted(found[1])
            return run_plan(site, plan)
    except StorageBusyError as busy:
        return busy.finding()


def run_plan(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """Create ``<W>/intent`` for ``plan`` and run it to its goal, for a caller that holds the project lock and has
    admitted the write: no intent is there, and ``<W>/head`` names the plan's start. A plan with no path, every path
    at its goal already, needs no intent: ``<W>/head`` moves to the goal, then the result is created."""
    head = site.store.repo.references.get(site.state.ref("head"))
    if head is None or head.target != plan.start:
        raise ValueError("a write plan starts from the commit <W>/head names")
    if not plan.steps:
        return _no_paths(site, plan)
    written = write_intent(site, _new_intent(site, plan))
    if isinstance(written, Finding):
        return written
    pause("intent.created")
    return _replay(site, RESUME)


def _no_paths(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """A plan with no path: ``<W>/head`` moves from start to goal by matching update, then the result is created.
    A kill between the two leaves ``<W>/head`` at the goal and no result, so a retry plans nothing again and
    creates it, after it syncs ``<W>/head`` again, since the run that moved it may have failed its B2."""
    if plan.goal != plan.start:
        update_ref(site.store, site.state.ref("head"), plan.start, plan.goal)
    else:
        sync_ref(site.store, site.state.ref("head"))  # an earlier run may have moved it and failed its B2
    result = ResultRecord(
        format="benchhand.result/1",
        op_id=plan.op_id,
        kind=_RESULT_KIND[plan.kind],
        plan_id=new_ulid(),
        at=utc_now(),
        reply=PlanReply(direction=Direction(RESUME), to=str(plan.goal), recovered=[], recovered_omitted=0),
    )
    stored = write_result(site, result)
    return stored if isinstance(stored, Finding) else _reply(site, stored)


def stored_reply(site: PlanSite, stored: ResultRecord) -> Replayed | Finding:
    """The reply a finished plan stored as ``stored``, as a retry of its ``op_id`` gives it; or, while
    ``<W>/intent`` still carries that ``op_id``, ``write.interrupted``. A kill after the result was created and
    before the intent was deleted leaves ``<W>/head`` at the start and the intent blocking every write, so the
    stored reply isn't the outcome yet: a replay finishes it (design-v8.7 §5 Restore, step 1). An intent this
    benchhand can't read is the refusal too. With no intent, the B2 of its delete runs again before the reply, since
    the run that deleted it may have died, or failed, before that barrier (ADR-0032 decision 23): a failed sync
    raises :class:`~benchhand_core.project.refs.RefSyncError`, and no reply is given."""
    found = read_intent(site)
    if isinstance(found, Finding):
        return found
    if found is not None and found[1].op_id == stored.op_id:
        return _interrupted(found[1])
    if found is None:
        sync_deleted(site.store, site.state.ref("intent"))
    return _reply(site, stored)


def _new_intent(site: PlanSite, plan: Plan) -> IntentRecord:
    return IntentRecord.model_validate(
        {
            "format": "benchhand.intent/1",
            "kind": plan.kind.value,
            "op_id": plan.op_id,
            "plan_id": new_ulid(),
            "project_path": site.project_path,
            "from": str(plan.start),
            "to": str(plan.goal),
            "git_head": _git_head(site.store.repo).model_dump(mode="json"),
            "plan": [_plan_path(step) for step in plan.steps],
        }
    )


def _plan_path(step: PlanStep) -> dict[str, object]:
    return {
        "path": step.path,
        "expect": _ABSENT if step.expect is None else str(step.expect),
        "target": _ABSENT if step.target is None else str(step.target),
        "expect_mode": step.expect_mode,
        "target_mode": step.target_mode,
    }


def replay(site: PlanSite, direction: str) -> Replayed | Finding:
    """Finish the interrupted plan of ``<W>/intent`` in ``direction``, ``resume`` or ``abort``. With no intent the
    call is ``write.not_interrupted``; an intent whose format this benchhand doesn't read is
    ``store.format_unknown``, and nothing moves."""
    if direction not in (RESUME, ABORT):
        raise ValueError(f"a plan replays as {RESUME} or {ABORT}, not {direction!r}")
    try:
        with _locked(site):
            settled = settle_pending(site)
            return settled if isinstance(settled, Finding) else _replay(site, direction)
    except StorageBusyError as busy:
        return busy.finding()


def interrupted(site: PlanSite) -> Finding | None:
    """What Open and every mutator see of ``<W>/intent``: ``write.interrupted`` while a plan is interrupted,
    ``store.format_unknown`` for an intent this benchhand doesn't read, or None when no plan runs."""
    found = read_intent(site)
    if found is None or isinstance(found, Finding):
        return found
    return _interrupted(found[1])


def _interrupted(intent: IntentRecord) -> Finding:
    message = (
        f"a {intent.kind.value} (op_id {intent.op_id}) was interrupted, and nothing else writes until it is "
        "finished: replay it with --resume to reach its target, or with --abort to go back"
    )
    return _finding(INTERRUPTED, message, severity=Severity.warning)


def _replay(site: PlanSite, direction: str) -> Replayed | Finding:
    found = read_intent(site)
    if found is None:
        return _finding(
            NOT_INTERRUPTED, "no write plan is interrupted in this worktree, so there is nothing to replay"
        )
    if isinstance(found, Finding):
        return found
    commit, intent = found
    if intent.project_path != site.project_path:
        return _elsewhere(site, intent)
    stored = read_result(site, intent.op_id)
    if isinstance(stored, Finding):
        return stored
    if stored is not None and stored.plan_id != intent.plan_id:
        return _not_this_plan(site, intent)
    if stored is not None and direction == ABORT:
        return _refuse_abort(intent)
    if direction == RESUME and (changed := _checkout_changed(site, intent)) is not None:
        return changed
    if stored is not None:
        # An earlier run may have created the result and failed its B2: sync it again before the intent goes.
        sync_ref(site.store, result_ref(site, intent.op_id))
        return _finish(site, commit, intent, stored)
    return _run(site, commit, intent, direction)


def _run(site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, direction: str) -> Replayed | Finding:
    """Every path in plan order, stopping at the first one that stops, then completion."""
    entries = read_slots(site.folder, intent.plan_id)
    if isinstance(entries, Finding):
        return entries
    findings: list[Finding] = []
    for entry in intent.plan:
        unchecked = [slot for slot in entries if slot.record.path == entry.path and slot.check is None]
        found = _run_path(site, intent, entry, _sides(site, intent, entry, direction), unchecked)
        findings.extend(found)
        if any(finding.code in _STOPS for finding in found):
            return Replayed(direction, False, tuple(findings))
    return _complete(site, commit, intent, direction)


def run_path(site: PlanSite, owner: PlanOwner, entry: PlanPath) -> list[Finding] | Finding:
    """Steps 0 to 5 of one path of ``owner``'s plan in the resume direction, under the project lock the caller
    holds: the findings it gives, empty when the path reached its goal. Slot records that can't be read are the
    refusal, and nothing moves."""
    entries = read_slots(site.folder, owner.plan_id)
    if isinstance(entries, Finding):
        return entries
    unchecked = [slot for slot in entries if slot.record.path == entry.path and slot.check is None]
    return _run_path(site, owner, entry, _sides(site, owner, entry, RESUME), unchecked)


def _not_this_plan(site: PlanSite, intent: IntentRecord) -> Finding:
    """``write.record_invalid`` for a stored result of the intent's ``op_id`` that another plan wrote."""
    name = result_ref(site, intent.op_id)
    message = (
        f"{name} is the reply of another plan than the interrupted {intent.kind.value} (plan {intent.plan_id}), "
        "so nothing was changed; it is benchhand's own record"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)


def _elsewhere(site: PlanSite, intent: IntentRecord) -> Finding:
    """``project.moved`` for an intent that names another project folder than the replay's: its paths are that
    folder's, so nothing moves here."""
    message = (
        f"the interrupted {intent.kind.value} (op_id {intent.op_id}) ran in the project folder "
        f"{intent.project_path}, not in {site.project_path}, so it is replayed only there and nothing was changed; "
        f"open {intent.project_path}"
    )
    return _finding(MOVED, message)


def _refuse_abort(intent: IntentRecord) -> Finding:
    message = (
        f"the {intent.kind.value} (op_id {intent.op_id}) already stored its reply, so it can only be finished: "
        "replay it with --resume"
    )
    return _finding(RESULT_RECORDED, message)


def _sides(site: PlanSite, intent: PlanOwner, entry: PlanPath, direction: str) -> _Sides:
    expect_mode = None if entry.expect_mode is None else entry.expect_mode.root
    target_mode = None if entry.target_mode is None else entry.target_mode.root
    repo = site.store.repo
    if direction == RESUME:
        start, goal, goal_mode, held_by = entry.expect, entry.target, target_mode, intent.from_
    else:
        start, goal, goal_mode, held_by = entry.target, entry.expect, expect_mode, intent.to
    return _Sides(start, goal, _sha256(repo, start), _sha256(repo, goal), goal_mode, held_by, direction)


def _sha256(repo: pygit2.Repository, side: str) -> str | None:
    """The sha256 of the blob ``side``'s bytes, or None for ``absent``."""
    if side == _ABSENT:
        return None
    blob = repo[pygit2.Oid(hex=side)]
    assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
    return hashlib.sha256(blob.data).hexdigest()


# One path


def _run_path(
    site: PlanSite, intent: PlanOwner, entry: PlanPath, sides: _Sides, unchecked: list[Slot]
) -> list[Finding]:
    """Steps 0 to 5 for one path; the findings it gives, empty when the path reached its goal. Each fault point
    crossed meanwhile pauses as ``<name>(<path>)``."""
    try:
        with fault_hook(lambda name: pause(f"{name}({entry.path})")):
            return _steps(site, intent, entry, sides, unchecked)
    except PathOutsideError as outside:
        return [path_outside(outside.path)]


def _steps(
    site: PlanSite, intent: PlanOwner, entry: PlanPath, sides: _Sides, unchecked: list[Slot]
) -> list[Finding]:
    settled = [found for slot in unchecked if (found := _settle(slot)) is not None]
    if settled:
        return settled
    current = _current(site.folder, entry.path)
    fault_point("classified")
    if current.sha256 == sides.goal_sha256:
        # An earlier run may have put the path there and failed before its folder sync: sync it before the
        # completion retires the intent, so no power loss brings the old entry back with no intent to undo it.
        sync_nearest(site.folder, entry.path)
        return []
    if current.sha256 is not None and current.sha256 != sides.start_sha256:
        return [
            _conflict(entry.path, "its bytes are neither the plan's start nor its goal, so nothing was moved")
        ]
    if current.sha256 is not None:
        assert current.mode is not None and sides.start_sha256 is not None  # a regular file holding start
        displaced = _displace(site, intent, entry.path, sides, current.mode)
        if isinstance(displaced, Finding):
            return [displaced]
        if displaced is not None and (mismatch := _check(displaced)) is not None:
            return [mismatch]
    if sides.goal == _ABSENT:
        _prune(site, intent, entry.path, sides)
        return []
    return _install(site, intent, entry.path, sides)


def _current(folder: Path, path: str) -> Observed:
    """What the path holds, read through its folder's descriptor: nothing when a folder above it is missing."""
    parts = PurePosixPath(path).parts
    with contained(folder, parts[:-1], path) as fd:
        return Observed(None) if fd is None else observe_at(fd, parts[-1])


def _conflict(path: str, why: str, slot: Slot | None = None) -> Finding:
    where = "" if slot is None else f"; the bytes benchhand displaced are kept in {slot.shown}"
    message = (
        f"{path} changed while the plan ran: {why}{where}. Move your file aside, or make it equal the start or the "
        "goal, then replay with --resume or --abort"
    )
    return _finding(CONFLICT, message, path=path)


def _settle(slot: Slot) -> Finding | None:
    """Step 0 for a slot record with no check record: sync both folders of its rename, since the run that made it
    may have failed between the rename and either sync, then check it against its recorded start; or remove a
    record whose rename never happened, which names no user bytes."""
    if not slot.filled():
        remove_unfilled(slot, empty_folder=os.path.lexists(slot.slot_dir))
        return None
    sync_displaced(slot)
    return _check(slot)


def _displace(
    site: PlanSite, intent: PlanOwner, path: str, sides: _Sides, mode: int
) -> Slot | Finding | None:
    """Step 2: the slot record, a fresh slot folder, then the rename. None when the path went away meanwhile."""
    record = SlotRecord.model_validate(
        {
            "format": SLOT_FORMAT,
            "path": path,
            "plan_kind": intent.kind.value,
            "direction": sides.direction,
            "start": sides.start_sha256,
            "start_mode": mode,
            "start_held_by": sides.held_by,
            "at": utc_now(),
        }
    )
    return displace_record(site.folder, PlanRef(intent.plan_id), record)


def _check(slot: Slot) -> Finding | None:
    """Step 3: hash the slot; on a mismatch link it back to the path and keep the slot's name; then the check
    record. A mismatch is ``write.conflict``, and so is a displaced entry that isn't a regular file, which is put
    back."""
    if not is_regular(slot.file):
        return _displaced_other(slot)
    checked = check(slot)
    if checked is not None and checked.equals_start:
        return None
    return _conflict(slot.record.path, "an editor saved it between benchhand's read and its move", slot)


def _displaced_other(slot: Slot) -> Finding:
    """The rename moved something other than a regular file into the slot, such as a folder a checkout put at the
    path after the classification: it goes back, never over anything at the path. While it can't, it stays in its
    slot, which the conflict names."""
    path = slot.record.path
    why = "something other than a file was put there while the plan ran"
    if not put_back_other(slot) or os.path.lexists(slot.file):
        return _conflict(path, why, slot)
    remove_unfilled(slot, empty_folder=True)
    return _conflict(path, why)


def _install(site: PlanSite, intent: PlanOwner, path: str, sides: _Sides) -> list[Finding]:
    """Step 4: the goal's bytes, created only, at the plan's mode, after each folder above the path is checked and
    each missing one made. A file system with no no-replace rename keeps the goal's other name beside the plan's
    slots, as ``write.goal_kept``."""
    blob = site.store.repo[pygit2.Oid(hex=sides.goal)]
    assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
    parts = PurePosixPath(path).parts
    try:
        with contained(site.folder, parts[:-1], path, create=True, sync_above=True) as folder_fd:
            # every folder above the path is a real one, and each that holds one of them is synced
            assert folder_fd is not None  # each missing folder was made
            kept = write_new_at(
                folder_fd,
                site.folder / path,
                blob.data,
                mode=sides.goal_mode,
                keep=lambda: retained_goal(site.folder, PlanRef(intent.plan_id), path),
            )
            _still_in_place(site, parts, path, folder_fd)
    except FileExistsError:
        return [_conflict(path, "an editor created it before benchhand installed the goal, and it is kept")]
    except OSError as failed:
        if failed.errno != errno.EXDEV:
            raise
        return [cross_device(path)]
    fault_point("installed")
    return [] if kept is None else [goal_kept(site.folder, path, kept)]


def _still_in_place(site: PlanSite, parts: tuple[str, ...], path: str, folder_fd: int) -> None:
    """``PathOutsideError`` when the folder the goal went into is no longer the one at its path below the project
    folder, such as a folder a checkout moved away and replaced with a link after it was opened."""
    with contained(site.folder, parts[:-1], path) as again:
        held = os.fstat(folder_fd)
        found = None if again is None else os.fstat(again)
        if found is None or (found.st_dev, found.st_ino) != (held.st_dev, held.st_ino):
            raise PathOutsideError(path)


def _prune(site: PlanSite, intent: PlanOwner, path: str, sides: _Sides) -> None:
    """Step 5: after a deletion, remove each folder above the path that is empty and absent from the goal tree,
    each through the descriptor of the folder above it."""
    goal = intent.to if sides.direction == RESUME else intent.from_
    commit = site.store.repo[pygit2.Oid(hex=goal)]
    assert isinstance(commit, pygit2.Commit)
    prefix = PurePosixPath(site.project_path)
    for folder in PurePosixPath(path).parents:
        if folder == PurePosixPath(".") or _in_tree(commit.tree, (prefix / folder).as_posix()):
            return
        with contained(site.folder, folder.parent.parts, path) as fd:
            if fd is None:
                return
            try:
                os.rmdir(folder.name, dir_fd=fd)
            except OSError:
                return
            sync_fd(fd)


def _in_tree(tree: pygit2.Tree, path: str) -> bool:
    try:
        tree[path]
    except KeyError:
        return False
    return True


# Completion


def _complete(site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, direction: str) -> Replayed | Finding:
    """Hash every slot again and keep it, write the result, then finish."""
    entries = read_slots(site.folder, intent.plan_id)
    if isinstance(entries, Finding):
        return entries
    recovered = [
        RecoveredSlot(path=slot.record.path, slot=slot.shown)
        for slot in entries
        if observe(slot.file).sha256 not in (None, OTHER, slot.record.start)
    ]
    to = intent.to if direction == RESUME else intent.from_
    result = ResultRecord(
        format="benchhand.result/1",
        op_id=intent.op_id,
        kind=_RESULT_KIND[intent.kind],
        plan_id=intent.plan_id,
        at=utc_now(),
        reply=PlanReply(direction=Direction(direction), to=to, recovered=recovered, recovered_omitted=0),
    )
    stored = write_result(site, result)
    if isinstance(stored, Finding):
        return stored
    pause("result.created")
    return _finish(site, commit, intent, stored)


def _finish(
    site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, stored: ResultRecord
) -> Replayed | Finding:
    """Move ``<W>/head`` to the stored reply's commit by matching update, then delete the intent. A stored reply of
    another plan moves nothing."""
    if stored.plan_id != intent.plan_id:
        return _not_this_plan(site, intent)
    to = stored.reply.to
    head = site.state.ref("head")
    reference = site.store.repo.references.get(head)
    if reference is None or str(reference.target) != to:
        update_ref(site.store, head, pygit2.Oid(hex=intent.from_), pygit2.Oid(hex=to))
    else:
        sync_ref(site.store, head)  # an earlier run may have moved it and failed its B2
    pause("head.moved")
    delete_ref(site.store, site.state.ref("intent"), commit)
    return _reply(site, stored)


def _reply(site: PlanSite, stored: ResultRecord) -> Replayed:
    """The stored reply of a finished plan, as its run gave it, with ``write.goal_kept`` for each goal name a link
    install of the plan kept that is still there: a replay after a kill finds the path at its goal and installs
    nothing, so the names are read from ``.benchhand/recovered/``, not from the run."""
    goals = retained_goals(site.folder, stored.plan_id)
    findings = [goal_kept(site.folder, goal.path, goal.file) for goal in goals.kept]
    findings.extend(goals.skipped)
    findings.extend(_recovered(slot) for slot in stored.reply.recovered)
    if stored.reply.recovered_omitted:
        message = (
            f"{stored.reply.recovered_omitted} more slots hold bytes an editor wrote through a file it had open "
            "before benchhand moved it; benchhand recovered list names every slot"
        )
        findings.append(_finding(RECOVERED, message, severity=Severity.warning))
    return Replayed(stored.reply.direction.value, True, tuple(findings), stored.reply.to)


def _recovered(slot: RecoveredSlot) -> Finding:
    message = (
        f"{slot.slot} holds bytes an editor wrote to {slot.path} through a file it had open before benchhand moved "
        "it; it is the only copy of them, and benchhand keeps it until you clear it"
    )
    return _finding(RECOVERED, message, path=slot.slot, severity=Severity.warning)


# The checkout


def _git_head(repo: pygit2.Repository) -> GitHead:
    """What git's ``HEAD`` names now: a branch's ref name and its commit, or a detached commit."""
    head = repo.references.get("HEAD")
    assert head is not None  # every repository has a HEAD
    if head.type == pygit2.enums.ReferenceType.SYMBOLIC:
        name = str(head.target)
        branch = repo.references.get(name)
        return GitHead(ref=name, oid=None if branch is None else str(branch.target))
    return GitHead(ref=None, oid=str(head.target))


def _checkout_changed(site: PlanSite, intent: IntentRecord) -> Finding | None:
    """``write.checkout_changed`` when ``HEAD`` names another ref than the intent recorded, or is detached at
    another commit; a commit on the recorded branch isn't a change."""
    recorded = intent.git_head
    now = _git_head(site.store.repo)
    if now.ref == recorded.ref and (now.ref is not None or now.oid == recorded.oid):
        return None
    message = (
        f"git's HEAD names {_head_name(now)}, and the interrupted plan started on {_head_name(recorded)}; run git "
        "switch back to it and replay with --resume, or replay with --abort"
    )
    return _finding(CHECKOUT_CHANGED, message)


def _head_name(head: GitHead) -> str:
    return head.ref if head.ref is not None else f"the detached commit {head.oid}"
