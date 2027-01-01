# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The records of a write plan, read and written through their contracts (design-v8.7 §§3, 5 Write plans; bead
bhn-gp6tx.2).

- **The intent**, ``store/intent``: ``intent.json`` in the commit that ``<W>/intent`` names, whose parents are the
  plan's ``from`` and ``to``, so both stay reachable while it runs.
- **Slot and check records**, ``store/slot`` and ``store/slot-check``, are the one-path write's
  (:mod:`~benchhand_core.project.slots`), shared, so ``benchhand recovered list`` reads both.
- **The result**, ``store/result``: the blob that ``<P>/results/by-id/wt-<wtid>/<op_id>`` names, created only, keyed
  by the worktree's id as drafts are, so no folder name can make two worktrees share a bucket (design-v8.7 §3;
  ADR-0032). rc.8 created it under ``<P>/results/<name>/<op_id>``, ``<name>`` a worktree's folder name, which two
  worktrees can share, so a result found only there is never taken for this worktree's reply: it is
  ``write.result_owner_unknown``, kept, and the call isn't run again (:func:`read_result`). A replay it refuses
  names the person's way out (:func:`with_replay_recovery`).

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
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.formats import dispatch
from benchhand_core.project.refs import REF_ROOT, WorktreeState, create_ref
from benchhand_core.project.retention import results_bucket
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.store import Store

__all__ = [
    "INTENT_FILE",
    "PLAN_TOO_LARGE",
    "RECORD_INVALID",
    "RESULT_OWNER_UNKNOWN",
    "PlanSite",
    "read_intent",
    "read_intent_at",
    "read_result",
    "result_ref",
    "result_too_large",
    "utc_now",
    "with_replay_recovery",
    "write_intent",
    "write_result",
]

PLAN_TOO_LARGE = "write.plan_too_large"
RESULT_OWNER_UNKNOWN = "write.result_owner_unknown"
INTENT_FILE = "intent.json"

_INTENT = "benchhand.intent/1"
_RESULT = "benchhand.result/1"
_SCHEMA = contract_id("store/{}.schema.json")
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
    return read_intent_at(site.store, site.state.ref("intent"))


def read_intent_at(store: Store, name: str) -> tuple[pygit2.Oid, IntentRecord] | Finding | None:
    """The commit the intent ref ``name`` names and its record, as :func:`read_intent` reads it, for any worktree's
    ``<W>``, a gone one's included (the sweep, :mod:`~benchhand_core.project.sweep`)."""
    reference = store.repo.references.get(name)
    if reference is None:
        return None
    commit = store.repo.get(reference.target)
    entry = None
    if isinstance(commit, pygit2.Commit) and INTENT_FILE in commit.tree:
        entry = store.repo.get(commit.tree[INTENT_FILE].id)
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
    """``<P>/results/by-id/wt-<wtid>/<op_id>``, this worktree's result of ``op_id``."""
    return f"{results_bucket(site.project_id, site.state.worktree_id)}{op_id}"


def _rc8_results(site: PlanSite, op_id: str) -> list[str]:
    """The results of ``op_id`` that rc.8 stored, under ``<P>/results/<name>/<op_id>``, whatever ``<name>``: one
    segment less below ``results/`` than the worktree id layout, so no name of one is a name of the other."""
    prefix = f"{REF_ROOT}{site.project_id}/results/"
    suffix = f"/{op_id}"
    return sorted(
        name
        for name in site.store.repo.references
        if name.startswith(prefix) and name.endswith(suffix) and "/" not in name[len(prefix) : -len(suffix)]
    )


def _owner_unknown(name: str, op_id: str) -> Finding:
    message = (
        f"{name} is a reply an earlier benchhand stored for op_id {op_id} under a worktree's folder name, which two "
        "worktrees can share, so nothing shows which worktree's reply it is; it is kept, nothing was changed, and "
        "nothing was written again: retry with a new op_id"
    )
    return Finding(code=RESULT_OWNER_UNKNOWN, severity=Severity.error, subject=name, message=message)


def with_replay_recovery(site: PlanSite, refused: Finding, plan_id: str) -> Finding:
    """``refused`` with the way out of a replay of the plan ``plan_id`` that an rc.8 result of its ``op_id``
    refuses (:func:`read_result`): no replay can finish it, so the action names how a person checks that the
    result is this plan's, the one delete that frees it, and the replay that then finishes it. Any other finding,
    or one whose result is gone, is ``refused`` itself."""
    name = refused.subject
    reference = None if name is None else site.store.repo.references.get(name)
    if refused.code != RESULT_OWNER_UNKNOWN or reference is None:
        return refused
    target = reference.target
    action = (
        f"Read it with `git cat-file -p {target}`. If its plan_id is {plan_id}, it is this plan's reply: delete "
        f"it with `git update-ref -d {name} {target}`, then run `benchhand replay --resume` or "
        "`benchhand replay --abort`, the direction its reply records. If it names another plan, it is another "
        "worktree's reply: leave it."
    )
    return refused.model_copy(update={"action": action})


def read_result(site: PlanSite, op_id: str) -> ResultRecord | Finding | None:
    """The stored result of ``op_id`` in this worktree (:func:`result_ref`), or None when there is none. When it
    has none and rc.8 stored one of ``op_id`` under a folder name (:func:`_rc8_results`), nothing shows whose it
    is: ``write.result_owner_unknown``, and that result is never returned, deleted or written again."""
    name = result_ref(site, op_id)
    reference = site.store.repo.references.get(name)
    if reference is None:
        legacy = _rc8_results(site, op_id)
        return _owner_unknown(legacy[0], op_id) if legacy else None
    blob = site.store.repo.get(reference.target)
    if not isinstance(blob, pygit2.Blob) or blob.size > _RESULT_CAP:
        return _invalid(name, "it names no result blob")
    return _parse(name, blob.data, _RESULT, "result", ResultRecord)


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
    there already, that one. The blob stays within the cap :func:`read_result` reads (:func:`_bounded`)."""
    blob = site.store.repo.create_blob(_bounded(result))
    try:
        create_ref(site.store, result_ref(site, result.op_id), blob)
    except pygit2.AlreadyExistsError:
        pass
    stored = read_result(site, result.op_id)
    assert stored is not None  # the ref exists now, whoever created it
    return stored
