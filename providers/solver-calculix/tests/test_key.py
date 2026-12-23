# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key covers both binaries' bytes and versions."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from benchhand_solver_calculix.key import environment_key
from benchhand_solver_calculix.locate import locate
from conftest import environment, put_tools

Folders = tuple[Path, Path, Path]


def _key(folders: Folders) -> str:
    path, root, work = folders
    return environment_key(locate(environment(path, root), work))


def test_the_key_is_the_sha256_of_the_canonical_document_of_both_binaries(folders: Folders) -> None:
    path, _, _ = folders
    put_tools(path)
    gmsh = hashlib.sha256((path / "gmsh").read_bytes()).hexdigest()
    ccx = hashlib.sha256((path / "ccx").read_bytes()).hexdigest()
    document = (
        '{"format":1,"provider":"solver-calculix","tools":'
        f'{{"ccx":{{"sha256":"{ccx}","version":"2.24"}},"gmsh":{{"sha256":"{gmsh}","version":"5.0.0"}}}}}}'
    )
    assert _key(folders) == hashlib.sha256(document.encode()).hexdigest()


def test_a_changed_byte_of_either_binary_changes_the_key(folders: Folders) -> None:
    path, _, _ = folders
    put_tools(path)
    before = _key(folders)
    with (path / "ccx").open("a", encoding="utf-8") as binary:
        binary.write("# rebuilt\n")
    assert _key(folders) != before


def test_a_tool_that_is_missing_gives_no_key(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    (path / "gmsh").unlink()
    with pytest.raises(ValueError, match="no key"):
        environment_key(locate(environment(path, root), work))
