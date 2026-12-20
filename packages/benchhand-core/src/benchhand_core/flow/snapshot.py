# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record snapshot of a sealed version, as an approval's baseline reads it (spec 012, AP-7, plan B9; FR-033,
FR-034, FR-066; research R5).

`sealed_snapshot` reads the record a sealed version was built from through spec 013's version side
(`impact.sides.version_side`): a version spec 003 published under `.benchhand/sealed/versions/`, or, with
`legacy_record`, one the prototype sealed under hw/. The side reads only a version whose manifest reads as a
bundle manifest, and re-hashes the version folder against it before any value is used, parsing the snapshot from
the bytes it hashed (`version_folder.verified_snapshot`). A version that fails any of these holds no snapshot
values, and the reason says why (FR-034: the view then shows fingerprints only). `read_sealed` gives the reason
with each upgrade gap of a prototype snapshot that migrate's rules refuse (`Unread.gaps`), which a refused
approval names (px53.3 G3).

A snapshot gives each item's value (`record_values`) and its fingerprint, formed as the approval scope forms it
(`approval_scope.side_scope`) over the side. A person's approval is the baseline of each item its scope records,
and a later diff reads the values of the decision's version, so the two must agree: `unsealed_items` names each
item of an approval's scope whose value the version's snapshot holds otherwise than the record now, which the
decision writer refuses (`decision_request`), and the gate view uses a snapshot's values for an item only where the
snapshot fingerprints it as its baseline decision recorded (`gate_view`). The approval compares values, each of the same
JSON type (`false` is not `0`), not fingerprints: a file the item relies on that changed since the build is the evidence digest's (FR-068). A part's
model source is the exception: its sha256 as the approval scope read it is compared with the `source_sha256` the
version's manifest records, whether or not any evidence cites it, since the snapshot holds no copy of it.

`sealed_record` gives the same snapshot as the record it holds, from which item attribution reads the parts and
concept variants a version contains (`items.Membership`; spec 008, FR-016).

Reading a snapshot writes nothing. A binary of the version that the clone lacks is not assessed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import CommitmentKind

from benchhand_core.flow.approval_scope import ItemScope, side_scope
from benchhand_core.flow.basis import scope_values
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.reader import VersionRef, label_of
from benchhand_core.record.finding import Finding
from benchhand_core.record.impact.sides import NoSide, version_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.storage.verify import FILE_CHANGED

__all__ = [
    "ABSENT",
    "Key",
    "Sealed",
    "Unread",
    "model_source_moved",
    "read_sealed",
    "record_values",
    "sealed_record",
    "sealed_snapshot",
    "unsealed_items",
]

Key = tuple[ApprovedItemKind, str]

ABSENT: Any = object()
"""The value of an item a record doesn't hold, apart from an item whose value is JSON null."""


@dataclass(frozen=True)
class Sealed:
    """The record snapshot of one sealed version whose seal checked: each item's value and each item's
    fingerprint there, by (kind, id). An item the snapshot can't fingerprint has a value and no fingerprint."""

    version: str
    values: Mapping[Key, Any]
    fingerprints: Mapping[Key, str]
    # PN -> the model source sha256 the version's manifest records for the part (`source_sha256`), None for none.
    geometry: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Unread:
    """Why a sealed version holds no snapshot values (`reason`), and the findings of each upgrade gap of its
    prototype snapshot, with its path under the version folder: each migrate rule finding that refused a document, or
    the typed read failure of one when no rule refused it (`NoSide.upgrade_gaps`); none for any other reason."""

    reason: str
    gaps: tuple[Finding, ...] = ()


def record_values(record: Record) -> dict[Key, Any]:
    """The value of each item `record` can hold, by (kind, id): the requirement, verification, variant, scores and
    interface values of the brief's and approach's basis (`scope_values`), each part's record, each joint's entry,
    the concept selection and the assembly without its joints, the envelope."""
    found: dict[Key, Any] = {
        (kind, ident): value
        for commitment in (CommitmentKind.brief, CommitmentKind.approach)
        for kind, ident, value in scope_values(commitment, record)
    }
    found.update({(ApprovedItemKind.part, pn): as_json(part) for pn, part in record.parts.items()})
    assembly = as_json(record.assembly)
    for joint in assembly.get("joints") or ():
        found[(ApprovedItemKind.joint, joint["id"])] = joint
    if "selection" in record.manufacturing:
        found[(ApprovedItemKind.concept, fp.CONCEPT)] = as_json(record.manufacturing["selection"])
    found[(ApprovedItemKind.envelope, fp.ENVELOPE)] = {
        key: value for key, value in assembly.items() if key != "joints"
    }
    return found


def _no_side(version: str, side: NoSide) -> str:
    if side.refused:
        return f"{version} is no sealed version whose manifest reads, so it holds no sealed record snapshot"
    unsealed = next((found.message for found in side.findings if found.code == FILE_CHANGED), None)
    if unsealed is not None:  # the reader re-hashed the version folder against its manifest
        return f"the seal of {version} doesn't check, so its record snapshot isn't used: {unsealed}"
    named = next((found.message for found in side.findings if found.message), None)
    return f"the sealed record snapshot of {version} doesn't read: {named or 'no reason is given'}"


def read_sealed(
    root: Path, record: Record, version: VersionRef, *, legacy_record: bool = False
) -> Sealed | Unread:
    """The record snapshot of sealed `version` of the project at `root`, whose current record is `record`, once
    its manifest reads and its folder matches it (`version_side` re-hashes it, and parses the bytes it hashed);
    else why there is none, with each upgrade gap. `legacy_record` reads a version the prototype sealed under hw/,
    as the record-migration flag decides; `version` may be that folder as another read of the same call checked
    it."""
    side = version_side(root, record, version, legacy_record=legacy_record)
    label = label_of(version)
    if isinstance(side, NoSide):
        return Unread(_no_side(label, side), side.upgrade_gaps)
    scope = side_scope(side.record, side)
    fingerprints = {(item.kind, item.id): item.fingerprint for item in scope.items}
    return Sealed(label, record_values(side.record), fingerprints, dict(side.geometry))


def sealed_snapshot(
    root: Path, record: Record, version: VersionRef, *, legacy_record: bool = False
) -> Sealed | str:
    """`read_sealed`, with only the reason when the version holds no snapshot values."""
    found = read_sealed(root, record, version, legacy_record=legacy_record)
    return found.reason if isinstance(found, Unread) else found


def sealed_record(
    root: Path,
    record: Record,
    version: VersionRef,
    *,
    legacy_record: bool = False,
    manifest_sha256: str | None = None,
) -> Record | None:
    """The record sealed `version` of the project at `root` was built from, read and checked as `sealed_snapshot`
    reads it; None when it holds no snapshot values, and, given `manifest_sha256`, when the version read now isn't
    the one with that manifest digest, so another read of the same label is never taken for it."""
    side = version_side(root, record, version, legacy_record=legacy_record)
    if isinstance(side, NoSide):
        return None
    if manifest_sha256 is not None and (side.since is None or side.since.manifest_sha256 != manifest_sha256):
        return None
    return side.record


def _same_value(left: Any, right: Any) -> bool:
    """Whether two values are the same JSON value of the same type, through every mapping and list: `false` is not
    `0`, and `1` is not `1.0`, as Python's equality holds them."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_value(left[key], right[key]) for key in left)
    if isinstance(left, list | tuple):
        return len(left) == len(right) and all(map(_same_value, left, right))
    return bool(left == right)


def model_source_moved(pn: str, live: Mapping[str, str | None], built: Mapping[str, str | None]) -> bool:
    """Whether part `pn`'s model source as it reads now (`live`, PN -> sha256) isn't the one a version built
    (`built`, PN -> the manifest's `source_sha256`): a part `live` holds no model state for counts as moved (fail
    closed). The approval's scope check and the made parts' output completeness (`record.reconcile`) both judge
    a model source by it."""
    return live.get(pn, ABSENT) != built.get(pn)


def _model_moved(sealed: Sealed, scope: ItemScope, key: Key) -> bool:
    """Whether `key` is a part whose model source, as the scope's fingerprint read it, isn't the one `sealed`
    built."""
    kind, pn = key
    return kind is ApprovedItemKind.part and model_source_moved(pn, scope.models, sealed.geometry)


def unsealed_items(sealed: Sealed, record: Record, scope: ItemScope) -> tuple[Key, ...]:
    """Each item of `scope`, the approval scope of `record`, whose value `sealed` holds otherwise or not at all,
    and each part whose model source as the scope read it differs from the one `sealed`'s manifest records
    (`source_sha256`), whether or not any evidence cites it, in the scope's order."""
    now = record_values(record)
    keys = [(item.kind, item.id) for item in scope.items]
    return tuple(
        key
        for key in keys
        if not _same_value(sealed.values.get(key, ABSENT), now.get(key, ABSENT))
        or _model_moved(sealed, scope, key)
    )
