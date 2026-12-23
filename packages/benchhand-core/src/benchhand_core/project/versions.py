# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project's versions as its tags hold them (design-v8.7 §§3, 4; bead bhn-gp6tx.9).

- **Under the prefix.** A version tag is ``refs/tags/<pfx><semver>``: a name under the project's ``[git]
  tag_prefix`` whose rest is a semver. Any other tag, ``release/<pfx><semver>`` included, is no version.
- **Own or foreign.** A tag under the prefix is this project's when the commit it peels to holds a manifest at
  ``<project>/.benchhand/version/manifest.json`` whose ``project_id`` is this project's. Any other one is foreign:
  its target has no manifest, or the manifest names another project. A foreign tag stops a save before its commit
  point with ``git.tag_prefix_conflict``, so a second project in the repository must take a prefix of its own.
- **The op_id.** The annotated tag object's message is the ``store/tag-message`` JSON, whose ``op_id`` answers a
  retried save (§5 Named save, step 1).
- **Previous.** The mainline version the next save follows is the highest of this project's versions that carries
  no pre-release suffix; in v1 a detached save goes on the mainline too.

Every read is bounded: a manifest or tag message past its cap, or one that isn't what a save writes, is read as
damaged, never as the source it should have held. The ``<P>/deleted/`` tombstones (M5.3), the ``<P>/retired/`` tag
objects and the remote tags of the last fetch (M6) aren't written by anything yet, so no name is taken by them."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any

import pygit2
from benchhand_contracts.models.store.manifest_schema import LineEdge, VersionManifest
from benchhand_contracts.models.store.tag_message_schema import VersionTagMessage
from benchhand_contracts.validation import violations
from pydantic import TypeAdapter, ValidationError

from benchhand_core.project.manifest import ENTITIES_DIR, MANIFEST_FILE, PreviousVersion
from benchhand_core.project.suggest import DOCUMENT_CAP_BYTES, Baseline

__all__ = [
    "TAGS",
    "ProjectVersions",
    "VersionTag",
    "baseline_of",
    "project_versions",
    "read_manifest",
    "semver_core",
    "tree_prefix",
]

TAGS = "refs/tags/"
_MANIFEST_SCHEMA = "https://benchhand.dev/contracts/store/manifest.schema.json"
_TAG_MESSAGE_SCHEMA = "https://benchhand.dev/contracts/store/tag-message.schema.json"
_MANIFEST_CAP = 16 * 1024 * 1024  # bytes of a manifest read; it lists every source file's sha256
_MESSAGE_CAP = 64 * 1024  # bytes of a tag message read; a message holds four short fields
_DOCUMENTS_CAP = 100_000  # entity documents read from one version's tree
_SEMVER = TypeAdapter(Annotated[str, *LineEdge.model_fields["version"].metadata])


def semver_core(version: str) -> tuple[int, int, int] | None:
    """The (major, minor, patch) of the semver ``version``, or None when it isn't one a manifest can hold."""
    try:
        _SEMVER.validate_python(version)
    except ValidationError:
        return None
    major, minor, patch = version.split("-", 1)[0].split(".")
    return int(major), int(minor), int(patch)


def tree_prefix(project_path: str) -> str:
    """The project folder's path in a version tree, with a trailing ``/``, or ``""`` at the root."""
    return "" if project_path == "." else f"{project_path}/"


@dataclass(frozen=True)
class VersionTag:
    """One tag under the prefix: its name and version, the object its ref names (a tag object, or a commit for a
    lightweight tag), the commit it peels to, its tag message when it is one a save writes, and its manifest when
    it is one; ``damaged`` says the manifest names this project and isn't what a save writes."""

    name: str
    version: str
    target: pygit2.Oid
    commit: pygit2.Oid | None
    message: VersionTagMessage | None
    manifest: VersionManifest | None
    damaged: bool = False


@dataclass(frozen=True)
class ProjectVersions:
    """The tags under a prefix: this project's own, and the foreign ones."""

    own: tuple[VersionTag, ...]
    foreign: tuple[VersionTag, ...]

    def with_op_id(self, op_id: str) -> VersionTag | None:
        """This project's version whose tag carries ``op_id``."""
        return next((tag for tag in self.own if tag.message and tag.message.op_id == op_id), None)

    def previous(self) -> VersionTag | None:
        """The highest of this project's mainline versions, or None before its first."""
        mainline = [tag for tag in self.own if "-" not in tag.version]
        return max(mainline, key=lambda tag: semver_core(tag.version) or (-1, -1, -1), default=None)


def project_versions(
    repo: pygit2.Repository, prefix: str, project_id: str, project_path: str
) -> ProjectVersions:
    """Every tag under ``prefix``, judged against the project ``project_id`` at ``project_path``."""
    own: list[VersionTag] = []
    foreign: list[VersionTag] = []
    for name in _tag_names(repo, prefix):
        tag = _read_tag(repo, name, prefix, project_id, project_path)
        (own if tag.manifest is not None or tag.damaged else foreign).append(tag)
    return ProjectVersions(tuple(own), tuple(foreign))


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
    found = repo.get(target)
    message = _tag_message(found) if isinstance(found, pygit2.Tag) else None
    commit = _peeled(repo, found)
    document = None if commit is None else _manifest_document(repo, commit, project_path)
    manifest, damaged = _manifest(document, project_id)
    return VersionTag(name, name[len(prefix) :], target, commit, message, manifest, damaged)


def _peeled(repo: pygit2.Repository, found: object) -> pygit2.Oid | None:
    if isinstance(found, pygit2.Tag):
        found = repo.get(found.target)
    return found.id if isinstance(found, pygit2.Commit) else None


def _tag_message(tag: pygit2.Tag) -> VersionTagMessage | None:
    raw = tag.raw_message or b""
    if len(raw) > _MESSAGE_CAP:
        return None
    document = _json(raw)
    if not isinstance(document, dict) or violations(_TAG_MESSAGE_SCHEMA, document):
        return None
    return VersionTagMessage.model_validate(document)


def _manifest_document(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> Any:
    tree = repo[commit].peel(pygit2.Tree)
    try:
        entry = tree[tree_prefix(project_path) + MANIFEST_FILE]
    except KeyError:
        return None
    blob = repo.get(entry.id)
    if not isinstance(blob, pygit2.Blob):
        return None
    return {"oversized": True} if blob.size > _MANIFEST_CAP else _json(blob.data)


def read_manifest(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> VersionManifest | None:
    """The manifest the version commit ``commit`` holds for the project at ``project_path``, when it is one a save
    writes; None otherwise."""
    document = _manifest_document(repo, commit, project_path)
    if (
        not isinstance(document, dict)
        or document.get("oversized") is True
        or violations(_MANIFEST_SCHEMA, document)
    ):
        return None
    return VersionManifest.model_validate(document)


def _manifest(document: Any, project_id: str) -> tuple[VersionManifest | None, bool]:
    """The manifest a save wrote for ``project_id``, or None; and whether it names this project and is damaged."""
    if not isinstance(document, dict):
        return None, False
    if document.get("oversized") is True:
        return None, True
    if document.get("project_id") != project_id:
        return None, False
    if violations(_MANIFEST_SCHEMA, document):
        return None, True
    return VersionManifest.model_validate(document), False


def _json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None


def baseline_of(
    repo: pygit2.Repository, tag: VersionTag, project_path: str
) -> tuple[Baseline, PreviousVersion] | None:
    """The suggester's baseline and the manifest's line edge of the version ``tag``, read bounded from its tree; None
    when its tree isn't what a save writes."""
    if tag.manifest is None or tag.commit is None:
        return None
    documents = _documents(repo, tag.commit, project_path)
    if documents is None:
        return None
    edge = LineEdge(version=tag.manifest.version, version_commit=str(tag.commit))
    return Baseline.of(tag.manifest, documents), PreviousVersion(edge, tag.manifest.parts)


def _documents(repo: pygit2.Repository, commit: pygit2.Oid, project_path: str) -> dict[str, bytes] | None:
    tree = repo[commit].peel(pygit2.Tree)
    try:
        folder = tree[tree_prefix(project_path) + ENTITIES_DIR]
    except KeyError:
        return {}
    if not isinstance(folder, pygit2.Tree):
        return None
    documents: dict[str, bytes] = {}
    for path, oid in _blobs(repo, folder, ENTITIES_DIR):
        blob = repo.get(oid)
        if (
            len(documents) >= _DOCUMENTS_CAP
            or not isinstance(blob, pygit2.Blob)
            or blob.size > DOCUMENT_CAP_BYTES
        ):
            return None
        documents[path] = blob.data
    return documents


def _blobs(repo: pygit2.Repository, tree: pygit2.Tree, base: str) -> Iterator[tuple[str, pygit2.Oid]]:
    for entry in tree:
        path = f"{base}/{entry.name}"
        if isinstance(entry, pygit2.Tree):
            yield from _blobs(repo, entry, path)
        else:
            yield path, entry.id
