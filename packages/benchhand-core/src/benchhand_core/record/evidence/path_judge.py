# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Judge each path a ledger cites against the project's filesystem and git: the observation half of the path
rules (prototype evidence_paths.py `ProjectPaths`, lines 112-163, at release.toml reference_commit 412b5d9).

`git` runs from `PATH` as argv, with a fixed timeout and `--` before every path. A git that does not answer in
time counts as unavailable, which refuses every unmanaged citation.

Only the reader calls this; the assessment reads the verdicts it returns
(benchhand_core.record.evidence.paths).
"""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from benchhand_core.record import documents
from benchhand_core.record.evidence.paths import (
    BUNDLE_KINDS,
    HOME,
    MACHINE,
    SCRATCH,
    SEALED_ROOTS,
    PathQuery,
    Verdict,
    project_location,
)
from benchhand_core.storage.inside import resolve_refusing_loops

GIT_TIMEOUT_S = 30
_UNAVAILABLE_ERRORS = (OSError, subprocess.TimeoutExpired)

_VERSION = re.compile(r"v[1-9][0-9]*")
# A relative citation names a file below the authored record, else a sealed bundle below a sealed root: hw/ is
# a fallback for recognised sealed history only, so a stale authored copy left under hw/ never stands in for a
# file missing from design/ (FR-005).
_RECORD_ROOTS = (f"{documents.DESIGN}/", *(f"{root}/" for root in SEALED_ROOTS))


@dataclass(frozen=True)
class GitView:
    """What git says about the project root. `not_worktree` is set when git confirmed the root is no work tree and no .git exists at it or above it,
    so only the layout and scratch rules apply; `unavailable` says why git could not be read (no git, an
    broken .git, a timeout), which refuses every unmanaged citation instead of letting it through."""

    not_worktree: bool = False
    unavailable: str | None = None


class GitUnavailableError(Exception):
    """git could not answer: it did not run, timed out or failed."""


def _git(root: Path, *args: str, paths: Iterable[str] = ()) -> subprocess.CompletedProcess[bytes]:
    """`git -C root args -- paths`, with `--` only when there are paths. subprocess.run kills the child at the timeout and raises TimeoutExpired."""
    env = {**os.environ, "LC_ALL": "C", "GIT_LITERAL_PATHSPECS": "1"}  # English messages; a path is no glob
    cited = list(paths)
    argv = ["git", "-C", str(root), *args, *(["--", *cited] if cited else [])]
    return subprocess.run(argv, capture_output=True, check=False, env=env, timeout=GIT_TIMEOUT_S)


def _git_marker(root: Path) -> str | None:
    """The first .git at `root` or an ancestor up to the filesystem root, the directories git's discovery
    walks; or why one could not be looked for. None when there is no .git anywhere."""
    start = root.resolve()
    for directory in (start, *start.parents):
        marker = directory / ".git"
        try:
            marker.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            return f"{marker} cannot be read: {error}"
        return f"{marker} exists"
    return None


def git_view(root: Path) -> GitView:
    """Observe git at `root` (evidence_paths.py:119-128). The prototype reads any git failure as "no work tree";
    here only a rev-parse that says so, with no .git at the root or above it, is. git says the same of a .git that
    does not resolve (a gitfile naming a missing directory: setup.c READ_GITFILE_ERR_NOT_A_REPO), which leaves git
    unavailable, as does any other failure, or a git that does not answer within `GIT_TIMEOUT_S`."""
    try:
        inside = _git(root, "rev-parse", "--is-inside-work-tree")
    except _UNAVAILABLE_ERRORS as error:
        return GitView(unavailable=f"git cannot run: {error}")
    stderr = inside.stderr.decode("utf-8", "replace").strip()
    if inside.returncode != 0 and "not a git repository" in stderr:
        marker = _git_marker(root)
        if marker is None:
            return GitView(not_worktree=True)
        return GitView(unavailable=f"git rev-parse failed: {stderr}, but {marker}")
    if inside.returncode != 0 or inside.stdout.strip() != b"true":
        return GitView(unavailable=f"git rev-parse failed: {stderr or inside.stdout.decode().strip()}")
    return GitView()


def _below_sealed_root(rel: str) -> tuple[str, ...] | None:
    """The path components of `rel` below `.benchhand/sealed/` or the prototype's hw/, None below neither."""
    parts = PurePosixPath(rel).parts
    for root in SEALED_ROOTS:
        root_parts = PurePosixPath(root).parts
        if parts[: len(root_parts)] == root_parts:
            return parts[len(root_parts) :]
    return None


def managed(rel: str) -> bool:
    """A record-managed result location: a sealed <kind>/<V>/... below `.benchhand/sealed/` (or below hw/, where the
    prototype left its history). A folder or file whose name starts with a dot is no sealed content."""
    below = _below_sealed_root(rel)
    if below is None or len(below) < 3 or any(part.startswith(".") for part in below):
        return False
    return below[0] in BUNDLE_KINDS and _VERSION.fullmatch(below[1]) is not None


class PathJudge:
    """The inside rule for one project root (evidence_paths.py:112)."""

    def __init__(self, root: Path, git: GitView, *, from_legacy: bool = False) -> None:
        self.root = Path(root).resolve()
        self.git = git
        self.from_legacy = from_legacy

    def _is_tracked(self, rel: str) -> bool:
        """Whether git tracks `rel`, or a file below it. subprocess errors (a timeout, no git) and a failed
        `ls-files` propagate as GitUnavailableError."""
        try:
            listed = _git(self.root, "ls-files", "-z", paths=[rel])
        except _UNAVAILABLE_ERRORS as error:
            raise GitUnavailableError(f"git cannot run: {error}") from error
        if listed.returncode != 0:
            stderr = listed.stderr.decode("utf-8", "replace").strip()
            raise GitUnavailableError(f"git ls-files failed: {stderr}")
        return bool(listed.stdout.strip(b"\0"))

    def judge(self, query: PathQuery) -> Verdict:
        """evidence_paths.py:135 `judge`. A structured path that does not exist is not refused here: the
        inventory reports it missing."""
        cited = query.cited
        if cited.startswith("~"):
            return Verdict(None, HOME)
        written = written_scratch(self.root, cited)
        if written is not None:
            return written
        try:
            full = _cited_target(self.root, query, from_legacy=self.from_legacy)
        except (RuntimeError, OSError):  # Python 3.12 raises RuntimeError resolving a link loop
            return Verdict(cited, "cannot be resolved")
        location = project_location(self.root, cited, full)
        if location.problem is not None or location.rel is None:
            return Verdict(location.rel, location.problem)
        rel = location.rel
        is_managed = managed(rel)
        if not full.exists():
            return Verdict(rel, None if query.structured else "does not exist", is_managed)
        if is_managed or self.git.not_worktree:
            return Verdict(rel, None, is_managed)
        if self.git.unavailable is not None:
            return Verdict(
                rel, f"cannot be checked against git ({self.git.unavailable}) and is not a record result"
            )
        try:
            tracked = self._is_tracked(rel)
        except GitUnavailableError as error:
            self.git = GitView(unavailable=str(error))  # no further git call in this observation
            return Verdict(rel, f"cannot be checked against git ({error}) and is not a record result")
        if not tracked:
            return Verdict(rel, "is not tracked by git and not a record result")
        return Verdict(rel, None, is_managed)


def written_scratch(root: Path, cited: str) -> Verdict | None:
    """The scratch verdict of `cited` as written, normalized but never resolved: a path written below `.benchhand/`
    outside `sealed/`, or in another scratch folder, is scratch wherever a link there leads, so a link can't make
    it the record (FR-012). None when the written path lies in no scratch folder."""
    lexical = PurePosixPath(posixpath.normpath(posixpath.join(root.as_posix(), cited)))
    location = project_location(PurePosixPath(root.as_posix()), cited, lexical)
    return Verdict(location.rel, SCRATCH) if location.problem == SCRATCH else None


def cited_candidates(query: PathQuery) -> list[str]:
    """The project paths `query` may name, in the order they are tried: the cited path itself, then for a path
    token of prose the same path below design/ and, when it is a managed result, below the sealed root."""
    cited = query.cited
    candidates = [cited]
    if not query.structured and not cited.startswith(("/", "..", ".cad-work", f"{MACHINE}/", *_RECORD_ROOTS)):
        candidates.append(f"{documents.DESIGN}/{cited}")
        candidates += [f"{root}/{cited}" for root in SEALED_ROOTS if managed(f"{root}/{cited}")]
    return candidates


def _cited_target(root: Path, query: PathQuery, *, from_legacy: bool = False) -> Path:
    """The path `query` names below `root`, resolved: the first of its spellings that exists, or the cited path
    itself. With `from_legacy` each spelling below design/ is the file at its place under hw/, where the
    prototype record lies. RuntimeError or OSError when a spelling can't be resolved."""
    place = documents.legacy if from_legacy else str
    resolved = [resolve_refusing_loops(root / place(c)) for c in cited_candidates(query)]
    return next(
        (found for found in resolved if found.exists()), resolve_refusing_loops(root / place(query.cited))
    )


def judge_all(
    root: Path, queries: Iterable[PathQuery], *, from_legacy: bool = False
) -> dict[PathQuery, Verdict]:
    judge = PathJudge(root, git_view(root), from_legacy=from_legacy)
    return {query: judge.judge(query) for query in sorted(queries, key=lambda q: (q.cited, q.structured))}
