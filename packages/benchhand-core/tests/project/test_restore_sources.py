# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a restore owns: those the version's manifest lists as captured, never another entry of its git tree
(design-v8.7 §§3, 5 Restore; bead bhn-gp6tx.11) [RI-1].

A named save builds its tree on the commit it starts from, so a file the user committed outside the source set is in
T's tree though T never captured it: a restore leaves that path alone, even when the live config makes it source. A
file T captured under an earlier config, which its own config no longer names, is T's all the same, and the restore
puts it back."""

from __future__ import annotations

from pathlib import Path

import pygit2
from benchhand_core.project.plan import Replayed
from benchhand_core.project.versions import read_manifest
from git_support import git, plain_git

from .plan_support import site_at
from .restore_support import EB, TB, B, Restorable, build, restore_slots
from .save_support import saved

__all__ = ["plain_git"]  # the autouse fixture

_NOTES = "notes.txt"
_INHERITED = b"notes committed before the save, outside the source set\n"
_USERS = b"the user's own notes, source now\n"
_JIG = "jig.step"
_VJ = b"ISO-10303-21; the jig as V and T saved it\n"
_UJ = b"ISO-10303-21; the jig, edited since\n"
_BINDING = f'\n[build.inputs]\njig = "{_JIG}"\n'


def _finished(outcome: object) -> Replayed:
    assert isinstance(outcome, Replayed) and outcome.finished, outcome
    return outcome


def _blob(project: Restorable, commit: str, path: str) -> bytes | None:
    repo = site_at(project.folder).store.repo
    tree = repo[pygit2.Oid(hex=commit)].peel(pygit2.Commit).tree
    try:
        held = repo[tree[path].id]
    except KeyError:
        return None
    assert isinstance(held, pygit2.Blob)
    return held.data


def _manifest_source(project: Restorable, commit: str) -> dict[str, str]:
    manifest = read_manifest(site_at(project.folder).store.repo, pygit2.Oid(hex=commit), ".")
    assert manifest is not None
    return dict(manifest.source)


def test_restore_does_not_install_an_inherited_git_blob(tmp_path: Path) -> None:
    def commit_notes(folder: Path) -> None:
        (folder / _NOTES).write_bytes(_INHERITED)
        git(folder, "add", _NOTES)
        git(folder, "commit", "-q", "-m", "notes")

    project = build(tmp_path, commit_notes)
    assert _blob(project, project.t, _NOTES) == _INHERITED
    assert _NOTES not in _manifest_source(project, project.t)
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text() + f'\n[source]\nextra = ["{_NOTES}"]\n')
    (project.folder / _NOTES).write_bytes(_USERS)
    inode = (project.folder / _NOTES).stat().st_ino

    _finished(project.restore())

    notes = project.folder / _NOTES
    assert (notes.read_bytes(), notes.stat().st_ino) == (_USERS, inode)
    assert [path for path, _ in restore_slots(project.folder) if path == _NOTES] == []


def test_restore_applies_manifest_source_captured_under_previous_config(tmp_path: Path) -> None:
    def add_jig(folder: Path) -> None:
        config = folder / "benchhand.toml"
        config.write_text(config.read_text() + _BINDING)
        (folder / _JIG).write_bytes(_VJ)

    v = build(tmp_path, add_jig)
    config = v.folder / "benchhand.toml"
    config.write_text(config.read_text().replace(_BINDING, ""))
    t = saved(v.world.save("T, with the jig no longer an input"))
    project = Restorable(v.world, t.version, str(t.version_commit))
    assert _JIG in _manifest_source(project, project.t)
    (project.folder / _JIG).write_bytes(_UJ)
    (project.folder / B).write_bytes(TB)

    _finished(project.restore())

    assert ((project.folder / _JIG).read_bytes(), (project.folder / B).read_bytes()) == (_VJ, EB)
    assert (_JIG, _UJ) in restore_slots(project.folder)
