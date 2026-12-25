# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version's own files read from a commit's tree (``project.committed``; M3.1b, bead bhn-ni4ib.35): the
working files' loaders judge the blobs, with the working files' refusals and caps."""

from __future__ import annotations

from pathlib import Path

import pygit2
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.committed import committed_assembly, load_committed, read_blob
from benchhand_core.project.load import PART, load_part
from benchhand_core.project.read import Refused
from repo_support import CHECKOUT

from project.test_assembly import ARM_SUB, BASE, JOINT, KIT, LAMP_SUB, RING

LAMP = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"


def tree_of(folder: Path) -> pygit2.Tree:
    """The tree of a commit of everything in ``folder``."""
    repo = pygit2.init_repository(str(folder))
    repo.index.add_all()
    repo.index.write()
    tree = repo[repo.index.write_tree()]
    assert isinstance(tree, pygit2.Tree)
    return tree


def test_a_split_assembly_in_a_commit_s_tree_loads_as_the_folder_it_was_committed_from(
    tmp_path: Path,
) -> None:
    (tmp_path / "assembly").mkdir()
    (tmp_path / "assembly.toml").write_text("\n".join((LAMP_SUB, BASE, KIT)))
    (tmp_path / "assembly" / "arm.toml").write_text("\n".join((ARM_SUB, RING)))
    (tmp_path / "assembly" / "elbow.toml").write_text(JOINT)
    (tmp_path / "assembly" / "notes.md").write_text("not an assembly file\n")

    committed = committed_assembly(tree_of(tmp_path))

    assert committed.findings == ()
    assert committed.model is not None
    assert committed.model == load_assembly(tmp_path).model
    assert sorted(committed.documents) == ["assembly.toml", "assembly/arm.toml", "assembly/elbow.toml"]


def test_a_part_toml_in_a_commit_s_tree_loads_as_the_working_file_does(tmp_path: Path) -> None:
    (tmp_path / "parts" / "LMP-0001").mkdir(parents=True)
    (tmp_path / "parts" / "LMP-0001" / "part.toml").write_bytes(
        (LAMP / "parts" / "LMP-0001" / "part.toml").read_bytes()
    )

    committed = load_committed(tree_of(tmp_path), "parts/LMP-0001/part.toml", PART)

    assert committed.model is not None
    assert committed.model == load_part(tmp_path, "LMP-0001").model


def test_a_blob_is_refused_as_a_working_file_would_be(tmp_path: Path) -> None:
    (tmp_path / "materials.toml").mkdir()
    (tmp_path / "materials.toml" / "inside").write_text("x\n")
    (tmp_path / "empty.toml").write_text("")
    (tmp_path / "large.toml").write_text("x" * 11)
    tree = tree_of(tmp_path)

    found = {
        relative: read_blob(tree, relative, cap=10)
        for relative in ("materials.toml", "empty.toml", "large.toml", "missing.toml")
    }

    assert {relative: each.finding.code for relative, each in found.items() if isinstance(each, Refused)} == {
        "materials.toml": "record.path_refused",
        "empty.toml": "record.empty",
        "large.toml": "record.too_large",
        "missing.toml": "record.missing",
    }
    assert isinstance(found["large.toml"], Refused) and found["large.toml"].size == 11


def test_a_git_link_at_a_file_s_name_is_refused_as_declaration_unread_and_an_executable_file_is_read(
    tmp_path: Path,
) -> None:
    (tmp_path / "real.toml").write_text('name = "x"\n')
    (tmp_path / "link.toml").symlink_to("real.toml")
    (tmp_path / "run.toml").write_text('name = "y"\n')
    (tmp_path / "run.toml").chmod(0o755)
    tree = tree_of(tmp_path)

    link = read_blob(tree, "link.toml")

    assert isinstance(link, Refused)
    assert link.finding.code == "kernel.declaration_unread"
    assert link.finding.path == "link.toml"
    assert read_blob(tree, "real.toml") == b'name = "x"\n'
    assert read_blob(tree, "run.toml") == b'name = "y"\n'
