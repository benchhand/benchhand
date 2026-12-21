# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The approval scope of a gate approval (spec 012, AP-5, plan B6; FR-024, FR-025, FR-057, FR-058, FR-069).

`item_scope` gives every item of the nine `ApprovedItemKind` kinds that the current record holds, each with its
fingerprint through the one shared `digest` of record evidence (`record.evidence.fingerprints`), or, for an item
whose fingerprint can't be computed, an `incomplete` entry naming it. The request names no items: the user
approves the gate as a whole, and the decision writer (`decision_request`) records the scope, refusing the
approval with `approval.scope_incomplete` while any entry is incomplete (FR-069).

The items the record holds, and their fingerprints:

- `part`, one per part, and `interface`, one per interface: `digest` over the evidence service's per-domain
  fingerprints of that subject (`subject_fingerprints`), taken unchanged: the record's values per domain, each
  relied-on file's sha256 under its path, and no modification time (FR-025, REQ-9). Changed bytes change it, and
  so does a moved file, whose path the record then names;
- `concept`, while the record holds a concept selection (`manufacturing/selection.yaml`); `envelope`, while the
  assembly places a part the record holds or a part has recorded geometry, a model source or a bought STEP, by
  spec 007's own rule (`envelope_held`); and `joint`, one per `assembly.yaml` joint: `digest` over spec 007's
  per-domain fingerprints of those subjects (`item_subject_fingerprints`, FR-048);
- `requirement` and `verification`, one of each per requirement, and, while the record holds a concept selection,
  `variant` (`chosen`) and `scores`, one per candidate: `digest` over the item's value as spec 001's basis gives it
  (`flow.basis.scope_items`, FR-058).

A record that holds none of them gives an empty scope, which a decision records as `scope` with no items, apart
from a decision with no `scope` (FR-057).

An item is incomplete when a file its fingerprint relies on doesn't read (FR-069). A cited file relies on it when
its state changes the item's fingerprint: the scope forms the fingerprints once more for each cited file that
doesn't read, with that file's state changed, and each item whose fingerprint moves names that file. When the
fingerprints can't be formed at all, because a part's model source doesn't read, the assembly inventory is
refused, or a guideline file is refused, every item of the five subject kinds is incomplete, naming the file of
the finding that says why, and the scope keeps those findings (`causes`); the value kinds read no file and stay
complete. An incomplete item is never fingerprinted from another input.

The module writes nothing. `item_scope` reads the model sources and the cited files of the project at its root.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from benchhand_contracts.models.flow.flow_schema import (
    ApprovalScope,
    ApprovedItem,
    ApprovedItemKind,
    GateViewIncompleteItem,
)
from benchhand_contracts.models.record.decision_schema import CommitmentKind

from benchhand_core.flow.basis import scope_items
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.built import FileState
from benchhand_core.record.evidence.view import RecordView, mapping
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.impact.sides import NoSide, Side, current_side, record_input
from benchhand_core.record.model import Record, as_json

__all__ = ["SCOPE_ACTION", "ItemScope", "item_scope", "side_scope", "unreadable_finding"]

_ORDER = {kind: index for index, kind in enumerate(ApprovedItemKind)}
_VALUE_KINDS = frozenset(
    {
        ApprovedItemKind.requirement,
        ApprovedItemKind.verification,
        ApprovedItemKind.variant,
        ApprovedItemKind.scores,
    }
)
# A cited file's state while the scope asks whether an item relies on it: no sha256 and not ABSENT.
_PROBE = "unread"

_ITEM_DOCUMENTS = {
    ApprovedItemKind.concept: documents.manufacturing("selection").path,
    ApprovedItemKind.envelope: documents.ASSEMBLY.path,
    ApprovedItemKind.interface: documents.INTERFACES.path,
    ApprovedItemKind.joint: documents.ASSEMBLY.path,
}
_ITEM_UNREADABLE = (
    "the item's fingerprint can't be computed, because a file it relies on doesn't read or is refused; a finding "
    "on that file says why when it is refused"
)
SCOPE_ACTION = (
    "Make each named file read again, or fix what its finding names, then repeat the call; nothing was written. "
    "Don't leave the item out or edit the decision by hand; ask the user when the file can't be restored."
)

Key = tuple[ApprovedItemKind, str]
Fingerprints = dict[Key, str]


@dataclass(frozen=True)
class ItemScope:
    """The items a gate approval covers now: each one the record holds that has a fingerprint (`items`), and each
    one whose fingerprint can't be computed (`incomplete`), with the file that doesn't read when there is one.
    Both are in kind order and then by id."""

    items: tuple[ApprovedItem, ...]
    incomplete: tuple[GateViewIncompleteItem, ...] = ()
    # The findings that left no fingerprint formed, such as a refused assembly inventory or guideline file.
    causes: tuple[Finding, ...] = ()
    # PN -> sha256 of the model source each part item's fingerprint read, None for a part with none (FR-066).
    models: Mapping[str, str | None] = field(default_factory=dict)
    # design path -> the state of each file the record cites as the fingerprints read it (`Side.files`), so the
    # version check judges the bytes the scope fingerprinted (spec 012, FR-024); empty when the side read none.
    files: Mapping[str, FileState] = field(default_factory=dict)

    def scope(self) -> ApprovalScope:
        """The approval scope a decision records; an empty one covers no items (FR-057)."""
        return ApprovalScope(items=list(self.items))


def _sorted(keys: Iterable[Key]) -> list[Key]:
    return sorted(keys, key=lambda key: (_ORDER[key[0]], key[1]))


def _has_selection(record: Record) -> bool:
    return "selection" in record.manufacturing


def _value_items(record: Record) -> Fingerprints:
    """The requirement, verification, variant and scores items, by spec 001's basis values (FR-058). The chosen
    variant is an item only while the record holds a concept selection."""
    found = [*scope_items(CommitmentKind.brief, record), *scope_items(CommitmentKind.approach, record)]
    selection = _has_selection(record)
    return {
        (item.kind, item.id): item.fingerprint
        for item in found
        if item.kind in _VALUE_KINDS and (selection or item.kind is not ApprovedItemKind.variant)
    }


def _ids(entries: object) -> list[str]:
    """The string `id` of each entry of a record list; an absent list or a fact holds none."""
    found = (mapping(entry).get("id") for entry in entries) if isinstance(entries, list) else ()
    return [ident for ident in found if isinstance(ident, str)]


def _has_envelope(side: Side) -> bool:
    """Whether the record holds an envelope, by spec 007's own rule (`fingerprints.envelope_held`): the assembly
    places a part it holds, or a part has recorded geometry, a model source or a bought STEP."""
    return fp.envelope_held(side.record_view(), side.inventory, side.geometry)


def _subject_keys(record: Record, side: Side) -> dict[Key, str]:
    """Each item of the five subject kinds the record holds, with its evidence subject key."""
    held: dict[Key, str] = {(ApprovedItemKind.part, pn): pn for pn in record.parts}
    interfaces = _ids(as_json(record.interfaces).get("interfaces"))
    held.update({(ApprovedItemKind.interface, ident): ident for ident in interfaces})
    joints = _ids(as_json(record.assembly).get("joints"))
    held.update({(ApprovedItemKind.joint, ident): f"{fp.JOINT}{ident}" for ident in joints})
    if _has_selection(record):
        held[(ApprovedItemKind.concept, fp.CONCEPT)] = fp.CONCEPT
    if _has_envelope(side):
        held[(ApprovedItemKind.envelope, fp.ENVELOPE)] = fp.ENVELOPE
    return held


def _fingerprints(side: Side, record_view: RecordView, held: Mapping[Key, str]) -> Fingerprints:
    """The fingerprint of each held subject item: `digest` over its per-domain fingerprints."""
    values = fp.FingerprintView(record_view, side.inventory, side.geometry)
    subjects = fp.subject_fingerprints(record_view, side.inventory, side.geometry, values)
    subjects.update(fp.item_subject_fingerprints(record_view, side.inventory, side.geometry, values))
    return {key: fp.digest(subjects[subject]) for key, subject in held.items()}


def _unread_files(side: Side) -> list[str]:
    """The design-relative path of each cited file that doesn't read, in path order."""
    files = side.files or {}
    prefix = f"{documents.DESIGN}/"
    return sorted(path.removeprefix(prefix) for path, state in files.items() if state.problem is not None)


def _relying(side: Side, held: Mapping[Key, str], found: Fingerprints) -> dict[Key, str]:
    """Each held item that relies on a cited file that doesn't read, with that file's project path: its
    fingerprint moves when only that file's state changes."""
    base = side.record_view()
    relying: dict[Key, str] = {}
    for rel in _unread_files(side):
        cited = {**(base.cited_files or {}), rel: _PROBE}
        probed = _fingerprints(side, replace(base, cited_files=cited), held)
        for key in held:
            if probed[key] != found[key]:
                relying.setdefault(key, f"{documents.DESIGN}/{rel}")
    return relying


def _incomplete(keys: Iterable[Key], paths: Mapping[Key, str | None]) -> tuple[GateViewIncompleteItem, ...]:
    return tuple(
        GateViewIncompleteItem(kind=kind, id=ident, path=paths.get((kind, ident)))
        for kind, ident in _sorted(keys)
    )


def _causes(side: NoSide | Side) -> tuple[Finding, ...]:
    """The findings that leave no fingerprint formed: an unreadable model source or a refused inventory
    (`NoSide`), or a refused guideline file (`Side.unread`)."""
    return side.findings if isinstance(side, NoSide) else side.unread


def _design_path(path: str | None) -> str | None:
    """`path`, as the file of the current record it stands for when it lies in a sealed version's record snapshot: an
    incomplete item names a design/ path, as the gate view's path allows."""
    parts = record_input(path) if path is not None else None
    return path if parts is None else f"{documents.DESIGN}/{'/'.join(parts)}"


def _unformed(record: Record, side: NoSide | Side) -> ItemScope:
    """Every subject item the record holds, when no fingerprint can be formed: each part, interface and joint, the
    concept while it holds a selection, and the envelope while it holds a part. A part whose model source doesn't
    read names it; every other item names the file of the first finding that says why, such as the refused
    assembly or guideline file, and the scope keeps those findings."""
    causes = _causes(side)
    named = {found.path for found in causes}
    first = next((_design_path(found.path) for found in causes if found.path is not None), None)
    keys: list[Key] = [(ApprovedItemKind.part, pn) for pn in record.parts]
    keys += [
        (ApprovedItemKind.interface, ident) for ident in _ids(as_json(record.interfaces).get("interfaces"))
    ]
    keys += [(ApprovedItemKind.joint, ident) for ident in _ids(as_json(record.assembly).get("joints"))]
    keys += [(ApprovedItemKind.concept, fp.CONCEPT)] if _has_selection(record) else []
    keys += [(ApprovedItemKind.envelope, fp.ENVELOPE)] if record.parts else []
    models = {(ApprovedItemKind.part, pn): f"{documents.DESIGN}/parts/{pn}/model.py" for pn in record.parts}
    paths = {key: models[key] if models.get(key) in named else first for key in keys}
    return ItemScope((), _incomplete(keys, paths), causes)


def _scope(values: Fingerprints, subjects: Fingerprints, unformed: ItemScope) -> ItemScope:
    found = {**values, **subjects}
    items = tuple(
        ApprovedItem(kind=kind, id=ident, fingerprint=found[(kind, ident)]) for kind, ident in _sorted(found)
    )
    return replace(unformed, items=items)


def side_scope(record: Record, side: Side | NoSide) -> ItemScope:
    """The scope of `record` with its current evidence side (`current_side`): every held item with its
    fingerprint, and each that can't be fingerprinted as incomplete."""
    values = _value_items(record)
    if isinstance(side, NoSide) or side.unread:
        return _scope(values, {}, _unformed(record, side))
    try:
        held = _subject_keys(record, side)
        found = _fingerprints(side, side.record_view(), held)
        relying = _relying(side, held, found)
    except (ValueError, RecursionError):  # a value no digest can hold forms no fingerprint
        return _scope(values, {}, _unformed(record, side))
    kept = {key: value for key, value in found.items() if key not in relying}
    scope = _scope(values, kept, ItemScope((), _incomplete(relying, relying)))
    parts = (item.id for item in scope.items if item.kind is ApprovedItemKind.part)
    return replace(scope, models={pn: side.geometry.get(pn) for pn in parts}, files=dict(side.files or {}))


def item_scope(root: Path, record: Record) -> ItemScope:
    """The scope of `record`, the current record of the project at `root`, with its model sources and cited files
    as they read now and the project's guideline sets."""
    return side_scope(record, current_side(root, record, shipped_guidelines=None))


def unreadable_finding(entry: GateViewIncompleteItem) -> Finding:
    """The finding on an item the approval scope can't fingerprint, at the file that doesn't read, or else at the
    document that holds the item, with the item as its subject (FR-069)."""
    where = entry.path or _ITEM_DOCUMENTS.get(entry.kind) or f"{documents.DESIGN}/parts/{entry.id}/part.yaml"
    return error(
        "approval.item_unreadable",
        where,
        _ITEM_UNREADABLE,
        subject=f"{entry.kind.value}:{entry.id}",
        action=SCOPE_ACTION,
    )
