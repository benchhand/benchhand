# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What migrate() may read under hw/: every file, found by a walk whose errors are fatal, without OS and tool
junk, sealed history, or the service's own lock and temporary files.

A symbolic link whose target resolves outside the project refuses the record (`migrate.symlink_outside`):
validating the migrated copy would read through it. A symbolic link to a directory is refused outright
(`migrate.unsupported_layout`), so no link nested under one goes unchecked. The service reads no file once
the scan reports either.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.store import project_file, read_bounded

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
    target = link.resolve()
    if target == root or root in target.parents:
        if target.is_dir():
            return error(
                "migrate.unsupported_layout",
                relative,
                f"this symbolic link points to a directory, {target}; the migration does not walk one",
                action="Replace the link with a copy of the directory, then migrate again; nothing changed.",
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


def scan(root: Path, folder: str = documents.LEGACY) -> tuple[Inventory, list[Finding]]:
    """The inventory of `root`/`folder` (hw/ unless named), and a refusal per symbolic link that leaves the
    project. Raises ScanError when a directory cannot be listed, so no subtree is silently left out."""
    root = root.resolve()
    files: list[str] = []
    links: set[str] = set()
    findings: list[Finding] = []
    try:
        for directory, directories, names in os.walk(root / folder, onerror=_fail):
            here = Path(directory)
            for name in sorted([*directories, *names]):
                path = here / name
                relative = path.relative_to(root).as_posix()
                if is_junk(PurePosixPath(relative)) or is_own(name):
                    if name in directories:
                        directories.remove(name)
                    continue
                if path.is_symlink():
                    links.add(relative)
                    outside = _outside(root, path, relative)
                    if outside is not None:
                        findings.append(outside)
                if name in names or (path.is_symlink() and not path.is_dir()):
                    files.append(relative)
    except OSError as failure:
        where = Path(failure.filename or root / folder)
        relative = where.relative_to(root).as_posix() if root in where.parents else folder
        raise ScanError(relative, failure.strerror or str(failure)) from failure
    return Inventory(tuple(sorted(files)), frozenset(links)), findings


MAX_COPY_BYTES = 512 * 1024 * 1024
"""The bytes the dry run's validation copy may hold in all (CWE-400): a large honest record can't fill the temporary
volume. Past it the copy stops with `migrate.copy_too_large`, before the file that would pass it is copied whole.
The count is of the bytes the copy holds, each file's rewritten bytes in place of its own where a rule changed it.
A large file that no record document names (a motion capture, a scan) is held as an empty file of the same name, so
it takes no bytes: see `_stands_in`."""
_CHUNK = 1024 * 1024
_STAND_IN_OVER = 1024 * 1024
"""A file above this many bytes that is no record document and that no record document cites is not copied whole."""
_RECORD_TEXT = (
    ".yaml",
    ".yml",
    ".csv",
)  # the record's documents: read by name, never cited, always copied whole
_CITING_MAX = 16 * 1024 * 1024  # the most bytes of one record document read to find the files it names


def _over_budget(relative: str) -> RecordError:
    return RecordError(
        relative,
        f"the validation copy would pass {MAX_COPY_BYTES:,} bytes with this file; the dry run copies every record "
        "document, every file a record document names and every file under 1 MiB, outside sealed history",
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


def _citing_text(root: Path, inventory: Inventory, rewritten: Mapping[str, bytes]) -> bytes:
    """The text of every record document the dry run copies (YAML and CSV, as rewritten), up to `_CITING_MAX` bytes
    of each: where a file is named. A document that can't be read here is left out, and the copy loop reports it. A
    file named only past the cap reads as uncited, so it is held empty and the validation finds it differs: a refusal."""
    texts: list[bytes] = []
    for relative in inventory.readable():
        if not relative.endswith(_RECORD_TEXT):
            continue
        if relative in rewritten:
            texts.append(rewritten[relative][:_CITING_MAX])
            continue
        try:
            source = project_file(root, relative)
            if stat.S_ISREG(source.lstat().st_mode):
                with source.open("rb") as reader:
                    texts.append(reader.read(_CITING_MAX))
        except (OSError, RecordError):
            continue
    return b"\n".join(texts)


class _Citations:
    """Whether a record document names a file: its path below hw/ (a project path `hw/...` holds it) appears in the
    text of the record's documents. The text is read once, on the first large file. A name found by chance only keeps
    a file whole, which is the safe side."""

    def __init__(self, root: Path, inventory: Inventory, rewritten: Mapping[str, bytes]) -> None:
        self._args = (root, inventory, rewritten)
        self._text: bytes | None = None

    def names(self, relative: str) -> bool:
        if self._text is None:
            self._text = _citing_text(*self._args)
        below = PurePosixPath(relative).relative_to(documents.LEGACY).as_posix()
        return below.encode("utf-8") in self._text


def _stands_in(source: Path, relative: str, citations: _Citations) -> bool:
    """Whether the validation copy holds `source` as an empty file of its name: it is above `_STAND_IN_OVER` bytes,
    it is no record document, and no record document names it. Nothing the validator reads is
    left out: it reads the record documents by name, and a file only where a document cites it (an evidence cell, a
    STEP artifact), so a file nothing cites is never opened. The name stays, so the copy still holds every file."""
    if relative.endswith(_RECORD_TEXT) or source.lstat().st_size <= _STAND_IN_OVER:
        return False
    return not citations.names(relative)


def copy_for_validation(
    root: Path, inventory: Inventory, target: Path, rewritten: Mapping[str, bytes] | None = None
) -> None:
    """Copy every file of `inventory` outside sealed history to `target`, a fresh project root, each from
    hw/ to its place under design/ (`copied`). The dry run copies each whole, except a large file nothing cites
    (`_stands_in`), which it holds empty: what validation reads is found by validating, so a file a record
    document names is never left out. Each is resolved
    inside the project first, as the record reader resolves it (`project_file`): one that resolves outside it now,
    though the scan found it inside, gives `record.path_refused`. A symbolic link becomes a copy of the file it
    resolves to, so the copy holds no link out of itself. Anything that resolves to other than a regular file is
    `migrate.copy_failed` before it is opened. A record YAML file is read bounded (`read_bounded`), so one past
    `record.yaml_max_bytes` gives RecordTooLargeError unread; any other file, which may be a large binary the
    record cites, is streamed. `rewritten` maps a path to the bytes a rule changed it to, which the copy holds in
    place of the file's own. The copy holds at most `MAX_COPY_BYTES` in all, rewritten bytes included
    (`migrate.copy_too_large`); a failed read or write is an OSError."""
    (target / documents.DESIGN).mkdir(parents=True)
    budget = MAX_COPY_BYTES
    citations = _Citations(root, inventory, rewritten or {})
    for relative in [*inventory.readable(), *sorted(inventory.links - set(inventory.files))]:
        if is_sealed(relative):
            continue
        source, copy = project_file(root, relative), target / copied(relative)
        copy.parent.mkdir(parents=True, exist_ok=True)
        changed = (rewritten or {}).get(relative)
        if (
            changed is None
            and stat.S_ISREG(source.lstat().st_mode)
            and _stands_in(source, relative, citations)
        ):
            copy.write_bytes(b"")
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
