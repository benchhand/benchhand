# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project ids a folder's history already holds (bead bhn-9us1z).

An ``init`` of a folder whose ``benchhand.toml`` names no project id would mint a new one. When the repository's
history holds versions or refs of another project in that folder, the new id would orphan them: the old project's
tags stay in the repository and no project owns them. :func:`prior_identities` reads the evidence, so the open can
refuse before it writes anything.

The evidence is of three kinds, each keyed by a project id, each with one example for the message:

- a version tag saved in the folder (:func:`~benchhand_core.project.versions.folder_versions`): its message names
  the project and records the folder, or records none and its commit holds that project's manifest there;
- a ``<W>/location`` ref of any worktree that records the folder (:func:`~benchhand_core.project.store
  .locations_anywhere`);
- the ``benchhand.toml`` the index holds at the folder itself, which names a project that the repository holds
  history of elsewhere, as after ``git mv`` of the folder, whose tags and location ref still name the old path.

It reads only this folder's own evidence, never another project's at another folder, so two projects in one
repository don't conflict. A project that still lives elsewhere in this worktree isn't orphaned by a new project
here: its folder moved or was copied, as a rename of a folder keeps its history (design-v8.7 §1), so it is left out.
It lives elsewhere when the index tracks a ``benchhand.toml`` at another folder that names the id and the file in the
worktree at that path names it too: a stale entry of the index, whose file is gone or names another project, proves
nothing. The reads are bounded: at most :data:`TRACKED_CONFIGS` files are looked at, each at most
:data:`~benchhand_core.project.read.TOML_CAP_BYTES` bytes, and a worktree file is read only below the worktree and
only when the index names the id that is asked about."""

from __future__ import annotations

import posixpath
import tomllib

import pygit2

from benchhand_core.project.read import TOML_CAP_BYTES, Refused, read_bytes
from benchhand_core.project.refs import REF_ROOT
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.store import Store, locations_anywhere
from benchhand_core.project.versions import folder_versions, object_header, tagged_projects

__all__ = ["TRACKED_CONFIGS", "prior_identities"]

TRACKED_CONFIGS = 500
"""The most ``benchhand.toml`` files of other folders that the index is read for."""


def prior_identities(store: Store, project_path: str) -> dict[str, str]:
    """Each project id, in id order, whose versions or location refs the repository holds for the folder
    ``project_path``, or that the index names there with history elsewhere, with one example of its evidence: a
    tag name, or else a ref name."""
    here = "" if project_path == "." else project_path
    index = pygit2.Repository(str(store.git_dir)).index  # the index on disk now, never a cached read
    found = locations_anywhere(store, project_path)
    found.update(folder_versions(store.repo, project_path))  # a tag is the better example
    staged = _staged_here(store.repo, index, here)
    if staged is not None and staged not in found and (example := _history_of(store, staged)) is not None:
        found[staged] = example
    if found:
        for alive in _alive_elsewhere(store, index, here, set(found)):
            del found[alive]
    return dict(sorted(found.items()))


def _history_of(store: Store, project_id: str) -> str | None:
    """A tag name, or else a ref name, that shows the repository holds history of project ``project_id`` at any
    folder; None when it holds none."""
    tag = tagged_projects(store.repo).get(project_id)
    if tag is not None:
        return tag
    prefix = f"{REF_ROOT}{project_id}/"
    return next((name for name in store.repo.references if name.startswith(prefix)), None)


def _staged_here(repo: pygit2.Repository, index: pygit2.Index, here: str) -> str | None:
    """The project id that the index's ``benchhand.toml`` at the folder names, None with no such entry or id."""
    path = posixpath.join(here, CONFIG_FILE)
    if path not in index:
        return None
    return _named_id(repo, index[path].id)


def _alive_elsewhere(store: Store, index: pygit2.Index, here: str, wanted: set[str]) -> set[str]:
    """The ids of ``wanted`` that a ``benchhand.toml`` in a folder other than ``here`` names both in the index and
    in the worktree file at that path."""
    alive: set[str] = set()
    looked = 0
    for entry in index:
        path = str(entry.path)
        if posixpath.basename(path) != CONFIG_FILE or posixpath.dirname(path) == here:
            continue
        looked += 1
        if looked > TRACKED_CONFIGS or alive == wanted:
            break
        named = _named_id(store.repo, entry.id)
        if named in wanted and named not in alive and _live_id(store, path) == named:
            alive.add(named)
    return alive


def _live_id(store: Store, path: str) -> str | None:
    """The project id the worktree's file ``path`` names, None when it is gone, links out of the worktree, isn't a
    regular file or is over the cap, or names none."""
    data = read_bytes(store.workdir, path)
    return None if isinstance(data, Refused) else _id_of(data)


def _named_id(repo: pygit2.Repository, blob: pygit2.Oid) -> str | None:
    kind, size = object_header(repo, blob)
    if kind != pygit2.enums.ObjectType.BLOB or size > TOML_CAP_BYTES:
        return None
    return _id_of(repo[blob].peel(pygit2.Blob).data)


def _id_of(data: bytes) -> str | None:
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return None
    project = document.get("project")
    named = project.get("id") if isinstance(project, dict) else None
    return named if isinstance(named, str) else None
