# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate state and the slot activations, on the reference lamp-arm record (spec 001, research R2, R10; data-model.md,
"Flow activation" and "State transitions"; FR-012, FR-015, FR-017, FR-060; SC-009)."""

from __future__ import annotations

import inspect
import json
import re
import shutil
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.flow.activation_schema import (
    ConceptHandoffFacts,
    CritiqueFacts,
    CritiqueFindings,
    LightReviewFacts,
    LightReviewFinding,
    LightReviewFindings,
    ReviewReturn,
)
from benchhand_contracts.models.flow.flow_schema import FlowEdge, TransitionRequest
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_core.cel import CelHost, CheckedProgram, Evaluation, Program
from benchhand_core.flow import activation, facts
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    edge_activation,
    gate_activation,
    gate_context,
    read_sealed_version,
)
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.decisions import RecordStoreDecisionWriter
from benchhand_core.flow.definition import FlowLoad, LoadedFlow
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.gates import DerivedGate, previous_human_gate
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.policy import EffectivePolicy, PolicyService
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.store import render_new_decision
from pydantic import ValidationError
from record.evidence.conftest import build, seal

from .conftest import PROTOTYPE_FLOW, SyntaxOnlyCel, flow_source, verified_bundles

ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
GATE_STATE = "https://benchhand.github.io/benchhand/contracts/flow/gate-state.schema.json"
STAGE_OF = {"intent": "intent", "layout_freeze": "layout", "parts": "parts", "detail": "detail"}


@pytest.fixture
def flow(flow_folder: Path) -> LoadedFlow:
    load = load_flow(flow_source(flow_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(flow_folder))
    assert load.flow is not None, load.issues
    return load.flow


def _shipped(name: str) -> LoadedFlow:
    # STUB(bhn-6dy): the prototype's rule lists stand in for spec 002's shipped lists and bundles.
    source = (files("benchhand_core.flow") / "data" / name).read_bytes()
    load = load_flow(source, cel=SyntaxOnlyCel(), rule_lists=verified_bundles(PROTOTYPE_FLOW))
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def shipped_flow() -> LoadedFlow:
    """The shipped flow.yaml, the pinned legacy profile whose predicates the late-fact stubs must fail."""
    return _shipped("flow.yaml")


def _decide(root: Path, number: int, gate: str, status: str, **fields: Any) -> None:
    """Write gate decision DR-<number> on v1, with any other front-matter `fields` (`version=None` for none), as
    the record store renders a new one. Only an approval carries the user's approval; a VOID names in
    `supersedes` the decision it withdraws."""
    front: dict[str, Any] = {
        "id": f"DR-{number:03d}",
        "kind": "gate",
        "title": f"{gate} {status}",
        "date": "2026-12-01",
        "status": status,
        "gate": gate,
        "stage": STAGE_OF.get(gate, gate),
    }
    front.update({"version": "v1", **fields})
    front = {key: value for key, value in front.items() if value is not None}
    if status == "approved":
        front["approval"] = {"channel": "chat", "by": "owner", "quote": f"{status} {gate}"}
    path, text = render_new_decision(
        Decision(f"{gate.replace('_', '-')}-{status}", GateDecision.model_validate(front), "Body.\n")
    )
    (root / path).write_text(text, encoding="utf-8")


def _packet(record: Record, result: str) -> dict[str, Any]:
    """A manufacturing-check-result for LMP-0001's CAD readback, the record's own obligation, with `result`."""
    obligations = {o.id: as_json(o) for o in required_checks(view(record)).obligations}
    readback = obligations["cad.readback@LMP-0001"]
    return {
        "schema_version": 1,
        "record_version": record.product.record_version,
        "producer": "TST producer 1.0",
        "scope": [{"PN": "LMP-0001"}],
        "expected": [readback],
        "outcomes": [
            {"obligation": readback["id"], "outcome": result, "method": "TST", "coverage": "the STEP"}
        ],
        "findings": [],
        "dependencies": {"geometry": "a" * 64},
        "complete": True,
        "result": result,
    }


def _bundle(root: Path, version: str, name: str, data: dict[str, Any], version_sha: str | None) -> None:
    """Write hw/checks/<version>/<name>/result.json, sealed to `version_sha`; None leaves it staged, unsealed."""
    bundle = root / "hw" / "checks" / version / name
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    if version_sha is not None:
        seal(bundle, version_manifest_sha256=version_sha)


def _record(root: Path) -> Record:
    read = read_evaluation_record(root)
    assert read.record is not None, read.findings
    return read.record


def _sealed(root: Path, record: Record, *labels: str) -> dict[str, SealedVersion]:
    sealed = {label: read_sealed_version(root, record, label, legacy_record=True) for label in labels}
    return {label: s for label, s in sealed.items() if s is not None}


def _derive(root: Path, flow: LoadedFlow, reader: FactReader, *labels: str) -> GateContext:
    """The gate context of one call on the record at `root`, its versions `labels` and the late facts `reader`."""
    record = _record(root)
    inputs = GateInputs(flow, record, _policy(root, flow), reader)
    return gate_context(inputs, SyntaxOnlyCel(), _sealed(root, record, *labels))


def _gates(
    root: Path, flow: LoadedFlow, reader: FactReader | None = None, *labels: str
) -> dict[str, DerivedGate]:
    return {gate.id: gate for gate in _derive(root, flow, reader or NoLateFacts(), *labels).gates}


def _policy(root: Path, flow: LoadedFlow) -> EffectivePolicy:
    load = PolicyService(WriteBoundary(root, RecordStoreDecisionWriter()), flow.flow).load()
    assert load.policy is not None, load.findings
    return load.policy


def _valid(model: str, built: ContractModel) -> dict[str, object]:
    data = bindings(built)
    found = violations(f"{ACTIVATION}#/$defs/{model}", data)
    assert found == [], [str(violation) for violation in found]
    return data


# --- gate state ----------------------------------------------------------------------------------------------


def test_a_gate_with_no_decision_is_open(lamp_arm: Path, flow: LoadedFlow) -> None:
    gates = _gates(lamp_arm, flow)

    assert {gate.state for gate in gates.values()} == {"open"}
    assert (
        violations(GATE_STATE, gates["layout_freeze"].contract().model_dump(mode="json", exclude_none=True))
        == []
    )


def test_a_provisional_decision_without_a_full_check_is_provisional(lamp_arm: Path, flow: LoadedFlow) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")

    gate = _gates(lamp_arm, flow, None, "v1")["layout_freeze"]

    assert (gate.state, gate.version, gate.decision) == ("provisional", "v1", "DR-011")


def test_a_passing_full_check_on_the_provisional_version_is_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"


def test_an_unknown_full_check_is_not_full_passed_while_the_full_step_holds(
    flow_folder: Path, lamp_arm: Path
) -> None:
    # A full step that only checks the packet is there holds on an unknown result.
    text = flow_source(flow_folder).decode()
    presence = text.replace(
        '      full:\n        - full_check.status == "pass"',
        "      full:\n        - has(full_check.status)",
        1,
    )
    assert presence != text
    (flow_folder / "flow.yaml").write_text(presence, encoding="utf-8")
    load = load_flow(flow_source(flow_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(flow_folder))
    assert load.flow is not None, load.issues
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "unknown"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    data = bindings(gate_activation(_context(lamp_arm, load.flow, NoLateFacts()), "layout_freeze", sealed))

    assert _holds(load.flow, "layout_freeze", "full", data, "has(full_check.status)")
    assert _gates(lamp_arm, load.flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_passing_full_check_of_another_version_is_not_full_passed(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    record = _record(lamp_arm)
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    # A passing v2 packet, indexed under the provisional decision's v1.
    mislabelled = replace(sealed, full_check=sealed.full_check.model_copy(update={"version": "v2"}))
    inputs = GateInputs(flow, record, _policy(lamp_arm, flow), NoLateFacts())
    context = gate_context(inputs, SyntaxOnlyCel(), {"v1": mislabelled})
    data = bindings(gate_activation(context, "layout_freeze", mislabelled))

    assert _holds(flow, "layout_freeze", "full", data, "full_check.status")
    assert {gate.id: gate.state for gate in context.gates}["layout_freeze"] == "provisional"


def test_an_approved_decision_for_the_gate_edge_is_approved(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})

    gate = _gates(lamp_arm, flow)["intent"]

    assert (gate.state, gate.approved, gate.facts().approved) == ("approved", True, True)


def test_an_approved_decision_with_no_transition_keeps_its_state_and_approves_no_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-063: a gate decision in the record/decision 2.0.0 shape keeps its status in the gate's history, and the
    # engine infers no edge from its gate name.
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    context = _derive(lamp_arm, flow, NoLateFacts())
    gate = {gate.id: gate for gate in context.gates}["intent"]
    judged = _approved_on(context, "intent", ("intent", "specify"))

    assert (gate.state, gate.approved, gate.facts().approved, judged) == ("approved", False, False, False)


def test_the_release_decision_with_no_transition_is_approved(lamp_arm: Path, flow: LoadedFlow) -> None:
    # FR-054: the release gate sits on no edge, so its decision carries no transition and approves it.
    _decide(lamp_arm, 11, "release", "approved", version=None)
    context = _derive(lamp_arm, flow, NoLateFacts())

    assert {gate.id: gate for gate in context.gates}["release"].approved
    assert _approved_on(context, "release", None)


def test_a_decision_with_no_transition_does_not_approve_a_non_release_gate_on_no_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-017, FR-057: only the release gate, on no edge at the last stage, is approved with no transition. A
    # variant gate the flow puts on no edge approves nothing, in the activation's gates and as prev_human_gate.
    edgeless_variant = replace(
        flow,
        flow=flow.flow.model_copy(
            update={"edges": [edge for edge in flow.flow.edges if edge.gate != "variant"]}
        ),
    )
    _decide(lamp_arm, 11, "variant", "approved", version=None, stage="concept")
    context = _derive(lamp_arm, edgeless_variant, NoLateFacts())
    activation = gate_activation(context, "layout_freeze", edge=("layout", "parts"))
    item = next(item for item in activation.gates.items if item.id == "variant")
    previous = activation.prev_human_gate

    assert {gate.id: gate for gate in context.gates}["variant"].state == "approved"
    assert not item.approved
    assert previous is not None and (previous.id, previous.approved) == ("variant", False)


def _with_edge(flow: LoadedFlow, edge: dict[str, str]) -> LoadedFlow:
    """`flow` with one more declared edge."""
    return replace(
        flow, flow=flow.flow.model_copy(update={"edges": [*flow.flow.edges, FlowEdge.model_validate(edge)]})
    )


def _approved_on(context: GateContext, gate_id: str, edge: tuple[str, str] | None) -> bool:
    """Whether `gate_id` reads approved in `gates` of its own activation judging `edge`."""
    items = gate_activation(context, gate_id, edge=edge).gates.items
    return next(item for item in items if item.id == gate_id).approved


def test_a_decision_for_one_edge_through_a_gate_does_not_approve_another_edge_through_it(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # FR-017: layout_freeze passes layout to parts, and here also layout to detail.
    two_edges = _with_edge(flow, {"from": "layout", "to": "detail", "gate": "layout_freeze"})
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    context = _derive(lamp_arm, two_edges, NoLateFacts())

    assert _approved_on(context, "layout_freeze", ("layout", "parts"))
    assert not _approved_on(context, "layout_freeze", ("layout", "detail"))
    assert not _approved_on(context, "layout_freeze", None)
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and (previous.id, previous.approved) == ("layout_freeze", True)


def test_approving_another_edge_through_a_gate_moves_its_approval_to_that_edge(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    # The gate rests on its latest decision: the approval of layout to detail leaves layout to parts unapproved.
    two_edges = _with_edge(flow, {"from": "layout", "to": "detail", "gate": "layout_freeze"})
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 12, "layout_freeze", "approved", transition={"from": "layout", "to": "detail"})
    context = _derive(lamp_arm, two_edges, NoLateFacts())

    assert not _approved_on(context, "layout_freeze", ("layout", "parts"))
    assert _approved_on(context, "layout_freeze", ("layout", "detail"))


@pytest.mark.parametrize(
    ("approved_first", "supersedes", "state"),
    [(False, None, "open"), (True, None, "approved"), (True, ["DR-011"], "approved")],
    ids=["alone", "after an approval", "superseding the approval"],
)
def test_a_provisional_decision_on_a_single_human_gate_is_ignored(
    lamp_arm: Path, shipped_flow: LoadedFlow, approved_first: bool, supersedes: list[str] | None, state: str
) -> None:
    sha = build(lamp_arm)
    if approved_first:
        _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "intent", "provisional", supersedes=supersedes)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)

    # intent has no full step: its provisional decision on v1, with a passing full packet there, promotes nothing.
    gate = _gates(lamp_arm, shipped_flow, None, "v1")["intent"]

    assert gate.state == state


def test_a_void_decision_is_void(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "layout_freeze", "approved")
    _decide(lamp_arm, 12, "layout_freeze", "void", supersedes=["DR-011"])

    assert _gates(lamp_arm, flow)["layout_freeze"].state == "void"


def test_a_failing_full_check_is_a_pending_void_before_any_void_is_written(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)

    gate = _gates(lamp_arm, flow, None, "v1")["layout_freeze"]

    assert (gate.state, gate.version, gate.decision) == ("void", "v1", None)


class _MajorReview(NoLateFacts):
    def light_reviews(self, version: str) -> LightReviewFacts | None:
        return LightReviewFacts(findings=LightReviewFindings(items=[LightReviewFinding(severity="major")]))


def test_a_major_light_review_finding_is_a_pending_void(lamp_arm: Path, flow: LoadedFlow) -> None:
    _decide(lamp_arm, 11, "layout_freeze", "provisional")

    assert _gates(lamp_arm, flow, _MajorReview())["layout_freeze"].state == "void"


def test_a_full_check_on_another_version_does_not_count(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm)
    build(lamp_arm, "v2")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "layout_freeze", "provisional", version="v2")
    record = _record(lamp_arm)

    v2 = read_sealed_version(lamp_arm, record, "v2", legacy_record=True)
    gate = _gates(lamp_arm, flow, None, "v1", "v2")["layout_freeze"]

    assert v2 is not None
    assert v2.full_check is None
    assert (gate.state, gate.version) == ("provisional", "v2")


def test_staged_check_results_that_no_seal_carries_do_not_count(lamp_arm: Path, flow: LoadedFlow) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(record, "pass"), None)
    _bundle(lamp_arm, "v1", "cad", _packet(record, "pass"), None)

    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)

    assert sealed is not None
    assert (sealed.full_check, sealed.version.fast_checks) == (None, [])
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


@pytest.mark.parametrize("supersedes", [None, ["DR-015"]], ids=["alongside the VOID", "superseding the VOID"])
def test_a_void_reopens_the_stages_its_void_scope_selects(
    lamp_arm: Path, flow: LoadedFlow, supersedes: list[str] | None
) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "approved", version="v1")
    _decide(lamp_arm, 13, "parts", "approved", version="v1")
    _decide(lamp_arm, 14, "detail", "approved", version="v2")
    before = _gates(lamp_arm, flow)
    _decide(lamp_arm, 15, "layout_freeze", "void", version="v1", supersedes=["DR-012"])

    after = _gates(lamp_arm, flow)

    assert {gate: before[gate].state for gate in STAGE_OF} == dict.fromkeys(STAGE_OF, "approved")
    # parts is built on the voided v1 and reopens; detail is built on v2 and intent is an earlier stage.
    assert {gate: after[gate].state for gate in STAGE_OF} == {
        "intent": "approved",
        "layout_freeze": "void",
        "parts": "open",
        "detail": "approved",
    }

    _decide(lamp_arm, 16, "layout_freeze", "approved", version="v2", supersedes=supersedes)
    reapproved = _gates(lamp_arm, flow)

    # Re-approving layout restores no downstream approval, even when it supersedes the VOID: the VOID reopened
    # parts at its place in the replay, and parts v1 stays open until a decision of its own.
    assert {gate: reapproved[gate].state for gate in STAGE_OF} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "open",
        "detail": "approved",
    }
    previous = previous_human_gate(tuple(reapproved.values()), "detail")
    assert previous is not None
    assert (previous.id, previous.approved) == ("parts", False)

    _decide(lamp_arm, 17, "parts", "approved", version="v2")

    assert _gates(lamp_arm, flow)["parts"].state == "approved"


def test_an_ignored_provisional_decision_on_another_gate_leaves_the_activation_its_provisional(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _decide(lamp_arm, 12, "intent", "provisional", supersedes=["DR-011"])
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None

    # The intent decision counts for nothing, so it supersedes nothing: the replay and the activation both keep
    # DR-011, which the layout human step's approval must cite.
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert _gates(lamp_arm, shipped_flow, None, "v1")["layout_freeze"].state == "full_passed"
    assert data["provisional"] == {"id": "DR-011"}


def test_a_void_superseded_by_a_decision_on_another_gate_still_voids_its_own_gate(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "approved", version="v1")
    _decide(lamp_arm, 13, "layout_freeze", "approved", version="v2")
    _decide(lamp_arm, 14, "layout_freeze", "void", version="v2", supersedes=["DR-013"])
    _decide(lamp_arm, 15, "parts", "approved", version="v2", supersedes=["DR-014"])

    # Nothing re-approved layout: the VOID still stands on its own gate, though a parts decision names it.
    assert _gates(lamp_arm, flow)["layout_freeze"].state == "void"


@pytest.mark.parametrize("arrival", ["failing full check", "MAJOR light-review finding"])
def test_a_failure_that_arrives_after_approval_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow, arrival: str
) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "approved")
    _decide(lamp_arm, 12, "parts", "approved")
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "approved"
    reader: FactReader = NoLateFacts()
    if arrival == "failing full check":
        _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    else:
        reader = _MajorReview()

    gates = _gates(lamp_arm, flow, reader, "v1")

    assert (gates["layout_freeze"].state, gates["layout_freeze"].version) == ("void", "v1")
    assert gates["layout_freeze"].decision is None
    assert gates["parts"].state == "open"  # built on the voided v1


def test_deleting_state_and_caches_changes_no_derived_state(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    state = lamp_arm / ".benchhand"
    state.mkdir(exist_ok=True)
    (state / "state.sqlite").write_bytes(b"")
    before = _gates(lamp_arm, flow, None, "v1")

    shutil.rmtree(state)
    after = _gates(lamp_arm, flow, None, "v1")

    assert after == before
    assert (after["intent"].state, after["layout_freeze"].state) == ("approved", "full_passed")


# --- activations ---------------------------------------------------------------------------------------------


def _context(root: Path, flow: LoadedFlow, reader: FactReader) -> GateContext:
    return _derive(root, flow, reader)


def _request(quote: str | None = None, **fields: Any) -> TransitionRequest:
    """A transition request; with `quote`, it carries the user's approval in chat with those words."""
    approval = (
        {"approval": {"channel": "chat", "by": "the user", "quote": quote}} if quote is not None else {}
    )
    return TransitionRequest.model_validate({**approval, **fields})


def test_each_built_activation_validates_against_flow_activation(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm)
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "cad", _packet(record, "pass"), sha)
    _bundle(lamp_arm, "v1", "full", _packet(record, "pass"), sha)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    context = _context(lamp_arm, flow, NoLateFacts())
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None

    gate = _valid("GateActivation", gate_activation(context, "layout_freeze", sealed, _request(quote="yes")))
    _valid("GateActivation", gate_activation(context, "intent"))
    edge = _valid("EdgeActivation", edge_activation(context.record, context.facts))

    assert gate["version"] == {
        "label": "v1",
        "manifest_sha256": sha,
        "fast_checks": [{"id": "cad", "status": "pass", "current": True}],
        "drawings": [{"id": "drawings.not_assessed", "published": False}],
        "failed": [],
        "outputs": [],
        "expected_checks": [],
        "results": [],
    }
    assert gate["full_check"] == {
        "status": "pass",
        "version": "v1",
        "cases": [],
        "sweep": {"unproved_intervals": ["sweep.not_assessed"]},
    }
    assert gate["provisional"] == {"id": "DR-011"}
    assert gate["prev_human_gate"] == {"id": "variant", "kind": "single-human", "approved": False}
    assert (gate["light_review"], edge["critique"]) == ({}, {})


@pytest.mark.parametrize(
    ("fields", "approved"),
    [
        ({"quote": "Yes, approve it."}, True),
        ({}, False),  # an empty answer: no words of the user's
        ({"decision": "void", "quote": "No, not this one."}, False),  # declined
    ],
)
def test_only_an_approval_with_the_users_words_reads_approved(
    lamp_arm: Path, flow: LoadedFlow, fields: dict[str, Any], approved: bool
) -> None:
    built = gate_activation(_context(lamp_arm, flow, NoLateFacts()), "intent", request=_request(**fields))

    assert built.answer is not None
    assert (built.answer.present, built.answer.approved) == (True, approved)


def test_a_blank_answer_never_reaches_the_activation() -> None:
    with pytest.raises(ValidationError):
        _request(quote="   ")


def _passes(flow: LoadedFlow, gate: str, step: str, data: dict[str, object], text: str) -> bool:
    requirement = next(r for r in flow.requirements(gate, step) if r.expression == text)
    try:
        return SyntaxOnlyCel().eval(requirement.program, data) is True
    except RuntimeError:
        return False


def test_the_default_fact_reader_gives_no_late_fact_and_a_requirement_on_one_fails(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    reader = NoLateFacts()
    data = _valid("GateActivation", gate_activation(_context(lamp_arm, flow, reader), "variant"))

    assert (
        reader.concept_handoff(),
        reader.light_reviews("v1"),
        reader.critique(),
        reader.selection_current(),
    ) == (
        None,
        None,
        None,
        None,
    )
    assert "STUB(bhn-e3aj)" in inspect.getsource(facts.NoLateFacts)
    assert "handoff" not in data["record"]["concept"]  # type: ignore[index]
    assert not _passes(flow, "variant", "human", data, "record.concept.handoff.checked")


def test_flow_activation_selection_facts_gains_an_optional_boolean_current() -> None:
    """flow/activation 0.7.0: SelectionFacts.current is an optional boolean, not a Presence (spec 013, FR-074)."""
    selection = schema_at(f"{ACTIVATION}#/$defs/SelectionFacts")

    assert schema_at(ACTIVATION)["x-version"] == "0.7.0"
    assert (selection["required"], selection["properties"]["current"]["type"]) == (["decision"], "boolean")
    assert violations(f"{ACTIVATION}#/$defs/SelectionFacts", {"decision": {"present": True}}) == []
    assert (
        violations(f"{ACTIVATION}#/$defs/SelectionFacts", {"decision": {"present": True}, "current": True})
        == []
    )
    assert (
        violations(
            f"{ACTIVATION}#/$defs/SelectionFacts",
            {"decision": {"present": True}, "current": {"present": True}},
        )
        != []
    )


class _SelectionCurrency(NoLateFacts):
    """A producer's selection-currency fact, as spec 013's B1 gives it."""

    def __init__(self, current: bool) -> None:
        self.current = current

    def selection_current(self) -> bool | None:
        return self.current


# The has()-guarded read every rule on the currency fact makes (spec 001, FR-060; spec 013, FR-074).
_CURRENT = "has(record.selection.current) && record.selection.current"
# The CEL host types each slot of flow.yaml by its packaged scope, as the engine's checker of record (spec 002).
_HOST_SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.stage_check: "flow.stage_check",
}


def _host_load(host: CelHost, rule: str) -> FlowLoad:
    """The shipped flow.yaml with `rule` added to the layout_freeze gate's provisional step, loaded with the CEL
    host as its checker."""
    data = yaml.safe_load((files("benchhand_core.flow") / "data" / "flow.yaml").read_bytes())
    (gate,) = [gate for gate in data["gates"] if gate["id"] == "layout_freeze"]
    gate["requires"]["provisional"].append(rule)
    # STUB(bhn-6dy): the prototype's rule lists stand in for spec 002's shipped lists and bundles.
    source = yaml.safe_dump(data, sort_keys=False).encode()
    return load_flow(source, cel=cast(FlowCel, host), rule_lists=verified_bundles(PROTOTYPE_FLOW))


def _host_program(host: CelHost, load: FlowLoad, rule: str) -> Program:
    assert load.flow is not None, load.issues
    (requirement,) = [
        r for r in load.flow.requirements("layout_freeze", "provisional") if r.expression == rule
    ]
    assert isinstance(requirement.program, CheckedProgram)
    return host.program("flow.gate", requirement.program)


@pytest.mark.parametrize(
    "rule",
    [
        "!record.selection.current",
        "record.selection.current",
        "has(record.selection.current) || !record.selection.current",
        "!has(record.selection.current) ? !record.selection.current : false",
        "has(record.selection.decision) && !record.selection.current",
    ],
)
def test_the_loader_refuses_an_unguarded_read_of_the_selection_currency_fact(rule: str) -> None:
    """On the CEL host, a typed read of the absent fact gives false, so `!record.selection.current` would pass.
    The presence lint refuses each read no has() of its own path guards, and the load stops (spec 002, FR-031)."""
    load = _host_load(CelHost(_HOST_SCOPES), rule)

    assert load.flow is None
    assert [issue.code for issue in load.issues] == ["cel.presence.unguarded"]
    assert load.issues[0].pointer.startswith("/gates/")
    assert load.issues[0].pointer.endswith("/requires/provisional/3")


@pytest.mark.parametrize(
    ("rule", "holds"),
    [
        (_CURRENT, (False, False, True)),
        ("has(record.selection.current) && !record.selection.current", (False, True, False)),
    ],
)
def test_a_guarded_read_of_the_selection_currency_fact_loads_and_evaluates_on_the_cel_host(
    lamp_arm: Path, flow: LoadedFlow, rule: str, holds: tuple[bool, bool, bool]
) -> None:
    """A rule whose read has() guards loads on the CEL host, and evaluates on a valid gate activation the builder
    gives with the fact absent, false and true. The `&&` guard gives false on an absent fact, never true, so a
    negated read fails closed."""
    host = CelHost(_HOST_SCOPES)
    program = _host_program(host, _host_load(host, rule), rule)
    readers = (NoLateFacts(), _SelectionCurrency(False), _SelectionCurrency(True))

    for reader, expected in zip(readers, holds, strict=True):
        gate = _valid("GateActivation", gate_activation(_context(lamp_arm, flow, reader), "layout_freeze"))
        assert host.eval(program, gate) == Evaluation(expected, None), reader


@pytest.mark.parametrize(
    ("reader", "holds"),
    [(NoLateFacts(), False), (_SelectionCurrency(False), False), (_SelectionCurrency(True), True)],
)
def test_an_absent_selection_currency_fact_fails_each_rule_that_reads_it(
    lamp_arm: Path, flow: LoadedFlow, reader: FactReader, holds: bool
) -> None:
    """The fact is read through FactReader.selection_current(). Absent, it is left out of the gate and edge
    activations, so a rule that reads it fails closed on both; only a producer's true passes it. Both run through
    the CEL host: the gate requirement as the loader checked it into the shipped flow, on the builder's gate
    activation, whose absent optional variables (version, answer and the rest) the host leaves unbound."""
    context = _context(lamp_arm, flow, reader)
    gate = _valid("GateActivation", gate_activation(context, "layout_freeze"))
    edge = _valid("EdgeActivation", edge_activation(context.record, reader))
    host = CelHost(_HOST_SCOPES)
    gate_program = _host_program(host, _host_load(host, _CURRENT), _CURRENT)
    edge_rule = host.check(ScopeSlot.edge_guard, _CURRENT)
    assert edge_rule.issues == ()
    assert edge_rule.program is not None

    expected: dict[str, object] = {"decision": {"present": False}}
    if reader.selection_current() is not None:
        expected["current"] = holds
    assert gate["record"]["selection"] == edge["record"]["selection"] == expected  # type: ignore[index]
    assert "version" not in gate
    assert host.eval(gate_program, gate) == Evaluation(holds, None)
    assert host.eval(host.program("flow.edge", edge_rule.program), edge) == Evaluation(holds, None)


def test_the_version_reader_carries_its_stub_marker() -> None:
    assert "STUB(bhn-2pbd)" in inspect.getsource(activation.read_sealed_version)
    assert "STUB(bhn-2pbd)" in inspect.getsource(activation.sealed_version)


def _holds(flow: LoadedFlow, gate: str, step: str, data: dict[str, object], fragment: str) -> bool:
    """Whether the one requirement of `step` of `gate` whose text holds `fragment` holds on `data`."""
    (text,) = [r.expression for r in flow.requirements(gate, step) if fragment in r.expression]
    return _passes(flow, gate, step, data, text)


def _passing_full_check(root: Path, gate: str) -> SealedVersion:
    """Built v1 with a sealed, passing full packet, and a provisional decision of `gate` on it."""
    sha = build(root)
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)
    _decide(root, 11, gate, "provisional")
    sealed = read_sealed_version(root, _record(root), "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    return sealed


def test_a_passing_full_packet_is_not_full_passed_while_the_full_step_fails(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    _passing_full_check(lamp_arm, "parts")

    # The default reader gives neither light review, so parts' full step doesn't hold.
    assert _gates(lamp_arm, shipped_flow, None, "v1")["parts"].state == "provisional"
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "full_passed"


def test_the_specify_to_concept_edge_is_refused_while_the_profile_check_is_unavailable(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    data = _valid("EdgeActivation", edge_activation(_record(lamp_arm), NoLateFacts()))
    (index,) = [i for i, e in enumerate(shipped_flow.flow.edges) if (e.from_, e.to) == ("specify", "concept")]

    record = data["record"]
    assert isinstance(record, dict)
    assert (len(record["requirements"]) > 0, record["interfaces"]) == (True, {"present": True})
    assert record["profile"] == {"findings": [{"code": "flow.profile.unavailable"}]}
    assert "STUB(bhn-bdbzh)" in inspect.getsource(activation)
    assert SyntaxOnlyCel().eval(shipped_flow.program(f"/edges/{index}/guard"), data) is False


def test_a_sweep_not_assessed_refuses_the_human_step(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    sealed = _passing_full_check(lamp_arm, "layout_freeze")
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert _holds(shipped_flow, "layout_freeze", "human", data, "full_check.status")
    assert not _holds(shipped_flow, "layout_freeze", "human", data, "unproved_intervals")


CITES_PROVISIONAL = "provisional.id in answer.cites"


def test_an_approval_cites_the_provisional_the_activation_resolves(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    # The request names no provisional decision (spec 012, FR-010): the activation cites the one it resolves by
    # gate and version, and the shipped staged human step's answer requirement holds on it.
    sealed = _passing_full_check(lamp_arm, "layout_freeze")
    context = _context(lamp_arm, shipped_flow, NoLateFacts())
    built = gate_activation(context, "layout_freeze", sealed, _request(quote="Yes, freeze the layout."))
    data = _valid("GateActivation", built)

    assert built.answer is not None and built.answer.cites == ["DR-011"]
    assert _holds(shipped_flow, "layout_freeze", "human", data, CITES_PROVISIONAL)


def test_an_approval_with_no_resolved_provisional_cites_nothing_and_fails_closed(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None
    context = _context(lamp_arm, shipped_flow, NoLateFacts())
    built = gate_activation(context, "layout_freeze", sealed, _request(quote="Yes, freeze the layout."))
    data = _valid("GateActivation", built)

    assert built.answer is not None and (built.answer.approved, built.answer.cites) == (True, [])
    assert built.provisional is None
    assert not _holds(shipped_flow, "layout_freeze", "human", data, CITES_PROVISIONAL)


def test_drawings_not_assessed_refuse_the_detail_full_step(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    sealed = _passing_full_check(lamp_arm, "detail")
    data = _valid(
        "GateActivation", gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "detail", sealed)
    )

    assert _holds(shipped_flow, "detail", "full", data, "full_check.status")
    assert not _holds(shipped_flow, "detail", "full", data, "version.drawings")
    assert _gates(lamp_arm, shipped_flow, None, "v1")["detail"].state == "provisional"


# The one read of each placeholder fact that the not-assessed stub fails (activation.py, STUB(bhn-2pbd)).
_PLACEHOLDER_READS = {"version.drawings": ".all(", "full_check.sweep.unproved_intervals": ".size() == 0"}


@pytest.mark.parametrize("profile", ["flow.yaml", "hybrid.yaml"])
def test_no_shipped_step_relies_on_the_presence_of_a_sweep_interval_or_drawing(profile: str) -> None:
    shipped_flow = _shipped(profile)
    # flow/activation requires both facts, so a not-assessed one is a placeholder: a presence-style read such as
    # version.drawings.size() > 0 would hold on it.
    expressions = [
        requirement.expression
        for gate in shipped_flow.flow.gates
        for step in type(gate.requires).model_fields
        if getattr(gate.requires, step) is not None
        for requirement in shipped_flow.requirements(gate.id, step)
    ]

    for fact, read in _PLACEHOLDER_READS.items():
        uses = [text[found.end() :] for text in expressions for found in re.finditer(re.escape(fact), text)]
        assert uses, fact
        assert [use for use in uses if not use.startswith(read)] == [], fact


def test_a_sealed_bundle_whose_name_is_no_check_id_leaves_the_fast_checks_incomplete(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "cad", _packet(record, "pass"), sha)
    _bundle(lamp_arm, "v1", "LMP-0001", _packet(record, "fail"), sha)
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert data["version"]["fast_checks"] == [  # type: ignore[index]
        {"id": "fast_checks.incomplete", "status": "fail", "current": False}
    ]
    assert not _holds(shipped_flow, "layout_freeze", "provisional", data, "version.fast_checks.size()")


class _Synthetic(NoLateFacts):
    """Schema-valid synthetic late facts, as a Phase 4 producer gives them."""

    def concept_handoff(self) -> ConceptHandoffFacts | None:
        return ConceptHandoffFacts(checked=True)

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        returned = ReviewReturn(returned=True)
        return LightReviewFacts(mechanical=returned, dfm=returned, findings=LightReviewFindings(items=[]))

    def critique(self) -> CritiqueFacts | None:
        return CritiqueFacts(findings=CritiqueFindings(items=[]))


def test_a_fact_reader_given_synthetic_parts_puts_them_into_the_activation(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    build(lamp_arm)
    record = _record(lamp_arm)
    context = _context(lamp_arm, flow, _Synthetic())
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert isinstance(sealed, SealedVersion)

    variant = _valid("GateActivation", gate_activation(context, "variant"))
    layout = _valid("GateActivation", gate_activation(context, "layout_freeze", sealed))
    edge = _valid("EdgeActivation", edge_activation(context.record, context.facts))

    assert variant["record"]["concept"] == {"handoff": {"checked": True}}  # type: ignore[index]
    assert _passes(flow, "variant", "human", variant, "record.concept.handoff.checked")
    assert layout["light_review"] == {
        "mechanical": {"returned": True},
        "dfm": {"returned": True},
        "findings": {"items": []},
    }
    assert edge["critique"] == {"findings": {"items": []}}
