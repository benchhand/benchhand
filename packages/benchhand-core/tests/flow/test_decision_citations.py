# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The interval and relaxation citations of the decision writer (spec 012, B2; bead `bhn-mmr4h`): FR-011 and
FR-051.

Each case runs the production path: the effective policy comes from `PolicyService.load` over a project's
`design/policy.yaml`, the decision comes from `decision_for_request`, and the write boundary renders it through
`FlowDecisionWriter` and writes it. The cad-flow oracle holds no interval or relaxation case, so each expected value
is written out here."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import Channel
from benchhand_contracts.models.record.policy_schema import Mode
from benchhand_core.flow.decision_request import (
    IntervalAcceptance,
    IntervalFacts,
    RequestContext,
    decision_for_request,
)
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.policy import GateMode, Source

from .test_decision_request import (
    APPROVAL,
    DAY,
    DIGEST,
    NO_ITEMS,
    POLICY,
    _flow,
    _front,
    _load,
    _policy,
    _refused,
    _request,
    _write,
    _write_policy,
)


@pytest.fixture
def hybrid(hybrid_folder: Path) -> Flow:
    return _flow(hybrid_folder)


PACKET = "hw/v3/full/packet.json"
SECOND_FILE = "design/verification.csv"


def _intervals(*acceptances: tuple[str, str], left: bool = True) -> IntervalFacts:
    return IntervalFacts(left, [IntervalAcceptance(id_, version) for id_, version in acceptances])


def _detail(root: Path, flow: Flow, **fields: Any) -> RequestContext:
    """The context of the agent-owned `detail` step, which needs no approval."""
    _write_policy(root, {"policy_version": 1})
    return RequestContext(
        flow, _policy(root, flow), Stage.detail, [], DIGEST, DAY, **{"scope": NO_ITEMS, **fields}
    )


def _detail_request() -> Any:
    return _request(to="bom", version="v3")


# --- the interval citation (FR-011, FR-051) ------------------------------------------------------------------


def test_a_gate_decision_cites_the_acceptance_on_its_own_version(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid, intervals=_intervals(("DR-004", "v2"), ("DR-007", "v3")))

    written = _front(_write(lamp_arm, decision_for_request(context, _detail_request()), context.flow))

    assert written.accepts_intervals == "DR-007"
    assert written.version == "v3"


def test_a_gate_decision_cites_the_highest_numbered_acceptance_on_its_version(
    lamp_arm: Path, hybrid: Flow
) -> None:
    acceptances = (("DR-007", "v3"), ("DR-012", "v3"), ("DR-009", "v3"), ("DR-015", "v4"))
    context = _detail(lamp_arm, hybrid, intervals=_intervals(*acceptances))

    front = _front(decision_for_request(context, _detail_request()))

    assert front.accepts_intervals == "DR-012"


def test_an_acceptance_on_an_earlier_version_is_never_cited(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid, intervals=_intervals(("DR-004", "v1"), ("DR-006", "v2")))

    written = _front(_write(lamp_arm, decision_for_request(context, _detail_request()), context.flow))

    assert written.accepts_intervals is None
    assert written.version == "v3"  # the decision is still written: the gate's rule refuses the step


def test_an_acceptance_on_a_later_version_is_never_cited(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid, intervals=_intervals(("DR-008", "v4")))

    assert _front(decision_for_request(context, _detail_request())).accepts_intervals is None


@pytest.mark.parametrize(
    "intervals",
    [
        None,
        _intervals(),
        _intervals(("DR-007", "v3"), left=False),
    ],
    ids=["no interval facts", "intervals left and no acceptance", "no interval left"],
)
def test_no_citation_without_unproved_intervals_or_an_acceptance(
    lamp_arm: Path, hybrid: Flow, intervals: IntervalFacts | None
) -> None:
    context = _detail(lamp_arm, hybrid, intervals=intervals)

    assert _front(decision_for_request(context, _detail_request())).accepts_intervals is None


def test_a_request_without_a_version_cites_no_acceptance(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid, intervals=_intervals(("DR-007", "v3")))

    front = _front(decision_for_request(context, _request(to="bom")))

    assert front.version is None and front.accepts_intervals is None


def test_an_approved_human_step_cites_the_acceptance_too(lamp_arm: Path, hybrid: Flow) -> None:
    _write_policy(lamp_arm, {"policy_version": 1})
    context = RequestContext(
        hybrid,
        _policy(lamp_arm, hybrid),
        Stage.specify,
        [],
        DIGEST,
        DAY,
        scope=NO_ITEMS,
        intervals=_intervals(("DR-003", "v3")),
    )

    front = _front(decision_for_request(context, _request(to="concept", version="v3", approval=APPROVAL)))

    assert front.approval is not None and front.approval.channel is Channel.chat
    assert front.accepts_intervals == "DR-003"


# --- the relaxation citation (FR-051) ------------------------------------------------------------------------


def _gated(root: Path, flow: Flow, policy: dict[str, Any], stage: Stage, **fields: Any) -> RequestContext:
    _write_policy(root, {"policy_version": 1} | policy)
    return RequestContext(flow, _policy(root, flow), stage, [], DIGEST, DAY, **{"scope": NO_ITEMS, **fields})


@pytest.mark.parametrize("mode", ["chat", "auto"])
def test_a_gate_whose_own_entry_relaxes_its_mode_cites_the_decision_that_set_it(
    lamp_arm: Path, hybrid: Flow, mode: str
) -> None:
    policy = {"gates": {"analysis": {"mode": mode, "decision": "DR-010"}}}
    context = _gated(lamp_arm, hybrid, policy, Stage.analysis)
    request = _request(to="critique", version="v3", approval=APPROVAL)

    written = _front(_write(lamp_arm, decision_for_request(context, request), context.flow))

    assert written.relaxation == "DR-010"
    expected = Channel.chat if mode == "chat" else Channel.auto
    assert written.approval is not None and written.approval.channel is expected


def test_a_default_that_relaxes_the_mode_cites_the_decision_that_set_it(lamp_arm: Path, hybrid: Flow) -> None:
    policy = {"default": "chat", "decision": "DR-012", "gates": {"analysis": {"mode": "ask"}}}
    _write_policy(lamp_arm, {"policy_version": 1} | policy)
    loaded = _policy(lamp_arm, hybrid)
    assert loaded.mode("brief").mode is Mode.chat and loaded.mode("brief").decision == "DR-012"
    context = RequestContext(hybrid, loaded, Stage.specify, [], DIGEST, DAY, scope=NO_ITEMS)

    front = _front(decision_for_request(context, _request(to="concept", version="v3", approval=APPROVAL)))

    assert front.relaxation == "DR-012"
    assert front.approval is not None and front.approval.channel is Channel.chat


def test_a_gate_set_to_ask_cites_no_relaxation(lamp_arm: Path, hybrid: Flow) -> None:
    policy = {"default": "chat", "decision": "DR-012", "gates": {"analysis": {"mode": "ask"}}}
    context = _gated(lamp_arm, hybrid, policy, Stage.analysis)

    front = _front(decision_for_request(context, _request(to="critique", version="v3", approval=APPROVAL)))

    assert context.policy is not None and context.policy.mode("analysis").mode is Mode.ask
    assert front.relaxation is None


def test_no_policy_file_cites_no_relaxation(lamp_arm: Path, hybrid: Flow) -> None:
    assert not (lamp_arm / POLICY).exists()
    load = _load(lamp_arm, hybrid)
    context = RequestContext(hybrid, load.policy, Stage.specify, [], DIGEST, DAY, scope=NO_ITEMS)

    front = _front(decision_for_request(context, _request(to="concept", version="v3", approval=APPROVAL)))

    assert front.relaxation is None


def test_an_agent_owned_step_under_a_relaxed_default_cites_the_decision_that_set_the_mode(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """The citation follows the resolved mode on every path; the step still needs no approval (FR-051, FR-074)."""
    context = _gated(lamp_arm, hybrid, {"default": "auto", "decision": "DR-012"}, Stage.detail)
    assert context.policy is not None and context.policy.mode("detail").mode is Mode.auto

    front = _front(decision_for_request(context, _request(to="bom", version="v3")))

    assert front.approval is not None and front.approval.by == "the flow profile marks the step agent-owned"
    assert front.relaxation == "DR-012"


def test_an_agent_owned_step_under_an_ask_default_cites_no_relaxation(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid)

    assert _front(decision_for_request(context, _request(to="bom", version="v3"))).relaxation is None


def test_a_release_approved_under_a_chat_mode_cites_the_decision_that_set_it(
    lamp_arm: Path, hybrid: Flow
) -> None:
    policy = {"gates": {"release": {"mode": "chat", "decision": "DR-013"}}}
    _write_policy(lamp_arm, {"policy_version": 1} | policy)
    loaded = _policy(lamp_arm, hybrid)
    assert loaded.mode("release").mode is Mode.chat
    context = RequestContext(hybrid, loaded, Stage.release, [], DIGEST, DAY, scope=NO_ITEMS)

    written = _front(
        _write(
            lamp_arm,
            decision_for_request(context, _request(to="release", version="v3", approval=APPROVAL)),
            context.flow,
        )
    )

    assert written.gate == "release" and written.relaxation == "DR-013"
    assert written.approval is not None and written.approval.channel is Channel.chat


def test_a_release_still_needs_the_approval_under_a_chat_mode(lamp_arm: Path, hybrid: Flow) -> None:
    policy = {"gates": {"release": {"mode": "chat", "decision": "DR-013"}}}
    _write_policy(lamp_arm, {"policy_version": 1} | policy)
    context = RequestContext(
        hybrid, _policy(lamp_arm, hybrid), Stage.release, [], DIGEST, DAY, scope=NO_ITEMS
    )

    refusal = _refused(lamp_arm, context, _request(to="release", version="v3"))

    assert refusal.finding.code == "decision.approval_missing"


def test_a_relaxed_mode_that_cites_no_decision_leaves_the_relaxation_absent(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """The policy load refuses a mode other than ask with no citation (FR-026), so the loaded policy is edited."""
    context = _gated(lamp_arm, hybrid, {}, Stage.analysis)
    assert context.policy is not None
    gates = {**context.policy.gates, "analysis": GateMode(Mode.chat, Source.gate, None, asks_user=True)}
    edited = dataclasses.replace(context, policy=dataclasses.replace(context.policy, gates=gates))

    front = _front(decision_for_request(edited, _request(to="critique", version="v3", approval=APPROVAL)))

    assert front.relaxation is None


# --- a key-gates policy keeps the packet in evidence (FR-032, FR-051) ------------------------------------------


def test_a_key_gates_decision_carries_the_relaxation_and_keeps_the_packet_in_evidence(
    lamp_arm: Path, hybrid: Flow
) -> None:
    """`default: auto` leaves the commitments at ask; a middle gate set to auto closes without the user."""
    policy = {
        "default": "auto",
        "decision": "DR-010",
        "gates": {"analysis": {"mode": "auto", "decision": "DR-011"}},
    }
    context = _gated(lamp_arm, hybrid, policy, Stage.analysis, evidence=(PACKET, SECOND_FILE))

    written = _front(
        _write(lamp_arm, decision_for_request(context, _request(to="critique", version="v3")), context.flow)
    )

    assert written.approval is not None and written.approval.channel is Channel.auto
    assert written.relaxation == "DR-011"
    assert written.evidence == [PACKET, SECOND_FILE]
    text = next((lamp_arm / "design/decisions").glob(f"{written.id}-*.md")).read_text(encoding="utf-8")
    assert f"evidence:\n- {PACKET}\n- {SECOND_FILE}\n" in text


def test_a_commitment_gate_under_a_key_gates_policy_asks_and_cites_no_relaxation(
    lamp_arm: Path, hybrid: Flow
) -> None:
    context = _gated(
        lamp_arm, hybrid, {"default": "auto", "decision": "DR-010"}, Stage.specify, evidence=(PACKET,)
    )
    assert context.policy is not None and context.policy.mode("brief").source is Source.key_gate

    front = _front(decision_for_request(context, _request(to="concept", version="v3", approval=APPROVAL)))

    assert front.approval is not None and front.approval.channel is Channel.chat
    assert front.relaxation is None
    assert front.evidence == [PACKET]


def test_a_decision_with_no_evidence_in_the_context_carries_none(lamp_arm: Path, hybrid: Flow) -> None:
    context = _detail(lamp_arm, hybrid)

    assert _front(decision_for_request(context, _detail_request())).evidence is None


def test_the_release_decision_keeps_the_packet_in_evidence(lamp_arm: Path, hybrid: Flow) -> None:
    _write_policy(lamp_arm, yaml.safe_load("policy_version: 1"))
    context = RequestContext(
        hybrid, _policy(lamp_arm, hybrid), Stage.release, [], DIGEST, DAY, scope=NO_ITEMS, evidence=(PACKET,)
    )

    front = _front(decision_for_request(context, _request(to="release", version="v3", approval=APPROVAL)))

    assert front.gate == "release" and front.evidence == [PACKET]
    assert front.relaxation is None and front.accepts_intervals is None
