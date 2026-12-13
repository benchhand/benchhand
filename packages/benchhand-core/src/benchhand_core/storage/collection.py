# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Garbage collection of the object store, from the manifests (spec 003, FR-034, FR-035, FR-068, SC-010;
research R4; ADR-0026).

`collect(layout)` removes the objects that nothing names. It works from the manifests on disk, never from the
state database, so it holds with the database deleted or unavailable. The roots are the sha256 values that these
name:

- every `manifest.json` under `sealed/`, a bundle's own manifest, and no manifest.json inside a bundle;
- every staged `build.json`, and every staged result manifest below a staged build's `results/` and
  `results.taken/`. Only a folder named by a `JobId` is a staged build, so a leftover `.removing-*`, `.bundle-*`
  or `.seal-*` folder, and a staged build that never wrote `build.json`, name nothing and block nothing;
- the borrowed parts of the record, an empty set until part sourcing lands.

An object goes only if no root names it, its link count is 1 and it is at least 24 hours old. A bundle's hard link
raises the count, and a put of bytes that are stored already renews the object's age, so a publisher's object is
safe between its put and its manifest. A manifest that can't be read, is too large or isn't one stops the
collection with `objects.manifest_unreadable`, and nothing is removed. A directory that can't be listed does the
same. There are no pins and no fence: collection holds the project lock (FR-069), as the seal that calls it does
(FR-068), and spec 004's job-service start doesn't call it.

`objects_index` and `object_uses` are rewritten from what the scan found, when the state database opens. They are
derived and never read here.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Container, Iterator
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BenchhandSealedBundleManifestManifestJson as BundleManifest,
)

from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import inside, read_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import judge_manifest
from benchhand_core.storage.state import StateDatabase, storage_registry

MANIFEST_UNREADABLE = "objects.manifest_unreadable"  # spec 003, data-model.md, Finding codes
MIN_AGE_SECONDS = 24 * 60 * 60  # FR-035: an unreferenced object younger than this stays

_OBJECT_NAME = re.compile(r"[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_RESULT_FOLDERS = ("results", "results.taken")


@dataclass(frozen=True)
class CollectionResult:
    """The sha256 of each object removed, sorted, and the findings of the run. A run that stopped on an unreadable
    manifest removed nothing and carries `objects.manifest_unreadable`."""

    removed: tuple[str, ...]
    findings: tuple[Finding, ...]


class ManifestUnreadableError(Exception):
    """A manifest, or a folder holding one, that the scan can't read."""

    def __init__(self, path: str, why: str) -> None:
        super().__init__(f"{path}: {why}")
        self.path = path
        self.why = why

    def finding(self) -> Finding:
        return Finding(
            code=MANIFEST_UNREADABLE,
            severity=Severity.error,
            path=_escaped(self.path),
            message=f"Garbage collection can't read {_escaped(self.path)} ({_escaped(self.why)}), so it removed nothing.",
            action="Restore the file from a copy or a Git checkout, or delete it, then collect again.",
        )


def _escaped(text: str) -> str:
    return _CONTROL.sub(lambda match: f"\\x{ord(match[0]):02x}", text)


def collect(layout: ProjectLayout, lock: ProjectLock | None = None) -> CollectionResult:
    """Remove each object that no manifest names, whose link count is 1 and that is at least 24 hours old.

    The project lock is the one passed down by a caller that holds it, or one taken for the call; a wait past its
    bound raises `StorageBusyError`. Nothing is removed when any manifest is unreadable."""
    with _locked(layout, lock) as held:
        try:
            uses = _named_objects(layout)
        except ManifestUnreadableError as unreadable:
            return CollectionResult((), (unreadable.finding(),))
        stored = _stored_objects(layout)
        removed = _remove_unneeded(layout, stored, uses.keys())
        survivors = {sha256: status for sha256, status in stored.items() if sha256 not in removed}
        findings = _refresh_index(layout, held, survivors, uses)
    return CollectionResult(tuple(sorted(removed)), findings)


@contextlib.contextmanager
def _locked(layout: ProjectLayout, lock: ProjectLock | None) -> Iterator[ProjectLock]:
    """The project lock: the one passed down, checked, or one taken here for the block."""
    if lock is None:
        with ProjectLock.hold(layout.root) as held:
            yield held
    else:
        lock.check(layout.root)
        yield lock


def _shown(layout: ProjectLayout, path: Path) -> str:
    return path.relative_to(layout.root).as_posix()


def _read(layout: ProjectLayout, path: Path, cap: int) -> bytes:
    """The bytes of the manifest at `path`, which must resolve inside the project and be a regular file."""
    try:
        return read_regular(inside(layout.root, path.relative_to(layout.root)), cap)
    except (OSError, ValueError) as error:  # PathOutsideRootError is a ValueError
        raise ManifestUnreadableError(_shown(layout, path), str(error)) from error


def _sealing_folders(layout: ProjectLayout, top: Path) -> Iterator[Path]:
    """Each folder at or below `top` that holds a `manifest.json`; the walk goes no deeper into one, so a file named
    `manifest.json` inside a bundle is no manifest. A `top` that isn't there holds none; a folder that can't be
    listed raises `ManifestUnreadableError`."""

    def walk_failed(error: OSError) -> None:
        shown = _shown(layout, Path(str(error.filename)))
        raise ManifestUnreadableError(shown, error.strerror or "can't be listed") from error

    if not os.path.lexists(top):
        return
    for folder, names, files in os.walk(top, onerror=walk_failed):
        if MANIFEST in files:
            names.clear()
            yield Path(folder)


def _bundle_names(layout: ProjectLayout, folder: Path) -> set[str]:
    path = folder / MANIFEST
    raw = _read(layout, path, MANIFEST_CAP)
    try:
        return set(BundleManifest.model_validate_json(raw).files.values())
    except ValueError as error:  # a ValidationError is a ValueError
        raise ManifestUnreadableError(_shown(layout, path), "isn't a bundle manifest") from error


def _build_names(layout: ProjectLayout, job_id: str) -> set[str]:
    """The sha256 of each output of the staged build `job_id`; none for a folder with no `build.json`."""
    path = layout.staged_build_manifest(job_id)
    if not os.path.lexists(path):
        return set()
    raw = _read(layout, path, MANIFEST_CAP)
    try:
        return set(judge_manifest(json.loads(raw), len(raw), job_id).outputs.values())
    except ValueError as error:  # a ValidationError and a JSONDecodeError are ValueErrors
        raise ManifestUnreadableError(_shown(layout, path), "isn't a staged build manifest") from error


def _staged_job_ids(layout: ProjectLayout) -> list[str]:
    """The names of the staged build folders: those a `JobId` names."""
    try:
        entries = sorted(os.scandir(layout.staging), key=lambda entry: entry.name)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise ManifestUnreadableError(
            _shown(layout, layout.staging), error.strerror or "can't be listed"
        ) from error
    names = []
    for entry in entries:
        try:
            layout.staged_build(entry.name)
        except ValueError:
            continue
        if entry.is_dir(follow_symlinks=False):
            names.append(entry.name)
    return names


def _named_objects(layout: ProjectLayout) -> dict[str, set[str]]:
    """The root set: each sha256 a manifest names, with the project paths of the bundles and staged builds that
    name it. An unreadable manifest raises `ManifestUnreadableError`."""
    uses: dict[str, set[str]] = {}

    def add(names: set[str], folder: Path) -> None:
        for sha256 in names:
            uses.setdefault(sha256, set()).add(_shown(layout, folder))

    for folder in _sealing_folders(layout, layout.sealed_root):
        add(_bundle_names(layout, folder), folder)
    for job_id in _staged_job_ids(layout):
        add(_build_names(layout, job_id), layout.staged_build(job_id))
        for results in _RESULT_FOLDERS:
            for folder in _sealing_folders(layout, layout.staged_build(job_id) / results):
                add(_bundle_names(layout, folder), folder)
    for sha256 in _borrowed_part_roots():
        uses.setdefault(sha256, set())
    return uses


def _borrowed_part_roots() -> frozenset[str]:
    return frozenset()  # STUB(bhn-t5xe): part sourcing supplies the sealed files of borrowed library parts


def _stored_objects(layout: ProjectLayout) -> dict[str, os.stat_result]:
    """Each regular file in the object store that a sha256 names, with its status; a link isn't followed."""
    try:
        entries = list(os.scandir(layout.object_files))
    except FileNotFoundError:
        return {}
    stored = {}
    for entry in entries:
        if _OBJECT_NAME.fullmatch(entry.name):
            with contextlib.suppress(FileNotFoundError):
                status = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(status.st_mode):
                    stored[entry.name] = status
    return stored


def _remove_unneeded(
    layout: ProjectLayout, stored: dict[str, os.stat_result], named: Container[str]
) -> set[str]:
    """Remove each stored object that no root names, with link count 1 and at least `MIN_AGE_SECONDS` old; the
    sha256 of each one removed."""
    now = time.time()
    removed = set()
    for sha256, status in stored.items():
        if sha256 in named or status.st_nlink != 1 or now - status.st_mtime < MIN_AGE_SECONDS:
            continue
        with contextlib.suppress(FileNotFoundError):
            layout.object_file(sha256).unlink()
        removed.add(sha256)
    return removed


def _refresh_index(
    layout: ProjectLayout,
    lock: ProjectLock,
    survivors: dict[str, os.stat_result],
    uses: dict[str, set[str]],
) -> tuple[Finding, ...]:
    """Rewrite `objects_index` and `object_uses` from the scan. A database that doesn't open, or a write that
    fails, leaves them as they were: they are derivable, and nothing here reads them."""
    opening = storage_registry().open(layout, project_lock=lock)
    if isinstance(opening.state, StateDatabase):
        try:
            with contextlib.suppress(sqlite3.Error):
                _write_index(opening.state.connection, survivors, uses)
        finally:
            opening.state.close()
    return opening.findings


def _write_index(
    connection: sqlite3.Connection, survivors: dict[str, os.stat_result], uses: dict[str, set[str]]
) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute("DELETE FROM objects_index")
        connection.execute("DELETE FROM object_uses")
        connection.executemany(
            "INSERT INTO objects_index (sha256, size, media_type, last_use) VALUES (?, ?, NULL, ?)",
            [(sha256, status.st_size, status.st_mtime) for sha256, status in survivors.items()],
        )
        connection.executemany(
            "INSERT INTO object_uses (sha256, path) VALUES (?, ?)",
            [(sha256, path) for sha256, paths in uses.items() for path in sorted(paths)],
        )
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
