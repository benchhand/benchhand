# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Re-hash a built version's folder against its manifest before anything of it is read (audit G3; ADR-0026,
amendment of 2026-12-16).

`verified_snapshot` hashes every file the manifest's `files` lists. It keeps each record snapshot file (`record/`)
as the bytes it hashed, and the snapshot is parsed from those bytes, never read again. A file written after the
check is never read. A listed binary the clone lacks, absent or an LFS pointer to its sha256, is not assessed, as
`version.bytes_absent` reads one. These fail the check:

- a key that isn't a plain path below the folder, or that names an entry on disk in another case, as an alias on a
  case-insensitive volume does, checked before the binary exemption;
- a listed file that is missing, doesn't read or differs;
- a symbolic link anywhere in the folder, the folder itself included, refused before it is followed: a seal writes
  regular files only;
- a file in the snapshot that the manifest doesn't list, unless it is OS or tool junk (`is_junk`, which the
  guideline loader skips too).
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from benchhand_core.record.evidence.digest import MANIFEST
from benchhand_core.record.evidence.source import UNLISTED, FileSource, FixedFiles
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.inside import FileOverCapError, PathOutsideRootError
from benchhand_core.storage.verify import LFS_POINTER_CAP, is_lfs_pointer_to

__all__ = ["VerifiedFolder", "VersionFolderMismatchError", "refuse_links", "verified_snapshot"]

SNAPSHOT = "record"
LINKED = "is a symbolic link, which a sealed version never holds"


class VersionFolderMismatchError(Exception):
    """The version folder doesn't match its manifest: `path` is the first file or folder that doesn't, and `why`
    says how."""

    def __init__(self, path: str, why: str) -> None:
        super().__init__(f"{path} {why}")
        self.path = path
        self.why = why


def refuse_links(source: FileSource, paths: Iterable[str]) -> None:
    """Refuse each entry of `paths` of a version folder that is a symbolic link, by lstat and never followed: a seal
    writes regular files only. A probe that fails refuses its path too."""
    for path in paths:
        try:
            linked = source.is_symlink(path)
        except OSError as error:
            raise VersionFolderMismatchError(path, f"does not read: {error}") from None
        if linked:
            raise VersionFolderMismatchError(path, LINKED)


def _plain(key: str) -> bool:
    """Whether `key` is a relative POSIX path with no empty, `.` or `..` part, no backslash and no NUL."""
    if not key or "\\" in key or "\0" in key:
        return False
    return all(part not in ("", ".", "..") for part in key.split("/"))


@dataclass
class _Check:
    """One check of the version folder `folder` of `source`: the snapshot bytes it hashed, and the listing of each
    folder it read for the alias rule, which it lists once."""

    source: FileSource
    folder: str
    held: dict[str, bytes] = field(default_factory=dict)
    over_cap: list[str] = field(default_factory=list)
    listings: dict[str, frozenset[str] | None] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)

    def _names(self, path: str) -> frozenset[str] | None:
        if path not in self.listings:
            try:
                self.listings[path] = frozenset(self.source.names(path))
            except (OSError, PathOutsideRootError):  # absent, no folder or refused: the hash names it
                self.listings[path] = None
        return self.listings[path]

    def alias(self, key: str) -> bool:
        """Whether a part of `key` is absent from the folder above it but stands there in another case."""
        parent = self.folder
        for part in key.split("/"):
            names = self._names(parent)
            if names is None:
                return False
            if part not in names:
                return part.casefold() in {name.casefold() for name in names}
            parent = f"{parent}/{part}"
        return False

    def _sha256(self, key: str, path: str) -> str:
        """The sha256 of the file `path`; a snapshot file's bytes are kept as hashed, or, past the text cap, its
        name only, streamed."""
        if PurePosixPath(key).parts[0] != SNAPSHOT:
            return self.source.sha256(path)
        try:
            data = self.source.read(path, MAX_TEXT_BYTES)
        except FileOverCapError:
            self.over_cap.append(path)
            return self.source.sha256(path)
        self.held[path] = data
        return hashlib.sha256(data).hexdigest()

    def _pointer_to(self, path: str, sha256: str) -> bool:
        try:
            return is_lfs_pointer_to(self.source.read(path, LFS_POINTER_CAP), sha256)
        except (OSError, PathOutsideRootError):
            return False

    def confirm(self, key: str, sha256: str, *, binary: bool) -> None:
        """Confirm the listed file `key`; VersionFolderMismatchError when it doesn't confirm."""
        if not _plain(key):
            raise VersionFolderMismatchError(
                f"{self.folder}/{MANIFEST}", f"lists {key!r}, which isn't a plain path below the version"
            )
        if self.alias(key):
            raise VersionFolderMismatchError(
                f"{self.folder}/{MANIFEST}",
                f"lists {key!r}, which names an entry of the version in another case",
            )
        path = f"{self.folder}/{key}"
        try:
            actual = self._sha256(key, path)
        except (FileNotFoundError, NotADirectoryError):
            if binary:
                return
            raise VersionFolderMismatchError(path, "is listed but missing") from None
        except (OSError, PathOutsideRootError) as error:  # a refused path, or no regular file
            raise VersionFolderMismatchError(path, f"does not read: {error}") from None
        if actual == sha256:
            self.hashes[path] = actual
        elif not (binary and self._pointer_to(path, sha256)):
            raise VersionFolderMismatchError(path, "changed after it was sealed")

    def _below(self, rel: str) -> PurePosixPath:
        return PurePosixPath(rel.removeprefix(self.folder).lstrip("/"))

    def walk(self, listed: Collection[str]) -> None:
        """Refuse any link in the version folder, the folder itself included, before anything is followed: a seal
        writes regular files only. Refuse too a snapshot file the manifest doesn't list, unless it is junk. A junk
        folder isn't entered, so a link inside one is not seen, an accepted gap: every reader skips junk."""
        refuse_links(self.source, [self.folder])
        unreadable: list[str] = []
        try:
            for rel, folders, names in self.source.walk(self.folder, unreadable.append):
                refuse_links(self.source, [f"{rel}/{name}" for name in [*folders, *names]])
                below = self._below(rel)
                folders[:] = [name for name in folders if not is_junk(below / name)]
                stray = [name for name in names if (below / name).as_posix() not in listed]
                stray = [
                    name for name in stray if below.parts[:1] == (SNAPSHOT,) and not is_junk(below / name)
                ]
                if stray:
                    raise VersionFolderMismatchError(
                        f"{rel}/{stray[0]}", f"isn't listed in the version's {MANIFEST}"
                    )
        except PathOutsideRootError:
            raise VersionFolderMismatchError(self.folder, "resolves outside the project") from None
        if unreadable:
            raise VersionFolderMismatchError(unreadable[0], UNLISTED)


@dataclass(frozen=True)
class VerifiedFolder:
    """A version folder that matched its manifest: its record snapshot as the bytes the check hashed, each listed
    snapshot file by its project path, and the sha256 of each listed file whose bytes matched, which a later read
    of the same call takes rather than hashing the file again."""

    snapshot: FixedFiles
    hashes: Mapping[str, str]


def verified_snapshot(source: FileSource, folder: str, data: Mapping[str, Any]) -> VerifiedFolder:
    """The version folder `folder` of `source`, whose manifest parsed to `data`, checked against it: no link, then
    no unlisted snapshot file, then each listed file. VersionFolderMismatchError, naming the first problem, when
    the folder doesn't match the manifest."""
    files: Mapping[str, str] = data.get("files") or {}
    binaries = {key for key in data.get("binaries") or () if not key.startswith(f"{SNAPSHOT}/")}
    check = _Check(source, folder)
    check.walk(files)
    for key, sha256 in sorted(files.items()):
        check.confirm(key, sha256, binary=key in binaries)
    return VerifiedFolder(FixedFiles(check.held, over_cap=check.over_cap), check.hashes)
