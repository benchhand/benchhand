# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The main-line check: a version is sealed only on the branch recorded in `design/product.yaml`
`storage.main_line` (spec 003, FR-023; ADR-0026).

Git is the authority on the current branch, so this module asks it and reads none of its files. A project is
a confirmed non-repository when no `.git` entry, file or folder, exists in its folder or any ancestor and neither
`GIT_DIR` nor `GIT_WORK_TREE` is set; it counts as on the main line. Otherwise `git symbolic-ref -q HEAD` runs
as an argument list with no shell, through the probe runner (a bounded wait and bounded output) with the
environment passed through, in the project folder resolved once. The branch is git's full ref without
`refs/heads/`, decoded strictly as UTF-8 with one terminating newline removed; any other answer is
`version.git_unavailable`. Reading the full ref keeps a branch named `heads/x`, or one that shares its name with
a tag, from being mistaken for another. A detached `HEAD` is on no branch. A git that is missing, fails or times
out is `version.git_unavailable`, and the project is never treated as outside git then.

The caller reads the record: `recorded` is the validated product record's `storage.main_line`, or None when it
is absent. Findings carry a fixed message. They never quote the current branch, git's output or an OS error's
text.
"""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, ProbeResult, run_probe

__all__ = [
    "GIT_UNAVAILABLE",
    "MAIN_LINE_UNSET",
    "NOT_A_REPOSITORY",
    "NOT_MAIN_LINE",
    "GitUnavailable",
    "MainLineCheck",
    "check_main_line",
    "current_branch",
]

NOT_MAIN_LINE = "version.not_main_line"
MAIN_LINE_UNSET = "version.main_line_unset"
GIT_UNAVAILABLE = "version.git_unavailable"

GIT_TIMEOUT_SECONDS = 5
_MAX_OUTPUT_BYTES = 4096
"""A branch ref is one path; git writes nothing longer to stdout and stderr together."""
_SUBJECT = "main line"
_BRANCH_PREFIX = "refs/heads/"
_NOT_REPOSITORY_ENVIRONMENT = ("GIT_DIR", "GIT_WORK_TREE")
_DETACHED_HEAD_STATUS = 1


class _NotARepository(enum.Enum):
    VALUE = "not a repository"


NOT_A_REPOSITORY = _NotARepository.VALUE
"""What `current_branch` returns for a confirmed non-repository."""


class GitUnavailable(Exception):
    """Git can't say which branch is checked out. `reason` is a fixed text, never git's own output."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class MainLineCheck:
    """The main-line check's answer: no finding when the seal may go ahead, else the refusal's findings, the
    first one actionable."""

    findings: tuple[Finding, ...]

    @property
    def allowed(self) -> bool:
        return not self.findings


def current_branch(root: Path, *, environ: Mapping[str, str] = os.environ) -> str | None | _NotARepository:
    """The branch checked out in the project at `root`, None for a detached `HEAD`, or `NOT_A_REPOSITORY`.
    Raises `GitUnavailable` when git can't answer. `root` is resolved once, so a project opened through a
    link is judged by the repository it lives in."""
    try:
        resolved = root.resolve(strict=True)
    except (OSError, RuntimeError):
        raise GitUnavailable("the project folder can't be resolved") from None
    if _is_confirmed_non_repository(resolved, environ):
        return NOT_A_REPOSITORY
    return _branch_of(_run_git(resolved, environ))


def _run_git(root: Path, environ: Mapping[str, str]) -> ProbeResult:
    """`git symbolic-ref -q HEAD` in `root` through the probe runner: bounded time, bounded output, and its
    process group ended afterwards."""
    command = ["git", "-C", str(root), "symbolic-ref", "-q", "HEAD"]
    limits = ProbeLimits(GIT_TIMEOUT_SECONDS, _MAX_OUTPUT_BYTES)
    try:
        return run_probe(command, limits, dict(environ))
    except FileNotFoundError:
        raise GitUnavailable("git is not installed") from None
    except (OSError, RuntimeError):  # RuntimeError: the output reader thread could not start
        raise GitUnavailable("git could not be run") from None


def _branch_of(result: ProbeResult) -> str | None:
    """The branch in git's answer, None for a detached `HEAD`. Only git's one terminating newline is removed,
    so a branch name that ends in other whitespace stays distinct."""
    if result.outcome is ProbeOutcome.timeout:
        raise GitUnavailable(f"git did not answer within {GIT_TIMEOUT_SECONDS} seconds")
    if result.outcome is ProbeOutcome.output:
        raise GitUnavailable("git answered with more than a branch name")
    if result.returncode == _DETACHED_HEAD_STATUS and not result.output:
        return None
    if result.returncode != 0:
        raise GitUnavailable(f"git exited with status {result.returncode}")
    try:
        reference = result.output.decode("utf-8").removesuffix("\n")
    except UnicodeDecodeError:
        raise GitUnavailable("git answered with text that isn't UTF-8") from None
    branch = reference.removeprefix(_BRANCH_PREFIX)
    if branch == reference or not branch:
        raise GitUnavailable("git answered with something other than a branch")
    return branch


def _is_confirmed_non_repository(root: Path, environ: Mapping[str, str]) -> bool:
    """No `.git` entry in `root` or an ancestor, and neither `GIT_DIR` nor `GIT_WORK_TREE` set. A folder that
    can't be searched is not a confirmation."""
    if any(name in environ for name in _NOT_REPOSITORY_ENVIRONMENT):
        return False
    try:
        return not any((candidate / ".git").exists() for candidate in (root, *root.parents))
    except OSError:
        raise GitUnavailable("a folder above the project can't be searched") from None


def check_main_line(
    root: Path, recorded: str | None, *, environ: Mapping[str, str] = os.environ
) -> MainLineCheck:
    """Whether a seal in the project at `root` is on its main line `recorded` (FR-023)."""
    try:
        branch = current_branch(root, environ=environ)
    except GitUnavailable as unavailable:
        return MainLineCheck((_git_unavailable(unavailable.reason),))
    if branch is NOT_A_REPOSITORY:
        return MainLineCheck(())
    if not recorded:
        return MainLineCheck((_main_line_unset(),))
    if branch != recorded:
        return MainLineCheck((_not_main_line(recorded, detached=branch is None),))
    return MainLineCheck(())


def _finding(code: str, message: str, **fields: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": Severity.error, "subject": _SUBJECT, "message": message, **fields}
    )


def _git_unavailable(reason: str) -> Finding:
    return _finding(
        GIT_UNAVAILABLE,
        f"The current branch is unknown, as {reason}, so the seal is refused.",
        action="Install git, or fix the repository so that `git symbolic-ref HEAD` works, then seal again.",
    )


def _main_line_unset() -> Finding:
    return _finding(
        MAIN_LINE_UNSET,
        "No main line is recorded in storage.main_line, so a seal in git is refused.",
        path="design/product.yaml",
        action="Run benchhand setup to record the current branch as the main line.",
    )


def _not_main_line(recorded: str, *, detached: bool) -> Finding:
    where = "HEAD is detached" if detached else "The current branch is another branch"
    message = f"{where}, not the main line {recorded}; a version is sealed only on the main line."
    return _finding(NOT_MAIN_LINE, message)
