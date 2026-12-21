# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seal service: the latest staged build and the record, sealed as the next version (spec 003, FR-015, FR-016,
FR-019, FR-023, FR-024, FR-030, FR-059, FR-060, FR-062; research R6; ADR-0026).

`seal(layout)` holds the project lock once, from its policy check to its last step, and never releases it in
between (FR-060, FR-061). The steps follow research R6:

0. The policy, before anything is written: the product record reads, the project is on its main line
   (`storage.git.check_main_line`) and no label collides (`storage.labels.check_label_collisions_strictly`). The
   collision check reads strictly: a claim file or version manifest that can't be read for another reason than its
   absence refuses the seal with `version.seal_incomplete`, naming the path and the errno.
1. `recovery.recover` completes or undoes every interrupted seal, from its intent alone, with no database and no
   new carry-forward judgement (FR-060). Each completion is `version.recovered`, and `recovered` names the last.
2. The build is the latest completed staged build in the order `(completed_at, job_id)` whose build digest no
   label claim names. With none, a seal that completed an interrupted one answers with that version, so a retry
   needs no new build; any other answers `version.no_staged_build`, with a build as the next action. The label is
   `next_label`.
   Then, still before any write, `ignores.check_tracking` asks git about every file the version plans to hold:
   one git ignores is `ignores.shadowed`, one git would convert at checkout is `ignores.converted` (FR-071), and
   the managed files that differ from their content are found, for step 12 (`ignores.stale_managed_files`).
   A record file that the record's own `.gitignore` excludes isn't part of the record (`ignores.record_ignored`):
   the snapshot leaves it out, and so does every record-changed comparison below, on the build's inputs too.
3. `take_results` renames the build's `results/` to `results.taken/`, the cutoff for late check writers.
4. The record is read from `design/`, junk skipped as `storage.hashing.snapshot` skips it (`record_paths`), and
   the sha256 of the bytes read, the one hash of this step, is compared with the build's recorded inputs: a
   difference is `version.record_changed`, naming each path and `design/`.
5. The build's text outputs are read and hashed, and each staged binary is hashed as a stream; an output whose
   sha256 differs from `build.json`, or that can't be read as a regular file below `build/`, refuses the seal with
   `version.build_changed` before anything is linked. A binary then comes from the object store by the sha256
   `build.json` records, and `link_into` checks its bytes. `build.json` is copied as it stands, and its RFC 8785
   sha256 must still be the build digest.
6. `carry.judge_results` judges each staged result the take set aside: carried, or listed with its reason
   (FR-056, FR-057, FR-062), and nothing is rerun. The carried set it returns is the one step 11 publishes, with
   the bytes of each carried result as it read them. A read of a staged result that fails after its verification
   is no confirmed mismatch: it refuses the seal with `version.seal_incomplete`, naming the path and the errno,
   and the rollback hands the results back untouched.
   Still before any write, git is asked about every file the carried results will hold (as step 2 does for the
   version), and a carried manifest over the readers' cap, once it holds its version, refuses the seal.
7. `assemble_bundle` writes the version under `.benchhand/staging/` with every file's sha256 as written, and the
   manifest last, which lists the check bundles step 6 carried (`carried`, by kind and subject); a manifest over the reader's 16 MiB cap is `storage.budget_exceeded`. The record is then hashed again; any change since step 4 refuses the seal.
8. The seal intent, `staging/<job-id>/seal.json` (`Records.SealIntent`): the label, the version digest, the build
   digest and each carried check by kind, subject and staged manifest sha256, written by `write_new` (a synced
   temporary file linked into place, then the folder synced), so it is on the disk before the commit point.
9. `publish_bundle` renames the version into `sealed/versions/<V>/`, the commit point, once `settle`, asked
   immediately before the rename, lets the seal pass it; False there cancels the seal. A failed sync of the
   folders after the rename is the warning `storage.durability_unconfirmed`, and the seal goes on.
10. `write_label_claim` writes the claim, from the manifest bytes step 8 read.
11. `carry.publish_carried` publishes each carried result as `sealed/<kind>/<V>/<S>/`, one bundle at a time, from
    the bytes step 6 read.
12. `restore_managed_files` brings the managed files step 2 found to differ to the record's storage choice, each
    restore reported. Steps 10 to 12 read nothing of what they write from.
13. `cleanup.clean_staging` removes the sealed staged build and every staged build before it, with their results,
    and `cleanup.collect_garbage` runs the collection. A failure of either is a warning, never a failed seal.

Before the commit point every failure removes the intent and the assembly folder and hands the results back, so
staging is as it was; that includes a `results.taken/` that `take_results` left when it raised after its rename. A refusal keeps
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
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, SealIntent
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.version.seal_schema import CarriedEntry, NotCarriedEntry, RecoveredSeal

from benchhand_core.middleware.digest import canonical_json, canonical_sha256
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store import decoded_text, document_from_text, read_bytes
from benchhand_core.storage import carry
from benchhand_core.storage.atomic import sync_folder, write_new
from benchhand_core.storage.bundles import (
    MANIFEST,
    MANIFEST_CAP,
    SEAL_ASSEMBLY_PREFIX,
    BundleRefusedError,
    StagedBundle,
    assemble_bundle,
    publish_bundle,
)
from benchhand_core.storage.carry import Carried, CarryJudgement
from benchhand_core.storage.cleanup import Cleanup, clean_staging, collect_garbage
from benchhand_core.storage.git import check_main_line
from benchhand_core.storage.hashing import TreeRefusedError, record_paths, snapshot
from benchhand_core.storage.ignores import (
    IgnoresRefused,
    check_tracking,
    record_ignored,
    record_rule_files,
    restore_managed_files,
    stale_managed_files,
)
from benchhand_core.storage.inside import inside, read_regular, sha256_regular
from benchhand_core.storage.labels import (
    LabelClaimUnavailableError,
    check_label_collisions_strictly,
    claimed_build_digests,
    next_label,
    write_label_claim,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock, StorageBusyError
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStoreRefusedError
from benchhand_core.storage.record_changes import RECORD_ROOT, RecordChangedError, check_record_unchanged
from benchhand_core.storage.recovery import (
    RecoveredVersion,
    Recovery,
    RecoveryRefusedError,
    indeterminate,
    recover,
)
from benchhand_core.storage.staging import (
    BUILD_FOLDER,
    CompletedBuild,
    StagingError,
    build_json_reads,
    hand_back,
    input_keys_refused,
    staged_builds_in_order,
    take_results,
)
from benchhand_core.storage.strict_read import Indeterminate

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

Reads = Callable[[Mapping[str, str]], None]
"""Where a seal reports the files it read, each by project-relative path with the sha256 of the bytes read (FR-051),
as each step reads them: `design/product.yaml` as step 0 read it for the policy; the `build.json` of each staged
build and the managed files that step 1's recovery plan read, before it acts; the `build.json` of every completed
staged build as step 2 and step 13 list them, and of every other one as step 6 lists them; the managed files step 2
compares; the record files of step 4; the outputs of step 5 and `build.json`; and each staged result's manifest and
every file of it that step 6 hashed (`CarryJudgement.reads`). Each `build.json` and managed file is named by the path
it resolves to inside the project, where it was read. So a staged build or result the cleanup removes later was
reported while it stood, and a file read twice is reported with the bytes of each read. Not reported, per spec 003
FR-051's scope note: the final snapshot recheck of step 7 and the label-claim and version-manifest reads that only
decide a refusal or a build's eligibility."""

Rows = Callable[[Sequence[carry.StateRow]], None]
"""Where a seal reports the state-database rows it relied on, which are no file (FR-051): each `staged_results` row
that step 6's trust lookup found for a staged result it judged, whether it matched the result's manifest or not, as
the judgement looked them up (`CarryJudgement.rows`). A missing row is named by no entry, and a database that can't
be read gives no rows."""


def _no_report(_reads: Mapping[str, str]) -> None:
    return None


def _no_rows(_rows: Sequence[carry.StateRow]) -> None:
    return None


@dataclass(frozen=True)
class SealOutcome:
    """A published version: its label, its project-relative folder, its version digest, the build digest it sealed,
    the managed files restored (project-relative), the record files read for provenance (project-relative), the
    staged checks carried and those not carried (FR-057), the job ids of the staged builds removed, the bytes of the
    build outputs that staging still holds when every folder left there records its size (else None: FR-064 forbids
    walking staging), and the findings (`ignores.restored`, `storage.durability_unconfirmed`, `storage.cleanup_failed`,
    `storage.build_kept`, `objects.collection_failed`, `objects.collection_deferred`, and from a recovery
    `version.recovered` and `version.carry_lost`). `recovered` is the last interrupted seal this seal completed
    first, None when there was none; when no build was left to seal, the version is that interrupted seal's."""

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
    recovered: RecoveredSeal | None = None


@dataclass(frozen=True)
class SealRefused:
    """A seal that published no version, or whose version stands with steps left (`version.seal_incomplete`): the
    error findings that say so. A `version.no_staged_build` refusal also carries every warning of the recovery
    before it; other refusals may not."""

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
    except RecoveryRefusedError as refused:
        raise _Refused(*refused.findings) from None
    except (TreeRefusedError, BundleRefusedError, ObjectStoreRefusedError) as refused:
        raise _Refused(refused.finding) from None
    except StagingError as refused:
        raise _Refused(refused.finding()) from None
    except OSError as error:
        raise _Refused(_disk_full() if error.errno in _FULL else _write_failed(error)) from None


def _policy(layout: ProjectLayout, environ: Mapping[str, str], reads: Reads) -> Any:
    """Step 0: the product record, once the main line and the labels allow a seal; nothing is written. Its bytes
    are reported as read, before they are parsed, so the stamp names the bytes the policy was decided on."""
    path = documents.PRODUCT.path
    try:
        data = read_bytes(layout.root, path)
        reads({path: hashlib.sha256(data).hexdigest()})
        product = document_from_text(documents.PRODUCT, decoded_text(path, data))
    except RecordError as failure:
        raise _Refused(*failure.findings()) from None
    main_line = check_main_line(
        layout.root, product.storage.main_line if product.storage else None, environ=environ
    )
    if not main_line.allowed:
        raise _Refused(*main_line.findings)
    try:
        collisions = check_label_collisions_strictly(layout)
    except Indeterminate as error:
        raise _Refused(*indeterminate(layout, error, "the version labels").findings) from None
    if collisions:
        raise _Refused(*collisions)
    return product


def _no_staged_build(warnings: Sequence[Finding]) -> _Refused:
    """The refusal with no build to seal, followed by the `warnings` the recovery before it gave, such as a
    `storage.cleanup_failed` for debris it couldn't remove."""
    return _Refused(
        _finding(
            NO_STAGED_BUILD,
            "staging",
            "No completed staged build is left to seal.",
            "Run a build, then seal it.",
        ),
        *warnings,
    )


def _eligible_build(layout: ProjectLayout, reads: Reads = _no_report) -> CompletedBuild | None:
    """Step 2: the latest completed staged build whose build digest no label claim names, None when there is none.
    The `build.json` of each completed build the listing read is reported to `reads`: they choose the candidate."""
    claimed = claimed_build_digests(layout)
    try:
        listed = staged_builds_in_order(layout)
    except StagingError as refused:
        reads(build_json_reads(layout, refused.completed))  # the manifests read before the refusal were read
        raise
    reads(build_json_reads(layout, listed))
    eligible = [build for build in listed if build.digest not in claimed]
    return eligible[-1] if eligible else None


@dataclass(frozen=True)
class SealEstimate:
    """What a seal would hash, read before it takes the lock from names and sizes alone, never file content: whether
    an eligible staged build stands, the record's file count and bytes, and the build's `output_bytes`, None when its
    `build.json` records no size."""

    build: bool
    record_files: int = 0
    record_bytes: int = 0
    output_bytes: int | None = 0


def _size(path: Path) -> int:
    """The size of the regular file `path`, links not followed; 0 for anything else or a file gone."""
    try:
        found = path.lstat()
    except OSError:
        return 0
    return found.st_size if path.is_file() and not path.is_symlink() else 0


def estimate(layout: ProjectLayout, reads: Reads = _no_report) -> SealEstimate:
    """The work of a seal now, for a tool that must choose before the work whether it answers in the call (spec 011,
    FR-011): the latest eligible staged build as step 2 would choose it, and the record as step 4 would walk it. The
    `build.json` of each completed build the choice read is reported to `reads`, as its `output_bytes` decides the
    choice (FR-051). A build or record the walk can't read raises `OSError`; the seal itself then refuses it."""
    build = _eligible_build(layout, reads)
    if build is None:
        return SealEstimate(build=False)
    paths = record_paths(layout.root)
    return SealEstimate(
        build=True,
        record_files=len(paths),
        record_bytes=sum(_size(layout.design / path) for path in paths),
        output_bytes=build.manifest.output_bytes,
    )


@dataclass
class _Attempt:
    """What a seal has done before its commit point: the assembly it staged, the bytes of its manifest, the intent
    it wrote, and whether the publish renamed the assembly."""

    staged: StagedBundle | None = None
    manifest: bytes = b""
    intent: Path | None = None
    committed: bool = False


def _hand_back_failed(layout: ProjectLayout, build: CompletedBuild, error: OSError) -> Finding:
    taken = (build.folder / "results.taken").relative_to(layout.root).as_posix()
    return _finding(
        HAND_BACK_FAILED,
        f"staged build {build.job_id}",
        f"The results of build {build.job_id} couldn't be handed back ({_errno_name(error)}); they stay in {taken}.",
        f"Rename {taken} back to results/, or seal again so that its recovery hands them back.",
    )


def _remove_intent(intent: Path) -> None:
    """Remove the intent this seal wrote; one that stays is removed by the next seal's recovery."""
    with contextlib.suppress(OSError):
        intent.unlink(missing_ok=True)
        sync_folder(intent.parent)


def _roll_back(held: _Held, build: CompletedBuild, attempt: _Attempt) -> Finding | None:
    """Remove the intent and the assembly, and rename `results.taken/` back to `results/` when this seal's take left
    it, a take that raised after its rename included. A hand-back that fails is its finding."""
    layout = held.layout
    if attempt.intent is not None:
        _remove_intent(attempt.intent)
    if attempt.staged is not None:
        shutil.rmtree(attempt.staged.folder, ignore_errors=True)
    taken = build.folder / "results.taken"
    try:
        if taken.is_dir() and not os.path.lexists(build.folder / "results"):
            hand_back(build, held.lock)
    except OSError as error:
        if taken.is_dir():
            return _hand_back_failed(layout, build, error)
    return None


@contextlib.contextmanager
def _rolled_back(held: _Held, build: CompletedBuild, attempt: _Attempt) -> Iterator[None]:
    """Before the commit point every failure, an interrupt included, rolls back and keeps its original error: a
    refusal gets a failed hand-back as one more finding, and any other exception gets it as a note."""
    try:
        with _refusals():
            yield
    except BaseException as error:
        if attempt.committed:
            raise
        problem = _roll_back(held, build, attempt)
        if problem is None:
            raise
        if isinstance(error, _Refused):
            raise _Refused(*error.findings, problem) from None
        error.add_note(problem.message)
        raise


def _without(hashes: Mapping[str, str], left_out: frozenset[str]) -> dict[str, str]:
    """`hashes`, record paths below `design/` and their sha256, without the record-ignored files `left_out`."""
    return {path: sha256 for path, sha256 in hashes.items() if path not in left_out}


def _read_record(
    layout: ProjectLayout, build: CompletedBuild, left_out: frozenset[str], reads: Reads
) -> tuple[dict[str, bytes], dict[str, str]]:
    """Step 4: each record file's bytes, by its key `record/<path>`, and its sha256 by its project-relative path,
    once the sha256 match the build's inputs; the record-ignored files `left_out` are read and compared on neither
    side. A file gone since the walk counts as removed. The files read are reported to `reads` before the
    comparison, so a refusal names the bytes it was decided on."""
    files: dict[str, bytes] = {}
    hashes: dict[str, str] = {}
    for path in record_paths(layout.root):  # each file is hashed as read, once
        if path in left_out:
            continue
        try:
            data = read_regular(layout.design / path, FILE_CAP)
        except FileNotFoundError:
            continue
        files[_RECORD + path] = data
        hashes[path] = hashlib.sha256(data).hexdigest()
    read = {RECORD_ROOT + path: sha256 for path, sha256 in hashes.items()}
    reads(read)
    check_record_unchanged(_without(build.manifest.inputs, left_out), hashes)
    return files, read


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
    """`build.json` as it stands at the path the listing read it at, once its RFC 8785 sha256 is still the build
    digest."""
    with contextlib.suppress(OSError, ValueError):
        raw = read_regular(layout.root / build.read_path, MANIFEST_CAP)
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
) -> frozenset[str]:
    """Before any write: git tracks every file the version plans to hold as written, under the record's own rule
    files where the snapshot will put them (FR-071). Returns the record-ignored files, found among the record's
    files and the build's inputs, which the snapshot leaves out. A build input key that isn't a relative path below
    `design/` refuses first, with `storage.path_refused`."""
    if (refused := input_keys_refused(layout, build)) is not None:
        raise _Refused(refused.finding())
    version = layout.sealed_version(label).relative_to(layout.root).as_posix()
    binaries = set(build.manifest.binaries)
    walked = record_paths(layout.root)  # the names alone: step 4 hashes the bytes it reads
    left_out = record_ignored(layout, walked, staged=build.manifest.inputs, environ=environ)
    if isinstance(left_out, Finding):
        raise _Refused(left_out)
    record = [path for path in walked if path not in left_out]
    texts = [f"{version}/{MANIFEST}", f"{version}/{BUILD_JSON}"]
    texts += [f"{version}/{_RECORD}{path}" for path in record]
    texts += [f"{version}/{_BUILD}{path}" for path in sorted(build.manifest.outputs) if path not in binaries]
    planned = [f"{version}/{_BUILD}{path}" for path in sorted(binaries)]
    placed = record_rule_files(layout, f"{version}/{_RECORD.rstrip('/')}", record)
    if findings := check_tracking(layout, texts, planned, choice, placed=placed, environ=environ):
        raise _Refused(*findings)
    return left_out


@dataclass(frozen=True)
class _Held:
    """What a seal holds for its steps: the layout, the project lock, its cancellation and where it reports what it
    read."""

    layout: ProjectLayout
    lock: ProjectLock
    cancelled: Callable[[], bool]
    settle: Callable[[], bool]
    environ: Mapping[str, str]
    reads: Reads
    rows: Rows = _no_rows


def _build_reads(layout: ProjectLayout, build: CompletedBuild) -> dict[str, str]:
    """Each output step 5 read below the build's `build/`, by project-relative path, with the sha256 its bytes hashed
    to: `_read_outputs` refuses the seal on any other."""
    folder = build.folder.relative_to(layout.root).as_posix()
    return {f"{folder}/{_BUILD}{path}": sha256 for path, sha256 in sorted(build.manifest.outputs.items())}


def _check_carried_tracking(held: _Held, carried: tuple[Carried, ...], choice: Any) -> None:
    """Step 6, still before any write: git tracks every file the carried results plan to hold as written, which
    `_check_tracking` couldn't judge before the results were (FR-071)."""
    if not carried:
        return
    texts, binaries = carry.planned_paths(carried)
    if findings := check_tracking(held.layout, texts, binaries, choice, environ=held.environ):
        raise _Refused(*findings)


def _write_intent(
    layout: ProjectLayout, build: CompletedBuild, label: str, carried: tuple[Carried, ...], attempt: _Attempt
) -> None:
    """Step 8: the seal intent of the assembly `attempt.staged`, `staging/<job-id>/seal.json`, on the disk before
    the commit point. An intent that already stands there is no intent of this seal's and stays (`FileExistsError`)."""
    staged = attempt.staged
    assert staged is not None  # step 7 assembled it
    attempt.manifest = read_regular(staged.folder / MANIFEST, MANIFEST_CAP)
    intent = SealIntent.model_validate(
        {
            "version": label,
            "manifest_sha256": hashlib.sha256(attempt.manifest).hexdigest(),
            "build_digest": build.digest,
            "carried": [
                {
                    "kind": item.entry.kind,
                    "subject": item.entry.subject,
                    "staged_manifest_sha256": item.entry.staged_manifest_sha256,
                }
                for item in carried
            ],
        }
    )
    path = layout.seal_intent(build.job_id)
    data = canonical_json(intent.model_dump(mode="json"))
    try:
        write_new(path, data)
    except FileExistsError:
        raise
    except BaseException:
        attempt.intent = path  # the intent may stand: a failed folder sync comes after its link
        raise
    attempt.intent = path


def _judged(
    layout: ProjectLayout, build: CompletedBuild, label: str, record_hashes: Mapping[str, str], held: _Held
) -> CarryJudgement:
    """Step 6: `carry.judge_results`. A read of a staged result that fails after its verification confirms no
    mismatch, so the seal refuses with `version.seal_incomplete`, naming the path and the errno, and rolls back.
    On a refusal, the files it read before it are reported here, before the rollback moves `results.taken` back
    (FR-051): the staged results it hashed and, for a refused listing, the `build.json` that listing read, with the
    `staged_results` rows it found."""
    read: dict[str, str] = {}
    rows: list[carry.StateRow] = []
    try:
        return carry.judge_results(layout, build, label, record_hashes, held.lock, read, rows)
    except StagingError as refused:
        held.reads({**read, **build_json_reads(layout, refused.completed)})
        held.rows(rows)
        raise
    except Indeterminate as error:
        held.reads(read)
        held.rows(rows)
        judged = f"the staged results of build {build.job_id}"
        raise _Refused(*indeterminate(layout, error, judged).findings) from None


def _assemble(  # noqa: PLR0913 - the seal's held state, its plan and the record-ignored files step 2 found
    held: _Held, build: CompletedBuild, label: str, choice: Any, attempt: _Attempt, left_out: frozenset[str]
) -> tuple[StagedBundle, tuple[str, ...], CarryJudgement]:
    """Steps 3 to 8: the version assembled in staging, the record files it read and the carry-forward judgement,
    with the intent written. `_rolled_back` undoes them on any failure."""
    layout, cancelled = held.layout, held.cancelled
    take_results(build, held.lock)
    record, record_hashes = _read_record(layout, build, left_out, held.reads)
    texts, binaries = _read_outputs(build)
    held.reads(_build_reads(layout, build))
    build_json = _read_build_json(layout, build)
    held.reads({build.read_path: hashlib.sha256(build_json).hexdigest()})
    judgement = _judged(layout, build, label, record_hashes, held)  # step 6
    held.reads(judgement.reads)
    held.rows(judgement.rows)
    _check_carried_tracking(held, judgement.carried, choice)
    staged = attempt.staged = assemble_bundle(
        layout,
        FilesystemObjectStore(layout),
        path=layout.sealed_version(label).relative_to(layout.root).as_posix(),
        kind=BundleKind.versions,
        files={**record, **texts, BUILD_JSON: build_json},
        binaries=binaries,
        fields=_version_fields(build, label, judgement.carried),
        cancelled=cancelled,
        prefix=SEAL_ASSEMBLY_PREFIX,
    )
    current = snapshot(layout.root, leave_out=left_out)  # step 7
    check_record_unchanged(_without(build.manifest.inputs, left_out), current)
    _write_intent(layout, build, label, judgement.carried, attempt)  # step 8
    return staged, tuple(sorted(RECORD_ROOT + key.removeprefix(_RECORD) for key in record)), judgement


def _commit(held: _Held, staged: StagedBundle, attempt: _Attempt) -> tuple[Finding, ...]:
    """Step 9: publish the version, the commit point, once `settle` let the seal pass it, immediately before the
    rename. A failure before the rename is `_rolled_back`'s; an `OSError` after it, which can only be a folder sync,
    is the warning `storage.durability_unconfirmed`."""
    layout = held.layout
    target = layout.root / staged.path
    try:
        publish_bundle(layout, staged, cancelled=lambda: not held.settle())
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


@dataclass(frozen=True)
class _Planned:
    """What a seal planned before its commit point for steps 10 to 12: the build, the label, the storage choice,
    the carried results, the bytes of the version's manifest and the managed files that differ."""

    build: CompletedBuild
    label: str
    choice: Any
    carried: tuple[Carried, ...]
    manifest: bytes
    stale: tuple[str, ...]


def _complete(held: _Held, planned: _Planned) -> _Completed:
    """Steps 10 to 13, after the commit point, from what was `planned` before it. A failure of steps 10 to 12 is
    `version.seal_incomplete` with the steps left; step 13's failures are warnings."""
    layout, build, label, carried = held.layout, planned.build, planned.label, planned.carried
    done = 0
    version_sha256 = hashlib.sha256(planned.manifest).hexdigest()
    try:
        claim = write_label_claim(layout, label, planned.manifest)  # step 10
        done = 1
        carry.publish_carried(layout, label, version_sha256, carried)  # step 11
        done = 2
        restored = restore_managed_files(layout, planned.choice, planned.stale)  # step 12
        if isinstance(restored, IgnoresRefused):
            raise _Refused(restored.finding, _seal_incomplete(label, _AFTER_COMMIT[done:]).findings[0])
    except (OSError, LabelClaimUnavailableError):
        raise _seal_incomplete(label, _AFTER_COMMIT[done:]) from None
    paths = tuple((layout.machine / name).relative_to(layout.root).as_posix() for name in restored.restored)
    bundles = [layout.root / item.entry.sealed_path for item in carried]
    cleanup = clean_staging(layout, build.job_id, claim, bundles, reads=held.reads)  # step 13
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


def _recovered_seal(recovered: tuple[RecoveredVersion, ...]) -> RecoveredSeal | None:
    """The last interrupted seal that recovery completed, with the steps it performed, for the seal's answer."""
    if not recovered:
        return None
    last = recovered[-1]
    return RecoveredSeal(version=last.version, completed=list(last.completed))


def _recovery_findings(recovery: Recovery) -> tuple[Finding, ...]:
    return recovery.findings + tuple(finding for version in recovery.versions for finding in version.findings)


def _recovered_only(held: _Held, recovery: Recovery) -> SealOutcome:
    """Step 2 with no build left after a recovery: the answer is the last interrupted seal completed, so a retry
    needs no new build, once the collection of step 13 ran."""
    recovered = recovery.versions
    last = recovered[-1]
    collection = collect_garbage(held.layout, held.lock)
    return SealOutcome(
        version=last.version,
        path=last.path,
        manifest_sha256=last.manifest_sha256,
        build_digest=last.build_digest,
        managed_files_restored=tuple(path for version in recovered for path in version.managed_files),
        inputs=(),
        carried=last.carried,
        not_carried=(),
        staging_removed=tuple(job for version in recovered for job in version.staging_removed),
        staging_retained_bytes=None,
        findings=_once(_recovery_findings(recovery) + collection),
        recovered=_recovered_seal(recovered),
    )


def _stale(held: _Held, choice: Any) -> tuple[str, ...]:
    """Step 2, before any write: the managed files step 12 restores, with each managed file read for the comparison
    reported. One that resolves outside the project refuses the seal here (FR-063), before the commit point."""
    stale = stale_managed_files(held.layout, choice, reads=held.reads)
    if isinstance(stale, IgnoresRefused):
        raise _Refused(stale.finding)
    return stale


def _seal(held: _Held, environ: Mapping[str, str]) -> SealOutcome:
    layout = held.layout
    with _refusals():
        product = _policy(layout, environ, held.reads)
        choice = product.storage.sealed_binaries if product.storage else None
        recovery = recover(layout, held.lock, choice, held.reads)  # step 1
        recovered = recovery.versions
        build = _eligible_build(layout, held.reads)
        if build is None:
            if recovered:
                return _recovered_only(held, recovery)
            raise _no_staged_build(recovery.findings)
        label = next_label(layout)
        left_out = _check_tracking(layout, build, label, choice, environ)
        stale = _stale(held, choice)
    attempt = _Attempt()
    with _rolled_back(held, build, attempt):
        staged, inputs, judgement = _assemble(held, build, label, choice, attempt, left_out)
        warnings = _commit(held, staged, attempt)
    completed = _complete(held, _Planned(build, label, choice, judgement.carried, attempt.manifest, stale))
    return SealOutcome(
        version=label,
        path=staged.path,
        manifest_sha256=completed.version_sha256,
        build_digest=build.digest,
        managed_files_restored=tuple(path for version in recovered for path in version.managed_files)
        + completed.managed_files,
        inputs=inputs,
        carried=tuple(item.entry for item in judgement.carried),
        not_carried=judgement.not_carried,
        staging_removed=tuple(job for version in recovered for job in version.staging_removed)
        + completed.cleanup.removed,
        staging_retained_bytes=completed.cleanup.retained_bytes,
        findings=_once(_recovery_findings(recovery) + judgement.findings + warnings + completed.findings),
        recovered=_recovered_seal(recovered),
    )


def seal(  # noqa: PLR0913 - the project, then each of the seal's hooks by keyword
    layout: ProjectLayout,
    *,
    lock: ProjectLock | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    environ: Mapping[str, str] = os.environ,
    reads: Reads = _no_report,
    rows: Rows = _no_rows,
    settle: Callable[[], bool] | None = None,
) -> SealOutcome | SealRefused:
    """Seal the latest eligible staged build and the record as the next version, under the project lock: the one
    `lock` passed down, or one taken here for the whole seal. `cancelled` is asked before the commit point only.
    `settle` is asked once, immediately before the publishing rename: True lets the seal pass its commit point, and
    False cancels it there (`storage.cancelled`). A job's work answers it in one step with its acceptance of a
    cancel (`ThreadWork.settle`), so a cancel accepted after it can't discard a published version; the default is
    `not cancelled()`. `reads` is handed the files the seal read as it reads them (`Reads`), and `rows` the
    state-database rows it relied on (`Rows`).
    A refusal is a `SealRefused`, a failed write before the commit point included. An interrupt before the commit
    point is raised as it is, once the results are handed back."""
    try:
        with contextlib.ExitStack() as stack:
            held = lock if lock is not None else stack.enter_context(ProjectLock.hold(layout.root))
            held.check(layout.root)
            gate = settle if settle is not None else (lambda: not cancelled())
            return _seal(_Held(layout, held, cancelled, gate, environ, reads, rows), environ)
    except StorageBusyError as busy:
        return SealRefused((busy.finding(),))
    except _Refused as refused:
        return SealRefused(refused.findings)
