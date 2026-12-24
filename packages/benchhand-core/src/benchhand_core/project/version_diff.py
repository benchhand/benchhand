# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diff of two saved versions at the entity level (design-v8.7 §8; design-v4 §8; bead bhn-gp6tx.12, M2.11).

:func:`diff_versions` finds each side among this project's saved versions (:func:`~benchhand_core.project.versions.
saved_versions`), whatever the tag prefix is now, and reads its tree bounded, as the save reads ``previous``
(:func:`~benchhand_core.project.versions.baseline_of`):

- **Entities.** Each tree's entity documents must give its manifest's ``entities_sha256``, so a document lost,
  added or changed since the save is ``version.entities_damaged``, never a change. The entity documents of both
  trees go to :func:`~benchhand_core.project.suggest.diff_entities`,
  which gives each change with the values each side holds and the bump reasons of the version table.
- **Machine snapshots.** Each snapshot either manifest's ``machines`` table names is read from its tree at
  ``.benchhand/version/machines/<process>.json``, also when both manifests record the same sha256, since equal
  strings say only what each tree should hold: one missing, past
  :data:`~benchhand_core.project.suggest.DOCUMENT_CAP_BYTES`, whose bytes aren't the sha256 its manifest records,
  or that isn't a ``store/machine-snapshot`` of that process is ``version.snapshot_damaged``, and nothing is
  compared. Snapshots whose recorded sha256 differ are compared field by field. Each field of the snapshot's machine, its ``id`` and its ``provenance`` that differs by its RFC 8785
  bytes is one change, with the reason ``machine.changed``, the suggester's machine row.

The diff's reasons are the entity side's and ``machine.changed`` for each process whose snapshot differs, merged as
a suggestion merges them; the rows of files that hold no entity, such as a part's ``model.py``, are the manifest's,
not the diff's. A name this project hasn't saved is ``version.unknown``, and a tree that isn't what a save writes
``version.entities_damaged``. Refs are resolved once, and the trees are immutable, so no lock is taken.

``@working`` and drafts, the geometry and text levels, and paging come later (design-v8.7 §8)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import ManifestBumpLevel, ManifestBumpReason
from benchhand_contracts.validation import violations

from benchhand_core.machines.snapshot import SNAPSHOT_DIR
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.suggest import (
    DOCUMENT_CAP_BYTES,
    ENTITIES_DAMAGED,
    ChangeOp,
    EntityDiff,
    combined,
    diff_entities,
    machine_changed,
)
from benchhand_core.project.versions import (
    VersionTag,
    baseline_of,
    object_header,
    saved_versions,
    tree_prefix,
)
from benchhand_core.record.finding import error

__all__ = ["SNAPSHOT_DAMAGED", "UNKNOWN", "MachineChange", "VersionSide", "VersionsDiff", "diff_versions"]

UNKNOWN = "version.unknown"
SNAPSHOT_DAMAGED = "version.snapshot_damaged"
_SNAPSHOT_SCHEMA = "https://benchhand.dev/contracts/store/machine-snapshot.schema.json"
_PROJECT = "."


@dataclass(frozen=True)
class VersionSide:
    """One side of a diff: the saved version and its version commit."""

    version: str
    commit: pygit2.Oid


@dataclass(frozen=True)
class MachineChange:
    """One field of a machine snapshot that differs: ``field`` is a field of the snapshot's machine, or ``id`` or
    ``provenance``; ``before`` is None for one added and ``after`` for one removed."""

    process: str
    field: str
    op: ChangeOp
    before: Any
    after: Any
    reasons: tuple[ManifestBumpReason, ...]


@dataclass(frozen=True)
class VersionsDiff:
    """The diff of two saved versions: the entity diff, the machine snapshot changes sorted by process and field,
    and the diff's reasons, the entity side's and ``machine.changed`` for each process, with the largest bump."""

    first: VersionSide
    second: VersionSide
    entities: EntityDiff
    machines: tuple[MachineChange, ...]
    reasons: tuple[ManifestBumpReason, ...]
    bump: ManifestBumpLevel | None


@dataclass(frozen=True)
class _Side:
    tag: VersionTag
    commit: pygit2.Oid
    documents: Mapping[str, bytes]
    machines: Mapping[str, str]


def diff_versions(
    repo: pygit2.Repository, project_id: str, project_path: str, first: str, second: str
) -> VersionsDiff | Finding:
    """The diff from the saved version ``first`` of the project ``project_id`` at ``project_path`` to its saved
    version ``second``."""
    saved = saved_versions(repo, project_id, project_path)
    sides: list[_Side] = []
    for version in (first, second):
        side = _side(repo, saved.tags, version)
        if isinstance(side, Finding):
            return side
        sides.append(side)
    old, new = sides
    entities = diff_entities(old.documents, new.documents)
    if isinstance(entities, Finding):
        return entities
    machines = _machines(repo, old, new)
    if isinstance(machines, Finding):
        return machines
    reasons, bump = combined(
        (*entities.reasons, *(machine_changed(process) for process in sorted({m.process for m in machines})))
    )
    return VersionsDiff(
        VersionSide(first, old.commit), VersionSide(second, new.commit), entities, machines, reasons, bump
    )


def _side(repo: pygit2.Repository, tags: tuple[VersionTag, ...], version: str) -> _Side | Finding:
    tag = next((tag for tag in tags if tag.version == version and tag.commit is not None), None)
    if tag is None or tag.commit is None:
        return error(
            UNKNOWN,
            _PROJECT,
            f"this project has no saved version {version}, so nothing was compared",
            subject=version,
        )
    read = baseline_of(repo, tag)
    if read is None:
        message = (
            f"the tree of version {version} isn't what a save writes: its manifest or its entity documents are "
            "past their readers' caps, break their shapes, or aren't the documents its manifest's entities_sha256 "
            "names, so the versions aren't compared"
        )
        return error(ENTITIES_DAMAGED, _PROJECT, message, subject=version)
    baseline, _ = read
    return _Side(tag, tag.commit, baseline.documents, baseline.machines)


def _machines(repo: pygit2.Repository, old: _Side, new: _Side) -> tuple[MachineChange, ...] | Finding:
    changes: list[MachineChange] = []
    for process in sorted(old.machines.keys() | new.machines.keys()):
        # both snapshots are read and checked whatever their manifests record: equal hash strings name the bytes
        # each tree should hold, and a tree that lost or changed them is damaged, never equal
        before = _snapshot(repo, old, process)
        if isinstance(before, Finding):
            return before
        after = _snapshot(repo, new, process)
        if isinstance(after, Finding):
            return after
        if old.machines.get(process) != new.machines.get(process):
            changes.extend(_fields(process, before, after))
    return tuple(changes)


def _snapshot(repo: pygit2.Repository, side: _Side, process: str) -> dict[str, Any] | Finding:
    """The fields of ``side``'s snapshot of ``process``, an empty mapping when its manifest names none."""
    expected = side.machines.get(process)
    if expected is None:
        return {}
    document = _snapshot_document(repo, side, process, expected)
    if document is None:
        message = (
            f"the {process} machine snapshot of version {side.tag.version} isn't what a save writes: it is missing, "
            f"past {DOCUMENT_CAP_BYTES:,} bytes, not the sha256 its manifest records, or not a snapshot of that "
            "process, so the versions aren't compared"
        )
        return error(SNAPSHOT_DAMAGED, _PROJECT, message, subject=f"{side.tag.version}/{process}")
    fields: dict[str, Any] = {"id": document["id"], "provenance": document["provenance"]}
    fields.update(document["machine"])
    return fields


def _snapshot_document(
    repo: pygit2.Repository, side: _Side, process: str, expected: str
) -> dict[str, Any] | None:
    tree = repo[side.commit].peel(pygit2.Tree)
    try:
        entry = tree[f"{tree_prefix(side.tag.folder)}{SNAPSHOT_DIR}/{process}.json"]
    except KeyError:
        return None
    kind, size = object_header(repo, entry.id)
    if kind != pygit2.enums.ObjectType.BLOB or size > DOCUMENT_CAP_BYTES:
        return None
    data = repo[entry.id].peel(pygit2.Blob).data
    if hashlib.sha256(data).hexdigest() != expected:
        return None
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(document, dict)
        or violations(_SNAPSHOT_SCHEMA, document)
        or document["process"] != process
    ):
        return None
    return document


def _fields(process: str, before: Mapping[str, Any], after: Mapping[str, Any]) -> list[MachineChange]:
    reasons = (machine_changed(process),)
    changes: list[MachineChange] = []
    for name in sorted(before.keys() | after.keys()):
        if name not in after:
            changes.append(MachineChange(process, name, "removed", before[name], None, reasons))
        elif name not in before:
            changes.append(MachineChange(process, name, "added", None, after[name], reasons))
        elif canonical_json(before[name]) != canonical_json(after[name]):
            changes.append(MachineChange(process, name, "changed", before[name], after[name], reasons))
    return changes
