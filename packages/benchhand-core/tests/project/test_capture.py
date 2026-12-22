# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Capture and explicit drafts on real git (design-v8.7 §§1, 3, 5 Capture and Draft; M2.3, bead bhn-gp6tx.4).

Each case copies M1.5's lamp project into a fresh repository, opens it, and takes a draft through
:func:`~benchhand_core.project.drafts.take_draft`. The draft is read back from git: its ref under
``<P>/drafts/<wt>/``, its parents and its tree."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project import capture
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened, open_project
from git_support import git, lamp, plain_git, refs

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")


def _opened(folder: Path) -> Opened:
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    return opened


def _small(folder: Path) -> Path:
    """A project of three files: few blobs, since each blob written is synced to disk."""
    (folder / "parts" / "P-1").mkdir(parents=True)
    (folder / "spec.md").write_text("# A bracket\n")
    (folder / "parts" / "P-1" / "part.toml").write_text('name = "bracket"\n')
    (folder / "parts" / "P-1" / "model.py").write_text("result = None\n")
    return folder


def _born(tmp_path: Path, gitignore: str | None = None, *, whole_lamp: bool = False) -> Path:
    """A project at the root of a repository with one commit, and the repository's root ``.gitignore``: the lamp,
    or :func:`_small`."""
    folder = lamp(tmp_path / "lamp") if whole_lamp else _small(tmp_path / "lamp")
    git(folder, "init", "-q", "-b", "main")
    if gitignore is not None:
        (folder / ".gitignore").write_text(gitignore)
    git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def _drafted(opened: Opened) -> Drafted:
    drafted = take_draft(opened)
    assert isinstance(drafted, Drafted), drafted
    return drafted


def _commit(folder: Path, oid: pygit2.Oid | None) -> pygit2.Commit:
    assert oid is not None
    commit = pygit2.Repository(str(folder))[oid]
    assert isinstance(commit, pygit2.Commit)
    return commit


def _files(commit: pygit2.Commit) -> dict[str, bytes]:
    files: dict[str, bytes] = {}

    def walk(tree: pygit2.Tree, base: str) -> None:
        for entry in tree:
            if isinstance(entry, pygit2.Tree):
                walk(entry, f"{base}{entry.name}/")
            else:
                assert isinstance(entry, pygit2.Blob)
                files[f"{base}{entry.name}"] = entry.data

    walk(commit.tree, "")
    return files


def _draft_refs(folder: Path, opened: Opened) -> list[str]:
    prefix = f"refs/benchhand/{opened.project_id}/drafts/"
    return [line for line in refs(folder) if line.startswith(prefix)]


def test_a_draft_holds_the_source_under_its_worktree_s_name_and_moves_head_to_it(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "helper.py").write_text("y = 2\n")
    (folder / "lib" / "helper.py~").write_text("y = 1\n")  # an editor's backup, never source
    (folder / "notes.txt").write_text("not source\n")
    opened = _opened(folder)

    drafted = _drafted(opened)

    draft = _commit(folder, drafted.draft)
    assert sorted(_files(draft)) == [
        "benchhand.toml",
        "lib/helper.py",
        "parts/P-1/model.py",
        "parts/P-1/part.toml",
        "spec.md",
    ]
    assert [line.split()[0].rsplit("/", 1)[0] for line in _draft_refs(folder, opened)] == [
        f"refs/benchhand/{opened.project_id}/drafts/main"
    ]
    head = f"refs/benchhand/{opened.project_id}/wt/{opened.worktree_id}/head"
    assert git(folder, "rev-parse", head) == str(draft.id)
    assert draft.parent_ids == [pygit2.Repository(str(folder)).head.target]


def test_invalid_toml_is_drafted_as_it_is(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    (folder / "parts" / "P-1" / "part.toml").write_bytes(b"pn = [unclosed\n")

    drafted = _drafted(opened)

    assert _files(_commit(folder, drafted.draft))["parts/P-1/part.toml"] == b"pn = [unclosed\n"


def test_a_draft_in_an_unborn_repository_has_no_parent(tmp_path: Path) -> None:
    folder = _small(tmp_path / "lamp")
    opened = _opened(folder)  # no repository: open makes one, with main unborn
    assert opened.created_repo

    draft = _commit(folder, _drafted(opened).draft)

    assert draft.parent_ids == []
    assert git(folder, "for-each-ref", "refs/heads") == ""  # main stays unborn


def _rewritten_on_read(monkeypatch: pytest.MonkeyPatch, path: Path, times: int) -> None:
    """Append a byte to ``path`` after each of its first ``times`` reads, as a program still writing it would."""
    read = capture._blob_of  # noqa: SLF001 - the read whose stat the capture checks
    seen = {"reads": 0}

    def rewriting(repo: pygit2.Repository, full: Path) -> pygit2.Oid:
        oid = read(repo, full)
        if full == path and seen["reads"] < times:
            seen["reads"] += 1
            with full.open("ab") as file:
                file.write(b"#")
        return oid

    monkeypatch.setattr(capture, "_blob_of", rewriting)


def test_a_file_that_changes_on_every_read_gives_files_changing_and_no_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    before = refs(folder)
    _rewritten_on_read(monkeypatch, folder / "spec.md", times=1 + capture.RESTAGES)

    refused = take_draft(opened)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("save.files_changing", "spec.md")
    assert refs(folder) == before


def test_a_file_that_changes_once_is_read_again_and_drafted_with_its_last_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    spec = folder / "spec.md"
    _rewritten_on_read(monkeypatch, spec, times=1)

    drafted = _drafted(opened)

    assert _files(_commit(folder, drafted.draft))["spec.md"] == spec.read_bytes()


def test_capture_keeps_a_named_source_file_an_ignore_rule_hides(tmp_path: Path) -> None:
    folder = _born(tmp_path, gitignore="parts/*/part.toml\n", whole_lamp=True)
    opened = _opened(folder)

    drafted = _drafted(opened)

    files = _files(_commit(folder, drafted.draft))
    for pn in PARTS:
        assert files[f"parts/{pn}/part.toml"] == (folder / "parts" / pn / "part.toml").read_bytes()
    assert [(finding.code, finding.path) for finding in drafted.findings] == [
        ("save.source_ignored", f"parts/{pn}/part.toml") for pn in PARTS
    ]


def test_capture_leaves_out_a_glob_match_an_ignore_rule_hides(tmp_path: Path) -> None:
    folder = _born(tmp_path, gitignore="__pycache__/\nlib/scratch.py\n")
    (folder / "lib" / "__pycache__").mkdir(parents=True)
    (folder / "lib" / "__pycache__" / "x.pyc").write_bytes(b"\x00")
    (folder / "lib" / "scratch.py").write_text("x = 1\n")
    (folder / "lib" / "helper.py").write_text("y = 2\n")
    opened = _opened(folder)

    drafted = _drafted(opened)

    files = _files(_commit(folder, drafted.draft))
    assert [path for path in files if path.startswith("lib/")] == ["lib/helper.py"]
    assert drafted.findings == ()


def test_a_second_draft_with_nothing_changed_is_skipped_and_head_stays(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    first = _drafted(opened)

    second = _drafted(opened)

    assert (second.draft, second.head) == (None, first.draft)
    assert len(_draft_refs(folder, opened)) == 1


def test_the_path_set_is_the_union_of_head_s_config_and_the_current_one(tmp_path: Path) -> None:
    """A file only H's ``[source] extra`` names is still captured once the glob is gone from the config, and a
    file of H's tree that was deleted since leaves the next draft."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"
    settings = config.read_text()
    config.write_text(f'{settings}\n[source]\nextra = ["jigs/**"]\n')
    (folder / "jigs").mkdir()
    (folder / "jigs" / "clamp.step").write_text("ISO-10303-21;\n")
    first = _commit(folder, _drafted(opened).draft)
    assert "jigs/clamp.step" in _files(first)
    config.write_text(settings)
    (folder / "parts" / "P-1" / "model.py").unlink()

    files = _files(_commit(folder, _drafted(opened).draft))

    assert files["jigs/clamp.step"] == b"ISO-10303-21;\n"
    assert "parts/P-1/model.py" not in files


def test_a_project_in_a_subfolder_is_drafted_at_its_path_in_the_worktree(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    folder = _small(root / "lamp")
    opened = open_project(folder, init=True, adopt_repository=True)
    assert isinstance(opened, Opened), opened

    files = _files(_commit(root, _drafted(opened).draft))

    assert sorted(files) == [
        "lamp/benchhand.toml",
        "lamp/parts/P-1/model.py",
        "lamp/parts/P-1/part.toml",
        "lamp/spec.md",
    ]


def test_a_linked_worktree_s_drafts_are_under_its_own_name(tmp_path: Path) -> None:
    main = _born(tmp_path)
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "lamp")
    linked = tmp_path / "side"
    git(main, "worktree", "add", "-q", "--detach", str(linked))
    opened = _opened(linked)

    _drafted(opened)

    assert [line.split()[0].rsplit("/", 1)[0] for line in _draft_refs(main, opened)] == [
        f"refs/benchhand/{opened.project_id}/drafts/side"
    ]
