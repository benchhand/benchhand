# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record snapshot of a sealed version, as an approval's baseline reads it (spec 012, AP-7, plan B9; FR-033,
FR-034, FR-066; research R5).

`sealed_snapshot` reads the record a sealed version was built from through spec 013's version side
(`impact.sides.version_side`): a version spec 003 published under `.benchhand/sealed/versions/`, or, with
`legacy_record`, one the prototype sealed under hw/. The side reads only a version whose manifest reads as a
bundle manifest; its snapshot files are then checked against that manifest, by sha256, before any value is used:
each file the manifest lists under `record/` must match, and the snapshot must hold no file it doesn't list. A
version that fails any of these holds no snapshot values, and the reason says why (FR-034: the view then shows
fingerprints only).

A snapshot gives each item's value (`record_values`) and its fingerprint, formed as the approval scope forms it
(`approval_scope.side_scope`) over the side. A person's approval is the baseline of each item its scope records,
and a later diff reads the values of the decision's version, so the two must agree: `unsealed_items` names each
item of an approval's scope whose value the version's snapshot holds otherwise than the record now, which the
decision writer refuses (`decision_request`), and the gate view uses a snapshot's values for an item only where the
snapshot fingerprints it as its baseline decision recorded (`gate_view`). The approval compares values, not
fingerprints: a file the item relies on that changed since the build is the evidence digest's (FR-068). A part's
model source is the exception: its sha256 as the approval scope read it is compared with the `source_sha256` the
version's manifest records, whether or not any evidence cites it, since the snapshot holds no copy of it.

Reading a snapshot writes nothing. Only the record snapshot under the version folder is hashed, never the
version's binaries.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import CommitmentKind

from benchhand_core.flow.approval_scope import ItemScope, side_scope
from benchhand_core.flow.basis import scope_values
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.ignore import is_junk
from benchhand_core.record.impact.sides import NoSide, Side, version_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.storage.bundles import read_manifest
from benchhand_core.storage.inside import inside, sha256_regular
from benchhand_core.storage.verify import FILE_CHANGED

__all__ = ["ABSENT", "Key", "Sealed", "record_values", "sealed_snapshot", "unsealed_items"]

Key = tuple[ApprovedItemKind, str]
_RECORD = "record"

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


def _unsealed_file(root: Path, bundle: str) -> str | None:
    """Why the record snapshot of the version folder `bundle` doesn't match its manifest, or None when it does:
    a listed snapshot file whose sha256 differs or that is missing, or a snapshot file the manifest doesn't list.
    OSError when a file or folder doesn't read."""
    folder = inside(root, bundle)
    manifest = read_manifest(folder)
    if manifest is None:
        return f"{bundle}/manifest.json doesn't read as a bundle manifest"
    listed = {key: sha for key, sha in manifest.files.items() if PurePosixPath(key).parts[:1] == (_RECORD,)}
    for key, sha in sorted(listed.items()):
        if sha256_regular(folder / key) != sha:
            return f"{bundle}/{key} changed after it was sealed"
    for path in sorted((folder / _RECORD).rglob("*")):
        key = path.relative_to(folder).as_posix()
        if path.is_file() and key not in listed and not is_junk(PurePosixPath(key)):
            return f"{bundle}/{key} isn't listed in the version's manifest"
    return None


def _seal_problem(root: Path, side: Side) -> str | None:
    assert side.snapshot is not None  # a sealed version's side names its snapshot folder
    bundle = PurePosixPath(side.snapshot).parent.as_posix()
    try:
        return _unsealed_file(root, bundle)
    except (OSError, ValueError) as error:
        return f"the record snapshot of {bundle} doesn't read: {error}"


def _no_side(version: str, side: NoSide) -> str:
    if side.refused:
        return f"{version} is no sealed version whose manifest reads, so it holds no sealed record snapshot"
    unsealed = next((found.message for found in side.findings if found.code == FILE_CHANGED), None)
    if unsealed is not None:  # the reader re-hashed the version folder against its manifest
        return f"the seal of {version} doesn't check, so its record snapshot isn't used: {unsealed}"
    named = next((found.message for found in side.findings if found.message), None)
    return f"the sealed record snapshot of {version} doesn't read: {named or 'no reason is given'}"


def sealed_snapshot(root: Path, record: Record, version: str, *, legacy_record: bool = False) -> Sealed | str:
    """The record snapshot of sealed `version` of the project at `root`, whose current record is `record`, once
    its manifest reads and its snapshot files match it; else why there is none. `legacy_record` reads a version
    the prototype sealed under hw/, as the record-migration flag decides."""
    side = version_side(root, record, version, legacy_record=legacy_record)
    if isinstance(side, NoSide):
        return _no_side(version, side)
    problem = _seal_problem(root, side)
    if problem is not None:
        return f"the seal of {version} doesn't check, so its record snapshot isn't used: {problem}"
    scope = side_scope(side.record, side)
    fingerprints = {(item.kind, item.id): item.fingerprint for item in scope.items}
    return Sealed(version, record_values(side.record), fingerprints, dict(side.geometry))


def _model_moved(sealed: Sealed, scope: ItemScope, key: Key) -> bool:
    """Whether `key` is a part whose model source, as the scope's fingerprint read it, isn't the one `sealed`
    built: a part item the scope holds no model state for counts as moved (fail closed)."""
    kind, pn = key
    return kind is ApprovedItemKind.part and scope.models.get(pn, ABSENT) != sealed.geometry.get(pn)


def unsealed_items(sealed: Sealed, record: Record, scope: ItemScope) -> tuple[Key, ...]:
    """Each item of `scope`, the approval scope of `record`, whose value `sealed` holds otherwise or not at all,
    and each part whose model source as the scope read it differs from the one `sealed`'s manifest records
    (`source_sha256`), whether or not any evidence cites it, in the scope's order."""
    now = record_values(record)
    keys = [(item.kind, item.id) for item in scope.items]
    return tuple(
        key
        for key in keys
        if sealed.values.get(key, ABSENT) != now.get(key, ABSENT) or _model_moved(sealed, scope, key)
    )
