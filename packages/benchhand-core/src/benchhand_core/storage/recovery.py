# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 1 of the seal: recovery of an interrupted seal, from its intent alone (spec 003, FR-060, FR-061, FR-064,
SC-013; research R6 step 1 and its publish boundaries; ADR-0026).

`recover` runs inside the seal's one hold of the project lock, after the policy check and before the seal chooses
its build. A live seal holds that lock from its policy check to its cleanup, so whatever recovery finds is a dead
seal's, and no state database is read. Nothing judges carry-forward again: what a seal chose to carry is its intent,
`staging/<job-id>/seal.json` (`Records.SealIntent`).

Recovery plans first and acts after. The plan reads every input it needs through `strict_read`, the one strict
reader: a read is a file's bytes, `Absent` (`FileNotFoundError`, `NotADirectoryError`) or `Indeterminate` (any
other `OSError`, such as `EACCES` or `EIO`). Only `Absent` or bytes that don't match count as missing or changed. An
`Indeterminate` anywhere in the plan refuses the seal with `version.seal_incomplete`, naming the path and the
errno, before anything is written: no intent, build, staged file or claim is touched. The plan holds every target
an action needs, the cleanup's included (`cleanup.PlannedCleanup`), so no action reads to decide what to remove. It
holds every byte an action writes from too: the version manifest each claim is computed from, the staged manifest and
text files of each check to publish, and which managed files differ from their content, so no action reads them
again after the first write.

The plan judges:

- each intent: one that can't be read as a seal intent refuses the seal with `version.seal_incomplete`, naming the
  intent. An intent is committed when `sealed/versions/<V>/manifest.json` stands. The sha256 of that manifest must
  be the version digest the intent records, else `version.check_conflict` naming the version; the version's files
  must hash to that manifest, else its verification findings refuse the seal. Each check the intent lists is
  carried when every file of its staged result in `results.taken/` hashes to its staged manifest and that manifest
  has the listed sha256; any other is `version.carry_lost` (a warning: the check isn't assessed). A listed check
  whose target `sealed/<kind>/<V>/<S>/` already stands is accepted when the target holds the bytes the seal would
  have written, and refuses the seal with `version.check_conflict`, naming the path, when it holds others;
- an intent that isn't committed, by its build: complete, or confirmed gone;
- a `results.taken/` that no intent stands beside: a dead seal's take, unless a claim file names its build and that
  version stands and verifies; then the seal was killed in its cleanup, after the intent's removal;
- each version folder that no claim file names and no intent names: claimed once its files hash to its manifest;
- what a seal killed in the middle of a step left: each `staging/.seal-assembly-<16 hex>/` folder (only the seal
  makes one, under the lock), each `staging/.removing-<job-id>/` folder (only the cleanup makes one, under the lock,
  once the claim and every carried check stand, so what is left of it is a removal a kill cut short) and each
  `<job-id>/.seal.json.<16 hex>.tmp` file. A check writer's `.bundle-<hex>/` assembly is made outside the lock and
  may be live, so it stays;
- the builds each cleanup removes and keeps, from the builds and claims it read, in the order the actions run.

Then it acts, in this order:

1. the debris is removed; nothing reads it, so a removal that fails is the warning `storage.cleanup_failed`,
   naming the path, and what is left stays for the next seal while recovery goes on;
2. an intent that isn't committed is removed and its results handed back when its build is complete; when its
   build is gone, what is left of the folder is removed, and the seal answers `version.seal_incomplete`, with a new
   build as the next action, once the rest of the recovery is done;
3. a dead seal's take is handed back;
4. a cleanup killed after the intent's removal is finished, with `version.recovered`;
5. each committed intent, in label order, gets its missing claim, exactly its carried checks, the managed files and
   the cleanup of step 13. Each completion reports `version.recovered` with the steps it performed. A failure there
   answers `version.seal_incomplete`, naming the version and the steps left;
6. each unclaimed version gets its claim, with `version.recovered`.
"""

from __future__ import annotations

import errno
import functools
import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, SealIntent
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleManifest
from benchhand_contracts.models.record.label_claim_schema import LabelClaim
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_contracts.models.record.seal_intent_schema import CarriedCheck
from benchhand_contracts.models.version.seal_schema import CarriedEntry, RecoveryStep

from benchhand_core.storage import carry
from benchhand_core.storage.atomic import sync_folder
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP, SEAL_ASSEMBLY_PREFIX, parse_manifest
from benchhand_core.storage.carry import Carried
from benchhand_core.storage.cleanup import CLEANUP_FAILED, PlannedCleanup, clean_staging, remove_staged_build
from benchhand_core.storage.ignores import (
    IgnoresRefused,
    contained_machine,
    contained_managed,
    managed_contents,
    managed_reads,
    read_managed,
    restore_managed_files,
)
from benchhand_core.storage.inside import PathOutsideRootError
from benchhand_core.storage.labels import (
    LabelClaimUnavailableError,
    read_claims_strictly,
    version_folders_strictly,
    write_label_claim,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.staging import (
    CompletedBuild,
    build_json_path,
    build_json_reads,
    build_json_refused,
    completed_build_from,
    hand_back,
)
from benchhand_core.storage.strict_read import (
    Absent,
    Indeterminate,
    exists_strict,
    lstat_strict,
    names_strict,
    read_strict,
    strictly,
)
from benchhand_core.storage.verify import verify_bundle_strict

RECOVERED = "version.recovered"
CARRY_LOST = "version.carry_lost"
CHECK_CONFLICT = "version.check_conflict"
SEAL_INCOMPLETE = "version.seal_incomplete"

INTENT_CAP = 4 << 20  # bytes; a larger intent is no intent
_RESULTS = "results"
_SEAL_ASSEMBLY = re.compile(
    re.escape(SEAL_ASSEMBLY_PREFIX) + r"[0-9a-f]{16}"
)  # bundles.assemble_bundle's name
_REMOVING = ".removing-"  # cleanup.remove_staged_build's name: `ProjectLayout.removing_build`
_INTENT_TEMPORARY = re.compile(
    r"\.seal\.json\.[0-9a-f]{16}\.tmp"
)  # atomic.write_new's temporary of an intent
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
class Recovery:
    """What `recover` did: the versions it completed, in label order, and the warnings that belong to no version
    (`storage.cleanup_failed` for debris it couldn't remove)."""

    versions: tuple[RecoveredVersion, ...]
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class _Intent:
    job_id: str
    intent: SealIntent


@dataclass(frozen=True)
class _Job:
    """A job folder in staging as the plan read it: its completed build (None when `build.json` is confirmed absent
    or no valid one), its intent, whether `results.taken/` and `results/` stand, and whether a hand-back would
    rename `results.taken/`: it stands as a folder and `results/` doesn't."""

    job_id: str
    build: CompletedBuild | None
    intent: _Intent | None
    taken: bool
    results: bool
    hand_back: bool


@dataclass(frozen=True)
class _Listed:
    """One check an intent lists: to publish (`carried`), already at its target (`landed`), or lost (neither)."""

    entry: CarriedEntry
    carried: Carried | None = None
    landed: bool = False


@dataclass(frozen=True)
class _Completion:
    """A committed intent to complete: the bytes of its version's manifest as judged, whether its claim file
    stands, its listed checks judged and its cleanup planned."""

    item: _Intent
    manifest: bytes
    claimed: bool
    listed: tuple[_Listed, ...]
    cleanup: PlannedCleanup


@dataclass(frozen=True)
class _Resumed:
    """A sealed build whose seal was killed in its cleanup, after the intent's removal: the claim that names it, the
    claim file and the cleanup to finish."""

    build: CompletedBuild
    claim: LabelClaim
    claim_file: Path
    cleanup: PlannedCleanup


@dataclass(frozen=True)
class _Abandoned:
    """An intent whose version isn't published, with its build; None when the build is confirmed gone."""

    item: _Intent
    build: CompletedBuild | None
    hand_back: bool  # the plan found `results.taken/` to rename back


@dataclass(frozen=True)
class _Unclaimed:
    """A version folder that neither a claim file nor an intent names, whose files hash to its manifest."""

    label: str
    manifest: bytes
    manifest_sha256: str
    build_digest: str


@dataclass(frozen=True)
class _Plan:
    """Everything recovery does, read strictly before any write."""

    debris: tuple[Path, ...]
    abandoned: tuple[_Abandoned, ...]
    hand_backs: tuple[CompletedBuild, ...]
    resumed: tuple[_Resumed, ...]
    completions: tuple[_Completion, ...]
    unclaimed: tuple[_Unclaimed, ...]
    managed: tuple[
        str, ...
    ]  # the managed files that differ from their content, which the first completion restores
    reads: Mapping[str, str]  # each build.json and managed file the plan read, with the sha256 of its bytes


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


def _shown(layout: ProjectLayout, path: Path) -> str:
    """`path` relative to the project, whether or not it was resolved; as it is when it lies outside."""
    for root in (layout.root, layout.root.resolve()):
        if path.is_relative_to(root):
            return path.relative_to(root).as_posix()
    return path.as_posix()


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


def indeterminate(
    layout: ProjectLayout, error: Indeterminate, judged: str = "the interrupted seal"
) -> RecoveryRefusedError:
    """A look that failed for another reason than absence: what stands there is unknown, so `judged` can't be
    judged and the seal is refused with `version.seal_incomplete`, naming the path and the errno, before anything
    is changed."""
    shown = _shown(layout, error.path)
    message = (
        f"{shown} couldn't be read ({error.errno_name}), so {judged} can't be judged; nothing was changed."
    )
    action = f"Make {shown} readable, then seal again."
    if os.path.isabs(shown):  # outside the project: no project path to name
        return RecoveryRefusedError(_finding(SEAL_INCOMPLETE, shown, message, action))
    return RecoveryRefusedError(_finding(SEAL_INCOMPLETE, shown, message, action, path=shown))


def _read(path: Path, cap: int) -> bytes | None:
    """The bytes of the regular file `path`; None when it is confirmed absent."""
    try:
        return read_strict(path, cap)
    except Absent:
        return None


def _is(path: Path, kind: int) -> bool:
    """Whether `path` itself, a link not followed, stands as a file of the `stat` type `kind`."""
    try:
        return stat.S_IFMT(lstat_strict(path).st_mode) == kind
    except Absent:
        return False


# The plan: strict reads only, and no write.


def _read_build(layout: ProjectLayout, job_id: str) -> CompletedBuild | None:
    """The completed build `job_id`, its `build.json` read at the path it resolves to inside the project; None when
    it is confirmed absent or isn't a valid `build.json` of its own job. One that resolves outside the project refuses
    the seal by name, `storage.path_refused` (FR-063), before anything is changed."""
    given = layout.staged_build_manifest(job_id)
    try:
        path = strictly("stat", given, functools.partial(build_json_path, layout, job_id))
    except Absent:
        return None
    except PathOutsideRootError:
        raise RecoveryRefusedError(build_json_refused(layout, job_id).finding()) from None
    raw = _read(path, MANIFEST_CAP)
    return None if raw is None else completed_build_from(layout, job_id, path, raw)


def _read_intent(layout: ProjectLayout, job_id: str) -> _Intent | None:
    raw = _read(layout.seal_intent(job_id), INTENT_CAP)
    if raw is None:
        return None
    try:
        return _Intent(job_id, SealIntent.model_validate_json(raw))
    except ValueError:  # a ValidationError or a ContractRefusal is a ValueError
        raise _unreadable_intent(layout, job_id) from None


def _kind(path: Path) -> int | None:
    """The `stat` type of `path` itself, a link not followed; None when it is confirmed absent."""
    try:
        return stat.S_IFMT(lstat_strict(path).st_mode)
    except Absent:
        return None


def _jobs(layout: ProjectLayout, read: list[CompletedBuild]) -> list[_Job]:
    """Each job folder in staging, by job id. Each completed build it reads is added to `read` as it is read, so a
    refusal of a later folder leaves the earlier reads for the caller to report (FR-051)."""
    jobs: list[_Job] = []
    for name in names_strict(layout.staging):
        try:
            folder = layout.staged_build(name)
        except ValueError:
            continue
        if _is(folder, stat.S_IFDIR):
            build = _read_build(layout, name)
            if build is not None:
                read.append(build)
            intent = _read_intent(layout, name)
            taken, results = _kind(layout.taken_results(name)), exists_strict(folder / _RESULTS)
            hand_back = taken == stat.S_IFDIR and not results
            jobs.append(_Job(name, build, intent, taken is not None, results, hand_back))
    return jobs


def _committed(layout: ProjectLayout, label: str) -> bool:
    """Whether `<label>/manifest.json` stands as a regular file: the version is published."""
    path = layout.sealed_version(label) / MANIFEST
    try:
        return stat.S_ISREG(strictly("stat", path, lambda: os.stat(path)).st_mode)
    except Absent:
        return False


@dataclass(frozen=True)
class _StagedManifest:
    """The staged manifest of a listed check: its raw bytes, as a document and parsed."""

    raw: bytes
    document: dict[str, Any]
    manifest: BundleManifest


def _staged(layout: ProjectLayout, folder: Path, listed_sha256: str) -> _StagedManifest | None:
    """The staged manifest of the result at `folder`, when its raw bytes have the listed sha256 and every file of
    the result hashes to it; None when one is confirmed absent or different."""
    raw = _read(folder / MANIFEST, MANIFEST_CAP)
    if raw is None or hashlib.sha256(raw).hexdigest() != listed_sha256:
        return None
    if verify_bundle_strict(layout, _relative(layout, folder), listed_sha256):
        return None
    manifest = parse_manifest(raw)
    return _StagedManifest(raw, json.loads(raw), manifest) if manifest is not None else None


def _staged_texts(folder: Path, staged: _StagedManifest) -> dict[str, bytes] | None:
    """The bytes of each text file of the staged result at `folder`, read strictly for publishing; None when one
    is confirmed absent, leaves the folder or no longer hashes to the manifest."""
    try:
        return carry.read_texts(folder, staged.manifest, read_strict)
    except (Absent, ValueError):  # a PathOutsideRootError is a ValueError
        return None


def _same_bytes(layout: ProjectLayout, entry: CarriedEntry, expected: bytes) -> bool:
    """Whether the bundle at `entry.sealed_path` holds `expected` as its manifest, and its files match it."""
    raw = _read(layout.root / entry.sealed_path / MANIFEST, MANIFEST_CAP)
    if raw != expected:
        return False
    return not verify_bundle_strict(layout, entry.sealed_path, hashlib.sha256(expected).hexdigest())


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
    if exists_strict(layout.root / entry.sealed_path):
        expected = (
            None if staged is None else carry.sealed_manifest_bytes(staged.document, entry, label, digest)
        )
        if expected is None or not _same_bytes(layout, entry, expected):
            raise _conflict(
                entry.sealed_path,
                f"{entry.sealed_path} stands, but it doesn't hold the check the interrupted seal of {label} carried "
                f"from staged build {item.job_id}, so nothing was changed.",
                f"Compare {entry.sealed_path} with the staged result, keep the one you trust, then seal again.",
            )
        return _Listed(entry, landed=True)
    texts = None if staged is None else _staged_texts(folder, staged)
    if staged is None or texts is None:
        return _Listed(entry)
    return _Listed(entry, carried=carry.listed_carried(entry, staged.raw, staged.manifest, texts))


def _judge_committed(
    layout: ProjectLayout, item: _Intent, choice: SealedBinaries | None
) -> tuple[bytes, tuple[_Listed, ...]]:
    """Judge a committed intent: its version digest, its version's files and each listed check. The bytes of the
    version's manifest it judged, for the claim, and the listed checks."""
    label = item.intent.version
    version = _relative(layout, layout.sealed_version(label))
    raw = _read(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
    published = None if raw is None else hashlib.sha256(raw).hexdigest()
    if published != item.intent.manifest_sha256:
        raise _conflict(
            version,
            f"The interrupted seal of {label} recorded the version digest {item.intent.manifest_sha256}, but "
            f"{version}/{MANIFEST} has {published or 'no readable bytes'}, so nothing was changed.",
            f"Find out which seal published {version}, then remove the intent of staged build {item.job_id} by hand.",
        )
    if findings := verify_bundle_strict(layout, version, item.intent.manifest_sha256, choice):
        raise RecoveryRefusedError(*findings)
    assert raw is not None  # its sha256 is the intent's version digest
    return raw, tuple(_plan_listed(layout, item, check) for check in item.intent.carried)


def _claims_by_build_digest(layout: ProjectLayout) -> dict[str, tuple[LabelClaim, Path]]:
    """Each build digest a valid claim file names, with that claim and its file, the lowest label first."""
    found: dict[str, tuple[LabelClaim, Path]] = {}
    for claim, path in sorted(read_claims_strictly(layout), key=lambda pair: int(pair[0].version[1:])):
        found.setdefault(claim.build_digest, (claim, path))
    return found


def _version_manifest(layout: ProjectLayout, label: str) -> tuple[bytes, BundleManifest] | None:
    """The bytes of `<label>/manifest.json` and its parsed manifest; None when absent or no manifest."""
    raw = _read(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
    manifest = None if raw is None else parse_manifest(raw)
    return None if raw is None or manifest is None else (raw, manifest)


def _stands(layout: ProjectLayout, claim: LabelClaim, choice: SealedBinaries | None) -> bool:
    """Whether the version `claim` names stands with the claimed digest and its files hash to its manifest."""
    found = _version_manifest(layout, claim.version)
    if found is None or hashlib.sha256(found[0]).hexdigest() != claim.manifest_sha256:
        return False
    folder = _relative(layout, layout.sealed_version(claim.version))
    return not verify_bundle_strict(layout, folder, claim.manifest_sha256, choice)


def _orphans(
    layout: ProjectLayout,
    jobs: Sequence[_Job],
    claims: dict[str, tuple[LabelClaim, Path]],
    choice: SealedBinaries | None,
) -> tuple[list[CompletedBuild], list[tuple[CompletedBuild, LabelClaim, Path]]]:
    """Each completed build with `results.taken/` and no intent: to hand back when `results/` doesn't stand beside
    it, or, when a claim file names it and its version stands and verifies, a cleanup to resume."""
    hand_backs: list[CompletedBuild] = []
    resumed: list[tuple[CompletedBuild, LabelClaim, Path]] = []
    for job in jobs:
        if job.intent is not None or not job.taken or job.build is None:
            continue
        found = claims.get(job.build.digest)
        if found is not None and _stands(layout, found[0], choice):
            resumed.append((job.build, *found))
        elif job.hand_back:
            hand_backs.append(job.build)
    return hand_backs, resumed


def _unclaimed(
    layout: ProjectLayout,
    claims: dict[str, tuple[LabelClaim, Path]],
    intended: set[str],
    choice: SealedBinaries | None,
) -> list[_Unclaimed]:
    """Each version folder that neither a claim file nor an intent names, whose manifest gives its claim and whose
    files hash to it. One whose files don't stays unclaimed, and verification reports it."""
    claimed = {claim.version for claim, _ in claims.values()} | intended
    found: list[_Unclaimed] = []
    for label in sorted(set(version_folders_strictly(layout)) - claimed, key=lambda label: int(label[1:])):
        manifest = _version_manifest(layout, label)
        if manifest is None or manifest[1].version != label or manifest[1].build_digest is None:
            continue
        raw, digest = manifest[0], hashlib.sha256(manifest[0]).hexdigest()
        if verify_bundle_strict(layout, _relative(layout, layout.sealed_version(label)), digest, choice):
            continue
        found.append(_Unclaimed(label, raw, digest, manifest[1].build_digest))
    return found


def _is_removing(layout: ProjectLayout, name: str) -> bool:
    """Whether `name` in staging is `.removing-<job-id>`, the name the cleanup renames a build's folder to."""
    if not name.startswith(_REMOVING):
        return False
    try:
        return layout.removing_build(name.removeprefix(_REMOVING)).name == name
    except ValueError:
        return False


def _debris(layout: ProjectLayout, jobs: Sequence[_Job]) -> list[Path]:
    """Each `.seal-assembly-<16 hex>/` and `.removing-<job-id>/` folder in staging and each
    `<job-id>/.seal.json.<16 hex>.tmp` file."""
    found = [
        layout.staging / name
        for name in names_strict(layout.staging)
        if (_SEAL_ASSEMBLY.fullmatch(name) or _is_removing(layout, name))
        and _is(layout.staging / name, stat.S_IFDIR)
    ]
    for job in jobs:
        folder = layout.staged_build(job.job_id)
        found += [
            folder / name
            for name in names_strict(folder)
            if _INTENT_TEMPORARY.fullmatch(name) and _is(folder / name, stat.S_IFREG)
        ]
    return found


def _claimed_digests(layout: ProjectLayout, claims: dict[str, tuple[LabelClaim, Path]]) -> set[str]:
    """The build digests a claim names, each claim file's and each version folder's own (`labels`'s computed
    claim), as `cleanup` counts them."""
    digests = set(claims)
    for label in version_folders_strictly(layout):
        manifest = _version_manifest(layout, label)
        if manifest is not None and manifest[1].version == label and manifest[1].build_digest is not None:
            digests.add(manifest[1].build_digest)
    return digests


@dataclass
class _CleanupPlanner:
    """The cleanups recovery runs, planned in the order they run: each removes the builds at or before its sealed
    build in the order, and those a claim names, keeping a build that another recovery step still needs."""

    ordered: list[CompletedBuild]
    claimed: set[str]
    interrupted: set[str]
    removed: set[str]
    intents: set[str]  # the job ids whose intent stands when their cleanup runs: the committed ones

    def plan(self, sealed: str) -> PlannedCleanup:
        self.interrupted.discard(sealed)
        live = [build for build in self.ordered if build.job_id not in self.removed]
        position = next((index for index, build in enumerate(live) if build.job_id == sealed), -1)
        others = [
            build.job_id
            for index, build in enumerate(live)
            if build.job_id != sealed and (index <= position or build.digest in self.claimed)
        ]
        kept = tuple(job_id for job_id in others if job_id in self.interrupted)
        doomed = (*(job_id for job_id in others if job_id not in kept), sealed)
        self.removed |= set(doomed)
        return PlannedCleanup(doomed, kept, frozenset(self.intents & set(doomed)))


def _stuck(jobs: Sequence[_Job], pending: set[str], abandoned: Sequence[_Abandoned]) -> set[str]:
    """The jobs whose hand-back leaves both `results.taken/` and `results/`: the builds a later cleanup needs."""
    handed = {item.item.job_id for item in abandoned if item.build is not None}
    handed |= {job.job_id for job in jobs if job.intent is None and job.taken and job.job_id not in pending}
    return {job.job_id for job in jobs if job.job_id in handed and job.taken and job.results}


def _cleanup_planner(
    layout: ProjectLayout,
    jobs: Sequence[_Job],
    claims: dict[str, tuple[LabelClaim, Path]],
    pending: set[str],
    abandoned: Sequence[_Abandoned],
) -> _CleanupPlanner:
    """The planner of recovery's cleanups. A build is interrupted while a later step still needs it: a completion or
    resumed cleanup not yet run (`pending`), or a build whose `results.taken/` the hand-back leaves, as `results/`
    stands too. A build whose intent is abandoned with its build gone is removed first. Only a `committed` build's
    intent still stands when a cleanup runs, a pending one with an intent; an abandoned one is removed before."""
    committed = {job.job_id for job in jobs if job.job_id in pending and job.intent is not None}
    stuck = _stuck(jobs, pending, abandoned)
    ordered = sorted(
        (job.build for job in jobs if job.build is not None),
        key=lambda build: (build.manifest.completed_at, build.job_id),
    )
    gone = {item.item.job_id for item in abandoned if item.build is None}
    return _CleanupPlanner(ordered, _claimed_digests(layout, claims), pending | stuck, gone, committed)


def _stale_managed(
    layout: ProjectLayout, choice: SealedBinaries | None
) -> tuple[tuple[str, ...], dict[str, str]]:
    """The managed files that are absent or differ from their content for `choice`, read strictly at the paths they
    resolve to, with each one read by that path and the sha256 of its bytes (FR-051). The managed files'
    containment check runs first (FR-063): one that resolves outside the project refuses the seal before either is
    read and anything is written."""
    machine = strictly("stat", layout.machine, functools.partial(contained_machine, layout))
    paths = (
        machine
        if isinstance(machine, IgnoresRefused)
        else strictly("stat", layout.machine, functools.partial(contained_managed, layout))
    )
    if isinstance(paths, IgnoresRefused):
        raise RecoveryRefusedError(paths.finding)
    stale: list[str] = []
    seen: dict[Path, bytes] = {}
    for name, wanted in managed_contents(choice):
        path = paths[name]
        try:
            current = strictly("read", path, functools.partial(read_managed, path, len(wanted)))
        except Absent:
            current = None
        if current is not None:
            seen[path] = current
        if current != wanted:
            stale.append(name)
    return tuple(stale), managed_reads(layout, seen)


def _claimed(layout: ProjectLayout, item: _Intent) -> bool:
    """Whether a file stands at the name of the claim of `item`'s version."""
    return exists_strict(layout.label_claim(item.intent.version, item.intent.manifest_sha256[:12]))


def _cleanups(
    layout: ProjectLayout,
    planner: _CleanupPlanner,
    orphans: Sequence[tuple[CompletedBuild, LabelClaim, Path]],
    judged: Sequence[tuple[_Intent, tuple[bytes, tuple[_Listed, ...]]]],
) -> tuple[list[_Resumed], list[_Completion]]:
    """The resumed cleanup of each orphan and the completion of each committed seal, each with the cleanup
    ``planner`` plans for it."""
    resumed = [_Resumed(build, claim, path, planner.plan(build.job_id)) for build, claim, path in orphans]
    completions = [
        _Completion(item, raw, _claimed(layout, item), listed, planner.plan(item.job_id))
        for item, (raw, listed) in judged
    ]
    return resumed, completions


def _intents(jobs: Sequence[_Job]) -> list[_Intent]:
    """The intents of ``jobs``, in version order."""
    return sorted(
        (job.intent for job in jobs if job.intent is not None),
        key=lambda item: (int(item.intent.version[1:]), item.job_id),
    )


def _builds(jobs: Sequence[_Job]) -> list[CompletedBuild]:
    """The completed builds of ``jobs``."""
    return [job.build for job in jobs if job.build is not None]


def _abandoned(jobs: Sequence[_Job], uncommitted: Sequence[_Intent]) -> list[_Abandoned]:
    """Each intent whose seal never committed, with the build and hand-back its job holds."""
    by_id = {job.job_id: job for job in jobs}
    return [_Abandoned(item, by_id[item.job_id].build, by_id[item.job_id].hand_back) for item in uncommitted]


def _plan(layout: ProjectLayout, choice: SealedBinaries | None, read: list[CompletedBuild]) -> _Plan:
    """Judge every input with strict reads; nothing is written. `Indeterminate` or `RecoveryRefusedError` refuse.
    The completed builds read so far are added to `read`, a refusal included."""
    jobs = _jobs(layout, read)
    intents = _intents(jobs)
    committed = [item for item in intents if _committed(layout, item.intent.version)]
    judged = [(item, _judge_committed(layout, item, choice)) for item in committed]
    abandoned = _abandoned(jobs, [item for item in intents if item not in committed])
    claims = _claims_by_build_digest(layout)
    hand_backs, orphans = _orphans(layout, jobs, claims, choice)
    unclaimed = _unclaimed(layout, claims, {item.intent.version for item in intents}, choice)
    debris = _debris(layout, jobs)
    resumed: list[_Resumed] = []
    completions: list[_Completion] = []
    if orphans or judged:
        pending = {build.job_id for build, _, _ in orphans} | {item.job_id for item in committed}
        planner = _cleanup_planner(layout, jobs, claims, pending, abandoned)
        resumed, completions = _cleanups(layout, planner, orphans, judged)
    managed, reads = _stale_managed(layout, choice) if judged else ((), {})
    builds = build_json_reads(layout, _builds(jobs))
    return _Plan(
        tuple(debris),
        tuple(abandoned),
        tuple(hand_backs),
        tuple(resumed),
        tuple(completions),
        tuple(unclaimed),
        managed,
        builds | reads,
    )


# The actions: each runs from the plan, and reads nothing to decide what to remove.


def _debris_kept(layout: ProjectLayout, path: Path, error: OSError) -> Finding:
    shown = _relative(layout, path)
    reason = errno.errorcode.get(error.errno or 0, type(error).__name__)
    return _finding(
        CLEANUP_FAILED,
        "staging",
        f"{shown}, left by a seal that stopped, couldn't be removed ({reason}); it stays in staging.",
        "Remove it by hand, or leave it: the next seal removes it.",
        Severity.warning,
        path=shown,
    )


def _remove_debris(layout: ProjectLayout, debris: Sequence[Path]) -> list[Finding]:
    """Remove each piece of `debris`; nothing reads one, so a removal that fails is the warning
    `storage.cleanup_failed` (FR-060), what is left stays for the next seal, and recovery goes on."""
    kept: list[Finding] = []
    for path in debris:
        try:
            if path.parent == layout.staging:  # a folder: an assembly, or a removal cut short
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError as error:
            kept.append(_debris_kept(layout, path, error))
    return kept


def _hand_back_taken(build: CompletedBuild, lock: ProjectLock) -> None:
    """Rename `results.taken/` back to `results/`, which the plan found to stand and not to stand; nothing is
    looked at again."""
    hand_back(build, lock)
    sync_folder(build.folder)


def _abandon(layout: ProjectLayout, lock: ProjectLock, abandoned: _Abandoned) -> Finding | None:
    """An intent whose version isn't published: removed with the hand-back while its build is complete; with its
    build confirmed gone, what is left of its folder is removed, and the finding that says so."""
    item, build = abandoned.item, abandoned.build
    if build is None:
        remove_staged_build(layout, item.job_id, intent=True)  # the plan read this intent
        return _build_gone(layout, item)
    layout.seal_intent(item.job_id).unlink()
    sync_folder(build.folder)
    if abandoned.hand_back:
        _hand_back_taken(build, lock)
    return None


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


def _claim_carry_restore(
    layout: ProjectLayout, completion: _Completion, choice: SealedBinaries | None, managed: Sequence[str]
) -> _Steps:
    """Steps 10 to 12 from the plan: the claim from the manifest bytes it judged, the checks from the bytes it read
    and the managed files it found to differ, with no read in between."""
    intent = completion.item.intent
    label = intent.version
    completed: list[RecoveryStep] = []
    done = 0
    try:
        claim = write_label_claim(layout, label, completion.manifest)
        if not completion.claimed:
            completed.append(RecoveryStep.claim)
        done = 1
        pending = [listed.carried for listed in completion.listed if listed.carried is not None]
        carry.publish_carried(layout, label, intent.manifest_sha256, pending)
        if pending:
            completed.append(RecoveryStep.carried_checks)
        done = 2
        restored = restore_managed_files(layout, choice, managed)
    except (OSError, LabelClaimUnavailableError):
        raise RecoveryRefusedError(_seal_incomplete(label, _STEPS[done:])) from None
    if isinstance(restored, IgnoresRefused):
        raise RecoveryRefusedError(restored.finding, _seal_incomplete(label, _STEPS[done:]))
    if restored.restored:
        completed.append(RecoveryStep.managed_files)
    paths = tuple(_relative(layout, layout.machine / name) for name in restored.restored)
    return _Steps(claim, tuple(completed), paths, restored.findings)


def _complete(
    layout: ProjectLayout, completion: _Completion, choice: SealedBinaries | None, managed: Sequence[str]
) -> RecoveredVersion:
    """Complete a committed intent: its claim, its carried checks, the managed files `managed` and the planned
    cleanup."""
    intent = completion.item.intent
    label = intent.version
    steps = _claim_carry_restore(layout, completion, choice, managed)
    standing = tuple(
        listed.entry for listed in completion.listed if listed.landed or listed.carried is not None
    )
    cleanup = clean_staging(
        layout,
        completion.item.job_id,
        steps.claim,
        [layout.root / entry.sealed_path for entry in standing],
        completion.cleanup,
    )
    completed = steps.completed
    if all(finding.code != CLEANUP_FAILED for finding in cleanup.findings):
        completed += (RecoveryStep.staging_cleanup,)
    lost = tuple(
        _carry_lost(label, listed.entry) for listed in completion.listed if listed.entry not in standing
    )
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


def _resume(layout: ProjectLayout, resumed: _Resumed) -> RecoveredVersion:
    """Finish the planned cleanup of step 13 that a seal killed after its intent's removal left."""
    claim = resumed.claim
    cleanup = clean_staging(layout, resumed.build.job_id, resumed.claim_file, [], resumed.cleanup)
    failed = any(finding.code == CLEANUP_FAILED for finding in cleanup.findings)
    completed = () if failed else (RecoveryStep.staging_cleanup,)
    return RecoveredVersion(
        version=claim.version,
        path=_relative(layout, layout.sealed_version(claim.version)),
        manifest_sha256=claim.manifest_sha256,
        build_digest=claim.build_digest,
        completed=completed,
        carried=(),
        managed_files=(),
        staging_removed=cleanup.removed,
        findings=(_recovered(claim.version, completed), *cleanup.findings),
    )


def _claim(layout: ProjectLayout, unclaimed: _Unclaimed) -> RecoveredVersion:
    label = unclaimed.label
    try:
        write_label_claim(layout, label, unclaimed.manifest)
    except (OSError, LabelClaimUnavailableError):
        raise RecoveryRefusedError(_seal_incomplete(label, _STEPS[:1])) from None
    return RecoveredVersion(
        version=label,
        path=_relative(layout, layout.sealed_version(label)),
        manifest_sha256=unclaimed.manifest_sha256,
        build_digest=unclaimed.build_digest,
        completed=(RecoveryStep.claim,),
        carried=(),
        managed_files=(),
        staging_removed=(),
        findings=(_recovered(label, (RecoveryStep.claim,)),),
    )


def _act(layout: ProjectLayout, lock: ProjectLock, plan: _Plan, choice: SealedBinaries | None) -> Recovery:
    debris = _remove_debris(layout, plan.debris)
    gone = [finding for item in plan.abandoned if (finding := _abandon(layout, lock, item)) is not None]
    for build in plan.hand_backs:
        _hand_back_taken(build, lock)
    recovered = [_resume(layout, item) for item in plan.resumed]
    managed = plan.managed  # the first completion restores them; after it they stand
    for item in plan.completions:
        recovered.append(_complete(layout, item, choice, managed))
        managed = ()
    recovered += [_claim(layout, item) for item in plan.unclaimed]
    if gone:
        raise RecoveryRefusedError(*gone)
    ordered = sorted(recovered, key=lambda version: int(version.version[1:]))
    return Recovery(tuple(ordered), tuple(debris))


def recover(
    layout: ProjectLayout,
    lock: ProjectLock,
    choice: SealedBinaries | None,
    reads: Callable[[Mapping[str, str]], None] = lambda _reads: None,
) -> Recovery:
    """Step 1: complete or undo every interrupted seal under the held project `lock`, the storage choice `choice`
    applying to the managed files and to verification. The versions it completed, in label order. Before it acts,
    while they stand, `reads` is handed the `build.json` of each staged build and each managed file the plan read,
    by the project-relative path it was read at, with the sha256 of its bytes (spec 003, FR-051). A refusal is
    `RecoveryRefusedError`: before any write, for an intent that conflicts or can't be read, or any input whose read
    is indeterminate; after the rest of the recovery, for an intent whose staged build is gone."""
    lock.check(layout.root)
    read: list[CompletedBuild] = []
    try:
        plan = _plan(layout, choice, read)
    except Indeterminate as error:
        reads(build_json_reads(layout, read))
        raise indeterminate(layout, error) from None
    except RecoveryRefusedError:
        reads(build_json_reads(layout, read))  # a refusal of a later folder keeps the builds read before it
        raise
    reads(plan.reads)
    return _act(layout, lock, plan, choice)
