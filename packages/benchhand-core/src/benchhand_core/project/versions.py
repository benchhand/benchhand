# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project's versions as its tags hold them (design-v8.7 §§3, 4; bead bhn-gp6tx.9).

- **Under the prefix.** A version tag is ``refs/tags/<pfx><semver>``: a name under the project's ``[git]
  tag_prefix`` whose rest is a semver. Any other tag, ``release/<pfx><semver>`` included, is no version.
- **Own or foreign.** A tag under the prefix is this project's when the commit it peels to holds a manifest at
  ``<project>/.benchhand/version/manifest.json`` whose ``project_id`` is this project's. Any other one is foreign:
  its message names another project, whatever its tree holds, or its target has no manifest, or the manifest names
  another project. A foreign tag stops a save before its commit point with ``git.tag_prefix_conflict``, so a second
  project in the repository must take a prefix of its own. An own tag is one a save wrote only when its manifest is
  of the version its name ends in and of the folder it was read in; any other is damaged.
- **Overlapping prefixes** (:func:`overlapping`). Tags are one namespace for every project of the repository, so a
  new tag also conflicts with another project's tag that shares any version prefix with it: ``v10.1.0`` under
  ``v1`` is ``10.1.0`` under ``v``. The save checks it when it names the tag, and again under the repository's tag
  publication lock just before it creates the tag.
- **Another folder.** A save's tag message records the folder the save ran in (``project_path``), and each tag's
  manifest is read there, so a project folder renamed inside its repository keeps its version line: the next save
  follows the version saved in the old folder (design-v8.7 §1: renaming the folder keeps its history). A message
  that records no folder, as a 0.1.0 writer wrote it, is read in the project's folder now. A tag whose message names
  this project, records no folder, and whose version holds no manifest in the project's folder was saved from a
  folder no record names (:class:`ElsewhereTag`), and a save refuses rather than start a new version line beside
  it. So does one whose version holds no manifest in the folder its message records, or another project's manifest
  there, or one that isn't what a save writes: such a tag is damaged, never this project's version, never evidence
  that its ``op_id``'s save published a version, and it never lets a save start a new line either.
- **The op_id and the fixed prefix** (:func:`saved_versions`). The annotated tag object's message is the
  ``store/tag-message`` JSON, whose ``op_id`` answers a retried save (§5 Named save, step 1). Every tag of the
  repository is read for it, whatever the prefix is now: a tag whose message names this project and whose commit
  holds this project's manifest of the version its name ends in is one this project's saves wrote, so an edit of
  ``[git] tag_prefix`` never hides a version from its retry. The part of such a name before the version is the
  project's prefix, fixed after its first version (§4).
- **Previous.** The mainline version the next save follows is the highest of this project's versions that carries
  no pre-release suffix; in v1 a detached save goes on the mainline too.

Every read is bounded: a tag object or a manifest past its cap is read before its bytes are, by its header, and one
past its cap or that isn't what a save writes is read as damaged, never as the source it should have held. Only
lightweight facts of each tag are kept: each manifest is judged and dropped, and only the baseline of the version a
save follows is read whole. The entity documents of one version are capped in number and in bytes, and the save
writes none past either cap (:data:`DOCUMENTS_BYTES_CAP`). A version is parsed by the suggester's parser, which
checks its length first. The ``<P>/deleted/`` tombstones are read by :mod:`~benchhand_core.project.tombstones`;
both readers here skip an own tag whose tag object a tombstone holds (:func:`tombstoned`), so a deleted version is
hidden even when a fetch brings its tag object back, and a tag of the same name with another object stays visible.
The ``<P>/retired/`` tag objects and the remote tags of the last fetch (M6) aren't written by anything yet; their
producers must add their reads to the taken-name check before they are enabled."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pygit2
from benchhand_contracts.models.store.manifest_schema import LineEdge, VersionManifest
from benchhand_contracts.models.store.tag_message_schema import VersionTagMessage
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.project.manifest import ENTITIES_DIR, MANIFEST_FILE, PreviousVersion
from benchhand_core.project.refs import TAG_MESSAGE_CAP, TAG_OBJECT_CAP, tombstone_ref
from benchhand_core.project.suggest import DOCUMENT_CAP_BYTES, Baseline, semver_core

__all__ = [
    "DOCUMENTS_BYTES_CAP",
    "DOCUMENTS_CAP",
    "MANIFEST_CAP",
    "TAGS",
    "TAG_MESSAGE_CAP",
    "TAG_OBJECT_CAP",
    "ElsewhereTag",
    "ProjectVersions",
    "SavedVersions",
    "TooManyVersions",
    "VersionTag",
    "baseline_of",
    "documents_past_caps",
    "folder_versions",
    "object_header",
    "overlapping",
    "project_versions",
    "read_manifest",
    "saved_versions",
    "semver_core",
    "tagged_projects",
    "TOMBSTONE_CAP",
    "tombstone_at",
    "tombstone_key_matches",
    "tombstoned",
    "tree_prefix",
]

TAGS = "refs/tags/"
_MANIFEST_SCHEMA = contract_id("store/manifest.schema.json")
_TAG_MESSAGE_SCHEMA = contract_id("store/tag-message.schema.json")
_TOMBSTONE_SCHEMA = contract_id("store/tombstone.schema.json")
TOMBSTONE_CAP = 64 * 1024
"""Bytes of a tombstone read: it holds a few short fields."""
MANIFEST_CAP = 16 * 1024 * 1024
"""Bytes of a manifest read, and written: it lists every source file's sha256."""
DOCUMENTS_CAP = 100_000
"""Entity documents read from one version's tree, and written to one."""
DOCUMENTS_BYTES_CAP = 256 * 1024 * 1024
"""Bytes of all entity documents read from one version's tree, and written to one."""


def documents_past_caps(documents: Mapping[str, bytes]) -> tuple[str, int, int, str] | None:
    """What of the entity documents ``documents``, by their path in the version tree, is past a cap a version's are
    read under: the first document past :data:`~benchhand_core.project.suggest.DOCUMENT_CAP_BYTES`, their number past
    :data:`DOCUMENTS_CAP`, or their bytes past :data:`DOCUMENTS_BYTES_CAP`, as ``(what, size, cap, unit)``; None
    when they are within all three, so a save writes them and a diff reads them as a version's."""
    total = 0
    for path, data in documents.items():
        total += len(data)
        if len(data) > DOCUMENT_CAP_BYTES:
            return path, len(data), DOCUMENT_CAP_BYTES, "bytes"
    if len(documents) > DOCUMENTS_CAP:
        return "entity documents", len(documents), DOCUMENTS_CAP, "documents"
    if total > DOCUMENTS_BYTES_CAP:
        return "entity documents", total, DOCUMENTS_BYTES_CAP, "bytes"
    return None


def object_header(
    repo: pygit2.Repository, oid: object, *, strict: bool = False
) -> tuple[pygit2.enums.ObjectType | None, int]:
    """The type and size of the object ``oid``, read from its header without its bytes; ``(None, 0)`` when the
    repository doesn't hold it, or when libgit2 can't read its header. A ``strict`` read raises that
    :class:`pygit2.GitError` instead, for a recheck that must tell an object it couldn't read from one that isn't
    there."""
    if not isinstance(oid, pygit2.Oid):
        return None, 0
    try:
        kind, size = repo.odb.read_header(oid)
    except KeyError:
        return None, 0
    except pygit2.GitError:
        if strict:
            raise
        return None, 0
    return kind, size


def tree_prefix(project_path: str) -> str:
    """The project folder's path in a version tree, with a trailing ``/``, or ``""`` at the root."""
    return "" if project_path == "." else f"{project_path}/"


@dataclass(frozen=True)
class VersionTag:
    """One tag under the prefix, as lightweight facts: its name and version, the object its ref names (a tag
    object, or a commit for a lightweight tag), the commit it peels to, its tag message when it is one a save
    writes, whether its manifest is one a save writes for this project (``owned``), whether it names this project
    and isn't what a save writes (``damaged``), the project folder its manifest was read in (``folder``), and the
    other project a foreign tag names, by its message or else its manifest (``other``). No manifest is kept:
    :func:`baseline_of` reads the one of the version a save follows."""

    name: str
    version: str
    target: pygit2.Oid
    commit: pygit2.Oid | None
    message: VersionTagMessage | None
    owned: bool
    damaged: bool = False
    folder: str = "."
    other: str | None = None


@dataclass(frozen=True)
class ProjectVersions:
    """The tags under a prefix: this project's own, and the foreign ones."""

    own: tuple[VersionTag, ...]
    foreign: tuple[VersionTag, ...]

    def previous(self) -> VersionTag | None:
        """The highest of this project's mainline versions, or None before its first."""
        mainline = [tag for tag in self.own if "-" not in tag.version]
        return max(mainline, key=lambda tag: semver_core(tag.version) or (-1, -1, -1), default=None)


def project_versions(
    repo: pygit2.Repository, prefix: str, project_id: str, project_path: str
) -> ProjectVersions:
    """Every tag under ``prefix``, judged against the project ``project_id`` at ``project_path``: each by the manifest
    in the folder its message records, or in ``project_path`` when it records none."""
    own: list[VersionTag] = []
    foreign: list[VersionTag] = []
    for name in _tag_names(repo, prefix):
        tag = _read_tag(repo, name, prefix, project_id, project_path)
        if tag.owned and tombstoned(repo, project_id, tag.target):
            continue
        (own if tag.owned or tag.damaged else foreign).append(tag)
    return ProjectVersions(tuple(own), tuple(foreign))


@dataclass(frozen=True)
class ElsewhereTag:
    """A tag whose message names this project and whose version holds no manifest of this project in the folder
    read, the one its message records or, when it records none, the project's folder now (``folder``). One whose
    message records no folder, as a 0.1.0 writer wrote it, and whose version holds no manifest there (``missing``)
    is a version saved from a folder no record names, whose line a save can't follow. Any other is ``damaged``:
    the folder its message records holds no manifest (``missing`` too) or one that isn't this project's version, and
    ``other`` is the project that manifest names when that is another one. A damaged tag is no evidence that a save
    of its ``op_id`` published anything: a save never writes one. ``commit`` is the commit it peels to, if any. One
    that is ``misnamed`` holds a manifest of this project whose version its name doesn't end in, and is listed in
    :attr:`SavedVersions.misnamed`."""

    name: str
    target: pygit2.Oid
    op_id: str
    folder: str = "."
    other: str | None = None
    damaged: bool = False
    missing: bool = False
    commit: pygit2.Oid | None = None
    misnamed: bool = False


@dataclass(frozen=True)
class SavedVersions:
    """The tags this project's saves wrote, under any prefix, the prefixes they hold, the tags of this project
    saved from another folder, and ``misnamed``: each tag whose message names this project and whose commit holds a
    manifest of it whose version the tag's name doesn't end in, such as another name of one of its versions."""

    tags: tuple[VersionTag, ...]
    elsewhere: tuple[ElsewhereTag, ...] = ()
    misnamed: tuple[ElsewhereTag, ...] = ()

    def with_op_id(self, op_id: str) -> VersionTag | None:
        """This project's version whose tag carries ``op_id``."""
        return next((tag for tag in self.tags if tag.message and tag.message.op_id == op_id), None)

    @property
    def prefixes(self) -> frozenset[str]:
        """The tag prefixes of this project's versions: one once it has a version, since the prefix is fixed."""
        return frozenset(tag.name[: len(tag.name) - len(tag.version)] for tag in self.tags)


def saved_versions(
    repo: pygit2.Repository,
    project_id: str,
    project_path: str,
    refs: Iterable[str] | None = None,
    most: int | None = None,
) -> SavedVersions:
    """Every tag of the repository that a save of the project ``project_id`` wrote: an annotated tag whose message
    names the project, peeling to a commit that holds the project's manifest of the version the tag's name ends in,
    in the folder the message records (:func:`_folder`). The prefix doesn't matter, so neither does an edit of it,
    and the folder doesn't either, so neither does a rename of it. A tag whose message names the project and whose
    commit holds no manifest of the project, of that folder, there is an :class:`ElsewhereTag`; one that holds it
    under a name that doesn't end in its version, such as ``git tag stable v0.1.0`` makes, is neither, and is listed
    in ``misnamed``. Each manifest is read, judged and dropped in turn.

    ``refs``, the names of refs a caller already read, limits the read to those under ``refs/tags/``: no second walk
    of the repository. ``most`` limits the tags whose message names the project: :class:`TooManyVersions` before the
    first manifest is read when there are more."""
    named = [
        (name.removeprefix(TAGS), target, message)
        for name, target in _tag_targets(repo, refs)
        if "/" not in name.removeprefix(TAGS)
        and (message := _tag_message(repo, target)) is not None
        and message.project_id == project_id
        and not tombstoned(repo, project_id, target)
    ]
    if most is not None and len(named) > most:
        raise TooManyVersions(f"more than {most} tags of the project {project_id}")
    found: list[VersionTag] = []
    elsewhere: list[ElsewhereTag] = []
    misnamed: list[ElsewhereTag] = []
    for name, target, message in named:
        tag = _saved_tag(repo, name, target, message, project_path)
        if isinstance(tag, VersionTag):
            found.append(tag)
        else:
            (misnamed if tag.misnamed else elsewhere).append(tag)
    return SavedVersions(tuple(found), tuple(elsewhere), tuple(misnamed))


class TooManyVersions(ValueError):
    """The repository holds more tags of the project than the caller reads."""


def folder_versions(repo: pygit2.Repository, project_path: str) -> dict[str, str]:
    """The projects whose versions were saved in the folder ``project_path``, each with the name of one such tag: a
    tag whose message names a project and records that folder, or records none and whose commit holds that project's
    manifest there, whatever the project's id in ``benchhand.toml`` is now. A deleted version, whose tombstone holds
    its tag object, is left out, as every reader leaves it out. Only tag messages are read, each by its header
    first, and a manifest only for a message that records no folder."""
    found: dict[str, str] = {}
    for tag, target, message in _tag_messages(repo):
        if message.project_id in found or tombstoned(repo, message.project_id, target):
            continue
        if _saved_in(repo, target, message, project_path):
            found[message.project_id] = tag
    return found


def tagged_projects(repo: pygit2.Repository) -> dict[str, str]:
    """The projects that have a version tag anywhere in the repository, each with the name of one such tag; a deleted
    version is left out, as in :func:`folder_versions`. Only the tag messages are read."""
    found: dict[str, str] = {}
    for tag, target, message in _tag_messages(repo):
        if message.project_id not in found and not tombstoned(repo, message.project_id, target):
            found[message.project_id] = tag
    return found


def _tag_messages(repo: pygit2.Repository) -> Iterator[tuple[str, pygit2.Oid, VersionTagMessage]]:
    """The short name, the object and the version message of each tag of the repository that has one: a tag with a
    ``/`` in its name is no version tag."""
    for name, target in _tag_targets(repo, None):
        tag = name.removeprefix(TAGS)
        message = None if "/" in tag else _tag_message(repo, target)
        if message is not None:
            yield tag, target, message


def _saved_in(
    repo: pygit2.Repository, target: pygit2.Oid, message: VersionTagMessage, project_path: str
) -> bool:
    if message.project_path is not None:
        return message.project_path == project_path
    commit = _peeled(repo, target)
    manifest = None if commit is None else read_manifest(repo, commit, project_path)
    return manifest is not None and manifest.project_id == message.project_id


def _tag_targets(repo: pygit2.Repository, refs: Iterable[str] | None) -> Iterator[tuple[str, pygit2.Oid]]:
    """The full name and the object of each tag ref: of the whole repository, or of those of ``refs`` that are tags
    and still there."""
    if refs is None:
        found = list(repo.references.iterator(pygit2.enums.ReferenceFilter.TAGS))
    else:
        found = [
            ref for name in refs if name.startswith(TAGS) and (ref := repo.references.get(name)) is not None
        ]
    for ref in found:
        target = ref.resolve().target
        assert isinstance(target, pygit2.Oid)  # a resolved ref names an object
        yield ref.name, target


def _saved_tag(
    repo: pygit2.Repository, name: str, target: pygit2.Oid, message: VersionTagMessage, project_path: str
) -> VersionTag | ElsewhereTag:
    """The tag ``name``, whose message names its project, judged by the manifest in the folder it records: a version
    that project's save wrote, or an :class:`ElsewhereTag`, ``misnamed`` for a name that doesn't end in the version
    of a manifest of this project, such as another name of one of its versions."""
    commit = _peeled(repo, target)
    folder = _folder(message, project_path)
    document = None if commit is None else _manifest_document(repo, commit, folder)
    if document is _MISSING:
        # a folder the message records holds the manifest of every version a save wrote there
        recorded = message.project_path is not None
        return ElsewhereTag(
            name, target, message.op_id, folder, damaged=recorded, missing=True, commit=commit
        )
    manifest = _valid_manifest(document)
    if manifest is not None and manifest.project_id != message.project_id:
        return ElsewhereTag(
            name, target, message.op_id, folder, manifest.project_id, damaged=True, commit=commit
        )
    if manifest is None or manifest.project != folder:
        return ElsewhereTag(name, target, message.op_id, folder, damaged=True, commit=commit)
    if not name.endswith(manifest.version):
        return ElsewhereTag(name, target, message.op_id, folder, misnamed=True, commit=commit)
    return VersionTag(name, manifest.version, target, commit, message, owned=True, folder=folder)


def overlapping(
    repo: pygit2.Repository, tag: str, own: Collection[str], *, exact: bool = False
) -> str | None:
    """A tag of the repository, other than ``tag`` and those in ``own``, that shares a version prefix with ``tag``:
    for some split of ``tag`` into a prefix and a semver, the other tag is that prefix and a semver too. Prefixes
    that overlap, such as ``v`` and ``v1`` (``v10.1.0`` is ``v`` and ``10.1.0``), would each read the other
    project's tags as their own line, so the first such tag is a conflict; None when there is none. A save is about
    to make ``tag`` and checks that no tag holds its name, so ``tag`` itself is no conflict; with ``exact``, a tag
    named ``tag`` that isn't in ``own`` is one, for a caller that judges a name it won't make, a prefix's sample."""
    for cut in range(len(tag)):
        if semver_core(tag[cut:]) is None:
            continue
        for name in _tag_names(repo, tag[:cut]):
            if (exact or name != tag) and name not in own:
                return name
    return None


def tombstoned(repo: pygit2.Repository, project_id: str, target: pygit2.Oid) -> bool:
    """Whether a tombstone of the project ``project_id`` holds the tag object ``target``: a deleted version, which
    every reader hides, even when a fetch brought the same object back (design-v8.7 §5 Delete). Only a tombstone that
    :func:`tombstone_at` reads counts, so a ref under ``target``'s key that names another object's tombstone, or no
    tombstone, hides nothing; the open reports it."""
    return tombstone_at(repo, project_id, target) is not None


def tombstone_at(repo: pygit2.Repository, project_id: str, tag_object: pygit2.Oid) -> TombstoneRecord | None:
    """The tombstone that the ref ``<P>/deleted/<tag_object>`` of the project ``project_id`` names: a blob of at most
    :data:`TOMBSTONE_CAP` bytes that passes ``store/tombstone`` and whose ``tag_object`` is ``tag_object``. None when
    the ref is gone, or names anything else, such as another version's tombstone copied under this key."""
    name = tombstone_ref(project_id, tag_object)
    reference = repo.references.get(name)
    try:
        target = None if reference is None else reference.resolve().target
    except (KeyError, pygit2.GitError):
        return None
    kind, size = object_header(repo, target)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOMBSTONE_CAP or not isinstance(target, pygit2.Oid):
        return None
    try:
        document = json.loads(repo[target].peel(pygit2.Blob).data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or violations(_TOMBSTONE_SCHEMA, document):
        return None
    record = TombstoneRecord.model_validate(document)
    return record if tombstone_key_matches(project_id, name, record) else None


def tombstone_key_matches(project_id: str, name: str, record: TombstoneRecord) -> bool:
    """Whether ``record`` is the tombstone of the tag object that its ref ``name`` is keyed by: ``name`` is exactly
    ``<P>/deleted/<record.tag_object>`` of the project ``project_id``, the one ref every reader consults for that
    object, never another ref below ``<P>/deleted/`` whose last segment is the same."""
    return name == tombstone_ref(project_id, record.tag_object)


def _tag_names(repo: pygit2.Repository, prefix: str) -> Iterator[str]:
    for ref in repo.references.iterator(pygit2.enums.ReferenceFilter.TAGS):
        name = ref.name.removeprefix(TAGS)
        if name.startswith(prefix) and semver_core(name[len(prefix) :]) is not None:
            yield name


def _read_tag(
    repo: pygit2.Repository, name: str, prefix: str, project_id: str, project_path: str
) -> VersionTag:
    target = repo.references[f"{TAGS}{name}"].resolve().target
    assert isinstance(target, pygit2.Oid)  # a resolved ref names an object
    message = _tag_message(repo, target)
    commit = _peeled(repo, target)
    folder = _folder(message, project_path)
    version = name[len(prefix) :]
    if message is not None and message.project_id != project_id:  # another project's, whatever its tree holds
        return VersionTag(name, version, target, commit, message, False, False, folder, message.project_id)
    document = None if commit is None else _manifest_document(repo, commit, folder)
    owned, damaged = _judged(document, project_id, version, folder)
    other = document.get("project_id") if isinstance(document, dict) and not (owned or damaged) else None
    return VersionTag(
        name,
        version,
        target,
        commit,
        message,
        owned,
        damaged,
        folder,
        other if isinstance(other, str) else None,
    )


def _folder(message: VersionTagMessage | None, project_path: str) -> str:
    """The project folder a tag's version holds its manifest in: the one its message records, or ``project_path``,
    the project's folder now, for a message that records none."""
    recorded = None if message is None else message.project_path
    return project_path if recorded is None else recorded


def _peeled(repo: pygit2.Repository, target: pygit2.Oid) -> pygit2.Oid | None:
    """The commit the object ``target`` is, or that the tag object ``target`` names; None for anything else. A tag
    object past :data:`TAG_OBJECT_CAP` is judged by its header and never read."""
    kind, size = object_header(repo, target)
    found: object = target
    if kind == pygit2.enums.ObjectType.TAG:
        tag = repo.get(target) if size <= TAG_OBJECT_CAP else None
        found = tag.target if isinstance(tag, pygit2.Tag) else None
        kind, _ = object_header(repo, found)
    return found if kind == pygit2.enums.ObjectType.COMMIT and isinstance(found, pygit2.Oid) else None


def _tag_message(repo: pygit2.Repository, target: pygit2.Oid) -> VersionTagMessage | None:
    """The ``store/tag-message`` of the annotated tag object ``target``, or None: a tag object past its cap is
    judged by its header and never read."""
    kind, size = object_header(repo, target)
    if kind != pygit2.enums.ObjectType.TAG or size > TAG_OBJECT_CAP:
        return None
    tag = repo.get(target)
    raw = (tag.raw_message or b"") if isinstance(tag, pygit2.Tag) else b""
    if len(raw) > TAG_MESSAGE_CAP:
        return None
    document = _json(raw)
    if not isinstance(document, dict) or violations(_TAG_MESSAGE_SCHEMA, document):
        return None
    return VersionTagMessage.model_validate(document)


_MISSING = object()  # a version tree that holds no manifest at the project's folder


def _manifest_document(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> Any:
    """The JSON of the manifest that ``commit`` holds at ``project_path``, read bounded: ``_MISSING`` when there is
    no entry there, ``{"oversized": True}`` past :data:`MANIFEST_CAP`, and None for one that isn't a JSON blob."""
    tree = repo[commit].peel(pygit2.Tree)
    try:
        entry = tree[tree_prefix(project_path) + MANIFEST_FILE]
    except KeyError:
        return _MISSING
    kind, size = object_header(repo, entry.id)
    if kind != pygit2.enums.ObjectType.BLOB:
        return None
    if size > MANIFEST_CAP:
        return {"oversized": True}
    return _json(repo[entry.id].peel(pygit2.Blob).data)


def read_manifest(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> VersionManifest | None:
    """The manifest the version commit ``commit`` holds for the project at ``project_path``, when it is one a save
    writes; None otherwise."""
    return _valid_manifest(_manifest_document(repo, commit, project_path))


def _valid_manifest(document: Any) -> VersionManifest | None:
    if (
        not isinstance(document, dict)
        or document.get("oversized") is True
        or violations(_MANIFEST_SCHEMA, document)
    ):
        return None
    return VersionManifest.model_validate(document)


def _judged(document: Any, project_id: str, version: str, folder: str) -> tuple[bool, bool]:
    """Whether ``document`` is a manifest a save wrote for ``project_id`` of ``version``, read in ``folder``, and
    whether it names this project and is damaged: past its cap, not what a save writes, or of another version or
    folder."""
    if not isinstance(document, dict):
        return False, False
    if document.get("oversized") is True:
        return False, True
    if document.get("project_id") != project_id:
        return False, False
    if violations(_MANIFEST_SCHEMA, document):
        return False, True
    if document.get("version") != version or document.get("project") != folder:
        return False, True
    return True, False


def _json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None


def baseline_of(repo: pygit2.Repository, tag: VersionTag) -> tuple[Baseline, PreviousVersion] | None:
    """The suggester's baseline and the manifest's line edge of the version ``tag``, read bounded from its tree in
    the folder its manifest was read in; None when its tree isn't what a save writes, its entity documents' hashes
    included: a document missing, added or changed since the save gives another ``entities_sha256`` than the
    manifest's, so it never reads as an entity removed, added or changed."""
    manifest = None if not tag.owned or tag.commit is None else read_manifest(repo, tag.commit, tag.folder)
    if manifest is None or tag.commit is None:
        return None
    documents = _documents(repo, tag.commit, tag.folder)
    if documents is None or _entities_sha256(documents) != manifest.entities_sha256:
        return None
    edge = LineEdge(version=manifest.version, version_commit=str(tag.commit))
    return Baseline.of(manifest, documents), PreviousVersion(edge, manifest.parts)


def _entities_sha256(documents: dict[str, bytes]) -> str:
    """The manifest's ``entities_sha256`` of ``documents``, by their paths in the version tree: the sha256 of the
    RFC 8785 bytes of each document's sha256 by its path below the entities folder, as the save derives it."""
    digests: dict[str, JsonValue] = {
        path.removeprefix(f"{ENTITIES_DIR}/"): hashlib.sha256(data).hexdigest()
        for path, data in documents.items()
    }
    return canonical_sha256(digests)


def _documents(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> dict[str, bytes] | None:
    tree = repo[commit].peel(pygit2.Tree)
    try:
        folder = tree[tree_prefix(project_path) + ENTITIES_DIR]
    except KeyError:
        return {}
    if not isinstance(folder, pygit2.Tree):
        return None
    documents: dict[str, bytes] = {}
    total = 0
    for path, oid in _blobs(repo, folder, ENTITIES_DIR):
        kind, size = object_header(repo, oid)
        total += size
        if (
            len(documents) >= DOCUMENTS_CAP
            or kind != pygit2.enums.ObjectType.BLOB
            or size > DOCUMENT_CAP_BYTES
            or total > DOCUMENTS_BYTES_CAP
        ):
            return None
        documents[path] = repo[oid].peel(pygit2.Blob).data
    return documents


def _blobs(repo: pygit2.Repository, tree: pygit2.Tree, base: str) -> Iterator[tuple[str, pygit2.Oid]]:
    for entry in tree:
        path = f"{base}/{entry.name}"
        if isinstance(entry, pygit2.Tree):
            yield from _blobs(repo, entry, path)
        else:
            yield path, entry.id
