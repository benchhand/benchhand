# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A zip entry's path is at most 4,096 characters (``PayloadPath``), and a source file's entry is its path in the
repository tree after ``source/``. A version whose source path passes that with its prefix is planned, and one a
character past it is refused while the payload is planned, before any zip is written (``plan_payload`` reads each source path through ``_source``)."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.store.manifest_schema import VersionManifest
from benchhand_core.release.payload import SOURCE_PREFIX, _source
from pydantic import ValidationError

LIMIT = 4096
SHA = "a" * 64
DIRECTORY = "d" * 200


def _tree_with(repo: pygit2.Repository, path: str) -> pygit2.Tree:
    """A tree holding one file at ``path``, built without a working folder, so the operating system's limits on
    a path name don't apply."""
    *folders, name = path.split("/")
    current = repo.TreeBuilder()
    current.insert(name, repo.create_blob(b"x"), pygit2.GIT_FILEMODE_BLOB)
    oid = current.write()
    for folder in reversed(folders):
        current = repo.TreeBuilder()
        current.insert(folder, oid, pygit2.GIT_FILEMODE_TREE)
        oid = current.write()
    tree = repo.get(oid)
    assert isinstance(tree, pygit2.Tree)
    return tree


def _path_of(length: int) -> str:
    """A source path of ``length`` characters in folders of 200 and a file name of at most 200."""
    folders = (length - 1) // 201 - 1
    rest = length - folders * 201
    assert 0 < rest <= 401
    name = rest if rest <= 200 else rest - 201
    path = "/".join(
        [DIRECTORY] * folders + ([DIRECTORY[: rest - name - 1]] if rest > 200 else []) + ["f" * name]
    )
    assert len(path) == length
    return path


def _planned(tmp_path: Path, path: str) -> list[str]:
    repo = pygit2.init_repository(str(tmp_path / "repo"), bare=True)
    manifest = VersionManifest.model_construct(source={path: SHA})
    entries, missing = _source(_tree_with(repo, path), manifest)
    assert missing == []
    return [entry.path for entry in entries]


def test_a_source_path_whose_entry_is_4096_characters_with_its_prefix_is_planned(tmp_path: Path) -> None:
    path = _path_of(LIMIT - len(SOURCE_PREFIX))

    assert _planned(tmp_path, path) == [SOURCE_PREFIX + path]


def test_a_source_path_whose_entry_is_4097_characters_with_its_prefix_is_refused_in_planning(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="at most 4096 characters"):
        _planned(tmp_path, _path_of(LIMIT + 1 - len(SOURCE_PREFIX)))
