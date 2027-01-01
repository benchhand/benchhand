# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A named save's pending record and its settlement (design-v8.7 §5 Named save, Recovering a pending save; bead
bhn-gp6tx.9) [FI-6, FI-7, C-40].

- **The record**, ``store/pending-save``: ``save.json`` in the commit that ``<W>/pending-save`` names, whose parent
  is the version commit C, so C stays reachable while the save runs. It is created only, moved by matching update
  when step 8 records its ``disposition``, and deleted by matching delete at step 9. Besides the save's refs it holds
  the facts of its reply that no later read can rebuild (its findings, save checks, suggestion and whether
  ``[git] branch`` is ``never``), so the result is the reply the save gave whichever process writes it.
- **The result**, ``store/save-result``: the blob ``<P>/results/by-id/wt-<wtid>/<op_id>`` names, created only.
- **Writes are bounded as reads are.** The writer refuses a record past :data:`RECORD_CAP`, the record step 8
  rewrites with its ``disposition`` too, and a record whose result would be past :data:`RESULT_CAP`, with
  :class:`RecordTooLarge`, before any ref names it, so a save never publishes a version its own settlement can't
  read.
- **Settling** (:func:`settle_pending`) runs under the project lock in Open step 3 and in every mutator before it
  writes, so the process that left the record is gone. A record of another project folder than the caller's is
  ``project.moved``, and nothing changes (design-v8.7 §1). The record is judged by the OID its tag ref holds, never
  by the name existing: a tag ref that is absent or holds another tag object means nothing was published, and the
  record is deleted after benchhand's own locks are unlinked; a tag ref that holds the recorded tag object means
  the version exists, and step 9 runs with the recorded ``disposition``, or, when none is recorded yet, after step 8
  by §12's recovery table (:func:`~benchhand_core.project.branch_update.resume_step8`), which may be ``git.busy``
  while another tool holds a git lock, with the record kept. A settled save that made a version adds the findings
  its disposition gives (:func:`~benchhand_core.project.save_outcome.outcome_findings`) to ``save.settled``, so the
  open or mutator that settled it says what the branch, the index and the files did. A stray benchhand
  token of the project in this worktree's ``HEAD.lock`` or ``index.lock`` that no record names is unlinked too,
  once the record's deletion barrier has run again, since the run that deleted it may have died or failed before
  its B2. A leftover copy of the index from a killed step 8 of the project is removed too, and git's lock of the
  branch when it holds the save's token.
- **A ref in place is synced again before it counts as done.** The run that wrote the tag, the result,
  ``<W>/head``, the record with its disposition, or the branch step 8 moved may have died, or failed, before that
  ref's B2, so settling runs B2 again (:func:`~benchhand_core.project.refs.sync_ref`) on each one it finds in place
  before it goes on: a recorded disposition before step 9 unlinks a lock, and the branch before step 8 writes a
  file or the index. A sync or write
  that fails while settling is the refusal (``store.sync_failed`` or ``save.write_failed``), and the record and the
  locks stay for the next open or mutator.
- **Other worktrees** are read, never settled: :func:`pending_elsewhere` and :func:`result_elsewhere` tell a retry
  in one worktree of a save that another worktree ran whether that save still waits for its settlement there, or
  what its stored reply is.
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
    Outcome,
    PendingSaveRecord,
    SaveDisposition,
    SkipReason,
)
from benchhand_contracts.models.store.result_schema import RecoveredSlot
from benchhand_contracts.models.store.save_result_schema import SaveReply, SaveResultRecord
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.formats import dispatch
from benchhand_core.project.git_locks import (
    HEAD_LOCK,
    INDEX_LOCK,
    branch_lock,
    release_lock,
    remove_index_copies,
    stray_tokens,
    token,
)
from benchhand_core.project.pause import pause
from benchhand_core.project.plan_records import PlanSite, result_ref, utc_now
from benchhand_core.project.refs import (
    REF_ROOT,
    RefMovedError,
    RefSyncError,
    WorktreeState,
    create_ref,
    delete_ref,
    sync_deleted,
    sync_ref,
    update_ref,
)
from benchhand_core.project.save_outcome import BRANCH_SKIPPED, outcome_findings
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.store import Store
from benchhand_core.project.versions import object_header, read_manifest
from benchhand_core.record.finding import error, info

__all__ = [
    "BRANCH_SKIPPED",
    "CHECKED_OUT_CAP",
    "RECORD_CAP",
    "RESULT_CAP",
    "SAVE_FILE",
    "SETTLED",
    "SYNC_FAILED",
    "WRITE_FAILED",
    "PendingSave",
    "RecordTooLarge",
    "crossed",
    "delete_pending",
    "finish_save",
    "parse_record",
    "pending_elsewhere",
    "read_pending",
    "read_pending_at",
    "read_save_result",
    "result_elsewhere",
    "settle_pending",
    "update_pending",
    "widest",
    "write_pending",
]

SAVE_FILE = "save.json"
SETTLED = "save.settled"
SYNC_FAILED = "store.sync_failed"
WRITE_FAILED = "save.write_failed"
MOVED = "project.moved"
TAGS = "refs/tags/"
_PENDING = "benchhand.pending-save/1"
_RESULT = "benchhand.save-result/1"
_SCHEMA = contract_id("store/{}.schema.json")
RECORD_CAP = 16 * 1024 * 1024
"""Bytes of a pending-save record read, and written: its worktree plan lists every generated file."""
CHECKED_OUT_CAP = 4096
"""Characters of the other worktree's folder a ``branch_checked_out`` skip records, as its schema takes them."""
RESULT_CAP = 16 * 1024 * 1024
"""Bytes of a save result read, and written: it holds the record's findings, checks and suggestion."""
_SIGNATURE = ("benchhand", "benchhand@localhost")
_PROJECT = "."

PendingSave = tuple[pygit2.Oid, PendingSaveRecord]
"""The commit ``<W>/pending-save`` names, and its record."""


class RecordTooLarge(ValueError):
    """A record the save would write is past the cap its reader reads: nothing was written."""

    def __init__(self, record: str, size: int, cap: int) -> None:
        super().__init__(f"the {record} would be {size:,} bytes, past the {cap:,} its reader reads")
        self.record = record
        self.size = size
        self.cap = cap


def crossed(point: str) -> None:
    """Cross the named boundary ``point`` of a save: its fault hook, then its pause point."""
    fault_point(point)
    pause(point)


def _invalid(record: str, detail: str) -> Finding:
    message = (
        f"{record} breaks its record's shape ({detail}), so nothing was changed; it is benchhand's own file"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=record, message=message)


def parse_record(record: str, data: bytes, form: str, schema: str, model: Any) -> Any:
    """The record ``record``, ``data``, read by its format: ``form`` read as ``model`` once its schema ``schema``
    (``store/<schema>``) passes, a format this benchhand doesn't read ``store.format_unknown``, and bytes that break
    the schema ``write.record_invalid``."""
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
    return canonical_json(model.model_dump(mode="json", by_alias=True, exclude_unset=True))


def _written(model: Any, schema: str, what: str, cap: int) -> bytes:
    """The bytes of the record ``model`` to write, once they pass the ``store/<schema>`` schema and the cap of its
    reader; a record its reader would refuse raises :class:`RecordTooLarge` or ``ValueError``, before any write."""
    data = _dump(model)
    if len(data) > cap:
        raise RecordTooLarge(what, len(data), cap)
    problems = violations(_SCHEMA.format(schema), json.loads(data))
    if problems:
        raise ValueError(f"the {what} would break its shape: {problems[0].message}")
    return data


# The record


def _record_commit(site: PlanSite, record: PendingSaveRecord) -> tuple[pygit2.Oid, list[pygit2.Oid]]:
    data = _written(record, "pending-save", "pending-save record", RECORD_CAP)
    repo = site.store.repo
    blob = repo.create_blob(data)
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
    save's own objects, too. A record that is there raises ``pygit2.AlreadyExistsError``; a record, the largest
    record step 8 can rewrite it to with its disposition, or the largest result it can settle to (:func:`_largest`),
    past its reader's cap raises :class:`RecordTooLarge`, and no ref is written."""
    dispositions = [record.disposition] if record.disposition is not None else _largest(record)
    for disposition in dispositions:
        if record.disposition is None:  # step 8 rewrites it with its disposition, after the tag
            installed = disposition.outcome == Outcome.integrated
            updated = record.model_copy(update={"disposition": disposition, "index_installed": installed})
            _written(updated, "pending-save", "pending-save record", RECORD_CAP)
        _written(_result(site, record, disposition), "save-result", "save result", RESULT_CAP)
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
    return read_pending_at(site.store, site.state.ref("pending-save"))


def read_pending_at(store: Store, name: str) -> PendingSave | Finding | None:
    """The commit the pending-save ref ``name`` names and its record, as :func:`read_pending` reads it, for any
    worktree's ``<W>``, a gone one's included (the sweep, :mod:`~benchhand_core.project.sweep`)."""
    repo = store.repo
    reference = repo.references.get(name)
    if reference is None:
        return None
    commit = repo.get(reference.target)
    entry = (
        commit.tree[SAVE_FILE].id if isinstance(commit, pygit2.Commit) and SAVE_FILE in commit.tree else None
    )
    kind, size = object_header(repo, entry)
    if entry is None or kind != pygit2.enums.ObjectType.BLOB or size > RECORD_CAP:
        return _invalid(name, f"its commit holds no {SAVE_FILE} of at most {RECORD_CAP:,} bytes")
    assert isinstance(commit, pygit2.Commit)  # entry is a path of its tree
    data = repo[entry].peel(pygit2.Blob).data
    parsed = parse_record(name, data, _PENDING, "pending-save", PendingSaveRecord)
    return parsed if isinstance(parsed, Finding) else (commit.id, parsed)


# The result


def read_save_result(site: PlanSite, op_id: str) -> SaveResultRecord | Finding | None:
    """The stored result of the save ``op_id`` in this worktree, or None when there is none. A result that records
    another ``op_id``, as a ref repaired onto another save's blob does, reads as unreadable, like one that breaks
    its shape: it is another save's reply, and no evidence of this one."""
    name = result_ref(site, op_id)
    found = _read_result(site.store.repo, name)
    if isinstance(found, SaveResultRecord) and found.op_id != op_id:
        return _invalid(name, "it records another save's result")
    return found


def _read_result(repo: pygit2.Repository, name: str) -> SaveResultRecord | Finding | None:
    reference = repo.references.get(name)
    if reference is None:
        return None
    kind, size = object_header(repo, reference.target)
    if kind != pygit2.enums.ObjectType.BLOB or size > RESULT_CAP:
        return _invalid(name, f"it names no result blob of at most {RESULT_CAP:,} bytes")
    data = repo[reference.target].peel(pygit2.Blob).data
    return parse_record(name, data, _RESULT, "save-result", SaveResultRecord)


def result_elsewhere(site: PlanSite, op_id: str) -> SaveResultRecord | None:
    """The stored result of the save ``op_id`` that another worktree's settlement wrote, read only, or None: a
    result is the reply of its save whichever worktree reads it. One that can't be read is passed over."""
    own = result_ref(site, op_id)
    folder = f"{REF_ROOT}{site.project_id}/results/"
    for name in site.store.repo.references:
        if name == own or not (name.startswith(folder) and name.endswith(f"/{op_id}")):
            continue
        found = _read_result(site.store.repo, name)
        if isinstance(found, SaveResultRecord) and found.op_id == op_id:
            return found
    return None


def pending_elsewhere(site: PlanSite, op_id: str) -> tuple[PendingSaveRecord, ...]:
    """The records of the save ``op_id`` in another worktree's ``<W>/pending-save`` of this project, read only: its
    version may be published, and only that worktree settles it. A record that can't be read is passed over. Each
    names the tag and the tag object its save wrote, so a caller can tell whether the tag's ref still names it."""
    found: list[PendingSaveRecord] = []
    for name in site.store.repo.references:
        state = WorktreeState.of(name, site.project_id)
        if state is None or state[1] != "pending-save" or state[0] == site.state:
            continue
        record = read_pending(PlanSite(site.store, state[0], site.folder, site.project_path))
        if isinstance(record, tuple) and record[1].op_id == op_id:
            found.append(record[1])
    return tuple(found)


def _result(site: PlanSite, record: PendingSaveRecord, disposition: SaveDisposition) -> SaveResultRecord:
    reply = SaveReply(
        version=_version_of(site, record),
        tag=record.tag,
        tag_object=record.tag_object,
        version_commit=record.version_commit,
        base=record.old_tip,
        disposition=disposition,
        findings=[*record.findings, *outcome_findings(site.store.repo, record, disposition)],
        checks=record.checks,
        suggestion=record.suggestion,
    )
    return SaveResultRecord(format=_RESULT, op_id=record.op_id, kind="save", at=utc_now(), reply=reply)


def _write_result(site: PlanSite, record: PendingSaveRecord, disposition: SaveDisposition) -> None:
    """Step 9 (a): create the result, create-only. One that is there already counts only when it is this save's
    reply, of its ``op_id`` and its tag object, written by a run that may have died before its B2, so B2 runs again.
    Any other, such as another call's reply under the same ``op_id``, raises ``ValueError``: crediting it would
    give a retry another reply than this save's, so the record stays and the settlement is refused."""
    name = result_ref(site, record.op_id)
    if site.store.repo.references.get(name) is not None:
        found = read_save_result(site, record.op_id)
        if not isinstance(found, SaveResultRecord) or found.reply.tag_object != record.tag_object:
            raise ValueError(f"{name} holds another reply than the save of {record.tag}")
        sync_ref(site.store, name)
        return
    data = _written(_result(site, record, disposition), "save-result", "save result", RESULT_CAP)
    create_ref(site.store, name, site.store.repo.create_blob(data))


def _version_of(site: PlanSite, record: PendingSaveRecord) -> str:
    """The version C's manifest names: the save wrote it, so one that isn't there is a damaged store."""
    manifest = read_manifest(site.store.repo, pygit2.Oid(hex=record.version_commit), record.project_path)
    if manifest is None or manifest.project_id != site.project_id:
        raise ValueError(f"the version commit of {record.tag} holds no manifest of this project")
    return manifest.version


# Settling


def widest(record: PendingSaveRecord) -> SaveDisposition:
    """The largest disposition step 8 can record for the save ``record``: integrated, with every worktree-plan path
    kept and a slot named for each, which step 8 bounds its list of slots to. A record and a result within their
    caps with it stay within them whatever step 8 decides."""
    paths = [entry.path for entry in record.worktree_plan]
    slots = [
        RecoveredSlot(
            path=path, slot=f".benchhand/recovered/{record.op_id}/{record.op_id}/{path.rsplit('/', 1)[-1]}"
        )
        for path in paths
    ]
    return SaveDisposition(outcome=Outcome.integrated, reason=None, worktree_conflicts=paths, recovered=slots)


def _largest(record: PendingSaveRecord) -> list[SaveDisposition]:
    """The dispositions step 8 can record for the save ``record`` whose record or result is the largest of its
    kind: :func:`widest`; ``checkout_not_updated`` with the same lists, whose reply also names the managed paths and
    the command that restores them; and a ``branch_checked_out`` skip naming another worktree's folder at the most
    characters the record takes."""
    integrated = widest(record)
    not_updated = integrated.model_copy(
        update={"outcome": Outcome.checkout_not_updated, "reason": SkipReason.index_lock_lost}
    )
    checked_out = SaveDisposition(
        outcome=Outcome.skipped, reason=SkipReason.branch_checked_out, checked_out_in="/" * CHECKED_OUT_CAP
    )
    return [integrated, not_updated, checked_out]


def finish_save(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> SaveDisposition:
    """Step 9 with the recorded disposition: (a) the result, (b) ``<W>/head`` to C, (c) the record deleted, (d)
    benchhand's own locks unlinked. Each part finds the state an earlier run left and goes on from there, and a ref
    it finds in place is synced again first."""
    disposition = record.disposition
    if disposition is None:
        raise ValueError(f"the save of {record.tag} reached step 9 with no disposition recorded")
    _write_result(site, record, disposition)
    crossed("step9.result")
    _head_to(site, pygit2.Oid(hex=record.version_commit))
    crossed("step9.head")
    held = token(site.project_id, record.op_id)
    if record.head.branch is not None:  # step 8 unlinks it after the mark; a kill in between leaves it
        release_lock(*branch_lock(site.store.common_dir, record.head.branch), held)
    delete_pending(site, commit)
    crossed("step9.record_deleted")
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
    else:
        sync_ref(site.store, name)


def settle_pending(site: PlanSite) -> list[Finding] | Finding:
    """Settle the pending save this worktree's ``<W>/pending-save`` names, then unlink each stray benchhand token of
    the project in this worktree's git locks. The caller holds the project lock. A record whose format this
    benchhand doesn't read, or that breaks its schema, or that another project folder wrote, is the refusal, and
    nothing changes; a write or sync that fails while settling is the refusal too, and the record and the locks
    stay."""
    pending = read_pending(site)
    if isinstance(pending, Finding):
        return pending
    try:
        settled = [] if pending is None else _settle(site, *pending)
        if isinstance(settled, Finding):
            return settled
        strays = stray_tokens(site.store.git_dir, site.project_id)
        if strays and pending is None:  # the record's delete may have died or failed before its B2
            sync_deleted(site.store, site.state.ref("pending-save"))
        for name, held in strays:
            release_lock(site.store.git_dir, name, held)
        remove_index_copies(site.store.git_dir, site.project_id)
    except (OSError, pygit2.GitError, RefMovedError, ValueError) as failed:
        return _unsettled(None if pending is None else pending[1], failed)
    return settled


def _settle(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> list[Finding] | Finding:
    """Settle the record: ``save.settled``, and for a version that exists the findings its disposition gives, as
    the save's reply gives them; a refusal is the one finding."""
    if record.project_path != site.project_path:
        return _elsewhere(record, site)
    tag = site.store.repo.references.get(f"{TAGS}{record.tag}")
    if tag is None or tag.target != pygit2.Oid(hex=record.tag_object):
        held = token(site.project_id, record.op_id)
        release_lock(site.store.git_dir, INDEX_LOCK, held)
        release_lock(site.store.git_dir, HEAD_LOCK, held)
        delete_pending(site, commit)
        message = f"a save of {record.tag} was interrupted before its tag was created, so no version was made"
        return [info(SETTLED, _PROJECT, message, subject=record.tag)]
    sync_ref(site.store, f"{TAGS}{record.tag}", published=True)
    if record.disposition is not None:  # the run that recorded it may have died before its B2
        sync_ref(site.store, site.state.ref("pending-save"))
    else:
        # branch_update runs step 8 through this module's record helpers, so it is imported where it is used
        from benchhand_core.project.branch_update import resume_step8  # noqa: PLC0415 - it imports this module

        resumed = resume_step8(site, commit, record)
        if isinstance(resumed, Finding):
            return resumed
        commit, record = resumed
    disposition = finish_save(site, commit, record)
    message = f"a save of {record.tag} was interrupted after its tag was created; the version is saved"
    settled = info(SETTLED, _PROJECT, message, subject=record.tag)
    return [settled, *outcome_findings(site.store.repo, record, disposition)]


def _elsewhere(record: PendingSaveRecord, site: PlanSite) -> Finding:
    message = (
        f"this worktree's named save of {record.tag} ran in the project folder {record.project_path}, not in "
        f"{site.project_path}, so it is settled only there and nothing was changed; open {record.project_path}"
    )
    return error(MOVED, _PROJECT, message, subject=record.tag)


def _unsettled(record: PendingSaveRecord | None, failed: Exception) -> Finding:
    """The refusal of a settlement that failed partway: the record and the locks stay for the next try."""
    what = "a stray lock" if record is None else f"the interrupted save of {record.tag}"
    if isinstance(failed, RefSyncError):
        message = (
            f"{failed.ref} couldn't be synced to disk while settling {what}, so nothing else was written; git commit "
            "and git switch stay blocked in this worktree until the next open or benchhand write settles it"
        )
        return error(SYNC_FAILED, _PROJECT, message, subject=failed.ref)
    reason = failed.strerror if isinstance(failed, OSError) and failed.strerror else str(failed)
    message = (
        f"{what} couldn't be settled ({reason}), so nothing else was written; git commit and git switch stay "
        "blocked in this worktree until the next open or benchhand write settles it"
    )
    return error(WRITE_FAILED, _PROJECT, message)
