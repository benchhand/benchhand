# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 13 of the seal: the cleanup of staging, then garbage collection (spec 003, FR-058, FR-060, FR-064, FR-068;
research R6; ADR-0026).

After the version is published and its carried checks are sealed, `clean_staging` removes the sealed staged build
and every completed staged build at or before it in the order `(completed_at, job_id)`, with their results, and
every completed staged build that a label claim names. A later build and every build without `build.json`, a
running job's folder, stay. So does another build that holds an intent `seal.json` or a `results.taken/`: it is
an interrupted seal's, kept for recovery (bead bhn-mol-9jv.3), and named in the info finding `storage.build_kept`.
The sealed build goes last: its intent `seal.json` is removed first, once the claim and
each carried bundle, with their folders, are on the disk, and then its folder. A folder is renamed to
`.removing-<job-id>/` before its files go, so a removal that stops half way never leaves a build that reads as
complete; spec 004's start removes what is left.

A cleanup failure is the warning `storage.cleanup_failed`, and a collection failure is the warning
`objects.collection_failed`; neither fails the seal. `collect_garbage` runs `storage.collection.collect` under the
seal's project lock, which is held until it returns. A running job whose folder in staging has no `build.json` yet
may hold a copy of an object that no manifest names, so while one runs the seal doesn't collect at all and
reports the info finding `objects.collection_deferred`; the library entry point `collect` doesn't defer. The seal
asks the job service's journal whether the job of each such folder has ended (`jobs.staging.job_ended`), never the
folder's age: a folder whose job ended, which spec 004's next start removes, doesn't defer, and a job the journal
can't judge counts as running (FR-022).

`retained_bytes` is the sum of the `output_bytes` that each completed build left in staging records in its
`build.json`. FR-064 forbids walking staging to count bytes, so it is None when anything else is left there, a
folder without `build.json`, a `build.json` that records no size or a half-removed folder, and when the cleanup
stopped.
"""

from __future__ import annotations

import errno
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.jobs.journal import JobJournal, JobsStateDatabase
from benchhand_core.jobs.staging import job_ended
from benchhand_core.storage.atomic import sync_file, sync_folder
from benchhand_core.storage.bundles import MANIFEST
from benchhand_core.storage.collection import COLLECTION_FAILED, collect
from benchhand_core.storage.labels import claimed_build_digests
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import CompletedBuild, is_complete, staged_builds_in_order

CLEANUP_FAILED = "storage.cleanup_failed"
BUILD_KEPT = "storage.build_kept"
COLLECTION_DEFERRED = "objects.collection_deferred"


@dataclass(frozen=True)
class Cleanup:
    """The job ids of the staged builds removed, in the order `(completed_at, job_id)`, the bytes of the build
    outputs that staging still holds when every folder left there records its size (FR-064), and the findings."""

    removed: tuple[str, ...]
    retained_bytes: int | None
    findings: tuple[Finding, ...]


def _warning(code: str, subject: str, message: str, action: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": Severity.warning, "subject": subject, "message": message, "action": action}
    )


def _info(code: str, subject: str, message: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": Severity.info, "subject": subject, "message": message}
    )


def _kept_for_recovery(kept: Sequence[str]) -> Finding:
    return _info(
        BUILD_KEPT,
        "staging",
        f"Kept for the recovery of an interrupted seal, with its intent or taken results: {', '.join(kept)}.",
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


def _interrupted(layout: ProjectLayout, build: CompletedBuild) -> bool:
    """Whether `build` holds an intent or taken results: an interrupted seal's, which its recovery needs."""
    return os.path.lexists(layout.seal_intent(build.job_id)) or os.path.lexists(
        layout.taken_results(build.job_id)
    )


def _doomed(
    layout: ProjectLayout, ordered: Sequence[CompletedBuild], sealed: CompletedBuild
) -> tuple[list[CompletedBuild], list[str]]:
    """The builds to remove, the sealed one last: those of `ordered` at or before it, and those a claim names; and
    the job ids of those kept because an interrupted seal left its intent or taken results in them."""
    claimed = claimed_build_digests(layout)
    position = next((index for index, build in enumerate(ordered) if build.job_id == sealed.job_id), -1)
    others = [
        build
        for index, build in enumerate(ordered)
        if build.job_id != sealed.job_id and (index <= position or build.digest in claimed)
    ]
    kept = [build.job_id for build in others if _interrupted(layout, build)]
    return [build for build in others if build.job_id not in kept] + [sealed], kept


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


def clean_staging(
    layout: ProjectLayout, sealed: CompletedBuild, claim: Path, bundles: Sequence[Path]
) -> Cleanup:
    """Remove the staged builds that the seal of `sealed` leaves behind, `sealed` last. `claim` is the label claim
    file and `bundles` the carried bundle folders, synced before any intent goes. A failure is the warning
    `storage.cleanup_failed`; the builds removed before it stay removed."""
    removed: list[str] = []
    findings: list[Finding] = []
    doomed: list[CompletedBuild] = []
    try:
        _make_durable(claim, bundles)
        ordered = staged_builds_in_order(layout)
        doomed, kept = _doomed(layout, ordered, sealed)
        if kept:
            findings.append(_kept_for_recovery(kept))
        for build in doomed:
            _remove(layout, build)
            removed.append(build.job_id)
        retained = _retained_bytes(layout, [build for build in ordered if build.job_id not in removed])
    except OSError as error:
        left = [build.job_id for build in doomed if build.job_id not in removed]
        findings.append(_cleanup_failed(left, error))
        retained = None
    return Cleanup(tuple(removed), retained, tuple(findings))


def _retained_bytes(layout: ProjectLayout, left: Sequence[CompletedBuild]) -> int | None:
    """The sum of the `output_bytes` of the completed builds `left` in staging, by the names staging lists. None when
    it lists any other name, or a build whose `build.json` records no size, or can't be listed: FR-064 forbids
    walking it to count."""
    sizes = {build.job_id: build.manifest.output_bytes for build in left}
    try:
        names = [entry.name for entry in os.scandir(layout.staging)]
    except FileNotFoundError:
        return 0
    except OSError:
        return None
    total = 0
    for name in names:
        size = sizes.get(name)
        if size is None:
            return None
        total += size
    return total


def _incomplete_jobs(layout: ProjectLayout) -> list[str]:
    """The job ids of the folders in staging that hold no `build.json` of their own: running jobs, or jobs that
    stopped before they completed."""
    try:
        entries = sorted(os.scandir(layout.staging), key=lambda entry: entry.name)
    except FileNotFoundError:
        return []
    running = []
    for entry in entries:
        try:
            layout.staged_build(entry.name)
        except ValueError:
            continue
        if entry.is_dir(follow_symlinks=False) and not is_complete(layout, entry.name):
            running.append(entry.name)
    return running


def _running_jobs(layout: ProjectLayout, lock: ProjectLock) -> list[str]:
    """The job ids of the folders in staging without `build.json` whose job the job service's journal doesn't show
    ended. The journal is opened only when such a folder exists, under the seal's `lock`, so a reset of a damaged
    database runs under it rather than waiting on it."""
    incomplete = _incomplete_jobs(layout)
    if not incomplete:
        return []
    journal = JobJournal(JobsStateDatabase(layout.root, project_lock=lock))
    try:
        return [job_id for job_id in incomplete if not job_ended(journal, job_id)]
    finally:
        journal.close()


def collect_garbage(layout: ProjectLayout, lock: ProjectLock) -> tuple[Finding, ...]:
    """Run the garbage collection under the seal's `lock`, unless a job with a folder in staging may still run, by
    the job service's journal. Its findings, and a failure of it, are warnings; a deferral is an info finding."""
    try:
        running = _running_jobs(layout, lock)
        if running:
            return (
                _info(
                    COLLECTION_DEFERRED,
                    "collection",
                    f"Garbage collection deferred: a job is running ({', '.join(running)}).",
                ),
            )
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
