# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The facts the flow activation takes from the record, beyond the gates (spec 001, FR-066, FR-069, FR-070, FR-071,
FR-075): the commitment states, the unconfirmed decisions, the routed findings of each version, the phase and the
migration's gate version. Each case builds the activation through `gate_context` and `gate_activation`, as the
transition does, on the reference lamp-arm record."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.decision_schema import CommitmentKind, GateDecision
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    gate_activation,
    gate_context,
    gate_phase,
    read_sealed_version,
    routed_versions,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.basis import basis_from_scope
from benchhand_core.flow.commitment_facts import ActivationFacts, basis_sha256
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.item_states import current_item_states
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.migration import preview
from benchhand_core.record.model import Decision
from benchhand_core.record.store import render_new_decision
from record.evidence.conftest import build_legacy as build
from record.evidence.conftest import seal, sha256
from record.evidence.test_evidence import APPROVED, ROUTE, packet

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles
from .test_approval_scope import hybrid as hybrid  # noqa: F401 - the fixture
from .test_freeze_check import MIGRATED
from .test_obligations import ROUTE_FAIL, _failed_route, _waive, _write_bundle
from .test_transition import _policy, _record, _state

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
    inputs = GateInputs(flow, record, _policy(root, flow), NoLateFacts(), states)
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
    from benchhand_contracts.models.flow.flow_schema import ApprovalScope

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


def test_a_migrated_gate_approval_is_an_unconfirmed_decision_until_a_decision_confirms_it(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-050"]}

    _put(lamp_arm, "DR-060-confirming.md", CONFIRMING)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": UNSCOPED}


def test_an_accepted_design_decision_with_no_accepts_scope_is_an_unconfirmed_decision(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _put(lamp_arm, "DR-051-accepted.md", ACCEPTED)

    assert _activation(lamp_arm, hybrid_flow)["unconfirmed_decisions"] == {"items": [*UNSCOPED, "DR-051"]}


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


# --- the commitment states (FR-068, FR-069) ----------------------------------------------------------------------


def _commitments(root: Path, flow: LoadedFlow) -> list[dict[str, Any]]:
    return _activation(root, flow)["commitments"]["items"]


def test_an_owners_scoped_brief_commitment_on_unchanged_items_is_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])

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


def test_a_changed_requirement_makes_the_brief_stale_and_names_the_item(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm, commitments=[_brief(lamp_arm)])
    path = lamp_arm / "design/requirements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["requirements"][0]["text"] = "The arm holds a lamp of twice the mass."
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, True, False)
    assert (found["changed_count"], found["changed"]) == (1, ["requirement:REQ-001"])


def test_a_commitment_migrated_from_a_legacy_approval_is_unconfirmed_and_never_current(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm) | {"migrated_from": "DR-005"}
    _product(lamp_arm, commitments=[entry])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["current"], found["stale"], found["unconfirmed"]) == (False, False, True)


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


def test_a_freeze_commitment_is_never_current_while_no_sealed_file_is_read(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    entry = _brief(lamp_arm) | {
        "kind": "freeze",
        "basis": [{"item": ".benchhand/sealed/versions/v1/manifest.json", "sha256": "a" * 64}],
    }
    _product(lamp_arm, commitments=[entry])

    (found,) = _commitments(lamp_arm, hybrid_flow)

    assert (found["kind"], found["current"], found["stale"]) == ("freeze", False, False)


# --- the routed findings of a version (FR-070, FR-071) -----------------------------------------------------------


def _findings(root: Path, flow: LoadedFlow, *labels: str) -> list[dict[str, Any]]:
    version = _activation(root, flow, *labels)["version"]
    return version["findings"]["items"]


def _second_version(root: Path) -> None:
    """v2 with the same failing route check as v1."""
    sha = build(root, "v2")
    bundle = root / "hw" / "checks" / "v2" / "route"
    bundle.mkdir(parents=True)
    data = packet(root, {ROUTE: "fail"}, findings=[ROUTE_FAIL])
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal(bundle, version_manifest_sha256=sha)


def test_a_finding_of_the_version_goes_to_the_activity_its_code_routes_to(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm))

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert found == {
        "id": "route_open",
        "code": "route.consistency",
        "obligation": ROUTE,
        "severity": "major",
        "outcome": "fail",
        "producer": {"bundle": "hw/checks/v1/route", "manifest_sha256": sha256(bundle / "manifest.json")},
        "status": "open",
        "activity": "parts/cad-dfm-reviewer",
        "attempts": 1,
    }


def test_a_finding_reads_the_status_and_decision_of_its_effective_disposition(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm))
    _waive(lamp_arm, bundle)

    (found,) = _findings(lamp_arm, hybrid_flow, "v1")

    assert (found["status"], found["decision"]) == ("accepted_waiver", APPROVED)


def test_the_same_finding_on_a_second_version_is_a_second_attempt(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _failed_route(lamp_arm, build(lamp_arm))
    _second_version(lamp_arm)

    (on_v2,) = _findings(lamp_arm, hybrid_flow, "v1", "v2")

    assert (on_v2["activity"], on_v2["attempts"]) == ("parts/cad-dfm-reviewer", 2)


def test_a_version_whose_check_bundle_is_stale_has_no_findings_given(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    bundle = _failed_route(lamp_arm, build(lamp_arm))
    result = bundle / "result.json"
    result.write_text(result.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    version = _activation(lamp_arm, hybrid_flow, "v1")["version"]

    assert "findings" not in version


def test_a_version_with_no_finding_has_an_empty_list(lamp_arm: Path, hybrid_flow: LoadedFlow) -> None:
    sha = build(lamp_arm)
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
    freeze = _brief(lamp_arm) | {
        "kind": "freeze",
        "basis": [{"item": ".benchhand/sealed/versions/v1/manifest.json", "sha256": "a" * 64}],
    }
    _product(lamp_arm, stage="design_freeze", commitments=[freeze])

    assert _phase(lamp_arm, hybrid_flow) == "develop"


# --- the migration's facts (FR-075) ------------------------------------------------------------------------------


def test_the_gate_version_of_a_migrated_approval_is_the_version_the_frozen_marker_names_for_it(
    lamp_arm: Path,
) -> None:
    _put(lamp_arm, "DR-050-migrated.md", MIGRATED)
    frozen = {"version": "v1", "manifest_sha256": "a" * 64, "decision": "DR-050"}
    _product(lamp_arm, frozen=frozen)
    facts = ActivationFacts(_record(lamp_arm), "v1", None)

    assert (facts.migrated_gate_version("DR-050"), facts.migrated_gate_version("DR-051")) == ("v1", None)


def test_the_preview_shows_the_phase_and_the_states_of_the_commitments_it_would_add(
    lamp_arm: Path, hybrid_flow: LoadedFlow
) -> None:
    _product(lamp_arm)
    _legacy_approach(lamp_arm)
    record = _record(lamp_arm)
    facts = ActivationFacts(record, "v1", current_item_states(lamp_arm, record))

    shown = preview(lamp_arm, hybrid_flow.flow, facts)

    assert shown.phase.id == "choose"  # type: ignore[union-attr]
    assert [(c.kind.value, c.version, c.decision, c.migrated_from) for c in shown.commitments] == [  # type: ignore[union-attr]
        ("approach", "v1", "DR-030", "DR-030")
    ]
    assert [(s.decision, s.current, s.stale, s.unconfirmed) for s in shown.states.states] == [  # type: ignore[union-attr]
        ("DR-030", False, False, True)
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
    _failed_route(lamp_arm, build(lamp_arm))
    call = replace(_state(lamp_arm, hybrid_flow), version="v1")

    assert transition_module._load(call) is None

    findings = call.sealed["v1"].version.findings
    assert findings is not None
    assert [(f.id, f.activity, f.attempts) for f in findings.items] == [
        ("route_open", "parts/cad-dfm-reviewer", 1)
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
