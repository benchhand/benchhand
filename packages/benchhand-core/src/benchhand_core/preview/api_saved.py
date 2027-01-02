# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version and its attached build, read for the read API (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.1).

A route reads a saved version from git: its tag, its manifest and the tree of its commit in the project's folder,
never the live folder. A route that reads a build reads the attached ``builds/<V>``, which
:func:`~benchhand_core.kernel.attach.attached_build` finds whole; a version whose newest build waits in a job
directory, or whose ref isn't whole, is ``serve.not_built``. Each answer opens the repository again and keeps
nothing, so a build removed after the last answer shows at once. Nothing is written and no lock is taken."""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.checks_schema import BuildChecks
from benchhand_contracts.models.store.manifest_schema import VersionManifest

from benchhand_core.checks.credit import credited_rows
from benchhand_core.kernel.attach import AttachedBuild, attached_build
from benchhand_core.preview.api_reply import NOT_BUILT, NOT_FOUND, READ_FAILED, ApiError
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.committed import committed_parts, read_blob
from benchhand_core.project.read import Refused
from benchhand_core.project.store import Store
from benchhand_core.project.versions import VersionTag, read_manifest, tree_prefix

__all__ = [
    "RECORD_MAX_BYTES",
    "Saved",
    "attached",
    "build_checks",
    "build_file",
    "find_attached",
    "open_saved",
    "saved_at",
]

RECORD_MAX_BYTES = 64 * 1024 * 1024
"""The most bytes of one record or build document a route reads: the bound of ``release.prepare``'s reads."""
_CHECKS = "checks.json"


@dataclass(frozen=True)
class Saved:
    """A saved version as git holds it: the repository, its tag, its manifest and the tree of its project folder."""

    store: Store
    project_id: str
    tag: VersionTag
    commit: pygit2.Oid
    manifest: VersionManifest
    tree: pygit2.Tree

    @property
    def version(self) -> str:
        return self.tag.version


def open_saved(kept: KeptBuilds, name: str | None) -> Saved:
    """The saved version ``name``, the newest for None; ``serve.not_found`` when there is none of that name."""
    store = kept.store()
    if isinstance(store, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [store])
    tags = kept.tags(store)
    if not tags:
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, "the project has no saved version")
    tag = tags[0] if name is None else next((each for each in tags if each.version == name), None)
    if tag is None or tag.commit is None:
        raise ApiError.api_refusal(
            HTTPStatus.NOT_FOUND, NOT_FOUND, f"the project saved no version {name}", name
        )
    return _read(kept, store, tag, tag.commit)


def saved_at(kept: KeptBuilds, store: Store, tag: VersionTag) -> Saved:
    """The saved version of ``tag``, one of ``kept.tags(store)``; ``serve.read_failed`` when it doesn't read."""
    if tag.commit is None:
        message = f"the tag of version {tag.version} names no commit"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, tag.version)
    return _read(kept, store, tag, tag.commit)


def _read(kept: KeptBuilds, store: Store, tag: VersionTag, commit: pygit2.Oid) -> Saved:
    manifest = read_manifest(store.repo, commit, tag.folder)
    if manifest is None:
        message = f"the manifest of version {tag.version} can't be read"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, tag.version)
    try:
        tree = store.repo[commit].peel(pygit2.Tree)
        prefix = tree_prefix(tag.folder).rstrip("/")
        if prefix:
            tree = store.repo[tree[prefix].id].peel(pygit2.Tree)
    except (KeyError, ValueError, pygit2.GitError):
        message = f"the tree of version {tag.version} holds no project folder"
        raise ApiError.api_refusal(
            HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, tag.version
        ) from None
    return Saved(store, kept.opened.project_id, tag, commit, manifest, tree)


def find_attached(saved: Saved) -> AttachedBuild | Finding:
    """The whole attached build of ``saved``, or the finding that says why it has none."""
    return attached_build(saved.store, saved.project_id, saved.commit)


def attached(saved: Saved) -> AttachedBuild:
    """The whole attached build of ``saved``; ``serve.not_built`` when it has none."""
    found = find_attached(saved)
    if isinstance(found, Finding):
        message = f"version {saved.version} has no kept build: {found.message}"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_BUILT, message, saved.version)
    return found


def build_file(saved: Saved, build: AttachedBuild, name: str) -> bytes:
    """A file of the build commit's own tree, such as ``checks.json``, within :data:`RECORD_MAX_BYTES`."""
    tree = saved.store.repo[build.commit].peel(pygit2.Tree)
    data = read_blob(tree, name, cap=RECORD_MAX_BYTES)
    if isinstance(data, Refused):
        message = f"the build of version {saved.version} has no readable {name}: {data.finding.message}"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    return data


def build_checks(saved: Saved, build: AttachedBuild) -> BuildChecks:
    """The ``checks.json`` of ``build``, which must be this version's: a document of another version commit, or one
    that doesn't fit its contract, is ``serve.read_failed``. A ``pass`` an older build published that the current checks
    don't give reads as unknown, judged against this version's ``part.toml`` files, as the build's own credit and
    ``release.prepare`` read it (:func:`~benchhand_core.checks.credit.credited_rows`)."""
    document = BuildChecks.model_validate_json(build_file(saved, build, _CHECKS)).model_dump(
        mode="json", by_alias=True, exclude_unset=True
    )
    document["checks"] = credited_rows(document["checks"], committed_parts(saved.tree, saved.manifest.parts))
    checks = BuildChecks.model_validate(document)
    if checks.version_commit != str(saved.commit):
        message = f"the checks of the build of version {saved.version} name another version commit"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    return checks
