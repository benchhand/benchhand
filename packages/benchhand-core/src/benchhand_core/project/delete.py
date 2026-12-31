# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.delete``: delete a saved version, leaving its tombstone (design-v8.7 §5 Delete; bead bhn-dvcjf.3, M5.3)
[RI-7, VI-RI7, V7-11, V7-12].

Each call names the version and ``tag_object``, the tag object the caller read for it from ``version.list`` or
``version.save``, so it acts only on that object. Under the project lock:

1. **The sweep.** The sweep of gone worktrees runs first (§9), then every ``<P>/wt/*/`` ref is read directly, as GC
   reads its roots. A sweep that stops on a root it can't read refuses the delete with
   ``delete.worktree_unreadable``, and so does a ``head``, ``intent`` or ``pending-save`` ref that names no commit.
   The tombstones are settled as an open settles them (:func:`~benchhand_core.project.tombstones.settle_tombstones`).
2. **A retry.** When ``<P>/deleted/<tag_object>`` holds a tombstone of that version, by its exact semver or tag name,
   an earlier run deleted it: its D1 gets B2 again and the reply is that tombstone, whatever tag holds the name now,
   so a tag of the same name that a fetch brought since stays. A tombstone under that key that can't be read, or that
   names another version, refuses the call.
3. **The refusals.** A version this project saved no live tag of is ``delete.version_unknown``, and one whose live tag
   holds another tag object than ``tag_object`` is ``delete.tag_moved``. A released one, whose
   ``refs/tags/release/<pfx><semver>`` exists, is ``delete.released``. One with ``<P>/release-pending/<semver>`` is
   ``delete.pending`` naming the pending release and its commit, until ``release.withdraw`` clears it or
   ``release.compose`` issues it. One that the ``head`` of any worktree names, or whose commit an ``intent`` or
   ``pending-save`` record commit has as a parent, is ``delete.pending`` naming each such worktree: a save that a kill
   left in worktree A is finished by A's next open, not deleted from under it by worktree B.
4. **D1.** Create ``<P>/deleted/<tag-object-oid>``, create-only, naming the ``store/tombstone`` blob: the version, its
   tag's exact name, its tag object, its version commit, its build commit (the target of ``<P>/builds/<V>``, or none),
   the time, and the ``previous`` and ``merged`` edges from its manifest. B1, then B2: the commit point, so every
   reader hides the tag from here on (:func:`~benchhand_core.project.versions.tombstoned`).
5. **D2.** Delete the version tag only while it still holds that tag object, then B2. A tag that holds another
   object by then stays, and so does the build: no D3 follows.
6. **D3.** Delete ``<P>/builds/<V>`` only while it still holds that build commit and no live tag, read again now,
   still peels to the version commit, then B2. A tag another tombstone holds is live here, and so is the version
   commit of a tombstone whose D1 the settling couldn't sync.

A ref that moved since the delete read it counts as done and is left as it is, as the open's settling counts it. The
pause points ``delete.tombstoned`` (after D1's B2) and ``delete.untagged`` (after D2's) serve the kill tests, and the
fault point ``delete.recording`` (before the tombstone blob) the fault tests.

An ENOSPC, EIO or failed sync is a :class:`~benchhand_core.project.write_stop.WriteStopped` (``store.sync_failed`` for
a ref's B2, ``store.write_failed`` for any other write) whose ``published`` is true exactly when a tombstone of this
version, under the key ``tag_object`` names, is in place once the failure is caught, D1 being the commit point: a
failed B2 of D2 or D3 is ``published: true``, and the next open settles the rest (design-v8.7 §3, What ``published``
means; M5.5)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.faults import fault_point
from benchhand_core.project.open import Opened, handle_site, recheck_site
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import WorktreeState, create_ref, native_write, sync_ref, tombstone_ref
from benchhand_core.project.store import Store
from benchhand_core.project.sweep import sweep_gone_worktrees
from benchhand_core.project.tombstones import (
    TOMBSTONE_FORMAT,
    build_ref_of,
    delete_build,
    delete_tag,
    live_commits,
    names_deleted,
    settle,
    tombstone_of,
)
from benchhand_core.project.versions import VersionTag, read_manifest, saved_versions
from benchhand_core.project.write_stop import WriteStopped, write_stopped
from benchhand_core.record.finding import error
from benchhand_core.release.pending import pending_ref, release_tag
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "PENDING",
    "RECORD_UNREADABLE",
    "RELEASED",
    "TAG_MOVED",
    "VERSION_UNKNOWN",
    "WORKTREE_UNREADABLE",
    "Deleted",
    "delete_version",
]

VERSION_UNKNOWN = "delete.version_unknown"
TAG_MOVED = "delete.tag_moved"
RELEASED = "delete.released"
PENDING = "delete.pending"
WORKTREE_UNREADABLE = "delete.worktree_unreadable"
RECORD_UNREADABLE = "delete.record_unreadable"
_NAMING_KINDS = ("head", "intent", "pending-save")


@dataclass(frozen=True)
class Deleted:
    """The deleted version: its semver, its tombstone's ref and record, and the warnings of the settling."""

    version: str
    tombstone: str
    record: TombstoneRecord
    findings: tuple[Finding, ...] = ()


class _Stop(Exception):
    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _stop(code: str, message: str, subject: str) -> _Stop:
    return _Stop(error(code, ".", message, subject=subject))


def _live(store: Store, opened: Opened, version: str) -> VersionTag | None:
    """The one live tag of ``version``, by its exact version or tag name; None when this project has none."""
    saved = saved_versions(store.repo, opened.project_id, opened.project_path)
    found = [tag for tag in saved.tags if version in (tag.version, tag.name) and tag.owned]
    if len(found) > 1:
        raise _stop(VERSION_UNKNOWN, f"{version}: more than one tag names it, so nothing is deleted", version)
    return found[0] if found and found[0].commit is not None else None


def _deleted_already(store: Store, project_id: str, version: str, tag_object: str) -> Deleted | None:
    """The tombstone of ``tag_object`` that a run before this one wrote, when it names ``version`` exactly, with its
    D1 synced again so the reply is on disk; None when there is none. A tombstone under that key that can't be read,
    or that names another version, stops the call."""
    found = tombstone_of(store.repo, project_id, tag_object)
    if found is None:
        return None
    if isinstance(found, Finding):
        raise _Stop(error(RECORD_UNREADABLE, ".", found.message, subject=found.subject or version))
    if not names_deleted(version, found):
        message = (
            f"{version}: the tag object {tag_object} is the deleted version {found.tag_name}, not one of that name, "
            "so nothing is deleted"
        )
        raise _stop(VERSION_UNKNOWN, message, version)
    name = tombstone_ref(project_id, tag_object)
    sync_ref(store, name, published=True)
    return Deleted(found.version, name, found)


def _swept(store: Store, project_id: str, version: str) -> None:
    swept = sweep_gone_worktrees(store, project_id)
    if isinstance(swept, Finding):
        message = f"{swept.message}, so {version} isn't deleted: a worktree's state may still name it"
        raise _stop(WORKTREE_UNREADABLE, message, version)


def _naming_worktrees(store: Store, project_id: str, commit: pygit2.Oid, version: str) -> list[str]:
    """The id of each worktree whose ``head`` names ``commit``, or whose ``intent`` or ``pending-save`` record commit
    has it as a parent; a ref that names no commit refuses the delete."""
    naming: set[str] = set()
    for name in list(store.repo.references):
        parsed = WorktreeState.of(name, project_id)
        if parsed is None or parsed[1] not in _NAMING_KINDS:
            continue
        state, kind = parsed
        found = store.repo.get(store.repo.references[name].target)
        if not isinstance(found, pygit2.Commit):
            raise _stop(WORKTREE_UNREADABLE, f"{name} names no commit, so {version} isn't deleted", version)
        if (found.id == commit) if kind == "head" else (commit in found.parent_ids):
            naming.add(state.worktree_id)
    return sorted(naming)


def _commit(tag: VersionTag) -> pygit2.Oid:
    if tag.commit is None:  # _live returns only a tag with a commit
        raise _stop(VERSION_UNKNOWN, f"{tag.version}: its tag names no commit", tag.version)
    return tag.commit


def _bound(tag: VersionTag, version: str, tag_object: str) -> None:
    """Refuse a live tag that holds another tag object than the one the call names."""
    if str(tag.target) != tag_object:
        message = (
            f"{version}: its tag {tag.name} holds the tag object {tag.target}, not {tag_object}, which this call "
            "names, so nothing is deleted; read version.list again to see which version holds that name now"
        )
        raise _stop(TAG_MOVED, message, version)


def _refused(store: Store, project_id: str, tag: VersionTag) -> None:
    """Refuse a released version, a pending release of it, or a worktree's state that names it."""
    version = tag.version
    if store.repo.references.get(release_tag(tag.name)) is not None:
        message = f"{version} is released ({release_tag(tag.name)} exists), so it isn't deleted"
        raise _stop(RELEASED, message, version)
    pending = pending_ref(project_id, version)
    held = store.repo.references.get(pending)
    if held is not None:
        message = (
            f"{version} has a pending release, {pending} at {held.target}, so it isn't deleted; "
            f"next: release.withdraw({version}, pending_commit {held.target}) to clear it, or "
            f"release.compose({version}) to issue it"
        )
        raise _stop(PENDING, message, pending)
    naming = _naming_worktrees(store, project_id, _commit(tag), version)
    if naming:
        message = (
            f"{version} is named by the state of the worktree {', '.join(naming)}: its head, a running write plan "
            "or a save its next open finishes, so it isn't deleted"
        )
        raise _stop(PENDING, message, naming[0])


def _record(store: Store, project_id: str, tag: VersionTag) -> TombstoneRecord:
    commit = _commit(tag)
    manifest = read_manifest(store.repo, commit, tag.folder)
    if manifest is None:
        message = (
            f"{tag.version}: its manifest can't be read, so its line edges are unknown and it isn't deleted"
        )
        raise _stop(RECORD_UNREADABLE, message, tag.version)
    build = store.repo.references.get(build_ref_of(project_id, commit))
    return TombstoneRecord(
        format=TOMBSTONE_FORMAT,
        version=tag.version,
        tag_name=tag.name,
        tag_object=str(tag.target),
        version_commit=str(commit),
        build_commit=None if build is None else str(build.target),
        deleted_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        previous=manifest.previous,
        merged=manifest.merged,
    )


def _tombstone(store: Store, project_id: str, record: TombstoneRecord) -> str:
    """D1: the tombstone blob and its ref, create-only, B1 and B2. A ref already under that key is one this call
    didn't read as a tombstone of its version, so it stops the call and is left as it is."""
    name = tombstone_ref(project_id, record.tag_object)
    fault_point("delete.recording")  # nothing written yet: the tombstone blob comes next
    with native_write(f"the tombstone of {record.tag_name}"):
        blob = store.repo.create_blob(canonical_json(record.model_dump(mode="json", by_alias=True)))
    try:
        create_ref(store, name, blob, publishes=True)
    except pygit2.AlreadyExistsError:
        message = (
            f"{name} is there and isn't a tombstone of {record.tag_name}, so {record.version} isn't deleted"
        )
        raise _stop(RECORD_UNREADABLE, message, name) from None
    return name


def _delete_locked(store: Store, opened: Opened, version: str, tag_object: str) -> Deleted:
    project_id = opened.project_id
    _swept(store, project_id, version)
    settled = settle(store, project_id)
    findings = settled.findings
    already = _deleted_already(store, project_id, version, tag_object)
    if already is not None:
        return replace(already, findings=findings)
    tag = _live(store, opened, version)
    if tag is None:
        raise _stop(VERSION_UNKNOWN, f"{version}: this project saved no version of that name", version)
    _bound(tag, version, tag_object)
    _refused(store, project_id, tag)
    record = _record(store, project_id, tag)
    name = _tombstone(store, project_id, record)
    pause("delete.tombstoned")
    if delete_tag(store, record):
        pause("delete.untagged")
        live = live_commits(store.repo, {pygit2.Oid(hex=record.tag_object)}) | settled.kept
        delete_build(store, project_id, record, live)
    return Deleted(tag.version, name, record, findings)


def delete_version(opened: Opened, version: str, tag_object: str) -> Deleted | Finding | WriteStopped:
    """Delete ``opened``'s saved version ``version``, whose tag holds ``tag_object`` (the module's rules), or the
    finding that stops it: a refusal, or a :class:`WriteStopped` for an ENOSPC, EIO or failed sync, whose
    ``published`` says whether the tombstone is in place."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    store = site.store
    try:
        with hold_store_lock(store.common_dir, opened.project_id):
            try:
                changed = recheck_site(store, opened)
                return changed if changed is not None else _delete_locked(store, opened, version, tag_object)
            except OSError as failed:  # RefSyncError and GitWriteError included: ENOSPC or EIO on a write
                return _stopped(store, opened.project_id, version, tag_object, failed)
    except _Stop as stopped:
        return stopped.finding
    except StorageBusyError as busy:
        return busy.finding()


def _stopped(store: Store, project_id: str, version: str, tag_object: str, failed: OSError) -> WriteStopped:
    """``failed`` with ``published`` read from the tombstone of ``tag_object``: true only for one there now that can
    be read and names ``version``, by its exact semver or tag name. A failure before the retry's check, such as the
    sweep's, may come with a ``tag_object`` whose tombstone is another version's, and that version is no reply."""
    published = _tombstoned(store, project_id, version, tag_object)
    if published is None:
        outcome = f"whether {version} is deleted couldn't be read; a rerun finishes the delete if it is, else deletes it"
    elif published:
        outcome = f"{version} is deleted, and the next open or a rerun finishes it"
    else:
        outcome = f"{version} isn't deleted, and a rerun deletes it"
    return write_stopped(failed, version, published, outcome)


def _tombstoned(store: Store, project_id: str, version: str, tag_object: str) -> bool | None:
    """Whether the tombstone of ``tag_object`` is there, readable and names ``version``, or ``None`` when libgit2
    can't read it, which proves nothing either way."""
    try:
        found = tombstone_of(store.repo, project_id, tag_object, strict=True)
    except pygit2.GitError:
        return None
    return isinstance(found, TombstoneRecord) and names_deleted(version, found)
