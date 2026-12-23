# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The versions a project deleted, as its ``<P>/deleted/`` tombstones hold them (design-v8.7 §§3, 4 Taken names, 5
Delete; bead bhn-gp6tx.9).

A tombstone is the ``store/tombstone`` blob that ``<P>/deleted/<tag-object-oid>`` names. Delete (M5.3) writes it;
the named save reads it, so a deleted version's name is ``save.version_taken`` and never names another version.
Each read is bounded by the blob's header, and a tombstone this benchhand can't read (another format, a broken
shape, no blob) refuses the save with its finding rather than letting the name it may hold pass for free."""

from __future__ import annotations

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord

from benchhand_core.project.pending_save import parse_record
from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.slots import RECORD_INVALID
from benchhand_core.project.versions import object_header
from benchhand_core.record.finding import error

__all__ = ["TOMBSTONE_CAP", "deleted_versions", "tombstones"]

TOMBSTONE_CAP = 64 * 1024
"""Bytes of a tombstone read: it holds a few short fields."""
_FORMAT = "benchhand.tombstone/1"


def tombstones(project_id: str) -> str:
    """``<P>/deleted/``: the folder of refs that holds the project's tombstones."""
    return f"{REF_ROOT}{project_id}/deleted/"


def deleted_versions(repo: pygit2.Repository, project_id: str) -> frozenset[str] | Finding:
    """The version of each tombstone of the project ``project_id``, or the finding of the first one this benchhand
    can't read."""
    found: set[str] = set()
    folder = tombstones(project_id)
    for ref in repo.references.iterator():
        if not ref.name.startswith(folder):
            continue
        record = _read(repo, ref.name, ref.resolve().target)
        if isinstance(record, Finding):
            return record
        found.add(record.version)
    return frozenset(found)


def _read(repo: pygit2.Repository, name: str, target: object) -> TombstoneRecord | Finding:
    kind, size = object_header(repo, target)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOMBSTONE_CAP or not isinstance(target, pygit2.Oid):
        return _invalid(name)
    record = parse_record(name, repo[target].peel(pygit2.Blob).data, _FORMAT, "tombstone", TombstoneRecord)
    return record if isinstance(record, (TombstoneRecord, Finding)) else _invalid(name)


def _invalid(name: str) -> Finding:
    message = (
        f"{name} names no tombstone blob of at most {TOMBSTONE_CAP:,} bytes, so which version it deleted is unknown "
        "and no version is made"
    )
    return error(RECORD_INVALID, ".", message, subject=name)
