# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A committed lamp-fdm project on real git, and the drafts taken of it, for the tests of the server's autosaver
(``server/test_autosave.py``, ``api/test_server_autosave.py``; bead bhn-sixao).

Git runs with no user or system configuration, so a developer's hooks path or signing key can't leak in. The only
wait is :func:`until`, a watchdog that fails a test whose condition never comes: no test here counts on how long
anything takes."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from benchhand_core.project.open import Opened, open_project
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
WATCHDOG_S = 60.0
"""The bound on a wait, which only a hung test reaches."""
POLL_S = 0.02
SOURCE = "requirements.toml"
"""A file of the lamp that the capture drafts."""
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def git(folder: Path, *args: str) -> str:
    """Run git in ``folder`` with no user or system configuration, and give its output."""
    environ = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(folder), *_IDENTITY, *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        env=environ,
        timeout=WATCHDOG_S,
    )
    return done.stdout


def project(folder: Path) -> Path:
    """A copy of the lamp at ``folder``, in a repository of its own, opened and committed; its resolved path."""
    shutil.copytree(LAMP_FDM, folder)
    git(folder, "init", "-q")
    opened = open_project(folder.resolve(), init=True)
    assert isinstance(opened, Opened), opened
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "the lamp")
    return folder.resolve()


def linked(primary: Path, folder: Path) -> Opened:
    """A linked worktree of ``primary``'s repository at ``folder``, detached, opened."""
    git(primary, "worktree", "add", "-q", "--detach", str(folder))
    opened = open_project(folder.resolve())
    assert isinstance(opened, Opened), opened
    return opened


def drafts(folder: Path) -> dict[str, str]:
    """The draft refs of the repository of ``folder``, each with the commit it names."""
    found = git(folder, "for-each-ref", "--format=%(refname) %(objectname)", "refs/benchhand/").splitlines()
    named = (line.split() for line in found)
    return {name: commit for name, commit in named if "/drafts/" in name}


def edit(folder: Path, note: str) -> None:
    """An unsaved edit: ``note`` appended to the lamp's ``requirements.toml``, as an editor leaves it."""
    with (folder / SOURCE).open("a") as source:
        source.write(f"\n# {note}\n")


def drafted(folder: Path, note: str, *, worktree: str | None = None) -> bool:
    """Whether a draft, of the worktree ``worktree`` when given, holds the edit ``note``."""
    for name, commit in drafts(folder).items():
        if worktree is not None and f"/drafts/{worktree}/" not in name:
            continue
        shown = subprocess.run(  # noqa: S603
            ["git", "-C", str(folder), "show", f"{commit}:{SOURCE}"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=WATCHDOG_S,
        )
        if shown.returncode == 0 and f"# {note}\n" in shown.stdout:
            return True
    return False


def until(found: Callable[[], bool], what: str) -> None:
    """Wait until ``found`` holds; the watchdog fails a test whose wait never ends."""
    deadline = time.monotonic() + WATCHDOG_S
    while not found():
        assert time.monotonic() < deadline, what
        time.sleep(POLL_S)
