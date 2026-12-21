# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sealed facts a commitment is judged on and migrated with (spec 001, FR-069, FR-075): the basis items of the
sealed versions since a brief or an approach, and the sealed files of a freeze or an issue.

`sealed_history` is the `BasisHistory` of a project: for a commitment, every version spec 003 published
(`storage.labels.published_labels`) whose label comes after the commitment's, in label order, each with the items of
the commitment's kind as that version's record snapshot fingerprints them (`snapshot.read_sealed`). Those are the
approval scope's fingerprints over the version (`approval_scope.side_scope`), the ones a gate decision's scope
records and the item states compare, so an interface, which the scope fingerprints by its evidence subject, is
compared like with like. A commitment on a version no seal published, such as one only under hw/ or only staged,
has no history: the versions since it can't be told. A `sealed/versions/` whose listing fails, such as one refused
permission, gives None, as does a published version whose snapshot doesn't read or whose seal doesn't check, such as a
claim whose folder is gone, gives None for the whole history: a change on it can't be ruled out. Each version is
read once per history, which lives for one call.

`sealed_files` is the basis of a freeze or an issue on a version: the version's `manifest.json` and each file it
lists, under the version folder, and each file of the evidence the assessment judged (`assess`, its acceptance
inventory), each with its sha256, by project-relative path. The version is read through spec 003's sealed-version
reader (`read_version_parts`), so a collided label or a build only staged gives none, and its folder is re-hashed
against its manifest (`read_built_version`). Any refusal, an acceptance the assessment refuses, or a path held with
two sha256 gives None.

Only spec 003's sealed versions are read. The prototype's hw/ is not (the owner's cut of 2026-12-16 deletes it with
no migration), so a version only under hw/ is no version here.
"""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.record.bundle_manifest_schema import BundleManifest
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_contracts.models.record.evidence_assessment_schema import AcceptanceFormed
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment
from pydantic import ValidationError

from benchhand_core.flow.basis import BASIS_KINDS
from benchhand_core.flow.snapshot import Key, Unread, read_sealed
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import BuiltVersionError, read_built_version
from benchhand_core.record.model import Record
from benchhand_core.record.rules.assembly import AssemblyTooLargeError
from benchhand_core.storage.bundles import MANIFEST, MANIFEST_CAP
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.labels import published_labels
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import PartsRefusedError, read_version_parts

__all__ = ["History", "sealed_files", "sealed_history"]

_SEALED_KINDS = frozenset({CommitmentKind.freeze, CommitmentKind.issue})


def _number(label: str) -> int | None:
    digits = label[1:]
    return int(digits) if label.startswith("v") and digits.isdigit() else None


def _items(kind: CommitmentKind, fingerprints: Mapping[Key, str]) -> list[BasisItem]:
    """The items of a `kind` commitment among `fingerprints`, by (kind, id), as basis items. An item no basis can
    name, such as a scores id that is no candidate id, is left out: no commitment holds it, so it is no change."""
    kinds = BASIS_KINDS[kind]
    found = []
    for (item, ident), sha256 in fingerprints.items():
        if item not in kinds:
            continue
        try:
            found.append(BasisItem(item=f"{item.value}:{ident}", sha256=sha256))
        except ValidationError:
            continue
    return found


class History:
    """The `BasisHistory` of the project at `root`, whose current record is `record` (`sealed_history`)."""

    def __init__(self, root: Path, record: Record) -> None:
        self._root = root
        self._record = record
        self._read: dict[str, Mapping[Key, str] | None] = {}

    def _fingerprints(self, label: str) -> Mapping[Key, str] | None:
        if label not in self._read:
            found = read_sealed(self._root, self._record, label)
            self._read[label] = None if isinstance(found, Unread) else found.fingerprints
        return self._read[label]

    def __call__(self, commitment: Commitment) -> Sequence[Sequence[BasisItem]] | None:
        try:
            published = published_labels(ProjectLayout(self._root))
        except OSError:  # a listing that fails, such as one refused permission, says nothing of what changed
            return None
        # Published first: the version pattern has no length limit, so a label no seal published may be one int()
        # refuses.
        if commitment.kind not in BASIS_KINDS or commitment.version not in published:
            return None
        since = _number(commitment.version)
        if since is None:
            return None
        numbered = ((_number(label), label) for label in published)
        labels = sorted(
            (number, label) for number, label in numbered if number is not None and number > since
        )
        versions = []
        for _, label in labels:
            fingerprints = self._fingerprints(label)
            if fingerprints is None:
                return None
            versions.append(_items(commitment.kind, fingerprints))
        return versions


def sealed_history(root: Path, record: Record) -> History:
    """The basis items of every sealed version of the project at `root` since a brief or an approach commitment,
    oldest first, None when any one doesn't read (`commitment_facts.BasisHistory`). `record` is the project's
    current record."""
    return History(root, record)


def _manifest(layout: ProjectLayout, version: str, sha256: str) -> BundleManifest | None:
    """The manifest of sealed `version` whose raw bytes have `sha256`, as the folder was re-hashed against; None
    when it doesn't read, has other bytes now or isn't a bundle manifest."""
    try:
        raw = read_regular(layout.sealed_version(version) / MANIFEST, MANIFEST_CAP)
        manifest = BundleManifest.model_validate_json(raw)
    except (OSError, ValueError):
        return None
    return manifest if hashlib.sha256(raw).hexdigest() == sha256 else None


@dataclass(frozen=True)
class _Sealed:
    """What a freeze or an issue on a sealed version binds: the version folder, its manifest's sha256 and its
    listed files, and the acceptance inventory of the evidence the assessment judged."""

    folder: str
    manifest_sha256: str
    files: Mapping[str, str]
    inventory: Mapping[str, str]


def _sealed_reads(root: Path, record: Record, version: str) -> _Sealed | None:
    """Sealed `version` as a freeze or an issue binds it; None when any read refuses or the assessment forms no
    inventory."""
    layout = ProjectLayout(root)
    storage = record.product.storage
    try:
        identity = read_version_parts(
            layout, version=version, sealed_binaries=None if storage is None else storage.sealed_binaries
        ).payload
        built = read_built_version(root, record, version, shipped_guidelines=None)
        acceptance = assess(record, built, datetime.date.today()).acceptance
    except (PartsRefusedError, BuiltVersionError, AssemblyTooLargeError):
        return None
    if identity.manifest_sha256 != built.manifest_sha256 or not isinstance(acceptance, AcceptanceFormed):
        return None
    manifest = _manifest(layout, version, identity.manifest_sha256)
    if manifest is None:
        return None
    return _Sealed(identity.path, identity.manifest_sha256, manifest.files, acceptance.inventory)


def sealed_files(
    root: Path, record: Record, kind: CommitmentKind, version: str
) -> tuple[BasisItem, ...] | None:
    """The basis of a `kind` commitment, a freeze or an issue, on sealed `version` of the project at `root`, whose
    current record is `record`: the version's manifest and its files, and the files of the evidence the assessment
    judged, each with its sha256, in path order; None for another kind or when any of them can't be read, or a path
    is held with two sha256."""
    if kind not in _SEALED_KINDS:
        return None
    sealed = _sealed_reads(root, record, version)
    if sealed is None:
        return None
    files = {f"{sealed.folder}/{MANIFEST}": sealed.manifest_sha256}
    files.update({f"{sealed.folder}/{rel}": sha256 for rel, sha256 in sealed.files.items()})
    for path, sha256 in sealed.inventory.items():
        if files.setdefault(path, sha256) != sha256:
            return None
    try:
        return tuple(BasisItem(item=path, sha256=sha256) for path, sha256 in sorted(files.items()))
    except ValidationError:
        return None
