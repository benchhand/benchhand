# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The listing of the next human gate, read from the record (spec 012, AP-7, plan B9; FR-034, FR-064, FR-065,
FR-066, FR-069; research R5, A-5).

`build_listing` gives the `Listing` (`flow.listing`) of a record: each unconfirmed entry of the unconfirmed-items
service (`flow.unconfirmed`), and the additions and incomplete items of the item states, each item with its diff:

- a `changed` item: its values in the sealed record snapshot of its baseline decision's version
  (`snapshot.sealed_snapshot`) against its values now, as a unified diff of each item's values as sorted JSON. A
  change that moved the fingerprint through a file the item relies on and not through the record's values says so;
- a `removed` item: the baseline values against nothing;
- an `added` item, one no effective approval lists: nothing against its values now, and no baseline. Before the
  first scoped approval every item the record holds is one, so the first approval's view lists and hashes every
  item its scope records;
- an `unreadable` item: the file that doesn't read, from the finding that names it.

An item a version doesn't hold is nothing, never JSON null: a value that is null, as a candidate's absent scores
are, is the line `null`. An item whose baseline version has no sealed snapshot that reads and whose seal checks,
or whose snapshot fingerprints the item otherwise than its baseline decision recorded, shows its fingerprints
only, and the diff says why (FR-034, research R5). A diff is cut at `DIFF_CAP` characters, with `truncated` set.

The module reads the sealed snapshots of the project at `root` and writes nothing.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass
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
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.flow.evidence_binding import current_evidence_binding
from benchhand_core.flow.item_states import Baseline, ItemStates, baselines
from benchhand_core.flow.listing import DIFF_CAP, Listing
from benchhand_core.flow.snapshot import ABSENT, Sealed, record_values, sealed_snapshot
from benchhand_core.flow.unconfirmed import unconfirmed_items
from benchhand_core.record.model import Record

__all__ = ["build_listing", "record_values"]

Key = tuple[ApprovedItemKind, str]

_STATUS = {
    ApprovedItemStatus.changed_since_approval: GateViewItemStatus.changed,
    ApprovedItemStatus.removed: GateViewItemStatus.removed,
    ApprovedItemStatus.unreadable: GateViewItemStatus.unreadable,
}
_ORDER = {kind: index for index, kind in enumerate(ApprovedItemKind)}
_SAME = "the record's values are the same in both versions; the fingerprint moved through a file the item relies on"
_ABSENT = ABSENT


class _Snapshots:
    """The sealed record snapshot of each baseline version (`snapshot.sealed_snapshot`), read once each: the
    snapshot, or the reason the version holds none."""

    def __init__(self, root: Path, record: Record, *, legacy_record: bool) -> None:
        self._root, self._record, self._legacy = root, record, legacy_record
        self._found: dict[str, Sealed | str] = {}

    def of(self, version: str) -> Sealed | str:
        if version not in self._found:
            self._found[version] = sealed_snapshot(
                self._root, self._record, version, legacy_record=self._legacy
            )
        return self._found[version]


def _text(value: Any) -> list[str]:
    """The lines of `value` as sorted, indented JSON; none for an item the version doesn't hold (`_ABSENT`). A
    value that is JSON null, as a candidate's absent scores are, is the line `null`."""
    if value is _ABSENT:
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


@dataclass(frozen=True)
class _Why:
    """Why an item's diff shows fingerprints only: there are no approved values to compare."""

    reason: str


def _disagrees(version: str, sealed: str | None) -> str:
    if sealed is None:
        return f"the sealed record snapshot of {version} holds no fingerprint of the item, so not its approved values"
    return (
        f"the sealed record snapshot of {version} fingerprints the item as {sealed}, not as its baseline, so it "
        "doesn't hold the approved values, or a file the item relies on differs there"
    )


def _approved_values(before: Sealed | str, key: Key, baseline: GateViewBaseline) -> Any:
    """The values `before` holds for the item at `key`, when they are the ones its baseline approved; else why
    there are none to compare: the version has no snapshot that checks, or its fingerprint of the item isn't the
    baseline's (an approval that recorded values its version never held)."""
    if isinstance(before, str):
        return _Why(before)
    sealed = before.fingerprints.get(key)
    if sealed != baseline.fingerprint:
        return _Why(_disagrees(baseline.version, sealed))
    return before.values.get(key, _ABSENT)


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

    def baseline(self, key: Key) -> GateViewBaseline | _Why:
        """The item's baseline as the view shows it; or, for an approval that names no version (a decision update
        can drop it), why there is none to show and no approved values to compare. The item stays listed, so the
        freeze check still holds it unconfirmed."""
        found = self.base[key]
        version = self.versions.get(found.decision)
        if version is None:
            return _Why(f"the approval {found.decision} names no version, so no snapshot holds its values")
        return GateViewBaseline(decision=found.decision, version=version, fingerprint=found.fingerprint)

    def listed(self, state: ApprovedItemState, findings: tuple[Finding, ...]) -> GateViewItem:
        key = (state.kind, state.id)
        status = _STATUS[state.status]
        baseline = self.baseline(key)
        shown = None if isinstance(baseline, _Why) else baseline
        if status is GateViewItemStatus.unreadable:
            return _item(key, status, _unreadable_path(key, findings), shown, None)
        if isinstance(baseline, _Why):
            diff = _fingerprints_only(baseline.reason, self.base[key].fingerprint, state.fingerprint)
            return _item(key, status, diff, None, state.fingerprint)
        before = _approved_values(self.snapshots.of(baseline.version), key, baseline)
        if isinstance(before, _Why):
            diff = _fingerprints_only(before.reason, baseline.fingerprint, state.fingerprint)
        else:
            after = _ABSENT if status is GateViewItemStatus.removed else self.now.get(key, _ABSENT)
            diff = _unified(before, after, f"{baseline.version} (approved)")
        return _item(key, status, diff, baseline, state.fingerprint)

    def added(self, addition: ApprovedItem) -> GateViewItem:
        key = (addition.kind, addition.id)
        diff = _unified(_ABSENT, self.now.get(key, _ABSENT), "not approved")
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
