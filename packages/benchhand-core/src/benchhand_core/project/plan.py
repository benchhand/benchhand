# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The write-plan engine for multi-file plans (design-v8.7 §5 Write plans; bead bhn-gp6tx.2) [FI-1 to FI-4, C-18].

A plan lists, per path, ``expect`` and ``target``, each a blob id or absent, and the mode an install of each side
gives the file. :func:`begin_plan` creates ``<W>/intent``, create-only, and runs the plan to its target; a kill
leaves the intent, and :func:`replay` with ``resume`` or ``abort`` finishes it from whatever state it reached.
*Resume* goes from ``start = expect`` to ``goal = target``, *abort* from ``start = target`` to ``goal = expect``.
Everything runs under the project's store lock. Each path, in plan order:

0. **Settle** each slot record of the path with no check record: run step 3 on it against its recorded start,
   whatever the direction. A record whose rename never happened names only benchhand's own file and is removed.
1. **Classify** by the bytes X at the path: X = goal is done; X = start, or X absent, runs steps 2 to 4; anything
   else is ``write.conflict``, and nothing moves.
2. **Displace** (skipped when X is absent): the slot record, synced, then ``mkdir`` of a fresh slot folder, then the
   rename of the path into it. No slot is reused, and a slot is never deleted.
3. **Check**: a displaced file that differs from start is linked back to the path, and the slot keeps its name
   [FI-1]; then the check record, synced. A mismatch is ``write.conflict`` naming the path and the slot.
4. **Install** the goal with ``write_new`` at the plan's mode; an editor that recreated the path keeps it, as
   ``write.conflict``. A deletion installs nothing.
5. Remove a folder only when it is empty and absent from the goal's tree.

Every step works only below the project folder: each folder above a path is checked with ``lstat`` just before
the step touches it, the put-back of a replay included, and one that is a link, or not a folder, is
``write.path_outside``, and nothing moves there. This guards against a checkout or a folder change that left a link
on the way, not against a process that swaps one in between the check and the step (ADR-0026). The first path that
stops, with ``write.conflict``, ``write.path_outside`` or ``write.cross_device``, stops the run: no later path is
written, and the intent stays.

**Completion**, once no path conflicts: every slot is hashed again and stays; one whose bytes differ from its start
is named as ``write.recovered``. Then the result ``<P>/results/<wt>/<op_id>`` is created, ``<W>/head`` is moved by
matching update to the goal commit (``to`` on resume; abort leaves it at ``from``), and the intent is deleted. Once
the result exists a replay only resumes: ``abort`` is ``write.result_recorded``, and ``resume`` finishes the
stored reply [C-18]. A stored reply that another plan wrote is ``store.record_invalid``, and nothing moves.
``resume`` refuses with ``write.checkout_changed`` when git's ``HEAD`` names another ref than the intent recorded,
or is detached at another commit, whether or not the result exists; ``abort`` always runs [FI-4].

:func:`begin_plan` with an ``op_id`` whose result exists returns that stored reply and touches nothing, before it
reads ``<W>/head`` or creates an intent (design-v8.7 §5 Restore, step 1).

Each step boundary calls :func:`~benchhand_core.project.pause.pause` with its name, such as ``displaced(a)``, for
the kill and race tests."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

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
from benchhand_contracts.models.store.slot_check_schema import SlotCheckRecord
from benchhand_contracts.models.store.slot_schema import SlotRecord

from benchhand_core.project.pause import pause
from benchhand_core.project.plan_records import (
    PLAN_TOO_LARGE,
    RECORD_INVALID,
    RECOVERED_FOLDER,
    PlanSite,
    SlotEntry,
    plan_folder,
    read_intent,
    read_result,
    read_slots,
    result_ref,
    utc_now,
    write_check,
    write_intent,
    write_result,
    write_slot_record,
)
from benchhand_core.project.refs import delete_ref, update_ref
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.atomic import sync_folder, write_new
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
    "PlanStep",
    "Replayed",
    "begin_plan",
    "interrupted",
    "replay",
]

RESUME = "resume"
ABORT = "abort"
CONFLICT = "write.conflict"
INTERRUPTED = "write.interrupted"
RECOVERED = "write.recovered"
RESULT_RECORDED = "write.result_recorded"
CHECKOUT_CHANGED = "write.checkout_changed"
CROSS_DEVICE = "write.cross_device"
NOT_INTERRUPTED = "write.not_interrupted"
PATH_OUTSIDE = "write.path_outside"

_RESULT_KIND = {
    PlanKind.restore: Kind.restore,
    PlanKind.decision_rename: Kind.decision,
    PlanKind.flow_loop_back: Kind.flow,
}
_OTHER = "other"  # what is at a path that isn't a regular file: never a plan's start or goal
_ABSENT = "absent"
_STOPS = frozenset({CONFLICT, CROSS_DEVICE, PATH_OUTSIDE})
_NOT_A_NAME = frozenset({"", ".", ".."})


class _OutsideError(Exception):
    """A folder above the plan path ``path`` is a link or not a folder, so a step there could leave the project."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


@dataclass(frozen=True)
class PlanStep:
    """One path of a plan: ``expect`` and ``target``, each a blob id or None for no file, and the mode an install
    of each side gives the file, None for an absent side."""

    path: str
    expect: pygit2.Oid | None
    target: pygit2.Oid | None
    expect_mode: int | None = None
    target_mode: int | None = None


@dataclass(frozen=True)
class Replayed:
    """What a run or replay of a plan did. ``finished`` is true once the intent is gone, and ``to`` is then the
    commit ``<W>/head`` names. ``findings`` are its ``write.conflict`` and ``write.recovered`` findings; with a
    conflict the intent stays, and a replay goes on from there."""

    direction: str
    finished: bool
    findings: tuple[Finding, ...]
    to: str | None = None


@dataclass(frozen=True)
class _Sides:
    """A path's start and goal in one direction, as blob ids or ``absent``, and the goal's mode."""

    start: str
    goal: str
    start_mode: int | None
    goal_mode: int | None
    held_by: str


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
            pause("plan.begin")
            stored = read_result(site, plan.op_id)
            if stored is not None:
                return stored if isinstance(stored, Finding) else _reply(stored)
            found = read_intent(site)
            if found is not None:
                return found if isinstance(found, Finding) else _interrupted(found[1])
            head = site.store.repo.references.get(site.state.ref("head"))
            if head is None or head.target != plan.start:
                raise ValueError("a write plan starts from the commit <W>/head names")
            written = write_intent(site, _new_intent(site, plan))
            if isinstance(written, Finding):
                return written
            pause("intent.created")
            return _replay(site, RESUME)
    except StorageBusyError as busy:
        return busy.finding()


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
        return _finish(site, commit, intent, stored)
    return _run(site, commit, intent, direction)


def _run(site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, direction: str) -> Replayed | Finding:
    """Every path in plan order, stopping at the first one that stops, then completion."""
    entries = read_slots(site, intent.plan_id)
    if isinstance(entries, Finding):
        return entries
    findings: list[Finding] = []
    for entry in intent.plan:
        unchecked = [slot for slot in entries if slot.record.path == entry.path and slot.check is None]
        found = _run_path(site, intent, entry, _sides(intent, entry, direction), unchecked)
        findings.extend(found)
        if any(finding.code in _STOPS for finding in found):
            return Replayed(direction, False, tuple(findings))
    return _complete(site, commit, intent, direction)


def _not_this_plan(site: PlanSite, intent: IntentRecord) -> Finding:
    """``store.record_invalid`` for a stored result of the intent's ``op_id`` that another plan wrote."""
    name = result_ref(site, intent.op_id)
    message = (
        f"{name} is the reply of another plan than the interrupted {intent.kind.value} (plan {intent.plan_id}), "
        "so nothing was changed; it is benchhand's own record"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)


def _refuse_abort(intent: IntentRecord) -> Finding:
    message = (
        f"the {intent.kind.value} (op_id {intent.op_id}) already stored its reply, so it can only be finished: "
        "replay it with --resume"
    )
    return _finding(RESULT_RECORDED, message)


def _sides(intent: IntentRecord, entry: PlanPath, direction: str) -> _Sides:
    expect_mode = None if entry.expect_mode is None else entry.expect_mode.root
    target_mode = None if entry.target_mode is None else entry.target_mode.root
    if direction == RESUME:
        return _Sides(entry.expect, entry.target, expect_mode, target_mode, intent.from_)
    return _Sides(entry.target, entry.expect, target_mode, expect_mode, intent.to)


# One path


def _run_path(
    site: PlanSite, intent: IntentRecord, entry: PlanPath, sides: _Sides, unchecked: list[SlotEntry]
) -> list[Finding]:
    """Steps 0 to 5 for one path; the findings it gives, empty when the path reached its goal."""
    try:
        return _steps(site, intent, entry, sides, unchecked)
    except _OutsideError as outside:
        message = (
            f"a folder above {outside.path} is a link or not a folder, so the plan could write outside the project "
            "there, and nothing moved; make it a real folder again, then replay with --resume or --abort"
        )
        return [_finding(PATH_OUTSIDE, message, path=outside.path)]


def _steps(
    site: PlanSite, intent: IntentRecord, entry: PlanPath, sides: _Sides, unchecked: list[SlotEntry]
) -> list[Finding]:
    settled = [found for slot in unchecked if (found := _settle(site, slot)) is not None]
    if settled:
        return settled
    current = _current(_path(site, entry.path))
    pause(f"classified({entry.path})")
    if current == sides.goal:
        return []
    if current not in (sides.start, _ABSENT):
        return [
            _conflict(entry.path, "its bytes are neither the plan's start nor its goal, so nothing was moved")
        ]
    if current != _ABSENT:
        displaced = _displace(site, intent, entry, sides)
        if isinstance(displaced, Finding):
            return [displaced]
        if displaced is not None and (mismatch := _check(site, displaced)) is not None:
            return [mismatch]
    if sides.goal == _ABSENT:
        _prune(site, intent, entry.path, sides)
        return []
    return _install(site, entry.path, sides)


def _path(site: PlanSite, path: str, *, create: bool = False) -> Path | None:
    """The plan path ``path`` below the project folder, after an ``lstat`` of each folder above it; ``_OutsideError``
    when one is a link or not a folder. None when one is missing; with ``create`` each missing one is made."""
    folder = site.folder
    parts = PurePosixPath(path).parts
    for part in parts[:-1]:
        if part in _NOT_A_NAME:
            raise _OutsideError(path)
        folder = folder / part
        try:
            mode = os.lstat(folder).st_mode
        except FileNotFoundError:
            if not create:
                return None
            _make_folder(folder)
            mode = os.lstat(folder).st_mode
        if not stat.S_ISDIR(mode):
            raise _OutsideError(path)
    if not parts or parts[-1] in _NOT_A_NAME:
        raise _OutsideError(path)
    return folder / parts[-1]


def _make_folder(folder: Path) -> None:
    """``mkdir`` of one folder, synced into the folder above; a name that appeared meanwhile is left to the
    ``lstat`` that follows."""
    try:
        folder.mkdir()
    except FileExistsError:
        return
    sync_folder(folder.parent)


def _current(path: Path | None) -> str:
    """The blob id of the regular file at ``path``, ``absent`` with nothing there, or ``other``."""
    if path is None:
        return _ABSENT
    try:
        if not os.path.isfile(path) or os.path.islink(path):
            return _OTHER if os.path.lexists(path) else _ABSENT
        return str(pygit2.hashfile(str(path)))
    except FileNotFoundError:
        return _ABSENT


def _conflict(path: str, why: str, slot: SlotEntry | None = None) -> Finding:
    where = "" if slot is None else f"; the bytes benchhand displaced are kept in {_slot_name(slot)}"
    message = (
        f"{path} changed while the plan ran: {why}{where}. Move your file aside, or make it equal the start or the "
        "goal, then replay with --resume or --abort"
    )
    return _finding(CONFLICT, message, path=path)


def _slot_name(slot: SlotEntry) -> str:
    return f"{RECOVERED_FOLDER}/{slot.plan_id}/{slot.attempt}/{slot.file.name}"


def _settle(site: PlanSite, slot: SlotEntry) -> Finding | None:
    """Step 0 for a slot record with no check record: check it against its recorded start, or remove a record
    whose rename never happened, which names no user bytes."""
    if not os.path.lexists(slot.file):
        _drop(slot)
        return None
    return _check(site, slot)


def _drop(slot: SlotEntry) -> None:
    """Remove a slot record whose rename never happened, and its empty slot folder."""
    with contextlib.suppress(FileNotFoundError):
        slot.slot_folder.rmdir()
    slot.record_path.unlink(missing_ok=True)
    sync_folder(slot.folder)


def _displace(
    site: PlanSite, intent: IntentRecord, entry: PlanPath, sides: _Sides
) -> SlotEntry | Finding | None:
    """Step 2: the slot record, a fresh slot folder, then the rename. None when the path went away meanwhile."""
    folder = plan_folder(site, intent.plan_id)
    record = SlotRecord.model_validate(
        {
            "format": "benchhand.slot/1",
            "path": entry.path,
            "plan_kind": intent.kind.value,
            "direction": RESUME if sides.held_by == intent.from_ else ABORT,
            "start": sides.start,
            "start_mode": sides.start_mode,
            "start_held_by": sides.held_by,
            "at": utc_now(),
        }
    )
    attempt = new_ulid()
    write_slot_record(folder, attempt, record)
    slot = SlotEntry(intent.plan_id, attempt, record, None, folder)
    slot.slot_folder.mkdir()
    path = _path(site, entry.path)
    if path is None:
        _drop(slot)
        return None
    try:
        os.rename(path, slot.file)
    except FileNotFoundError:
        _drop(slot)
        return None
    except OSError as failed:
        if failed.errno != errno.EXDEV:
            raise
        _drop(slot)
        message = f"{entry.path} is on another filesystem than .benchhand/, so it can't be moved aside; nothing moved"
        return _finding(CROSS_DEVICE, message, path=entry.path)
    sync_folder(slot.slot_folder)
    sync_folder(path.parent)
    pause(f"displaced({entry.path})")
    return slot


def _check(site: PlanSite, slot: SlotEntry) -> Finding | None:
    """Step 3: hash the slot; on a mismatch link it back to the path and keep the slot's name; then the check
    record. A mismatch is ``write.conflict``."""
    data = slot.file.read_bytes()
    equals = str(pygit2.hash(data)) == slot.record.start
    put_back = "none"
    if not equals:
        path = _path(site, slot.record.path, create=True)
        assert path is not None  # each missing folder was made
        try:
            os.link(slot.file, path)
            put_back = "linked"
            sync_folder(path.parent)
            pause(f"putback.linked({slot.record.path})")
        except FileExistsError:
            put_back = "path_taken"
    check = SlotCheckRecord.model_validate(
        {
            "format": "benchhand.slot-check/1",
            "sha256": hashlib.sha256(data).hexdigest(),
            "equals_start": equals,
            "put_back": put_back,
        }
    )
    write_check(slot, check)
    pause(f"checked({slot.record.path})")
    if equals:
        return None
    return _conflict(slot.record.path, "an editor saved it between benchhand's read and its move", slot)


def _install(site: PlanSite, path: str, sides: _Sides) -> list[Finding]:
    """Step 4: the goal's bytes, created only, at the plan's mode."""
    blob = site.store.repo[pygit2.Oid(hex=sides.goal)]
    assert isinstance(blob, pygit2.Blob)  # a plan's side is a blob id
    target = _path(site, path, create=True)
    assert target is not None  # each missing folder was made
    try:
        write_new(target, blob.data, mode=sides.goal_mode)
    except FileExistsError:
        return [_conflict(path, "an editor created it before benchhand installed the goal, and it is kept")]
    pause(f"installed({path})")
    return []


def _prune(site: PlanSite, intent: IntentRecord, path: str, sides: _Sides) -> None:
    """Step 5: after a deletion, remove each folder above the path that is empty and absent from the goal tree."""
    if _path(site, path) is None:
        return
    goal = intent.to if sides.held_by == intent.from_ else intent.from_
    commit = site.store.repo[pygit2.Oid(hex=goal)]
    assert isinstance(commit, pygit2.Commit)
    prefix = PurePosixPath(site.project_path)
    for folder in PurePosixPath(path).parents:
        if folder == PurePosixPath("."):
            return
        if _in_tree(commit.tree, (prefix / folder).as_posix()):
            return
        try:
            (site.folder / folder).rmdir()
        except OSError:
            return
        sync_folder((site.folder / folder).parent)


def _in_tree(tree: pygit2.Tree, path: str) -> bool:
    try:
        tree[path]
    except KeyError:
        return False
    return True


# Completion


def _complete(site: PlanSite, commit: pygit2.Oid, intent: IntentRecord, direction: str) -> Replayed | Finding:
    """Hash every slot again and keep it, write the result, then finish."""
    entries = read_slots(site, intent.plan_id)
    if isinstance(entries, Finding):
        return entries
    recovered = [
        RecoveredSlot(path=slot.record.path, slot=slot.file.relative_to(site.folder).as_posix())
        for slot in entries
        if os.path.isfile(slot.file) and str(pygit2.hashfile(str(slot.file))) != slot.record.start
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
    pause("head.moved")
    delete_ref(site.store, site.state.ref("intent"), commit)
    return _reply(stored)


def _reply(stored: ResultRecord) -> Replayed:
    """The stored reply of a finished plan, as its run gave it."""
    findings = [_recovered(slot) for slot in stored.reply.recovered]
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
