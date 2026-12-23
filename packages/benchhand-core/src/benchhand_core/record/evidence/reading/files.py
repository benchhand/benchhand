# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state of a file a built version cites (see `record.evidence.reader`)."""

from __future__ import annotations

import posixpath
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import (
    FileState,
)
from benchhand_core.record.evidence.digest import (
    SOURCES_DIR,
)
from benchhand_core.record.evidence.names import safe_name
from benchhand_core.record.evidence.paths import (
    LEGACY_ROOT,
    SEALED_ROOT,
    SEALED_ROOTS,
    PathQuery,
    ProbedEntry,
    claim_version_root,
    disposition_queries,
    entry_queries,
)
from benchhand_core.record.evidence.source import (
    UNLISTED,
    FileSource,
    SealedNotReadError,
    WorkingTree,
)
from benchhand_core.record.evidence.view import RecordView
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
)
from benchhand_core.storage.legacy import (
    PATH_REFUSED,
    LegacyPathRefusedError,
    LegacyTree,
)

MISSING = "is missing"


# The placeholder path of a refused name. A real file with this exact name would be shadowed by it: accepted
# gap (ADR-0026), only a crafted name can trigger it.
UNSAFE_SOURCE = f"{SOURCES_DIR}/<a source name that is not valid UTF-8>"


# Why a cited file under hw/ is not read: its path is refused, or the legacy record is not read.
REFUSED = f"is refused ({PATH_REFUSED})"


NOT_LEGACY = f"lies under {LEGACY_ROOT}/, which is read only with legacy_record"


def file_state(root: Path, path: str, tree: LegacyTree | None = None) -> FileState:
    """`_file_state` of the working tree at `root`; a file under hw/ is read through `tree`, so a link on its path
    is refused (storage.path_refused); with no tree it is not read."""
    return _file_state(WorkingTree(root, tree), path)


def _file_state(source: FileSource, path: str) -> FileState:
    """The sha256 of the regular file at the project path `path`, or why it cannot be read: an unnormalized
    path, one that resolves outside the project, a file that is not regular, a manifest or result.json past the
    text cap, or a missing one (evidence.py:1261). The file is read once."""
    inside_record = path.startswith((f"{documents.DESIGN}/", *(f"{root}/" for root in SEALED_ROOTS)))
    if not inside_record or "\\" in path or posixpath.normpath(path) != path:
        shown = " or ".join(f"{folder}/" for folder in (documents.DESIGN, SEALED_ROOT, LEGACY_ROOT))
        return FileState(problem=f"is not a normalized path inside {shown}")
    try:
        return FileState(sha256=source.inventory_sha256(path))
    except (FileNotFoundError, NotADirectoryError):
        return FileState(problem=MISSING)
    except SealedNotReadError:
        return FileState(problem=NOT_LEGACY)
    except LegacyPathRefusedError:
        return FileState(problem=REFUSED)
    except PathOutsideRootError:
        return FileState(problem="resolves outside the project")
    except NotRegularFileError:
        return FileState(problem="is not a regular file")
    except FileOverCapError as error:
        return FileState(problem=f"is larger than {error.cap} bytes")
    except OSError:
        return FileState(problem="does not read")


def _sources(source: FileSource, *, strict: bool = False) -> tuple[list[str], bool, list[str]]:
    """(every file below the sources directory (evidence.py:1306-1313), whether the walk met an unsafe name, the
    folders below it that exist and do not list, which the inventory then refuses). `strict` raises OSError for
    such a folder instead. A sources directory that resolves outside the project, or can't be resolved, is not
    listed: it is itself the one path returned, which the inventory then refuses. A file or folder whose name
    `safe_name` refuses is not listed or entered; the walk reports it, and `_acceptance_files` records
    `UNSAFE_SOURCE`, which the inventory refuses."""
    found: list[str] = []
    unsafe = False
    unlisted: list[str] = []
    try:
        for rel, folders, names in source.walk(SOURCES_DIR, unlisted.append):
            refused = [name for name in (*folders, *names) if not safe_name(name)]
            folders[:] = [name for name in folders if safe_name(name)]
            found += [f"{rel}/{name}" for name in names if safe_name(name)]
            unsafe = unsafe or bool(refused)
    except PathOutsideRootError:
        return [SOURCES_DIR], False, []
    if strict and unlisted:
        raise OSError(f"{unlisted[0]} {UNLISTED}")
    return found, unsafe, unlisted


def ledger_queries(record: RecordView) -> set[PathQuery]:
    """Every path the evidence and findings ledgers cite, structured or in prose."""
    found: set[PathQuery] = set()
    for entry in record.evidence:
        found |= entry_queries(entry)
    for disposition in record.dispositions:
        found |= disposition_queries(disposition)
    return found


def _probed(source: FileSource, path: str) -> ProbedEntry:
    """What `source` holds at `path` by lstat (`EntryProbe`): a link is never followed. A path below hw/ without the
    legacy record is nothing, so hw/ is not opened; one that can't be probed is no folder, so it claims its root."""
    try:
        return "link" if source.is_symlink(path) else source.kind(path)
    except SealedNotReadError:
        return None
    except OSError:  # a refused or unreadable path: sealed_folder reports it where it reads it
        return "file"


def version_root(source: FileSource, version: str) -> str:
    """The sealed root that holds built `version`, a version label, chosen by `claim_version_root`: `.benchhand/sealed/`,
    else the prototype's hw/ when `source` reads it and the version lies there. A link or a file on the version's
    path claims its root, so `sealed_folder` refuses it there (`refuse_linked_version`), never another root."""
    return claim_version_root(lambda path: _probed(source, path), version).root
