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
3. `take_results` renames the build's `results/` to `results.taken/`, the cutoff for late check writers.
4. The record is read from `design/`, junk skipped by `storage.hashing.snapshot`, and the sha256 of the bytes
   read is compared with the build's recorded inputs: a difference is `version.record_changed`, naming each path
   and `design/`.
5. The build's text outputs are read and hashed; an output whose sha256 differs from `build.json`, or that can't
   be read as a regular file below `build/`, refuses the seal with `version.build_changed`. A binary comes from
   the object store by the sha256 `build.json` records, and `link_into` checks its bytes. `build.json` is copied
   as it stands, and its RFC 8785 sha256 must still be the build digest.
6. Carry-forward judgement: bead bhn-9fx2.
7. `assemble_bundle` writes the version under `.benchhand/staging/` with every file's sha256 as written, and the
   manifest last. The record is then hashed again; any change since step 4 refuses the seal.
8. The seal intent: bead bhn-mol-9jv.3.
9. `publish_bundle` renames the version into `sealed/versions/<V>/`, the commit point. A failed sync of the
   folders after the rename is the warning `storage.durability_unconfirmed`, and the seal goes on.
10. `write_label_claim` writes the claim.
11. Carried results: bead bhn-9fx2.
12. `restore_managed_files` brings both managed files to the record's storage choice, each restore reported.
13. Cleanup and collection: bead bhn-5tze.

Before the commit point a refusal, a failure, a full disk (`storage.disk_full`) or a cancellation
(`storage.cancelled`) removes the assembly folder and hands the results back, so staging is as it was; that
includes a `results.taken/` that `take_results` left when it raised after its rename. From the commit point on
the version stands, `cancelled` is no longer asked, and a failure answers `version.seal_incomplete`, naming the
version and the steps left.

Each record file and each text output is read whole, up to `FILE_CAP` bytes; a larger one raises
`FileOverCapError` before the commit point, with the results handed back.
"""

from __future__ import annotations

import contextlib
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

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store import read_document
from benchhand_core.storage.bundles import (
    MANIFEST,
    MANIFEST_CAP,
    BundleRefusedError,
    StagedBundle,
    assemble_bundle,
    publish_bundle,
)
from benchhand_core.storage.git import check_main_line
from benchhand_core.storage.hashing import TreeRefusedError, snapshot
from benchhand_core.storage.ignores import IgnoresRefused, restore_managed_files
from benchhand_core.storage.inside import inside, read_regular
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
DURABILITY_UNCONFIRMED = "storage.durability_unconfirmed"

FILE_CAP = 256 << 20  # bytes; a record file or text output read into a version is at most this large
BUILD_JSON = "build.json"
_RECORD = "record/"
_BUILD = f"{BUILD_FOLDER}/"
_REBUILD = "Run the build again, then seal again."
# The steps this module runs after the commit point, by the names of `version/seal` recovery_step.
_AFTER_COMMIT = ("claim", "managed_files")


@dataclass(frozen=True)
class SealOutcome:
    """A published version: its label, its project-relative folder, its version digest, the build digest it sealed,
    the managed files restored (project-relative), the record files read for provenance (project-relative), and
    the warnings (`ignores.restored`, `storage.durability_unconfirmed`)."""

    version: str
    path: str
    manifest_sha256: str
    build_digest: str
    managed_files_restored: tuple[str, ...]
    inputs: tuple[str, ...]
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


@contextlib.contextmanager
def _refusals() -> Iterator[None]:
    """Turn each named refusal of a step before the commit point into the seal's refusal."""
    try:
        yield
    except RecordChangedError as changed:
        raise _Refused(changed.finding()) from None
    except (TreeRefusedError, BundleRefusedError, ObjectStoreRefusedError) as refused:
        raise _Refused(refused.finding) from None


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


def _hand_back(build: CompletedBuild) -> None:
    """Rename `results.taken/` back to `results/` when this seal's take left it, even a take that raised."""
    if (build.folder / "results.taken").is_dir() and not os.path.lexists(build.folder / "results"):
        hand_back(build)


def _read_record(layout: ProjectLayout, build: CompletedBuild) -> dict[str, bytes]:
    """Step 4: each record file's bytes, by its key `record/<path>`, once their sha256 match the build's inputs. A
    file gone since the walk counts as removed."""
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
    return files


def _read_output(build: CompletedBuild, path: str) -> bytes | None:
    """The bytes of the output `path` below `build/`, None when it isn't a regular file there."""
    try:
        return read_regular(inside(build.folder / BUILD_FOLDER, path), FILE_CAP)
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
    text output hashes to `build.json` and every binary is one of its outputs."""
    outputs = build.manifest.outputs
    binaries = set(build.manifest.binaries)
    changed = sorted(binaries - outputs.keys())
    texts: dict[str, bytes] = {}
    for path, sha256 in sorted(outputs.items()):
        if path in binaries:
            continue
        data = _read_output(build, path)
        if data is None or hashlib.sha256(data).hexdigest() != sha256:
            changed.append(path)
        else:
            texts[_BUILD + path] = data
    if changed:
        raise _build_changed(build, changed)
    return texts, {_BUILD + path: outputs[path] for path in sorted(binaries)}


def _version_fields(build: CompletedBuild, label: str) -> dict[str, Any]:
    parts = {pn: part.model_dump(mode="json", exclude_none=True) for pn, part in build.manifest.parts.items()}
    return {"version": label, "build_digest": build.digest, "parts": parts}


def _assemble(
    layout: ProjectLayout, build: CompletedBuild, label: str, cancelled: Callable[[], bool]
) -> tuple[StagedBundle, tuple[str, ...]]:
    """Steps 3 to 8: the version assembled in staging, and the record keys it read. Any failure removes the
    assembly and hands the results back."""
    staged: StagedBundle | None = None
    try:
        take_results(build)
        record = _read_record(layout, build)
        texts, binaries = _read_outputs(build)
        # STUB(bhn-9fx2): step 6 judges the results that `take_results` listed for carry-forward here.
        staged = assemble_bundle(
            layout,
            FilesystemObjectStore(layout),
            path=layout.sealed_version(label).relative_to(layout.root).as_posix(),
            kind=BundleKind.versions,
            files={**record, **texts, BUILD_JSON: _read_build_json(layout, build)},
            binaries=binaries,
            fields=_version_fields(build, label),
            cancelled=cancelled,
        )
        check_record_unchanged(build.manifest.inputs, snapshot(layout.root))  # step 7
        # STUB(bhn-mol-9jv.3): step 8 writes the seal intent here, before the commit point.
    except BaseException:
        if staged is not None:
            shutil.rmtree(staged.folder, ignore_errors=True)
        _hand_back(build)
        raise
    return staged, tuple(sorted(RECORD_ROOT + key.removeprefix(_RECORD) for key in record))


def _commit(
    layout: ProjectLayout, build: CompletedBuild, staged: StagedBundle, cancelled: Callable[[], bool]
) -> tuple[Finding, ...]:
    """Step 9: publish the version, the commit point. A failure before the rename removes the assembly and hands
    the results back; a failure after it, which can only be a folder sync, is the warning
    `storage.durability_unconfirmed`."""
    target = layout.root / staged.path
    try:
        publish_bundle(layout, staged, cancelled=cancelled)
    except OSError:
        if not staged.folder.exists() and (target / MANIFEST).is_file():
            return (
                _finding(
                    DURABILITY_UNCONFIRMED,
                    staged.path,
                    f"{staged.path} is published, but its folder couldn't be synced to disk.",
                    "Keep the machine running until the disk has written it.",
                    Severity.warning,
                ),
            )
        shutil.rmtree(staged.folder, ignore_errors=True)
        _hand_back(build)
        raise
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


def _complete(
    layout: ProjectLayout, label: str, choice: Any
) -> tuple[str, tuple[str, ...], tuple[Finding, ...]]:
    """Steps 10 to 13, after the commit point: the version digest, the managed files restored and their findings.
    Any failure is `version.seal_incomplete` with the steps left."""
    done = 0
    try:
        manifest = read_regular(layout.sealed_version(label) / MANIFEST, MANIFEST_CAP)
        write_label_claim(layout, label)  # step 10
        done = 1
        # STUB(bhn-9fx2): step 11 publishes each carried result here.
        restored = restore_managed_files(layout, choice)  # step 12
        if isinstance(restored, IgnoresRefused):
            raise _Refused(restored.finding, _seal_incomplete(label, _AFTER_COMMIT[done:]).findings[0])
        # STUB(bhn-5tze): step 13 cleans staging up and runs the collection here.
    except (OSError, LabelClaimUnavailableError):
        raise _seal_incomplete(label, _AFTER_COMMIT[done:]) from None
    paths = tuple((layout.machine / name).relative_to(layout.root).as_posix() for name in restored.restored)
    return hashlib.sha256(manifest).hexdigest(), paths, restored.findings


def _seal(layout: ProjectLayout, cancelled: Callable[[], bool], environ: Mapping[str, str]) -> SealOutcome:
    with _refusals():
        product = _policy(layout, environ)
        # STUB(bhn-mol-9jv.3): step 1 recovers an interrupted seal from its intent here, under this hold.
        build = _eligible_build(layout)
        label = next_label(layout)
        staged, inputs = _assemble(layout, build, label, cancelled)
        warnings = _commit(layout, build, staged, cancelled)
    choice = product.storage.sealed_binaries if product.storage else None
    manifest_sha256, restored, findings = _complete(layout, label, choice)
    return SealOutcome(
        version=label,
        path=staged.path,
        manifest_sha256=manifest_sha256,
        build_digest=build.digest,
        managed_files_restored=restored,
        inputs=inputs,
        findings=warnings + findings,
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
    A refusal is a `SealRefused`; a write failure before the commit point raises its `OSError` with the results
    handed back."""
    try:
        with contextlib.ExitStack() as stack:
            held = lock if lock is not None else stack.enter_context(ProjectLock.hold(layout.root))
            held.check(layout.root)
            return _seal(layout, cancelled, environ)
    except StorageBusyError as busy:
        return SealRefused((busy.finding(),))
    except _Refused as refused:
        return SealRefused(refused.findings)
