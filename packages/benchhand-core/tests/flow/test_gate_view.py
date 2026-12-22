# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Confirmation at the next human gate (spec 012, AP-7, plan B9; FR-034, FR-035, FR-038, FR-040, FR-056, FR-062,
FR-064, FR-065, FR-066, FR-069, FR-073).

The cases run the service the way the transition service reaches it: the listing is read from the record on disk
(`build_listing`), the view is the one `view_for_request` gives for the step a request resolves to, and the decision
comes from `decision_for_request` and goes through the write boundary. The synthetic record has one part and two
interfaces outside it, approved by DR-001 on v3; `build` seals v3's record snapshot, where a case needs a sealed
baseline. The digests are checked against canonical JSON written out here, not against `digest()` alone."""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.flow_schema import (
    ApprovalScope,
    ApprovedItem,
    ApprovedItemKind,
    GateTransition,
    GateView,
    GateViewItem,
    GateViewItemStatus,
    GateViewMigratedDecision,
    TransitionRequest,
)
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.decision_request import (
    RequestContext,
    decision_for_request,
    view_for_request,
)
from benchhand_core.flow.decision_writer import GateDecisionError
from benchhand_core.flow.gate_view import build_listing
from benchhand_core.flow.item_states import item_states
from benchhand_core.flow.listing import DIFF_CAP, Listing
from benchhand_core.flow.snapshot import Sealed, mismatched_paths, sealed_snapshot
from benchhand_core.flow.unconfirmed import current_unconfirmed_items
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record.model import Record
from record.evidence.conftest import build_legacy as build
from record.evidence.conftest import snapshot

from .test_approval_scope import INSERT, _approved, _record
from .test_decision_request import (
    APPROVAL,
    DAY,
    DIGEST,
    _policy,
    _provisional,
    _request,
    _tree,
    _with_edge,
    _write,
    _write_policy,
)
from .test_decision_request import hybrid as hybrid  # noqa: F401 - the fixture
from .test_item_states import INTERFACES, _edit_interface, _read
from .test_migration import prototype_migrated as prototype_migrated  # noqa: F401 - the fixture
from .test_unconfirmed import CONFIRMING_GATE, _approved_synthetic, _remove_interface

REQUIREMENTS = "design/requirements.yaml"
IF_002 = "7093eaa6946761ea3c10906bc8f4e8f46e3c7536e4d55869e70bed3887ba2552"
IF_002_EDITED = "ec38e714d88bb402d7c9c99718200069b8cd3ed794783f54a2c0f299b3f1a2ab"
IF_001 = "cdc63265f1e2ca01c7258f8699f1dca2ff7fe0a1cc489e7c6f416169a916d8c3"
IF_003 = "97094c64714f65f17d34f7124c6a356c19cb4096ee05c78303e7c0b54777c7f9"
PRT_0001 = "e9de052438a30e370e7ba699a73feb6abfc7d5c506b14a4fc00d05c42fc35c82"
NEW_INTERFACE = {
    "id": "IF-003",
    "type": "mounting",
    "from": "work_surface",
    "to": "lid",
    "description": "Closes.",
}


def _context(  # noqa: PLR0913 - the context of one request, each keyword its own input
    root: Path,
    flow: Flow,
    stage: Stage = Stage.specify,
    *,
    legacy: bool = True,
    record: Record | None = None,
    version: str = "v3",
) -> RequestContext:
    """The context the transition service builds for the record as it reads now and a request on `version`: its
    decisions, its scope, its listing and the items `version`'s sealed snapshot holds otherwise."""
    record = record or _read(root)
    scope = item_scope(root, record)
    listing = build_listing(
        root, record, item_states(record, scope), evidence_sha256=DIGEST, legacy_record=legacy
    )
    decisions = [d.front for d in record.decisions.values() if isinstance(d.front, GateDecision)]
    sealed = sealed_snapshot(root, record, version, legacy_record=legacy)
    mismatched = mismatched_paths(root, _dropped(sealed), record, scope) if isinstance(sealed, Sealed) else ()
    return RequestContext(
        flow,
        _policy(root, flow),
        stage,
        decisions,
        DIGEST,
        DAY,
        scope=scope,
        listing=listing,
        mismatched=mismatched,
    )


def _dropped(sealed: Sealed) -> Sealed:
    """`sealed` with the requirements of its requirements.yaml dropped in process, as `_read` drops them from the
    record: the synthetic record's requirements are none on both sides."""
    held = sealed.documents[REQUIREMENTS]
    return dataclasses.replace(
        sealed, documents={**sealed.documents, REQUIREMENTS: {**held, "requirements": []}}
    )


def _view(root: Path, flow: Flow, version: str = "v3", **kwargs: Any) -> GateView:
    context = _context(root, flow, version=version, **kwargs)
    return view_for_request(context, _request(to="concept", version=version))


def _approve(root: Path, flow: Flow, view: GateView, version: str = "v3") -> GateDecision:
    """The concept gate's approval on `version` of the record as it reads now, naming the digest of `view`, written
    through the write boundary and read back."""
    request = _request(to="concept", version=version, approval=APPROVAL, listing_sha256=view.listing_sha256)
    context = _context(root, flow, version=version)
    written = _write(root, decision_for_request(context, request), flow)
    assert isinstance(written.front, GateDecision)
    return written.front


def _items(view: GateView) -> list[tuple[str, str, str, str | None, str | None, str | None]]:
    """(kind, id, status, baseline decision, baseline fingerprint, fingerprint) of each item."""
    return [
        (
            item.kind.value,
            item.id,
            item.status.value,
            item.baseline.decision if item.baseline else None,
            item.baseline.fingerprint if item.baseline else None,
            item.fingerprint,
        )
        for item in view.items
    ]


@pytest.fixture
def approved(tmp_path: Path, hybrid: Flow) -> Path:
    """The synthetic record approved by DR-001 on v3, with v3's record snapshot sealed."""
    root = _approved_synthetic(tmp_path, hybrid)
    build(root, "v3")
    return root


def _unchecked(context: RequestContext) -> RequestContext:
    """`context` with no comparison against the version's sealed snapshot, as before the writer made one: a way to
    record an approval whose version never held its values."""
    return dataclasses.replace(context, mismatched=())


def _candidate(ident: str) -> dict[str, Any]:
    """A concept candidate with no preference scores."""
    return {
        "id": ident,
        "title": f"Arm {ident}",
        "architecture": "one arm",
        "parts": [
            {"PN": "LMP-0001", "material_profile": "petg", "route": [{"kind": "fdm", "capability": "h2d"}]}
        ],
        "evaluations": [{"requirement": "REQ-001", "outcome": "unknown", "method": "no data"}],
        "pros": ["cheap"],
        "cons": ["slow"],
        "tradeoffs": ["cost against time"],
    }


def _select(root: Path, *candidates: dict[str, Any]) -> None:
    """The record's concept selection, assessed, with `candidates`."""
    path = root / "design/manufacturing/selection.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(
        status="assessed",
        assessment={"input_sha256": "a" * 64, "method": "selection 1", "date": "2026-01-01"},
        candidates=list(candidates),
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _change_all(root: Path) -> None:
    """IF-002 edited, IF-001 removed and IF-003 added."""
    _edit_interface(root, "IF-002", "Grips the shaft harder.")
    _remove_interface(root, "IF-001")
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"].append(NEW_INTERFACE)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


# --- the listing (FR-034) ---------------------------------------------------------------------------------------


def test_the_gate_lists_each_changed_item_with_its_diff_against_the_sealed_approved_version_and_each_addition_and_removal(
    approved: Path, hybrid: Flow
) -> None:
    _change_all(approved)

    view = _view(approved, hybrid)

    assert _items(view) == [
        ("interface", "IF-001", "removed", "DR-001", IF_001, None),
        ("interface", "IF-002", "changed", "DR-001", IF_002, IF_002_EDITED),
        ("interface", "IF-003", "added", None, None, IF_003),
    ]
    removed, changed, added = view.items
    assert removed.baseline is not None and removed.baseline.version == "v3"
    assert changed.diff == (
        "--- v3 (approved)\n+++ now\n@@ -1,4 +1,4 @@\n {\n"
        '-  "description": "Grips.",\n'
        '+  "description": "Grips the shaft harder.",\n'
        '   "from": "work_surface",\n'
        '   "id": "IF-002",'
    )
    assert removed.diff == (
        "--- v3 (approved)\n+++ now\n@@ -1,7 +0,0 @@\n-{\n"
        '-  "description": "Sits.",\n'
        '-  "from": "work_surface",\n'
        '-  "id": "IF-001",\n'
        '-  "to": "shaft",\n'
        '-  "type": "mounting"\n'
        "-}"
    )
    assert added.diff == (
        "--- not approved\n+++ now\n@@ -0,0 +1,7 @@\n+{\n"
        '+  "description": "Closes.",\n'
        '+  "from": "work_surface",\n'
        '+  "id": "IF-003",\n'
        '+  "to": "lid",\n'
        '+  "type": "mounting"\n'
        "+}"
    )
    assert [item.truncated for item in view.items] == [False, False, False]


def test_an_item_whose_approved_version_is_not_sealed_shows_its_fingerprints_only_and_says_why(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)  # v3 is approved, and no snapshot of it is sealed
    _edit_interface(root, "IF-002", "Grips the shaft harder.")

    unsealed = _view(root, hybrid)
    unread = _view(root, hybrid, legacy=False)

    (changed,) = unsealed.items
    assert changed.diff == (
        "No values to compare: v3 is no sealed version whose manifest reads, so it holds no sealed record "
        f"snapshot. Baseline fingerprint {IF_002}; current fingerprint {IF_002_EDITED}."
    )
    (also,) = unread.items
    assert also.diff == changed.diff
    assert (changed.status, changed.fingerprint) == (GateViewItemStatus.changed, IF_002_EDITED)


@pytest.mark.parametrize("how", ["unsealed", "tampered"])
def test_a_snapshot_whose_seal_does_not_check_shows_fingerprints_only_and_says_why(
    tmp_path: Path, hybrid: Flow, how: str
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    if how == "unsealed":
        snapshot(root / "design", root / "hw", "v3")  # copied as a build copies it, and never sealed
        why = "v3 is no sealed version whose manifest reads, so it holds no sealed record snapshot"
    else:
        build(root, "v3")
        sealed = root / "hw/versions/v3/record/interfaces.yaml"
        sealed.write_text(
            sealed.read_text(encoding="utf-8").replace("Sits.", "Sits loosely."), encoding="utf-8"
        )
        why = (
            "the seal of v3 doesn't check, so its record snapshot isn't used: "
            "hw/versions/v3/record/interfaces.yaml changed after it was sealed"
        )
    _edit_interface(root, "IF-002", "Grips the shaft harder.")

    (item,) = _view(root, hybrid).items

    assert item.diff == (
        f"No values to compare: {why}. Baseline fingerprint {IF_002}; current fingerprint {IF_002_EDITED}."
    )


def test_a_candidate_with_no_scores_added_or_removed_shows_its_null_scores_against_nothing(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _select(lamp_arm, _candidate("printed"))
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))
    build(lamp_arm, "v3")
    _select(lamp_arm, _candidate("milled"))  # printed, and its null scores, gone; milled, with none, added

    view = _view(lamp_arm, hybrid, record=_record(lamp_arm))

    scores = {i.id: (i.status.value, i.diff) for i in view.items if i.kind is ApprovedItemKind.scores}
    assert scores == {
        "milled": ("added", "--- not approved\n+++ now\n@@ -0,0 +1 @@\n+null"),
        "printed": ("removed", "--- v3 (approved)\n+++ now\n@@ -1 +0,0 @@\n-null"),
    }


def test_a_diff_is_cut_at_a_constant_cap_and_says_so(approved: Path, hybrid: Flow) -> None:
    _edit_interface(approved, "IF-002", "Long. " * 2000)

    (item,) = _view(approved, hybrid).items

    assert (len(item.diff), item.truncated, DIFF_CAP) == (4000, True, 4000)
    assert item.diff.startswith("--- v3 (approved)\n+++ now\n@@ -1,4 +1,4 @@\n")


def test_an_item_that_does_not_read_is_listed_unreadable_with_its_file_and_no_fingerprint(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))
    shutil.move(lamp_arm / INSERT, lamp_arm.parent / "kept.md")

    view = _view(lamp_arm, hybrid, record=_record(lamp_arm))

    assert [(i.kind.value, i.id, i.status.value, i.fingerprint, i.truncated) for i in view.items] == [
        ("joint", "J-009", "unreadable", None, False),
        ("part", "LMP-0010", "unreadable", None, False),
    ]
    assert {item.diff for item in view.items} == {
        f"The item can't be fingerprinted: the file that doesn't read is {INSERT}."
    }
    assert all(item.baseline is not None and item.baseline.decision == "DR-011" for item in view.items)


def test_a_never_approved_item_that_does_not_read_is_in_incomplete_scope_and_refuses_the_approval(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _approved(lamp_arm, hybrid, ItemScope(()))
    seen = _view(lamp_arm, hybrid, record=_record(lamp_arm))  # the view before the file went
    (lamp_arm / INSERT).unlink()
    record = _record(lamp_arm)
    view = _view(lamp_arm, hybrid, record=record)

    assert [(e.kind.value, e.id, e.path) for e in view.incomplete_scope] == [
        ("joint", "J-009", INSERT),
        ("part", "LMP-0010", INSERT),
    ]
    # The request names the view from before, now stale: the scope is judged first, so it is refused as
    # incomplete, not as stale.
    assert seen.listing_sha256 != view.listing_sha256
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)
    with pytest.raises(GateDecisionError) as refusal:
        decision_for_request(_context(lamp_arm, hybrid, record=record), request)
    assert refusal.value.finding.code == "approval.scope_incomplete"


def test_the_view_lists_an_evidence_blocker_by_the_decision_and_its_stored_digest(
    approved: Path, hybrid: Flow
) -> None:
    view = _view(approved, hybrid)

    assert [(b.decision, b.evidence_sha256) for b in view.evidence_blockers] == [("DR-001", DIGEST)]
    assert view.items == []


# --- approving the gate (FR-035, FR-056, FR-064, FR-066) --------------------------------------------------------


def test_approving_the_gate_reapproves_the_changed_items_naming_their_baseline_and_confirms_each_removal(
    approved: Path, hybrid: Flow
) -> None:
    _change_all(approved)
    build(approved, "v4")

    front = _approve(approved, hybrid, _view(approved, hybrid, "v4"), "v4")

    assert front.id == "DR-002"
    assert front.scope is not None
    assert [(i.kind.value, i.id, i.fingerprint, i.reapproves) for i in front.scope.items] == [
        ("interface", "IF-002", IF_002_EDITED, "DR-001"),
        ("interface", "IF-003", IF_003, None),
        ("part", "PRT-0001", PRT_0001, None),
    ]
    assert [(r.kind.value, r.id) for r in front.removes or ()] == [("interface", "IF-001")]
    assert front.confirms is None
    after = current_unconfirmed_items(approved, _read(approved))
    assert after.items == ()


def test_an_approval_on_a_version_that_does_not_hold_its_values_is_refused_and_a_revert_diffs_against_the_approved_value(
    approved: Path, hybrid: Flow
) -> None:
    _edit_interface(approved, "IF-002", "Grips the shaft harder.")
    on_v3 = _request(
        to="concept", version="v3", approval=APPROVAL, listing_sha256=_view(approved, hybrid).listing_sha256
    )

    refusal = _refusal(_context(approved, hybrid), on_v3, approved)  # v3 was sealed before the edit

    assert (refusal.finding.code, refusal.finding.pointer) == ("approval.scope_version_mismatch", "/version")
    assert [(f.code, f.path) for f in refusal.related] == [
        ("approval.scope_version_mismatch", "design/interfaces.yaml")
    ]
    build(approved, "v4")
    second = _approve(approved, hybrid, _view(approved, hybrid, "v4"), "v4")
    assert (second.id, second.version) == ("DR-002", "v4")
    _edit_interface(approved, "IF-002", "Grips.")  # back to its value in v3

    (item,) = _view(approved, hybrid, "v4").items

    assert _items(_view(approved, hybrid, "v4")) == [
        ("interface", "IF-002", "changed", "DR-002", IF_002_EDITED, IF_002)
    ]
    assert item.baseline is not None and item.baseline.version == "v4"
    assert item.diff == (
        "--- v4 (approved)\n+++ now\n@@ -1,4 +1,4 @@\n {\n"
        '-  "description": "Grips the shaft harder.",\n'
        '+  "description": "Grips.",\n'
        '   "from": "work_surface",\n'
        '   "id": "IF-002",'
    )


def test_an_approval_on_a_version_built_from_another_model_source_is_refused_though_no_evidence_cites_it(
    approved: Path, hybrid: Flow
) -> None:
    model = approved / "design/parts/PRT-0001/model.py"
    model.write_text("# the part as built\n", encoding="utf-8")
    build(approved, "v4")
    assert _context(approved, hybrid, version="v4").mismatched == ()  # v4 holds this model source
    model.write_text("# the part edited after the build\n", encoding="utf-8")  # no evidence cites it
    fresh = _view(approved, hybrid, "v4")
    request = _request(to="concept", version="v4", approval=APPROVAL, listing_sha256=fresh.listing_sha256)

    refusal = _refusal(_context(approved, hybrid, version="v4"), request, approved)

    assert (refusal.finding.code, refusal.finding.pointer) == ("approval.scope_version_mismatch", "/version")
    assert [(f.code, f.path) for f in refusal.related] == [
        ("approval.scope_version_mismatch", "design/parts/PRT-0001/model.py")
    ]
    build(approved, "v5")
    second = _approve(approved, hybrid, _view(approved, hybrid, "v5"), "v5")
    assert (second.id, second.version) == ("DR-002", "v5")


def test_a_baseline_whose_version_never_held_its_values_shows_fingerprints_only_and_says_why(
    approved: Path, hybrid: Flow
) -> None:
    _edit_interface(approved, "IF-002", "Grips the shaft harder.")
    seen = _view(approved, hybrid)
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)
    _write(approved, decision_for_request(_unchecked(_context(approved, hybrid)), request), hybrid)  # DR-002
    _edit_interface(approved, "IF-002", "Grips.")  # back to its value in v3

    (item,) = _view(approved, hybrid).items

    assert _items(_view(approved, hybrid)) == [
        ("interface", "IF-002", "changed", "DR-002", IF_002_EDITED, IF_002)
    ]
    assert item.diff == (
        f"No values to compare: the sealed record snapshot of v3 fingerprints the item as {IF_002}, not as its "
        "baseline, so it doesn't hold the approved values, or a file the item relies on differs there. "
        f"Baseline fingerprint {IF_002_EDITED}; current fingerprint {IF_002}."
    )


def test_a_gate_step_with_unconfirmed_entries_is_not_refused_for_them(approved: Path, hybrid: Flow) -> None:
    _change_all(approved)
    build(approved, "v4")
    assert current_unconfirmed_items(approved, _read(approved)).items != ()

    front = _approve(approved, hybrid, _view(approved, hybrid, "v4"), "v4")

    assert front.status.value == "approved"


def test_a_decision_through_channel_auto_confirms_nothing_and_every_entry_stays_listed(
    approved: Path, hybrid: Flow
) -> None:
    _change_all(approved)
    build(approved, "v4")  # an auto approval, too, needs a version that holds the values it records (FR-066)
    context = _context(approved, hybrid, Stage.detail, version="v4")

    auto = _write(approved, decision_for_request(context, _request(to="bom", version="v4")), hybrid)

    assert isinstance(auto.front, GateDecision) and auto.front.approval is not None
    assert auto.front.approval.channel.value == "auto"
    assert (auto.front.removes, auto.front.confirms) == (None, None)
    assert auto.front.scope is not None and all(i.reapproves is None for i in auto.front.scope.items)
    listed = current_unconfirmed_items(approved, _read(approved)).items
    assert [(s.id, s.status.value, s.decision) for s in listed] == [
        ("IF-001", "removed", "DR-001"),
        ("IF-002", "changed_since_approval", "DR-001"),
    ]


def test_a_decision_through_channel_auto_on_a_version_that_does_not_hold_its_values_is_refused(
    approved: Path, hybrid: Flow
) -> None:
    """An auto approval records a scope as a person's does, so the version must hold it (FR-066)."""
    _change_all(approved)

    refusal = _refusal(_context(approved, hybrid, Stage.detail), _request(to="bom", version="v3"), approved)

    assert (refusal.finding.code, refusal.finding.pointer) == ("approval.scope_version_mismatch", "/version")
    assert [(f.code, f.path) for f in refusal.findings()[1:]] == [
        ("approval.scope_version_mismatch", "design/interfaces.yaml")
    ]


def test_one_card_with_items_from_two_baseline_decisions_records_both(approved: Path, hybrid: Flow) -> None:
    held = (approved / INTERFACES).read_text(encoding="utf-8")
    _remove_interface(approved, "IF-001")
    build(approved, "v4")  # the version the second approval decides on holds the removal
    second = _approve(
        approved, hybrid, _view(approved, hybrid, "v4"), "v4"
    )  # DR-002 lists IF-002 and the part, not IF-001
    assert (second.id, [r.id for r in second.removes or ()]) == ("DR-002", ["IF-001"])
    (approved / INTERFACES).write_text(held, encoding="utf-8")
    _edit_interface(
        approved, "IF-001", "Sits firmly."
    )  # IF-001 is back, changed: its baseline is still DR-001
    _edit_interface(approved, "IF-002", "Grips the shaft harder.")  # IF-002's baseline is DR-002
    build(approved, "v5")  # the version the third approval decides on holds both edits

    view = _view(approved, hybrid, "v5")
    third = _approve(approved, hybrid, view, "v5")

    assert [(i.id, i.status.value, i.baseline.decision if i.baseline else None) for i in view.items] == [
        ("IF-001", "changed", "DR-001"),
        ("IF-002", "changed", "DR-002"),
    ]
    assert third.scope is not None
    assert [(i.id, i.reapproves) for i in third.scope.items] == [
        ("IF-001", "DR-001"),
        ("IF-002", "DR-002"),
        ("PRT-0001", None),
    ]


def test_approving_the_gate_confirms_every_migrated_decision_it_listed(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    root = prototype_migrated
    _write_policy(root, {"policy_version": 1})
    record = _record(root)
    states = item_states(record, ItemScope(()))
    listing = build_listing(root, record, states, evidence_sha256=DIGEST, legacy_record=True)
    context = RequestContext(
        hybrid, _policy(root, hybrid), Stage.specify, [], DIGEST, DAY, scope=ItemScope(()), listing=listing
    )
    view = view_for_request(context, _request(to="concept", version="v3"))

    front = _write(
        root,
        decision_for_request(
            context,
            _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=view.listing_sha256),
        ),
        hybrid,
    ).front

    # DR-022, a proposed prototype gate, is no approval, and an ordinary design decision has no trace (FR-040).
    assert [(m.id, m.migrated_gate.from_.value) for m in view.migrated_decisions] == [
        ("DR-011", "intent"),
        ("DR-024", "layout"),
        ("DR-037", "parts"),
    ]
    assert isinstance(front, GateDecision) and front.confirms == ["DR-011", "DR-024", "DR-037"]
    assert current_unconfirmed_items(root, _record(root)).migrated_decisions == ()


# --- the listing digest (FR-065, FR-073) ------------------------------------------------------------------------


def _refusal(context: RequestContext, request: TransitionRequest, root: Path) -> GateDecisionError:
    before = _tree(root)
    with pytest.raises(GateDecisionError) as refusal:
        decision_for_request(context, request)
    assert _tree(root) == before  # nothing was written
    return refusal.value


def _mutate(root: Path, how: str) -> None:
    if how == "edit":
        _edit_interface(root, "IF-002", "Grips the shaft harder.")
    else:
        _remove_interface(root, "IF-002")


@pytest.mark.parametrize("how", ["edit", "removal"])
def test_an_edit_or_a_removal_after_the_view_is_refused_as_stale_with_the_fresh_view_and_a_replay(
    approved: Path, hybrid: Flow, how: str
) -> None:
    seen = _view(approved, hybrid)
    assert seen.items == []
    _mutate(approved, how)
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)

    refusal = _refusal(_context(approved, hybrid), request, approved)

    assert (refusal.finding.code, refusal.finding.pointer) == ("approval.view_stale", "/listing_sha256")
    fresh = refusal.gate_view
    assert fresh is not None and fresh.listing_sha256 != seen.listing_sha256
    assert [(i.id, i.status.value) for i in fresh.items] == [
        ("IF-002", "changed" if how == "edit" else "removed")
    ]
    (replay,) = refusal.next_actions
    assert (replay.tool, replay.needs_user) == ("flow.transition", True)
    arguments = replay.arguments or {}
    assert arguments == {"to": "concept", "version": "v3", "listing_sha256": fresh.listing_sha256}
    again = TransitionRequest.model_validate({**arguments, "approval": APPROVAL})
    # v3 holds neither the edit nor the removal, so the replay is refused until a version that holds it is built
    mismatch = _refusal(_context(approved, hybrid), again, approved)
    assert [(f.code, f.path) for f in mismatch.related] == [
        ("approval.scope_version_mismatch", "design/interfaces.yaml")
    ]


def test_the_first_scoped_approval_lists_every_item_it_records_and_an_edit_of_uncited_text_makes_it_stale(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, {"policy_version": 1})
    record = _record(lamp_arm)
    seen = _view(lamp_arm, hybrid, record=record)
    assert [(i.kind, i.id, i.status, i.baseline, i.fingerprint) for i in seen.items] == [
        (item.kind, item.id, GateViewItemStatus.added, None, item.fingerprint)
        for item in item_scope(lamp_arm, record).items
    ]
    path = lamp_arm / "design/requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    ident = data["requirements"][0]["id"]
    data["requirements"][0]["text"] = "A text edited after the view"  # cited by no evidence
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)

    refusal = _refusal(_context(lamp_arm, hybrid, record=_record(lamp_arm)), request, lamp_arm)

    assert refusal.finding.code == "approval.view_stale"
    fresh = refusal.gate_view
    assert fresh is not None and fresh.listing_sha256 != seen.listing_sha256
    (edited,) = [i for i in fresh.items if (i.kind, i.id) == (ApprovedItemKind.requirement, ident)]
    assert edited.status is GateViewItemStatus.added
    assert '"text": "A text edited after the view"' in edited.diff


def test_a_request_without_the_digest_is_refused_as_stale_and_carries_the_fresh_view(
    approved: Path, hybrid: Flow
) -> None:
    seen = _view(approved, hybrid)

    refusal = _refusal(
        _context(approved, hybrid), _request(to="concept", version="v3", approval=APPROVAL), approved
    )

    assert refusal.finding.code == "approval.view_stale"
    assert refusal.gate_view == seen
    assert (refusal.next_actions[0].arguments or {})["listing_sha256"] == seen.listing_sha256


def test_a_request_for_another_edge_through_the_same_gate_is_refused_as_stale(
    approved: Path, hybrid: Flow
) -> None:
    flow = _with_edge(hybrid, {"from": "specify", "to": "intent", "gate": "brief"})
    context = _context(approved, flow)
    concept = view_for_request(context, _request(to="concept", version="v3"))
    intent = view_for_request(context, _request(to="intent", version="v3"))

    refusal = _refusal(
        context,
        _request(to="intent", version="v3", approval=APPROVAL, listing_sha256=concept.listing_sha256),
        approved,
    )

    assert (concept.gate, intent.gate) == ("brief", "brief")
    assert [(v.transition.from_.value, v.transition.to.value) for v in (concept, intent) if v.transition] == [
        ("specify", "concept"),
        ("specify", "intent"),
    ]
    assert refusal.finding.code == "approval.view_stale" and refusal.gate_view == intent
    assert intent.listing_sha256 != concept.listing_sha256


def test_a_baseline_that_changed_while_the_current_fingerprint_stayed_the_same_is_refused_as_stale(
    approved: Path, hybrid: Flow
) -> None:
    _edit_interface(approved, "IF-002", "Grips the shaft harder.")
    seen = _view(approved, hybrid)
    other = ApprovedItem(kind=ApprovedItemKind.interface, id="IF-002", fingerprint="ab" * 32)
    made = decision_for_request(
        _unchecked(_context(approved, hybrid)),  # a decision made up, not on a version
        _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256),
    )
    front = made.front.model_copy(update={"scope": ApprovalScope(items=[other])})
    _write(
        approved, dataclasses.replace(made, front=front), hybrid
    )  # DR-002, another approval, lists IF-002 at "ab.."

    now = _view(approved, hybrid)

    (before,), (after,) = seen.items, now.items
    assert (before.fingerprint, before.baseline.decision if before.baseline else None) == (
        IF_002_EDITED,
        "DR-001",
    )
    assert (after.fingerprint, after.baseline.decision if after.baseline else None) == (
        IF_002_EDITED,
        "DR-002",
    )
    assert now.listing_sha256 != seen.listing_sha256
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)
    assert _refusal(_context(approved, hybrid), request, approved).finding.code == "approval.view_stale"


def test_an_added_item_hashes_with_no_baseline_and_the_digest_is_the_sha256_of_the_canonical_json() -> None:
    added = GateViewItem(
        kind=ApprovedItemKind.interface,
        id="IF-003",
        status=GateViewItemStatus.added,
        fingerprint="cd" * 32,
        diff="+ new",
        truncated=False,
    )
    view = Listing(items=(added,), evidence_sha256="ab" * 32).view(
        "brief", GateTransition.model_validate({"from": "specify", "to": "concept"}), "v3"
    )

    canonical = (
        '{"evidence_blockers":[],"evidence_sha256":"' + "ab" * 32 + '","gate":"brief","incomplete_scope":[],'
        '"items":[{"diff":"+ new","fingerprint":"' + "cd" * 32 + '","id":"IF-003","kind":"interface",'
        '"status":"added","truncated":false}],"migrated_decisions":[],'
        '"transition":{"from":"specify","to":"concept"},"version":"v3"}'
    )
    assert view.items[0].baseline is None and "baseline" not in canonical
    assert view.listing_sha256 == hashlib.sha256(canonical.encode()).hexdigest()


def test_a_change_to_the_migrated_decisions_list_alone_changes_the_digest() -> None:
    migrated = GateViewMigratedDecision(
        id="DR-011", migrated_gate=GateTransition.model_validate({"from": "intent", "to": "specify"})
    )
    transition = GateTransition.model_validate({"from": "specify", "to": "concept"})

    without = Listing().view("brief", transition, "v3")
    listed = Listing(migrated_decisions=(migrated,)).view("brief", transition, "v3")

    canonical = (
        '{"evidence_blockers":[],"gate":"brief","incomplete_scope":[],"items":[],"migrated_decisions":'
        '[{"id":"DR-011","migrated_gate":{"from":"intent","to":"specify"}}],'
        '"transition":{"from":"specify","to":"concept"},"version":"v3"}'
    )
    assert listed.listing_sha256 == hashlib.sha256(canonical.encode()).hexdigest()
    assert without.listing_sha256 != listed.listing_sha256


def test_a_migrated_decision_confirmed_after_the_view_makes_the_request_stale(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    root = prototype_migrated
    _write_policy(root, {"policy_version": 1})

    def context() -> RequestContext:
        record = _record(root)
        listing = build_listing(
            root, record, item_states(record, ItemScope(())), evidence_sha256=DIGEST, legacy_record=True
        )
        return RequestContext(
            hybrid,
            _policy(root, hybrid),
            Stage.specify,
            [],
            DIGEST,
            DAY,
            scope=ItemScope(()),
            listing=listing,
        )

    seen = view_for_request(context(), _request(to="concept", version="v3"))
    (root / "design/decisions/DR-099-gate-that-confirms.md").write_text(CONFIRMING_GATE, encoding="utf-8")
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)

    refusal = _refusal(context(), request, root)

    assert refusal.finding.code == "approval.view_stale"
    assert refusal.gate_view is not None
    assert [m.id for m in refusal.gate_view.migrated_decisions] == ["DR-011", "DR-037"]


def test_a_migrated_decision_newly_listed_after_the_view_makes_the_request_stale(
    prototype_migrated: Path, hybrid: Flow
) -> None:
    root = prototype_migrated
    _write_policy(root, {"policy_version": 1})
    confirming = root / "design/decisions/DR-099-gate-that-confirms.md"
    confirming.write_text(
        CONFIRMING_GATE, encoding="utf-8"
    )  # DR-024 is confirmed when the user sees the view

    def context() -> RequestContext:
        record = _record(root)
        listing = build_listing(
            root, record, item_states(record, ItemScope(())), evidence_sha256=DIGEST, legacy_record=True
        )
        return RequestContext(
            hybrid,
            _policy(root, hybrid),
            Stage.specify,
            [],
            DIGEST,
            DAY,
            scope=ItemScope(()),
            listing=listing,
        )

    seen = view_for_request(context(), _request(to="concept", version="v3"))
    assert [m.id for m in seen.migrated_decisions] == ["DR-011", "DR-037"]
    confirming.unlink()  # DR-024 is unconfirmed again
    request = _request(to="concept", version="v3", approval=APPROVAL, listing_sha256=seen.listing_sha256)

    refusal = _refusal(context(), request, root)

    assert refusal.finding.code == "approval.view_stale"
    assert refusal.gate_view is not None
    assert [m.id for m in refusal.gate_view.migrated_decisions] == ["DR-011", "DR-024", "DR-037"]


# --- which gate and transition the view is for (FR-062) ---------------------------------------------------------


def test_after_the_provisional_step_moved_the_stage_the_view_is_of_layout_freeze_and_its_transition(
    approved: Path, hybrid: Flow
) -> None:
    context = _context(approved, hybrid, Stage.parts)
    context = dataclasses.replace(context, decisions=[_provisional(12, "layout_freeze", ("layout", "parts"))])

    view = view_for_request(context, _request(to="parts", version="v3"))

    assert view.gate == "layout_freeze"
    assert view.transition is not None
    assert (view.transition.from_.value, view.transition.to.value) == ("layout", "parts")


def test_the_release_action_without_a_digest_is_refused_with_the_fresh_view_and_its_replay_passes(
    approved: Path, hybrid: Flow
) -> None:
    marker = {"gate": "release", "status": "approved"}
    action = {"to": "release", "version": "v3", "decision": marker, "approval": APPROVAL}
    context = _context(approved, hybrid, Stage.release)
    assert TransitionRequest.model_validate(action).listing_sha256 is None

    refusal = _refusal(context, TransitionRequest.model_validate(action), approved)

    fresh = refusal.gate_view
    assert refusal.finding.code == "approval.view_stale"
    assert fresh is not None and (fresh.gate, fresh.transition, fresh.version) == ("release", None, "v3")
    (replay,) = refusal.next_actions
    arguments = replay.arguments or {}
    assert arguments == {
        "to": "release",
        "version": "v3",
        "decision": marker,
        "listing_sha256": fresh.listing_sha256,
    }
    made = decision_for_request(
        context, TransitionRequest.model_validate({**arguments, "approval": APPROVAL})
    )
    assert isinstance(made.front, GateDecision)
    assert (made.front.gate, made.front.stage.value, made.front.transition) == ("release", "release", None)
