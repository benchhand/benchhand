# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The request rules of the decision writer, `decision_for_request` (spec 012, B2; bead `bhn-pah5n`): FR-009,
FR-010, FR-044, FR-047 (writer part), FR-062 and FR-072.

Each case runs the production path: the effective policy comes from `PolicyService.load` over a project's
`design/policy.yaml`, the decision comes from `decision_for_request`, and the write boundary renders it through
`FlowDecisionWriter` and writes it with the index. Each refusal is checked against a snapshot of the project tree."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.flow.flow_schema import TransitionApproval, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision
from benchhand_contracts.models.record.policy_schema import Mode
from benchhand_core.flow.approval_scope import ItemScope
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_request import (
    RequestContext,
    decision_for_request,
    engine_void,
    view_for_request,
)
from benchhand_core.flow.decision_writer import FlowDecisionWriter, GateDecisionError, declared_edges
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.policy import GateMode, PolicyService, Source, asks_user_by_gate
from benchhand_core.record import documents, store
from benchhand_core.record.model import Decision, as_json
from benchhand_core.record.validate import validate

from .conftest import SyntaxOnlyCel, flow_source, verified_bundles

DIGEST = "ab" * 32
DAY = "2026-12-11"
# The approval scope these request cases give the writer, an empty one (FR-057): they judge the request rules.
NO_ITEMS = ItemScope(())
APPROVAL = {"channel": "chat", "by": "the user", "quote": "Yes, go ahead."}
POLICY = "design/policy.yaml"
DEFAULT_POLICY = {"policy_version": 1}
LISTING = "cd" * 32
# The digests of the views these cases show, over an empty listing and the evidence DIGEST: brief gate on
# specify to concept, detail gate on detail to bom, and the edgeless release gate, each on v3.
BRIEF_VIEW = "6fbf92da0919cbc63cc7f2a1ebca50ceb1985d144369a00b529d61ef166c7fcb"
DETAIL_VIEW = "15de580b7e6df1dfd0ef43b7bafb8c8050ac5acce1a46dd1c50837b41fc29862"
RELEASE_VIEW = "d58b7b75aa7a92ada588d3c144e74ea278af72394d6a64765cca8b3197c043df"


def _flow(folder: Path) -> Flow:
    load = load_flow(flow_source(folder), cel=SyntaxOnlyCel(), rule_lists=verified_bundles(folder))
    assert load.flow is not None, load.issues
    return load.flow.flow


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


def _load(root: Path, flow: Flow) -> Any:
    return PolicyService(WriteBoundary(root, FlowDecisionWriter()), flow).load()  # type: ignore[arg-type]


def _policy(root: Path, flow: Flow) -> Any:
    load = _load(root, flow)
    assert load.policy is not None, load.findings
    return load.policy


def _write_policy(root: Path, policy: dict[str, Any]) -> None:
    (root / POLICY).write_text(yaml.safe_dump(policy), encoding="utf-8")


def _context(
    root: Path, flow: Flow, stage: Stage, decisions: list[GateDecision] | None = None
) -> RequestContext:
    return RequestContext(flow, _policy(root, flow), stage, decisions or [], DIGEST, DAY, scope=NO_ITEMS)


def _request(**fields: Any) -> TransitionRequest:
    return TransitionRequest.model_validate(fields)


def _tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but the project lock, which taking the lock creates empty."""
    lock = root / ".benchhand" / "lock"
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path != lock
    }


def _write(root: Path, decision: Decision, flow: Flow) -> Decision:
    """The decision through the write boundary and the flow writer of `flow`, read back from the project."""
    with WriteBoundary(root, FlowDecisionWriter(declared_edges(flow))).write([]) as session:
        outcome = session.commit(decision, {})
    assert outcome.findings == () and outcome.decision_id is not None, outcome
    path = next((root / documents.DECISIONS_DIR).glob(f"{outcome.decision_id}-*.md"))
    return store.decision_from_text(path.name, path.read_text(encoding="utf-8"))


def decide(context: RequestContext, request: TransitionRequest) -> Decision:
    """`decision_for_request` as the transition service reaches it: the context holds the listing of the record (an
    empty one when the case gives none, the evidence digest in it), and an approval carries the `listing_sha256` of
    the view of the step it resolves to when it names none. A request that resolves to no step is judged as given."""
    if context.listing is None:
        context = dataclasses.replace(context, listing=Listing(evidence_sha256=context.evidence_sha256))
    if request.approval is not None and request.listing_sha256 is None:
        try:
            digest = view_for_request(context, request).listing_sha256
        except GateDecisionError:
            return decision_for_request(context, request)
        request = request.model_copy(update={"listing_sha256": digest})
    return decision_for_request(context, request)


def _refused(root: Path, context: RequestContext, request: TransitionRequest) -> GateDecisionError:
    """The refusal of `request`, with the tree left as it was."""
    before = _tree(root)
    with pytest.raises(GateDecisionError) as refusal:
        decide(context, request)
    assert _tree(root) == before
    return refusal.value


def _front(decision: Decision) -> GateDecision:
    assert isinstance(decision.front, GateDecision)
    return decision.front


def _provisional(number: int, gate: str, edge: tuple[str, str], version: str = "v3") -> GateDecision:
    return GateDecision.model_validate(
        {
            "id": f"DR-{number:03d}",
            "kind": "gate",
            "title": f"{gate} provisional",
            "date": DAY,
            "status": "provisional",
            "gate": gate,
            "stage": edge[0],
            "version": version,
            "transition": {"from": edge[0], "to": edge[1]},
            "evidence_sha256": DIGEST,
            "approval": {"channel": "auto", "by": "the engine"},
        }
    )


def _with_edge(flow: Flow, edge: dict[str, str]) -> Flow:
    """`flow` with one more declared edge."""
    from benchhand_contracts.models.flow.flow_schema import FlowEdge

    return flow.model_copy(update={"edges": [*flow.edges, FlowEdge.model_validate(edge)]})


# --- the resolved approval requirement (FR-009) --------------------------------------------------------------


def test_a_default_hybrid_detail_step_is_written_through_channel_auto_with_no_human_approval(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY)
    context = _context(lamp_arm, hybrid, Stage.detail)

    decision = decide(context, _request(to="bom", version="v3", approval=APPROVAL))
    written = _front(_write(lamp_arm, decision, context.flow))

    assert written.approval is not None and written.approval.channel is Channel.auto
    # the request's approval is validated but not recorded for an agent-owned step
    assert written.approval.quote is None
    assert (
        "asks_user" not in as_json(written)
        and written.approval.by == "the flow profile marks the step agent-owned"
    )
    assert (written.gate, written.stage.value, written.version) == ("detail", "detail", "v3")
    assert written.transition is not None and written.transition.to.value == "bom"
    assert written.evidence_sha256 == DIGEST


def test_a_commitment_step_without_an_approval_is_refused_and_names_it_in_next_actions(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _context(lamp_arm, hybrid, Stage.specify)

    refusal = _refused(lamp_arm, context, _request(to="concept", version="v3"))

    assert refusal.finding.code == "decision.approval_missing" and refusal.finding.pointer == "/approval"
    (action,) = refusal.next_actions
    assert action.tool == "flow.transition" and action.needs_user
    assert action.arguments == {"to": "concept", "version": "v3", "listing_sha256": BRIEF_VIEW}
    assert "approval" in action.reason


def test_a_commitment_step_with_an_approval_carries_it(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(lamp_arm, hybrid, Stage.specify)

    decision = decide(context, _request(to="concept", version="v3", approval=APPROVAL))
    written = _front(_write(lamp_arm, decision, context.flow))

    assert written.gate == "brief" and written.status.value == "approved"
    assert (
        written.approval is not None
        and written.approval.model_dump(exclude_none=True, mode="json") == APPROVAL
    )


def test_a_project_policy_that_sets_detail_to_ask_refuses_a_request_without_an_approval(
    lamp_arm: Path, hybrid: Flow
) -> None:
    (lamp_arm / POLICY).write_text(
        yaml.safe_dump({"policy_version": 1, "gates": {"detail": {"mode": "ask"}}}), encoding="utf-8"
    )
    context = _context(lamp_arm, hybrid, Stage.detail)

    refusal = _refused(lamp_arm, context, _request(to="bom", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"
    assert [(a.arguments, a.needs_user) for a in refusal.next_actions] == [
        ({"to": "bom", "version": "v3", "listing_sha256": DETAIL_VIEW}, True)
    ]
    with_approval = decide(context, _request(to="bom", version="v3", approval=APPROVAL))
    approval = _front(with_approval).approval
    assert approval is not None and approval.channel is Channel.chat


def test_a_gate_with_auto_mode_cites_the_relaxation_decision(lamp_arm: Path, hybrid: Flow) -> None:
    policy = {"policy_version": 1, "gates": {"analysis": {"mode": "auto", "decision": "DR-010"}}}
    (lamp_arm / POLICY).write_text(yaml.safe_dump(policy), encoding="utf-8")
    context = _context(lamp_arm, hybrid, Stage.analysis)

    decision = decide(context, _request(to="critique", version="v3"))
    front = _front(decision)

    assert front.approval is not None and front.approval.channel is Channel.auto
    assert front.relaxation == "DR-010" and "auto" in (front.approval.by or "")


def test_a_missing_policy_file_requires_the_approval_of_an_agent_owned_step(
    lamp_arm: Path, hybrid: Flow
) -> None:
    assert not (lamp_arm / POLICY).exists()
    load = _load(lamp_arm, hybrid)
    assert load.policy is not None and load.policy.mode("detail").source is Source.no_policy
    context = RequestContext(hybrid, load.policy, Stage.detail, [], DIGEST, DAY, scope=NO_ITEMS)

    refusal = _refused(lamp_arm, context, _request(to="bom", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"
    front = _front(decide(context, _request(to="bom", version="v3", approval=APPROVAL)))
    assert front.approval is not None and front.approval.channel is Channel.chat


def test_a_malformed_policy_file_requires_the_approval_of_an_agent_owned_step(
    lamp_arm: Path, hybrid: Flow
) -> None:
    (lamp_arm / POLICY).write_text("policy_version: [not, a, version\n", encoding="utf-8")
    load = _load(lamp_arm, hybrid)
    assert load.policy is None and load.findings
    context = RequestContext(hybrid, load.policy, Stage.detail, [], DIGEST, DAY, scope=NO_ITEMS)

    refusal = _refused(lamp_arm, context, _request(to="bom", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"


def test_a_policy_file_with_an_unrecognised_mode_requires_the_approval_of_an_agent_owned_step(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY | {"gates": {"detail": {"mode": "maybe"}}})
    load = _load(lamp_arm, hybrid)
    assert load.policy is None and load.findings
    context = RequestContext(hybrid, load.policy, Stage.detail, [], DIGEST, DAY, scope=NO_ITEMS)

    refusal = _refused(lamp_arm, context, _request(to="bom", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"


def test_a_gate_mode_that_is_no_mode_needs_the_approval_whatever_asks_user_says() -> None:
    unknown: Any = "maybe"
    for source in (Source.default, Source.gate):
        assert GateMode(unknown, source, None, asks_user=False).needs_approval
        assert GateMode(unknown, source, None, asks_user=True).needs_approval
    assert not GateMode(Mode.auto, Source.gate, "DR-010", asks_user=True).needs_approval


def test_a_valid_policy_exempts_the_agent_owned_step_and_an_auto_mode_gate_only(
    lamp_arm: Path, hybrid: Flow
) -> None:
    policy = DEFAULT_POLICY | {"gates": {"analysis": {"mode": "auto", "decision": "DR-010"}}}
    _write_policy(lamp_arm, policy)
    detail = _context(lamp_arm, hybrid, Stage.detail)
    analysis = _context(lamp_arm, hybrid, Stage.analysis)
    brief = _context(lamp_arm, hybrid, Stage.specify)

    for context, to in ((detail, "bom"), (analysis, "critique")):
        approval = _front(decide(context, _request(to=to, version="v3"))).approval
        assert approval is not None and approval.channel is Channel.auto
    assert _refused(lamp_arm, brief, _request(to="concept", version="v3")).finding.code == (
        "decision.approval_missing"
    )


def test_the_retry_of_a_missing_approval_carries_the_digest_of_the_fresh_view_and_the_release_marker(
    lamp_arm: Path, hybrid: Flow
) -> None:
    approve = _context(lamp_arm, hybrid, Stage.specify)
    refusal = _refused(lamp_arm, approve, _request(to="concept", version="v3", listing_sha256=LISTING))
    (action,) = refusal.next_actions
    assert action.arguments == {"to": "concept", "version": "v3", "listing_sha256": BRIEF_VIEW}
    assert refusal.gate_view is not None and refusal.gate_view.listing_sha256 == BRIEF_VIEW

    release = _context(lamp_arm, hybrid, Stage.release)
    marker = {"gate": "release", "status": "approved"}
    request = _request(to="release", version="v3", decision=marker, listing_sha256=LISTING)
    (action,) = _refused(lamp_arm, release, request).next_actions
    assert action.arguments == {
        "to": "release",
        "version": "v3",
        "decision": marker,
        "listing_sha256": RELEASE_VIEW,
    }
    assert TransitionRequest.model_validate(action.arguments).decision is not None


def test_the_retry_of_a_void_without_an_approval_keeps_the_listing_digest(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _context(
        lamp_arm, hybrid, Stage.parts, [_provisional(12, "layout_freeze", ("layout", "parts"))]
    )

    refusal = _refused(lamp_arm, context, _request(decision="void", version="v3", listing_sha256=LISTING))

    (action,) = refusal.next_actions
    assert action.arguments == {
        "to": "parts",
        "version": "v3",
        "decision": "void",
        "listing_sha256": LISTING,
    }


# --- an approval that is no person's (FR-002, FR-072) --------------------------------------------------------


def _unvalidated(**approval: Any) -> Any:
    """The fields of a request whose approval skips the contract's validation, as a caller that reaches the writer
    without spec 011's validation gives it."""
    fields: dict[str, Any] = APPROVAL | approval
    return TransitionApproval.model_construct(None, **fields)


def _bypassing(approval: Any, **fields: Any) -> TransitionRequest:
    """A request that skips the contract's validation, so that an approval it refuses can reach the writer."""
    return TransitionRequest.model_construct(approval=approval, **fields)


NOT_HUMAN = [
    {"channel": "auto"},
    {"channel": "form"},
    {"channel": "voice"},
    {"channel": None},
    {"channel": []},
]
BLANK = [{"by": ""}, {"by": "  \t\n"}, {"quote": ""}, {"quote": " \u00a0 "}, {"quote": None}, {"by": 7}]


def _every_approval_path(
    lamp_arm: Path, hybrid: Flow, fields: dict[str, Any], code: str, pointer: str
) -> None:
    approval = _unvalidated(**fields)
    recorded = [_provisional(12, "layout_freeze", ("layout", "parts"))]
    cases = [
        (Stage.specify, [], _bypassing(approval, to=Stage.concept, version="v3")),
        (Stage.parts, recorded, _bypassing(approval, decision="void", version="v3")),
        (
            Stage.release,
            [],
            _bypassing(
                approval,
                to=Stage.release,
                version="v3",
                decision={"gate": "release", "status": "approved"},
            ),
        ),
    ]
    for stage, decisions, request in cases:
        context = _context(lamp_arm, hybrid, stage, decisions)
        refusal = _refused(lamp_arm, context, request)
        assert refusal.finding.code == code and refusal.finding.pointer == pointer


@pytest.mark.parametrize("fields", NOT_HUMAN)
def test_an_approval_through_a_channel_that_is_no_person_is_refused_before_anything_is_written(
    lamp_arm: Path, hybrid: Flow, fields: dict[str, Any]
) -> None:
    before = _tree(lamp_arm)

    _every_approval_path(lamp_arm, hybrid, fields, "decision.request_channel", "/approval/channel")

    assert _tree(lamp_arm) == before


@pytest.mark.parametrize("fields", BLANK)
def test_an_approval_with_a_blank_by_or_quote_is_refused_before_anything_is_written(
    lamp_arm: Path, hybrid: Flow, fields: dict[str, Any]
) -> None:
    before = _tree(lamp_arm)

    _every_approval_path(
        lamp_arm, hybrid, fields, "decision.request_blank", f"/approval/{next(iter(fields))}"
    )

    assert _tree(lamp_arm) == before


@pytest.mark.parametrize(
    ("fields", "code", "pointer"),
    [
        ({"channel": "form"}, "decision.request_channel", "/approval/channel"),
        ({"quote": "   "}, "decision.request_blank", "/approval/quote"),
    ],
)
def test_a_supplied_approval_that_is_no_persons_is_refused_even_on_a_step_that_needs_none(
    lamp_arm: Path, hybrid: Flow, fields: dict[str, Any], code: str, pointer: str
) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY)
    context = _context(lamp_arm, hybrid, Stage.detail)
    before = _tree(lamp_arm)

    refusal = _refused(lamp_arm, context, _bypassing(_unvalidated(**fields), to=Stage.bom, version="v3"))

    assert refusal.finding.code == code and refusal.finding.pointer == pointer
    assert _tree(lamp_arm) == before


# --- the target (FR-062) -------------------------------------------------------------------------------------


def test_with_two_edges_leaving_the_stage_a_request_without_to_is_refused_naming_each_candidate(
    lamp_arm: Path, hybrid: Flow
) -> None:
    flow = _with_edge(hybrid, {"from": "detail", "to": "analysis", "gate": "analysis"})
    context = _context(lamp_arm, flow, Stage.detail)

    refusal = _refused(lamp_arm, context, _request(version="v3"))

    assert refusal.finding.code == "decision.target_ambiguous" and refusal.finding.pointer == "/to"
    assert [action.arguments for action in refusal.next_actions] == [
        {"to": "bom", "version": "v3"},
        {"to": "analysis", "version": "v3"},
    ]
    chosen = decide(context, _request(to="analysis", version="v3", approval=APPROVAL))
    transition = _front(chosen).transition
    assert transition is not None and transition.to.value == "analysis"


def test_with_one_edge_an_omitted_to_selects_it(lamp_arm: Path, hybrid: Flow) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY)
    context = _context(lamp_arm, hybrid, Stage.detail)

    front = _front(decide(context, _request(version="v3")))

    assert front.gate == "detail" and front.transition is not None and front.transition.to.value == "bom"


def test_a_to_that_no_edge_or_recorded_step_names_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(lamp_arm, hybrid, Stage.detail)

    refusal = _refused(lamp_arm, context, _request(to="parts", version="v3"))

    assert refusal.finding.code == "decision.transition_undeclared" and refusal.next_actions == ()


def test_an_edge_without_a_gate_has_no_decision_to_record(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(lamp_arm, hybrid, Stage.bom)

    refusal = _refused(lamp_arm, context, _request(to="analysis", version="v3"))

    assert refusal.finding.code == "decision.transition_undeclared"


def test_the_release_step_runs_outside_edge_selection_and_records_no_transition(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _context(lamp_arm, hybrid, Stage.release)
    request = {"to": "release", "version": "v3", "decision": {"gate": "release", "status": "approved"}}

    refusal = _refused(lamp_arm, context, _request(**request))
    assert refusal.finding.code == "decision.approval_missing"

    written = _front(_write(lamp_arm, decide(context, _request(**request, approval=APPROVAL)), context.flow))
    assert (written.gate, written.stage.value, written.transition) == ("release", "release", None)
    assert written.approval is not None and written.approval.channel is Channel.chat


def test_an_approval_after_the_stage_advanced_resolves_to_the_recorded_step(
    lamp_arm: Path, hybrid: Flow
) -> None:
    recorded = [_provisional(12, "layout_freeze", ("layout", "parts"))]
    context = _context(lamp_arm, hybrid, Stage.parts, recorded)

    for request in (_request(version="v3"), _request(to="parts", version="v3")):
        front = _front(decide(context, _request(**request.model_dump(exclude_none=True), approval=APPROVAL)))
        assert (front.gate, front.stage.value) == ("layout_freeze", "layout")
        assert front.transition is not None and front.transition.to.value == "parts"


def _without_edge(flow: Flow, edge: tuple[str, str]) -> Flow:
    """`flow` with the edge from `edge[0]` to `edge[1]` no longer declared."""
    kept = [e for e in flow.edges if (e.from_.value, e.to.value) != edge]
    assert len(kept) == len(flow.edges) - 1
    return flow.model_copy(update={"edges": kept})


def test_a_recorded_step_on_an_edge_the_loaded_flow_no_longer_declares_is_refused(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """FR-016: a provisional decision of an earlier flow gives no new approval and no new VOID."""
    flow = _without_edge(hybrid, ("layout", "parts"))
    context = _context(lamp_arm, flow, Stage.parts, [_provisional(12, "layout_freeze", ("layout", "parts"))])

    for fields in ({"approval": APPROVAL}, {"decision": "void", "approval": APPROVAL}, {"to": "parts"}):
        refusal = _refused(lamp_arm, context, _request(version="v3", **fields))
        assert refusal.finding.code == "decision.transition_undeclared"
        assert "gate layout_freeze" in refusal.finding.message
        assert "layout to parts" in refusal.finding.message
    assert not list((lamp_arm / documents.DECISIONS_DIR).glob("DR-*withdrawn*"))


def test_a_recorded_step_whose_gate_changed_on_a_declared_edge_is_refused(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _context(lamp_arm, hybrid, Stage.parts, [_provisional(12, "brief", ("layout", "parts"))])

    for fields in ({"approval": APPROVAL}, {"decision": "void", "approval": APPROVAL}):
        refusal = _refused(lamp_arm, context, _request(version="v3", **fields))
        assert refusal.finding.code == "decision.transition_undeclared"


# --- the user-named VOID (FR-010, FR-047, FR-062) ------------------------------------------------------------


def test_a_user_named_void_carries_its_approval_and_cites_the_provisional_on_the_same_gate_and_version(
    lamp_arm: Path, hybrid: Flow
) -> None:
    other = _provisional(11, "layout_freeze", ("layout", "parts"), version="v2")
    recorded = [other, _provisional(12, "layout_freeze", ("layout", "parts"))]
    context = _context(lamp_arm, hybrid, Stage.parts, recorded)

    decision = decide(context, _request(decision="void", version="v3", approval=APPROVAL))
    front = _front(decision)

    assert front.status.value == "void" and front.supersedes == ["DR-012"]
    assert (front.gate, front.stage.value, front.version) == ("layout_freeze", "layout", "v3")
    assert front.approval is not None and front.approval.channel is Channel.chat
    assert front.approval.quote == APPROVAL["quote"]


def test_the_void_after_the_stage_advanced_resolves_to_the_recorded_step_not_the_edge_that_leaves_the_stage(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """On the hybrid fixture, at `parts` after layout_freeze's provisional step moved layout to parts."""
    context = _context(
        lamp_arm, hybrid, Stage.parts, [_provisional(12, "layout_freeze", ("layout", "parts"))]
    )

    for fields in ({}, {"to": "parts"}):
        request = _request(decision="void", version="v3", approval=APPROVAL, **fields)
        written = _front(_write(lamp_arm, decide(context, request), context.flow))
        assert (written.gate, written.stage.value, written.version) == ("layout_freeze", "layout", "v3")
        assert written.transition is not None and written.transition.to.value == "parts"
        assert written.supersedes == ["DR-012"] and written.approval is not None
        for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-*-withdrawn-*.md"):
            path.unlink()


def test_a_void_with_no_provisional_is_refused(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(
        lamp_arm, hybrid, Stage.parts, [_provisional(12, "layout_freeze", ("layout", "parts"))]
    )

    for fields in ({"version": "v9"}, {"version": "v3", "to": "detail"}, {}):
        refusal = _refused(lamp_arm, context, _request(decision="void", approval=APPROVAL, **fields))
        assert refusal.finding.code == "decision.void_unmatched"


def test_a_provisional_that_a_void_already_withdrew_is_not_withdrawn_twice(
    lamp_arm: Path, hybrid: Flow
) -> None:
    voided = GateDecision.model_validate(
        _provisional(13, "layout_freeze", ("layout", "parts")).model_dump(mode="json", by_alias=True)
        | {"status": "void", "supersedes": ["DR-012"]}
    )
    recorded = [_provisional(12, "layout_freeze", ("layout", "parts")), voided]
    context = _context(lamp_arm, hybrid, Stage.layout, recorded)

    refusal = _refused(lamp_arm, context, _request(decision="void", version="v3", approval=APPROVAL))

    assert refusal.finding.code == "decision.void_unmatched"


def test_a_void_without_an_approval_is_refused_whatever_the_policy_says(lamp_arm: Path, hybrid: Flow) -> None:
    context = _context(
        lamp_arm, hybrid, Stage.parts, [_provisional(12, "layout_freeze", ("layout", "parts"))]
    )

    refusal = _refused(lamp_arm, context, _request(decision="void", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"
    (action,) = refusal.next_actions
    assert action.arguments == {"to": "parts", "version": "v3", "decision": "void"} and action.needs_user


def test_a_void_with_two_recorded_steps_needs_to(lamp_arm: Path, hybrid: Flow) -> None:
    recorded = [
        _provisional(12, "layout_freeze", ("layout", "parts")),
        _provisional(13, "parts", ("parts", "detail")),
    ]
    context = _context(lamp_arm, hybrid, Stage.detail, recorded)

    refusal = _refused(lamp_arm, context, _request(decision="void", version="v3", approval=APPROVAL))

    assert refusal.finding.code == "decision.target_ambiguous"
    assert [(a.arguments or {}).get("to") for a in refusal.next_actions] == ["parts", "detail"]
    chosen = _front(decide(context, _request(decision="void", to="detail", version="v3", approval=APPROVAL)))
    assert chosen.gate == "parts" and chosen.supersedes == ["DR-013"]


def test_an_engine_void_carries_no_approval(lamp_arm: Path, hybrid: Flow) -> None:
    provisional = _provisional(12, "layout_freeze", ("layout", "parts"))
    context = _context(lamp_arm, hybrid, Stage.parts, [provisional])

    written = _front(_write(lamp_arm, engine_void(context, provisional), context.flow))

    assert written.status.value == "void" and written.supersedes == ["DR-012"]
    assert written.approval is None


# --- the writer and Validate agree (FR-009) ------------------------------------------------------------------


def test_an_agent_owned_step_the_writer_records_as_auto_is_no_validate_finding(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY | {"default": "ask"})
    context = _context(lamp_arm, hybrid, Stage.detail)
    front = _front(_write(lamp_arm, decide(context, _request(to="bom", version="v3")), context.flow))
    assert front.approval is not None and front.approval.channel is Channel.auto

    def own(findings: list[Any]) -> list[tuple[str, str | None]]:
        return [(f.code, f.pointer) for f in findings if (f.path or "").startswith("design/decisions/DR-")]

    assert own(validate(lamp_arm, asks_user=asks_user_by_gate(hybrid), edges=declared_edges(hybrid))) == []
    # without the flow's `asks_user` every gate asks, so the same record is a finding
    assert own(validate(lamp_arm, edges=declared_edges(hybrid))) == [
        ("decision.approval_channel", "/approval/channel")
    ]


def test_a_policy_with_an_entry_for_an_undeclared_gate_exempts_nothing_in_the_writer_or_in_validate(
    lamp_arm: Path, hybrid: Flow
) -> None:
    _write_policy(lamp_arm, DEFAULT_POLICY | {"default": "ask"})
    context = _context(lamp_arm, hybrid, Stage.detail)
    front = _front(_write(lamp_arm, decide(context, _request(to="bom", version="v3")), context.flow))
    assert front.approval is not None and front.approval.channel is Channel.auto
    asks_user = asks_user_by_gate(hybrid)

    def own(findings: list[Any]) -> list[tuple[str, str | None]]:
        return [(f.code, f.pointer) for f in findings if (f.path or "").startswith("design/decisions/DR-")]

    assert own(validate(lamp_arm, asks_user=asks_user, edges=declared_edges(hybrid))) == []

    retired = DEFAULT_POLICY | {"default": "ask", "gates": {"retired_gate": {"mode": "ask"}}}
    _write_policy(lamp_arm, retired)
    load = _load(lamp_arm, hybrid)
    assert load.policy is None and load.findings
    refused = RequestContext(hybrid, load.policy, Stage.detail, [], DIGEST, DAY, scope=NO_ITEMS)
    refusal = _refused(lamp_arm, refused, _request(to="bom", version="v3"))
    assert refusal.finding.code == "decision.approval_missing"
    assert own(validate(lamp_arm, asks_user=asks_user, edges=declared_edges(hybrid))) == [
        ("decision.approval_channel", "/approval/channel")
    ]
