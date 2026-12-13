# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 13 of the seal: the cleanup of staging, then garbage collection (spec 003, FR-058, FR-060, FR-064, FR-068;
research R6; ADR-0026).

After the version is published and its carried checks are sealed, `clean_staging` removes the sealed staged build
and every completed staged build at or before it in the order `(completed_at, job_id)`, with their results, and
every completed staged build that a label claim names. A later build and every build without `build.json`, a
running job's folder, stay. The sealed build goes last: its intent `seal.json` is removed first, once the claim and
each carried bundle, with their folders, are on the disk, and then its folder. A folder is renamed to
`.removing-<job-id>/` before its files go, so a removal that stops half way never leaves a build that reads as
complete; spec 004's start removes what is left.

A cleanup failure is the warning `storage.cleanup_failed`, and a collection failure is a warning of its own; neither
fails the seal. `collect_garbage` runs `storage.collection.collect` under the seal's project lock, which is held
until it returns.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.storage.atomic import sync_file, sync_folder
from benchhand_core.storage.bundles import MANIFEST
from benchhand_core.storage.collection import collect
from benchhand_core.storage.labels import claimed_build_digests
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import CompletedBuild, staged_builds_in_order

CLEANUP_FAILED = "storage.cleanup_failed"
COLLECTION_FAILED = "storage.write_failed"


@dataclass(frozen=True)
class Cleanup:
    """The job ids of the staged builds removed, in the order `(completed_at, job_id)`, the bytes that staging still
    holds and the warnings."""

    removed: tuple[str, ...]
    retained_bytes: int
    findings: tuple[Finding, ...]


def _warning(code: str, subject: str, message: str, action: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": Severity.warning, "subject": subject, "message": message, "action": action}
    )


def _errno_name(error: OSError) -> str:
    return errno.errorcode.get(error.errno or 0, type(error).__name__)


def _cleanup_failed(left: Sequence[str], error: OSError) -> Finding:
    named = f" Left in staging: {', '.join(left)}." if left else ""
    return _warning(
        CLEANUP_FAILED,
        "staging",
        f"The cleanup of staging stopped ({_errno_name(error)}), but the version is published.{named}",
        "Remove the staged builds by hand, or leave them: the next seal removes them.",
    )


def _make_durable(claim: Path, bundles: Sequence[Path]) -> None:
    """The claim and each carried bundle, with their folders, are on the disk before an intent goes."""
    sync_file(claim)
    sync_folder(claim.parent)
    for bundle in bundles:
        sync_file(bundle / MANIFEST)
        sync_folder(bundle)
        sync_folder(bundle.parent)


def _doomed(layout: ProjectLayout, sealed: CompletedBuild) -> list[CompletedBuild]:
    """The builds to remove, the sealed one last: those at or before it in the order, and those a claim names."""
    ordered = staged_builds_in_order(layout)
    claimed = claimed_build_digests(layout)
    position = next((index for index, build in enumerate(ordered) if build.job_id == sealed.job_id), -1)
    others = [
        build
        for index, build in enumerate(ordered)
        if build.job_id != sealed.job_id and (index <= position or build.digest in claimed)
    ]
    return [*others, sealed]


def _remove(layout: ProjectLayout, build: CompletedBuild) -> None:
    """Remove the intent of `build`, then its folder, results and outputs, by way of `.removing-<job-id>/`."""
    intent = layout.seal_intent(build.job_id)
    if os.path.lexists(intent):
        intent.unlink()
        sync_folder(build.folder)
    removing = layout.removing_build(build.job_id)
    shutil.rmtree(removing, ignore_errors=True)
    try:
        os.rename(build.folder, removing)
    except FileNotFoundError:
        return
    sync_folder(layout.staging)
    shutil.rmtree(removing)


def _bytes_held(layout: ProjectLayout) -> int:
    """The bytes of the files below `staging/`; a link counts as itself, and a file that vanishes counts nothing."""
    total = 0
    for folder, _names, files in os.walk(layout.staging):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(Path(folder, name)).st_size
    return total


def clean_staging(
    layout: ProjectLayout, sealed: CompletedBuild, claim: Path, bundles: Sequence[Path]
) -> Cleanup:
    """Remove the staged builds that the seal of `sealed` leaves behind, `sealed` last. `claim` is the label claim
    file and `bundles` the carried bundle folders, synced before any intent goes. A failure is the warning
    `storage.cleanup_failed`; the builds removed before it stay removed."""
    removed: list[str] = []
    findings: tuple[Finding, ...] = ()
    doomed: list[CompletedBuild] = []
    try:
        _make_durable(claim, bundles)
        doomed = _doomed(layout, sealed)
        for build in doomed:
            _remove(layout, build)
            removed.append(build.job_id)
    except OSError as error:
        left = [build.job_id for build in doomed if build.job_id not in removed]
        findings = (_cleanup_failed(left, error),)
    return Cleanup(tuple(removed), _bytes_held(layout), findings)


def collect_garbage(layout: ProjectLayout, lock: ProjectLock) -> tuple[Finding, ...]:
    """Run the garbage collection under the seal's `lock`. Its findings, and a failure of it, are warnings."""
    try:
        result = collect(layout, lock)
    except OSError as error:
        return (
            _warning(
                COLLECTION_FAILED,
                "collection",
                f"Garbage collection stopped ({_errno_name(error)}), but the version is published.",
                "Collect again later.",
            ),
        )
    return tuple(finding.model_copy(update={"severity": Severity.warning}) for finding in result.findings)
