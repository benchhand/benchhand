# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal service: the latest staged build and the record, sealed as the next version (spec 003, FR-015, FR-016,
FR-019, FR-023, FR-024, FR-030, FR-059, FR-060, FR-062; research R6; ADR-0026).

`seal(layout)` holds the project lock once, from its policy check to its last step, and never releases it in
between (FR-060, FR-061). The steps follow research R6:

0. The policy, before anything is written: the product record reads, the project is on its main line
   (`storage.git.check_main_line`) and no label collides (`storage.labels.check_label_collisions`).
1. Recovery from an interrupted seal's intent: bead bhn-mol-9jv.3.
2. The build is the latest completed staged build in the order `(completed_at, job_id)` whose build digest no
   label claim names; with none the seal answers `version.no_staged_build`, with a build as the next action. The
   label is `next_label`.
   Then, still before any write, `ignores.check_tracking` asks git about every file the version plans to hold:
   one git ignores is `ignores.shadowed`, one git would convert at checkout is `ignores.converted` (FR-071).
3. `take_results` renames the build's `results/` to `results.taken/`, the cutoff for late check writers.
4. The record is read from `design/`, junk skipped by `storage.hashing.snapshot`, and the sha256 of the bytes
   read is compared with the build's recorded inputs: a difference is `version.record_changed`, naming each path
   and `design/`.
5. The build's text outputs are read and hashed, and each staged binary is hashed as a stream; an output whose
   sha256 differs from `build.json`, or that can't be read as a regular file below `build/`, refuses the seal with
   `version.build_changed` before anything is linked. A binary then comes from the object store by the sha256
   `build.json` records, and `link_into` checks its bytes. `build.json` is copied as it stands, and its RFC 8785
   sha256 must still be the build digest.
6. `carry.judge_results` judges each staged result the take set aside: carried, or listed with its reason
   (FR-056, FR-057, FR-062), and nothing is rerun. The carried set it returns is the one step 11 publishes.
   Still before any write, git is asked about every file the carried results will hold (as step 2 does for the
   version), and a carried manifest over the readers' cap, once it holds its version, refuses the seal.
7. `assemble_bundle` writes the version under `.benchhand/staging/` with every file's sha256 as written, and the
   manifest last, which lists the check bundles step 6 carried (`carried`, by kind and subject); a manifest over the reader's 16 MiB cap is `storage.budget_exceeded`. The record is then hashed again; any change since step 4 refuses the seal.
8. The seal intent: bead bhn-mol-9jv.3.
9. `publish_bundle` renames the version into `sealed/versions/<V>/`, the commit point. A failed sync of the
   folders after the rename is the warning `storage.durability_unconfirmed`, and the seal goes on.
10. `write_label_claim` writes the claim.
11. `carry.publish_carried` publishes each carried result as `sealed/<kind>/<V>/<S>/`, one bundle at a time.
12. `restore_managed_files` brings both managed files to the record's storage choice, each restore reported.
13. `cleanup.clean_staging` removes the sealed staged build and every staged build before it, with their results,
    and `cleanup.collect_garbage` runs the collection. A failure of either is a warning, never a failed seal.

Before the commit point every failure removes the assembly folder and hands the results back, so staging is as it
was; that includes a `results.taken/` that `take_results` left when it raised after its rename. A refusal keeps
its finding, a full disk is `storage.disk_full`, a cancellation `storage.cancelled` and any other `OSError`
`storage.write_failed`, naming only its errno. An interrupt is raised as it is once it is rolled back. A hand-back
that fails is one more finding, `version.hand_back_failed`, or a note on an interrupt. From the commit point on
the version stands, `cancelled` is no longer asked, and a failure answers `version.seal_incomplete`, naming the
version and the steps left.

Each record file and each text output is read whole, up to `FILE_CAP` bytes; a larger record file is
`storage.write_failed` and a larger output `version.build_changed`, both before the commit point. Nothing bounds
the total that the seal holds in memory.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.version.seal_schema import CarriedEntry, NotCarriedEntry

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store import read_document
from benchhand_core.storage import carry
from benchhand_core.storage.bundles import (
    MANIFEST,
    MANIFEST_CAP,
    BundleRefusedError,
    StagedBundle,
    assemble_bundle,
    publish_bundle,
)
from benchhand_core.storage.carry import Carried, CarryJudgement
from benchhand_core.storage.cleanup import Cleanup, clean_staging, collect_garbage
from benchhand_core.storage.git import check_main_line
from benchhand_core.storage.hashing import TreeRefusedError, snapshot
from benchhand_core.storage.ignores import IgnoresRefused, check_tracking, restore_managed_files
from benchhand_core.storage.inside import inside, read_regular, sha256_regular
from benchhand_core.storage.labels import (
    LabelClaimUnavailableError,
    check_label_collisions,
    claimed_build_digests,
    next_label,
    write_label_claim,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock, StorageBusyError
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStoreRefusedError
from benchhand_core.storage.record_changes import RECORD_ROOT, RecordChangedError, check_record_unchanged
from benchhand_core.storage.staging import (
    BUILD_FOLDER,
    CompletedBuild,
    hand_back,
    staged_builds_in_order,
    take_results,
)

NO_STAGED_BUILD = "version.no_staged_build"
BUILD_CHANGED = "version.build_changed"
SEAL_INCOMPLETE = "version.seal_incomplete"
HAND_BACK_FAILED = "version.hand_back_failed"
DURABILITY_UNCONFIRMED = "storage.durability_unconfirmed"
DISK_FULL = "storage.disk_full"
WRITE_FAILED = "storage.write_failed"

FILE_CAP = 256 << 20  # bytes; a record file or text output read into a version is at most this large
BUILD_JSON = "build.json"
_RECORD = "record/"
_BUILD = f"{BUILD_FOLDER}/"
_FULL = frozenset({errno.ENOSPC, errno.EDQUOT})
_REBUILD = "Run the build again, then seal again."
# The steps this module runs after the commit point, by the names of `version/seal` recovery_step.
_AFTER_COMMIT = ("claim", "carried_checks", "managed_files")


@dataclass(frozen=True)
class SealOutcome:
    """A published version: its label, its project-relative folder, its version digest, the build digest it sealed,
    the managed files restored (project-relative), the record files read for provenance (project-relative), the
    staged checks carried and those not carried (FR-057), the job ids of the staged builds removed, the bytes of the
    build outputs that staging still holds when every folder left there records its size (else None: FR-064 forbids
    walking staging), and the findings (`ignores.restored`, `storage.durability_unconfirmed`, `storage.cleanup_failed`,
    `storage.build_kept`, `objects.collection_failed`, `objects.collection_deferred`)."""

    version: str
    path: str
    manifest_sha256: str
    build_digest: str
    managed_files_restored: tuple[str, ...]
    inputs: tuple[str, ...]
    carried: tuple[CarriedEntry, ...]
    not_carried: tuple[NotCarriedEntry, ...]
    staging_removed: tuple[str, ...]
    staging_retained_bytes: int | None
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class SealRefused:
    """A seal that published no version, or whose version stands with steps left (`version.seal_incomplete`): the
    error findings that say so."""

    findings: tuple[Finding, ...]


class _Refused(Exception):
    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = findings


def _finding(
    code: str, subject: str, message: str, action: str, severity: Severity = Severity.error
) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": severity, "subject": subject, "message": message, "action": action}
    )


def _build_changed(build: CompletedBuild, paths: list[str]) -> _Refused:
    return _Refused(
        _finding(
            BUILD_CHANGED,
            f"staged build {build.job_id}",
            f"These outputs of build {build.job_id} differ from its build.json: {', '.join(paths)}.",
            _REBUILD,
        )
    )


def _disk_full() -> Finding:
    return _finding(
        DISK_FULL,
        "seal",
        "The disk is full, so the version wasn't published.",
        "Free disk space, then seal again.",
    )


def _errno_name(error: OSError) -> str:
    return errno.errorcode.get(error.errno or 0, type(error).__name__)


def _write_failed(error: OSError) -> Finding:
    return _finding(
        WRITE_FAILED,
        "seal",
        f"A file of the seal couldn't be read or written ({_errno_name(error)}), so the version wasn't published.",
        "Fix the cause, then seal again.",
    )


@contextlib.contextmanager
def _refusals() -> Iterator[None]:
    """Turn each failure of a step before the commit point into the seal's refusal: a named refusal keeps its
    finding, a full disk is `storage.disk_full` and any other `OSError` is `storage.write_failed`."""
    try:
        yield
    except RecordChangedError as changed:
        raise _Refused(changed.finding()) from None
    except (TreeRefusedError, BundleRefusedError, ObjectStoreRefusedError) as refused:
        raise _Refused(refused.finding) from None
    except OSError as error:
        raise _Refused(_disk_full() if error.errno in _FULL else _write_failed(error)) from None


def _policy(layout: ProjectLayout, environ: Mapping[str, str]) -> Any:
    """Step 0: the product record, once the main line and the labels allow a seal; nothing is written."""
    try:
        product = read_document(layout.root, documents.PRODUCT)
    except RecordError as failure:
        raise _Refused(*failure.findings()) from None
    main_line = check_main_line(
        layout.root, product.storage.main_line if product.storage else None, environ=environ
    )
    if not main_line.allowed:
        raise _Refused(*main_line.findings)
    if collisions := check_label_collisions(layout):
        raise _Refused(*collisions)
    return product


def _eligible_build(layout: ProjectLayout) -> CompletedBuild:
    """Step 2: the latest completed staged build whose build digest no label claim names."""
    claimed = claimed_build_digests(layout)
    eligible = [build for build in staged_builds_in_order(layout) if build.digest not in claimed]
    if not eligible:
        raise _Refused(
            _finding(
                NO_STAGED_BUILD,
                "staging",
                "No completed staged build is left to seal.",
                "Run a build, then seal it.",
            )
        )
    return eligible[-1]


@dataclass
class _Attempt:
    """What a seal has done before its commit point: the assembly it staged, and whether the publish renamed it."""

    staged: StagedBundle | None = None
    committed: bool = False


def _hand_back_failed(layout: ProjectLayout, build: CompletedBuild, error: OSError) -> Finding:
    taken = (build.folder / "results.taken").relative_to(layout.root).as_posix()
    return _finding(
        HAND_BACK_FAILED,
        f"staged build {build.job_id}",
        f"The results of build {build.job_id} couldn't be handed back ({_errno_name(error)}); they stay in {taken}.",
        f"Rename {taken} back to results/, or seal again so that its recovery hands them back.",
    )


def _roll_back(layout: ProjectLayout, build: CompletedBuild, attempt: _Attempt) -> Finding | None:
    """Remove the assembly, and rename `results.taken/` back to `results/` when this seal's take left it, a take
    that raised after its rename included. A hand-back that fails is its finding."""
    if attempt.staged is not None:
        shutil.rmtree(attempt.staged.folder, ignore_errors=True)
    taken = build.folder / "results.taken"
    try:
        if taken.is_dir() and not os.path.lexists(build.folder / "results"):
            hand_back(build)
    except OSError as error:
        if taken.is_dir():
            return _hand_back_failed(layout, build, error)
    return None


@contextlib.contextmanager
def _rolled_back(layout: ProjectLayout, build: CompletedBuild, attempt: _Attempt) -> Iterator[None]:
    """Before the commit point every failure, an interrupt included, rolls back and keeps its original error: a
    refusal gets a failed hand-back as one more finding, and any other exception gets it as a note."""
    try:
        with _refusals():
            yield
    except BaseException as error:
        if attempt.committed:
            raise
        problem = _roll_back(layout, build, attempt)
        if problem is None:
            raise
        if isinstance(error, _Refused):
            raise _Refused(*error.findings, problem) from None
        error.add_note(problem.message)
        raise


def _read_record(layout: ProjectLayout, build: CompletedBuild) -> tuple[dict[str, bytes], dict[str, str]]:
    """Step 4: each record file's bytes, by its key `record/<path>`, and its sha256 by its project-relative path,
    once the sha256 match the build's inputs. A file gone since the walk counts as removed."""
    files: dict[str, bytes] = {}
    hashes: dict[str, str] = {}
    for path in snapshot(layout.root):
        try:
            data = read_regular(layout.design / path, FILE_CAP)
        except FileNotFoundError:
            continue
        files[_RECORD + path] = data
        hashes[path] = hashlib.sha256(data).hexdigest()
    check_record_unchanged(build.manifest.inputs, hashes)
    return files, {RECORD_ROOT + path: sha256 for path, sha256 in hashes.items()}


def _read_output(build: CompletedBuild, path: str) -> bytes | None:
    """The bytes of the output `path` below `build/`, None when it isn't a regular file there."""
    try:
        return read_regular(inside(build.folder / BUILD_FOLDER, path), FILE_CAP)
    except (OSError, ValueError):
        return None


def _staged_sha256(build: CompletedBuild, path: str) -> str | None:
    """The sha256 of the staged binary `path` below `build/`, streamed; None when it isn't a regular file there."""
    try:
        return sha256_regular(inside(build.folder / BUILD_FOLDER, path))
    except (OSError, ValueError):
        return None


def _read_build_json(layout: ProjectLayout, build: CompletedBuild) -> bytes:
    """`build.json` as it stands, once its RFC 8785 sha256 is still the build digest."""
    with contextlib.suppress(OSError, ValueError):
        raw = read_regular(layout.staged_build_manifest(build.job_id), MANIFEST_CAP)
        if canonical_sha256(json.loads(raw)) == build.digest:
            return raw
    raise _build_changed(build, [BUILD_JSON])


def _read_outputs(build: CompletedBuild) -> tuple[dict[str, bytes], dict[str, str]]:
    """Step 5: the text outputs' bytes by their key `build/<path>`, and each binary's sha256 by its key, once every
    output, a staged binary included, hashes to `build.json` and every binary is one of its outputs."""
    outputs = build.manifest.outputs
    binaries = set(build.manifest.binaries)
    changed = sorted(binaries - outputs.keys())
    texts: dict[str, bytes] = {}
    for path, sha256 in sorted(outputs.items()):
        if path in binaries:
            if _staged_sha256(build, path) != sha256:
                changed.append(path)
            continue
        data = _read_output(build, path)
        if data is None or hashlib.sha256(data).hexdigest() != sha256:
            changed.append(path)
        else:
            texts[_BUILD + path] = data
    if changed:
        raise _build_changed(build, changed)
    return texts, {_BUILD + path: outputs[path] for path in sorted(binaries)}


def _version_fields(build: CompletedBuild, label: str, carried: tuple[Carried, ...]) -> dict[str, Any]:
    """The version manifest's fields: its parts and the check bundles it carries, by kind and subject (FR-060)."""
    parts = {pn: part.model_dump(mode="json", exclude_none=True) for pn, part in build.manifest.parts.items()}
    listed = [{"kind": item.entry.kind, "subject": item.entry.subject} for item in carried]
    return {"version": label, "build_digest": build.digest, "parts": parts, "carried": listed}


def _check_tracking(
    layout: ProjectLayout, build: CompletedBuild, label: str, choice: Any, environ: Mapping[str, str]
) -> None:
    """Before any write: git tracks every file the version plans to hold as written (FR-071)."""
    version = layout.sealed_version(label).relative_to(layout.root).as_posix()
    binaries = set(build.manifest.binaries)
    texts = [f"{version}/{MANIFEST}", f"{version}/{BUILD_JSON}"]
    texts += [f"{version}/{_RECORD}{path}" for path in snapshot(layout.root)]
    texts += [f"{version}/{_BUILD}{path}" for path in sorted(build.manifest.outputs) if path not in binaries]
    planned = [f"{version}/{_BUILD}{path}" for path in sorted(binaries)]
    if findings := check_tracking(layout, texts, planned, choice, environ=environ):
        raise _Refused(*findings)


@dataclass(frozen=True)
class _Held:
    """What a seal holds for its steps: the layout, the project lock and its cancellation."""

    layout: ProjectLayout
    lock: ProjectLock
    cancelled: Callable[[], bool]
    environ: Mapping[str, str]


def _check_carried_tracking(held: _Held, carried: tuple[Carried, ...], choice: Any) -> None:
    """Step 6, still before any write: git tracks every file the carried results plan to hold as written, which
    `_check_tracking` couldn't judge before the results were (FR-071)."""
    if not carried:
        return
    texts, binaries = carry.planned_paths(carried)
    if findings := check_tracking(held.layout, texts, binaries, choice, environ=held.environ):
        raise _Refused(*findings)


def _assemble(
    held: _Held, build: CompletedBuild, label: str, choice: Any, attempt: _Attempt
) -> tuple[StagedBundle, tuple[str, ...], CarryJudgement]:
    """Steps 3 to 8: the version assembled in staging, the record files it read and the carry-forward judgement.
    `_rolled_back` undoes them on any failure."""
    layout, cancelled = held.layout, held.cancelled
    take_results(build)
    record, record_hashes = _read_record(layout, build)
    texts, binaries = _read_outputs(build)
    judgement = carry.judge_results(layout, build, label, record_hashes, held.lock)  # step 6
    _check_carried_tracking(held, judgement.carried, choice)
    staged = attempt.staged = assemble_bundle(
        layout,
        FilesystemObjectStore(layout),
        path=layout.sealed_version(label).relative_to(layout.root).as_posix(),
        kind=BundleKind.versions,
        files={**record, **texts, BUILD_JSON: _read_build_json(layout, build)},
        binaries=binaries,
        fields=_version_fields(build, label, judgement.carried),
        cancelled=cancelled,
    )
    check_record_unchanged(build.manifest.inputs, snapshot(layout.root))  # step 7
    # STUB(bhn-mol-9jv.3): step 8 writes the seal intent here, before the commit point.
    return staged, tuple(sorted(RECORD_ROOT + key.removeprefix(_RECORD) for key in record)), judgement


def _commit(
    layout: ProjectLayout, staged: StagedBundle, attempt: _Attempt, cancelled: Callable[[], bool]
) -> tuple[Finding, ...]:
    """Step 9: publish the version, the commit point. A failure before the rename is `_rolled_back`'s; an `OSError`
    after it, which can only be a folder sync, is the warning `storage.durability_unconfirmed`."""
    target = layout.root / staged.path
    try:
        publish_bundle(layout, staged, cancelled=cancelled)
    except BaseException as error:
        attempt.committed = not staged.folder.exists() and (target / MANIFEST).is_file()
        if attempt.committed and isinstance(error, OSError):
            return (
                _finding(
                    DURABILITY_UNCONFIRMED,
                    staged.path,
                    f"{staged.path} is published, but its folder couldn't be synced to disk.",
                    "Keep the machine running until the disk has written it.",
                    Severity.warning,
                ),
            )
        raise
    attempt.committed = True
    return ()


def _seal_incomplete(label: str, left: tuple[str, ...]) -> _Refused:
    return _Refused(
        _finding(
            SEAL_INCOMPLETE,
            label,
            f"The version {label} is published and stands, but these steps are left: {', '.join(left)}.",
            "Seal again: the next seal completes the steps left.",
        )
    )


@dataclass(frozen=True)
class _Completed:
    """What steps 10 to 13 leave: the version digest, the managed files restored, the cleanup and the findings."""

    version_sha256: str
    managed_files: tuple[str, ...]
    cleanup: Cleanup
    findings: tuple[Finding, ...]


def _complete(
    held: _Held, build: CompletedBuild, label: str, choice: Any, carried: tuple[Carried, ...]
) -> _Completed:
    """Steps 10 to 13, after the commit point. A failure of steps 10 to 12 is `version.seal_incomplete` with the
    steps left; step 13's failures are warnings."""
    layout = held.layout
    done = 0
    try:
        manifest = read_regular(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
        claim = write_label_claim(layout, label)  # step 10
        done = 1
        version_sha256 = hashlib.sha256(manifest).hexdigest()
        carry.publish_carried(layout, label, version_sha256, carried)  # step 11
        done = 2
        restored = restore_managed_files(layout, choice)  # step 12
        if isinstance(restored, IgnoresRefused):
            raise _Refused(restored.finding, _seal_incomplete(label, _AFTER_COMMIT[done:]).findings[0])
    except (OSError, LabelClaimUnavailableError):
        raise _seal_incomplete(label, _AFTER_COMMIT[done:]) from None
    paths = tuple((layout.machine / name).relative_to(layout.root).as_posix() for name in restored.restored)
    bundles = [layout.root / item.entry.sealed_path for item in carried]
    cleanup = clean_staging(layout, build, claim, bundles)  # step 13
    collection = collect_garbage(layout, held.lock)
    return _Completed(version_sha256, paths, cleanup, restored.findings + cleanup.findings + collection)


def _once(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    """Each finding once, dropping only an exact repeat of code, subject, path and message: the collection opens the
    state database again, and a database that the seal already found unavailable, for the same reason, is reported
    once."""
    seen: set[tuple[str, str | None, str | None, str]] = set()
    kept: list[Finding] = []
    for finding in findings:
        key = (finding.code, finding.subject, finding.path, finding.message)
        if key not in seen:
            seen.add(key)
            kept.append(finding)
    return tuple(kept)


def _seal(held: _Held, environ: Mapping[str, str]) -> SealOutcome:
    layout = held.layout
    with _refusals():
        product = _policy(layout, environ)
        # STUB(bhn-mol-9jv.3): step 1 recovers an interrupted seal from its intent here, under this hold.
        build = _eligible_build(layout)
        label = next_label(layout)
        choice = product.storage.sealed_binaries if product.storage else None
        _check_tracking(layout, build, label, choice, environ)
    attempt = _Attempt()
    with _rolled_back(layout, build, attempt):
        staged, inputs, judgement = _assemble(held, build, label, choice, attempt)
        warnings = _commit(layout, staged, attempt, held.cancelled)
    completed = _complete(held, build, label, choice, judgement.carried)
    return SealOutcome(
        version=label,
        path=staged.path,
        manifest_sha256=completed.version_sha256,
        build_digest=build.digest,
        managed_files_restored=completed.managed_files,
        inputs=inputs,
        carried=tuple(item.entry for item in judgement.carried),
        not_carried=judgement.not_carried,
        staging_removed=completed.cleanup.removed,
        staging_retained_bytes=completed.cleanup.retained_bytes,
        findings=_once(judgement.findings + warnings + completed.findings),
    )


def seal(
    layout: ProjectLayout,
    *,
    lock: ProjectLock | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    environ: Mapping[str, str] = os.environ,
) -> SealOutcome | SealRefused:
    """Seal the latest eligible staged build and the record as the next version, under the project lock: the one
    `lock` passed down, or one taken here for the whole seal. `cancelled` is asked before the commit point only.
    A refusal is a `SealRefused`, a failed write before the commit point included. An interrupt before the commit
    point is raised as it is, once the results are handed back."""
    try:
        with contextlib.ExitStack() as stack:
            held = lock if lock is not None else stack.enter_context(ProjectLock.hold(layout.root))
            held.check(layout.root)
            return _seal(_Held(layout, held, cancelled, environ), environ)
    except StorageBusyError as busy:
        return SealRefused((busy.finding(),))
    except _Refused as refused:
        return SealRefused(refused.findings)
