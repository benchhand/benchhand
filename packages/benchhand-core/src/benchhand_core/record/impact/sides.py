# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two record states change impact compares (spec 013 FR-019, FR-030, FR-031, FR-064; research R6).

A side is a sealed version (`since_version`), the current record, or, in process, any `Record` with its geometry.
A sealed version is one spec 003's seal published under `.benchhand/sealed/versions/`, resolved through its
baseline reader; a staged build is none. With `legacy_record` the prototype's hw/versions/ is read where it lies.
Each reads its fingerprints through spec 007's `subject_fingerprints`, never a second set (FR-019). Geometry is
the sha256 of each part's model source: a sealed version's from its manifest (`version_geometry`), the current
record's from design/parts/<PN>/model.py (`_current_models`). The current record's `source` takes each file it
cites as read now, as spec 007's evidence reader does, so a cited file edited alone changes `source`. Its `source`
also folds in the guideline sets each part's capability profiles resolve through for its materials (FR-029): the
current record's project sets over the shipped ones, and a sealed version's own copies only. A guideline file that
is refused leaves the side formed with the loader's finding `unread`, so the comparison is `incomplete` (FR-070).

Reading a side writes nothing (FR-030) and never raises. When no side can be formed, `NoSide` names why: a broken
assembly inventory gives its findings and is never fingerprinted as if it were valid (FR-031), and an input that
exists but does not read, or that a sealed manifest lists and its snapshot lacks, is never read as absent. A
`since_version` that names no sealed version is the one refusal of the call, `impact.version_unknown` (FR-064).
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.digest import MANIFEST
from benchhand_core.record.evidence.guideline_files import Layer, ShippedGuidelines
from benchhand_core.record.evidence.guideline_files import discover as discover_guidelines
from benchhand_core.record.evidence.guidelines import GuidelineCatalog, with_guideline_digests
from benchhand_core.record.evidence.paths import LEGACY_ROOT, SEALED_ROOT
from benchhand_core.record.evidence.reader import (
    MISSING,
    SNAPSHOT_MANUFACTURING,
    BuiltVersionChangedError,
    FileState,
    SealedFolder,
    SnapshotUpgradeError,
    VersionRef,
    checked_folder,
    confirm_version_folder,
    file_state,
    is_version_label,
    label_of,
    read_snapshot,
    refuse_linked_version,
    version_geometry,
)
from benchhand_core.record.evidence.source import UNLISTED, FileSource, WorkingTree
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.model import Record
from benchhand_core.record.rules import nesting
from benchhand_core.record.rules.assembly import UNKNOWN_PART, Inventory, inventory
from benchhand_core.record.store import RecordRead
from benchhand_core.storage.baseline import NOT_SEALED, Baseline, BaselineRefusedError, resolve_baseline
from benchhand_core.storage.bundles import MANIFEST_CAP
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.labels import check_label_collisions
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import LegacyPathRefusedError, legacy_tree

VERSION_UNKNOWN = "impact.version_unknown"
UNREADABLE = "record.unreadable"
GUIDELINE_REFUSED = "intent.guideline"
# The snapshot inputs `read_snapshot` leaves out when they are absent: a part.yaml and a manufacturing document.
_OPTIONAL_INPUT = re.compile(
    rf"parts/[^/]+/part\.yaml|manufacturing/(?:{'|'.join(SNAPSHOT_MANUFACTURING)})\.yaml"
)
# The nesting problems that make the inventory's placements a guess: it composes a subassembly under an unknown
# parent as a root, and leaves one on or below a cycle unplaced, naming neither in a finding of its own.
_GUESSED_NESTING = frozenset({nesting.PARENT_UNKNOWN, nesting.CYCLE})


@dataclass(frozen=True)
class Since:
    """The sealed version a side was read from, as the `record/change-impact` payload's `since` names it."""

    version: str
    manifest_sha256: str


@dataclass(frozen=True)
class Side:
    """One record state: the record, its valid assembly inventory and its geometry (PN -> model source sha256).
    `since` is set for a sealed version only. `files` holds each cited file of the current record as read now,
    which its `source` fingerprints take (spec 007 `with_cited_files`); None for a sealed version, whose `source`
    is the sha256 its record names, and for an in-process record. `guidelines` holds the guideline sets the side
    resolves, whose digests its `source` fingerprints take; None for an in-process record, which has no project
    folder. `unread` names each document of the side that did not read and that the comparison does not prove:
    the selection document, which no fingerprint reads, and a refused guideline file (FR-070). `sealed_files`, for
    a sealed version only, holds the sha256 its checked manifest lists for each file of its record snapshot, by the
    file's path under design/ (spec 012, FR-024: the files an approval's scope relies on)."""

    record: Record
    inventory: Inventory
    geometry: Mapping[str, str | None]
    since: Since | None = None
    files: Mapping[str, FileState] | None = None
    unread: tuple[Finding, ...] = ()
    guidelines: GuidelineCatalog | None = None
    snapshot: str | None = None
    sealed_files: Mapping[str, str] | None = None

    def record_view(self, *, guidelines: bool = True) -> RecordView:
        """The record as the fingerprints read it: with its guideline digests (unless `guidelines` is False) and
        its cited files as read now."""
        record = view(self.record)
        if guidelines and self.guidelines is not None:
            record = with_guideline_digests(record, self.guidelines)
        if self.files is not None:
            record = fp.with_cited_files(record, self.files)
        return record

    def fingerprints(self, *, guidelines: bool = True) -> dict[str, dict[str, str]]:
        """Spec 007's fingerprints of every subject of this side, per dependency domain. With `guidelines` False,
        `source` leaves the guideline sets out, so a change it shows is never one of a guideline set."""
        return fp.subject_fingerprints(self.record_view(guidelines=guidelines), self.inventory, self.geometry)

    def access_fingerprints(self, *, guidelines: bool = True) -> dict[str, dict[str, str]]:
        """The fingerprints of each step that cites an envelope part, as its access evidence reads them (spec 006
        FR-053); none for any other subject."""
        return fp.access_fingerprints(self.record_view(guidelines=guidelines), self.inventory, self.geometry)

    def profile_subjects(self) -> frozenset[str]:
        """The subjects a guideline set may reach on this side (spec 007 `profile_subjects`)."""
        return fp.profile_subjects(self.record_view(guidelines=False), self.inventory, self.geometry)

    def located(self, found: Finding) -> Finding:
        """`found`, a finding on a document of this side's record, with its path where that document lies: under
        the snapshot folder of a sealed version, as it is for the current or an in-process record."""
        if self.snapshot is None:
            return found
        return _rebased(self.snapshot, found)


@dataclass(frozen=True)
class NoSide:
    """No side is formed, and the findings say why. `refused` is set only when `since_version` names no sealed
    version (`impact.version_unknown`), which refuses the whole call (FR-064). Otherwise the comparison reports
    the findings (FR-031, FR-070). `since` names the sealed version when its manifest read and its snapshot did
    not, so the comparison still names the version and its carry-forward candidates. `parts` holds the part
    numbers the current record read before its side failed to form, which an unread input may affect (FR-070);
    `parts_complete` is False when a part folder did not read, so those are not all the parts it may affect.
    `upgrade_gaps` names why a prototype snapshot doesn't upgrade to the current record version, when that is why
    it didn't read (`SnapshotUpgradeError.upgrade_gaps`), with each path under the snapshot folder."""

    findings: tuple[Finding, ...]
    refused: bool = False
    since: Since | None = None
    parts: tuple[str, ...] = ()
    parts_complete: bool = True
    upgrade_gaps: tuple[Finding, ...] = ()


def _inventory_problems(record: Record, placed: Inventory, findings: list[Finding]) -> tuple[Finding, ...]:
    """The findings that refuse `placed`, none when it stands. A refused inventory gives each problem except an
    occurrence of a missing part, which alone refuses no inventory; any inventory adds each unknown subassembly
    parent and each cycle of parent links (`_GUESSED_NESTING`), which refuse it even when it is not refused."""
    nested = [found for found in nesting.check(record.assembly, placed) if found.code in _GUESSED_NESTING]
    if not (placed.refused or nested):
        return ()
    return (*(found for found in findings if found.code != UNKNOWN_PART), *nested)


def _side(
    record: Record,
    geometry: Mapping[str, str | None],
    since: Since | None = None,
    snapshot: str | None = None,
) -> Side | NoSide:
    """`record` as a side, or the problems of its broken inventory (FR-031)."""
    placed, findings = inventory(record.assembly, record.parts)
    problems = _inventory_problems(record, placed, findings)
    if problems or placed.refused:
        return NoSide(problems)
    return Side(record, placed, dict(geometry), since, snapshot=snapshot)


def record_side(record: Record, geometry: Mapping[str, str | None]) -> Side | NoSide:
    """The in-process form: `record` with `geometry`, as the refresh and the tests compare two `Record`s."""
    return _side(record, geometry)


_PARTS = f"{documents.DESIGN}/parts"
_SELECTION = documents.manufacturing("selection").path
# The path components of the record roots: the current record's design/ and the record/ folder of a sealed version.
_CURRENT_ROOT = PurePosixPath(documents.DESIGN).parts
# A sealed version lies under spec 003's `.benchhand/sealed/versions/`, or, with `legacy_record`, under the
# prototype's `hw/versions/`.
PUBLISHED = f"{SEALED_ROOT}/versions"
_SEALED_VERSIONS = (PurePosixPath(PUBLISHED).parts, PurePosixPath(LEGACY_ROOT, "versions").parts)
# The guideline folder's path components under a record root.
_GUIDELINE_INPUT = PurePosixPath(documents.GUIDELINES_DIR).relative_to(documents.DESIGN).parts


def record_input(path: str) -> tuple[str, ...] | None:
    """The path components of `path` under the current record's root or a sealed version's record folder, or
    None when it lies under neither. A path with an empty, `.` or `..` component, or whose version component is
    no version label, lies under neither (fail closed)."""
    parts = tuple(path.split("/"))
    if any(part in ("", ".", "..") for part in parts):
        return None
    if parts[: len(_CURRENT_ROOT)] == _CURRENT_ROOT:
        return parts[len(_CURRENT_ROOT) :]
    for root in _SEALED_VERSIONS:
        versions = len(root)
        if (
            parts[:versions] == root
            and parts[versions + 1 : versions + 2] == ("record",)
            and is_version_label(parts[versions])
        ):
            return parts[versions + 2 :]
    return None


def is_guideline_input(path: str | None) -> bool:
    """Whether `path` is the guideline folder of the current record or of a sealed version, or lies in it."""
    found = record_input(path or "")
    return found is not None and found[: len(_GUIDELINE_INPUT)] == _GUIDELINE_INPUT


def _guideline_findings(catalog: GuidelineCatalog) -> tuple[Finding, ...]:
    """The loader's finding on each guideline file discovery refused, and on each guideline folder that exists and
    does not list, as spec 007's assessment gives them: a refused set resolves to nothing (FR-059, FR-070)."""
    refused = (
        error(GUIDELINE_REFUSED, found.path, f"{found.path} is refused: {'; '.join(found.problems)}")
        for found in catalog.refused
    )
    unlisted = (error(GUIDELINE_REFUSED, path, f"{path} is refused: {UNLISTED}") for path in catalog.unlisted)
    return (*refused, *unlisted)


def _with_guidelines(
    side: Side, source: FileSource, folder: str, *, copies: bool, shipped: ShippedGuidelines | None = None
) -> Side:
    """`side` with the guideline sets of the folder `folder` of `source` over the `shipped` ones, and the loader's
    finding on each refused one among its unread documents, unless a finding on that path is there already."""
    layers: list[Layer | ShippedGuidelines] = [Layer(Path(folder), folder, copies=copies, tree=source)]
    catalog = discover_guidelines([*layers, *([shipped] if shipped is not None else [])])
    named = {found.path for found in side.unread}
    refused = tuple(found for found in _guideline_findings(catalog) if found.path not in named)
    return replace(side, guidelines=catalog, unread=(*side.unread, *refused))


def _current_models(root: Path) -> dict[str, FileState]:
    """Project path -> state of each part folder's model.py, an absent one left out. The part folders are listed
    with `os.scandir`, which raises for a folder that does not list (pathlib's glob hides that), and each model
    is then read by its own path, so a part folder that cannot be listed is never mistaken for one with no model."""
    try:
        with os.scandir(root / _PARTS) as entries:
            names = sorted(entry.name for entry in entries if entry.is_dir())
    except FileNotFoundError:
        return {}
    states = {f"{_PARTS}/{name}/model.py": file_state(root, f"{_PARTS}/{name}/model.py") for name in names}
    return {rel: state for rel, state in states.items() if state.problem != MISSING}


def _finding_path(rel: str) -> str:
    """`rel`, or the parts folder when `rel` is a name a finding's path cannot hold (a backslash in a POSIX name)."""
    return rel if "\\" not in rel and posixpath.normpath(rel) == rel else _PARTS


def _current_geometry(root: Path) -> dict[str, str | None] | NoSide:
    """PN -> sha256 of each current model source, or a finding for each one that exists and does not read: an
    absent model has no geometry, an unreadable one is never hashed as absent."""
    try:
        models = _current_models(root)
    except OSError:
        return NoSide((error(UNREADABLE, _PARTS, "the part folders cannot be listed"),))
    unread = [
        error(UNREADABLE, _finding_path(rel), f"{rel} {state.problem}")
        for rel, state in models.items()
        if state.problem
    ]
    if unread:
        return NoSide(tuple(unread))
    return {PurePosixPath(rel).parent.name: state.sha256 for rel, state in models.items()}


def current_side(
    root: Path,
    record: Record,
    *,
    shipped_guidelines: ShippedGuidelines | None = None,
    unread: tuple[Finding, ...] = (),
) -> Side | NoSide:
    """`record`, the current record of the project at `root`, with the geometry of its model sources, the state
    of each file it cites now and the guideline sets of its guideline folder over `shipped_guidelines` (None
    reads the project's sets only). `unread` names the documents its read left out (`current_read_side`)."""
    geometry = _current_geometry(root)
    if isinstance(geometry, NoSide):
        return geometry
    found = _side(record, geometry)
    if isinstance(found, NoSide):
        return found
    cited = (f"{documents.DESIGN}/{rel}" for rel in fp.record_artifacts(view(record)))
    found = replace(found, files={path: file_state(root, path) for path in cited}, unread=unread)
    return _with_guidelines(
        found, WorkingTree(root), documents.GUIDELINES_DIR, copies=False, shipped=shipped_guidelines
    )


def _read_parts(read: RecordRead, findings: Iterable[Finding]) -> dict[str, Any]:
    """The part numbers `read` holds, as `NoSide` fields, with `parts_complete` False when the parts folder or a
    part folder did not read, which leaves the list short: the parts that did read are kept all the same."""
    short = bool(read.refused_parts) or any(
        found.path == _PARTS or (found.path or "").startswith(f"{_PARTS}/") for found in findings
    )
    return {"parts": tuple(sorted(read.parts)), "parts_complete": not short}


def _leaves_a_side(path: str | None) -> bool:
    """Whether the side still forms when the document at `path` does not read: the selection, which no
    fingerprint reads, or a guideline file, which only the `source` domain reads and which the comparison then
    does not prove (FR-070)."""
    return path == _SELECTION or is_guideline_input(path)


def current_read_side(
    root: Path, read: RecordRead, *, shipped_guidelines: ShippedGuidelines | None = None
) -> Side | NoSide:
    """The current record of the project at `root` as `read_record` read it. When only the selection document or
    guideline files did not read, the side is formed from the rest and names them `unread`, with the loader's
    finding on each (FR-070). Any other error gives no side, and a side that then fails to form still names them
    among its findings. No side keeps the part numbers that read."""
    findings = tuple(found for failure in read.errors for found in failure.findings())
    if not all(_leaves_a_side(found.path) for found in findings):
        return NoSide(findings, **_read_parts(read, findings))
    record = replace(read, errors=[]).record()
    found = current_side(root, record, shipped_guidelines=shipped_guidelines, unread=findings)
    if isinstance(found, Side):
        return found
    return replace(found, findings=(*findings, *found.findings), **_read_parts(read, findings))


def _version_unknown(version: str) -> NoSide:
    where = f"{LEGACY_ROOT}/versions/{version}/{MANIFEST}"
    message = f"{version} names no sealed version: none is published under {PUBLISHED}/"
    return NoSide((error(VERSION_UNKNOWN, where, message),), refused=True)


def _not_a_label(version: str) -> NoSide:
    """The refusal of a `version` that is no version label, at a fixed path: one built from it can break Finding."""
    where = f"{LEGACY_ROOT}/versions"
    return NoSide((error(VERSION_UNKNOWN, where, f"{version!r} is not a version label"),), refused=True)


def _rebased(snapshot: str, found: Finding) -> Finding:
    """`found` with its path under the snapshot folder: a snapshot document names its path relative to the
    snapshot, the inventory names the design/ path of the current record."""
    path = found.path or ""
    if path.startswith(f"{snapshot}/"):
        return found
    return found.model_copy(update={"path": f"{snapshot}/{path.removeprefix(f'{documents.DESIGN}/')}"})


def _in_snapshot(snapshot: str, findings: Iterable[Finding], since: Since) -> NoSide:
    """No side, for `findings` of the snapshot folder `snapshot` of `since`, each with its path under that folder."""
    return NoSide(tuple(_rebased(snapshot, found) for found in findings), since=since)


def _unloaded(snapshot: str, manifest: Mapping[str, Any], record: Record) -> list[Finding]:
    """A `record.missing` finding for each snapshot input the manifest lists that `record` did not load from it.
    `read_snapshot` leaves an absent optional input out, which only a snapshot that never held it may lack."""
    loaded = {f"parts/{pn}/part.yaml" for pn in record.parts} | {
        f"manufacturing/{name}.yaml" for name in SNAPSHOT_MANUFACTURING if name in record.manufacturing
    }
    listed = sorted(
        key.removeprefix("record/") for key in manifest.get("files") or {} if key.startswith("record/")
    )
    return [
        error("record.missing", f"{snapshot}/{rel}", f"the version's manifest lists {rel}, which is missing")
        for rel in listed
        if _OPTIONAL_INPUT.fullmatch(rel) and rel not in loaded
    ]


def _record_files(manifest: Mapping[str, Any]) -> dict[str, str]:
    """The sha256 `manifest` lists for each file of its record snapshot (`record/<rel>`), by the file's path under
    design/ (`design/<rel>`)."""
    listed = manifest.get("files")
    entries = listed.items() if isinstance(listed, Mapping) else ()
    return {
        f"{documents.DESIGN}/{key.removeprefix('record/')}": sha256
        for key, sha256 in entries
        if isinstance(key, str) and key.startswith("record/") and isinstance(sha256, str)
    }


def _lost_guidelines(tree: FileSource, sealed: str, manifest: Mapping[str, Any]) -> tuple[Finding, ...]:
    """A `record.missing` finding for each guideline copy the manifest of the sealed version at `sealed` lists
    that its snapshot lacks: the copy is unread, never an empty folder, so the comparison proves no `source`
    change (FR-070)."""
    folder = PurePosixPath("record", *_GUIDELINE_INPUT)
    listed = sorted(key for key in manifest.get("files") or {} if PurePosixPath(key).parent == folder)
    return tuple(
        error(
            "record.missing",
            path,
            f"the version's manifest lists {key.removeprefix('record/')}, which is missing",
        )
        for key in listed
        if is_guideline_input(path := f"{sealed}/{key}") and tree.kind(path) is None
    )


def _snapshot_side(
    tree: FileSource, sealed: str, manifest: tuple[str, Mapping[str, Any]], current: Record
) -> Side | NoSide:
    """The side of the version folder `sealed` (project-relative) whose manifest is `manifest`: the sha256 of its
    raw bytes and what it parses to. `tree` holds the record snapshot as the seal check hashed it
    (`confirm_version_folder`), so nothing written after the check is read."""
    digest, data = manifest
    version = PurePosixPath(sealed).name
    snapshot = f"{sealed}/record"
    since = Since(version, digest)
    if tree.kind(snapshot) != "folder":
        return NoSide((error("record.missing", snapshot, f"{version} has no record snapshot"),), since=since)
    try:
        record = read_snapshot(tree, snapshot, current)
    except SnapshotUpgradeError as failure:
        gaps = tuple(_rebased(snapshot, found) for found in failure.upgrade_gaps)
        return replace(_in_snapshot(snapshot, failure.findings(), since), upgrade_gaps=gaps)
    except RecordError as failure:
        return _in_snapshot(snapshot, failure.findings(), since)
    unloaded = _unloaded(snapshot, data, record)
    if unloaded:
        return NoSide(tuple(unloaded), since=since)
    found = _side(record, version_geometry(dict(data)), since, snapshot)
    if isinstance(found, NoSide):
        return _in_snapshot(snapshot, found.findings, since)
    found = replace(
        found, unread=(*found.unread, *_lost_guidelines(tree, sealed, data)), sealed_files=_record_files(data)
    )
    folder = f"{snapshot}/{PurePosixPath(*_GUIDELINE_INPUT)}"
    return _with_guidelines(found, tree, folder, copies=True)


def _guarded(sealed: str, read: Callable[[], Side | NoSide]) -> Side | NoSide:
    """`read()`, with each way a version fails to read as the findings of a `NoSide`. A folder that doesn't match its
    manifest keeps the manifest's digest, when it was read, as the side it would have been."""
    try:
        return read()
    except BuiltVersionChangedError as changed:
        digest = changed.manifest_sha256
        since = None if digest is None else Since(PurePosixPath(sealed).name, digest)
        return NoSide(tuple(changed.findings()), since=since)
    except RecordError as failure:
        return NoSide(tuple(failure.findings()))
    except LegacyPathRefusedError as refused:
        found = refused.finding
        return NoSide((found if found.path else found.model_copy(update={"path": sealed}),))
    except (OSError, ValueError, RecursionError):
        return NoSide((error(UNREADABLE, sealed, f"{PurePosixPath(sealed).name} does not read"),))


def _published(root: Path, version: str) -> Baseline | NoSide | None:
    """The version spec 003 publishes as `version` under `.benchhand/sealed/versions/`, read through its baseline
    resolution (`resolve_baseline`: the manifest is a version's, no label collides). None when no such version is
    sealed there, so a staged build or an absent label is never a side. Any other refusal is no side, with its
    findings. A linked version folder or manifest is no side, refused before the manifest is probed."""
    try:
        refuse_linked_version(WorkingTree(root), f"{PUBLISHED}/{version}")
        return resolve_baseline(ProjectLayout(root), version).baseline
    except BuiltVersionChangedError as linked:
        return NoSide(tuple(linked.findings()))
    except BaselineRefusedError as refused:
        if not all(found.code == NOT_SEALED for found in refused.findings):
            return NoSide(tuple(refused.findings))
    return _surviving_claim(root, version)


def _surviving_claim(root: Path, version: str) -> NoSide | None:
    """No side, with the collision findings, when a claim of `version` survives though its published folder is gone:
    the label is taken, so the prototype's folder of that label is no fallback. None when no claim survives."""
    held = [found for found in check_label_collisions(ProjectLayout(root)) if found.subject == version]
    return NoSide(tuple(held)) if held else None


def _published_manifest(root: Path, baseline: Baseline) -> tuple[str, Mapping[str, Any]]:
    """The manifest of `baseline`, read once: its bytes must hash to the version digest the baseline names, so a
    manifest replaced between the two reads is no side (ValueError)."""
    raw = read_regular(root / baseline.path / MANIFEST, MANIFEST_CAP)
    if hashlib.sha256(raw).hexdigest() != baseline.manifest_sha256:
        raise ValueError(f"{baseline.path}/{MANIFEST} changed while it was read")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{baseline.path}/{MANIFEST} is not an object")
    return baseline.manifest_sha256, data


def _published_side(
    root: Path, current: Record, baseline: Baseline, checked: SealedFolder | None = None
) -> Side | NoSide:
    """The side of the published `baseline`. When `checked`, the folder another read of the same call already
    hashed, is that version, its snapshot is the side's and the folder is not hashed again."""

    def read() -> Side | NoSide:
        if checked is not None and _is_baseline(checked, baseline):
            return _checked_side(checked, current)
        digest, data = _published_manifest(root, baseline)
        snapshot = confirm_version_folder(WorkingTree(root), baseline.path, data, digest).snapshot
        return _snapshot_side(snapshot, baseline.path, (digest, data), current)

    return _guarded(baseline.path, read)


def _is_baseline(checked: SealedFolder, baseline: Baseline) -> bool:
    folder = f"{checked.root}/versions/{checked.version}"
    return folder == str(baseline.path) and checked.manifest.sha256 == baseline.manifest_sha256


def _checked_side(sealed: SealedFolder, current: Record) -> Side | NoSide:
    manifest = sealed.manifest
    folder = f"{sealed.root}/versions/{sealed.version}"
    return _snapshot_side(sealed.snapshot, folder, (manifest.sha256, manifest.data), current)


def _legacy_side(root: Path, current: Record, version: VersionRef) -> Side | NoSide:
    """The prototype's version `version` under hw/, read where it lies, only with `legacy_record`; its folder as
    another read of the same call checked it, when passed one."""
    if isinstance(version, SealedFolder):
        return _guarded(f"{version.root}/versions/{version.version}", lambda: _checked_side(version, current))
    sealed = f"{LEGACY_ROOT}/versions/{version}"
    with legacy_tree(ProjectLayout(root, legacy_record=True)) as tree:
        if tree is None:
            return _version_unknown(version)
        if tree.unopened is not None:
            message = f"{LEGACY_ROOT}/ cannot be opened: {tree.unopened.strerror or tree.unopened}"
            return NoSide((error(UNREADABLE, LEGACY_ROOT, message),))
        files = WorkingTree(root, tree)

        def read() -> Side | NoSide:
            refuse_linked_version(files, sealed)
            if files.kind(f"{sealed}/{MANIFEST}") != "file":
                return _version_unknown(version)
            return _checked_side(checked_folder(files, version), current)

        return _guarded(sealed, read)


def version_side(
    root: Path, current: Record, version: VersionRef, *, legacy_record: bool = False
) -> Side | NoSide:
    """Sealed `version` of the project at `root`, whose current record is `current`: the record snapshot it was
    built from, with the current ledgers and decisions, the geometry its manifest names and the guideline copies
    its snapshot holds. A version is one spec 003's seal published under `.benchhand/sealed/versions/<V>/`, read
    through its baseline resolution; a staged build is none. With `legacy_record` a version the prototype sealed
    under hw/ is read where it lies when none is published under that label; with it off, that label is unknown.
    A `version` that is no version label is unknown, and nothing is opened for it. Every side's folder is re-hashed
    against its manifest before its snapshot is read, and the snapshot parsed from the bytes hashed (ADR-0026,
    amendment of 2026-12-16); `version` may be the hw/ folder another read of the same call already checked."""
    label = label_of(version)
    if not is_version_label(label):
        return _not_a_label(label)
    try:
        published = _published(root, label)
    except (OSError, ValueError, RecursionError):
        return NoSide((error(UNREADABLE, PUBLISHED, f"{PUBLISHED} does not read"),))
    if isinstance(published, NoSide):
        return published
    if published is not None:
        return _published_side(
            root, current, published, version if isinstance(version, SealedFolder) else None
        )
    return _legacy_side(root, current, version) if legacy_record else _version_unknown(label)
