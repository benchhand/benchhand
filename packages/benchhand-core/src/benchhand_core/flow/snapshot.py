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
and a later diff reads the values of the decision's version, so the two must agree: `mismatched_paths` names each
file the approval's scope relies on that the record as it reads now holds otherwise than the version's snapshot,
which the decision writer refuses with `approval.scope_version_mismatch` (`decision_request`, FR-024), and the gate
view uses a snapshot's values for an item only where the snapshot fingerprints it as its baseline decision recorded
(`gate_view`). The files an approval's scope relies on are the ones its items and spec 007's fingerprints of them
read (`scope_documents`, `mismatched_paths`):

- product.yaml's use case, without its status and decision, as the fingerprints read it, and requirements.yaml,
  interfaces.yaml, assembly.yaml, each part's part.yaml and the capabilities, materials and selection documents,
  compared by value, each of the same JSON type (`false` is not `0`), as the snapshot reads them, so a snapshot
  sealed at an earlier record version and upgraded in memory compares as its upgrade reads;
- each part's model source, by its sha256 as the approval scope read it against the `source_sha256` the version's
  manifest records, whether or not any evidence cites it;
- each project guideline file (a *.yaml name guideline discovery reads, `is_guideline_name`), and each file a
  record document of either side cites as an artifact (product.yaml and the guideline files among them, the ledgers
  not), by its sha256 as the approval scope read it, or as it reads now for a file the scope didn't read, against
  the sha256 the version's manifest lists for its copy in the snapshot. A file only one side holds differs, a cited
  file the seal didn't hold that exists now among them, and so does a file that exists and doesn't read now (fail
  closed). A version the prototype sealed under hw/ holds no copy of a cited file, so it proves none: each one it
  doesn't hold differs, and its finding says the record needs a new version (`Mismatch.reseal`). A shipped set's
  copy (`shipped--<name>`) is the shipped set's, not the record's.

The decisions, the evidence and findings ledgers, the rest of product.yaml and every other file are not compared:
each approval writes a decision and moves the stage in product.yaml, which no fingerprint reads, evidence recorded
after a build is on that build, and a version side reads the current ledgers and decisions, so none of them is part
of what the version holds for an approval. A file the ledgers alone cite is the evidence digest's (FR-068).

`sealed_record` gives the same snapshot as the record it holds, from which item attribution reads the parts and
concept variants a version contains (`items.Membership`; spec 008, FR-016).

Reading a snapshot writes nothing. A binary of the version that the clone lacks is not assessed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import CommitmentKind

from benchhand_core.flow.approval_scope import ItemScope, side_scope
from benchhand_core.flow.basis import scope_values
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import FileState
from benchhand_core.record.evidence.guideline_files import is_guideline_name
from benchhand_core.record.evidence.guidelines import SHIPPED_COPY
from benchhand_core.record.evidence.paths import LEGACY_ROOT
from benchhand_core.record.evidence.reader import (
    MISSING,
    SNAPSHOT_MANUFACTURING,
    VersionRef,
    file_state,
    label_of,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import Finding
from benchhand_core.record.impact.sides import NoSide, Side, version_side
from benchhand_core.record.model import Record, as_json
from benchhand_core.storage.verify import FILE_CHANGED

__all__ = [
    "ABSENT",
    "Key",
    "Mismatch",
    "Sealed",
    "Unread",
    "mismatched_paths",
    "model_source_moved",
    "read_sealed",
    "record_values",
    "scope_documents",
    "sealed_record",
    "sealed_snapshot",
]

Key = tuple[ApprovedItemKind, str]

ABSENT: Any = object()
"""The value of an item a record doesn't hold, apart from an item whose value is JSON null."""

# The use-case fields no fingerprint reads (`fingerprints._without(self.use_case, "status", "decision")`).
_UNFINGERPRINTED_USE_CASE = frozenset({"status", "decision"})


@dataclass(frozen=True)
class Sealed:
    """The record snapshot of one sealed version whose seal checked: each item's value and each item's
    fingerprint there, by (kind, id). An item the snapshot can't fingerprint has a value and no fingerprint."""

    version: str
    values: Mapping[Key, Any]
    fingerprints: Mapping[Key, str]
    # PN -> the model source sha256 the version's manifest records for the part (`source_sha256`), None for none.
    geometry: Mapping[str, str | None] = field(default_factory=dict)
    # The value of each document of the snapshot an approval's scope reads, by its path (`scope_documents`).
    documents: Mapping[str, Any] = field(default_factory=dict)
    # The sha256 the version's manifest lists for each file of its snapshot, by the file's path under design/.
    files: Mapping[str, str] = field(default_factory=dict)
    # The path of each file the snapshot's record documents cite as an artifact (`_cited`).
    cited: frozenset[str] = frozenset()
    # Whether the prototype sealed the version under hw/: its snapshot holds no copy of a cited file.
    legacy: bool = False


@dataclass(frozen=True)
class Mismatch:
    """One file an approval's scope relies on that the sealed snapshot of its version holds otherwise, or not at
    all (`path`). `reseal` marks a cited file of a version the prototype sealed under hw/, whose snapshot holds no
    copy of it: nothing proves the version held the bytes the scope relies on, so the record needs a new version."""

    path: str
    reseal: bool = False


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


def _scope_product(record: Record) -> Any:
    """What the approval scope's fingerprints read of product.yaml: its use case, without its `status` and
    `decision` (`fingerprints` `_use_values`, `concept_values`). The rest of the file, its flow bookkeeping among it,
    which an approval's stage move writes, no fingerprint reads."""
    use_case = as_json(record.product).get("use_case")
    if not isinstance(use_case, dict):
        return use_case
    return {key: value for key, value in use_case.items() if key not in _UNFINGERPRINTED_USE_CASE}


def scope_documents(record: Record) -> dict[str, Any]:
    """The value of each record document an approval's scope reads by value, by its path: product.yaml's use case
    as the fingerprints read it (`_scope_product`), requirements.yaml, interfaces.yaml, assembly.yaml, each part's
    part.yaml and each of the capabilities, materials and selection documents the record holds (FR-024)."""
    found: dict[str, Any] = {
        documents.PRODUCT.path: _scope_product(record),
        documents.REQUIREMENTS.path: as_json(record.requirements),
        documents.INTERFACES.path: as_json(record.interfaces),
        documents.ASSEMBLY.path: as_json(record.assembly),
    }
    found.update({documents.part(pn).path: as_json(part) for pn, part in record.parts.items()})
    held = (name for name in SNAPSHOT_MANUFACTURING if name in record.manufacturing)
    found.update({documents.manufacturing(name).path: as_json(record.manufacturing[name]) for name in held})
    return found


def _cited(record: Record) -> frozenset[str]:
    """The path of each file `record`'s documents cite as an artifact, the ledgers' citations left out."""
    cited = fp.record_artifacts(replace(view(record), evidence=()))
    return frozenset(f"{documents.DESIGN}/{rel}" for rel in cited)


def _guideline_citations(side: Side) -> frozenset[str]:
    """The path of each file the sealed project guideline sets cite as an artifact: every valid set the snapshot's
    discovery read from its manifest-checked bytes, one that lost its id or its packet key (fdm.a.b and fdm.a_b) to
    another set too, a copy of a shipped set (`shipped--<name>`) left out. The sealed record holds no guidelines,
    so `_cited` can't name them (FR-024)."""
    sets = side.guidelines.valid if side.guidelines is not None else ()
    return frozenset(
        f"{documents.DESIGN}/{rel}"
        for found in sets
        if not found.file.startswith(SHIPPED_COPY)
        for rel in found.artifacts
    )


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
    return Sealed(
        label,
        record_values(side.record),
        fingerprints,
        dict(side.geometry),
        documents=scope_documents(side.record),
        files=dict(side.sealed_files or {}),
        cited=_cited(side.record) | _guideline_citations(side),
        legacy=side.snapshot is not None and side.snapshot.startswith(f"{LEGACY_ROOT}/"),
    )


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


def _project_guidelines(paths: Iterable[str]) -> set[str]:
    """Each of `paths` that is a project guideline file: a file directly in design/manufacturing/guidelines/ whose
    name guideline discovery reads (`is_guideline_name`, a *.yaml name) and that is no copy of a shipped set
    (`shipped--<name>`), which a prototype build wrote beside them."""
    folder = f"{documents.GUIDELINES_DIR}/"
    return {
        path
        for path in paths
        if path.startswith(folder)
        and "/" not in (name := path.removeprefix(folder))
        and is_guideline_name(name)
        and not name.startswith(SHIPPED_COPY)
    }


def _relied_files(sealed: Sealed, record: Record) -> list[str]:
    """The path of each file an approval's scope of `record` relies on by its bytes, in path order: each project
    guideline file of either side, and each file either side's record documents cite, whether or not the snapshot
    holds it."""
    guidelines = {documents.guideline(stem).path for stem in record.guidelines}
    return sorted(guidelines | _project_guidelines(sealed.files) | _cited(record) | sealed.cited)


def _file_moved(now: FileState, path: str, sealed: Sealed) -> Mismatch | None:
    """How the file `path`, whose state is `now`, isn't the one `sealed`'s manifest lists for its copy: its sha256
    differs, it is missing while the snapshot holds it or the other way round, or it exists and doesn't read now
    (fail closed). A cited file of a version the prototype sealed, whose snapshot holds no copy of it, is never
    proved (`Mismatch.reseal`). A file missing now that the snapshot doesn't hold either doesn't differ."""
    held = sealed.files.get(path)
    if held is None and sealed.legacy and path in sealed.cited:
        return Mismatch(path, reseal=True)
    if now.problem == MISSING:
        return Mismatch(path) if held is not None else None
    return Mismatch(path) if now.sha256 is None or now.sha256 != held else None


def mismatched_paths(root: Path, sealed: Sealed, record: Record, scope: ItemScope) -> tuple[Mismatch, ...]:
    """Each file the approval `scope` of `record`, the current record of the project at `root`, relies on that
    `sealed` holds otherwise, or not at all, in path order: a document whose value differs, the model source of a
    part of `scope` that `sealed` didn't build, and a guideline or cited file whose sha256 differs, a cited file the
    snapshot doesn't hold that exists now among them (FR-024). A cited file is judged by the state the scope's
    fingerprints read (`ItemScope.files`), any other one as it reads now."""
    now = scope_documents(record)
    held = sealed.documents
    found = {
        path: Mismatch(path)
        for path in now.keys() | held.keys()
        if not _same_value(now.get(path, ABSENT), held.get(path, ABSENT))
    }
    parts = (item.id for item in scope.items if item.kind is ApprovedItemKind.part)
    model = (
        f"{documents.PARTS_DIR}/{pn}/model.py"
        for pn in parts
        if model_source_moved(pn, scope.models, sealed.geometry)
    )
    found.update({path: Mismatch(path) for path in model})
    for path in _relied_files(sealed, record):
        moved = _file_moved(scope.files.get(path) or file_state(root, path), path, sealed)
        if moved is not None:
            found[path] = moved
    return tuple(found[path] for path in sorted(found))
