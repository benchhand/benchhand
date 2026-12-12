# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two record states change impact compares (spec 013 FR-019, FR-030, FR-031, FR-064; research R6).

A side is a sealed version (`since_version`), the current record, or, in process, any `Record` with its geometry.
Each reads its fingerprints through spec 007's `subject_fingerprints`, never a second set (FR-019). Geometry is
the sha256 of each part's model source: a sealed version's from its manifest (`version_geometry`), the current
record's from design/parts/<PN>/model.py (`_current_models`). The current record's `source` takes each file it
cites as read now, as spec 007's evidence reader does, so a cited file edited alone changes `source`.

Reading a side writes nothing (FR-030) and never raises. When no side can be formed, `NoSide` names why: a broken
assembly inventory gives its findings and is never fingerprinted as if it were valid (FR-031), and an input that
exists but does not read, or that a sealed manifest lists and its snapshot lacks, is never read as absent. A
`since_version` that names no sealed version is the one refusal of the call, `impact.version_unknown` (FR-064).
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.models.record.common_schema import Version
from pydantic import ValidationError

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.digest import MANIFEST
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import (
    MISSING,
    SNAPSHOT_MANUFACTURING,
    FileState,
    file_state,
    read_snapshot,
    sealed_manifest,
    version_geometry,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.model import Record
from benchhand_core.record.rules import nesting
from benchhand_core.record.rules.assembly import UNKNOWN_PART, Inventory, inventory
from benchhand_core.record.store import RecordRead
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import LegacyPathRefusedError, LegacyTree, legacy_tree

VERSION_UNKNOWN = "impact.version_unknown"
UNREADABLE = "record.unreadable"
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
    is the sha256 its record names, and for an in-process record. `unread` names each document of the side that
    did not read and that no fingerprint reads, the selection document only (FR-070)."""

    record: Record
    inventory: Inventory
    geometry: Mapping[str, str | None]
    since: Since | None = None
    files: Mapping[str, FileState] | None = None
    unread: tuple[Finding, ...] = ()

    def fingerprints(self) -> dict[str, dict[str, str]]:
        """Spec 007's fingerprints of every subject of this side, per dependency domain."""
        record = view(self.record)
        if self.files is not None:
            record = fp.with_cited_files(record, self.files)
        return fp.subject_fingerprints(record, self.inventory, self.geometry)

    def located(self, found: Finding) -> Finding:
        """`found`, a finding on a document of this side's record, with its path where that document lies: under
        the snapshot folder of a sealed version, as it is for the current or an in-process record."""
        if self.since is None:
            return found
        return _rebased(f"{SEALED_ROOT}/versions/{self.since.version}/record", found)


@dataclass(frozen=True)
class NoSide:
    """No side is formed, and the findings say why. `refused` is set only when `since_version` names no sealed
    version (`impact.version_unknown`), which refuses the whole call (FR-064). Otherwise the comparison reports
    the findings (FR-031, FR-070). `since` names the sealed version when its manifest read and its snapshot did
    not, so the comparison still names the version and its carry-forward candidates. `parts` holds the part
    numbers the current record read before its side failed to form, which an unread input may affect (FR-070);
    `parts_complete` is False when a part folder did not read, so those are not all the parts it may affect."""

    findings: tuple[Finding, ...]
    refused: bool = False
    since: Since | None = None
    parts: tuple[str, ...] = ()
    parts_complete: bool = True


def _inventory_problems(record: Record, placed: Inventory, findings: list[Finding]) -> tuple[Finding, ...]:
    """The findings that refuse `placed`, none when it stands. A refused inventory gives each problem except an
    occurrence of a missing part, which alone refuses no inventory; any inventory adds each unknown subassembly
    parent and each cycle of parent links (`_GUESSED_NESTING`), which refuse it even when it is not refused."""
    nested = [found for found in nesting.check(record.assembly, placed) if found.code in _GUESSED_NESTING]
    if not (placed.refused or nested):
        return ()
    return (*(found for found in findings if found.code != UNKNOWN_PART), *nested)


def _side(record: Record, geometry: Mapping[str, str | None], since: Since | None = None) -> Side | NoSide:
    """`record` as a side, or the problems of its broken inventory (FR-031)."""
    placed, findings = inventory(record.assembly, record.parts)
    problems = _inventory_problems(record, placed, findings)
    if problems or placed.refused:
        return NoSide(problems)
    return Side(record, placed, dict(geometry), since)


def record_side(record: Record, geometry: Mapping[str, str | None]) -> Side | NoSide:
    """The in-process form: `record` with `geometry`, as the refresh and the tests compare two `Record`s."""
    return _side(record, geometry)


_PARTS = f"{documents.DESIGN}/parts"
_SELECTION = documents.manufacturing("selection").path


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


def current_side(root: Path, record: Record) -> Side | NoSide:
    """`record`, the current record of the project at `root`, with the geometry of its model sources and the
    state of each file it cites now."""
    geometry = _current_geometry(root)
    if isinstance(geometry, NoSide):
        return geometry
    found = _side(record, geometry)
    if isinstance(found, NoSide):
        return found
    cited = (f"{documents.DESIGN}/{rel}" for rel in fp.record_artifacts(view(record)))
    return replace(found, files={path: file_state(root, path) for path in cited})


def _read_parts(read: RecordRead, findings: Iterable[Finding]) -> dict[str, Any]:
    """The part numbers `read` holds, as `NoSide` fields, with `parts_complete` False when the parts folder or a
    part folder did not read, which leaves the list short: the parts that did read are kept all the same."""
    short = bool(read.refused_parts) or any(
        found.path == _PARTS or (found.path or "").startswith(f"{_PARTS}/") for found in findings
    )
    return {"parts": tuple(sorted(read.parts)), "parts_complete": not short}


def current_read_side(root: Path, read: RecordRead) -> Side | NoSide:
    """The current record of the project at `root` as `read_record` read it. When the selection document alone
    did not read, the side is formed from the rest and names it `unread`: no fingerprint domain reads the
    selection, so only the selection is not compared (FR-070). Any other error gives no side, and a side that then
    fails to form still names the selection among its findings. No side keeps the part numbers that read."""
    findings = tuple(found for failure in read.errors for found in failure.findings())
    if any(found.path != _SELECTION for found in findings):
        return NoSide(findings, **_read_parts(read, findings))
    found = current_side(root, replace(read, errors=[]).record())
    if isinstance(found, Side):
        return replace(found, unread=findings)
    return replace(found, findings=(*findings, *found.findings), **_read_parts(read, findings))


def is_version_label(version: str) -> bool:
    """Whether `version` is a version label (record/common `version`), which a path may be built from."""
    try:
        Version.model_validate(version)
    except ValidationError:
        return False
    return True


def _version_unknown(version: str) -> NoSide:
    where = f"{SEALED_ROOT}/versions/{version}/{MANIFEST}"
    return NoSide((error(VERSION_UNKNOWN, where, f"{version} names no sealed version"),), refused=True)


def _not_a_label(version: str) -> NoSide:
    """The refusal of a `version` that is no version label, at a fixed path: one built from it can break Finding."""
    where = f"{SEALED_ROOT}/versions"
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


def _snapshot_side(tree: LegacyTree, current: Record, version: str) -> Side | NoSide:
    sealed = f"{SEALED_ROOT}/versions/{version}"
    snapshot = f"{sealed}/record"
    if tree.kind(f"{sealed}/{MANIFEST}") != "file":
        return _version_unknown(version)
    manifest = sealed_manifest(tree, version)
    since = Since(version, manifest.sha256)
    if tree.kind(snapshot) != "folder":
        return NoSide((error("record.missing", snapshot, f"{version} has no record snapshot"),), since=since)
    try:
        record = read_snapshot(tree, snapshot, current)
    except RecordError as failure:
        return _in_snapshot(snapshot, failure.findings(), since)
    unloaded = _unloaded(snapshot, manifest.data, record)
    if unloaded:
        return NoSide(tuple(unloaded), since=since)
    found = _side(record, version_geometry(manifest.data), since)
    return _in_snapshot(snapshot, found.findings, since) if isinstance(found, NoSide) else found


def _version_side(tree: LegacyTree | None, current: Record, version: str) -> Side | NoSide:
    if tree is None:
        return _version_unknown(version)
    if tree.unopened is not None:
        message = f"{SEALED_ROOT}/ cannot be opened: {tree.unopened.strerror or tree.unopened}"
        return NoSide((error(UNREADABLE, SEALED_ROOT, message),))
    sealed = f"{SEALED_ROOT}/versions/{version}"
    try:
        return _snapshot_side(tree, current, version)
    except RecordError as failure:
        return NoSide(tuple(failure.findings()))
    except LegacyPathRefusedError as refused:
        found = refused.finding
        return NoSide((found if found.path else found.model_copy(update={"path": sealed}),))
    except (OSError, ValueError, RecursionError):
        return NoSide((error(UNREADABLE, sealed, f"{version} does not read"),))


def version_side(root: Path, current: Record, version: str, *, legacy_record: bool = False) -> Side | NoSide:
    """Sealed `version` of the project at `root`, whose current record is `current`: the record snapshot it was
    built from, with the current ledgers and decisions, and the geometry its manifest names. The sealed history
    lies under hw/ and is read only with `legacy_record`; with it off, every version is unknown. A `version`
    that is no version label is unknown, and nothing is opened for it.

    STUB(bhn-bhx6m): reads the prototype's version folder through spec 007's `read_snapshot` and
    `version_geometry` until spec 003's sealed-version reader replaces them."""
    if not is_version_label(version):
        return _not_a_label(version)
    with legacy_tree(ProjectLayout(root, legacy_record=legacy_record)) as tree:
        return _version_side(tree, current, version)
