# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Carry-forward: the seal judges each staged check result, and publishes each one it carries (spec 003, FR-056,
FR-057, FR-059, FR-062; research R6 steps 6 and 11, R7; ADR-0026).

`judge_results` is step 6, before any write to `sealed/`. It judges each result the seal took from the sealed
build's `results/` (now `results.taken/`), as `<kind>/<subject>/`, in this order:

1. its staged manifest verifies: every file of the result hashes to the manifest and nothing stands in the folder
   that the manifest doesn't list, else `manifest_unverified`;
2. it ran against the sealed build, else `other_build`;
3. its `staged_results` row matches the sha256 of its manifest, so benchhand's writer published it, else
   `writer_unverified`. With no state database, or one the seal can't read, there are no rows and nothing is
   trusted; the audit is never the source (FR-053);
4. each input it recorded has the bytes of the record the seal snapshotted, else `changed_input`, naming each
   input that differs, one that isn't in the snapshot included.

The results of every other completed staged build are `other_build`. A result whose `manifest.json` can't be read
has no staged identity to list, so it is neither carried nor listed. A kind and subject pair is listed once, the
sealed build's result first. No check is rerun.

`publish_carried` is step 11, after the version and its claim stand. It publishes each carried result under
`.benchhand/sealed/<kind>/<V>/<S>/`, one bundle at a time: its files byte for byte, hashed as written, and its
manifest with every field of the staged one, plus `path`, `kind`, `version` and `version_manifest_sha256`, the
version digest (FR-059). A result whose manifest or files changed since the judgement is
`CarriedResultChangedError`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.record.bundle_manifest_schema import (
    BundleKind,
    BundleManifest,
)
from benchhand_contracts.models.version.seal_schema import CarriedEntry, NotCarriedEntry, NotCarriedReason

from benchhand_core.storage.bundles import (
    MANIFEST,
    MANIFEST_CAP,
    SEAL_ASSEMBLY_PREFIX,
    assemble_bundle,
    check_manifest_size,
    manifest_bytes,
    publish_bundle,
    read_manifest,
)
from benchhand_core.storage.inside import inside, read_regular, sha256_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore, ObjectStore
from benchhand_core.storage.staging import CompletedBuild, staged_builds_in_order
from benchhand_core.storage.state import StateDatabase, storage_registry
from benchhand_core.storage.verify import verify_bundle

RESULT_FILE_CAP = (
    256 << 20
)  # bytes; a file of a staged result read into its sealed copy, the seal's own bound

_SUBJECT = re.compile(r"[^/\\\x00]+")
_CHECK_KINDS = sorted((kind for kind in BundleKind if kind is not BundleKind.versions), key=lambda k: k.value)
_PLACEHOLDER_DIGEST = "0" * 64  # as long as a version digest, for the size of a manifest that awaits it
# The manifest fields this module writes itself; every other field of the staged manifest is kept.
_WRITTEN = frozenset({"files", "path", "kind", "binaries", "version", "version_manifest_sha256"})


class CarriedResultChangedError(OSError):
    """A carried result whose manifest or files differ from what the seal judged."""


@dataclass(frozen=True)
class Carried:
    """A staged result the seal chose to carry: its entry for the seal's answer, its folder in `results.taken/` and
    the keys of its files."""

    entry: CarriedEntry
    folder: Path
    texts: tuple[str, ...]  # the keys of its files that are not binaries
    binaries: tuple[str, ...]  # the keys of its files that are object-store binaries


@dataclass(frozen=True)
class CarryJudgement:
    """The seal's judgement: the results it carries and those it doesn't, each sorted by kind, then subject, and the
    findings of opening the state database."""

    carried: tuple[Carried, ...]
    not_carried: tuple[NotCarriedEntry, ...]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class _Staged:
    kind: BundleKind
    subject: str
    folder: Path
    manifest_sha256: str


class _Trust:
    """The `staged_results` rows of one build digest, read once on first use, under the project lock the seal holds.
    A database that isn't open or can't be read has no rows."""

    def __init__(self, layout: ProjectLayout, lock: ProjectLock, build_digest: str) -> None:
        self._layout = layout
        self._lock = lock
        self._build_digest = build_digest
        self._rows: dict[tuple[str, str], str] | None = None
        self.findings: tuple[Finding, ...] = ()

    def manifest_sha256(self, kind: BundleKind, subject: str) -> str | None:
        if self._rows is None:
            self._rows = self._load()
        return self._rows.get((kind.value, subject))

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


def _verified_manifest(layout: ProjectLayout, staged: _Staged) -> BundleManifest | None:
    """The manifest of `staged`, when its files hash to it and nothing else stands in the folder."""
    try:
        if verify_bundle(layout, staged.folder.relative_to(layout.root).as_posix()):
            return None
    except OSError:
        return None
    return read_manifest(staged.folder)


_Verdict = tuple[NotCarriedReason, list[str] | None] | BundleManifest


def _verdict(
    layout: ProjectLayout,
    build: CompletedBuild,
    staged: _Staged,
    record: Mapping[str, str],
    trust: _Trust,
) -> _Verdict:
    """Why `staged` isn't carried, with the inputs that changed for `changed_input`; its manifest when it is
    carried."""
    manifest = _verified_manifest(layout, staged)
    if manifest is None:
        return NotCarriedReason.manifest_unverified, None
    if manifest.build_digest != build.digest:
        return NotCarriedReason.other_build, None
    if trust.manifest_sha256(staged.kind, staged.subject) != staged.manifest_sha256:
        return NotCarriedReason.writer_unverified, None
    changed = sorted(path for path, sha256 in (manifest.inputs or {}).items() if record.get(path) != sha256)
    return (NotCarriedReason.changed_input, changed) if changed else manifest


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


def _carried(layout: ProjectLayout, label: str, staged: _Staged, manifest: BundleManifest) -> Carried:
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
    texts = tuple(key for key in manifest.files if key not in binaries)
    return Carried(entry, staged.folder, texts, binaries)


def judge_results(  # noqa: PLR0913 - the seal's own inputs, each its own argument
    layout: ProjectLayout,
    build: CompletedBuild,
    label: str,
    record: Mapping[str, str],
    lock: ProjectLock,
) -> CarryJudgement:
    """Step 6: judge the results the seal took from `build`, and list the results of every other completed build.
    `record` maps each project-relative path of the snapshot to its sha256, and `label` is the version being
    sealed. Nothing is written and no check is run."""
    trust = _Trust(layout, lock, build.digest)
    listed: dict[tuple[str, str], Carried | NotCarriedEntry] = {}
    for staged in _staged_results(layout.taken_results(build.job_id)):
        verdict = _verdict(layout, build, staged, record, trust)
        listed[staged.kind.value, staged.subject] = (
            _carried(layout, label, staged, verdict)
            if isinstance(verdict, BundleManifest)
            else _not_carried(staged, *verdict)
        )
    for other in reversed(staged_builds_in_order(layout)):
        if other.job_id != build.job_id:
            for staged in _staged_results(layout.staged_results(other.job_id)):
                listed.setdefault(
                    (staged.kind.value, staged.subject), _not_carried(staged, NotCarriedReason.other_build)
                )
    ordered = [listed[key] for key in sorted(listed)]
    return CarryJudgement(
        carried=tuple(item for item in ordered if isinstance(item, Carried)),
        not_carried=tuple(item for item in ordered if isinstance(item, NotCarriedEntry)),
        findings=trust.findings,
    )


def _changed(item: Carried, what: str) -> CarriedResultChangedError:
    return CarriedResultChangedError(f"{item.entry.sealed_path}: {what} changed since the seal judged it")


def _read_files(item: Carried, document: Mapping[str, Any]) -> tuple[dict[str, bytes], dict[str, str]]:
    """The staged result's files by their keys, each hashed against the manifest, and its binaries by sha256."""
    listed: Mapping[str, str] = document["files"]
    binaries = {key: listed[key] for key in document.get("binaries") or ()}
    files: dict[str, bytes] = {}
    for key, sha256 in listed.items():
        if key in binaries:
            continue
        data = read_regular(inside(item.folder, key), RESULT_FILE_CAP)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise _changed(item, key)
        files[key] = data
    return files, binaries


def _publish(
    layout: ProjectLayout, objects: ObjectStore, label: str, version_sha256: str, item: Carried
) -> None:
    raw = read_regular(item.folder / MANIFEST, MANIFEST_CAP)
    if hashlib.sha256(raw).hexdigest() != item.entry.staged_manifest_sha256:
        raise _changed(item, MANIFEST)
    document = json.loads(raw)
    files, binaries = _read_files(item, document)
    staged = assemble_bundle(
        layout,
        objects,
        path=item.entry.sealed_path,
        kind=item.entry.kind,
        files=files,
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


def listed_carried(entry: CarriedEntry, folder: Path, manifest: BundleManifest) -> Carried:
    """A check a seal intent lists, as carried from its staged `folder`, whose verified manifest is `manifest`."""
    binaries = tuple(manifest.binaries or ())
    return Carried(entry, folder, tuple(key for key in manifest.files if key not in binaries), binaries)


def publish_carried(
    layout: ProjectLayout, label: str, version_sha256: str, carried: Sequence[Carried]
) -> None:
    """Step 11: publish each of `carried` as `sealed/<kind>/<label>/<subject>/`, one bundle at a time. `version_sha256`
    is the version digest, the sha256 of the raw bytes of the version's `manifest.json`."""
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
