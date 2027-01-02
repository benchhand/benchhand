# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision writes of ``record.write_decision`` and ``record.approve_decision`` (design-v8.7 §5 Decisions;
O18; bead bhn-gp6tx.13) [INV-1, C-13, C-17].

Every write runs under the project's store lock, in this order:

1. **Retry.** First every one-path write that a kill left is settled, as the next open settles it
   (:func:`~benchhand_core.project.onepath.recover_one_path_writes` with :func:`decision_recovery`), so a retry in a
   session that opened the project before the kill finds the result the killed write's plan holds, and a number a
   killed create installed is never given again. Then a stored result of the call's ``op_id`` is returned and
   nothing is written. While a write plan is interrupted (``<W>/intent``) nothing is written:
   ``write.interrupted``.
2. **Create** numbers the decision one past the highest ``DR-nnn`` in ``decisions/``; past DR-999 it is
   ``decision.numbers_exhausted``. Then the pause point ``decision.numbered``, and the one-path write with start
   ``absent``, ``op_id`` and the allocated number in its ``plan.json``. Right before the install the number is
   checked again, so a file an editor made under it meanwhile is ``decision.id_taken``, naming it, and nothing is
   installed.
3. **Update** of a decision whose slug stays is a one-path write of an existing file from the caller's
   ``sha256``, so a decision an editor moved or removed meanwhile is ``write.conflict`` and no file is made under its
   old name; a new slug is a retitle (:mod:`~benchhand_core.project.decision_rename`). An update writes the decision
   as ``proposed`` and drops its ``[approval]``, so the change waits for the user's approval again. Front matter
   that names another id than the file is ``decision.id_changed``.
4. **Approve** writes the status the user chose and ``[approval] {by, by_source, channel, quote, at, status,
   decision_sha256}``, when ``decision_sha256`` is the digest of the decision as it reads now; otherwise
   ``decision.stale``. A call that names no ``by`` takes the user's configured name, else git's ``user.name``, and
   ``by_source`` says which (:mod:`~benchhand_core.project.approver`); with neither it is
   ``decision.approval_missing``, with nothing written. It is a one-path write whose start is the sha256 of the bytes it hashed.
5. Each ends by creating the result ``<P>/results/by-id/wt-<wtid>/<op_id>`` with the reply, after the pause point
   ``decision.installed``. The reply goes into the write's ``plan.json`` before the install. A kill between the
   install and the result leaves that ``plan.json``; the next open, or the next decision write in any session,
   runs :func:`decision_recovery` on it, which stores the reply the plan holds when the plan's own records show the
   install happened (:func:`~benchhand_core.project.onepath.recover_one_path_writes`), whatever an editor saved,
   moved or removed at the path since, so a retry returns the first number and reply. A result already stored has
   its B2 run again before the plan goes, and a failed sync keeps the plan. A write refused, or killed
   before its install, stores none. A write killed around the link of a link install, whose path was saved over or
   removed since, can't be told installed or not: the recovery stores an ``UndeterminedReply`` naming the files
   that keep its bytes, never the reply, so a retry of its ``op_id`` is ``decision.outcome_unknown`` and never runs
   again, and a create's number is never given twice.

Every rendered file stays within the cap its readers read (``record.too_large``), and every reply within its
result's read cap (``write.plan_too_large``), checked before anything is written. The folder and every file are
reached with no link followed: a ``decisions/`` that is a link is ``write.path_outside``. Refusals change nothing.
Only ``record.approve_decision`` sets ``accepted`` or ``rejected``."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.project.decision_schema import ProjectApprovalBySource
from benchhand_contracts.models.store.one_path_plan_schema import OnePathPlan
from benchhand_contracts.models.store.result_schema import (
    AdvanceReply,
    DecisionReply,
    ExplorationReply,
    Kind,
    ResultRecord,
    UndeterminedAdvanceReply,
    UndeterminedExplorationReply,
    UndeterminedReply,
)

from benchhand_core.project.approver import resolve_approver, unset_finding
from benchhand_core.project.decision_links import slug_words
from benchhand_core.project.decisions import (
    APPROVAL_MISSING,
    ID_CHANGED,
    MAX_NUMBER,
    PROPOSED,
    Current,
    decision_digest,
    decision_file,
    decision_id,
    decision_names,
    named,
    next_number,
    parsed,
    render,
    reply_of,
    slug_of_name,
)
from benchhand_core.project.load import DECISIONS_DIR
from benchhand_core.project.onepath import (
    Completion,
    OnePathWrite,
    Settlement,
    conflict,
    recover_one_path_writes,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.pause import pause
from benchhand_core.project.pending_save import settle_pending
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import (
    PlanSite,
    read_result,
    result_ref,
    result_too_large,
    utc_now,
    write_result,
)
from benchhand_core.project.read import TOML_CAP_BYTES, read_bytes, too_large_finding
from benchhand_core.project.refs import sync_ref
from benchhand_core.project.slots import PathOutsideError, path_outside
from benchhand_core.project.stage_record import stopped_move
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

if TYPE_CHECKING:
    from benchhand_core.project.open import Opened

__all__ = [
    "DUPLICATE",
    "FILE_NAME",
    "ID_CHANGED",
    "ID_TAKEN",
    "NUMBERS_EXHAUSTED",
    "OUTCOME_UNKNOWN",
    "REFERENCE",
    "STALE",
    "Approval",
    "Current",
    "DecisionChange",
    "DecisionSite",
    "NewDecision",
    "Written",
    "approve_decision",
    "create_decision",
    "decision_recovery",
    "locked",
    "parsed",
    "read_current",
    "reply_of",
    "result_record",
    "settled_run",
    "store_reply",
]

NUMBERS_EXHAUSTED = "decision.numbers_exhausted"
ID_TAKEN = "decision.id_taken"
STALE = "decision.stale"
REFERENCE = "decision.reference"
DUPLICATE = "decision.duplicate"
FILE_NAME = "decision.file_name"
OUTCOME_UNKNOWN = "decision.outcome_unknown"
RECORD_INVALID = "write.record_invalid"


@dataclass(frozen=True)
class DecisionSite:
    """Where a decision write runs: the open project and its write-plan site."""

    opened: Opened
    site: PlanSite

    @property
    def folder(self) -> Path:
        return self.site.folder


@dataclass(frozen=True)
class Written:
    """A write's outcome: the reply, a decision's or an exploration's, with its warnings, or None with the findings
    that refused it."""

    reply: DecisionReply | ExplorationReply | None
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class NewDecision:
    op_id: str
    title: str
    today: datetime.date
    body: str = ""
    supersedes: Sequence[str] = ()
    affects: Sequence[str] = ()
    findings: Sequence[str] = ()
    dispositions: Sequence[Mapping[str, str]] = ()
    """Each disposition's table as the front matter holds it: ``finding``, ``disposition`` and maybe ``decision``."""
    review: Mapping[str, str] | None = None
    """A verdict's ``version`` and ``reviewer``, the table the front matter holds (bead bhn-khv8h)."""


@dataclass(frozen=True)
class DecisionChange:
    """An update of ``decision_id`` from the bytes whose sha256 is ``sha256``; a field left None stays, and an
    empty ``supersedes``, ``affects``, ``findings`` or ``dispositions`` removes the list; a ``review`` replaces the
    decision's."""

    op_id: str
    decision_id: str
    sha256: str
    title: str | None = None
    body: str | None = None
    supersedes: Sequence[str] | None = None
    affects: Sequence[str] | None = None
    findings: Sequence[str] | None = None
    dispositions: Sequence[Mapping[str, str]] | None = None
    review: Mapping[str, str] | None = None
    slug: str | None = None


@dataclass(frozen=True)
class Approval:
    op_id: str
    decision_id: str
    decision_sha256: str
    status: str
    by: str | None
    channel: str
    quote: str
    by_source: ProjectApprovalBySource = ProjectApprovalBySource.call
    """Where ``by`` came from; ``approve_decision`` sets it when ``by`` is None."""


@contextmanager
def locked(call: DecisionSite) -> Iterator[None]:
    """Hold the project's store lock; a lock held past its wait raises ``StorageBusyError``."""
    with hold_store_lock(call.site.store.common_dir, call.site.project_id):
        yield


def settled_run(call: DecisionSite, run: Callable[[], Written]) -> Written:
    """``run`` under the project's store lock, once every one-path write that a kill left is settled, as the next
    open settles it: a decision write's plan whose install happened gets its stored result, so ``run``'s retry
    lookup finds it, and one whose install didn't is rolled back; then a pending save is settled, as every mutator
    settles it (:func:`~benchhand_core.project.pending_save.settle_pending`). A plan the recovery can't read, or a
    settlement that refuses, refuses the call with nothing written; the recovery's warnings come first in the outcome. A held lock and a linked folder are
    refused as :func:`guarded` says. A handle whose folder moved, or became another worktree's, while the call
    waited for the lock is refused before any recovery reads it (:func:`~benchhand_core.project.open.recheck_handle`,
    as every other mutator checks it), so nothing is written through a folder no longer the project's."""
    from benchhand_core.project.open import recheck_handle  # noqa: PLC0415 - open imports this module

    def locked_run() -> Written:
        with locked(call):
            if (stale := recheck_handle(call.opened)) is not None:
                return Written(None, (stale,))
            recovered = recover_one_path_writes(call.folder, completion=decision_recovery(call.site))
            if isinstance(recovered, Finding):
                return Written(None, (recovered,))
            settled = settle_pending(call.site)
            if isinstance(settled, Finding):
                return Written(None, (settled,))
            written = run()
        pending = (*recovered, *settled)
        return replace(written, findings=(*pending, *written.findings)) if pending else written

    return guarded(locked_run)


def _finding(code: str, path: str, message: str) -> Written:
    return Written(None, (error(code, path, message),))


def guarded(run: Callable[[], Written]) -> Written:
    """``run``, with a store lock held past its wait as ``storage.busy`` and a ``decisions/`` folder, or a folder
    above a decision, that is a link or not a folder as ``write.path_outside``: nothing is written either way."""
    try:
        return run()
    except StorageBusyError as busy:
        return Written(None, (busy.finding(),))
    except PathOutsideError as outside:
        return Written(None, (path_outside(outside.path),))


type StoredReply = (
    DecisionReply
    | UndeterminedReply
    | ExplorationReply
    | UndeterminedExplorationReply
    | AdvanceReply
    | UndeterminedAdvanceReply
)
"""A reply a write without a plan stores: a decision's, an exploration's or a ``flow.advance``'s, or the record of
one of them whose install a kill hid."""


def _kind(reply: StoredReply) -> Kind:
    if isinstance(reply, AdvanceReply | UndeterminedAdvanceReply):
        return Kind.flow
    return (
        Kind.exploration
        if isinstance(reply, ExplorationReply | UndeterminedExplorationReply)
        else Kind.decision
    )


def result_record(op_id: str, plan_id: str, reply: StoredReply) -> ResultRecord:
    """The result of ``op_id`` that the one-path write ``plan_id`` stores with ``reply``: the one record every write,
    its size check and the recovery after a kill build, so the record checked against the cap is the one stored
    (PR #1867 review r1)."""
    return ResultRecord(
        format="benchhand.result/1",
        op_id=op_id,
        kind=_kind(reply),
        plan_id=plan_id,
        at=utc_now(),
        reply=reply,
    )


def reply_too_large(op_id: str, reply: DecisionReply | ExplorationReply | AdvanceReply) -> Finding | None:
    """``write.plan_too_large`` for a reply whose result couldn't be read back, checked before anything is written."""
    return result_too_large(result_record(op_id, op_id, reply))


def store_reply(
    site: PlanSite, op_id: str, plan_id: str, reply: DecisionReply | ExplorationReply | AdvanceReply
) -> Finding | None:
    """Create the result of ``op_id`` with ``reply``; the refusal of a record that can't be read back, or None."""
    stored = write_result(site, result_record(op_id, plan_id, reply))
    return stored if isinstance(stored, Finding) else None


def stored_reply(site: PlanSite, op_id: str) -> Written | None:
    """Step 1: the stored reply of ``op_id``, or the refusal while a plan is interrupted; None to go on."""
    stored = read_result(site, op_id)
    if isinstance(stored, Finding):
        return Written(None, (stored,))
    if stored is not None:
        if isinstance(stored.reply, DecisionReply):
            return Written(stored.reply)
        if isinstance(stored.reply, UndeterminedReply):
            return Written(None, (outcome_unknown(op_id, stored.reply),))
        message = (
            f"op_id {op_id} already names the result of a write plan, not of this call; name a new op_id"
        )
        return Written(None, (error(RECORD_INVALID, DECISIONS_DIR, message),))
    pending = interrupted(site)
    if pending is not None:
        return Written(None, (pending.model_copy(update={"severity": Severity.error}),))
    return None


def outcome_unknown(op_id: str, reply: UndeterminedReply) -> Finding:
    """``decision.outcome_unknown``: the write of ``op_id`` was interrupted as it linked its file, which was saved
    over or removed since, so whether it was installed can't be told, and it never runs again."""
    kept = ", ".join(reply.kept) or "no file"
    message = (
        f"a kill interrupted op_id {op_id}'s write of {reply.decision} as it linked {reply.path}, and that file was "
        f"saved over or removed since, so whether the write was installed can't be told; its bytes are kept in "
        f"{kept}. Check decisions/ against them, then call again with a new op_id"
    )
    return error(OUTCOME_UNKNOWN, reply.path, message)


# --- reading ---------------------------------------------------------------------------------------------------


def read_current(folder: Path, identifier: str, start: str | None = None) -> Current | Finding:
    """The decision ``identifier`` as its file reads now: ``decision.reference`` when no file holds it,
    ``decision.duplicate`` for two, ``write.conflict`` when its bytes aren't the caller's ``start``, the loader's
    refusal of a file that breaks its contract, and ``decision.id_changed`` for front matter naming another id."""
    names = named(decision_names(folder), identifier)
    if not names:
        return error(REFERENCE, DECISIONS_DIR, f"no file in decisions/ holds {identifier}")
    if len(names) > 1:
        listed = ", ".join(names)
        return error(DUPLICATE, DECISIONS_DIR, f"{identifier} is held by {listed}; keep one file per id")
    path = f"{DECISIONS_DIR}/{names[0]}"
    slug = slug_of_name(names[0])
    if slug is None:
        return error(
            FILE_NAME, path, f"{path} isn't named DR-nnn-<slug>.md, the slug lowercase words joined by -"
        )
    data = read_bytes(folder, path)
    if not isinstance(data, bytes):
        return data.finding
    if start is not None and sha256_of(data) != start:
        return conflict(path, ())
    return parsed(path, slug, data, identifier)


def unknown_supersedes(folder: Path, supersedes: Sequence[str], own: str | None) -> Finding | None:
    """``decision.reference`` for a decision ``supersedes`` names that is the decision itself or no file holds."""
    names = decision_names(folder)
    for identifier in supersedes:
        if identifier == own or not named(names, identifier):
            message = (
                f"supersedes names {identifier}, which is this decision or one no file in decisions/ holds"
            )
            return error(REFERENCE, DECISIONS_DIR, message, pointer="/supersedes")
    return None


def bounded(path: str, data: bytes) -> Finding | None:
    """``record.too_large`` for bytes past the cap every reader of a decision reads, checked before they are
    written, so no write leaves a file that ``record.read`` and the loaders refuse."""
    return too_large_finding(path) if len(data) > TOML_CAP_BYTES else None


# --- create ----------------------------------------------------------------------------------------------------


def create_decision(call: DecisionSite, new: NewDecision) -> Written:
    """Write ``new`` as the next decision, proposed."""

    return settled_run(call, lambda: stored_reply(call.site, new.op_id) or _create(call, new))


def _create(call: DecisionSite, new: NewDecision) -> Written:
    folder = call.folder
    if (unknown := unknown_supersedes(folder, new.supersedes, None)) is not None:
        return Written(None, (unknown,))
    number = next_number(decision_names(folder))
    if number > MAX_NUMBER:
        return _finding(NUMBERS_EXHAUSTED, DECISIONS_DIR, "decisions/ holds DR-999, so no number is left")
    slug = slug_words(new.title)
    if not slug:
        return _finding(
            FILE_NAME, DECISIONS_DIR, "the title has no ASCII letter or digit a file name can take"
        )
    identifier = decision_id(number)
    path = decision_file(identifier, slug)
    document: dict[str, Any] = {"id": identifier, "title": new.title, "status": PROPOSED}
    document |= {"date": new.today.isoformat()} | _lists(new)
    if new.review is not None:
        document["review"] = dict(new.review)
    data = render(document, new.body)
    if (large := bounded(path, data)) is not None:
        return Written(None, (large,))
    pause("decision.numbered")
    write = OnePathWrite(
        path,
        None,
        data,
        op_id=new.op_id,
        allocated=identifier,
        limit=TOML_CAP_BYTES,
        recheck=lambda: _taken(folder, identifier),
    )
    return _installed(call, write, Current(path, slug, data, document, new.body), created=True)


def _lists(new: NewDecision) -> dict[str, list[Any]]:
    lists: dict[str, list[Any]] = {
        "supersedes": list(new.supersedes),
        "affects": list(new.affects),
        "findings": list(new.findings),
        "dispositions": [dict(each) for each in new.dispositions],
    }
    return {key: value for key, value in lists.items() if value}


def _taken(folder: Path, identifier: str) -> Finding | None:
    """The check right before the install: ``decision.id_taken`` for a file that took the number meanwhile."""
    names = named(decision_names(folder), identifier)
    if not names:
        return None
    path = f"{DECISIONS_DIR}/{names[0]}"
    message = (
        f"{path} took {identifier} after it was given to this decision, so nothing was installed; call again"
    )
    return error(ID_TAKEN, path, message)


def _installed(call: DecisionSite, write: OnePathWrite, goal: Current, *, created: bool) -> Written:
    """Run the one-path write, with its reply in its ``plan.json``, and store the reply under ``op_id`` before the
    ``plan.json`` goes [C-17]. A reply whose result couldn't be read back refuses the write before it starts."""
    reply = reply_of(goal, created=created)
    if (large := reply_too_large(write.op_id or "", reply)) is not None:
        return Written(None, (large,))

    def finish(plan_id: str) -> Finding | None:
        pause("decision.installed")
        return store_reply(call.site, write.op_id or "", plan_id, reply)

    result = write_one_path(call.folder, replace(write, finish=finish, reply=reply))
    if not result.written:
        return Written(None, result.findings or (conflict(write.path, ()),))  # missing: an editor moved it
    return Written(reply, result.findings)


# --- update ----------------------------------------------------------------------------------------------------


def updated_document(current: Current, change: DecisionChange) -> dict[str, Any]:
    """The front matter an update writes: the change applied, ``proposed``, and no ``[approval]``."""
    document = {key: value for key, value in current.document.items() if key != "approval"}
    document["status"] = PROPOSED
    if change.title is not None:
        document["title"] = change.title
    lists: tuple[tuple[str, Sequence[Any] | None], ...] = (
        ("supersedes", change.supersedes),
        ("affects", change.affects),
        ("findings", change.findings),
        (
            "dispositions",
            None if change.dispositions is None else [dict(each) for each in change.dispositions],
        ),
    )
    for key, value in lists:
        if value is not None:
            document.pop(key, None)
            if value:
                document[key] = list(value)
    if change.review is not None:
        document["review"] = dict(change.review)
    return document


def new_slug(current: Current, change: DecisionChange) -> str:
    """The slug an update gives the file: the call's, else the new title's, else the one it has."""
    if change.slug is not None:
        return change.slug
    if change.title is not None and change.title != current.document.get("title"):
        return slug_words(change.title) or current.slug
    return current.slug


def update_in_place(call: DecisionSite, current: Current, change: DecisionChange) -> Written:
    """The one-path write of an update that keeps the file name, from the caller's start."""
    document = updated_document(current, change)
    body = current.body if change.body is None else change.body
    data = render(document, body)
    if (large := bounded(current.path, data)) is not None:
        return Written(None, (large,))
    write = OnePathWrite(
        current.path, change.sha256, data, op_id=change.op_id, limit=TOML_CAP_BYTES, existing=True
    )
    return _installed(call, write, Current(current.path, current.slug, data, document, body), created=False)


# --- approve ---------------------------------------------------------------------------------------------------


def approve_decision(
    call: DecisionSite,
    approval: Approval,
    configured_by: str | None = None,
    unserved: Finding | None = None,
) -> Written:
    """Record the user's approval of the decision, bound to its current content. A ``by`` the call leaves None is
    the user's ``configured_by`` name, else git's ``user.name``; a retry of a stored ``op_id`` returns its first
    reply before any name is looked up. ``unserved`` refuses an approval that isn't stored yet, such as one whose
    digest the server never delivered (``decision.unread``): a stored reply still comes back first, so a retry of a
    committed approval is never refused."""

    def run() -> Written:
        stored = stored_reply(call.site, approval.op_id)
        if stored is not None:
            return stored
        if unserved is not None:
            return Written(None, (unserved,))
        return _approve(call, approval, configured_by)

    return settled_run(call, run)


def _named(call: DecisionSite, approval: Approval, configured_by: str | None) -> Approval | Finding:
    if approval.by is not None:
        return approval
    found = resolve_approver(configured_by, call.site.store.repo)
    if found is None:
        return unset_finding(APPROVAL_MISSING, approval.decision_id)
    return replace(approval, by=found.name, by_source=found.source)


def _approve(call: DecisionSite, approval: Approval, configured_by: str | None) -> Written:
    resolved = _named(call, approval, configured_by)
    if isinstance(resolved, Finding):
        return Written(None, (resolved,))
    approval = resolved
    current = read_current(call.folder, approval.decision_id)
    if isinstance(current, Finding):
        return Written(None, (current,))
    if decision_digest(current.document, current.body) != approval.decision_sha256:
        message = (
            f"{current.path} changed since the user read it: its digest isn't the decision_sha256 they approved; "
            "show them the decision again with record.read"
        )
        return _finding(STALE, current.path, message)
    document = dict(current.document)
    document["status"] = approval.status
    document["approval"] = {
        "by": approval.by,
        "by_source": approval.by_source.value,
        "channel": approval.channel,
        "quote": approval.quote,
        "at": utc_now(),
        "status": approval.status,
        "decision_sha256": approval.decision_sha256,
    }
    data = render(document, current.body)
    if (large := bounded(current.path, data)) is not None:
        return Written(None, (large,))
    write = OnePathWrite(
        current.path,
        sha256_of(current.data),
        data,
        op_id=approval.op_id,
        limit=TOML_CAP_BYTES,
        existing=True,
    )
    goal = Current(current.path, current.slug, data, document, current.body)
    return _installed(call, write, goal, created=False)


# --- recovery [C-17] -------------------------------------------------------------------------------------------


def decision_recovery(site: PlanSite) -> Completion:
    """What the open's one-path recovery runs for a decision write that a kill left with no result. For one whose
    install happened it stores the reply the write put in its ``plan.json`` before the install, never one rebuilt
    from the bytes at the path, which an editor may have saved since: a retry then returns the first reply, and a
    create's number is never given again. For one whose install can't be told, it stores an ``UndeterminedReply``
    naming the files that keep its bytes, never the reply, which only an install earns: a retry is then
    ``decision.outcome_unknown``, and never gives a create a second number. A plan with no reply is no decision
    write's.

    A ``flow.advance``'s plan holds its ``AdvanceReply``, stored only once the write's own records prove that it
    installed the move, so a retry returns the move it made, never ``flow.no_transition`` (bead bhn-sfrdp). A
    ``benchhand.toml`` that holds the move's bytes proves nothing: an editor may have saved them, so such a plan,
    like one rolled back, stores nothing, and the stage record forgets the move it had begun (PR #1867 review r1).
    One whose install can't be told stores an ``UndeterminedAdvanceReply``, and a retry is ``flow.outcome_unknown``,
    never the move run again."""

    return partial(_recover, site)


def _recover(site: PlanSite, plan_id: str, plan: OnePathPlan, found: Settlement) -> Finding | None:
    if plan.reply is None:
        return None
    if isinstance(plan.reply, AdvanceReply):
        return _recover_advance(site, plan_id, plan, plan.reply, found)
    if found.installed or found.holds_goal:
        return _recover_installed(site, plan_id, plan, plan.reply)
    if found.kept is not None:
        return _recover_undetermined(site, plan_id, plan, plan.reply, found.kept)
    return None


def _recover_installed(
    site: PlanSite, plan_id: str, plan: OnePathPlan, reply: DecisionReply | ExplorationReply | AdvanceReply
) -> Finding | None:
    """:func:`decision_recovery`'s step for a plan whose install happened: the reply its ``plan.json`` holds."""
    if (stored := _synced_result(site, plan.op_id)) is not False:
        return None if stored is True else stored
    pause("decision.recovering")
    return store_reply(site, plan.op_id, plan_id, reply)


def _recover_advance(
    site: PlanSite, plan_id: str, plan: OnePathPlan, reply: AdvanceReply, found: Settlement
) -> Finding | None:
    """:func:`decision_recovery`'s step for a ``flow.advance``'s plan: the reply for an install its own records
    prove, an ``UndeterminedAdvanceReply`` for one that can't be told, and otherwise nothing stored and the move's
    start forgotten."""
    if found.installed:
        return _recover_installed(site, plan_id, plan, reply)
    if found.kept is not None:
        return _recover_undetermined(site, plan_id, plan, reply, found.kept)
    stopped_move(site.folder, reply.stage)
    return None


def _recover_undetermined(
    site: PlanSite,
    plan_id: str,
    plan: OnePathPlan,
    reply: DecisionReply | ExplorationReply | AdvanceReply,
    kept: tuple[str, ...],
) -> Finding | None:
    """:func:`decision_recovery`'s step for a plan whose install can't be told: the record of the write's outcome
    as unknown, naming the files that keep its bytes."""
    if (stored := _synced_result(site, plan.op_id)) is not False:
        return None if stored is True else stored
    written = write_result(site, result_record(plan.op_id, plan_id, _undetermined(reply, list(kept))))
    return written if isinstance(written, Finding) else None


def _undetermined(
    reply: DecisionReply | ExplorationReply | AdvanceReply, kept: list[str]
) -> UndeterminedReply | UndeterminedExplorationReply | UndeterminedAdvanceReply:
    if isinstance(reply, AdvanceReply):
        return UndeterminedAdvanceReply.model_validate(
            {"outcome": "undetermined", "from": reply.from_, "stage": reply.stage, "kept": kept}
        )
    if isinstance(reply, ExplorationReply):
        return UndeterminedExplorationReply(
            outcome="undetermined", exploration=reply.exploration, path=reply.path, kept=kept
        )
    return UndeterminedReply(outcome="undetermined", decision=reply.decision, path=reply.path, kept=kept)


def _synced_result(site: PlanSite, op_id: str) -> Finding | bool:
    """Whether ``op_id``'s result is stored, its refusal when it can't be read. A stored one has its B2 run again
    first, since the write that created it may have failed its own: a failed sync raises ``RefSyncError``, and the
    plan stays for the next recovery, as a write plan's replay keeps its intent (ADR-0032, decision 23)."""
    stored = read_result(site, op_id)
    if isinstance(stored, Finding):
        return stored
    if stored is None:
        return False
    sync_ref(site.store, result_ref(site, op_id))
    return True
