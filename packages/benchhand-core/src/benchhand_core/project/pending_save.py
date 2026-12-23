# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A named save's pending record and its settlement (design-v8.7 §5 Named save, Recovering a pending save; bead
bhn-gp6tx.9) [FI-6, FI-7, C-40].

- **The record**, ``store/pending-save``: ``save.json`` in the commit that ``<W>/pending-save`` names, whose parent
  is the version commit C, so C stays reachable while the save runs. It is created only, moved by matching update
  when step 8 records its ``disposition``, and deleted by matching delete at step 9.
- **The result**, ``store/save-result``: the blob ``<P>/results/<wt>/<op_id>`` names, created only.
- **Settling** (:func:`settle_pending`) runs under the project lock in Open step 3 and in every mutator before it
  writes, so the process that left the record is gone. The record is judged by the OID its tag ref holds, never by
  the name existing: a tag ref that is absent or holds another tag object means nothing was published, and the
  record is deleted after benchhand's own locks are unlinked; a tag ref that holds the recorded tag object means
  the version exists, and step 9 runs with the recorded ``disposition``, or, when none is recorded yet, with the
  one an uninterrupted save gives (this benchhand saves tag only: ``detached`` or ``tag_only``). A stray benchhand
  token of the project in this worktree's ``HEAD.lock`` or ``index.lock`` that no record names is unlinked too.
- **Format dispatch [C-40].** A record whose format this benchhand doesn't read gives ``store.format_unknown``,
  and no file, ref or lock changes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.pending_save_schema import (
    Kind,
    Outcome,
    PendingSaveRecord,
    SaveDisposition,
    SkipReason,
)
from benchhand_contracts.models.store.save_result_schema import SaveReply, SaveResultRecord
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.formats import dispatch
from benchhand_core.project.git_locks import HEAD_LOCK, INDEX_LOCK, release_lock, stray_tokens, token
from benchhand_core.project.pause import pause
from benchhand_core.project.plan_records import PlanSite, result_ref, utc_now
from benchhand_core.project.refs import create_ref, delete_ref, update_ref
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.versions import read_manifest
from benchhand_core.record.finding import info

__all__ = [
    "SAVE_FILE",
    "SETTLED",
    "PendingSave",
    "crossed",
    "decided",
    "delete_pending",
    "finish_save",
    "read_pending",
    "read_save_result",
    "settle_pending",
    "update_pending",
    "write_pending",
]

SAVE_FILE = "save.json"
SETTLED = "save.settled"
TAGS = "refs/tags/"
_PENDING = "benchhand.pending-save/1"
_RESULT = "benchhand.save-result/1"
_SCHEMA = "https://benchhand.dev/contracts/store/{}.schema.json"
_RECORD_CAP = 16 * 1024 * 1024  # bytes of a record read; its worktree plan lists every generated file
_RESULT_CAP = 64 * 1024  # bytes of a result read; a reply holds a few short fields
_SIGNATURE = ("benchhand", "benchhand@localhost")

PendingSave = tuple[pygit2.Oid, PendingSaveRecord]
"""The commit ``<W>/pending-save`` names, and its record."""


def crossed(point: str) -> None:
    """Cross the named boundary ``point`` of a save: its fault hook, then its pause point."""
    fault_point(point)
    pause(point)


def _invalid(record: str, detail: str) -> Finding:
    message = (
        f"{record} breaks its record's shape ({detail}), so nothing was changed; it is benchhand's own file"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=record, message=message)


def _parse(record: str, data: bytes, form: str, schema: str, model: Any) -> Any:
    try:
        document = json.loads(data)
    except RecursionError:
        return _invalid(record, "it nests too deeply to read")
    except ValueError:
        document = None

    def read(found: Mapping[str, Any]) -> Any:
        problems = violations(_SCHEMA.format(schema), dict(found))
        if problems:
            return _invalid(record, problems[0].message)
        return model.model_validate(found)

    return dispatch(record, document, {form: read})


def _dump(model: Any) -> bytes:
    return canonical_json(model.model_dump(mode="json", by_alias=True))


# The record


def _record_commit(site: PlanSite, record: PendingSaveRecord) -> tuple[pygit2.Oid, list[pygit2.Oid]]:
    repo = site.store.repo
    blob = repo.create_blob(_dump(record))
    builder = repo.TreeBuilder()
    builder.insert(SAVE_FILE, blob, pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    signature = pygit2.Signature(*_SIGNATURE)
    message = f"benchhand: pending save {record.op_id}\n"
    parents = [pygit2.Oid(hex=record.version_commit)]
    commit = repo.create_commit(None, signature, signature, message, tree, parents)
    return commit, [blob, tree]


def write_pending(site: PlanSite, record: PendingSaveRecord, written: list[pygit2.Oid]) -> pygit2.Oid:
    """Create ``<W>/pending-save``, create-only, naming a new commit of ``record``; B1 covers ``written``, the
    save's own objects, too. A record that is there raises ``pygit2.AlreadyExistsError``."""
    commit, objects = _record_commit(site, record)
    create_ref(site.store, site.state.ref("pending-save"), commit, written=[*objects, *written])
    return commit


def update_pending(site: PlanSite, old: pygit2.Oid, record: PendingSaveRecord) -> pygit2.Oid:
    """Move ``<W>/pending-save`` from ``old`` to a commit of ``record`` by matching update."""
    commit, objects = _record_commit(site, record)
    update_ref(site.store, site.state.ref("pending-save"), old, commit, written=objects)
    return commit


def delete_pending(site: PlanSite, commit: pygit2.Oid) -> None:
    """Delete ``<W>/pending-save`` while it names ``commit``, then B2."""
    delete_ref(site.store, site.state.ref("pending-save"), commit)


def read_pending(site: PlanSite) -> PendingSave | Finding | None:
    """The commit ``<W>/pending-save`` names and its record, or None when no save runs. A record whose format this
    benchhand doesn't read gives ``store.format_unknown``; one that breaks its schema ``write.record_invalid``."""
    name = site.state.ref("pending-save")
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    commit = site.store.repo.get(reference.target)
    entry = None
    if isinstance(commit, pygit2.Commit) and SAVE_FILE in commit.tree:
        entry = site.store.repo.get(commit.tree[SAVE_FILE].id)
    if (
        not isinstance(commit, pygit2.Commit)
        or not isinstance(entry, pygit2.Blob)
        or entry.size > _RECORD_CAP
    ):
        return _invalid(name, f"its commit holds no {SAVE_FILE}")
    parsed = _parse(name, entry.data, _PENDING, "pending-save", PendingSaveRecord)
    return parsed if isinstance(parsed, Finding) else (commit.id, parsed)


# The result


def read_save_result(site: PlanSite, op_id: str) -> SaveResultRecord | Finding | None:
    """The stored result of the save ``op_id``, or None when there is none."""
    name = result_ref(site, op_id)
    reference = site.store.repo.references.get(name)
    if reference is None:
        return None
    blob = site.store.repo.get(reference.target)
    if not isinstance(blob, pygit2.Blob) or blob.size > _RESULT_CAP:
        return _invalid(name, "it names no result blob")
    return _parse(name, blob.data, _RESULT, "save-result", SaveResultRecord)


def _write_result(site: PlanSite, record: PendingSaveRecord, disposition: SaveDisposition) -> None:
    """Step 9 (a): create the result, create-only; one that is there already is the same reply."""
    reply = SaveReply(
        version=_version_of(site, record),
        tag=record.tag,
        tag_object=record.tag_object,
        version_commit=record.version_commit,
        base=record.old_tip,
        disposition=disposition,
    )
    result = SaveResultRecord(format=_RESULT, op_id=record.op_id, kind="save", at=utc_now(), reply=reply)
    blob = site.store.repo.create_blob(_dump(result))
    try:
        create_ref(site.store, result_ref(site, record.op_id), blob)
    except pygit2.AlreadyExistsError:
        pass


def _version_of(site: PlanSite, record: PendingSaveRecord) -> str:
    """The version C's manifest names: the save wrote it, so one that isn't there is a damaged store."""
    manifest = read_manifest(site.store.repo, pygit2.Oid(hex=record.version_commit), record.project_path)
    if manifest is None or manifest.project_id != site.project_id:
        raise ValueError(f"the version commit of {record.tag} holds no manifest of this project")
    return manifest.version


# Settling


def decided(record: PendingSaveRecord) -> SaveDisposition:
    """The disposition step 8 gives the save ``record`` in this benchhand, which saves tag only."""
    reason = SkipReason.detached if record.head.kind == Kind.detached else SkipReason.tag_only
    return SaveDisposition(outcome=Outcome.skipped, reason=reason)


def finish_save(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> SaveDisposition:
    """Step 9 with the recorded disposition: (a) the result, (b) ``<W>/head`` to C, (c) the record deleted, (d)
    benchhand's own locks unlinked. Each part finds the state an earlier run left and goes on from there."""
    disposition = record.disposition or decided(record)
    _write_result(site, record, disposition)
    crossed("step9.result")
    _head_to(site, pygit2.Oid(hex=record.version_commit))
    crossed("step9.head")
    delete_pending(site, commit)
    crossed("step9.record_deleted")
    held = token(site.project_id, record.op_id)
    release_lock(site.store.git_dir, INDEX_LOCK, held)
    release_lock(site.store.git_dir, HEAD_LOCK, held)
    return disposition


def _head_to(site: PlanSite, version: pygit2.Oid) -> None:
    name = site.state.ref("head")
    reference = site.store.repo.references.get(name)
    if reference is None:
        create_ref(site.store, name, version)
    elif reference.target != version:
        update_ref(site.store, name, pygit2.Oid(hex=str(reference.target)), version)


def settle_pending(site: PlanSite) -> list[Finding] | Finding:
    """Settle the pending save this worktree's ``<W>/pending-save`` names, then unlink each stray benchhand token of
    the project in this worktree's git locks. The caller holds the project lock. A record whose format this
    benchhand doesn't read, or that breaks its schema, is the refusal, and nothing changes."""
    pending = read_pending(site)
    if isinstance(pending, Finding):
        return pending
    findings: list[Finding] = []
    if pending is not None:
        findings.append(_settle(site, *pending))
    for name, held in stray_tokens(site.store.git_dir, site.project_id):
        release_lock(site.store.git_dir, name, held)
    return findings


def _settle(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> Finding:
    tag = site.store.repo.references.get(f"{TAGS}{record.tag}")
    if tag is None or tag.target != pygit2.Oid(hex=record.tag_object):
        held = token(site.project_id, record.op_id)
        release_lock(site.store.git_dir, INDEX_LOCK, held)
        release_lock(site.store.git_dir, HEAD_LOCK, held)
        delete_pending(site, commit)
        message = f"a save of {record.tag} was interrupted before its tag was created, so no version was made"
        return info(SETTLED, ".", message, subject=record.tag)
    if record.disposition is None:
        record = record.model_copy(update={"disposition": decided(record)})
        commit = update_pending(site, commit, record)
    finish_save(site, commit, record)
    message = f"a save of {record.tag} was interrupted after its tag was created; the version is saved"
    return info(SETTLED, ".", message, subject=record.tag)
