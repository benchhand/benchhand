# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Carry-forward: the seal judges each staged check result, and publishes each one it carries (spec 003, FR-056,
FR-057, FR-059, FR-062; research R6 steps 6 and 11, R7; ADR-0026).

`judge_results` is step 6, before any write to `sealed/`. It judges each result the seal took from the sealed
build's `results/` (now `results.taken/`), as `<kind>/<subject>/`, in this order:

1. its staged manifest verifies: every file of the result hashes to the manifest and nothing stands in the folder
   that the manifest doesn't list, else `manifest_unverified`. The manifest and each text file are then read whole,
   once, and those bytes are what step 11 publishes; bytes that differ are `manifest_unverified` too. A read that
   fails says nothing of the bytes, so it raises `Indeterminate`, with the path and the errno, and the seal refuses
   before its commit point with the results handed back;
2. it ran against the sealed build, else `other_build`;
3. its `staged_results` row matches the sha256 of its manifest, so benchhand's writer published it, else
   `writer_unverified`. With no state database, or one the seal can't read, there are no rows and nothing is
   trusted; the audit is never the source (FR-053);
4. each input it recorded has the bytes of the record the seal snapshotted, else `changed_input`, naming each
   input that differs, one that isn't in the snapshot included.

The results of every other completed staged build are `other_build`. A result whose `manifest.json` can't be read
has no staged identity to list, so it is neither carried nor listed. A kind and subject pair is listed once, the
sealed build's result first. No check is rerun.

The judgement's `reads` names each file it read, by project-relative path, with the sha256 of the bytes read
(FR-051): every staged manifest it listed, every file the verification hashed, the manifest and text files read
for publishing, which a carried result holds, and the `build.json` of every other completed staged build, whose
order decides which entry wins when two builds list the same kind and subject. The sealed build's own `build.json` is
not listed again: the seal reports the reads of it that it uses, at steps 2 and 5.

`publish_carried` is step 11, after the version and its claim stand. It publishes each carried result under
`.benchhand/sealed/<kind>/<V>/<S>/`, one bundle at a time: the bytes of its files as the judgement read them (a
recovery's plan reads them for a listed check, `listed_carried`), hashed as written, and its manifest with every
field of the staged one, plus `path`, `kind`, `version` and `version_manifest_sha256`, the version digest
(FR-059). It reads nothing of the staged result, so a failed read after the version's commit point can't stop it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from benchhand_contracts.models.version.seal_schema import CarriedEntry, NotCarriedEntry, NotCarriedReason

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.storage.bundles import (
    MANIFEST,
    MANIFEST_CAP,
    SEAL_ASSEMBLY_PREFIX,
    assemble_bundle,
    check_manifest_size,
    manifest_bytes,
    parse_manifest,
    publish_bundle,
)
from benchhand_core.storage.inside import PathOutsideRootError, inside, read_regular, sha256_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStore
from benchhand_core.storage.staging import CompletedBuild, build_json_reads, staged_builds_in_order
from benchhand_core.storage.state import StateDatabase, storage_registry
from benchhand_core.storage.strict_read import Indeterminate
from benchhand_core.storage.verify import verify_bundle_hashing

RESULT_FILE_CAP = (
    256 << 20
)  # bytes; a file of a staged result read into its sealed copy, the seal's own bound

_SUBJECT = re.compile(r"[^/\\\x00]+")
STAGED_RESULTS = "staged_results"  # the state database's table of the rows that let the seal trust a writer
_CHECK_KINDS = sorted((kind for kind in BundleKind if kind is not BundleKind.versions), key=lambda k: k.value)
_PLACEHOLDER_DIGEST = "0" * 64  # as long as a version digest, for the size of a manifest that awaits it
# The manifest fields this module writes itself; every other field of the staged manifest is kept.
_WRITTEN = frozenset({"files", "path", "kind", "binaries", "version", "version_manifest_sha256"})


@dataclass(frozen=True)
class Carried:
    """A staged result the seal chose to carry: its entry for the seal's answer, the raw bytes of its staged
    manifest and of each of its text files by key, as judged, and the keys of its object-store binaries."""

    entry: CarriedEntry
    manifest: bytes
    files: Mapping[str, bytes]  # the bytes of its files that are not binaries, by key
    binaries: tuple[str, ...]  # the keys of its files that are object-store binaries

    @property
    def texts(self) -> tuple[str, ...]:
        """The keys of its files that are not binaries."""
        return tuple(self.files)


@dataclass(frozen=True)
class _Read:
    """A staged result as read once for publishing: its manifest's raw bytes, parsed, and its text files' bytes."""

    raw: bytes
    manifest: BundleManifest
    files: dict[str, bytes]


@dataclass(frozen=True)
class StateRow:
    """A `staged_results` row the judgement looked up and found, which decided whether a staged result is carried
    or `writer_unverified` (FR-051): its table, its primary key and the sha256 of the RFC 8785 canonical JSON of the
    columns read, `build_digest`, `kind`, `subject` and `manifest_sha256`."""

    table: str
    key: Mapping[str, str]
    sha256: str


@dataclass(frozen=True)
class CarryJudgement:
    """The seal's judgement: the results it carries and those it doesn't, each sorted by kind, then subject, the
    findings of opening the state database, the files it read, and each `staged_results` row it looked up and
    found, in the order it looked them up."""

    carried: tuple[Carried, ...]
    not_carried: tuple[NotCarriedEntry, ...]
    findings: tuple[Finding, ...]
    reads: Mapping[str, str]
    rows: tuple[StateRow, ...] = ()


@dataclass(frozen=True)
class _Staged:
    kind: BundleKind
    subject: str
    folder: Path
    manifest_sha256: str


class _Trust:
    """The `staged_results` rows of one build digest, read once on first use, under the project lock the seal holds.
    A database that isn't open or can't be read has no rows. Each row a lookup finds is added to `consulted`, as it
    decides the verdict whether it matches or not."""

    def __init__(
        self, layout: ProjectLayout, lock: ProjectLock, build_digest: str, consulted: list[StateRow]
    ) -> None:
        self._layout = layout
        self._lock = lock
        self._build_digest = build_digest
        self._rows: dict[tuple[str, str], str] | None = None
        self._consulted = consulted
        self.findings: tuple[Finding, ...] = ()

    def manifest_sha256(self, kind: BundleKind, subject: str) -> str | None:
        if self._rows is None:
            self._rows = self._load()
        found = self._rows.get((kind.value, subject))
        if found is not None:
            self._consulted.append(self._row(kind.value, subject, found))
        return found

    def _row(self, kind: str, subject: str, manifest_sha256: str) -> StateRow:
        key = {"build_digest": self._build_digest, "kind": kind, "subject": subject}
        return StateRow(STAGED_RESULTS, key, canonical_sha256({**key, "manifest_sha256": manifest_sha256}))

    def _load(self) -> dict[tuple[str, str], str]:
        opening = storage_registry().open(self._layout, project_lock=self._lock)
        self.findings = opening.findings
        state = opening.state
        if not isinstance(state, StateDatabase):
            return {}
        try:
            found = state.connection.execute(
                "SELECT kind, subject, manifest_sha256 FROM staged_results WHERE build_digest = ?",
                (self._build_digest,),
            ).fetchall()
        except sqlite3.Error:
            return {}
        finally:
            state.close()
        return {(kind, subject): sha256 for kind, subject, sha256 in found}


def _subfolders(parent: Path) -> list[Path]:
    try:
        return sorted(entry for entry in parent.iterdir() if entry.is_dir())
    except OSError:
        return []


def _staged_results(results: Path) -> Iterator[_Staged]:
    """Each `<kind>/<subject>/` of `results` whose `manifest.json` reads as a regular file, with the sha256 of its
    raw bytes."""
    for kind in _CHECK_KINDS:
        for folder in _subfolders(results / kind.value):
            if not _SUBJECT.fullmatch(folder.name):
                continue
            try:
                digest = sha256_regular(folder / MANIFEST)
            except OSError:
                continue
            yield _Staged(kind, folder.name, folder, digest)


def read_texts(
    folder: Path, manifest: BundleManifest, read: Callable[[Path, int], bytes]
) -> dict[str, bytes] | None:
    """The bytes of each text file `manifest` lists below `folder`, by key, read with `read`; None when one doesn't
    hash to the manifest. A key that leaves `folder` raises `PathOutsideRootError`."""
    binaries = set(manifest.binaries or ())
    files: dict[str, bytes] = {}
    for key, sha256 in manifest.files.items():
        if key in binaries:
            continue
        data = read(inside(folder, key), RESULT_FILE_CAP)
        if hashlib.sha256(data).hexdigest() != sha256:
            return None
        files[key] = data
    return files


def _captured(path: Path, cap: int) -> bytes:
    """The bytes of the regular file `path`, at most `cap`; a read that fails raises `Indeterminate`, since it
    confirms no mismatch."""
    try:
        return read_regular(path, cap)
    except OSError as error:
        raise Indeterminate(path, error) from None


def _verified(layout: ProjectLayout, staged: _Staged, reads: dict[str, str]) -> _Read | None:
    """`staged` read once for publishing, when its files hash to its manifest, nothing else stands in the folder,
    the manifest's bytes still have the sha256 the listing found and each text file read has its listed sha256.
    None is a confirmed mismatch; a read after the verification that fails raises `Indeterminate`. Each file
    hashed or read is added to `reads`, by project-relative path, with the sha256 of its bytes."""
    folder = staged.folder.relative_to(layout.root).as_posix()
    try:
        verified = verify_bundle_hashing(layout, folder)
    except (OSError, ValueError):  # a PathOutsideRootError is a ValueError
        return None
    reads.update(verified.hashed)
    if verified.findings:
        return None
    raw = _captured(staged.folder / MANIFEST, MANIFEST_CAP)
    reads[f"{folder}/{MANIFEST}"] = hashlib.sha256(raw).hexdigest()
    manifest = parse_manifest(raw)
    if manifest is None or hashlib.sha256(raw).hexdigest() != staged.manifest_sha256:
        return None
    try:
        files = read_texts(staged.folder, manifest, _captured)
    except PathOutsideRootError:
        return None
    except OSError as error:  # a key that can't be resolved
        raise Indeterminate(staged.folder, error) from None
    if files is None:
        return None
    reads.update({f"{folder}/{key}": hashlib.sha256(data).hexdigest() for key, data in files.items()})
    return _Read(raw, manifest, files)


_Verdict = tuple[NotCarriedReason, list[str] | None] | _Read


def _verdict(  # noqa: PLR0913 - the judgement's inputs, and where it adds what it read
    layout: ProjectLayout,
    build: CompletedBuild,
    staged: _Staged,
    record: Mapping[str, str],
    trust: _Trust,
    reads: dict[str, str],
) -> _Verdict:
    """Why `staged` isn't carried, with the inputs that changed for `changed_input`; the result as read when it is
    carried. The files it read are added to `reads`."""
    read = _verified(layout, staged, reads)
    if read is None:
        return NotCarriedReason.manifest_unverified, None
    manifest = read.manifest
    if manifest.build_digest != build.digest:
        return NotCarriedReason.other_build, None
    if trust.manifest_sha256(staged.kind, staged.subject) != staged.manifest_sha256:
        return NotCarriedReason.writer_unverified, None
    changed = sorted(path for path, sha256 in (manifest.inputs or {}).items() if record.get(path) != sha256)
    return (NotCarriedReason.changed_input, changed) if changed else read


def _not_carried(
    staged: _Staged, reason: NotCarriedReason, changed: list[str] | None = None
) -> NotCarriedEntry:
    return NotCarriedEntry(
        kind=staged.kind,
        subject=staged.subject,
        staged_manifest_sha256=staged.manifest_sha256,
        reason=reason,
        changed_inputs=changed,
    )


def _sealed_fields(document: Mapping[str, Any], label: str, version_sha256: str) -> dict[str, Any]:
    """The manifest fields of a carried result besides the ones the bundle writer sets: every field of the staged
    manifest but the ones this module writes, then the version and its digest."""
    return {
        **{key: value for key, value in document.items() if key not in _WRITTEN},
        "version": label,
        "version_manifest_sha256": version_sha256,
    }


def _carried(layout: ProjectLayout, label: str, staged: _Staged, read: _Read) -> Carried:
    """The result as carried. Its sealed manifest, with the version digest still to come, must fit the readers'
    cap: a result whose manifest would be over it refuses the seal (`storage.budget_exceeded`) here, before the
    commit point, never after it."""
    sealed = (layout.sealed(staged.kind) / label / staged.subject).relative_to(layout.root).as_posix()
    entry = CarriedEntry(
        kind=staged.kind,
        subject=staged.subject,
        staged_manifest_sha256=staged.manifest_sha256,
        sealed_path=sealed,
    )
    manifest = read.manifest
    document = manifest.model_dump(mode="json", exclude_none=True)
    binaries = tuple(manifest.binaries or ())
    check_manifest_size(
        manifest_bytes(
            sealed,
            staged.kind,
            manifest.files,
            binaries,
            _sealed_fields(document, label, _PLACEHOLDER_DIGEST),
        ),
        sealed,
    )
    return Carried(entry, read.raw, read.files, binaries)


def judge_results(  # noqa: PLR0913 - the seal's own inputs, each its own argument
    layout: ProjectLayout,
    build: CompletedBuild,
    label: str,
    record: Mapping[str, str],
    lock: ProjectLock,
    reads: dict[str, str] | None = None,
    rows: list[StateRow] | None = None,
) -> CarryJudgement:
    """Step 6: judge the results the seal took from `build`, and list the results of every other completed build.
    `record` maps each project-relative path of the snapshot to its sha256, and `label` is the version being
    sealed. Nothing is written and no check is run. Each file read is added to `reads` as it is read, and each
    `staged_results` row found to `rows` as it is looked up, so a caller that passes its own holds those made
    before a refusal or a failed read (FR-051)."""
    rows = [] if rows is None else rows
    trust = _Trust(layout, lock, build.digest, rows)
    listed: dict[tuple[str, str], Carried | NotCarriedEntry] = {}
    reads = {} if reads is None else reads
    for staged in _staged_results(layout.taken_results(build.job_id)):
        reads[_manifest_path(layout, staged)] = staged.manifest_sha256
        verdict = _verdict(layout, build, staged, record, trust, reads)
        listed[staged.kind.value, staged.subject] = (
            _carried(layout, label, staged, verdict)
            if isinstance(verdict, _Read)
            else _not_carried(staged, *verdict)
        )
    others = staged_builds_in_order(layout, excluding=build.job_id)
    for other in reversed(others):
        for staged in _staged_results(layout.staged_results(other.job_id)):
            reads[_manifest_path(layout, staged)] = staged.manifest_sha256
            listed.setdefault(
                (staged.kind.value, staged.subject), _not_carried(staged, NotCarriedReason.other_build)
            )
    reads.update(build_json_reads(layout, others))
    ordered = [listed[key] for key in sorted(listed)]
    return CarryJudgement(
        carried=tuple(item for item in ordered if isinstance(item, Carried)),
        not_carried=tuple(item for item in ordered if isinstance(item, NotCarriedEntry)),
        findings=trust.findings,
        reads=reads,
        rows=tuple(rows),
    )


def _manifest_path(layout: ProjectLayout, staged: _Staged) -> str:
    return (staged.folder / MANIFEST).relative_to(layout.root).as_posix()


def _publish(
    layout: ProjectLayout, objects: ObjectStore, label: str, version_sha256: str, item: Carried
) -> None:
    document = json.loads(item.manifest)
    binaries = {key: document["files"][key] for key in item.binaries}
    staged = assemble_bundle(
        layout,
        objects,
        path=item.entry.sealed_path,
        kind=item.entry.kind,
        files=dict(item.files),
        binaries=binaries,
        fields=_sealed_fields(document, label, version_sha256),
        prefix=SEAL_ASSEMBLY_PREFIX,  # published by the seal, under the project lock
    )
    try:
        publish_bundle(layout, staged)
    except BaseException:
        shutil.rmtree(staged.folder, ignore_errors=True)
        raise


def sealed_manifest_bytes(
    document: Mapping[str, Any], entry: CarriedEntry, label: str, version_sha256: str
) -> bytes:
    """The `manifest.json` bytes that `publish_carried` writes at `entry.sealed_path` for the verified staged
    manifest `document`, so that a recovery can tell a bundle that stands there with the same bytes."""
    return manifest_bytes(
        entry.sealed_path,
        entry.kind,
        document["files"],
        list(document.get("binaries") or ()),
        _sealed_fields(document, label, version_sha256),
    )


def listed_carried(
    entry: CarriedEntry, raw: bytes, manifest: BundleManifest, files: Mapping[str, bytes]
) -> Carried:
    """A check a seal intent lists, as carried: the raw bytes `raw` of its verified staged manifest, parsed as
    `manifest`, and the bytes of its text files that the recovery's plan read, `files`."""
    return Carried(entry, raw, files, tuple(manifest.binaries or ()))


def publish_carried(
    layout: ProjectLayout, label: str, version_sha256: str, carried: Sequence[Carried]
) -> None:
    """Step 11: publish each of `carried` as `sealed/<kind>/<label>/<subject>/`, one bundle at a time, from the bytes
    it carries. `version_sha256` is the version digest, the sha256 of the raw bytes of the version's
    `manifest.json`."""
    objects = FilesystemObjectStore(layout)
    for item in carried:
        _publish(layout, objects, label, version_sha256, item)


def planned_paths(carried: Sequence[Carried]) -> tuple[list[str], list[str]]:
    """The project-relative paths the carried results will hold: their text files with each `manifest.json`, and
    their binaries, for the tracking check before the commit point (FR-071)."""
    texts: list[str] = []
    binaries: list[str] = []
    for item in carried:
        base = item.entry.sealed_path
        texts += [f"{base}/{MANIFEST}", *(f"{base}/{key}" for key in item.texts)]
        binaries += [f"{base}/{key}" for key in item.binaries]
    return texts, binaries
