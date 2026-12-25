# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The records of a write plan, read and written through their contracts (design-v8.7 §§3, 5 Write plans; bead
bhn-gp6tx.2).

- **The intent**, ``store/intent``: ``intent.json`` in the commit that ``<W>/intent`` names, whose parents are the
  plan's ``from`` and ``to``, so both stay reachable while it runs.
- **Slot and check records**, ``store/slot`` and ``store/slot-check``, are the one-path write's
  (:mod:`~benchhand_core.project.slots`), shared, so ``benchhand recovered list`` reads both.
- **The result**, ``store/result``: the blob that ``<P>/results/by-id/<wtid>/<op_id>`` names, created only, keyed
  by the worktree's id as drafts are, so no folder name can make two worktrees share a bucket (design-v8.7 §3;
  ADR-0032). rc.8 created it under ``<P>/results/<name>/<op_id>``, ``<name>`` being ``main`` for the main worktree
  and git's folder name of a linked one; a result found only there is still this worktree's reply
  (:func:`result_ref`), unless that name is ``main`` and a linked worktree is also called ``main``, when nothing
  shows whose it is and it is ``write.result_owner_unknown`` (:func:`read_result`).

Every reader goes through the format dispatch rule first [C-40]: a record that declares a format this benchhand
doesn't read gives ``store.format_unknown`` before anything else of it is read, and nothing changes. A record that
declares a known format and breaks its schema, or nests too deeply to parse, gives ``write.record_invalid``. Each
writer holds to the bounds its reader checks, so nothing is published that a replay can't read back: the intent is
checked against its schema and its read cap before ``<W>/intent`` is created, and a result that would pass its cap
names only the recovered slots that fit, with ``recovered_omitted`` counting the rest."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import IntentRecord
from benchhand_contracts.models.store.result_schema import PlanReply, RecoveredSlot, ResultRecord
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.formats import dispatch
from benchhand_core.project.refs import REF_ROOT, WorktreeState, create_ref
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.store import Store

__all__ = [
    "INTENT_FILE",
    "PLAN_TOO_LARGE",
    "RECORD_INVALID",
    "RESULT_OWNER_UNKNOWN",
    "PlanSite",
    "read_intent",
    "read_result",
    "result_ref",
    "result_too_large",
    "utc_now",
    "write_intent",
    "write_result",
]

PLAN_TOO_LARGE = "write.plan_too_large"
RESULT_OWNER_UNKNOWN = "write.result_owner_unknown"
INTENT_FILE = "intent.json"

_BY_ID = "by-id"  # the results of the worktree id layout; rc.8's are one segment shallower, so never under it
_RC8_MAIN = "main"  # rc.8's name of the main worktree's results, which a linked worktree can also have

_INTENT = "benchhand.intent/1"
_RESULT = "benchhand.result/1"
_SCHEMA = "https://benchhand.dev/contracts/store/{}.schema.json"
_RESULT_CAP = 64 * 1024  # bytes of a result read; a larger reply names fewer recovered slots (_bounded)
_INTENT_CAP = 16 * 1024 * 1024  # bytes of an intent read; it lists every path of the plan
_SIGNATURE = ("benchhand", "benchhand@localhost")


@dataclass(frozen=True)
class PlanSite:
    """Where a write plan runs: the store, this worktree's ``<W>`` resolver, the project folder, resolved, and its
    path relative to the worktree root."""

    store: Store
    state: WorktreeState
    folder: Path
    project_path: str

    @property
    def project_id(self) -> str:
        return self.state.project_id


def utc_now() -> str:
    """The time now in UTC to the second, as the records write it."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _invalid(record: str, detail: str) -> Finding:
    message = (
        f"{record} breaks its record's shape ({detail}), so nothing was changed; it is benchhand's own file"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=record, message=message)


def _parse[Model: pydantic.BaseModel](
    record: str, data: bytes, form: str, schema: str, model: type[Model]
) -> Model | Finding:
    """The record ``data`` named ``record`` read as ``model``, after the format dispatch rule and its schema. A
    document nested too deeply for the parser is ``write.record_invalid``."""
    try:
        document = json.loads(data)
    except RecursionError:
        return _invalid(record, "it nests too deeply to read")
    except ValueError:
        document = None

    def read(found: Mapping[str, Any]) -> Model | Finding:
        problems = violations(_SCHEMA.format(schema), dict(found))
        if problems:
            return _invalid(record, problems[0].message)
        return model.model_validate(found)

    try:
        return dispatch(record, document, {form: read})
    except RecursionError:
        return _invalid(record, "it nests too deeply to read")


def _dump(model: pydantic.BaseModel) -> bytes:
    return canonical_json(model.model_dump(mode="json", by_alias=True))


def _dump_result(model: pydantic.BaseModel) -> bytes:
    """A result's bytes: an optional field left out, never written as null, which its schema refuses."""
    return canonical_json(model.model_dump(mode="json", by_alias=True, exclude_none=True))


def _signature() -> pygit2.Signature:
    return pygit2.Signature(*_SIGNATURE)


# The intent


def write_intent(
    site: PlanSite,
    intent: IntentRecord,
    *,
    written: Sequence[pygit2.Oid] = (),
    kept: Sequence[pygit2.Oid] = (),
) -> pygit2.Oid | Finding:
    """Create ``<W>/intent``, create-only, naming a new commit whose tree holds ``intent.json`` and whose parents
    are the plan's ``from`` and ``to``; returns the commit. B1 covers ``written``, the objects the caller made for
    ``to`` (its commit, trees and blobs), as well as the intent's own. ``kept`` are blobs of the plan that neither
    tree holds, such as a file that isn't source; the intent's tree names each as ``blob-<id>``, so it stays
    reachable while the plan runs. An intent larger than :func:`read_intent` reads is
    ``write.plan_too_large``, and nothing is written; one that breaks its schema raises ``ValueError``, as it is the
    caller's bug. An intent that is there raises ``pygit2.AlreadyExistsError``."""
    data = _dump(intent)
    if len(data) > _INTENT_CAP:
        message = (
            f"the write plan's intent would be {len(data)} bytes, more than the {_INTENT_CAP} benchhand reads back, "
            "so it wasn't started and nothing moved; restore fewer paths at once"
        )
        return Finding(code=PLAN_TOO_LARGE, severity=Severity.error, subject="project", message=message)
    problems = violations(_SCHEMA.format("intent"), json.loads(data))
    if problems:
        raise ValueError(f"a write plan's intent breaks its schema: {problems[0].message}")
    repo = site.store.repo
    blob = repo.create_blob(data)
    builder = repo.TreeBuilder()
    builder.insert(INTENT_FILE, blob, pygit2.enums.FileMode.BLOB)
    for oid in dict.fromkeys(kept):
        builder.insert(f"blob-{oid}", oid, pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    parents = [pygit2.Oid(hex=intent.from_), pygit2.Oid(hex=intent.to)]
    message = f"benchhand: {intent.kind.value} intent {intent.op_id}\n"
    commit = repo.create_commit(None, _signature(), _signature(), message, tree, parents)
    create_ref(site.store, site.state.ref("intent"), commit, written=[blob, tree, *written, *kept])
    return commit


def read_intent(site: PlanSite) -> tuple[pygit2.Oid, IntentRecord] | Finding | None:
    """The commit that ``<W>/intent`` names and its record, or None when no plan runs. An intent whose format this
    benchhand doesn't read gives ``store.format_unknown``."""
    name = site.state.ref("intent")
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    commit = site.store.repo.get(reference.target)
    entry = None
    if isinstance(commit, pygit2.Commit) and INTENT_FILE in commit.tree:
        entry = site.store.repo.get(commit.tree[INTENT_FILE].id)
    if (
        not isinstance(commit, pygit2.Commit)
        or not isinstance(entry, pygit2.Blob)
        or entry.size > _INTENT_CAP
    ):
        return _invalid(name, f"its commit holds no {INTENT_FILE}")
    parsed = _parse(name, entry.data, _INTENT, "intent", IntentRecord)
    return parsed if isinstance(parsed, Finding) else (commit.id, parsed)


# The result


def result_ref(site: PlanSite, op_id: str) -> str:
    """This worktree's result of ``op_id``: ``<P>/results/by-id/<wtid>/<op_id>``, where every result is created;
    or, when only it is there, the name rc.8 created it under, so a retry after an upgrade still gets its reply.
    The two layouts never share a name: rc.8's has one segment less below ``results/``."""
    keyed = f"{REF_ROOT}{site.project_id}/results/{_BY_ID}/{site.state.worktree_id}/{op_id}"
    legacy = _rc8_ref(site, op_id)
    references = site.store.repo.references
    return legacy if references.get(keyed) is None and references.get(legacy) is not None else keyed


def _rc8_ref(site: PlanSite, op_id: str) -> str:
    """``<P>/results/<name>/<op_id>``, the name rc.8 gave this worktree's result: ``<name>`` is ``main`` for the
    main worktree, else the folder name git keeps the linked worktree under."""
    store = site.store
    name = _RC8_MAIN if store.git_dir == store.common_dir else store.git_dir.name
    return f"{REF_ROOT}{site.project_id}/results/{name}/{op_id}"


def _owner_unknown(site: PlanSite, name: str, op_id: str) -> Finding | None:
    """``write.result_owner_unknown`` when ``name`` is rc.8's result ``main/<op_id>`` and a linked worktree is
    called ``main`` too: rc.8 stored both worktrees' results there, the first one's winning, so nothing shows that
    it is this worktree's reply; None when it can only be this worktree's. A linked worktree ``main`` removed
    before the upgrade leaves no trace, and its reply under an ``op_id`` the main worktree reuses reads as the main
    worktree's."""
    shared = f"{REF_ROOT}{site.project_id}/results/{_RC8_MAIN}/{op_id}"
    if name != shared or not (site.store.common_dir / "worktrees" / _RC8_MAIN).exists():
        return None
    message = (
        f"{name} is a reply an earlier benchhand stored under the name main, which this project's main worktree and "
        "its linked worktree main shared, so nothing shows which worktree's reply it is; nothing was changed, and "
        "a new call takes a new op_id"
    )
    return Finding(code=RESULT_OWNER_UNKNOWN, severity=Severity.error, subject=name, message=message)


def read_result(site: PlanSite, op_id: str, plan_id: str | None = None) -> ResultRecord | Finding | None:
    """The stored result of ``op_id`` in this worktree (:func:`result_ref`), or None when there is none. One rc.8
    stored where nothing shows whose it is gives ``write.result_owner_unknown`` (:func:`_owner_unknown`), unless
    it records ``plan_id``, the id of a plan this worktree recorded, which only this worktree's run could have
    written."""
    name = result_ref(site, op_id)
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    blob = site.store.repo.get(reference.target)
    if not isinstance(blob, pygit2.Blob) or blob.size > _RESULT_CAP:
        return _invalid(name, "it names no result blob")
    parsed = _parse(name, blob.data, _RESULT, "result", ResultRecord)
    unknown = _owner_unknown(site, name, op_id)
    if unknown is None or (isinstance(parsed, ResultRecord) and parsed.plan_id == plan_id):
        return parsed
    return unknown


def result_too_large(result: ResultRecord) -> Finding | None:
    """``write.plan_too_large`` for a result that :func:`read_result` couldn't read back, checked before anything
    is written, so no write publishes a reply it can't replay; None when it fits. Recovered slots are left out,
    as :func:`_bounded` may drop them."""
    reply = result.reply
    if isinstance(reply, PlanReply):
        reply = reply.model_copy(update={"recovered": [], "recovered_omitted": 0})
    size = len(_dump_result(result.model_copy(update={"reply": reply})))
    if size <= _RESULT_CAP:
        return None
    message = (
        f"the reply of this write would be {size} bytes, more than the {_RESULT_CAP} benchhand reads back as its "
        "result, so nothing was written; rewrite fewer files at once, or give the decision a shorter title"
    )
    return Finding(code=PLAN_TOO_LARGE, severity=Severity.error, subject="project", message=message)


def _bounded(result: ResultRecord) -> bytes:
    """``result`` as its blob, within the read cap: when its recovered slots don't all fit, the first ones that do,
    with ``recovered_omitted`` counting the rest. A slot left out is still listed by ``recovered list``."""
    data = _dump_result(result)
    if len(data) <= _RESULT_CAP or not isinstance(result.reply, PlanReply):
        return data  # a decision's reply holds no slots and is bounded by its fields
    kept: list[RecoveredSlot] = []
    reply = result.reply.model_copy(
        update={"recovered": kept, "recovered_omitted": len(result.reply.recovered)}
    )
    room = _RESULT_CAP - len(_dump_result(result.model_copy(update={"reply": reply})))
    for slot in result.reply.recovered:
        room -= len(_dump(slot)) + 1  # the slot and its comma
        if room < 0:
            break
        kept.append(slot)
    omitted = len(result.reply.recovered) - len(kept)
    reply = reply.model_copy(update={"recovered": kept, "recovered_omitted": omitted})
    data = _dump_result(result.model_copy(update={"reply": reply}))
    assert len(data) <= _RESULT_CAP  # the count only shrinks, and the room was measured with the largest
    return data


def write_result(site: PlanSite, result: ResultRecord) -> ResultRecord | Finding:
    """Create the result of ``result.op_id``, create-only, with B1 and B2, and return the stored one: when one is
    there already, that one, rc.8's included (:func:`result_ref`). The blob stays within the cap
    :func:`read_result` reads (:func:`_bounded`)."""
    blob = site.store.repo.create_blob(_bounded(result))
    try:
        create_ref(site.store, result_ref(site, result.op_id), blob)
    except pygit2.AlreadyExistsError:
        pass
    stored = read_result(site, result.op_id, result.plan_id)
    assert stored is not None  # the ref exists now, whoever created it
    return stored
