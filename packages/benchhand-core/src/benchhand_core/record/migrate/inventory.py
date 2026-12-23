# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What migrate() may read under hw/: every file, found by a walk whose errors are fatal, without OS and tool
junk, sealed history, or the service's own lock and temporary files.

A symbolic link whose target resolves outside the project refuses the record (`migrate.symlink_outside`):
validating the migrated copy would read through it. A symbolic link to a directory is refused outright
(`migrate.unsupported_layout`), so no link nested under one goes unchecked, and so is a link to no file. The service
reads no file once the scan reports any of them.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.store import project_file, read_bounded
from benchhand_core.storage.inside import FileOverCapError, read_regular

# Version snapshots, check bundles and releases are sealed: their bytes are what a digest or a seal states,
# so no rule rewrites them, even when they hold v2 forms.
SEALED = tuple(f"{documents.LEGACY}/{kind}" for kind in ("versions", "checks", "releases"))
LOCK_NAME = ".benchhand-migrate.lock"  # recovery state: the backup of the apply that holds the record
OWNER_NAME = ".benchhand-migrate.owner"  # the process running a migration or an undo now
TEMP_SUFFIX = ".benchhand-migrate.tmp"


class ScanError(Exception):
    """A directory under hw/ that could not be listed."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason

    def finding(self) -> Finding:
        return error(
            "migrate.scan_failed",
            self.path,
            f"cannot list this directory: {self.reason[:200]}; the migration reads every file under hw/",
            action="Fix the directory's permissions, then migrate again; nothing was changed.",
        )


def is_own(name: str) -> bool:
    """The service's lock and owner files, or a temporary file it writes beside a file it changes."""
    return name in (LOCK_NAME, OWNER_NAME) or name.endswith(TEMP_SUFFIX)


def is_sealed(path: str) -> bool:
    return any(path == sealed or path.startswith(f"{sealed}/") for sealed in SEALED)


def copied(path: str) -> str:
    """`path`, a file under hw/, at the place under design/ that a future apply copies it to."""
    return f"{documents.DESIGN}/{PurePosixPath(path).relative_to(documents.LEGACY).as_posix()}"


def matches(pattern: str, path: str) -> bool:
    """Whether `path` matches the glob `pattern`, segment by segment (* never crosses a /)."""
    parts, wanted = PurePosixPath(path).parts, PurePosixPath(pattern).parts
    return len(parts) == len(wanted) and all(map(fnmatchcase, parts, wanted))


@dataclass(frozen=True)
class Inventory:
    """Every file under hw/ that migrate() may read, project-relative with / separators, in name order."""

    files: tuple[str, ...]
    links: frozenset[str]  # the entries among them, and the directories, that are symbolic links

    def readable(self) -> tuple[str, ...]:
        return tuple(path for path in self.files if not is_sealed(path))


def _outside(root: Path, link: Path, relative: str) -> Finding | None:
    try:  # strictly, as the filesystem follows it: a link through a missing folder opens nothing
        target = link.resolve(strict=True)
    except OSError:
        target = link.parent / os.readlink(link)
        if target.resolve() == root or root in target.resolve().parents:
            return error(
                "migrate.unsupported_layout",
                relative,
                f"this symbolic link points to {os.readlink(link)}, which opens no file; the dry run copies the "
                "file a link points to",
                action="Point the link at a file of the project, or remove it, then migrate again; nothing "
                "changed.",
            )
        target = target.resolve()
    if target == root or root in target.parents:
        if target.is_dir():
            return error(
                "migrate.unsupported_layout",
                relative,
                f"this symbolic link points to a directory, {target}; the migration does not walk one",
                action="Replace the link with a copy of the directory, then migrate again; nothing changed.",
            )
        if not target.is_file():
            return error(
                "migrate.unsupported_layout",
                relative,
                f"this symbolic link points to {target}, which is not a file; the dry run copies the file a "
                "link points to",
                action="Point the link at a file of the project, or remove it, then migrate again; nothing "
                "changed.",
            )
        return None
    return error(
        "migrate.symlink_outside",
        relative,
        f"this symbolic link resolves to {target}, outside the project",
        action="Replace the link with a copy of what it points to, or move its target into the project, "
        "then migrate again; nothing was changed.",
    )


def _fail(failure: OSError) -> None:
    raise failure


@dataclass
class _Walk:
    """What a walk of the legacy folder has found so far."""

    root: Path
    files: list[str] = field(default_factory=list)
    links: set[str] = field(default_factory=set)
    findings: list[Finding] = field(default_factory=list)

    def entry(self, here: Path, name: str, directories: list[str], names: list[str]) -> None:
        """Take the entry ``name`` of directory ``here``: a junk or own entry is left out, and a directory of
        that kind is dropped from ``directories`` so the walk doesn't enter it."""
        path = here / name
        relative = path.relative_to(self.root).as_posix()
        if is_junk(PurePosixPath(relative)) or is_own(name):
            if name in directories:
                directories.remove(name)
            return
        if path.is_symlink():
            self.links.add(relative)
            outside = _outside(self.root, path, relative)
            if outside is not None:
                self.findings.append(outside)
        if name in names or (path.is_symlink() and not path.is_dir()):
            self.files.append(relative)


def scan(root: Path, folder: str = documents.LEGACY) -> tuple[Inventory, list[Finding]]:
    """The inventory of `root`/`folder` (hw/ unless named), and a refusal per symbolic link that leaves the
    project. Raises ScanError when a directory cannot be listed, so no subtree is silently left out."""
    root = root.resolve()
    walk = _Walk(root)
    try:
        for directory, directories, names in os.walk(root / folder, onerror=_fail):
            for name in sorted([*directories, *names]):
                walk.entry(Path(directory), name, directories, names)
    except OSError as failure:
        where = Path(failure.filename or root / folder)
        relative = where.relative_to(root).as_posix() if root in where.parents else folder
        raise ScanError(relative, failure.strerror or str(failure)) from failure
    return Inventory(tuple(sorted(walk.files)), frozenset(walk.links)), walk.findings


MAX_COPY_BYTES = 512 * 1024 * 1024
"""The bytes the dry run's validation copy may hold in all (CWE-400): a large honest record can't fill the temporary
volume. Past it the copy stops with `migrate.copy_too_large`, before the file that would pass it is copied whole.
The count is of the bytes the copy holds, each file's rewritten bytes in place of its own where a rule changed it.
A large file in a folder no validation rule reads (`UNREAD_FOLDERS`) is held as an empty file of its name, so it
takes no bytes: see `_stand_in`."""
_CHUNK = 1024 * 1024
_STAND_IN_OVER = 1024 * 1024
"""A file in an `UNREAD_FOLDERS` folder above this many bytes is held empty; one at or below it is copied whole."""
UNREAD_FOLDERS = frozenset({"motion"})
"""The closed allow-list of folders, each directly below hw/ (design/ in the copy), whose large files the validation
copy holds empty (docs/contract/record-migration.md, Dry run). A folder is on it only when no validation rule reads
a file in it by its bytes: the record reader opens fixed names and the parts/, decisions/ and
manufacturing/guidelines/ folders only; a fact's source artifact lies under manufacturing/sources/ or a part's
sources/ (Common.artifact_path, with no `..` part, and the scan refuses a linked folder); the anchor and the
downgrade rule read sealed history, which the copy doesn't hold, of a frozen record, which the dry run refuses before
it copies. The one rule that may open a file there is a verification evidence cell, which judges only that the file
is a regular file it can open (`evidence_cells._probe`): an empty file it can open gives the same verdict. Every
other file, a record document or a file whose folder is not on this list, is copied whole and counted."""


def _over_budget(relative: str) -> RecordError:
    return RecordError(
        relative,
        f"the validation copy would pass {MAX_COPY_BYTES:,} bytes with this file; the dry run copies every file "
        "under hw/ outside sealed history whole, except a file over 1 MiB in a folder no validation rule reads "
        f"({', '.join(f'{name}/' for name in sorted(UNREAD_FOLDERS))})",
        code="migrate.copy_too_large",
    )


def _not_regular(relative: str) -> RecordError:
    return RecordError(
        relative,
        "the validation copy cannot hold this file: it is not a regular file, such as a named pipe or a device; "
        "the dry run does not open one",
        code="migrate.copy_failed",
    )


def _stream(source: Path, copy: Path, relative: str, budget: int) -> int:
    """Copy the regular file `source` to `copy` in chunks, at most `budget` bytes; the bytes copied. Past the budget
    `migrate.copy_too_large` before the chunk that would pass it is written."""
    size = 0
    with source.open("rb") as reader, copy.open("wb") as writer:
        while chunk := reader.read(_CHUNK):
            size += len(chunk)
            if size > budget:
                raise _over_budget(relative)
            writer.write(chunk)
    return size


def _copy_file(source: Path, copy: Path, relative: str, budget: int, rewritten: bytes | None) -> int:
    """Copy `source`, the resolved place of `relative`, to `copy` within `budget` bytes; the bytes the copy holds.
    `rewritten`, when given, is written in place of the file's bytes. `source` is checked with lstat before it is
    opened: anything but a regular file is `migrate.copy_failed`, so a named pipe is never opened (it would block)."""
    if not stat.S_ISREG(source.lstat().st_mode):
        raise _not_regular(relative)
    if rewritten is not None:
        if len(rewritten) > budget:
            raise _over_budget(relative)
        copy.write_bytes(rewritten)
        return len(rewritten)
    if relative.endswith(".yaml"):
        data = read_bounded(source, relative)
        if len(data) > budget:
            raise _over_budget(relative)
        copy.write_bytes(data)
        return len(data)
    return _stream(source, copy, relative, budget)


def _stand_in(source: Path, copy: Path, relative: str) -> bool:
    """Hold `source`, the resolved place of `relative`, at `copy` as an empty file of its name, and say so, when it
    lies in an `UNREAD_FOLDERS` folder and is a regular file above `_STAND_IN_OVER` bytes. It is read first, as
    the evidence probe reads it (`read_regular`, `MAX_TEXT_BYTES`), so one that can't be read still refuses the copy; the name stays, so the copy still
    holds every file. Anything else is left to `_copy_file`: it is copied whole, or refused."""
    below = PurePosixPath(relative).relative_to(documents.LEGACY).parts
    if len(below) < 2 or below[0] not in UNREAD_FOLDERS:
        return False
    status = source.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_size <= _STAND_IN_OVER:
        return False
    try:  # read as the evidence probe reads it, so a file it would find unreadable still refuses the copy
        read_regular(source, MAX_TEXT_BYTES)
    except FileOverCapError:
        pass  # the probe doesn't read one past its cap either
    copy.write_bytes(b"")
    return True


def copy_for_validation(
    root: Path, inventory: Inventory, target: Path, rewritten: Mapping[str, bytes] | None = None
) -> None:
    """Copy every file of `inventory` outside sealed history to `target`, a fresh project root, each from
    hw/ to its place under design/ (`copied`). The dry run copies each whole, except a large file in a folder no
    validation rule reads (`UNREAD_FOLDERS`), which it holds empty (`_stand_in`). Each is resolved
    inside the project first, as the record reader resolves it (`project_file`): one that resolves outside it now,
    though the scan found it inside, gives `record.path_refused`. A symbolic link becomes a copy of the file it
    resolves to, found strictly (a link through a missing folder opens no
    file: `OSError`), so the copy holds no link out of itself. Anything that resolves to other than a regular file is
    `migrate.copy_failed` before it is opened. A record YAML file is read bounded (`read_bounded`), so one past
    `record.yaml_max_bytes` gives RecordTooLargeError unread; any other file, which may be a large binary the
    record cites, is streamed. `rewritten` maps a path to the bytes a rule changed it to, which the copy holds in
    place of the file's own. The copy holds at most `MAX_COPY_BYTES` in all, rewritten bytes included
    (`migrate.copy_too_large`); a failed read or write is an OSError."""
    (target / documents.DESIGN).mkdir(parents=True)
    budget = MAX_COPY_BYTES
    for relative in [*inventory.readable(), *sorted(inventory.links - set(inventory.files))]:
        if is_sealed(relative):
            continue
        (root / relative).resolve(
            strict=True
        )  # as the filesystem follows a link: through a missing folder it opens nothing
        source, copy = project_file(root, relative), target / copied(relative)
        copy.parent.mkdir(parents=True, exist_ok=True)
        changed = (rewritten or {}).get(relative)
        if changed is None and _stand_in(source, copy, relative):
            continue
        budget -= _copy_file(source, copy, relative, budget, changed)


def copy_complete(inventory: Inventory, target: Path) -> Finding | None:
    """A refusal when the copy at `target` does not hold exactly the files of `inventory` it should."""
    found_copy, _ = scan(target, documents.DESIGN)
    expected = {copied(path) for path in inventory.readable()} | {
        copied(link) for link in inventory.links if not is_sealed(link)
    }
    found = set(found_copy.files) | set(found_copy.links)
    if found == expected:
        return None
    missing, extra = sorted(expected - found), sorted(found - expected)
    return error(
        "migrate.scan_incomplete",
        documents.LEGACY,
        f"the validation copy differs from the files read: {len(missing)} missing (first {missing[:3]}), "
        f"{len(extra)} extra (first {extra[:3]})",
        action="Stop every other process that writes under hw/, then migrate again; nothing was changed.",
    )
