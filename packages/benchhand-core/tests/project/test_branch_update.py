# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Save step 8 in one process: the branch, the worktree files and the index (design-v8.7 §12; §14 M2.9, WB13a
run 1, WB20 (i) and (iv)) [FI-5, FI-6, C-19, INV-10].

Each test saves a real project in a real repository with ``[git] branch = "always"`` through ``save_version``, and
the concurrent git command or editor runs at a named fault point, so no test depends on timing."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.store.pending_save_schema import Outcome, SkipReason
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import Saved
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.save_outcome import Managed, restore_command
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import atomic
from git_support import git, plain_git

from .save_support import (
    BRACKET,
    H2D_TOML,
    World,
    branched,
    changed_entries,
    codes,
    index_entries,
    locks,
    pending,
    run_git,
    saved,
    tags,
    world,
)

__all__ = ["plain_git"]


def _at(point: str, action: Callable[[], object]) -> AbstractContextManager[None]:
    def hook(name: str) -> None:
        if name == point:
            action()

    return fault_hook(hook)


def _outcome(version: Saved) -> tuple[str, str | None]:
    assert version.disposition is not None
    reason = version.disposition.reason
    return version.disposition.outcome.value, None if reason is None else reason.value


def _child_of_h0(bracket: World, tmp_path: Path) -> tuple[Path, str]:
    """A linked worktree on ``side`` and X, a commit there whose parent is H0."""
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    run_git(linked, "commit", "--allow-empty", "-qm", "x")
    return linked, run_git(linked, "rev-parse", "HEAD").stdout.strip()


def _integrated(bracket: World, version: Saved) -> None:
    """Branch at C, every managed entry C's, no lock and no record left."""
    c = str(version.version_commit)
    assert bracket.git("rev-parse", "refs/heads/main") == c
    entries = index_entries(bracket.root)
    for path, entry in changed_entries(bracket.root, str(version.base), c).items():
        assert entries.get(path) == entry, path
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_branch_moved_by_libgit2_between_the_pin_and_the_cas_gives_branch_moved_and_keeps_that_commit(
    tmp_path: Path,
) -> None:
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    x = bracket.git("commit-tree", "-p", h0, "-m", "x", f"{h0}^{{tree}}")
    script = (
        "import sys, pygit2; repo = pygit2.Repository(sys.argv[1]); "
        "repo.references['refs/heads/main'].set_target(pygit2.Oid(hex=sys.argv[2]))"
    )
    index = (bracket.root / ".git" / "index").read_bytes()
    with _at(
        "published", lambda: subprocess.run([sys.executable, "-c", script, str(bracket.root), x], check=True)
    ):
        version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "branch_moved")
    assert (str(version.base), bracket.git("rev-parse", "refs/heads/main")) == (h0, x)
    assert "git.branch_skipped" in codes(version)
    assert (bracket.root / ".git" / "index").read_bytes() == index


def test_git_update_ref_of_the_checked_out_branch_during_the_hold_fails_with_cannot_lock_ref(
    tmp_path: Path,
) -> None:
    """E8: the save's HEAD.lock refuses an update-ref of the branch HEAD names, in the same worktree."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    x = bracket.git("commit-tree", "-p", h0, "-m", "x", f"{h0}^{{tree}}")
    during: list[subprocess.CompletedProcess[str]] = []
    with _at(
        "checkout.checked", lambda: during.append(run_git(bracket.root, "update-ref", "refs/heads/main", x))
    ):
        version = saved(bracket.save())
    [refused] = during
    assert refused.returncode != 0 and "cannot lock ref" in refused.stderr
    _integrated(bracket, version)


def test_git_add_fails_while_the_save_holds_index_lock(tmp_path: Path) -> None:
    bracket = branched(tmp_path)
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    during: list[subprocess.CompletedProcess[str]] = []
    with _at("§12.index_locked", lambda: during.append(run_git(bracket.root, "add", "spec.md"))):
        saved(bracket.save())
    [refused] = during
    assert refused.returncode != 0 and "index.lock" in refused.stderr
    assert run_git(bracket.root, "add", "spec.md").returncode == 0


def test_the_users_unrelated_staged_file_survives_and_git_status_is_clean_after_a_save(
    tmp_path: Path,
) -> None:
    bracket = branched(tmp_path)
    assert bracket.git("status", "--porcelain") == ""
    version = saved(bracket.save())
    assert _outcome(version) == ("integrated", None)
    assert bracket.git("status", "--porcelain") == ""
    _integrated(bracket, version)
    (bracket.root / "README.txt").write_text("staged by the user\n")
    bracket.git("add", "README.txt")
    staged = index_entries(bracket.root)["README.txt"]
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    again = saved(bracket.save())
    assert _outcome(again) == ("integrated", None)
    assert index_entries(bracket.root)["README.txt"] == staged
    assert bracket.git("status", "--porcelain") == "M  README.txt"
    _integrated(bracket, again)


def test_the_first_save_in_an_unborn_repo_creates_main(tmp_path: Path) -> None:
    folder = tmp_path / "bracket"
    folder.mkdir()
    (folder / "spec.md").write_text("A bracket.\n")
    opened = open_project(
        folder, init=True
    )  # no repository: the open makes one, with [git] branch = "always"
    assert isinstance(opened, Opened) and opened.created_repo
    library = tmp_path / "config" / "benchhand"
    library.mkdir(parents=True)
    (library / "machines.toml").write_bytes(H2D_TOML)
    found = World(folder, folder, library)
    version = saved(found.save())
    assert version.base is None and _outcome(version) == ("integrated", None)
    assert found.git("rev-parse", "refs/heads/main") == str(version.version_commit)
    assert found.git("status", "--porcelain") == ""


def test_a_foreign_index_lock_gives_index_busy_and_is_left_alone(tmp_path: Path) -> None:
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    lock = bracket.root / ".git" / "index.lock"
    with _at("published", lambda: lock.write_bytes(b"another tool\n")):
        version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "index_busy")
    assert lock.read_bytes() == b"another tool\n"
    assert bracket.git("rev-parse", "refs/heads/main") == h0


def test_in_a_linked_worktree_the_locks_are_the_worktrees_own(tmp_path: Path) -> None:
    bracket = branched(tmp_path)
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    git_dir = bracket.root / ".git" / "worktrees" / "linked"
    held: list[dict[str, bool]] = []

    def look() -> None:
        held.append(
            {
                "own": all(
                    (git_dir / name).read_bytes().startswith(b"benchhand ")
                    for name in ("HEAD.lock", "index.lock")
                ),
                "main": any((bracket.root / ".git" / name).exists() for name in ("HEAD.lock", "index.lock")),
            }
        )

    other = World(linked, linked, bracket.library)
    with _at("§12.index_locked", look):
        version = saved(other.save())
    assert held == [{"own": True, "main": False}]
    assert other.git("rev-parse", "refs/heads/side") == str(version.version_commit)
    assert other.git("status", "--porcelain") == ""
    assert not (git_dir / "index.lock").exists() and not (git_dir / "HEAD.lock").exists()


def test_an_editor_edit_to_gitignore_between_capture_and_step_4_gives_worktree_conflict_with_the_edit_kept(
    tmp_path: Path,
) -> None:
    bracket = branched(tmp_path)
    ignore = bracket.folder / ".gitignore"
    with _at("§12.branch", lambda: ignore.write_bytes(b"the editor's\n")):
        version = saved(bracket.save())
    assert version.disposition is not None
    assert (version.disposition.outcome, version.disposition.worktree_conflicts) == (
        Outcome.integrated,
        [".gitignore"],
    )
    assert [(finding.code, finding.path) for finding in version.findings] == [
        ("save.worktree_conflict", ".gitignore")
    ]
    assert ignore.read_bytes() == b"the editor's\n"
    _integrated(bracket, version)
    assert run_git(bracket.root, "status", "--porcelain", ".gitignore").stdout == " M .gitignore\n"


def test_a_staged_file_where_the_save_puts_a_folder_skips_with_index_differs(tmp_path: Path) -> None:
    """C-19: one index can't hold ``lib`` as a file and ``lib/helper.py``."""
    bracket = branched(tmp_path)
    lib = bracket.folder / "lib"
    lib.write_text("a file\n")
    bracket.git("add", "lib")
    staged = index_entries(bracket.root)["lib"]
    lib.unlink()
    lib.mkdir()
    (lib / "helper.py").write_text("y = 2\n")
    h0 = bracket.git("rev-parse", "HEAD")
    version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "index_differs")
    assert "lib/helper.py" in changed_entries(bracket.root, h0, str(version.version_commit))
    assert index_entries(bracket.root)["lib"] == staged
    assert bracket.git("rev-parse", "refs/heads/main") == h0


def test_a_save_stages_a_named_source_file_an_ignore_rule_hides(tmp_path: Path) -> None:
    """INV-10, on M2.3's fixture: every ``part.toml`` is ignored and untracked in H0."""
    lamp = branched(tmp_path, lamp=True)
    (lamp.root / ".gitignore").write_text("parts/*/part.toml\n")
    lamp.git("rm", "-rq", "--cached", "--", ":(glob)parts/*/part.toml")
    lamp.git("add", ".gitignore")
    lamp.git("commit", "-qm", "ignore the part files")
    parts = sorted(path.relative_to(lamp.root).as_posix() for path in lamp.root.glob("parts/*/part.toml"))
    assert parts and lamp.git("ls-files", "--", *parts) == ""
    version = saved(lamp.save())
    assert _outcome(version) == ("integrated", None)
    assert lamp.git("ls-files", "--", *parts).splitlines() == parts
    ignored = sorted(
        str(finding.path) for finding in version.findings if finding.code == "save.source_ignored"
    )
    assert ignored == parts


def test_a_staged_blob_that_equals_cs_still_skips_with_index_differs(tmp_path: Path) -> None:
    """WB13a, run 1: the branch is at H0, so the H0-only test runs, and the index is as it was."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    bracket.git("add", "spec.md")
    index = (bracket.root / ".git" / "index").read_bytes()
    op_id = new_ulid()
    version = saved(bracket.save(op_id=op_id))
    assert _outcome(version) == ("skipped", "index_differs")
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, _outcome(again)) == (True, ("skipped", "index_differs"))


def test_a_branch_moved_from_another_worktree_during_capture_gives_branch_moved(tmp_path: Path) -> None:
    """WB20 (i): C's parent is H0, B keeps X, the reply names H0 as the base, and the index is unchanged."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    linked, x = _child_of_h0(bracket, tmp_path)
    index = (bracket.root / ".git" / "index").read_bytes()
    with _at("capture.started", lambda: run_git(linked, "update-ref", "refs/heads/main", x)):
        version = saved(bracket.save())
    commit = pygit2.Repository(str(bracket.root))[version.version_commit].peel(pygit2.Commit)
    assert [str(parent) for parent in commit.parent_ids] == [h0]
    assert (_outcome(version), str(version.base)) == (("skipped", "branch_moved"), h0)
    assert bracket.git("rev-parse", "refs/heads/main") == x
    assert (bracket.root / ".git" / "index").read_bytes() == index


def test_a_branch_moved_away_and_back_to_h0_during_capture_is_moved_to_c(tmp_path: Path) -> None:
    """WB20 (iv): the compare is by value (E12)."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    linked, x = _child_of_h0(bracket, tmp_path)

    def away_and_back() -> None:
        run_git(linked, "update-ref", "refs/heads/main", x)
        run_git(linked, "update-ref", "refs/heads/main", h0)

    with _at("capture.started", away_and_back):
        version = saved(bracket.save())
    assert (_outcome(version), str(version.base)) == (("integrated", None), h0)
    _integrated(bracket, version)


def test_a_save_during_a_merge_skips_with_in_progress(tmp_path: Path) -> None:
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    (bracket.root / ".git" / "MERGE_HEAD").write_text(f"{h0}\n")
    version = saved(bracket.save())
    assert _outcome(version) == ("skipped", SkipReason.in_progress.value)
    assert bracket.git("rev-parse", "refs/heads/main") == h0


def test_a_managed_path_with_a_text_attribute_skips_with_filtered_path(tmp_path: Path) -> None:
    bracket = branched(tmp_path)
    (bracket.root / ".gitattributes").write_text("*.md text eol=crlf\n")
    bracket.git("add", ".gitattributes")
    bracket.git("commit", "-qm", "attributes")
    h0 = bracket.git("rev-parse", "HEAD")
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "filtered_path")
    assert "git.filtered_path" in codes(version)
    assert bracket.git("rev-parse", "refs/heads/main") == h0


def _moved_spec(bracket: World, tmp_path: Path) -> tuple[Path, str]:
    """A linked worktree on ``side`` and X, a commit there that changes spec.md, a managed path of the save."""
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    (linked / "spec.md").write_text("A bracket, from the other worktree.\n")
    run_git(linked, "commit", "-qam", "x")
    return linked, run_git(linked, "rev-parse", "HEAD").stdout.strip()


@pytest.mark.parametrize("point", ["§12.branch", "§12.files"])
def test_a_branch_moved_from_another_worktree_after_the_cas_gives_checkout_not_updated(
    tmp_path: Path, point: str
) -> None:
    """P1: B moves from C to X after step 3; the index isn't installed, B keeps X, and no reply says integrated."""
    bracket = branched(tmp_path)
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    linked, x = _moved_spec(bracket, tmp_path)
    index = (bracket.root / ".git" / "index").read_bytes()
    op_id = new_ulid()
    with _at(point, lambda: run_git(linked, "update-ref", "refs/heads/main", x)):
        version = saved(bracket.save(op_id=op_id))
    assert _outcome(version) == ("checkout_not_updated", "branch_moved")
    assert bracket.git("rev-parse", "refs/heads/main") == x
    assert (bracket.root / ".git" / "index").read_bytes() == index
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, _outcome(again)) == (True, ("checkout_not_updated", "branch_moved"))
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    assert not (bracket.root / ".git" / "refs" / "heads" / "main.lock").exists()


def test_a_branch_checked_out_in_another_worktree_keeps_the_save_tag_only(tmp_path: Path) -> None:
    """P1: git worktree add --force puts main in a second worktree; moving it would stage reversions of C there."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    other = tmp_path / "other"
    bracket.git("worktree", "add", "-q", "--force", str(other), "main")
    other_index = bracket.root / ".git" / "worktrees" / "other" / "index"
    assert run_git(other, "status", "--porcelain").stdout == ""
    before = other_index.read_bytes()
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "branch_checked_out")
    assert version.disposition is not None and version.disposition.checked_out_in == str(other)
    [finding] = [finding for finding in version.findings if finding.code == "git.branch_skipped"]
    assert finding.subject == "branch_checked_out"
    assert tags(bracket.root) == [version.tag]
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert run_git(other, "status", "--porcelain").stdout == ""
    assert other_index.read_bytes() == before


def test_an_intent_to_add_entry_with_h0s_blob_skips_with_index_differs(tmp_path: Path) -> None:
    """P1: ``git add -N`` of a tracked empty ``.gitignore`` has H0's blob and mode but not H0's meaning."""
    bracket = branched(tmp_path)
    ignore = bracket.folder / ".gitignore"
    ignore.write_bytes(b"")
    bracket.git("add", ".gitignore")
    bracket.git("commit", "-qm", "an empty ignore file")
    h0 = bracket.git("rev-parse", "HEAD")
    bracket.git("rm", "-q", "--cached", ".gitignore")
    bracket.git("add", "-N", ".gitignore")
    assert index_entries(bracket.root)[".gitignore"] == (
        bracket.git("rev-parse", f"{h0}:.gitignore"),
        0o100644,
    )
    index = (bracket.root / ".git" / "index").read_bytes()
    version = saved(bracket.save())
    assert ".gitignore" in changed_entries(bracket.root, h0, str(version.version_commit))
    assert _outcome(version) == ("skipped", "index_differs")
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index


def test_an_open_of_another_project_in_the_worktree_keeps_the_saves_index_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: A's open passes its index.lock check just before B's save takes index.lock, then sweeps copies while B
    is between writing its copy and syncing it; A sweeps only its own project's copies."""
    a = world(tmp_path, subfolder="hw/a")
    folder = a.root / "hw" / "b"
    for path, text in BRACKET.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    assert isinstance(open_project(folder, init=True, adopt_repository=True), Opened)
    config = folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "b"\nbranch = "always"\n')
    a.git("add", "-A")
    a.git("commit", "-qm", "b")
    b = World(a.root, folder, a.library)
    lock = a.root / ".git" / "index.lock"
    aside = tmp_path / "index.lock.aside"
    write = pygit2.Index.write
    opened: list[Opened] = []

    def write_then_open_a(index: pygit2.Index) -> None:
        write(index)
        if not opened:  # A's index.lock check ran before B took the lock: A sees none
            lock.rename(aside)
            opened.append(a.open())
            aside.rename(lock)

    monkeypatch.setattr(pygit2.Index, "write", write_then_open_a)
    version = saved(b.save())
    assert len(opened) == 1
    assert _outcome(version) == ("integrated", None)
    assert a.git("rev-parse", "refs/heads/main") == str(version.version_commit)
    assert (locks(a.root), pending(a.root)) == ([], [])


def test_a_submodule_in_the_generated_folder_keeps_the_save_tag_only(tmp_path: Path) -> None:
    """P1: a gitlink under ``.benchhand/version/`` whose commit the superproject doesn't hold is no blob a plan
    can write: the save skips before the branch moves, and an open after it finds nothing to finish."""
    bracket = branched(tmp_path)
    vendor = bracket.folder / ".benchhand" / "version" / "vendor"
    vendor.mkdir(parents=True)
    git(vendor, "init", "-q", "-b", "main")
    (vendor / "lib.txt").write_text("vendored\n")
    git(vendor, "add", "-A")
    git(vendor, "commit", "-qm", "vendor")
    link = git(vendor, "rev-parse", "HEAD")
    bracket.git("update-index", "--add", "--cacheinfo", f"160000,{link},.benchhand/version/vendor")
    bracket.git("commit", "-qm", "a submodule")
    assert run_git(bracket.root, "cat-file", "-e", link).returncode != 0
    h0 = bracket.git("rev-parse", "HEAD")
    index = (bracket.root / ".git" / "index").read_bytes()
    (bracket.folder / "spec.md").write_text("A bracket, revised.\n")
    version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "submodule")
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert index_entries(bracket.root)[".benchhand/version/vendor"] == (link, 0o160000)
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    bracket.open()
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


@pytest.mark.parametrize(("subfolder", "more"), [(None, 0), ("hw/a", 0), (None, 25)])
def test_the_restore_action_of_a_lost_index_lock_unstages_only_the_paths_it_names(
    tmp_path: Path, subfolder: str | None, more: int
) -> None:
    """P1: a managed ``lib/helper one.py`` beside an unrelated staged ``lib/helper``; the action, run from the
    project folder, gives every managed path C's entry and leaves ``lib/helper`` staged, with ``more`` managed
    files too, past the paths the message names."""
    bracket = branched(tmp_path, subfolder=subfolder)
    prefix = "" if subfolder is None else f"{subfolder}/"
    (bracket.folder / "lib").mkdir()
    (bracket.folder / "lib" / "helper").write_text("the helper\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "a helper")
    staged = str(pygit2.Repository(str(bracket.root)).create_blob(b"staged by the user\n"))
    bracket.git("update-index", "--cacheinfo", f"100644,{staged},{prefix}lib/helper")
    (bracket.folder / "lib" / "helper one.py").write_text("x = 1\n")
    for number in range(more):
        (bracket.folder / "lib" / f"more {number}.py").write_text(f"y = {number}\n")
    lock = bracket.root / ".git" / "index.lock"
    with _at("§12.files", lock.unlink):
        version = saved(bracket.save())
    assert _outcome(version) == ("checkout_not_updated", "index_lock_lost")
    [finding] = [finding for finding in version.findings if finding.code == "save.checkout_not_updated"]
    assert finding.action is not None
    ran = subprocess.run(
        finding.action, shell=True, cwd=bracket.folder, capture_output=True, text=True, check=False
    )
    assert ran.returncode == 0, ran.stderr
    entries = index_entries(bracket.root)
    c = str(version.version_commit)
    assert entries[f"{prefix}lib/helper"] == (staged, 0o100644)
    for path, entry in changed_entries(bracket.root, str(version.base), c).items():
        assert entries.get(path) == entry, path


def test_a_restore_command_past_what_one_shell_argument_takes_is_not_offered(tmp_path: Path) -> None:
    """A command naming every managed path exactly can outgrow what ``sh -c`` takes in one argument; past that,
    no action is offered, rather than one that names only some of the paths."""
    repo = pygit2.init_repository(str(tmp_path / "repo"))
    blob = repo.create_blob(b"x = 1\n")
    few = Managed({}, {"lib/a.py": (blob, 0o100644)})
    many = Managed({}, {f"lib/{'x' * 200}-{number}.py": (blob, 0o100644) for number in range(400)})
    assert restore_command(repo, str(blob), few) is not None
    assert restore_command(repo, str(blob), many) is None


def test_a_generated_folder_swapped_for_a_link_before_the_install_writes_nothing_outside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: ``.benchhand/version/`` is checked, then swapped for a link to a sibling folder before the goal is
    published; nothing is created or replaced in the sibling, and the save names the path as kept."""
    bracket = branched(tmp_path)
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (sibling / "manifest.json").write_bytes(b"keep\n")
    version_dir = bracket.folder / ".benchhand" / "version"
    real = atomic.secrets.token_hex
    swapped: list[bool] = []

    def swap_then_name(size: int) -> str:
        if not swapped and version_dir.is_dir() and not version_dir.is_symlink():
            swapped.append(True)
            version_dir.rename(version_dir.with_name("version-moved"))
            version_dir.symlink_to(sibling, target_is_directory=True)
        return real(size)

    monkeypatch.setattr(atomic.secrets, "token_hex", swap_then_name)
    version = saved(bracket.save())
    assert swapped == [True]
    assert sorted(path.name for path in sibling.iterdir()) == ["manifest.json"]
    assert (sibling / "manifest.json").read_bytes() == b"keep\n"
    assert version.disposition is not None and version.disposition.worktree_conflicts
    assert all(path.startswith(".benchhand/version/") for path in version.disposition.worktree_conflicts)
    assert "save.worktree_conflict" in codes(version)


def test_an_index_that_is_a_fifo_skips_with_index_differs_without_blocking(tmp_path: Path) -> None:
    """P2: step 2 opens the index without blocking and reads only a regular file."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    index = bracket.root / ".git" / "index"
    aside = tmp_path / "index.aside"

    def fifo() -> None:
        index.rename(aside)
        os.mkfifo(index)

    with _at("§12.index_locked", fifo):
        version = saved(bracket.save())
    assert _outcome(version) == ("skipped", "index_differs")
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
