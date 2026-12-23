# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The unconfirmed-items service (spec 012, B8; FR-037, FR-042, FR-046, FR-049, FR-055, FR-057, FR-060, FR-066,
FR-068, FR-069).

The cases run on the synthetic record and the lamp-arm record of the item-state tests, and on the record migrate's
rules make from a prototype one. An approval goes through the decision writer; a decision that confirms goes through
the same write boundary with its `removes` or `confirms` set by hand; the approval of a gate that lists them fills both (`test_gate_view`, B9). Each change
is made on disk and the record is read again before the list is computed."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind, GateViewEvidenceBlocker
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import (
    Approval,
    Channel,
    CommitmentKind,
    DesignDecision,
    GateDecision,
    MigratedGate,
    RecheckScope,
    RemovedItem,
    Status,
    Status1,
)
from benchhand_contracts.models.record.product_schema import Commitment
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.basis import basis_from_scope, brief_items, changed_items
from benchhand_core.flow.decision_request import RequestContext
from benchhand_core.flow.item_states import baselines, current_item_states, human_approvals
from benchhand_core.flow.migration import migrated_gate_approvals
from benchhand_core.flow.unconfirmed import current_unconfirmed_items
from benchhand_core.gateflow.definition import Flow, LoadedFlow
from benchhand_core.record import documents
from benchhand_core.record.model import Decision, Record

from .test_approval_scope import (
    DECISIONS,
    INSERT,
    UNSCOPED,
    _approve_intent,
    _approved,
    _ready,
    _record,
    _synthetic,
    _template,
    _without_requirements,
)
from .test_approval_scope import hybrid as hybrid  # noqa: F401 - the fixture
from .test_decision_request import APPROVAL, DAY, DIGEST, _policy, _request, _write, _write_policy, decide
from .test_item_states import INTERFACES, OUTSIDE, _edit_interface, _read
from .test_migration import prototype_migrated as prototype_migrated  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

# The synthetic approvals carry a made-up evidence digest (the writer is given one), so the evidence binding lists a
# blocker for them; the cases that judge items and decisions read `items` and `migrated_decisions` alone.


def _approved_synthetic(tmp_path: Path, hybrid: Flow) -> Path:
    """The synthetic record, its two interfaces outside its part, approved by DR-001: three items."""
    root = tmp_path / "project"
    _synthetic(root, tmp_path / "lamp-arm")
    (root / INTERFACES).write_text(yaml.safe_dump({"interfaces": OUTSIDE}), encoding="utf-8")
    _approved(root, hybrid, item_scope(root, _read(root)))
    return root


def _listed(root: Path) -> list[tuple[str, str, str, str, str | None]]:
    """The items of the list now: (kind, id, baseline decision, status, fingerprint)."""
    found = current_unconfirmed_items(root, _read(root))
    return [(s.kind.value, s.id, s.decision, s.status.value, s.fingerprint) for s in found.items]


def _remove_interface(root: Path, ident: str) -> None:
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"] = [item for item in data["interfaces"] if item["id"] != ident]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _decide(root: Path, flow: Flow, **update: Any) -> GateDecision:
    """The concept gate's approval on v3 of the synthetic record as it reads now, with `update` set on it, written
    through the write boundary and read back."""
    _write_policy(root, {"policy_version": 1})
    scope = item_scope(root, _read(root))
    context = RequestContext(flow, _policy(root, flow), Stage.specify, [], DIGEST, DAY, scope=scope)
    made = decide(context, _request(to="concept", version="v3", approval=APPROVAL))
    front = made.front.model_copy(update=update)
    written = _write(root, Decision(made.slug, front, made.body), flow)
    assert isinstance(written.front, GateDecision)
    return written.front


def _removal(ident: str) -> list[RemovedItem]:
    return [RemovedItem(kind=ApprovedItemKind.interface, id=ident)]


# --- a changed item ----------------------------------------------------------------------------------------------


def test_a_changed_item_is_listed_before_the_next_gate_and_nothing_is_listed_after_its_reapproval(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    assert _listed(root) == []

    _edit_interface(root, "IF-002", "Grips the shaft harder.")

    assert _listed(root) == [
        (
            "interface",
            "IF-002",
            "DR-001",
            "changed_since_approval",
            "ec38e714d88bb402d7c9c99718200069b8cd3ed794783f54a2c0f299b3f1a2ab",
        )
    ]
    _approved(root, hybrid, item_scope(root, _read(root)))
    assert _listed(root) == []


# --- a removal ---------------------------------------------------------------------------------------------------


def test_an_unconfirmed_removal_is_listed_and_dropped_once_a_gate_decision_removes_it(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    _remove_interface(root, "IF-002")

    assert _listed(root) == [("interface", "IF-002", "DR-001", "removed", None)]
    _decide(root, hybrid, removes=_removal("IF-002"))

    assert _listed(root) == []


@pytest.mark.parametrize(
    "update",
    [
        {"status": Status.provisional, "approval": Approval(channel=Channel.auto)},
        {"approval": Approval(channel=Channel.auto)},
    ],
    ids=["provisional", "auto"],
)
def test_a_removes_on_an_auto_decision_confirms_nothing(
    tmp_path: Path, hybrid: Flow, update: dict[str, Any]
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    _remove_interface(root, "IF-002")

    _decide(root, hybrid, removes=_removal("IF-002"), **update)

    assert _listed(root) == [("interface", "IF-002", "DR-001", "removed", None)]


PROVISIONAL = """---
id: DR-002
kind: gate
title: Provisional concept gate
date: 2026-12-11
status: provisional
gate: concept
stage: specify
version: v3
scope:
  items: []
removes:
- {kind: interface, id: IF-002}
---

# Provisional concept gate
"""


def test_a_removes_on_a_provisional_decision_confirms_nothing(tmp_path: Path, hybrid: Flow) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    _remove_interface(root, "IF-002")

    (root / DECISIONS / "DR-002-provisional-concept-gate.md").write_text(PROVISIONAL, encoding="utf-8")

    assert _listed(root) == [("interface", "IF-002", "DR-001", "removed", None)]


def test_a_removes_on_a_decision_a_void_withdraws_confirms_nothing(tmp_path: Path, hybrid: Flow) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    _remove_interface(root, "IF-002")
    _decide(root, hybrid, removes=_removal("IF-002"))
    assert _listed(root) == []

    _decide(root, hybrid, status=Status.void, supersedes=["DR-002"])

    assert _listed(root) == [("interface", "IF-002", "DR-001", "removed", None)]


def test_an_item_that_came_back_and_was_reapproved_needs_its_next_removal_confirmed_again(
    tmp_path: Path, hybrid: Flow
) -> None:
    root = _approved_synthetic(tmp_path, hybrid)
    path = root / INTERFACES
    held = path.read_text(encoding="utf-8")
    _remove_interface(root, "IF-002")
    _decide(root, hybrid, removes=_removal("IF-002"))
    assert _listed(root) == []
    path.write_text(held, encoding="utf-8")
    _decide(root, hybrid)  # DR-003 approves IF-002 again: its baseline is now DR-003
    assert _listed(root) == []

    _remove_interface(root, "IF-002")

    # DR-002 removes IF-002 but is older than the baseline DR-003, so it confirms nothing (FR-066).
    assert _listed(root) == [("interface", "IF-002", "DR-003", "removed", None)]


# --- migrated gate approvals -------------------------------------------------------------------------------------

CONFIRMING_GATE = """---
id: DR-099
kind: gate
title: Gate that confirms
date: 2026-12-11
status: approved
gate: intent
stage: intent
version: v1
approval: {channel: chat, by: the owner, quote: Confirmed.}
scope:
  items: []
confirms: [DR-024]
---

# Gate that confirms
"""
CONFIRMING_DESIGN = """---
id: DR-099
kind: design
title: Design decision that confirms
date: 2026-12-11
status: STATUS
confirms: [DR-024]
---

# Design decision that confirms
"""


def _put(root: Path, name: str, text: str) -> Record:
    (root / documents.DECISIONS_DIR / name).write_text(text, encoding="utf-8")
    return _record(root)


def _migrated(root: Path) -> list[tuple[str, str, str]]:
    found = current_unconfirmed_items(root, _record(root))
    return [(m.id, m.migrated_gate.from_.value, m.migrated_gate.to.value) for m in found.migrated_decisions]


def test_the_former_gate_approvals_are_found_from_the_trace_alone_after_a_reload(
    prototype_migrated: Path,
) -> None:
    """FR-039: the record is read again from disk, and only the accepted decisions with a `migrated_gate` trace are
    found. DR-022 is a proposed prototype gate, and DR-023 and DR-036 are accepted design decisions with no trace."""
    record = _record(prototype_migrated)
    assert {"DR-022", "DR-023", "DR-036"} <= set(record.decisions)

    assert [front.id for front in migrated_gate_approvals(record.decisions)] == ["DR-011", "DR-024", "DR-037"]


def test_a_former_gate_approval_covers_no_items_and_never_the_whole_stage(prototype_migrated: Path) -> None:
    """FR-039: no item has a baseline from a migrated decision, so the record holds no approved item state, nothing
    is `changed_since_approval`, and no person's approval exists that could cover a stage."""
    record = _record(prototype_migrated)
    states = current_item_states(prototype_migrated, record)

    assert baselines(record) == {}
    assert human_approvals(record) == []
    assert states.states == ()
    assert current_unconfirmed_items(prototype_migrated, record).items == ()
    assert current_unconfirmed_items(prototype_migrated, record).unscoped == ()


def test_migration_produces_no_removed_item(prototype_migrated: Path) -> None:
    """FR-056: a migrated record has no approved item, so none is `removed`, whatever the record holds."""
    record = _record(prototype_migrated)

    states = current_item_states(prototype_migrated, record).states
    listed = current_unconfirmed_items(prototype_migrated, record).items

    assert [state.status.value for state in (*states, *listed)] == []


def test_a_migrated_decision_no_confirms_names_is_listed_and_dropped_once_a_gate_decision_confirms_it(
    prototype_migrated: Path,
) -> None:
    root = prototype_migrated
    # DR-022, a proposed prototype gate, is no approval, and an ordinary design decision has no trace.
    assert _migrated(root) == [
        ("DR-011", "intent", "specify"),
        ("DR-024", "layout", "parts"),
        ("DR-037", "parts", "detail"),
    ]

    _put(root, "DR-099-gate-that-confirms.md", CONFIRMING_GATE)

    assert _migrated(root) == [("DR-011", "intent", "specify"), ("DR-037", "parts", "detail")]


def test_a_migrated_decision_is_dropped_once_an_accepted_design_decision_confirms_it(
    prototype_migrated: Path,
) -> None:
    root = prototype_migrated

    _put(root, "DR-099-design-decision-that-confirms.md", CONFIRMING_DESIGN.replace("STATUS", "accepted"))

    assert _migrated(root) == [("DR-011", "intent", "specify"), ("DR-037", "parts", "detail")]


@pytest.mark.parametrize("status", ["proposed", "rejected", "superseded"])
def test_a_confirms_on_a_design_decision_that_isnt_accepted_confirms_nothing(
    prototype_migrated: Path, status: str
) -> None:
    root = prototype_migrated
    text = CONFIRMING_DESIGN.replace("STATUS", status)
    if status == "superseded":
        text = text.replace("confirms:", "superseded_by: [DR-098]\nconfirms:")

    _put(root, "DR-099-design-decision-that-confirms.md", text)

    assert [m[0] for m in _migrated(root)] == ["DR-011", "DR-024", "DR-037"]


# The flow engine's recheck scope, which makes a decision audit only (spec 013, FR-043; bhn-mol-g7o.18 r1). The
# record rules refuse it beside confirms or migrated_gate (decision.recheck_exclusive) on every write and in
# validation, so these cases add the decision to the record in process: the reader must give it no credit even when
# those rules are bypassed.
RECHECK = RecheckScope(from_=Stage.layout, to=Stage.specify, impact="c" * 64)


def _with_design(record: Record, **fields: Any) -> Record:
    front = DesignDecision(
        id="DR-099", kind="design", title="Recheck from specify (was layout)", date="2026-12-11",
        status=Status1.accepted, decision_makers=["benchhand flow engine"], recheck=RECHECK, **fields,
    )  # fmt: skip
    record.decisions["DR-099"] = Decision(slug="recheck-threshold", front=front, body="Audit only.\n")
    return record


def test_a_confirms_on_an_accepted_recheck_decision_confirms_nothing(prototype_migrated: Path) -> None:
    root = prototype_migrated
    record = _with_design(_record(root), confirms=["DR-024"])

    found = current_unconfirmed_items(root, record)

    assert [m.id for m in found.migrated_decisions] == ["DR-011", "DR-024", "DR-037"]


def test_an_accepted_recheck_decision_with_a_trace_is_no_former_gate_approval(
    prototype_migrated: Path,
) -> None:
    record = _with_design(
        _record(prototype_migrated), migrated_gate=MigratedGate(from_=Stage.parts, to=Stage.detail)
    )

    assert [front.id for front in migrated_gate_approvals(record.decisions)] == ["DR-011", "DR-024", "DR-037"]


@pytest.mark.parametrize(
    "change",
    [
        ("status: approved", "status: provisional"),
        ("approval: {channel: chat, by: the owner, quote: Confirmed.}", "approval: {channel: auto}"),
    ],
    ids=["provisional", "auto"],
)
def test_a_confirms_on_a_provisional_or_auto_gate_decision_confirms_nothing(
    prototype_migrated: Path, change: tuple[str, str]
) -> None:
    root = prototype_migrated
    text = CONFIRMING_GATE.replace(*change)
    if "provisional" in change[1]:
        text = text.replace("approval: {channel: chat, by: the owner, quote: Confirmed.}\n", "")

    _put(root, "DR-099-gate-that-confirms.md", text)

    assert [m[0] for m in _migrated(root)] == ["DR-011", "DR-024", "DR-037"]


def test_a_confirms_on_a_gate_decision_a_void_withdraws_confirms_nothing(prototype_migrated: Path) -> None:
    root = prototype_migrated
    _put(root, "DR-099-gate-that-confirms.md", CONFIRMING_GATE)
    void = CONFIRMING_GATE.replace("DR-099", "DR-100").replace("status: approved", "status: void")
    void = void.replace("confirms: [DR-024]", "supersedes: [DR-099]")

    _put(root, "DR-100-gate-void.md", void)

    assert [m[0] for m in _migrated(root)] == ["DR-011", "DR-024", "DR-037"]


# --- empty and missing scopes ----------------------------------------------------------------------------------


def test_a_decision_with_an_empty_scope_adds_nothing_and_an_unscoped_one_is_reported_as_unscoped(
    tmp_path: Path, hybrid: Flow
) -> None:
    empty = tmp_path / "empty"
    _template(empty)
    _approved(empty, hybrid, ItemScope(()))
    legacy = tmp_path / "legacy"
    _template(legacy)
    (legacy / DECISIONS).mkdir()
    (legacy / DECISIONS / "DR-001-intent-approved.md").write_text(UNSCOPED, encoding="utf-8")

    scoped = current_unconfirmed_items(empty, _without_requirements(_record(empty)))
    unscoped = current_unconfirmed_items(legacy, _without_requirements(_record(legacy)))

    assert (scoped.items, scoped.unscoped) == ((), ())
    assert (unscoped.items, unscoped.unscoped) == ((), ("DR-001",))


# --- spec 001's commitments (FR-055, FR-060) --------------------------------------------------------------------


def test_an_interface_edit_leaves_a_brief_commitments_subset_unchanged_while_the_interface_is_listed(
    lamp_arm: Path, hybrid: Flow
) -> None:
    record = _record(lamp_arm)
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, record))
    decision = next(
        d.front
        for d in _record(lamp_arm).decisions.values()
        if isinstance(d.front, GateDecision) and d.front.scope
    )
    assert decision.scope is not None
    brief = basis_from_scope(CommitmentKind.brief, decision.scope)
    approach = basis_from_scope(CommitmentKind.approach, decision.scope)
    assert "interface:IF-001" in {entry.item for entry in approach}
    assert "interface:IF-001" not in {entry.item for entry in brief}
    before = current_unconfirmed_items(lamp_arm, _record(lamp_arm))
    assert before.items == ()

    _edit_interface(lamp_arm, "IF-001", "Grips the shaft harder.")

    after = _record(lamp_arm)
    found = current_unconfirmed_items(lamp_arm, after)
    # The edit reaches every item that relies on the interface, but only interfaces, and no requirement or verification item.
    listed = {(s.kind.value, s.id): s.status.value for s in found.items}
    assert listed[("interface", "IF-001")] == "changed_since_approval"
    assert {kind for kind, _ in listed} == {"interface"}
    commitment = Commitment(kind=CommitmentKind.brief, version="v1", decision=decision.id, basis=list(brief))
    assert changed_items(commitment, [brief_items(after)]) == ()
    assert sorted(brief_items(after), key=lambda b: b.item) == sorted(
        brief, key=lambda b: b.item
    )  # the same seven requirements and plans, byte for byte
    assert len(brief) == 14


# --- unreadable items and evidence blockers (FR-068, FR-069) ------------------------------------------------------


def test_an_unreadable_item_is_listed_and_leaves_the_list_once_its_file_reads_again(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _approved(lamp_arm, hybrid, item_scope(lamp_arm, _record(lamp_arm)))
    kept = lamp_arm.parent / "kept.md"
    shutil.move(lamp_arm / INSERT, kept)

    found = current_unconfirmed_items(lamp_arm, _record(lamp_arm))

    assert [(s.kind.value, s.id, s.status.value, s.fingerprint) for s in found.items] == [
        ("joint", "J-009", "unreadable", None),
        ("part", "LMP-0010", "unreadable", None),
    ]
    assert [(f.code, f.path, f.subject) for f in found.findings if f.code == "approval.item_unreadable"] == [
        ("approval.item_unreadable", INSERT, "joint:J-009"),
        ("approval.item_unreadable", INSERT, "part:LMP-0010"),
    ]
    shutil.move(kept, lamp_arm / INSERT)

    assert current_unconfirmed_items(lamp_arm, _record(lamp_arm)).items == ()


def test_a_changed_evidence_digest_is_listed_as_a_blocker_whether_or_not_an_item_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _ready(lamp_arm)
    assert _approve_intent(lamp_arm, intent_flow).decision_id == "DR-011"
    front = _record(lamp_arm).decisions["DR-011"].front
    assert isinstance(front, GateDecision)
    stored = front.evidence_sha256
    assert stored is not None
    assert current_unconfirmed_items(lamp_arm, _record(lamp_arm), legacy_record=True).empty
    note = lamp_arm / "design/manufacturing/sources/note.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("A measured value.\n", encoding="utf-8")

    only = current_unconfirmed_items(lamp_arm, _record(lamp_arm), legacy_record=True)

    assert only.items == ()
    assert only.evidence_blockers == (GateViewEvidenceBlocker(decision="DR-011", evidence_sha256=stored),)
    assert [f.code for f in only.findings] == ["approval.evidence_changed"]
    data = (lamp_arm / INSERT).read_bytes()
    (lamp_arm / INSERT).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))

    both = current_unconfirmed_items(lamp_arm, _record(lamp_arm), legacy_record=True)

    assert [(s.kind.value, s.id) for s in both.items] == [("joint", "J-009"), ("part", "LMP-0010")]
    assert both.evidence_blockers == only.evidence_blockers
