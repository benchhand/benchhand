# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision writes of ``record.write_decision`` and ``record.approve_decision`` (design-v8.7 §5 Decisions;
O18; bead bhn-gp6tx.13) [INV-1, C-13, C-17].

Every write runs under the project's store lock, in this order:

1. **Retry.** A stored result of the call's ``op_id`` is returned and nothing is written. While a write plan is
   interrupted (``<W>/intent``) nothing is written: ``write.interrupted``.
2. **Create** numbers the decision one past the highest ``DR-nnn`` in ``decisions/``; past DR-999 it is
   ``decision.numbers_exhausted``. Then the pause point ``decision.numbered``, and the one-path write with start
   ``absent``, ``op_id`` and the allocated number in its ``plan.json``. Right before the install the number is
   checked again, so a file an editor made under it meanwhile is ``decision.id_taken``, naming it, and nothing is
   installed.
3. **Update** of a decision whose slug stays is a one-path write from the caller's ``sha256``; a new slug is a
   retitle (:mod:`~benchhand_core.project.decision_rename`). An update writes the decision as ``proposed`` and
   drops its ``[approval]``, so the change waits for the user's approval again. Front matter that names another id
   than the file is ``decision.id_changed``.
4. **Approve** writes the status the user chose and ``[approval] {by, channel, quote, at, status,
   decision_sha256}``, when ``decision_sha256`` is the digest of the decision as it reads now; otherwise
   ``decision.stale``. It is a one-path write whose start is the sha256 of the bytes it hashed.
5. Each ends by creating the result ``<P>/results/<wt>/<op_id>`` with the reply, after the pause point
   ``decision.installed``. A kill between the install and the result leaves a ``plan.json``; the next open runs
   :func:`decision_recovery` on it, which writes the result from the plan, so a retry returns the first number.

Refusals change nothing. Only ``record.approve_decision`` sets ``accepted`` or ``rejected``."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.one_path_plan_schema import OnePathPlan
from benchhand_contracts.models.store.result_schema import DecisionReply, Kind, ResultRecord

from benchhand_core.project.decision_links import slug_words
from benchhand_core.project.decisions import (
    MAX_NUMBER,
    PROPOSED,
    decision_digest,
    decision_file,
    decision_id,
    decision_names,
    named,
    next_number,
    render,
    slug_of_name,
)
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.onepath import (
    ABSENT,
    Installed,
    OnePathWrite,
    conflict,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.pause import pause
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite, read_result, utc_now, write_result
from benchhand_core.project.read import TOML_CAP_BYTES, decode, read_bytes, too_large_finding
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
    "store_reply",
]

NUMBERS_EXHAUSTED = "decision.numbers_exhausted"
ID_TAKEN = "decision.id_taken"
ID_CHANGED = "decision.id_changed"
STALE = "decision.stale"
REFERENCE = "decision.reference"
DUPLICATE = "decision.duplicate"
FILE_NAME = "decision.file_name"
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
    """A write's outcome: the reply, with its warnings, or None with the findings that refused it."""

    reply: DecisionReply | None
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class NewDecision:
    op_id: str
    title: str
    today: datetime.date
    body: str = ""
    supersedes: Sequence[str] = ()
    affects: Sequence[str] = ()


@dataclass(frozen=True)
class DecisionChange:
    """An update of ``decision_id`` from the bytes whose sha256 is ``sha256``; a field left None stays, and an
    empty ``supersedes`` or ``affects`` removes the list."""

    op_id: str
    decision_id: str
    sha256: str
    title: str | None = None
    body: str | None = None
    supersedes: Sequence[str] | None = None
    affects: Sequence[str] | None = None
    slug: str | None = None


@dataclass(frozen=True)
class Approval:
    op_id: str
    decision_id: str
    decision_sha256: str
    status: str
    by: str
    channel: str
    quote: str


@dataclass(frozen=True)
class Current:
    """A decision as its file reads now: its path, slug, bytes, front matter and body."""

    path: str
    slug: str
    data: bytes
    document: dict[str, Any]
    body: str


@contextmanager
def locked(call: DecisionSite) -> Iterator[None]:
    """Hold the project's store lock; a lock held past its wait raises ``StorageBusyError``."""
    with hold_store_lock(call.site.store.common_dir, call.site.project_id):
        yield


def _finding(code: str, path: str, message: str) -> Written:
    return Written(None, (error(code, path, message),))


def _busy(run: Callable[[], Written]) -> Written:
    try:
        return run()
    except StorageBusyError as busy:
        return Written(None, (busy.finding(),))


def reply_of(current: Current, *, created: bool, rewritten: Sequence[str] = ()) -> DecisionReply:
    """The reply of a write that left ``current`` on disk."""
    document = current.document
    return DecisionReply(
        decision=document["id"],
        path=current.path,
        title=document["title"],
        status=document["status"],
        created=created,
        rewritten=sorted(rewritten),
        sha256=sha256_of(current.data),
        decision_sha256=decision_digest(document, current.body),
    )


def store_reply(site: PlanSite, op_id: str, plan_id: str, reply: DecisionReply) -> Finding | None:
    """Create the result of ``op_id`` with ``reply``; the refusal of a record that can't be read back, or None."""
    result = ResultRecord(
        format="benchhand.result/1",
        op_id=op_id,
        kind=Kind.decision,
        plan_id=plan_id,
        at=utc_now(),
        reply=reply,
    )
    stored = write_result(site, result)
    return stored if isinstance(stored, Finding) else None


def stored_reply(site: PlanSite, op_id: str) -> Written | None:
    """Step 1: the stored reply of ``op_id``, or the refusal while a plan is interrupted; None to go on."""
    stored = read_result(site, op_id)
    if isinstance(stored, Finding):
        return Written(None, (stored,))
    if stored is not None:
        if isinstance(stored.reply, DecisionReply):
            return Written(stored.reply)
        message = (
            f"op_id {op_id} already names the result of a write plan, not of this call; name a new op_id"
        )
        return Written(None, (error(RECORD_INVALID, DECISIONS_DIR, message),))
    pending = interrupted(site)
    if pending is not None:
        return Written(None, (pending.model_copy(update={"severity": Severity.error}),))
    return None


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


def parsed(path: str, slug: str, data: bytes, identifier: str) -> Current | Finding:
    text = decode(path, data)
    if isinstance(text, Finding):
        return text
    loaded = parse_decision(path, text)
    if loaded.model is None or loaded.document is None:
        return loaded.findings[0]
    if loaded.document.get("id") != identifier:
        message = f"{path}'s front matter names another id than {identifier}; a decision's id never changes"
        return error(ID_CHANGED, path, message, pointer="/id")
    return Current(path, slug, data, loaded.document, loaded.body or "")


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


def _bounded(path: str, data: bytes) -> Finding | None:
    return too_large_finding(path) if len(data) > TOML_CAP_BYTES else None


# --- create ----------------------------------------------------------------------------------------------------


def create_decision(call: DecisionSite, new: NewDecision) -> Written:
    """Write ``new`` as the next decision, proposed."""

    def run() -> Written:
        with locked(call):
            return stored_reply(call.site, new.op_id) or _create(call, new)

    return _busy(run)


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
    document |= {"date": new.today.isoformat()} | _lists(new.supersedes, new.affects)
    data = render(document, new.body)
    if (large := _bounded(path, data)) is not None:
        return Written(None, (large,))
    pause("decision.numbered")
    write = OnePathWrite(
        path, None, data, op_id=new.op_id, allocated=identifier, recheck=lambda: _taken(folder, identifier)
    )
    return _installed(call, write, Current(path, slug, data, document, new.body), created=True)


def _lists(supersedes: Sequence[str], affects: Sequence[str]) -> dict[str, list[str]]:
    lists = {"supersedes": list(supersedes), "affects": list(affects)}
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
    """Run the one-path write, and store its reply under ``op_id`` before its ``plan.json`` goes [C-17]."""
    reply = reply_of(goal, created=created)

    def finish(plan_id: str) -> Finding | None:
        pause("decision.installed")
        return store_reply(call.site, write.op_id or "", plan_id, reply)

    result = write_one_path(call.folder, replace(write, finish=finish))
    if not result.written:
        return Written(None, result.findings)
    return Written(reply, result.findings)


# --- update ----------------------------------------------------------------------------------------------------


def updated_document(current: Current, change: DecisionChange) -> dict[str, Any]:
    """The front matter an update writes: the change applied, ``proposed``, and no ``[approval]``."""
    document = {key: value for key, value in current.document.items() if key != "approval"}
    document["status"] = PROPOSED
    if change.title is not None:
        document["title"] = change.title
    for key, value in (("supersedes", change.supersedes), ("affects", change.affects)):
        if value is not None:
            document.pop(key, None)
            if value:
                document[key] = list(value)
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
    if (large := _bounded(current.path, data)) is not None:
        return Written(None, (large,))
    write = OnePathWrite(current.path, change.sha256, data, op_id=change.op_id)
    return _installed(call, write, Current(current.path, current.slug, data, document, body), created=False)


# --- approve ---------------------------------------------------------------------------------------------------


def approve_decision(call: DecisionSite, approval: Approval) -> Written:
    """Record the user's approval of the decision, bound to its current content."""

    def run() -> Written:
        with locked(call):
            return stored_reply(call.site, approval.op_id) or _approve(call, approval)

    return _busy(run)


def _approve(call: DecisionSite, approval: Approval) -> Written:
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
        "channel": approval.channel,
        "quote": approval.quote,
        "at": utc_now(),
        "status": approval.status,
        "decision_sha256": approval.decision_sha256,
    }
    data = render(document, current.body)
    write = OnePathWrite(current.path, sha256_of(current.data), data, op_id=approval.op_id)
    goal = Current(current.path, current.slug, data, document, current.body)
    return _installed(call, write, goal, created=False)


# --- recovery [C-17] -------------------------------------------------------------------------------------------


def decision_recovery(site: PlanSite) -> Installed:
    """What the open's one-path recovery runs for a decision write whose install a kill left with no result: it
    writes the result from the plan, its ``op_id`` and the file it installed, so a retry returns that reply."""

    def installed(plan_id: str, plan: OnePathPlan) -> Finding | None:
        if not plan.path.startswith(f"{DECISIONS_DIR}/") or read_result(site, plan.op_id) is not None:
            return None
        name = plan.path.removeprefix(f"{DECISIONS_DIR}/")
        slug = slug_of_name(name)
        data = read_bytes(site.folder, plan.path)
        if slug is None or not isinstance(data, bytes):
            return None
        current = parsed(plan.path, slug, data, plan.allocated or name[:6])
        if isinstance(current, Finding):
            return None
        return store_reply(site, plan.op_id, plan_id, reply_of(current, created=plan.start == ABSENT))

    return installed
