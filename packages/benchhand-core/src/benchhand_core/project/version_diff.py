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
``version.entities_damaged``. Refs are resolved once, and the trees are immutable, so a diff of saved versions takes no lock.

**``@working``** (:data:`WORKING`) is either side's name for the live project folder, read as a save would read it and
checked as a saved version is. It makes no git write: no blob, ref, index or worktree file, and no lock of its own:
the caller holds the project's store lock for :func:`read_working` alone, so no write plan starts or finishes during
the live read. A diff of two saved versions takes none. Its
loaders and the machine resolver read from temporary trees in scratch, as a save's do. Named as both sides, it is
read once, so the diff is empty:

- **Entities.** The project files and the ``[build.inputs]`` files are read bounded
  (:func:`~benchhand_core.project.capture.project_files`), with the path set a named save's capture has: the
  current ``benchhand.toml``'s rules and those of the trees ``<W>/head`` and ``HEAD`` hold (:func:`read_working`), so a
  file only an older config makes source is kept as the next save keeps it. They go through ``derive_entities`` and
  the save's input checks, so a file a save would refuse, such as one that isn't valid TOML, a declared input that
  is missing or a link, or a ``benchhand.toml`` that now names another project (``project.changed``), is that
  finding and nothing is compared. Entity documents past the caps a version's are read under are
  ``record.too_large``. The contract findings of files that parsed come with the diff.
- **Machine snapshots.** Each process the project's parts need is resolved from the project's ``[machines]``, its
  ``machines.toml`` and the machine library as a save resolves it (:func:`~benchhand_core.machines.project.resolve_in_use`),
  and its snapshot is what a save would write now; the library is read, never recovered or written. A process that
  doesn't resolve has no snapshot to compare, so it is left out of the machine changes, with
  ``version.machine_not_compared`` and the resolver's findings: it never reads as a machine removed. The other
  side's snapshot of it is still read and checked, so a saved version that lost it is ``version.snapshot_damaged``.
  A process the project doesn't need holds none, as a save would write none.

Drafts, the geometry and text levels, and paging come later (design-v8.7 §8)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import ManifestBumpLevel, ManifestBumpReason
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations

from benchhand_core.machines.library import Library
from benchhand_core.machines.project import load_machine_view, resolve_in_use
from benchhand_core.machines.resolve import ResolvedMachine
from benchhand_core.machines.snapshot import SNAPSHOT_DIR, snapshot_bytes
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.capture import ProjectFiles, project_files
from benchhand_core.project.entities import Entities, Unrepresentable, derive_entities, project_view
from benchhand_core.project.manifest import entity_documents, input_refusals
from benchhand_core.project.open import CHANGED
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.settings import CONFIG_FILE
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
    documents_past_caps,
    object_header,
    saved_versions,
    tree_prefix,
)
from benchhand_core.record.finding import error, warning

__all__ = [
    "MACHINE_NOT_COMPARED",
    "SNAPSHOT_DAMAGED",
    "UNKNOWN",
    "WORKING",
    "MachineChange",
    "VersionSide",
    "VersionsDiff",
    "Working",
    "diff_payload",
    "diff_tags",
    "diff_versions",
    "read_working",
    "save_history",
    "saved_snapshot",
]

UNKNOWN = "version.unknown"
SNAPSHOT_DAMAGED = "version.snapshot_damaged"
MACHINE_NOT_COMPARED = "version.machine_not_compared"
WORKING = "@working"
"""The name of the live project folder as a side of a diff."""
_SNAPSHOT_SCHEMA = contract_id("store/machine-snapshot.schema.json")
_PROJECT = "."


@dataclass(frozen=True)
class Working:
    """The live project as a side of a diff, read: ``read``, the files :func:`read_working` captured, or the finding
    that refused the capture, and the machine library its machines resolve from."""

    read: ProjectFiles | Finding
    library: Library


def read_working(site: PlanSite, library: Library) -> Working:
    """Capture the live project of ``site`` as a side, over ``library``, with the path set a named save's capture
    has (:func:`save_history`). The caller holds the project's store lock, so no write plan runs during the read."""
    repo = site.store.repo
    return Working(project_files(repo, site.folder, site.project_path, save_history(site)), library)


def save_history(site: PlanSite) -> tuple[pygit2.Tree, ...]:
    """The trees a named save of ``site`` reads the source rules and paths of: ``<W>/head``'s and the one of the
    commit ``HEAD`` names, the save's H0."""
    repo = site.store.repo
    trees: list[pygit2.Tree] = []
    head = repo.references.get(site.state.ref("head"))
    if head is not None:
        trees.append(repo[head.target].peel(pygit2.Tree))
    if not repo.head_is_unborn:
        trees.append(repo.head.peel(pygit2.Tree))
    return tuple(trees)


@dataclass(frozen=True)
class VersionSide:
    """One side of a diff: the saved version and its version commit, or :data:`WORKING` and no commit."""

    version: str
    commit: pygit2.Oid | None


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
    """The diff of two sides: the entity diff, the machine snapshot changes sorted by process and field, and the
    diff's reasons, the entity side's and ``machine.changed`` for each process, with the largest bump; and
    ``findings``, the warnings of a :data:`WORKING` side."""

    first: VersionSide
    second: VersionSide
    entities: EntityDiff
    machines: tuple[MachineChange, ...]
    reasons: tuple[ManifestBumpReason, ...]
    bump: ManifestBumpLevel | None
    findings: tuple[Finding, ...] = ()


type Snapshots = Callable[[str], bytes | None]
"""The bytes of a side's snapshot of a process, or None when it holds none or one past the reader's cap."""


@dataclass(frozen=True)
class _Side:
    version: str
    commit: pygit2.Oid | None
    documents: Mapping[str, bytes]
    machines: Mapping[str, str]
    snapshots: Snapshots
    skipped: frozenset[str] = frozenset()
    findings: tuple[Finding, ...] = ()


def diff_versions(
    repo: pygit2.Repository,
    project_id: str,
    project_path: str,
    names: tuple[str, str],
    working: Working | None = None,
) -> VersionsDiff | Finding:
    """The diff from the first of ``names`` to the second, each a saved version of the project ``project_id`` at
    ``project_path`` or :data:`WORKING`, which needs ``working``."""
    saved = saved_versions(repo, project_id, project_path)
    sides: list[_Side] = []
    live: _Side | Finding | None = None
    for version in names:
        if version != WORKING:
            side = _saved(repo, saved.tags, version)
        elif live is None:  # read once, so @working against itself is one snapshot, never two
            side = live = _working(repo, project_id, project_path, working)
        else:
            side = live
        if isinstance(side, Finding):
            return side
        sides.append(side)
    old, new = sides
    return _diffed(old, new)


def diff_tags(repo: pygit2.Repository, pinned: tuple[VersionTag, VersionTag]) -> VersionsDiff | Finding:
    """The diff from the first of the saved versions ``pinned`` to the second, each read at the commit its tag
    peeled to when it was found, so a tag moved since then can't put another commit's documents on a side."""
    sides: list[_Side] = []
    for tag in pinned:
        side = _saved(repo, (tag,), tag.version)
        if isinstance(side, Finding):
            return side
        sides.append(side)
    old, new = sides
    return _diffed(old, new)


def _diffed(old: _Side, new: _Side) -> VersionsDiff | Finding:
    entities = diff_entities(old.documents, new.documents)
    if isinstance(entities, Finding):
        return entities
    machines = _machines(old, new)
    if isinstance(machines, Finding):
        return machines
    reasons, bump = combined(
        (*entities.reasons, *(machine_changed(process) for process in sorted({m.process for m in machines})))
    )
    return VersionsDiff(
        VersionSide(old.version, old.commit),
        VersionSide(new.version, new.commit),
        entities,
        machines,
        reasons,
        bump,
        old.findings if old is new else (*old.findings, *new.findings),
    )


def _saved(repo: pygit2.Repository, tags: tuple[VersionTag, ...], version: str) -> _Side | Finding:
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
    commit, folder = tag.commit, tag.folder

    def snapshots(process: str) -> bytes | None:
        return _tree_snapshot(repo, commit, folder, process)

    return _Side(version, commit, baseline.documents, baseline.machines, snapshots)


def _working(
    repo: pygit2.Repository, project_id: str, project_path: str, working: Working | None
) -> _Side | Finding:
    """The live project as a side: what a save of it would write now, read and derived with no git write."""
    if working is None:
        raise ValueError("a diff of @working needs the live project's folder")
    read = working.read
    if isinstance(read, Finding):
        return read
    entities = derive_entities(read.files, read.sketches)
    if isinstance(entities, Unrepresentable):
        return entities.findings[0]
    refused = _refused(entities, project_id, read.held, read.links)
    if refused is not None:
        return refused
    documents = entity_documents(entities)
    past = documents_past_caps(documents)
    if past is not None:
        return _too_large(*past)
    machines = _working_machines(read.files, working.library)
    if isinstance(machines, Finding):
        return machines
    snapshots, skipped, findings = machines
    hashes = {process: hashlib.sha256(data).hexdigest() for process, data in snapshots.items()}
    return _Side(WORKING, None, documents, hashes, snapshots.get, skipped, (*entities.findings, *findings))


def _refused(
    entities: Entities, project_id: str, held: frozenset[str], links: frozenset[str]
) -> Finding | None:
    """What a save of the live project would refuse once its entities derive: a ``[build.inputs]`` file that is
    missing or a link, or a ``benchhand.toml`` that names another project than the one opened."""
    inputs = input_refusals(entities, held, links)
    if inputs:
        return inputs[0]
    project = entities.settings.get("project")
    found = project.get("id") if isinstance(project, dict) else None
    if found == project_id:
        return None
    message = (
        f"benchhand.toml names the project {found!r} now, and this handle opened {project_id}, so the working "
        "project isn't compared with this project's versions; open the folder again"
    )
    return error(CHANGED, CONFIG_FILE, message)


def _too_large(what: str, size: int, cap: int, unit: str) -> Finding:
    message = (
        f"the working project's {what} would be {size:,} {unit}, past the {cap:,} a version's are read under, so "
        "a save would refuse it and nothing was compared"
    )
    return error("record.too_large", _PROJECT, message, subject=what)


def _working_machines(
    files: Mapping[str, bytes], library: Library
) -> tuple[dict[str, bytes], frozenset[str], tuple[Finding, ...]] | Finding:
    """The snapshot bytes of each process the project's parts need and its machine resolves for, the processes
    that don't resolve, and the findings that say why, with the library's."""
    snapshots: dict[str, bytes] = {}
    skipped: dict[str, tuple[Finding, ...]] = {}
    with project_view(files) as root:
        if isinstance(root, Unrepresentable):
            return root.findings[0]
        view = load_machine_view(root)
    for process in view.needed:
        resolved = resolve_in_use(view, library, process)
        if isinstance(resolved, ResolvedMachine):
            snapshots[process] = snapshot_bytes(resolved)
        else:
            skipped[process] = resolved
    findings = [*library.findings, *(finding for found in skipped.values() for finding in found)]
    findings.extend(_not_compared(process) for process in sorted(skipped))
    return snapshots, frozenset(skipped), tuple(findings)


def _not_compared(process: str) -> Finding:
    message = (
        f"the {process} machine of the working project doesn't resolve, so its snapshot isn't compared with the "
        "other side's and a change of it isn't in this diff"
    )
    return warning(MACHINE_NOT_COMPARED, _PROJECT, message, subject=process)


def _machines(old: _Side, new: _Side) -> tuple[MachineChange, ...] | Finding:
    changes: list[MachineChange] = []
    skipped = old.skipped | new.skipped
    for process in sorted(old.machines.keys() | new.machines.keys() | skipped):
        # both snapshots are read and checked whatever their manifests record, a process the working side
        # doesn't resolve included: equal hash strings name the bytes each tree should hold, and a tree that lost or
        # changed them is damaged, never equal; only the comparison of a skipped process is left out
        before = _snapshot(old, process)
        if isinstance(before, Finding):
            return before
        after = _snapshot(new, process)
        if isinstance(after, Finding):
            return after
        if process not in skipped and old.machines.get(process) != new.machines.get(process):
            changes.extend(_fields(process, before, after))
    return tuple(changes)


def _snapshot(side: _Side, process: str) -> dict[str, Any] | Finding:
    """The fields of ``side``'s snapshot of ``process``, an empty mapping when its manifest names none."""
    expected = side.machines.get(process)
    if expected is None:
        return {}
    document = _snapshot_document(side.snapshots(process), process, expected)
    if document is None:
        message = (
            f"the {process} machine snapshot of version {side.version} isn't what a save writes: it is missing, "
            f"past {DOCUMENT_CAP_BYTES:,} bytes, not the sha256 its manifest records, or not a snapshot of that "
            "process, so the versions aren't compared"
        )
        return error(SNAPSHOT_DAMAGED, _PROJECT, message, subject=f"{side.version}/{process}")
    fields: dict[str, Any] = {"id": document["id"], "provenance": document["provenance"]}
    fields.update(document["machine"])
    return fields


def saved_snapshot(
    repo: pygit2.Repository, commit: pygit2.Oid, folder: str, process: str, expected: str
) -> dict[str, Any] | None:
    """The snapshot of ``process`` that the version commit ``commit`` holds in ``folder``, when it is what a save
    writes: bounded, the sha256 ``expected`` its manifest records, and a ``store/machine-snapshot`` of that process;
    else None. ``version.verify`` judges each snapshot so (M4.7)."""
    return _snapshot_document(_tree_snapshot(repo, commit, folder, process), process, expected)


def _tree_snapshot(repo: pygit2.Repository, commit: pygit2.Oid, folder: str, process: str) -> bytes | None:
    """The bytes of the snapshot of ``process`` that the version commit ``commit`` holds in ``folder``, read bounded."""
    tree = repo[commit].peel(pygit2.Tree)
    try:
        entry = tree[f"{tree_prefix(folder)}{SNAPSHOT_DIR}/{process}.json"]
    except KeyError:
        return None
    kind, size = object_header(repo, entry.id)
    if kind != pygit2.enums.ObjectType.BLOB or size > DOCUMENT_CAP_BYTES:
        return None
    return repo[entry.id].peel(pygit2.Blob).data


def _snapshot_document(data: bytes | None, process: str, expected: str) -> dict[str, Any] | None:
    if data is None or len(data) > DOCUMENT_CAP_BYTES or hashlib.sha256(data).hexdigest() != expected:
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


def _dumped(reasons: Sequence[Any]) -> list[dict[str, Any]]:
    return [reason.model_dump(mode="json", exclude_none=True) for reason in reasons]


def diff_payload(diff: VersionsDiff) -> dict[str, Any]:
    """``version.diff``'s payload of ``diff``, which ``serve``'s compare route shares."""
    return {
        "from": _side(diff.first),
        "to": _side(diff.second),
        "changes": [
            _change(
                {"kind": change.kind, "key": change.key, "field": change.field, "index": change.index},
                change.op,
                change.before,
                change.after,
                change.reasons,
            )
            for change in diff.entities.changes
        ],
        "machines": [_machine(change) for change in diff.machines],
        "reasons": _dumped(diff.reasons),
        "bump": None if diff.bump is None else diff.bump.value,
    }


def _side(side: VersionSide) -> dict[str, Any]:
    """One side: its name and, for a saved version, its commit; ``@working`` is no commit."""
    named: dict[str, Any] = {"version": side.version}
    if side.commit is not None:
        named["version_commit"] = str(side.commit)
    return named


def _machine(change: MachineChange) -> dict[str, Any]:
    named = {"process": change.process, "field": change.field}
    return _change(named, change.op, change.before, change.after, change.reasons)


def _change(
    named: dict[str, Any], op: str, before: Any, after: Any, reasons: Sequence[Any]
) -> dict[str, Any]:
    """One change: what it names, its op, the value each side holds, left out on the side that holds none, and its
    reasons."""
    entry = {name: value for name, value in named.items() if value is not None}
    entry["op"] = op
    if op != "added":
        entry["before"] = before
    if op != "removed":
        entry["after"] = after
    entry["reasons"] = _dumped(reasons)
    return entry
