# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Strict reads, for the seal's recovery: a file is there, confirmed absent, or indeterminate (spec 003, FR-060;
review of PR #598, lead ruling of fix round 2).

Recovery removes what it judges gone, so it must never take a read that failed for another reason as an absence.
`strictly` runs one look at the file system and sorts its failure: `FileNotFoundError` and `NotADirectoryError` are
`Absent`; every other `OSError` (`EACCES`, `EIO`, a file that isn't a regular one, one over its cap) is
`Indeterminate`, with the path and the errno, and recovery then refuses and removes nothing. Every read recovery's
plan makes goes through `strictly`: the manifests, `build.json`, the claims, the intents, and each read of the
bundle verification (`verify.verify_bundle_strict`). The lenient readers of every other caller are unchanged.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

from benchhand_core.storage.inside import read_regular, sha256_regular


class Absent(Exception):  # noqa: N818 - an outcome of a read, not an error of the program
    """The file system confirmed that nothing stands at `path`."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} is absent")
        self.path = path


class Indeterminate(Exception):  # noqa: N818 - an outcome of a read, not an error of the program
    """A look at `path` failed for another reason than its absence, so what stands there is unknown."""

    def __init__(self, path: Path, error: OSError) -> None:
        self.path = Path(os.fsdecode(error.filename)) if error.filename else path
        self.errno = error.errno
        self.errno_name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        super().__init__(f"{self.path} couldn't be read ({self.errno_name})")


def strictly[T](kind: str, path: Path, look: Callable[[], T]) -> T:
    """Run `look`, one `kind` of look at `path` (`read`, `hash`, `stat`, `list`), sorting its failure into `Absent`
    or `Indeterminate`."""
    try:
        return look()
    except (FileNotFoundError, NotADirectoryError):
        raise Absent(path) from None
    except OSError as error:
        raise Indeterminate(path, error) from None


def read_strict(path: Path, cap: int) -> bytes:
    """The bytes of the regular file `path`, at most `cap`."""
    return strictly("read", path, lambda: read_regular(path, cap))


def sha256_strict(path: Path) -> str:
    """The sha256 of the regular file `path`, streamed."""
    return strictly("hash", path, lambda: sha256_regular(path))


def lstat_strict(path: Path) -> os.stat_result:
    """The status of `path` itself, a link not followed."""
    return strictly("stat", path, lambda: os.lstat(path))


def list_strict(folder: Path) -> list[str]:
    """The names in `folder`, sorted."""
    return strictly("list", folder, lambda: sorted(os.listdir(folder)))


def exists_strict(path: Path) -> bool:
    """Whether anything stands at `path`, a link included; False only when that is confirmed."""
    try:
        lstat_strict(path)
    except Absent:
        return False
    return True


def names_strict(folder: Path) -> list[str]:
    """The names in `folder`, sorted; none when the folder is confirmed absent."""
    try:
        return list_strict(folder)
    except Absent:
        return []
