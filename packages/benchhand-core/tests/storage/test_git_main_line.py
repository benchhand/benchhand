# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The main-line check reads the current branch through real git (spec 003, FR-023; security cut S8)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.storage import git
from benchhand_core.storage.git import (
    GIT_UNAVAILABLE,
    MAIN_LINE_UNSET,
    NOT_A_REPOSITORY,
    NOT_MAIN_LINE,
    GitUnavailable,
    check_main_line,
    current_branch,
)

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first, and its settings from the user's and the system's
    configuration files; a developer's own must not leak in (a global hooks path, a signing key, a default
    branch)."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _repository(folder: Path, branch: str = "main") -> Path:
    """A repository at `folder` with one commit, on `branch`."""
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q", "-b", branch)
    _git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def test_no_user_or_system_git_configuration_reaches_the_repositories_of_these_tests(tmp_path: Path) -> None:
    root = _repository(tmp_path / "project")

    listing = _git(root, "config", "--list", "--show-scope")

    assert {line.split()[0] for line in listing.splitlines()} <= {"local", "command"}


def _codes(root: Path, recorded: str | None) -> list[str]:
    return [finding.code for finding in check_main_line(root, recorded).findings]


def test_a_seal_on_the_recorded_branch_is_allowed_from_the_repository_or_a_folder_below_it(
    tmp_path: Path,
) -> None:
    root = _repository(tmp_path / "project")
    folder = root / "design"
    folder.mkdir()

    assert current_branch(root) == "main"
    assert check_main_line(root, "main").allowed
    assert check_main_line(folder, "main").allowed


def test_a_seal_on_another_branch_is_refused_naming_the_recorded_branch(tmp_path: Path) -> None:
    root = _repository(tmp_path / "project")
    _git(root, "switch", "-q", "-c", "feature")

    (finding,) = check_main_line(root, "main").findings

    assert finding.code == NOT_MAIN_LINE
    assert "another branch" in finding.message
    assert "main" in finding.message


def test_a_seal_on_a_detached_head_is_refused_naming_the_recorded_branch(tmp_path: Path) -> None:
    root = _repository(tmp_path / "project")
    _git(root, "checkout", "-q", "--detach")

    (finding,) = check_main_line(root, "main").findings

    assert current_branch(root) is None
    assert finding.code == NOT_MAIN_LINE
    assert "detached" in finding.message
    assert "main" in finding.message


def test_a_seal_with_no_recorded_main_line_in_git_is_refused(tmp_path: Path) -> None:
    root = _repository(tmp_path / "project")

    assert _codes(root, None) == [MAIN_LINE_UNSET]


def test_a_folder_with_no_git_entry_above_it_counts_as_on_the_main_line(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()

    assert current_branch(root) is NOT_A_REPOSITORY
    assert check_main_line(root, None).allowed
    assert check_main_line(root, "main").allowed


def test_a_git_environment_override_stops_a_folder_counting_as_a_non_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    repository = _repository(tmp_path / "elsewhere", branch="trunk")
    monkeypatch.setenv("GIT_DIR", str(repository / ".git"))

    assert current_branch(root) == "trunk"


def test_a_git_entry_with_no_git_executable_is_refused_not_treated_as_outside_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "project")
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    (finding,) = check_main_line(root, "main").findings

    assert finding.code == GIT_UNAVAILABLE
    assert finding.action is not None
    assert "git" in finding.action


def _stub_git(folder: Path, body: str) -> dict[str, str]:
    """An environment whose `git` is a shell script running `body`, for answers real git never gives."""
    folder.mkdir()
    script = folder / "git"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return {"PATH": f"{folder}:/usr/bin:/bin"}


def _repository_marker(folder: Path) -> Path:
    """A folder with a `.git` entry, so that git is consulted."""
    (folder / ".git").mkdir(parents=True)
    return folder


def test_a_git_that_times_out_is_refused_as_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository_marker(tmp_path / "project")
    environ = _stub_git(tmp_path / "bin", "exec sleep 30")
    monkeypatch.setattr(git, "GIT_TIMEOUT_SECONDS", 0.3)

    with pytest.raises(GitUnavailable):
        current_branch(root, environ=environ)
    assert [f.code for f in check_main_line(root, "main", environ=environ).findings] == [GIT_UNAVAILABLE]


def test_a_git_that_answers_at_length_is_refused_as_unavailable(tmp_path: Path) -> None:
    root = _repository_marker(tmp_path / "project")
    environ = _stub_git(tmp_path / "bin", "exec head -c 1000000 /dev/zero")

    assert [f.code for f in check_main_line(root, "main", environ=environ).findings] == [GIT_UNAVAILABLE]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("printf 'main\\n'", id="not-a-full-ref"),
        pytest.param("printf 'refs/heads/\\n'", id="empty-branch"),
        pytest.param("printf 'refs/heads/ma\\377in\\n'", id="not-utf-8"),
    ],
)
def test_an_answer_that_is_not_a_branch_is_refused_as_unavailable(tmp_path: Path, body: str) -> None:
    root = _repository_marker(tmp_path / "project")
    environ = _stub_git(tmp_path / "bin", body)

    assert [f.code for f in check_main_line(root, "main", environ=environ).findings] == [GIT_UNAVAILABLE]


def test_only_the_terminating_newline_is_removed_from_git_s_answer(tmp_path: Path) -> None:
    root = _repository_marker(tmp_path / "project")
    environ = _stub_git(tmp_path / "bin", "printf 'refs/heads/trunk \\n'")

    assert current_branch(root, environ=environ) == "trunk "


def test_a_git_that_fails_is_refused_as_unavailable(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)

    assert _codes(root, "main") == [GIT_UNAVAILABLE]


def test_a_branch_is_read_through_its_full_ref_when_its_short_name_is_ambiguous(tmp_path: Path) -> None:
    root = _repository(tmp_path / "project")
    _git(root, "switch", "-q", "-c", "heads/x")

    assert current_branch(root) == "heads/x"
    assert _codes(root, "x") == [NOT_MAIN_LINE]
    assert check_main_line(root, "heads/x").allowed

    _git(root, "switch", "-q", "-c", "release")
    _git(root, "tag", "main")

    assert current_branch(root) == "release"
    assert _codes(root, "main") == [NOT_MAIN_LINE]


def test_a_branch_that_differs_from_the_recorded_one_by_a_no_break_space_is_another_branch(
    tmp_path: Path,
) -> None:
    root = _repository(tmp_path / "project")
    _git(root, "switch", "-q", "-c", "main\u00a0")

    assert current_branch(root) == "main\u00a0"
    assert _codes(root, "main") == [NOT_MAIN_LINE]
    assert check_main_line(root, "main\u00a0").allowed


def test_a_project_opened_through_a_link_is_judged_by_the_repository_it_lives_in(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "repository")
    _git(repository, "switch", "-q", "-c", "feature")
    project = repository / "apps" / "project"
    project.mkdir(parents=True)
    link = tmp_path / "links" / "project"
    link.parent.mkdir()
    link.symlink_to(project, target_is_directory=True)

    assert _codes(link, "main") == [NOT_MAIN_LINE]
    assert check_main_line(link, "feature").allowed


def test_a_project_folder_that_cannot_be_resolved_is_refused_as_unavailable(tmp_path: Path) -> None:
    loop = tmp_path / "loop"
    loop.symlink_to(loop)

    assert _codes(loop / "project", "main") == [GIT_UNAVAILABLE]


def test_a_git_work_tree_override_alone_stops_a_folder_counting_as_a_non_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("GIT_WORK_TREE", str(root))

    assert _codes(root, "main") == [GIT_UNAVAILABLE], "git was consulted and found no repository"


def test_a_linked_worktree_resolves_its_own_branch(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "repository")
    worktree = tmp_path / "worktree"
    _git(repository, "worktree", "add", "-q", "-b", "wt", str(worktree))

    assert (worktree / ".git").is_file()
    assert check_main_line(worktree, "wt").allowed
    assert _codes(worktree, "main") == [NOT_MAIN_LINE]
    assert check_main_line(repository, "main").allowed


def test_a_submodule_resolves_its_own_branch(tmp_path: Path) -> None:
    source = _repository(tmp_path / "source")
    superproject = _repository(tmp_path / "super")
    _git(superproject, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "inner")
    checkout = superproject / "inner"
    _git(checkout, "switch", "-q", "-c", "subline")

    assert (checkout / ".git").is_file()
    assert check_main_line(checkout, "subline").allowed
    assert _codes(checkout, "main") == [NOT_MAIN_LINE]
    assert check_main_line(superproject, "main").allowed


def test_a_reader_thread_that_cannot_start_is_unavailable_and_git_is_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #245 review r2: the host can't start the output reader. The seal check refuses as unavailable, and
    the git it started is killed and reaped rather than left running."""
    import threading

    from benchhand_core.env import probe

    started: list[subprocess.Popen[Any]] = []
    popen = subprocess.Popen

    def tracked(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        process = popen(*args, **kwargs)
        started.append(process)
        return process

    def refuse(self: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    repository = _repository(tmp_path / "repo")
    monkeypatch.setattr(probe.subprocess, "Popen", tracked)
    monkeypatch.setattr(threading.Thread, "start", refuse)

    assert _codes(repository, "main") == [GIT_UNAVAILABLE]
    [process] = started
    assert process.returncode is not None
