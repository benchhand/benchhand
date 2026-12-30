# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Open and init a project folder on real git (design-v8.7 §§1, 3, 5 Open; M1.6, bead bhn-yxm1r.6).

Each case builds its repository with git itself: ``git init``, ``git worktree add``, and ``--ref-format=reftable``.
A refusal is checked by its finding, and by a snapshot of every file and ref under the test's folder, the git dir
included, taken before and after: a refused open writes nothing."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import threading
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_core.flow.lists import shipped_lists
from benchhand_core.project import open as opening
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, Refused, inspect_project, open_project
from benchhand_core.project.store import new_ulid
from benchhand_core.storage.lock import hold_folder_lock, hold_store_lock
from git_support import git, lamp, plain_git, refs, repository, snapshot

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def _opened(result: Opened | Refused) -> Opened:
    assert isinstance(result, Opened), result
    return result


def _refused(result: Opened | Refused, code: str) -> Refused:
    assert isinstance(result, Refused), result
    assert result.finding.code == code, result.finding
    return result


def _settings(folder: Path) -> dict[str, object]:
    return tomllib.loads((folder / "benchhand.toml").read_text(encoding="utf-8"))


def _location(folder: Path, project_id: str, worktree_id: str) -> dict[str, object]:
    blob = git(folder, "cat-file", "-p", f"refs/benchhand/{project_id}/wt/{worktree_id}/location")
    return json.loads(blob)


# --- no repository: an unborn main ------------------------------------------------------------------------------


def test_init_in_a_folder_with_no_repository_makes_an_unborn_main_and_records_the_project(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()

    opened = _opened(open_project(folder, init=True))

    assert ULID.match(opened.project_id) and ULID.match(opened.worktree_id)
    assert (opened.created_repo, opened.initialised, opened.project_path) == (True, True, ".")
    assert _settings(folder) == {"project": {"id": opened.project_id}, "git": {"branch": "always"}}
    assert git(folder, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert git(folder, "for-each-ref", "refs/heads") == ""  # main is unborn
    assert (folder / ".git" / "benchhand" / "worktree-id").read_text() == f"{opened.worktree_id}\n"
    assert (folder / ".git" / "benchhand" / f"{opened.project_id}.lock").is_file()
    assert _location(folder, opened.project_id, opened.worktree_id) == {"project_path": "."}


def test_a_first_init_writes_flow_toml_with_the_shipped_check_lists(tmp_path: Path) -> None:
    """Bead bhn-uapln: a new project's flow.toml holds the shipped lists, outputs_present in [release], so its
    first build expects that check and can be attached (design-v8.7 §2)."""
    folder = tmp_path / "new"
    folder.mkdir()

    opened = _opened(open_project(folder, init=True))

    assert (folder / "flow.toml").read_bytes() == shipped_lists()
    assert "outputs_present" in tomllib.loads((folder / "flow.toml").read_text())["release"]["checks"]
    assert [each.code for each in opened.findings] == []


def test_init_keeps_the_flow_toml_a_folder_has_and_an_open_of_a_project_writes_none(tmp_path: Path) -> None:
    new = tmp_path / "new"
    new.mkdir()
    lamp_folder = lamp(tmp_path / "lamp")
    own = (lamp_folder / "flow.toml").read_bytes()

    _opened(open_project(lamp_folder, init=True))
    _opened(open_project(new, init=True))
    (new / "flow.toml").unlink()
    _opened(open_project(new, init=True))

    assert (lamp_folder / "flow.toml").read_bytes() == own
    assert not (new / "flow.toml").exists()


@pytest.mark.parametrize("plain_open_between", [False, True], ids=["direct retry", "plain open between"])
def test_a_retried_init_after_a_kill_between_the_two_writes_writes_the_missing_flow_toml(
    tmp_path: Path, plain_open_between: bool
) -> None:
    """Beads bhn-xyvgk and bhn-f5n7y: a kill after benchhand.toml lands and before flow.toml is installed leaves a
    project id and no flow.toml; the retried init writes the shipped lists and keeps the id the first attempt
    wrote, even when a plain open published the worktree's location between the kill and the retry."""
    folder = tmp_path / "new"
    folder.mkdir()
    _killed_at_the_first_install(lambda: open_project(folder, init=True))
    assert _settings(folder)["project"]["id"]  # type: ignore[index]
    assert not (folder / "flow.toml").exists()
    written_id = _settings(folder)["project"]["id"]  # type: ignore[index]
    if plain_open_between:
        between = _opened(open_project(folder))
        assert between.project_id == written_id
        assert not (folder / "flow.toml").exists()

    retried = _opened(open_project(folder, init=True))

    assert (folder / "flow.toml").read_bytes() == shipped_lists()
    assert retried.project_id == written_id


def test_an_init_that_wrote_the_missing_flow_toml_leaves_a_later_deletion_of_it_alone(tmp_path: Path) -> None:
    """Bead bhn-f5n7y: the record of an unfinished seed ends with the seed, so the deletion that bhn-lc7fv keeps
    isn't undone by an init after the one a kill stopped."""
    folder = tmp_path / "new"
    folder.mkdir()
    _killed_at_the_first_install(lambda: open_project(folder, init=True))
    _opened(open_project(folder))
    _opened(open_project(folder, init=True))
    (folder / "flow.toml").unlink()

    _opened(open_project(folder, init=True))

    assert not (folder / "flow.toml").exists()


def test_a_flow_toml_that_appears_meanwhile_is_read_no_further_than_the_shipped_lists_are_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-xyvgk: a file made between the existence check and the write's classification is read at most the
    shipped payload's length plus one byte, then refused as another file's bytes, and left as it is."""
    folder = tmp_path / "new"
    folder.mkdir()
    _opened(open_project(folder, init=True))
    shipped = shipped_lists()
    (folder / "flow.toml").write_bytes(b"#" * (len(shipped) + 50_000))
    real_lexists = os.path.lexists
    monkeypatch.setattr(
        opening.os.path,
        "lexists",
        lambda path: False if Path(path) == folder / "flow.toml" else real_lexists(path),
    )
    taken: list[int] = []
    real_read = os.read

    def counting_read(fd: int, size: int) -> bytes:
        chunk = real_read(fd, size)
        taken.append(len(chunk))
        return chunk

    monkeypatch.setattr(os, "read", counting_read)

    findings = opening._write_flow_lists(folder)  # pyright: ignore[reportPrivateUsage]

    assert [each.severity.value for each in findings] == ["warning"]
    assert (folder / "flow.toml").read_bytes() == b"#" * (len(shipped) + 50_000)
    assert sum(taken) == len(shipped) + 1


def _killed_at_the_first_install(work: Callable[[], object]) -> None:
    """Run ``work`` in a forked child that stops itself with SIGKILL at the first one-path install it makes."""
    pid = os.fork()
    if pid == 0:

        def kill(name: str) -> None:
            if name == "installed":
                os.kill(os.getpid(), signal.SIGKILL)

        try:
            with fault_hook(kill):
                work()
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def test_init_of_the_lamp_with_no_repository_adds_the_id_and_branch_and_keeps_every_other_byte(
    tmp_path: Path,
) -> None:
    folder = lamp(tmp_path / "lamp")
    before = (folder / "benchhand.toml").read_text(encoding="utf-8")

    opened = _opened(open_project(folder, init=True))

    after = (folder / "benchhand.toml").read_text(encoding="utf-8")
    settings = _settings(folder)
    assert settings["project"] == {"title": "Lamp arm", "units": "mm", "id": opened.project_id}
    assert settings["git"] == {"branch": "always"}
    added = {f'id = "{opened.project_id}"', "[git]", 'branch = "always"', ""}
    assert set(after.splitlines()) - set(before.splitlines()) <= added
    assert set(before.splitlines()) <= set(after.splitlines())


def test_a_reopen_writes_nothing_and_gives_the_same_ids(tmp_path: Path) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()
    first = _opened(open_project(folder, init=True))
    before = snapshot(tmp_path)

    again = _opened(open_project(folder))
    with_init = _opened(open_project(folder, init=True))

    assert (again.project_id, again.worktree_id) == (first.project_id, first.worktree_id)
    assert (with_init.project_id, with_init.created_repo, with_init.initialised) == (
        first.project_id,
        False,
        False,
    )
    assert snapshot(tmp_path) == before


def test_a_worktree_id_file_that_holds_no_id_is_worktree_id_invalid_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()
    _opened(open_project(folder, init=True))
    (folder / ".git" / "benchhand" / "worktree-id").write_text("edited by hand\n")
    before = snapshot(tmp_path)

    refused = _refused(open_project(folder), "project.worktree_id_invalid")

    assert refused.finding.host_path == str((folder / ".git" / "benchhand" / "worktree-id").resolve())
    assert snapshot(tmp_path) == before


def test_a_folder_with_no_project_is_not_found_with_the_init_call_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    folder = lamp(tmp_path / "lamp")
    before = snapshot(tmp_path)

    refused = _refused(open_project(folder), "project.not_found")

    assert refused.next_arguments == {"folder": str(folder), "init": True}
    assert not (folder / ".git").exists()
    assert snapshot(tmp_path) == before


def test_not_found_says_whether_benchhand_toml_lacks_a_project_id_or_is_missing(tmp_path: Path) -> None:
    """An agent told "no benchhand.toml" while the file is there looks for the wrong fault, so the two read apart."""
    no_id = lamp(tmp_path / "lamp")
    no_file = tmp_path / "empty"
    no_file.mkdir()

    without_id = _refused(open_project(no_id), "project.not_found").finding
    without_file = _refused(open_project(no_file), "project.not_found").finding

    assert (without_id.message, without_id.path) == (
        "benchhand.toml has no [project] id, so this folder isn't a project yet",
        "benchhand.toml",
    )
    assert (without_file.message, without_file.path) == (
        "this folder has no benchhand.toml, so it holds no project",
        "benchhand.toml",
    )
    assert _refused(inspect_project(no_id), "project.not_found").finding.message == without_id.message
    assert _refused(inspect_project(no_file), "project.not_found").finding.message == without_file.message


# --- an existing repository ---------------------------------------------------------------------------------


def test_init_in_a_subfolder_of_a_repository_records_the_subfolder_and_leaves_the_branch(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")
    tip = git(root, "rev-parse", "main")

    opened = _opened(open_project(folder, init=True, adopt_repository=True))

    assert (opened.created_repo, opened.project_path) == (False, "hw/lamp")
    assert "git" not in _settings(folder)  # the user's repository keeps [git] branch's default
    assert _location(root, opened.project_id, opened.worktree_id) == {"project_path": "hw/lamp"}
    assert (root / ".git" / "benchhand" / "worktree-id").is_file()
    assert (git(root, "rev-parse", "main"), git(root, "symbolic-ref", "HEAD")) == (tip, "refs/heads/main")


def test_a_linked_worktree_keeps_its_id_in_its_own_git_dir_and_its_location_in_the_common_refs(
    tmp_path: Path,
) -> None:
    """E13: <W>/location is <P>/wt/<wtid>/location in the common dir, never a refs/worktree/ ref, so the main
    worktree lists it."""
    main = repository(tmp_path / "main")
    project = _opened(open_project(lamp(main / "hw" / "lamp"), init=True, adopt_repository=True))
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "lamp")
    git(main, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    linked = tmp_path / "side" / "hw" / "lamp"

    opened = _opened(open_project(linked, adopt_repository=True))

    id_file = main / ".git" / "worktrees" / "side" / "benchhand" / "worktree-id"
    assert id_file.read_text() == f"{opened.worktree_id}\n"
    assert (opened.project_id, opened.project_path) == (project.project_id, "hw/lamp")
    assert opened.worktree_id != project.worktree_id
    ref = f"refs/benchhand/{opened.project_id}/wt/{opened.worktree_id}/location"
    assert ref in git(main, "for-each-ref", "--format=%(refname)").splitlines()
    assert _location(main, opened.project_id, opened.worktree_id) == {"project_path": "hw/lamp"}
    assert git(tmp_path / "side", "for-each-ref", "refs/worktree") == ""
    assert (main / ".git" / "benchhand" / f"{opened.project_id}.lock").is_file()


def _recorded_by_an_earlier_open(tmp_path: Path, first: str) -> tuple[Path, str, str]:
    """The lamp in a subfolder of a repository, as an earlier benchhand left it, built with git itself: a project
    id that starts with ``first``, which the contract takes, in benchhand.toml, this worktree's id file and its
    location ref. Gives the folder, the project id and the location ref's name."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    project_id = first + new_ulid()[1:]
    settings = folder / "benchhand.toml"
    settings.write_text(settings.read_text().replace("[project]\n", f'[project]\nid = "{project_id}"\n', 1))
    worktree_id = new_ulid()
    (root / ".git" / "benchhand").mkdir()
    (root / ".git" / "benchhand" / "worktree-id").write_text(f"{worktree_id}\n")
    (tmp_path / "location.json").write_text('{"project_path":"lamp"}')
    blob = git(root, "hash-object", "-w", str(tmp_path / "location.json"))
    ref = f"refs/benchhand/{project_id}/wt/{worktree_id}/location"
    git(root, "update-ref", ref, blob)
    return folder, project_id, ref


@pytest.mark.parametrize("first", ["8", "9"])
def test_a_project_whose_contract_id_starts_above_7_reopens_and_keeps_its_location_ref(
    tmp_path: Path, first: str
) -> None:
    """The config/benchhand contract takes any 26 Crockford characters as a project id; only the ids benchhand makes
    itself, such as a worktree id, start at most at 7. A project recorded under such an id stays openable."""
    folder, project_id, ref = _recorded_by_an_earlier_open(tmp_path, first)
    before = refs(folder)

    opened = _opened(open_project(folder))

    assert (opened.project_id, opened.project_path, opened.initialised) == (project_id, "lamp", False)
    assert refs(folder) == before
    assert f"{ref} {git(folder, 'rev-parse', ref)}" in before
    assert _location(folder, project_id, opened.worktree_id) == {"project_path": "lamp"}


@pytest.mark.parametrize("first", ["8", "9"])
def test_a_displaced_project_whose_contract_id_starts_above_7_is_found_through_its_location_ref(
    tmp_path: Path, first: str
) -> None:
    """C-14's ref discovery takes the same project ids as the contract: with benchhand.toml missing, the location
    ref of such a project names it, and the open writes nothing."""
    folder, project_id, _ = _recorded_by_an_earlier_open(tmp_path, first)
    (folder / "benchhand.toml").unlink()
    before = snapshot(tmp_path)

    refused = _refused(open_project(folder), "project.pending_recovery")

    assert project_id in refused.finding.message
    assert snapshot(tmp_path) == before


# --- refusals that write nothing --------------------------------------------------------------------------------


@pytest.mark.parametrize("init", [False, True], ids=["open", "init"])
def test_a_reftable_repository_is_unsupported_and_nothing_is_written(tmp_path: Path, init: bool) -> None:
    root = repository(tmp_path / "repo", "--ref-format=reftable")
    folder = lamp(root / "lamp")
    before = snapshot(tmp_path)

    refused = _refused(open_project(folder, init=init), "git.unsupported_repo")

    assert "extensions.refstorage" in refused.finding.message
    assert refused.next_arguments is None
    assert snapshot(tmp_path) == before


def test_a_folder_inside_a_bare_repository_is_unsupported_and_nothing_is_written(tmp_path: Path) -> None:
    bare = tmp_path / "store.git"
    bare.mkdir()
    git(bare, "init", "-q", "--bare")
    folder = lamp(bare / "lamp")
    before = snapshot(tmp_path)

    _refused(open_project(folder, init=True), "git.unsupported_repo")

    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("init", [False, True], ids=["open", "init"])
def test_a_copy_opened_in_the_same_worktree_is_moved_naming_both_folders_and_writes_nothing(
    tmp_path: Path, init: bool
) -> None:
    root = repository(tmp_path / "repo")
    original = lamp(root / "lamp")
    opened = _opened(open_project(original, init=True, adopt_repository=True))
    copy = root / "lamp-copy"
    shutil.copytree(original, copy)
    _lock_file(root, opened.project_id).unlink()  # the check comes before the lock, which would create it
    before, refs_before = snapshot(tmp_path), refs(root)

    refused = _refused(open_project(copy, init=init), "project.moved")

    assert str(original) in refused.finding.message and str(copy) in refused.finding.message
    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def _lock_file(root: Path, project_id: str) -> Path:
    return root / ".git" / "benchhand" / f"{project_id}.lock"


def _displaced(tmp_path: Path) -> tuple[Path, Opened]:
    """A project opened in a repository, its benchhand.toml then moved out of the folder, as a write's rename
    leaves it before its install. Its store lock's file is removed, so a refusal that created it would show."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    opened = _opened(open_project(folder, init=True, adopt_repository=True))
    (folder / "benchhand.toml").rename(tmp_path / "benchhand.toml.aside")
    _lock_file(root, opened.project_id).unlink()
    return folder, opened


def test_init_where_the_location_ref_names_the_folder_is_pending_recovery_and_writes_nothing(
    tmp_path: Path,
) -> None:
    """C-14: an init never writes a new id over a pending recovery."""
    folder, opened = _displaced(tmp_path)
    before, refs_before = snapshot(tmp_path), refs(folder)

    refused = _refused(open_project(folder, init=True), "project.pending_recovery")

    assert opened.project_id in refused.finding.message
    assert refused.next_arguments == {"folder": str(folder)}
    assert (snapshot(tmp_path), refs(folder)) == (before, refs_before)


def test_open_without_benchhand_toml_finds_the_project_id_through_the_location_ref(tmp_path: Path) -> None:
    """C-14: the location ref gives the id, and open names that project. With no interrupted write of benchhand's to
    put the file back (test_one_path.py kills one), the open stops with project.pending_recovery and writes
    nothing."""
    folder, opened = _displaced(tmp_path)
    before = snapshot(tmp_path)

    refused = _refused(open_project(folder), "project.pending_recovery")

    assert opened.project_id in refused.finding.message
    assert refused.next_arguments is None
    assert snapshot(tmp_path) == before


def test_open_without_benchhand_toml_takes_the_lock_of_the_project_the_ref_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-14: with that project's lock held, the open waits for it and gives storage.busy naming that lock's file.
    flock blocks across two open handles in one process, so the holder is this test."""
    folder, opened = _displaced(tmp_path)
    monkeypatch.setattr("benchhand_core.storage.lock.LOCK_WAIT_SECONDS", 0.05)

    with hold_store_lock(tmp_path / "repo" / ".git", opened.project_id) as held:
        refused = _refused(open_project(folder), "storage.busy")

    assert refused.finding.host_path == str(held)
    assert held == tmp_path / "repo" / ".git" / "benchhand" / f"{opened.project_id}.lock"


OLD_LAYOUTS = {
    "design": ["design/product.yaml"],
    "sealed": [".benchhand/sealed/versions/.keep"],
    "both-layouts": ["design/product.yaml", "benchhand.toml"],
}


@pytest.mark.parametrize("init", [False, True], ids=["open", "init"])
@pytest.mark.parametrize("layout", list(OLD_LAYOUTS))
@pytest.mark.parametrize("in_repository", [False, True], ids=["no-repo", "repo"])
def test_a_folder_in_the_prototype_s_layout_is_old_layout_and_nothing_is_written(
    tmp_path: Path, layout: str, init: bool, in_repository: bool
) -> None:
    """C-33: there is no importer, so open and init both refuse, and a folder that holds both layouts too, in a
    real repository, its tree and refs unchanged, as well as with none."""
    root = repository(tmp_path / "repo") if in_repository else tmp_path
    folder = root / "lamp"
    for relative in OLD_LAYOUTS[layout]:
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_text(
            f'[project]\nid = "{new_ulid()}"\n' if relative.endswith(".toml") else ""
        )
    if in_repository:
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "the prototype's layout")
    before, refs_before = snapshot(tmp_path), refs(root) if in_repository else []

    refused = _refused(open_project(folder, init=init), "project.old_layout")

    expected = "design/" if layout != "sealed" else ".benchhand/sealed/"
    assert expected in refused.finding.message
    assert refused.next_arguments is None
    assert (snapshot(tmp_path), refs(root) if in_repository else []) == (before, refs_before)


def test_a_missing_folder_is_refused_and_nothing_is_created(tmp_path: Path) -> None:
    _refused(open_project(tmp_path / "absent", init=True), "project.folder_missing")

    assert list(tmp_path.iterdir()) == []


def _project_refs(root: Path) -> list[str]:
    return git(root, "for-each-ref", "--format=%(refname)", "refs/benchhand/").splitlines()


def _branch_switched(tmp_path: Path) -> tuple[Path, Opened, Opened]:
    """Project A opened at hw/lamp on main, then a branch that holds another project B at the same path, opened
    too: this worktree then has two location refs that name hw/lamp."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")
    first = _opened(open_project(folder, init=True, adopt_repository=True))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "lamp A")
    git(root, "switch", "-q", "-c", "other")
    (folder / "benchhand.toml").write_text(f'[project]\nid = "{new_ulid()}"\n', encoding="utf-8")
    git(root, "commit", "-q", "-am", "lamp B")
    second = _opened(open_project(folder, adopt_repository=True))
    return folder, first, second


def test_after_a_branch_switch_two_projects_record_one_folder_and_a_displaced_open_is_ambiguous(
    tmp_path: Path,
) -> None:
    """C-14: with two location refs naming the folder, open refuses before it takes either project's lock, so
    with both lock files removed it creates neither, and it writes nothing else."""
    folder, first, second = _branch_switched(tmp_path)
    root = tmp_path / "repo"
    assert first.project_id != second.project_id
    assert first.worktree_id == second.worktree_id
    assert len(_project_refs(root)) == 2
    (folder / "benchhand.toml").rename(tmp_path / "benchhand.toml.aside")
    for project_id in (first.project_id, second.project_id):
        _lock_file(root, project_id).unlink()
    before, refs_before = snapshot(tmp_path), refs(root)

    refused = _refused(open_project(folder), "project.location_ambiguous")
    with_init = _refused(open_project(folder, init=True), "project.location_ambiguous")
    seen = _refused(inspect_project(folder), "project.location_ambiguous")

    for result in (refused, with_init, seen):
        assert first.project_id in result.finding.message and second.project_id in result.finding.message
        assert result.next_arguments is None
    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def _settled(folder: Path, init: bool) -> list[Opened | Refused | BaseException]:
    """Two opens of ``folder`` started together on two threads. Each read of ``benchhand.toml`` waits a little
    before it returns, so without a lock both read the file before either writes it."""
    barrier = threading.Barrier(2)
    results: list[Opened | Refused | BaseException] = []

    def run() -> None:
        barrier.wait()
        try:
            results.append(open_project(folder, init=init, adopt_repository=True))
        except BaseException as failed:  # noqa: BLE001 - a thread's failure is the test's evidence
            results.append(failed)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


@pytest.mark.parametrize("with_settings", [False, True], ids=["no-toml", "lamp-toml"])
@pytest.mark.parametrize("in_repository", [False, True], ids=["no-repo", "repo"])
def test_two_inits_of_one_folder_at_once_agree_on_one_project_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_settings: bool, in_repository: bool
) -> None:
    """Open's discovery and first init run under the folder lock: the second init reads the id the first wrote
    and opens it, so one id is in benchhand.toml and one location ref names the folder."""
    root = repository(tmp_path / "repo") if in_repository else tmp_path
    folder = lamp(root / "lamp") if with_settings else root / "lamp"
    folder.mkdir(exist_ok=True)
    read = opening.load_project_settings

    def slow_read(path: Path):  # noqa: ANN202 - the wrapped loader's own type
        loaded = read(path)
        time.sleep(0.02)
        return loaded

    monkeypatch.setattr(opening, "load_project_settings", slow_read)

    results = _settled(folder, init=True)

    opened = [_opened(result) for result in results if not isinstance(result, BaseException)]
    assert len(opened) == 2, results
    assert {result.project_id for result in opened} == {_settings(folder)["project"]["id"]}  # type: ignore[index]
    assert sorted(result.initialised for result in opened) == [False, True]
    assert _project_refs(root if in_repository else folder) == [
        f"refs/benchhand/{opened[0].project_id}/wt/{opened[0].worktree_id}/location"
    ]


def test_a_folder_path_with_a_colon_is_recorded_as_the_host_names_it(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp:rev-b")

    opened = _opened(open_project(folder, init=True, adopt_repository=True))

    assert opened.project_path == "hw/lamp:rev-b"
    assert _location(root, opened.project_id, opened.worktree_id) == {"project_path": "hw/lamp:rev-b"}


def test_a_folder_path_the_location_can_t_record_is_refused_before_any_write(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp\nb")
    before, refs_before = snapshot(tmp_path), refs(root)

    _refused(open_project(folder, init=True), "project.location_invalid")

    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def _sparse(tmp_path: Path, *patterns: str) -> Path:
    """The lamp committed at hw/lamp, and a non-cone sparse checkout of ``patterns``."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")
    (root / "docs").mkdir()
    (root / "docs" / "notes.md").write_text("notes\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "lamp")
    git(root, "sparse-checkout", "set", "--no-cone", *patterns)
    return folder


def test_a_folder_whose_source_sparse_checkout_hides_is_refused_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    """Design \u00a71: libgit2 doesn't apply sparse checkout, so the hidden parts would read as deleted."""
    folder = _sparse(tmp_path, "/*", "!/hw/lamp/parts/")
    assert not (folder / "parts").exists()
    root = tmp_path / "repo"
    before, refs_before = snapshot(tmp_path), refs(root)

    refused = _refused(open_project(folder, init=True), "git.sparse_checkout")

    assert "hw/lamp/parts/" in refused.finding.message
    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def test_a_sparse_checkout_that_hides_only_other_folders_opens_the_project(tmp_path: Path) -> None:
    folder = _sparse(tmp_path, "/*", "!/docs/")

    opened = _opened(open_project(folder, init=True, adopt_repository=True))

    assert opened.project_path == "hw/lamp"


# --- inspect: what a reader sees, writing nothing -------------------------------------------------------------


def test_inspect_reports_an_opened_project_and_writes_nothing(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    assert isinstance(_refused(inspect_project(folder), "project.not_found"), Refused)
    opened = _opened(open_project(folder, init=True, adopt_repository=True))
    before = snapshot(tmp_path)

    seen = _opened(inspect_project(folder))

    assert (seen.project_id, seen.worktree_id, seen.project_path) == (
        opened.project_id,
        opened.worktree_id,
        "lamp",
    )
    assert snapshot(tmp_path) == before


def test_inspect_of_a_project_not_yet_opened_in_this_worktree_names_the_open_call(tmp_path: Path) -> None:
    folder = repository(lamp(tmp_path / "lamp"))
    (folder / "benchhand.toml").write_text(f'[project]\nid = "{new_ulid()}"\n')
    before = snapshot(tmp_path)

    refused = _refused(inspect_project(folder), "project.not_opened")

    assert refused.next_arguments == {"folder": str(folder)}
    assert snapshot(tmp_path) == before


# --- a repository whose root lies above the folder: asked once (design-v8.7 §1; ADR-0032, decision 5) -----------


@pytest.mark.parametrize("with_id", [False, True], ids=["init", "project"])
def test_a_first_open_below_the_repository_s_root_names_the_root_and_writes_nothing(
    tmp_path: Path, with_id: bool
) -> None:
    """Without the user's confirmation, neither an init nor an open of a folder that holds a project adopts the
    repository: the finding names its root, the next call confirms it, and no file or ref is written."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")
    if with_id:
        (folder / "benchhand.toml").write_text(f'[project]\nid = "{new_ulid()}"\n', encoding="utf-8")
    before, refs_before = snapshot(tmp_path), refs(root)

    refused = _refused(open_project(folder, init=not with_id), "git.enclosing_repo")

    assert refused.finding.host_path == str(root)
    assert str(root) in refused.finding.message
    expected = {"folder": str(folder), "adopt_repository": True}
    assert refused.next_arguments == (expected if with_id else {**expected, "init": True})
    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def test_an_open_with_the_confirmation_adopts_the_repository_above_the_folder(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")

    opened = _opened(open_project(folder, init=True, adopt_repository=True))

    assert (opened.created_repo, opened.initialised, opened.project_path) == (False, True, "hw/lamp")
    assert not (folder / ".git").exists()
    assert _location(root, opened.project_id, opened.worktree_id) == {"project_path": "hw/lamp"}


def test_the_answer_is_this_worktree_s_location_so_a_later_open_doesn_t_ask_again(tmp_path: Path) -> None:
    """The location ref the confirmed open records is the answer: a later open and inspect in this worktree go on
    without it, and another worktree of the repository asks once for itself."""
    main = repository(tmp_path / "main")
    folder = lamp(main / "hw" / "lamp")
    first = _opened(open_project(folder, init=True, adopt_repository=True))
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "lamp")
    before = snapshot(tmp_path)

    again = _opened(open_project(folder))
    seen = _opened(inspect_project(folder))

    assert (again.project_id, again.worktree_id) == (first.project_id, first.worktree_id)
    assert seen.project_id == first.project_id
    assert snapshot(tmp_path) == before
    git(main, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    linked = tmp_path / "side" / "hw" / "lamp"
    _refused(open_project(linked), "git.enclosing_repo")


def test_inspect_of_a_folder_below_the_root_not_yet_adopted_names_the_confirming_call(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    (folder / "benchhand.toml").write_text(f'[project]\nid = "{new_ulid()}"\n', encoding="utf-8")
    before = snapshot(tmp_path)

    refused = _refused(inspect_project(folder), "git.enclosing_repo")

    assert refused.next_arguments == {"folder": str(folder), "adopt_repository": True}
    assert snapshot(tmp_path) == before


# --- review notes on M1.6 (bead bhn-fiqn8) -----------------------------------------------------------------------


def test_two_location_refs_naming_the_folder_are_refused_without_waiting_for_the_folder_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ambiguity comes from earlier opens, so it is refused before the folder lock: with another holder of that
    lock, the open still gives project.location_ambiguous, not storage.busy."""
    folder, first, second = _branch_switched(tmp_path)
    (folder / "benchhand.toml").rename(tmp_path / "benchhand.toml.aside")
    monkeypatch.setattr("benchhand_core.storage.lock.LOCK_WAIT_SECONDS", 0.05)

    with hold_folder_lock(folder):
        refused = _refused(open_project(folder), "project.location_ambiguous")

    assert first.project_id in refused.finding.message and second.project_id in refused.finding.message


def test_a_location_blob_the_store_location_schema_refuses_is_location_invalid_on_read(
    tmp_path: Path,
) -> None:
    """The generated model drops the schema's ban on a .. segment, so the read checks the blob against the JSON
    Schema: a ref naming ../lamp is project.location_invalid, not a folder elsewhere (project.moved)."""
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp")
    opened = _opened(open_project(folder, init=True, adopt_repository=True))
    blob = tmp_path / "location.json"
    blob.write_text('{"project_path":"../lamp"}', encoding="utf-8")
    ref = f"refs/benchhand/{opened.project_id}/wt/{opened.worktree_id}/location"
    git(root, "update-ref", ref, git(root, "hash-object", "-w", str(blob)))
    before, refs_before = snapshot(tmp_path), refs(root)

    refused = _refused(open_project(folder), "project.location_invalid")

    assert ref in refused.finding.message
    assert (snapshot(tmp_path), refs(root)) == (before, refs_before)


def test_a_tracked_file_deleted_in_a_sparse_checkout_isn_t_taken_for_a_hidden_one(tmp_path: Path) -> None:
    """Sparse checkout marks what it keeps out with the index's skip-worktree bit; a file the user deleted has
    none, so the open goes on."""
    folder = _sparse(tmp_path, "/*", "!/docs/")
    deleted = next(
        path for path in sorted(folder.rglob("*")) if path.is_file() and path.name != "benchhand.toml"
    )
    deleted.unlink()

    opened = _opened(open_project(folder, init=True, adopt_repository=True))

    assert opened.project_path == "hw/lamp"
