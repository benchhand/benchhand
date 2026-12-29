# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Capture and explicit drafts on real git (design-v8.7 §§1, 3, 5 Capture and Draft; M2.3, bead bhn-gp6tx.4).

Each case copies M1.5's lamp project into a fresh repository, opens it, and takes a draft through
:func:`~benchhand_core.project.drafts.take_draft`. The draft is read back from git: its ref under
``<P>/drafts/<wtid>/``, its parents and its tree."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project import capture, source_read
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.read import TOML_CAP_BYTES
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


def test_a_draft_holds_the_source_under_its_worktree_s_id_and_moves_head_to_it(tmp_path: Path) -> None:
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
        "flow.toml",
        "lib/helper.py",
        "parts/P-1/model.py",
        "parts/P-1/part.toml",
        "spec.md",
    ]
    assert [line.split()[0].rsplit("/", 1)[0] for line in _draft_refs(folder, opened)] == [
        f"refs/benchhand/{opened.project_id}/drafts/{opened.worktree_id}"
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


def _rewritten_on_read(monkeypatch: pytest.MonkeyPatch, path: str, times: int) -> None:
    """Append a byte to the project file ``path`` after each of its first ``times`` reads, as a program still
    writing it would."""
    read = capture._read_source  # noqa: SLF001 - the read of each staged path
    seen = {"reads": 0}

    def rewriting(root: int, relative: str) -> source_read.Entry | None:
        entry = read(root, relative)
        if relative == path and seen["reads"] < times:
            seen["reads"] += 1
            with open(path, "ab", opener=lambda name, flags: os.open(name, flags, dir_fd=root)) as file:
                file.write(b"#")
        return entry

    monkeypatch.setattr(capture, "_read_source", rewriting)


def test_a_file_that_changes_on_every_read_gives_files_changing_and_no_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    before = refs(folder)
    _rewritten_on_read(monkeypatch, "spec.md", times=1 + capture.RESTAGES)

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
    _rewritten_on_read(monkeypatch, "spec.md", times=1)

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
    file of H's tree that was deleted since leaves the next draft. Once no config names that file and it is
    deleted, the draft that carried it isn't taken for an unchanged one: the whole trees differ."""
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
    (folder / "jigs" / "clamp.step").unlink()

    third = _drafted(opened)

    assert "jigs/clamp.step" not in _files(_commit(folder, third.draft))
    assert third.head == third.draft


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
        "lamp/flow.toml",
        "lamp/parts/P-1/model.py",
        "lamp/parts/P-1/part.toml",
        "lamp/spec.md",
    ]


def test_a_linked_worktree_s_drafts_are_under_its_own_id(tmp_path: Path) -> None:
    main = _born(tmp_path)
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "lamp")
    linked = tmp_path / "side"
    git(main, "worktree", "add", "-q", "--detach", str(linked))
    opened = _opened(linked)

    _drafted(opened)

    assert [line.split()[0].rsplit("/", 1)[0] for line in _draft_refs(main, opened)] == [
        f"refs/benchhand/{opened.project_id}/drafts/{opened.worktree_id}"
    ]


def _rewritten_before(monkeypatch: pytest.MonkeyPatch, path: str, edit: Callable[[], None]) -> None:
    """Run ``edit`` once, right before the first read of the project file ``path``."""
    read = capture._read_source  # noqa: SLF001 - the read of each staged path
    pending = [edit]

    def editing(root: int, relative: str) -> source_read.Entry | None:
        if relative == path and pending:
            pending.pop()()
        return read(root, relative)

    monkeypatch.setattr(capture, "_read_source", editing)


def _rewritten_after(monkeypatch: pytest.MonkeyPatch, path: str, edit: Callable[[], None]) -> None:
    """Run ``edit`` once, right after the first read of the project file ``path``."""
    read = capture._read_source  # noqa: SLF001 - the read of each staged path
    pending = [edit]

    def editing(root: int, relative: str) -> source_read.Entry | None:
        entry = read(root, relative)
        if relative == path and pending:
            pending.pop()()
        return entry

    monkeypatch.setattr(capture, "_read_source", editing)


def test_an_editor_save_between_two_reads_is_drafted_as_files_that_coexisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor saves ``model.py``, already read, and ``spec.md``, not yet read: the draft holds both new files,
    never the old model with the new brief."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    model, spec = folder / "parts" / "P-1" / "model.py", folder / "spec.md"

    def save_both() -> None:
        model.write_text("result = 2\n")
        spec.write_text("# A wider bracket\n")

    _rewritten_before(monkeypatch, "spec.md", save_both)

    files = _files(_commit(folder, _drafted(opened).draft))

    assert (files["parts/P-1/model.py"], files["spec.md"]) == (model.read_bytes(), spec.read_bytes())


def test_a_config_edit_during_capture_never_drafts_an_input_without_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``benchhand.toml`` gains a ``[build.inputs]`` file right after it is read: the draft holds the config and the
    file it names, both as they are on disk."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"

    def add_input() -> None:
        (folder / "fonts").mkdir()
        (folder / "fonts" / "plate.ttf").write_bytes(b"\x00\x01")
        config.write_text(f'{config.read_text()}\n[build.inputs]\nfont = "fonts/plate.ttf"\n')

    _rewritten_after(monkeypatch, "benchhand.toml", add_input)

    files = _files(_commit(folder, _drafted(opened).draft))

    assert (files["benchhand.toml"], files.get("fonts/plate.ttf")) == (config.read_bytes(), b"\x00\x01")


def test_a_folder_swapped_for_a_link_to_another_project_is_refused(tmp_path: Path) -> None:
    """``parts/`` becomes a link to a sibling project's: the paths the last draft holds below it aren't read
    through the link, so the sibling's files never pass for this project's."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    _drafted(opened)
    sibling = _small(tmp_path / "sibling")
    (sibling / "parts" / "P-1" / "model.py").write_text("result = 'the sibling'\n")
    shutil.rmtree(folder / "parts")
    (folder / "parts").symlink_to(sibling / "parts", target_is_directory=True)
    before = refs(folder)

    refused = take_draft(opened)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("record.path_refused", "parts")
    assert refs(folder) == before


def test_a_linked_config_is_drafted_as_its_link_and_adds_no_source(tmp_path: Path) -> None:
    """A ``benchhand.toml`` that is a link is staged as git keeps a link, and the rules come from those staged
    bytes, so the ``[source] extra`` of the file it points to adds nothing."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"
    elsewhere = tmp_path / "elsewhere.toml"
    elsewhere.write_text(f'{config.read_text()}\n[source]\nextra = ["jigs/**"]\n')
    config.unlink()
    config.symlink_to(elsewhere)
    (folder / "jigs").mkdir()
    (folder / "jigs" / "clamp.step").write_text("ISO-10303-21;\n")

    draft = _commit(folder, _drafted(opened).draft)

    assert draft.tree["benchhand.toml"].filemode == pygit2.enums.FileMode.LINK
    assert "jigs/clamp.step" not in _files(draft)


def _case_insensitive(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """Make each read open a name as a case-insensitive volume would: a missing name opens the one listed beside it
    that differs only in case."""
    read = capture._read_source  # noqa: SLF001 - the read of each staged path

    def folding(root: int, relative: str) -> source_read.Entry | None:
        entry = read(root, relative)
        place = folder / relative
        if entry is not None or not place.parent.is_dir():
            return entry
        same = [other for other in place.parent.iterdir() if other.name.casefold() == place.name.casefold()]
        return read(root, same[0].relative_to(folder).as_posix()) if same else None

    monkeypatch.setattr(capture, "_read_source", folding)


def test_a_case_only_rename_keeps_the_spelling_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``lib/Helper.py`` renamed to ``lib/helper.py`` on a case-insensitive volume: the old spelling, which H holds
    and which the volume would still open, is absent, not a second copy of the file."""
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "Helper.py").write_text("y = 2\n")
    opened = _opened(folder)
    _drafted(opened)
    (folder / "lib" / "Helper.py").rename(folder / "lib" / "helper.py")
    if not (folder / "lib" / "Helper.py").exists():  # a case-sensitive volume: simulate the other kind
        _case_insensitive(monkeypatch, folder)

    files = _files(_commit(folder, _drafted(opened).draft))

    assert {path: data for path, data in files.items() if path.startswith("lib/")} == {
        "lib/helper.py": b"y = 2\n"
    }


def test_a_config_spelt_in_capitals_is_drafted_once_under_the_spelling_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``benchhand.toml`` renamed to ``BENCHHAND.toml`` on a case-insensitive volume, with ``*.toml`` a source glob: the
    lookup of the lowercase name that succeeds is no second entry beside the one the folder lists."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"
    config.write_text(f'{config.read_text()}\n[source]\nextra = ["*.toml"]\n')
    _drafted(opened)  # H holds the config, and with it the glob
    config.rename(folder / "BENCHHAND.toml")
    if (folder / "benchhand.toml").exists():  # a case-insensitive volume: the lookup is the volume's own
        assert "benchhand.toml" not in os.listdir(folder)
    else:  # a case-sensitive volume: simulate the other kind
        _case_insensitive(monkeypatch, folder)

    files = _files(_commit(folder, _drafted(opened).draft))

    assert sorted(path for path in files if path.casefold() == "benchhand.toml") == ["BENCHHAND.toml"]


def test_a_link_is_drafted_as_its_text_whatever_it_points_to(tmp_path: Path) -> None:
    """A link to a file, to a folder and to nothing is mode 120000 with its text, and a dangling link stays one when
    its target becomes a folder, without the link changing."""
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "real.py").write_text("y = 2\n")
    (folder / "shared").mkdir()
    (folder / "lib" / "to_file").symlink_to("real.py")
    (folder / "lib" / "to_folder").symlink_to("../shared")
    (folder / "lib" / "dangling").symlink_to("../later")
    opened = _opened(folder)

    first = _commit(folder, _drafted(opened).draft)
    (folder / "later").mkdir()  # the dangling link's target appears, the link untouched
    (folder / "later" / "x.py").write_text("z = 1\n")
    (folder / "spec.md").write_text("# A wider bracket\n")  # so the second draft isn't skipped
    second = _commit(folder, _drafted(opened).draft)

    for draft in (first, second):
        links = {
            name: (entry.filemode, entry.data)
            for name, entry in (
                (name, draft.tree[f"lib/{name}"]) for name in ("to_file", "to_folder", "dangling")
            )
            if isinstance(entry, pygit2.Blob)
        }
        assert links == {
            "to_file": (pygit2.enums.FileMode.LINK, b"real.py"),
            "to_folder": (pygit2.enums.FileMode.LINK, b"../shared"),
            "dangling": (pygit2.enums.FileMode.LINK, b"../later"),
        }
    assert not any(path.startswith(("shared/", "later/", "lib/to_folder/")) for path in _files(second))


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches a folder whatever its mode")
def test_a_folder_that_can_t_be_read_stops_the_capture_instead_of_dropping_its_files(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "helper.py").write_text("y = 2\n")
    opened = _opened(folder)
    _drafted(opened)
    before = refs(folder)
    (folder / "lib").chmod(0)
    try:
        refused = take_draft(opened)
    finally:
        (folder / "lib").chmod(0o755)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("record.unreadable", "lib")
    assert refs(folder) == before


def test_a_new_ignore_rule_leaves_a_drafted_glob_match_out_of_the_next_draft(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "scratch.py").write_text("x = 1\n")
    opened = _opened(folder)
    assert "lib/scratch.py" in _files(_commit(folder, _drafted(opened).draft))
    (folder / ".gitignore").write_text("lib/scratch.py\n")

    files = _files(_commit(folder, _drafted(opened).draft))

    assert "lib/scratch.py" not in files


@pytest.mark.parametrize(
    ("path", "size"),
    [("parts/P-1/part.toml", TOML_CAP_BYTES + 1), ("parts/P-1/body.step", 1025)],
    ids=["project-file", "binary-source"],
)
def test_a_source_file_past_its_cap_stops_the_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, size: int
) -> None:
    """A project file a loader reads is capped at ``TOML_CAP_BYTES``; other source, such as a STEP model, at
    ``SOURCE_CAP_BYTES``, lowered here to 1 KiB."""
    monkeypatch.setattr(capture, "SOURCE_CAP_BYTES", 1024)
    folder = _born(tmp_path)
    opened = _opened(folder)
    before = refs(folder)
    (folder / path).write_bytes(b"#" * size)

    refused = take_draft(opened)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("record.too_large", path)
    assert refs(folder) == before


# --- the live project's files, read for a diff (bead bhn-gp6tx.20) -----------------------------------------------


def _loose_objects(folder: Path) -> str:
    return git(folder, "count-objects", "-v")


def test_project_files_are_the_project_files_alone_read_without_writing_an_object(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    (folder / "lib").mkdir()
    (folder / "lib" / "helper.py").write_text("y = 2\n")
    opened = _opened(folder)
    before = _loose_objects(folder)

    read = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(read, capture.ProjectFiles)
    assert sorted(read.files) == ["benchhand.toml", "flow.toml", "parts/P-1/part.toml"]
    assert read.files["parts/P-1/part.toml"] == b'name = "bracket"\n'
    assert _loose_objects(folder) == before


def test_a_project_file_past_its_cap_is_record_too_large_and_nothing_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    monkeypatch.setattr(capture, "TOML_CAP_BYTES", 10)

    found = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(found, Finding)
    assert (found.code, found.subject) == ("record.too_large", "source")


def test_project_files_together_past_their_cap_are_record_too_large_and_nothing_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap is on every project file read together, and a total at the cap is still read."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    repo = pygit2.Repository(str(folder))
    whole = capture.project_files(repo, opened.folder, ".")
    assert isinstance(whole, capture.ProjectFiles)
    total = sum(len(data) for data in whole.files.values())
    before = refs(folder)

    monkeypatch.setattr(capture, "PROJECT_FILES_CAP", total)
    at_the_cap = capture.project_files(repo, opened.folder, ".")
    monkeypatch.setattr(capture, "PROJECT_FILES_CAP", total - 1)
    past_the_cap = capture.project_files(repo, opened.folder, ".")

    assert isinstance(at_the_cap, capture.ProjectFiles) and at_the_cap.files == whole.files
    assert isinstance(past_the_cap, Finding)
    assert (past_the_cap.code, past_the_cap.path, past_the_cap.subject) == ("record.too_large", ".", "source")
    assert refs(folder) == before  # a read writes nothing


def test_a_folder_of_project_files_that_is_a_link_is_refused_never_taken_for_deleted(tmp_path: Path) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    (folder / "parts").rename(folder / "elsewhere")
    (folder / "parts").symlink_to("elsewhere")

    found = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(found, Finding)
    assert (found.code, found.path) == ("record.path_refused", "parts")


@pytest.mark.parametrize("target", ["missing", "spec.md"], ids=["dangling", "to-a-file"])
def test_a_folder_of_the_last_draft_swapped_for_a_link_to_no_folder_is_refused_never_deleted(
    tmp_path: Path, target: str
) -> None:
    """``parts/`` becomes a link to nothing, or to a file: the paths the last draft holds below it are refused, as
    for a link to a folder, never recorded as absent, so no capture drops every part (bhn-gp6tx.20 fix 1)."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    _drafted(opened)
    (folder / "spec.md").write_text("A lamp.\n")
    (folder / "parts").rename(folder / "elsewhere")
    (folder / "parts").symlink_to(target)
    before = refs(folder)

    refused = take_draft(opened)

    assert isinstance(refused, Finding)
    assert (refused.code, refused.path) == ("record.path_refused", "parts")
    assert refs(folder) == before


@pytest.mark.parametrize("target", ["missing", "spec.md"], ids=["dangling", "to-a-file"])
def test_a_folder_of_project_files_that_is_a_link_to_no_folder_is_refused_by_the_live_read(
    tmp_path: Path, target: str
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    (folder / "spec.md").write_text("A lamp.\n")
    (folder / "parts").rename(folder / "elsewhere")
    (folder / "parts").symlink_to(target)

    found = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(found, Finding)
    assert (found.code, found.path) == ("record.path_refused", "parts")


def test_a_project_file_a_source_glob_adds_is_read_under_its_loaders_cap(tmp_path: Path) -> None:
    """``decisions/custom.md``, source through ``[source] extra``, is a file the decision loader reads, so the live
    read stops at the TOML cap, never reading up to the cap of other source first (bhn-gp6tx.20 fix 1)."""
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"
    config.write_text(f'{config.read_text()}\n[source]\nextra = ["decisions/custom.md"]\n')
    (folder / "decisions").mkdir()
    (folder / "decisions" / "custom.md").write_bytes(b"#" * (TOML_CAP_BYTES + 1))

    found = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(found, Finding)
    assert (found.code, found.path) == ("record.too_large", "decisions/custom.md")


def test_the_live_read_holds_each_build_input_it_finds_and_names_the_links_without_keeping_their_bytes(
    tmp_path: Path,
) -> None:
    folder = _born(tmp_path)
    opened = _opened(folder)
    config = folder / "benchhand.toml"
    config.write_text(
        f'{config.read_text()}\n[build.inputs]\nfont = "fonts/plate.ttf"\nlogo = "fonts/logo.svg"\n'
    )
    (folder / "fonts").mkdir()
    (folder / "fonts" / "plate.ttf").write_bytes(b"\x00\x01")
    (folder / "fonts" / "logo.svg").symlink_to("plate.ttf")

    read = capture.project_files(pygit2.Repository(str(folder)), opened.folder, ".")

    assert isinstance(read, capture.ProjectFiles)
    assert (read.held >= {"fonts/plate.ttf", "fonts/logo.svg"}, read.links) == (
        True,
        frozenset({"fonts/logo.svg"}),
    )
    assert "fonts/plate.ttf" not in read.files
