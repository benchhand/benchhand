# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files the evidence reader reads, behind one seam (bead bhn-mol-opew.5; spec 013, FR-071).

The reader (`reader.py`) names every file by its project path, `design/...` for the authored record,
`.benchhand/sealed/...` for the sealed bundles and `hw/...` for the prototype's sealed history, and reads it only
through a `FileSource`. `WorkingTree` is the default: the project folder on disk, with `hw/` read through the
legacy tree. `FixedFiles` serves a fixed set of bytes, so a test, or the staged
recheck over a pinned snapshot, can assess exactly those bytes whatever the working tree holds.

A source reports a failure to read as the working tree does, so the reader fails closed the same way for every
source: `FileNotFoundError` (or `NotADirectoryError`) for an absent path, `NotRegularFileError` for a folder or
anything that is no regular file, `FileOverCapError` past a read cap, `PathOutsideRootError` for a path that
resolves outside the project and any other `OSError` for a file that does not read.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Protocol

from benchhand_core.record import documents
from benchhand_core.record.evidence.digest import MANIFEST
from benchhand_core.record.evidence.path_judge import cited_candidates, judge_all, managed
from benchhand_core.record.evidence.paths import (
    HOME,
    LEGACY_ROOT,
    OUTSIDE,
    PathQuery,
    Verdict,
    project_location,
)
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
    sha256_regular,
)
from benchhand_core.storage.legacy import EntryKind, LegacyTree


class FileReader(Protocol):
    """Read files and folders by project path. `LegacyTree`, which reads `hw/`, is one."""

    def read(self, path: str, cap: int, /) -> bytes:
        """The bytes of the regular file `path`, at most `cap` of them."""
        ...

    def kind(self, path: str, /) -> EntryKind | None:
        """Whether `path` is a file or a folder, None when it is absent."""
        ...

    def names(self, path: str, /) -> list[str]:
        """The entry names of the folder `path`, in name order."""
        ...


class FileSource(FileReader, Protocol):
    """What the evidence reader reads: every file by project path, and where the paths a ledger cites lie."""

    def inventory_sha256(self, path: str, /) -> str:
        """The sha256 of the regular file `path` as the inventory holds it: read once through the text cap when
        the file the path resolves to is a manifest.json or result.json, so a file collection refuses never
        enters the inventory; any other file streamed, with no size limit."""
        ...

    def sha256(self, path: str, /) -> str:
        """The sha256 of the regular file `path`, streamed with no size limit whatever its name: how packet
        collection hashes a file a bundle manifest lists that it does not parse."""
        ...

    def walk(
        self, folder: str, /, onerror: Callable[[str], None]
    ) -> Iterator[tuple[str, list[str], list[str]]]:
        """`os.walk` below the project folder `folder`, top down, with `followlinks=False`: each folder as its
        project path, the names of the folders and of the other entries in it. The caller prunes the list of
        folders to keep a folder from being entered. A link to a folder is listed as a folder and not entered.
        A folder that does not exist holds nothing; one that exists and does not list (`folder` a file
        included) is not yielded, and `onerror` is called with its project path. PathOutsideRootError when
        `folder` resolves outside the project or can't be resolved."""
        ...

    def is_link(self, path: str, /) -> bool:
        """Whether `path` is a symbolic link, which a folder walk does not enter and a guideline set may not be."""
        ...

    def is_symlink(self, path: str, /) -> bool:
        """Whether the entry `path` itself is a symbolic link, by lstat and never followed, under hw/ too: a sealed
        version folder holds none (ADR-0026, amendment of 2026-12-16). `is_link` answers False under hw/, where
        the legacy tree follows a link that stays inside hw/."""
        ...

    def verdicts(self, queries: Iterable[PathQuery], /) -> dict[PathQuery, Verdict]:
        """Where each cited path lies and whether the path rules accept it."""
        ...

    def unstored(self, path: str, /) -> str | None:
        """Why the project path `path` names no file or folder by its own spelling: a part of it, from the project
        root, is a link, or is found only by another spelling (another case or Unicode form); or a folder on it
        can't be listed. None when every part is listed by that exact name and none is a link, or `path` names
        nothing, which the read of it finds missing."""
        ...


UNLISTED = "does not list"
"""Why a folder that exists is not read: it cannot be listed."""


class SealedNotReadError(OSError):
    """A path under hw/ read from a working tree opened without the legacy record."""


TEXT_CAPPED = (MANIFEST, "result.json")
"""The file names the reader parses as text: wherever they are cited, they are read through the text cap."""


def _capped_sha256(tree: LegacyTree, path: str) -> str:
    """`inventory_sha256` of the file `path` under hw/, read through the legacy tree."""
    if PurePosixPath(path).name in TEXT_CAPPED:
        return hashlib.sha256(tree.read(path, MAX_TEXT_BYTES)).hexdigest()
    return tree.sha256(path)


def _sealed(path: str) -> bool:
    """Whether `path` lies in the prototype's sealed history under hw/, which only the legacy tree reads. A sealed
    bundle under `.benchhand/sealed/` is read as any file of the project."""
    return path == LEGACY_ROOT or path.startswith(f"{LEGACY_ROOT}/")


class WorkingTree:
    """The project folder `root` on disk. A file under hw/ is read through `legacy`, the legacy tree, or, with
    none, not at all (`SealedNotReadError`). The path rules judge a citation against the folder and git.

    With `from_legacy`, the record is the prototype's under hw/ with no design/: each design/ path is read at its
    place under hw/, through the legacy tree, and a walk below it names its entries by their design/ paths."""

    def __init__(self, root: Path, legacy: LegacyTree | None = None, *, from_legacy: bool = False) -> None:
        self.root = root
        self._legacy = legacy
        self._from_legacy = from_legacy
        self._listings: dict[Path, dict[str, bool]] = {}

    def _hw(self) -> LegacyTree:
        if self._legacy is None:
            raise SealedNotReadError(f"{LEGACY_ROOT}/ is read only with legacy_record")
        return self._legacy

    def _placed(self, path: str) -> str:
        """Where the project path `path` is read: at its place under hw/ for a design/ path of a legacy record."""
        return documents.legacy(path) if self._from_legacy else path

    def read(self, path: str, cap: int) -> bytes:
        path = self._placed(path)
        if _sealed(path):
            return self._hw().read(path, cap)
        return read_regular(inside(self.root, path), cap)

    def inventory_sha256(self, path: str) -> str:
        path = self._placed(path)
        if _sealed(path):
            return _capped_sha256(self._hw(), path)  # the legacy tree refuses a link on the path
        target = inside(self.root, path)  # the cap follows the name of the file a link resolves to
        if target.name in TEXT_CAPPED:
            return hashlib.sha256(read_regular(target, MAX_TEXT_BYTES)).hexdigest()
        return sha256_regular(target)

    def sha256(self, path: str) -> str:
        path = self._placed(path)
        if _sealed(path):
            return self._hw().sha256(path)  # the legacy tree refuses a link on the path
        return sha256_regular(inside(self.root, path))

    def kind(self, path: str) -> EntryKind | None:
        path = self._placed(path)
        if _sealed(path):
            return self._hw().kind(path)
        try:
            found = os.stat(self.root / path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        return "folder" if stat.S_ISDIR(found.st_mode) else "file"

    def names(self, path: str) -> list[str]:
        path = self._placed(path)
        if _sealed(path):
            return self._hw().names(path)
        return sorted(os.listdir(inside(self.root, path)))

    def walk(
        self, folder: str, /, onerror: Callable[[str], None]
    ) -> Iterator[tuple[str, list[str], list[str]]]:
        placed = self._placed(folder)
        if _sealed(placed):
            self._hw()  # nothing under hw/ is opened without the legacy record
        try:
            inside(self.root, placed)
        except OSError as error:  # a path that can't be resolved is refused as one that leaves the project
            raise PathOutsideRootError(folder) from error
        top = self.root / placed

        def shown(path: Path) -> str:
            inner = path.relative_to(top).as_posix()
            return folder if inner == "." else f"{folder}/{inner}"

        def unlisted(error: OSError) -> None:
            if not isinstance(error, FileNotFoundError):  # a folder removed during the walk held nothing
                onerror(shown(top if error.filename is None else Path(os.fsdecode(error.filename))))

        for directory, folders, names in os.walk(top, onerror=unlisted, followlinks=False):
            yield shown(Path(directory)), folders, names

    def is_link(self, path: str) -> bool:
        path = self._placed(path)
        return not _sealed(path) and (self.root / path).is_symlink()

    def is_symlink(self, path: str) -> bool:
        path = self._placed(path)
        if _sealed(path):
            self._hw()  # nothing under hw/ is looked at without the legacy record
        return (self.root / path).is_symlink()

    def verdicts(self, queries: Iterable[PathQuery]) -> dict[PathQuery, Verdict]:
        return judge_all(self.root, queries, from_legacy=self._from_legacy)

    def unstored(self, path: str) -> str | None:
        folder = self.root
        try:
            if _sealed(placed := self._placed(path)):
                self._hw()  # nothing under hw/ is read without the legacy record
            for part in placed.split("/"):
                linked = self._listing(folder).get(part)
                if linked is None:
                    os.lstat(folder / part)  # FileNotFoundError when no spelling names it
                    return "is named by another spelling than its own"
                if linked:
                    return "goes through a link"
                folder /= part
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as error:
            return f"can't be listed: {error}"
        return None

    def _listing(self, folder: Path) -> dict[str, bool]:
        """The entries of `folder` by name, each with whether it is a link, listed once for this source."""
        if folder not in self._listings:
            with os.scandir(folder) as entries:
                self._listings[folder] = {entry.name: entry.is_symlink() for entry in entries}
        return self._listings[folder]


# A stand-in project folder for the lexical location rule: a cited path is judged inside the project only when
# it lies below it.
_PROJECT = PurePosixPath("/pinned-project")


def _lexical(cited: str) -> PurePosixPath:
    return PurePosixPath(posixpath.normpath(posixpath.join(str(_PROJECT), cited)))


class FixedFiles:
    """A fixed set of files, project path to bytes: all that is read, whatever any folder holds. Nothing in it is a
    link, and every file in it counts as tracked, as a file of a pinned snapshot is. `over_cap` names files that are
    held but whose bytes, past the text cap, aren't kept: every read of one is refused as past the cap."""

    def __init__(self, files: Mapping[str, bytes], over_cap: Iterable[str] = ()) -> None:
        self._files = dict(files)
        self._over_cap = frozenset(over_cap)
        self._files.update(dict.fromkeys(self._over_cap, b""))  # held, so it is listed and is a file

    def _file(self, path: str) -> bytes:
        if path in self._over_cap:
            raise FileOverCapError(Path(path), MAX_TEXT_BYTES)
        if path in self._files:
            return self._files[path]
        if self.kind(path) == "folder":
            raise NotRegularFileError(f"{PurePosixPath(path).name}: not a regular file")
        raise FileNotFoundError(path)

    def read(self, path: str, cap: int) -> bytes:
        data = self._file(path)
        if len(data) > cap:
            raise FileOverCapError(Path(path), cap)
        return data

    def inventory_sha256(self, path: str) -> str:
        if PurePosixPath(path).name in TEXT_CAPPED:  # nothing in it is a link
            return hashlib.sha256(self.read(path, MAX_TEXT_BYTES)).hexdigest()
        return hashlib.sha256(self._file(path)).hexdigest()

    def sha256(self, path: str) -> str:
        return hashlib.sha256(self._file(path)).hexdigest()

    def kind(self, path: str) -> EntryKind | None:
        if path in self._files:
            return "file"
        return "folder" if any(held.startswith(f"{path}/") for held in self._files) else None

    def names(self, path: str) -> list[str]:
        prefix = f"{path}/"
        found = {
            held.removeprefix(prefix).split("/", 1)[0] for held in self._files if held.startswith(prefix)
        }
        if found:
            return sorted(found)
        if path in self._files:
            raise NotADirectoryError(path)
        raise FileNotFoundError(path)

    def walk(
        self, folder: str, /, onerror: Callable[[str], None]
    ) -> Iterator[tuple[str, list[str], list[str]]]:
        pending = [folder]
        while pending:
            current = pending.pop(0)
            try:
                names = self.names(current)
            except FileNotFoundError:
                continue
            except OSError:
                onerror(current)
                continue
            folders = [name for name in names if self.kind(f"{current}/{name}") == "folder"]
            yield current, folders, [name for name in names if name not in folders]
            pending += [f"{current}/{name}" for name in folders]

    def is_link(self, path: str) -> bool:
        return False

    def is_symlink(self, path: str) -> bool:
        return False

    def verdicts(self, queries: Iterable[PathQuery]) -> dict[PathQuery, Verdict]:
        ordered = sorted(queries, key=lambda query: (query.cited, query.structured))
        return {query: self._verdict(query) for query in ordered}

    def _exists(self, full: PurePosixPath) -> bool:
        return full.is_relative_to(_PROJECT) and self.kind(full.relative_to(_PROJECT).as_posix()) is not None

    def unstored(self, path: str) -> str | None:
        return None  # nothing in it is a link, and a path names a file only by its own spelling

    def _verdict(self, query: PathQuery) -> Verdict:
        """`PathJudge.judge` over the fixed files, with no git: a file that is held is tracked."""
        cited = query.cited
        if cited.startswith("~"):
            return Verdict(None, HOME)
        if cited.startswith("/"):  # no absolute path lies in a project that has no folder on disk
            return Verdict(None, OUTSIDE)
        fulls = [_lexical(candidate) for candidate in cited_candidates(query)]
        full = next((found for found in fulls if self._exists(found)), _lexical(cited))
        location = project_location(_PROJECT, cited, full)
        if location.problem is not None or location.rel is None:
            return Verdict(location.rel, location.problem)
        is_managed = managed(location.rel)
        if not self._exists(full):
            return Verdict(location.rel, None if query.structured else "does not exist", is_managed)
        return Verdict(location.rel, None, is_managed)
