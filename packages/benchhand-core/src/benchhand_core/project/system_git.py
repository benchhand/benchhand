# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one bounded runner of system git (design-v8.7 §12, INV-12).

A call of the system `git` binary that goes through `run_system_git` runs as an argument list with no shell,
through the probe runner (`env/probe.py`), so it has a time limit and an output cap, and its process group is
ended afterwards. The caller names both bounds, because they differ by call: `git --version` takes seconds and
`git gc` takes minutes.

A call on a repository is pinned to the one the store opened: it runs `git -C <workdir> --git-dir=<git_dir>
--work-tree=<workdir> <args>`, so git never looks for a repository, and a nested checkout whose metadata has
gone is refused, not answered by the repository around it. A call with no repository, such as `git --version`,
runs `git <args>`.

The variables that redirect git to another repository, `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` and the
rest of `REPOSITORY_OVERRIDES`, and the whole `GIT_CONFIG*` family (`GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>`,
`GIT_CONFIG_VALUE_<n>`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_GLOBAL` and the others), which can change a signing
key or a remote without touching the repository, are removed from the environment. Everything else of the
caller's environment passes through, because signing needs the agent and the gpg home and a push needs the SSH
agent.

An exit status of 0 returns git's stdout. Every other outcome is one exception with one code and a fixed reason,
never git's own text: `SystemGitUnavailable` (`git.unavailable`) with `not_installed`, `timeout`,
`output_too_long` or `could_not_run`, and `SystemGitFailed` (`git.failed`) with the exit status. A caller that
needs more than that, such as a signing that may have written its tag before it ended, decides what to do with
the exception.
"""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, resolve_program, run_probe

__all__ = [
    "CONFIG_PREFIX",
    "REPOSITORY_OVERRIDES",
    "PinnedRepository",
    "SystemGitError",
    "SystemGitFailed",
    "SystemGitUnavailable",
    "UnavailableReason",
    "git_environment",
    "run_system_git",
]

REPOSITORY_OVERRIDES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_SHALLOW_FILE",
    "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_PREFIX",
    "GIT_QUARANTINE_PATH",
)
"""The environment variables that point git at a repository other than the one the store opened, or change what
that repository holds as git reads it."""

CONFIG_PREFIX = "GIT_CONFIG"
"""Every variable that begins with this is removed: git's configuration comes from the repository and the user's
own files, never from the caller's environment."""


class PinnedRepository(Protocol):
    """The repository a store opened: its resolved git dir and worktree root. `project.store.Store` is one."""

    @property
    def git_dir(self) -> Path: ...

    @property
    def workdir(self) -> Path: ...


class UnavailableReason(enum.Enum):
    """Why git gave no answer; the value is the fixed reason text."""

    not_installed = "not_installed"
    timeout = "timeout"
    output_too_long = "output_too_long"
    could_not_run = "could_not_run"


class SystemGitError(Exception):
    """A system git call that didn't end with exit status 0. `code` is the finding code of the outcome."""

    code: str


class SystemGitUnavailable(SystemGitError):
    """Git was missing, didn't end in time, wrote too much or couldn't be started. `reason` is fixed text."""

    code = "git.unavailable"

    def __init__(self, reason: UnavailableReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class SystemGitFailed(SystemGitError):
    """Git ran and ended with a status other than 0. `status` is that status; git's own text is dropped."""

    code = "git.failed"

    def __init__(self, status: int) -> None:
        super().__init__(f"git exited with status {status}")
        self.status = status


def run_system_git(
    repository: PinnedRepository | None,
    args: Sequence[str],
    limits: ProbeLimits,
    *,
    environ: Mapping[str, str] = os.environ,
) -> bytes:
    """Run git on `repository` within `limits` and return its stdout, pinned to the repository's git dir and
    worktree as the module text says. With `repository` None, run `git <args>`, for a call such as
    `git --version` that acts on no repository. `git` is looked up on the absolute entries of
    `environ`'s `PATH`. Raises `SystemGitUnavailable` or `SystemGitFailed` for any outcome but exit status 0."""
    program = resolve_program("git", environ)
    if program is None:
        raise SystemGitUnavailable(UnavailableReason.not_installed)
    command = [program, *_pin(repository), *args]
    try:
        result = run_probe(command, limits, git_environment(environ))
    except (OSError, RuntimeError):  # RuntimeError: the output reader thread could not start
        raise SystemGitUnavailable(UnavailableReason.could_not_run) from None
    if result.outcome is ProbeOutcome.timeout:
        raise SystemGitUnavailable(UnavailableReason.timeout)
    if result.outcome is ProbeOutcome.output:
        raise SystemGitUnavailable(UnavailableReason.output_too_long)
    status = -1 if result.returncode is None else result.returncode  # None only on a timeout, handled above
    if status != 0:
        raise SystemGitFailed(status)
    return result.output


def git_environment(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """``environ`` without the variables that redirect git or change its configuration (the module text says which),
    for a git child that a caller starts itself."""
    return {name: value for name, value in environ.items() if not _is_scrubbed(name)}


def _is_scrubbed(name: str) -> bool:
    return name in REPOSITORY_OVERRIDES or name.startswith(CONFIG_PREFIX)


def _pin(repository: PinnedRepository | None) -> tuple[str, ...]:
    if repository is None:
        return ()
    workdir = str(repository.workdir)
    return ("-C", workdir, f"--git-dir={repository.git_dir}", f"--work-tree={workdir}")
