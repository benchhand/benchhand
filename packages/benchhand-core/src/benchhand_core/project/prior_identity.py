# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project ids a folder's history already holds (bead bhn-9us1z).

An ``init`` of a folder whose ``benchhand.toml`` names no project id would mint a new one. When the repository's
history holds versions or refs of another project in that folder, the new id would orphan them: the old project's
tags stay in the repository and no project owns them. :func:`prior_identities` reads the evidence, so the open can
refuse before it writes anything.

The evidence is of two kinds, each keyed by a project id, each with one example for the message:

- a version tag saved in the folder (:func:`~benchhand_core.project.versions.folder_versions`): its message names
  the project and records the folder, or records none and its commit holds that project's manifest there;
- a ``<W>/location`` ref of any worktree that records the folder (:func:`~benchhand_core.project.store
  .locations_anywhere`).

It reads only this folder's own evidence, never another project's at another folder, so two projects in one
repository don't conflict. A project that still lives elsewhere in this worktree, whose ``benchhand.toml`` at another
folder the index tracks with that id, isn't orphaned by a new project here: its folder moved, as a rename of a folder
keeps its history (design-v8.7 §1), so it is left out. That read is bounded: at most :data:`TRACKED_CONFIGS` files
are read, each at most :data:`~benchhand_core.project.read.TOML_CAP_BYTES` bytes."""

from __future__ import annotations

import posixpath
import tomllib

import pygit2

from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.store import Store, locations_anywhere
from benchhand_core.project.versions import folder_versions, object_header

__all__ = ["TRACKED_CONFIGS", "prior_identities"]

TRACKED_CONFIGS = 500
"""The most ``benchhand.toml`` files of other folders that the index is read for."""


def prior_identities(store: Store, project_path: str) -> dict[str, str]:
    """Each project id, in id order, whose versions or location refs the repository holds for the folder
    ``project_path``, with one example of its evidence: a tag name, or else a ref name."""
    found = locations_anywhere(store, project_path)
    found.update(folder_versions(store.repo, project_path))  # a tag is the better example
    if found:
        for moved in _tracked_elsewhere(store, project_path) & found.keys():
            del found[moved]
    return dict(sorted(found.items()))


def _tracked_elsewhere(store: Store, project_path: str) -> set[str]:
    """The project ids that a ``benchhand.toml`` of the index names in a folder other than ``project_path``."""
    here = "" if project_path == "." else project_path
    repo = store.repo
    index = pygit2.Repository(str(store.git_dir)).index  # the index on disk now, never a cached read
    ids: set[str] = set()
    read = 0
    for entry in index:
        if posixpath.basename(entry.path) != CONFIG_FILE or posixpath.dirname(entry.path) == here:
            continue
        read += 1
        if read > TRACKED_CONFIGS:
            break
        named = _named_id(repo, entry.id)
        if named is not None:
            ids.add(named)
    return ids


def _named_id(repo: pygit2.Repository, blob: pygit2.Oid) -> str | None:
    kind, size = object_header(repo, blob)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOML_CAP_BYTES:
        return None
    try:
        document = tomllib.loads(repo[blob].peel(pygit2.Blob).data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return None
    project = document.get("project")
    named = project.get("id") if isinstance(project, dict) else None
    return named if isinstance(named, str) else None
