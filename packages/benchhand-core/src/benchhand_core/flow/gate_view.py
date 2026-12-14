# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The listing of the next human gate, read from the record (spec 012, AP-7, plan B9; FR-034, FR-064, FR-065,
FR-066, FR-069; research R5, A-5).

`build_listing` gives the `Listing` (`flow.listing`) of a record: each unconfirmed entry of the unconfirmed-items
service (`flow.unconfirmed`), and the additions and incomplete items of the item states, each item with its diff:

- a `changed` item: its values in the sealed record snapshot of its baseline decision's version
  (`hw/versions/<V>/record`) against its values now, as a unified diff of each item's values as sorted JSON. A
  change that moved the fingerprint through a file the item relies on and not through the record's values says so;
- a `removed` item: the baseline values against nothing;
- an `added` item, one no effective approval lists: nothing against its values now, and no baseline;
- an `unreadable` item: the file that doesn't read, from the finding that names it.

An item whose baseline version has no readable sealed snapshot shows its fingerprints only, and the diff says why
(FR-034, research R5). A diff is cut at `DIFF_CAP` characters, with `truncated` set.

The module reads the sealed snapshots of the project at `root` and writes nothing.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.flow.flow_schema import (
    ApprovedItem,
    ApprovedItemKind,
    ApprovedItemState,
    ApprovedItemStatus,
    GateViewBaseline,
    GateViewItem,
    GateViewItemStatus,
)
from benchhand_contracts.models.record.decision_schema import CommitmentKind, GateDecision

from benchhand_core.flow.basis import scope_values
from benchhand_core.flow.evidence_binding import current_evidence_binding
from benchhand_core.flow.item_states import Baseline, ItemStates, baselines
from benchhand_core.flow.listing import DIFF_CAP, Listing
from benchhand_core.flow.unconfirmed import unconfirmed_items
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import read_snapshot
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.record.model import Record, as_json
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.legacy import LegacyPathRefusedError, legacy_tree

__all__ = ["build_listing", "record_values"]

Key = tuple[ApprovedItemKind, str]
Values = Mapping[Key, Any]

_STATUS = {
    ApprovedItemStatus.changed_since_approval: GateViewItemStatus.changed,
    ApprovedItemStatus.removed: GateViewItemStatus.removed,
    ApprovedItemStatus.unreadable: GateViewItemStatus.unreadable,
}
_ORDER = {kind: index for index, kind in enumerate(ApprovedItemKind)}
_SAME = "the record's values are the same in both versions; the fingerprint moved through a file the item relies on"
_NOT_READ = "the sealed history of this record isn't read, so the version holds no readable record snapshot"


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


class _Snapshots:
    """The item values of the sealed record snapshot of each baseline version, read once each: the values, or the
    reason the version holds none."""

    def __init__(self, root: Path, record: Record, *, legacy_record: bool) -> None:
        self._root, self._record, self._legacy = root, record, legacy_record
        self._found: dict[str, Values | str] = {}

    def of(self, version: str) -> Values | str:
        if version not in self._found:
            self._found[version] = self._read(version)
        return self._found[version]

    def _read(self, version: str) -> Values | str:
        folder = f"{SEALED_ROOT}/versions/{version}/record"
        try:
            with legacy_tree(ProjectLayout(self._root, legacy_record=self._legacy)) as tree:
                if tree is None:
                    return _NOT_READ
                source = WorkingTree(self._root, tree)
                if source.kind(folder) != "folder":
                    return f"{version} has no sealed record snapshot at {folder}"
                return record_values(read_snapshot(source, folder, self._record))
        except (RecordError, LegacyPathRefusedError, OSError, ValueError, KeyError):
            return f"the sealed record snapshot {folder} of {version} doesn't read"


def _text(value: Any) -> list[str]:
    """The lines of `value` as sorted, indented JSON; none for a value the version doesn't hold."""
    if value is None:
        return []
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, default=str).splitlines()


def _unified(before: Any, after: Any, was: str) -> str:
    """The lines that differ between the baseline value, named `was`, and the value now."""
    old, new = _text(before), _text(after)
    if old == new:
        return _SAME
    lines = difflib.unified_diff(old, new, was, "now", lineterm="", n=2)
    return "\n".join(lines)


def _item(
    key: Key,
    status: GateViewItemStatus,
    diff: str,
    baseline: GateViewBaseline | None,
    fingerprint: str | None,
) -> GateViewItem:
    return GateViewItem(
        kind=key[0],
        id=key[1],
        status=status,
        baseline=baseline,
        fingerprint=fingerprint,
        diff=diff[:DIFF_CAP],
        truncated=len(diff) > DIFF_CAP,
    )


def _fingerprints_only(why: str, baseline: str, current: str | None) -> str:
    now = "none" if current is None else current
    return f"No values to compare: {why}. Baseline fingerprint {baseline}; current fingerprint {now}."


def _unreadable_path(key: Key, findings: tuple[Finding, ...]) -> str:
    subject = f"{key[0].value}:{key[1]}"
    path = next((found.path for found in findings if found.subject == subject), None)
    return f"The item can't be fingerprinted: the file that doesn't read is {path or 'not named'}."


def _versions(record: Record) -> dict[str, str | None]:
    return {
        decision.front.id: decision.front.version
        for decision in record.decisions.values()
        if isinstance(decision.front, GateDecision)
    }


class _Items:
    """The listed items of one record: the baselines, their versions and snapshots, and the values now."""

    def __init__(self, root: Path, record: Record, *, legacy_record: bool) -> None:
        self.base: dict[Key, Baseline] = baselines(record)
        self.versions = _versions(record)
        self.snapshots = _Snapshots(root, record, legacy_record=legacy_record)
        self.now = record_values(record)

    def baseline(self, key: Key) -> tuple[GateViewBaseline, str]:
        found = self.base[key]
        version = self.versions[found.decision]
        assert version is not None  # a human approval of a gate names its version
        return GateViewBaseline(
            decision=found.decision, version=version, fingerprint=found.fingerprint
        ), version

    def listed(self, state: ApprovedItemState, findings: tuple[Finding, ...]) -> GateViewItem:
        key = (state.kind, state.id)
        status = _STATUS[state.status]
        baseline, version = self.baseline(key)
        if status is GateViewItemStatus.unreadable:
            return _item(key, status, _unreadable_path(key, findings), baseline, None)
        before = self.snapshots.of(version)
        if isinstance(before, str):
            diff = _fingerprints_only(before, baseline.fingerprint, state.fingerprint)
        else:
            after = None if status is GateViewItemStatus.removed else self.now.get(key)
            diff = _unified(before.get(key), after, f"{version} (approved)")
        return _item(key, status, diff, baseline, state.fingerprint)

    def added(self, addition: ApprovedItem) -> GateViewItem:
        key = (addition.kind, addition.id)
        diff = _unified(None, self.now.get(key), "not approved")
        return _item(key, GateViewItemStatus.added, diff, None, addition.fingerprint)


def build_listing(
    root: Path,
    record: Record,
    states: ItemStates,
    *,
    evidence_sha256: str | None,
    legacy_record: bool = False,
) -> Listing:
    """The listing of `record`, the current record of the project at `root`, with `states` as its item states now
    (`item_states`) and `evidence_sha256` as the current digest of the version the gate decides on (None when none
    forms)."""
    binding = current_evidence_binding(root, record, legacy_record=legacy_record)
    found = unconfirmed_items(record, states, binding)
    items = _Items(root, record, legacy_record=legacy_record)
    listed = [items.listed(state, found.findings) for state in found.items]
    listed += [items.added(addition) for addition in states.additions]
    listed.sort(key=lambda item: (_ORDER[item.kind], item.id))
    return Listing(
        items=tuple(listed),
        migrated_decisions=found.migrated_decisions,
        evidence_blockers=found.evidence_blockers,
        incomplete_scope=states.incomplete_scope,
        evidence_sha256=evidence_sha256,
    )
