# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Real git repositories for the open tests (design-v8.7 §§1, 3, 5 Open; bead bhn-yxm1r.6), and a snapshot of every
file and ref under a folder, so a test can say a refused open wrote nothing.

Git runs with no user or system configuration and with no variable that points it at another repository, so a
developer's hooks path, signing key or default branch can't leak in."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pygit2
import pytest
from pygit2.enums import ConfigLevel, Option
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
"""M1.5's hand-authored lamp project, whose benchhand.toml holds no project id."""

GIT_TIMEOUT = 60
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
_REDIRECTS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
)


_CONFIG_LEVELS = (ConfigLevel.GLOBAL, ConfigLevel.XDG, ConfigLevel.SYSTEM, ConfigLevel.PROGRAMDATA)


@pytest.fixture(autouse=True)
def plain_git(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Git runs with no user or system configuration. libgit2 reads the user's, the XDG and the system config from a
    search path it sets when pygit2 is imported, so ``GIT_CONFIG_GLOBAL`` and ``GIT_CONFIG_NOSYSTEM`` don't reach it
    and a test saw the host's identity: every level points at an empty folder for the test, and back after it."""
    empty = str(tmp_path_factory.mktemp("no-git-config"))
    before = {level: pygit2.option(Option.GET_SEARCH_PATH, level) for level in _CONFIG_LEVELS}
    for level in _CONFIG_LEVELS:
        pygit2.option(Option.SET_SEARCH_PATH, level, empty)
    try:
        plain_git_env(monkeypatch)
        yield
    finally:
        for level, path in before.items():
            pygit2.option(Option.SET_SEARCH_PATH, level, path)


def plain_git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """What :func:`plain_git` sets in the environment, for a fixture of a wider scope than a test's."""
    for name in _REDIRECTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # No automatic maintenance: `git commit` starts `git maintenance run --auto` in the background, whose
    # `objects/maintenance.lock` can come and go between two snapshots of one tree (a flaky diff in CI).
    for index, (key, value) in enumerate((("maintenance.auto", "false"), ("gc.auto", "0"))):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{index}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{index}", value)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")


def git(folder: Path, *args: str) -> str:
    """Run git in ``folder`` and give its output; a failure, or a call over ``GIT_TIMEOUT`` seconds, raises."""
    done = subprocess.run(
        ["git", "-C", str(folder), *_IDENTITY, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_TIMEOUT,
    )
    return done.stdout.strip()


def repository(folder: Path, *extra: str) -> Path:
    """A repository at ``folder`` on ``main`` with one empty commit; ``extra`` goes to ``git init``."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main", *extra)
    git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def lamp(folder: Path) -> Path:
    """A copy of the lamp project at ``folder``."""
    shutil.copytree(LAMP_FDM, folder)
    return folder


def snapshot(root: Path) -> dict[str, str]:
    """Every entry under ``root``, the git dir included, by its path: a file's sha256, a link's target, or
    ``folder``. Two snapshots are equal only when nothing under ``root`` was written, created or removed."""
    entries: dict[str, str] = {}
    for folder, folders, files in os.walk(root):
        base = Path(folder)
        for name in folders:
            path = base / name
            entries[path.relative_to(root).as_posix()] = (
                f"link:{os.readlink(path)}" if path.is_symlink() else "folder"
            )
        for name in files:
            path = base / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                entries[key] = f"link:{os.readlink(path)}"
            else:
                entries[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return entries


def refs(folder: Path) -> list[str]:
    """Every ref of the repository that holds ``folder``, with the object it names, as git lists them."""
    listing = git(folder, "for-each-ref", "--format=%(refname) %(objectname)")
    return listing.splitlines()


class _UnreadableOdb:
    """A repository's object database whose header reads raise libgit2's :class:`pygit2.GitError` while ``failing()``
    holds, as an EIO under ``objects/`` gives; everything else is the database's own."""

    def __init__(self, odb: pygit2.Odb, failing: Callable[[], bool]) -> None:
        self._odb = odb
        self._failing = failing

    def read_header(self, oid: pygit2.Oid) -> tuple[pygit2.enums.ObjectType, int]:
        if self._failing():
            raise pygit2.GitError(f"the header of {oid} can't be read")
        return self._odb.read_header(oid)

    def __getattr__(self, name: str) -> object:
        return getattr(self._odb, name)


def headers_unreadable(monkeypatch: pytest.MonkeyPatch, failing: Callable[[], bool]) -> None:
    """``repo.odb.read_header`` of every repository raises :class:`pygit2.GitError` while ``failing()`` is true. The
    odb is a C type whose methods can't be patched, so ``Repository.odb`` gives it wrapped."""
    own = next(vars(kind)["odb"] for kind in pygit2.Repository.__mro__ if "odb" in vars(kind))
    monkeypatch.setattr(
        pygit2.Repository, "odb", property(lambda repo: _UnreadableOdb(own.__get__(repo), failing))
    )
