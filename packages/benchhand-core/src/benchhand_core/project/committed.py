# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version's own project files, read from its commit's tree in git (design-v8.7 §3 Version commit, C-27;
M3.1b, bead bhn-ni4ib.35).

A reader of a saved version, such as the ``model.*`` tools, reads what the version holds from the tree of its commit,
never from a folder that a job or an editor may change after the save. :func:`committed_version` finds the tree: the
commit's tree of the folder the version's tag records, holding a manifest a save writes for this project. The
loaders of the working files judge its bytes (:mod:`~benchhand_core.project.load`,
:mod:`~benchhand_core.project.assembly`), each blob read within the cap of the file it stands for, with their
findings: ``record.missing`` for a path the tree doesn't hold, ``record.path_refused`` for a folder or a submodule at
a file's name, ``record.too_large`` past the cap and ``record.empty`` for a blob of no bytes. Nothing is written."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from pydantic import BaseModel

from benchhand_core.project.assembly import (
    ASSEMBLY_DIR,
    ASSEMBLY_FILE,
    assembly_dir_refused,
    assembly_of,
    split_files,
)
from benchhand_core.project.load import PART, FileKind, Loaded, judge, part_file
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.read import (
    TOML_CAP_BYTES,
    Refused,
    decode,
    empty_finding,
    missing_finding,
    too_large_finding,
)
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.versions import read_manifest, saved_versions, tree_prefix
from benchhand_core.record.finding import error

__all__ = [
    "DECLARATION_UNREAD",
    "CommittedVersion",
    "committed_assembly",
    "committed_parts",
    "committed_version",
    "load_committed",
    "read_blob",
]

DECLARATION_UNREAD = "kernel.declaration_unread"
"""The code of the finding for a file of a version's tree that can't be read as the file it stands for, such as a git
symlink at its name, and of a ``part.toml`` that doesn't read."""
FILE_MODES = frozenset({pygit2.GIT_FILEMODE_BLOB, pygit2.GIT_FILEMODE_BLOB_EXECUTABLE})
"""The tree-entry modes of a regular file, ``100644`` and ``100755``: a symlink is a blob too, of mode ``120000``."""


@dataclass(frozen=True)
class CommittedVersion:
    """A saved version as git holds it: its ``commit``, its ``manifest`` of the project, and its ``tree`` of the
    project's folder, which its own files are read from."""

    commit: str
    manifest: VersionManifest
    tree: pygit2.Tree


def committed_version(root: Path, commit: str) -> CommittedVersion | None:
    """The saved version of the open project at ``root`` whose tag names the commit ``commit``, as git holds it; None
    when no version tag of this project names it, or its tree holds no manifest a save writes for this project in the
    folder the tag records."""
    opened = inspect_project(root)
    store = find_store(root)
    if not isinstance(opened, Opened) or not isinstance(store, Store):
        return None
    repo = store.repo
    saved = saved_versions(repo, opened.project_id, opened.project_path)
    tag = next((each for each in saved.tags if each.commit is not None and str(each.commit) == commit), None)
    if tag is None or tag.commit is None:
        return None
    try:
        manifest = read_manifest(repo, tag.commit, tag.folder)
        tree = repo[tag.commit].peel(pygit2.Tree)
        prefix = tree_prefix(tag.folder).rstrip("/")
        if prefix:
            tree = repo[tree[prefix].id].peel(pygit2.Tree)
    except (KeyError, ValueError, pygit2.GitError):
        return None
    if manifest is None or manifest.project_id != opened.project_id:
        return None
    return CommittedVersion(commit, manifest, tree)


def read_blob(tree: pygit2.Tree, relative: str, *, cap: int = TOML_CAP_BYTES) -> bytes | Refused:
    """The bytes of the file ``relative`` of the version's ``tree``, within ``cap``, or the refusal a read of the
    working file would give; its findings name ``relative``."""
    try:
        entry = tree[relative]
    except (KeyError, ValueError):
        return Refused(missing_finding(relative))
    if not isinstance(entry, pygit2.Blob):
        message = f"{relative} isn't a file in the version's tree: a folder or a submodule has its name"
        return Refused(error("record.path_refused", relative, message))
    if entry.filemode not in FILE_MODES:
        message = f"{relative} isn't a regular file in the version's tree: git holds a link at its name"
        return Refused(error(DECLARATION_UNREAD, relative, message))
    if entry.size > cap:
        return Refused(too_large_finding(relative, cap), entry.size)
    data = entry.data
    if not data:
        return Refused(empty_finding(relative))
    return data


def load_committed[T: BaseModel](tree: pygit2.Tree, relative: str, kind: FileKind[T]) -> Loaded[T]:
    """The file ``relative`` of the version's ``tree`` as ``kind``, judged as ``load_toml`` judges a working file."""
    data = read_blob(tree, relative)
    if isinstance(data, Refused):
        return Loaded(relative, None, None, (data.finding,))
    text = decode(relative, data)
    if isinstance(text, Finding):
        return Loaded(relative, None, None, (text,))
    return judge(relative, text, kind)


def committed_parts(tree: pygit2.Tree, pns: Iterable[str]) -> dict[str, PartFile]:
    """The ``part.toml`` of each part ``pns`` names in the version's ``tree``, by part number, as
    :func:`load_committed` loads it; a part whose file doesn't load is left out."""
    found: dict[str, PartFile] = {}
    for pn in sorted(pns):
        loaded = load_committed(tree, part_file(pn), PART)
        if loaded.model is not None:
            found[pn] = loaded.model
    return found


def committed_assembly(tree: pygit2.Tree) -> Loaded[AssemblyFile]:
    """The version's assembly, ``assembly.toml`` and each ``assembly/<sub>.toml`` of its ``tree``, as
    :func:`~benchhand_core.project.assembly.load_assembly` loads a folder's, within the same bounds."""
    try:
        folder = tree[ASSEMBLY_DIR]
    except KeyError:
        folder = None
    names: list[str] | Finding = []
    if folder is not None:
        names = (
            split_files(each.name or "" for each in folder)
            if isinstance(folder, pygit2.Tree)
            else assembly_dir_refused()
        )
    if isinstance(names, Finding):
        return Loaded(ASSEMBLY_FILE, None, None, (names,))
    return assembly_of(names, lambda relative, cap: read_blob(tree, relative, cap=cap))
