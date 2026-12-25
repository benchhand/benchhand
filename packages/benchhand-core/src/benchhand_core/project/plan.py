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
   else is ``write.conflict``, and nothing moves. A decision retitle tells its own displacement of a file it found,
   the old file it deletes or a document it rewrites, from an editor's move: X absent at such a path counts as the
   plan's own only when a slot of the plan holds the file, filled and checked equal to its start. With none, or when
   the file went between the classification and the rename into the slot, it is ``write.conflict`` on resume, since
   an editor moved or removed the file, and nothing is recreated; it is done on abort, which has nothing of its own
   to put back and leaves the editor's file where it is. A retitle's resume also refuses, before its first path and
   before the old file's deletion, while a file in ``decisions/`` other than the plan's old and new ones holds the
   decision's id, and so does a loop back's resume while another file holds its new decision's id. In the retitle's
   own run, either refusal runs every path back in the abort direction and deletes
   the intent with no result, so nothing of the plan stays live. A restore keeps the rule above. Each read of a
   path, a slot's check and the completion's hashing included, takes at most the bytes of the larger side of the
   path, and one more: a longer file is neither start nor goal.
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
link swapped in after the check sends no file outside. The folder is checked to be still the one at the path once
it is opened and again right before the rename or link that publishes the goal, so a folder moved out meanwhile gets
nothing, ``write.path_outside``; one moved out once the goal is published is ``write.path_outside`` too, and the
file stays in it, never removed, since an editor may have saved over it in place.

An exploration round's intent is ``benchhand.intent/2`` (bead bhn-hn71l); every other plan's, and every intent a
benchhand before it wrote, is ``benchhand.intent/1``, which a replay runs as above. A ``/2`` resume witnesses every
file it installs (:mod:`~benchhand_core.project.plan_created`), a round it rewrites as well as a new file, and its
abort displaces the plan's bytes only from the file the plan published, checked again on the file it displaced, and
again when a later run settles that slot, so an editor's file with the same bytes is put back, never kept in a slot,
as ``write.conflict``; one it finds before it starts is ``write.conflict`` before any path changes, and
:func:`replay_directions` offers no abort then. A path already at the abort's goal needs no witness. Where the file
system refuses the witness's link, the plan says so before it publishes the file, and its abort runs every rewritten
path as ``/1``'s does. A ``/2`` abort runs its paths in reverse plan order, so a round's fates go back before the
round they name is removed. Both directions of a ``/2`` keep the exploration's history (:func:`_history_refusal`):
while a round is numbered past every round the plan writes, a direction that still has to write a round, or an
abort that still has to remove a sketch such a round names, is refused before any path changes. The abort is refused
then whatever the resume would do; the resume (``exploration.round_closed`` for a round it replaces) only while the
abort may run, so a plan neither direction can finish safely resumes as on ``/1``. The first path that stops,
with ``write.conflict``, ``write.path_outside`` or ``write.cross_device``, stops the run: no later path is written,
and the intent stays.

**Completion**, once no path conflicts: every slot is hashed again and stays; one whose bytes differ from its start
is named as ``write.recovered``, and each goal name a link install kept as ``write.goal_kept``, read from
``.benchhand/recovered/`` whenever a reply is given, so a replay or a retry names them too. Then the result
``<P>/results/<wt>/<op_id>`` is created, ``<W>/head`` is moved by matching update to the goal commit (``to`` on
resume; abort leaves it at ``from``), and the intent is deleted. A result, or a ``<W>/head`` already at its commit,
that a replay finds in place is synced again first, since the run that wrote it may have failed its sync. A
decision retitle's result holds the decision's reply in the direction the plan finished, read from the blob the
plan installed, so a retry returns it without reading a commit that a later draft leaves unreachable. Once
the result exists a replay only finishes it in the direction of its stored reply [C-18]: after a resume's result,
``abort`` is ``write.result_recorded`` and ``resume`` finishes it; after an abort's result, which a replay with
``--abort`` killed before its intent went leaves, ``resume`` is ``write.result_recorded`` and ``abort`` finishes it,
so no replay reports the other direction than the one asked for. A stored reply that another plan wrote is
``write.record_invalid``, and nothing moves. A replay syncs the intent again before it moves any path, since the run
that created it may have failed its B2.
``resume`` refuses with ``write.checkout_changed`` when git's ``HEAD`` names another ref than the intent recorded,
or is detached at another commit, whether or not the result exists; ``abort`` always runs [FI-4]. A replay whose
project folder isn't the one the intent names is ``project.moved``, and nothing moves (design-v8.7 §1, Project
location).

:func:`begin_plan` with an ``op_id`` whose result exists returns that stored reply and touches nothing, before it
reads ``<W>/head`` or creates an intent (design-v8.7 §5 Restore, step 1); while ``<W>/intent`` still carries that
``op_id``, as a kill between the result and the intent's deletion leaves it, the call is ``write.interrupted``
instead, since the plan isn't finished until a replay deletes the intent. A plan with no path creates no intent:
``<W>/head`` moves to its goal, then its result is created. A plan's ``recheck`` runs right before the intent is
created, so a change it finds, such as a decision an editor moved, refuses the plan with nothing written; it runs
again right before the first path's install in that run, and a change it finds then, with nothing of the path
displaced, deletes the intent again and refuses the plan with nothing moved. B1 covers the objects the caller made
for ``to`` before the intent names them.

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
import stat
import tomllib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Protocol

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import (
    GitHead,
    IntentFormat,
    IntentRecord,
    PlanKind,
    PlanPath,
)
from benchhand_contracts.models.store.result_schema import (
    DecisionReply,
    Direction,
    ExplorationReply,
    Kind,
    PlanReply,
    RecoveredSlot,
    ResultRecord,
)
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.decisions import decision_names, named, parsed, reply_of, slug_of_name
from benchhand_core.project.explorations import (
    EXPLORATIONS_DIR,
    ROUND,
    ROUND_CLOSED,
    numbered_round,
    round_reply,
    sketch_names,
)
from benchhand_core.project.faults import fault_hook, fault_point
from benchhand_core.project.load import DECISIONS_DIR, load_toml
from benchhand_core.project.onepath import goal_kept
from benchhand_core.project.pause import pause
from benchhand_core.project.pending_save import settle_pending
from benchhand_core.project.plan_created import drop_witnesses, is_witnessed, links_refused, witness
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
from benchhand_core.project.settings import CONFIG_FILE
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
    move_back,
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
from benchhand_core.storage.atomic import NewFileHooks, sync_fd, write_new_at
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "ABORT",
    "CHECKOUT_CHANGED",
    "CONFLICT",
    "CROSS_DEVICE",
    "Directions",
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
    "begin_held",
    "begin_plan",
    "interrupted",
    "replay",
    "replay_directions",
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
    PlanKind.exploration_round: Kind.exploration,
}
_ABSENT = "absent"
_EVIDENCED = frozenset({PlanKind.decision_rename, PlanKind.exploration_round})
_WITNESSED = frozenset({PlanKind.exploration_round})
"""The plans whose intent is ``benchhand.intent/2``: its resume witnesses every file it installs, and its resume
refuses while a later round follows the round it still writes (bead bhn-hn71l)."""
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
    decision: DecisionReply | None = None
    stage: str | None = None
    """A flow loop back's stage once it finished, None for another plan or for the first stage."""
    exploration: ExplorationReply | None = None
    """An exploration round's reply once it finished on resume, None for another plan or on abort."""
    notes: tuple[Finding, ...] = field(default=(), kw_only=True)
    """The call's own warnings, such as a settlement's or a capture's, which aren't part of the plan's reply: a
    retry of the ``op_id`` gives the stored reply's ``findings`` and none of these."""


@dataclass(frozen=True)
class Directions:
    """Which directions a replay of the interrupted plan may take, as :func:`replay_directions` reads them:
    ``refused`` names each direction a replay would refuse before anything moves, with that refusal."""

    refused: dict[str, Finding]

    @property
    def possible(self) -> tuple[str, ...]:
        """The directions no refusal names, resume first."""
        return tuple(direction for direction in (RESUME, ABORT) if direction not in self.refused)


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
    limit: int = 0


class _MovedAway(Exception):
    """A decision retitle's live run found that an editor moved or removed a file of the plan that only the plan
    may remove: its decision, or a document it rewrites; or an exploration round's found a round past the one it
    still writes. The run settles its own changes back (:func:`_settle_moved`)."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.code)
        self.finding = finding


class _Unbegun(Exception):
    """The plan's ``recheck`` refused it right before its first install, with nothing of the path displaced."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.code)
        self.finding = finding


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
    goes to (T), and its paths, in the order it runs them. ``written`` are the objects the caller made for T, its
    commit, trees and blobs, which B1 covers before the intent names them; ``kept`` are blobs of the plan that
    neither D nor T holds, which the intent keeps reachable; ``recheck`` runs right before the intent is created,
    and a finding it returns refuses the plan with nothing written."""

    kind: PlanKind
    op_id: str
    start: pygit2.Oid
    goal: pygit2.Oid
    steps: Sequence[PlanStep]
    written: Sequence[pygit2.Oid] = ()
    kept: Sequence[pygit2.Oid] = ()
    recheck: Callable[[], Finding | None] | None = None


def begin_plan(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """Create ``<W>/intent`` for ``plan``, then run it to its goal. ``<W>/head`` must name the plan's start. An
    ``op_id`` whose result exists returns that stored reply and touches nothing. While another intent exists the
    call is ``write.interrupted``, and nothing is written."""
    try:
        with _locked(site):
            settled = settle_pending(site)
            if isinstance(settled, Finding):
                return settled
            return begin_held(site, plan)
    except StorageBusyError as busy:
        return busy.finding()


def begin_held(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """:func:`begin_plan` for a caller that holds the project's store lock and has settled a pending save, such as a
    retitle, which takes its draft, and is admitted by it, and plans it under the one lock (design-v8.7 §5
    Decisions, step 4): the stored reply of its ``op_id``, the interrupted plan that refuses it, or
    :func:`run_plan`."""
    pause("plan.begin")
    stored = read_result(site, plan.op_id)
    if stored is not None:
        return stored if isinstance(stored, Finding) else stored_reply(site, stored)
    found = read_intent(site)
    if found is not None:
        return found if isinstance(found, Finding) else _interrupted(found[1])
    return run_plan(site, plan)


def run_plan(site: PlanSite, plan: Plan) -> Replayed | Finding:
    """Create ``<W>/intent`` for ``plan`` and run it to its goal, for a caller that holds the project lock and has
    admitted the write: no intent is there, and ``<W>/head`` names the plan's start. A plan with no path, every path
    at its goal already, needs no intent: ``<W>/head`` moves to the goal, then the result is created. The plan's
    ``recheck`` runs before either; a change it finds right before the first install deletes the intent again
    (``_Unbegun``), and a retitle's file an editor moved away settles the run back (:func:`_settle_moved`)."""
    head = site.store.repo.references.get(site.state.ref("head"))
    if head is None or head.target != plan.start:
        raise ValueError("a write plan starts from the commit <W>/head names")
    if plan.recheck is not None and (changed := plan.recheck()) is not None:
        return changed
    if not plan.steps:
        return _no_paths(site, plan)
    drop_witnesses(site.folder)  # no intent is there, so no witness a kill left holds for any plan
    written = write_intent(site, _new_intent(site, plan), written=plan.written, kept=plan.kept)
    if isinstance(written, Finding):
        return written
    pause("intent.created")
    try:
        return _replay(site, RESUME, plan.recheck, live=True)
    except _Unbegun as refused:  # nothing moved: the plan goes as if it never began
        delete_ref(site.store, site.state.ref("intent"), written)
        drop_witnesses(site.folder)
        return refused.finding
    except _MovedAway as moved:
        return _settle_moved(site, moved.finding)


def _settle_moved(site: PlanSite, moved: Finding) -> Replayed | Finding:
    """A decision retitle whose live run found a file of its own moved away: every path is run back in the abort
    direction, which takes the new file and the rewrites back and recreates nothing an editor moved, and the intent
    then goes with no result, so the call is refused with nothing of the plan left and its ``op_id`` free. A path
    that stops keeps the intent for ``--resume`` or ``--abort``."""
    found = read_intent(site)
    if found is None or isinstance(found, Finding):
        return moved if found is None else found
    commit, intent = found
    entries = read_slots(site.folder, intent.plan_id)
    if isinstance(entries, Finding):
        return entries
    findings, stopped = _run_paths(site, (intent, entries), ABORT)
    if not stopped:
        delete_ref(site.store, site.state.ref("intent"), commit)
        drop_witnesses(site.folder)
    return Replayed(RESUME, False, (moved, *findings))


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
    ``<W>/intent`` still carries that ``op_id``, ``write.interrupted``; ``write.record_invalid`` for the reply of a
    decision that no plan wrote. A kill after the result was created and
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
            "format": (
                IntentFormat.benchhand_intent_2
                if plan.kind in _WITNESSED
                else IntentFormat.benchhand_intent_1
            ).value,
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


def replay(
    site: PlanSite,
    direction: str,
    *,
    check: Callable[[], Finding | None] | None = None,
    settled: list[Finding] | None = None,
) -> Replayed | Finding:
    """Finish the interrupted plan of ``<W>/intent`` in ``direction``, ``resume`` or ``abort``. With no intent the
    call is ``write.not_interrupted``, once the B2 of the intent's delete has run again, since the run that deleted
    it may have failed that barrier; an intent whose format this benchhand doesn't read is ``store.format_unknown``,
    and nothing moves. ``check`` runs first under the project lock, and a finding it returns, such as
    ``project.stale_open`` for a folder that became another worktree's while the call waited for the lock, refuses
    the replay before anything is settled or moved. A pending named save is settled next, as every mutator settles
    it, whichever the direction, and its findings are appended to ``settled`` when given. A failed B2 raises
    :class:`~benchhand_core.project.refs.RefSyncError`."""
    if direction not in (RESUME, ABORT):
        raise ValueError(f"a plan replays as {RESUME} or {ABORT}, not {direction!r}")
    try:
        with _locked(site):
            if check is not None and (stale := check()) is not None:
                return stale
            pending = settle_pending(site)
            if isinstance(pending, Finding):
                return pending
            if settled is not None:
                settled.extend(pending)
            return _replay(site, direction)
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
        "finished: `write.replay` with direction resume, or `benchhand replay --resume`, reaches its target, and "
        "direction abort, or `benchhand replay --abort`, goes back"
    )
    return _finding(INTERRUPTED, message, severity=Severity.warning)


def _replay(
    site: PlanSite, direction: str, recheck: Callable[[], Finding | None] | None = None, *, live: bool = False
) -> Replayed | Finding:
    found = read_intent(site)
    if found is None:
        # An earlier run may have deleted it and failed its B2: sync the delete again before saying so.
        sync_deleted(site.store, site.state.ref("intent"))
        return _finding(
            NOT_INTERRUPTED, "no write plan is interrupted in this worktree, so there is nothing to replay"
        )
    if isinstance(found, Finding):
        return found
    commit, intent = found
    ready = _before_moves(site, intent, direction)
    if isinstance(ready, Finding):
        return ready
    stored, entries = ready
    if not live:
        # The run that created the intent may have failed its B2: sync it before any path moves (design-v8.7 §5:
        # the intent, its B2, then the paths), so no power loss takes the record of a partial edit.
        sync_ref(site.store, site.state.ref("intent"))
    if stored is not None:
        # An earlier run may have created the result and failed its B2: sync it again before the intent goes.
        sync_ref(site.store, result_ref(site, intent.op_id))
        return _finish(site, commit, intent, stored)
    return _run_and_complete(site, (commit, intent, entries), direction, recheck, live=live)


def replay_directions(site: PlanSite) -> Directions | None:
    """Read-only: the directions a replay of the interrupted plan of ``<W>/intent`` may take, by the checks
    :func:`replay` makes before anything moves (:func:`_before_moves`, the same function), writing nothing and
    taking no lock: another project folder's intent, a stored result it can't read or of another plan, a stored
    reply in the other direction, a checkout change for resume, a slot record of the plan it can't read, and, for the
    resume with no stored reply of a decision retitle or a loop back, a file in ``decisions/`` other than the plan's
    that holds the decision's id; for an exploration round's ``benchhand.intent/2``, a write a later round depends on
    (:func:`_history_refusal`), which refuses the resume only while the abort may run (:func:`_later_round`), and
    the abort's file of the plan's bytes that the plan never published (:func:`_abort_first`). None when no plan is
    interrupted or the intent can't be read, which :func:`interrupted` names. A replay can still stop at a path
    that an editor changes meanwhile."""
    found = read_intent(site)
    if found is None or isinstance(found, Finding):
        return None
    intent = found[1]
    refused: dict[str, Finding] = {}
    for direction in (RESUME, ABORT):
        ready = _before_moves(site, intent, direction)
        if isinstance(ready, Finding):
            refused[direction] = ready
        elif ready[0] is None and (stops := _stops_first(site, (intent, ready[1]), direction)) is not None:
            refused[direction] = stops
    return Directions(refused)


def _stops_first(site: PlanSite, planned: tuple[IntentRecord, list[Slot]], direction: str) -> Finding | None:
    """Read-only, what stops a replay of ``planned`` in ``direction`` at its first path, before anything moves:
    another file of the decision's id (:func:`_id_elsewhere`), a resume's write a later round depends on while the
    abort may run (:func:`_later_round`), or what stops the abort before its first path (:func:`_abort_first`)."""
    intent = planned[0]
    try:
        return (
            _id_elsewhere(site, intent, direction, live=False)
            or _later_round(site, intent, direction, live=False)
            or next(iter(_abort_first(site, planned, direction)), None)
        )
    except PathOutsideError as outside:
        return path_outside(outside.path)


def _before_moves(
    site: PlanSite, intent: IntentRecord, direction: str
) -> tuple[ResultRecord | None, list[Slot]] | Finding:
    """Read-only, the checks a replay of ``intent`` in ``direction`` makes before anything moves, which
    :func:`replay_directions` makes too: what refuses it (:func:`_eligible`), else its stored result, and with none
    the plan's slots, read and validated, which its paths run on; a slot record it can't read refuses it. A stored
    result finishes the plan with no slot read."""
    stored, refused = _eligible(site, intent, direction)
    if refused is not None:
        return refused
    if stored is not None:
        return stored, []
    entries = read_slots(site.folder, intent.plan_id)
    return entries if isinstance(entries, Finding) else (None, entries)


def _eligible(
    site: PlanSite, intent: IntentRecord, direction: str
) -> tuple[ResultRecord | None, Finding | None]:
    """The stored result of ``intent``'s op_id, and what refuses its replay in ``direction`` before anything
    moves, or None when the replay may run."""
    if intent.project_path != site.project_path:
        return None, _elsewhere(site, intent)
    stored = read_result(site, intent.op_id)
    if isinstance(stored, Finding):
        return None, stored
    return stored, _refusal(site, intent, stored, direction)


def _refusal(
    site: PlanSite, intent: IntentRecord, stored: ResultRecord | None, direction: str
) -> Finding | None:
    """What refuses a replay of ``intent`` in ``direction`` before anything moves: a stored result of another plan,
    a stored reply in the other direction [C-18], or, for resume, a checkout change; None when the replay may
    run."""
    if stored is not None and stored.plan_id != intent.plan_id:
        return _not_this_plan(site, intent)
    recorded = (
        stored.reply.direction.value if stored is not None and isinstance(stored.reply, PlanReply) else None
    )
    if recorded is not None and recorded != direction:
        return _refuse_other(intent, recorded)
    if direction == RESUME:
        return _checkout_changed(site, intent, abort=recorded is None)
    return None


def _run_and_complete(
    site: PlanSite,
    found: tuple[pygit2.Oid, IntentRecord, list[Slot]],
    direction: str,
    recheck: Callable[[], Finding | None] | None,
    *,
    live: bool,
) -> Replayed | Finding:
    """Every path of the intent ``found`` names, on the plan's slots it holds, then the completion once none
    stopped."""
    commit, intent, entries = found
    findings, stopped = _run_paths(site, (intent, entries), direction, recheck, live=live)
    if stopped:
        return Replayed(direction, False, tuple(findings))
    return _complete(site, commit, intent, direction)


def _run_paths(
    site: PlanSite,
    planned: tuple[IntentRecord, list[Slot]],
    direction: str,
    recheck: Callable[[], Finding | None] | None = None,
    *,
    live: bool = False,
) -> tuple[list[Finding], bool]:
    """Every path of the intent ``planned`` names in plan order, on the plan's slots it holds, stopping at the first one that stops: the
    findings, and whether one stopped.
    ``recheck`` runs right before the first path's install. The resume of a retitle or a loop back checks where its
    decision is first, again right after it installs a decision file of its own, and again before it removes the old
    file (:func:`_id_elsewhere`): a file an editor gave the id meanwhile stops the run there, and the plan's file just
    installed is taken back, so the editor's file is the id's only one. An exploration round's ``benchhand.intent/2``
    resume checks before every path for a write a later round depends on (:func:`_later_round`), and its abort
    first for what stops it before any path changes (:func:`_abort_first`), then runs its paths in reverse plan
    order, so a round's fates go back before the round they name is removed. In a ``live`` run, a file of the plan
    that an editor moved away raises ``_MovedAway``."""
    intent, entries = planned
    findings: list[Finding] = []
    if kept := _abort_first(site, planned, direction):
        return kept, True
    paths = list(intent.plan)
    if direction == ABORT and _witnesses_all(intent):
        paths.reverse()
    for index, entry in enumerate(paths):
        if (refused := _before_path(site, intent, (index, entry), direction, live=live)) is not None:
            return [*findings, refused], True
        mine = [slot for slot in entries if slot.record.path == entry.path]
        sides = _sides(site, intent, entry, direction)
        found = _run_path(site, _Path(intent, entry, sides, mine, recheck if index == 0 else None, live))
        findings.extend(found)
        if any(finding.code in _STOPS for finding in found):
            return findings, True
        if (taken := _added_elsewhere(site, intent, entry, direction, live=live)) is not None:
            return [*findings, *taken], True
    return findings, False


def _witnesses_all(intent: PlanOwner) -> bool:
    """Whether ``intent`` is a ``benchhand.intent/2``, whose resume witnesses every file it installs: an intent
    ``benchhand.intent/1``, as a benchhand before bead bhn-hn71l wrote every one, replays as it did then."""
    return isinstance(intent, IntentRecord) and intent.format is IntentFormat.benchhand_intent_2


def _abort_first(site: PlanSite, planned: tuple[IntentRecord, list[Slot]], direction: str) -> list[Finding]:
    """For the abort of a ``benchhand.intent/2`` (:func:`_witnesses_all`), read-only, what stops it before any path
    changes: each file of the plan's bytes the plan never published (:func:`_not_published`), else a write a later
    round depends on (:func:`_history_refusal`). :func:`replay_directions` reads the same."""
    if direction != ABORT or not _witnesses_all(planned[0]):
        return []
    if kept := _not_published(site, planned):
        return kept
    history = _history_refusal(site, planned[0], ABORT)
    return [] if history is None else [history]


def _not_published(site: PlanSite, planned: tuple[IntentRecord, list[Slot]]) -> list[Finding]:
    """For the abort of a ``benchhand.intent/2``: each path that holds the plan's bytes in a file the plan never
    published there (:func:`_not_created_here`), found before any path changes, so the abort changes no path while
    one is there, and never removes a new round whose predecessor's fates it then can't undo (PR #1264 review r1,
    P3). The check as each path is displaced stays, for an edit meanwhile."""
    intent, entries = planned
    kept: list[Finding] = []
    for entry in intent.plan:
        sides = _sides(site, intent, entry, ABORT)
        step = _Path(intent, entry, sides, [slot for slot in entries if slot.record.path == entry.path])
        try:
            current = _current(site.folder, entry.path, sides.limit)
        except PathOutsideError:
            continue  # the run stops at this path, as write.path_outside
        if _not_created_here(site, step, current):
            why = "it holds the plan's bytes in a file the plan never put there, so it is kept, and no path was changed"
            kept.append(_conflict(entry.path, why))
    return kept


def _before_path(
    site: PlanSite, intent: IntentRecord, at: tuple[int, PlanPath], direction: str, *, live: bool
) -> Finding | None:
    """What stops a run right before the path ``at``, its index and entry: another file that holds the decision's
    id, checked before the first path and before the old file's deletion (:func:`_id_elsewhere`), or a resume's
    write a later round depends on, checked before every path (:func:`_later_round`)."""
    index, entry = at
    if (index == 0 or _own_deletion(intent, entry)) and (
        elsewhere := _id_elsewhere(site, intent, direction, live=live)
    ):
        return elsewhere
    return _later_round(site, intent, direction, live=live)


def _later_round(site: PlanSite, intent: IntentRecord, direction: str, *, live: bool) -> Finding | None:
    """For the resume of a ``benchhand.intent/2`` exploration round, live or a replay: a write still pending that a
    round numbered past every round the plan writes depends on, such as one an editor added while the plan was
    interrupted (:func:`_history_refusal`), while the abort may run, which then keeps that round's history. With the
    abort refused too, the resume runs as on ``/1``, never leaving a plan neither direction may finish (PR #1268
    review r1, P1). ``_MovedAway`` in a ``live`` run runs it back. An intent ``benchhand.intent/1`` resumes as a
    benchhand before bead bhn-hn71l resumed it."""
    if direction != RESUME or not _witnesses_all(intent):
        return None
    finding = _history_refusal(site, intent, RESUME)
    if finding is None or _abort_refused(site, intent) is not None:
        return None
    if live:
        raise _MovedAway(finding)
    return finding


def _abort_refused(site: PlanSite, intent: IntentRecord) -> Finding | None:
    """Read-only, what refuses the abort of ``intent`` before any path changes, as :func:`replay_directions` reads
    it: :func:`_before_moves`, then :func:`_abort_first`; None when it may run."""
    ready = _before_moves(site, intent, ABORT)
    if isinstance(ready, Finding):
        return ready
    if ready[0] is not None:
        return None  # a stored abort reply, which only finishes
    return next(iter(_abort_first(site, (intent, ready[1]), ABORT)), None)


def _history_refusal(site: PlanSite, intent: IntentRecord, direction: str) -> Finding | None:
    """For a ``benchhand.intent/2``, read-only: the first path a run in ``direction`` still has to write, not yet at
    its goal, that a round of the exploration numbered past every round the plan writes depends on. That round
    follows each round of the plan, so writing one breaks its history, and it may name a sketch the abort would
    remove. None while no such round is there, or no pending write is one of those (PR #1268 review r1, P1)."""
    if not _witnesses_all(intent):
        return None
    planned = [found for entry in intent.plan if (found := numbered_round(entry.path)) is not None]
    if not planned:
        return None
    folder, number = max(planned, key=lambda each: each[1])
    try:
        later = _rounds_past(site, folder, number)
        if not later:
            return None
        sketches = {
            f"{EXPLORATIONS_DIR}/{folder}/{sketch}"
            for path in later.values()
            for sketch in sketch_names(load_toml(site.folder, path, ROUND).document or {})
        }
        for entry in intent.plan:
            sides = _sides(site, intent, entry, direction)
            if _current(site.folder, entry.path, sides.limit).sha256 == sides.goal_sha256:
                continue
            removes_named = sides.goal == _ABSENT and entry.path in sketches
            if numbered_round(entry.path) is not None or removes_named:
                return _history_kept(entry, sides, folder, (number, max(later)))
    except PathOutsideError as outside:
        return path_outside(outside.path)
    return None


def _rounds_past(site: PlanSite, folder: str, number: int) -> dict[int, str]:
    """The path of each round of ``explorations/<folder>`` numbered past ``number``, by its number."""
    parts = (EXPLORATIONS_DIR, folder)
    with contained(site.folder, parts, f"{EXPLORATIONS_DIR}/{folder}") as fd:
        names = [] if fd is None else os.listdir(fd)
    found = {
        held[1]: path
        for name in names
        if (held := numbered_round(path := f"{EXPLORATIONS_DIR}/{folder}/{name}")) is not None
    }
    return {each: path for each, path in found.items() if each > number}


def _history_kept(entry: PlanPath, sides: _Sides, folder: str, numbers: tuple[int, int]) -> Finding:
    """The refusal of a run whose pending write ``entry`` the round ``numbers[1]`` of ``folder``, past the plan's
    round ``numbers[0]``, depends on: ``exploration.round_closed`` for a round the run replaces or removes, which is
    history then, and ``write.conflict`` for a round the resume adds or a sketch the abort removes. A resume's names
    ``--abort``, which it refuses only while the abort may run; an abort's names ``--resume``."""
    number, later = numbers
    if sides.direction == RESUME:
        closed = entry.expect != _ABSENT
        what = "replaces, so it is history" if closed else "adds"
        message = (
            f"round {later} of {folder} follows round {number}, which the interrupted plan {what}, and nothing more "
            "was written; run `benchhand replay --abort`"
        )
    else:
        closed = numbered_round(entry.path) is not None
        what = (
            "round the abort changes, which is history"
            if closed
            else "sketch it names, which the abort removes"
        )
        message = (
            f"round {later} of {folder} follows the plan's round {number} and depends on {entry.path}, a {what}, so "
            f"the abort was refused and nothing was changed; run `benchhand replay --resume`, which keeps round {later}"
        )
    if closed:
        return _finding(ROUND_CLOSED, message, path=entry.path)
    return _finding(CONFLICT, message, path=entry.path)


def _added_elsewhere(
    site: PlanSite, intent: IntentRecord, entry: PlanPath, direction: str, *, live: bool
) -> list[Finding] | None:
    """Right after the resume installed ``entry``, a decision file the plan adds: None while no other file holds
    its id. Else the plan's file is taken back, by the abort direction's steps for that path alone, which leave a file
    an editor changed meanwhile in place, and the findings are those steps' and the ``write.conflict`` that names the
    other file; the stage never moves past it, and the intent stays for another replay. In a ``live`` run it raises
    ``_MovedAway``, which runs the whole plan back."""
    if direction != RESUME or entry.target == _ABSENT or entry.path not in _own_decision_paths(intent):
        return None
    elsewhere = _id_elsewhere(site, intent, direction, live=live)
    if elsewhere is None:
        return None
    slots = read_slots(site.folder, intent.plan_id)
    if isinstance(slots, Finding):
        return [slots, elsewhere]
    mine = [slot for slot in slots if slot.record.path == entry.path]
    back = _run_path(site, _Path(intent, entry, _sides(site, intent, entry, ABORT), mine))
    return [*back, elsewhere]


def _id_elsewhere(site: PlanSite, intent: IntentRecord, direction: str, *, live: bool) -> Finding | None:
    """For the resume of a plan that adds a decision file, a retitle or a loop back: ``write.conflict`` when a file
    in ``decisions/`` other than the plan's own ones holds the decision's id, as when an editor moved a retitle's new
    file to a third slug, or wrote a decision of that number under another slug, while the plan was interrupted, so
    the resume makes no second file of the id; ``_MovedAway`` in a ``live`` run."""
    own = _own_decision_paths(intent)
    if direction != RESUME or not own:
        return None
    identifier = PurePosixPath(own[0]).name[:6]
    try:
        held = [f"{DECISIONS_DIR}/{name}" for name in named(decision_names(site.folder), identifier)]
    except PathOutsideError as outside:
        return path_outside(outside.path)
    other = next((path for path in held if path not in own), None)
    if other is None:
        return None
    finding = _conflict(
        other, f"it holds {identifier} too: an editor moved the decision there, so nothing was recreated"
    )
    if live:
        raise _MovedAway(finding)
    return finding


_ID_PLANS = frozenset({PlanKind.decision_rename, PlanKind.flow_loop_back})
"""The plans that add a decision file under an id: a retitle's new file, and a loop back's new decision."""


def _own_decision_paths(intent: IntentRecord) -> list[str]:
    """The decision files a plan adds or removes: a retitle's new one and old one, or a loop back's new one; none
    for another plan."""
    if intent.kind not in _ID_PLANS:
        return []
    return [
        entry.path
        for entry in intent.plan
        if (entry.expect == _ABSENT) != (entry.target == _ABSENT)
        and PurePosixPath(entry.path).parent.as_posix() == DECISIONS_DIR
        and slug_of_name(PurePosixPath(entry.path).name) is not None
    ]


def run_path(site: PlanSite, owner: PlanOwner, entry: PlanPath) -> list[Finding] | Finding:
    """Steps 0 to 5 of one path of ``owner``'s plan in the resume direction, under the project lock the caller
    holds: the findings it gives, empty when the path reached its goal. Slot records that can't be read are the
    refusal, and nothing moves."""
    entries = read_slots(site.folder, owner.plan_id)
    if isinstance(entries, Finding):
        return entries
    mine = [slot for slot in entries if slot.record.path == entry.path]
    return _run_path(site, _Path(owner, entry, _sides(site, owner, entry, RESUME), mine))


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


def _refuse_other(intent: IntentRecord, recorded: str) -> Finding:
    """``write.result_recorded`` for a replay in the other direction than the reply the plan stored: the files are
    already at that reply's side, so only a replay in its direction finishes it, and nothing was changed."""
    message = (
        f"the {intent.kind.value} (op_id {intent.op_id}) already stored its {recorded} reply, so it can only be "
        f"finished that way, and nothing was changed: run `benchhand replay --{recorded}`"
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
    (start_sha256, start_size), (goal_sha256, goal_size) = _side(repo, start), _side(repo, goal)
    return _Sides(
        start, goal, start_sha256, goal_sha256, goal_mode, held_by, direction, max(start_size, goal_size)
    )


def _side(repo: pygit2.Repository, side: str) -> tuple[str | None, int]:
    """The sha256 of the blob ``side``'s bytes and their size, or None and 0 for ``absent``."""
    if side == _ABSENT:
        return None, 0
    blob = repo[pygit2.Oid(hex=side)]
    assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
    return hashlib.sha256(blob.data).hexdigest(), blob.size


def _path_limit(repo: pygit2.Repository, entry: PlanPath) -> int:
    """The most bytes a read of ``entry``'s path takes: the size of its larger side."""
    return max(_side(repo, entry.expect)[1], _side(repo, entry.target)[1])


# One path


@dataclass(frozen=True)
class _Path:
    """One path of a run: the plan that owns it, an intent or a named save's worktree plan, its entry, its sides in
    the run's direction, the plan's slots of it, and the ``recheck`` that runs right before its install, the first
    path's only."""

    intent: PlanOwner
    entry: PlanPath
    sides: _Sides
    mine: list[Slot]
    recheck: Callable[[], Finding | None] | None = None
    live: bool = False


def _run_path(site: PlanSite, step: _Path) -> list[Finding]:
    """Steps 0 to 5 for one path, given the plan's slots of it; the findings it gives, empty when the path reached
    its goal. Each fault point crossed meanwhile pauses as ``<name>(<path>)``."""
    try:
        with fault_hook(lambda name: pause(f"{name}({step.entry.path})")):
            return _steps(site, step)
    except PathOutsideError as outside:
        return [path_outside(outside.path)]


def _steps(site: PlanSite, step: _Path) -> list[Finding]:
    entry, sides = step.entry, step.sides
    settled, held = _settle_mine(site, step)
    if settled:
        return settled
    current = _current(site.folder, entry.path, sides.limit)
    fault_point("classified")
    own = _needs_evidence(step.intent, entry)
    if current.sha256 is None and own and not held:
        return _not_removed_here(step)
    if _not_created_here(site, step, current):
        why = "it holds the plan's bytes in a file the plan never put there, so it is kept"
        return [_conflict(entry.path, why)]
    if current.sha256 == sides.goal_sha256:
        # An earlier run may have put the path there and failed before its folder sync: sync it before the
        # completion retires the intent, so no power loss brings the old entry back with no intent to undo it.
        sync_nearest(site.folder, entry.path)
        return []
    if current.sha256 is not None and current.sha256 != sides.start_sha256:
        return [
            _conflict(entry.path, "its bytes are neither the plan's start nor its goal, so nothing was moved")
        ]
    if current.sha256 is not None and (stopped := _displace_start(site, step, current, own)) is not None:
        return stopped
    if sides.goal == _ABSENT:
        _prune(site, step.intent, entry.path, sides)
        return []
    if step.recheck is not None and (changed := step.recheck()) is not None:
        if current.sha256 is None:  # nothing of the path was displaced, so nothing moved
            raise _Unbegun(changed)
        return [changed]
    return _install(site, step.intent, entry.path, sides)


def _displace_start(site: PlanSite, step: _Path, current: Observed, own: bool) -> list[Finding] | None:
    """Steps 2 and 3 for a path that holds start: the findings that stop the path, or None to go on. A file the
    plan deletes as its own that went between the classification and the rename is no deletion of the plan's."""
    sides = step.sides
    assert current.mode is not None and sides.start_sha256 is not None  # a regular file holding start
    displaced = _displace(site, step.intent, step.entry.path, sides, current.mode)
    if isinstance(displaced, Finding):
        return [displaced]
    if displaced is None:
        return _not_removed_here(step) if own else None
    if (
        _needs_witness(site, step)
        and _witnesses_all(step.intent)
        and not _witnessed(site, step, displaced.file)
    ):
        return [
            _put_back(
                displaced, "an editor saved the plan's bytes there as benchhand moved it, so it is kept"
            )
        ]
    mismatch = _check(displaced, sides.limit)
    return None if mismatch is None else [mismatch]


def _identity(path: Path) -> tuple[int, int] | None:
    """The device and inode of the regular file at ``path``, following no link; None for anything else."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return (info.st_dev, info.st_ino) if stat.S_ISREG(info.st_mode) else None


def _put_back(slot: Slot, why: str) -> Finding:
    """A file the abort displaced that the plan never published goes back to its path, the same file by the
    no-replace rename where there is one, else linked, never over anything there, as ``write.conflict``; while it
    can't, it stays in its slot, which the conflict names."""
    if not (move_back(slot) or put_back_other(slot)) or os.path.lexists(slot.file):
        return _conflict(slot.record.path, why, slot)
    remove_unfilled(slot, empty_folder=True)
    return _conflict(slot.record.path, why)


def _settle_mine(site: PlanSite, step: _Path) -> tuple[list[Finding], bool]:
    """Step 0 for the plan's slots of a path, and whether one of them holds the path's file as the plan displaced
    it: filled, and checked equal to its start. A filled slot with no check record has both folders of its rename
    synced first. A slot record whose rename never happened is removed, and is no such evidence. A ``/2`` abort's
    filled slot with no check record holds a file the plan published only when its witness is that file
    (:func:`_unwitnessed`): a kill between the rename and that check leaves an editor's file there, which goes back
    to its path as ``write.conflict``, whichever direction settles it (PR #1268 review r1, P1)."""
    found: list[Finding] = []
    held = False
    for slot in step.mine:
        if slot.check is not None:
            held = held or (slot.check.equals_start and slot.filled())
            continue
        if not slot.filled():
            remove_unfilled(slot, empty_folder=os.path.lexists(slot.slot_dir))
            continue
        # The run that filled it may have failed between its rename and either folder sync: sync both before the
        # check is recorded, so no power loss takes the displaced file's only name once the intent goes.
        sync_displaced(slot)
        if _unwitnessed(site, step, slot):
            found.append(
                _put_back(slot, "an editor saved the plan's bytes there as benchhand moved it, so it is kept")
            )
            continue
        mismatch = _check(slot, step.sides.limit)
        if mismatch is not None:
            found.append(mismatch)
        held = held or mismatch is None
    return found, held


def _unwitnessed(site: PlanSite, step: _Path, slot: Slot) -> bool:
    """Whether ``slot``, a ``/2`` abort's displacement of the path of ``step``, holds a file the plan never published
    there, though the abort displaces only the one it did (:func:`_published_only`)."""
    return (
        slot.record.direction.value == ABORT
        and _witnesses_all(step.intent)
        and _published_only(site, step.intent, step.entry)
        and not _witnessed(site, step, slot.file)
    )


def _not_removed_here(step: _Path) -> list[Finding]:
    """A file of a decision retitle absent though no slot of the plan holds it: an editor moved or removed it, the
    decision before the plan's deletion or a document before its rewrite. Resume refuses it, and recreates
    nothing, ``_MovedAway`` in a live run; abort has nothing of its own to put back."""
    if step.sides.direction == ABORT:
        return []
    finding = _conflict(
        step.entry.path, "it was gone before the plan moved it: an editor moved or removed it"
    )
    if step.live:
        raise _MovedAway(finding)
    return [finding]


def _own_deletion(intent: PlanOwner, entry: PlanPath) -> bool:
    """Whether the path is the old file a decision retitle deletes."""
    return _needs_evidence(intent, entry) and entry.target == _ABSENT


def _needs_evidence(intent: PlanOwner, entry: PlanPath) -> bool:
    """Whether the path is a file a decision retitle or an exploration round found there, its old file or a file it
    rewrites, whose absence counts as the plan's own only when a slot of the plan holds it: a round an editor moved
    away is never recreated. A restore keeps the general rule: an absent path is filled."""
    return intent.kind in _EVIDENCED and entry.expect != _ABSENT


def _current(folder: Path, path: str, limit: int) -> Observed:
    """What the path holds, read through its folder's descriptor and no further than ``limit``: nothing when a
    folder above it is missing."""
    parts = PurePosixPath(path).parts
    with contained(folder, parts[:-1], path) as fd:
        return Observed(None) if fd is None else observe_at(fd, parts[-1], limit)


def _conflict(path: str, why: str, slot: Slot | None = None) -> Finding:
    where = "" if slot is None else f"; the bytes benchhand displaced are kept in {slot.shown}"
    message = (
        f"{path} changed while the plan ran: {why}{where}. Move your file aside, or make it equal the start or the "
        "goal, then run `benchhand replay --resume` or `benchhand replay --abort`"
    )
    return _finding(CONFLICT, message, path=path)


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


def _check(slot: Slot, limit: int) -> Finding | None:
    """Step 3: hash the slot, no further than ``limit``; on a mismatch link it back to the path and keep the slot's
    name; then the check record. A mismatch is ``write.conflict``, and so is a displaced entry that isn't a regular
    file, which is put back."""
    if not is_regular(slot.file):
        return _displaced_other(slot)
    checked = check(slot, limit)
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
    """Step 4: the goal's bytes, created only, at the plan's mode, in the path's folder as the descriptor that
    opened each folder above it, and made each missing one, with no link followed, holds it. That folder is
    checked to be still the one at the path (:func:`_still_in_place`) once it is opened, again right before the
    rename or the link that publishes the goal, so a folder moved out of the project while the goal was staged gets
    nothing, and again after it (:func:`_publish`). A file system with no no-replace rename keeps the goal's other
    name beside the plan's slots, as ``write.goal_kept``."""
    blob = site.store.repo[pygit2.Oid(hex=sides.goal)]
    assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
    parts = PurePosixPath(path).parts
    try:
        with contained(site.folder, parts[:-1], path, create=True, sync_above=True) as folder_fd:
            # every folder above the path is a real one, and each that holds one of them is synced
            assert folder_fd is not None  # each missing folder was made
            fault_point("folder.opened")
            _still_in_place(site, parts, path, folder_fd)
            kept = _publish(site, (intent, path, sides), folder_fd, blob.data)
    except FileExistsError:
        return [_conflict(path, "an editor created it before benchhand installed the goal, and it is kept")]
    except OSError as failed:
        if failed.errno != errno.EXDEV:
            raise
        return [cross_device(path)]
    fault_point("installed")
    return [] if kept is None else [goal_kept(site.folder, path, kept)]


def _publish(
    site: PlanSite, install: tuple[PlanOwner, str, _Sides], folder_fd: int, data: bytes
) -> Path | None:
    """Publish the goal ``data`` of ``install``, its plan, path and sides, in the open folder ``folder_fd``, checked
    in place right before the rename or link that publishes it and right after. A folder that detached after the
    publication is ``write.path_outside``, and the file stays in it: an editor may have saved over it in place since,
    so benchhand can't tell its own bytes from theirs and never removes it (bead bhn-5trm5)."""
    intent, path, sides = install
    parts = PurePosixPath(path).parts
    hooks = NewFileHooks(
        keep=lambda: retained_goal(site.folder, PlanRef(intent.plan_id), path),
        before=_witness(site, intent, path, sides, folder_fd),
        publishing=lambda: _still_in_place(site, parts, path, folder_fd),
    )
    kept = write_new_at(folder_fd, site.folder / path, data, mode=sides.goal_mode, hooks=hooks)
    _still_in_place(site, parts, path, folder_fd)
    return kept


def _witness(
    site: PlanSite, intent: PlanOwner, path: str, sides: _Sides, folder_fd: int
) -> Callable[[str], None] | None:
    """The witness of a file an intent's resume creates where its plan expects none, or installs at any path of a
    ``benchhand.intent/2`` (:func:`_witnesses_all`), which its abort needs to remove or displace it
    (:mod:`~benchhand_core.project.plan_created`); None for any other install."""
    if not isinstance(intent, IntentRecord) or sides.direction != RESUME:
        return None
    if sides.start != _ABSENT and not _witnesses_all(intent):
        return None
    return witness(site.folder, intent.plan_id, path, folder_fd, mark_refusal=_witnesses_all(intent))


def _not_created_here(site: PlanSite, step: _Path, current: Observed) -> bool:
    """Whether an abort meets the plan's bytes, at a path its plan expects absent or at any path of a
    ``benchhand.intent/2`` (:func:`_witnesses_all`), in a file the plan never published there, such as a copy an
    editor made or saved, or one a copy of the project folder made anew: the abort keeps it as a conflict, so it
    never removes or displaces a file the plan didn't write, even one equal to its own. A path already at the
    abort's goal, such as a round whose plan leaves its bytes as they are, needs no witness (PR #1268 review r1, P1)."""
    return (
        _needs_witness(site, step)
        and current.sha256 is not None
        and current.sha256 == step.sides.start_sha256
        and current.sha256 != step.sides.goal_sha256
        and not _witnessed_identity(site, step, current.identity)
    )


def _needs_witness(site: PlanSite, step: _Path) -> bool:
    """Whether an abort of the path removes or displaces the plan's bytes only from the file the plan published
    there (:func:`_published_only`)."""
    return step.sides.direction == ABORT and _published_only(site, step.intent, step.entry)


def _published_only(site: PlanSite, intent: PlanOwner, entry: PlanPath) -> bool:
    """Whether an abort of ``entry`` takes the plan's bytes only from the file the plan published there: a path the
    plan expects absent, as on ``/1``, or any path of a ``benchhand.intent/2`` whose resume could link every
    witness. A ``/2`` resume on a file system that refused a witness's link says so before it publishes the file
    (:func:`~benchhand_core.project.plan_created.links_refused`), and its abort then runs a rewritten path as
    ``/1``'s does (PR #1268 review r1, P1)."""
    if not isinstance(intent, IntentRecord):
        return False
    if entry.expect == _ABSENT:
        return True
    return _witnesses_all(intent) and not links_refused(site.folder, intent.plan_id)


def _witnessed(site: PlanSite, step: _Path, file: Path) -> bool:
    """Whether the regular file at ``file``, a slot's, is the one the plan published at the path of ``step``."""
    return _witnessed_identity(site, step, _identity(file))


def _witnessed_identity(site: PlanSite, step: _Path, identity: tuple[int, int] | None) -> bool:
    assert isinstance(step.intent, IntentRecord)  # only an intent's install is witnessed
    return is_witnessed(site.folder, step.intent.plan_id, step.entry.path, identity)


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
    limits = {entry.path: _path_limit(site.store.repo, entry) for entry in intent.plan}
    recovered = [
        RecoveredSlot(path=slot.record.path, slot=slot.shown)
        for slot in entries
        if observe(slot.file, limits.get(slot.record.path, 0)).sha256 not in (None, OTHER, slot.record.start)
    ]
    to = intent.to if direction == RESUME else intent.from_
    result = ResultRecord(
        format="benchhand.result/1",
        op_id=intent.op_id,
        kind=_RESULT_KIND[intent.kind],
        plan_id=intent.plan_id,
        at=utc_now(),
        reply=PlanReply(
            direction=Direction(direction),
            to=to,
            recovered=recovered,
            recovered_omitted=0,
            decision=_decision(site, intent, direction),
            stage=_stage(site, intent, direction),
            exploration=_exploration(site, intent, direction),
        ),
    )
    stored = write_result(site, result)
    if isinstance(stored, Finding):
        return stored
    pause("result.created")
    return _finish(site, commit, intent, stored)


def _decision(site: PlanSite, intent: IntentRecord, direction: str) -> DecisionReply | None:
    """A decision retitle's reply in ``direction``: the decision file the plan installs there, the new one on
    resume and the old one on abort, read from its blob, with the documents whose links changed on resume; a flow
    loop back's, the decision it adds, on resume only. None for another plan, or a blob that holds no decision of
    its file name's id."""
    if intent.kind not in (PlanKind.decision_rename, PlanKind.flow_loop_back):
        return None
    for entry in intent.plan:
        before, after = (entry.expect, entry.target) if direction == RESUME else (entry.target, entry.expect)
        name = PurePosixPath(entry.path).name
        slug = slug_of_name(name)
        if before != _ABSENT or after == _ABSENT or slug is None:
            continue
        blob = site.store.repo[pygit2.Oid(hex=after)]
        assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
        current = parsed(entry.path, slug, blob.data, name[:6])
        if isinstance(current, Finding):
            return None
        if intent.kind is PlanKind.flow_loop_back:
            return reply_of(current, created=True)
        both = [step.path for step in intent.plan if _ABSENT not in (step.expect, step.target)]
        return reply_of(current, created=False, rewritten=both if direction == RESUME else ())
    return None


def _stage(site: PlanSite, intent: IntentRecord, direction: str) -> str | None:
    """A flow loop back's stage in ``direction``: ``[flow] stage`` of the ``benchhand.toml`` the plan installs
    there, read from its blob; None for another plan, or a ``benchhand.toml`` that names no stage."""
    if intent.kind is not PlanKind.flow_loop_back:
        return None
    for entry in intent.plan:
        side = entry.target if direction == RESUME else entry.expect
        if entry.path != CONFIG_FILE or side == _ABSENT:
            continue
        blob = site.store.repo[pygit2.Oid(hex=side)]
        assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
        try:
            settings = tomllib.loads(blob.data.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return None
        flow = settings.get("flow")
        stage = flow.get("stage") if isinstance(flow, dict) else None
        return stage if isinstance(stage, str) else None
    return None


def _exploration(site: PlanSite, intent: IntentRecord, direction: str) -> ExplorationReply | None:
    """An exploration round plan's reply on resume: the round it writes, read from the blob it installs
    (:func:`~benchhand_core.project.explorations.round_reply`); None for another plan, and on abort, which writes no
    round."""
    if intent.kind is not PlanKind.exploration_round or direction != RESUME:
        return None
    repo = site.store.repo

    def data(blob: str) -> bytes:
        found = repo[pygit2.Oid(hex=blob)]
        assert isinstance(found, pygit2.Blob)  # a plan's side is a blob id
        return found.data

    steps = [(entry.path, entry.expect == _ABSENT, entry.target) for entry in intent.plan]
    return round_reply(
        [(path, created, None if target == _ABSENT else data(target)) for path, created, target in steps]
    )


def _finish(
    site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, stored: ResultRecord
) -> Replayed | Finding:
    """Move ``<W>/head`` to the stored reply's commit by matching update, then delete the intent. A stored reply of
    another plan moves nothing."""
    if stored.plan_id != intent.plan_id or not isinstance(stored.reply, PlanReply):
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
    drop_witnesses(site.folder)
    return _reply(site, stored)


def _reply(site: PlanSite, stored: ResultRecord) -> Replayed | Finding:
    """The stored reply of a finished plan, as its run gave it, with ``write.goal_kept`` for each goal name a link
    install of the plan kept that is still there: a replay after a kill finds the path at its goal and installs
    nothing, so the names are read from ``.benchhand/recovered/``, not from the run. The reply of a decision that
    no plan wrote is ``write.record_invalid``: its ``op_id`` names another operation."""
    if not isinstance(stored.reply, PlanReply):
        name = result_ref(site, stored.op_id)
        message = f"{name} is the reply of a decision write, not of a write plan, so nothing was changed"
        return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)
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
    return Replayed(
        stored.reply.direction.value,
        True,
        tuple(findings),
        stored.reply.to,
        stored.reply.decision,
        stored.reply.stage,
        exploration=stored.reply.exploration,
    )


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


def _checkout_changed(site: PlanSite, intent: IntentRecord, *, abort: bool) -> Finding | None:
    """``write.checkout_changed`` when ``HEAD`` names another ref than the intent recorded, or is detached at
    another commit; a commit on the recorded branch isn't a change. The text names abort only when ``abort`` says
    it may run: a stored resume reply rules it out."""
    recorded = intent.git_head
    now = _git_head(site.store.repo)
    if now.ref == recorded.ref and (now.ref is not None or now.oid == recorded.oid):
        return None
    otherwise = (
        ", or run `benchhand replay --abort`" if abort else "; it stored its resume, so abort can't run"
    )
    message = (
        f"git's HEAD names {_head_name(now)}, and the interrupted plan started on {_head_name(recorded)}; run git "
        f"switch back to it and run `benchhand replay --resume`{otherwise}"
    )
    return _finding(CHECKOUT_CHANGED, message)


def _head_name(head: GitHead) -> str:
    return head.ref if head.ref is not None else f"the detached commit {head.oid}"
