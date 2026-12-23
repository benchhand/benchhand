# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate state and the slot activations, and the transition core (spec 001, research R2, R7 to R10; data-model.md,
"Flow activation" and "State transitions"; FR-008 to FR-018, FR-060, FR-072; SC-001, SC-009), on the
reference lamp-arm record. The transition cases start at "the transition"; each runs `transition` on a copy of the
record, through the write boundary and the flow writer, and reads the project back."""

from __future__ import annotations

import errno
import inspect
import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from benchhand_contracts import schema_at, violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import (
    ConceptHandoffFacts,
    CritiqueFacts,
    CritiqueFindings,
    DrawingFacts,
    LightReviewFacts,
    LightReviewFinding,
    LightReviewFindings,
    ProvisionalChecks,
    ReviewReturn,
    SweepFacts,
)
from benchhand_contracts.models.flow.flow_schema import FlowEdge, TransitionApproval, TransitionRequest
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus, RecheckWindow
from benchhand_contracts.models.record.common_schema import Outcome, Stage
from benchhand_contracts.models.record.decision_schema import (
    DesignDecision,
    GateDecision,
    MigratedGate,
    Status1,
)
from benchhand_core.cel import CelHost, CheckedProgram, Evaluation, Program
from benchhand_core.flow import (
    activation,
    facts,
    transition_approval,
    transition_checks,
    transition_edges,
    transition_load,
    transition_state,
)
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    edge_activation,
    frozen_sealed,
    gate_activation,
    gate_context,
    open_profile_findings,
    read_sealed_version,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.decision_writer import FlowDecisionWriter, declared_edges
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.gates import DerivedGate, previous_human_gate
from benchhand_core.flow.policy import EffectivePolicy, PolicyService
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.flow.transition import (
    FlowResult,
    TransitionState,
    stage_findings,
    transition,
    unapproved_edges,
)
from benchhand_core.gateflow.definition import FlowLoad, LoadedFlow
from benchhand_core.record.errors import RecordReadError, WorkLimit
from benchhand_core.record.evidence.built import BundleKind
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import view
from benchhand_core.record.finding import warning
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.profile import check as profile_check
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.selection.refresh import RefreshKind, RefreshPlan, SelectionRefresh
from benchhand_core.record.store import PROFILE_PART_FILES, decision_from_text, render_new_decision
from benchhand_core.storage.labels import check_label_collisions, write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from pydantic import ValidationError
from record.evidence.conftest import build, host_seal, seal, seal_check, stage_results
from record.selection.test_confirm import confirm, publish
from record.selection.test_confirm import ready as ready  # a fixture
from record.test_assembly_budget import nest_a_deep_chain

from flow.legacy_loader import load_flow

from .conftest import SyntaxOnlyCel, flow_source, shipped_rule_lists, verified_bundles

ACTIVATION = "https://benchhand.dev/contracts/flow/activation.schema.json"
GATE_STATE = "https://benchhand.dev/contracts/flow/gate-state.schema.json"
EVIDENCE = "a" * 64
STAGE_OF = {"intent": "intent", "layout_freeze": "layout", "parts": "parts", "detail": "detail"}


@pytest.fixture
def flow(flow_folder: Path) -> LoadedFlow:
    load = load_flow(flow_source(flow_folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(flow_folder))
    assert load.flow is not None, load.issues
    return load.flow


def _shipped(name: str) -> LoadedFlow:
    source = (files("benchhand_core.flow") / "data" / name).read_bytes()
    load = load_flow(source, cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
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
    front.update({"version": "v1", "evidence_sha256": EVIDENCE, **fields})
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


def _bundle(  # noqa: PLR0913 - the bundle's place, its packet, its binding and its run, each its own argument
    root: Path,
    version: str,
    name: str,
    data: dict[str, Any],
    version_sha: str | None,
    check: str | None = None,
) -> None:
    """Write .benchhand/sealed/checks/<version>/<name>/result.json, sealed to `version_sha`; None leaves it staged,
    unsealed. `build` lists `name` as carried, so a sealed one is read. Its manifest records `check` as the check
    its run ran as, which a fast check needs to be credited; None records none."""
    bundle = root / ".benchhand/sealed/checks" / version / name
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    if version_sha is not None:
        run = {} if check is None else {"check": check}
        seal_check(bundle, version_manifest_sha256=version_sha, **run)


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
    inputs = GateInputs(
        flow,
        record,
        _policy(root, flow),
        reader,
        history=sealed_history(root, record),
        frozen=frozen_sealed(root, record),
        profile=open_profile_findings(root),
    )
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
    """The full check runs against the staged build and the host's seal carries it into v1, so v1's manifest lists
    it as carried and the gate credits it (audit G2, bhn-nshgn)."""
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    packet = json.dumps(_packet(_record(lamp_arm), "pass")).encode()
    sealed = host_seal(lamp_arm, {"full": packet})
    assert [(entry.subject, entry.sealed_path) for entry in sealed.carried] == [
        ("full", ".benchhand/sealed/checks/v1/full")
    ]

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
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "unknown"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    data = bindings(gate_activation(_context(lamp_arm, load.flow, NoLateFacts()), "layout_freeze", sealed))

    assert _holds(load.flow, "layout_freeze", "full", data, "has(full_check.status)")
    assert _gates(lamp_arm, load.flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_passing_full_check_of_another_version_is_not_full_passed(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    record = _record(lamp_arm)
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None and sealed.full_check is not None
    # A passing v2 packet, indexed under the provisional decision's v1.
    mislabelled = replace(sealed, full_check=sealed.full_check.model_copy(update={"version": "v2"}))
    inputs = GateInputs(
        flow,
        record,
        _policy(lamp_arm, flow),
        NoLateFacts(),
        history=sealed_history(lamp_arm, record),
        frozen=frozen_sealed(lamp_arm, record),
        profile=open_profile_findings(lamp_arm),
    )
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


@pytest.mark.parametrize(
    ("cited", "counts"),
    [
        pytest.param(lambda root: _accept_intervals(root, 9, "v1"), True, id="accepted-on-its-version"),
        pytest.param(lambda root: _accept_intervals(root, 9, "v2"), False, id="another-version"),
        pytest.param(lambda root: _accept_intervals(root, 9, "v1", "rejected"), False, id="rejected"),
        pytest.param(lambda root: _decide(root, 9, "intent", "approved"), False, id="a-gate-decision"),
        pytest.param(lambda root: None, False, id="no-decision"),
    ],
)
def test_a_gate_decision_counts_only_while_its_interval_acceptance_resolves_on_its_version(
    lamp_arm: Path, flow: LoadedFlow, cited: Callable[[Path], None], counts: bool
) -> None:
    # FR-011, FR-051: the replay reads the cited acceptance as the human step does, a design decision that accepts
    # the intervals of the gate decision's own version; one that doesn't resolve takes the approval's credit away.
    cited(lamp_arm)
    _decide(
        lamp_arm,
        11,
        "layout_freeze",
        "approved",
        transition={"from": "layout", "to": "parts"},
        accepts_intervals="DR-009",
    )
    context = _derive(lamp_arm, flow, NoLateFacts())

    assert _approved_on(context, "layout_freeze", ("layout", "parts")) is counts
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and previous.approved is counts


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
    sha = build(lamp_arm, carried=("full",))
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
    sha = build(lamp_arm, carried=("full",))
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
    sha = build(lamp_arm, carried=("full",))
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
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), None, check="build")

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
    sha = build(lamp_arm, carried=("full",))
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
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "approved")
    _decide(lamp_arm, 12, "parts", "approved")
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "approved"
    reader: FactReader = NoLateFacts()
    if arrival == "failing full check":  # v1 sealed again, carrying the full check that failed
        sha = build(lamp_arm, carried=("full",))
        _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    else:
        reader = _MajorReview()

    gates = _gates(lamp_arm, flow, reader, "v1")

    assert (gates["layout_freeze"].state, gates["layout_freeze"].version) == ("void", "v1")
    assert gates["layout_freeze"].decision is None
    assert gates["parts"].state == "open"  # built on the voided v1


def test_deleting_state_and_caches_changes_no_derived_state(lamp_arm: Path, flow: LoadedFlow) -> None:
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "intent", "approved", version=None)
    _decide(lamp_arm, 12, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    state = lamp_arm / ".benchhand"
    (state / "state.sqlite").write_bytes(b"")
    (state / "work/unit").mkdir(parents=True)
    before = _gates(lamp_arm, flow, None, "v1")

    for entry in state.iterdir():  # all but the sealed versions and checks the gates read
        if entry.name != "sealed" and entry.is_dir():
            shutil.rmtree(entry)
        elif entry.name != "sealed":
            entry.unlink()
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
    sha = build(lamp_arm, carried=("build", "full"))
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), sha, check="build")
    _bundle(lamp_arm, "v1", "full", _packet(record, "pass"), sha)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    context = _context(lamp_arm, flow, NoLateFacts())
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None

    gate = _valid("GateActivation", gate_activation(context, "layout_freeze", sealed, _request(quote="yes")))
    _valid("GateActivation", gate_activation(context, "intent"))
    edge = _valid(
        "EdgeActivation",
        edge_activation(context.record, context.facts, context.profile, frozen=context.frozen),
    )

    assert gate["version"] == {
        "label": "v1",
        "manifest_sha256": sha,
        "fast_checks": [{"id": "build", "status": "pass", "current": True}],
        "drawings": [{"id": "drawings.not_assessed", "published": False}],
        "failed": [],
        "outputs": [],
        "expected_checks": [
            {
                "check": "expected_checks.not_derived",
                "iteration": "full",
                "present": False,
                "bound": False,
                "sealed": False,
                "complete": False,
            }
        ],
        "results": [
            {
                "check": "results.not_derived",
                "bundle": ".benchhand/sealed/checks/results.not_derived",
                "obligation": "results.not_derived@product",
                "outcome": "missing",
                "due": True,
                "in_scope": True,
                "accepted_not_verified": False,
            }
        ],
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
    source = yaml.safe_dump(data, sort_keys=False).encode()
    return load_flow(source, cel=cast(FlowCel, host), rule_lists=shipped_rule_lists())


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


def test_the_loader_refuses_a_field_read_on_a_dynamic_receiver() -> None:
    """A field read on `dyn(...)` can't be told optional from required, so the lint refuses it and the load stops
    (spec 002, FR-031)."""
    load = _host_load(CelHost(_HOST_SCOPES), "dyn(record.selection).decision.present == true")

    assert load.flow is None
    assert [issue.code for issue in load.issues] == [
        "cel.presence.dynamic_receiver"
    ] * 2  # `.decision`, `.present`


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
    edge = _valid(
        "EdgeActivation", edge_activation(context.record, reader, context.profile, frozen=context.frozen)
    )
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


# --- versions from spec 003's sealed-version reader (003 FR-016) --------------------------------------------------

SEALED_V1 = ".benchhand/sealed/versions/v1"


def _models(root: Path) -> list[str]:
    return sorted(path.parent.name for path in (root / "design/parts").glob("*/model.py"))


def test_versions_from_sealed_reader(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    """A version published only under `.benchhand/sealed/versions/` is read through spec 003's reader, with its
    manifest digest and its parts, and its passing full check credits the provisional gate; a build staged with the
    same passing result and never sealed is no version, so nothing on it is credited."""
    staged = lamp_arm.parent / "staged"
    shutil.copytree(lamp_arm, staged)

    sha = build(lamp_arm, carried=("full",))
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "parts", "provisional")
    assert not (lamp_arm / "hw").exists()
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None and sealed.full_check is not None
    assert (sealed.version.label, sealed.version.manifest_sha256) == ("v1", sha)
    assert sealed.full_check.status is Outcome.pass_
    assert sealed.parts is not None
    assert [(part.pn, part.outputs) for part in sealed.parts] == [(pn, []) for pn in _models(lamp_arm)]
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "full_passed"

    folders = stage_results(staged, {"full": json.dumps(_packet(_record(staged), "pass")).encode()})
    _decide(staged, 11, "parts", "provisional")
    assert list(folders) == ["full"]
    assert not (staged / SEALED_V1).exists()

    for legacy_record in (False, True):
        assert read_sealed_version(staged, _record(staged), "v1", legacy_record=legacy_record) is None
    assert _gates(staged, shipped_flow, _Synthetic(), "v1")["parts"].state == "provisional"


def test_a_collided_label_from_the_sealed_reader_credits_nothing(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """The evidence read alone would credit v1's passing full check; spec 003's reader finds a second seal of v1,
    a claim that names an earlier manifest, so the version reads unsealed and every bundle stale: its full check
    credits nothing and the provisional gate on it is void."""
    build(lamp_arm, carried=("full",))
    write_label_claim(ProjectLayout(lamp_arm.resolve()), "v1")
    (lamp_arm / SEALED_V1 / "record/notes.txt").write_text("resealed\n", encoding="utf-8")
    sha = build(lamp_arm, carried=("full",))
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _decide(lamp_arm, 11, "parts", "provisional")
    collisions = check_label_collisions(ProjectLayout(lamp_arm.resolve()))
    assert [(found.code, found.subject) for found in collisions] == [("version.label_collision", "v1")]

    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1")

    assert sealed is not None
    assert sealed.version.manifest_sha256 is None
    assert sealed.stale == frozenset(BundleKind)
    assert (sealed.full_check, sealed.parts) == (None, None)
    # A stale full check forms a pending VOID of the provisional gate (ADR-0026, amendment of 2026-12-16).
    assert _gates(lamp_arm, shipped_flow, _Synthetic(), "v1")["parts"].state == "void"


def _collide(root: Path, label: str = "v1") -> None:
    """Seal `label` twice with different manifests, the first one's claim left standing, as a merge of two
    branches that each sealed it leaves the project (spec 003, FR-024)."""
    build(root, label)
    write_label_claim(ProjectLayout(root.resolve()), label)
    (root / f".benchhand/sealed/versions/{label}/record/notes.txt").write_text("resealed\n", encoding="utf-8")
    build(root, label)
    collisions = check_label_collisions(ProjectLayout(root.resolve()))
    assert (label, "version.label_collision") in [(found.subject, found.code) for found in collisions]


def _no_build_digest(root: Path) -> None:
    """Seal v1 with a manifest that names no build digest: the snapshot and the evidence digest still form, but spec
    003's reader refuses the manifest as no sealed version's (`version.file_changed`)."""
    build(root)
    folder = root / SEALED_V1
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    seal(folder, **{key: value for key, value in published.items() if key not in ("files", "build_digest")})


@pytest.mark.parametrize(
    ("make", "code"),
    [
        pytest.param(_collide, "version.label_collision", id="a-collided-label"),
        pytest.param(_no_build_digest, "version.file_changed", id="a-manifest-the-reader-refuses"),
    ],
)
def test_an_approval_on_a_version_the_sealed_reader_refuses_writes_no_decision_and_leaves_the_stage(
    lamp_arm: Path, intent_flow: LoadedFlow, make: Callable[[Path], None], code: str
) -> None:
    """The intent gate needs no sealed-version fact, but its approval binds only a version spec 003's sealed-version
    reader accepts: on one it refuses, the approval is refused with the reader's own finding, no decision is written
    and the stage stays at intent."""
    _at(lamp_arm, "intent")
    make(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    _refused_with(result, stage="intent")
    assert result.reason is not None and result.reason.startswith(f"{code}: ")
    assert [(found.code, found.subject) for found in result.findings] == [(code, "v1")]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"
    assert not list((lamp_arm / "design/decisions").glob("DR-011-*"))


def _holds(flow: LoadedFlow, gate: str, step: str, data: dict[str, object], fragment: str) -> bool:
    """Whether the one requirement of `step` of `gate` whose text holds `fragment` holds on `data`."""
    (text,) = [r.expression for r in flow.requirements(gate, step) if fragment in r.expression]
    return _passes(flow, gate, step, data, text)


def _passing_full_check(root: Path, gate: str) -> SealedVersion:
    """Built v1 with a sealed, passing full packet, and a provisional decision of `gate` on it."""
    sha = build(root, carried=("full",))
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


# --- the profile findings' stage (FR-059) ---------------------------------------------------------------------

NOT_ASKED = ("profile.not_asked", "design/product.yaml", "/flow/profile/asked/storage~1sealed_binaries")


def _answer_storage(root: Path) -> None:
    """Record the storage question's answer, the default `ignored` accepted, so the profile check of the lamp-arm
    record, whose one open finding is that question never asked, finds none."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    data["storage"] = {**data.get("storage", {}), "sealed_binaries": "ignored"}
    data["flow"]["profile"]["asked"]["storage/sealed_binaries"] = "asked-accepted-default"
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _walk_to(root: Path, stage: str) -> None:
    """Edit product.yaml by hand so that `flow.stage` moves from where it is to `stage`."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    data["flow"]["stage"] = stage
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize("open_finding", [True, False])
def test_profile_findings_block_from_specify(
    ready: Path, shipped_flow: LoadedFlow, open_finding: bool
) -> None:
    """The shipped flow on the lamp-arm record with a confirmed selection: each step from ground to layout, with
    the user's approval at each human gate. The record's profile findings come from spec 005's profile check."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    if not open_finding:
        _answer_storage(ready)
    found = [(f.code, f.path, f.pointer) for f in check_profile(ready) if f.severity.value == "error"]
    assert found == ([NOT_ASKED] if open_finding else [])
    _walk_to(ready, "ground")
    build(ready)
    state = replace(_state(ready, shipped_flow), facts=_Synthetic())

    ground = transition(state)
    intent = _approve(state, version="v1", request=_approval_request())
    specify = transition(state)
    # The refused edge leaves the stage at specify: move it on by hand to judge the variant gate.
    _walk_to(ready, "concept")
    variant = _approve(state, version="v1", request=_approval_request())

    assert (ground.status, ground.stage) == (EnvelopeStatus.ok, Stage.intent)
    assert (intent.status, intent.stage) == (EnvelopeStatus.ok, Stage.specify)
    if open_finding:
        _refused_with(specify, stage="specify")
        assert specify.reason == "the guard of the edge specify to concept doesn't hold"
        assert [(f.code, f.path, f.pointer) for f in specify.findings] == [NOT_ASKED]
        _refused_with(variant, stage="concept")
        assert variant.reason == "the human step of gate variant doesn't hold: /gates/1/requires/human/1"
        assert [(f.code, f.path, f.pointer) for f in variant.findings] == [NOT_ASKED]
    else:
        assert (specify.status, specify.stage) == (EnvelopeStatus.ok, Stage.concept)
        assert (variant.status, variant.stage) == (EnvelopeStatus.ok, Stage.layout)
    assert _stage_of(ready) == ("concept" if open_finding else "layout")


def test_a_profile_warning_is_no_open_finding(lamp_arm: Path) -> None:
    """The storage question asked, its legacy yes or no kept and no sealed_binaries recorded: the profile check
    warns `profile.storage_superseded` and reports no error, so no profile finding is open."""
    data = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    data["flow"]["profile"]["asked"]["storage/sealed_binaries"] = "asked-accepted-default"
    (lamp_arm / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    assert [(f.code, f.severity.value) for f in check_profile(lamp_arm)] == [
        ("profile.storage_superseded", "warning")
    ]
    assert open_profile_findings(lamp_arm) == ()


SPECIFY_REFUSED = "the guard of the edge specify to concept doesn't hold"


def _at_specify(ready: Path, flow: LoadedFlow) -> TransitionState:
    """The lamp-arm record with a confirmed selection and no open profile finding, walked by the shipped flow from
    ground to specify, with the user's approval at the intent gate: the state of its next call, the edge to concept,
    which every step but the profile check allows."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _answer_storage(ready)
    _walk_to(ready, "ground")
    build(ready)
    state = replace(_state(ready, flow), facts=_Synthetic())
    assert transition(state).stage is Stage.intent
    assert _approve(state, version="v1", request=_approval_request()).stage is Stage.specify
    return state


def _fail_parts_listing(monkeypatch: pytest.MonkeyPatch, root: Path, *, profile_check_only: bool) -> None:
    """From now on the system refuses to list `root`'s design/parts (EACCES): on every read, or only on the profile
    check's."""
    parts = (root / "design" / "parts").resolve()
    listing = os.scandir
    failing = [not profile_check_only]

    def scandir(path: Any = ".") -> Any:
        if failing[0] and isinstance(path, (str, os.PathLike)) and Path(path) == parts:
            raise PermissionError(errno.EACCES, "Permission denied")
        return listing(path)

    monkeypatch.setattr(os, "scandir", scandir)
    if profile_check_only:
        checked = activation.check_profile

        def check(project: Path) -> Any:
            failing[0] = True
            try:
                return checked(project)
            finally:
                failing[0] = False

        monkeypatch.setattr(activation, "check_profile", check)


@pytest.mark.parametrize("profile_check_only", [False, True], ids=["every-read", "profile-check"])
def test_an_unreadable_parts_folder_gives_no_credit_out_of_specify(
    ready: Path, shipped_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, profile_check_only: bool
) -> None:
    """A parts folder the system won't list is `record.unreadable` at design/parts, never an empty folder, which
    would judge no part. Unreadable on every read, the call can't judge the record; unreadable only when the
    profile check reads it, the open finding refuses the edge. Either way nothing is written."""
    state = _at_specify(ready, shipped_flow)
    _fail_parts_listing(monkeypatch, ready, profile_check_only=profile_check_only)
    before = _project(ready)

    result = transition(state)

    if profile_check_only:
        _refused_with(result, stage="specify")
        assert result.reason == SPECIFY_REFUSED
    else:
        assert (result.status, result.decision_id) == (EnvelopeStatus.error, None)
    assert [(f.code, f.path) for f in result.findings] == [("record.unreadable", "design/parts")]
    assert _project(ready) == before
    assert _stage_of(ready) == "specify"


def _parts_up_to(root: Path, count: int) -> None:
    """Add copies of LMP-0001 under new numbers until design/parts holds `count` part files."""
    parts = root / "design" / "parts"
    source = yaml.safe_load((parts / "LMP-0001" / "part.yaml").read_text(encoding="utf-8"))
    held = len(list(parts.glob("*/part.yaml")))
    for number in range(9999, 9999 - (count - held), -1):
        folder = parts / f"LMP-{number:04d}"
        folder.mkdir()
        (folder / "part.yaml").write_text(
            yaml.safe_dump({**source, "PN": folder.name}, sort_keys=False), encoding="utf-8"
        )
    assert len(list(parts.glob("*/part.yaml"))) == count


SMALL_PART_BOUND = (
    14  # the lamp-arm record holds 11 parts; the real bound of 2,000 is pinned in record/test_work_limits
)


@pytest.mark.parametrize("count", [SMALL_PART_BOUND, SMALL_PART_BOUND + 1])
def test_the_part_file_bound_refuses_the_edge_out_of_specify(
    ready: Path, shipped_flow: LoadedFlow, count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past spec 005's part-file bound the profile check judges no part and gives one `record.work_limit`, which
    refuses the edge to concept and writes nothing (FR-083); at the bound it reads every part, and the edge isn't
    refused for it. The bound is a small one, set where the profile check reads it; record/test_work_limits holds
    the real 2,000."""
    bound = WorkLimit(PROFILE_PART_FILES.name, SMALL_PART_BOUND, PROFILE_PART_FILES.counted)
    monkeypatch.setattr(profile_check, "PROFILE_PART_FILES", bound)
    state = _at_specify(ready, shipped_flow)
    _parts_up_to(ready, count)
    before = _project(ready)

    result = transition(state)

    if count > SMALL_PART_BOUND:
        _refused_with(result, stage="specify")
        assert result.reason == SPECIFY_REFUSED
        assert [(f.code, f.path, f.subject) for f in result.findings] == [
            ("record.work_limit", "design/parts", "record.max_profile_part_files")
        ]
        assert _project(ready) == before
    else:
        assert (result.status, result.stage, result.findings) == (EnvelopeStatus.ok, Stage.concept, ())


def test_a_refused_guard_names_the_profile_findings_whatever_its_spacing(ready: Path) -> None:
    """The edge's guard reads the findings as `record .profile .findings`: the refusal names them as it does for
    the shipped spelling, since it matches the guard's member selections, not its text."""
    source = (files("benchhand_core.flow") / "data" / "flow.yaml").read_text(encoding="utf-8")
    shipped = "      && record.profile.findings.size() == 0\n"
    assert source.count(shipped) == 1
    spaced = source.replace(shipped, "      && record .profile .findings.size() == 0\n")
    load = load_flow(spaced.encode(), cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
    assert load.flow is not None, load.issues
    state = _at_specify(ready, load.flow)
    _at_storage_unasked(ready)

    result = transition(state)

    _refused_with(result, stage="specify")
    assert [(f.code, f.path, f.pointer) for f in result.findings] == [NOT_ASKED]


def _at_storage_unasked(root: Path) -> None:
    """Take back the storage question's `asked` entry, so the profile check's one open finding is `NOT_ASKED`."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    del data["flow"]["profile"]["asked"]["storage/sealed_binaries"]
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_refusal_whose_next_action_is_vetted_runs_the_profile_check_once(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A human gate with no approval: the refusal's next action, the approval call, is judged by the preflight,
    which reuses the open profile findings the call read rather than running the check again."""
    _at(lamp_arm, "intent")
    build(lamp_arm)
    calls = _count_profile_checks(monkeypatch)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    _refused_with(result, stage="intent")
    assert [(f.code, f.pointer) for f in result.findings] == [("decision.approval_missing", "/approval")]
    assert [a.tool for a in result.next_actions] == ["flow.transition"]
    assert len(calls) == 1


def _count_profile_checks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Each project the profile check runs on, from now on, once per run."""
    calls: list[Path] = []
    checked = activation.check_profile

    def counted(project: Path) -> Any:
        calls.append(project)
        return checked(project)

    monkeypatch.setattr(activation, "check_profile", counted)
    return calls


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
    sha = build(lamp_arm, carried=("full",))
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


# The one read of each placeholder fact that the not-assessed stub fails (activation.py, STUB(bhn-mol-g7o.20) for the
# sweep, STUB(bhn-mol-g7o.21) for the drawings).
_PLACEHOLDER_READS = {"version.drawings": ".all(", "full_check.sweep.unproved_intervals": ".size() == 0"}


@pytest.mark.parametrize("profile", ["flow.yaml", "hybrid.yaml", "hybrid-2.yaml"])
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
    sha = build(lamp_arm, carried=("LMP-0001", "build"))
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), sha, check="build")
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
    edge = _valid(
        "EdgeActivation",
        edge_activation(context.record, context.facts, context.profile, frozen=context.frozen),
    )

    assert variant["record"]["concept"] == {"handoff": {"checked": True}}  # type: ignore[index]
    assert _passes(flow, "variant", "human", variant, "record.concept.handoff.checked")
    assert layout["light_review"] == {
        "mechanical": {"returned": True},
        "dfm": {"returned": True},
        "findings": {"items": []},
    }
    assert edge["critique"] == {"findings": {"items": []}}


# --- the transition ------------------------------------------------------------------------------------------

PRODUCT = "design/product.yaml"
POLICY_FILE = "design/policy.yaml"
# The digest of the gate view of the intent gate on v1, intent to specify, before v1 is built and before any
# approval: every item the record holds listed as added, and no evidence digest.
# The gate view of gate intent on v1 as `build` builds it.
INTENT_VIEW = "1ba065db8063813ea33d1dcffc40c948b010d2a131b03eb0f24ce03a9fe64dfa"
APPROVAL = {"channel": "chat", "by": "the owner", "quote": "Yes, approve the intent."}
INTENT_HUMAN = "        - record.selection.decision.present\n        - answer.approved\n"
OPEN_INTENT = '        - policy.mode == "auto" || answer.approved\n'


def _edited_flow(folder: Path, *edits: tuple[str, str]) -> LoadedFlow:
    """The prototype flow in `folder` with each (old, new) text replaced once, loaded."""
    source = (folder / "flow.yaml").read_text(encoding="utf-8")
    for old, new in edits:
        assert old in source
        source = source.replace(old, new, 1)
    (folder / "flow.yaml").write_text(source, encoding="utf-8")
    load = load_flow(flow_source(folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(folder))
    assert load.flow is not None, load.issues
    return load.flow


@pytest.fixture
def intent_flow(flow_folder: Path) -> LoadedFlow:
    """The prototype flow with the intent gate's selection requirement dropped and the shipped flow's auto form of
    its approval: the lamp-arm record has no selection decision yet, and these cases are about the transition."""
    return _edited_flow(flow_folder, (INTENT_HUMAN, OPEN_INTENT))


def _at(root: Path, stage: str) -> None:
    """Edit product.yaml by hand so that `flow.stage` is `stage`, as a person could."""
    text = (root / PRODUCT).read_text(encoding="utf-8")
    assert "\n  stage: layout\n" in text
    (root / PRODUCT).write_text(
        text.replace("\n  stage: layout\n", f"\n  stage: {stage}\n", 1), encoding="utf-8"
    )


def _stage_of(root: Path) -> str:
    return str(yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"])


def _state(root: Path, flow: LoadedFlow) -> TransitionState:
    writer = FlowDecisionWriter(declared_edges(flow.flow))
    return TransitionState(
        WriteBoundary(root, writer), flow, SyntaxOnlyCel(), date(2026, 12, 11), legacy_record=True
    )


def _project(root: Path) -> dict[str, bytes]:
    """Every file of the project but the engine's own state under .benchhand/ (the lock and the record generation)."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".benchhand" not in path.relative_to(root).parts
    }


def _written(before: dict[str, bytes], root: Path) -> dict[str, bytes]:
    """The files the call added or changed."""
    return {path: data for path, data in _project(root).items() if before.get(path) != data}


def _approval_request(**fields: Any) -> TransitionRequest:
    return TransitionRequest.model_validate({"approval": APPROVAL, **fields})


def _approve(
    state: TransitionState, *, to: Stage | None = None, version: str | None = None, request: TransitionRequest
) -> FlowResult:
    """The call of a chat caller that approves a human gate: the first call, with no `listing_sha256`, is refused
    with `approval.view_stale` and the fresh gate view, and the replay carries the view's `listing_sha256` (spec 012,
    FR-065, FR-073). Any other result of the first call is the result."""
    first = transition(state, to=to, version=version, request=request)
    if [finding.code for finding in first.findings] != ["approval.view_stale"]:
        return first
    assert first.gate_view is not None
    replay = request.model_copy(update={"listing_sha256": first.gate_view.listing_sha256})
    return transition(state, to=to, version=version, request=replay)


def _refused_with(result: FlowResult, *, stage: str) -> None:
    assert result.status is EnvelopeStatus.refused
    assert result.stage is not None and result.stage.value == stage
    assert result.reason and result.next_actions
    assert result.decision_id is None


def test_a_plain_edge_moves_at_once_and_writes_no_decision(lamp_arm: Path, flow_folder: Path) -> None:
    # the guard reads the record's interfaces, which the record has
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain))

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, None)
    assert result.stage is Stage.intent
    assert set(_written(before, lamp_arm)) == {PRODUCT}
    assert _stage_of(lamp_arm) == "intent"
    kept = yaml.safe_load(before[PRODUCT])
    now = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    assert now == {**kept, "flow": {**kept["flow"], "stage": "intent"}}


def test_a_skipped_gate_is_refused_naming_the_missing_step_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.concept, version="v1")

    _refused_with(result, stage="intent")
    assert (
        result.reason
        == "no edge leaves intent for concept; the next step is intent to specify through gate intent"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "specify", "version": "v1"}, True)
    ]
    assert _project(lamp_arm) == before


def test_a_refusal_names_no_step_the_transition_refuses_even_with_the_users_approval(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No version is built, so the human step of gate intent is refused after the user's approval too: no built
    # version forms the evidence digest it records (FR-068). The refusal names that step neither without a version
    # nor on v1, only the guide.
    _at(lamp_arm, "intent")

    skipped = transition(_state(lamp_arm, intent_flow), to=Stage.concept)
    unapproved = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    for result in (skipped, unapproved):
        _refused_with(result, stage="intent")
        assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
            ("flow.guide", None, False)
        ]


def test_a_human_gate_without_an_approval_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    _refused_with(result, stage="intent")
    assert (
        result.reason
        == "gate intent: the gate's human step needs the user's approval, and the request carries none"
    )
    assert [(f.code, f.pointer) for f in result.findings] == [("decision.approval_missing", "/approval")]
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "specify", "version": "v1", "listing_sha256": INTENT_VIEW}, True)
    ]
    assert result.gate_view is not None and result.gate_view.listing_sha256 == INTENT_VIEW
    assert result.gate_view.items and {i.status.value for i in result.gate_view.items} == {"added"}
    assert _project(lamp_arm) == before


def test_under_a_cited_auto_mode_a_middle_single_human_gate_closes_with_an_auto_decision(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    policy = {"policy_version": 1, "gates": {"intent": {"mode": "auto", "decision": "DR-010"}}}
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump(policy), encoding="utf-8")
    sha = build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-011")
    assert result.stage is Stage.specify
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-011-intent-approved-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    front = _decision(lamp_arm, "DR-011")
    assert (front.status.value, front.gate, front.version, front.relaxation) == (
        "approved",
        "intent",
        "v1",
        "DR-010",
    )
    assert front.approval is not None
    assert front.approval.channel.value == "auto"
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("intent", "specify")
    assert front.evidence_sha256 is not None and len(front.evidence_sha256) == 64
    assert sha  # the version the digest was formed from was built


def _decision(root: Path, decision_id: str) -> GateDecision:
    path = next((root / "design" / "decisions").glob(f"{decision_id}-*.md"))
    front = decision_from_text(path.name, path.read_text(encoding="utf-8")).front
    assert isinstance(front, GateDecision)
    return front


def _blank_approval() -> TransitionRequest:
    """A blank quote, which the contract refuses to build, as a caller that bypassed validation could send it."""
    approval = TransitionApproval.model_construct(channel="chat", by="the owner", quote="   ")
    return TransitionRequest.model_construct(approval=approval)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ("empty", "decision.approval_missing"),
        ("blank", "decision.request_blank"),
        ("declined", None),
    ],
)
def test_an_empty_blank_or_declined_answer_records_nothing_and_leaves_the_gate_open(
    lamp_arm: Path, intent_flow: LoadedFlow, answer: str, code: str | None
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    requests = {
        "empty": TransitionRequest(version="v1"),
        "blank": _blank_approval(),
        "declined": _approval_request(version="v1", decision="void"),
    }
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, version="v1", request=requests[answer]
    )

    _refused_with(result, stage="intent")
    assert [f.code for f in result.findings] == ([code] if code else [])
    assert _project(lamp_arm) == before
    assert _gates(lamp_arm, intent_flow)["intent"].state == "open"


def test_a_valid_approval_passes_the_gate_and_writes_one_decision_naming_its_gate_and_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-011")
    assert result.stage is Stage.specify
    assert _stage_of(lamp_arm) == "specify"
    added = [path for path in _written(before, lamp_arm) if path.startswith("design/decisions/DR-")]
    assert added == ["design/decisions/DR-011-intent-approved-on-v1.md"]
    front = _decision(lamp_arm, "DR-011")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "approved",
        "intent",
        "intent",
        "v1",
    )
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by, front.approval.quote) == (
        "chat",
        "the owner",
        "Yes, approve the intent.",
    )
    assert _gates(lamp_arm, intent_flow)["intent"].approved


def test_an_undeclared_target_is_refused_naming_the_next_valid_call(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path
) -> None:
    # the guard reads the record's interfaces, which the record has
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain), to=Stage.release)
    unguarded = transition(_state(lamp_arm, intent_flow), to=Stage.release)

    _refused_with(result, stage="ground")
    assert result.reason == "no edge leaves ground for release; the next step is ground to intent"
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "intent"}, False)
    ]
    # Under the flow whose guard `record.use_case.present` reads false, the transition refuses that step too, so
    # the refusal names it in its reason but not as a call.
    _refused_with(unguarded, stage="ground")
    assert unguarded.reason == result.reason
    assert [(a.tool, a.arguments) for a in unguarded.next_actions] == [("flow.guide", None)]
    assert _project(lamp_arm) == before


def test_a_requirement_of_the_human_step_that_fails_refuses_even_a_valid_approval(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, flow), version="v1", request=_approval_request())

    _refused_with(result, stage="intent")
    assert result.reason == "the human step of gate intent doesn't hold: /gates/0/requires/human/0"
    assert _project(lamp_arm) == before


def test_a_plain_edge_whose_guard_fails_is_refused(lamp_arm: Path, intent_flow: LoadedFlow) -> None:
    _at(lamp_arm, "ground")  # the guard `record.use_case.present` reads false: the use case is unknown
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="ground")
    assert result.reason == "the guard of the edge ground to intent doesn't hold"
    assert _project(lamp_arm) == before


STAGED_SOURCE = "the engine's provisional step: every fast check it requires passed and is current"
PROVISIONAL_FILE = "design/decisions/DR-013-layout-freeze-provisional-on-v1.md"
FULL_PENDING = "the human step of gate layout_freeze opens only after the full check passes on v1"


def _staged_record(root: Path, fast: str = "pass", *, carried: tuple[str, ...] = ("validate",)) -> str:
    """The lamp-arm record at `layout` with the gates behind it approved, v1 built, and one sealed fast check,
    `validate`, with result `fast`; returns v1's manifest sha256. v1 lists the checks `carried` as carried: each
    other one the caller seals."""
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    sha = build(root, carried=carried)
    _bundle(root, "v1", "validate", _packet(_record(root), fast), sha, check="validate")
    return sha


def _derived_checks(
    monkeypatch: pytest.MonkeyPatch,
    required: list[str],
    stale: tuple[str, ...] = (),
    *,
    sweep_proved: bool = False,
    failed: tuple[str, ...] = (),
) -> None:
    """Derive `required` as the version's provisional_checks, and mark each check of `stale` as no longer current,
    on what the transition reads of each sealed version. No producer derives the set yet (STUB(bhn-bdbzh)).
    `sweep_proved` gives a full check's sweep no unproved interval, which no producer assesses yet either
    (STUB(bhn-mol-g7o.20)). `failed` stands for the version's permanent failed checks the bundles give."""
    read = transition_load.read_sealed_version

    def derived(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None:
            return None
        fast = [
            check.model_copy(update={"current": check.id not in stale})
            for check in sealed.version.fast_checks
        ]
        facts = sealed.version.model_copy(
            update={
                "provisional_checks": ProvisionalChecks(items=required),
                "fast_checks": fast,
                "failed": list(failed),
            }
        )
        full = sealed.full_check
        if sweep_proved and full is not None:
            full = full.model_copy(update={"sweep": SweepFacts(unproved_intervals=[])})
        return replace(sealed, version=facts, full_check=full)

    monkeypatch.setattr(transition_load, "read_sealed_version", derived)


def _published_drawings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each version one published drawing on top of what `_derived_checks` derived, which no producer assesses
    yet either (STUB(bhn-mol-g7o.21))."""
    read = transition_load.read_sealed_version

    def published(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None:
            return None
        facts = sealed.version.model_copy(update={"drawings": [DrawingFacts(id="drawing", published=True)]})
        return replace(sealed, version=facts)

    monkeypatch.setattr(transition_load, "read_sealed_version", published)


def _provisional_on_v1(root: Path) -> None:
    """Record layout_freeze's provisional decision DR-013 on v1 for its edge, and the stage it moved to."""
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")


def _decisions_of(root: Path) -> list[str]:
    return sorted(path.name for path in (root / "design" / "decisions").glob("DR-*.md"))


def test_a_provisional_step_with_passing_current_fast_checks_records_one_auto_decision_and_advances_the_edge(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-013")
    assert result.stage is Stage.parts
    assert _stage_of(lamp_arm) == "parts"
    assert sorted(_written(before, lamp_arm)) == [PROVISIONAL_FILE, "design/decisions/index.md", PRODUCT]
    front = _decision(lamp_arm, "DR-013")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "provisional",
        "layout_freeze",
        "layout",
        "v1",
    )
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == ("auto", STAGED_SOURCE)
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("layout", "parts")
    assert front.evidence == [".benchhand/sealed/checks/v1/validate/result.json"]
    gate = _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"]
    assert (gate.state, gate.version, gate.decision) == ("provisional", "v1", "DR-013")


@pytest.mark.parametrize(("fast", "stale"), [("fail", ()), ("pass", ("validate",))], ids=["failed", "stale"])
def test_a_failed_or_stale_fast_check_refuses_the_provisional_step(
    lamp_arm: Path,
    intent_flow: LoadedFlow,
    monkeypatch: pytest.MonkeyPatch,
    fast: str,
    stale: tuple[str, ...],
) -> None:
    _staged_record(lamp_arm, fast)
    _derived_checks(monkeypatch, ["validate"], stale)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.provisional_check", "/version")]
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("checks.run", {"version": "v1", "check": "validate"}, False)
    ]
    assert _project(lamp_arm) == before


def test_asking_twice_for_the_provisional_step_of_one_gate_and_version_changes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    first = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")
    assert (first.status, first.decision_id) == (EnvelopeStatus.ok, "DR-013")
    after_first = _project(lamp_arm)

    again = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (again.status, again.reason, again.decision_id) == (EnvelopeStatus.ok, None, "DR-013")
    assert again.stage is Stage.parts
    assert _project(lamp_arm) == after_first
    assert [name for name in _decisions_of(lamp_arm) if "layout-freeze" in name] == [
        "DR-013-layout-freeze-provisional-on-v1.md"
    ]


def test_a_repeated_provisional_step_from_its_own_stage_moves_the_stage_and_records_no_second_decision(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stage is back at layout, as a hand edit leaves it, with the provisional decision on v1 recorded.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.stage, result.decision_id) == (EnvelopeStatus.ok, Stage.parts, "DR-013")
    assert set(_written(before, lamp_arm)) == {PRODUCT}
    assert [name for name in _decisions_of(lamp_arm) if "layout-freeze" in name] == [
        "DR-013-layout-freeze-provisional.md"
    ]


def test_a_replay_whose_provisional_decision_a_pending_void_withdrew_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the repeat above, with a MAJOR light-review finding on v1: the gate reads void, a VOID no one wrote yet.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, ["validate"])
    assert _gates(lamp_arm, intent_flow, _MajorReview(), "v1")["layout_freeze"].state == "void"
    before = _project(lamp_arm)

    result = transition(
        replace(_state(lamp_arm, intent_flow), facts=_MajorReview()), to=Stage.parts, version="v1"
    )

    _refused_with(result, stage="layout")
    # The call is judged on the record the pending VOID leaves, where the engine's VOID withdraws DR-013, so the
    # replay is refused. The refused call writes nothing, that VOID included, so the reason cites no id for it.
    assert [f.code for f in result.findings] == ["approval.provisional_voided"]
    assert result.reason == (
        "gate layout_freeze: a pending VOID withdraws the provisional decision DR-013 of this gate and version; "
        "no record of that VOID was written"
    )
    assert _project(lamp_arm) == before


def test_a_replay_whose_provisional_decision_a_later_approval_supersedes_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the repeat above, with DR-014 approving the same edge on v1 and superseding DR-013 by name.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(
        lamp_arm,
        14,
        "layout_freeze",
        "approved",
        transition={"from": "layout", "to": "parts"},
        supersedes=["DR-013"],
    )
    _derived_checks(monkeypatch, ["validate"])
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].decision == "DR-014"
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "a later decision of gate layout_freeze supersedes its provisional decision DR-013, so the stage stays"
    )
    assert _project(lamp_arm) == before


def test_a_provisional_step_on_a_version_whose_snapshot_was_edited_is_refused_as_evidence_unavailable(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The gates behind layout are approved on v2, which isn't built, so only v1's folder is read; a byte of its
    # sealed snapshot is then flipped, so no digest forms and its prerequisites aren't derived either.
    _decide(lamp_arm, 11, "intent", "approved", version="v2", transition={"from": "intent", "to": "specify"})
    _decide(
        lamp_arm,
        12,
        "variant",
        "approved",
        version="v2",
        stage="concept",
        transition={"from": "concept", "to": "layout"},
    )
    sha = build(lamp_arm, carried=("validate",))
    _bundle(lamp_arm, "v1", "validate", _packet(_record(lamp_arm), "pass"), sha, check="validate")
    snapshot = lamp_arm / ".benchhand/sealed/versions/v1/record/requirements.yaml"
    data = snapshot.read_bytes()
    snapshot.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.evidence_unavailable", "/version")]
    assert _project(lamp_arm) == before


def test_a_provisional_step_carrying_an_approval_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_approval_given", "/approval")
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_step_that_names_no_version_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts)

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_version_missing", "/version")
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_step_on_a_version_whose_full_check_failed_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1's provisional decision is recorded and the stage is back at layout; v1's full check then failed.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert (
        result.reason
        == "the full check of v1 failed, so gate layout_freeze can't pass on it; only a new version can"
    )
    assert _project(lamp_arm) == before


def test_a_full_check_on_another_version_does_not_open_the_human_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    v2 = build(lamp_arm, "v2", carried=("full",))
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "pass"), v2)
    before = _project(lamp_arm)
    state = _state(lamp_arm, intent_flow)

    on_v1 = transition(state, to=Stage.parts, version="v1", request=_approval_request())
    on_v2 = transition(state, to=Stage.parts, version="v2", request=_approval_request())

    _refused_with(on_v1, stage="parts")
    assert on_v1.reason == FULL_PENDING
    _refused_with(on_v2, stage="parts")
    assert on_v2.reason == "the human step of gate layout_freeze decides on its provisional version v1"
    # The human step on v1 is refused too, as on_v1 shows, so the next action is its prerequisite: the full check.
    assert [(a.tool, a.arguments, a.needs_user) for a in on_v2.next_actions] == [
        ("checks.run", {"version": "v1", "check": "full"}, False)
    ]
    assert _project(lamp_arm) == before


def test_a_human_step_on_another_version_binds_its_replacement_to_the_provisional_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    v2 = build(lamp_arm, "v2")
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "pass"), v2)

    # The unvetted refusal, as the engine gives it before the preflight judges its next action.
    state = _state(lamp_arm, intent_flow)
    on_v2 = transition_module._bare_preflight(state)(Stage.parts, "v2", _approval_request())

    assert on_v2 is not None
    assert [a.arguments for a in on_v2.next_actions] == [{"to": "parts", "version": "v1"}]
    assert on_v2.bindings == ("v1",)


def test_the_human_step_is_refused_before_the_full_check_passes(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == FULL_PENDING
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("checks.run", {"version": "v1", "check": "full"}, False)
    ]
    assert _project(lamp_arm) == before


UNPROVED = (
    "the human step of gate layout_freeze needs a full sweep on v1 with no interval unproved, "
    "or a decision on that version that accepts them"
)
# The prototype's layout_freeze sweep requirement, and one that reads the field but never fails.
SHIPPED_SWEEP = (
    "          full_check.sweep.unproved_intervals.size() == 0\n"
    "          || decisions.items.exists(d, d.id in answer.cites\n"
    "          && d.accepts_unproved_intervals && d.version == version.label)\n"
)
LAX_SWEEP = "          full_check.sweep.unproved_intervals.size() >= 0\n"


def test_the_human_step_is_refused_while_unproved_intervals_remain_and_its_first_call_offers_no_view(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No producer assesses the sweep yet, so one unproved interval stands in for it (STUB(bhn-mol-g7o.20)), and no
    # decision accepts it (STUB(bhn-bdbzh)).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].state == "full_passed"
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.unproved_intervals", "/version")]
    assert result.gate_view is None
    assert _project(lamp_arm) == before


def test_a_sweep_requirement_that_never_fails_still_leaves_the_human_step_refused_on_unproved_intervals(
    lamp_arm: Path, flow_folder: Path
) -> None:
    # The loader accepts the requirement, since it reads the field (FR-016); the transition refuses on the facts.
    flow = _edited_flow(flow_folder, (INTENT_HUMAN, OPEN_INTENT), (SHIPPED_SWEEP, LAX_SWEEP))
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, flow), to=Stage.parts, version="v1", request=_approval_request())

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [f.code for f in result.findings] == ["approval.unproved_intervals"]
    assert _project(lamp_arm) == before


INTERVAL = "lid/base:10-20"  # an interval the assessed full sweep of v1 leaves unproved


def _left_unproved(monkeypatch: pytest.MonkeyPatch, *intervals: str) -> None:
    """Give each version's full check an assessed sweep that leaves `intervals` unproved, on top of what
    `_derived_checks` derived; no producer assesses the sweep yet (STUB(bhn-mol-g7o.20))."""
    read = transition_load.read_sealed_version

    def assessed(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None or sealed.full_check is None:
            return sealed
        sweep = SweepFacts(unproved_intervals=list(intervals))
        return replace(sealed, full_check=sealed.full_check.model_copy(update={"sweep": sweep}))

    monkeypatch.setattr(transition_load, "read_sealed_version", assessed)


def _accept_intervals(root: Path, number: int, version: str, status: str = "accepted") -> None:
    """Write design decision DR-<number>, which accepts the unproved intervals of `version`'s full sweep (FR-011)."""
    front = DesignDecision.model_validate(
        {
            "id": f"DR-{number:03d}",
            "kind": "design",
            "title": f"The unproved sweep intervals of {version} accepted",
            "date": "2026-12-01",
            "status": status,
            "decision_makers": ["owner"],
            "accepts_unproved_intervals": {"version": version},
        }
    )
    path, text = render_new_decision(Decision("intervals-accepted", front, "Body.\n"))
    (root / path).write_text(text, encoding="utf-8")


def test_the_human_step_passes_when_a_decision_on_its_version_accepts_the_unproved_intervals_and_cites_it(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The prototype's requirement reads the acceptance through answer.cites, which the engine fills (FR-011).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, "v1")
    _derived_checks(monkeypatch, ["validate"])
    _left_unproved(monkeypatch, INTERVAL)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-015")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-015")
    assert (front.status.value, front.version, front.accepts_intervals) == ("approved", "v1", "DR-014")
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved

    # A normal update rejects the acceptance DR-015 cites: the approval keeps its file, but the replay no longer
    # counts it, so the gate reads its provisional step again, the next gate's prerequisite reads it unapproved,
    # and a repeat of the human step is the human step again, refused (FR-011, FR-051).
    rejected = update_decision(
        WriteBoundary(lamp_arm, RecordStoreDecisionWriter()), DecisionUpdate("DR-014", status="rejected")
    )
    assert rejected.findings == ()
    assert _decision(lamp_arm, "DR-015").accepts_intervals == "DR-014"
    context = _derive(lamp_arm, intent_flow, NoLateFacts(), "v1")
    gate = {gate.id: gate for gate in context.gates}["layout_freeze"]
    assert (gate.approved, gate.decision) == (False, "DR-013")
    assert not _approved_on(context, "layout_freeze", ("layout", "parts"))
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and (previous.id, previous.approved) == ("layout_freeze", False)
    repeat = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )
    _refused_with(repeat, stage="parts")
    assert repeat.reason == UNPROVED

    # A new accepted decision on v1 replaces the rejected one: the human step is offered again and its approval
    # cites the replacement, though the historical DR-015 is still on disk (FR-011, FR-051).
    _accept_intervals(lamp_arm, 16, "v1")
    offered = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")
    assert [
        (a.tool, (a.arguments or {}).get("to"), (a.arguments or {}).get("version"))
        for a in offered.next_actions
    ] == [("flow.transition", "parts", "v1")]
    retry = _approve(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request())
    assert (retry.status, retry.reason, retry.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    replacement = _decision(lamp_arm, "DR-017")
    assert (replacement.status.value, replacement.version, replacement.accepts_intervals) == (
        "approved",
        "v1",
        "DR-016",
    )
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved


@pytest.mark.parametrize(
    ("version", "status"),
    [pytest.param("v2", "accepted", id="another-version"), pytest.param("v1", "proposed", id="not-accepted")],
)
def test_the_human_step_is_refused_when_the_only_acceptance_of_the_unproved_intervals_is_on_another_version(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, version: str, status: str
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, version, status)
    _derived_checks(monkeypatch, ["validate"])
    _left_unproved(monkeypatch, INTERVAL)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.unproved_intervals", "/version")]
    assert result.gate_view is None
    assert _project(lamp_arm) == before


def test_an_acceptance_on_the_version_never_stands_in_for_a_sweep_that_was_not_assessed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No producer assesses the sweep yet (STUB(bhn-mol-g7o.20)): an acceptance accepts intervals, not a missing sweep.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, "v1")
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert _project(lamp_arm) == before


def test_a_version_that_failed_a_check_for_good_takes_no_human_step_once_its_rerun_passed(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1's validate check failed, then its rerun passed: the fast and full checks read pass, and the permanent
    # VersionFacts.failed keeps the failure (FR-072).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True, failed=("validate",))
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == (
        "v1 failed validate for good, so gate layout_freeze can't pass on it; only a new version can"
    )
    assert _project(lamp_arm) == before


def test_the_human_step_on_the_recorded_edge_writes_its_decision_and_leaves_the_stage(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-014")
    assert result.stage is Stage.parts
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-014-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-014")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "approved",
        "layout_freeze",
        "layout",
        "v1",
    )
    assert front.approval is not None and front.approval.channel.value == "chat"
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved


@pytest.mark.parametrize("step", ["human", "provisional", "staged_human"])
def test_decision_names_transition(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Each gate decision the service writes names the edge it approves, in its `from` and `to`."""
    expected = {
        "human": ("DR-011", {"from": "intent", "to": "specify"}),
        "provisional": ("DR-013", {"from": "layout", "to": "parts"}),
        "staged_human": ("DR-014", {"from": "layout", "to": "parts"}),
    }[step]
    if step == "human":
        _at(lamp_arm, "intent")
        build(lamp_arm)
        result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())
    else:
        sha = _staged_record(
            lamp_arm, carried=("validate", "full") if step == "staged_human" else ("validate",)
        )
        _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
        if step == "staged_human":
            _provisional_on_v1(lamp_arm)
            _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
            result = _approve(
                _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
            )
        else:
            result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, expected[0])
    front = _decision(lamp_arm, expected[0])
    assert front.transition is not None
    assert front.transition.model_dump(by_alias=True, mode="json") == expected[1]


def _agent_owned_parts(root: Path) -> None:
    """The lamp-arm record at `detail` under the hybrid profile: the gates before `parts` approved, the agent-owned
    `parts` gate provisional on v1 (DR-015) for its edge, and a passing full check on v1."""
    (root / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "brief", "approved", stage="specify", transition={"from": "specify", "to": "concept"})
    _decide(root, 13, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 15, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _at(root, "detail")
    sha = build(root, carried=("full",))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)


def test_an_agent_owned_staged_human_step_without_an_approval_records_one_auto_decision_and_a_retry_changes_nothing(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The hybrid profile's parts gate is agent-owned and full_passed on v1, so its human step is the one due.
    hybrid = _edited_flow(hybrid_folder)
    _agent_owned_parts(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    assert _gates(lamp_arm, hybrid, _Synthetic(), "v1")["parts"].state == "full_passed"
    before = _project(lamp_arm)

    result = transition(state, to=Stage.detail, version="v1")
    after_first = _project(lamp_arm)
    again = transition(state, to=Stage.detail, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-016")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )
    assert (again.status, again.reason, again.decision_id, again.stage) == (
        EnvelopeStatus.ok,
        None,
        "DR-016",
        Stage.detail,
    )
    assert _project(lamp_arm) == after_first


def test_a_targetless_agent_owned_human_step_at_a_stage_no_edge_leaves_is_retried_with_no_change(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With the detail to bom edge gone, parts to detail is the call's only step: the first call without `to` takes
    # the human step, and the same call again finds the approval it wrote. layout_freeze's approval is on v2, so the
    # parts gate's is the one approved staged step on v1.
    hybrid = _edited_flow(hybrid_folder, ("  - {from: detail, to: bom, gate: detail}\n", ""))
    _agent_owned_parts(lamp_arm)
    _decide(
        lamp_arm, 14, "layout_freeze", "approved", version="v2", transition={"from": "layout", "to": "parts"}
    )
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())

    first = transition(state, version="v1")
    after_first = _project(lamp_arm)
    again = transition(state, version="v1")

    assert (first.status, first.reason, first.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert (again.status, again.reason, again.decision_id, again.stage) == (
        EnvelopeStatus.ok,
        None,
        "DR-016",
        Stage.detail,
    )
    assert _project(lamp_arm) == after_first


def test_an_agent_owned_staged_human_step_with_an_approval_records_an_auto_decision(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _agent_owned_parts(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    before = _project(lamp_arm)

    result = transition(state, to=Stage.detail, version="v1", request=_approval_request())

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-016")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("parts", "detail")


# --- the key-gates policy (FR-027, FR-032; bhn-ice) --------------------------------------------------------------
#
# Two policies relax the middle gates. Bare `default: auto` relaxes every gate but the four commitments, `intent`
# and `variant` included (US5 scenario 4). The legacy key-gates policy is `default: auto` with explicit `ask`
# entries for `intent` and `variant`, so under the legacy profile those two still need the user with design
# freeze and release (FR-032, US5 scenario 5). Under the hybrid profile `intent` and `variant` are agent-owned.

DEFAULT_AUTO_POLICY = {"policy_version": 1, "default": "auto", "decision": "DR-010"}
LEGACY_KEY_GATES_POLICY = {
    **DEFAULT_AUTO_POLICY,
    "gates": {"intent": {"mode": "ask"}, "variant": {"mode": "ask"}},
}
FULL_PACKET = ".benchhand/sealed/checks/v1/full/result.json"


def _detail_provisional(root: Path, policy: dict[str, Any] = DEFAULT_AUTO_POLICY) -> None:
    """The lamp-arm record at `bom` under `policy`, bare `default: auto` unless named: every gate before `detail`
    approved, `detail` provisional on v1 (DR-016), and a passing full check on v1."""
    (root / POLICY_FILE).write_text(yaml.safe_dump(policy), encoding="utf-8")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "brief", "approved", stage="specify", transition={"from": "specify", "to": "concept"})
    _decide(root, 13, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(root, 16, "detail", "provisional", transition={"from": "detail", "to": "bom"})
    _at(root, "bom")
    sha = build(root, carried=("full",))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)


def test_under_default_auto_the_hybrid_detail_gate_closes_on_its_passing_full_check_without_the_user(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _detail_provisional(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    _published_drawings(monkeypatch)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    before = _project(lamp_arm)

    result = transition(state, to=Stage.bom, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-017-detail-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-017")
    assert (front.status.value, front.gate, front.version) == ("approved", "detail", "v1")
    assert front.approval is not None and front.approval.channel.value == "auto"
    assert front.relaxation == "DR-010"
    assert front.evidence == [FULL_PACKET]


def test_under_default_auto_the_hybrid_approach_commitment_still_needs_the_user(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _detail_provisional(lamp_arm)
    (lamp_arm / "design/decisions/DR-014-layout-freeze-approved.md").unlink()
    _decide(lamp_arm, 14, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, [], sweep_proved=True)
    before = _project(lamp_arm)

    result = transition(replace(_state(lamp_arm, hybrid), facts=_Synthetic()), to=Stage.parts, version="v1")

    _refused_with(result, stage="bom")
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _project(lamp_arm) == before


# The prototype's detail human step in the shipped legacy flow's auto form, which no shipped rule list blocks yet.
DETAIL_HUMAN = (
    "        - answer.approved\n"
    "        - provisional.id in answer.cites\n"
    "        - >-\n"
    "          full_check.sweep.unproved_intervals.size() == 0\n"
    "          || decisions.items.exists(d, d.id in answer.cites\n"
    "          && d.accepts_unproved_intervals && d.version == version.label)\n"
    "  - id: analysis\n"
)
AUTO_DETAIL = (
    '        - policy.mode == "auto" || (answer.approved && provisional.id in answer.cites)\n'
    "        - full_check.sweep.unproved_intervals.size() == 0\n"
    "  - id: analysis\n"
)


def test_under_the_legacy_key_gates_policy_the_detail_gate_closes_on_its_passing_full_check_without_the_user(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = _edited_flow(flow_folder, (DETAIL_HUMAN, AUTO_DETAIL))
    _detail_provisional(lamp_arm, LEGACY_KEY_GATES_POLICY)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    _published_drawings(monkeypatch)
    before = _project(lamp_arm)

    result = transition(replace(_state(lamp_arm, legacy), facts=_Synthetic()), to=Stage.bom, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-017-detail-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-017")
    assert front.approval is not None and front.approval.channel.value == "auto"
    assert (front.relaxation, front.evidence) == ("DR-010", [FULL_PACKET])


@pytest.mark.parametrize(
    ("gate", "stage", "to"),
    [("intent", "intent", Stage.specify), ("variant", "concept", Stage.layout)],
)
def test_under_the_legacy_key_gates_policy_intent_and_variant_still_need_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow, gate: str, stage: str, to: Stage
) -> None:
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump(LEGACY_KEY_GATES_POLICY), encoding="utf-8")
    if gate == "variant":
        _decide(lamp_arm, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _at(lamp_arm, stage)
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=to, version="v1")

    assert _policy(lamp_arm, intent_flow).needs_approval(gate)
    _refused_with(result, stage=stage)
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _project(lamp_arm) == before


@pytest.mark.parametrize("name", ["flow.yaml", "hybrid.yaml", "hybrid-2.yaml"])
def test_the_variant_gate_of_every_shipped_profile_is_the_concept_stages_gate_on_the_concept_to_layout_edge(
    name: str,
) -> None:
    flow = _shipped(name).flow

    gates = {gate.id: gate.stage for gate in flow.gates}
    edges = [(edge.from_, edge.to) for edge in flow.edges if edge.gate == "variant"]

    assert gates["variant"] is Stage.concept
    assert edges == [(Stage.concept, Stage.layout)]


# --- the recheck window of spec 013's comparison (FR-070, FR-076; bhn-mol-g7o.15) --------------------------------


class _Recheck(NoLateFacts):
    """A comparison's recheck window over `layout`, with `status`, and a selection that reads current."""

    def __init__(self, status: RecheckStatus) -> None:
        self.status = status

    def selection_current(self) -> bool | None:
        return True

    def recheck_window(self) -> RecheckWindow | None:
        return RecheckWindow(status=self.status, stages=[Stage.layout])


@pytest.mark.parametrize("step", ["provisional", "human"])
def test_a_gate_step_over_an_incomplete_recheck_window_is_refused_even_when_the_selection_is_current(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full") if step == "human" else ("validate",))
    request = None
    if step == "human":
        _provisional_on_v1(lamp_arm)
        _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
        request = _approval_request()
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    state = replace(_state(lamp_arm, intent_flow), facts=_Recheck(RecheckStatus.incomplete))
    before = _project(lamp_arm)

    result = transition(state, to=Stage.parts, version="v1", request=request)

    _refused_with(result, stage="layout" if step == "provisional" else "parts")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.recheck_incomplete", "layout_freeze")
    ]
    assert _project(lamp_arm) == before


def test_a_complete_recheck_window_refuses_no_gate_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    state = replace(_state(lamp_arm, intent_flow), facts=_Recheck(RecheckStatus.complete))

    result = transition(state, to=Stage.parts, version="v1")

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-013", Stage.parts)


# --- the selection refresh after a committed advance (spec 013, FR-055; bhn-mol-g7o.15) ----------------------------

_REFRESH_FINDING = warning(
    "selection.assessment_stale", "manufacturing/selection.yaml", "the assessment is stale"
)


def _with_refresh(state: TransitionState, refresh: Callable[[], RefreshPlan]) -> TransitionState:
    return replace(state, refresh=refresh)


def test_an_advance_whose_refresh_returns_findings_carries_them_in_its_result(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    calls: list[str] = []

    def refresh() -> RefreshPlan:
        calls.append(_stage_of(lamp_arm))  # it runs after the stage moved
        return RefreshPlan(RefreshKind.REOPENED, findings=(_REFRESH_FINDING,))

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert result.findings == (_REFRESH_FINDING,)
    assert result.refresh == "reopened"
    assert calls == ["specify"]


def test_a_refresh_that_raises_after_the_commit_gives_the_committed_result_and_an_error_finding(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)

    def refresh() -> RefreshPlan:
        raise OSError("the disk went away")

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert [(f.code, f.severity.value) for f in result.findings] == [
        ("flow.transition.refresh_failed", "error")
    ]
    assert "disk" not in result.findings[0].message
    assert result.refresh is None
    assert _stage_of(lamp_arm) == "specify"  # the commit stands
    assert _decision(lamp_arm, "DR-011").status.value == "approved"


def test_the_selection_refresh_of_the_project_runs_after_the_advance(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    state = _with_refresh(
        _state(lamp_arm, intent_flow), SelectionRefresh(lamp_arm, lambda: date(2026, 12, 11)).refresh
    )

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert (result.refresh, result.findings) == ("absent", ())


def test_no_refresh_runs_for_a_refused_call_or_a_step_that_moves_no_stage(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    calls: list[str] = []

    def refresh() -> RefreshPlan:
        calls.append("run")
        return RefreshPlan(RefreshKind.ABSENT)

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    refused = transition(state, to=Stage.specify, version="v1")

    _refused_with(refused, stage="intent")
    assert (calls, refused.refresh, refused.findings[0].code) == ([], None, "decision.approval_missing")


def test_an_alternate_edge_that_would_skip_an_open_gate_is_refused(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # parts to bom goes through gate detail; the parts gate, on parts to detail, is still open.
    flow = _two_edges_through_detail(flow_folder)
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _at(lamp_arm, "parts")
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.bom, version="v1")

    _refused_with(result, stage="parts")
    assert result.reason == (
        "the step parts to bom through gate detail would leave the stage past gate parts, "
        "with no decision that approves its edge parts to detail"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "detail", "version": "v1"}, False)
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_recorded_for_another_edge_of_the_gate_is_never_reused_for_this_one(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # detail's provisional on v1 names detail to bom; the call takes the alternate parts to bom through detail.
    flow = _two_edges_through_detail(flow_folder)
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 14, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(lamp_arm, 15, "detail", "provisional", transition={"from": "detail", "to": "bom"})
    _at(lamp_arm, "parts")
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.bom, version="v1")

    _refused_with(result, stage="parts")
    assert (
        result.reason
        == "the decision the step resolves to is not gate detail's on parts to bom through gate detail"
    )
    assert _project(lamp_arm) == before


def test_an_earlier_human_step_still_resolves_after_a_later_advance_and_writes_only_its_decision(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1 has advanced layout to parts (layout_freeze, DR-013) and parts to detail (parts, DR-014).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _at(lamp_arm, "detail")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-015")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-015")
    assert front.transition is not None
    assert (front.gate, front.transition.from_.value, front.transition.to.value) == (
        "layout_freeze",
        "layout",
        "parts",
    )


def test_a_failed_full_packet_voids_the_recorded_gate_before_its_human_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].state == "void"
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    # The pending VOID reopens layout: the stage reads as layout, and the refused call writes nothing. The
    # reopened gate's first step on v1 is refused for good, as v1's full check failed, so no step is named.
    _refused_with(result, stage="layout")
    assert result.findings == ()
    assert [(a.tool, a.arguments) for a in result.next_actions] == [("flow.guide", None)]
    assert _project(lamp_arm) == before


# --- the VOID cascade (FR-017, research R10; bhn-bq8) -----------------------------------------------------------


def _first_action(result: FlowResult) -> tuple[str, dict[str, Any] | None, bool]:
    first = result.next_actions[0]
    return (first.tool, first.arguments, first.needs_user)


class _MajorOn(NoLateFacts):
    """A MAJOR light-review finding on one version only."""

    def __init__(self, version: str) -> None:
        self.version = version

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        if version != self.version:
            return None
        return LightReviewFacts(findings=LightReviewFindings(items=[LightReviewFinding(severity="major")]))


def _voided_layout(root: Path, monkeypatch: pytest.MonkeyPatch, *, failing: bool = True) -> None:
    """The record at `parts` with layout_freeze's provisional decision DR-013 on v1, and v2 built with its one fast
    check passing. With `failing`, v1's full check failed: a pending VOID that no one recorded."""
    sha = _staged_record(root, carried=("validate", "full") if failing else ("validate",))
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")
    if failing:
        _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])


def _new_version_step(root: Path, flow: LoadedFlow, facts: FactReader | None = None) -> FlowResult:
    return transition(replace(_state(root, flow), facts=facts or NoLateFacts()), to=Stage.parts, version="v2")


@pytest.mark.parametrize("arrival", ["failing full check", "MAJOR light-review finding"])
def test_a_pending_void_is_recorded_at_the_next_allowed_call_before_that_calls_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, arrival: str
) -> None:
    failing = arrival == "failing full check"
    _voided_layout(lamp_arm, monkeypatch, failing=failing)
    reader = NoLateFacts() if failing else _MajorOn("v1")
    before = _project(lamp_arm)
    gate = _gates(lamp_arm, intent_flow, reader, "v1")["layout_freeze"]
    assert (gate.state, gate.version, gate.decision) == ("void", "v1", None)

    result = _new_version_step(lamp_arm, intent_flow, reader)

    # The check that made the result wrote nothing: the VOID is DR-014, the call's own provisional step DR-015.
    assert (result.status, result.voided, result.decision_id) == (EnvelopeStatus.ok, ("DR-014",), "DR-015")
    assert result.stage is Stage.parts
    void = _decision(lamp_arm, "DR-014")
    assert (void.status.value, void.gate, void.version, void.supersedes) == (
        "void",
        "layout_freeze",
        "v1",
        ["DR-013"],
    )
    assert void.approval is None
    assert void.evidence_sha256 == EVIDENCE
    step = _decision(lamp_arm, "DR-015")
    assert (step.status.value, step.gate, step.version) == ("provisional", "layout_freeze", "v2")
    # One record transaction: the VOID moves the stage back to layout and the step moves it on to parts again, so
    # product.yaml is left as it was.
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-014-layout-freeze-withdrawn-on-v1.md",
        "design/decisions/DR-015-layout-freeze-provisional-on-v2.md",
        "design/decisions/index.md",
    ]
    assert _gates(lamp_arm, intent_flow, reader, "v1", "v2")["layout_freeze"].state == "provisional"

    again = _new_version_step(lamp_arm, intent_flow, reader)

    # Offering the same result again writes no second VOID.
    assert (again.status, again.voided, again.decision_id) == (EnvelopeStatus.ok, (), "DR-015")
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == [
        "DR-014-layout-freeze-withdrawn-on-v1.md"
    ]


def test_pending_void_then_invalid_request(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _voided_layout(lamp_arm, monkeypatch)
    before = _project(lamp_arm)
    product = (lamp_arm / PRODUCT).read_bytes()

    result = transition(_state(lamp_arm, intent_flow), to=Stage.detail, version="v2")

    # An out-of-order request: refused, and no write of its own, the VOID included.
    _refused_with(result, stage="layout")
    assert result.voided == ()
    assert _first_action(result) == ("flow.transition", {"to": "parts", "version": "v2"}, False)
    assert _project(lamp_arm) == before
    assert (lamp_arm / PRODUCT).read_bytes() == product
    assert not [name for name in _decisions_of(lamp_arm) if "withdrawn" in name]
    # A fresh gate-state read already shows the gate void, and the voided stage.
    gate = _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"]
    assert (gate.state, gate.stage.value) == ("void", "layout")

    allowed = _new_version_step(lamp_arm, intent_flow)

    assert (allowed.status, allowed.voided, allowed.decision_id) == (EnvelopeStatus.ok, ("DR-014",), "DR-015")
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == [
        "DR-014-layout-freeze-withdrawn-on-v1.md"
    ]


def test_a_call_the_reopened_state_refuses_writes_no_void_and_names_the_gates_first_step_first(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _voided_layout(lamp_arm, monkeypatch)
    _derived_checks(monkeypatch, ["validate"], ("validate",))
    before = _project(lamp_arm)

    result = _new_version_step(lamp_arm, intent_flow)

    # The provisional step on v2 is refused (its required check is stale), so the VOID waits too. The reopened
    # gate's first step on v2 is that very call, so it is not named: its prerequisite, the check, is.
    _refused_with(result, stage="layout")
    assert [f.code for f in result.findings] == ["approval.provisional_check"]
    assert [(a.tool, a.arguments) for a in result.next_actions] == [
        ("checks.run", {"version": "v2", "check": "validate"}),
    ]
    assert _project(lamp_arm) == before


def _user_void_record(root: Path) -> None:
    """The record at `bom`, built on v1: intent, variant and layout_freeze approved, parts provisional and detail
    approved, all on v1."""
    _at(root, "bom")
    _decide(root, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "detail", "approved", transition={"from": "detail", "to": "bom"})
    build(root)


def test_a_user_void_with_an_approval_reopens_the_stages_the_void_scope_selects_and_moves_the_stage_back(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _user_void_record(lamp_arm)
    before_gates = _gates(lamp_arm, intent_flow, None, "v1")
    assert {g: before_gates[g].state for g in ("intent", "layout_freeze", "parts", "detail")} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "provisional",
        "detail": "approved",
    }
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    assert (result.status, result.decision_id, result.voided) == (EnvelopeStatus.ok, "DR-016", ())
    assert result.stage is Stage.parts
    assert _stage_of(lamp_arm) == "parts"
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-withdrawn-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    void = _decision(lamp_arm, "DR-016")
    assert (void.status.value, void.gate, void.stage.value, void.version, void.supersedes) == (
        "void",
        "parts",
        "parts",
        "v1",
        ["DR-014"],
    )
    assert void.approval is not None
    assert (void.approval.channel.value, void.approval.by) == ("chat", "the owner")
    after = _gates(lamp_arm, intent_flow, None, "v1")
    # parts voids; detail, built on v1, reopens; the earlier stages keep their state.
    assert {g: after[g].state for g in ("intent", "layout_freeze", "parts", "detail")} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "void",
        "detail": "open",
    }
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == ["DR-016-parts-withdrawn-on-v1.md"]


def test_a_user_void_without_an_approval_is_refused_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _user_void_record(lamp_arm)
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=TransitionRequest(decision="void"),
    )

    _refused_with(result, stage="bom")
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _first_action(result) == (
        "flow.transition",
        {"to": "detail", "version": "v1", "decision": "void"},
        True,
    )
    assert _project(lamp_arm) == before


def _unrecordable_layout(root: Path, monkeypatch: pytest.MonkeyPatch, *, design_freeze: bool) -> None:
    """The record at `detail`: layout_freeze's provisional decision DR-013 on v1 holds no evidence digest (the 2.0.0
    shape), so the engine can't record the VOID v1's failed full check forms, and v2 is built with its one fast
    check passing. With `design_freeze`, that single human gate is approved on v1 (DR-014) and reopens with the
    VOID: a failed full check alone doesn't void a single human gate."""
    sha = _staged_record(root, carried=("validate", "full"))
    _decide(
        root,
        13,
        "layout_freeze",
        "provisional",
        evidence_sha256=None,
        transition={"from": "layout", "to": "parts"},
    )
    if design_freeze:
        _decide(
            root,
            14,
            "design_freeze",
            "approved",
            stage="design_freeze",
            transition={"from": "design_freeze", "to": "release"},
        )
    _at(root, "detail")
    _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])


_HELD = (
    "Ask the user how to go on: gate layout_freeze stays void on v1 and takes no step. The engine can't record the "
    "VOID of DR-013, which holds no evidence digest, and a VOID the user names through flow.transition needs that "
    "digest too. The hold ends once a VOID of DR-013 is on the record or the result that voids v1 no longer "
    "stands. Don't take another step, a wrapper or another tool to get past this gate."
)


def test_a_step_that_would_hide_a_pending_void_the_engine_cant_record_is_refused_and_the_gates_stay_void(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=True)
    gates = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (gates["layout_freeze"].state, gates["design_freeze"].state) == ("void", "open")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v2")

    # A provisional decision on v2 would replace the void gate, and design_freeze's approval on v1 would count again.
    _refused_with(result, stage="layout")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.void_unrecorded", "layout_freeze")
    ]
    # The finding points to the decision the VOID withdraws, on its front-matter line (FR-041): DR-013 holds no
    # evidence_sha256, so the line is the front matter's first.
    assert [(f.path, f.pointer, f.line) for f in result.findings] == [
        ("design/decisions/DR-013-layout-freeze-provisional.md", "/evidence_sha256", 2)
    ]
    assert result.reason == (
        "gate layout_freeze holds a pending VOID the engine can't record, so it takes no step on any version, "
        "and layout to parts through gate layout_freeze is refused"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (fresh["layout_freeze"].state, fresh["layout_freeze"].version) == ("void", "v1")
    assert fresh["design_freeze"].state == "open"


_HELD_STEPS = {
    "a replacement on v2 that reads void too": (
        "v2",
        TransitionRequest(),
        _MajorOn("v2"),
    ),
    "a clean replacement on v2": ("v2", TransitionRequest(), NoLateFacts()),
    "a replay on v1": ("v1", TransitionRequest(), NoLateFacts()),
    "a VOID the user names on v1": ("v1", _approval_request(decision="void"), NoLateFacts()),
}


@pytest.mark.parametrize("case", list(_HELD_STEPS))
def test_every_step_through_a_gate_whose_pending_void_the_engine_cant_record_is_refused_and_the_void_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    # No downstream approval would count again, so only the gate's identity holds the step: a provisional decision
    # on v2 that reads void too would replace v1's pending VOID with one on v2, and v1's VOID would be gone.
    version, request, reader = _HELD_STEPS[case]
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    before = _project(lamp_arm)

    result = transition(
        replace(_state(lamp_arm, intent_flow), facts=reader), to=Stage.parts, version=version, request=request
    )

    _refused_with(result, stage="layout")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.void_unrecorded", "layout_freeze")
    ]
    assert [(a.tool, a.needs_user, a.reason) for a in result.next_actions] == [("flow.guide", True, _HELD)]
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, reader, "v1", "v2")["layout_freeze"]
    assert (fresh.state, fresh.version, fresh.pending_void) == ("void", "v1", True)


def test_a_refusal_never_recommends_a_step_through_a_gate_whose_pending_void_the_engine_cant_record(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.detail, version="v2")

    # No edge leaves layout for detail; the one that leaves it is layout_freeze's, which takes no step, so the next
    # action asks the user rather than naming it, and the reason names the hold, never the held step.
    _refused_with(result, stage="layout")
    assert result.reason == (
        "no edge leaves layout for detail; a pending VOID the engine can't record holds gate layout_freeze, "
        "so no step goes through it until the hold ends"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_an_ambiguous_refusal_names_no_step_through_or_past_a_held_gate(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two edges leave layout: layout_freeze's, which its pending VOID holds, and a plain one to detail. The reason
    # names the plain step and the hold, and never the step through the held gate.
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    two_ways = _with_edge(intent_flow, {"from": "layout", "to": "detail"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, two_ways), version="v2")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "more than one edge leaves layout: layout to detail; name `to`; a pending VOID the engine can't record "
        "holds gate layout_freeze, so no step goes through it until the hold ends"
    )
    # The plain step to detail is no next action either: it skips the held gate, so the transition refuses it.
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_a_step_past_a_held_gate_names_the_hold_in_its_reason_as_its_action_does(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The plain edge to detail, taken by name, skips layout_freeze, which its pending VOID holds: the reason names
    # the hold, never the held step, as the next action asks the user (bhn-mucwu).
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    two_ways = _with_edge(intent_flow, {"from": "layout", "to": "detail"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, two_ways), to=Stage.detail, version="v2")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "the step layout to detail would leave the stage past gate layout_freeze, which a pending VOID the engine "
        "can't record holds, so no step goes through it until the hold ends"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_an_unrecorded_void_finding_names_no_line_when_the_withdrawn_decisions_file_doesnt_read(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    read = transition_checks.read_text

    def unreadable(root: Path, path: str, at: str | None = None) -> str:
        if path.startswith("design/decisions/DR-013"):
            raise RecordReadError(path, "unreadable")
        return read(root, path, at)

    monkeypatch.setattr(transition_checks, "read_text", unreadable)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v2")

    assert [(f.code, f.path, f.pointer, f.line) for f in result.findings] == [
        (
            "flow.transition.void_unrecorded",
            "design/decisions/DR-013-layout-freeze-provisional.md",
            "/evidence_sha256",
            None,
        )
    ]


def _reapproved_on_v2(root: Path) -> None:
    """The record at `detail`: parts approved on v1 (DR-015), then layout_freeze voided on v1 (DR-016), which
    reopens parts, and both gates taken again on v2, parts approved there by DR-019."""
    _at(root, "detail")
    _decide(root, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(
        root, 16, "layout_freeze", "void", supersedes=["DR-013"], transition={"from": "layout", "to": "parts"}
    )
    v2 = {"version": "v2"}
    _decide(root, 17, "layout_freeze", "approved", **v2, transition={"from": "layout", "to": "parts"})
    _decide(root, 18, "parts", "provisional", **v2, transition={"from": "parts", "to": "detail"})
    _decide(root, 19, "parts", "approved", **v2, transition={"from": "parts", "to": "detail"})
    build(root)
    build(root, "v2")


def test_a_user_void_on_an_old_version_is_refused_and_the_new_versions_approval_and_stage_stay(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _reapproved_on_v2(lamp_arm)
    parts = _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"]
    assert (parts.state, parts.version, parts.decision) == ("approved", "v2", "DR-019")
    before = _project(lamp_arm)

    stale = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    # DR-014, parts' provisional decision on v1, is not what the gate rests on, so its VOID is refused.
    _refused_with(stale, stage="detail")
    assert [f.code for f in stale.findings] == ["flow.transition.void_not_active"]
    assert _first_action(stale) == (
        "flow.transition",
        {"to": "detail", "version": "v2", "decision": "void"},
        True,
    )
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"]
    assert (fresh.state, fresh.version, fresh.decision) == ("approved", "v2", "DR-019")
    assert _stage_of(lamp_arm) == "detail"

    active = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v2",
        request=_approval_request(decision="void"),
    )

    # The next action, the VOID of the active version, withdraws parts' provisional decision on v2.
    assert (active.status, active.decision_id, active.stage) == (EnvelopeStatus.ok, "DR-020", Stage.parts)
    assert _decision(lamp_arm, "DR-020").supersedes == ["DR-018"]


def test_the_replacement_of_a_void_on_an_old_version_binds_to_the_active_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _reapproved_on_v2(lamp_arm)

    stale = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    assert [a.arguments for a in stale.next_actions] == [
        {"to": "detail", "version": "v2", "decision": "void"}
    ]
    assert stale.bindings == ("v2",)


def test_a_step_is_judged_on_the_record_its_pending_void_leaves_and_both_are_written_in_one_transaction(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # layout_freeze is provisional on v1 with a passing full check, so its human step is due. parts holds a
    # person's scoped approval on v2 (DR-014), and v2's full check failed: a pending VOID that withdraws DR-014, and
    # with it the baseline of every item the approval listed, so the gate view it leaves differs from the one the
    # record on disk gives.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    scope = item_scope(lamp_arm, _record(lamp_arm)).scope()
    assert scope.items
    v2 = build(lamp_arm, "v2", carried=("full",))
    _decide(
        lamp_arm,
        14,
        "parts",
        "approved",
        version="v2",
        scope=scope.model_dump(mode="json", by_alias=True, exclude_none=True),
        transition={"from": "parts", "to": "detail"},
    )
    _at(lamp_arm, "detail")
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "fail"), v2)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    assert _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"].state == "void"
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    # The view the user approved is the one the VOID leaves; the VOID and the approval land together.
    assert (result.status, result.reason) == (EnvelopeStatus.ok, None)
    assert (result.voided, result.decision_id, result.stage) == (("DR-015",), "DR-016", Stage.parts)
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-parts-withdrawn-on-v2.md",
        "design/decisions/DR-016-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    assert _decision(lamp_arm, "DR-015").supersedes == ["DR-014"]
    assert _stage_of(lamp_arm) == "parts"
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (fresh["parts"].state, fresh["parts"].decision) == ("void", "DR-015")
    assert fresh["layout_freeze"].approved


def test_an_ordered_commit_whose_id_moved_writes_none_of_its_decisions(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    boundary = _state(lamp_arm, intent_flow).boundary
    first = _decision_text(lamp_arm, 11, "intent")
    second = _decision_text(lamp_arm, 12, "intent")
    before = _project(lamp_arm)

    with boundary.write([PRODUCT]) as session:
        moved = session.commit_ordered([first, second], {}, ["DR-011", "DR-013"])

    assert moved.decision_id is None
    assert [f.code for f in moved.findings] == ["flow.write.conflict"]
    assert _project(lamp_arm) == before

    with boundary.write([PRODUCT]) as session:
        written = session.commit_ordered([first, second], {}, ["DR-011", None])

    assert (written.decision_id, written.findings) == ("DR-012", ())
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-011-intent-approved.md",
        "design/decisions/DR-012-intent-approved.md",
        "design/decisions/index.md",
    ]
    index = (lamp_arm / "design/decisions/index.md").read_text(encoding="utf-8")
    assert "[DR-011]" in index and "[DR-012]" in index


def test_an_ordered_commit_refuses_a_design_decision_with_a_migrated_gate_trace_as_commit_does(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    boundary = _state(lamp_arm, intent_flow).boundary
    front = DesignDecision(
        id="DR-012", kind="design", title="A prototype gate", date="2026-11-20", status=Status1.accepted,
        migrated_gate=MigratedGate(from_=Stage.layout, to=Stage.parts),
    )  # fmt: skip
    traced = Decision(slug="a-prototype-gate", front=front, body="A prototype gate.\n")
    before = _project(lamp_arm)

    with boundary.write([PRODUCT]) as session:
        refused = session.commit_ordered([_decision_text(lamp_arm, 11, "intent"), traced], {}, [None, None])

    assert refused.decision_id is None
    assert [f.code for f in refused.findings] == ["flow.write.migrated_gate"]
    assert _project(lamp_arm) == before


def _decision_text(root: Path, number: int, gate: str) -> Decision:
    """The gate decision `_decide` would write, as a Decision, without writing it."""
    _decide(root, number, gate, "approved", transition={"from": "intent", "to": "specify"})
    [path] = (root / "design" / "decisions").glob(f"DR-{number:03d}-*.md")
    found = decision_from_text(path.name, path.read_text(encoding="utf-8"))
    path.unlink()
    return found


def test_a_provisional_step_on_main_is_refused_until_its_required_checks_are_derived(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # The unpatched production path: no producer derives version.provisional_checks yet (STUB(bhn-bdbzh)), so the
    # provisional step fails closed and nothing advances.
    _staged_record(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_checks_unknown", "/version")
    ]
    assert _project(lamp_arm) == before


def test_a_call_and_its_request_naming_two_targets_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request(to="concept")
    )

    _refused_with(result, stage="intent")
    assert (
        result.reason == "the call and its request name two different `to` values, and an approval is for one"
    )
    assert _project(lamp_arm) == before


def test_hand_edited_stage(lamp_arm: Path, intent_flow: LoadedFlow) -> None:
    # the record stands at `layout`, and no decision approves the intent or the variant gate
    before = _project(lamp_arm)
    gates = tuple(_derive(lamp_arm, intent_flow, NoLateFacts()).gates)

    behind = unapproved_edges(intent_flow, gates, Stage.layout)
    found = stage_findings(behind, 12)  # `flow.stage` is on line 12 of product.yaml (FR-041)
    result = transition(_state(lamp_arm, intent_flow), request=_approval_request(version="v1"))

    assert [(f.code, f.subject, f.pointer, f.line) for f in found] == [
        ("flow.stage.unapproved", "intent", "/flow/stage", 12),
        ("flow.stage.unapproved", "variant", "/flow/stage", 12),
    ]
    _refused_with(result, stage="layout")
    assert (
        result.reason
        == "the stage is past gate intent with no decision that approves its edge intent to specify"
    )
    assert result.findings == found
    # The gate's own step is refused from here too, so the next action is the question that names the repair, and
    # each finding's action names the same one.
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _STAGE_REPAIR)
    ]
    assert {f.action for f in found} == {
        "Ask the user: flow.transition refuses every step from this stage. Setting flow.stage back to intent by "
        "hand lets gate intent's step be taken."
    }
    missing = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request(version="v1")
    )
    _refused_with(missing, stage="layout")
    assert missing.reason == result.reason
    assert _project(lamp_arm) == before


_STAGE_REPAIR = (
    "Ask the user how to go on: flow.stage in design/product.yaml stands past gate intent, which no decision "
    "approves, so flow.transition refuses every step from this stage, that gate's own step too. Setting "
    "flow.stage back to intent by hand, where the step intent to specify through gate intent leaves from, lets "
    "that step be taken; the engine has no step that repairs the stage yet. Don't take another step, a wrapper or "
    "another tool to get past this gate."
)


# test_validate.py:758 and :771 (an accepted decision approves; a missing or malformed one never does and says why)


def test_an_approved_decision_for_the_edge_approves_the_stage_past_it(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "specify")
    _decide(lamp_arm, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})

    gates = tuple(_derive(lamp_arm, intent_flow, NoLateFacts()).gates)

    assert unapproved_edges(intent_flow, gates, Stage.specify) == ()


@pytest.mark.parametrize("status", ["provisional", "void"])
def test_any_other_status_approves_nothing(lamp_arm: Path, intent_flow: LoadedFlow, status: str) -> None:
    _at(lamp_arm, "specify")
    _decide(lamp_arm, 11, "intent", status, transition={"from": "intent", "to": "specify"})

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="specify")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "intent")]


def test_a_missing_or_malformed_decision_never_approves_and_says_why(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "specify")

    missing = transition(_state(lamp_arm, intent_flow))

    _refused_with(missing, stage="specify")
    assert [(f.code, f.subject) for f in missing.findings] == [("flow.stage.unapproved", "intent")]

    folder = lamp_arm / "design" / "decisions"
    (folder / "DR-011-intent-approved.md").write_text("# not a record\n", encoding="utf-8")
    before = _project(lamp_arm)

    malformed = transition(_state(lamp_arm, intent_flow))

    assert malformed.status is EnvelopeStatus.error
    assert [f.path for f in malformed.findings] == ["design/decisions/DR-011-intent-approved.md"]
    assert _project(lamp_arm) == before


def _bom_edge_flow(flow_folder: Path) -> LoadedFlow:
    """The prototype flow whose plain edge `bom` to `analysis` has a guard the lamp-arm record holds."""
    return _edited_flow(flow_folder, ("guard: record.bom.reconciled", "guard: record.interfaces.present"))


def _approve_gates_before_bom(root: Path, *, detail: dict[str, Any]) -> None:
    """Hand-edit the stage to `bom` and decide each gate behind it; `detail` is the detail gate's own decision."""
    _at(root, "bom")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "detail", **detail)


def test_a_void_request_on_a_plain_edge_is_refused_and_the_stage_and_files_stay(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "approved", "transition": {"from": "detail", "to": "bom"}}
    )
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), request=_approval_request(version="v1", decision="void"))

    _refused_with(result, stage="bom")
    assert (
        result.reason
        == "a request with a decision is not taken by this call, so the stage does not move along bom to analysis"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "analysis"}, False)
    ]
    assert _stage_of(lamp_arm) == "bom"
    assert _project(lamp_arm) == before


def test_a_staged_decision_with_no_transition_does_not_close_its_gate_for_the_order_check(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(lamp_arm, detail={"status": "provisional"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert (
        result.reason == "the stage is past gate detail with no decision that approves its edge detail to bom"
    )
    assert _project(lamp_arm) == before


def test_a_staged_decision_naming_its_own_edge_closes_its_gate_for_the_order_check(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "bom"}}
    )

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.analysis)
    assert _stage_of(lamp_arm) == "analysis"


def test_a_record_past_the_assembly_budget_is_an_error_with_one_too_large_finding_and_no_write(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    nest_a_deep_chain(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == ["assembly.too_large"]
    assert result.decision_id is None
    assert _project(lamp_arm) == before


def test_a_versionless_plain_edge_on_a_record_past_the_assembly_budget_is_an_error_and_writes_nothing(
    lamp_arm: Path, flow_folder: Path
) -> None:
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    nest_a_deep_chain(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain))

    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == ["assembly.too_large"]
    assert _stage_of(lamp_arm) == "ground"
    assert _project(lamp_arm) == before


def _two_edges_through_detail(flow_folder: Path) -> LoadedFlow:
    """The `bom` flow with a second edge, `parts` to `bom`, through the same gate as `detail` to `bom`."""
    return _edited_flow(
        flow_folder,
        ("guard: record.bom.reconciled", "guard: record.interfaces.present"),
        (
            "  - {from: detail, to: bom, gate: detail}\n",
            "  - {from: detail, to: bom, gate: detail}\n  - {from: parts, to: bom, gate: detail}\n",
        ),
    )


def test_a_gate_on_two_edges_is_closed_by_a_decision_naming_the_edge_the_record_took(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _two_edges_through_detail(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "bom"}}
    )

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    assert result.reason is None
    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.analysis)
    assert _stage_of(lamp_arm) == "analysis"


def test_a_gate_on_two_edges_is_not_closed_by_a_decision_naming_neither(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _two_edges_through_detail(flow_folder)
    _approve_gates_before_bom(lamp_arm, detail={"status": "provisional"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert _project(lamp_arm) == before


def test_a_decision_for_an_edge_ahead_of_the_stage_does_not_close_the_gate_behind_it(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _edited_flow(
        flow_folder,
        ("guard: record.bom.reconciled", "guard: record.interfaces.present"),
        (
            "  - {from: detail, to: bom, gate: detail}\n",
            "  - {from: detail, to: bom, gate: detail}\n  - {from: detail, to: design_freeze, gate: detail}\n",
        ),
    )
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "design_freeze"}}
    )
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert _project(lamp_arm) == before


def test_a_hand_edit_to_the_last_stage_reports_the_unapproved_gates_not_a_missing_edge(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "release")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="release")
    assert (
        result.reason
        == "the stage is past gate intent with no decision that approves its edge intent to specify"
    )
    assert [f.subject for f in result.findings] == [
        "intent",
        "variant",
        "layout_freeze",
        "parts",
        "detail",
        "analysis",
        "design_freeze",
    ]
    assert [(a.tool, a.reason) for a in result.next_actions] == [("flow.guide", _STAGE_REPAIR)]
    assert _project(lamp_arm) == before


def test_an_approval_with_no_version_is_refused_as_evidence_unavailable_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request())

    assert result.status.value == "refused"
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.evidence_unavailable", "/version")]
    assert result.decision_id is None
    assert _stage_of(lamp_arm) == "intent"
    assert _project(lamp_arm) == before


def test_a_step_the_profile_marks_agent_owned_moves_with_no_approval_and_records_the_profile(
    lamp_arm: Path, hybrid_folder: Path
) -> None:
    # the hybrid profile's intent gate has `asks_user: false`; the lamp-arm record has no selection decision yet
    hybrid = _edited_flow(
        hybrid_folder, ("        - record.selection.decision.present\n", "        - 1 == 1\n")
    )
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _at(lamp_arm, "intent")
    build(lamp_arm)

    result = transition(_state(lamp_arm, hybrid), to=Stage.specify, version="v1")

    assert result.reason is None
    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, "DR-011")
    assert _stage_of(lamp_arm) == "specify"
    front = _decision(lamp_arm, "DR-011")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )


def test_no_step_function_takes_more_than_five_arguments() -> None:
    modules = (
        transition_module,
        transition_approval,
        transition_checks,
        transition_edges,
        transition_load,
        transition_state,
    )
    functions = [
        found
        for module in modules
        for found in vars(module).values()
        if inspect.isfunction(found) and found.__module__ == module.__name__
    ]

    assert functions
    assert all(len(inspect.signature(function).parameters) <= 5 for function in functions)
