# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Streamed sha256 of the record tree, skipping OS and tool junk by one fixed rule set (spec 003, FR-009, FR-017,
FR-018, FR-063).

`snapshot` walks a record tree such as `design/` with plain pathlib and maps every file's path below the tree to
its sha256. Each file is read and hashed in full through `hashlib.file_digest` (`storage.inside.sha256_regular`):
no size, mtime or inode memo stands in for its bytes. `tree_sha256` is the sha256 of that map's canonical JSON,
so the same files give the same hash wherever the tree lies. `copy_snapshot` is `snapshot` of a private copy it
makes as it walks: each file is read once, copied and hashed from the same bytes, so a reader of the copy parses
exactly the bytes its digests name. The copy holds files only, with the folders their paths imply: a folder with no
record file in it isn't copied, as no digest names it.

Junk is skipped by `record.ignore.JUNK_PATTERNS` alone, never by git, a `.gitignore` or the user's global
excludes, so the same record gives the same snapshot in and outside git (FR-017). A junk folder hides everything
below it.

The walk refuses, with `TreeRefusedError` carrying the finding, rather than hash something that isn't the record:

- a link anywhere in the record tree, the tree folder itself included, whatever its target
  (`storage.path_refused`);
- anything but a regular file or a folder, such as a FIFO (`storage.path_refused`).

The build input hash and the seal's snapshot walk aren't built yet; both are to be built on this walk.

A folder that can't be listed and a file that can't be read raise `OSError`; nothing is skipped silently.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.inside import (
    NotRegularFileError,
    PathOutsideRootError,
    copy_regular,
    inside,
    sha256_regular,
)

PATH_REFUSED = "storage.path_refused"  # spec 003, FR-063

_SUBJECT = "record tree"
_PROJECT_PATH = (
    "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json#/$defs/ProjectPath"
)


class TreeRefusedError(OSError):
    """A record tree the walk refuses to hash; `finding` names the entry and why."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _finding(code: str, path: str, message: str, action: str | None = None) -> Finding:
    """An error finding about the project path `path`, which it names only when `path` is a valid project path."""
    fields: dict[str, object] = {
        "code": code,
        "severity": Severity.error,
        "subject": _SUBJECT,
        "message": message,
    }
    if not violations(_PROJECT_PATH, path):
        fields["path"] = path
    if action is not None:
        fields["action"] = action
    return Finding.model_validate(fields)


def _refused(path: str, why: str) -> TreeRefusedError:
    return TreeRefusedError(_finding(PATH_REFUSED, path, f"{path} {why}, so the record tree wasn't hashed."))


def _raise(error: OSError) -> None:
    raise error


def _root(project: Path, tree: str) -> Path:
    """The folder `tree`, a project-relative path, below `project`; refused when it or a folder above it, up to
    `project`, is a link, or when it resolves outside `project`."""
    parts = PurePosixPath(tree).parts
    for depth in range(1, len(parts) + 1):
        if project.joinpath(*parts[:depth]).is_symlink():
            raise _refused("/".join(parts[:depth]), "is a link")
    try:
        inside(project, tree)
    except PathOutsideRootError:
        raise _refused(tree, "resolves outside the project") from None
    return project.joinpath(*parts)


def _kept(top: Path, tree: str, relative: Path) -> bool:
    """Whether the entry `relative` below the tree root `top` is record; False for junk. A link is refused, a
    junk-named one too."""
    if (top / relative).is_symlink():
        raise _refused(f"{tree}/{relative.as_posix()}", "is a link")
    return not is_junk(relative)


def _digest(top: Path, tree: str, relative: Path) -> str:
    try:
        return sha256_regular(top / relative)
    except NotRegularFileError:
        raise _refused(f"{tree}/{relative.as_posix()}", "is not a regular file or folder") from None


def _walk(top: Path, tree: str) -> Iterator[Path]:
    """Each record file's path below the tree root `top`, folder by folder in sorted order; junk skipped."""
    for folder, folders, names in top.walk(on_error=_raise):
        below = folder.relative_to(top)
        folders[:] = sorted(name for name in folders if _kept(top, tree, below / name))
        for name in names:
            if _kept(top, tree, below / name):
                yield below / name


def snapshot(project: Path, tree: str = "design") -> dict[str, str]:
    """The sha256 of every record file below `project`/`tree`, keyed by its POSIX path below the tree and sorted;
    junk skipped. Raises `TreeRefusedError` for a link or a non-regular file."""
    top = _root(project, tree)
    files = {relative.as_posix(): _digest(top, tree, relative) for relative in _walk(top, tree)}
    return dict(sorted(files.items()))


def _copied(top: Path, tree: str, relative: Path, copy: Path) -> str:
    (copy / relative).parent.mkdir(parents=True, exist_ok=True)
    try:
        return copy_regular(top / relative, copy / relative)
    except NotRegularFileError:
        raise _refused(f"{tree}/{relative.as_posix()}", "is not a regular file or folder") from None


def copy_snapshot(project: Path, target: Path, tree: str = "design") -> dict[str, str]:
    """`snapshot(project, tree)` of the bytes copied to `target`/`tree`: every record file below `project`/`tree` is
    copied there, each file read once and hashed from the bytes copied, so the copy holds exactly the bytes its
    digests name. The copy holds only the files: `target`/`tree` itself and the folders their paths imply. A folder
    that holds no record file, empty or junk only, isn't copied, as the digests can't name it, so a model that looks
    for one never sees it (spec 016 FR-020). Junk is neither copied nor hashed; the refusals are `snapshot`'s.
    `target` is a folder that holds no `tree` yet."""
    top = _root(project, tree)
    copy = target.joinpath(*PurePosixPath(tree).parts)
    copy.mkdir(parents=True, exist_ok=True)
    files = {relative.as_posix(): _copied(top, tree, relative, copy) for relative in _walk(top, tree)}
    return dict(sorted(files.items()))


def record_paths(project: Path, tree: str = "design") -> tuple[str, ...]:
    """The keys of `snapshot(project, tree)`, sorted, with no file read: the walk and its refusals are the same."""
    top = _root(project, tree)
    paths: list[str] = []
    for relative in _walk(top, tree):
        if not (top / relative).is_file():  # a link was refused by the walk, so this is the entry itself
            raise _refused(f"{tree}/{relative.as_posix()}", "is not a regular file or folder")
        paths.append(relative.as_posix())
    return tuple(sorted(paths))


def tree_sha256(project: Path, tree: str = "design") -> str:
    """The sha256 of `snapshot(project, tree)` as canonical JSON: sorted keys, no spaces, UTF-8."""
    canonical = json.dumps(snapshot(project, tree), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
