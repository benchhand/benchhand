# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The facts the flow activation takes from the record, beyond the gates (spec 001, FR-066, FR-069, FR-070, FR-071,
FR-075): the commitment states, the unconfirmed decisions, the routed findings of each version, the phase and the
migration's gate version. Each case builds the activation through `gate_context` and `gate_activation`, as the
transition does, on the reference lamp-arm record."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.flow_schema import ApprovalScope
from benchhand_contracts.models.record.decision_schema import CommitmentKind, GateDecision
from benchhand_contracts.models.record.product_schema import BasisItem
from benchhand_core.cel import CelHost, CheckIssue, Evaluation
from benchhand_core.cel.findings import PRESENCE_UNGUARDED
from benchhand_core.cel.host import PRESENCE_MESSAGE
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    frozen_sealed,
    gate_activation,
    gate_context,
    gate_phase,
    open_profile_findings,
    read_sealed_version,
    routed_versions,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.basis import approach_items, basis_from_scope, brief_items
from benchhand_core.flow.commitment_facts import ActivationFacts, BasisHistory, basis_sha256
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.item_states import current_item_states
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.migration import NOT_AVAILABLE, preview
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.flow.transition import next_actions_for
from benchhand_core.record.model import Decision
from benchhand_core.record.store import render_new_decision
from record.evidence.conftest import build, build_legacy, seal_check, sha256
from record.evidence.test_evidence import APPROVED, ROUTE, ledger_entry, packet, write_ledger

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .test_approval_scope import hybrid as hybrid  # noqa: F401 - the fixture
from .test_freeze_check import MIGRATED
from .test_obligations import FINDINGS, ROUTE_FAIL, _failed_route, _waive, _write_bundle
from .test_prototype_expressions import OPEN_MAJOR_FREE, SCOPES
from .test_recheck_gate_credit import _recheck
from .test_transition import ACTIVATION, _policy, _record, _state
from .test_transition import flow as flow  # noqa: F401 - the fixture

PRODUCT = "design/product.yaml"
DECISIONS = "design/decisions"
OWNER = "owner"


@pytest.fixture
def hybrid_flow(hybrid_folder: Path) -> LoadedFlow:
    load = load_flow(
        flow_source(hybrid_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(hybrid_folder)
    )
    assert load.flow is not None, load.issues
    return load.flow


def _context(root: Path, flow: LoadedFlow, *labels: str) -> tuple[GateContext, dict[str, SealedVersion]]:
    """The gate context of one call on `root` and its versions `labels`, as the transition derives them: the item
    states of a record that holds commitments, and each version's findings routed."""
    record = _record(root)
    read = {label: read_sealed_version(root, record, label, legacy_record=True) for label in labels}
    states = current_item_states(root, record) if record.product.flow.commitments else None
    inputs = GateInputs(
        flow,
        record,
        _policy(root, flow),
        NoLateFacts(),
        states,
        history=sealed_history(root, record),
        frozen=frozen_sealed(root, record),
        profile=open_profile_findings(root),
    )
    sealed = routed_versions(inputs, {label: found for label, found in read.items() if found is not None})
    return gate_context(inputs, SyntaxOnlyCel(), sealed), sealed


def _activation(root: Path, flow: LoadedFlow, *labels: str) -> dict[str, Any]:
    """What a requirement of the layout_freeze gate sees, on the last of `labels` when any is given."""
    context, sealed = _context(root, flow, *labels)
    return bindings(gate_activation(context, "layout_freeze", sealed[labels[-1]] if labels else None))


def _product(root: Path, **flow: Any) -> None:
    """Name the owner in product.yaml, and set `flow` keys."""
    path = root / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["owner"] = OWNER
    data["flow"].update(flow)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _brief(root: Path, number: int = 20, **decision: Any) -> dict[str, Any]:
    """The owner's brief commitment on v1 as the record holds it: a decision that approves the record's items and
    scopes the commitment's kind, version and basis, and the commitment entry; `decision` overrides the decision's
    fields. product.yaml names the owner."""
    record = _record(root)
    scope = item_scope(root, record)
    items = [{"kind": i.kind.value, "id": i.id, "fingerprint": i.fingerprint} for i in scope.items]

    basis = basis_from_scope(CommitmentKind.brief, ApprovalScope.model_validate({"items": items}))
    entries = [{"item": entry.item, "sha256": entry.sha256} for entry in basis]
    commits = {"kind": "brief", "version": "v1", "basis": basis_sha256(list(basis))}
    fields = {"scope": {"items": items}, "commits": commits, **decision}
    front = {
        "id": f"DR-{number:03d}",
        "kind": "gate",
        "title": "intent approved",
        "date": "2026-12-01",
        "status": "approved",
        "gate": "intent",
        "stage": "intent",
        "version": "v1",
        "approval": {"channel": "chat", "by": OWNER, "quote": "The brief is right."},
        **fields,
    }
    front = {key: value for key, value in front.items() if value is not None}
    path, text = render_new_decision(
        Decision("intent-approved", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")
    return {"kind": "brief", "version": "v1", "decision": f"DR-{number:03d}", "basis": entries}


# --- the unconfirmed decisions (FR-069, FR-071) ------------------------------------------------------------------

# The accepted design decisions of the lamp-arm record that state no `accepts` scope: unscoped acceptances (FR-071).
UNSCOPED = ["DR-001", "DR-002", "DR-004", "DR-005", "DR-010"]
CONFIRMING = """---
id: DR-060
kind: design
title: The owner confirms the prototype's approval
date: 2026-12-11
status: accepted
decision_makers: [owner]
confirms: [DR-050]
---

# The owner confirms the prototype's approval
"""


def _put(root: Path, name: str, text: str) -> None:
    (root / DECISIONS / name).write_text(text, encoding="utf-8")


def test_a_migrated_gate_approval_is_an_unconfirmed_decision_until_the_owner_confirms_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-050"]}

    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}


def test_a_design_decision_someone_else_made_confirms_nothing_and_is_an_acceptance_itself(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING.replace("[owner]", "[someone]"))

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, "DR-050", "DR-060"]}


def test_a_record_that_names_no_owner_has_no_confirmation_that_clears_a_blocker(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    assert yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8")).get("owner") is None
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING)

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, "DR-050", "DR-060"]}


@pytest.mark.parametrize(
    ("by", "listed"),
    [pytest.param(OWNER, [], id="the-owner"), pytest.param("someone else", ["DR-050"], id="not-the-owner")],
)
def test_only_the_owners_approved_gate_decision_confirms_a_migrated_approval(
    lamp_arm: Path, hybrid_flow: LoadedFlow, by: str, listed: list[str]
) -> None:
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _product(lamp_arm)
    _brief(
        lamp_arm, approval={"channel": "chat", "by": by, "quote": "Yes."}, commits=None, confirms=["DR-050"]
    )

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, *listed]}


def test_an_accepted_design_decision_with_no_accepts_scope_is_an_unconfirmed_decision(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _put(lamp_arm, "DR-051-accepted.md", ACCEPTED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-051"]}


# A hand-written recheck record that the owner made and that confirms DR-050 too: record validation reports it
# (`decision.recheck_exclusive`), and it approves nothing (spec 013, FR-043).
RECHECK_CONFIRMING = CONFIRMING.replace(
    "confirms: [DR-050]",
    "confirms: [DR-050]\nrecheck: {from: layout, to: specify, impact: " + "ab" * 32 + "}",
)


@pytest.mark.parametrize(
    ("confirming", "listed"),
    [
        pytest.param(CONFIRMING, [], id="an-acceptance"),
        pytest.param(RECHECK_CONFIRMING, ["DR-050"], id="a-recheck"),
    ],
)
def test_an_owners_recheck_record_clears_no_unconfirmed_decision(
    lamp_arm: Path, hybrid_flow: LoadedFlow, confirming: str, listed: list[str]
) -> None:
    """The owner's confirmation clears a migrated approval only through `cites_approval`, which no recheck record
    satisfies."""
    _product(lamp_arm)
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    _put(lamp_arm, "DR-060-confirming.md", confirming)

    found = _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"]

    assert found == {"items": [*UNSCOPED, *listed]}


ACCEPTED = """---
id: DR-051
kind: design
title: An acceptance with no scope
date: 2026-12-01
status: accepted
decision_makers: [someone]
---

# An acceptance with no scope
"""


# --- the decisions that accept a sweep's unproved intervals (FR-011, FR-051) -------------------------------------


def _intervals_accepted(number: int, version: str, status: str) -> str:
    return (
        f"---\nid: DR-{number:03d}\nkind: design\ntitle: The unproved intervals of {version} accepted\n"
        f"date: 2026-12-01\nstatus: {status}\ndecision_makers: [owner]\n"
        f"accepts_unproved_intervals: {{version: {version}}}\n---\n\n# The unproved intervals accepted\n"
    )


def test_each_decision_reads_whether_it_accepts_unproved_intervals_from_the_record(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _put(lamp_arm, "DR-052-accepted.md", _intervals_accepted(52, "v3", "accepted"))
    _put(lamp_arm, "DR-053-proposed.md", _intervals_accepted(53, "v1", "proposed"))

    found = _activation(lamp_arm, flow)["decisions"]["items"]

    assert found == [
        {"id": "DR-001", "accepts_unproved_intervals": False},
        {"id": "DR-002", "accepts_unproved_intervals": False},
        {"id": "DR-003", "accepts_unproved_intervals": False},
        {"id": "DR-004", "accepts_unproved_intervals": False},
        {"id": "DR-005", "accepts_unproved_intervals": False},
        {"id": "DR-010", "accepts_unproved_intervals": False},
        {"id": "DR-052", "version": "v3", "accepts_unproved_intervals": True},
        {"id": "DR-053", "accepts_unproved_intervals": False},
    ]


# --- the commitment states (FR-068, FR-069) ----------------------------------------------------------------------


def _commitments(root: Path, flow: LoadedFlow) -> list[dict[str, Any]]:
    return _activation(root, flow)["commitments"]["items"]


def _history(*versions: list[dict[str, str]]) -> BasisHistory:
    """A history that gives each of `versions`, the basis items of one sealed version since the commitment, for
    every commitment."""
    items = [[BasisItem.model_validate(entry) for entry in version] for version in versions]
    return lambda commitment: items


def _judged(root: Path, flow: LoadedFlow, history: BasisHistory) -> list[dict[str, Any]]:
    """The commitments a requirement sees when the gate inputs carry `history`."""
    items: list[dict[str, Any]] = _judged_activation(root, flow, history)["commitments"]["items"]
    return items


def _judged_activation(root: Path, flow: LoadedFlow, history: BasisHistory) -> dict[str, Any]:
    """What a requirement of the layout_freeze gate sees when the gate inputs carry `history`."""
    record = _record(root)
    states = current_item_states(root, record)
    inputs = GateInputs(
        flow,
        record,
        _policy(root, flow),
        NoLateFacts(),
        states,
        history=history,
        frozen=frozen_sealed(root, record),
        profile=open_profile_findings(root),
    )
    context = gate_context(inputs, SyntaxOnlyCel(), {})
    return bindings(gate_activation(context, "layout_freeze"))


def _edit_requirement(root: Path, text: str) -> str:
    """Set REQ-001's text in requirements.yaml, and give the text it had."""
    path = root / "design/requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    was = data["requirements"][0]["text"]
    data["requirements"][0]["text"] = text
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(was)


def test_an_owners_scoped_brief_is_not_current_while_the_versions_since_it_are_not_read(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    # Only the versions since could show a change that was put back, so currency and staleness are unknown.
    assert found == {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_an_owners_scoped_brief_unchanged_on_every_version_since_it_is_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])

    (found,) = _judged(lamp_arm, hybrid_flow, _history(entry["basis"], entry["basis"]))

    assert found == {
        "kind": "brief",
        "version": "v1",
        "decision": "DR-020",
        "current": True,
        "stale": False,
        "unconfirmed": False,
        "changed_count": 0,
    }


def test_a_requirement_changed_on_a_later_version_and_put_back_keeps_the_brief_stale(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])
    was = _edit_requirement(lamp_arm, "The arm holds a lamp of twice the mass.")
    (edited,) = [e for e in brief_items(_record(lamp_arm)) if e.item == "requirement:REQ-001"]
    _edit_requirement(lamp_arm, was)
    v2 = [
        e if e["item"] != edited.item else {"item": edited.item, "sha256": edited.sha256}
        for e in entry["basis"]
    ]

    assert "current" not in _commitments(lamp_arm, hybrid_flow)[0]
    (found,) = _judged(lamp_arm, hybrid_flow, _history(v2, entry["basis"]))

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, True, False)
    assert (found["changed_count"], found["changed"]) == (1, ["requirement:REQ-001"])


def test_a_changed_requirement_makes_the_brief_stale_and_names_the_item(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    _edit_requirement(lamp_arm, "The arm holds a lamp of twice the mass.")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, True, False)
    # The versions since aren't read, so more items may have changed than the one the record shows.
    assert (found.get("changed_count"), found["changed"]) == (None, ["requirement:REQ-001"])


def test_a_commitment_migrated_from_a_legacy_approval_is_unconfirmed_and_never_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm) | {"migrated_from": "DR-005"}
    _product(lamp_arm, commitments=[entry])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found.get("stale"), found["unconfirmed"]) == (False, None, True)


@pytest.mark.parametrize(
    "decision",
    [
        pytest.param(
            {"approval": {"channel": "chat", "by": "someone else", "quote": "Yes."}}, id="not-the-owner"
        ),
        pytest.param({"commits": None}, id="no-commits-scope"),
        pytest.param({"commits": {"kind": "approach", "version": "v1", "basis": "0" * 64}}, id="other-scope"),
    ],
)
def test_a_commitment_whose_decision_is_not_the_owners_scoped_chat_approval_is_unconfirmed(
    lamp_arm: Path, hybrid_flow: LoadedFlow, decision: dict[str, Any]
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm, **decision)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["unconfirmed"]) == (False, True)


# --- the sealed versions since a commitment (FR-069, `sealed_basis.sealed_history`) -------------------------------

HEAVIER = "The arm holds a lamp of twice the mass."


def _sealed_brief(root: Path) -> dict[str, Any]:
    """The owner's brief commitment on v1, with v1 sealed under .benchhand/sealed/."""
    entry = _brief(root)
    _product(root, commitments=[entry])
    build(root, "v1")
    return entry


def _approach(root: Path) -> dict[str, Any]:
    """The owner's approach commitment on v1, its basis the approach's items of the record's approval scope."""
    scope = ApprovalScope(items=list(item_scope(root, _record(root)).items))
    basis = basis_from_scope(CommitmentKind.approach, scope)
    commits = {"kind": "approach", "version": "v1", "basis": basis_sha256(list(basis))}
    entries = [{"item": entry.item, "sha256": entry.sha256} for entry in basis]
    return _brief(root, commits=commits) | {"kind": "approach", "basis": entries}


def test_a_brief_unchanged_on_every_sealed_version_since_it_is_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _sealed_brief(lamp_arm)
    build(lamp_arm, "v2")
    build(lamp_arm, "v3")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert found == {
        "kind": "brief",
        "version": "v1",
        "decision": "DR-020",
        "current": True,
        "stale": False,
        "unconfirmed": False,
        "changed_count": 0,
    }


def test_a_requirement_changed_on_a_sealed_version_and_put_back_keeps_the_brief_stale(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _sealed_brief(lamp_arm)
    was = _edit_requirement(lamp_arm, HEAVIER)
    build(lamp_arm, "v2")
    _edit_requirement(lamp_arm, was)
    build(lamp_arm, "v3")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    # The record and v3 hold REQ-001 as the brief did; only v2 shows that it changed.
    assert found == {
        "kind": "brief",
        "version": "v1",
        "decision": "DR-020",
        "current": False,
        "stale": True,
        "unconfirmed": False,
        "changed_count": 1,
        "changed": ["requirement:REQ-001"],
    }


def test_a_sealed_version_since_the_brief_whose_seal_does_not_check_leaves_its_currency_unknown(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _sealed_brief(lamp_arm)
    build(lamp_arm, "v2")
    snapshot = lamp_arm / ".benchhand/sealed/versions/v2/record/requirements.yaml"
    snapshot.write_text(snapshot.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert found == {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}


@pytest.fixture
def unlisted_versions(lamp_arm: Path) -> Iterator[Path]:
    """The brief on v1 sealed, and `.benchhand/sealed/versions/` then refused permission, so its listing fails with
    an OSError other than a missing folder; restored afterwards."""
    _sealed_brief(lamp_arm)
    build(lamp_arm, "v2")
    versions = lamp_arm / ".benchhand/sealed/versions"
    versions.chmod(0)
    try:
        yield lamp_arm
    finally:
        versions.chmod(0o755)


def test_a_sealed_versions_folder_that_doesnt_list_leaves_the_briefs_currency_unknown(
    unlisted_versions: Path, hybrid_flow: LoadedFlow
) -> None:
    """Which versions were sealed since the brief can't be told when the folder doesn't list, as when a later
    snapshot doesn't verify: its currency is unknown, neither current nor stale, and nothing raises."""
    (found,) = _commitments(unlisted_versions, hybrid_flow)

    assert found == {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_a_brief_on_a_version_only_under_hw_has_no_history(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    build_legacy(lamp_arm, "v1")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    # The owner's cut deletes hw/ with no migration: the versions since a version only there can't be told.
    assert found == {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_the_owners_approach_unchanged_on_a_later_sealed_version_is_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _approach(lamp_arm)
    _product(lamp_arm, commitments=[entry])
    build(lamp_arm, "v1")
    build(lamp_arm, "v2")
    held = {item["item"]: item["sha256"] for item in entry["basis"]}
    hashed = {item.item: item.sha256 for item in approach_items(_record(lamp_arm))}

    (found,) = _commitments(lamp_arm, hybrid_flow)

    # The scope fingerprints an interface by its evidence subject, not by its entry as approach_items does, so the
    # history compares each version's scope fingerprints with the basis.
    assert held["interface:IF-001"] != hashed["interface:IF-001"]
    assert (found["kind"], found["current"], found["stale"], found["changed_count"]) == (
        "approach",
        True,
        False,
        0,
    )


def test_a_stale_brief_lists_its_re_confirmation_for_the_owner(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _sealed_brief(lamp_arm)
    _edit_requirement(lamp_arm, HEAVIER)

    actions = next_actions_for(_state(lamp_arm, hybrid_flow))

    asked = [action for action in actions if action.reason and action.reason.startswith("Ask the owner")]
    assert asked == [
        EnvelopeNextAction(
            tool="flow.guide",
            reason=(
                "Ask the owner to re-confirm the brief committed on v1 (DR-020) in chat: requirement:REQ-001 "
                "changed since. It reads stale and counts for no later step until the owner re-confirms it, which "
                "records a new brief commitment, also once the bytes are restored."
            ),
            needs_user=True,
        )
    ]


def test_a_current_brief_lists_no_re_confirmation(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _sealed_brief(lamp_arm)

    actions = next_actions_for(_state(lamp_arm, hybrid_flow))

    assert [action for action in actions if action.reason and action.reason.startswith("Ask the owner")] == []


# --- a guarded currency requirement through the real CEL host (flow/activation, CommitmentFacts) --------------

# A gate requirement that the owner's brief is current. `current` is absent while the history isn't read, and a
# typed read of an absent field gives its zero, so the rule guards it with has().
BRIEF_CURRENT = 'commitments.items.exists(c, c.kind == "brief" && has(c.current) && c.current)'


@pytest.fixture(scope="module")
def gate_host() -> CelHost:
    return CelHost({ScopeSlot.gate_requirement: "flow.gate"})


def _requirement(host: CelHost, activation: dict[str, Any]) -> Evaluation:
    """BRIEF_CURRENT checked by the flow.gate scope and evaluated on `activation`."""
    checked = host.check(ScopeSlot.gate_requirement, BRIEF_CURRENT)
    assert checked.issues == (), checked.issues
    assert checked.program is not None
    return host.eval(host.program("flow.gate", checked.program), activation)


def test_a_guarded_current_requirement_refuses_the_owners_brief_while_its_history_is_unavailable(
    lamp_arm: Path, hybrid_flow: LoadedFlow, gate_host: CelHost
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    activation = _judged_activation(lamp_arm, hybrid_flow, lambda commitment: None)

    assert activation["commitments"]["items"] == [
        {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}
    ]
    assert _requirement(gate_host, activation) == Evaluation(False, None)


def test_a_guarded_current_requirement_passes_the_owners_brief_with_its_complete_unchanged_history(
    lamp_arm: Path, hybrid_flow: LoadedFlow, gate_host: CelHost
) -> None:
    entry = _brief(lamp_arm)
    _product(lamp_arm, commitments=[entry])

    activation = _judged_activation(lamp_arm, hybrid_flow, _history(entry["basis"], entry["basis"]))

    assert activation["commitments"]["items"][0]["current"] is True
    assert _requirement(gate_host, activation) == Evaluation(True, None)


def test_the_flow_gate_scope_refuses_an_unguarded_read_of_a_commitments_staleness(gate_host: CelHost) -> None:
    """Unguarded, `!c.stale` reads an absent staleness as false and would pass a brief whose history isn't read."""
    expression = 'commitments.items.exists(c, c.kind == "brief" && !c.stale)'

    checked = gate_host.check(ScopeSlot.gate_requirement, expression)

    assert checked.issues == (CheckIssue(PRESENCE_UNGUARDED, 1, 51, PRESENCE_MESSAGE),)
    assert checked.program is None


def test_flow_activation_commitment_facts_leave_currency_staleness_and_count_optional() -> None:
    """flow/activation 0.8.0: a commitment's current, stale and changed_count are absent when unknown (FR-069)."""
    facts = f"{ACTIVATION}#/$defs/CommitmentFacts"
    unknown = {"kind": "brief", "version": "v1", "decision": "DR-020", "unconfirmed": False}

    assert tuple(int(part) for part in schema_at(ACTIVATION)["x-version"].split(".")) >= (0, 8, 0)
    assert schema_at(facts)["required"] == ["kind", "version", "decision", "unconfirmed"]
    assert violations(facts, unknown) == []


FREEZE_BASIS = [{"item": ".benchhand/sealed/versions/v1/manifest.json", "sha256": "a" * 64}]


def _freeze(root: Path) -> dict[str, Any]:
    """The owner's freeze commitment on v1, with a decision whose `commits` scope names its kind and basis."""
    basis = [BasisItem.model_validate(entry) for entry in FREEZE_BASIS]
    commits = {"kind": "freeze", "version": "v1", "basis": basis_sha256(basis)}
    return _brief(root, commits=commits) | {"kind": "freeze", "basis": FREEZE_BASIS}


def test_a_freeze_the_owner_scoped_has_no_currency_while_no_sealed_file_is_read(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_freeze(lamp_arm)])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert found == {"kind": "freeze", "version": "v1", "decision": "DR-020", "unconfirmed": False}


def test_the_legacy_profile_binds_no_commitment(lamp_arm: Path, flow: LoadedFlow) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

    context, _ = _context(lamp_arm, flow)

    assert bindings(gate_activation(context, "layout_freeze"))["commitments"] == {"items": []}


# --- the routed findings of a version (FR-070, FR-071) -----------------------------------------------------------


def _findings(root: Path, flow: LoadedFlow, *labels: str) -> list[dict[str, Any]]:
    version = _activation(root, flow, *labels)["version"]
    return version["findings"]["items"]


def _second_version(root: Path) -> None:
    """v2 with the same failing route check as v1."""
    sha = build(root, "v2", carried=("route",))
    bundle = root / ".benchhand/sealed/checks/v2/route"
    bundle.mkdir(parents=True)
    data = packet(root, {ROUTE: "fail"}, findings=[ROUTE_FAIL])
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha)


def test_a_finding_of_the_version_goes_to_the_activity_its_code_routes_to(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert found == {
        "id": "route_open",
        "code": "route.consistency",
        "obligation": ROUTE,
        "severity": "major",
        "outcome": "fail",
        "producer": {
            "bundle": ".benchhand/sealed/checks/v1/route",
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
        "status": "open",
        "activity": "parts/cad-dfm-reviewer",
    }


def test_a_finding_reads_the_status_and_decision_of_its_effective_disposition(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _waive(lamp_arm, bundle)

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert (found["status"], found["decision"]) == ("accepted_waiver", APPROVED)


def _resolve(root: Path, bundle: Path, **fields: Any) -> None:
    """A `resolved` disposition of v1's route finding: `fields` carry its decision or replacement evidence."""
    _waive(root, bundle, **({"status": "resolved", "waiver": None, "decision": None} | fields))
    path = root / FINDINGS
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["dispositions"] = [{k: v for k, v in d.items() if v is not None} for d in data["dispositions"]]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _open_major_free(activation: dict[str, Any]) -> bool:
    """Whether the prototype's "no open major finding" gate requirement (FR-070) holds on `activation`."""
    host = CelHost(SCOPES)
    checked = host.check(ScopeSlot.gate_requirement, OPEN_MAJOR_FREE)
    assert checked.program is not None, [issue.message for issue in checked.issues]
    evaluation = host.eval(host.program(checked.program.scope, checked.program), activation)
    assert evaluation.unknown is None and isinstance(evaluation.value, bool), evaluation
    return evaluation.value


@pytest.mark.parametrize(
    ("backing", "status", "holds"),
    [
        pytest.param("recheck", "open", False, id="recheck-record"),
        pytest.param("DR-099", "open", False, id="no-such-decision"),
        pytest.param(APPROVED, "resolved", True, id="approving-decision"),
        pytest.param(("EV-001", "pass"), "resolved", True, id="passing-replacement"),
        pytest.param(("EV-001 EV-999", "pass"), "open", False, id="missing-replacement"),
        pytest.param(("EV-001", "fail"), "open", False, id="failing-replacement"),
    ],
)
def test_a_resolution_clears_the_open_major_requirement_only_on_an_approval_or_replacement_evidence(
    lamp_arm: Path, hybrid_flow: LoadedFlow, backing: str | tuple[str, str], status: str, holds: bool
) -> None:
    """r2 P1: a `resolved` disposition whose only backing is a recheck record, or any decision that approves
    nothing, leaves its finding open in the routed activation, so the gate requirement still fails (FR-043).
    r3 P1: one citing replacement evidence stands only when the cited ledger entry earns a pass, as the evidence
    assessor judges it. A failing entry, or a missing id cited beside a passing one, leaves the finding open:
    every cited replacement must pass."""
    sha = build(lamp_arm, carried=("route",))
    bundle = _failed_route(lamp_arm, sha)
    if isinstance(backing, tuple):
        cited, result = backing
        write_ledger(lamp_arm, ledger_entry(lamp_arm, sha, result=result))
        _resolve(lamp_arm, bundle, decision=_recheck(lamp_arm), replacement_evidence=cited.split())
    else:
        _resolve(lamp_arm, bundle, decision=_recheck(lamp_arm) if backing == "recheck" else backing)

    activation = _activation(lamp_arm, hybrid_flow, "v1")

    (found,) = activation["version"]["findings"]["items"]
    assert (found["severity"], found["status"]) == ("major", status)
    assert _open_major_free(activation) is holds


def test_a_finding_has_no_attempt_count_while_its_input_digests_are_unknown(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    _second_version(lamp_arm)

    (on_v2,) = _findings(lamp_arm, hybrid_flow, "v1", "v2")

    # Without the inputs' digests an unchanged rerun can't be told from a new attempt, so the count is left absent.
    assert on_v2["activity"] == "parts/cad-dfm-reviewer"
    assert "attempts" not in on_v2


def test_a_version_whose_check_bundle_is_stale_has_no_findings_given(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    result = bundle / "result.json"
    result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    version = _activation(lamp_arm, hybrid_flow, "v1")["version"]

    assert "findings" not in version


def test_a_version_with_no_finding_has_an_empty_list(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("route",))
    _write_bundle(lamp_arm, "route", packet(lamp_arm, {ROUTE: "pass"}), sha)

    assert _findings(lamp_arm, hybrid_flow, "v1") == []


# --- the phase (FR-066) ------------------------------------------------------------------------------------------


def _phase(root: Path, flow: LoadedFlow) -> str | None:
    context, _ = _context(root, flow)
    shown = gate_phase(context, "v1")
    return None if shown is None else shown.id


def test_the_phase_is_derived_from_the_stage_of_the_record(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    _product(lamp_arm)
    stage = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"]
    assert (stage, _phase(lamp_arm, hybrid_flow)) == ("layout", "choose")

    _product(lamp_arm, stage="parts")

    assert _phase(lamp_arm, hybrid_flow) == "develop"


def test_a_freeze_commitment_that_is_not_current_leaves_the_design_freeze_in_develop_and_verify(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, stage="design_freeze", commitments=[_freeze(lamp_arm)])

    assert _phase(lamp_arm, hybrid_flow) == "develop"


# --- the migration's facts (FR-075) ------------------------------------------------------------------------------


TRACED_FREEZE = MIGRATED.replace("{from: layout, to: parts}", "{from: design_freeze, to: release}")


@pytest.mark.parametrize(("marker", "version"), [("DR-050", "v1"), ("DR-051", None)])
def test_the_preview_takes_a_traced_approvals_version_from_the_frozen_marker_that_names_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow, marker: str, version: str | None
) -> None:
    _put(lamp_arm, "DR-050-migrated.md", TRACED_FREEZE)
    _product(
        lamp_arm,
        stage="design_freeze",
        frozen={"version": "v1", "manifest_sha256": "a" * 64, "decision": marker},
    )
    build(lamp_arm)
    record = _record(lamp_arm)
    facts = ActivationFacts(lamp_arm, record, "v1", current_item_states(lamp_arm, record))

    shown = preview(lamp_arm, hybrid_flow.flow, facts)

    if version is None:  # a marker that names another decision gives the traced approval no version
        assert shown.commitments is NOT_AVAILABLE
        return
    assert [(c.kind.value, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [  # type: ignore[union-attr]
        ("freeze", version, "DR-050", "DR-050")
    ]
    assert [(s.decision, s.current, s.stale, s.unconfirmed) for s in shown.states.states] == [  # type: ignore[union-attr]
        ("DR-050", False, None, True)
    ]


RECHECK = (
    """---
id: DR-052
kind: design
title: Recheck from specify (was layout)
date: 2026-12-18
status: accepted
decision_makers: [benchhand flow engine]
recheck: {from: layout, to: specify, impact: """
    + "ab" * 32
    + """}
---

# Recheck
"""
)


@pytest.mark.parametrize(("marker", "version"), [("DR-050", "v1"), ("DR-052", None)])
def test_a_frozen_marker_that_cites_a_recheck_record_dates_no_gate(
    lamp_arm: Path, marker: str, version: str | None
) -> None:
    """The migration's gate version comes from the frozen marker only when its decision approves
    (`cites_approval`); a recheck record approves nothing (spec 013, FR-043)."""
    _put(lamp_arm, "DR-050-migrated.md", TRACED_FREEZE)
    _put(lamp_arm, "DR-052-recheck.md", RECHECK)
    _product(lamp_arm, frozen={"version": "v1", "manifest_sha256": "a" * 64, "decision": marker})
    record = _record(lamp_arm)

    assert ActivationFacts(lamp_arm, record, "v1", None).migrated_gate_version(marker) == version


def test_the_preview_shows_the_phase_and_the_states_of_the_commitments_it_would_add(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    _legacy_approach(lamp_arm)
    record = _record(lamp_arm)
    facts = ActivationFacts(lamp_arm, record, "v1", current_item_states(lamp_arm, record))

    shown = preview(lamp_arm, hybrid_flow.flow, facts)

    assert shown.phase.id == "choose"  # type: ignore[union-attr]
    assert [(c.kind.value, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [  # type: ignore[union-attr]
        ("approach", "v1", "DR-030", "DR-030")
    ]
    assert [(s.decision, s.current, s.stale, s.unconfirmed) for s in shown.states.states] == [  # type: ignore[union-attr]
        ("DR-030", False, None, True)
    ]
    assert shown.states.version == "v1"  # type: ignore[union-attr]


def _legacy_approach(root: Path) -> None:
    """A prototype layout_freeze approval on v1 with the record's items as its scope."""
    scope = item_scope(root, _record(root))
    items = [{"kind": i.kind.value, "id": i.id, "fingerprint": i.fingerprint} for i in scope.items]
    front = {
        "id": "DR-030",
        "kind": "gate",
        "title": "layout approved",
        "date": "2026-12-01",
        "status": "approved",
        "gate": "layout_freeze",
        "stage": "layout",
        "version": "v1",
        "approval": {"channel": "chat", "by": OWNER, "quote": "Layout is right."},
        "scope": {"items": items},
    }
    path, text = render_new_decision(
        Decision("layout-approved", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")


# --- the transition reads them (FR-069, FR-070) ------------------------------------------------------------------


def test_the_transition_gives_the_gates_each_versions_routed_findings(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failed_route(lamp_arm, build(lamp_arm, carried=("route",)))
    call = replace(_state(lamp_arm, hybrid_flow), version="v1")

    assert transition_module._load(call) is None

    findings = call.sealed["v1"].version.findings
    assert findings is not None
    assert [(f.id, f.activity, f.attempts) for f in findings.items] == [
        ("route_open", "parts/cad-dfm-reviewer", None)
    ]


def test_the_transition_reads_the_item_states_only_for_a_record_that_holds_commitments(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    build(lamp_arm)
    plain = _state(lamp_arm, hybrid_flow)
    assert transition_module._load(plain) is None
    assert plain.context is not None and plain.context.states is None

    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    committed = _state(lamp_arm, hybrid_flow)
    assert transition_module._load(committed) is None

    assert committed.context is not None and committed.context.states is not None
    (found,) = [
        c for c in committed.context.states.states if c.id == "REQ-001" and c.kind.value == "requirement"
    ]
    assert found.status.value == "approved"


# --- the record and sealed files of a version (FR-075, `ActivationFacts`) ----------------------------------------

V1 = ".benchhand/sealed/versions/v1"


def test_the_migration_reads_the_record_a_sealed_version_was_built_from(lamp_arm: Path) -> None:
    build(lamp_arm)
    was = _edit_requirement(lamp_arm, HEAVIER)
    facts = ActivationFacts(lamp_arm, _record(lamp_arm), "v1", None)

    built = facts.version_record("v1")

    assert built is not None
    assert built.requirements.requirements[0].text == was != HEAVIER
    assert facts.version_record("v2") is None


def test_the_migration_reads_no_record_of_a_version_only_under_hw(lamp_arm: Path) -> None:
    build_legacy(lamp_arm)

    assert ActivationFacts(lamp_arm, _record(lamp_arm), "v1", None).version_record("v1") is None


def _evidence_files(root: Path) -> dict[str, str]:
    """The files of the evidence the assessment judges on the lamp-arm record, each with its sha256."""
    return {path: sha256(root / path) for path in FREEZE_EVIDENCE}


# The acceptance inventory of the lamp-arm record with no check bundle: the source artifacts the record names.
FREEZE_EVIDENCE = (
    "design/parts/LMP-0010/sources/lampholder-insert-requirement.md",
    "design/verification.csv",
)


@pytest.mark.parametrize("kind", [CommitmentKind.freeze, CommitmentKind.issue])
def test_a_freezes_or_issues_basis_is_the_sealed_files_of_its_version_and_evidence(
    lamp_arm: Path, kind: CommitmentKind
) -> None:
    manifest_sha256 = build(lamp_arm)
    listed = json.loads((lamp_arm / V1 / "manifest.json").read_text(encoding="utf-8"))["files"]

    basis = ActivationFacts(lamp_arm, _record(lamp_arm), "v1", None).sealed_basis(kind, "v1")

    assert basis is not None
    found = {entry.item: entry.sha256 for entry in basis}
    assert [entry.item for entry in basis] == sorted(found)
    assert found == {
        f"{V1}/manifest.json": manifest_sha256,
        **{f"{V1}/{rel}": digest for rel, digest in listed.items()},
        **_evidence_files(lamp_arm),
    }


def _collide(root: Path, label: str) -> None:
    """A second seal of `label`: a claim file naming another manifest than its folder's."""
    claim = {"version": label, "manifest_sha256": "c" * 64, "build_digest": "d" * 64}
    path = root / f".benchhand/sealed/versions/{label}.{'c' * 12}.claim.json"
    path.write_text(json.dumps(claim), encoding="utf-8")


@pytest.mark.parametrize(
    ("setup", "kind"),
    [
        pytest.param(lambda root: build(root), CommitmentKind.brief, id="a-named-kind"),
        pytest.param(lambda root: build(root, "v2"), CommitmentKind.freeze, id="no-such-version"),
        pytest.param(lambda root: build_legacy(root), CommitmentKind.freeze, id="only-under-hw"),
        pytest.param(
            lambda root: (build(root), _collide(root, "v1")), CommitmentKind.freeze, id="collided-label"
        ),
        pytest.param(
            lambda root: (build(root), (root / V1 / "record/requirements.yaml").write_text("{}\n")),
            CommitmentKind.issue,
            id="folder-changed",
        ),
    ],
)
def test_a_freeze_on_a_version_whose_sealed_files_do_not_read_has_no_basis(
    lamp_arm: Path, setup: Any, kind: CommitmentKind
) -> None:
    setup(lamp_arm)

    assert ActivationFacts(lamp_arm, _record(lamp_arm), "v1", None).sealed_basis(kind, "v1") is None
