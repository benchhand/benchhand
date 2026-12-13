# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged-result writer (spec 003, FR-055, FR-061, FR-062; research R5; ADR-0026).

A check of a staged build writes its result to `staging/<job-id>/results/<kind>/<S>/` of the build it ran
against. The result is a bundle whose manifest holds the build digest it ran against and the sha256 of each other
input it read; it names artifacts by sha256 and no staging path (FR-055).

The write is assembled first, then admitted under the project lock (FR-069), the lock the seal's take holds, so
an admission and the take never interleave (FR-061). Inside the admission the writer:

1. finds the build's folder by name, and `results/` by name under it, and creates `results/<kind>/` but never
   `results/`. A folder that is gone, or that a seal intent or a label claim doesn't name, gives
   `staging.build_gone`; a build a seal intent or a label claim names, or whose `results/` the seal took, gives
   `staging.build_taken`, even after the seal removed the folder;
2. inserts the `staged_results` row (FR-062): the build digest, kind, subject and the sha256 of the manifest;
3. renames the result in with the no-replace rename.

A writer killed between the insert and the rename leaves a row and no result, which credits nothing. With the
state database unavailable the result is still published, and the answer says the seal won't carry it, because
the seal carries only a result with a matching row.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind

from benchhand_core.storage import staging
from benchhand_core.storage.atomic import sync_folder
from benchhand_core.storage.bundles import (
    BUNDLE_EXISTS,
    MANIFEST,
    assemble_unsealed_bundle,
    rename_noreplace,
)
from benchhand_core.storage.inside import sha256_regular
from benchhand_core.storage.labels import claimed_build_digests
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import ObjectStore
from benchhand_core.storage.staging import BUILD_GONE, StagingError
from benchhand_core.storage.state import StateDatabase, storage_registry

BUILD_TAKEN = "staging.build_taken"
RESULT_NOT_CARRIED = "staging.result_not_carried"
DURABILITY_UNCONFIRMED = "storage.durability_unconfirmed"

_SUBJECT = re.compile(r"[^/\\\x00]+")
_STAGING = PurePosixPath(".benchhand/staging")
_INSERT_ROW = (
    "INSERT OR REPLACE INTO staged_results"
    " (build_digest, kind, subject, manifest_sha256, job_id, published_at) VALUES (?, ?, ?, ?, ?, ?)"
)
_DELETE_ROW = "DELETE FROM staged_results WHERE build_digest = ? AND kind = ? AND subject = ?"
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC


@dataclass(frozen=True)
class StagedResult:
    """A published staged result: its `folder`, the sha256 of its manifest, whether the seal can carry it
    (`carried`, a `staged_results` row was inserted), and the findings of the write."""

    folder: Path
    manifest_sha256: str
    carried: bool
    findings: tuple[Finding, ...]


def _refusal(layout: ProjectLayout, job_id: str, code: str, message: str, action: str) -> StagingError:
    return StagingError(
        code, layout.staged_build(job_id).relative_to(layout.root).as_posix(), message, action
    )


def _taken(layout: ProjectLayout, job_id: str) -> StagingError:
    return _refusal(
        layout,
        job_id,
        BUILD_TAKEN,
        f"a seal took the build of job {job_id}, so the result wasn't staged",
        "run seal recovery, then check the published version if one exists, and retry staging only if the "
        "build is still eligible",
    )


def _gone(layout: ProjectLayout, job_id: str) -> StagingError:
    return _refusal(
        layout,
        job_id,
        BUILD_GONE,
        f"the staging folder of job {job_id} is gone, so the result wasn't staged",
        "run the build again under a new job id, then the check",
    )


def _check_build(layout: ProjectLayout, job_id: str, build_digest: str) -> None:
    """Refuse unless the build `job_id` is in staging with the digest `build_digest`, and no seal has it: a label
    claim naming the digest takes the build, whether or not its folder is still there."""
    if build_digest in claimed_build_digests(layout):
        raise _taken(layout, job_id)
    if not layout.staged_build(job_id).is_dir():
        raise _gone(layout, job_id)
    if os.path.lexists(layout.seal_intent(job_id)):
        raise _taken(layout, job_id)
    if staging.build_digest(layout, job_id) != build_digest:
        raise _gone(layout, job_id)


def _results_folder(layout: ProjectLayout, job_id: str, kind: BundleKind) -> Path:
    """`results/<kind>/`, made when missing; `results/` is found by name and never made, so a missing one, taken
    by a seal, is `staging.build_taken`."""
    folder = layout.staged_results(job_id) / kind.value
    try:
        folder.mkdir(exist_ok=True)
    except FileNotFoundError:
        raise _taken(layout, job_id) from None
    return folder


def _insert_row(connection: sqlite3.Connection, row: tuple[Any, ...]) -> bool:
    """Insert the trust row in one committed transaction; False where the database refuses it."""
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(_INSERT_ROW, row)
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    except sqlite3.Error:
        return False
    return True


def _delete_row(connection: sqlite3.Connection, row: tuple[Any, ...]) -> None:
    with contextlib.suppress(sqlite3.Error):
        connection.execute(_DELETE_ROW, row[:3])


def _rename_in(layout: ProjectLayout, assembled: Path, folder: Path, subject: str) -> Path:
    """Rename the assembled result into `folder` as `subject`, never over anything."""
    source_fd = os.open(layout.staging, _FOLDER)
    try:
        target_fd = os.open(folder, _FOLDER)
        try:
            rename_noreplace(source_fd, assembled.name, target_fd, subject)
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)
    return folder / subject


def _synced(folder: Path) -> bool:
    """Whether the folders of a renamed-in result reached the disk."""
    try:
        sync_folder(folder)
        sync_folder(folder.parent)
    except OSError:
        return False
    return True


def _not_carried(layout: ProjectLayout, published: Path) -> Finding:
    return Finding(
        code=RESULT_NOT_CARRIED,
        severity=Severity.warning,
        path=published.relative_to(layout.root).as_posix(),
        message="the state database is unavailable, so the result was published but the seal won't carry it",
        action="run the check again once the state database opens",
    )


def _unconfirmed(layout: ProjectLayout, published: Path) -> Finding:
    return Finding(
        code=DURABILITY_UNCONFIRMED,
        severity=Severity.warning,
        path=published.relative_to(layout.root).as_posix(),
        message="the result was published, but syncing its folders failed, so it may not survive a crash",
        action="check that the result is still there after the next restart, or run the check again",
    )


def _publish_with_row(  # noqa: PLR0913 - one publication, each argument its own input
    connection: sqlite3.Connection | None,
    layout: ProjectLayout,
    assembled: Path,
    folder: Path,
    subject: str,
    row: tuple[Any, ...],
) -> tuple[Path, bool]:
    """Insert the row, then rename the result in. A failed rename removes the row and raises; once the rename has
    committed the row stays, whatever the sync after it does. Returns the result's folder and whether the row is in."""
    carried = connection is not None and _insert_row(connection, row)
    try:
        published = _rename_in(layout, assembled, folder, subject)
    except OSError:
        if carried and connection is not None:
            _delete_row(connection, row)
        raise
    return published, carried


def _check_free(layout: ProjectLayout, folder: Path, subject: str, job_id: str) -> None:
    if os.path.lexists(folder / subject):
        raise StagingError(
            BUNDLE_EXISTS,
            (folder / subject).relative_to(layout.root).as_posix(),
            f"a {folder.name} result for {subject} is already staged for job {job_id}",
            "leave it as it is",
        )


def _admit_and_publish(  # noqa: PLR0913 - one admission, each argument its own input
    layout: ProjectLayout,
    lock: ProjectLock,
    assembled: Path,
    job_id: str,
    build_digest: str,
    kind: BundleKind,
    subject: str,
) -> StagedResult:
    _check_build(layout, job_id, build_digest)
    folder = _results_folder(layout, job_id, kind)
    _check_free(layout, folder, subject, job_id)
    manifest_sha256 = sha256_regular(assembled / MANIFEST)
    row = (build_digest, kind.value, subject, manifest_sha256, job_id, time.time())
    opening = storage_registry().open(layout, project_lock=lock)
    state = opening.state
    try:
        published, carried = _publish_with_row(
            state.connection if isinstance(state, StateDatabase) else None,
            layout,
            assembled,
            folder,
            subject,
            row,
        )
    finally:
        if isinstance(state, StateDatabase):
            state.close()
    notices = (
        *(() if carried else (_not_carried(layout, published),)),
        *(() if _synced(folder) else (_unconfirmed(layout, published),)),
    )
    return StagedResult(published, manifest_sha256, carried, (*opening.findings, *notices))


def _check_inputs(inputs: Mapping[str, str]) -> None:
    """Refuse an input key that isn't a plain project-relative path, or that names a staging path (FR-055)."""
    for key in inputs:
        path = PurePosixPath(key)
        plain = (
            key
            and "\\" not in key
            and "\x00" not in key
            and not path.is_absolute()
            and path.as_posix() == key
            and not {"..", "."} & set(path.parts)
        )
        if not plain or path.parts[: len(_STAGING.parts)] == _STAGING.parts:
            raise ValueError(
                f"an input must be a project-relative path outside .benchhand/staging/, got {key!r}"
            )


def write_staged_result(  # noqa: PLR0913 - the result's own fields, each its own argument
    layout: ProjectLayout,
    objects: ObjectStore,
    *,
    job_id: str,
    build_digest: str,
    kind: BundleKind,
    subject: str,
    files: Mapping[str, bytes],
    inputs: Mapping[str, str],
    binaries: Mapping[str, str] | None = None,
    fields: Mapping[str, Any] | None = None,
    lock: ProjectLock | None = None,
) -> StagedResult:
    """Write the check result `subject` of `kind` to `results/<kind>/<subject>/` of the staged build `job_id`, which
    the check ran against as `build_digest`. `inputs` maps each other input the check read to its sha256; `files`
    and `binaries` are the bundle's (see `assemble_bundle`) and `fields` its manifest's other fields.

    The result is assembled first, then admitted and published under the project lock, the one passed as `lock` or
    one taken here. A build whose folder is gone gives `staging.build_gone`; a build a seal took, or whose version
    a seal published, gives `staging.build_taken`; a subject already staged gives `bundle.exists`. Each raises
    `StagingError` and leaves nothing behind. With the state database unavailable the result is published and
    `carried` is False. A kind of `versions`, or a subject that isn't one plain name, raises `ValueError`."""
    kind = BundleKind(kind)
    if kind is BundleKind.versions:
        raise ValueError("a version is never a staged check result")
    if not _SUBJECT.fullmatch(subject) or subject in {".", ".."}:
        raise ValueError(f"a result's subject must be one plain name, got {subject!r}")
    _check_inputs(inputs)
    assembled = assemble_unsealed_bundle(
        layout,
        objects,
        kind=kind,
        files=files,
        binaries=binaries,
        fields={**(fields or {}), "build_digest": build_digest, "inputs": dict(inputs)},
    )
    try:
        with staging.locked(layout, lock) as held:
            return _admit_and_publish(layout, held, assembled, job_id, build_digest, kind, subject)
    finally:
        shutil.rmtree(assembled, ignore_errors=True)  # gone after a publish; a refusal leaves nothing behind
