# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 1 of the seal: recovery of an interrupted seal, from its intent alone (spec 003, FR-060, FR-061, FR-064,
SC-013; research R6 step 1 and its publish boundaries; ADR-0026).

`recover` runs inside the seal's one hold of the project lock, after the policy check and before the seal chooses
its build. A live seal holds that lock from its policy check to its cleanup, so whatever recovery finds is a dead
seal's, and no state database is read. Nothing judges carry-forward again: what a seal chose to carry is its intent,
`staging/<job-id>/seal.json` (`Records.SealIntent`).

First every intent is judged, and nothing is written until all are judged, so a refusal here changes nothing:

- an intent that can't be read as a seal intent refuses the seal with `version.seal_incomplete`, naming the intent;
- an intent is committed when `sealed/versions/<V>/manifest.json` stands. The sha256 of that manifest must be the
  version digest the intent records, else `version.check_conflict` naming the version; the version's files must
  hash to that manifest, else its verification findings refuse the seal. Each check the intent lists is carried
  when every file of its staged result in `results.taken/` hashes to its staged manifest and that manifest has the
  listed sha256; any other is `version.carry_lost` (a warning: the check isn't assessed). A listed check whose
  target `sealed/<kind>/<V>/<S>/` already stands is accepted when the target holds the bytes the seal would have
  written, and refuses the seal with `version.check_conflict`, naming the path, when it holds others.

Then, in this order:

1. each assembly folder a dead seal left, `staging/.bundle-<hex>/` whose `manifest.json` names a sealed path (only
   the seal assembles a bundle with a path, under the lock), is removed. An assembly without a manifest may be a
   live check writer's, which assembles outside the lock, so it stays;
2. an intent that isn't committed is removed and its results handed back when its build is still complete; when
   its build is gone, what is left of the folder is removed, and the seal answers `version.seal_incomplete`, with a
   new build as the next action, once the rest of the recovery is done;
3. a `results.taken/` that no intent stands beside, a dead seal's take, is handed back;
4. each committed intent, in label order, gets its missing claim, exactly its carried checks, the managed files and
   the cleanup of step 13, which removes the intent before its build. Each completion reports `version.recovered`
   with the steps it performed. A failure there answers `version.seal_incomplete`, naming the version and the steps
   left;
5. a version folder with neither a claim nor an intent gets its claim once its files hash to its manifest, with
   `version.recovered`; one whose files don't stays unclaimed, and verification reports it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, SealIntent
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleManifest
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_contracts.models.record.seal_intent_schema import CarriedCheck
from benchhand_contracts.models.version.seal_schema import CarriedEntry, RecoveryStep

from benchhand_core.storage import carry
from benchhand_core.storage.atomic import sync_folder
from benchhand_core.storage.bundles import (
    ASSEMBLY_PREFIX,
    MANIFEST,
    MANIFEST_CAP,
    parse_manifest,
    read_manifest,
)
from benchhand_core.storage.carry import Carried
from benchhand_core.storage.cleanup import CLEANUP_FAILED, clean_staging, remove_staged_build
from benchhand_core.storage.ignores import IgnoresRefused, restore_managed_files
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.labels import LabelClaimUnavailableError, unclaimed_versions, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import CompletedBuild, completed_builds, hand_back
from benchhand_core.storage.verify import verify_bundle

RECOVERED = "version.recovered"
CARRY_LOST = "version.carry_lost"
CHECK_CONFLICT = "version.check_conflict"
SEAL_INCOMPLETE = "version.seal_incomplete"

INTENT_CAP = 4 << 20  # bytes; a larger intent is no intent
_TAKEN = "results.taken"
_RESULTS = "results"
_STEPS = (
    RecoveryStep.claim,
    RecoveryStep.carried_checks,
    RecoveryStep.managed_files,
    RecoveryStep.staging_cleanup,
)


class RecoveryRefusedError(Exception):
    """A recovery that refuses the seal: its error findings."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings


@dataclass(frozen=True)
class RecoveredVersion:
    """An interrupted seal that recovery completed: its version, project-relative folder, version digest and build
    digest, the steps it performed, the listed checks that stand at their targets now, the managed files restored,
    the job ids its cleanup removed and its findings (`version.recovered`, `version.carry_lost`, `ignores.restored`,
    the cleanup's)."""

    version: str
    path: str
    manifest_sha256: str
    build_digest: str
    completed: tuple[RecoveryStep, ...]
    carried: tuple[CarriedEntry, ...]
    managed_files: tuple[str, ...]
    staging_removed: tuple[str, ...]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class _Intent:
    job_id: str
    intent: SealIntent


@dataclass(frozen=True)
class _Listed:
    """One check an intent lists: to publish (`carried`), already at its target (`landed`), or lost (neither)."""

    entry: CarriedEntry
    carried: Carried | None = None
    landed: bool = False


@dataclass(frozen=True)
class _Plan:
    item: _Intent
    listed: tuple[_Listed, ...]


def _finding(
    code: str,
    subject: str,
    message: str,
    action: str | None,
    severity: Severity = Severity.error,
    **extra: str,
) -> Finding:
    fields: dict[str, Any] = {"code": code, "severity": severity, "subject": subject, "message": message}
    if action is not None:
        fields["action"] = action
    return Finding.model_validate(fields | extra)


def _relative(layout: ProjectLayout, path: Path) -> str:
    return path.relative_to(layout.root).as_posix()


def _seal_incomplete(label: str, left: Sequence[RecoveryStep]) -> Finding:
    steps = ", ".join(step.value for step in left)
    return _finding(
        SEAL_INCOMPLETE,
        label,
        f"The version {label} is published and stands, but these steps of its seal are left: {steps}.",
        "Seal again: the next seal completes the steps left.",
    )


def _build_gone(layout: ProjectLayout, item: _Intent) -> Finding:
    folder = _relative(layout, layout.staged_build(item.job_id))
    return _finding(
        SEAL_INCOMPLETE,
        item.intent.version,
        f"The seal of {item.intent.version} stopped before it published the version, and its staged build "
        f"{item.job_id} is gone, so it can't be completed; what was left of {folder} is removed.",
        "Run a build, then seal it.",
    )


def _unreadable_intent(layout: ProjectLayout, job_id: str) -> RecoveryRefusedError:
    path = _relative(layout, layout.seal_intent(job_id))
    return RecoveryRefusedError(
        _finding(
            SEAL_INCOMPLETE,
            path,
            f"{path} doesn't read as a seal intent, so the interrupted seal it records can't be completed.",
            f"Check the version the seal of staged build {job_id} published, then remove {path} and seal again.",
            path=path,
        )
    )


def _read_intent(layout: ProjectLayout, job_id: str) -> _Intent | None:
    path = layout.seal_intent(job_id)
    if not os.path.lexists(path):
        return None
    try:
        return _Intent(job_id, SealIntent.model_validate_json(read_regular(path, INTENT_CAP)))
    except (OSError, ValueError):  # a ValidationError or a ContractRefusal is a ValueError
        raise _unreadable_intent(layout, job_id) from None


def _job_ids(layout: ProjectLayout) -> list[str]:
    """The names of the job folders in staging, sorted."""
    try:
        names = sorted(os.listdir(layout.staging))
    except FileNotFoundError:
        return []
    found: list[str] = []
    for name in names:
        try:
            layout.staged_build(name)
        except ValueError:
            continue
        found.append(name)
    return found


def _intents(layout: ProjectLayout) -> list[_Intent]:
    """Every intent in staging, in label order."""
    found = [item for job_id in _job_ids(layout) if (item := _read_intent(layout, job_id)) is not None]
    return sorted(found, key=lambda item: (int(item.intent.version[1:]), item.job_id))


def _committed(layout: ProjectLayout, label: str) -> bool:
    return (layout.sealed_version(label) / MANIFEST).is_file()


def _staged(
    layout: ProjectLayout, folder: Path, listed_sha256: str
) -> tuple[dict[str, Any], BundleManifest] | None:
    """The staged manifest of the result at `folder`, as a document and parsed, when its raw bytes have the listed
    sha256 and every file of the result hashes to it; None otherwise."""
    try:
        raw = read_regular(folder / MANIFEST, MANIFEST_CAP)
        if hashlib.sha256(raw).hexdigest() != listed_sha256:
            return None
        if verify_bundle(layout, _relative(layout, folder)):
            return None
        manifest = parse_manifest(raw)
        return (json.loads(raw), manifest) if manifest is not None else None
    except (OSError, ValueError):
        return None


def _same_bytes(layout: ProjectLayout, entry: CarriedEntry, expected: bytes) -> bool:
    """Whether the bundle at `entry.sealed_path` holds `expected` as its manifest, and its files match it."""
    try:
        raw = read_regular(layout.root / entry.sealed_path / MANIFEST, MANIFEST_CAP)
    except (OSError, ValueError):
        return False
    return raw == expected and not verify_bundle(layout, entry.sealed_path)


def _conflict(path: str, message: str, action: str) -> RecoveryRefusedError:
    return RecoveryRefusedError(_finding(CHECK_CONFLICT, path, message, action, path=path))


def _plan_listed(layout: ProjectLayout, item: _Intent, check: CarriedCheck) -> _Listed:
    label, digest = item.intent.version, item.intent.manifest_sha256
    entry = CarriedEntry(
        kind=check.kind,
        subject=check.subject,
        staged_manifest_sha256=check.staged_manifest_sha256,
        sealed_path=_relative(layout, layout.sealed(check.kind) / label / check.subject),
    )
    folder = layout.taken_results(item.job_id) / check.kind.value / check.subject
    staged = _staged(layout, folder, check.staged_manifest_sha256)
    if os.path.lexists(layout.root / entry.sealed_path):
        expected = None if staged is None else carry.sealed_manifest_bytes(staged[0], entry, label, digest)
        if expected is None or not _same_bytes(layout, entry, expected):
            raise _conflict(
                entry.sealed_path,
                f"{entry.sealed_path} stands, but it doesn't hold the check the interrupted seal of {label} carried "
                f"from staged build {item.job_id}, so nothing was changed.",
                f"Compare {entry.sealed_path} with the staged result, keep the one you trust, then seal again.",
            )
        return _Listed(entry, landed=True)
    if staged is None:
        return _Listed(entry)
    return _Listed(entry, carried=carry.listed_carried(entry, folder, staged[1]))


def _plan(layout: ProjectLayout, item: _Intent, choice: SealedBinaries | None) -> _Plan:
    """Judge a committed intent without writing: its version digest, its version's files and each listed check."""
    label = item.intent.version
    version = _relative(layout, layout.sealed_version(label))
    try:
        published = hashlib.sha256(
            read_regular(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
        ).hexdigest()
    except (OSError, ValueError):
        published = None
    if published != item.intent.manifest_sha256:
        raise _conflict(
            version,
            f"The interrupted seal of {label} recorded the version digest {item.intent.manifest_sha256}, but "
            f"{version}/{MANIFEST} has {published or 'no readable bytes'}, so nothing was changed.",
            f"Find out which seal published {version}, then remove the intent of staged build {item.job_id} by hand.",
        )
    if findings := verify_bundle(layout, version, choice):
        raise RecoveryRefusedError(*findings)
    return _Plan(item, tuple(_plan_listed(layout, item, check) for check in item.intent.carried))


def _remove_dead_assemblies(layout: ProjectLayout) -> None:
    """Remove each assembly folder whose manifest names a sealed path: a dead seal's version or carried check."""
    try:
        names = sorted(os.listdir(layout.staging))
    except FileNotFoundError:
        return
    for name in names:
        folder = layout.staging / name
        if name.startswith(ASSEMBLY_PREFIX) and folder.is_dir() and not folder.is_symlink():
            manifest = read_manifest(folder)
            if manifest is not None and manifest.path is not None:
                shutil.rmtree(folder)


def _hand_back_taken(build: CompletedBuild, lock: ProjectLock) -> None:
    """Rename `results.taken/` back to `results/` when it stands and `results/` doesn't."""
    if (build.folder / _TAKEN).is_dir() and not os.path.lexists(build.folder / _RESULTS):
        hand_back(build, lock)
        sync_folder(build.folder)


def _abandon(layout: ProjectLayout, lock: ProjectLock, item: _Intent) -> Finding | None:
    """An intent whose version isn't published: removed with the hand-back while its build is complete; with its
    build gone, what is left of its folder is removed, and the finding that says so."""
    build = next((build for build in completed_builds(layout) if build.job_id == item.job_id), None)
    if build is None:
        remove_staged_build(layout, item.job_id)
        return _build_gone(layout, item)
    layout.seal_intent(item.job_id).unlink()
    sync_folder(build.folder)
    _hand_back_taken(build, lock)
    return None


def _hand_back_orphans(layout: ProjectLayout, lock: ProjectLock) -> None:
    """Hand back each `results.taken/` that no intent stands beside: a dead seal's take."""
    for build in completed_builds(layout):
        if not os.path.lexists(layout.seal_intent(build.job_id)):
            _hand_back_taken(build, lock)


def _recovered(label: str, completed: Sequence[RecoveryStep]) -> Finding:
    steps = ", ".join(step.value for step in completed) or "none, every step was done"
    return _finding(
        RECOVERED,
        label,
        f"The interrupted seal of {label} is completed; the steps this seal performed: {steps}.",
        None,
        Severity.info,
    )


def _carry_lost(label: str, entry: CarriedEntry) -> Finding:
    return _finding(
        CARRY_LOST,
        label,
        f"The seal of {label} carried the {entry.kind.value} result {entry.subject}, but its staged result is "
        f"changed or gone, so it couldn't be sealed; it isn't assessed.",
        f"Run the check against {label} again.",
        Severity.warning,
        path=entry.sealed_path,
    )


@dataclass(frozen=True)
class _Steps:
    """What steps 10 to 12 of a completion leave: the claim, the steps performed and the managed files' findings."""

    claim: Path
    completed: tuple[RecoveryStep, ...]
    restored: tuple[str, ...]
    findings: tuple[Finding, ...]


def _claim_carry_restore(layout: ProjectLayout, plan: _Plan, choice: SealedBinaries | None) -> _Steps:
    intent = plan.item.intent
    label = intent.version
    completed: list[RecoveryStep] = []
    done = 0
    try:
        claimed = os.path.lexists(layout.label_claim(label, intent.manifest_sha256[:12]))
        claim = write_label_claim(layout, label)
        if not claimed:
            completed.append(RecoveryStep.claim)
        done = 1
        pending = [listed.carried for listed in plan.listed if listed.carried is not None]
        carry.publish_carried(layout, label, intent.manifest_sha256, pending)
        if pending:
            completed.append(RecoveryStep.carried_checks)
        done = 2
        restored = restore_managed_files(layout, choice)
    except (OSError, LabelClaimUnavailableError):
        raise RecoveryRefusedError(_seal_incomplete(label, _STEPS[done:])) from None
    if isinstance(restored, IgnoresRefused):
        raise RecoveryRefusedError(restored.finding, _seal_incomplete(label, _STEPS[done:]))
    if restored.restored:
        completed.append(RecoveryStep.managed_files)
    paths = tuple(_relative(layout, layout.machine / name) for name in restored.restored)
    return _Steps(claim, tuple(completed), paths, restored.findings)


def _complete(layout: ProjectLayout, plan: _Plan, choice: SealedBinaries | None) -> RecoveredVersion:
    """Complete a committed intent: its claim, its carried checks, the managed files and the cleanup."""
    intent = plan.item.intent
    label = intent.version
    steps = _claim_carry_restore(layout, plan, choice)
    standing = tuple(listed.entry for listed in plan.listed if listed.landed or listed.carried is not None)
    cleanup = clean_staging(
        layout, plan.item.job_id, steps.claim, [layout.root / entry.sealed_path for entry in standing]
    )
    completed = steps.completed
    if all(finding.code != CLEANUP_FAILED for finding in cleanup.findings):
        completed += (RecoveryStep.staging_cleanup,)
    lost = tuple(_carry_lost(label, listed.entry) for listed in plan.listed if listed.entry not in standing)
    return RecoveredVersion(
        version=label,
        path=_relative(layout, layout.sealed_version(label)),
        manifest_sha256=intent.manifest_sha256,
        build_digest=intent.build_digest,
        completed=completed,
        carried=standing,
        managed_files=steps.restored,
        staging_removed=cleanup.removed,
        findings=(_recovered(label, completed), *lost, *steps.findings, *cleanup.findings),
    )


def _claim_unclaimed(
    layout: ProjectLayout, choice: SealedBinaries | None, intended: set[str]
) -> list[RecoveredVersion]:
    """The claim of each version folder that neither a claim nor an intent names, once its files hash to its
    manifest. A folder whose manifest gives no claim (no build digest, or another label) stays unclaimed, and
    verification reports it."""
    recovered: list[RecoveredVersion] = []
    for label in sorted(unclaimed_versions(layout) - intended, key=lambda label: int(label[1:])):
        version = _relative(layout, layout.sealed_version(label))
        if verify_bundle(layout, version, choice):
            continue
        try:
            raw = read_regular(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
        except (OSError, ValueError):
            continue
        manifest = parse_manifest(raw)
        if manifest is None or manifest.version != label or manifest.build_digest is None:
            continue
        try:
            write_label_claim(layout, label)
        except (OSError, LabelClaimUnavailableError):
            raise RecoveryRefusedError(_seal_incomplete(label, _STEPS[:1])) from None
        recovered.append(
            RecoveredVersion(
                version=label,
                path=version,
                manifest_sha256=hashlib.sha256(raw).hexdigest(),
                build_digest=manifest.build_digest,
                completed=(RecoveryStep.claim,),
                carried=(),
                managed_files=(),
                staging_removed=(),
                findings=(_recovered(label, (RecoveryStep.claim,)),),
            )
        )
    return recovered


def recover(
    layout: ProjectLayout, lock: ProjectLock, choice: SealedBinaries | None
) -> tuple[RecoveredVersion, ...]:
    """Step 1: complete or undo every interrupted seal under the held project `lock`, the storage choice `choice`
    applying to the managed files and to verification. The versions it completed, in label order. A refusal is
    `RecoveryRefusedError`: before any write, for an intent that conflicts or can't be read; after the rest of the
    recovery, for an intent whose staged build is gone."""
    lock.check(layout.root)
    intents = _intents(layout)
    plans = [_plan(layout, item, choice) for item in intents if _committed(layout, item.intent.version)]
    _remove_dead_assemblies(layout)
    planned = {plan.item.job_id for plan in plans}
    gone = [
        finding
        for item in intents
        if item.job_id not in planned and (finding := _abandon(layout, lock, item)) is not None
    ]
    _hand_back_orphans(layout, lock)
    recovered = [_complete(layout, plan, choice) for plan in plans]
    recovered += _claim_unclaimed(layout, choice, {item.intent.version for item in intents})
    if gone:
        raise RecoveryRefusedError(*gone)
    return tuple(recovered)
