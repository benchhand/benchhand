# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The freeze refusal, after the entries the freeze decision confirms (spec 012, AP-7, plan B9; FR-036, FR-056,
FR-061, FR-064, FR-065, SC-006).

The cases run `transition` on a copy of the reference lamp-arm record. The baseline is taken at analysis, as FR-061
asks. The prototype's analysis gate is a staged one, whose steps `transition` doesn't take yet (STUB(bhn-glzn)), so
the flow of these cases is the prototype's with the smallest change that reaches it: the analysis gate is a single
human gate that requires only the approval, every gate but analysis and the design freeze is off its edge, and the
freeze gate's requirements are reduced to the approval (`test_evidence_binding`). DR-011 approves the analysis gate
with 45 items on v1, and the stage moves to critique. The stage is then put at design_freeze by hand, so no human
gate stands between the two. Before the freeze: the last interface IF-005 is deleted, a byte of the lamp holder's
insert file is flipped (so the part LMP-0010, the joint J-009 and the interfaces IF-001 and IF-003 that rely on it
change, and the evidence digest with them), and a migrated gate approval DR-050 is added. v2 is built from that
record, and the freeze decides on it. The freeze step lists the changed items, the removal, the migrated decision and
the evidence blocker, and its decision DR-051 confirms each of them."""

from __future__ import annotations

import copy
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import GateViewItemStatus
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.freeze_check import check_freeze
from benchhand_core.flow.gate_view import build_listing
from benchhand_core.flow.item_states import item_states
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.transition import TransitionState, transition
from benchhand_core.record import store
from benchhand_core.record.evidence.reader import version_digest
from record.evidence.conftest import build as seal_version
from record.evidence.conftest import build_legacy as build

from .conftest import PROTOTYPE_FLOW, copy_lamp_arm, parse_each_text_once_cached
from .test_approval_scope import INSERT, _record
from .test_evidence_binding import FREEZE_REQUIRES, GATED_EDGES, _add_source, _flip_a_byte
from .test_transition import (
    _approval_request,
    _approve,
    _at,
    _decision,
    _derived_checks,
    _edited_flow,
    _project,
    _stage_of,
    _state,
)

INTERFACES = "design/interfaces.yaml"
MIGRATED = """---
id: DR-050
kind: design
title: A prototype gate approval
date: 2026-12-01
status: accepted
migrated_gate: {from: layout, to: parts}
---

# A prototype gate approval
"""
CHANGED = [
    "interface:IF-001",
    "interface:IF-003",
    "joint:J-009",
    "part:LMP-0010",
]
BASELINE_FREEZE = "DR-011"
ANALYSIS_EDGE = ("to: critique, gate: analysis}", "to: critique}")
FREEZE_EDGE = ("to: release, gate: design_freeze}", "to: release}")
ANALYSIS_HUMAN = """  - id: analysis
    stage: analysis
    kind: single-human
    requires:
      human:
        - answer.approved

"""


def _delete_interface(root: Path, ident: str) -> None:
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"] = [item for item in data["interfaces"] if item["id"] != ident]
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _analysis_gate(folder: Path) -> tuple[str, str]:
    """The edit that makes the prototype's staged analysis gate a single human gate that requires the approval."""
    source = (folder / "flow.yaml").read_text(encoding="utf-8")
    start = source.index("  - id: analysis\n")
    return source[start : source.index("edges:\n", start)], ANALYSIS_HUMAN


def _freeze_flow(folder: Path, *edits: tuple[str, str]) -> LoadedFlow:
    """The prototype flow whose live gates are analysis, as a single human gate, and the design freeze, which
    requires only the approval; `edits` change it further."""
    ungated = [edit for edit in GATED_EDGES if edit != ANALYSIS_EDGE]
    reduced = (FREEZE_REQUIRES, "        - answer.approved\n")
    return _edited_flow(folder, _analysis_gate(folder), *ungated, reduced, *edits)


def _approved_at_analysis(root: Path, flow: LoadedFlow) -> None:
    """The analysis gate's approval DR-011 on v1 built, then the stage put at design_freeze by hand, as a person
    could: no human gate stands between the two."""
    _at(root, "analysis")
    build(root)
    result = _approve(_state(root, flow), version="v1", request=_approval_request())
    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, BASELINE_FREEZE)
    front = _decision(root, BASELINE_FREEZE)
    assert front.gate == "analysis" and front.scope is not None and len(front.scope.items) == 45
    assert _stage_of(root) == "critique"
    product = root / "design/product.yaml"
    text = product.read_text(encoding="utf-8")
    product.write_text(text.replace("stage: critique", "stage: design_freeze", 1), encoding="utf-8")


@pytest.fixture(scope="module")
def freeze_record(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, LoadedFlow]:
    """The lamp-arm record at the design freeze: approved at analysis by DR-011, then a removal, four changed items,
    a migrated decision and an evidence change, with v2 built from it and sealed under `.benchhand/sealed/`, the one
    place spec 003's freeze precondition finds a version: a prototype folder under `hw/versions/` isn't sealed.

    Building it takes seconds, so it is built once for the module, and each test copies it."""
    base = tmp_path_factory.mktemp("freeze")
    folder = base / "flow"
    shutil.copytree(PROTOTYPE_FLOW, folder)
    flow = _freeze_flow(folder)
    root = copy_lamp_arm(base, tmp_path_factory)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "parse_yaml", parse_each_text_once_cached)
        _approved_at_analysis(root, flow)
        _delete_interface(root, "IF-005")
        _flip_a_byte(root / INSERT)
        (root / "design/decisions" / "DR-050-migrated.md").write_text(MIGRATED, encoding="utf-8")
        seal_version(root, "v2")
    return root, flow


@pytest.fixture
def freeze_flow(freeze_record: tuple[Path, LoadedFlow]) -> LoadedFlow:
    """The module's flow with its own gate and edge lists of its own gate and edge objects (a deep copy can't
    pickle the compiled guard expressions), so a test that edits them in place can't reach another test."""
    loaded = freeze_record[1]
    flow = loaded.flow.model_copy(
        update={
            "gates": [gate.model_copy() for gate in loaded.flow.gates],
            "edges": [edge.model_copy() for edge in loaded.flow.edges],
        }
    )
    return replace(loaded, flow=flow)


@pytest.fixture
def before_freeze(freeze_record: tuple[Path, LoadedFlow], tmp_path: Path) -> Path:
    """A copy of the record at the design freeze, for a test to change."""
    root = tmp_path / "before-freeze"
    shutil.copytree(freeze_record[0], root)
    return root


def _listing(root: Path, version: str | None = "v2") -> Listing:
    """What the freeze step lists on the record as it reads now, on `version`."""
    record = _record(root)
    digest = version_digest(root, record, version, legacy_record=True).digest if version else None
    states = item_states(record, item_scope(root, record))
    return build_listing(root, record, states, evidence_sha256=digest, legacy_record=True)


def _freeze(root: Path, flow: LoadedFlow) -> Any:
    return _approve(_state(root, flow), version="v2", request=_approval_request())


def _subjects(findings: Any) -> list[tuple[str, str | None]]:
    return [(found.code, found.subject) for found in findings]


# --- the freeze decision confirms what the step listed ---------------------------------------------------------


def test_one_freeze_decision_confirms_a_changed_item_a_removal_and_a_migrated_decision_and_the_freeze_goes_through(
    before_freeze: Path, freeze_flow: LoadedFlow
) -> None:
    listed = _listing(before_freeze)
    assert [(i.kind.value, i.id, i.status.value) for i in listed.items] == [
        ("interface", "IF-001", "changed"),
        ("interface", "IF-003", "changed"),
        ("interface", "IF-005", "removed"),
        ("joint", "J-009", "changed"),
        ("part", "LMP-0010", "changed"),
    ]
    assert [m.id for m in listed.migrated_decisions] == ["DR-050"]
    assert [b.decision for b in listed.evidence_blockers] == [BASELINE_FREEZE]

    result = _freeze(before_freeze, freeze_flow)

    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, "DR-051")
    assert result.stage is not None and result.stage.value == "release"
    assert _stage_of(before_freeze) == "release"
    front = _decision(before_freeze, "DR-051")
    assert [(r.kind.value, r.id) for r in front.removes or ()] == [("interface", "IF-005")]
    assert front.confirms == ["DR-050"]
    assert front.scope is not None
    assert {(i.id, i.reapproves) for i in front.scope.items if i.reapproves} == {
        ("IF-001", BASELINE_FREEZE),
        ("IF-003", BASELINE_FREEZE),
        ("J-009", BASELINE_FREEZE),
        ("LMP-0010", BASELINE_FREEZE),
    }
    assert front.evidence_sha256 == listed.evidence_sha256 != None  # noqa: E711 - the digest the step listed
    assert check_freeze(_listing(before_freeze), front) == ()


def test_a_removal_after_the_listing_is_stale_and_is_never_confirmed_until_a_fresh_view_lists_it(
    before_freeze: Path, freeze_flow: LoadedFlow
) -> None:
    state = _state(before_freeze, freeze_flow)
    shown = transition(state, version="v2", request=_approval_request())
    assert shown.gate_view is not None
    assert [i.id for i in shown.gate_view.items if i.status.value == "removed"] == ["IF-005"]

    # The version stays v2, so the deletion alone is what makes the view stale.
    _delete_interface(before_freeze, "IF-004")
    before = _project(before_freeze)
    stale = transition(
        state,
        version="v2",
        request=_approval_request(listing_sha256=shown.gate_view.listing_sha256),
    )

    assert stale.status is EnvelopeStatus.refused and stale.decision_id is None
    assert _subjects(stale.findings) == [("approval.view_stale", None)]
    assert stale.gate_view is not None
    assert [i.id for i in stale.gate_view.items if i.status.value == "removed"] == ["IF-004", "IF-005"]
    assert _project(before_freeze) == before
    assert _stage_of(before_freeze) == "design_freeze"

    replay = transition(
        state,
        version="v2",
        request=_approval_request(listing_sha256=stale.gate_view.listing_sha256),
    )

    # v2 still holds IF-004, so the replay on it is refused until a version that holds the deletion is sealed.
    assert (replay.status, replay.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path) for f in replay.findings[1:]] == [
        ("approval.scope_version_mismatch", "design/interfaces.yaml")
    ]
    assert _project(before_freeze) == before
    seal_version(before_freeze, "v3")
    fresh = transition(state, version="v3", request=_approval_request())
    assert fresh.gate_view is not None
    on_v3 = transition(
        state, version="v3", request=_approval_request(listing_sha256=fresh.gate_view.listing_sha256)
    )

    assert (on_v3.status, on_v3.decision_id) == (EnvelopeStatus.ok, "DR-051")
    removed = _decision(before_freeze, "DR-051").removes or ()
    assert [(r.kind.value, r.id) for r in removed] == [("interface", "IF-004"), ("interface", "IF-005")]


def test_an_item_that_does_not_read_refuses_the_freeze_as_an_incomplete_scope_and_writes_nothing(
    before_freeze: Path, freeze_flow: LoadedFlow
) -> None:
    (before_freeze / INSERT).unlink()
    before = _project(before_freeze)

    result = _freeze(before_freeze, freeze_flow)

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert [code for code, _ in _subjects(result.findings)][0] == "approval.scope_incomplete"
    assert _project(before_freeze) == before
    assert _stage_of(before_freeze) == "design_freeze"


def test_the_freeze_refuses_an_entry_its_decision_does_not_confirm_naming_each_and_writes_nothing(
    before_freeze: Path, freeze_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = transition_module.decision_for_request

    def unconfirming(context: Any, request: Any) -> Any:
        """The request rules, but with the confirmations of the decision they built taken out."""
        made = built(context, request)
        front = made.front.model_copy(update={"removes": None, "confirms": None})
        return type(made)(made.slug, front, made.body)

    monkeypatch.setattr(transition_module, "decision_for_request", unconfirming)
    state: TransitionState = _state(before_freeze, freeze_flow)
    first = transition(state, version="v2", request=_approval_request())
    assert first.gate_view is not None
    before = _project(before_freeze)

    result = transition(
        state,
        version="v2",
        request=_approval_request(listing_sha256=first.gate_view.listing_sha256),
    )

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert _subjects(result.findings) == [
        ("approval.unconfirmed", "interface:IF-005"),
        ("approval.unconfirmed", "DR-050"),
    ]
    assert result.reason is not None
    assert "interface:IF-005, DR-050" in result.reason
    assert result.next_actions
    assert _project(before_freeze) == before
    assert _stage_of(before_freeze) == "design_freeze"


# --- the check, on the decision the step wrote and on variations of it -----------------------------------------


@pytest.fixture(scope="module")
def frozen_once(
    freeze_record: tuple[Path, LoadedFlow], tmp_path_factory: pytest.TempPathFactory
) -> tuple[Listing, GateDecision]:
    """The listing of the freeze step and the decision, DR-051, that the step wrote on it, made once for the module."""
    root = tmp_path_factory.mktemp("frozen") / "record"
    shutil.copytree(freeze_record[0], root)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "parse_yaml", parse_each_text_once_cached)
        listed = _listing(root)
        assert _freeze(root, freeze_record[1]).decision_id == "DR-051"
    return listed, _decision(root, "DR-051")


@pytest.fixture
def frozen(frozen_once: tuple[Listing, GateDecision]) -> tuple[Listing, GateDecision]:
    """A copy of the listing and the decision, for a test to vary."""
    return copy.deepcopy(frozen_once)


def test_with_no_decision_every_listed_entry_remains_and_each_is_named(
    frozen: tuple[Listing, GateDecision],
) -> None:
    listed, _ = frozen

    found = check_freeze(listed, None)

    assert [(f.code, f.pointer, f.subject) for f in found] == [
        ("approval.unconfirmed", "/scope", "interface:IF-001"),
        ("approval.unconfirmed", "/scope", "interface:IF-003"),
        ("approval.unconfirmed", "/removes", "interface:IF-005"),
        ("approval.unconfirmed", "/scope", "joint:J-009"),
        ("approval.unconfirmed", "/scope", "part:LMP-0010"),
        ("approval.unconfirmed", "/confirms", "DR-050"),
        ("approval.unconfirmed", "/evidence_sha256", "DR-011"),
    ]


def test_a_decision_that_confirms_only_the_removal_leaves_each_changed_item_and_the_rest_named(
    frozen: tuple[Listing, GateDecision],
) -> None:
    listed, front = frozen
    only_removal = front.model_copy(update={"confirms": None, "evidence_sha256": None})
    assert front.scope is not None
    scope = front.scope.model_copy(
        update={"items": [i.model_copy(update={"reapproves": None}) for i in front.scope.items]}
    )

    found = check_freeze(listed, only_removal.model_copy(update={"scope": scope}))

    assert _subjects(found) == [
        ("approval.unconfirmed", "interface:IF-001"),
        ("approval.unconfirmed", "interface:IF-003"),
        ("approval.unconfirmed", "joint:J-009"),
        ("approval.unconfirmed", "part:LMP-0010"),
        ("approval.unconfirmed", "DR-050"),
        ("approval.unconfirmed", "DR-011"),
    ]


def test_a_removal_the_decision_does_not_list_is_not_confirmed_by_another_one_it_lists(
    frozen: tuple[Listing, GateDecision],
) -> None:
    listed, front = frozen
    elsewhere = front.removes and front.removes[0].model_copy(update={"id": "IF-004"})
    assert elsewhere is not None

    found = check_freeze(listed, front.model_copy(update={"removes": [elsewhere]}))

    assert _subjects(found) == [("approval.unconfirmed", "interface:IF-005")]


def test_a_decision_through_channel_auto_confirms_nothing_at_the_freeze(
    frozen: tuple[Listing, GateDecision],
) -> None:
    listed, front = frozen
    assert front.approval is not None
    auto = front.model_copy(update={"approval": front.approval.model_copy(update={"channel": Channel.auto})})

    assert [f.subject for f in check_freeze(listed, auto)] == [f.subject for f in check_freeze(listed, None)]


def test_an_evidence_blocker_stays_when_the_decision_records_another_digest(
    frozen: tuple[Listing, GateDecision],
) -> None:
    listed, front = frozen

    found = check_freeze(listed, front.model_copy(update={"evidence_sha256": "f" * 64}))

    assert _subjects(found) == [("approval.unconfirmed", "DR-011")]


def test_an_unreadable_item_is_never_confirmed(frozen: tuple[Listing, GateDecision]) -> None:
    listed, front = frozen
    item = next(i for i in listed.items if i.id == "LMP-0010")
    unreadable = Listing(
        items=(item.model_copy(update={"status": GateViewItemStatus.unreadable, "fingerprint": None}),),
        evidence_sha256=listed.evidence_sha256,
    )

    assert _subjects(check_freeze(unreadable, front)) == [("approval.unconfirmed", "part:LMP-0010")]


# --- a freeze edge through no gate ------------------------------------------------------------------------------


def test_a_freeze_edge_through_no_gate_is_refused_while_an_evidence_blocker_stands_and_writes_nothing(
    lamp_arm: Path, flow_folder: Path
) -> None:
    """A caller's flow may declare the freeze edge with no gate. It has no step that lists anything and no decision
    that confirms anything, so the freeze check runs on the record as it reads now with nothing confirmed."""
    flow = _freeze_flow(flow_folder, FREEZE_EDGE)
    _approved_at_analysis(lamp_arm, flow)
    _add_source(lamp_arm)  # the evidence digest changes, and no item with it
    listed = _listing(lamp_arm, None)
    assert [b.decision for b in listed.evidence_blockers] == [BASELINE_FREEZE]
    assert listed.items == () and listed.migrated_decisions == ()
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow))

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert _subjects(result.findings) == [("approval.unconfirmed", BASELINE_FREEZE)]
    assert result.reason is not None and BASELINE_FREEZE in result.reason
    assert [(a.tool, a.needs_user) for a in result.next_actions] == [("flow.guide", True)]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "design_freeze"


def test_a_freeze_edge_through_no_gate_refuses_a_removal_whose_approval_names_no_version_and_writes_nothing(
    lamp_arm: Path, flow_folder: Path
) -> None:
    """A decision update can drop `version` from the approval DR-011 and keep its scope. The removal of an item it
    approved still lists, with no baseline to show and no values to compare, and refuses the freeze."""
    flow = _freeze_flow(flow_folder, FREEZE_EDGE)
    _approved_at_analysis(lamp_arm, flow)
    dropped = update_decision(
        WriteBoundary(lamp_arm, RecordStoreDecisionWriter()),
        DecisionUpdate(BASELINE_FREEZE, fields={"version": None}),
    )
    assert dropped.decision is not None and not dropped.findings
    assert getattr(dropped.decision.front, "version", None) is None
    _delete_interface(lamp_arm, "IF-005")
    removed = next(item for item in _listing(lamp_arm, None).items if item.id == "IF-005")
    assert (removed.status, removed.baseline) == (GateViewItemStatus.removed, None)
    assert f"the approval {BASELINE_FREEZE} names no version" in removed.diff
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow))

    assert result.status is EnvelopeStatus.refused and result.decision_id is None
    assert ("approval.unconfirmed", "interface:IF-005") in _subjects(result.findings)
    assert {code for code, _ in _subjects(result.findings)} == {"approval.unconfirmed"}
    assert result.reason is not None and "interface:IF-005" in result.reason
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "design_freeze"


# --- a staged gate on the freeze edge ---------------------------------------------------------------------------


def test_a_staged_gate_on_the_freeze_edge_is_refused_before_any_step_and_writes_nothing(
    before_freeze: Path, freeze_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loader refuses such a flow (`flow.load.freeze_edge_staged`); a flow built around it still takes no
    provisional step there, which would have no listing for the freeze check to read."""
    gates = [
        gate.model_copy(update={"kind": Kind.provisional_full_human.value})
        if gate.id == "design_freeze"
        else gate
        for gate in freeze_flow.flow.gates
    ]
    staged = replace(freeze_flow, flow=freeze_flow.flow.model_copy(update={"gates": gates}))
    _derived_checks(monkeypatch, [])
    before = _project(before_freeze)

    result = transition(_state(before_freeze, staged), version="v2")

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert result.reason == (
        "the design freeze edge takes a single human gate, and gate design_freeze is staged, so it takes no step"
    )
    assert _project(before_freeze) == before
    assert _stage_of(before_freeze) == "design_freeze"
