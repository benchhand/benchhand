# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The versions a project deleted, as its ``<P>/deleted/`` tombstones hold them, and the open's settling of each
(design-v8.7 §§3, 4 Taken names, 5 Delete; beads bhn-gp6tx.9 and bhn-dvcjf.3, M5.3) [RI-7, VI-RI7, V7-12].

A tombstone is the ``store/tombstone`` blob that ``<P>/deleted/<tag-object-oid>`` names. Delete
(:mod:`~benchhand_core.project.delete`) writes it; the named save reads it, so a deleted version's name is
``save.version_taken`` and never names another version. It keeps the deleted version's line edges, ``previous`` and
``merged``, so a walk of the line passes through it after ``git gc --prune=now`` has dropped its commit. Each read is
bounded by the blob's header, and a tombstone this benchhand can't read (another format, a broken shape, no blob)
refuses the save with its finding rather than letting the name it may hold pass for free.

**Settled ref by ref** (:func:`settle_tombstones`, Open step 3 and the start of each delete, under the project lock).
For each tombstone, the version tag that its tag object names and ``<P>/builds/<V>`` are each deleted by a matching
delete, then B2, while the ref still holds the object the tombstone records. An absent ref, or one that holds another
object, counts as done, so a tag of the same name made by another clone stays as it is. A kill after D1 has both refs
deleted on the next open; after D2, the build ref; after D3, nothing."""

from __future__ import annotations

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord

from benchhand_core.project.build_queue import BUILDS
from benchhand_core.project.pending_save import parse_record
from benchhand_core.project.refs import REF_ROOT, RefMovedError, RefSyncError, delete_ref, tombstone_refs
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.store import Store
from benchhand_core.project.versions import TAGS, object_header
from benchhand_core.record.finding import error, warning

__all__ = [
    "TOMBSTONE_CAP",
    "TOMBSTONE_FORMAT",
    "build_ref_of",
    "delete_if_held",
    "deleted_versions",
    "names_version",
    "read_tombstones",
    "settle_tombstones",
    "tag_ref_of",
    "tombstones",
]

TOMBSTONE_CAP = 64 * 1024
"""Bytes of a tombstone read: it holds a few short fields."""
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
        record = _read(repo, name, repo.references[name].resolve().target)
        if isinstance(record, Finding):
            return record
        found.append((name, record))
    return found


def deleted_versions(repo: pygit2.Repository, project_id: str) -> frozenset[str] | Finding:
    """The version of each tombstone of the project ``project_id``, or the finding of the first one this benchhand
    can't read."""
    found = read_tombstones(repo, project_id)
    return found if isinstance(found, Finding) else frozenset(record.version for _, record in found)


def names_version(name: str, version: str) -> bool:
    """Whether ``name`` names the semver ``version``: it is that version, or that version under a tag prefix, such
    as ``v1.2.0``. A prefix ends in no digit or dot, so ``11.2.0`` doesn't name ``1.2.0``."""
    head = name.removesuffix(version)
    if head == name:
        return False
    return not head or not (head[-1].isdigit() or head[-1] == ".")


def _read(repo: pygit2.Repository, name: str, target: object) -> TombstoneRecord | Finding:
    kind, size = object_header(repo, target)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOMBSTONE_CAP or not isinstance(target, pygit2.Oid):
        return _invalid(name)
    record = parse_record(
        name, repo[target].peel(pygit2.Blob).data, TOMBSTONE_FORMAT, "tombstone", TombstoneRecord
    )
    return record if isinstance(record, (TombstoneRecord, Finding)) else _invalid(name)


def _invalid(name: str) -> Finding:
    message = (
        f"{name} names no tombstone blob of at most {TOMBSTONE_CAP:,} bytes, so which version it deleted is unknown "
        "and no version is made"
    )
    return error(RECORD_INVALID, ".", message, subject=name)


def tag_ref_of(repo: pygit2.Repository, tag_object: pygit2.Oid) -> str | None:
    """``refs/tags/<name>`` of the tag object ``tag_object``, by the name the object itself carries; None when the
    store holds no such tag object, as after ``git gc`` dropped it with its ref."""
    found = repo.get(tag_object)
    return f"{TAGS}{found.name}" if isinstance(found, pygit2.Tag) else None


def build_ref_of(project_id: str, version_commit: pygit2.Oid | str) -> str:
    """``<P>/builds/<V>``, the kept build of the version commit ``version_commit``."""
    return f"{REF_ROOT}{project_id}/{BUILDS}/{version_commit}"


def delete_if_held(store: Store, name: str | None, held: pygit2.Oid | None) -> None:
    """Delete the ref ``name`` by matching delete, then B2, while it still holds ``held``; an absent ref, or one that
    holds another object, is left as it is and counts as done. A failed B2 raises
    :class:`~benchhand_core.project.refs.RefSyncError`."""
    if name is None or held is None:
        return
    reference = store.repo.references.get(name)
    if reference is None or reference.target != held:
        return
    try:
        delete_ref(store, name, held)
    except RefMovedError:
        return


def _settle(store: Store, project_id: str, record: TombstoneRecord) -> None:
    tag_object = pygit2.Oid(hex=record.tag_object)
    delete_if_held(store, tag_ref_of(store.repo, tag_object), tag_object)
    build = None if record.build_commit is None else pygit2.Oid(hex=record.build_commit)
    delete_if_held(store, build_ref_of(project_id, record.version_commit), build)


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
    for name, record in found:
        try:
            _settle(store, project_id, record)
        except RefSyncError as failed:
            message = (
                f"{failed.ref}, a ref of the deleted version {record.version} ({name}), was deleted and couldn't be "
                f"synced to disk ({failed.strerror}); the next open settles it again"
            )
            findings.append(warning(_SYNC_FAILED, ".", message, subject=record.version))
    return findings
