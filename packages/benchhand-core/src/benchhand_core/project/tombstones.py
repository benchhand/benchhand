# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The versions a project deleted, as its ``<P>/deleted/`` tombstones hold them, and the open's settling of each
(design-v8.7 §§3, 4 Taken names, 5 Delete; beads bhn-gp6tx.9 and bhn-dvcjf.3, M5.3) [RI-7, VI-RI7, V7-12].

A tombstone is the ``store/tombstone`` blob that ``<P>/deleted/<tag-object-oid>`` names. Delete
(:mod:`~benchhand_core.project.delete`) writes it; the named save reads it, so a deleted version's name is
``save.version_taken`` and never names another version. It keeps the deleted version's line edges, ``previous`` and
``merged``, so a walk of the line passes through it after ``git gc --prune=now`` has dropped its commit, and the
exact name its tag had, ``tag_name``, so a name given to a delete or a release matches it exactly, never by suffix.
Each read is bounded by the blob's header, and a tombstone this benchhand can't read (another format, a broken shape,
no blob, or a record whose ``tag_object`` isn't the ref's last segment, such as another version's tombstone copied
under this key) refuses the save with its finding rather than letting the name it may hold pass for free. Readers
hide a tag only by a tombstone that reads (:func:`~benchhand_core.project.versions.tombstoned`), so recovery and
readers agree on the object each tombstone names.

**Settled ref by ref** (:func:`settle_tombstones`, Open step 3 and the start of each delete, under the project lock).
For each tombstone, B2 of D1 runs again first, since the delete that wrote it may have died before its own barrier;
a failed sync leaves both refs for the next open. Then ``refs/tags/<tag_name>`` and ``<P>/builds/<V>`` are each
deleted by a matching delete, then B2, while the ref still holds the object the tombstone records. An absent ref has
its delete's B2 run again, since the run that deleted it may have died before that barrier; one that holds another
object counts as done, so a tag of the same name made by another clone stays as it is. A build ref is kept while a
live tag, one that no tombstone holds, still peels to the version commit: another tag object of that commit still
needs its build. A kill after D1 has both refs deleted on the next open; after D2, the build ref; after D3,
nothing."""

from __future__ import annotations

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord

from benchhand_core.project.build_queue import BUILDS
from benchhand_core.project.pending_save import parse_record
from benchhand_core.project.refs import (
    REF_ROOT,
    RefMovedError,
    RefSyncError,
    delete_ref,
    sync_deleted,
    sync_ref,
    tombstone_ref,
    tombstone_refs,
)
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.store import Store
from benchhand_core.project.versions import (
    TAGS,
    TOMBSTONE_CAP,
    object_header,
    tombstone_key_matches,
    tombstoned,
)
from benchhand_core.record.finding import error, warning

__all__ = [
    "TOMBSTONE_CAP",
    "TOMBSTONE_FORMAT",
    "build_ref_of",
    "delete_build",
    "delete_if_held",
    "delete_tag",
    "deleted_versions",
    "live_commits",
    "names_deleted",
    "read_tombstones",
    "settle_tombstones",
    "tombstone_of",
    "tombstones",
]

TOMBSTONE_FORMAT = "benchhand.tombstone/1"
_SYNC_FAILED = "store.sync_failed"


def tombstones(project_id: str) -> str:
    """``<P>/deleted/``: the folder of refs that holds the project's tombstones."""
    return tombstone_refs(project_id)


def read_tombstones(repo: pygit2.Repository, project_id: str) -> list[tuple[str, TombstoneRecord]] | Finding:
    """Each tombstone of the project ``project_id``, by ref name and in name order, or the finding of the first one
    this benchhand can't read."""
    found: list[tuple[str, TombstoneRecord]] = []
    folder = tombstones(project_id)
    for name in sorted(name for name in repo.references if name.startswith(folder)):
        record = _read(repo, name)
        if isinstance(record, Finding):
            return record
        found.append((name, record))
    return found


def tombstone_of(
    repo: pygit2.Repository, project_id: str, tag_object: pygit2.Oid | str
) -> TombstoneRecord | Finding | None:
    """The tombstone of the tag object ``tag_object``, the finding of one under its key this benchhand can't read,
    or None when there is none."""
    name = tombstone_ref(project_id, tag_object)
    return None if repo.references.get(name) is None else _read(repo, name)


def deleted_versions(repo: pygit2.Repository, project_id: str) -> frozenset[str] | Finding:
    """The version of each tombstone of the project ``project_id``, or the finding of the first one this benchhand
    can't read."""
    found = read_tombstones(repo, project_id)
    return found if isinstance(found, Finding) else frozenset(record.version for _, record in found)


def names_deleted(name: str, record: TombstoneRecord) -> bool:
    """Whether ``name`` names the deleted version of ``record``: its exact semver or its tag's exact name."""
    return name in (record.version, record.tag_name)


def _read(repo: pygit2.Repository, name: str) -> TombstoneRecord | Finding:
    try:
        target = repo.references[name].resolve().target
    except (KeyError, pygit2.GitError):
        return _invalid(name)
    kind, size = object_header(repo, target)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOMBSTONE_CAP or not isinstance(target, pygit2.Oid):
        return _invalid(name)
    record = parse_record(
        name, repo[target].peel(pygit2.Blob).data, TOMBSTONE_FORMAT, "tombstone", TombstoneRecord
    )
    if isinstance(record, Finding):
        return record
    if not isinstance(record, TombstoneRecord):
        return _invalid(name)
    return record if tombstone_key_matches(name, record) else _misplaced(name, record)


def _invalid(name: str) -> Finding:
    message = (
        f"{name} names no tombstone blob of at most {TOMBSTONE_CAP:,} bytes, so which version it deleted is unknown "
        "and no version is made"
    )
    return error(RECORD_INVALID, ".", message, subject=name)


def _misplaced(name: str, record: TombstoneRecord) -> Finding:
    message = (
        f"{name} names the tombstone of the tag object {record.tag_object} ({record.tag_name}), not of the object "
        "its name is keyed by, so it is no evidence of a delete: no tag is hidden or deleted by it and no version is "
        "made"
    )
    return error(RECORD_INVALID, ".", message, subject=name)


def build_ref_of(project_id: str, version_commit: pygit2.Oid | str) -> str:
    """``<P>/builds/<V>``, the kept build of the version commit ``version_commit``."""
    return f"{REF_ROOT}{project_id}/{BUILDS}/{version_commit}"


def delete_if_held(store: Store, name: str, held: pygit2.Oid) -> None:
    """Delete the ref ``name`` by matching delete, then B2, while it still holds ``held``. An absent ref has the
    delete's B2 run again, since the run that deleted it may have died before it; one that holds another object is
    left as it is. Each counts as done. A failed B2 raises :class:`~benchhand_core.project.refs.RefSyncError`."""
    reference = store.repo.references.get(name)
    if reference is None:
        sync_deleted(store, name)
        return
    if reference.target != held:
        return
    try:
        delete_ref(store, name, held)
    except RefMovedError:
        return


def live_commits(repo: pygit2.Repository, project_id: str) -> frozenset[pygit2.Oid]:
    """The commit each tag of the repository peels to, but a tag whose object a tombstone of the project
    ``project_id`` holds: the version commits a live tag still names, whose kept builds stay."""
    found: set[pygit2.Oid] = set()
    for reference in repo.references.iterator(pygit2.enums.ReferenceFilter.TAGS):
        try:
            target = reference.resolve().target
            if not isinstance(target, pygit2.Oid) or tombstoned(repo, project_id, target):
                continue
            found.add(repo[target].peel(pygit2.Commit).id)
        except (KeyError, ValueError, pygit2.GitError, pygit2.InvalidSpecError):
            continue
    return frozenset(found)


def delete_tag(store: Store, record: TombstoneRecord) -> None:
    """D2 of ``record``: ``refs/tags/<tag_name>`` deleted while it holds the tag object the tombstone records."""
    delete_if_held(store, f"{TAGS}{record.tag_name}", pygit2.Oid(hex=record.tag_object))


def delete_build(store: Store, project_id: str, record: TombstoneRecord, live: frozenset[pygit2.Oid]) -> None:
    """D3 of ``record``: ``<P>/builds/<V>`` deleted while it holds the build commit the tombstone records, unless a
    live tag still peels to the version commit (``live``, from :func:`live_commits`), which keeps the build."""
    if record.build_commit is None or pygit2.Oid(hex=record.version_commit) in live:
        return
    delete_if_held(
        store, build_ref_of(project_id, record.version_commit), pygit2.Oid(hex=record.build_commit)
    )


def _settle(
    store: Store, project_id: str, name: str, record: TombstoneRecord, live: frozenset[pygit2.Oid]
) -> None:
    sync_ref(store, name, published=True)  # D1's B2 again, before any root it protects is removed
    delete_tag(store, record)
    delete_build(store, project_id, record, live)


def settle_tombstones(store: Store, project_id: str) -> list[Finding]:
    """Settle each tombstone of the project ``project_id`` ref by ref (the module's rules), under the project lock:
    the warnings to report, a tombstone this benchhand can't read or a failed B2, each of which leaves its refs for
    the next open."""
    found = read_tombstones(store.repo, project_id)
    if isinstance(found, Finding):
        return [
            warning(found.code, ".", f"{found.message}; no deleted version is settled", subject=found.subject)
        ]
    findings: list[Finding] = []
    live = live_commits(store.repo, project_id) if found else frozenset()
    for name, record in found:
        try:
            _settle(store, project_id, name, record, live)
        except RefSyncError as failed:
            message = (
                f"{failed.ref}, a ref of the deleted version {record.version} ({name}), couldn't be synced to disk "
                f"({failed.strerror}); the next open settles it again"
            )
            findings.append(warning(_SYNC_FAILED, ".", message, subject=record.version))
    return findings
