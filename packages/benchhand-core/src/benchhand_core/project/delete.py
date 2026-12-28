# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.delete``: delete a saved version, leaving its tombstone (design-v8.7 §5 Delete; bead bhn-dvcjf.3, M5.3)
[RI-7, VI-RI7, V7-11, V7-12].

Under the project lock:

1. **The sweep.** The sweep of gone worktrees runs first (§9), then every ``<P>/wt/*/`` ref is read directly, as GC
   reads its roots. A sweep that stops on a root it can't read refuses the delete with
   ``delete.worktree_unreadable``, and so does a ``head``, ``intent`` or ``pending-save`` ref that names no commit.
   The tombstones are settled as an open settles them (:func:`~benchhand_core.project.tombstones.settle_tombstones`),
   so a rerun after a kill finishes the delete and gives its reply again.
2. **The refusals.** A version this project saved no live tag of is ``delete.version_unknown``. A released one, whose
   ``refs/tags/release/<pfx><semver>`` exists, is ``delete.released``. One with ``<P>/release-pending/<semver>`` is
   ``delete.pending`` naming the pending release, until ``release.withdraw`` clears it or ``release.compose`` issues
   it. One that the ``head`` of any worktree names, or whose commit an ``intent`` or ``pending-save`` record commit has
   as a parent, is ``delete.pending`` naming each such worktree: a save that a kill left in worktree A is finished by
   A's next open, not deleted from under it by worktree B.
3. **D1.** Create ``<P>/deleted/<tag-object-oid>``, create-only, naming the ``store/tombstone`` blob: the version, its
   tag object, its version commit, its build commit (the target of ``<P>/builds/<V>``, or none), the time, and the
   ``previous`` and ``merged`` edges from its manifest. B1, then B2: the commit point, so every reader hides the tag
   from here on (:func:`~benchhand_core.project.versions.tombstoned`).
4. **D2.** Delete the version tag only while it still holds that tag object, then B2.
5. **D3.** Delete ``<P>/builds/<V>`` only while it still holds that build commit, then B2.

A ref that moved since the delete read it counts as done and is left as it is, as the open's settling counts it. The
pause points ``delete.tombstoned`` (after D1's B2) and ``delete.untagged`` (after D2's) serve the kill tests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord

from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import RefSyncError, WorktreeState, create_ref, tombstone_ref
from benchhand_core.project.store import Store
from benchhand_core.project.sweep import sweep_gone_worktrees
from benchhand_core.project.tombstones import (
    TOMBSTONE_FORMAT,
    build_ref_of,
    delete_if_held,
    names_version,
    read_tombstones,
    settle_tombstones,
)
from benchhand_core.project.versions import TAGS, VersionTag, read_manifest, saved_versions
from benchhand_core.record.finding import error
from benchhand_core.release.pending import pending_ref, release_tag
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "PENDING",
    "RECORD_UNREADABLE",
    "RELEASED",
    "VERSION_UNKNOWN",
    "WORKTREE_UNREADABLE",
    "Deleted",
    "delete_version",
]

VERSION_UNKNOWN = "delete.version_unknown"
RELEASED = "delete.released"
PENDING = "delete.pending"
WORKTREE_UNREADABLE = "delete.worktree_unreadable"
RECORD_UNREADABLE = "delete.record_unreadable"
SYNC_FAILED = "store.sync_failed"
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
    """The one live tag of ``version``, by its version or tag name; None when this project has none."""
    saved = saved_versions(store.repo, opened.project_id, opened.project_path)
    found = [tag for tag in saved.tags if version in (tag.version, tag.name) and tag.owned]
    if len(found) > 1:
        raise _stop(VERSION_UNKNOWN, f"{version}: more than one tag names it, so nothing is deleted", version)
    return found[0] if found and found[0].commit is not None else None


def _deleted_already(store: Store, project_id: str, version: str) -> Deleted | None:
    """The tombstone of ``version`` a run before this one wrote, by its semver; None with none."""
    found = read_tombstones(store.repo, project_id)
    if isinstance(found, Finding):
        raise _Stop(error(RECORD_UNREADABLE, ".", found.message, subject=found.subject or version))
    held = [(name, record) for name, record in found if names_version(version, record.version)]
    return Deleted(held[0][1].version, held[0][0], held[0][1]) if len(held) == 1 else None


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


def _refused(store: Store, project_id: str, tag: VersionTag) -> None:
    """Refuse a released version, a pending release of it, or a worktree's state that names it."""
    version = tag.version
    if store.repo.references.get(release_tag(tag.name)) is not None:
        message = f"{version} is released ({release_tag(tag.name)} exists), so it isn't deleted"
        raise _stop(RELEASED, message, version)
    pending = pending_ref(project_id, version)
    if store.repo.references.get(pending) is not None:
        message = (
            f"{version} has a pending release, {pending}, so it isn't deleted; "
            f"next: release.withdraw({version}) to clear it, or release.compose({version}) to issue it"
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
        tag_object=str(tag.target),
        version_commit=str(commit),
        build_commit=None if build is None else str(build.target),
        deleted_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        previous=manifest.previous,
        merged=manifest.merged,
    )


def _tombstone(store: Store, project_id: str, record: TombstoneRecord) -> str:
    """D1: the tombstone blob and its ref, create-only, B1 and B2. A tombstone already there is left as it is."""
    name = tombstone_ref(project_id, record.tag_object)
    blob = store.repo.create_blob(canonical_json(record.model_dump(mode="json", by_alias=True)))
    try:
        create_ref(store, name, blob, publishes=True)
    except pygit2.AlreadyExistsError:
        pass
    return name


def _delete_locked(store: Store, opened: Opened, version: str) -> Deleted:
    project_id = opened.project_id
    _swept(store, project_id, version)
    findings = tuple(settle_tombstones(store, project_id))
    tag = _live(store, opened, version)
    if tag is None:
        already = _deleted_already(store, project_id, version)
        if already is None:
            raise _stop(VERSION_UNKNOWN, f"{version}: this project saved no version of that name", version)
        return Deleted(already.version, already.tombstone, already.record, findings)
    _refused(store, project_id, tag)
    record = _record(store, project_id, tag)
    name = _tombstone(store, project_id, record)
    pause("delete.tombstoned")
    delete_if_held(store, f"{TAGS}{tag.name}", tag.target)
    pause("delete.untagged")
    build = None if record.build_commit is None else pygit2.Oid(hex=record.build_commit)
    delete_if_held(store, build_ref_of(project_id, record.version_commit), build)
    return Deleted(tag.version, name, record, findings)


def delete_version(opened: Opened, version: str) -> Deleted | Finding:
    """Delete ``opened``'s saved version ``version`` (the module's rules), or the finding that stops it."""
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        with hold_store_lock(site.store.common_dir, opened.project_id):
            return _delete_locked(site.store, opened, version)
    except _Stop as stopped:
        return stopped.finding
    except StorageBusyError as busy:
        return busy.finding()
    except RefSyncError as failed:
        done = "is deleted" if failed.published else "isn't deleted yet"
        message = (
            f"{failed.ref} was written and couldn't be synced to disk ({failed.strerror}); {version} {done}, "
            "and the next open or a rerun finishes it"
        )
        return error(SYNC_FAILED, ".", message, subject=version)
